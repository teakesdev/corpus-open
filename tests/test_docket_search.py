"""Docket-entry search: `matter.py search <case> "<words>" --dockets --court mssd,msnd`.

CourtListener's RECAP index (type=r) holds the docket entries courts filed. The kit sends the same
query text under the same grant, key rule, egress log, timeout and retry as opinion search, and maps
one result per matching docket entry, labelled as a docket entry and never source-checked. `--court`
also narrows opinion search. Saved answers for the two kinds never answer each other.

Every request here goes to a fake opener; nothing leaves the machine and no key is a real one.
All parties, courts and docket numbers are invented.
Run: python3 -m unittest tests.test_docket_search -v
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matterkit import caselaw, consent, credentials, research_log, saved_lookups  # noqa: E402
from matterkit import search as S  # noqa: E402
from matterkit.adapters import courtlistener as cl  # noqa: E402
from test_easy_caselaw import KEY, KIT, NETBLOCK, IsolatedConfig  # noqa: E402

DOCKET_A = {
    "caseName": "Acme Widgets v. Example Corp",
    "case_name_full": "Acme Widgets, Inc. v. Example Corporation",
    "court": "Example District Court",
    "court_id": "exdc",
    "court_citation_string": "E.D. Ex.",
    "docketNumber": "3:99-cv-00001",
    "dateFiled": "1999-01-04",
    "dateTerminated": None,
    "docket_absolute_url": "/docket/9001/acme-widgets-v-example-corp/",
    "docket_id": 9001,
    "recap_documents": [
        {"id": 501, "docket_entry_id": 71, "entry_number": 12, "document_number": "12", "attachment_number": None,
         "document_type": "PACER Document", "entry_date_filed": "1999-03-02",
         "description": "Order on <mark>qualified immunity</mark> motion", "short_description": "Order",
         "snippet": "The court finds that <mark>qualified immunity</mark> applies &amp; the motion is granted.",
         "absolute_url": "/docket/9001/12/acme-widgets-v-example-corp/", "is_available": True, "page_count": 4},
        {"id": 502, "docket_entry_id": 72, "entry_number": 15, "document_number": "15", "attachment_number": None,
         "document_type": "PACER Document", "entry_date_filed": "1999-04-09",
         "description": "Motion for leave to file reply", "short_description": "Motion",
         "snippet": "", "absolute_url": "", "is_available": False, "page_count": None},
    ],
    "meta": {"more_docs": True},
}
DOCKET_B = {
    "caseName": "Sample Holdings v. Test LLC",
    "court": "Example Northern District",
    "court_id": "exnd",
    "court_citation_string": "N.D. Ex.",
    "docketNumber": "1:98-cv-00042",
    "dateFiled": "1998-06-30",
    "docket_absolute_url": "/docket/9002/sample-holdings-v-test-llc/",
    "docket_id": 9002,
    "recap_documents": [
        {"id": 601, "entry_number": 3, "entry_date_filed": "1998-07-15", "description": "Answer",
         "snippet": "", "absolute_url": "/docket/9002/3/sample-holdings-v-test-llc/", "is_available": False},
    ],
    "meta": {"more_docs": False},
}
BODY = {"count": 2, "document_count": 3, "next": None, "previous": None, "results": [DOCKET_A, DOCKET_B]}
OLD_OPINION_KEY = "89965ba38df0904ecf01cd3944caeb60dbb28759cb7b4cfcee854dee37791333"  # sha256 of the key written before dockets
OPINION_HIT = {"caseName": "Bell Atl. Corp. v. Twombly", "citation": ["550 U.S. 544"],
               "absolute_url": "/opinion/1/x/", "cluster_id": 1, "dateFiled": "2007-05-21"}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeOpener:
    """Stands in for courtlistener.opener(): records each request, plays back a script of bytes,
    JSON-able bodies or exceptions."""

    def __init__(self, script=()):
        self.script = list(script)
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append(req)
        step = self.script.pop(0) if self.script else b"{}"
        if isinstance(step, BaseException):
            raise step
        return _Resp(step if isinstance(step, bytes) else json.dumps(step).encode())

    @property
    def urls(self):
        return [r.full_url for r in self.requests]


class DocketCase(IsolatedConfig):
    def setUp(self):
        super().setUp()
        caselaw.turn_on(self.dir, "ty", "tty")
        credentials.save_courtlistener_token(KEY)

    def ask(self, body=BODY, script=None, query="qualified immunity", limit=5, **kw):
        kw.setdefault("dockets", True)
        kw.setdefault("auth_mode", "auto")  # as `matter.py search` and the MCP tool ask: the saved key, or nothing
        op = FakeOpener(script if script is not None else [body])
        with mock.patch.object(cl, "opener", lambda: op), mock.patch.object(cl, "_sleep"):
            rows = S.manual_search(self.dir, "ty", query, limit=limit, **kw)
        return rows, op

    def refused(self, exc=Exception, **kw):
        op = FakeOpener()
        kw.setdefault("auth_mode", "auto")
        with mock.patch.object(cl, "opener", lambda: op), mock.patch.object(cl, "_sleep"):
            with self.assertRaises(exc) as ctx:
                S.manual_search(self.dir, "ty", "qualified immunity", **kw)
        self.assertEqual(op.requests, [], "a refused search must send nothing")
        self.assertEqual(self.egress_lines(), [], "a refused search must log no egress")
        return ctx.exception


class TestRefusals(DocketCase):
    def test_no_key_is_refused_and_nothing_is_sent(self):
        credentials.forget_courtlistener_token()
        e = self.refused(consent.ConsentError, dockets=True)
        self.assertIn("free CourtListener key", str(e))

    def test_anonymous_is_refused_even_with_a_key_saved(self):
        # RECAP search answers 401 without a key, and anonymous never sends one.
        e = self.refused(consent.ConsentError, dockets=True, auth_mode="anonymous")
        self.assertIn("key", str(e))

    def test_court_ids_with_bad_characters_are_refused(self):
        for bad in ("ms sd!", "../etc", "mssd;drop", "a", "x" * 21, "mssd,ms$d", "mssd,é", "ms\u200bsd", "mssd/msnd"):
            with self.subTest(courts=bad):
                e = self.refused(ValueError, dockets=True, courts=bad)
                self.assertIn("court", str(e).lower())

    def test_bad_court_ids_are_refused_for_opinion_search_too(self):
        self.refused(ValueError, courts="mssd,bad!id")

    def test_a_refusal_writes_no_saved_answer(self):
        self.refused(ValueError, dockets=True, courts="bad!")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")))

    def test_search_turned_off_is_refused(self):
        caselaw.turn_off(self.dir)
        self.refused(consent.ConsentError, dockets=True)


class TestCourts(unittest.TestCase):
    def test_parse_accepts_commas_spaces_and_lists_and_keeps_case(self):
        self.assertEqual(S.parse_courts("mssd,msnd"), ("mssd", "msnd"))
        self.assertEqual(S.parse_courts(" msnd  mssd , txctapp13A "), ("msnd", "mssd", "txctapp13A"))
        self.assertEqual(S.parse_courts(["mssd", "msnd", "mssd"]), ("mssd", "msnd"))  # no repeats
        self.assertEqual(S.parse_courts(None), ())
        self.assertEqual(S.parse_courts(""), ())

    def test_ids_with_capitals_underscores_and_hyphens_pass(self):
        self.assertEqual(S.parse_courts("txctapp13A,ab_c-1"), ("txctapp13A", "ab_c-1"))

    def test_other_shapes_are_refused(self):
        for bad in (5, {"a": 1}, ["mssd", 3], "a b c d" + "e" * 30):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                S.parse_courts(bad)


class TestRequest(DocketCase):
    def test_the_request_asks_the_recap_index_for_highlights_under_the_courts(self):
        _, op = self.ask(courts="mssd,msnd")
        self.assertEqual(len(op.requests), 1)
        u = urllib.parse.urlparse(op.urls[0])
        self.assertEqual((u.scheme, u.netloc, u.path), ("https", "www.courtlistener.com", "/api/rest/v4/search/"))
        q = urllib.parse.parse_qs(u.query)
        self.assertEqual(q["type"], ["r"])
        self.assertEqual(q["highlight"], ["on"])
        self.assertEqual(q["court"], ["mssd msnd"])
        self.assertEqual(q["q"], ["qualified immunity"])
        self.assertEqual(op.requests[0].get_header("Authorization"), "Token " + KEY)

    def test_no_court_means_no_court_parameter(self):
        _, op = self.ask()
        self.assertNotIn("court", urllib.parse.parse_qs(urllib.parse.urlparse(op.urls[0]).query))

    def test_courts_are_sent_once_each_in_the_order_given(self):
        _, op = self.ask(courts="msnd, mssd,msnd")
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlparse(op.urls[0]).query)["court"], ["msnd mssd"])

    def test_a_plain_opinion_search_asks_exactly_what_it_asked_before(self):
        _, op = self.ask(BODY, dockets=False, limit=3)
        self.assertEqual(op.urls[0], "https://www.courtlistener.com/api/rest/v4/search/"
                                     "?q=qualified+immunity&type=o&page_size=3")

    def test_court_narrows_an_opinion_search(self):
        _, op = self.ask({"results": [OPINION_HIT]}, dockets=False, courts="mssd")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(op.urls[0]).query)
        self.assertEqual((q["type"], q["court"]), (["o"], ["mssd"]))
        self.assertNotIn("highlight", q)

    def test_the_egress_log_holds_a_hash_of_the_query_text_only(self):
        self.ask(courts="mssd")
        lines = [json.loads(x) for x in self.egress_lines()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["sha256"], hashlib.sha256(b"qualified immunity").hexdigest())
        self.assertEqual((lines[0]["provider"], lines[0]["payload_type"]), ("courtlistener-free", "query_text"))
        self.assertNotIn("qualified", json.dumps(lines[0]))

    def test_a_503_is_tried_once_more_and_a_timeout_ends_in_a_sentence(self):
        err = urllib.error.HTTPError("http://127.0.0.1/x", 503, "busy", {}, io.BytesIO(b""))
        rows, op = self.ask(script=[err, BODY])
        self.assertEqual(len(op.requests), 2)
        self.assertEqual(len(rows), 3)
        with self.assertRaises(RuntimeError) as ctx:
            self.ask(script=[TimeoutError("timed out")] * cl.ATTEMPTS, query="other words")
        self.assertIn("did not answer", str(ctx.exception))


class TestMapping(DocketCase):
    def test_one_result_per_matching_docket_entry(self):
        rows, _ = self.ask()
        self.assertEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual(r.name, "Acme Widgets v. Example Corp")
        self.assertEqual(r.jurisdiction, "E.D. Ex.")
        self.assertEqual(r.effective_date, "1999-03-02")
        p = r.provenance
        self.assertEqual(p["docket_number"], "3:99-cv-00001")
        self.assertEqual(p["entry_number"], 12)
        self.assertEqual(p["kind"], "docket entry")
        self.assertEqual(p["provider"], "courtlistener-free")
        self.assertEqual(p["court_id"], "exdc")
        self.assertIn("not an opinion", p["note"])
        self.assertIn("not source-checked", p["note"])
        self.assertIs(p["authenticated"], True)

    def test_the_document_url_when_there_is_one_else_the_docket_url(self):
        rows, _ = self.ask()
        self.assertEqual(rows[0].provenance["url"], "https://www.courtlistener.com/docket/9001/12/acme-widgets-v-example-corp/")
        self.assertEqual(rows[1].provenance["url"], "https://www.courtlistener.com/docket/9001/acme-widgets-v-example-corp/")

    def test_tags_are_stripped_and_entities_unescaped(self):
        rows, _ = self.ask()
        self.assertEqual(rows[0].snippet, "The court finds that qualified immunity applies & the motion is granted.")
        self.assertEqual(rows[0].provenance["description"], "Order on qualified immunity motion")
        for r in rows:
            for text in (r.snippet, r.provenance["description"], r.name):
                self.assertNotIn("<mark>", text)
                self.assertNotIn("&amp;", text)

    def test_an_entry_without_a_snippet_or_description_still_maps(self):
        body = {"results": [dict(DOCKET_B, recap_documents=[{"id": 1, "entry_number": 7}])]}
        rows, _ = self.ask(body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].snippet, "")
        self.assertEqual(rows[0].provenance["description"], "")
        self.assertEqual(rows[0].provenance["entry_number"], 7)
        self.assertEqual(rows[0].provenance["url"], "https://www.courtlistener.com/docket/9002/sample-holdings-v-test-llc/")

    def test_more_entries_on_the_docket_are_flagged(self):
        rows, _ = self.ask()
        self.assertEqual([r.provenance["more_entries"] for r in rows], [True, True, False])

    def test_limit_counts_entries_not_dockets(self):
        rows, _ = self.ask(limit=2)
        self.assertEqual([r.provenance["entry_number"] for r in rows], [12, 15])

    def test_missing_and_unknown_fields_are_tolerated(self):
        body = {"results": [
            {},
            {"caseName": None, "recap_documents": None, "meta": None, "surprise": {"x": 1}},
            {"caseName": "Odd v. Shape", "recap_documents": [{}, "junk", None, {"snippet": None, "description": 5,
                                                                              "entry_number": "x", "new_field": []}],
             "meta": "nope", "docketNumber": None},
            {"docketNumber": "1:00-cv-00002", "recap_documents": "none"},
            "not a docket", None, 17,
        ]}
        rows, _ = self.ask(body, limit=20)
        self.assertEqual(len(rows), 3)  # two entries of the odd docket and the docket that has only a number
        for r in rows:
            self.assertIsInstance(r.name, str)
            self.assertIsInstance(r.snippet, str)
            self.assertIn("not an opinion", r.provenance["note"])
        self.assertTrue(any(r.name == "Odd v. Shape" for r in rows))

    def test_results_that_is_not_a_list_means_no_hits(self):
        for body in ({}, {"results": None}, {"results": "x"}, {"results": {"a": 1}}, []):
            with self.subTest(body=body):
                rows, _ = self.ask(body, query=f"q {id(body)}")
                self.assertEqual(rows, [])

    def test_a_docket_with_no_entry_text_is_still_one_labelled_hit(self):
        rows, _ = self.ask({"results": [dict(DOCKET_B, recap_documents=[])]})
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].provenance["entry_number"])
        self.assertEqual(rows[0].provenance["kind"], "docket")
        self.assertIn("not an opinion", rows[0].provenance["note"])

    def test_a_link_that_is_not_a_courtlistener_path_is_not_followed(self):
        doc = dict(DOCKET_A["recap_documents"][0], absolute_url="https://evil.example/x")
        rows, _ = self.ask({"results": [dict(DOCKET_A, recap_documents=[doc])]})
        self.assertTrue(rows[0].provenance["url"].startswith("https://www.courtlistener.com/"))

    def test_nothing_is_marked_source_checked(self):
        rows, _ = self.ask()
        for r in rows:
            self.assertNotIn("source_checked", r.provenance)
            self.assertIn("not source-checked", r.provenance["note"])
            self.assertFalse(r.provenance.get("saved"))


class TestSavedLookups(DocketCase):
    def saved_lines(self):
        with open(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")) as f:
            return [json.loads(x) for x in f.read().splitlines()]

    def test_a_docket_search_asked_again_sends_nothing(self):
        first, op1 = self.ask(courts="mssd")
        again, op2 = self.ask(courts="mssd", script=[])
        self.assertEqual((len(op1.requests), len(op2.requests)), (1, 0))
        self.assertTrue(again[0].provenance["saved"])
        self.assertEqual(again[0].provenance["kind"], "docket entry")
        self.assertEqual(again[0].provenance["entry_number"], 12)
        self.assertEqual(again[0].snippet, first[0].snippet)

    def test_a_saved_docket_answer_is_not_served_to_an_opinion_query(self):
        self.ask()
        rows, op = self.ask({"results": [OPINION_HIT]}, dockets=False)
        self.assertEqual(len(op.requests), 1)
        self.assertEqual(rows[0].citation, "550 U.S. 544")
        self.assertFalse(rows[0].provenance.get("saved"))

    def test_a_saved_opinion_answer_is_not_served_to_a_docket_query(self):
        self.ask({"results": [OPINION_HIT]}, dockets=False)
        rows, op = self.ask(BODY)
        self.assertEqual(len(op.requests), 1)
        self.assertEqual(rows[0].provenance["kind"], "docket entry")
        # and now each kind finds its own
        self.assertEqual(len(self.ask(script=[])[1].requests), 0)
        self.assertEqual(len(self.ask(dockets=False, script=[])[1].requests), 0)

    def test_a_record_with_the_wrong_kind_is_never_served_even_under_the_right_key(self):
        self.ask()
        path = os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")
        recs = self.saved_lines()
        recs[0]["key"] = saved_lookups._search_key("courtlistener-free", "qualified immunity", None)  # an opinion key on a docket record
        with open(path, "w") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        _, op = self.ask({"results": [OPINION_HIT]}, dockets=False)
        self.assertEqual(len(op.requests), 1)

    def test_different_courts_are_different_questions_and_their_order_is_not(self):
        self.ask(courts="mssd")
        self.assertEqual(len(self.ask(courts="msnd", script=[BODY])[1].requests), 1)
        self.assertEqual(len(self.ask(courts="mssd,msnd", script=[BODY])[1].requests), 1)
        self.assertEqual(len(self.ask(courts="msnd, mssd", script=[])[1].requests), 0)
        self.assertEqual(len(self.ask(script=[BODY])[1].requests), 1)  # no courts is another question too

    def test_opinion_search_with_courts_is_its_own_question(self):
        self.ask({"results": [OPINION_HIT]}, dockets=False)
        self.assertEqual(len(self.ask({"results": [OPINION_HIT]}, dockets=False, courts="mssd")[1].requests), 1)
        self.assertEqual(len(self.ask(script=[], dockets=False, courts="mssd")[1].requests), 0)

    def test_the_plain_opinion_key_is_byte_identical_to_the_one_written_before_dockets(self):
        self.assertEqual(saved_lookups._search_key("courtlistener-free", "Plausibility   PLEADING ", None), OLD_OPINION_KEY)
        self.assertEqual(saved_lookups._search_key("courtlistener-free", "plausibility pleading", None, "opinions", ()),
                         OLD_OPINION_KEY)
        self.assertEqual(
            saved_lookups._search_key("courtlistener-free", "plausibility pleading", "MD"),
            "214aacbb75ec00b296edcf6bc19d1c5488b2c259de6f4df4507921058e3590c8")
        for kind, courts in (("dockets", ()), ("opinions", ("mssd",)), ("dockets", ("mssd",))):
            self.assertNotEqual(saved_lookups._search_key("courtlistener-free", "plausibility pleading", None, kind, courts),
                                OLD_OPINION_KEY)

    def test_an_answer_saved_by_an_older_kit_still_answers_a_plain_opinion_search(self):
        path = os.path.join(self.dir, ".matter", "caselaw")
        os.makedirs(path, exist_ok=True)
        old = {"key": OLD_OPINION_KEY, "provider": "courtlistener-free", "query": "plausibility pleading",
               "jurisdiction": None, "limit": 3, "retrieved_at": "2026-11-01T00:00:00+00:00",
               "results": [{"authority_id": "cl:1", "citation": "550 U.S. 544", "name": "Bell Atl. Corp. v. Twombly",
                            "snippet": "", "jurisdiction": None, "provenance": {"provider": "courtlistener-free"}}]}
        with open(os.path.join(path, "searches.jsonl"), "w") as f:
            f.write(json.dumps(old) + "\n")
        rows, op = self.ask(query="Plausibility Pleading", dockets=False, limit=3, script=[])
        self.assertEqual(len(op.requests), 0)
        self.assertTrue(rows[0].provenance["saved"])
        # ...and the same words as a docket search are asked, not answered from it
        self.assertEqual(len(self.ask(query="plausibility pleading", limit=3)[1].requests), 1)

    def test_the_saved_record_says_its_kind_and_courts(self):
        self.ask(courts="msnd,mssd")
        rec = self.saved_lines()[0]
        self.assertEqual((rec["kind"], rec["courts"]), ("dockets", ["msnd", "mssd"]))
        self.assertNotIn(KEY, json.dumps(rec))

    def test_an_empty_answer_is_saved_and_a_fresh_ask_replaces_it(self):
        self.ask({"results": []})
        rows, op = self.ask(script=[])
        self.assertEqual((rows, len(op.requests)), ([], 0))
        rows, op = self.ask(BODY, fresh=True)
        self.assertEqual((len(rows), len(op.requests)), (3, 1))

    def test_a_saved_answer_works_with_search_off_and_no_key(self):
        self.ask()
        caselaw.turn_off(self.dir)
        credentials.forget_courtlistener_token()
        rows, op = self.ask(script=[])
        self.assertEqual((len(rows), len(op.requests)), (3, 0))

    def test_the_mcp_path_keeps_the_two_kinds_apart_too(self):
        self.ask()
        with mock.patch.object(cl, "get_json", return_value={"results": [OPINION_HIT]}) as g:
            rows = caselaw.search(self.dir, "agent", "qualified immunity", limit=5)
        self.assertEqual(g.call_count, 1)
        self.assertEqual(rows[0].citation, "550 U.S. 544")
        with mock.patch.object(cl, "get_json") as g:
            rows = caselaw.search(self.dir, "agent", "qualified immunity", limit=5, dockets=True)
        g.assert_not_called()
        self.assertEqual(rows[0].provenance["kind"], "docket entry")


class TestResearchList(DocketCase):
    def test_the_list_says_which_kind_and_which_courts(self):
        self.ask(courts="msnd,mssd")
        self.ask({"results": [OPINION_HIT]}, dockets=False, query="inherent authority", courts="mssd")
        self.ask({"results": [OPINION_HIT]}, dockets=False, query="plain opinions")
        self.ask({"results": []}, query="nothing here")
        rows = {r["query"]: r for r in research_log.list_searches(self.dir)}
        d, o, plain, empty = (rows[k] for k in ("qualified immunity", "inherent authority", "plain opinions", "nothing here"))
        self.assertEqual((d["source"], d["court"]), ("courtlistener docket entries", "msnd,mssd"))
        self.assertIn("3 docket entries", d["note"])
        self.assertEqual(empty["outcome"], "nothing")
        self.assertIn("0 docket entries", empty["note"])
        self.assertEqual((o["source"], o["court"]), ("courtlistener", "mssd"))
        self.assertIn("1 result", o["note"])
        self.assertIsNone(plain["court"])
        text = research_log.render_searches(list(rows.values()))
        self.assertIn("courtlistener docket entries: qualified immunity", text)
        self.assertIn("msnd,mssd", text)

    def test_an_old_record_without_kind_or_courts_is_an_opinion_search(self):
        saved_lookups.save_search(self.dir, "courtlistener-free", "kept", 5, None, [{"x": 1}])
        row = research_log.list_searches(self.dir)[0]
        self.assertEqual((row["source"], row["court"]), ("courtlistener", None))


class TestCommandLine(DocketCase):
    def env(self):
        env = dict(os.environ, PYTHONPATH=NETBLOCK, MATTER_KIT_CONFIG=self.cfg)
        env.pop("COURTLISTENER_TOKEN", None)
        return env

    def run_cli(self, *argv):
        return subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), *argv], capture_output=True, text=True,
                              env=self.env(), cwd=self._tmp.name, timeout=60, stdin=subprocess.DEVNULL)

    def test_dockets_with_record_resolved_is_refused_before_anything_is_sent(self):
        r = self.run_cli("search", self.dir, "qualified immunity", "--dockets", "--record-resolved")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refused", r.stderr)
        self.assertIn("--record-resolved", r.stderr)
        self.assertEqual(self.egress_lines(), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".matter", "caselaw", "searches.jsonl")))

    def test_a_bad_court_id_is_refused_on_the_command_line(self):
        r = self.run_cli("search", self.dir, "qualified immunity", "--court", "mssd,bad!id")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refused", r.stderr)
        self.assertEqual(self.egress_lines(), [])

    def test_dockets_without_a_key_is_refused_and_says_why(self):
        # In this process, not a child with sockets denied: the refusal happens after the adapter loads,
        # and urllib cannot load there. Anything that tried to send would reach the failing opener.
        import argparse
        import importlib.util
        credentials.forget_courtlistener_token()
        spec = importlib.util.spec_from_file_location("matter_cli_under_test", os.path.join(KIT, "matter.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        args = argparse.Namespace(case_dir=self.dir, query="qualified immunity", caller="ty", limit=5, auth="auto",
                                  fresh=False, dockets=True, court=None, record_resolved=False)

        def boom():
            raise AssertionError("a refused search opened a connection")
        with mock.patch.object(cl, "opener", boom), self.assertRaises(SystemExit) as ctx:
            cli.cmd_search(args)
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("refused:"), msg)
        self.assertIn("key", msg)
        self.assertEqual(self.egress_lines(), [])

    def test_docket_entries_print_labelled_and_never_as_opinions(self):
        self.ask(courts="exdc")
        r = self.run_cli("search", self.dir, "qualified immunity", "--dockets", "--court", "exdc")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("3 docket entries", out)
        self.assertIn("not opinions", out)
        self.assertIn("not source-checked", out)
        self.assertIn("saved in this case", out)
        self.assertIn("3:99-cv-00001", out)
        self.assertIn("entry 12", out)
        self.assertIn("1999-03-02", out)
        self.assertIn("Order on qualified immunity motion", out)
        self.assertIn("qualified immunity applies & the motion is granted", out)
        self.assertIn("https://www.courtlistener.com/docket/9001/12/acme-widgets-v-example-corp/", out)
        self.assertIn("more entries on this docket match", out)
        self.assertNotIn("<mark>", out)
        self.assertNotIn("CourtListener hit(s)", out)

    def test_no_hits_says_recap_holds_only_part_of_what_courts_filed(self):
        self.ask({"results": []}, courts="exdc")
        r = self.run_cli("search", self.dir, "qualified immunity", "--dockets", "--court", "exdc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 docket entries", r.stdout)
        self.assertIn("RECAP holds only part of what courts filed", r.stdout)

    def test_an_opinion_search_still_prints_as_before(self):
        self.ask({"results": [OPINION_HIT]}, dockets=False, query="plausibility pleading")
        r = self.run_cli("search", self.dir, "plausibility pleading")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 CourtListener hit(s)", r.stdout)
        self.assertIn("550 U.S. 544", r.stdout)

    def test_help_and_usage_header_describe_dockets_and_court(self):
        r = self.run_cli("search", "--help")
        self.assertEqual(r.returncode, 0)
        flat = " ".join(r.stdout.split())
        self.assertIn("--dockets", flat)
        self.assertIn("--court", flat)
        self.assertIn("RECAP", flat)
        self.assertIn("silently ignored", flat)
        with open(os.path.join(KIT, "matter.py")) as f:
            head = f.read().split('"""', 2)[1]
        self.assertIn("search <dir>", head)
        self.assertIn("--dockets", head)
        self.assertIn("--court", head)


