"""Local UI: the conduct log ("Conduct log" tab). Read route, add route, status route, export route,
and the shipped page files.

Same rules as the other write routes (design 2026-10-31-local-frontend-design.md section 4): the server
sets the author and refuses a body that names one; every route goes through authorize(); a refusal
writes nothing; a write to one client's case never touches another's. The core rule is the module's:
an entry needs a source with a quote that is in the document. Synthetic data only.
Run: python3 -m unittest discover -s tests -v
"""
import csv
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webui_helpers import (KIT, OPERATOR, ServerCase, build_workspace, call, cases, direct_app,  # noqa: E402
                           facts_add_direct, ingest, quiet, shipped_text, store, tree_snapshot, webui, write)

from matterkit import conduct  # noqa: E402

TABLES = ("conduct_entries", "conduct_sources", "conduct_fact_links", "conduct_history", "conduct_routes",
          "conduct_repeats")
NOTICE = "What was observed, with sources. Not a finding, and not a legal conclusion."
MOTION = ("Acme Widgets brief in support.\n"
          "The brief of counsel for the defendant runs 40 pages, over the limit of 35.\n"
          "\f"
          "Second page: the brief attaches 9 unnumbered exhibits.\n")
ORDER = "Order. The court warned counsel for the defendant to keep every brief within 35 pages under Local Rule 99(a).\n"
LAWYER = "Lee Counsel"
SUB = "Alpha v. City/Subcases/Related-Claim"


def table_counts(case_dir):
    conn = store.connect_readonly(case_dir)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"] for t in TABLES}
    finally:
        conn.close()


def doc_id(case_dir, rel_path):
    conn = store.connect_readonly(case_dir)
    try:
        return conn.execute("SELECT id FROM documents WHERE rel_path=?", (rel_path,)).fetchone()["id"]
    finally:
        conn.close()


class ConductCase(ServerCase):
    def setUp(self):
        super().setUp()
        self.A = "Alpha v. City"
        self.url = self.case_path(self.A, "/conduct")
        write(os.path.join(self.alpha, "Filings", "motion.txt"), MOTION)
        write(os.path.join(self.alpha, "Filings", "order.txt"), ORDER)
        self.assertEqual(self.api("POST", self.case_path(self.A, "/scan"), {})[0], 200)
        self.motion = doc_id(self.alpha, "Filings/motion.txt")
        self.order = doc_id(self.alpha, "Filings/order.txt")
        self.fid = facts_add_direct(self.alpha, "The brief runs 40 pages", "ALLEGATION", [])["id"]

    def src(self, doc=None, locator="p. 1", quote="runs 40 pages"):
        return {"document_id": doc or self.motion, "locator": locator, "quote": quote}

    def body(self, **over):
        b = {"date": "2026-02-03", "by_whom": "counsel for the defendant",
             "text": "Filed a brief longer than the page limit", "bears_on": "Local Rule 99(a)",
             "sources": [self.src()]}
        b.update(over)
        return b

    def add(self, **over):
        return self.api("POST", self.url, self.body(**over))

    def add_ok(self, **over):
        status, _, data = self.add(**over)
        self.assertEqual(status, 200, data)
        return data["entry"]

    def set_status(self, entry_id, **body):
        return self.api("POST", f"{self.url}/{entry_id}/status", body)

    def get(self, q=""):
        status, _, data = self.api("GET", self.url + q)
        self.assertEqual(status, 200, data)
        return data

    def alpha_counts(self):
        return table_counts(self.alpha)

    def assertNothingWritten(self):
        self.assertEqual(self.alpha_counts(), dict.fromkeys(TABLES, 0))


