"""`matter.py conduct add | list | set | export`: the conduct log from the command line.

The rules are in matterkit/conduct.py (see test_conduct.py); these tests cover what the command
line adds: the words it prints, the exit codes, that a refusal writes nothing, that a list never
creates a store, and that an export is written once and never over a file that is already there.
Everything is invented. Run: python3 -m unittest discover -s tests -v
"""
import csv
import io
import os
import re
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_conduct import (CLEAN_ENV, KIT, NOTICE, ConductBase, read_bytes, run_cli, store,  # noqa: E402
                          write)

MATTER_PY = os.path.join(KIT, "matter.py")


def ce(text):
    return re.search(r"ce_[0-9a-f]{12}", text).group(0)


def mask(text):
    return re.sub(r"ce_[0-9a-f]{12}", "ce_<ID>", text)


class CliBase(ConductBase):
    def cadd(self, *argv, check=True, env=None):
        return run_cli("conduct", "add", self.dir, *argv, check=check, env=env)

    def base(self, **over):
        a = {"--date": "2026-02-03", "--by": "counsel for the defendant",
             "--text": "Filed a brief longer than the page limit", "--bears-on": "Local Rule 99(a)",
             "--source": "Filings/motion.txt@p. 1", "--quote": "runs 40 pages"}
        a.update(over)
        return [x for kv in a.items() if kv[1] is not None for x in kv]

    def ok(self, **over):
        return self.cadd(*self.base(**over)).stdout


