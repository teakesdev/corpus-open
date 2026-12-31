"""The assistant panel's server half: matterkit.assistant and its six routes in matterkit.webui.

A person asks an AI agent about the open case. These tests drive the real app over HTTP against
the scripted fake agents in tests/fixtures. Most of them are about what must not happen: nothing
starting before the notice is accepted, the agent getting the case folder as its own, its stderr
or its thoughts reaching the page, one case's conversation showing under another. Invented data only.
Answers' citations are looked up as shipped, so every test here runs with its own settings folder, no
key, and CourtListener and Corpus closed off.
Run: python3 -m unittest tests.test_webui_assistant
"""
import contextlib
import hashlib
import inspect
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webui_helpers import KIT, OPERATOR, ServerCase, webui  # noqa: E402
from test_quotecheck import build_case  # noqa: E402
from test_hermes_plugin import REPLY, TOKEN, cl_answer, fake_rpc  # noqa: E402
from matterkit import assistant, replycheck  # noqa: E402
from matterkit.adapters import corpus_search, courtlistener_citations  # noqa: E402

FAKE = os.path.join(KIT, "tests", "fixtures", "fake_acp_agent.py")
PANEL_FAKE = os.path.join(KIT, "tests", "fixtures", "fake_acp_agent_panel.py")
ALPHA, BETA, SUB = "Alpha v. City", "Beta Matter", "Alpha v. City/Subcases/Related-Claim"
PROVIDER = "the Acme Widgets test provider"
SCENARIOS = ("stream", "permission", "crash", "stall_ignore", "stall_honour", "wait_cancel", "chatty_stderr",
             "plain", "refuse_session", "wrong_version", "no_init",
             "unsupported")
PANEL_SCENARIOS = ("refuse_prompt", "surrogate", "thoughts", "idle_exit", "no_stop_reason")


def eid(scenario):
    return scenario.replace("_", "-")


