"""Counsel outreach attempt log: append-only attempts, worked-out state, follow-up cadence, suppression.

How it could fail, and the test that would catch it:
- an attempt to an unknown office, a bad channel/outcome/date or a future date is half-written -> refusals write nothing
- an inbound "no answer" (nonsense) is accepted -> refused
- a withdrawn attempt still drives the state, or a withdraw deletes the row -> withdraw tests
- an agent withdraws, records an address or claims to be the person -> refused
- follow-ups never stop, or start again after the office has answered -> cadence tests
- a declined/opted-out office (either path) is still due -> suppression tests
- a consultation passes without a reminder or a prompt to record how it went -> consult tests
- an email sent after an answer undoes it, or a call and its voicemail use up the follow-up -> answer tests
- two programs add the new columns at once and one crashes -> first-writer test
- a read-only store that predates the tables crashes the morning check -> read-only test
Synthetic offices on example.org only.
"""
import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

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
    def test_a_name_is_enough_and_a_missing_page_is_flagged(self):
        with self.assertRaises(ol.OutreachLogError):
            ol.add_contact(self.conn, name=" ")
        self.assertIn("no-source", ol.add_contact(self.conn, name="No Source")["flags"])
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


    def test_same_name_and_org_or_source_refused_with_the_existing_id(self):
        rid = self.contact(name="Sam Roe", org="Roe Law")
        other = self.contact(name="Kim Poe")
        for kw in (dict(name="sam  roe", org="ROE LAW", source_url="https://example.org/elsewhere"),
                   dict(name="Sam Roe")):
            with self.assertRaises(ol.OutreachLogError) as cm:
                self.contact(**kw)
            self.assertIn(rid, str(cm.exception))
        with self.assertRaises(ol.OutreachLogError) as cm:
            self.contact(name="Kim Poe")
        self.assertIn(other, str(cm.exception))
        self.contact(name="Sam Roe", org="Another Firm")  # a namesake elsewhere
        self.contact(name="Kim Poe", source_url="https://example.org/another-kim")
        bare = ol.add_contact(self.conn, name="Lee Moe")["id"]  # a name is enough, once
        with self.assertRaisesRegex(ol.OutreachLogError, bare):
            ol.add_contact(self.conn, name="lee moe")
        ol.add_contact(self.conn, name="Lee Moe", phone="555 010 0100")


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


