"""Vaquill case law search: `matter.py search <case> "<words>" --provider vaquill`.

Vaquill (api.vaquill.ai) is a paid API, so the kit treats it as the most guarded lookup it has: its own
grant, off by default and never a case default; a key kept outside every case folder; one request per
search, never retried (a retry could charge twice); every query form Vaquill rejects refused here before
anything is sent; one hash-only egress line per request; a daily cap in the grant; and no path to it for
an agent, over MCP or by a failed CourtListener search.

Every request here goes to a fake opener or a loopback server; nothing leaves the machine and no key is
a real one. All parties, courts and docket numbers are invented.
Run: python3 -m unittest tests.test_vaquill_search -v
"""
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import threading
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matterkit import caselaw, consent, credentials, research_log, saved_lookups  # noqa: E402
from matterkit import search as S  # noqa: E402
from matterkit import vaquill as V  # noqa: E402
from matterkit.adapters import courtlistener as cl  # noqa: E402
from matterkit.adapters import vaquill as vq  # noqa: E402
from test_easy_caselaw import KEY, KIT, NETBLOCK, IsolatedConfig  # noqa: E402

VQ_KEY = "vq_key_SECRETPART9f3kQ7"  # key-shaped, not a real key
URL = "https://api.vaquill.ai/api/v1/us/cases/search"

