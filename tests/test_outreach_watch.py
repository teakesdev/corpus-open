"""Lawyer outreach in Deadline Watch's morning message.

How it could fail:
- the morning check writes the store or reads mail -> it opens read-only and has no mail code path
- office names go to a chat app without the person choosing it -> counts only unless watch_names is on
- a quiet day turns noisy -> the deadline line rides along with other news only
- a case that never used outreach (or an old store) gets an outreach section, or crashes -> nothing
- the "no lawyer yet" warning shows when a consultation is set -> it does not
Synthetic offices only.
"""
import os
import tempfile
import unittest
from datetime import date, timedelta

from matterkit import deadlines as dl, outreach_log as ol, outreach_mail as om, store, watch

TODAY = date.today()


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


class WatchOutreachTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-owatch-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)

    def office(self, name="Avery Example"):
        return ol.add_contact(self.conn, name=name, source_url="https://example.org/a")["id"]

    def text(self, today=TODAY):
        self.conn.commit()
        return watch.render(watch.report(self.d, today=today))

    def test_case_without_outreach_is_unchanged(self):
        dl.add(self.conn, "Answer due", day(1), "human")
        self.assertNotIn("Lawyer outreach", self.text())
        self.assertIsNone(watch.report(self.d)["outreach"])

    def test_due_follow_up_is_news_counts_only_by_default(self):
        rid = self.office()
        ol.log_attempt(self.conn, rid, channel="email", outcome="awaiting_reply", occurred_on=day(-8))
        text = self.text()
        self.assertIn("Lawyer outreach:", text)
        self.assertIn("1 office needs a next step (1 overdue)", text)
        self.assertNotIn("Avery", text)
        ol.set_setting(self.conn, "watch_names", "on")
        self.assertIn("Avery Example: send a follow-up (1 of 1)", self.text())

    def test_consultation_reminder(self):
        rid = self.office()
        ol.log_attempt(self.conn, rid, channel="phone", outcome="consult_scheduled", due_on=day(1))
        self.assertIn("- Consultation tomorrow.", self.text())
        later = self.text(TODAY + timedelta(days=3))
        self.assertIn("1 office needs a next step (1 overdue)", later)
        self.assertNotIn("Consultation tomorrow", later)

    def test_deadline_line_rides_along_and_respects_a_consultation(self):
        rid = self.office()
        ol.log_attempt(self.conn, rid, channel="email", outcome="awaiting_reply", occurred_on=day(0))
        dl.add(self.conn, "Response to motion", day(12), "human")
        self.assertEqual(self.text(), "")  # standing state alone is not news
        dl.add(self.conn, "Initial disclosures", day(3), "human")  # a reminder day: news
        text = self.text()
        self.assertIn("The next deadline (Initial disclosures) is in 3 days and no lawyer has offered", text)
        ol.log_attempt(self.conn, rid, channel="phone", direction="in", outcome="consult_scheduled", due_on=day(5))
        self.assertNotIn("no lawyer has offered", self.text())

    def test_an_offer_followed_by_your_email_still_counts(self):
        rid = self.office()
        ol.log_attempt(self.conn, rid, channel="phone", direction="in", outcome="consult_offered", occurred_on=day(-8))
        ol.log_attempt(self.conn, rid, channel="email", outcome="awaiting_reply", occurred_on=day(-8))
        ol.log_attempt(self.conn, self.office("Blake Example"), channel="email", outcome="awaiting_reply",
                       occurred_on=day(-8))
        dl.add(self.conn, "Initial disclosures", day(3), "human")
        text = self.text()
        self.assertIn("Lawyer outreach:", text)
        self.assertNotIn("no lawyer has offered", text)

    def test_replies_waiting_for_review(self):
        rid = ol.add_contact(self.conn, name="Avery Example", source_url="https://example.org/a",
                             email="avery@example.org")["id"]
        om._ensure(self.conn)
        self.conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,message_ref,review,"
                          "created_by,created_at) VALUES ('om_x',?,'reply','himalaya',?,'pending','t','t')",
                          (rid, "c" * 64))
        self.assertIn("1 reply from offices to review", self.text())
        self.conn.execute("UPDATE outreach_mail_items SET message_on=?", (day(0),))
        self.assertNotIn("a next step", self.text())  # the reply is not counted twice

    def test_report_is_read_only_and_offline(self):
        rid = self.office()
        ol.log_attempt(self.conn, rid, channel="email", outcome="awaiting_reply", occurred_on=day(-8))
        self.conn.commit()
        db = store.db_path(self.d)
        before = (os.path.getmtime(db), os.path.getsize(db))
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = ""  # no himalaya, nothing else either
        try:
            self.assertIn("Lawyer outreach", watch.render(watch.report(self.d)))
        finally:
            os.environ["PATH"] = old_path
        self.assertEqual(before, (os.path.getmtime(db), os.path.getsize(db)))


if __name__ == "__main__":
    unittest.main()
