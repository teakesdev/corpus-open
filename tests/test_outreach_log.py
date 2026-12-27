"""Counsel outreach attempt log: append-only attempts, worked-out state, follow-up cadence, suppression.

How it could fail, and the test that would catch it:
- an attempt to an unknown office, a bad channel/outcome/date or a future date is half-written -> refusals write nothing
- an inbound "no answer" (nonsense) is accepted -> refused
- a withdrawn attempt still drives the state, or a withdraw deletes the row -> withdraw tests
- an agent withdraws, records an address or claims to be the person -> refused
- follow-ups never stop, or start again after the office has answered -> cadence tests
- a declined/opted-out office (either path) is still due -> suppression tests
- a consultation passes without a reminder or a prompt to record how it went -> consult tests
- a read-only store that predates the tables crashes the morning check -> read-only test
Synthetic offices on example.org only.
"""
import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

from matterkit import outreach, outreach_log as ol, store

D0 = date(2026, 3, 2)  # a Monday; every test passes its own "today"


def _days(n):
    return (D0 + timedelta(days=n)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-olog-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)

    def contact(self, name="Avery Example, Esq.", **kw):
        kw.setdefault("source_url", "https://example.org/avery/practice")
        return ol.add_contact(self.conn, name=name, **kw)["id"]

    def log(self, rid, outcome="awaiting_reply", on=0, **kw):
        kw.setdefault("channel", "email")
        return ol.log_attempt(self.conn, rid, outcome=outcome, occurred_on=_days(on), today=D0 + timedelta(days=on),
                              **kw)

    def thread(self, rid, today):
        return ol.thread(self.conn, rid, today=D0 + timedelta(days=today))

    def due_ids(self, today):
        return [d["recipient_id"] for d in ol.due(self.conn, today=D0 + timedelta(days=today))]

    def n_attempts(self):
        return self.conn.execute("SELECT COUNT(*) FROM outreach_attempts").fetchall()[0][0]


class AddContactTests(Base):
    def test_needs_a_source_or_how_found(self):
        with self.assertRaises(ol.OutreachLogError):
            ol.add_contact(self.conn, name="No Source")
        rid = ol.add_contact(self.conn, name="Referral Only", found_via="named by a legal aid intake line")["id"]
        row = self.conn.execute("SELECT * FROM outreach_recipients WHERE id=?", (rid,)).fetchone()
        self.assertEqual(row["status"], "tracked")
        self.assertIn("self-asserted-source", row["flags_json"])

    def test_source_url_must_be_http(self):
        with self.assertRaises(ol.OutreachLogError):
            ol.add_contact(self.conn, name="X", source_url="example.org/x")

    def test_person_entered_address_is_kept_and_labelled(self):
        rid = self.contact(email="intake@example.org", phone="+1 (555) 010-0199")
        row = self.conn.execute("SELECT * FROM outreach_recipients WHERE id=?", (rid,)).fetchone()
        self.assertEqual(row["email"], "intake@example.org")
        self.assertEqual(row["phone"], "+1 (555) 010-0199")
        self.assertEqual(row["destination_type"], "email")
        self.assertIn("entered-by-person", row["flags_json"])

    def test_agent_cannot_record_an_address(self):
        for kw in ({"email": "intake@example.org"}, {"phone": "555 010 0199"}):
            with self.assertRaises(ol.OutreachLogError):
                ol.add_contact(self.conn, name="Agent Entry", source_url="https://example.org/a", by="agent:test", **kw)
        rid = ol.add_contact(self.conn, name="Agent Entry", source_url="https://example.org/a", by="agent:test")["id"]
        self.assertTrue(rid)

    def test_bad_email_mailto_and_bad_phone_refused(self):
        for kw in ({"email": "mailto:intake@example.org"}, {"email": "not-an-address"}, {"phone": "12"}):
            with self.assertRaises(ol.OutreachLogError):
                self.contact(**kw)

    def test_duplicate_email_or_intake_refused(self):
        self.contact(email="intake@example.org", intake_url="https://example.org/avery/contact")
        with self.assertRaises(ol.OutreachLogError):
            self.contact(name="Again", email="INTAKE@example.org")
        with self.assertRaises(ol.OutreachLogError):
            self.contact(name="Again", intake_url="https://EXAMPLE.org/avery/contact/")


