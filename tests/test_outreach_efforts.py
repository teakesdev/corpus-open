"""Efforts to obtain counsel: what goes in the court list, and what never does.

How it could fail:
- a nosend simulation or a draft that was never sent shows up as an attempt -> zero rows
- a note, a reply's text, an office's reason, an address or a phone number leaks -> sentinel checks
- a withdrawn attempt is listed -> excluded
- the declaration says no attorney agreed when one did -> it says CHECK instead
- an office name becomes a spreadsheet formula -> quoted
- the export writes the store -> runs on a read-only connection
Synthetic offices only.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from matterkit import outreach, outreach_efforts as oe, outreach_log as ol, outreach_mail as om, store

KIT = Path(__file__).resolve().parent.parent
D0 = date(2026, 3, 2)
SECRET = "orchid-sentinel"


class EffortsTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-oeff-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)
        ol.set_setting(self.conn, "posture", {"court": "U.S. District Court for the District of Example",
                                              "role": "a self-represented plaintiff", "sender_name": "Sam Example",
                                              "issue_general": "a home-repair contract dispute"})

    def add(self, name, **kw):
        kw.setdefault("source_url", "https://example.org/x")
        return ol.add_contact(self.conn, name=name, **kw)["id"]

    def log(self, rid, outcome, on, **kw):
        kw.setdefault("channel", "email")
        return ol.log_attempt(self.conn, rid, outcome=outcome, occurred_on=D0 + timedelta(days=on),
                              today=D0 + timedelta(days=30), **kw)

    def test_simulations_and_unsent_drafts_are_not_attempts(self):
        ids = outreach.seed_synthetic(self.conn)
        outreach.draft_all(self.conn, {"court": "Example District Court"})
        man = outreach.build_manifest(self.conn)
        outreach.approve_and_simulate(self.conn, self.d, issuer="Pat Person", expected_sha=man["sha256"])
        rid = self.add("Draft Only", email="draft.only@example.org")
        om.save_draft(self.conn, self.d, rid, by="Pat Person", today=D0)
        data = oe.collect(self.conn, today=D0)
        self.assertEqual((data["counts"]["offices"], data["counts"]["attempts"]), (0, 0))
        self.assertIn("No contact attempts are logged", oe.export(self.conn, today=D0))
        self.assertTrue(ids)

    def test_rows_counts_and_what_is_left_out(self):
        a = self.add("Avery Example", org="Example Law",
                     email=f"{SECRET}@example.org", phone="555 010 0199")
        b = self.add("Blake Example")
        c = self.add("Casey Example")
        self.log(a, "awaiting_reply", 0, note=f"{SECRET} they said the case is weak")
        self.log(a, "declined", 3, direction="in", note=f"{SECRET} reason")
        self.log(b, "no_answer", 1, channel="phone")
        self.log(b, "left_message", 9, channel="voicemail")
        wrong = self.log(c, "awaiting_reply", 2)
        ol.withdraw(self.conn, wrong["id"], reason="wrong office", by="Pat Person")
        text = oe.export(self.conn, today=D0 + timedelta(days=30), with_declaration=True)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("555 010 0199", text)
        self.assertNotIn("Casey", text)
        self.assertIn("| Avery Example (Example Law) | 2026-03-02 | 1 | 1 | Declined |", text)
        self.assertIn("| Blake Example | 2026-03-03 | 2 | 0 | No response after follow-up |", text)
        self.assertIn("| 2026-03-05 | Avery Example (Example Law) | Email from them | Declined | logged by you |", text)
        self.assertIn("2 attorneys or legal organizations contacted or tried, with 3 contacts by you and 1 from them.", text)
        self.assertIn("I declare under penalty of perjury that the foregoing is true and correct.", text)
        self.assertIn("As of the date below, no attorney has agreed to represent me.", text)
        self.assertIn("UNSIGNED DRAFT", text)
        self.assertIn("3. Of those I contacted or tried to contact, 1 declined and 1 did not respond after a follow-up.", text)
        self.assertNotIn(" 0 ", text.split("DECLARATION")[1])  # no empty categories in the declaration
        csv_text = oe.export(self.conn, "csv", today=D0 + timedelta(days=30))
        self.assertEqual(csv_text.splitlines()[0], "date,office,method,outcome,how_known")
        self.assertEqual(len(csv_text.splitlines()), 5)
        self.assertNotIn(SECRET, csv_text)

    def test_declaration_never_claims_no_lawyer_when_one_agreed(self):
        a = self.add("Avery Example")
        self.log(a, "retained", 0, channel="in_person", direction="in")
        text = oe.export(self.conn, today=D0 + timedelta(days=30), with_declaration=True)
        self.assertNotIn("no attorney has agreed", text)
        self.assertIn("[CHECK:", text)

    def test_csv_formula_and_mail_sources(self):
        a = self.add("=HYPERLINK(\"http://example.org\")")
        self.log(a, "awaiting_reply", 0, source="mail_sent", mail_ref="b" * 64)
        csv_text = oe.export(self.conn, "csv", today=D0 + timedelta(days=30))
        self.assertIn("'=HYPERLINK", csv_text)
        self.assertIn("in your Sent folder", csv_text)
        with self.assertRaises(ol.OutreachLogError):
            oe.export(self.conn, "csv", with_declaration=True)

    def test_read_only_and_cli(self):
        a = self.add("Avery Example")
        self.log(a, "awaiting_reply", 0)
        self.conn.commit()
        ro = store.connect_readonly(self.d)
        self.addCleanup(ro.close)
        self.assertIn("Avery Example", oe.export(ro, today=D0 + timedelta(days=30)))
        out = os.path.join(tempfile.mkdtemp(prefix="mk-oeff-out-"), "efforts.md")
        r = subprocess.run([sys.executable, str(KIT / "matter.py"), "outreach", "efforts", self.d, "--declaration",
                            "--out", out], capture_output=True, text=True, cwd="/tmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            self.assertIn("DECLARATION OF SAM EXAMPLE", f.read())


if __name__ == "__main__":
    unittest.main()
