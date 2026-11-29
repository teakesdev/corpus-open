"""Case law lookups for people who don't use a terminal: one switch per case (browser UI or one
command), a key saved outside every case folder, and search + cite lookup over MCP.

RFC 0001 amendment 2026-11-06. Synthetic data only; no request leaves the machine.
Run: python3 -m unittest tests.test_easy_caselaw -v
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from fileio import read_text as _read_text

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matterkit import caselaw, citelookup, consent, credentials, statutelookup, store  # noqa: E402
from webui_helpers import ServerCase  # noqa: E402

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = "0123456789abcdef0123456789abcdef01234567"  # key-shaped, not a real key
NETBLOCK = os.path.join(KIT, "tests", "netblock_sitecustomize")
DRAFT = "Twombly, 550 U.S. 544 (2007), sets the standard.\n"


class IsolatedConfig(unittest.TestCase):
    """A matter in a tempdir, and a settings folder of its own, so no test reads or writes the
    person's real ~/.config/matter-kit or picks up their COURTLISTENER_TOKEN."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "matter")
        self.cfg = os.path.join(self._tmp.name, "config", "matter-kit")
        store.create(self.dir)
        env = mock.patch.dict(os.environ, {"MATTER_KIT_CONFIG": self.cfg})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("COURTLISTENER_TOKEN", None)

    def egress_lines(self):
        try:
            with open(consent.egress_path(self.dir)) as f:
                return f.read().splitlines()
        except OSError:
            return []


class TestKeyStore(IsolatedConfig):
    def test_saved_owner_only_and_outside_the_case(self):
        where = credentials.save_courtlistener_token("  " + KEY + "\n")
        self.assertTrue(where.startswith(self.cfg))
        self.assertFalse(where.startswith(self.dir))
        self.assertEqual(stat.S_IMODE(os.stat(where).st_mode), 0o600)
        self.assertEqual(credentials.courtlistener_token(), KEY)
        self.assertEqual(credentials.courtlistener_token_source(), "settings")

    def test_pasted_header_word_is_dropped(self):
        credentials.save_courtlistener_token("Token " + KEY)
        self.assertEqual(credentials.courtlistener_token(), KEY)

    def test_not_key_shaped_is_refused_and_nothing_saved(self):
        for bad in ("", "hello world", "abc", KEY + "\nsecond line", "x" * 101, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                credentials.save_courtlistener_token(bad)
        self.assertIsNone(credentials.courtlistener_token_source())

    def test_environment_wins_and_forget(self):
        credentials.save_courtlistener_token(KEY)
        with mock.patch.dict(os.environ, {"COURTLISTENER_TOKEN": "f" * 40}):
            self.assertEqual(credentials.courtlistener_token(), "f" * 40)
            self.assertEqual(credentials.courtlistener_token_source(), "environment")
        self.assertTrue(credentials.forget_courtlistener_token())
        self.assertFalse(credentials.forget_courtlistener_token())
        self.assertEqual(credentials.courtlistener_token(), "")


class TestAnyCaller(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        os.makedirs(os.path.join(self.dir, ".matter"))

    def write(self, **over):
        g = {"provider": "p1", "endpoints": ["example.org"], "payload_types": ["query_text"],
             "created_by": "ty", "kind": "human", "authorized_callers": ["*"]}
        g.update(over)
        consent.save_grants(self.dir, [g])

    def test_open_human_grant_authorizes_every_caller(self):
        self.write()
        for caller in ("agent", "agent:claude", "someone-else"):
            consent.authorize(self.dir, "p1", "example.org", "query_text", caller)

    def test_open_grant_still_keeps_its_scope(self):
        self.write()
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, "p1", "example.org", "document_text", "agent")
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, "p1", "evil.example", "query_text", "agent")

    def test_agent_written_open_grant_is_still_inert(self):
        self.write(kind="agent", created_by="agent")
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, "p1", "example.org", "query_text", "agent")
        self.write(created_by="agent")
        del_kind = consent.load_grants(self.dir)[0]
        del del_kind["kind"]
        consent.save_grants(self.dir, [del_kind])
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, "p1", "example.org", "query_text", "agent")

    def test_refusal_says_how_a_person_turns_it_on(self):
        with self.assertRaises(consent.ConsentError) as ctx:
            consent.authorize(self.dir, "p1", "example.org", "query_text", "agent")
        self.assertIn("Turn on", str(ctx.exception))