HIT_RED = {
    "id": "vq-1", "opinionId": "op-1", "title": "Acme Widgets v. Example Corp", "citation": "123 Ex. 456",
    "jurisdiction": "US_FED_EX", "date": "1999-03-02", "url": "https://www.vaquill.ai/case/vq-1",
    "snippet": "A short snippet about immunity.",
    "passages": [{"text": "The court finds that qualified immunity applies and the motion is granted."}],
    "status": {"status": "red", "label": "Overruled in part"},
    "case": {"caseId": "c-1", "court": {"courtId": "US_FED_EX", "name": "Example District Court"},
             "publicationStatus": "Published", "caseName": "Acme Widgets v. Example Corp",
             "docketNumber": "3:99-cv-00001", "decisionDate": "1999-03-02",
             "citations": ["123 Ex. 456", "9 Ex. 2d 10"]},
}
HIT_YELLOW = {
    "id": "vq-2", "title": "Sample Holdings v. Test LLC", "citation": "77 Ex. 12", "jurisdiction": "US_FED_EX",
    "date": "1998-07-15", "snippet": "Another snippet.", "passages": [],
    "status": {"status": "yellow", "label": "Distinguished"},
    "case": {"court": {"name": "Example Northern District"}, "publicationStatus": "Unpublished"},
}
HIT_GREEN = {
    "id": "vq-3", "title": "Demo Partners v. Placeholder Inc", "citation": "5 Ex. 3d 9", "date": "2001-01-01",
    "snippet": "Third snippet.", "status": {"status": "green", "label": "No negative treatment"},
    "case": {"court": {"name": "Example Court"}, "publicationStatus": "Published"},
}
BODY = {"results": [HIT_RED, HIT_YELLOW, HIT_GREEN], "creditsConsumed": 4}


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeOpener:
    """Stands in for vaquill.opener(): records each request, plays back a script of bytes, JSON-able
    bodies or exceptions."""

    def __init__(self, script=()):
        self.script = list(script)
        self.requests = []
        self.timeouts = []

    def open(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        step = self.script.pop(0) if self.script else {"results": [], "creditsConsumed": 4}
        if isinstance(step, BaseException):
            raise step
        return _Resp(step if isinstance(step, bytes) else json.dumps(step).encode())

    @property
    def bodies(self):
        return [json.loads(r.data.decode()) for r in self.requests]


def http_error(code, body=b"", headers=None):
    fp = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    return urllib.error.HTTPError(URL, code, "status", headers or {}, fp)


def run_cli(*argv):
    """Run matter.py's main() in-process; returns (exit code, stdout, stderr)."""
    spec = importlib.util.spec_from_file_location("matter_cli", os.path.join(KIT, "matter.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch.object(sys, "argv", ["matter.py", *argv]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            mod.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            if not isinstance(e.code, int) and e.code is not None:
                err.write(str(e.code))
    return code, out.getvalue(), err.getvalue()


class VaquillCase(IsolatedConfig):
    """A case with a Vaquill grant from the person, and a key saved."""
    grant = True
    key = True

    def setUp(self):
        super().setUp()
        # `matter.py search --caller` defaults to $USER, and the grant below is the person "ty"'s, so
        # the person at the terminal is "ty" too, whoever runs the tests (GitHub's runner is "runner").
        user = mock.patch.dict(os.environ, {"USER": "ty"})
        user.start()
        self.addCleanup(user.stop)
        os.environ.pop("VAQUILL_API_KEY", None)
        user = mock.patch.dict(os.environ, {"USER": "ty"})   # the CLI's default caller must be the grant's issuer
        user.start()
        self.addCleanup(user.stop)
        if self.grant:
            self.turn_on()
        if self.key:
            credentials.save_vaquill_key(VQ_KEY)

    def turn_on(self, callers=(), budget=25):
        return consent.write_human_grant(self.dir, "vaquill", ["api.vaquill.ai"], ["query_text"], "ty", "tty",
                                         daily_budget=budget, authorized_callers=list(callers))

    def ask(self, body=BODY, script=None, query="qualified immunity", limit=5, caller="ty", **kw):
        kw.setdefault("auth_mode", "auto")
        op = FakeOpener(script if script is not None else [body])
        with mock.patch.object(vq, "opener", lambda: op):
            rows = S.manual_search(self.dir, caller, query, provider="vaquill", limit=limit, **kw)
        return rows, op

    def refused(self, exc=Exception, query="qualified immunity", **kw):
        """A search that must be refused locally: nothing sent, no egress line, nothing saved."""
        op = FakeOpener()
        kw.setdefault("auth_mode", "auto")
        kw.setdefault("caller", "ty")
        caller = kw.pop("caller")
        with mock.patch.object(vq, "opener", lambda: op):
            with self.assertRaises(exc) as ctx:
                S.manual_search(self.dir, caller, query, provider="vaquill", **kw)
        self.assertEqual(op.requests, [], "a refused search must send nothing")
        self.assertEqual(self.egress_lines(), [], "a refused search must log no egress")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")))
        return ctx.exception

    def failed(self, step, query="qualified immunity"):
        """One request answered with `step` (an exception or bytes): the RuntimeError it ends in."""
        op = FakeOpener([step])
        with mock.patch.object(vq, "opener", lambda: op):
            with self.assertRaises(RuntimeError) as ctx:
                S.manual_search(self.dir, "ty", query, provider="vaquill", auth_mode="auto")
        self.assertEqual(len(op.requests), 1, "an error is never retried")
        self.assertEqual(len(self.egress_lines()), 1)
        self.assertNotIn("SECRETPART", str(ctx.exception))
        return str(ctx.exception)


class TestConsentOffByDefault(VaquillCase):
    grant = False

    def test_a_case_with_no_choice_is_refused_and_nothing_is_sent_or_logged(self):
        e = self.refused(consent.ConsentError)
        self.assertIn("--scope vaquill", str(e))
        self.assertIn("ACTIVATE", str(e))
        self.assertNotIn("courtlistener on", str(e))  # the CourtListener switch is not the way to turn this on

    def test_vaquill_is_not_a_case_default_and_no_default_grant_is_written(self):
        self.refused(consent.ConsentError)
        self.assertNotIn("vaquill", consent.CASE_DEFAULTS)
        self.assertEqual(
            sorted(consent.CASE_DEFAULTS),
            ["corpus-statute-lookup", "courtlistener-citation-lookup", "courtlistener-free"],
        )
        consent.ensure_defaults(self.dir)
        self.assertEqual(
            sorted(g["provider"] for g in consent.load_grants(self.dir)),
            ["corpus-statute-lookup", "courtlistener-citation-lookup", "courtlistener-free"],
        )

    def test_the_courtlistener_switch_does_not_turn_it_on(self):
        caselaw.turn_on(self.dir, "ty", "tty")
        self.refused(consent.ConsentError)

    def test_an_agents_proposal_is_inert(self):
        consent.stage_proposal(self.dir, "vaquill", ["api.vaquill.ai"], ["query_text"], "agent", daily_budget=25)
        self.refused(consent.ConsentError)

    def test_a_person_can_turn_it_off_again_and_off_stays_off(self):
        self.turn_on()
        consent.write_declined(self.dir, "vaquill", "ty", "cli")
        e = self.refused(consent.ConsentError)
        self.assertIn("turned off", str(e))

    def test_a_search_answered_from_the_case_needs_no_grant_and_no_key(self):
        self.turn_on()
        credentials.save_vaquill_key(VQ_KEY)
        self.ask()
        consent.write_declined(self.dir, "vaquill", "ty", "cli")
        credentials.forget_vaquill_key()
        n = len(self.egress_lines())
        rows, op = self.ask(script=[])
        self.assertEqual(op.requests, [])
        self.assertEqual(len(self.egress_lines()), n)
        self.assertEqual(len(rows), 3)


class TestWhoMayUseIt(VaquillCase):
    def test_the_grant_is_the_issuers_alone_unless_callers_are_named(self):
        self.refused(consent.ConsentError, caller="agent")
        self.turn_on(callers=["agent"])
        rows, op = self.ask(caller="agent")
        self.assertEqual(len(op.requests), 1)

    def test_the_grant_carries_query_text_to_the_vaquill_host_with_a_daily_cap_of_25(self):
        g = [g for g in consent.load_grants(self.dir) if g["provider"] == "vaquill"][0]
        self.assertEqual((g["endpoints"], g["payload_types"], g["daily_budget"], g["kind"]),
                         (["api.vaquill.ai"], ["query_text"], 25, "human"))
        self.assertEqual(V.DAILY_BUDGET, 25)
        self.assertEqual(V.SCOPE, ("vaquill", ["api.vaquill.ai"], ["query_text"], 25))

    def test_the_26th_request_in_a_day_is_refused_before_it_is_sent(self):
        for i in range(25):
            self.ask(query=f"qualified immunity {i}")
        self.assertEqual(len(self.egress_lines()), 25)
        op = FakeOpener()
        with mock.patch.object(vq, "opener", lambda: op):
            with self.assertRaises(consent.ConsentError) as ctx:
                S.manual_search(self.dir, "ty", "qualified immunity 26", provider="vaquill", auth_mode="auto")
        self.assertIn("daily budget (25)", str(ctx.exception))
        self.assertEqual(op.requests, [])
        self.assertEqual(len(self.egress_lines()), 25)


class TestKey(VaquillCase):
    key = False

    def test_no_key_is_refused_and_nothing_is_sent(self):
        e = self.refused(consent.ConsentError)
        self.assertIn("Vaquill key", str(e))
        self.assertIn("vaquill key", str(e))

    def test_a_stored_key_is_owner_only_and_outside_the_case(self):
        where = credentials.save_vaquill_key("  " + VQ_KEY + "\n")
        self.assertTrue(where.startswith(self.cfg))
        self.assertFalse(where.startswith(self.dir))
        self.assertEqual(stat.S_IMODE(os.stat(where).st_mode), 0o600)
        self.assertEqual(credentials.vaquill_key(), VQ_KEY)
        self.assertEqual(credentials.vaquill_key_source(), "settings")

    def test_only_the_vq_key_prefix_is_checked_and_nothing_bad_is_saved(self):
        credentials.save_vaquill_key("vq_key_x")  # nothing else about the key is checked
        for bad in ("", "hello world", "sk-123", "vq_key_", "vq_key_a b", VQ_KEY + "\nsecond", "Bearer " + VQ_KEY,
                    "vq_key_" + "x" * 300, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as ctx:
                credentials.save_vaquill_key(bad)
            self.assertNotIn("SECRETPART", str(ctx.exception))
        self.assertEqual(credentials.vaquill_key(), "vq_key_x")

    def test_the_environment_wins_and_forget_removes_the_stored_one(self):
        credentials.save_vaquill_key(VQ_KEY)
        with mock.patch.dict(os.environ, {"VAQUILL_API_KEY": "vq_key_fromenv"}):
            self.assertEqual(credentials.vaquill_key(), "vq_key_fromenv")
            self.assertEqual(credentials.vaquill_key_source(), "environment")
        self.assertTrue(credentials.forget_vaquill_key())
        self.assertFalse(credentials.forget_vaquill_key())
        self.assertEqual(credentials.vaquill_key(), "")
        self.assertIsNone(credentials.vaquill_key_source())

    def test_a_key_without_the_prefix_in_the_environment_is_refused_without_echoing_it(self):
        with mock.patch.dict(os.environ, {"VAQUILL_API_KEY": "sk-not-a-vaquill-key-SECRETPART"}):
            e = self.refused(consent.ConsentError)
        self.assertIn("vq_key_", str(e))
        self.assertNotIn("SECRETPART", str(e))

    def test_the_environment_key_is_the_one_sent(self):
        credentials.save_vaquill_key(VQ_KEY)
        with mock.patch.dict(os.environ, {"VAQUILL_API_KEY": "vq_key_fromenv"}):
            _, op = self.ask()
        self.assertEqual(op.requests[0].get_header("Authorization"), "Bearer vq_key_fromenv")


class TestLocalRefusals(VaquillCase):
    BAD_QUERIES = {
        "empty": "",
        "blank": "   ",
        "51 words": " ".join(["word"] * 51),
        "1001 chars": "a" * 1001,
        "4 phrases": '"one" "two" "three" "four"',
        "uppercase OR": "qualified OR absolute immunity",
        "uppercase NOT": "immunity NOT absolute",
        "leading minus": "-absolute immunity",
        "minus on a later word": "immunity -absolute",
        "star": "immun*",
        "NEAR/n": "qualified NEAR/3 immunity",
        "near lowercase": "qualified near/3 immunity",
        "w/n": "qualified w/5 immunity",
        "/p": "qualified /p immunity",
        "/s": "qualified /s immunity",
        "unclosed quote": 'the "qualified immunity doctrine',
        "empty quote": 'the "" doctrine',
        "blank quote": 'the " " doctrine',
        "ssn": "plaintiff 123-45-6789 immunity",
        "ssn with spaces": "plaintiff 123 45 6789 immunity",
        "email": "contact jane.doe@example.org immunity",
        "phone": "call 601-555-0123 immunity",
        "phone with parens": "call (601) 555-0123 immunity",
    }
    GOOD_QUERIES = [
        "qualified immunity", '"qualified immunity" "excessive force" "clearly established"',
        "duty or breach", "well-known rule", "a" * 1000, " ".join(["word"] * 50), '"NOT guilty" plea',
        "section 1983 claim", "and/or clause", "17 U.S.C. 107 fair use",
    ]

    def test_each_query_form_vaquill_rejects_is_refused_before_anything_is_sent(self):
        for label, text in self.BAD_QUERIES.items():
            with self.subTest(label):
                e = self.refused(ValueError, query=text)
                self.assertTrue(str(e))

    def test_the_messages_say_which_rule_it_broke(self):
        for text, word in (("immun*", "*"), ("qualified OR absolute", "OR"), (" ".join(["w"] * 51), "50 words"),
                           ('"a" "b" "c" "d"', "3 quoted"), ('x "y', "quote"), ("-x", "-"), ("a" * 1001, "1000"),
                           ("123-45-6789", "Social Security")):
            with self.subTest(text=text[:30]):
                self.assertIn(word, str(self.refused(ValueError, query=text)))

    def test_queries_vaquill_accepts_are_not_refused_here(self):
        for text in self.GOOD_QUERIES:
            with self.subTest(text=text[:40]):
                self.assertEqual(V.validate_query(text), text.strip())

    def test_the_refusal_never_echoes_a_sensitive_looking_query(self):
        for text in ("plaintiff 123-45-6789 immunity", "contact jane.doe@example.org immunity"):
            self.assertNotIn(text.split()[1], str(self.refused(ValueError, query=text)))

    def test_limit_is_1_to_100(self):
        for bad in (0, -1, 101, "5", None, 2.5, True):
            with self.subTest(limit=bad):
                self.refused(ValueError, limit=bad)
        for ok in (1, 100):
            _, op = self.ask(limit=ok, query=f"qualified immunity {ok}")
            self.assertEqual(op.bodies[0]["limit"], ok)

    def test_anonymous_is_refused(self):
        e = self.refused(consent.ConsentError, auth_mode="anonymous")
        self.assertIn("key", str(e))

    def test_dockets_are_refused(self):
        e = self.refused(ValueError, dockets=True)
        self.assertIn("docket", str(e))

    def test_only_vaquill_court_ids_are_accepted_and_nothing_is_guessed_from_courtlistener_ids(self):
        for bad in ("mssd", "mssd,msnd", "US_", "US_a", "us_fed_ca5", "US_FED CA5", "US_FED_CA5;x", "US_" + "A" * 41,
                    "US_FED-CA5", 5, ["US_FED_CA5", 3]):
            with self.subTest(courts=bad):
                self.refused(ValueError, courts=bad)
        self.assertEqual(V.parse_courts("US_FED_CA5, US_FED_CA3 US_FED_CA5"), ("US_FED_CA5", "US_FED_CA3"))
        self.assertEqual(V.parse_courts(["US_FED_CA5"]), ("US_FED_CA5",))
        self.assertEqual(V.parse_courts(None), ())
        self.assertIn("Vaquill", str(self.refused(ValueError, courts="mssd")))

    def test_state_is_two_letters(self):
        for bad in ("M", "MSS", "1A", "M!", 5):
            with self.subTest(state=bad):
                self.refused(ValueError, filters={"state": bad})
        _, op = self.ask(filters={"state": "ms"})
        self.assertEqual(op.bodies[0]["state"], "MS")

    def test_dates_are_real_calendar_days_in_order(self):
        for bad in ({"dateFrom": "2020-13-01"}, {"dateFrom": "20-01-01"}, {"dateTo": "2020-02-30"}, {"dateTo": "yesterday"},
                    {"dateFrom": "2021-01-01", "dateTo": "2020-01-01"}):
            with self.subTest(bad=bad):
                self.refused(ValueError, filters=bad)

    def test_unknown_filters_are_refused(self):
        self.refused(ValueError, filters={"sort": "date"})

    def test_filters_are_refused_for_courtlistener(self):
        op = FakeOpener()
        with mock.patch.object(cl, "opener", lambda: op), self.assertRaises(ValueError):
            S.manual_search(self.dir, "ty", "qualified immunity", filters={"state": "MS"})
        self.assertEqual(op.requests, [])


class TestRequest(VaquillCase):
    def test_one_post_with_the_documented_headers_and_body(self):
        _, op = self.ask()
        self.assertEqual(len(op.requests), 1)
        req = op.requests[0]
        self.assertEqual((req.get_method(), req.full_url), ("POST", URL))
        self.assertEqual(req.get_header("Authorization"), "Bearer " + VQ_KEY)
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertIsNone(req.get_header("Idempotency-key"))  # that would make Vaquill store the answer for 24 hours
        self.assertEqual(op.bodies[0], {"query": "qualified immunity", "limit": 5, "passages": 1})
        self.assertGreater(op.timeouts[0], 0)

    def test_court_state_and_date_filters_go_in_the_body_under_vaquills_names(self):
        self.ask(courts="US_FED_CA5,US_FED_CA3", filters={"state": "ms", "dateFrom": "2000-01-01", "dateTo": "2010-12-31"},
                 limit=40)
        self.assertEqual(self.last_body(), {"query": "qualified immunity", "limit": 40, "passages": 1,
                                            "courtIds": ["US_FED_CA5", "US_FED_CA3"], "state": "MS",
                                            "dateFrom": "2000-01-01", "dateTo": "2010-12-31"})

    def last_body(self):
        return self._last_op.bodies[-1]

    def ask(self, *a, **kw):
        rows, self._last_op = super().ask(*a, **kw)
        return rows, self._last_op

    def test_the_query_is_sent_trimmed_and_the_limit_is_not_changed(self):
        _, op = self.ask(query="  qualified immunity \n", limit=100)
        self.assertEqual(op.bodies[0]["query"], "qualified immunity")
        self.assertEqual(op.bodies[0]["limit"], 100)

    def test_one_hash_only_egress_line_per_request(self):
        self.ask()
        self.ask(query="absolute immunity")
        lines = [json.loads(x) for x in self.egress_lines()]
        self.assertEqual(len(lines), 2)
        r = lines[0]
        self.assertEqual((r["provider"], r["endpoint"], r["payload_type"]), ("vaquill", "api.vaquill.ai", "query_text"))
        self.assertEqual(r["sha256"], hashlib.sha256(b"qualified immunity").hexdigest())
        self.assertNotIn("qualified", json.dumps(lines))
        self.assertNotIn("SECRETPART", "\n".join(self.egress_lines()))

    def test_the_egress_line_is_written_before_the_request_so_an_error_still_counts(self):
        self.failed(http_error(503))
        self.assertEqual(consent._today_usage(self.dir, "vaquill"), 1)


class TestAnswer(VaquillCase):
    def test_the_fields_are_mapped_and_labelled_lookup_only(self):
        rows, op = self.ask()
        self.assertEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual((r.authority_id, r.citation, r.name), ("vaquill:vq-1", "123 Ex. 456", "Acme Widgets v. Example Corp"))
        self.assertEqual(r.jurisdiction, "Example District Court")
        self.assertEqual(r.effective_date, "1999-03-02")
        self.assertIn("qualified immunity applies", r.snippet)  # the passage, which is the matching text
        p = r.provenance
        self.assertEqual(p["provider"], "vaquill")
        self.assertEqual(p["url"], "https://www.vaquill.ai/case/vq-1")
        self.assertEqual((p["citator_status"], p["citator_label"]), ("red", "Overruled in part"))
        self.assertEqual(p["publication_status"], "Published")
        self.assertEqual((p["docket_number"], p["court_id"], p["case_id"], p["opinion_id"]),
                         ("3:99-cv-00001", "US_FED_EX", "c-1", "op-1"))
        self.assertIs(p["verified"], False)
        self.assertIn("Vaquill", p["note"])
        self.assertIn("not source-checked", p["note"])
        self.assertEqual(rows.meta["credits"], 4)
        self.assertFalse(rows.meta.get("saved"))

    def test_the_snippet_is_used_when_there_is_no_passage(self):
        rows, _ = self.ask({"results": [HIT_YELLOW, dict(HIT_RED, passages=None)], "creditsConsumed": 4})
        self.assertEqual(rows[0].snippet, "Another snippet.")
        self.assertEqual(rows[1].snippet, "A short snippet about immunity.")

    def test_the_limit_caps_what_is_kept(self):
        rows, _ = self.ask({"results": [HIT_RED, HIT_YELLOW, HIT_GREEN], "creditsConsumed": 4}, limit=2)
        self.assertEqual(len(rows), 2)

    def test_missing_and_odd_fields_are_tolerated(self):
        odd = [
            {"results": [{}], "creditsConsumed": 4},
            {"results": [{"id": "x"}]},
            {"results": [{"title": "Only A Title"}]},
            {"results": [{"case": "not a dict", "status": "green", "passages": "text", "citation": ["a", "b"]}]},
            {"results": [{"case": {"court": "not a dict", "citations": "x"}, "status": {"status": 7}, "passages": [None, 3]}]},
            {"results": [None, 5, "x", HIT_GREEN]},
            {"results": "nope"},
            {"results": None},
            {},
            {"results": [{"url": "javascript:alert(1)", "id": 4, "date": 20000101}]},
        ]
        for body in odd:
            with self.subTest(body=str(body)[:60]):
                rows, _ = self.ask(body, fresh=True)
                self.assertIsInstance(rows, list)
                for r in rows:
                    self.assertIsInstance(r.citation, str)
                    self.assertIsInstance(r.name, str)
                    self.assertIsInstance(r.snippet, str)
                    self.assertTrue(r.authority_id.startswith("vaquill:"))
                    self.assertFalse((r.provenance.get("url") or "").startswith("javascript"))

    def test_a_citation_list_gives_the_first_and_the_case_name_stands_in_when_there_is_none(self):
        rows, _ = self.ask({"results": [{"id": "a", "citation": ["1 Ex. 1", "2 Ex. 2"]},
                                        {"id": "b", "case": {"caseName": "Only Name v. Other", "citations": ["3 Ex. 3"]}},
                                        {"id": "c", "title": "Titled Case"}]}, fresh=True)
        self.assertEqual([r.citation for r in rows], ["1 Ex. 1", "3 Ex. 3", "Titled Case"])

    def test_credits_are_read_wherever_the_answer_puts_them_and_none_when_it_does_not_say(self):
        for body, want in (({"results": [], "creditsConsumed": 4}, 4), ({"results": [], "meta": {"creditsConsumed": 4}}, 4),
                           ({"results": [], "usage": {"creditsConsumed": 4}}, 4), ({"results": []}, None),
                           ({"results": [], "creditsConsumed": "four"}, None), ({"results": [], "creditsConsumed": True}, None)):
            with self.subTest(body=body):
                rows, _ = self.ask(body, fresh=True)
                self.assertEqual(rows.meta["credits"], want)

    def test_an_empty_page_still_reports_the_credits_charged(self):
        rows, _ = self.ask({"results": [], "creditsConsumed": 4})
        self.assertEqual(list(rows), [])
        self.assertEqual(rows.meta["credits"], 4)


class TestErrors(VaquillCase):
    def test_401_says_the_key_was_refused(self):
        m = self.failed(http_error(401))
        self.assertIn("401", m)
        self.assertIn("key", m)
        self.assertIn("vaquill key", m)

    def test_402_says_credits_are_used_up(self):
        m = self.failed(http_error(402, {"detail": "Insufficient credits"}))
        self.assertIn("402", m)
        self.assertIn("credits", m)
        self.assertIn("Insufficient credits", m)

    def test_403_says_the_key_is_not_allowed(self):
        m = self.failed(http_error(403, {"title": "Forbidden", "detail": "This key cannot search cases."}))
        self.assertIn("403", m)
        self.assertIn("This key cannot search cases.", m)

    def test_422_gives_the_detail_and_says_nothing_was_charged(self):
        m = self.failed(http_error(422, {"type": "about:blank", "title": "Unprocessable", "detail": "query must not start with a minus"}))
        self.assertIn("422", m)
        self.assertIn("query must not start with a minus", m)
        self.assertRegex(m, r"not charged|no credits")

    def test_422_with_a_list_of_problems_is_read_too(self):
        m = self.failed(http_error(422, {"detail": [{"loc": ["body", "limit"], "msg": "ensure this value is at most 100"}]}))
        self.assertIn("ensure this value is at most 100", m)

    def test_429_gives_retry_after_and_is_not_retried(self):
        for code, word in (("rate_limited", "per-minute"), ("daily_cap_exceeded", "daily"), ("quota_exceeded", "quota")):
            with self.subTest(code=code):
                self.setUp()
                m = self.failed(http_error(429, {"code": code, "detail": "slow down"}, {"Retry-After": "17"}))
                self.assertIn("429", m)
                self.assertIn("17", m)
                self.assertIn(word, m)

    def test_429_with_no_code_or_header_still_ends_in_a_sentence(self):
        m = self.failed(http_error(429, b"not json"))
        self.assertIn("429", m)

    def test_500_says_the_credits_were_refunded(self):
        m = self.failed(http_error(500))
        self.assertIn("500", m)
        self.assertIn("refunded", m)

    def test_502_says_it_was_not_charged(self):
        m = self.failed(http_error(502))
        self.assertIn("502", m)
        self.assertIn("not charged", m)

    def test_503_says_refunded_and_suggests_a_narrower_query(self):
        m = self.failed(http_error(503))
        self.assertIn("503", m)
        self.assertIn("refunded", m)
        self.assertIn("narrower", m)

    def test_504_says_whether_it_was_charged_is_unknown(self):
        m = self.failed(http_error(504))
        self.assertIn("504", m)
        self.assertIn("unknown", m)

    def test_a_timeout_says_whether_it_was_charged_is_unknown_and_is_not_retried(self):
        for exc in (TimeoutError("The read operation timed out"), urllib.error.URLError(TimeoutError("timed out"))):
            with self.subTest(exc=type(exc).__name__):
                self.setUp()  # a fresh case each time: the daily count and egress lines start over
                m = self.failed(exc)
                self.assertIn("did not answer", m)
                self.assertIn("unknown", m)
                self.assertNotIsInstance(m, TimeoutError)

    def test_an_unreachable_host_says_nothing_was_searched(self):
        m = self.failed(urllib.error.URLError(OSError("nodename nor servname provided")))
        self.assertIn("could not be reached", m)

    def test_an_unexpected_status_ends_in_a_sentence_too(self):
        m = self.failed(http_error(418))
        self.assertIn("418", m)

    def test_bad_json_says_so_and_that_a_charge_is_unknown(self):
        for body in (b"<html>gateway</html>", b"", b"\xff\xfe"):
            with self.subTest(body=body):
                self.setUp()
                m = self.failed(body)
                self.assertIn("not JSON", m)
                self.assertIn("unknown", m)
        self.setUp()
        m = self.failed(b'["a list"]')
        self.assertIn("unexpected", m)

    def test_the_key_is_never_in_a_message_even_when_the_server_echoes_it(self):
        m = self.failed(http_error(403, {"detail": f"bad key {VQ_KEY} for this request"}))
        self.assertNotIn("SECRETPART", m)
        self.assertNotIn(VQ_KEY, m)

    def test_the_http_error_is_closed(self):
        err = http_error(503, {"detail": "busy"})
        self.failed(err)
        self.assertTrue(err.fp.closed)

    def test_a_long_or_odd_detail_is_cut_and_cleaned(self):
        m = self.failed(http_error(422, {"detail": "x\x00y\n\n" + "z" * 2000}))
        self.assertLess(len(m), 800)
        self.assertNotIn("\x00", m)

    def test_no_error_is_retried_and_each_request_has_its_own_egress_line(self):
        for i, step in enumerate((http_error(503), TimeoutError("timed out"), http_error(504), http_error(502))):
            self.setUp()
            self.failed(step, query=f"qualified immunity {i}")

    def test_an_error_saves_nothing(self):
        self.failed(http_error(503))
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")))


class TestRedirects(VaquillCase):
    def test_a_redirect_is_refused_and_not_followed(self):
        op = FakeOpener([http_error(302, b"", {"Location": "https://elsewhere.example/steal"}), {"results": []}])
        with mock.patch.object(vq, "opener", lambda: op), self.assertRaises(consent.ConsentError) as ctx:
            S.manual_search(self.dir, "ty", "qualified immunity", provider="vaquill", auth_mode="auto")
        self.assertEqual(len(op.requests), 1)
        self.assertIn("redirect", str(ctx.exception))
        self.assertNotIn("SECRETPART", str(ctx.exception))

    def test_a_real_redirect_from_a_loopback_server_is_not_followed(self):
        hits = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                hits.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(307)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        def stop():
            srv.shutdown()
            srv.server_close()
            t.join(5)
        self.addCleanup(stop)
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/v1/us/cases/search"
        with mock.patch.object(vq, "SEARCH_URL", url), self.assertRaises(consent.ConsentError):
            S.manual_search(self.dir, "ty", "qualified immunity", provider="vaquill", auth_mode="auto")
        self.assertEqual([p for p, _ in hits], ["/api/v1/us/cases/search"])


class TestSavedAnswers(VaquillCase):
    def test_a_search_asked_before_is_read_back_and_costs_nothing(self):
        self.ask()
        n = len(self.egress_lines())
        rows, op = self.ask(script=[])
        self.assertEqual(op.requests, [])
        self.assertEqual(len(self.egress_lines()), n)
        self.assertEqual([r.citation for r in rows], ["123 Ex. 456", "77 Ex. 12", "5 Ex. 3d 9"])
        self.assertTrue(rows[0].provenance["saved"])
        self.assertTrue(rows.meta["saved"])
        self.assertIsNotNone(rows.meta["retrieved_at"])

    def test_fresh_asks_again(self):
        self.ask()
        _, op = self.ask(fresh=True)
        self.assertEqual(len(op.requests), 1)

    def test_a_zero_hit_answer_is_saved_and_marked_saved(self):
        self.ask({"results": [], "creditsConsumed": 4})
        rows, op = self.ask(script=[])
        self.assertEqual(op.requests, [])
        self.assertEqual(list(rows), [])
        self.assertTrue(rows.meta["saved"])

    def test_a_different_limit_court_state_or_date_is_a_different_question(self):
        self.ask(limit=3)
        for kw in ({"limit": 10}, {"courts": "US_FED_CA5"}, {"filters": {"state": "MS"}}, {"filters": {"dateFrom": "2000-01-01"}},
                   {"filters": {"dateTo": "2000-01-01"}}):
            with self.subTest(kw=kw):
                _, op = self.ask(**kw)
                self.assertEqual(len(op.requests), 1)
        _, op = self.ask(limit=2, script=[])  # fewer than were saved: the saved answer covers it
        self.assertEqual(op.requests, [])

    def test_the_same_courts_in_another_order_are_the_same_question(self):
        self.ask(courts="US_FED_CA5,US_FED_CA3")
        _, op = self.ask(courts="US_FED_CA3 US_FED_CA5", script=[])
        self.assertEqual(op.requests, [])

    def test_a_courtlistener_answer_is_never_given_for_a_vaquill_search_or_the_reverse(self):
        saved_lookups.save_search(self.dir, "courtlistener-free", "qualified immunity", 5, None,
                                  [{"authority_id": "cl:1", "citation": "1 U.S. 1", "name": "CL Case", "snippet": "",
                                    "jurisdiction": None, "provenance": {"provider": "courtlistener-free"}}])
        rows, op = self.ask()
        self.assertEqual(len(op.requests), 1)
        self.assertEqual(rows[0].provenance["provider"], "vaquill")
        cl_rows = S.saved_search(self.dir, "courtlistener-free", "qualified immunity", 5)
        self.assertEqual([r.name for r in cl_rows], ["CL Case"])
        self.assertEqual(S.saved_search(self.dir, "vaquill", "qualified immunity", 5)[0].provenance["provider"], "vaquill")
        keys = {r["key"] for r in saved_lookups._read(self.dir, saved_lookups.SEARCHES)}
        self.assertEqual(len(keys), 2)

    def test_a_vaquill_answer_never_answers_a_courtlistener_search(self):
        self.ask()
        self.assertIsNone(S.saved_search(self.dir, "courtlistener-free", "qualified immunity", 5))

    def test_the_saved_record_names_the_provider_and_holds_no_key(self):
        self.ask()
        recs = saved_lookups._read(self.dir, saved_lookups.SEARCHES)
        self.assertEqual(recs[0]["provider"], "vaquill")
        with open(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")) as f:
            raw = f.read()
        self.assertNotIn("SECRETPART", raw)

    def test_research_list_names_the_provider(self):
        self.ask()
        saved_lookups.save_search(self.dir, "courtlistener-free", "qualified immunity", 5, None, [])
        rows = research_log.list_searches(self.dir)
        self.assertEqual(sorted(r["source"] for r in rows), ["courtlistener", "vaquill"])
        v = next(r for r in rows if r["source"] == "vaquill")
        self.assertIn("3 results", v["note"])
        self.assertNotEqual(v["id"], next(r for r in rows if r["source"] == "courtlistener")["id"])
        self.assertIn("vaquill: qualified immunity", research_log.render_searches(rows))

    def test_the_court_filter_shows_in_research_list(self):
        self.ask(courts="US_FED_CA5")
        v = research_log.list_searches(self.dir)[0]
        self.assertEqual(v["court"], "US_FED_CA5")


class TestKeyNeverAppears(VaquillCase):
    def test_the_key_is_in_no_error_log_grant_saved_answer_or_output(self):
        seen = []
        for step in (http_error(401), http_error(402, {"detail": VQ_KEY}), http_error(429, {"detail": VQ_KEY}, {"Retry-After": "3"}),
                     http_error(500, VQ_KEY.encode()), TimeoutError(VQ_KEY), urllib.error.URLError(VQ_KEY), VQ_KEY.encode()):
            op = FakeOpener([step])
            with mock.patch.object(vq, "opener", lambda: op):
                try:
                    S.manual_search(self.dir, "ty", "qualified immunity", provider="vaquill", auth_mode="auto", fresh=True)
                except RuntimeError as e:
                    seen.append(str(e))
                    seen.append(repr(e))
        self.assertGreater(len(seen), 6)
        self.ask(fresh=True)
        for root, _dirs, files in os.walk(self.dir):
            for f in files:
                with open(os.path.join(root, f), "rb") as fh:
                    seen.append(fh.read().decode("utf-8", "replace"))
        self.assertTrue(all("SECRETPART" not in s for s in seen))


class TestCommandLine(VaquillCase):
    def test_a_search_prints_credits_attribution_flags_and_publication_status(self):
        op = FakeOpener([BODY])
        with mock.patch.object(vq, "opener", lambda: op):
            code, out, err = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("3 Vaquill hit(s) for 'qualified immunity'", out)
        self.assertIn("not source-checked", out)
        self.assertIn("Credits charged: 4", out)
        self.assertIn("Legal data by Vaquill AI", out)
        self.assertIn("https://www.vaquill.ai", out)
        self.assertIn("123 Ex. 456", out)
        self.assertIn("Acme Widgets v. Example Corp", out)
        self.assertIn("https://www.vaquill.ai/case/vq-1", out)
        self.assertIn("qualified immunity applies", out)
        self.assertIn("Published", out)
        self.assertIn("Unpublished", out)
        self.assertIn("RED", out)
        self.assertIn("Overruled in part", out)
        self.assertIn("YELLOW", out)
        self.assertIn("Distinguished", out)
        self.assertNotIn("No negative treatment", out)  # a green flag is not shown
        self.assertNotIn("GREEN", out)
        self.assertNotIn("SECRETPART", out)

    def test_an_empty_page_still_says_the_credits(self):
        op = FakeOpener([{"results": [], "creditsConsumed": 4}])
        with mock.patch.object(vq, "opener", lambda: op):
            code, out, _ = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertEqual(code, 0)
        self.assertIn("0 Vaquill hit(s)", out)
        self.assertIn("Credits charged: 4", out)
        self.assertIn("Legal data by Vaquill AI", out)

    def test_credits_not_reported_is_said_in_words(self):
        op = FakeOpener([{"results": []}])
        with mock.patch.object(vq, "opener", lambda: op):
            _, out, _ = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertIn("not reported", out)
        self.assertIn("4 credits", out)

    def test_a_saved_answer_says_nothing_was_sent_and_nothing_charged(self):
        self.ask()
        code, out, _ = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertEqual(code, 0)
        self.assertIn("saved in this case", out)
        self.assertIn("nothing sent", out)
        self.assertIn("no credits charged", out)
        self.assertIn("--fresh", out)
        self.assertNotIn("Credits charged: 4", out)
        self.assertIn("Legal data by Vaquill AI", out)
        self.assertIn("RED", out)

    def test_a_saved_empty_answer_says_so(self):
        self.ask({"results": [], "creditsConsumed": 4})
        _, out, _ = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertIn("saved in this case", out)
        self.assertIn("0 Vaquill hit(s)", out)

    def test_filters_limit_and_courts_reach_the_request(self):
        op = FakeOpener([BODY])
        with mock.patch.object(vq, "opener", lambda: op):
            code, _, err = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill", "--court", "US_FED_CA5",
                                   "--state", "ms", "--date-from", "2000-01-01", "--date-to", "2010-12-31", "--limit", "50")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(op.bodies[0], {"query": "qualified immunity", "limit": 50, "passages": 1, "courtIds": ["US_FED_CA5"],
                                        "state": "MS", "dateFrom": "2000-01-01", "dateTo": "2010-12-31"})

    def refused_cli(self, *argv):
        op = FakeOpener()
        with mock.patch.object(vq, "opener", lambda: op), mock.patch.object(cl, "opener", lambda: op):
            code, out, err = run_cli("search", self.dir, *argv)
        self.assertNotEqual(code, 0)
        self.assertEqual(op.requests, [])
        self.assertEqual(self.egress_lines(), [])
        self.assertIn("refused", err)
        return err

    def test_refusals_say_refused_and_send_nothing(self):
        self.refused_cli("qualified OR absolute", "--provider", "vaquill")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--auth", "anonymous")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--record-resolved")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--dockets")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--court", "mssd")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--limit", "101")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--state", "Mississippi")
        self.refused_cli("qualified immunity", "--provider", "vaquill", "--date-from", "2020-99-01")
        e = self.refused_cli("qualified immunity", "--state", "MS")  # filters belong to Vaquill
        self.assertIn("vaquill", e.lower())

    def test_an_error_ends_in_no_answer(self):
        op = FakeOpener([http_error(503)])
        with mock.patch.object(vq, "opener", lambda: op):
            code, _, err = run_cli("search", self.dir, "qualified immunity", "--provider", "vaquill")
        self.assertNotEqual(code, 0)
        self.assertIn("no answer:", err)
        self.assertIn("refunded", err)
        self.assertNotIn("SECRETPART", err)

    def test_unknown_provider_is_refused(self):
        code, _, err = run_cli("search", self.dir, "qualified immunity", "--provider", "nope")
        self.assertNotEqual(code, 0)
        self.assertIn("nope", err)

    def test_courtlistener_search_is_unchanged_by_default(self):
        op = FakeOpener([{"results": [{"caseName": "Bell Atl. Corp. v. Twombly", "citation": ["550 U.S. 544"],
                                       "absolute_url": "/opinion/1/x/", "cluster_id": 1}]}])
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)
        with mock.patch.object(cl, "opener", lambda: op), mock.patch.object(vq, "opener", side_effect=AssertionError("vaquill")):
            code, out, _ = run_cli("search", self.dir, "plausibility pleading")
        self.assertEqual(code, 0)
        self.assertIn("1 CourtListener hit(s)", out)
        self.assertNotIn("Vaquill", out)
        self.assertEqual([json.loads(x)["provider"] for x in self.egress_lines()], ["courtlistener-free"])

    def test_help_and_usage_header_describe_vaquill(self):
        r = subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), "search", "--help"], capture_output=True,
                           text=True, cwd=self._tmp.name, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0)
        flat = " ".join(r.stdout.split())
        for word in ("--provider", "vaquill", "--state", "--date-from", "--date-to", "4 credits", "consent activate",
                     "US_FED_CA5", "Vaquill court ids", "never retried"):
            self.assertIn(word, flat)
        with open(os.path.join(KIT, "matter.py")) as f:
            head = f.read().split('"""', 2)[1]
        for word in ("--provider vaquill", "vaquill key", "vaquill status", "--scope vaquill", "--date-from"):
            self.assertIn(word, head)


