"""Efforts to obtain counsel: what goes in the court list, and what never does.

How it could fail:
- a nosend simulation or a draft that was never sent shows up as an attempt -> zero rows
- a note, a reply's text, an office's reason, an address or a phone number leaks -> sentinel checks
- a withdrawn attempt is listed -> excluded
- the declaration says no attorney agreed when one did -> it says CHECK instead
- an office name becomes a spreadsheet formula -> quoted
- a reply is counted as the person's attempt, or an office that only wrote in as contacted -> counted apart
- the declaration states more than the log shows (a follow-up, no answer, a decline) -> wording tests
- an office whose reply was dismissed or withdrawn is sworn not to have answered -> neutral wording
- a mailbox reply nobody has reviewed is passed over in silence -> flagged, and no declaration
- an office name adds markup to the Markdown -> escaped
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
        self.assertIn("2 attorneys or legal organizations contacted or tried, with 3 attempts by you and 1 from them.", text)
        self.assertIn("I declare under penalty of perjury that the foregoing is true and correct.", text)
        self.assertIn("As of the date below, no attorney has agreed to represent me.", text)
        self.assertIn("UNSIGNED DRAFT", text)
        self.assertIn("3. Of those I contacted or tried to contact, 1 declined and 1 did not respond after a follow-up.", text)
        self.assertNotIn(" 0 ", text.split("DECLARATION")[1])  # no empty categories in the declaration
        csv_text = oe.export(self.conn, "csv", today=D0 + timedelta(days=30))
        self.assertEqual(csv_text.splitlines()[0], "date,office,method,outcome,how_known")
        self.assertEqual(len(csv_text.splitlines()), 5)
        self.assertNotIn(SECRET, csv_text)

    def text(self, day=30, declaration=True):
        return oe.export(self.conn, today=D0 + timedelta(days=day), with_declaration=declaration)

    def test_each_kind_of_answer_has_its_own_words(self):
        for n, outcome in enumerate(("consult_offered", "consult_scheduled", "needs_info", "call_back",
                                     "conflict_check", "opted_out")):
            rid = self.add(f"Office {n}")
            self.log(rid, "awaiting_reply", 0)
            self.log(rid, outcome, 2, direction="in", due_on=D0 + timedelta(days=40)
                     if outcome == "consult_scheduled" else None)
            self.log(rid, "awaiting_reply", 3)  # writing back does not turn an answer into silence
        self.log(self.add("Silent"), "awaiting_reply", 29)
        self.assertIn("Of those I contacted or tried to contact, 1 asked me not to contact them again, 1 asked me to call "
                      "or write back, 1 asked for more information, 1 offered a consultation, 1 scheduled a consultation, 1 was running a "
                      "conflict check and 1 has not yet given an answer.", self.text())

    def test_an_active_retainer_blocks_the_sentence_in_any_order(self):
        for first, second in (("declined", "retained"), ("retained", "declined")):
            rid = self.add(f"Office {first}")
            made = [self.log(rid, first, 0, direction="in"), self.log(rid, second, 9, direction="in")]
            for day in (3, 30):
                self.assertNotIn("no attorney has agreed", self.text(day))
            for a in made:
                ol.withdraw(self.conn, a["id"], reason="test", by="Pat Person")
        self.log(rid, "awaiting_reply", 1)
        self.assertIn("no attorney has agreed", self.text())

    def test_follow_up_is_claimed_only_when_there_was_one(self):
        ol.set_setting(self.conn, "max_follow_ups", 0)
        rid = self.add("Avery Example")
        self.log(rid, "no_answer", 0, channel="phone")
        self.log(rid, "left_message", 0, channel="voicemail")
        self.assertIn("Of those I contacted or tried to contact, 1 did not respond.", self.text())
        self.assertIn("| Avery Example | 2026-03-02 | 2 | 0 | No response |", self.text())
        self.log(rid, "left_message", 8, channel="voicemail")
        self.assertIn("Of those I contacted or tried to contact, 1 did not respond after a follow-up.", self.text())

    def test_replies_are_not_attempts_and_writing_in_is_not_being_contacted(self):
        self.log(self.add("Avery Example"), "awaiting_reply", 0)
        self.log(self.add("Blake Example"), "referred_elsewhere", 3, direction="in")
        text = self.text()
        self.assertIn("On 2026-03-02, I contacted or tried to contact 1 attorney or legal organization (1 attempt in all)", text)
        self.assertNotIn("referred me elsewhere", text)
        self.assertIn("1 more office contacted you", text)
        attempts, replies = text.split("## Every attempt")[1].split("## Replies and contacts from them")
        self.assertNotIn("Blake", attempts)
        self.assertIn("| 2026-03-05 | Blake Example | Email from them | Referred elsewhere |", replies)

    def test_replies_waiting_for_review_are_flagged_and_stop_the_declaration(self):
        rid = self.add("Avery Example", email="avery@example.org")
        self.log(rid, "awaiting_reply", 0)
        om._ensure(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,message_ref,message_on,"
                              "excerpt,review,created_by,created_at) VALUES ('om_x',?,'reply','himalaya',?,"
                              "'2026-03-04',?,'pending','t','t')", (rid, "c" * 64, SECRET))
        text = self.text(declaration=False)
        self.assertIn("1 reply found in your mailbox not reviewed yet", text)
        self.assertIn("| Avery Example | 2026-03-02 | 1 | 1 | Reply waiting for your review |", text)
        self.assertNotIn(SECRET, text)
        self.assertIn("2026-03-04,Avery Example,Email from them,Not reviewed yet", oe.export(self.conn, "csv"))
        with self.assertRaisesRegex(ol.OutreachLogError, "not reviewed yet"):
            self.text()
        om.review(self.conn, "om_x", "dismiss", by="Pat Person")
        self.assertIn("1 sent a reply that I have not recorded as an answer.", self.text(3))

    def reply(self, rid, on, guess="unclear", ref="c"):
        om._ensure(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,message_ref,message_on,"
                              "suggested_outcome,review,created_by,created_at) VALUES (?,?,'reply','himalaya',?,?,?,"
                              "'pending','t','t')", (f"om_{ref}", rid, ref * 64,
                                                     (D0 + timedelta(days=on)).isoformat(), guess))
        return f"om_{ref}"

    def test_an_office_whose_reply_is_on_record_is_never_sworn_silent(self):
        for n, (made, guess) in enumerate((("dismissed", "unclear"), ("withdrawn", "needs_info"))):
            rid = self.add(f"Office {n}")
            self.log(rid, "awaiting_reply", 0)
            item = self.reply(rid, 2, guess, "ab"[n])
            if made == "dismissed":
                om.review(self.conn, item, "dismiss", by="Pat Person")
            else:
                got = om.review(self.conn, item, "confirm", by="Pat Person", today=D0 + timedelta(days=30))
                ol.withdraw(self.conn, got["attempt_id"], reason="misread", by="Pat Person")
        self.assertIn("Of those I contacted or tried to contact, 2 sent replies that I have not recorded as answers.", self.text(5))
        for rid in [t["id"] for t in ol.board(self.conn)]:
            self.log(rid, "left_message", 9, channel="voicemail")
        text = self.text()
        self.assertIn("Of those I contacted or tried to contact, 2 sent replies that I have not recorded as answers.", text)
        self.assertIn("| Office 0 | 2026-03-02 | 2 | 0 | Replied; not recorded as an answer |", text)
        self.assertNotIn("respond", text.split("DECLARATION")[1])
        self.assertIn("2 have not yet given an answer", self.text(1))  # before the replies came

    def test_an_automatic_reply_is_not_an_answer(self):
        rid = self.add("Avery Example")
        self.log(rid, "awaiting_reply", 0)
        om.review(self.conn, self.reply(rid, 1, "auto_reply"), "dismiss", by="Pat Person")
        self.assertIn("Of those I contacted or tried to contact, 1 has not yet given an answer.", self.text(3))

    def test_a_reply_to_a_sent_batch_is_not_silence_but_a_simulation_is_nothing(self):
        for n, (transport, status, want) in enumerate((("nosend", "simulated", "has not yet given an answer"),
                                                       ("smtp", "sent", "sent a reply that I have not recorded as an answer"))):
            rid = self.add(transport)
            made = self.log(rid, "awaiting_reply", 0)
            with self.conn:
                self.conn.execute("INSERT INTO outreach_batches (id,transport,manifest_sha256,created_at) VALUES "
                                  "(?,?,'x',?)", (transport, transport, f"{D0.isoformat()}T{n}"))
                self.conn.execute("INSERT INTO outreach_batch_items (batch_id,recipient_id,draft_id,send_status) "
                                  "VALUES (?,?,'d',?)", (transport, rid, status))
            outreach.set_response(self.conn, rid, "consultation")
            text = self.text(3)
            self.assertIn(f"Of those I contacted or tried to contact, 1 {want}.", text)
            self.assertEqual("[CHECK: `outreach respond` recorded a reply from nosend" in text, transport == "nosend")
            ol.withdraw(self.conn, made["id"], reason="test", by="Pat Person")

    def test_as_of_a_past_date_leaves_out_later_attempts(self):
        rid = self.add("Avery Example")
        self.log(rid, "awaiting_reply", 0)
        self.log(rid, "declined", 20, direction="in")
        text = self.text(5)
        self.assertNotIn("2026-03-22", text)
        self.assertIn("Of those I contacted or tried to contact, as of 2026-03-07, 1 has not yet given an answer.", text)
        self.assertIn("(1 attempt as of 2026-03-07) to ask", text)
        self.assertNotIn("in all", text.split("DECLARATION")[1])

    def test_no_declaration_for_a_date_that_has_not_come(self):
        self.log(self.add("Avery Example"), "awaiting_reply", 0)
        ahead = date.today() + timedelta(days=1)
        with self.assertRaisesRegex(ol.OutreachLogError, "in the future"):
            oe.export(self.conn, today=ahead, with_declaration=True)
        oe.export(self.conn, today=ahead)

    def test_another_path_or_offices_decline_is_not_this_offices_result(self):
        ids = outreach.seed_synthetic(self.conn)
        outreach.set_response(self.conn, ids[0], "declined")
        shared = dict(org="Firm", jurisdiction="", practice_area="", intake_channel="web form", match_reason="",
                      intake_url="https://example.org/firm/contact", source_url="https://example.org/firm")
        a = outreach.add_recipient(self.conn, name="Avery Example", **shared)
        b = outreach.add_recipient(self.conn, name="Blake Example", **shared)
        self.log(a, "declined", 0)
        self.log(b, "awaiting_reply", 0)
        self.log(ids[0], "awaiting_reply", 0)
        self.assertIn("Of those I contacted or tried to contact, 1 declined and 2 have not yet given an answer.", self.text(3))
        self.assertEqual(ol.thread(self.conn, b, today=D0)["state"], "declined")  # still never drafted to

    def test_direction_is_claimed_only_when_recorded(self):
        self.log(self.add("Avery Example"), "awaiting_reply", 0, by="agent:x")
        self.assertNotIn("at your direction", self.text())
        self.log(self.add("Blake Example"), "awaiting_reply", 0, by="agent:x; directed-by:Pat Person")
        self.assertIn("logged by an assistant at your direction", self.text())

    def test_names_cannot_add_markup(self):
        self.log(self.add("A <!-- x"), "awaiting_reply", 0)
        self.log(self.add("B ![x](https://example.org/t.png) | *y*"), "awaiting_reply", 0)
        text = self.text()
        self.assertIn("| A \\<!-- x |", text)
        self.assertIn("| B !\\[x\\](https://example.org/t.png) / \\*y\\* |", text)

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