class TestRead(ConductCase):
    def test_empty(self):
        data = self.get()
        self.assertEqual(data["notice"], NOTICE)
        self.assertEqual(data["conduct"], [])
        self.assertEqual(data["counts"], {"observed": 0, "raised-with-counsel": 0, "raised-with-court": 0,
                                          "ruled-on": 0, "withdrawn": 0, "active": 0})
        self.assertEqual(data["suggestions"], {"bears_on": [], "by_whom": []})

    def test_entry_fields_sources_checks_and_history(self):
        first = self.add_ok(date="2026-01-05", text="First late notice")
        self.add_ok(facts=[self.fid], repeat_of=[first["id"]], warned_by="court", warned_on="2026-01-10",
                    warning_sources=[self.src(self.order, "p. 1", "keep every brief within 35 pages")],
                    raised_then="yes", raised_how="said so", delay_days=3, expense="12.50", expense_for="printing",
                    routes=["rule-11"], sanctions_basis="Local Rule 99(c)", asked="strike the brief",
                    inference_note="stalling")
        entry = self.get()["conduct"][1]
        self.assertEqual((entry["date"], entry["by"], entry["bears_on"], entry["status"], entry["status_label"]),
                         ("2026-02-03", "counsel for the defendant", "Local Rule 99(a)", "observed", "Observed"))
        self.assertEqual(entry["created_by"], f"human:{OPERATOR}")
        self.assertEqual(entry["after_warning"], {"by": "court", "on": "2026-01-10"})
        self.assertEqual((entry["raised_then"], entry["delay_days"], entry["expense"]),
                         ("yes", 3, {"cents": 1250, "amount": "12.50", "for": "printing"}))
        self.assertEqual(entry["inference_note"], "stalling")
        self.assertEqual([r["route"] for r in entry["routes"]], ["rule-11"])
        self.assertEqual(entry["repeats"][0]["id"], first["id"])
        self.assertEqual(entry["facts"], [{"id": self.fid, "text": "The brief runs 40 pages", "label": "ALLEGATION"}])
        ev = [s for s in entry["sources"] if s["role"] == "event"][0]
        self.assertEqual((ev["rel_path"], ev["locator"], ev["quote"], ev["verdict"]),
                         ("Filings/motion.txt", "p. 1", "runs 40 pages", "exact"))
        self.assertEqual([(h["from_status"], h["to_status"], h["recorded_by"]) for h in entry["history"]],
                         [(None, "observed", f"human:{OPERATOR}")])

    def test_status_and_filters(self):
        a = self.add_ok(text="a", date="2026-01-01")
        b = self.add_ok(text="b", date="2026-01-02", by_whom="the neighbour", routes=["rule-11"],
                        bears_on="Order of March 3")
        c = self.add_ok(text="c", date="2026-01-03")
        self.set_status(b["id"], status="raised-with-court")
        self.set_status(c["id"], status="withdrawn")

        def texts(q=""):
            return [e["text"] for e in self.get(q)["conduct"]]
        self.assertEqual(texts(), ["a", "b"])
        self.assertEqual(texts("?status=active"), ["a", "b"])
        self.assertEqual(texts("?status=all"), ["a", "b", "c"])
        self.assertEqual(texts("?status=withdrawn"), ["c"])
        self.assertEqual(texts("?status=raised-with-court"), ["b"])
        self.assertEqual(texts("?status=ALL"), ["a", "b", "c"])
        self.assertEqual(texts("?by=neighbour"), ["b"])
        self.assertEqual(texts("?route=rule-11"), ["b"])
        self.assertEqual(texts("?rule=order%20of"), ["b"])
        self.assertEqual(self.get("?status=all")["counts"]["active"], 2)
        for bad in ("done", "", "open", "approved,dropped", "in%20the%20draft"):
            with self.subTest(bad=bad):
                self.assertEqual(self.api("GET", self.url + f"?status={bad}")[0], 400)
        self.assertEqual(self.api("GET", self.url + "?route=sanctions")[0], 400)
        self.assertEqual(a["status"], "observed")

    def test_values_used_before_are_offered(self):
        self.add_ok()
        self.add_ok(bears_on="Order of March 3")
        self.assertEqual(sorted(self.get()["suggestions"]["bears_on"]), ["Local Rule 99(a)", "Order of March 3"])
        self.assertEqual(self.get()["suggestions"]["by_whom"], ["counsel for the defendant"])

    def test_reads_do_not_write(self):
        self.add_ok()
        before = tree_snapshot(self.ws)
        for q in ("", "?status=all", "?status=withdrawn", "?by=x"):
            self.assertEqual(self.api("GET", self.url + q)[0], 200)
        self.assertEqual(self.api("GET", self.url + "/export")[0], 200)
        self.assertEqual(self.api("GET", self.url + "/export?format=csv&sort=rule")[0], 200)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_a_document_that_changes_changes_the_verdict_on_the_next_read(self):
        self.add_ok()
        self.assertEqual(self.get()["conduct"][0]["sources"][0]["verdict"], "exact")
        write(os.path.join(self.alpha, "Filings", "motion.txt"), "A different motion.\n")
        src = self.get()["conduct"][0]["sources"][0]
        self.assertEqual(src["verdict"], "can't check")
        self.assertIn("changed", src["note"])

    def test_hostile_text_comes_back_as_data(self):
        evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
        self.add_ok(text=evil, by_whom=evil, bears_on=evil)
        status, headers, data = self.api("GET", self.url)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        got = data["conduct"][0]
        self.assertEqual((got["text"], got["by"], got["bears_on"]), (evil, evil, evil))

    def test_store_that_predates_the_tables_reads_as_empty_and_writes_nothing(self):
        db = sqlite3.connect(store.db_path(self.alpha))
        for t in TABLES:
            db.execute(f"DROP TABLE {t}")
        db.commit()
        db.close()
        before = tree_snapshot(self.ws)
        data = self.get()
        self.assertEqual((data["conduct"], data["counts"]["active"]), ([], 0))
        status, _, exp = self.api("GET", self.url + "/export")
        self.assertEqual((status, exp["count"]), (200, 0))
        self.assertEqual(tree_snapshot(self.ws), before)
        self.add_ok(text="First entry in an old case")  # the first write creates the tables
        self.assertEqual(len(self.get()["conduct"]), 1)