class TestSuggestionAfterCourtListenerNoAnswer(VaquillCase):
    def setUp(self):
        super().setUp()
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)

    def cl_no_answer(self, query="qualified immunity", *extra):
        cl_op = FakeOpener([urllib.error.URLError(OSError("nodename nor servname provided"))])
        vq_op = FakeOpener()
        before = len(self.egress_lines())
        with mock.patch.object(cl, "opener", lambda: cl_op), mock.patch.object(cl, "_sleep"), \
                mock.patch.object(vq, "opener", lambda: vq_op):
            code, out, err = run_cli("search", self.dir, query, *extra)
        self.assertNotEqual(code, 0)
        self.assertIn("no answer:", err)
        self.assertEqual(vq_op.requests, [], "a CourtListener failure must never call Vaquill")
        self.assertEqual([json.loads(x)["provider"] for x in self.egress_lines()[before:]], ["courtlistener-free"])
        return err

    def test_the_exact_command_is_printed_and_nothing_is_called(self):
        err = self.cl_no_answer()
        want = shlex.join(["python3", "matter.py", "search", self.dir, "qualified immunity", "--provider", "vaquill"])
        self.assertIn(want, err)
        self.assertIn("4 credits", err)
        self.assertIn("nothing was sent to Vaquill", err)

    def test_the_limit_is_kept_in_the_suggestion(self):
        err = self.cl_no_answer("qualified immunity", "--limit", "7")
        self.assertIn("--provider vaquill --limit 7", err)

    def test_no_suggestion_without_a_grant(self):
        consent.revoke(self.dir, ["vaquill"])
        self.assertNotIn("--provider vaquill", self.cl_no_answer())

    def test_no_suggestion_without_a_key(self):
        credentials.forget_vaquill_key()
        self.assertNotIn("--provider vaquill", self.cl_no_answer())

    def test_no_suggestion_for_another_caller_the_grant_does_not_cover(self):
        self.assertNotIn("--provider vaquill", self.cl_no_answer("qualified immunity", "--caller", "agent"))

    def test_no_suggestion_for_a_query_vaquill_would_refuse(self):
        self.assertNotIn("--provider vaquill", self.cl_no_answer("qualified OR absolute immunity"))

    def test_no_suggestion_when_the_daily_cap_is_used_up(self):
        self.turn_on(budget=1)
        self.ask(query="something else")
        self.assertNotIn("--provider vaquill", self.cl_no_answer())

    def test_a_courtlistener_refusal_is_not_a_no_answer_and_suggests_nothing(self):
        credentials.forget_courtlistener_token()
        code, _, err = run_cli("search", self.dir, "qualified immunity")
        self.assertNotEqual(code, 0)
        self.assertNotIn("--provider vaquill", err)