class Base(ServerCase):
    bridge_options = {"stall_timeout": 10.0, "request_timeout": 10.0, "cancel_grace": 2.0}
    max_sessions = 4

    def setUp(self):
        super().setUp()
        self.keep_the_network_out()
        self.made = []  # scratch folders the server made
        real = tempfile.mkdtemp

        def record(*args, **kwargs):
            path = real(*args, **kwargs)
            if os.path.basename(path).startswith("matterkit-assistant-"):
                self.made.append(path)
            return path

        patcher = mock.patch.object(tempfile, "mkdtemp", record)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.logs = {}
        self.make_assistant()

    def keep_the_network_out(self):
        """Answers' citations are looked up as shipped. No test may read this machine's saved key or
        send anything. The lookup swallows what an adapter raises, so what was tried is also kept and
        looked at when the test ends."""
        self.reached = []

        def closed(*args, **kwargs):
            self.reached.append("sent")
            raise AssertionError("a test reached the network")

        environ = mock.patch.dict(os.environ, {"MATTER_KIT_CONFIG": os.path.join(self.tmp, "config")})
        environ.start()  # stopping it puts the whole environment back, what is popped below too
        self.addCleanup(environ.stop)
        os.environ.pop("COURTLISTENER_TOKEN", None)
        os.environ.pop("CORPUS_API_KEY", None)
        for p in (mock.patch.object(courtlistener_citations, "post_form", closed),
                  mock.patch.object(corpus_search.CorpusSearchAdapter, "_rpc", closed)):
            p.start()
            self.addCleanup(p.stop)

    def make_assistant(self, **options):
        engines = [self.engine(s, FAKE) for s in SCENARIOS] + [self.engine(s, PANEL_FAKE) for s in PANEL_SCENARIOS]
        engines.append(assistant.Engine("missing", "Missing Agent", PROVIDER, ("/nonexistent/acme-agent",)))
        self.app.assistant = assistant.Assistant(engines, bridge_options=dict(self.bridge_options),
                                                 max_sessions=self.max_sessions, **options)

    def tearDown(self):
        try:
            self.app.assistant.close()
            self.assertEqual(self.app.assistant.live(), 0)
            self.assertEqual([p for p in self.made if os.path.exists(p)], [])
            self.assertEqual(self.reached, [])
        finally:
            super().tearDown()

    def engine(self, scenario, fake):
        folder = os.path.join(self.tmp, "agent-" + scenario)
        os.makedirs(folder, exist_ok=True)
        self.logs[scenario] = os.path.join(folder, "received.jsonl")
        return assistant.Engine(eid(scenario), "Fake " + scenario, PROVIDER,
                                (sys.executable, "-u", fake, scenario, self.logs[scenario]))

    def received(self, scenario):
        if not os.path.exists(self.logs[scenario]):
            return []
        with open(self.logs[scenario], encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    # -- HTTP --
    def url_for(self, sub="", case=ALPHA):
        return self.case_path(case, "/assistant" + sub)

    def info(self, case=ALPHA):
        status, _, data = self.api("GET", self.url_for(case=case))
        self.assertEqual(status, 200, data)
        return data

    def state(self, case=ALPHA):
        session = self.info(case)["session"]
        return session and session["state"]

    def notice_id(self, engine):
        return next(e["notice_id"] for e in self.info()["engines"] if e["id"] == engine)

    def post(self, sub, body=None, case=ALPHA, want=200):
        status, _, data = self.api("POST", self.url_for(sub, case), {} if body is None else body)
        self.assertEqual(status, want, data)
        return data

    def start(self, scenario, case=ALPHA, want=200):
        engine = eid(scenario)
        return self.post("/start", {"engine": engine, "agreed": self.notice_id(engine)}, case, want)

    def events(self, after=0, wait=0, case=ALPHA):
        status, _, data = self.api("GET", self.url_for(f"/events?after={after}&wait={wait}", case))
        self.assertEqual(status, 200, data)
        return data

    def until(self, kind, after=0, case=ALPHA, timeout=20):
        """Every event above `after`, through the first of type `kind`."""
        seen, deadline = [], time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = self.events(after, 2, case)
            for event in data["events"]:
                seen.append(event)
                after = event["n"]
                if event["type"] == kind:
                    return seen
        self.fail(f"no {kind!r} event; saw {seen}")

    def ready(self, scenario, case=ALPHA):
        self.start(scenario, case)
        return self.until("ready", case=case)

    def ask(self, text="What does the Acme Widgets memo say?", case=ALPHA, want=200):
        return self.post("/ask", {"text": text}, case, want)

    def key(self, case=ALPHA):
        """The conversation's key as the app makes it."""
        st = os.stat(self.alpha if case == ALPHA else self.beta)
        return OPERATOR, self.ids[case], st.st_dev, st.st_ino

    def assert_nothing_started(self):
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual(self.made, [])
        self.assertEqual([s for s, p in self.logs.items() if os.path.exists(p)], [])
        self.assertIsNone(self.info()["session"])


class TestConsent(Base):
    def test_reading_the_panel_starts_nothing(self):
        self.info()
        self.events()
        self.post("/cancel")
        self.post("/stop")
        self.assert_nothing_started()

    def test_start_needs_the_right_notice(self):
        right = self.notice_id("plain")
        for body, want in (({"engine": "plain"}, 400), ({"engine": "plain", "agreed": 5}, 400),
                           ({"engine": "plain", "agreed": None}, 400), ({"engine": "plain", "agreed": True}, 400),
                           ({"engine": "plain", "agreed": "0" * 16}, 409), ({"engine": "plain", "agreed": ""}, 409),
                           ({"engine": "plain", "agreed": self.notice_id("stream")}, 409),
                           ({"engine": "nobody", "agreed": right}, 400), ({"engine": ["plain"], "agreed": right}, 400),
                           ({"agreed": right}, 400)):
            with self.subTest(body=body):
                self.post("/start", body, want=want)
                self.assert_nothing_started()

    def test_the_notice_names_who_gets_the_text(self):
        engines = self.info()["engines"]
        self.assertEqual([e["id"] for e in engines][:2], ["stream", "permission"])  # the order given
        for e in engines:
            self.assertEqual(set(e), {"id", "name", "provider", "notice", "notice_id"})
            self.assertIn(e["name"], e["notice"])
            self.assertIn(e["provider"], e["notice"])
            self.assertEqual(e["notice_id"], hashlib.sha256(e["notice"].encode("utf-8")).hexdigest()[:16])

    def test_the_notice_is_the_agreed_words(self):
        e = assistant.Engine("hermes", "Hermes", "Acme AI", ("hermes", "acp"))
        self.assertEqual(e.notice(), (
            "The assistant is a separate AI program on this computer: Hermes. When you ask it something, your "
            "question and whatever it reads from this case to answer are sent to Acme AI. That program may also "
            "keep its own record of the conversation on this computer. Nothing has been sent yet, and nothing is "
            "sent until you choose Start. After each answer, Matter Kit checks a quotation against your documents "
            "when the answer names the document it comes from, and looks up the answer's citations. To look one up "
            "it sends the citation alone, and nothing else from your case: citations to cases go to CourtListener "
            "when you have saved a CourtListener key, and citations to laws go to Corpus (corpuslaw.us). Case law "
            "lookups shows how to turn these off for a case. A citation that is found can still be wrong for the "
            "point it is cited for, and Matter Kit cannot tell whether an answer is right, so check every quote and "
            "citation yourself. It is not a lawyer, and this is not legal advice."))

    def test_an_engine_is_checked_when_made(self):
        for bad in (("Bad Id", ("x",)), ("a" * 33, ("x",)), ("ok", "a command line"), ("ok", ["x"]), ("ok", ())):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                assistant.Engine(bad[0], "N", "P", bad[1])


class TestConversation(Base):
    def test_ask_and_be_answered_twice(self):
        self.make_assistant(reply_check=None, cite_check=None)  # it counts on nothing following an answer
        answer = self.start("stream")
        self.assertEqual((answer["session"]["engine"], answer["session"]["state"]), ("stream", "starting"))
        self.assertEqual(self.until("ready"), [{"n": 1, "type": "ready"}])
        self.assertEqual(self.state(), "ready")
        self.assertEqual(self.ask("First?")["session"]["state"], "answering")
        first = self.until("done", after=1)
        self.assertEqual(first[0], {"n": 2, "type": "user", "text": "First?"})
        self.assertEqual("".join(e["text"] for e in first if e["type"] == "text"), "Acme Widgets.")
        self.assertEqual([e["type"] for e in first],
                         ["user", "text", "text", "thinking", "tool_call", "tool_update", "text", "done"])
        self.assertEqual(first[4], {"n": 6, "type": "tool_call", "id": "call-1", "title": "Search the record",
                                    "kind": "search", "status": "pending"})
        self.assertEqual(first[5], {"n": 7, "type": "tool_update", "id": "call-1", "title": None,
                                    "status": "completed"})
        self.assertEqual(first[-1]["stop_reason"], "end_turn")
        self.assertEqual([e["n"] for e in first], list(range(2, 2 + len(first))))
        self.assertEqual(self.info()["session"], {"engine": "stream", "state": "ready", "next": first[-1]["n"]})
        self.ask("Second?")
        second = self.until("done", after=first[-1]["n"])
        self.assertEqual(second[0]["text"], "Second?")
        self.assertEqual(len([m for m in self.received("stream") if m.get("method") == "session/new"]), 1)

    def test_thoughts_are_never_forwarded(self):
        self.ready("thoughts")
        self.ask()
        got = self.until("done", after=1)
        self.assertEqual([e["type"] for e in got], ["user", "thinking", "text", "thinking", "done"])
        self.assertEqual(got[1], {"n": 3, "type": "thinking"})
        self.assertNotIn("private musing", json.dumps(self.events()))

    def test_text_that_cannot_be_encoded_does_not_break_the_replies(self):
        self.ready("surrogate")
        self.ask("half \ud800 a character")
        got = self.until("done", after=1)
        self.assertIn("bad ? text", [e.get("text") for e in got])

    def test_a_refused_answer_leaves_it_running(self):
        self.ready("refuse_prompt")
        self.ask()
        got = self.until("failed", after=1)
        self.assertEqual(got[-1]["message"], ("Acme refused " + "x" * 1000)[:300])
        self.assertEqual(self.state(), "ready")
        self.ask()
        self.until("done", after=got[-1]["n"])

    def test_an_answer_with_no_stop_reason_ends_it(self):
        self.ready("no_stop_reason")
        self.ask()
        last = self.until("ended", after=1)[-1]
        self.assertEqual((last["reason"], last["message"]), ("protocol",
                         "The assistant answered in a way Matter Kit does not understand, so it was shut down."))
        self.assertEqual(self.state(), "ended")

class TestWhatTheAgentIsGiven(Base):
    def test_a_scratch_folder_and_one_server_for_the_case(self):
        self.ready("plain")
        new, = [m for m in self.received("plain") if m.get("method") == "session/new"]
        cwd = os.path.realpath(new["params"]["cwd"])
        self.assertEqual([os.path.realpath(p) for p in self.made], [cwd])
        self.assertFalse((cwd + os.sep).startswith(os.path.realpath(self.ws) + os.sep))
        self.assertEqual(os.listdir(cwd), [])
        server, = new["params"]["mcpServers"]
        self.assertEqual(server["name"], "corpus")
        self.assertEqual(server["command"], sys.executable)
        self.assertEqual(server["args"], [os.path.join(KIT, "matter-mcp.py")])
        env = {e["name"]: e["value"] for e in server["env"]}
        self.assertEqual(set(env), {"MATTER_DIR"})
        self.assertEqual(os.path.realpath(env["MATTER_DIR"]), os.path.realpath(self.alpha))
        self.post("/stop")
        self.assertFalse(os.path.exists(cwd))

    def test_a_permission_request_is_refused(self):
        self.ready("permission")
        self.ask()
        got = self.until("done", after=1)
        refused, = [e for e in got if e["type"] == "refused"]
        self.assertEqual((refused["what"], refused["kind"], refused["id"]), ("permission", "execute", "call-1"))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.logs["permission"]), "canary")))

    def test_what_the_agent_may_not_ask_for_is_reported(self):
        self.ready("unsupported")
        self.ask()
        got = self.until("done", after=1)
        self.assertEqual([(e["what"], e["method"]) for e in got if e["type"] == "refused"],
                         [("method", "fs/write_text_file"), ("method", "terminal/create")])

    def test_the_engines_own_policy_decides(self):
        log = self.logs["permission"]
        engine = assistant.Engine("yes", "Yes", PROVIDER, (sys.executable, "-u", FAKE, "permission", log),
                                  permission_policy=lambda request: True)
        self.app.assistant = assistant.Assistant([engine])
        self.post("/start", {"engine": "yes", "agreed": engine.notice_id()})
        self.until("ready")
        self.ask()
        allowed, = [e for e in self.until("done", after=1) if e["type"] == "allowed"]
        self.assertEqual((allowed["kind"], allowed["id"]), ("execute", "call-1"))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(log), "canary")))


