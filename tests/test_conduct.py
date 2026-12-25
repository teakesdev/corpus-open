"""The conduct log: matterkit.conduct, and the MCP server that calls it.

A per-case log of what was observed about the other side's conduct, each entry tied to a registered
document and an exact quote. The rules (what is refused, what is shown, how a table is written)
live in matterkit/conduct.py; the CLI, the MCP server and the web UI all call it. The point of the
design: an entry cannot be saved without a source whose quote is in the document, a refusal writes
nothing, and every list and export looks the quote up again. Everything here is invented
("Acme Widgets", "counsel for the defendant", "Local Rule 99(a)").
Run: python3 -m unittest discover -s tests -v
"""
import csv
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

from matterkit import conduct, facts, store  # noqa: E402

CLEAN_ENV = {k: v for k, v in os.environ.items() if k not in ("MATTER_AUTHOR", "MATTER_DIRECTED_BY")}
TABLES = ("conduct_entries", "conduct_sources", "conduct_fact_links", "conduct_history", "conduct_routes",
          "conduct_repeats")
NOTICE = "What was observed, with sources. Not a finding, and not a legal conclusion."
MOTION = ("Acme Widgets brief in support.\n"
          "The brief of counsel for the defendant runs 40 pages, over the limit of 35.\n"
          "\f"
          "Second page: the brief attaches 9 unnumbered exhibits.\n")
ORDER = "Order. The court warned counsel for the defendant to keep every brief within 35 pages under Local Rule 99(a).\n"
EMAIL = "From the other party: please stop sending late notices. We will raise it with the court.\n"
RECEIPT = "Receipt: printing and mailing of the notice, 12.50 paid.\n"