class TestAdd(CliBase):
    def test_add_prints_id_label_author_and_what_each_quote_checked_to(self):
        out = self.ok()
        self.assertEqual(mask(out), "ce_<ID> [Observed] by human\n  Filings/motion.txt, p. 1: exact\n")
        self.assertEqual(self.rows("SELECT occurred_on,by_whom,what,bears_on,status,created_by FROM conduct_entries"),
                         [("2026-02-03", "counsel for the defendant", "Filed a brief longer than the page limit",
                           "Local Rule 99(a)", "observed", "human")])
        self.assertEqual(self.rows("SELECT role,locator,quote FROM conduct_sources"), [("event", "p. 1", "runs 40 pages")])
        self.assertEqual(self.counts()["conduct_history"], 1)

    def test_a_scanned_document_is_saved_and_says_it_could_not_check(self):
        r = self.cadd(*self.base(**{"--source": "Evidence/scan.pdf@p. 1", "--quote": "counsel filed 40 pages"}))
        self.assertIn("can't check", r.stdout)
        self.assertIn("saved without a check", r.stdout)
        self.assertEqual(self.counts()["conduct_entries"], 1)

    def test_several_sources_pair_with_their_quotes_by_position(self):
        a = self.base()
        self.cadd(*a, "--source", "Filings/motion.txt@p. 2", "--quote", "9 unnumbered exhibits")
        self.assertEqual(self.rows("SELECT locator,quote FROM conduct_sources ORDER BY locator"),
                         [("p. 1", "runs 40 pages"), ("p. 2", "9 unnumbered exhibits")])

    def test_every_option(self):
        first = ce(self.ok(**{"--date": "2026-01-05", "--text": "First late notice"}))
        out = self.cadd(*self.base(), "--sanctions-basis", "Local Rule 99(c)", "--asked", "strike the brief",
                        "--fact", self.fact, "--warned-by", "court", "--warned-on", "2026-01-10",
                        "--warning-source", "Filings/order.txt@p. 1", "--warning-quote", "keep every brief within 35 pages",
                        "--repeat-of", first, "--raised-then", "yes", "--raised-how", "said so in the next email",
                        "--delay-days", "3", "--expense", "12.50", "--expense-for", "printing the notice",
                        "--expense-source", "Evidence/receipt.txt@p. 1", "--expense-quote", "12.50 paid",
                        "--route", "rule-11", "--route", "local-rule", "--inference", "seems to be stalling").stdout
        self.assertEqual(out.count(": exact"), 3)
        row = self.rows("SELECT sanctions_basis,relief_asked,warned_by,warned_on,raised_then,raised_how,delay_days,"
                        "expense_cents,expense_for,inference_note FROM conduct_entries ORDER BY rowid")[1]
        self.assertEqual(row, ("Local Rule 99(c)", "strike the brief", "court", "2026-01-10", "yes",
                               "said so in the next email", 3, 1250, "printing the notice", "seems to be stalling"))
        self.assertEqual(sorted(r[0] for r in self.rows("SELECT route FROM conduct_routes")), ["local-rule", "rule-11"])
        self.assertEqual(self.rows("SELECT earlier_id FROM conduct_repeats"), [(first,)])
        self.assertEqual(self.counts()["conduct_fact_links"], 1)

    def test_a_file_name_with_an_at_sign_works_like_the_other_commands(self):
        write(os.path.join(self.dir, "Evidence", "a@b.txt"), "the brief runs 40 pages here\n")
        run_cli("ingest", self.dir)
        self.cadd(*self.base(**{"--source": "Evidence/a@b.txt@p. 1", "--quote": "runs 40 pages"}))
        self.assertEqual(self.counts()["conduct_entries"], 1)

    def test_refusals_exit_nonzero_say_why_and_write_nothing(self):
        cases = [
            (dict(**{"--source": None, "--quote": None}), "refused:", "source"),
            (dict(**{"--quote": None}), "refused:", "quote"),
            (dict(**{"--quote": "counsel agreed to everything"}), "refused:", "not found"),
            (dict(**{"--source": "nope.txt@p. 1"}), "refused:", "not a document registered"),
            (dict(**{"--source": "Filings/motion.txt"}), "refused:", "page or place"),
            (dict(**{"--date": "tomorrow"}), "refused:", "date"), (dict(**{"--date": None}), "refused:", "date"),
            (dict(**{"--by": None}), "refused:", "by whom"), (dict(**{"--text": None}), "refused:", "what happened"),
            (dict(**{"--text": "x" * 301}), "refused:", "300"), (dict(**{"--bears-on": None}), "refused:", "rule"),
            (dict(**{"--fact": "a_nope"}), "refused:", "fact"),
            (dict(**{"--warned-by": "court"}), "refused:", "warning"),
            (dict(**{"--repeat-of": "ce_000000000000"}), "refused:", "earlier"),
            (dict(**{"--delay-days": "-1"}), "refused:", "delay"), (dict(**{"--delay-days": "soon"}), "refused:", "delay"),
            (dict(**{"--expense": "12.50"}), "refused:", "expense"),
            (dict(**{"--directed-by": "Pat Example"}), "invalid attribution", ""),
            (dict(**{"--author": "a;b"}), "invalid attribution", ""),
            (dict(**{"--author": "agent:model-x", "--inference": "stalling"}), "refused:", "person"),
        ]
        for over, start, word in cases:
            with self.subTest(over=over):
                r = self.cadd(*self.base(**over), check=False)
                self.assertNotEqual(r.returncode, 0)
                self.assertTrue(r.stderr.startswith(start), r.stderr)
                self.assertIn(word, r.stderr.lower())
                self.assertEqual(r.stdout, "")
                self.assertNotIn("Traceback", r.stderr)
        self.assertNothingWritten()

    def test_more_quotes_than_sources_is_refused(self):
        r = self.cadd(*self.base(), "--quote", "a second quote", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refused:", r.stderr)
        self.assertNothingWritten()

    def test_argparse_refuses_values_outside_the_fixed_lists(self):
        for extra in (("--route", "sanctions"), ("--warned-by", "judge"), ("--raised-then", "maybe")):
            with self.subTest(extra=extra):
                r = self.cadd(*self.base(), *extra, check=False)
                self.assertEqual(r.returncode, 2)
        self.assertNothingWritten()

    def test_attribution_like_the_other_commands(self):
        out = self.cadd(*self.base(), "--author", "agent:model-x", "--directed-by", "Pat Example").stdout
        self.assertEqual(mask(out).splitlines()[0], "ce_<ID> [Observed] by agent:model-x; directed-by:Pat Example")
        env = dict(CLEAN_ENV, MATTER_AUTHOR="agent:env-model", MATTER_DIRECTED_BY="Lee Example")
        self.cadd(*self.base(), env=env)
        self.assertEqual(self.rows("SELECT created_by FROM conduct_entries ORDER BY rowid")[1],
                         ("agent:env-model; directed-by:Lee Example",))


class TestList(CliBase):
    def listing(self, *argv):
        return run_cli("conduct", "list", self.dir, *argv).stdout

    def test_the_line_comes_first_and_an_empty_log_says_so(self):
        out = self.listing()
        self.assertEqual(out, NOTICE + "\n\nNo entries.\n")

    def test_what_a_person_needs_is_shown(self):
        self.ok(**{"--sanctions-basis": "Local Rule 99(c)"})
        out = self.listing()
        self.assertTrue(out.startswith(NOTICE + "\n"))
        for want in ("[Observed]", "2026-02-03", "counsel for the defendant", "Filed a brief longer than the page",
                     "Local Rule 99(a)", "Filings/motion.txt, p. 1", "“runs 40 pages”", "exact",
                     "Possible sanctions basis: Local Rule 99(c)", "added by human"):
            self.assertIn(want, out)
        self.assertRegex(out, r"ce_[0-9a-f]{12}")

    def test_oldest_first_and_filters(self):
        self.ok(**{"--date": "2026-03-01", "--text": "late"})
        self.ok(**{"--date": "2026-01-01", "--text": "early", "--by": "the neighbour", "--route": "rule-11",
                   "--bears-on": "Order of March 3"})
        out = self.listing()
        self.assertLess(out.index("early"), out.index("late"))
        self.assertNotIn("late", self.listing("--by", "neighbour"))
        self.assertNotIn("early", self.listing("--route", "rule-11", "--by", "COUNSEL"))
        self.assertIn("early", self.listing("--route", "rule-11"))
        self.assertIn("early", self.listing("--rule", "order of"))
        self.assertNotIn("early", self.listing("--rule", "99(a)"))
        self.assertIn("No entries.", self.listing("--rule", "nothing like it"))

    def test_status_filter_withdrawn_is_left_out_unless_asked(self):
        eid = ce(self.ok(**{"--text": "entered by mistake"}))
        self.ok(**{"--text": "kept"})
        run_cli("conduct", "set", self.dir, eid, "--status", "withdrawn", "--note", "entered in error")
        self.assertNotIn("entered by mistake", self.listing())
        self.assertIn("entered by mistake", self.listing("--status", "all"))
        self.assertIn("entered by mistake", self.listing("--status", "withdrawn"))
        self.assertNotIn("kept", self.listing("--status", "withdrawn"))
        bad = run_cli("conduct", "list", self.dir, "--status", "bogus", check=False)
        self.assertEqual(bad.returncode, 2)
        bad = run_cli("conduct", "list", self.dir, "--route", "bogus", check=False)
        self.assertEqual(bad.returncode, 2)

    def test_a_list_looks_the_quote_up_again(self):
        self.ok()
        self.assertIn("exact", self.listing())
        write(os.path.join(self.dir, "Filings", "motion.txt"), "A different motion.\n")
        out = self.listing()
        self.assertIn("can't check", out)
        self.assertIn("changed after it was registered", out)

    def test_list_on_a_store_that_predates_the_tables_writes_nothing(self):
        old = os.path.join(self._tmp.name, "Old")
        os.makedirs(os.path.join(old, ".matter"))
        legacy = sqlite3.connect(store.db_path(old))
        legacy.executescript(store.SCHEMA.split("CREATE TABLE IF NOT EXISTS conduct_entries")[0])
        legacy.commit()
        legacy.close()
        before = read_bytes(store.db_path(old))
        r = run_cli("conduct", "list", old)
        self.assertEqual(r.stdout, NOTICE + "\n\nNo entries.\n")
        self.assertEqual(read_bytes(store.db_path(old)), before)
        r = run_cli("conduct", "export", old)
        self.assertIn(NOTICE, r.stdout)
        self.assertEqual(read_bytes(store.db_path(old)), before)

    def test_list_and_export_on_a_folder_that_is_not_a_case_create_nothing(self):
        nowhere = os.path.join(self._tmp.name, "NotACase")
        os.makedirs(nowhere)
        for sub in ("list", "export"):
            with self.subTest(sub=sub):
                r = run_cli("conduct", sub, nowhere, check=False)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("no matter store", r.stderr)
                self.assertEqual(os.listdir(nowhere), [])

    def test_a_list_writes_nothing(self):
        self.ok()
        before = read_bytes(store.db_path(self.dir))
        self.listing()
        self.listing("--status", "all")
        self.assertEqual(read_bytes(store.db_path(self.dir)), before)


class TestSet(CliBase):
    def test_set_changes_status_records_history_and_prints_the_change(self):
        eid = ce(self.ok())
        r = run_cli("conduct", "set", self.dir, eid, "--status", "raised-with-counsel", "--note", "asked in an email")
        self.assertEqual(r.stdout, f"{eid}: Observed -> Raised with counsel by human\n")
        self.assertEqual(self.rows("SELECT status FROM conduct_entries"), [("raised-with-counsel",)])
        r = run_cli("conduct", "set", self.dir, eid, "--status", "ruled-on", "--court-action", "Court granted the motion",
                    "--author", "human:Pat Example")
        self.assertEqual(r.stdout, f"{eid}: Raised with counsel -> Ruled on by human:Pat Example\n")
        self.assertEqual(self.rows("SELECT from_status,to_status,note,court_action,recorded_by FROM conduct_history"
                                   " ORDER BY created_at, rowid")[1:],
                         [("observed", "raised-with-counsel", "asked in an email", None, "human"),
                          ("raised-with-counsel", "ruled-on", None, "Court granted the motion", "human:Pat Example")])

    def test_refusals(self):
        eid = ce(self.ok())
        before = self.rows("SELECT * FROM conduct_history")
        for argv, want in [((eid, "--status", "observed"), "refused:"),  # same status
                           ((eid, "--status", "ruled-on"), "refused:"),  # no court action
                           (("ce_000000000000", "--status", "withdrawn"), "refused:"),
                           ((eid, "--status", "withdrawn", "--author", "agent:model-x"), "refused:"),
                           ((eid, "--status", "withdrawn", "--directed-by", "Pat Example"), "invalid attribution")]:
            with self.subTest(argv=argv):
                r = run_cli("conduct", "set", self.dir, *argv, check=False)
                self.assertNotEqual(r.returncode, 0)
                self.assertTrue(r.stderr.startswith(want), r.stderr)
                self.assertNotIn("Traceback", r.stderr)
        for argv in ((eid,), (eid, "--status", "done"), ("--status", "withdrawn")):  # argparse-level
            with self.subTest(argv=argv):
                self.assertEqual(run_cli("conduct", "set", self.dir, *argv, check=False).returncode, 2)
        self.assertEqual(self.rows("SELECT * FROM conduct_history"), before)
        self.assertEqual(self.rows("SELECT status FROM conduct_entries"), [("observed",)])


class TestExport(CliBase):
    def seed(self):
        self.ok(**{"--date": "2026-03-01", "--text": "Late notice again"})
        self.ok(**{"--date": "2026-01-05", "--text": "First late notice", "--inference": "seems to be stalling"})

    def export(self, *argv, check=True):
        return run_cli("conduct", "export", self.dir, *argv, check=check)

    def test_markdown_to_the_screen_by_default_oldest_first_with_the_line(self):
        self.seed()
        out = self.export().stdout
        self.assertIn(NOTICE, out)
        self.assertLess(out.index("First late notice"), out.index("Late notice again"))
        self.assertNotIn("stalling", out)
        self.assertIn("stalling", self.export("--with-inference").stdout)

    def test_csv_to_the_screen(self):
        self.seed()
        rows = list(csv.reader(io.StringIO(self.export("--format", "csv").stdout)))
        self.assertEqual(rows[0], [NOTICE])
        self.assertEqual([r[0] for r in rows[2:]], ["2026-01-05", "2026-03-01"])

    def test_status_and_sort(self):
        eid = ce(self.ok(**{"--text": "entered by mistake"}))
        run_cli("conduct", "set", self.dir, eid, "--status", "withdrawn")
        self.ok(**{"--text": "kept"})
        self.assertNotIn("entered by mistake", self.export().stdout)
        self.assertIn("entered by mistake", self.export("--status", "all").stdout)
        out = self.export("--sort", "rule").stdout
        self.assertIn("## Local Rule 99(a) (1 entry)", out)
        for bad in (("--sort", "size"), ("--format", "html"), ("--status", "open")):
            self.assertEqual(self.export(*bad, check=False).returncode, 2)

    def test_out_writes_a_file_and_says_so(self):
        self.seed()
        out = os.path.join(self._tmp.name, "Out", "log.md")
        r = self.export("--out", out)
        self.assertEqual(r.stdout, f"wrote 2 entries to {out}\n")
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(NOTICE, text)
        self.assertTrue(text.endswith("\n"))

    def test_out_never_replaces_a_file_that_is_there(self):
        self.seed()
        out = os.path.join(self._tmp.name, "log.md")
        write(out, "precious\n")
        r = self.export("--out", out, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(r.stderr.startswith("refused:"), r.stderr)
        self.assertIn("already exists", r.stderr)
        with open(out) as f:
            self.assertEqual(f.read(), "precious\n")
        os.symlink(os.path.join(self._tmp.name, "nowhere"), os.path.join(self._tmp.name, "link.md"))
        r = self.export("--out", os.path.join(self._tmp.name, "link.md"), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self._tmp.name, "nowhere")))

    def test_a_csv_out_also_writes_the_summary_file_and_refuses_if_either_exists(self):
        self.seed()
        out = os.path.join(self._tmp.name, "log.csv")
        summary = os.path.join(self._tmp.name, "log.summary.csv")
        r = self.export("--format", "csv", "--out", out)
        self.assertEqual(r.stdout, f"wrote 2 entries to {out} and the summary to {summary}\n")
        with open(summary, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], [NOTICE])
        self.assertEqual(rows[2][:4], ["All entries", "2", "2026-01-05", "2026-03-01"])
        os.remove(out)  # the summary is still there: nothing may be written
        r = self.export("--format", "csv", "--out", out, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(out))

    def test_an_export_writes_nothing_to_the_store(self):
        self.seed()
        before = read_bytes(store.db_path(self.dir))
        self.export()
        self.export("--format", "csv", "--sort", "rule", "--with-inference")
        self.assertEqual(read_bytes(store.db_path(self.dir)), before)

    def test_no_pdftotext_option_is_accepted(self):
        self.seed()
        self.assertIn(NOTICE, self.export("--no-pdftotext").stdout)