class TestEndings(Base):
    bridge_options = {"stall_timeout": 1.0, "request_timeout": 10.0, "cancel_grace": 0.5}

    def assert_ended(self, events, reason, message):
        self.assertEqual({k: events[-1][k] for k in ("type", "reason", "message")},
                         {"type": "ended", "reason": reason, "message": message})
        self.assertEqual(self.state(), "ended")
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])

    def test_a_crash_mid_answer_and_a_fresh_start(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.ready("crash")
            self.ask()
            got = self.until("ended", after=1)
        self.assert_ended(got, "exited", "The assistant stopped unexpectedly.")
        self.assertIn("partial", [e.get("text") for e in got])
        self.assertIn("crash", err.getvalue())
        self.assertIn("3", err.getvalue())
        self.assertNotIn("boom", err.getvalue())
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)
        self.assertNotIn("boom", json.dumps([self.events(), self.info()]))
        status, _, _ = self.api("GET", self.case_path(ALPHA, "/status"))
        self.assertEqual(status, 200)
        self.ask(want=409)
        self.ready("plain")  # the same case again
        self.ask()
        self.until("done", after=1)

    def test_debug_prints_the_tail_to_the_terminal_only(self):
        with mock.patch.dict(os.environ, {"MATTERKIT_ASSISTANT_DEBUG": "1"}), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.ready("crash")
            self.ask()
            self.until("ended", after=1)
        self.assertIn("boom", err.getvalue())
        self.assertNotIn("boom", json.dumps(self.events()))

    def test_chatty_stderr_stays_off_the_page(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.ready("chatty_stderr")
            self.ask()
            self.until("done", after=1)
        replies = json.dumps([self.events(), self.info()])
        for text in ("noise", "last words"):
            self.assertNotIn(text, replies)
            self.assertNotIn(text, err.getvalue())

    def test_a_crash_while_waiting_for_a_question_is_noticed(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.ready("idle_exit")
            got = self.until("ended", after=1)
        self.assert_ended(got, "exited", "The assistant stopped unexpectedly.")
        self.assertIn("4", err.getvalue())
        self.assertNotIn("idle boom", err.getvalue())

    def test_a_hung_agent_is_shut_down(self):
        self.ready("stall_ignore")
        self.ask()
        self.assert_ended(self.until("ended", after=1), "stalled",
                          "The assistant stopped responding, so it was shut down.")

    def test_a_silent_agent_that_stops_when_told_stays(self):
        self.ready("stall_honour")
        self.ask()
        got = self.until("done", after=1)
        self.assertEqual(got[-1]["stop_reason"], "stalled")
        self.assertEqual(self.state(), "ready")
        self.ask()
        self.assertIn("back again", [e.get("text") for e in self.until("done", after=got[-1]["n"])])

    def test_a_missing_command(self):
        self.start("missing")
        self.assert_ended(self.until("ended"), "failed",
                          "The assistant could not be started. Is Missing Agent installed on this computer?")

    def test_a_missing_case_server_script(self):
        with mock.patch.object(assistant, "MCP_SCRIPT", os.path.join(self.tmp, "no-such.py")):
            self.start("plain")
            got = self.until("ended")
        self.assert_ended(got, "failed",
                          "The assistant could not be started. Is Fake plain installed on this computer?")
        self.assertEqual(self.received("plain"), [])

    def test_an_agent_that_does_not_fit(self):
        message = "The assistant answered in a way Matter Kit does not understand, so it was shut down."
        for scenario in ("wrong_version", "refuse_session"):
            with self.subTest(scenario=scenario):
                self.start(scenario)
                got = self.until("ended")
                self.assert_ended(got, "protocol", message)
                self.assertNotIn("no sessions for Acme", json.dumps(got))


class TestStopping(Base):
    def test_stop_this_answer(self):
        self.ready("wait_cancel")
        self.ask()
        got = self.until("text", after=1)
        self.assertEqual(self.state(), "answering")
        self.post("/cancel")
        done = self.until("done", after=got[-1]["n"])[-1]
        self.assertEqual(done["stop_reason"], "cancelled")
        self.assertEqual(self.state(), "ready")
        self.ask()
        self.assertIn("back again", [e.get("text") for e in self.until("done", after=done["n"])])

    def test_stop_this_answer_at_once(self):
        self.ready("wait_cancel")
        self.ask()
        self.post("/cancel")
        self.assertEqual(self.until("done", after=1)[-1]["stop_reason"], "cancelled")
        self.assertEqual(self.state(), "ready")

    def test_cancel_when_nothing_is_being_answered(self):
        self.assertIsNone(self.post("/cancel")["session"])
        self.ready("plain")
        self.assertEqual(self.post("/cancel")["session"]["state"], "ready")
        self.assertNotIn("session/cancel", [m.get("method") for m in self.received("plain")])

    def assert_turned_off(self, after):
        got = self.until("ended", after=after)
        self.assertEqual((got[-1]["reason"], got[-1]["message"]), ("stopped", "The assistant was turned off."))
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])
        self.assertEqual(self.events(got[-1]["n"])["events"], [])

    def test_turn_it_off_while_idle_wakes_a_waiting_poll(self):
        self.ready("plain")
        result = {}
        waiter = threading.Thread(target=lambda: result.update(self.events(1, 20)))
        waiter.start()
        time.sleep(0.3)
        began = time.monotonic()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        waiter.join(10)
        self.assertLess(time.monotonic() - began, 8)
        self.assertEqual([e.get("reason") for e in result["events"]], ["stopped"])
        self.assertEqual(err.getvalue(), "")
        self.assert_turned_off(1)

    def test_turn_it_off_during_an_answer(self):
        self.ready("wait_cancel")
        self.ask()
        self.until("text", after=1)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertEqual(err.getvalue(), "")
        self.assert_turned_off(1)
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")  # twice is fine

    def test_turning_it_off_asks_the_answer_to_stop_first(self):
        # An agent can be only a window onto a program that keeps working after the window shuts
        # (Hermes is), so a running answer is asked to stop before the agent is shut down.
        self.ready("wait_cancel")
        self.ask()
        self.until("text", after=1)
        self.post("/stop")
        self.assertIn("session/cancel", [m.get("method") for m in self.received("wait_cancel")])
        ends = [(e["type"], e.get("stop_reason") or e.get("reason")) for e in self.events()["events"]][-2:]
        self.assertEqual(ends, [("done", "cancelled"), ("ended", "stopped")])
        self.assertEqual(self.app.assistant.live(), 0)

    def test_closing_asks_the_answer_to_stop_first(self):
        self.ready("wait_cancel")
        self.ask()
        self.until("text", after=1)
        self.app.assistant.close()
        self.assertIn("session/cancel", [m.get("method") for m in self.received("wait_cancel")])
        self.assertEqual(self.events()["events"][-1]["reason"], "stopped")

    def test_turning_off_an_agent_that_will_not_stop_still_ends_it(self):
        self.ready("stall_ignore")
        self.ask()
        self.until("text", after=1)
        began = time.monotonic()
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertLess(time.monotonic() - began, self.bridge_options["cancel_grace"] + 6)
        self.assertEqual(self.events()["events"][-1]["reason"], "stopped")
        self.assertEqual(self.app.assistant.live(), 0)

    def test_turn_it_off_while_it_is_starting(self):
        self.start("no_init")  # never answers, so it is still starting
        self.assertEqual(self.state(), "starting")
        began = time.monotonic()
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertLess(time.monotonic() - began, 8)
        self.assert_turned_off(0)

    def test_turn_it_off_the_instant_it_starts(self):
        for _ in range(5):
            self.start("plain")
            self.assertEqual(self.post("/stop")["session"]["state"], "ended")
            self.assert_turned_off(0)

    def test_close_stops_everything_and_twice_is_fine(self):
        self.ready("plain")
        self.ready("wait_cancel", BETA)
        self.ask(case=BETA)
        self.start("no_init", SUB)
        self.app.assistant.close()
        self.app.assistant.close()
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])
        for case in (ALPHA, BETA, SUB):
            self.assertEqual(self.events(case=case)["events"][-1]["reason"], "stopped")
        self.start("plain", want=409)  # nothing new once closed
        self.assertEqual(self.app.assistant.live(), 0)

    def test_close_wakes_a_waiting_poll(self):
        self.ready("plain")
        result = {}
        waiter = threading.Thread(target=lambda: result.update(self.events(1, 20)))
        waiter.start()
        time.sleep(0.3)
        self.app.assistant.close()
        waiter.join(8)
        self.assertFalse(waiter.is_alive())


class TestWrongState(Base):
    max_sessions = 2

    def test_ask(self):
        self.ask(want=409)  # never started
        self.ready("wait_cancel")
        for text in ("", "   \n\t", "x" * 20001, 7, None, ["a"]):
            with self.subTest(text=str(text)[:20]):
                self.post("/ask", {"text": text}, want=400)
        self.post("/ask", {}, want=400)
        self.ask("x" * 20000)
        self.ask(want=409)  # answering
        self.post("/stop")
        self.ask(want=409)  # ended

    def test_one_live_assistant_per_case_and_a_limit(self):
        self.ready("plain")
        self.start("plain", want=409)
        self.start("stream", want=409)
        self.ready("plain", BETA)
        made = len(self.made)
        self.start("plain", SUB, want=409)
        self.assertEqual(len(self.made), made)
        self.assertEqual(self.app.assistant.live(), 2)
        self.post("/stop", case=BETA)
        self.ready("stream", SUB)