def run_cli(*argv, check=True, env=None):
    return subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), *argv],
                          capture_output=True, text=True, check=check, env=env or CLEAN_ENV)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class ConductBase(unittest.TestCase):
    """A case with five registered documents: two with readable text, a scan with none, an email, a receipt."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "Case")
        run_cli("init", self.dir)
        write(os.path.join(self.dir, "Filings", "motion.txt"), MOTION)
        write(os.path.join(self.dir, "Filings", "order.txt"), ORDER)
        write(os.path.join(self.dir, "Correspondence", "email.txt"), EMAIL)
        write(os.path.join(self.dir, "Evidence", "receipt.txt"), RECEIPT)
        write(os.path.join(self.dir, "Evidence", "scan.pdf"), "%PDF-1.4\n%no text layer\n")
        run_cli("ingest", self.dir)
        self.conn = store.connect(self.dir)
        self.addCleanup(self.conn.close)
        self.fact = facts.add(self.conn, self.dir, "The brief runs 40 pages", "allegation")["id"]

    def doc(self, rel):
        return self.conn.execute("SELECT id FROM documents WHERE rel_path=?", (rel,)).fetchone()["id"]

    def src(self, rel="Filings/motion.txt", locator="p. 1", quote="runs 40 pages"):
        return {"document_id": self.doc(rel), "locator": locator, "quote": quote}

    def rows(self, sql, params=(), matter=None):
        conn = sqlite3.connect(os.path.join(matter or self.dir, ".matter", "matter.db"))
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def counts(self, matter=None):
        return {t: self.rows(f"SELECT COUNT(*) FROM {t}", matter=matter)[0][0] for t in TABLES}

    def assertNothingWritten(self, msg=None):
        self.assertEqual(self.counts(), dict.fromkeys(TABLES, 0), msg)

    def args(self, **over):
        kw = dict(date="2026-02-03", by_whom="counsel for the defendant",
                  text="Filed a brief longer than the page limit", bears_on="Local Rule 99(a)",
                  sources=[self.src()])
        kw.update(over)
        return kw

    def add(self, **over):
        return conduct.add(self.conn, self.dir, **self.args(**over))

    def warned(self, **over):
        kw = dict(warned_by="court", warned_on="2026-01-10",
                  warning_sources=[self.src("Filings/order.txt", "p. 1", "keep every brief within 35 pages")])
        kw.update(over)
        return kw

    def mcp(self, name, arguments, matter=None):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        p = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input=json.dumps(req) + "\n",
                           capture_output=True, text=True, env=dict(CLEAN_ENV, MATTER_DIR=matter or self.dir),
                           check=True)
        return json.loads(p.stdout.strip().splitlines()[-1])["result"]


class TestSchema(ConductBase):
    def cols(self, t):
        return [r[1] for r in self.conn.execute(f"PRAGMA table_info({t})")]

    def test_tables_are_created_by_connect(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(set(TABLES) - names, set())
        self.assertEqual(set(conduct.TABLES), set(TABLES))

    def test_entry_columns(self):
        self.assertEqual(self.cols("conduct_entries"), [
            "id", "occurred_on", "by_whom", "what", "bears_on", "sanctions_basis", "relief_asked", "court_action",
            "status", "warned_by", "warned_on", "raised_then", "raised_how", "delay_days", "expense_cents",
            "expense_for", "inference_note", "created_by", "created_at", "updated_at"])
        self.assertEqual(self.cols("conduct_sources"),
                         ["entry_id", "role", "document_id", "locator", "quote"])
        self.assertEqual(self.cols("conduct_routes"), ["entry_id", "route"])
        self.assertEqual(self.cols("conduct_repeats"), ["entry_id", "earlier_id"])
        self.assertEqual(self.cols("conduct_fact_links"), ["entry_id", "assertion_id"])
        self.assertEqual(self.cols("conduct_history"), ["id", "entry_id", "from_status", "to_status", "note",
                                                        "court_action", "recorded_by", "created_at"])

    def test_the_database_itself_rejects_bad_values(self):
        base = ("INSERT INTO conduct_entries (id,occurred_on,by_whom,what,bears_on,%s,created_by,created_at)"
                " VALUES ('x','2026-01-01','a','b','c',%s,'h','t')")
        for col, val in (("status", "'done'"), ("warned_by", "'judge'"), ("raised_then", "'maybe'"),
                         ("delay_days", "-1"), ("expense_cents", "-5")):
            with self.subTest(col=col), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(base % (col, val))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO conduct_sources (entry_id,role,document_id,locator,quote)"
                              " VALUES ('x','secret','d','l','q')")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO conduct_sources (entry_id,role,document_id,locator,quote)"
                              " VALUES ('x','event','d','l','   ')")
        self.conn.rollback()

    def test_additive_only_existing_tables_keep_their_columns(self):
        self.assertEqual([r[1] for r in self.conn.execute("PRAGMA table_info(assertions)")],
                         ["id", "text", "status", "contested_by", "created_by", "created_at"])

    def test_constants(self):
        self.assertEqual(conduct.STATUSES, ("observed", "raised-with-counsel", "raised-with-court", "ruled-on",
                                            "withdrawn"))
        self.assertEqual(conduct.ROUTES, ("rule-11", "28-usc-1927", "inherent-power", "local-rule", "other"))
        self.assertEqual(conduct.NOTICE, NOTICE)
        self.assertTrue(issubclass(conduct.ConductError, ValueError))


class TestRefusalsWriteNothing(ConductBase):
    """The core rule: no source, no quote, an unregistered document or a quote that is not there, and the
    entry is not saved. Every refusal is checked against the row counts of every conduct table."""

    def refuse(self, name, want=None, **over):
        with self.subTest(name):
            with self.assertRaises(conduct.ConductError) as cm:
                self.add(**over)
            if want:
                self.assertIn(want, str(cm.exception).lower())
            self.assertNothingWritten(name)

    def test_no_source(self):
        self.refuse("empty list", "source", sources=[])
        self.refuse("none", "source", sources=None)
        self.refuse("tuple", "source", sources=())

    def test_sources_must_be_a_list_of_typed_sources(self):
        self.refuse("a string", "source", sources="Filings/motion.txt@p. 1")
        self.refuse("a dict", "source", sources=self.src())
        self.refuse("strings inside", "source", sources=["Filings/motion.txt@p. 1"])
        self.refuse("no document id", "document", sources=[{"locator": "p. 1", "quote": "runs 40 pages"}])
        self.refuse("document id not text", "document", sources=[dict(self.src(), document_id=7)])

    def test_a_source_without_a_quote(self):
        for quote in (None, "", "   \n"):
            self.refuse(f"quote {quote!r}", "quote", sources=[self.src(quote=quote)])
        self.refuse("no quote key", "quote", sources=[{"document_id": self.doc("Filings/motion.txt"), "locator": "p. 1"}])
        self.refuse("quote not text", "quote", sources=[self.src(quote=5)])

    def test_a_quote_with_no_words_in_it(self):
        for quote in ("...", "…", "“ ”", "- - -"):
            self.refuse(f"quote {quote!r}", "words", sources=[self.src(quote=quote)])

    def test_a_source_needs_a_place_in_the_document(self):
        for locator in (None, "", "  "):
            self.refuse(f"locator {locator!r}", "page or place", sources=[self.src(locator=locator)])
        self.refuse("line break", "one", sources=[self.src(locator="p. 1\nINJECT")])
        self.refuse("too long", "one", sources=[self.src(locator="x" * 201)])

    def test_a_document_that_is_not_registered(self):
        self.refuse("unknown id", "document", sources=[dict(self.src(), document_id="nope")])
        self.refuse("good then bad", "document", sources=[self.src(), dict(self.src(), document_id="nope")])

    def test_a_quote_that_is_not_in_a_readable_document(self):
        self.refuse("not found", "not found", sources=[self.src(quote="counsel agreed to everything")])
        self.refuse("second source not found", "not found",
                    sources=[self.src(), self.src("Filings/order.txt", "p. 1", "no such words in the order")])

    def test_text_that_cannot_be_saved(self):
        self.refuse("empty", "what happened", text="")
        self.refuse("blank", "what happened", text="  \n\t ")
        self.refuse("none", "what happened", text=None)
        self.refuse("not text", "what happened", text=5)
        self.refuse("too long", "300", text="x" * 301)
        self.refuse("two lines", "one", text="line one\nline two")

    def test_a_date_that_is_not_a_day(self):
        for date in ("2026-13-01", "2026-02-30", "2026-1-5", "2026-01", "2026", "", "  ", None, "tomorrow",
                     "20260105", "2026/01/05", 20260105, "2026-01-05T10:00"):
            self.refuse(f"date {date!r}", "date", date=date)

    def test_who_and_what_rule(self):
        for who in ("", "   ", None, 5, "a\nb", "x" * 201):
            self.refuse(f"by {who!r}", "by whom", by_whom=who)
        for rule in ("", "   ", None, 5, "a\nb", "x" * 201):
            self.refuse(f"bears on {rule!r}", "rule", bears_on=rule)

    def test_optional_lines_must_be_lines(self):
        for key in ("sanctions_basis", "asked", "raised_how"):
            self.refuse(f"{key} with a line break", "one", **{key: "a\nb"})
            self.refuse(f"{key} not text", "text", **{key: 5})

    def test_unknown_fact(self):
        self.refuse("unknown fact", "fact", facts=[self.fact, "a_nope"])
        self.refuse("facts as a string", "fact", facts=self.fact)
        self.refuse("fact id not text", "fact", facts=[7])

    def test_warning_needs_all_three_parts(self):
        w = self.warned()
        self.refuse("by and date but no source", "warning", warned_by="court", warned_on="2026-01-10")
        self.refuse("by and source but no date", "warning", warned_by="court", warning_sources=w["warning_sources"])
        self.refuse("date and source but no who", "warning", warned_on="2026-01-10",
                    warning_sources=w["warning_sources"])
        self.refuse("only a source", "warning", warning_sources=w["warning_sources"])
        self.refuse("only a date", "warning", warned_on="2026-01-10")
        self.refuse("only who", "warning", warned_by="other-party")

    def test_warning_parts_must_be_valid(self):
        self.refuse("warned by a judge", "court", **self.warned(warned_by="judge"))
        self.refuse("bad warning date", "date", **self.warned(warned_on="January 10"))
        self.refuse("warning quote not found", "not found", **self.warned(
            warning_sources=[self.src("Filings/order.txt", "p. 1", "the court promised never to rule")]))
        self.refuse("warning without a quote", "quote", **self.warned(
            warning_sources=[self.src("Filings/order.txt", "p. 1", None)]))
        self.refuse("warning from an unregistered file", "document", **self.warned(
            warning_sources=[dict(self.src(), document_id="nope")]))

    def test_repeat_of_must_name_a_live_earlier_entry(self):
        self.refuse("unknown", "earlier", repeat_of=["ce_000000000000"])
        self.refuse("not a list", "earlier", repeat_of="ce_000000000000")
        self.refuse("not text", "earlier", repeat_of=[5])
        first = self.add()
        conduct.set_status(self.conn, first["id"], "withdrawn", note="entered in error")
        before = self.counts()
        with self.assertRaises(conduct.ConductError) as cm:
            self.add(repeat_of=[first["id"]])
        self.assertIn("withdrawn", str(cm.exception))
        self.assertEqual(self.counts(), before)

    def test_an_entry_cannot_repeat_itself(self):
        with mock.patch.object(conduct, "new_id", return_value="ce_aaaaaaaaaaaa"):
            with self.assertRaises(conduct.ConductError) as cm:
                self.add(repeat_of=["ce_aaaaaaaaaaaa"])
        self.assertIn("itself", str(cm.exception))
        self.assertNothingWritten()

    def test_raised_then_values(self):
        self.refuse("raised then maybe", "yes", raised_then="maybe")
        self.refuse("raised then bool", "yes", raised_then=True)

    def test_delay_days(self):
        for bad in (-1, "-1", "abc", 1.5, "1.5", True, "", [3], "3 days"):
            self.refuse(f"delay {bad!r}", "delay", delay_days=bad)

    def test_expense(self):
        for bad in ("-5", "abc", "1e3", "$5", "5.999", "1,000", "", " ", True, -5, [5]):
            self.refuse(f"expense {bad!r}", "expense", expense=bad, expense_for="printing")
        self.refuse("expense without a reason", "expense", expense="12.50")
        self.refuse("expense with a blank reason", "expense", expense="12.50", expense_for="  ")
        self.refuse("a reason without an amount", "expense", expense_for="printing")
        self.refuse("a receipt without an amount", "expense", expense_sources=[self.src("Evidence/receipt.txt", "p. 1", "12.50 paid")])
        self.refuse("a receipt whose quote is not there", "not found", expense="12.50", expense_for="printing",
                    expense_sources=[self.src("Evidence/receipt.txt", "p. 1", "paid in full 99.00")])
        self.refuse("a receipt without a quote", "quote", expense="12.50", expense_for="printing",
                    expense_sources=[self.src("Evidence/receipt.txt", "p. 1", None)])

    def test_routes(self):
        self.refuse("unknown route", "route", routes=["rule-11", "sanctions"])
        self.refuse("a string, not a list", "route", routes="rule-11")
        self.refuse("not text", "route", routes=[11])

    def test_the_inference_note_is_a_persons_not_an_agents(self):
        self.refuse("agent", "person", inference_note="seems to be stalling", by="agent:model-x")
        self.refuse("agent directed", "person", inference_note="x", by="agent:model-x; directed-by:Pat Example")
        self.refuse("not text", "inference", inference_note=5)
        self.refuse("too long", "inference", inference_note="x" * 1001)

    def test_no_author(self):
        self.refuse("blank author", "who", by="  ")
        self.refuse("no author", "who", by=None)

    def test_a_crash_between_the_entry_and_its_history_rolls_everything_back(self):
        real = conduct.new_id

        def flaky(prefix=""):
            if prefix.startswith("ch"):
                raise RuntimeError("disk full")
            return real(prefix)
        with mock.patch.object(conduct, "new_id", side_effect=flaky):
            with self.assertRaises(RuntimeError):
                self.add(facts=[self.fact], routes=["rule-11"])
        self.assertNothingWritten()
        self.assertEqual(self.add()["status"], "observed")  # and the connection is still usable


class TestAdd(ConductBase):
    def test_a_minimal_entry_writes_entry_source_and_history(self):
        r = self.add()
        self.assertRegex(r["id"], r"^ce_[0-9a-f]{12}$")
        self.assertEqual((r["status"], r["status_label"], r["created_by"]), ("observed", "Observed", "human"))
        self.assertEqual(self.counts(), {"conduct_entries": 1, "conduct_sources": 1, "conduct_fact_links": 0,
                                         "conduct_history": 1, "conduct_routes": 0, "conduct_repeats": 0})
        row = self.rows("SELECT occurred_on,by_whom,what,bears_on,sanctions_basis,relief_asked,court_action,status,"
                        "warned_by,warned_on,raised_then,raised_how,delay_days,expense_cents,expense_for,"
                        "inference_note,created_by FROM conduct_entries")[0]
        self.assertEqual(row, ("2026-02-03", "counsel for the defendant", "Filed a brief longer than the page limit",
                               "Local Rule 99(a)", None, None, None, "observed", None, None, "unknown", None, None,
                               None, None, None, "human"))
        self.assertEqual(self.rows("SELECT role,locator,quote FROM conduct_sources"),
                         [("event", "p. 1", "runs 40 pages")])
        self.assertEqual(self.rows("SELECT from_status,to_status,note,recorded_by FROM conduct_history"),
                         [(None, "observed", None, "human")])
        self.assertEqual(r["checks"][0]["verdict"], "exact")

    def test_the_result_says_what_each_quote_checked_to(self):
        r = self.add(sources=[self.src(), self.src("Filings/motion.txt", "p. 2", "9 unnumbered exhibits")])
        self.assertEqual([c["verdict"] for c in r["checks"]], ["exact", "exact"])
        self.assertEqual({c["role"] for c in r["checks"]}, {"event"})

    def test_a_document_with_no_readable_text_is_allowed_and_labelled(self):
        r = self.add(sources=[self.src("Evidence/scan.pdf", "p. 1", "counsel filed 40 pages")])
        self.assertEqual(r["checks"][0]["verdict"], "can't check")
        self.assertEqual(self.counts()["conduct_entries"], 1)
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual(e["sources"][0]["verdict"], "can't check")
        self.assertIn("no readable text", e["sources"][0]["note"])

    def test_the_wrong_page_is_saved_but_labelled(self):
        r = self.add(sources=[self.src(locator="p. 2")])
        self.assertEqual(r["checks"][0]["verdict"], "wrong page")
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual((e["sources"][0]["verdict"], e["sources"][0]["where"]), ("wrong page", "p. 1"))

    def test_text_is_stored_as_given_and_trimmed_fields_are_clean(self):
        self.add(text="  Said <b>no</b> | twice  ", by_whom="  counsel for the defendant ", bears_on=" Local Rule 99(a) ",
                 sanctions_basis=" Local Rule 99(c) ", asked="  a hearing ", raised_how="  next email ")
        row = self.rows("SELECT what,by_whom,bears_on,sanctions_basis,relief_asked,raised_how FROM conduct_entries")[0]
        self.assertEqual(row, ("Said <b>no</b> | twice", "counsel for the defendant", "Local Rule 99(a)",
                               "Local Rule 99(c)", "a hearing", "next email"))

    def test_blank_optional_fields_are_stored_as_nothing(self):
        self.add(sanctions_basis="  ", asked="", raised_how=None, raised_then=None, routes=[], facts=[],
                 repeat_of=[], delay_days=None, expense=None)
        row = self.rows("SELECT sanctions_basis,relief_asked,raised_how,raised_then,delay_days,expense_cents"
                        " FROM conduct_entries")[0]
        self.assertEqual(row, (None, None, None, "unknown", None, None))

    def test_the_same_source_twice_is_stored_once(self):
        self.add(sources=[self.src(), self.src()])
        self.assertEqual(self.counts()["conduct_sources"], 1)

    def test_everything_at_once(self):
        first = self.add(date="2026-01-05", text="First late notice")
        r = self.add(sanctions_basis="Local Rule 99(c)", asked="strike the brief", facts=[self.fact],
                     repeat_of=[first["id"]], raised_then="yes", raised_how="said so in the next email",
                     delay_days="3", expense="12.50", expense_for="printing and mailing the notice",
                     expense_sources=[self.src("Evidence/receipt.txt", "p. 1", "12.50 paid")],
                     routes=["Rule-11", "local-rule", "rule-11"], inference_note=" seems to be stalling ",
                     **self.warned())
        self.assertEqual(r["checks"][0]["role"], "event")
        self.assertEqual({(c["role"], c["verdict"]) for c in r["checks"]},
                         {("event", "exact"), ("warning", "exact"), ("expense", "exact")})
        row = self.rows("SELECT sanctions_basis,relief_asked,warned_by,warned_on,raised_then,raised_how,delay_days,"
                        "expense_cents,expense_for,inference_note FROM conduct_entries WHERE id=?", (r["id"],))[0]
        self.assertEqual(row, ("Local Rule 99(c)", "strike the brief", "court", "2026-01-10", "yes",
                               "said so in the next email", 3, 1250, "printing and mailing the notice",
                               "seems to be stalling"))
        self.assertEqual(sorted(x[0] for x in self.rows("SELECT role FROM conduct_sources WHERE entry_id=?", (r["id"],))),
                         ["event", "expense", "warning"])
        self.assertEqual(sorted(x[0] for x in self.rows("SELECT route FROM conduct_routes WHERE entry_id=?", (r["id"],))),
                         ["local-rule", "rule-11"])
        self.assertEqual(self.rows("SELECT earlier_id FROM conduct_repeats WHERE entry_id=?", (r["id"],)),
                         [(first["id"],)])
        self.assertEqual(self.rows("SELECT assertion_id FROM conduct_fact_links WHERE entry_id=?", (r["id"],)),
                         [(self.fact,)])

    def test_expense_is_kept_in_whole_cents(self):
        for amount, cents in (("125.50", 12550), ("125", 12500), ("1250.5", 125050), (125, 12500), ("0.07", 7),
                              ("0", 0), (12.5, 1250)):
            with self.subTest(amount=amount):
                r = self.add(expense=amount, expense_for="printing")
                self.assertEqual(self.rows("SELECT expense_cents FROM conduct_entries WHERE id=?", (r["id"],)),
                                 [(cents,)])

    def test_delay_days_whole_numbers(self):
        for value, stored in ((0, 0), ("0", 0), (14, 14), (" 14 ", 14)):
            with self.subTest(value=value):
                r = self.add(delay_days=value)
                self.assertEqual(self.rows("SELECT delay_days FROM conduct_entries WHERE id=?", (r["id"],)), [(stored,)])

    def test_the_author_is_recorded_as_given(self):
        r = self.add(by="agent:model-x; directed-by:Pat Example")
        self.assertEqual(r["created_by"], "agent:model-x; directed-by:Pat Example")
        self.assertEqual(self.rows("SELECT created_by FROM conduct_entries"), [("agent:model-x; directed-by:Pat Example",)])
        self.assertEqual(self.rows("SELECT recorded_by FROM conduct_history"), [("agent:model-x; directed-by:Pat Example",)])

    def test_a_person_may_set_the_inference_note(self):
        self.add(inference_note="Seems to be stalling", by="human:Pat Example")
        self.assertEqual(self.rows("SELECT inference_note FROM conduct_entries"), [("Seems to be stalling",)])

    def test_the_quote_is_checked_the_way_the_timeline_checks_it(self):
        # curly quotes, case and a line break in the middle of the words do not matter
        r = self.add(sources=[self.src(quote="RUNS  40\npages")])
        self.assertEqual(r["checks"][0]["verdict"], "exact")

    def test_a_text_file_is_cited_by_line(self):
        r = self.add(sources=[self.src(locator="L2", quote="runs 40 pages")])
        self.assertEqual(r["checks"][0]["verdict"], "exact")


class TestSourcesFromRefs(ConductBase):
    def test_pairs_each_quote_with_the_source_in_its_position(self):
        got = conduct.sources_from_refs(self.conn, ["Filings/motion.txt@p. 1", "Filings/order.txt@p. 1"],
                                        ["runs 40 pages", "within 35 pages"])
        self.assertEqual(got, [{"document_id": self.doc("Filings/motion.txt"), "locator": "p. 1",
                                "quote": "runs 40 pages"},
                               {"document_id": self.doc("Filings/order.txt"), "locator": "p. 1",
                                "quote": "within 35 pages"}])

    def test_more_quotes_than_sources_is_refused(self):
        with self.assertRaises(conduct.ConductError) as cm:
            conduct.sources_from_refs(self.conn, ["Filings/motion.txt@p. 1"], ["a", "b"])
        self.assertIn("quote", str(cm.exception))

    def test_a_source_with_no_quote_comes_back_without_one_and_add_refuses_it(self):
        got = conduct.sources_from_refs(self.conn, ["Filings/motion.txt@p. 1"], [])
        self.assertIsNone(got[0]["quote"])
        with self.assertRaises(conduct.ConductError):
            self.add(sources=got)
        self.assertNothingWritten()

    def test_an_unregistered_file_is_refused(self):
        with self.assertRaises(conduct.ConductError) as cm:
            conduct.sources_from_refs(self.conn, ["nope.txt@p. 1"], ["x"])
        self.assertIn("not a document registered", str(cm.exception))

    def test_refs_must_be_a_list(self):
        for bad in ("Filings/motion.txt@p. 1", None, {"a": 1}):
            with self.subTest(bad=bad), self.assertRaises(conduct.ConductError):
                conduct.sources_from_refs(self.conn, bad, [])

    def test_no_locator_is_passed_on_as_none(self):
        got = conduct.sources_from_refs(self.conn, ["Filings/motion.txt"], ["runs 40 pages"])
        self.assertIsNone(got[0]["locator"])


class TestList(ConductBase):
    def test_oldest_first_then_in_the_order_added(self):
        late = self.add(date="2026-03-01", text="late")
        early = self.add(date="2026-01-01", text="early")
        same_a = self.add(date="2026-02-01", text="same day, first")
        same_b = self.add(date="2026-02-01", text="same day, second")
        got = conduct.list_(self.conn, self.dir)
        self.assertEqual([e["id"] for e in got], [early["id"], same_a["id"], same_b["id"], late["id"]])

    def test_the_entry_as_a_front_end_gets_it(self):
        first = self.add(date="2026-01-05", text="First late notice")
        self.add(facts=[self.fact], repeat_of=[first["id"]], raised_then="no", raised_how="did not say so",
                 delay_days=3, expense="12.50", expense_for="printing", routes=["rule-11", "other"],
                 sanctions_basis="Local Rule 99(c)", asked="strike the brief", inference_note="stalling",
                 expense_sources=[self.src("Evidence/receipt.txt", "p. 1", "12.50 paid")], **self.warned())
        e = conduct.list_(self.conn, self.dir)[1]
        self.assertEqual((e["date"], e["by"], e["text"], e["bears_on"]),
                         ("2026-02-03", "counsel for the defendant", "Filed a brief longer than the page limit",
                          "Local Rule 99(a)"))
        self.assertEqual((e["status"], e["status_label"], e["created_by"]), ("observed", "Observed", "human"))
        self.assertEqual((e["sanctions_basis"], e["asked"], e["court_action"]), ("Local Rule 99(c)", "strike the brief", None))
        self.assertEqual(e["warned"], {"by": "court", "on": "2026-01-10"})
        self.assertEqual(e["after_warning"], {"by": "court", "on": "2026-01-10"})
        self.assertEqual((e["raised_then"], e["raised_how"], e["delay_days"]), ("no", "did not say so", 3))
        self.assertEqual(e["expense"], {"cents": 1250, "amount": "12.50", "for": "printing"})
        self.assertEqual(e["inference_note"], "stalling")
        self.assertEqual([r["route"] for r in e["routes"]], ["rule-11", "other"])
        self.assertEqual(e["routes"][0]["label"], "Rule 11")
        self.assertEqual(e["repeats"], [{"id": first["id"], "date": "2026-01-05", "text": "First late notice",
                                         "status": "observed"}])
        self.assertEqual([f["id"] for f in e["facts"]], [self.fact])
        roles = [s["role"] for s in e["sources"]]
        self.assertEqual(sorted(roles), ["event", "expense", "warning"])
        ev = next(s for s in e["sources"] if s["role"] == "event")
        self.assertEqual((ev["rel_path"], ev["locator"], ev["quote"], ev["verdict"], ev["where"]),
                         ("Filings/motion.txt", "p. 1", "runs 40 pages", "exact", "p. 1"))
        self.assertEqual(len(e["history"]), 1)
        self.assertRegex(e["created_at"], r"^\d{4}-\d{2}-\d{2}T")

    def test_an_entry_without_the_extras_says_so_with_nothing(self):
        self.add()
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual((e["warned"], e["after_warning"], e["expense"], e["delay_days"], e["inference_note"]),
                         (None, None, None, None, None))
        self.assertEqual((e["raised_then"], e["routes"], e["repeats"], e["facts"]), ("unknown", [], [], []))

    def test_the_default_leaves_out_withdrawn_entries(self):
        keep, gone = self.add(text="keep"), self.add(text="gone")
        conduct.set_status(self.conn, gone["id"], "withdrawn", note="entered in error")
        self.assertEqual([e["text"] for e in conduct.list_(self.conn, self.dir)], ["keep"])
        self.assertEqual([e["text"] for e in conduct.list_(self.conn, self.dir, "active")], ["keep"])
        self.assertEqual(sorted(e["text"] for e in conduct.list_(self.conn, self.dir, "all")), ["gone", "keep"])
        self.assertEqual([e["text"] for e in conduct.list_(self.conn, self.dir, "withdrawn")], ["gone"])
        self.assertEqual(conduct.list_(self.conn, self.dir, "ruled-on"), [])
        self.assertEqual(keep["status"], "observed")

    def test_filters_by_status_spelling_are_forgiven_but_unknown_ones_are_refused(self):
        self.add()
        self.assertEqual(len(conduct.list_(self.conn, self.dir, " OBSERVED ")), 1)
        for bad in ("done", "", None, 5, "open"):
            with self.subTest(bad=bad), self.assertRaises(conduct.ConductError):
                conduct.list_(self.conn, self.dir, bad)

    def test_filter_by_whom_route_and_rule(self):
        self.add(text="a", by_whom="Counsel for the defendant", routes=["rule-11"])
        self.add(text="b", by_whom="the plaintiff's neighbour", bears_on="Order of March 3", routes=["local-rule"])
        self.add(text="c", by_whom="counsel for the defendant", bears_on="local   rule 99(A)")

        def texts(**kw):
            return sorted(e["text"] for e in conduct.list_(self.conn, self.dir, **kw))
        self.assertEqual(texts(by="COUNSEL"), ["a", "c"])
        self.assertEqual(texts(by="neighbour"), ["b"])
        self.assertEqual(texts(route="rule-11"), ["a"])
        self.assertEqual(texts(route="Local-Rule"), ["b"])
        self.assertEqual(texts(rule="LOCAL RULE 99(a)"), ["a", "c"])
        self.assertEqual(texts(rule="order of"), ["b"])
        self.assertEqual(texts(by="counsel", rule="99(a)", route="rule-11"), ["a"])
        self.assertEqual(texts(by="nobody"), [])
        for bad in (dict(route="sanctions"), dict(by=5), dict(rule=5), dict(route=5)):
            with self.subTest(bad=bad), self.assertRaises(conduct.ConductError):
                conduct.list_(self.conn, self.dir, **bad)

    def test_after_a_warning_means_the_warning_came_first(self):
        before = self.add(date="2026-01-09", **self.warned(warned_on="2026-01-10"))
        same = self.add(date="2026-01-10", **self.warned(warned_on="2026-01-10"))
        after = self.add(date="2026-01-11", **self.warned(warned_on="2026-01-10"))
        other = self.add(date="2026-01-12", **self.warned(warned_by="other-party", warned_on="2026-01-10"))
        plain = self.add(date="2026-01-13")
        got = {e["id"]: e["after_warning"] for e in conduct.list_(self.conn, self.dir)}
        self.assertIsNone(got[before["id"]])
        self.assertIsNone(got[same["id"]])
        self.assertEqual(got[after["id"]], {"by": "court", "on": "2026-01-10"})
        self.assertEqual(got[other["id"]], {"by": "other-party", "on": "2026-01-10"})
        self.assertIsNone(got[plain["id"]])

    def test_a_document_that_changes_changes_the_verdict(self):
        self.add()
        self.assertEqual(conduct.list_(self.conn, self.dir)[0]["sources"][0]["verdict"], "exact")
        write(os.path.join(self.dir, "Filings", "motion.txt"), "A different motion with different words.\n")
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual(e["sources"][0]["verdict"], "can't check")
        self.assertIn("changed", e["sources"][0]["note"])

    def test_a_missing_file_is_cant_check_not_a_crash(self):
        self.add()
        os.remove(os.path.join(self.dir, "Filings", "motion.txt"))
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual(e["sources"][0]["verdict"], "can't check")
        self.assertIn("missing", e["sources"][0]["note"])

    def test_the_row_in_the_database_is_not_what_is_shown_as_the_verdict(self):
        # nothing about a check is stored: no verdict column anywhere in the conduct tables
        for t in TABLES:
            self.assertNotIn("verdict", [r[1] for r in self.conn.execute(f"PRAGMA table_info({t})")])

    def test_hostile_text_comes_back_as_data(self):
        evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
        self.add(text=evil, by_whom=evil, bears_on=evil)
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual((e["text"], e["by"], e["bears_on"]), (evil, evil, evil))

    def test_empty_log(self):
        self.assertEqual(conduct.list_(self.conn, self.dir), [])
        self.assertEqual(conduct.list_(self.conn, self.dir, "all"), [])

    def test_a_list_writes_nothing(self):
        self.add(**self.warned())
        before = read_bytes(os.path.join(self.dir, ".matter", "matter.db"))
        for status in ("active", "all", "withdrawn"):
            conduct.list_(self.conn, self.dir, status)
        self.conn.commit()
        self.assertEqual(self.counts()["conduct_entries"], 1)
        self.assertEqual(read_bytes(os.path.join(self.dir, ".matter", "matter.db")), before)

    def test_get_one_entry(self):
        r = self.add()
        self.assertEqual(conduct.get(self.conn, self.dir, r["id"])["id"], r["id"])
        self.assertIsNone(conduct.get(self.conn, self.dir, "ce_000000000000"))

    def test_values_used_before_are_offered_for_the_next_entry(self):
        self.add(bears_on="Local Rule 99(a)")
        self.add(bears_on="Local Rule 99(a)", by_whom="the plaintiff's neighbour")
        self.add(bears_on="Order of March 3")
        got = conduct.suggestions(self.conn)
        self.assertEqual(got["bears_on"][0], "Local Rule 99(a)")  # most used first
        self.assertEqual(sorted(got["bears_on"]), ["Local Rule 99(a)", "Order of March 3"])
        self.assertEqual(got["by_whom"][0], "counsel for the defendant")


class TestOldStore(unittest.TestCase):
    """A store written before the conduct tables existed."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "Old")
        os.makedirs(os.path.join(self.dir, ".matter"))
        self.assertIn("CREATE TABLE IF NOT EXISTS conduct_entries", store.SCHEMA)
        legacy = sqlite3.connect(store.db_path(self.dir))
        legacy.executescript(store.SCHEMA.split("CREATE TABLE IF NOT EXISTS conduct_entries")[0])
        legacy.commit()
        legacy.close()

    def tables(self):
        c = sqlite3.connect(store.db_path(self.dir))
        try:
            return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            c.close()

    def test_the_fixture_really_lacks_the_tables(self):
        self.assertNotIn("conduct_entries", self.tables())

    def test_readonly_list_get_counts_and_export_do_not_crash_and_write_nothing(self):
        before = read_bytes(store.db_path(self.dir))
        conn = store.connect_readonly(self.dir)
        try:
            for flt in ("active", "all", "observed"):
                self.assertEqual(conduct.list_(conn, self.dir, flt), [])
            self.assertIsNone(conduct.get(conn, self.dir, "ce_000000000000"))
            self.assertEqual(conduct.counts(conn), {"observed": 0, "raised-with-counsel": 0, "raised-with-court": 0,
                                                    "ruled-on": 0, "withdrawn": 0, "active": 0})
            self.assertEqual(conduct.suggestions(conn), {"bears_on": [], "by_whom": []})
            self.assertEqual(conduct.export(conn, self.dir)["count"], 0)
        finally:
            conn.close()
        self.assertEqual(read_bytes(store.db_path(self.dir)), before)
        self.assertNotIn("conduct_entries", self.tables())

    def test_a_readwrite_connect_creates_the_tables_and_keeps_old_rows(self):
        c = sqlite3.connect(store.db_path(self.dir))
        c.execute("INSERT INTO assertions (id,text,status,created_by,created_at) VALUES ('a_old','Old fact','UNKNOWN','h','t')")
        c.commit()
        c.close()
        conn = store.connect(self.dir)
        try:
            self.assertEqual(set(TABLES) - self.tables(), set())
            self.assertEqual(conn.execute("SELECT text FROM assertions").fetchone()["text"], "Old fact")
        finally:
            conn.close()
        store.connect(self.dir).close()  # and a second connect is harmless