class TestAdd(ConductCase):
    def test_add_with_everything(self):
        first = self.add_ok(date="2026-01-05", text="First late notice")
        status, _, data = self.add(
            facts=[self.fid], repeat_of=[first["id"]], warned_by="other-party", warned_on="2026-01-10",
            warning_sources=[self.src(self.order, "p. 1", "keep every brief within 35 pages")], raised_then="no",
            raised_how="did not say so", delay_days=4, expense="12.50", expense_for="printing",
            expense_sources=[self.src(self.motion, "p. 2", "9 unnumbered exhibits")], routes=["rule-11", "local-rule"],
            sanctions_basis="Local Rule 99(c)", asked="strike the brief", inference_note="stalling")
        self.assertEqual(status, 200)
        entry = data["entry"]
        self.assertRegex(entry["id"], r"^ce_[0-9a-f]{12}$")
        self.assertEqual((entry["status"], entry["created_by"]), ("observed", f"human:{OPERATOR}"))
        self.assertEqual(sorted(s["role"] for s in entry["sources"]), ["event", "expense", "warning"])
        self.assertEqual(self.alpha_counts(), {"conduct_entries": 2, "conduct_sources": 4, "conduct_fact_links": 1,
                                               "conduct_history": 2, "conduct_routes": 2, "conduct_repeats": 1})

    def test_the_answer_says_what_each_quote_checked_to(self):
        entry = self.add_ok(sources=[self.src(), self.src(locator="p. 2")])
        self.assertEqual([s["verdict"] for s in entry["sources"]], ["exact", "wrong page"])
        self.assertEqual(entry["sources"][1]["where"], "p. 1")

    def test_a_document_with_no_readable_text_is_allowed_and_labelled(self):
        write(os.path.join(self.alpha, "Evidence", "scan.pdf"), "%PDF-1.4\n%no text layer\n")
        self.api("POST", self.case_path(self.A, "/scan"), {})
        entry = self.add_ok(sources=[self.src(doc_id(self.alpha, "Evidence/scan.pdf"), "p. 1", "counsel declined")])
        self.assertEqual(entry["sources"][0]["verdict"], "can't check")

    def test_refusals_are_400_and_write_nothing(self):
        write(os.path.join(self.beta, "Evidence", "b.txt"), "the brief runs 40 pages, beta only\n")
        self.api("POST", self.case_path("Beta Matter", "/scan"), {})
        beta_doc = doc_id(self.beta, "Evidence/b.txt")
        bad = [
            {"sources": []}, {"sources": None}, {"sources": "x"}, {"sources": [self.src()["document_id"]]},
            {"sources": [self.src(quote=None)]}, {"sources": [self.src(quote="")]}, {"sources": [self.src(quote="   ")]},
            {"sources": [self.src(quote="...")]}, {"sources": [{"document_id": self.motion, "locator": "p. 1"}]},
            {"sources": [self.src(quote="counsel agreed to everything")]},  # not in the document
            {"sources": [self.src(), self.src(self.order, "p. 1", "no such words")]},
            {"sources": [self.src(locator="")]}, {"sources": [self.src(locator="p. 1\nINJECT")]},
            {"sources": [self.src(locator="x" * 201)]}, {"sources": [self.src(locator=5)]},
            {"sources": [{"document_id": "nope", "locator": "p. 1", "quote": "x y"}]},
            {"sources": [self.src(beta_doc)]},  # another client's document
            {"sources": [{"locator": "p. 1", "quote": "runs 40 pages"}]},
            {"sources": [{"id": self.motion, "locator": "p. 1", "quote": "runs 40 pages"}]},
            {"sources": [dict(self.src(), document_id=5)]},
            {"text": ""}, {"text": "   "}, {"text": 5}, {"text": None}, {"text": ["x"]}, {"text": "x" * 301},
            {"text": "a\nb"}, {"date": ""}, {"date": "tomorrow"}, {"date": "2026-02-30"}, {"date": 5}, {"date": None},
            {"by_whom": ""}, {"by_whom": 5}, {"bears_on": ""}, {"bears_on": None}, {"bears_on": "a\nb"},
            {"facts": ["a_nope"]}, {"facts": self.fid}, {"facts": [5]}, {"facts": {"id": self.fid}},
            {"warned_by": "court"}, {"warned_on": "2026-01-10"}, {"warned_by": "judge", "warned_on": "2026-01-10",
                                                                    "warning_sources": [self.src(self.order, "p. 1", "warned counsel")]},
            {"warned_by": "court", "warned_on": "2026-01-10", "warning_sources": [self.src(self.order, "p. 1", "the court promised")]},
            {"repeat_of": ["ce_000000000000"]}, {"repeat_of": "ce_000000000000"}, {"repeat_of": [5]},
            {"raised_then": "maybe"}, {"delay_days": -1}, {"delay_days": "soon"}, {"delay_days": 1.5},
            {"expense": "12.50"}, {"expense": "abc", "expense_for": "x"}, {"expense_for": "x"},
            {"routes": ["sanctions"]}, {"routes": "rule-11"}, {"routes": [5]},
            {"sanctions_basis": ["no"]}, {"asked": 5}, {"raised_how": "a\nb"},
            {"inference_note": 5}, {"inference_note": "x" * 1001},
        ]
        for over in bad:
            with self.subTest(over=over):
                status, _, data = self.api("POST", self.url, self.body(**over))
                self.assertEqual(status, 400, data)
                self.assertIn("error", data)
        self.assertNothingWritten()
        self.assertEqual(table_counts(self.beta), dict.fromkeys(TABLES, 0))

    def test_a_body_with_a_key_missing_is_a_400_not_a_crash(self):
        for key in ("date", "by_whom", "text", "bears_on", "sources"):
            with self.subTest(key=key):
                body = self.body()
                del body[key]
                self.assertEqual(self.api("POST", self.url, body)[0], 400)
        self.assertNothingWritten()

    def test_a_person_may_set_an_inference_note(self):
        entry = self.add_ok(inference_note="  seems to be stalling ")
        self.assertEqual(entry["inference_note"], "seems to be stalling")

    def test_json_is_required(self):
        before = tree_snapshot(self.ws)
        status, _, _ = self.api("POST", self.url, raw=b'{"text":"x"}', headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, _, _ = self.api("POST", self.url, raw=b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        status, _, _ = self.api("POST", self.url, raw=b'["x"]', headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_methods(self):
        self.assertEqual(self.api("PUT", self.url, self.body())[0], 405)
        self.assertEqual(self.api("DELETE", self.url)[0], 405)  # nothing is ever deleted
        entry = self.add_ok()
        self.assertEqual(self.api("DELETE", f"{self.url}/{entry['id']}/status")[0], 405)
        self.assertEqual(self.api("GET", f"{self.url}/{entry['id']}/status")[0], 405)
        self.assertEqual(self.api("DELETE", f"{self.url}/{entry['id']}")[0], 404)  # no such route
        self.assertEqual(self.api("POST", self.url + "/export", {})[0], 405)
        self.assertEqual(self.alpha_counts()["conduct_entries"], 1)


class TestSetStatus(ConductCase):
    def test_walk_an_entry_through_every_status(self):
        entry = self.add_ok()
        steps = [("raised-with-counsel", None, "asked in an email"),
                 ("raised-with-court", None, None),
                 ("ruled-on", "Court granted the motion to strike", "order entered"),
                 ("withdrawn", None, "entered in error"), ("observed", None, "put back")]
        for status, action, note in steps:
            with self.subTest(status=status):
                body = {"status": status}
                if action:
                    body["court_action"] = action
                if note:
                    body["note"] = note
                code, _, data = self.set_status(entry["id"], **body)
                self.assertEqual(code, 200, data)
                self.assertEqual((data["entry"]["id"], data["entry"]["status"]), (entry["id"], status))
        got = self.get("?status=all")["conduct"][0]
        self.assertEqual([(h["from_status"], h["to_status"], h["note"], h["recorded_by"]) for h in got["history"]],
                         [(None, "observed", None, f"human:{OPERATOR}"),
                          ("observed", "raised-with-counsel", "asked in an email", f"human:{OPERATOR}"),
                          ("raised-with-counsel", "raised-with-court", None, f"human:{OPERATOR}"),
                          ("raised-with-court", "ruled-on", "order entered", f"human:{OPERATOR}"),
                          ("ruled-on", "withdrawn", "entered in error", f"human:{OPERATOR}"),
                          ("withdrawn", "observed", "put back", f"human:{OPERATOR}")])
        self.assertEqual(got["court_action"], "Court granted the motion to strike")
        self.assertRegex(got["updated_at"], r"^\d{4}-\d{2}-\d{2}T")

    def test_ruled_on_needs_what_the_court_did(self):
        entry = self.add_ok()
        for body in ({"status": "ruled-on"}, {"status": "ruled-on", "court_action": ""},
                     {"status": "ruled-on", "court_action": "   "}):
            with self.subTest(body=body):
                code, _, data = self.set_status(entry["id"], **body)
                self.assertEqual(code, 400)
                self.assertIn("court", data["error"].lower())
        self.assertEqual(self.get()["conduct"][0]["status"], "observed")

    def test_refusals_are_400_and_write_nothing(self):
        entry = self.add_ok()
        self.set_status(entry["id"], status="raised-with-court")
        before = tree_snapshot(self.ws)
        for body in ({"status": "raised-with-court"}, {"status": "RAISED-WITH-COURT"}, {"status": "done"}, {"status": ""},
                     {}, {"status": None}, {"status": 5}, {"status": ["withdrawn"]}, {"status": "Raised with court"},
                     {"status": "withdrawn", "note": 5}, {"status": "withdrawn", "note": ["x"]},
                     {"status": "ruled-on", "court_action": 5}, {"status": "ruled-on", "court_action": "x" * 301}):
            with self.subTest(body=body):
                code, _, data = self.set_status(entry["id"], **body)
                self.assertEqual(code, 400, data)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_unknown_entry_is_404_and_writes_nothing(self):
        before = tree_snapshot(self.ws)
        code, _, data = self.set_status("ce_000000000000", status="withdrawn")
        self.assertEqual(code, 404)
        self.assertIn("error", data)
        for odd in ("ce_zz", "x", "..", "%2e%2e", "ce_000000000000/../facts", "am_000000000000"):
            with self.subTest(odd=odd):
                self.assertEqual(self.api("POST", f"{self.url}/{odd}/status", {"status": "withdrawn"})[0], 404)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_an_entry_id_from_another_case_changes_nothing(self):
        mine = self.add_ok()
        beta_before = tree_snapshot(self.beta)
        code, _, _ = self.api("POST", self.case_path("Beta Matter", f"/conduct/{mine['id']}/status"),
                              {"status": "withdrawn"})
        self.assertEqual(code, 404)
        self.assertEqual(tree_snapshot(self.beta), beta_before)
        self.assertEqual(self.get()["conduct"][0]["status"], "observed")


class TestExport(ConductCase):
    def seed(self):
        self.add_ok(date="2026-03-01", text="Late notice again", inference_note="seems to be stalling")
        self.add_ok(date="2026-01-05", text="First late notice")
        gone = self.add_ok(date="2026-02-01", text="Entered in error")
        self.set_status(gone["id"], status="withdrawn")

    def export(self, q=""):
        status, headers, data = self.api("GET", self.url + "/export" + q)
        return status, data

    def test_markdown_by_default_oldest_first_without_withdrawn_or_inference(self):
        self.seed()
        status, data = self.export()
        self.assertEqual(status, 200)
        self.assertEqual((data["format"], data["count"], data["notice"]), ("md", 2, NOTICE))
        self.assertTrue(data["filename"].endswith(".md"))
        self.assertIn(NOTICE, data["text"])
        self.assertLess(data["text"].index("First late notice"), data["text"].index("Late notice again"))
        self.assertNotIn("Entered in error", data["text"])
        self.assertNotIn("stalling", data["text"])
        self.assertIsNone(data["summary_text"])

    def test_options(self):
        self.seed()
        self.assertIn("Entered in error", self.export("?status=all")[1]["text"])
        self.assertIn("Inference (not an observed fact): seems to be stalling", self.export("?with_inference=1")[1]["text"])
        status, data = self.export("?format=csv")
        rows = list(csv.reader(io.StringIO(data["text"])))
        self.assertEqual((rows[0], data["filename"].endswith(".csv")), ([NOTICE], True))
        self.assertEqual([r[0] for r in rows[2:]], ["2026-01-05", "2026-03-01"])
        self.assertIn("All entries", data["summary_text"])
        status, data = self.export("?sort=rule")
        self.assertIn("## Local Rule 99(a) (2 entries)", data["text"])

    def test_bad_options_are_400(self):
        for q in ("?format=html", "?sort=size", "?status=open", "?with_inference=maybe", "?format="):
            with self.subTest(q=q):
                self.assertEqual(self.export(q)[0], 400)

    def test_an_export_is_a_read_and_writes_nothing(self):
        self.seed()
        before = tree_snapshot(self.ws)
        for q in ("", "?format=csv", "?sort=rule", "?status=all&with_inference=1"):
            self.export(q)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_the_verdict_is_looked_up_when_the_table_is_made(self):
        self.add_ok()
        self.assertNotIn("can't check", self.export()[1]["text"])
        write(os.path.join(self.alpha, "Filings", "motion.txt"), "Changed.\n")
        self.assertIn("can't check", self.export()[1]["text"])


class TestAuthorIsTheServers(ConductCase):
    def test_body_naming_an_author_is_refused_on_both_write_routes(self):
        entry = self.add_ok()
        before = tree_snapshot(self.ws)
        writes = [("POST", self.url, self.body()),
                  ("POST", f"{self.url}/{entry['id']}/status", {"status": "withdrawn"})]
        for method, path, body in writes:
            for key in sorted(webui.AUTHOR_KEYS):
                with self.subTest(path=path, key=key):
                    status, _, data = self.request(method, webui.API + path, dict(body, **{key: "Someone Else"}))
                    self.assertEqual(status, 400)
                    self.assertIn(key, data["error"])
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_stored_author_is_the_operator_everywhere(self):
        entry = self.add_ok()
        self.set_status(entry["id"], status="raised-with-court")
        got = self.get()["conduct"][0]
        self.assertEqual(got["created_by"], f"human:{OPERATOR}")
        self.assertEqual({h["recorded_by"] for h in got["history"]}, {f"human:{OPERATOR}"})

    def test_the_actor_field_is_by_whom_so_it_is_not_mistaken_for_an_author(self):
        self.assertNotIn("by_whom", webui.AUTHOR_KEYS)
        self.assertEqual(self.add_ok(by_whom="the other side")["by"], "the other side")


class TestProtections(ConductCase):
    """The routes sit behind the same token, Host, Origin and authorize() checks as the rest."""

    def routes(self):
        entry = self.add_ok(text="seed")
        return [("GET", self.url, None), ("GET", self.url + "/export", None), ("POST", self.url, self.body()),
                ("POST", f"{self.url}/{entry['id']}/status", {"status": "raised-with-court"})]

    def test_no_token_is_403_and_writes_nothing(self):
        routes = self.routes()
        before = tree_snapshot(self.ws)
        for method, path, body in routes:
            with self.subTest(route=f"{method} {path}"):
                self.assertEqual(self.request(method, webui.API + path, body, token=False)[0], 403)
                self.assertEqual(self.request(method, webui.API + path, body, token="wrong")[0], 403)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_foreign_origin_host_and_cross_site_are_403_and_write_nothing(self):
        routes = self.routes()
        before = tree_snapshot(self.ws)
        for method, path, body in routes:
            for how in ({"headers": {"Origin": "https://evil.example"}}, {"host": "evil.example"},
                        {"headers": {"Sec-Fetch-Site": "cross-site"}}):
                with self.subTest(route=f"{method} {path}", how=how):
                    self.assertEqual(self.request(method, webui.API + path, body, **how)[0], 403)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_same_origin_write_is_accepted(self):
        status, _, _ = self.api("POST", self.url, self.body(), headers={"Origin": f"http://{self.host}"})
        self.assertEqual(status, 200)

    def test_no_cors_and_the_usual_headers(self):
        for method, path, body in self.routes():
            _, headers, _ = self.api(method, path, body)
            self.assertFalse([h for h in headers if h.startswith("access-control-")])
            self.assertEqual(headers.get("content-security-policy"), webui.CSP)
            self.assertEqual(headers.get("cache-control"), "no-store")

    def test_routes_are_in_the_one_table_with_the_right_actions(self):
        actions = {(m, p.split("/conduct", 1)[1]): a for m, p, a, _ in webui.ROUTES if "/conduct" in p}
        self.assertEqual(actions, {("GET", ""): "read", ("POST", ""): "write", ("GET", "/export"): "read",
                                   ("POST", "/" + webui.CITEM + "/status"): "write"})


class DenyAllConduct(ServerCase):
    policy = staticmethod(webui.deny_all)

    def test_every_conduct_route_is_refused_and_nothing_is_written(self):
        url = self.case_path("Alpha v. City", "/conduct")
        before = tree_snapshot(self.ws)
        for method, path, body in [("GET", url, None), ("GET", url + "?status=all", None),
                                   ("GET", url + "/export", None), ("POST", url, {"text": "x"}),
                                   ("POST", f"{url}/ce_000000000000/status", {"status": "withdrawn"})]:
            with self.subTest(route=f"{method} {path}"):
                self.assertEqual(self.request(method, webui.API + path, body)[0], 403)
        self.assertEqual(tree_snapshot(self.ws), before)


class RecordingConduct(ConductCase):
    seen = []

    @staticmethod
    def policy(identity, case_id, action):
        RecordingConduct.seen.append((identity.name, case_id, action))
        return True

    def test_policy_sees_the_server_identity_the_case_and_the_action(self):
        cid = self.ids[self.A]
        RecordingConduct.seen.clear()
        self.api("GET", f"/cases/{cid}/conduct")
        _, _, data = self.api("POST", f"/cases/{cid}/conduct", self.body())
        self.api("POST", f"/cases/{cid}/conduct/{data['entry']['id']}/status", {"status": "raised-with-court"})
        self.api("GET", f"/cases/{cid}/conduct/export")
        self.assertEqual(RecordingConduct.seen, [(OPERATOR, cid, "read"), (OPERATOR, cid, "write"),
                                                 (OPERATOR, cid, "write"), (OPERATOR, cid, "read")])


class TestIsolationAndConcurrency(ConductCase):
    def test_writes_to_one_case_leave_the_other_byte_identical(self):
        beta_before = tree_snapshot(self.beta)
        entry = self.add_ok(facts=[self.fid])
        self.set_status(entry["id"], status="raised-with-court")
        self.assertEqual(tree_snapshot(self.beta), beta_before)

    def test_ui_and_cli_adds_all_land_with_their_history(self):
        n = 6
        errors = []

        def ui(i):
            status, _, data = self.add(text=f"ui entry {i}")
            if status != 200:
                errors.append(data)

        env = {k: v for k, v in os.environ.items() if k not in ("MATTER_AUTHOR", "MATTER_DIRECTED_BY")}

        def cli(i):
            r = subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), "conduct", "add", self.alpha,
                                "--date", "2026-02-03", "--by", "counsel", "--text", f"cli entry {i}",
                                "--bears-on", "Local Rule 99(a)", "--source", "Filings/motion.txt@p. 1",
                                "--quote", "runs 40 pages"], capture_output=True, text=True, env=env)
            if r.returncode:
                errors.append(r.stderr)

        threads = [threading.Thread(target=ui, args=(i,)) for i in range(n)] + \
                  [threading.Thread(target=cli, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(90)
        self.assertEqual(errors, [])
        self.assertEqual(self.alpha_counts()["conduct_entries"], 2 * n)
        self.assertEqual(self.alpha_counts()["conduct_history"], 2 * n)
        self.assertEqual({e["created_by"] for e in self.get()["conduct"]}, {f"human:{OPERATOR}", "human"})

    def test_two_people_changing_one_entry_never_lose_a_history_row(self):
        entry = self.add_ok()
        results = []

        def go(status):
            results.append(self.set_status(entry["id"], status=status)[0])
        threads = [threading.Thread(target=go, args=(s,)) for s in
                   ("raised-with-counsel", "raised-with-court", "withdrawn", "raised-with-counsel")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        got = self.get("?status=all")["conduct"][0]
        wins = results.count(200)
        self.assertGreaterEqual(wins, 1)
        self.assertTrue(all(r in (200, 400) for r in results), results)
        self.assertEqual(len(got["history"]), 1 + wins)
        for prev, cur in zip(got["history"], got["history"][1:]):
            self.assertEqual(prev["to_status"], cur["from_status"])
        self.assertEqual(got["status"], got["history"][-1]["to_status"])


def by_header(environ):
    name = environ.get("HTTP_X_TEST_USER")
    return webui.Identity(name) if name else None


def counts(case_dir):
    return table_counts(case_dir)


class Seams(unittest.TestCase):
    """The routes under the fixed frontend's conventions: the person behind a request comes from
    the server per request, a case is opened through its pin, and a subcase's reference to a parent
    document is re-hashed before it is cited."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mk-conduct-seams-")
        self.ws = os.path.join(self.tmp, "workspace")
        os.makedirs(self.ws)
        self.alpha, self.beta = build_workspace(self.ws)
        write(os.path.join(self.alpha, "Filings", "motion.txt"), MOTION)
        self.child = os.path.join(self.alpha, "Subcases", "Related-Claim")
        self.ids = {c["rel"]: c["id"] for c in cases.discover(self.ws)}
        self.a, self.b, self.sub = self.ids["Alpha v. City"], self.ids["Beta Matter"], self.ids[SUB]
        sub_id = self.sub

        def policy(identity, case_id, action):
            if identity.name == OPERATOR:
                return True
            if case_id is None:
                return action == "read"
            return case_id == sub_id and action in ("read", "write")
        self.app = direct_app(self.ws, identify=by_header, policy=policy)
        conn = store.connect(self.alpha)
        quiet(ingest.ingest_paths, conn, self.alpha, [self.alpha])
        conn.close()
        self.motion = doc_id(self.alpha, "Filings/motion.txt")
        self.memo = doc_id(self.alpha, "Evidence/memo.md")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def as_(self, who, method, path, body=None):
        return call(self.app, method, path, body, headers={"X-Test-User": who} if who else None)

    def body(self, doc, quote="runs 40 pages", **over):
        b = {"date": "2026-02-03", "by_whom": "counsel", "text": "Filed an overlong brief", "bears_on": "Local Rule 99(a)",
             "sources": [{"document_id": doc, "locator": "p. 1", "quote": quote}]}
        b.update(over)
        return b

    def add(self, case_id, who=OPERATOR, doc=None, **over):
        return self.as_(who, "POST", f"/cases/{case_id}/conduct", self.body(doc or self.motion, **over))

    def test_each_request_carries_its_own_person(self):
        # the subcase has no motion of its own: cite the parent document, as a subcase does
        facts_add_direct(self.child, "first fact", "DOCUMENTED FACT", ["parent:Evidence/memo.md"])
        conn = store.connect_readonly(self.child)
        ref = conn.execute("SELECT id FROM documents WHERE rel_path='parent:Evidence/memo.md'").fetchone()["id"]
        conn.close()
        mine = self.add(self.sub, OPERATOR, ref, quote="arrived at 9:14 PM")[1]["entry"]
        theirs = self.add(self.sub, LAWYER, ref, quote="arrived at 9:14 PM")[1]["entry"]
        self.assertEqual((mine["created_by"], theirs["created_by"]), (f"human:{OPERATOR}", f"human:{LAWYER}"))
        status, data = self.as_(LAWYER, "POST", f"/cases/{self.sub}/conduct/{mine['id']}/status",
                                {"status": "raised-with-court"})
        self.assertEqual(status, 200, data)
        self.assertEqual([h["recorded_by"] for h in data["entry"]["history"]], [f"human:{OPERATOR}", f"human:{LAWYER}"])

    def test_no_identity_is_refused_before_anything_runs(self):
        before = tree_snapshot(self.ws)
        for method, path, body in [("GET", f"/cases/{self.sub}/conduct", None),
                                   ("GET", f"/cases/{self.sub}/conduct/export", None),
                                   ("POST", f"/cases/{self.sub}/conduct", {"text": "anonymous"}),
                                   ("POST", f"/cases/{self.sub}/conduct/ce_000000000000/status", {"status": "withdrawn"})]:
            with self.subTest(route=f"{method} {path}"):
                self.assertEqual(self.as_(None, method, path, body)[0], 401)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_a_person_without_a_grant_cannot_read_or_change_the_case(self):
        made = self.add(self.a)[1]["entry"]
        before = tree_snapshot(self.ws)
        for method, path, body in [("GET", f"/cases/{self.a}/conduct", None), ("GET", f"/cases/{self.a}/conduct/export", None),
                                   ("POST", f"/cases/{self.a}/conduct", self.body(self.motion)),
                                   ("POST", f"/cases/{self.a}/conduct/{made['id']}/status", {"status": "withdrawn"})]:
            with self.subTest(route=f"{method} {path}"):
                self.assertEqual(self.as_(LAWYER, method, path, body)[0], 403)
        self.assertEqual(tree_snapshot(self.ws), before)

    def test_the_launch_operator_is_the_default(self):
        app = direct_app(self.ws)
        status, data = call(app, "POST", f"/cases/{self.a}/conduct", self.body(self.motion))
        self.assertEqual((status, data["entry"]["created_by"]), (200, f"human:{OPERATOR}"))

    def swap_matter_folder_for_a_link(self):
        outside = os.path.join(self.tmp, "outside-case")
        quiet(cases.init, outside)
        meta = os.path.join(self.beta, ".matter")
        real = cases.resolve

        def swapped(ws, cid):
            entry = real(ws, cid)
            os.rename(meta, os.path.join(self.beta, ".matter-moved"))
            os.symlink(os.path.join(outside, ".matter"), meta)
            return entry
        return outside, mock.patch.object(webui.cases, "resolve", swapped)

    def test_a_case_swapped_for_a_link_is_a_409_and_writes_nothing_there(self):
        outside, swap = self.swap_matter_folder_for_a_link()
        with swap:
            status, _ = self.as_(OPERATOR, "GET", f"/cases/{self.b}/conduct")
        self.assertEqual(status, 409)
        self.assertEqual(counts(outside), dict.fromkeys(TABLES, 0))

    def test_a_busy_store_is_a_plain_retry_message_and_writes_nothing(self):
        made = self.add(self.a)[1]["entry"]
        before = counts(self.alpha)
        holder = store.connect(self.alpha)
        holder.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(webui, "BUSY_TIMEOUT", 0.1):
                add = self.add(self.a)
                move = self.as_(OPERATOR, "POST", f"/cases/{self.a}/conduct/{made['id']}/status",
                                {"status": "raised-with-court"})
        finally:
            holder.rollback()
            holder.close()
        for status, data in (add, move):
            self.assertEqual(status, 503)
            self.assertIn("try again", data["error"].lower())
        self.assertEqual(counts(self.alpha), before)
        self.assertEqual(self.add(self.a)[0], 200)

    def test_an_unchanged_parent_document_is_cited_and_a_changed_one_is_refused(self):
        facts_add_direct(self.child, "first fact", "DOCUMENTED FACT", ["parent:Evidence/memo.md"])
        conn = store.connect_readonly(self.child)
        ref = conn.execute("SELECT id FROM documents WHERE rel_path='parent:Evidence/memo.md'").fetchone()["id"]
        conn.close()
        status, data = self.add(self.sub, OPERATOR, ref, quote="arrived at 9:14 PM")
        self.assertEqual((status, data["entry"]["sources"][0]["verdict"]), (200, "exact"))
        with open(os.path.join(self.alpha, "Evidence", "memo.md"), "a") as f:
            f.write("changed after it was referenced\n")
        before = counts(self.child)
        status, data = self.add(self.sub, OPERATOR, ref, quote="arrived at 9:14 PM")
        self.assertEqual(status, 400, data)
        self.assertIn("changed", data["error"])
        self.assertEqual(counts(self.child), before)
        os.remove(os.path.join(self.alpha, "Evidence", "memo.md"))
        self.assertEqual(self.add(self.sub, OPERATOR, ref, quote="arrived at 9:14 PM")[0], 400)
        self.assertEqual(counts(self.child), before)


class TestConductPageFiles(unittest.TestCase):
    """Static checks on the new tab. The general rules (no HTML sinks, nothing external, no inline
    script) are in test_webui_static and run over the same files."""

    @classmethod
    def setUpClass(cls):
        cls.js, cls.css = shipped_text("app.js"), shipped_text("app.css")
        start = cls.js.index("// --- conduct log")
        cls.section = cls.js[start:cls.js.index("\n// --- ", start + 1)]

    def test_the_tab_and_its_routes(self):
        self.assertIn('["conduct", "Conduct log"]', self.js)
        for route in ("/conduct", "/conduct/export", "/status`"):
            self.assertIn(route, self.section)

    def test_the_word_sanctions_is_not_a_tab_or_a_heading(self):
        tabs = self.js[self.js.index("const TABS"):self.js.index("];", self.js.index("const TABS"))]
        self.assertNotIn("anction", tabs)
        self.assertNotRegex(self.section, r'(?i)text: "[^"]*sanctions list')
        self.assertNotIn("Sanctions", self.section.replace("Possible sanctions basis", ""))

    def test_the_line_is_on_the_page(self):
        self.assertIn(NOTICE, self.section)

    def test_status_labels_match_the_module_and_each_has_a_style(self):
        for status, label in conduct.LABELS.items():
            with self.subTest(status=status):
                self.assertIn(f'"{label}"', self.section)
                self.assertIn(f'.conduct[data-status="{status}"]', self.css)

    def test_the_form_asks_for_the_quote_and_the_page_says_it_is_required(self):
        for words in ("conduct-quote", "Exact words from the document", "Add to the log", "Group by rule",
                      "Download table", "Source check"):
            with self.subTest(words=words):
                self.assertIn(words, self.section)

    def test_actions_a_person_can_take(self):
        for words in ("Raised with counsel", "Raised with court", "Ruled on", "Withdraw", "Back to observed"):
            with self.subTest(words=words):
                self.assertIn(words, self.section)

    def test_the_page_never_sends_an_author(self):
        self.assertIsNone(re.search(r"\b(%s)\s*:" % "|".join(sorted(webui.AUTHOR_KEYS)), self.section))

    def test_text_is_set_with_text_content_only(self):
        self.assertNotRegex(self.section, r"innerHTML|insertAdjacentHTML|outerHTML|eval\(|document\.write")
        self.assertNotRegex(self.section, r"\.setAttribute\(\s*['\"]on")
        self.assertGreater(self.section.count("text:"), 10)

    def test_a_late_answer_is_ignored_for_a_view_that_is_gone(self):
        self.assertIn("async function viewConduct(panel, c, alive)", self.js)
        self.assertGreaterEqual(self.section.count("alive()"), 4)

    def test_a_pending_button_cannot_be_double_clicked(self):
        self.assertIn("disabled = true", self.section)

    def test_a_download_is_a_blob_made_in_the_page_never_a_link_out(self):
        self.assertIn("new Blob(", self.section)
        self.assertIn("createObjectURL", self.section)
        self.assertNotRegex(self.section, r"https?://")


if __name__ == "__main__":
    unittest.main()