class TestMcp(DocketCase):
    def mcp(self, *calls, key=True):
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

    def test_the_tool_takes_dockets_and_courts(self):
        out = self.mcp()
        tool = next(t for t in out[99]["result"]["tools"] if t["name"] == "matter.search")
        props = tool["inputSchema"]["properties"]
        self.assertEqual(props["dockets"]["type"], "boolean")
        self.assertEqual(props["courts"]["type"], "array")
        self.assertIn("RECAP", tool["description"])
        self.assertIn("not an opinion", tool["description"])

    def test_docket_entries_come_back_labelled(self):
        self.ask(courts="exdc")
        out = self.mcp(("matter.search", {"query": "qualified immunity", "dockets": True, "courts": ["exdc"]}))
        self.assertFalse(out[1]["result"].get("isError"), out[1])
        t = self.text(out, 1)
        self.assertIn("3 docket entries", t)
        self.assertIn("not opinions", t)
        self.assertIn("not source-checked", t)
        self.assertIn("3:99-cv-00001", t)
        self.assertIn("entry 12", t)
        self.assertIn("more entries on this docket match", t)
        self.assertIn("https://www.courtlistener.com/docket/9001/12/", t)
        self.assertNotIn("<mark>", t)

    def test_no_hits_says_recap_holds_only_part(self):
        self.ask({"results": []})
        t = self.text(self.mcp(("matter.search", {"query": "qualified immunity", "dockets": True})), 1)
        self.assertIn("0 docket entries", t)
        self.assertIn("RECAP holds only part of what courts filed", t)

    def test_bad_courts_are_an_error_and_send_nothing(self):
        out = self.mcp(("matter.search", {"query": "qualified immunity", "dockets": True, "courts": ["mssd", "bad!"]}),
                       ("matter.search", {"query": "qualified immunity", "courts": "mssd"}),
                       ("matter.search", {"query": "qualified immunity", "courts": 7}))
        for i in (1, 2, 3):
            self.assertTrue(out[i]["result"].get("isError"), out[i])
        self.assertEqual(self.egress_lines(), [])

    def test_no_key_replies_with_the_steps_and_sends_nothing(self):
        credentials.forget_courtlistener_token()
        t = self.text(self.mcp(("matter.search", {"query": "qualified immunity", "dockets": True})), 1)
        self.assertIn("Nothing was sent", t)
        self.assertIn("free CourtListener key", t)
        self.assertEqual(self.egress_lines(), [])

    def test_a_saved_opinion_answer_is_not_returned_for_a_docket_ask(self):
        self.ask({"results": [OPINION_HIT]}, dockets=False)
        credentials.forget_courtlistener_token()
        t = self.text(self.mcp(("matter.search", {"query": "qualified immunity", "dockets": True})), 1)
        self.assertIn("Nothing was sent", t)
        self.assertNotIn("Twombly", t)


class TestDocs(unittest.TestCase):
    def test_reference_and_changelog_describe_docket_search(self):
        with open(os.path.join(KIT, "docs", "reference.md"), encoding="utf-8") as f:
            ref = " ".join(f.read().split())
        for needle in ("--dockets", "--court", "RECAP", "silently ignored", "never source-checked"):
            self.assertIn(needle, ref)
        with open(os.path.join(KIT, "CHANGELOG.md"), encoding="utf-8") as f:
            log = f.read()
        unreleased = log.split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
        self.assertIn("### Added", unreleased)
        self.assertIn("--dockets", unreleased)


if __name__ == "__main__":
    unittest.main()