class TestConsentAndKeyCommands(VaquillCase):
    grant = False
    key = False

    def test_activate_writes_the_issuers_grant_after_the_typed_word(self):
        with mock.patch.object(consent, "confirm_on_tty") as ask:
            code, out, err = run_cli("consent", "activate", self.dir, "--scope", "vaquill", "--issuer", "ty")
        self.assertEqual((code, err), (0, ""))
        ask.assert_called_once()
        self.assertIn("ACTIVATE", ask.call_args.kwargs.get("word", "ACTIVATE"))
        g = [g for g in consent.load_grants(self.dir) if g["provider"] == "vaquill"]
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["kind"], g[0]["created_by"], g[0]["authorized_callers"], g[0]["daily_budget"],
                          g[0]["endpoints"], g[0]["payload_types"], g[0]["activated_via"]),
                         ("human", "ty", [], 25, ["api.vaquill.ai"], ["query_text"], "tty"))
        for word in ("api.vaquill.ai", "4 credits", "25", "paid", "contact@vaquill.ai"):  # leak-scan: allow
            self.assertIn(word, out)

    def test_activate_without_the_typed_word_writes_nothing(self):
        with mock.patch.object(consent, "confirm_on_tty", side_effect=consent.ConsentError("activation aborted")):
            code, _, err = run_cli("consent", "activate", self.dir, "--scope", "vaquill")
        self.assertNotEqual(code, 0)
        self.assertIn("refused", err)
        self.assertFalse([g for g in consent.load_grants(self.dir) if g["provider"] == "vaquill"])

    def test_caller_flags_name_who_else_may_use_it(self):
        with mock.patch.object(consent, "confirm_on_tty"):
            run_cli("consent", "activate", self.dir, "--scope", "vaquill", "--issuer", "ty", "--caller", "helper")
        g = [g for g in consent.load_grants(self.dir) if g["provider"] == "vaquill"][0]
        self.assertEqual(g["authorized_callers"], ["helper"])

    def test_decline_turns_it_off_and_it_stays_off(self):
        self.turn_on()
        code, out, _ = run_cli("consent", "decline", self.dir, "--scope", "vaquill")
        self.assertEqual(code, 0)
        self.assertIn("vaquill", out)
        self.assertTrue(consent.declined(self.dir, "vaquill"))
        credentials.save_vaquill_key(VQ_KEY)
        self.refused(consent.ConsentError)

    def test_the_other_scopes_still_work(self):
        code, _, _ = run_cli("consent", "decline", self.dir, "--scope", "corpus-search")
        self.assertEqual(code, 0)
        self.assertTrue(consent.declined(self.dir, "corpus-search"))

    def test_key_is_read_without_echo_saved_owner_only_and_never_printed(self):
        with mock.patch("getpass.getpass", return_value=VQ_KEY) as gp:
            code, out, err = run_cli("vaquill", "key")
        self.assertEqual(code, 0)
        gp.assert_called_once()
        self.assertNotIn("SECRETPART", out + err)
        path = os.path.join(self.cfg, "vaquill-key")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(credentials.vaquill_key(), VQ_KEY)
        self.assertIn(self.cfg, out)

    def test_a_bad_key_or_none_saves_nothing_and_does_not_echo_it(self):
        for typed in ("hello SECRETPART", "", "   "):
            with mock.patch("getpass.getpass", return_value=typed):
                code, out, err = run_cli("vaquill", "key")
            self.assertNotEqual(code, 0)
            self.assertNotIn("SECRETPART", out + err)
        self.assertIsNone(credentials.vaquill_key_source())

    def test_status_says_whether_a_key_is_set_and_where_from_and_never_prints_it(self):
        code, out, _ = run_cli("vaquill", "status")
        self.assertEqual(code, 0)
        self.assertIn("not set", out)
        self.assertIn("vaquill key", out)
        credentials.save_vaquill_key(VQ_KEY)
        _, out, _ = run_cli("vaquill", "status")
        self.assertIn("set", out)
        self.assertIn("saved", out)
        self.assertNotIn("SECRETPART", out)
        with mock.patch.dict(os.environ, {"VAQUILL_API_KEY": "vq_key_fromenv"}):
            _, out, _ = run_cli("vaquill", "status")
        self.assertIn("VAQUILL_API_KEY", out)
        self.assertNotIn("fromenv", out)

    def test_status_for_a_case_says_whether_search_is_on_and_today_s_use(self):
        credentials.save_vaquill_key(VQ_KEY)
        _, out, _ = run_cli("vaquill", "status", self.dir)
        self.assertIn("off for this case", out)
        self.assertIn("consent activate", out)
        self.turn_on()
        self.ask()
        _, out, _ = run_cli("vaquill", "status", self.dir)
        self.assertIn("on for this case", out)
        self.assertIn("1 used today", out)
        self.assertIn("25 a day", out)

    def test_forget_removes_the_stored_key(self):
        credentials.save_vaquill_key(VQ_KEY)
        code, out, _ = run_cli("vaquill", "key", "--forget")
        self.assertEqual(code, 0)
        self.assertIn("removed", out)
        self.assertEqual(credentials.vaquill_key(), "")
        _, out, _ = run_cli("vaquill", "key", "--forget")
        self.assertIn("No saved key", out)

    def test_the_status_of_a_folder_that_is_not_a_case_is_refused(self):
        code, _, err = run_cli("vaquill", "status", os.path.join(self._tmp.name, "nowhere"))
        self.assertNotEqual(code, 0)
        self.assertIn("not a case folder", err)