class TestSwitch(IsolatedConfig):
    def test_on_by_default(self):
        # Search is on by default (2026-11-25), as the two bare-cite checks are (design 2026-11-09).
        self.assertTrue(caselaw.search_on(self.dir))
        self.assertTrue(caselaw.state(self.dir)["on"])
        self.assertTrue(caselaw.cite_check_on(self.dir))
        self.assertIn("Case law search: on (the default)", caselaw.describe(self.dir))

    def test_turn_on_writes_both_grants_with_liberal_limits(self):
        caselaw.turn_on(self.dir, "ty", "web-ui")
        grants = {g["provider"]: g for g in consent.load_grants(self.dir)}
        self.assertEqual(set(grants), {caselaw.SEARCH_PROVIDER, citelookup.PROVIDER})
        self.assertEqual(grants[caselaw.SEARCH_PROVIDER]["daily_budget"], 500)
        self.assertEqual(grants[citelookup.PROVIDER]["daily_budget"], 100)
        for g in grants.values():
            self.assertEqual((g["kind"], g["created_by"], g["activated_via"]), ("human", "ty", "web-ui"))
            self.assertEqual(g["authorized_callers"], ["*"])
            self.assertNotIn("expires", g)
        self.assertTrue(caselaw.state(self.dir)["on"])
        consent.authorize(self.dir, citelookup.PROVIDER, citelookup.ENDPOINT, "citation_strings", "agent")

    def test_turning_on_twice_leaves_one_grant_each(self):
        consent.stage_proposal(self.dir, citelookup.PROVIDER, [citelookup.ENDPOINT], ["citation_strings"], "agent")
        caselaw.turn_on(self.dir, "ty", "tty")
        caselaw.turn_on(self.dir, "ty", "web-ui")
        self.assertEqual(len(consent.load_grants(self.dir)), 2)

    def test_turn_off(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        consent.save_grants(self.dir, consent.load_grants(self.dir) + [{"provider": "other", "kind": "human"}])
        self.assertEqual(caselaw.turn_off(self.dir), 2)
        self.assertFalse(caselaw.state(self.dir)["on"])
        self.assertFalse(caselaw.cite_check_on(self.dir))  # off sticks: a declined record, not just no grant
        self.assertFalse(caselaw.search_on(self.dir))
        self.assertEqual([(g["provider"], g["kind"]) for g in consent.load_grants(self.dir)],
                         [("other", "human"), (caselaw.SEARCH_PROVIDER, consent.DECLINED),
                          (citelookup.PROVIDER, consent.DECLINED)])

    def test_not_a_case_folder(self):
        with self.assertRaises(ValueError):
            caselaw.turn_on(os.path.join(self._tmp.name, "nowhere"), "ty", "tty")

    def test_state_never_holds_the_key(self):
        credentials.save_courtlistener_token(KEY)
        caselaw.turn_on(self.dir, "ty", "tty")
        st = caselaw.state(self.dir)
        self.assertEqual(st["key"], "settings")
        self.assertNotIn(KEY, json.dumps(st) + caselaw.describe(self.dir))


class TestLookupsInProcess(IsolatedConfig):
    def test_search_uses_the_saved_key(self):
        from matterkit.adapters import courtlistener as cl
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)
        seen = {}

        def fake_get_json(url, auth_mode="anonymous", token=""):
            seen.update(auth_mode=auth_mode, token=token)
            return {"results": [{"caseName": "Bell Atl. Corp. v. Twombly", "citation": ["550 U.S. 544"],
                                 "absolute_url": "/opinion/1/x/", "cluster_id": 1, "dateFiled": "2007-05-21"}]}
        with mock.patch.object(cl, "get_json", fake_get_json):
            rows = caselaw.search(self.dir, "agent", "plausibility pleading", limit=3)
        self.assertEqual(seen, {"auth_mode": "authenticated", "token": KEY})
        self.assertEqual(rows[0].citation, "550 U.S. 544")
        self.assertEqual(len(self.egress_lines()), 1)
        self.assertNotIn(KEY, "".join(self.egress_lines()))

    def test_search_without_a_key_sends_nothing(self):
        # CourtListener's search answers 401 to requests without a key (seen 2026-11-06), so
        # asking without one would only spend a request and log egress for nothing.
        from matterkit.adapters import courtlistener as cl
        caselaw.turn_on(self.dir, "ty", "tty")
        with mock.patch.object(cl, "get_json") as g:
            with self.assertRaises(consent.ConsentError) as ctx:
                caselaw.search(self.dir, "agent", "q")
        g.assert_not_called()
        self.assertIn("free CourtListener key", str(ctx.exception))
        self.assertIn("Case law lookups panel", str(ctx.exception))
        self.assertEqual(self.egress_lines(), [])

    def test_cli_search_on_auto_without_a_key_sends_nothing(self):
        # `matter.py search` defaults to --auth auto. With no key, auto used to fall back to
        # anonymous: log egress, then send a request CourtListener refuses with 401.
        from matterkit import search as S
        from matterkit.adapters import courtlistener as cl
        caselaw.turn_on(self.dir, "ty", "tty")
        with mock.patch.object(cl, "get_json") as g:
            with self.assertRaises(consent.ConsentError) as ctx:
                S.manual_search(self.dir, "cli", "q", auth_mode="auto")
        g.assert_not_called()
        self.assertIn("free CourtListener key", str(ctx.exception))
        self.assertIn("--auth anonymous", str(ctx.exception))
        self.assertEqual(self.egress_lines(), [])

    def test_cli_search_on_auto_with_lookups_off_says_turn_on(self):
        from matterkit import search as S
        caselaw.turn_off(self.dir)
        with self.assertRaises(consent.ConsentError) as ctx:
            S.manual_search(self.dir, "cli", "q", auth_mode="auto")
        self.assertNotIn("free CourtListener key", str(ctx.exception))
        self.assertIn("courtlistener on", str(ctx.exception))
        self.assertEqual(self.egress_lines(), [])

    def test_explicit_anonymous_is_still_sent(self):
        from matterkit import search as S
        from matterkit.adapters import courtlistener as cl
        caselaw.turn_on(self.dir, "ty", "tty")
        with mock.patch.object(cl, "get_json", return_value={"results": []}) as g:
            S.manual_search(self.dir, "cli", "q", auth_mode="anonymous")
        self.assertEqual(g.call_args.kwargs["auth_mode"], "anonymous")

    def test_saved_search_still_answers_without_a_key(self):
        from matterkit.adapters import courtlistener as cl
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)
        with mock.patch.object(cl, "get_json", return_value={"results": [
                {"caseName": "A v. B", "citation": ["1 U.S. 1"], "absolute_url": "/o/1/", "cluster_id": 1}]}):
            caselaw.search(self.dir, "agent", "q")
        credentials.forget_courtlistener_token()
        with mock.patch.object(cl, "get_json") as g:
            rows = caselaw.search(self.dir, "agent", "q")
        g.assert_not_called()
        self.assertEqual(rows[0].citation, "1 U.S. 1")

    def test_status_says_search_needs_the_key(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        text = caselaw.describe(self.dir)
        self.assertIn("Search and cite checking both need one", text)
        self.assertNotIn("works without", text)

    def test_cite_lookup_uses_the_saved_key(self):
        from matterkit.adapters import courtlistener_citations as cc
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)
        path = os.path.join(self.dir, "draft.md")
        with open(path, "w") as f:
            f.write(DRAFT)
        answer = [{"citation": "550 U.S. 544", "normalized_citations": ["550 U.S. 544"], "start_index": 9,
                   "end_index": 21, "status": 200,
                   "clusters": [{"case_name": "Bell Atlantic Corp. v. Twombly", "absolute_url": "/opinion/1/x/"}]}]
        with mock.patch.object(cc, "post_form", return_value=answer) as post:
            report = caselaw.lookup_draft(self.dir, path, "agent")
        self.assertEqual(post.call_args.args[2], KEY)
        self.assertEqual(post.call_args.args[1], {"text": "550 U.S. 544"})
        self.assertEqual(report.sent, 1)

    def test_cite_lookup_without_a_key_sends_nothing(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        path = os.path.join(self.dir, "draft.md")
        with open(path, "w") as f:
            f.write(DRAFT)
        with self.assertRaises(consent.ConsentError) as ctx:
            caselaw.lookup_draft(self.dir, path, "agent")
        self.assertIn("Case law lookups panel", str(ctx.exception))
        self.assertEqual(self.egress_lines(), [])


class TestMcp(IsolatedConfig):
    """The real server in a child with sockets denied: refusals send nothing, and say how to turn on."""

    def mcp(self, *calls):
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}]
        for i, (name, args) in enumerate(calls, 1):
            msgs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
        msgs.append({"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
        env = dict(os.environ, MATTER_DIR=self.dir, PYTHONPATH=NETBLOCK, MATTER_KIT_CONFIG=self.cfg)
        env.pop("COURTLISTENER_TOKEN", None)
        r = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input="\n".join(map(json.dumps, msgs)) + "\n",
                           capture_output=True, text=True, env=env, cwd=self._tmp.name, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}

    def text(self, out, i):
        return out[i]["result"]["content"][0]["text"]

    def test_tools_listed_and_none_can_turn_lookups_on(self):
        out = self.mcp()
        names = [t["name"] for t in out[99]["result"]["tools"]]
        for name in ("matter.search", "matter.cite_lookup", "matter.caselaw_status"):
            self.assertIn(name, names)
        for name in names:
            self.assertNotRegex(name, r"consent|activate|turn_on|grant|caselaw_set|key")

    def test_off_replies_explain_and_send_nothing(self):
        caselaw.turn_off(self.dir)  # search and case cites are on by default: a person turned them off
        with open(os.path.join(self.dir, "draft.md"), "w") as f:
            f.write(DRAFT)
        out = self.mcp(("matter.caselaw_status", {}), ("matter.search", {"query": "docket control"}),
                       ("matter.cite_lookup", {"path": "draft.md"}))
        for i in (1, 2, 3):
            with self.subTest(call=i):
                self.assertFalse(out[i]["result"].get("isError"), out[i])
                self.assertIn("Turn on", self.text(out, i))
                self.assertIn("matter.py courtlistener on", self.text(out, i))
        self.assertIn("Nothing was sent", self.text(out, 2))
        self.assertIn("Nothing was sent", self.text(out, 3))
        # Nothing was sent and nothing was written: off stays off.
        self.assertEqual(self.egress_lines(), [])
        self.assertEqual(sorted((g["provider"], g["kind"]) for g in consent.load_grants(self.dir)),
                         sorted([(citelookup.PROVIDER, consent.DECLINED), (caselaw.SEARCH_PROVIDER, consent.DECLINED)]))

    def test_never_chosen_search_without_a_key_asks_for_the_key(self):
        out = self.mcp(("matter.caselaw_status", {}), ("matter.search", {"query": "docket control"}))
        self.assertIn("Case law search: on (the default)", self.text(out, 1))
        self.assertIn("Nothing was sent", self.text(out, 2))
        self.assertIn("free CourtListener key", self.text(out, 2))
        # The never-chosen case got its search default (and a note saying so, which is not a request).
        self.assertEqual([json.loads(ln).get("event") for ln in self.egress_lines()], ["case-default-written"])
        self.assertEqual([(g["provider"], g["kind"]) for g in consent.load_grants(self.dir)],
                         [(caselaw.SEARCH_PROVIDER, consent.DEFAULT)])

    def test_on_without_key_cite_lookup_asks_for_the_key(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        with open(os.path.join(self.dir, "draft.md"), "w") as f:
            f.write(DRAFT)
        out = self.mcp(("matter.caselaw_status", {}), ("matter.cite_lookup", {"path": "draft.md"}))
        self.assertIn("are on", self.text(out, 1))
        self.assertIn("key: not set", self.text(out, 1))
        self.assertIn("Nothing was sent", self.text(out, 2))
        self.assertIn("CourtListener key", self.text(out, 2))
        self.assertEqual(self.egress_lines(), [])

    def test_on_without_key_search_asks_for_the_key(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        out = self.mcp(("matter.search", {"query": "docket control"}))
        self.assertFalse(out[1]["result"].get("isError"), out[1])
        self.assertIn("Nothing was sent", self.text(out, 1))
        self.assertIn("free CourtListener key", self.text(out, 1))
        self.assertEqual(self.egress_lines(), [])

    def test_cite_lookup_refuses_a_path_outside_the_matter(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        out = self.mcp(("matter.cite_lookup", {"path": "../outside.md"}), ("matter.search", {"query": " "}))
        self.assertTrue(out[1]["result"].get("isError"))
        self.assertTrue(out[2]["result"].get("isError"))


class TestCli(IsolatedConfig):
    def cli(self, *args):
        env = dict(os.environ, MATTER_KIT_CONFIG=self.cfg)
        env.pop("COURTLISTENER_TOKEN", None)
        return subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), "courtlistener", *args],
                              capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                              start_new_session=True, timeout=60)  # no controlling terminal

    def test_on_needs_a_person_at_a_terminal(self):
        caselaw.turn_off(self.dir)
        r = self.cli("on", self.dir)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("TTY", r.stderr)
        self.assertFalse(caselaw.search_on(self.dir))

    def test_status_and_off(self):
        self.assertIn("off", self.cli("status", self.dir).stdout)
        caselaw.turn_on(self.dir, "ty", "tty")
        self.assertIn("are on", self.cli("status", self.dir).stdout)
        r = self.cli("off", self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(caselaw.search_on(self.dir))
        self.assertFalse(caselaw.cite_check_on(self.dir))

    def test_not_a_case_folder(self):
        r = self.cli("status", self._tmp.name)
        self.assertIn("not a case folder", r.stderr)


class TestBrowserSwitch(ServerCase):
    def setUp(self):
        super().setUp()
        self.cfg = os.path.join(self.tmp, "config")
        env = mock.patch.dict(os.environ, {"MATTER_KIT_CONFIG": self.cfg})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("COURTLISTENER_TOKEN", None)

    def test_turn_on_and_off(self):
        path = self.case_path("Alpha v. City", "/caselaw")
        status, _, data = self.api("GET", path)
        self.assertEqual(status, 200)
        self.assertTrue(data["caselaw"]["on"])  # on by default, search too
        self.assertTrue(data["caselaw"]["scopes"]["search"]["by_default"])
        status, _, data = self.api("POST", path, {"on": True})
        self.assertEqual(status, 200)
        self.assertTrue(data["caselaw"]["on"])
        humans = [g for g in consent.load_grants(self.alpha) if g["kind"] == "human"]
        self.assertEqual(sorted(g["provider"] for g in humans), sorted([caselaw.SEARCH_PROVIDER, citelookup.PROVIDER]))
        for g in humans:
            self.assertEqual((g["created_by"], g["activated_via"], g["authorized_callers"]),
                             ("Pat Example", "web-ui", ["*"]))
        self.assertEqual([g for g in consent.load_grants(self.beta) if g["kind"] == "human"], [])  # one case at a time
        status, _, data = self.api("POST", path, {"on": False})
        self.assertFalse(data["caselaw"]["on"])
        self.assertFalse(data["caselaw"]["search_on"])
        # Off: no person's grant is left, search and case cite checking stay off, and the statute default
        # is untouched.
        self.assertEqual(sorted((g["provider"], g["kind"]) for g in consent.load_grants(self.alpha)),
                         sorted([(citelookup.PROVIDER, consent.DECLINED), (caselaw.SEARCH_PROVIDER, consent.DECLINED),
                                 (statutelookup.PROVIDER, consent.DEFAULT)]))

    def test_body_cannot_name_the_issuer_or_send_junk(self):
        path = self.case_path("Alpha v. City", "/caselaw")
        self.assertEqual(self.api("POST", path, {"on": True, "created_by": "someone"})[0], 400)
        self.assertEqual(self.api("POST", path, {"on": "yes"})[0], 400)
        self.assertEqual([g for g in consent.load_grants(self.alpha) if g["kind"] == "human"], [])

    def test_key_saved_never_echoed(self):
        status, _, data = self.api("POST", "/courtlistener-key", {"key": KEY})
        self.assertEqual((status, data), (200, {"key": "settings"}))
        self.assertEqual(credentials.courtlistener_token(), KEY)
        _, _, st = self.api("GET", self.case_path("Alpha v. City", "/caselaw"))
        self.assertNotIn(KEY, json.dumps(st))
        self.assertFalse(any(KEY in _read_text(os.path.join(dp, f), errors="ignore")
                             for dp, _, fs in os.walk(self.ws) for f in fs))
        status, _, data = self.api("POST", "/courtlistener-key", {"key": "not a key"})
        self.assertEqual(status, 400)
        self.assertEqual(self.api("POST", "/courtlistener-key", {"forget": True})[2], {"key": None})

    def test_needs_the_launch_token(self):
        status, _, _ = self.api("POST", self.case_path("Alpha v. City", "/caselaw"), {"on": True}, token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual([g for g in consent.load_grants(self.alpha) if g["kind"] == "human"], [])


if __name__ == "__main__":
    unittest.main()
