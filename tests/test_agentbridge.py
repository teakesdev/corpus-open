"""The agent bridge: matterkit.agentbridge, driven against a scripted fake agent.

The bridge is a safety boundary, so most of these tests are about what it refuses: permission
requests, file and terminal requests, and agents that crash, hang or send junk. The fake agent
(tests/fixtures/fake_acp_agent.py) logs everything the bridge sends. Everything here is invented
("Acme Widgets").
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

from matterkit import agentbridge  # noqa: E402

FAKE = os.path.join(KIT, "tests", "fixtures", "fake_acp_agent.py")


def allow(_request):
    return True


class BridgeBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.log = os.path.join(self.dir, "received.jsonl")
        self.canary = os.path.join(self.dir, "canary")

    def bridge(self, scenario, **options):
        # Generous by default so a loaded machine does not flake; timing tests pass short values.
        options.setdefault("stall_timeout", 10.0)
        options.setdefault("request_timeout", 10.0)
        bridge = agentbridge.AgentBridge([sys.executable, "-u", FAKE, scenario, self.log],
                                         cwd=self.dir, **options)
        self.addCleanup(self.shut, bridge)
        return bridge

    def shut(self, bridge):
        bridge.close()
        self.assert_dead(bridge)

    def assert_dead(self, bridge):
        self.assertFalse(bridge.alive)
        if bridge._proc is not None:
            self.assertIsNotNone(bridge._proc.poll(), "the agent process is still running")

    def session(self, scenario, **options):
        bridge = self.bridge(scenario, **options)
        bridge.start()
        return bridge, bridge.new_session(self.dir)

    def turn(self, scenario, **options):
        bridge, sid = self.session(scenario, **options)
        return bridge, list(bridge.prompt(sid, "What does the Acme Widgets brief say?"))

    def received(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def methods(self):
        return [m.get("method") for m in self.received() if "method" in m]

    def answer_to(self, request_id):
        found = [m for m in self.received() if m.get("id") == request_id and "method" not in m]
        self.assertEqual(len(found), 1, "expected exactly one answer to %r" % request_id)
        return found[0]

    def outcome(self):
        return self.answer_to("perm-1")["result"]["outcome"]

    def read_to_the_end(self, events, limit=5.0):
        """Read a turn until it ends or raises, failing instead of reading for ever."""
        started = time.monotonic()
        for _ in events:
            if time.monotonic() - started > limit:
                self.fail("the turn was never stopped")


class StreamAndShape(BridgeBase):
    # Could fail: events lost, reordered, another session's text shown, an unknown update crashing.
    def test_stream_yields_exactly_the_session_events_in_order(self):
        bridge, events = self.turn("stream")
        self.assertEqual(events, [
            {"type": "text", "text": "Acme "},
            {"type": "text", "text": "Widgets"},
            {"type": "thought", "text": "thinking"},
            {"type": "tool_call", "id": "call-1", "title": "Search the record", "kind": "search",
             "status": "pending"},
            {"type": "tool_update", "id": "call-1", "title": None, "status": "completed"},
            {"type": "text", "text": "."},
            {"type": "done", "stop_reason": "end_turn"},
        ])
        self.assertTrue(bridge.alive)

    # Could fail: the bridge advertises file or terminal access, or slips in another capability.
    def test_initialize_advertises_nothing(self):
        bridge = self.bridge("plain", client_version="9")
        result = bridge.start()
        self.assertEqual(result["agentInfo"]["name"], "fake")
        first = self.received()[0]
        self.assertEqual(first["jsonrpc"], "2.0")
        self.assertEqual(first["method"], "initialize")
        self.assertEqual(first["params"], {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            "clientInfo": {"name": "corpus-open", "version": "9"}})
        self.assertIs(first["params"]["clientCapabilities"]["terminal"], False)

    # Could fail: env sent as a dict, or a relative or malformed request reaching the agent.
    def test_new_session_shape_and_refusals(self):
        bridge = self.bridge("plain")
        bridge.start()
        bad = [("relative/dir", ()), (self.dir, [{"name": "m", "command": "c", "args": "a b"}]),
               (self.dir, [{"name": "m"}]), (self.dir, [{"name": "m", "command": "c", "env": {"A": 1}}]),
               (self.dir, [{"name": "m", "command": "c", "extra": 1}]), (self.dir, "matter"),
               (self.dir, ["matter"])]
        for cwd, servers in bad:
            with self.assertRaises(ValueError):
                bridge.new_session(cwd, servers)
        self.assertEqual(self.methods(), ["initialize"])
        sid = bridge.new_session(self.dir, [{"name": "matter", "command": "python", "args": ["mcp.py"],
                                             "env": {"MATTER_AUTHOR": "Acme Widgets"}}])
        self.assertEqual(sid, "acme-session-1")
        self.assertEqual(self.received()[-1]["params"], {"cwd": self.dir, "mcpServers": [
            {"name": "matter", "command": "python", "args": ["mcp.py"],
             "env": [{"name": "MATTER_AUTHOR", "value": "Acme Widgets"}]}]})

    # Could fail: what the agent said about a new session being lost, shared or made up.
    def test_session_info_is_a_copy_of_what_the_agent_returned(self):
        bridge, sid = self.session("plain")
        info = bridge.session_info(sid)
        self.assertEqual(info, {"sessionId": sid})  # leak-scan: allow (ACP field name)
        info.clear()
        self.assertEqual(bridge.session_info(sid), {"sessionId": sid})  # leak-scan: allow (ACP field name)
        self.assertEqual(bridge.session_info("never-returned"), {})

    # Could fail: a plain string handed to Popen, which on some platforms is a command line.
    def test_argv_must_be_a_list_of_strings_and_nothing_is_spawned(self):
        with mock.patch.object(subprocess, "Popen") as popen:
            for argv in ("hermes acp", [], (), ["hermes", 1], None):
                with self.assertRaises(ValueError):
                    agentbridge.AgentBridge(argv, cwd=self.dir)
            popen.assert_not_called()

    # Could fail: a missing program surfacing as a bare OSError the web server does not expect.
    def test_a_program_that_does_not_exist_is_a_bridge_error(self):
        bridge = agentbridge.AgentBridge([os.path.join(self.dir, "no-such-agent")], cwd=self.dir)
        with self.assertRaises(agentbridge.BridgeError):
            bridge.start()
        bridge.close()

    # Could fail: a banner line breaking the handshake.
    def test_banner_line_is_ignored_and_counted(self):
        bridge = self.bridge("banner")
        bridge.start()
        self.assertEqual(bridge.ignored_lines, 1)

    # Could fail: an agent's error answer treated as success, or losing its code and message.
    def test_error_response_raises_agent_refused(self):
        bridge = self.bridge("refuse_session")
        bridge.start()
        with self.assertRaises(agentbridge.AgentRefused) as caught:
            bridge.new_session(self.dir)
        self.assertEqual((caught.exception.code, caught.exception.message), (-32000, "no sessions for Acme"))


class Permissions(BridgeBase):
    def assert_refused(self, events, title=True):
        self.assertFalse(os.path.exists(self.canary), "the tool ran")
        refused = [e for e in events if e["type"] == "refused"]
        self.assertEqual(len(refused), 1)
        self.assertEqual(refused[0]["what"], "permission")
        if title:
            self.assertEqual((refused[0]["id"], refused[0]["kind"]), ("call-1", "execute"))
            self.assertIn(self.canary, refused[0]["title"])
        self.assertNotIn("allowed", [e["type"] for e in events])
        self.assertEqual(events[-1]["type"], "done")

    # Could fail: the default policy saying yes.
    def test_refused_by_default(self):
        _, events = self.turn("permission")
        self.assertEqual(self.outcome(), {"outcome": "selected", "optionId": "ro"})
        self.assert_refused(events)
        self.assertIs(agentbridge.refuse_all({}), False)

    # Could fail: picking allow_always (listed first), which would silence later requests.
    def test_allowed_by_policy_uses_allow_once_only(self):
        seen = []
        _, events = self.turn("permission", permission_policy=lambda r: seen.append(r) or True)
        self.assertEqual(self.outcome(), {"outcome": "selected", "optionId": "ao"})
        self.assertTrue(os.path.exists(self.canary))
        self.assertEqual(seen[0]["toolCall"]["toolCallId"], "call-1")
        self.assertEqual(events[0], {"type": "allowed", "title": "touch " + self.canary,
                                     "kind": "execute", "id": "call-1"})
        self.assertEqual(events[-1], {"type": "done", "stop_reason": "end_turn"})

    # Could fail: a crashing policy letting the request through or breaking the turn.
    def test_policy_that_raises_refuses(self):
        def broken(_request):
            raise RuntimeError("policy bug")
        _, events = self.turn("permission", permission_policy=broken)
        self.assertEqual(self.outcome()["optionId"], "ro")
        self.assert_refused(events)

    # Could fail: a truthiness check instead of `is True`.
    def test_truthy_but_not_true_refuses(self):
        for value in (1, "yes"):
            with self.subTest(value=value):
                if os.path.exists(self.log):
                    os.remove(self.log)
                _, events = self.turn("permission", permission_policy=lambda r, v=value: v)
                self.assertEqual(self.outcome()["optionId"], "ro")
                self.assert_refused(events)

    # Could fail: falling back to an allow option when the agent offers no way to say no.
    def test_no_reject_option_cancels_the_outcome_and_the_session(self):
        _, events = self.turn("permission_no_reject")
        self.assertEqual(self.outcome(), {"outcome": "cancelled"})
        self.assertIn("session/cancel", self.methods())
        self.assert_refused(events)

    # Could fail: choosing allow_always because nothing else allows.
    def test_only_allow_always_is_refused_even_when_policy_allows(self):
        _, events = self.turn("permission_only_always", permission_policy=allow)
        self.assertEqual(self.outcome(), {"outcome": "selected", "optionId": "ro"})
        self.assert_refused(events)

    # Could fail: only reject_once being recognised as a refusal.
    def test_reject_always_is_used_when_there_is_no_reject_once(self):
        _, events = self.turn("permission_reject_always")
        self.assertEqual(self.outcome(), {"outcome": "selected", "optionId": "ra"})
        self.assert_refused(events)

    # Could fail: a malformed request crashing the bridge or being waved through.
    def test_malformed_request_is_cancelled(self):
        for scenario in ("permission_malformed", "permission_duplicate"):
            with self.subTest(scenario=scenario):
                if os.path.exists(self.log):
                    os.remove(self.log)
                _, events = self.turn(scenario, permission_policy=allow)
                self.assertEqual(self.outcome(), {"outcome": "cancelled"})
                self.assertIn("session/cancel", self.methods())
                self.assert_refused(events, title=False)

    # Could fail: a request for a session that is not being prompted reaching the policy.
    def test_request_for_another_session_never_reaches_the_policy(self):
        asked = []
        _, events = self.turn("permission_other_session",
                              permission_policy=lambda r: asked.append(r) or True)
        self.assertEqual(asked, [])
        self.assertEqual(self.outcome(), {"outcome": "cancelled"})
        self.assertFalse(os.path.exists(self.canary))

    # Could fail: a tool being allowed after the person pressed stop.
    def test_request_after_cancel_is_cancelled(self):
        bridge, sid = self.session("permission_after_cancel", permission_policy=allow)
        events = []
        for event in bridge.prompt(sid, "go"):
            events.append(event)
            if event["type"] == "text":
                bridge.cancel(sid)
        self.assertEqual(self.outcome(), {"outcome": "cancelled"})
        self.assertFalse(os.path.exists(self.canary))
        self.assertEqual(events[-1], {"type": "done", "stop_reason": "cancelled"})

    # Could fail: the bridge serving file or terminal requests, or answering them as if it had.
    def test_file_and_terminal_requests_get_method_not_found(self):
        _, events = self.turn("unsupported", permission_policy=allow)
        for request_id in (500, 501):
            answer = self.answer_to(request_id)
            self.assertNotIn("result", answer)
            self.assertEqual(answer["error"], {"code": -32601, "message": "Method not found"})
        self.assertFalse(os.path.exists(self.canary))
        self.assertEqual(events, [
            {"type": "refused", "what": "method", "method": "fs/write_text_file"},
            {"type": "refused", "what": "method", "method": "terminal/create"},
            {"type": "done", "stop_reason": "end_turn"}])


class Failures(BridgeBase):
    # Could fail: a dead agent hanging the caller, or the output before the crash being dropped.
    def test_crash_yields_what_arrived_then_agent_exited(self):
        bridge, sid = self.session("crash")
        events = []
        with self.assertRaises(agentbridge.AgentExited) as caught:
            for event in bridge.prompt(sid, "go"):
                events.append(event)
        self.assertEqual(events, [{"type": "text", "text": "partial"}])
        self.assertEqual(caught.exception.returncode, 3)
        self.assertIn("boom", caught.exception.stderr_tail)
        self.assertNotIn("boom", str(caught.exception))
        started = time.monotonic()
        with self.assertRaises(agentbridge.AgentExited):
            bridge.new_session(self.dir)
        with self.assertRaises(agentbridge.AgentExited):
            list(bridge.prompt(sid, "again"))
        with self.assertRaises(agentbridge.AgentExited):
            bridge.cancel(sid)
        self.assertLess(time.monotonic() - started, 3.0)
        bridge.close()
        bridge.close()

    # Could fail: a silent agent left running forever.
    def test_stall_with_cancel_ignored_kills_the_agent(self):
        bridge, sid = self.session("stall_ignore", stall_timeout=0.5, cancel_grace=0.5)
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            list(bridge.prompt(sid, "go"))
        self.assertTrue(caught.exception.killed)
        self.assertIn("session/cancel", self.methods())
        self.assert_dead(bridge)
        with self.assertRaises(agentbridge.AgentExited):
            bridge.new_session(self.dir)

    # Could fail: killing an agent that did stop when asked, or leaving the bridge unusable.
    def test_stall_with_cancel_honoured_keeps_the_bridge(self):
        bridge, sid = self.session("stall_honour", stall_timeout=0.7, cancel_grace=5.0)
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            list(bridge.prompt(sid, "go"))
        self.assertFalse(caught.exception.killed)
        self.assertTrue(bridge.alive)
        self.assertEqual(list(bridge.prompt(sid, "again")),
                         [{"type": "text", "text": "back again"}, {"type": "done", "stop_reason": "end_turn"}])

    # Could fail: a blocked write to an agent that stopped reading, which no read timeout would see.
    def test_agent_that_stops_reading_cannot_hang_a_large_prompt(self):
        bridge, sid = self.session("deaf", stall_timeout=0.5, cancel_grace=0.5)
        started = time.monotonic()
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            list(bridge.prompt(sid, "Acme " * 500_000))
        self.assertTrue(caught.exception.killed)
        self.assertLess(time.monotonic() - started, 8.0)
        self.assert_dead(bridge)

    # Could fail: talking on to an agent that speaks a different protocol.
    def test_wrong_protocol_version(self):
        bridge = self.bridge("wrong_version")
        with self.assertRaises(agentbridge.ProtocolError):
            bridge.start()
        self.assert_dead(bridge)

    # Could fail: start() waiting forever.
    def test_no_initialize_answer(self):
        bridge = self.bridge("no_init", request_timeout=0.7)
        started = time.monotonic()
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            bridge.start()
        self.assertTrue(caught.exception.killed)
        self.assertLess(time.monotonic() - started, 6.0)
        self.assert_dead(bridge)

    # Could fail: one enormous line eating memory.
    def test_oversized_line(self):
        bridge, sid = self.session("oversized", max_line=4096)
        with self.assertRaises(agentbridge.ProtocolError):
            list(bridge.prompt(sid, "go"))
        self.assert_dead(bridge)

    # Could fail: a full stderr pipe blocking the agent, or an unbounded buffer.
    def test_chatty_stderr_does_not_deadlock_and_stays_bounded(self):
        bridge, events = self.turn("chatty_stderr")
        self.assertEqual(events[-1], {"type": "done", "stop_reason": "end_turn"})
        bridge.close()
        with self.assertRaises(agentbridge.AgentExited) as caught:
            bridge.new_session(self.dir)
        self.assertLessEqual(len(caught.exception.stderr_tail), 64 * 1024)
        self.assertGreater(len(caught.exception.stderr_tail), 32 * 1024)
        self.assertIn("last words", caught.exception.stderr_tail)


class Concurrency(BridgeBase):
    # Could fail: two turns reading one pipe and taking each other's messages.
    def test_second_prompt_and_session_are_refused_during_a_turn(self):
        bridge, sid = self.session("wait_cancel")
        first = bridge.prompt(sid, "go")
        self.assertEqual(next(first), {"type": "text", "text": "partial"})
        with self.assertRaises(agentbridge.BridgeError):
            next(bridge.prompt(sid, "me too"))
        with self.assertRaises(agentbridge.BridgeError):
            bridge.new_session(self.dir)
        bridge.cancel(sid)
        self.assertEqual(list(first), [{"type": "done", "stop_reason": "cancelled"}])
        bridge.close()
        bridge.close()

    # Could fail: cancel() from the web server's other thread blocking or being lost.
    def test_cancel_from_another_thread(self):
        bridge, sid = self.session("wait_cancel")
        got_text = threading.Event()
        canceller = threading.Thread(target=lambda: got_text.wait(5) and bridge.cancel(sid), daemon=True)
        canceller.start()
        events = []
        for event in bridge.prompt(sid, "go"):
            events.append(event)
            got_text.set()
        canceller.join(5)
        self.assertEqual(events[-1], {"type": "done", "stop_reason": "cancelled"})

    # Could fail: close() from another thread leaving prompt() waiting on a dead pipe.
    def test_close_from_another_thread_ends_the_turn(self):
        bridge, sid = self.session("stall_ignore")
        events = bridge.prompt(sid, "go")
        next(events)
        closer = threading.Timer(0.2, bridge.close)
        closer.start()
        with self.assertRaises(agentbridge.AgentExited):
            list(events)
        closer.join(5)

    # Could fail: a browser that goes away leaving the turn running or the bridge stuck busy.
    def test_abandoned_turn_is_cancelled_and_the_bridge_stays_usable(self):
        bridge, sid = self.session("wait_cancel")
        events = bridge.prompt(sid, "go")
        next(events)
        events.close()
        self.assertEqual(list(bridge.prompt(sid, "again"))[-1],
                         {"type": "done", "stop_reason": "end_turn"})
        self.assertEqual(self.methods().count("session/cancel"), 1)

    # Could fail: "stop" that only asks, so an agent that ignores it goes on using its tools.
    def test_cancel_ignored_by_a_busy_agent_kills_it(self):
        bridge, sid = self.session("carry_on", cancel_grace=0.5)
        events = bridge.prompt(sid, "go")
        next(events)
        bridge.cancel(sid)
        started = time.monotonic()
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            self.read_to_the_end(events)
        self.assertTrue(caught.exception.killed)
        self.assertLess(time.monotonic() - started, 4.0)
        self.assert_dead(bridge)

    # Could fail: a browser that goes away leaving an agent that will not stop running unwatched.
    def test_abandoned_turn_that_will_not_stop_is_killed(self):
        bridge, sid = self.session("carry_on", cancel_grace=0.5)
        events = bridge.prompt(sid, "go")
        next(events)
        events.close()
        self.assert_dead(bridge)
        with self.assertRaises(agentbridge.AgentExited):
            bridge.new_session(self.dir)

    # Could fail: a refusal the agent was given no way to hear being treated as heard.
    def test_no_reject_option_and_an_agent_that_carries_on_is_killed(self):
        bridge, sid = self.session("permission_no_reject_carry_on", cancel_grace=0.5)
        with self.assertRaises(agentbridge.AgentStalled) as caught:
            self.read_to_the_end(bridge.prompt(sid, "go"))
        self.assertTrue(caught.exception.killed)
        self.assertEqual(self.outcome(), {"outcome": "cancelled"})
        self.assertFalse(os.path.exists(self.canary))
        self.assert_dead(bridge)

    # Could fail: the with block leaving the process behind.
    def test_context_manager_closes(self):
        with self.bridge("plain") as bridge:
            bridge.start()
            self.assertTrue(bridge.alive)
        self.assert_dead(bridge)


if __name__ == "__main__":
    unittest.main()