class TestHelp(unittest.TestCase):
    def test_help_says_what_the_log_is_and_is_not(self):
        out = run_cli("conduct", "-h").stdout
        self.assertIn("Not a finding, and not a legal conclusion", out)
        for sub in ("add", "list", "set", "export"):
            self.assertIn(sub, out)
        add = run_cli("conduct", "add", "-h").stdout
        for flag in ("--date", "--by", "--text", "--bears-on", "--source", "--quote", "--warned-by", "--warned-on",
                     "--warning-source", "--warning-quote", "--repeat-of", "--raised-then", "--raised-how",
                     "--delay-days", "--expense", "--expense-for", "--route", "--inference", "--author",
                     "--directed-by"):
            self.assertIn(flag, add)
        self.assertIn("rule-11", add)
        self.assertIn("--with-inference", run_cli("conduct", "export", "-h").stdout)
        self.assertIn("--court-action", run_cli("conduct", "set", "-h").stdout)

    def test_the_usage_header_names_every_conduct_command(self):
        with open(MATTER_PY, encoding="utf-8") as f:
            head = f.read().split('"""')[1]
        for sub in ("add", "list", "set", "export"):
            self.assertIn(f"matter.py conduct {sub} <dir>", head)

    def test_the_word_sanctions_is_not_a_command_or_a_tab(self):
        with open(MATTER_PY, encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, r'add_parser\("[a-z-]*sanction')


if __name__ == "__main__":
    unittest.main()