class LogAttemptTests(Base):
    def test_refusals_write_nothing(self):
        rid = self.contact()
        bad = [
            dict(recipient_id="or_nope", outcome="awaiting_reply"),
            dict(recipient_id=rid, outcome="maybe"),
            dict(recipient_id=rid, outcome="awaiting_reply", channel="carrier_pigeon"),
            dict(recipient_id=rid, outcome="awaiting_reply", occurred_on="2026-02-30"),
            dict(recipient_id=rid, outcome="awaiting_reply", occurred_on=_days(1)),  # tomorrow
            dict(recipient_id=rid, outcome="no_answer", direction="in"),
            dict(recipient_id=rid, outcome="consult_scheduled"),  # no date
            dict(recipient_id=rid, outcome="call_back", due_on=_days(-3)),  # due before it happened
        ]
        for kw in bad:
            rid_ = kw.pop("recipient_id")
            kw.setdefault("channel", "email")
            kw.setdefault("occurred_on", _days(0))
            with self.assertRaises(ol.OutreachLogError, msg=kw):
                ol.log_attempt(self.conn, rid_, today=D0, **kw)
        self.assertEqual(self.n_attempts(), 0)

    def test_unknown_recipient_is_not_found(self):
        with self.assertRaises(ol.OutreachLogError) as cm:
            ol.log_attempt(self.conn, "or_nope", channel="phone", outcome="no_answer", today=D0)
        self.assertEqual(cm.exception.kind, "not-found")

    def test_source_follows_who_entered_it(self):
        rid = self.contact()
        a = self.log(rid, by="Pat Person")
        b = self.log(rid, by="agent:claude-test; directed-by:Pat Person", outcome="left_message", channel="phone")
        self.assertEqual(a["source"], "person")
        self.assertEqual(b["source"], "agent")
        with self.assertRaises(ol.OutreachLogError):
            self.log(rid, by="agent:x", source="person")
        with self.assertRaises(ol.OutreachLogError):  # mail sources need a message hash
            self.log(rid, source="mail_sent")

    def test_mail_ref_is_recorded_once(self):
        rid = self.contact()
        ref = "a" * 64
        self.log(rid, source="mail_sent", mail_ref=ref)
        with self.assertRaises(ol.OutreachLogError) as cm:
            self.log(rid, source="mail_sent", mail_ref=ref)
        self.assertEqual(cm.exception.kind, "duplicate")
        self.assertEqual(self.n_attempts(), 1)


class CadenceTests(Base):
    def test_one_follow_up_then_no_response(self):
        rid = self.contact()
        self.assertEqual(self.thread(rid, 0)["state"], "not_contacted")
        self.log(rid, on=0)
        t = self.thread(rid, 3)
        self.assertEqual(t["state"], "waiting")
        self.assertEqual(t["next_on"], _days(7))
        self.assertEqual(self.due_ids(6), [])
        self.assertEqual(self.due_ids(7), [rid])
        self.assertEqual(ol.due(self.conn, today=D0 + timedelta(days=9))[0]["overdue_days"], 2)
        self.log(rid, on=8, channel="phone", outcome="left_message")  # the one follow-up
        self.assertEqual(self.due_ids(20), [])  # no second follow-up by default
        self.assertEqual(self.thread(rid, 14)["state"], "waiting")
        self.assertEqual(self.thread(rid, 15)["state"], "no_response")

    def test_a_reply_resets_the_count(self):
        rid = self.contact()
        self.log(rid, on=0)
        self.log(rid, on=7, outcome="awaiting_reply")  # follow-up used
        self.log(rid, on=9, direction="in", outcome="needs_info")
        t = self.thread(rid, 9)
        self.assertEqual(t["state"], "your_move")
        self.assertIn(rid, self.due_ids(9))
        self.log(rid, on=10, outcome="awaiting_reply")  # sent what they asked for
        self.assertEqual(self.thread(rid, 17)["follow_ups_left"], 1)
        self.assertIn(rid, self.due_ids(17))

    def test_settings_change_the_cadence(self):
        rid = self.contact()
        ol.set_setting(self.conn, "follow_up_days", 3)
        ol.set_setting(self.conn, "max_follow_ups", 0)
        self.log(rid, on=0)
        self.assertEqual(self.due_ids(5), [])
        self.assertEqual(self.thread(rid, 3)["state"], "no_response")
        with self.assertRaises(ol.OutreachLogError):
            ol.set_setting(self.conn, "follow_up_days", 0)
        with self.assertRaises(ol.OutreachLogError):
            ol.set_setting(self.conn, "max_follow_ups", 9)
        with self.assertRaises(ol.OutreachLogError):
            ol.set_setting(self.conn, "follow_up_days", 5, by="agent:x")

    def test_promised_date_overrides_the_cadence(self):
        rid = self.contact()
        self.log(rid, on=0, channel="phone", direction="out", outcome="conflict_check", due_on=_days(2))
        self.assertEqual(self.due_ids(1), [])
        self.assertEqual(self.due_ids(2), [rid])