class TestOneCaseOneConversation(Base):
    def test_another_case_sees_nothing(self):
        self.ready("plain")
        self.ask("About Alpha only")
        self.until("done", after=1)
        self.assertIsNone(self.info(BETA)["session"])
        self.assertEqual(self.events(case=BETA), {"events": [], "session": None})
        began = time.monotonic()
        self.events(wait=20, case=BETA)  # nothing to wait for
        self.assertLess(time.monotonic() - began, 5)
        self.ask(case=BETA, want=409)
        self.assertIsNone(self.post("/stop", case=BETA)["session"])
        self.assertEqual(self.state(), "ready")

    def test_a_folder_put_in_a_case_s_place_sees_nothing(self):
        # A case's id comes from where its folder is. Move the folder away and put another one
        # there, and the id is the same but the case is not.
        self.ready("plain")
        self.ask("About the first Alpha only")
        self.until("done", after=1)
        os.rename(self.alpha, self.alpha + " moved")
        shutil.copytree(self.beta, self.alpha)
        self.assertIsNone(self.info()["session"])
        self.assertEqual(self.events(), {"events": [], "session": None})
        self.ask(want=409)
        self.assertIsNone(self.post("/stop")["session"])

    def test_another_person_sees_nothing(self):
        self.ready("plain")
        self.app.identify = lambda environ: webui.Identity("Sam Sample")
        self.assertIsNone(self.info()["session"])
        self.assertEqual(self.events()["events"], [])
        self.app.identify = lambda environ: self.app.operator
        self.assertEqual(self.state(), "ready")


class TestLongPoll(Base):
    def test_waits_then_returns_nothing(self):
        self.ready("plain")
        began = time.monotonic()
        self.assertEqual(self.events(1, 3)["events"], [])
        took = time.monotonic() - began
        self.assertGreaterEqual(took, 2.9)
        self.assertLess(took, 8)

    def test_returns_as_soon_as_there_is_something(self):
        self.ready("plain")
        result = {}
        waiter = threading.Thread(target=lambda: result.update(self.events(1, 20)))
        waiter.start()
        time.sleep(0.3)
        began = time.monotonic()
        self.ask()
        waiter.join(10)
        self.assertLess(time.monotonic() - began, 8)
        self.assertEqual(result["events"][0]["type"], "user")

    def test_bad_numbers(self):
        for query in ("wait=abc", "after=-1", "after=x", "after=1.5", "after=", "wait=-1", "wait=nan",
                      "wait=inf", "wait=1e1", "after=%D9%A1"):
            with self.subTest(query=query):
                status, _, _ = self.api("GET", self.url_for("/events?" + query))
                self.assertEqual(status, 400)
        self.assertEqual(self.events(wait="999")["events"], [])  # no session: nothing to wait for
        self.assertEqual(self.events(after="7", wait="0.5")["events"], [])

    def test_a_long_wait_is_cut(self):
        self.assertEqual(assistant.MAX_WAIT, 25)
        self.ready("plain")
        key = self.key()
        began = time.monotonic()
        with mock.patch.object(assistant, "MAX_WAIT", 0.5):
            self.assertEqual(self.app.assistant.events(key, after=1, wait=999)["events"], [])
        self.assertLess(time.monotonic() - began, 5)

    def test_only_the_newest_events_are_kept(self):
        self.make_assistant(reply_check=None, cite_check=None)  # it counts on nothing following an answer
        with mock.patch.object(assistant, "MAX_EVENTS", 3):
            self.ready("plain")
            self.ask()
            self.until("done", after=1)
        self.assertEqual([e["n"] for e in self.events()["events"]], [2, 3, 4])
        self.assertEqual([e["n"] for e in self.events(3)["events"]], [4])


    def test_what_is_kept_has_a_size_limit(self):
        self.make_assistant(reply_check=None, cite_check=None)  # it counts on nothing following an answer
        with mock.patch.object(assistant, "MAX_KEPT", 120):
            self.ready("plain")
            for n in range(4):
                self.ask("q" * 50)
                self.until("done", after=self.state_next())
        kept = self.events()["events"]
        self.assertLessEqual(sum(len(v) for e in kept for v in e.values() if isinstance(v, str)), 120)
        self.assertEqual(kept[-1]["type"], "done")  # the newest is always there
        self.assertGreater(kept[0]["n"], 1)         # the oldest went

    def state_next(self):
        return max(0, self.info()["session"]["next"] - 1)


class TestPolicy(Base):
    @staticmethod
    def policy(identity, case_id, action):
        return action != "assistant"

    def test_every_assistant_route_is_refused(self):
        for method, sub, body in (("GET", "", None), ("POST", "/start", {"engine": "plain", "agreed": "x"}),
                                  ("POST", "/ask", {"text": "x"}), ("GET", "/events", None),
                                  ("POST", "/cancel", {}), ("POST", "/stop", {})):
            with self.subTest(route=method + sub):
                status, _, _ = self.api(method, self.url_for(sub), body)
                self.assertEqual(status, 403)
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual(self.made, [])
        status, _, _ = self.api("GET", self.case_path(ALPHA, "/status"))
        self.assertEqual(status, 200)

    def test_every_assistant_route_has_the_action(self):
        routes = [(m, p, a) for m, p, a, _ in webui.ROUTES if "/assistant" in p]
        self.assertEqual(sorted((m, p.partition("/assistant")[2]) for m, p, _ in routes),
                         [("GET", ""), ("GET", "/events"), ("POST", "/ask"), ("POST", "/cancel"),
                          ("POST", "/start"), ("POST", "/stop")])
        self.assertEqual({a for _, _, a in routes}, {"assistant"})