class TestSetStatus(ConductBase):
    def test_each_move_updates_the_entry_and_appends_history_with_who_when_and_why(self):
        r = self.add()
        steps = [("raised-with-counsel", None, "asked in an email"), ("raised-with-court", None, None),
                 ("ruled-on", "Court granted the motion to strike", "order entered"), ("withdrawn", None, "entered in error"),
                 ("observed", None, "put back")]
        for status, action, note in steps:
            with self.subTest(status=status):
                out = conduct.set_status(self.conn, r["id"], status, court_action=action, note=note, by="human:Pat Example")
                self.assertEqual((out["id"], out["status"], out["recorded_by"]), (r["id"], status, "human:Pat Example"))
        hist = self.rows("SELECT from_status,to_status,note,court_action,recorded_by,created_at FROM conduct_history"
                         " ORDER BY created_at, rowid")
        self.assertEqual([h[:5] for h in hist], [
            (None, "observed", None, None, "human"),
            ("observed", "raised-with-counsel", "asked in an email", None, "human:Pat Example"),
            ("raised-with-counsel", "raised-with-court", None, None, "human:Pat Example"),
            ("raised-with-court", "ruled-on", "order entered", "Court granted the motion to strike", "human:Pat Example"),
            ("ruled-on", "withdrawn", "entered in error", None, "human:Pat Example"),
            ("withdrawn", "observed", "put back", None, "human:Pat Example")])
        self.assertTrue(all(re.match(r"^\d{4}-\d{2}-\d{2}T", h[5]) for h in hist))
        (e,) = conduct.list_(self.conn, self.dir)
        self.assertEqual((e["status"], e["court_action"]), ("observed", "Court granted the motion to strike"))
        self.assertEqual(len(e["history"]), 6)
        self.assertEqual(e["history"][3]["court_action"], "Court granted the motion to strike")
        self.assertRegex(e["updated_at"], r"^\d{4}-\d{2}-\d{2}T")

    def test_return_value(self):
        r = self.add()
        out = conduct.set_status(self.conn, r["id"], "raised-with-court", note="  filed a motion  ")
        self.assertEqual(set(out), {"id", "from_status", "status", "status_label", "note", "court_action",
                                    "recorded_by", "created_at"})
        self.assertEqual((out["from_status"], out["status_label"], out["note"], out["recorded_by"]),
                         ("observed", "Raised with court", "filed a motion", "human"))

    def test_ruled_on_needs_what_the_court_did(self):
        r = self.add()
        before = self.rows("SELECT * FROM conduct_history")
        for action in (None, "", "   "):
            with self.subTest(action=action), self.assertRaises(conduct.ConductError) as cm:
                conduct.set_status(self.conn, r["id"], "ruled-on", court_action=action)
            self.assertIn("court", str(cm.exception).lower())
        self.assertEqual(self.rows("SELECT * FROM conduct_history"), before)
        self.assertEqual(self.rows("SELECT status,court_action FROM conduct_entries"), [("observed", None)])

    def test_a_court_action_already_on_the_entry_is_enough_when_it_is_ruled_on_again(self):
        r = self.add()
        conduct.set_status(self.conn, r["id"], "ruled-on", court_action="Denied")
        conduct.set_status(self.conn, r["id"], "raised-with-court")
        out = conduct.set_status(self.conn, r["id"], "ruled-on")
        self.assertEqual(out["status"], "ruled-on")

    def test_the_court_action_can_be_noted_at_another_status_too(self):
        r = self.add()
        conduct.set_status(self.conn, r["id"], "raised-with-court", court_action="Set a hearing for March 3")
        self.assertEqual(self.rows("SELECT court_action FROM conduct_entries"), [("Set a hearing for March 3",)])

    def test_blank_note_is_stored_as_nothing(self):
        r = self.add()
        conduct.set_status(self.conn, r["id"], "raised-with-court", note="   ")
        self.assertEqual(self.rows("SELECT note FROM conduct_history WHERE to_status='raised-with-court'"), [(None,)])

    def test_refusals_write_nothing(self):
        r = self.add()
        conduct.set_status(self.conn, r["id"], "raised-with-court")
        before_hist = self.rows("SELECT * FROM conduct_history ORDER BY rowid")
        before_entry = self.rows("SELECT * FROM conduct_entries")
        cases = [("unknown id", ("ce_000000000000", "withdrawn")), ("empty id", ("", "withdrawn")),
                 ("none id", (None, "withdrawn")), ("same status", (r["id"], "raised-with-court")),
                 ("same status, other spelling", (r["id"], "RAISED-WITH-COURT")),
                 ("invalid status", (r["id"], "done")), ("empty status", (r["id"], "")), ("none status", (r["id"], None)),
                 ("number status", (r["id"], 3)), ("list status", (r["id"], ["withdrawn"])),
                 ("label, not a status", (r["id"], "Raised with court")),
                 ("note not text", (r["id"], "withdrawn", 5)),
                 ("court action not text", (r["id"], "ruled-on", None, 5)),
                 ("court action too long", (r["id"], "ruled-on", None, "x" * 301)),
                 ("court action with a line break", (r["id"], "ruled-on", None, "a\nb"))]
        for name, args in cases:
            with self.subTest(name):
                kw = {}
                if len(args) > 2:
                    kw["note"] = args[2]
                if len(args) > 3:
                    kw["court_action"] = args[3]
                with self.assertRaises(conduct.ConductError):
                    conduct.set_status(self.conn, args[0], args[1], **kw)
                self.assertEqual(self.rows("SELECT * FROM conduct_history ORDER BY rowid"), before_hist)
                self.assertEqual(self.rows("SELECT * FROM conduct_entries"), before_entry)

    def test_unknown_id_has_its_own_kind_so_a_front_end_can_say_not_found(self):
        with self.assertRaises(conduct.ConductError) as cm:
            conduct.set_status(self.conn, "ce_000000000000", "withdrawn")
        self.assertEqual(cm.exception.kind, "not-found")
        with self.assertRaises(conduct.ConductError) as cm:
            conduct.set_status(self.conn, None, "withdrawn")
        self.assertEqual(cm.exception.kind, "not-found")

    def test_an_agent_cannot_change_a_status(self):
        r = self.add()
        before = self.rows("SELECT * FROM conduct_history")
        for by in ("agent", "agent:model-x", "agent:model-x; directed-by:Pat Example"):
            with self.subTest(by=by), self.assertRaises(conduct.ConductError) as cm:
                conduct.set_status(self.conn, r["id"], "withdrawn", by=by)
            self.assertIn("person", str(cm.exception))
        self.assertEqual(self.rows("SELECT * FROM conduct_history"), before)
        self.assertEqual(self.rows("SELECT status FROM conduct_entries"), [("observed",)])

    def test_a_change_made_by_someone_else_in_between_is_refused_not_overwritten(self):
        r = self.add()
        with mock.patch.object(conduct, "_status_of", return_value="observed"):
            other = store.connect(self.dir)
            conduct.set_status(other, r["id"], "raised-with-court", by="human:Lee")
            other.close()
            with self.assertRaises(conduct.ConductError) as cm:
                conduct.set_status(self.conn, r["id"], "withdrawn", by="human:Pat")
        self.assertIn("changed", str(cm.exception))
        self.assertEqual(self.rows("SELECT status FROM conduct_entries"), [("raised-with-court",)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM conduct_history")[0][0], 2)

    def test_nothing_is_ever_deleted(self):
        r = self.add(facts=[self.fact], routes=["rule-11"], **self.warned())
        before = self.counts()
        conduct.set_status(self.conn, r["id"], "withdrawn", note="entered in error")
        after = self.counts()
        self.assertEqual({t: after[t] - before[t] for t in TABLES},
                         {"conduct_entries": 0, "conduct_sources": 0, "conduct_fact_links": 0, "conduct_history": 1,
                          "conduct_routes": 0, "conduct_repeats": 0})
        self.assertEqual(conduct.list_(self.conn, self.dir), [])
        (e,) = conduct.list_(self.conn, self.dir, "all")
        self.assertEqual((e["status"], len(e["sources"])), ("withdrawn", 2))

    def test_a_status_change_does_not_touch_what_was_observed(self):
        r = self.add(**self.warned())
        before = self.rows("SELECT occurred_on,by_whom,what,bears_on,created_by,created_at FROM conduct_entries")
        conduct.set_status(self.conn, r["id"], "ruled-on", court_action="Granted")
        self.assertEqual(self.rows("SELECT occurred_on,by_whom,what,bears_on,created_by,created_at FROM conduct_entries"),
                         before)


class TestCounts(ConductBase):
    def test_counts(self):
        self.assertEqual(conduct.counts(self.conn), {"observed": 0, "raised-with-counsel": 0, "raised-with-court": 0,
                                                     "ruled-on": 0, "withdrawn": 0, "active": 0})
        a, b, c = self.add(), self.add(), self.add()
        conduct.set_status(self.conn, b["id"], "raised-with-court")
        conduct.set_status(self.conn, c["id"], "withdrawn")
        self.assertEqual(conduct.counts(self.conn), {"observed": 1, "raised-with-counsel": 0, "raised-with-court": 1,
                                                     "ruled-on": 0, "withdrawn": 1, "active": 2})
        self.assertEqual(a["status"], "observed")


class TestParentReference(ConductBase):
    """In a subcase a source may be a reference to a parent document; it is re-hashed first."""

    def test_the_module_rehashes_a_parent_reference_before_writing(self):
        from matterkit import subcase
        with mock.patch.object(subcase, "resolve_parent_sources", side_effect=subcase.SubcaseError("parent changed")) as m:
            with self.assertRaises(subcase.SubcaseError):
                self.add()
        self.assertTrue(m.called)
        self.assertNothingWritten()


class TestExport(ConductBase):
    def seed(self):
        """Three entries out of order, one withdrawn, one with a warning and an expense, one with an inference."""
        self.late = self.add(date="2026-03-01", text="Late notice again, | twice", by_whom="counsel for the defendant",
                             bears_on="Local Rule 99(a)", inference_note="seems to be stalling", delay_days=4,
                             expense="12.50", expense_for="printing", routes=["rule-11", "local-rule"],
                             sanctions_basis="Local Rule 99(c)", **self.warned(warned_on="2026-01-10"))
        self.early = self.add(date="2026-01-05", text="First late notice", bears_on="Local Rule 99(a)")
        self.mid = self.add(date="2026-02-03", text="Second late notice", bears_on="Order of March 3",
                            by_whom="the plaintiff's neighbour",
                            sources=[self.src("Correspondence/email.txt", "p. 1", "please stop sending late notices")])
        self.gone = self.add(date="2026-02-10", text="Entered in error")
        conduct.set_status(self.conn, self.gone["id"], "withdrawn", note="entered in error")

    def md_rows(self, text):
        """The data rows of the first table in `text`: each as its list of cells."""
        lines = [ln for ln in text.splitlines() if ln.startswith("| ") and not ln.startswith("| ---")][1:]
        return [ln[2:-2].split(" | ") for ln in lines]

    def test_markdown_carries_the_line_and_lists_oldest_first_without_withdrawn(self):
        self.seed()
        out = conduct.export(self.conn, self.dir)
        text = out["text"]
        self.assertEqual(out["count"], 3)
        self.assertIn(NOTICE, text)
        rows = self.md_rows(text)
        self.assertEqual([r[0] for r in rows], ["2026-01-05", "2026-02-03", "2026-03-01"])
        self.assertNotIn("Entered in error", text)
        self.assertIn("Entered in error", conduct.export(self.conn, self.dir, status="all")["text"])
        self.assertEqual(len(self.md_rows(conduct.export(self.conn, self.dir, status="withdrawn")["text"])), 1)

    def test_markdown_columns_and_what_each_cell_says(self):
        self.seed()
        text = conduct.export(self.conn, self.dir)["text"]
        header = next(ln for ln in text.splitlines() if ln.startswith("| Date"))
        for col in ("Date", "By", "What happened", "Rule/order", "Source and quote", "Source check", "Status",
                    "Asked / court did", "Possible sanctions basis", "Warning", "Repeats", "Raised at the time",
                    "Delay (as stated by the person)", "Expense (as stated by the person)",
                    "Could support (a legal judgment, not a finding)"):
            self.assertIn(col, header)
        self.assertNotIn("Inference", header)
        self.assertIn("Filings/motion.txt, p. 1", text)
        self.assertIn("“runs 40 pages”", text)
        self.assertIn("exact", text)
        self.assertIn("Court warned on 2026-01-10: Filings/order.txt, p. 1", text)
        self.assertIn("4 days (as stated by the person)", text)
        self.assertIn("$12.50 for printing (as stated by the person)", text)
        self.assertIn("Rule 11", text)
        self.assertIn("Local rule", text)

    def test_every_view_says_the_columns_judgements_are_not_findings(self):
        self.seed()
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("a legal judgment, not a finding", text)
        self.assertIn("Observed", text)

    def test_the_source_check_is_shown_for_each_source(self):
        self.add(sources=[self.src(), self.src("Evidence/scan.pdf", "p. 1", "counsel filed 40 pages"),
                          self.src("Filings/motion.txt", "p. 2", "runs 40 pages")])
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("exact", text)
        self.assertIn("can't check", text)
        self.assertIn("wrong page", text)

    def test_a_document_that_changes_changes_the_exported_verdict(self):
        self.add()
        self.assertNotIn("can't check", conduct.export(self.conn, self.dir)["text"])
        write(os.path.join(self.dir, "Filings", "motion.txt"), "Changed after the entry was written.\n")
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("can't check", text)
        self.assertIn("changed after it was registered", text)
        rows = list(csv.reader(io.StringIO(conduct.export(self.conn, self.dir, fmt="csv")["text"])))
        self.assertIn("can't check", rows[2][5])

    def test_csv_starts_with_the_line_then_the_columns_then_one_row_per_entry(self):
        self.seed()
        out = conduct.export(self.conn, self.dir, fmt="csv")
        rows = list(csv.reader(io.StringIO(out["text"])))
        self.assertEqual(rows[0], [NOTICE])
        self.assertEqual(rows[1][:9], ["Date", "By", "What happened", "Rule/order", "Source and quote",
                                       "Source check", "Status", "Asked / court did", "Possible sanctions basis"])
        self.assertEqual([r[0] for r in rows[2:]], ["2026-01-05", "2026-02-03", "2026-03-01"])
        self.assertTrue(all(len(r) == len(rows[1]) for r in rows[2:]))
        self.assertEqual(out["count"], 3)

    def test_pipes_newlines_and_formula_characters_are_escaped(self):
        self.add(text="+SUM(1) | b", by_whom="=HYPERLINK(\"x\")", bears_on="-1+1", sanctions_basis="@cmd",
                 inference_note="line one\nline two | =x")
        md = conduct.export(self.conn, self.dir, with_inference=True)["text"]
        (cells,) = self.md_rows(md)
        self.assertEqual(len(cells), len(conduct.COLUMNS) + 1)  # an escaped pipe never splits a cell
        self.assertEqual(cells[2], "'+SUM(1) \\| b")
        self.assertEqual(cells[1], "'=HYPERLINK(\"x\")")
        self.assertEqual(cells[3], "'-1+1")
        self.assertEqual(cells[8], "'@cmd")
        self.assertNotIn("\nline two", md)
        self.assertIn("line one line two \\| =x", md)
        rows = list(csv.reader(io.StringIO(conduct.export(self.conn, self.dir, fmt="csv", with_inference=True)["text"])))
        data = rows[2]
        self.assertEqual(data[1:4], ["'=HYPERLINK(\"x\")", "'+SUM(1) | b", "'-1+1"])
        self.assertEqual(data[8], "'@cmd")
        self.assertEqual(data[-1], "Inference (not an observed fact): line one line two | =x")
        for cell in data:
            self.assertNotIn("\n", cell)
            self.assertFalse(cell[:1] in ("=", "+", "-", "@", "\t", "\r"), cell)

    def test_the_cell_escaper(self):
        self.assertEqual(conduct.escape_cell("a|b", "md"), "a\\|b")
        self.assertEqual(conduct.escape_cell("a|b", "csv"), "a|b")
        self.assertEqual(conduct.escape_cell("a\r\nb\nc", "md"), "a b c")
        self.assertEqual(conduct.escape_cell("a\r\nb\nc", "csv"), "a b c")
        for lead in ("=", "+", "-", "@", "\t=", "\r=", "\n="):
            for fmt in ("md", "csv"):
                with self.subTest(lead=lead, fmt=fmt):
                    self.assertTrue(conduct.escape_cell(lead + "x", fmt).startswith("'"))
        self.assertEqual(conduct.escape_cell("2026-01-05", "csv"), "2026-01-05")
        self.assertEqual(conduct.escape_cell(None, "csv"), "")
        self.assertEqual(conduct.escape_cell("<b>x</b>", "md"), "&lt;b&gt;x&lt;/b&gt;")

    def test_csv_quotes_and_commas_survive_a_round_trip(self):
        self.add(text='He said, "no", and "no" again', by_whom="counsel, for the defendant")
        rows = list(csv.reader(io.StringIO(conduct.export(self.conn, self.dir, fmt="csv")["text"])))
        self.assertEqual(rows[2][1:3], ["counsel, for the defendant", 'He said, "no", and "no" again'])

    def test_the_inference_note_is_left_out_unless_asked_for(self):
        self.seed()
        for fmt in ("md", "csv"):
            with self.subTest(fmt=fmt):
                plain = conduct.export(self.conn, self.dir, fmt=fmt)["text"]
                self.assertNotIn("stalling", plain)
                self.assertNotIn("Inference", plain)
                full = conduct.export(self.conn, self.dir, fmt=fmt, with_inference=True)["text"]
                self.assertIn("Inference (not an observed fact): seems to be stalling", full)

    def test_sort_by_rule_groups_repeats_together_with_a_summary_each(self):
        self.seed()
        self.add(date="2026-02-20", text="Third late notice", bears_on="  local   RULE 99(A) ", by_whom="counsel",
                 **self.warned(warned_by="other-party", warned_on="2026-02-01"), delay_days=6,
                 expense="7.50", expense_for="postage")
        self.add(date="2026-02-25", text="Different wording", bears_on="L.R. 99(a)")
        out = conduct.export(self.conn, self.dir, sort="rule")
        text = out["text"]
        heads = re.findall(r"(?m)^## (.+)$", text)
        self.assertEqual(heads, ["Local Rule 99(a) (3 entries)", "Order of March 3 (1 entry)", "L.R. 99(a) (1 entry)"])
        group = text.split("## Local Rule 99(a)")[1].split("## Order of March 3")[0]
        self.assertEqual([r[0] for r in self.md_rows(group)], ["2026-01-05", "2026-02-20", "2026-03-01"])
        self.assertIn("3 entries, 2026-01-05 to 2026-03-01", group)
        self.assertIn("after a warning: 2 (court 1, other party 1)", group)
        self.assertIn("delay as stated: 10 days", group)
        self.assertIn("expense as stated: $20.00", group)
        self.assertIn(NOTICE, text)

    def test_the_summary_counts_a_warning_only_when_it_came_first(self):
        self.add(date="2026-01-09", **self.warned(warned_on="2026-01-10"))
        self.add(date="2026-01-10", **self.warned(warned_on="2026-01-10"))
        self.add(date="2026-01-11", **self.warned(warned_on="2026-01-10"))
        self.add(date="2026-01-12")
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("4 entries, 2026-01-09 to 2026-01-12", text)
        self.assertIn("after a warning: 1 (court 1, other party 0)", text)
        self.add(date="2026-01-13", **self.warned(warned_by="other-party", warned_on="2026-01-02"))
        self.assertIn("after a warning: 2 (court 1, other party 1)", conduct.export(self.conn, self.dir)["text"])

    def test_the_summary_totals_only_what_was_entered(self):
        self.add(delay_days=2)
        self.add(delay_days=3, expense="1.05", expense_for="a")
        self.add(expense="2.10", expense_for="b")
        self.add()
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("delay as stated: 5 days", text)
        self.assertIn("expense as stated: $3.15", text)

    def test_the_summary_does_not_count_withdrawn_entries(self):
        keep = self.add(delay_days=2)
        gone = self.add(delay_days=50)
        conduct.set_status(self.conn, gone["id"], "withdrawn")
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("delay as stated: 2 days", text)
        self.assertEqual(keep["status"], "observed")

    def test_csv_sort_by_rule_has_a_group_column_and_a_summary_file(self):
        self.seed()
        out = conduct.export(self.conn, self.dir, fmt="csv", sort="rule")
        rows = list(csv.reader(io.StringIO(out["text"])))
        self.assertEqual(rows[1][0], "Group (rule or order it bears on)")
        self.assertEqual([r[0] for r in rows[2:]], ["Local Rule 99(a)", "Local Rule 99(a)", "Order of March 3"])
        self.assertEqual([r[1] for r in rows[2:]], ["2026-01-05", "2026-03-01", "2026-02-03"])
        summary = list(csv.reader(io.StringIO(out["summary_text"])))
        self.assertEqual(summary[0], [NOTICE])
        self.assertEqual(summary[1][:5], ["Group", "Entries", "First date", "Last date", "After a warning"])
        got = {r[0]: r for r in summary[2:]}
        self.assertEqual(got["Local Rule 99(a)"][1:4], ["2", "2026-01-05", "2026-03-01"])
        self.assertEqual(got["Order of March 3"][1], "1")

    def test_csv_by_date_has_one_summary_row(self):
        self.seed()
        out = conduct.export(self.conn, self.dir, fmt="csv")
        summary = list(csv.reader(io.StringIO(out["summary_text"])))
        self.assertEqual([r[0] for r in summary[2:]], ["All entries"])
        self.assertEqual(summary[2][1:4], ["3", "2026-01-05", "2026-03-01"])
        self.assertIsNone(conduct.export(self.conn, self.dir)["summary_text"])  # markdown carries it inline

    def test_an_empty_log_exports_the_line_and_says_there_is_nothing(self):
        out = conduct.export(self.conn, self.dir)
        self.assertIn(NOTICE, out["text"])
        self.assertIn("No entries", out["text"])
        self.assertEqual(out["count"], 0)
        rows = list(csv.reader(io.StringIO(conduct.export(self.conn, self.dir, fmt="csv")["text"])))
        self.assertEqual(len(rows), 2)

    def test_refusals(self):
        for kw in (dict(fmt="html"), dict(fmt=None), dict(sort="size"), dict(status="open"), dict(status=5),
                   dict(sort=None)):
            with self.subTest(kw=kw), self.assertRaises(conduct.ConductError):
                conduct.export(self.conn, self.dir, **kw)

    def test_an_export_writes_nothing(self):
        self.seed()
        self.conn.commit()
        before = read_bytes(os.path.join(self.dir, ".matter", "matter.db"))
        for kw in (dict(), dict(fmt="csv"), dict(sort="rule"), dict(status="all", with_inference=True)):
            conduct.export(self.conn, self.dir, **kw)
        self.assertEqual(read_bytes(os.path.join(self.dir, ".matter", "matter.db")), before)

    def test_the_exhibit_note_explains_what_exact_does_and_does_not_mean(self):
        self.add()
        text = conduct.export(self.conn, self.dir)["text"]
        self.assertIn("does not mean", text)


class TestRenderList(ConductBase):
    def test_the_text_listing_carries_the_line_and_what_a_person_needs(self):
        first = self.add(date="2026-01-05", text="First late notice")
        self.add(repeat_of=[first["id"]], inference_note="stalling", raised_then="yes", raised_how="next email",
                 delay_days=3, expense="12.50", expense_for="printing", routes=["rule-11"],
                 sanctions_basis="Local Rule 99(c)", asked="strike the brief", **self.warned())
        text = conduct.render_list(conduct.list_(self.conn, self.dir))
        self.assertTrue(text.startswith(NOTICE))
        for want in ("[Observed]", "2026-02-03", "counsel for the defendant", "Filed a brief longer than the page limit",
                     "Local Rule 99(a)", "Filings/motion.txt, p. 1", "“runs 40 pages”", "exact",
                     "Warned by the court on 2026-01-10", "Filings/order.txt, p. 1", "After the warning of 2026-01-10",
                     f"Repeats {first['id']}", "Raised at the time: yes (next email)", "3 days (as stated by the person)",
                     "$12.50 for printing (as stated by the person)", "Could support (a legal judgment, not a finding): Rule 11",
                     "Inference (not an observed fact): stalling", "Possible sanctions basis: Local Rule 99(c)",
                     "Asked: strike the brief", "added by human"):
            self.assertIn(want, text)

    def test_an_empty_listing_still_carries_the_line(self):
        text = conduct.render_list([])
        self.assertTrue(text.startswith(NOTICE))
        self.assertIn("No entries", text)

    def test_what_the_court_did_and_the_last_change_show(self):
        r = self.add()
        conduct.set_status(self.conn, r["id"], "ruled-on", court_action="Granted", note="order entered", by="human:Pat")
        text = conduct.render_list(conduct.list_(self.conn, self.dir))
        self.assertIn("[Ruled on]", text)
        self.assertIn("Court did: Granted", text)
        self.assertIn("last change: Ruled on by human:Pat", text)
        self.assertIn("order entered", text)

    def test_a_source_that_cannot_be_found_says_so_loudly(self):
        self.add()
        write(os.path.join(self.dir, "Filings", "motion.txt"), "Changed.\n")
        self.assertIn("can't check", conduct.render_list(conduct.list_(self.conn, self.dir)))


class TestMcp(ConductBase):
    def text(self, res):
        self.assertNotIn("isError", res)
        return res["content"][0]["text"]

    def tools(self):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        p = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input=json.dumps(req) + "\n",
                           capture_output=True, text=True, env=dict(CLEAN_ENV, MATTER_DIR=self.dir), check=True)
        return {t["name"]: t for t in json.loads(p.stdout)["result"]["tools"]}

    def test_tools_are_listed_and_an_agent_has_no_way_to_change_a_status_or_set_an_inference(self):
        tools = self.tools()
        self.assertEqual({n for n in tools if n.startswith("matter.conduct")},
                         {"matter.conduct_add", "matter.conduct_list", "matter.conduct_export"})
        add = tools["matter.conduct_add"]["inputSchema"]
        self.assertEqual(add["required"], ["date", "by_whom", "text", "bears_on", "sources", "quotes"])
        for key in ("date", "by_whom", "text", "bears_on", "sources", "quotes", "sanctions_basis", "asked", "facts",
                    "warned_by", "warned_on", "warning_sources", "warning_quotes", "repeat_of", "raised_then",
                    "raised_how", "delay_days", "expense", "expense_for", "expense_sources", "expense_quotes",
                    "routes", "created_by", "directed_by"):
            self.assertIn(key, add["properties"])
        for key in ("status", "inference_note", "court_action"):
            self.assertNotIn(key, add["properties"])
        self.assertEqual(add["properties"]["routes"]["items"]["enum"], list(conduct.ROUTES))
        for key in ("status", "by", "route", "rule"):
            self.assertIn(key, tools["matter.conduct_list"]["inputSchema"]["properties"])
        for key in ("format", "sort", "status", "with_inference"):
            self.assertIn(key, tools["matter.conduct_export"]["inputSchema"]["properties"])
        self.assertIn("not a finding", tools["matter.conduct_add"]["description"].lower())

    def add_args(self, **over):
        a = {"date": "2026-02-03", "by_whom": "counsel for the defendant", "text": "Filed an overlong brief",
             "bears_on": "Local Rule 99(a)", "sources": ["Filings/motion.txt@p. 1"], "quotes": ["runs 40 pages"]}
        a.update(over)
        return a

    def test_add_is_labelled_as_an_agent_and_starts_observed(self):
        res = self.mcp("matter.conduct_add", self.add_args())
        out = self.text(res)
        self.assertRegex(out, r"^ce_[0-9a-f]{12} \[Observed\] by agent")
        self.assertIn("exact", out)
        self.assertEqual(self.rows("SELECT created_by,status FROM conduct_entries"), [("agent", "observed")])
        self.assertEqual(self.rows("SELECT recorded_by FROM conduct_history"), [("agent",)])

    def test_add_with_everything_an_agent_may_set(self):
        first = self.mcp("matter.conduct_add", self.add_args(date="2026-01-05", text="First"))
        first_id = re.search(r"ce_[0-9a-f]{12}", self.text(first)).group(0)
        res = self.mcp("matter.conduct_add", self.add_args(
            created_by="agent:model-x", directed_by="Pat Example", sanctions_basis="Local Rule 99(c)", asked="strike",
            facts=[self.fact], warned_by="court", warned_on="2026-01-10", warning_sources=["Filings/order.txt@p. 1"],
            warning_quotes=["keep every brief within 35 pages"], repeat_of=[first_id], raised_then="yes",
            raised_how="said so", delay_days=3, expense="12.50", expense_for="printing",
            expense_sources=["Evidence/receipt.txt@p. 1"], expense_quotes=["12.50 paid"], routes=["rule-11"]))
        self.assertIn("by agent:model-x; directed-by:Pat Example", self.text(res))
        self.assertEqual(self.counts()["conduct_sources"], 4)
        self.assertEqual(self.rows("SELECT warned_by,expense_cents,inference_note FROM conduct_entries ORDER BY rowid")[1],
                         ("court", 1250, None))

    def test_an_agent_cannot_set_an_inference_note_or_a_status_by_naming_them(self):
        for extra in ({"inference_note": "seems to be stalling"}, {"status": "ruled-on"}, {"court_action": "Granted"}):
            res = self.mcp("matter.conduct_add", self.add_args(**extra))
            self.assertTrue(res.get("isError"), extra)
            self.assertIn("person", res["content"][0]["text"])
        self.assertNothingWritten()

    def test_add_refusals_are_errors_and_write_nothing(self):
        for over in ({"sources": [], "quotes": []}, {"quotes": []}, {"quotes": [""]}, {"quotes": ["not in the motion"]},
                     {"sources": ["nope.txt@p. 1"]}, {"sources": ["Filings/motion.txt"]}, {"date": "tomorrow"},
                     {"text": ""}, {"by_whom": ""}, {"bears_on": ""}, {"sources": "Filings/motion.txt@p. 1"},
                     {"quotes": "runs 40 pages"}, {"warned_by": "court"}, {"routes": ["sanctions"]},
                     {"directed_by": "Pat Example"},
                     {"repeat_of": ["ce_000000000000"]}, {"delay_days": -1}, {"expense": "5"}):
            res = self.mcp("matter.conduct_add", self.add_args(**over))
            self.assertTrue(res.get("isError"), over)
            self.assertTrue(res["content"][0]["text"].startswith("error:"), over)
        self.assertNothingWritten()

    def test_list_is_json_carries_the_line_and_checks_the_quote_now(self):
        self.mcp("matter.conduct_add", self.add_args())
        gone = self.mcp("matter.conduct_add", self.add_args(text="in error"))
        conduct.set_status(self.conn, re.search(r"ce_[0-9a-f]{12}", self.text(gone)).group(0), "withdrawn")
        raw = self.text(self.mcp("matter.conduct_list", {}))
        got = json.loads(raw)
        self.assertEqual(got["notice"], NOTICE)
        self.assertEqual([e["text"] for e in got["entries"]], ["Filed an overlong brief"])
        e = got["entries"][0]
        self.assertEqual((e["status"], e["created_by"], e["sources"][0]["verdict"]), ("observed", "agent", "exact"))
        self.assertEqual(len(json.loads(self.text(self.mcp("matter.conduct_list", {"status": "all"})))["entries"]), 2)
        write(os.path.join(self.dir, "Filings", "motion.txt"), "Changed.\n")
        e = json.loads(self.text(self.mcp("matter.conduct_list", {})))["entries"][0]
        self.assertEqual(e["sources"][0]["verdict"], "can't check")

    def test_list_filters_and_refuses_unknown_ones(self):
        self.mcp("matter.conduct_add", self.add_args(routes=["rule-11"]))
        self.mcp("matter.conduct_add", self.add_args(by_whom="the neighbour", text="two"))
        def n(**kw):
            return len(json.loads(self.text(self.mcp("matter.conduct_list", kw)))["entries"])
        self.assertEqual((n(), n(by="neighbour"), n(route="rule-11"), n(rule="99(a)"), n(rule="nothing")), (2, 1, 1, 2, 0))
        for bad in ({"status": "done"}, {"route": "sanctions"}):
            self.assertTrue(self.mcp("matter.conduct_list", bad).get("isError"), bad)

    def test_list_and_export_on_an_old_store_create_nothing(self):
        old = os.path.join(self._tmp.name, "Old")
        os.makedirs(os.path.join(old, ".matter"))
        legacy = sqlite3.connect(store.db_path(old))
        legacy.executescript(store.SCHEMA.split("CREATE TABLE IF NOT EXISTS conduct_entries")[0])
        legacy.commit()
        legacy.close()
        before = read_bytes(store.db_path(old))
        got = json.loads(self.text(self.mcp("matter.conduct_list", {}, matter=old)))
        self.assertEqual((got["entries"], got["notice"]), ([], NOTICE))
        self.assertIn(NOTICE, self.text(self.mcp("matter.conduct_export", {}, matter=old)))
        self.assertEqual(read_bytes(store.db_path(old)), before)

    def test_export_returns_the_table_and_leaves_out_the_inference_note(self):
        self.mcp("matter.conduct_add", self.add_args())
        r = self.add(text="By a person", inference_note="stalling", by="human:Pat Example",
                     date="2026-03-01")
        text = self.text(self.mcp("matter.conduct_export", {}))
        self.assertIn(NOTICE, text)
        self.assertIn("Filed an overlong brief", text)
        self.assertNotIn("stalling", text)
        self.assertIn("stalling", self.text(self.mcp("matter.conduct_export", {"with_inference": True})))
        csv_text = self.text(self.mcp("matter.conduct_export", {"format": "csv", "sort": "rule"}))
        self.assertEqual(list(csv.reader(io.StringIO(csv_text)))[0], [NOTICE])
        self.assertTrue(self.mcp("matter.conduct_export", {"format": "html"}).get("isError"))
        self.assertTrue(self.mcp("matter.conduct_export", {"sort": "size"}).get("isError"))
        self.assertEqual(r["status"], "observed")


if __name__ == "__main__":
    unittest.main()