class ConsultTests(Base):
    def test_reminders_and_then_record_how_it_went(self):
        rid = self.contact()
        self.log(rid, on=0, channel="phone", outcome="consult_scheduled", due_on=_days(5), note="2:00 pm by phone")
        self.assertEqual(self.due_ids(3), [])
        actions = {d: ol.due(self.conn, today=D0 + timedelta(days=d))[0]["action"] for d in (4, 5, 6)}
        self.assertIn("tomorrow", actions[4])
        self.assertIn("today", actions[5])
        self.assertIn("how", actions[6])
        self.log(rid, on=5, channel="in_person", direction="in", outcome="retained")
        self.assertEqual(self.thread(rid, 6)["state"], "retained")
        self.assertEqual(self.due_ids(30), [])


class SuppressionTests(Base):
    def test_declined_is_never_due_and_is_sticky_for_import(self):
        rid = self.contact(intake_url="https://example.org/avery/contact")
        self.log(rid, on=0)
        self.log(rid, on=2, direction="in", outcome="declined")
        self.assertEqual(self.thread(rid, 9)["state"], "declined")
        self.assertEqual(self.due_ids(30), [])
        row = self.conn.execute("SELECT status FROM outreach_recipients WHERE id=?", (rid,)).fetchone()
        self.assertEqual(row["status"], "declined")
        n = self.conn.execute("SELECT COUNT(*) FROM outreach_suppression").fetchall()[0][0]
        self.assertEqual(n, 1)

    def test_contact_without_intake_url_is_suppressed_by_id(self):
        rid = self.contact()
        self.log(rid, on=0, direction="in", outcome="opted_out")
        self.assertEqual(self.thread(rid, 1)["state"], "opted_out")
        self.assertTrue(self.conn.execute("SELECT 1 FROM outreach_suppression WHERE key=?",
                                          (f"recipient:{rid}",)).fetchall())

    def test_logging_to_a_suppressed_office_warns(self):
        rid = self.contact()
        self.log(rid, on=0, direction="in", outcome="opted_out")
        a = self.log(rid, on=1, channel="phone", outcome="no_answer")
        self.assertIn("asked not to be contacted", a["warning"])

    def test_old_batch_path_decline_also_counts(self):
        ids = outreach.seed_synthetic(self.conn)
        outreach.set_response(self.conn, ids[0], "declined")
        self.log(ids[0], on=0)
        self.assertEqual(self.thread(ids[0], 9)["state"], "declined")
        self.assertNotIn(ids[0], self.due_ids(30))


class WithdrawTests(Base):
    def test_withdrawn_rows_stay_but_stop_counting(self):
        rid = self.contact()
        a = self.log(rid, on=0)
        ol.withdraw(self.conn, a["id"], reason="logged the wrong office", by="Pat Person")
        self.assertEqual(self.thread(rid, 9)["state"], "not_contacted")
        rows = ol.attempts(self.conn, rid, include_withdrawn=True)
        self.assertEqual(rows[0]["status"], "withdrawn")
        self.assertEqual(rows[0]["withdrawn_reason"], "logged the wrong office")
        self.assertEqual(ol.attempts(self.conn, rid), [])
        with self.assertRaises(ol.OutreachLogError):
            ol.withdraw(self.conn, a["id"], reason="again", by="Pat Person")

    def test_agents_cannot_withdraw_and_a_reason_is_required(self):
        rid = self.contact()
        a = self.log(rid, on=0)
        with self.assertRaises(ol.OutreachLogError):
            ol.withdraw(self.conn, a["id"], reason="x", by="agent:test")
        with self.assertRaises(ol.OutreachLogError):
            ol.withdraw(self.conn, a["id"], reason=" ", by="Pat Person")

    def test_withdrawing_a_mistaken_decline_lifts_it(self):
        rid = self.contact(intake_url="https://example.org/avery/contact")
        self.log(rid, on=0)
        bad = self.log(rid, on=1, direction="in", outcome="declined")
        ol.withdraw(self.conn, bad["id"], reason="clicked the wrong outcome", by="Pat Person")
        self.assertEqual(self.thread(rid, 2)["state"], "waiting")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM outreach_suppression").fetchall()[0][0], 0)
        row = self.conn.execute("SELECT status FROM outreach_recipients WHERE id=?", (rid,)).fetchone()
        self.assertEqual(row["status"], "tracked")