class TestNotForAgents(VaquillCase):
    def mcp(self, *calls):
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}]
        for i, (name, args) in enumerate(calls, 1):
            msgs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
        msgs.append({"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
        env = dict(os.environ, MATTER_DIR=self.dir, PYTHONPATH=NETBLOCK, MATTER_KIT_CONFIG=self.cfg,
                   VAQUILL_API_KEY=VQ_KEY)
        env.pop("COURTLISTENER_TOKEN", None)
        r = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input="\n".join(map(json.dumps, msgs)) + "\n",
                           capture_output=True, text=True, env=env, cwd=self._tmp.name, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}

    def test_no_mcp_tool_mentions_vaquill(self):
        out = self.mcp()
        tools = out[99]["result"]["tools"]
        self.assertGreater(len(tools), 20)
        self.assertNotIn("vaquill", json.dumps(tools).lower())

    def test_the_search_tool_cannot_be_pointed_at_vaquill(self):
        out = self.mcp(("matter.search", {"query": "qualified immunity", "provider": "vaquill"}),
                       ("matter.search", {"query": "qualified immunity", "provider": "vaquill", "courts": ["US_FED_CA5"]}))
        for i in (1, 2):
            self.assertNotIn("Vaquill", out[i]["result"]["content"][0]["text"])
        self.assertNotIn("vaquill", "\n".join(self.egress_lines()))

    def test_a_saved_vaquill_answer_is_not_returned_to_an_agent_search(self):
        self.ask()
        out = self.mcp(("matter.search", {"query": "qualified immunity"}))
        self.assertNotIn("123 Ex. 456", out[1]["result"]["content"][0]["text"])

    def test_no_agent_surface_names_vaquill(self):
        for rel in ("matter-mcp.py", os.path.join("hermes_plugin", "__init__.py"), os.path.join("hermes_plugin", "tools.py"),
                    os.path.join("hermes_plugin", "source_guard.py")):
            with open(os.path.join(KIT, rel), encoding="utf-8") as f:
                self.assertNotIn("vaquill", f.read().lower(), rel)

    def test_an_agent_cannot_reach_the_adapter_without_the_persons_grant(self):
        self.turn_on()
        self.refused(consent.ConsentError, caller="agent")


class TestWrittenDown(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(KIT, *parts), encoding="utf-8") as f:
            return f.read()

    def test_the_adapter_is_registered_by_relative_import_path(self):
        self.assertEqual(S.ADAPTERS["vaquill"], ".adapters.vaquill.VaquillAdapter")
        self.assertIn("vaquill", S.SAVED_PROVIDERS)
        self.assertIs(S._load_adapter("vaquill"), vq.VaquillAdapter)

    def test_the_adapter_header_records_the_terms_that_bind_us(self):
        head = self.read("matterkit", "adapters", "vaquill.py").split('"""', 2)[1]
        flat = " ".join(head.split())
        for word in ("2026-12-04", "Legal data by Vaquill AI", "redistribut", "competing", "public repo", "4 credits",
                     "$0.04", "empty page", "contact@vaquill.ai", "21.5", "no automatic retry"):  # leak-scan: allow
            self.assertIn(word, flat)

    def test_reference_docs_walk_through_setup_and_say_what_leaves(self):
        ref = " ".join(self.read("docs", "reference.md").split())
        for word in ("matter.py vaquill key", "matter.py vaquill status", "consent activate", "--scope vaquill",
                     "--provider vaquill", "contact@vaquill.ai", "4 credits", "$0.04", "Legal data by Vaquill AI",  # leak-scan: allow
                     "25 requests a day", "US_FED_CA5", "--date-from", "never retried", "not over MCP"):
            self.assertIn(word, ref)

    def test_changelog_and_rfc_record_it(self):
        log = self.read("CHANGELOG.md").split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
        self.assertIn("Vaquill", log.split("### Fixed", 1)[0])
        rfc = self.read("rfcs", "0001-provider-neutral-search-adapters.md")
        self.assertRegex(rfc, r"## \d+\. Amendment 2026-12-\d\d: Vaquill")
        self.assertIn("api.vaquill.ai", rfc.split("Amendment 2026-12", 1)[1])


if __name__ == "__main__":
    unittest.main()