class AnswerTests(Base):
    def test_a_call_and_its_voicemail_are_one_try(self):
        rid = self.contact()
        self.log(rid, "no_answer", channel="phone")
        self.log(rid, "left_message", channel="voicemail")
        self.assertEqual(self.due_ids(7), [rid])
        self.assertEqual(self.thread(rid, 7)["action"], "send a follow-up (1 of 1)")

    def test_an_email_after_an_answer_keeps_the_answer(self):
        cases = (("consult_scheduled", "consult_scheduled"), ("consult_offered", "your_move"),
                 ("needs_info", "your_move"), ("call_back", "your_move"), ("conflict_check", "conflict_check"),
                 ("referred_elsewhere", "referred_elsewhere"))
        for n, (outcome, state) in enumerate(cases):
            rid = self.contact(name=f"Office {outcome}")
            self.log(rid, on=0)
            self.log(rid, outcome, on=1, direction="in", due_on=_days(9) if outcome == "consult_scheduled" else None)
            self.log(rid, on=2, source="mail_sent", mail_ref=f"{n:064x}")
            for day in (2, 9, 40):
                self.assertEqual(self.thread(rid, day)["state"], state, (outcome, day))
        actions = {d["name"]: d["action"] for d in ol.due(self.conn, today=D0 + timedelta(days=9))}
        self.assertEqual(actions["Office consult_scheduled"], "consultation today")
        self.assertEqual(actions["Office consult_offered"], "schedule the consultation")
        self.assertEqual(actions["Office needs_info"], "check back on what you sent (1 of 1)")

    def test_an_office_that_answered_never_becomes_no_response(self):
        rid = self.contact()
        self.log(rid, "needs_info", on=0, direction="in")
        for on in (1, 9, 20):
            self.log(rid, on=on)
        t = self.thread(rid, 60)
        self.assertEqual((t["state"], t["due"]), ("your_move", False))

    def test_sent_mail_found_later_does_not_erase_a_same_day_answer(self):
        rid = self.contact()
        self.log(rid, "consult_offered", on=0, channel="phone", direction="in")
        self.log(rid, on=0, source="mail_sent", mail_ref="d" * 64)
        d = ol.due(self.conn, today=D0)
        self.assertEqual([(x["recipient_id"], x["action"]) for x in d], [(rid, "schedule the consultation")])

    def test_your_own_next_date_after_an_answer_is_kept(self):
        rid = self.contact()
        self.log(rid, "needs_info", on=0, direction="in")
        self.log(rid, on=1, due_on=_days(20))
        self.assertEqual(self.thread(rid, 9)["next_on"], _days(20))

    def test_retained_after_a_decline_and_the_reverse(self):
        a, b = self.contact(name="A"), self.contact(name="B")
        self.log(a, "declined", on=0, direction="in")
        self.log(a, "retained", on=9, direction="in")
        self.log(b, "retained", on=0, direction="in")
        self.log(b, "declined", on=9, direction="in")
        self.assertEqual(self.thread(a, 9)["state"], "retained")
        self.assertEqual(self.thread(b, 9)["state"], "declined")

    def test_as_of_leaves_out_what_came_later(self):
        rid = self.contact()
        self.log(rid, on=2)
        self.log(rid, "declined", on=20, direction="in")
        t = self.thread(rid, 5)
        self.assertEqual((t["state"], t["attempt_count"]), ("waiting", 1))
        self.assertEqual(ol.board(self.conn, today=D0 + timedelta(days=5))[0]["state"], "waiting")
        self.assertEqual(self.thread(rid, 1)["state"], "not_contacted")
        self.assertEqual(self.thread(rid, 20)["state"], "declined")

    def test_batch_flow_replies_show_on_the_board(self):
        ids = outreach.seed_synthetic(self.conn)
        for rid, reply in zip(ids, ("consultation", "conflict_check", "follow_up")):
            outreach.set_response(self.conn, rid, reply)
        self.assertEqual([self.thread(r, 0)["state"] for r in ids], ["your_move", "conflict_check", "your_move"])


    def test_a_reply_to_a_sent_batch_stops_the_follow_up(self):
        for n, (transport, status, want) in enumerate((("nosend", "simulated", ("waiting", True)),
                                                       ("smtp", "sent", ("your_move", False)))):
            rid = self.contact(name=transport, source_url=f"https://example.org/{transport}")
            with self.conn:
                self.conn.execute("INSERT INTO outreach_batches (id,transport,manifest_sha256,created_at) VALUES "
                                  "(?,?,'x',?)", (transport, transport, f"{_days(0)}T{n}"))
                self.conn.execute("INSERT INTO outreach_batch_items (batch_id,recipient_id,draft_id,send_status) "
                                  "VALUES (?,?,'d',?)", (transport, rid, status))
            outreach.set_response(self.conn, rid, "consultation")
            self.log(rid, on=0)
            t = self.thread(rid, 8)
            self.assertEqual((t["state"], t["due"]), want, transport)
        self.assertEqual(t["action"], "schedule the consultation, or log how it went")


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

    def test_a_later_decline_does_not_soften_an_opt_out(self):
        rid = self.contact()
        out = self.log(rid, "opted_out", on=0, direction="in")
        self.log(rid, "declined", on=1, direction="in")
        self.assertEqual(self.thread(rid, 1)["state"], "opted_out")
        self.assertEqual(self.thread(rid, 1)["stage"], "opted_out")
        ol.withdraw(self.conn, out["id"], reason="misheard", by="Pat Person")
        self.assertEqual(self.thread(rid, 1)["state"], "declined")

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


    def test_two_mistaken_declines_lift_in_either_order(self):
        clock = (f"2026-04-01T00:00:{n:02}+00:00" for n in range(60))
        with mock.patch.object(ol, "now_iso", lambda: next(clock)):
            for name, step in (("Oldest First", 1), ("Newest First", -1)):
                rid = self.contact(name=name)
                self.log(rid, on=0)
                made = [self.log(rid, "declined", on=1, direction="in") for _ in range(2)]
                for a in made[::step]:
                    self.assertEqual(self.thread(rid, 2)["state"], "declined")
                    ol.withdraw(self.conn, a["id"], reason="wrong office", by="Pat Person")
                self.assertEqual(self.thread(rid, 2)["state"], "waiting", name)

    def test_an_older_batch_decline_is_not_lifted(self):
        rid = outreach.seed_synthetic(self.conn)[0]
        outreach.set_response(self.conn, rid, "declined")
        with mock.patch.object(ol, "now_iso", lambda: "2099-01-01T00:00:00+00:00"):
            a = self.log(rid, "declined", on=0, direction="in")
            ol.withdraw(self.conn, a["id"], reason="x", by="Pat Person")
        self.assertEqual(self.thread(rid, 1)["state"], "declined")

    def test_a_shared_intake_page_stays_suppressed_while_either_office_declines(self):
        shared = dict(org="Firm", jurisdiction="", practice_area="", intake_channel="web form", match_reason="",
                      intake_url="https://example.org/firm/contact", source_url="https://example.org/firm")
        a, b = (outreach.add_recipient(self.conn, name=n, **shared) for n in ("Avery Example", "Blake Example"))
        first, second = (self.log(r, "declined", on=0, direction="in") for r in (a, b))
        count = lambda: self.conn.execute("SELECT COUNT(*) FROM outreach_suppression").fetchone()[0]  # noqa: E731
        ol.withdraw(self.conn, first["id"], reason="wrong office", by="Pat Person")
        self.assertEqual((count(), self.thread(a, 1)["state"], self.thread(b, 1)["state"]), (1, "declined", "declined"))
        ol.withdraw(self.conn, second["id"], reason="wrong office", by="Pat Person")
        self.assertEqual((count(), self.thread(a, 1)["state"], self.thread(b, 1)["state"]),
                         (0, "not_contacted", "not_contacted"))

    def test_withdrawing_a_decline_restores_the_stage(self):
        rid = outreach.seed_synthetic(self.conn)[0]
        a = self.log(rid, "declined", on=0, direction="in")
        ol.withdraw(self.conn, a["id"], reason="wrong office", by="Pat Person")
        self.assertEqual(self.thread(rid, 1)["stage"], "shortlisted")
        self.assertIn(rid, [t["id"] for t in ol.board(self.conn, today=D0)])