class BoardAndReadOnlyTests(Base):
    def test_board_lists_tracked_and_contacted_not_bare_candidates(self):
        a = self.contact()
        b = self.contact(name="Blake Example", source_url="https://example.org/blake")
        self.log(b, on=0)
        board = ol.board(self.conn, today=D0)
        self.assertEqual({r["id"] for r in board}, {a, b})
        rows = {r["id"]: r for r in board}
        self.assertEqual(rows[b]["last"]["outcome"], "awaiting_reply")
        self.assertEqual(rows[a]["last"], None)

    def test_read_only_store_that_predates_the_tables(self):
        d = tempfile.mkdtemp(prefix="mk-olog-old-")
        store.create(d)
        conn = store.connect_readonly(d)
        self.addCleanup(conn.close)
        self.assertEqual(ol.board(conn, today=D0), [])
        self.assertEqual(ol.due(conn, today=D0), [])
        self.assertEqual(ol.settings(conn)["follow_up_days"], 7)

    def test_read_only_store_with_attempts(self):
        rid = self.contact()
        self.log(rid, on=0)
        self.conn.commit()
        conn = store.connect_readonly(self.d)
        self.addCleanup(conn.close)
        self.assertEqual([d["recipient_id"] for d in ol.due(conn, today=D0 + timedelta(days=7))], [rid])
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("INSERT INTO outreach_settings (key,value,set_by,set_at) VALUES ('x','1','p','t')")


class UpdateContactTests(unittest.TestCase):
    """Correcting an office's email, phone or organization: on the same office, by a person, recorded."""

    def setUp(self):
        self.conn = store.connect(tempfile.mkdtemp(prefix="mk-ocontact-"))
        self.addCleanup(self.conn.close)
        self.rid = ol.add_contact(self.conn, name="Avery Example", source_url="https://example.org/a",
                                  by="agent:test")["id"]

    def test_adds_corrects_and_clears_on_the_same_office(self):
        r = ol.update_contact(self.conn, self.rid, email="avery@example.org", org="Example Law", by="human:Sam")
        self.assertEqual((r["email"], r["org"], r["phone"], r["changed"]),
                         ("avery@example.org", "Example Law", None, ["email", "org"]))
        t = ol.thread(self.conn, self.rid)
        self.assertEqual((t["email"], t["org"], t["destination_type"]), ("avery@example.org", "Example Law", "email"))
        self.assertIn("entered-by-person", t["flags"])
        ol.update_contact(self.conn, self.rid, email="", phone="555 010 0100", by="human:Sam")
        t = ol.thread(self.conn, self.rid)
        self.assertEqual((t["email"], t["phone"], t["org"]), (None, "555 010 0100", "Example Law"))
        self.assertEqual(len(ol.board(self.conn)), 1)

    def test_records_who_and_which_fields_but_not_the_details(self):
        ol.update_contact(self.conn, self.rid, email="avery@example.org", phone="555 010 0100", by="human:Sam")
        (e,) = self.conn.execute("SELECT text, actors, occurred_on FROM events").fetchall()
        self.assertEqual((e["actors"], e["occurred_on"]), ("human:Sam", date.today().isoformat()))
        self.assertIn("email, phone", e["text"])
        self.assertIn(self.rid, e["text"])
        self.assertNotIn("avery@example.org", e["text"])
        self.assertNotIn("555", e["text"])

    def test_refusals_write_nothing(self):
        ol.add_contact(self.conn, name="Blake Example", found_via="a friend", email="blake@example.org")
        for kw, words in (({"email": "guess@example.org", "by": "agent:test"}, "person's decision"),
                          ({"email": "guess@example.org", "by": "agent"}, "person's decision"),
                          ({"email": "not an address"}, "not an email"), ({"phone": "12"}, "not a phone"),
                          ({"email": "BLAKE@example.org"}, "already on"), ({}, "nothing to change"),
                          ({"org": ""}, "nothing to change")):
            with self.subTest(kw), self.assertRaisesRegex(ol.OutreachLogError, words):
                ol.update_contact(self.conn, self.rid, **{"by": "human", **kw})
        with self.assertRaises(ol.OutreachLogError) as caught:
            ol.update_contact(self.conn, "or_missing", email="x@example.org", by="human")
        self.assertEqual(caught.exception.kind, "not-found")
        self.assertIsNone(ol.thread(self.conn, self.rid)["email"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