class TestGettingReady(Base):
    """The optional steps an engine may have before its conversation is ready."""

    def use(self, scenario="plain", argv=None, assistant_options=None, **fields):
        argv = argv or (sys.executable, "-u", FAKE, scenario, self.logs[scenario])
        engine = assistant.Engine("x", "Fake X", PROVIDER, argv, **fields)
        options = dict(self.bridge_options, **(assistant_options or {}))
        self.app.assistant = assistant.Assistant([engine], bridge_options=options)
        self.post("/start", {"engine": "x", "agreed": engine.notice_id()})
        return engine

    def assert_ended(self, events, reason, message):
        self.assertEqual((events[-1]["type"], events[-1]["reason"], events[-1]["message"]),
                         ("ended", reason, message))
        self.assertEqual(self.state(), "ended")
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])

    def test_the_new_fields_are_checked_when_made(self):
        for field, bad in (("prepare", 1), ("check", "x"), ("tool_words", ()), ("bridge_options", [("a", 1)])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                assistant.Engine("x", "N", "P", ("x",), **{field: bad})

    def test_prepare_runs_before_anything_is_started(self):
        seen = []
        self.use(prepare=lambda: seen.append((list(self.made), self.received("plain"))))
        self.until("ready")
        self.assertEqual(seen, [([], [])])

    def test_prepare_not_ready_starts_nothing(self):
        def prepare():
            raise assistant.EngineNotReady("Set up Acme first." + "x" * 500)

        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.use(argv=("/nonexistent/acme-agent",), prepare=prepare)
            got = self.until("ended")
        self.assert_ended(got, "not_ready", ("Set up Acme first." + "x" * 500)[:300])
        self.assertEqual(self.made, [])
        self.assertEqual(err.getvalue(), "")

    def test_prepare_failing_any_other_way(self):
        def prepare():
            raise KeyError("a secret path")

        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.use(prepare=prepare)
            got = self.until("ended")
        self.assert_ended(got, "failed", "The assistant could not be started. Is Fake X installed on this computer?")
        self.assertEqual(err.getvalue(), "assistant x: KeyError while getting ready\n")
        self.assertEqual(self.made, [])
        self.assertEqual(self.received("plain"), [])

    def test_turned_off_during_prepare_starts_nothing(self):
        entered, release = threading.Event(), threading.Event()

        def prepare():
            entered.set()
            release.wait(20)
            raise assistant.EngineNotReady("too late to matter")

        for step in (prepare, lambda: (entered.set(), release.wait(20))):
            entered.clear()
            release.clear()
            self.use(prepare=step)
            self.assertTrue(entered.wait(10))
            stopper = threading.Thread(target=self.post, args=("/stop",))
            stopper.start()
            time.sleep(0.3)
            release.set()
            stopper.join(15)
            self.assert_ended(self.until("ended"), "stopped", "The assistant was turned off.")
            self.assertEqual(self.made, [])
            self.assertEqual(self.received("plain"), [])

    def test_check_hears_the_reply_and_the_page_does_not(self):
        heard = []
        self.use("stream", check=lambda ask, info: heard.append((ask("Which tools?"), info)))
        self.assertEqual(self.until("ready"), [{"n": 1, "type": "ready"}])
        (reply, info), = heard
        self.assertEqual(reply, ("Acme Widgets.", "end_turn"))
        self.assertEqual(info, {"sessionId": "acme-session-1"})  # leak-scan: allow (ACP field name)
        self.assertEqual([m["params"]["prompt"][0]["text"] for m in self.received("stream")
                          if m.get("method") == "session/prompt"], ["Which tools?"])

    def test_a_long_reply_to_check_is_cut(self):
        heard = []
        with mock.patch.object(assistant, "CHECK_KEEP", 7):
            self.use("stream", check=lambda ask, info: heard.append(ask("Q")))
            self.until("ready")
        self.assertEqual(heard, [("Acme Wi", "end_turn")])

    def test_a_permission_request_during_check_is_refused_and_not_shown(self):
        self.use("permission", check=lambda ask, info: ask("Q"))
        self.assertEqual(self.until("ready"), [{"n": 1, "type": "ready"}])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.logs["permission"]), "canary")))

    def test_check_not_ready_shuts_the_agent_down(self):
        def check(ask, info):
            ask("Q")
            raise assistant.EngineNotReady("Acme offered too much.")

        self.use("stream", check=check)
        got = self.until("ended")
        self.assertEqual([e["type"] for e in got], ["ended"])
        self.assert_ended(got, "not_ready", "Acme offered too much.")

    def test_check_failing_any_other_way(self):
        def check(ask, info):
            raise OSError("a secret path")

        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.use(check=check)
            got = self.until("ended")
        self.assert_ended(got, "failed", "The assistant could not be started. Is Fake X installed on this computer?")
        self.assertEqual(err.getvalue(), "assistant x: OSError while getting ready\n")

    def test_an_agent_that_dies_during_check_is_said_to_have_died(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.use("crash", check=lambda ask, info: ask("Q"))
            got = self.until("ended")
        self.assert_ended(got, "exited", "The assistant stopped unexpectedly.")
        self.assertNotIn("while getting ready", err.getvalue())

    def test_an_agent_that_goes_quiet_during_check_is_said_to_have_stalled(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.use("stall_ignore", check=lambda ask, info: ask("Q"),
                     bridge_options={"stall_timeout": 1.0, "cancel_grace": 1.0})
            got = self.until("ended")
        self.assert_ended(got, "stalled", "The assistant stopped responding, so it was shut down.")

    def test_turned_off_during_check(self):
        entered = threading.Event()

        def check(ask, info):
            entered.set()
            ask("Q")

        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.use("wait_cancel", check=check)
            self.assertTrue(entered.wait(10))
            self.post("/stop")
            got = self.until("ended")
        self.assert_ended(got, "stopped", "The assistant was turned off.")
        self.assertEqual([e["type"] for e in got], ["ended"])
        self.assertEqual(err.getvalue(), "")

    def test_tool_words_rewrite_titles(self):
        self.use("stream", tool_words=lambda title: "searched \ud800" + "y" * 300)
        self.until("ready")
        self.ask()
        got = self.until("done", after=1)
        call, = [e for e in got if e["type"] == "tool_call"]
        self.assertEqual(call["title"], ("searched ?" + "y" * 300)[:200])
        update, = [e for e in got if e["type"] == "tool_update"]
        self.assertIsNone(update["title"])

    def test_tool_words_that_fail_say_a_tool(self):
        def broken(title):
            raise KeyError(title)

        for words in (broken, lambda title: 7):
            with self.subTest(words=words):
                self.use("permission", tool_words=words)
                self.until("ready")
                self.ask()
                refused, = [e for e in self.until("done", after=1) if e["type"] == "refused"]
                self.assertEqual(refused["title"], "a tool")
                self.post("/stop")

    def test_tool_words_apply_to_what_was_allowed(self):
        self.use("permission", permission_policy=lambda request: True, tool_words=lambda title: "a step")
        self.until("ready")
        self.ask()
        allowed, = [e for e in self.until("done", after=1) if e["type"] == "allowed"]
        self.assertEqual(allowed["title"], "a step")

    def test_the_engines_bridge_options_come_first(self):
        began = time.monotonic()
        with contextlib.redirect_stderr(io.StringIO()):
            self.use("no_init", assistant_options={"request_timeout": 60.0},
                     bridge_options={"request_timeout": 0.5})
            got = self.until("ended")
        self.assertEqual(got[-1]["reason"], "stalled")
        self.assertLess(time.monotonic() - began, 15)


class Says(Base):
    """An engine whose answer is chosen by the test."""

    def use(self, scenario="say", say="", fake=PANEL_FAKE, check=None, **options):
        """An assistant with one engine, "x", whose answer is `say`. Checking is as shipped unless
        `reply_check` is given."""
        folder = os.path.join(self.tmp, "say")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "say.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(say)
        self.logs.setdefault(scenario, os.path.join(folder, scenario + ".jsonl"))
        engine = assistant.Engine("x", "Fake X", PROVIDER, (sys.executable, "-u", fake, scenario, self.logs[scenario]),
                                  env=dict(os.environ, FAKE_AGENT_SAY=path), check=check)
        self.app.assistant = assistant.Assistant([engine], bridge_options=dict(self.bridge_options), **options)
        self.begin(engine)

    def begin(self, engine):
        self.post("/start", {"engine": engine.id, "agreed": engine.notice_id()})
        self.until("ready")

    def answered(self, kind="checked", after=1):
        self.ask()
        return self.until(kind, after=after)

    def assert_nothing_follows(self, events):
        self.assertEqual(self.events(events[-1]["n"], 1)["events"], [])

    def slow(self, hold=10.0, result=None):
        """A check or lookup that waits until released, or for `hold` seconds."""
        entered, release = threading.Event(), threading.Event()

        def check(case, text, *stopped):  # a lookup is also handed a way to ask whether to stop
            entered.set()
            release.wait(hold)
            return result or self.PASSED

        return check, entered, release


class TestReplyChecks(Says):
    """After an answer, its quotations are checked against the case's documents.

    How it could fail: an invented quotation gets no warning; the check runs on an answer the person
    stopped, or on the engine's own question before anyone asked anything; a check that breaks or
    takes long ends the conversation, loses a question, or keeps it from being turned off; the
    notice still says nothing is checked, or says more than is."""

    EXACT = 'The deputy said he "never saw the warrant before the arrest" (Doc. 16 at 2). '
    INVENTED = 'He also "forged the warrant himself" (Doc. 16 at 2). '
    PASSED = {"state": "ok", "exact": 1, "problems": 0, "unchecked": 0, "items": [], "more": 0, "cut": False}

    def test_an_invented_quotation_is_reported(self):
        build_case(self.alpha)
        self.use(say=self.EXACT + self.INVENTED)
        got = self.answered()
        done, checked = got[-2:]
        self.assertEqual((done["type"], done["checking"]), ("done", True))
        self.assertEqual((checked["state"], checked["exact"], checked["problems"]), ("problems", 1, 1))
        self.assertEqual([i["quote"] for i in checked["items"]], ["forged the warrant himself"])
        self.assertEqual(self.state(), "ready")

    def test_an_answer_that_quotes_nothing(self):
        build_case(self.alpha)
        self.use(say="The motion is set for hearing.")
        self.assertEqual(self.answered()[-1]["state"], "none")

    def test_a_blank_answer_is_not_checked(self):
        heard = []
        self.use(say="  \n ", reply_check=lambda *a: heard.append(a))
        got = self.answered("done")
        self.assertNotIn("checking", got[-1])
        self.assert_nothing_follows(got)
        self.assertEqual(heard, [])

    def test_the_check_is_given_the_case_and_the_whole_answer(self):
        heard = []
        self.use(say=self.EXACT * 3, reply_check=lambda *a: heard.append(a) or self.PASSED)
        self.answered()
        (case, text), = heard
        self.assertEqual((os.path.realpath(case), text), (os.path.realpath(self.alpha), self.EXACT * 3))

    def test_a_stopped_answer_is_not_checked(self):
        heard = []
        self.use("wait_cancel", fake=FAKE, reply_check=lambda *a: heard.append(a))
        self.ask()
        self.until("text", after=1)
        self.post("/cancel")
        got = self.until("done", after=1)
        self.assertEqual(got[-1]["stop_reason"], "cancelled")
        self.assertNotIn("checking", got[-1])
        self.assert_nothing_follows(got)
        self.assertEqual(heard, [])

    def test_a_check_that_breaks_is_said_and_the_conversation_goes_on(self):
        def broken(case, text):
            raise KeyError("a secret path")

        for check in (broken, lambda case, text: None):  # one that answers nonsense, too
            with self.subTest(check=check):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.use(say="Some words.", reply_check=check)
                    got = self.answered()
                    again = self.answered(after=got[-1]["n"])
                self.assertEqual(got[-1], {"n": got[-1]["n"], "type": "checked", "state": "failed", "exact": 0,
                                           "problems": 0, "unchecked": 0, "items": [], "more": 0, "cut": False})
                self.assertEqual(again[-1]["state"], "failed")
                kind = "KeyError" if check is broken else "TypeError"
                self.assertEqual(err.getvalue(), f"assistant x: {kind} while checking a reply\n" * 2)
                self.post("/stop")

    def test_a_question_asked_while_checking_waits_its_turn(self):
        check, entered, release = self.slow()
        self.use(say="Some words.", reply_check=check)
        first = self.answered("done")
        self.assertTrue(entered.wait(10))
        self.ask("And then?")
        self.assertEqual([e["type"] for e in self.events(first[-1]["n"], 1)["events"]], ["user"])
        release.set()
        got = self.until("done", after=first[-1]["n"])
        kinds = [e["type"] for e in got]
        self.assertEqual((kinds[:2], kinds[-1]), (["user", "checked"], "done"))
        self.assertIn("text", kinds)
        self.until("checked", after=got[-1]["n"])

    def test_turned_off_while_checking(self):
        check, entered, _ = self.slow(1.5)
        self.use(say="Some words.", reply_check=check)
        self.answered("done")
        self.assertTrue(entered.wait(10))
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        events = self.events()["events"]
        self.assertEqual((events[-1]["type"], events[-1]["reason"]), ("ended", "stopped"))
        self.assertNotIn("checked", [e["type"] for e in events])
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])

    def test_turning_off_does_not_wait_for_a_long_check(self):
        """A check reads the documents an answer names, which can take a while with large PDFs."""
        check, entered, release = self.slow(30.0)
        self.addCleanup(release.set)
        self.use(say="Some words.", reply_check=check)
        self.answered("done")
        self.assertTrue(entered.wait(10))
        began = time.monotonic()
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertLess(time.monotonic() - began, 2.0)
        events = self.events()["events"]
        self.assertEqual((events[-1]["type"], events[-1]["reason"]), ("ended", "stopped"))
        self.assertNotIn("checked", [e["type"] for e in events])
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])

    def test_a_check_that_takes_too_long_is_given_up(self):
        check, entered, release = self.slow(30.0)
        self.addCleanup(release.set)
        with mock.patch.object(assistant, "CHECK_SECONDS", 0.5), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.use(say="Some words.", reply_check=check)
            began = time.monotonic()
            got = self.answered()
            self.assertLess(time.monotonic() - began, 10)
            self.assertEqual(got[-1], {"n": got[-1]["n"], "type": "checked", "state": "failed", "exact": 0,
                                       "problems": 0, "unchecked": 0, "items": [], "more": 0, "cut": False})
            self.assertEqual(self.state(), "ready")  # and the conversation goes on
            self.ask("And then?")
            self.assertEqual(self.until("done", after=got[-1]["n"])[-1]["type"], "done")
        self.assertEqual(err.getvalue().splitlines()[0], "assistant x: checking a reply took too long")

    def test_a_check_says_only_what_a_check_may_say(self):
        """What a check returns becomes an event. It cannot name the event, number it or add to it."""
        said = dict(self.PASSED, type="ended", n=99, reason="stopped", message="x", extra="y")
        self.use(say="Some words.", reply_check=lambda case, text: said)
        got = self.answered()
        self.assertEqual(got[-1], dict(self.PASSED, n=got[-1]["n"], type="checked"))
        self.post("/stop")
        self.use(say="Some words.", reply_check=lambda case, text: {"state": "ok"})  # what is missing is filled in
        got = self.answered()
        self.assertEqual(got[-1], dict(self.PASSED, exact=0, n=got[-1]["n"], type="checked"))

    def test_turned_off_while_checking_with_a_question_waiting(self):
        check, entered, _ = self.slow(1.5)
        self.use(say="Some words.", reply_check=check)
        self.answered("done")
        self.assertTrue(entered.wait(10))
        self.ask("And then?")
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertNotIn("checked", [e["type"] for e in self.events()["events"]])
        self.assertEqual(self.app.assistant.live(), 0)

    def test_an_answer_cut_off_for_going_quiet_is_checked(self):
        self.bridge_options = {"stall_timeout": 1.0, "request_timeout": 10.0, "cancel_grace": 0.5}
        self.use("stall_honour", fake=FAKE, reply_check=lambda case, text: self.PASSED)
        got = self.answered()
        self.assertEqual([(e["stop_reason"], e["checking"]) for e in got if e["type"] == "done"], [("stalled", True)])

    def test_checking_turned_off_altogether(self):
        self.use(say=self.INVENTED, reply_check=None, cite_check=None)
        got = self.answered("done")
        self.assertNotIn("checking", got[-1])
        self.assert_nothing_follows(got)

    def test_the_engines_own_question_is_not_checked(self):
        heard = []
        self.use(say="Some words.", check=lambda ask, info: ask("Which tools?"),
                 reply_check=lambda case, text: heard.append(text) or self.PASSED)
        self.assertEqual(heard, [])
        self.answered()
        self.assertEqual(heard, ["Some words."])

    def test_what_is_listed_counts_toward_what_is_kept(self):
        items = [{"verdict": "not found", "quote": "q" * 300, "cite": "", "found_on": "", "note": ""}]
        result = dict(self.PASSED, state="problems", items=items)
        with mock.patch.object(assistant, "MAX_KEPT", 200):
            self.use(say="Some words.", reply_check=lambda *a: result, cite_check=None)
            self.answered()
        self.assertEqual([e["type"] for e in self.events()["events"]], ["checked"])

    def test_the_app_checks_answers_as_shipped(self):
        build_case(self.alpha)
        path = os.path.join(self.tmp, "shipped.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.INVENTED)
        engine = assistant.Engine("x", "Fake X", PROVIDER,
                                  (sys.executable, "-u", PANEL_FAKE, "say", os.path.join(self.tmp, "shipped.jsonl")),
                                  env=dict(os.environ, FAKE_AGENT_SAY=path))
        server, app, _ = webui.make(self.ws, OPERATOR, engines=(engine,))
        server.server_close()
        self.app.assistant = app.assistant
        self.begin(engine)
        self.assertEqual(self.answered()[-1]["problems"], 1)

    def test_the_notice_says_what_is_and_is_not_checked(self):
        self.assertIn("After each answer, Matter Kit checks a quotation against your documents when the answer "
                      "names the document it comes from, and looks up the answer's citations.", assistant.NOTICE)
        self.assertIn("so check every quote and citation yourself. It is not a lawyer", assistant.NOTICE)
        self.assertNotIn("does not check citations", assistant.NOTICE)
        self.assertNotIn("not checked against your documents yet", assistant.NOTICE)


class TestCiteLookups(Says):
    """After an answer, its citations are looked up.

    How it could fail: a citation no source has is not flagged; something is sent for an answer that
    cites nothing, was stopped, or was the engine's own question; one check breaking or taking long
    silences the other, ends the conversation or loses a question; turning the assistant off waits
    for a lookup or starts one; what a lookup returns passes for another event."""

    FAILED = {"state": "failed", "found": 0, "problems": 0, "unlooked": 0, "items": [], "more": 0, "notes": [],
              "sent": {}, "cut": False}
    FOUND = {"state": "ok", "found": 1, "problems": 0, "unlooked": 0, "items": [], "more": 0, "notes": [],
             "sent": {"courtlistener": 1, "corpus": 0}, "cut": False}
    QUOTED = {"state": "ok", "exact": 1, "problems": 0, "unchecked": 0, "items": [], "more": 0, "cut": False}

    def sources(self):
        """A saved key, and CourtListener and Corpus standing in. Returns what was sent to them."""
        sent = []
        os.environ["COURTLISTENER_TOKEN"] = TOKEN  # the environment is put back after each test

        def post(url, data, token, timeout=None):
            sent.append(data["text"])
            return cl_answer(data["text"])

        def rpc(adapter, payload):
            if payload["method"] != "initialize":
                sent.append(payload["params"]["arguments"]["query"])
            return fake_rpc(adapter, payload)

        for p in (mock.patch.object(courtlistener_citations, "post_form", post),
                  mock.patch.object(corpus_search.CorpusSearchAdapter, "_rpc", rpc)):
            p.start()
            self.addCleanup(p.stop)
        return sent

    def both(self, **options):
        """One answered question, through the lookup: (done, everything after it)."""
        self.use(say="Some words.", **options)
        got = self.answered("cited")
        at = [e["type"] for e in got].index("done")
        return got[at], got[at + 1:]

    def test_a_found_case_and_a_missing_one(self):
        sent = self.sources()
        self.use(say=REPLY)
        got = self.answered("cited")
        self.assertEqual([e["type"] for e in got][-3:], ["done", "checked", "cited"])
        done, _, cited = got[-3:]
        self.assertEqual((done["checking"], done["citing"]), (True, True))
        self.assertEqual((cited["state"], cited["found"], cited["problems"], cited["unlooked"]), ("problems", 2, 2, 0))
        self.assertEqual(cited["sent"], {"courtlistener": 1, "corpus": 2})
        self.assertEqual(len(sent), 3)
        self.assertEqual(self.state(), "ready")

    def test_an_answer_with_no_citations(self):
        sent = self.sources()
        self.use(say="The motion is set for hearing.")
        cited = self.answered("cited")[-1]
        self.assertEqual((cited["state"], cited["sent"]), ("none", {"courtlistener": 0, "corpus": 0}))
        self.assertEqual(sent, [])

    def test_a_stopped_answer_is_not_looked_up(self):
        heard = []
        self.use("wait_cancel", fake=FAKE, cite_check=lambda *a: heard.append(a))
        self.ask()
        self.until("text", after=1)
        self.post("/cancel")
        got = self.until("done", after=1)
        self.assertEqual(got[-1]["stop_reason"], "cancelled")
        self.assertNotIn("checking", got[-1])
        self.assertNotIn("citing", got[-1])
        self.assert_nothing_follows(got)
        self.assertEqual(heard, [])

    def test_a_blank_answer_is_not_looked_up(self):
        heard = []
        self.use(say="  \n ", cite_check=lambda *a: heard.append(a))
        got = self.answered("done")
        self.assertNotIn("citing", got[-1])
        self.assert_nothing_follows(got)
        self.assertEqual(heard, [])

    def test_the_lookup_is_given_the_case_and_the_whole_answer(self):
        heard = []
        self.use(say="Some words. " * 3, cite_check=lambda case, text, stopped: heard.append((case, text)) or self.FOUND)
        self.answered("cited")
        (case, text), = heard
        self.assertEqual((os.path.realpath(case), text), (os.path.realpath(self.alpha), "Some words. " * 3))

    def test_either_check_can_be_off(self):
        self.use(say="Some words.", cite_check=None)
        got = self.answered()
        done = got[-2]
        self.assertEqual((done["type"], done["checking"]), ("done", True))
        self.assertNotIn("citing", done)
        self.assert_nothing_follows(got)
        self.post("/stop")
        self.use(say="Some words.", reply_check=None)
        got = self.answered("cited")
        done, cited = got[-2:]
        self.assertEqual((done["type"], done["citing"], cited["type"]), ("done", True, "cited"))
        self.assertNotIn("checking", done)
        self.assert_nothing_follows(got)

    def test_a_lookup_that_breaks_is_said_and_the_conversation_goes_on(self):
        def broken(case, text, stopped):
            raise KeyError("a secret path")

        for check in (broken, lambda case, text, stopped: None):  # one that answers nonsense, too
            with self.subTest(check=check):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.use(say="Some words.", cite_check=check)
                    got = self.answered("cited")
                    again = self.answered("cited", after=got[-1]["n"])
                self.assertEqual(got[-1], dict(self.FAILED, n=got[-1]["n"], type="cited"))
                self.assertEqual(again[-1]["state"], "failed")
                kind = "KeyError" if check is broken else "TypeError"
                self.assertEqual(err.getvalue(), f"assistant x: {kind} while looking up citations\n" * 2)
                self.post("/stop")

    def test_one_check_breaking_does_not_stop_the_other(self):
        def broken(case, text, *stopped):
            raise KeyError("a secret path")

        for options, states, words in (
                ({"reply_check": broken, "cite_check": lambda *a: self.FOUND}, ["failed", "ok"], "checking a reply"),
                ({"reply_check": lambda *a: self.QUOTED, "cite_check": broken}, ["ok", "failed"],
                 "looking up citations")):
            with self.subTest(words=words):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    _, after = self.both(**options)
                self.assertEqual([(e["type"], e["state"]) for e in after], list(zip(("checked", "cited"), states)))
                self.assertEqual(err.getvalue(), f"assistant x: KeyError while {words}\n")
                self.post("/stop")

    def test_a_lookup_that_takes_too_long_is_given_up(self):
        lookup, entered, release = self.slow(30.0, self.FOUND)
        self.addCleanup(release.set)
        with mock.patch.object(assistant, "CITE_SECONDS", 0.5), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.use(say="Some words.", cite_check=lookup)
            began = time.monotonic()
            got = self.answered("cited")
            self.assertLess(time.monotonic() - began, 10)
            self.assertEqual(got[-1], dict(self.FAILED, n=got[-1]["n"], type="cited"))
            self.assertEqual(self.state(), "ready")
            self.ask("And then?")
            self.assertEqual(self.until("done", after=got[-1]["n"])[-1]["type"], "done")
        self.assertEqual(err.getvalue().splitlines()[0], "assistant x: looking up citations took too long")

    def test_turning_off_does_not_wait_for_a_lookup(self):
        lookup, entered, release = self.slow(30.0, self.FOUND)
        self.addCleanup(release.set)
        self.use(say="Some words.", cite_check=lookup)
        self.answered()
        self.assertTrue(entered.wait(10))
        began = time.monotonic()
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertLess(time.monotonic() - began, 2.0)
        events = self.events()["events"]
        self.assertEqual((events[-1]["type"], events[-1]["reason"]), ("ended", "stopped"))
        self.assertNotIn("cited", [e["type"] for e in events])
        self.assertEqual(self.app.assistant.live(), 0)
        self.assertEqual([p for p in self.made if os.path.exists(p)], [])

    def told(self):
        """A lookup that keeps what it was handed to ask whether to stop, and waits until released."""
        heard, entered, release = [], threading.Event(), threading.Event()

        def lookup(case, text, stopped):
            heard.append(stopped)
            entered.set()
            release.wait(30.0)
            return self.FOUND

        self.addCleanup(release.set)
        return lookup, heard, entered

    def test_a_lookup_is_told_when_the_assistant_is_turned_off(self):
        """A lookup can be several requests. The ones not yet sent must not go out after "off"."""
        lookup, heard, entered = self.told()
        self.use(say="Some words.", cite_check=lookup)
        self.answered()
        self.assertTrue(entered.wait(10))
        self.assertFalse(heard[0]())
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        self.assertTrue(heard[0]())

    def test_a_lookup_is_told_when_it_was_given_up(self):
        lookup, heard, entered = self.told()
        with mock.patch.object(assistant, "CITE_SECONDS", 0.5), contextlib.redirect_stderr(io.StringIO()):
            self.use(say="Some words.", cite_check=lookup)
            got = self.answered("cited")
        self.assertEqual(got[-1]["state"], "failed")
        self.assertTrue(heard[0]())

    def test_turned_off_during_the_quotation_check_starts_no_lookup(self):
        check, entered, release = self.slow(30.0)
        self.addCleanup(release.set)
        heard = []
        self.use(say="Some words.", reply_check=check, cite_check=lambda *a: heard.append(a) or self.FOUND)
        self.answered("done")
        self.assertTrue(entered.wait(10))
        self.assertEqual(self.post("/stop")["session"]["state"], "ended")
        time.sleep(0.3)
        self.assertEqual(heard, [])
        self.assertEqual(self.events()["events"][-1]["type"], "ended")

    def test_a_question_asked_during_a_lookup_waits_its_turn(self):
        lookup, entered, release = self.slow(10.0, self.FOUND)
        self.use(say="Some words.", cite_check=lookup)
        first = self.answered()
        self.assertTrue(entered.wait(10))
        self.ask("And then?")
        self.assertEqual([e["type"] for e in self.events(first[-1]["n"], 1)["events"]], ["user"])
        release.set()
        got = self.until("done", after=first[-1]["n"])
        self.assertEqual([e["type"] for e in got][:2], ["user", "cited"])
        second = self.until("cited", after=got[-1]["n"])
        self.assertEqual([e["type"] for e in second], ["checked", "cited"])

    def test_a_lookup_says_only_what_a_lookup_may_say(self):
        said = dict(self.FOUND, type="ended", n=99, reason="stopped", message="x", extra="y")
        _, after = self.both(cite_check=lambda case, text, stopped: said)
        self.assertEqual(after[-1], dict(self.FOUND, n=after[-1]["n"], type="cited"))
        self.post("/stop")
        _, after = self.both(cite_check=lambda case, text, stopped: {"state": "ok"})  # what is missing is filled in
        self.assertEqual(after[-1], dict(self.FAILED, state="ok", n=after[-1]["n"], type="cited"))

    def test_the_engines_own_question_is_not_looked_up(self):
        heard = []
        self.use(say="Some words.", check=lambda ask, info: ask("Which tools?"),
                 cite_check=lambda case, text, stopped: heard.append(text) or self.FOUND)
        self.assertEqual(heard, [])
        self.answered("cited")
        self.assertEqual(heard, ["Some words."])

    def test_the_app_looks_answers_up_as_shipped(self):
        sent = self.sources()
        path = os.path.join(self.tmp, "shipped.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(REPLY)
        engine = assistant.Engine("x", "Fake X", PROVIDER,
                                  (sys.executable, "-u", PANEL_FAKE, "say", os.path.join(self.tmp, "shipped.jsonl")),
                                  env=dict(os.environ, FAKE_AGENT_SAY=path))
        server, app, _ = webui.make(self.ws, OPERATOR, engines=(engine,))
        server.server_close()
        self.app.assistant = app.assistant
        self.begin(engine)
        got = self.answered("cited")
        self.assertEqual([e["type"] for e in got][-2:], ["checked", "cited"])
        self.assertEqual(got[-1]["problems"], 2)
        self.assertEqual(len(sent), 3)


class TestEnginesAsAFunction(ServerCase):
    def listed(self):
        status, _, data = self.api("GET", self.case_path(ALPHA, "/assistant"))
        self.assertEqual(status, 200, data)
        return [(e["id"], e["provider"]) for e in data["engines"]]

    def test_the_list_is_read_every_time(self):
        now = []
        self.app.assistant = assistant.Assistant(lambda: list(now))
        self.assertEqual(self.listed(), [])
        first = assistant.Engine("x", "X", "Acme One", ("/nonexistent/x",))
        now[:] = [first, assistant.Engine("x", "X", "Acme Two", ("/nonexistent/x",))]
        self.assertEqual(self.listed(), [("x", "Acme One")])  # a repeated id is dropped
        now[:] = [assistant.Engine("x", "X", "Acme Three", ("/nonexistent/x",))]
        self.assertEqual(self.listed(), [("x", "Acme Three")])
        status, _, _ = self.api("POST", self.case_path(ALPHA, "/assistant/start"),
                                {"engine": "x", "agreed": first.notice_id()})
        self.assertEqual(status, 409)
        self.assertEqual(self.app.assistant.live(), 0)

    def test_a_list_that_cannot_be_read_is_empty(self):
        def broken():
            raise RuntimeError("a secret path")

        self.app.assistant = assistant.Assistant(broken)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.listed(), [])
        self.assertEqual(err.getvalue(),
                         "assistant: the list of assistants could not be read (RuntimeError)\n")

    def test_a_page_load_asks_only_whether_there_is_one(self):
        """GET /session runs on every page load. A list that is costly to read (it asks another
        program who its provider is) may offer a cheap answer to "is there one at all"."""
        listed, asked = [], []

        def costly():
            listed.append(1)
            return [assistant.Engine("x", "X", "Acme One", ("/nonexistent/x",))]

        costly.present = lambda: asked.append(1) or True
        self.app.assistant = assistant.Assistant(costly)
        self.assertIs(self.api("GET", "/session")[2]["assistant"], True)
        self.assertEqual((listed, asked), ([], [1]))
        costly.present = lambda: False
        self.assertIs(self.api("GET", "/session")[2]["assistant"], False)
        self.assertEqual(listed, [])

    def test_whether_there_is_one_without_a_cheap_answer(self):
        now = []
        self.app.assistant = assistant.Assistant(lambda: list(now))
        self.assertIs(self.app.assistant.offered(), False)
        now.append(assistant.Engine("x", "X", "Acme One", ("/nonexistent/x",)))
        self.assertIs(self.app.assistant.offered(), True)
        self.assertIs(assistant.Assistant([now[0]]).offered(), True)
        self.assertIs(assistant.Assistant().offered(), False)

    def test_a_cheap_answer_that_fails_means_none(self):
        def costly():
            return [assistant.Engine("x", "X", "Acme One", ("/nonexistent/x",))]

        def broken():
            raise RuntimeError("a secret path")

        costly.present = broken
        self.app.assistant = assistant.Assistant(costly)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIs(self.app.assistant.offered(), False)
        self.assertEqual(err.getvalue(),
                         "assistant: the list of assistants could not be read (RuntimeError)\n")

    def test_serve_passes_the_engines_on(self):
        self.assertEqual(inspect.signature(webui.serve).parameters["engines"].default, ())
        engine = assistant.Engine("hermes", "Hermes", PROVIDER, ("hermes", "acp"))
        real, apps = webui.make, []

        def make(*args, **kwargs):
            server, app, url = real(*args, **kwargs)
            server.serve_forever = mock.Mock(side_effect=KeyboardInterrupt)
            apps.append(app)
            return server, app, url

        with mock.patch.object(webui, "make", make), contextlib.redirect_stdout(io.StringIO()):
            webui.serve(self.ws, OPERATOR, open_browser=False, engines=(engine,))
        self.assertEqual([e["id"] for e in apps[0].assistant.engines()], ["hermes"])


class TestNoEngines(ServerCase):
    def test_the_routes_answer_and_start_is_refused(self):
        self.assertIs(self.api("GET", "/session")[2]["assistant"], False)
        path = self.case_path(ALPHA, "/assistant")
        self.assertEqual(self.api("GET", path)[2], {"engines": [], "session": None})
        status, _, _ = self.api("POST", path + "/start", {"engine": "hermes", "agreed": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(self.app.assistant.live(), 0)

    def test_make_takes_engines(self):
        engine = assistant.Engine("hermes", "Hermes", PROVIDER, ("hermes", "acp"))
        server, app, _ = webui.make(self.ws, OPERATOR, engines=(engine,))
        server.server_close()
        self.assertEqual([e["id"] for e in app.assistant.engines()], ["hermes"])
        self.app.assistant = app.assistant
        self.assertIs(self.api("GET", "/session")[2]["assistant"], True)

    def test_serve_closes_the_assistant(self):
        seen = {}
        real = webui.make

        def make(*args, **kwargs):
            server, app, url = real(*args, **kwargs)
            server.serve_forever = mock.Mock(side_effect=KeyboardInterrupt)
            seen["close"] = app.assistant.close = mock.Mock()
            return server, app, url

        with mock.patch.object(webui, "make", make), contextlib.redirect_stdout(io.StringIO()):
            webui.serve(self.ws, OPERATOR, open_browser=False)
        seen["close"].assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