class BoardAndReadOnlyTests(Base):
    def test_two_first_writers_do_not_crash(self):
        """The other program adds the columns between this one's look and its ALTER TABLE."""
        db = store.db_path(self.d)
        outreach._ensure(self.conn)
        done = []

        class Raced(sqlite3.Connection):
            def execute(self, sql, *args):
                cur = super().execute(sql, *args)
                if "table_info(outreach_recipients)" not in sql or len(done) > 3:
                    return cur
                rows = cur.fetchall()
                done.append(1)
                if len(done) == 3:  # the log's own look, after the two in outreach._ensure
                    rival = store.connect(os.path.dirname(os.path.dirname(db)))
                    ol._ensure(rival)
                    rival.close()
                return rows

        conn = sqlite3.connect(db, factory=Raced)
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        ol._ensure(conn)
        self.assertIn("phone", [r[1] for r in self.conn.execute("PRAGMA table_info(outreach_recipients)")])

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
        self.assertEqual((r["email"], r["org"], r["phone"]), ("avery@example.org", "Example Law", None))
        t = ol.thread(self.conn, self.rid)
        self.assertEqual((t["email"], t["org"], t["destination_type"]), ("avery@example.org", "Example Law", "email"))
        self.assertIn("entered-by-person", t["flags"])
        ol.update_contact(self.conn, self.rid, email="", phone="555 010 0100", by="human:Sam")
        t = ol.thread(self.conn, self.rid)
        self.assertEqual((t["email"], t["phone"], t["org"]), (None, "555 010 0100", "Example Law"))
        self.assertEqual(len(ol.board(self.conn)), 1)

    def changes(self):
        return [tuple(r) for r in self.conn.execute("SELECT field, old, new, source_url, changed_by FROM "
                                                    "outreach_contact_changes ORDER BY rowid")]

    def test_records_who_and_what_changed_outside_the_case_timeline(self):
        ol.update_contact(self.conn, self.rid, org="Example Law", source_url="https://example.org/a", by="human:Sam")
        ol.update_contact(self.conn, self.rid, phone="555 010 0100", by="human:Sam")
        ol.update_contact(self.conn, self.rid, org="Other Law", source_url="https://example.org/b", by="human:Sam")
        self.assertEqual(self.changes(), [("org", None, "Example Law", None, "human:Sam"),
                                          ("phone", None, "555 010 0100", None, "human:Sam"),
                                          ("org", "Example Law", "Other Law", None, "human:Sam"),
                                          ("phone", "555 010 0100", "555 010 0100", "https://example.org/b", "human:Sam")])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)

    def test_a_change_table_from_before_organizations_is_carried_over(self):
        ol.update_contact(self.conn, self.rid, email="avery@example.org", by="human:Sam")
        self.conn.executescript("ALTER TABLE outreach_contact_changes RENAME TO x;"
                                + ol.CHANGES_SCHEMA.replace(",'org'", "")
                                + "INSERT INTO outreach_contact_changes SELECT * FROM x; DROP TABLE x;")
        ol.update_contact(self.conn, self.rid, org="Example Law", by="human:Sam")
        self.assertEqual([c[0] for c in self.changes()], ["email", "org"])

    def test_an_organization_cannot_make_a_duplicate(self):
        a = ol.add_contact(self.conn, name="Blake Example", org="Firm A", found_via="a friend")["id"]
        b = ol.add_contact(self.conn, name="Blake Example", org="Firm B", found_via="a friend")["id"]
        for org in ("firm  a", ""):  # what add_contact refuses: the same organization, or none and the same source
            with self.assertRaisesRegex(ol.OutreachLogError, f"already in this case as office {a}"):
                ol.update_contact(self.conn, b, org=org, by="human")
        ol.update_contact(self.conn, b, org="Firm C", by="human")
        ol.update_contact(self.conn, b, org="FIRM C", by="human")  # its own name is not a duplicate
        for n in "xy":  # a source page and no "found via": different pages, different offices
            c = ol.add_contact(self.conn, name="Casey Example", org=n, source_url=f"https://example.org/{n}")["id"]
        ol.update_contact(self.conn, c, org="", by="human")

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
        self.assertEqual(self.changes(), [])


if __name__ == "__main__":
    unittest.main()
