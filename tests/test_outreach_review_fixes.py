"""Regression tests for the 15 findings of the 2026-12-25 code review of counsel outreach tracking
(docs/superpowers/reviews/2026-12-25-counsel-outreach-code/). Each test names its finding (F1..F14;
F15 is in tests/webui_js/outreach.mjs) and fails without the fix.

The himalaya answers here follow what `himalaya json-schema` prints for v2.0.0: envelope search is an
object with a required `envelopes` list whose items require a string `id`; message add is an object
with a required string `id` and a required boolean `sent`.
Synthetic offices only (reserved domains: example.org, *.example).
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_outreach_mail import MailBase, TODAY, env, raw  # noqa: E402

from matterkit import consent, discovery, outreach, outreach_compose as oc, outreach_efforts as oe  # noqa: E402
from matterkit import outreach_log as ol, outreach_mail as om, outreach_watch as ow, store  # noqa: E402

D0 = date(2026, 3, 2)
ME = "Pat Person"


def ago(n):
    return TODAY - timedelta(days=n)


class Mail(MailBase):
    """MailBase with both offices contacted by email 10 days ago, so the check has something to look for."""

    def setUp(self):
        super().setUp()
        self.turn_on()

    def contacted(self, rid, days=10, **kw):
        kw = {"channel": "phone", "outcome": "no_answer"} | kw
        return ol.log_attempt(self.conn, rid, occurred_on=ago(days), by=ME, **kw)

    def searches(self):
        return [c["argv"] for c in self.calls() if "search" in c["argv"]]

    def queries(self):
        return [a[a.index("--") + 1:] for a in self.searches()]

    def count(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchall()[0][0]


class F1ConsentPerCall(Mail):
    def test_revoking_mid_check_stops_the_next_call(self):
        self.contacted(self.firm)
        self.contacted(self.solo)
        real = om.Himalaya.search

        def search_then_revoke(h, *a, **kw):
            out = real(h, *a, **kw)
            consent.revoke(self.d, [om.PROVIDER])
            return out
        with mock.patch.object(om.Himalaya, "search", search_then_revoke):
            with self.assertRaises(om.MailError):
                om.check(self.conn, self.d, by=ME)
        self.assertEqual(len(self.searches()), 1)

    def test_the_daily_budget_is_enforced_per_call_and_said_plainly(self):
        self.contacted(self.firm)
        consent.revoke(self.d, [om.PROVIDER])
        consent.write_human_grant(self.d, om.PROVIDER, list(om.ENDPOINTS), list(om.PAYLOAD_TYPES), ME, "test",
                                  daily_budget=1, authorized_callers=[consent.ANY_CALLER])
        with self.assertRaises(om.MailError) as cm:
            om.check(self.conn, self.d, by=ME)
        self.assertEqual(len(self.searches()), 1)
        self.assertIn("limit", str(cm.exception))

    def test_a_failed_call_still_leaves_an_egress_line(self):
        self.contacted(self.firm)
        self.set_data({"fail": True})
        with self.assertRaises(om.MailError):
            om.check(self.conn, self.d, by=ME)
        self.assertEqual(len(self.egress().splitlines()), 1)
        with self.assertRaises(om.MailError):
            om.save_draft(self.conn, self.d, self.solo, by=ME)
        self.assertEqual([json.loads(x)["endpoint"] for x in self.egress().splitlines()], ["search", "drafts"])


class F2OnlyWhatWasContacted(Mail):
    def test_an_office_never_contacted_is_never_searched_for(self):
        r = om.check(self.conn, self.d, by=ME)
        self.assertEqual((r["searched"], self.calls()), (0, []))

    def test_searches_start_at_the_first_contact_not_when_the_office_was_added(self):
        self.contacted(self.firm, days=60)
        om.check(self.conn, self.d, by=ME)
        since = ago(61).isoformat()
        self.assertCountEqual(self.queries(), [["to", "avery@firm.example", "and", "after", since],
                                               ["from", "avery@firm.example", "and", "after", since]])

    def test_a_draft_alone_searches_sent_only_until_it_is_found_there(self):
        om.save_draft(self.conn, self.d, self.firm, by=ME, today=ago(5))
        om.check(self.conn, self.d, by=ME)
        self.assertEqual(self.queries(), [["to", "avery@firm.example", "and", "after", ago(6).isoformat()]])
        self.set_data({"sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 4)]})
        r = om.check(self.conn, self.d, by=ME)
        self.assertEqual(r["sent_logged"], 1)
        self.assertIn(["from", "avery@firm.example", "and", "after", ago(5).isoformat()], self.queries())

    def test_a_withdrawn_contact_does_not_count(self):
        a = self.contacted(self.firm)
        ol.withdraw(self.conn, a["id"], reason="wrong office", by=ME)
        om.check(self.conn, self.d, by=ME)
        self.assertEqual(self.calls(), [])

    def test_older_mail_is_dropped_even_if_the_server_returns_it(self):
        self.contacted(self.firm, days=10)
        self.set_data({"sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 200)],
                       "inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 200)],
                       "raw": {"r1": raw("avery@firm.example", "old and unrelated")}})
        r = om.check(self.conn, self.d, by=ME)
        self.assertEqual((r["sent_logged"], r["replies"], r["skipped"]), (0, 0, 2))
        self.assertEqual([c for c in self.calls() if "read" in c["argv"]], [])

    def test_an_office_at_a_shared_address_gets_the_replies_from_its_own_time(self):
        later = ol.add_contact(self.conn, name="Casey Example", source_url="https://example.org/c")["id"]
        self.conn.execute("UPDATE outreach_recipients SET email='avery@firm.example' WHERE id=?", (later,))  # an import
        self.conn.commit()
        self.contacted(self.firm, days=40)
        self.contacted(later, days=5)
        self.set_data({"inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 30),
                                 env("r2", "r2", "avery@firm.example", "sam@example.net", 2),
                                 env("r3", "r3", "paralegal@firm.example", "sam@example.net", 2)],
                       "raw": {"r1": raw("avery@firm.example", "first"), "r2": raw("avery@firm.example", "second")}})
        self.assertEqual(len(om.check(self.conn, self.d, by=ME)["warnings"]), 2)  # which office it was is a guess
        self.assertEqual({f["excerpt"]: f["recipient_id"] for f in om.findings(self.conn)},
                         {"first": self.firm, "second": later})


class F3AnswerShapes(Mail):
    def answer(self, value):
        return mock.patch.object(om.Himalaya, "_run", lambda h, argv, stdin=None, **kw: json.dumps(value).encode())

    def test_a_search_answer_of_the_wrong_shape_is_an_error_not_no_mail(self):
        h = om.Himalaya(binary="/bin/himalaya")
        for bad in (None, [], [{"id": "1"}], {}, {"messages": []}, {"envelopes": None}, {"envelopes": {}},
                    {"envelopes": ["1"]}, {"envelopes": [{"subject": "x"}]}, {"envelopes": [{"id": 7}]},
                    {"envelopes": [{"id": ""}]}, {"envelopes": [{"id": "1", "from": "a@example.org"}]}):
            with self.answer(bad), self.assertRaises(om.MailError, msg=bad):
                h.search("inbox", ["from", "x@example.org"])
        with self.answer({"envelopes": []}):
            self.assertEqual(h.search("inbox", ["from", "x@example.org"]), ([], True))

    def test_a_draft_answer_of_the_wrong_shape_is_an_error(self):
        h = om.Himalaya(binary="/bin/himalaya")
        for bad in (None, [], {}, {"sent": False}, {"id": "", "sent": False}, {"id": "7"}, {"id": 7, "sent": False}):
            with self.answer(bad), self.assertRaises(om.MailError, msg=bad):
                h.save_draft(b"x", "drafts")


class F4Pages(Mail):
    def test_every_page_is_read_with_consent_and_a_record_for_each(self):
        self.contacted(self.firm, days=100)
        self.set_data({"sent": [env(f"s{i}", f"s{i}", "sam@example.net", "avery@firm.example", 1 + i % 90)
                                for i in range(120)]})
        r = om.check(self.conn, self.d, by=ME)
        self.assertEqual(r["sent_logged"], 120)
        self.assertEqual(r["incomplete"], 0)
        pages = [a[a.index("--page") + 1] for a in self.searches() if a[a.index("--mailbox") + 1] == "sent"]
        self.assertEqual(pages, ["1", "2", "3"])
        self.assertEqual(len(self.egress().splitlines()), len(self.calls()))

    def test_an_error_past_the_last_page_ends_the_search(self):
        self.contacted(self.firm)
        self.set_data({"sent": [env(f"s{i}", f"s{i}", "sam@example.net", "avery@firm.example", 1) for i in range(50)],
                       "strict_pages": True})
        self.assertEqual(om.check(self.conn, self.d, by=ME)["sent_logged"], 50)

    def test_a_search_cut_short_says_so(self):
        self.contacted(self.firm)
        self.set_data({"sent": [env(f"s{i}", f"s{i}", "sam@example.net", "avery@firm.example", 1) for i in range(120)]})
        with mock.patch.object(om, "MAX_PAGES", 2):
            r = om.check(self.conn, self.d, by=ME)
        self.assertEqual((r["sent_logged"], r["incomplete"]), (100, 1))


class F5OneDraft(Mail):
    def test_two_saves_at_once_make_one_draft(self):
        real, entered, go = om.Himalaya.save_draft, threading.Event(), threading.Event()

        def slow(h, *a, **kw):
            entered.set()
            go.wait(10)
            return real(h, *a, **kw)
        results = []

        def first():
            conn = store.connect(self.d)
            try:
                results.append(om.save_draft(conn, self.d, self.firm, by=ME))
            finally:
                conn.close()
        with mock.patch.object(om.Himalaya, "save_draft", slow):
            t = threading.Thread(target=first)
            t.start()
            self.assertTrue(entered.wait(10))
            with self.assertRaises(om.MailError) as cm:
                om.save_draft(self.conn, self.d, self.firm, by=ME)
            go.set()
            t.join(20)
        self.assertIn("being saved", str(cm.exception))
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(results[0]["ref"], "77")
        self.assertTrue(om.save_draft(self.conn, self.d, self.firm, by=ME)["already"])

    def test_a_plain_failure_can_be_tried_again(self):
        self.set_data({"fail": True})
        with self.assertRaises(om.MailError):
            om.save_draft(self.conn, self.d, self.firm, by=ME)
        self.set_data({})
        self.assertFalse(om.save_draft(self.conn, self.d, self.firm, by=ME)["already"])

    def test_an_unknown_result_is_not_repeated_until_the_person_says_so(self):
        with mock.patch.object(om.Himalaya, "_run", side_effect=om.MailUncertain("no answer in time")):
            with self.assertRaises(om.MailError):
                om.save_draft(self.conn, self.d, self.firm, by=ME)
        self.conn.execute("UPDATE outreach_mail_items SET created_at='2026-01-01T00:00:00+00:00'")
        self.conn.commit()
        with self.assertRaises(om.MailError) as cm:
            om.save_draft(self.conn, self.d, self.firm, by=ME)
        self.assertIn("Drafts", str(cm.exception))
        self.assertIn("--retry", str(cm.exception))
        self.assertEqual(self.calls(), [])
        r = om.save_draft(self.conn, self.d, self.firm, by=ME, retry=True)
        self.assertEqual((r["ref"], r["already"], len(self.calls()), self.count("outreach_mail_items")), ("77", False, 1, 1))


class F12BadReplies(Mail):
    def test_an_unreadable_reply_is_reported_and_blocks_nothing(self):
        self.contacted(self.firm)
        self.contacted(self.solo)
        bad = ("From: avery@firm.example\nSubject: Re\nMIME-Version: 1.0\n"
               "Content-Type: text/plain; charset=invalid-charset\n\nWe must decline.\n")
        self.set_data({"inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 2),
                                 env("r2", "r2", "blake.example@freemail.example", "sam@example.net", 2)],
                       "raw": {"r1": bad, "r2": raw("blake.example@freemail.example", "Please call our office.")}})
        self.assertEqual(om.check(self.conn, self.d, by=ME)["replies"], 2)
        found = {f["recipient_id"]: f for f in om.findings(self.conn)}
        self.assertEqual(found[self.firm]["suggested_outcome"], "unclear")  # no guess from text it could not read
        self.assertIn("could not read", found[self.firm]["excerpt"])
        self.assertEqual(found[self.solo]["suggested_outcome"], "call_back")
        self.assertEqual(om.check(self.conn, self.d, by=ME)["replies"], 0)

    def test_a_huge_reply_is_read_only_up_to_a_limit(self):
        self.contacted(self.firm)
        self.set_data({"inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 2)],
                       "raw": {"r1": raw("avery@firm.example", "We are unable to help.\n" + "x" * 300_000)}})
        seen = []
        real = om.excerpt
        with mock.patch.object(om, "MAX_MESSAGE", 50_000), \
                mock.patch.object(om, "excerpt", lambda b: seen.append(len(b)) or real(b)):
            om.check(self.conn, self.d, by=ME)
        self.assertEqual(seen, [50_000])
        self.assertEqual(om.findings(self.conn)[0]["suggested_outcome"], "declined")

    def test_hostile_html_is_handled_quickly(self):
        head = "From: x@example.org\nMIME-Version: 1.0\nContent-Type: text/html; charset=utf-8\n\n"
        start = time.monotonic()
        for body in ("<script" * 150_000, "<" * 1_000_000, "<br " * 200_000):
            om.excerpt((head + body).encode())
        self.assertLess(time.monotonic() - start, 10)
        text = om.excerpt((head + "<style>p{}</style><p>We can <b>help</b>.</p><script>x()</script>").encode())
        self.assertEqual(" ".join(text.split()), "We can help.")


class F13AllOrNothing(Mail):
    def test_a_check_that_fails_part_way_records_nothing(self):
        self.contacted(self.firm)
        self.set_data({"sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 4)], "fail_box": "inbox"})
        before = self.count("outreach_attempts")
        with self.assertRaises(om.MailError):
            om.check(self.conn, self.d, by=ME)
        self.assertEqual((self.count("outreach_attempts"), self.count("outreach_mail_items")), (before, 0))
        self.assertEqual(len(self.egress().splitlines()), 2)  # the calls are on record all the same
        self.set_data({"sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 4)]})
        self.assertEqual(om.check(self.conn, self.d, by=ME)["sent_logged"], 1)


class LogBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-orev-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)
        ol.set_setting(self.conn, "posture", {"court": "U.S. District Court for the District of Example",
                                              "role": "a self-represented plaintiff", "sender_name": "Sam Example",
                                              "issue_general": "a home-repair contract dispute"})

    def add(self, name="Avery Example", **kw):
        kw.setdefault("source_url", "https://example.org/avery")
        return ol.add_contact(self.conn, name=name, by=kw.pop("by", ME), **kw)["id"]

    def log(self, rid, outcome="awaiting_reply", on=0, **kw):
        kw = {"channel": "email", "by": ME} | kw
        return ol.log_attempt(self.conn, rid, outcome=outcome, occurred_on=D0 + timedelta(days=on),
                              today=D0 + timedelta(days=60), **kw)

    def state(self, rid, today=60):
        return ol.thread(self.conn, rid, today=D0 + timedelta(days=today))["state"]

    def withdraw(self, a):
        return ol.withdraw(self.conn, a["id"], reason="logged by mistake", by=ME)

    def declaration(self, today=60):
        return oe.export(self.conn, today=D0 + timedelta(days=today), with_declaration=True)

    def brief(self, **over):
        cand = {"name": "Avery Example", "org": "Example Law", "intake_url": "https://example.org/avery/contact",
                "source_url": "https://example.org/list", "intake_channel": "published web form",
                "match_reason": "lists contract work",
                "retrieved_at": date.today().isoformat(), "destination_type": "form"} | over
        path = os.path.join(self.d, "brief.json")
        with open(path, "w") as f:
            json.dump({"candidates": [cand]}, f)
        return discovery.import_brief(self.conn, path)


class F6Declaration(LogBase):
    def test_no_follow_up_is_claimed_when_none_was_sent(self):
        ol.set_setting(self.conn, "max_follow_ups", 0)
        self.log(self.add())
        text = self.declaration()
        self.assertNotIn("after a follow-up", text)
        self.assertNotIn("after follow-up", text)
        self.assertIn("1 did not respond", text)

    def test_an_offer_is_an_answer(self):
        self.log(self.add(), "consult_offered", direction="in")
        rid = self.add("Blake Example", source_url="https://example.org/b")
        self.log(rid)
        self.log(rid, "consult_offered", on=2, direction="in")
        text = self.declaration()
        self.assertNotIn("given an answer", text)
        self.assertIn("1 offered a consultation", text)

    def test_an_answer_stays_an_answer_after_i_write_back(self):
        rid = self.add()
        self.log(rid)
        self.log(rid, "needs_info", on=2, direction="in")
        self.log(rid, on=3)
        self.assertIn("1 asked for more information", self.declaration(today=4))

    def test_a_lawyer_who_agreed_is_never_hidden_by_a_decline(self):
        for order in (("declined", "retained"), ("retained", "declined")):
            rid = self.add("Office " + order[0], source_url="https://example.org/" + order[0])
            first = self.log(rid, order[0], direction="in")
            second = self.log(rid, order[1], on=3, direction="in")
            text = self.declaration()
            self.assertNotIn("no attorney has agreed", text)
            self.assertIn("[CHECK:", text)
            self.assertEqual(self.state(rid), order[1])
            self.withdraw(first)
            self.withdraw(second)

    def test_someone_who_contacted_me_is_not_someone_i_contacted(self):
        self.log(self.add(), "declined", direction="in")
        rid = self.add("Blake Example", source_url="https://example.org/b")
        self.log(rid, on=1)
        self.log(rid, "declined", on=2, direction="in")
        text = self.declaration()
        self.assertIn("1 attorney or legal organization", text.split("DECLARATION")[1])
        self.assertIn("1 attempt in all", text)
        self.assertIn("On 2026-03-03, I contacted or tried to contact", text)
        self.assertIn("In addition, 1 attorney or legal organization contacted me", text)
        self.assertIn("Of those I contacted or tried to contact, 1 declined.", text)

    def test_only_inbound_contacts(self):
        self.log(self.add(), "declined", direction="in")
        text = self.declaration()
        self.assertNotIn("I contacted or tried", text)
        self.assertIn("[CHECK:", text)

    def test_asked_not_to_be_contacted_is_not_called_a_decline(self):
        rid = self.add()
        self.log(rid)
        self.log(rid, "opted_out", on=1, direction="in")
        text = self.declaration()
        self.assertIn("1 asked me not to contact them again", text)
        self.assertNotIn("1 declined", text)


class F7Suppression(LogBase):
    def setUp(self):
        super().setUp()
        self.clock = iter(f"2026-12-01T00:{m:02d}:00+00:00" for m in range(60))
        p = mock.patch.object(ol, "now_iso", lambda: next(self.clock))
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        return self.conn.execute("SELECT * FROM outreach_suppression").fetchall()

    def test_both_withdrawal_orders_lift_it(self):
        for flip in (False, True):
            rid = self.add(source_url=f"https://example.org/{flip}")
            pair = [self.log(rid, "declined", direction="in"), self.log(rid, "declined", on=1, direction="in")]
            first, second = reversed(pair) if flip else pair
            self.withdraw(first)
            self.assertEqual(self.state(rid), "declined")
            self.withdraw(second)
            self.assertEqual((self.state(rid), len(self.rows())), ("not_contacted", 0), flip)

    def test_a_decline_recorded_another_way_is_kept(self):
        ids = outreach.seed_synthetic(self.conn)
        outreach.set_response(self.conn, ids[0], "declined")
        a = self.log(ids[0], "opted_out", direction="in")
        self.assertEqual(self.state(ids[0]), "opted_out")
        self.withdraw(a)
        self.assertEqual((self.state(ids[0]), len(self.rows())), ("declined", 1))
        # and when the batch reply comes after the logged one
        b = self.log(ids[1], "declined", direction="in")
        outreach.set_response(self.conn, ids[1], "declined")
        self.withdraw(b)
        self.assertEqual(self.state(ids[1]), "declined")

    def test_withdrawing_the_opt_out_leaves_the_decline(self):
        rid = self.add()
        self.log(rid, "declined", direction="in")
        out = self.log(rid, "opted_out", on=1, direction="in")
        self.log(rid, "declined", on=2, direction="in")
        self.assertEqual(self.state(rid), "opted_out")  # the stronger request holds
        self.withdraw(out)
        self.assertEqual((self.state(rid), self.rows()[0]["reason"]), ("declined", "declined"))

    def test_lifting_puts_the_earlier_stage_back(self):
        ids = outreach.seed_synthetic(self.conn)  # shortlisted
        self.withdraw(self.log(ids[0], "declined", direction="in"))
        self.assertIn(ids[0], [t["id"] for t in ol.board(self.conn)])
        self.assertEqual(ol.thread(self.conn, ids[0])["stage"], "shortlisted")


class F8Sources(LogBase):
    def test_logging_needs_no_source(self):
        made = ol.add_contact(self.conn, name="No Source", by=ME)
        self.assertIn("no-source", made["flags"])
        self.log(made["id"], "no_answer", channel="phone")
        self.assertIn("No Source", oe.export(self.conn))

    def test_a_draft_needs_the_page_that_publishes_the_address(self):
        rid = self.add(source_url=None, found_via="a friend's referral", email="avery@firm.example")
        with self.assertRaises(ol.OutreachLogError) as cm:
            oc.next_email(self.conn, rid)
        self.assertIn("page", str(cm.exception))
        self.assertIn("outreach edit", str(cm.exception))
        self.assertTrue(ol.thread(self.conn, rid)["email_problem"])
        ol.update_contact(self.conn, rid, source_url="https://example.org/avery", by=ME)
        self.assertEqual(oc.next_email(self.conn, rid)["to"], "avery@firm.example")
        self.assertIsNone(ol.thread(self.conn, rid)["email_problem"])

    def test_a_directory_is_never_written_to(self):
        for dest, ok in (("directory", False), ("form", False), ("portal", False), ("email", True)):
            r = self.brief(destination_type=dest, intake_url=f"https://example.org/{dest}", email="desk@example.org",
                           quoted_from_source="write to desk@example.org", intake_verbatim_on_source=True)
            rid = r["imported"][0]
            if ok:
                self.assertEqual(oc.next_email(self.conn, rid)["to"], "desk@example.org")
            else:
                with self.assertRaises(ol.OutreachLogError, msg=dest):
                    oc.next_email(self.conn, rid)


class F9EditContact(LogBase):
    def test_a_person_adds_an_address_to_an_agents_entry(self):
        rid = self.add(by="agent:test", intake_url="https://example.org/avery/contact")
        self.log(rid)
        t = ol.update_contact(self.conn, rid, email="avery@firm.example", phone="555 010 0100",
                              source_url="https://example.org/avery/contact", by=ME)
        self.assertEqual((t["id"], t["email"], t["phone"], t["attempt_count"]),
                         (rid, "avery@firm.example", "555 010 0100", 1))
        self.assertEqual(t["added_by"], "agent:test")
        self.assertIn("entered-by-person", t["flags"])
        self.assertEqual(oc.follow_up_email(self.conn, rid, today=D0 + timedelta(days=1))["to"], "avery@firm.example")
        ol.update_contact(self.conn, rid, email="intake@firm.example", by=ME)
        changes = self.conn.execute("SELECT field, old, new, source_url, changed_by FROM outreach_contact_changes "
                                    "ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in changes],
                         [("email", None, "avery@firm.example", "https://example.org/avery/contact", ME),
                          ("phone", None, "555 010 0100", "https://example.org/avery/contact", ME),
                          ("email", "avery@firm.example", "intake@firm.example", None, ME)])
        self.assertTrue(ol.thread(self.conn, rid)["email_problem"])  # the old page does not vouch for a new address

    def test_refusals_change_nothing(self):
        a = self.add(email="avery@firm.example")
        b = self.add("Blake Example", source_url="https://example.org/b")
        for rid, kw in ((b, {"email": "blake@firm.example", "by": "agent:test"}), (b, {"email": "AVERY@firm.example"}),
                        (b, {"email": "nope"}), (b, {}), (b, {"source_url": "https://example.org/b"}),
                        ("or_000000000000", {"phone": "555 010 0100"}), (a, {"email": "avery@firm.example"}),
                        (b, {"email": "blake@firm.example", "source_url": "example.org"})):
            with self.assertRaises(ol.OutreachLogError, msg=kw):
                ol.update_contact(self.conn, rid, **({"by": ME} | kw))
        self.assertIsNone(ol.thread(self.conn, b)["email"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM outreach_contact_changes").fetchall()[0][0], 0)

    def test_clearing_an_address(self):
        rid = self.add(email="avery@firm.example")
        self.assertIsNone(ol.update_contact(self.conn, rid, clear=["email"], by=ME)["email"])
        with self.assertRaises(ol.OutreachLogError):
            oc.next_email(self.conn, rid)


class F10Reimport(LogBase):
    def test_reimporting_keeps_a_hand_added_office(self):
        rid = self.add(intake_url="https://example.org/avery/contact", email="avery@firm.example")
        r = self.brief()
        self.assertEqual(r["reused"], [rid])
        (t,) = ol.board(self.conn)
        self.assertEqual((t["stage"], t["email"], t["added_by"]), ("tracked", "avery@firm.example", ME))
        self.assertTrue({"manual-entry", "entered-by-person"} <= set(t["flags"]))
        self.assertEqual(oc.next_email(self.conn, rid)["to"], "avery@firm.example")

    def test_reimporting_a_candidate_keeps_who_entered_its_address(self):
        rid = self.brief()["imported"][0]
        ol.update_contact(self.conn, rid, email="avery@firm.example", by=ME)
        self.brief()
        self.assertIn("entered-by-person", ol.thread(self.conn, rid)["flags"])
        with self.assertRaises(ol.OutreachLogError):  # still no page for that address
            oc.next_email(self.conn, rid)


class F11OlderReplies(LogBase):
    def test_a_reply_from_the_batch_flow_is_not_not_contacted(self):
        ids = outreach.seed_synthetic(self.conn)
        for rid, reply, state in zip(ids, ("consultation", "conflict_check", "follow_up"),
                                     ("your_move", "conflict_check", "your_move")):
            outreach.set_response(self.conn, rid, reply)
            t = ol.thread(self.conn, rid)
            self.assertEqual((t["state"], t["due"], t["attempt_count"]), (state, False, 0), reply)
            self.assertTrue(t["action"])
            ol.update_contact(self.conn, rid, email=f"{rid}@example.org", source_url="https://example.org/x", by=ME)
            with self.assertRaises(ol.OutreachLogError):
                oc.next_email(self.conn, rid)
        self.assertEqual(oe.collect(self.conn)["counts"]["attempts"], 0)
        rows = [{"due_date": (TODAY + timedelta(days=3)).isoformat(), "label": "Response"}]
        self.assertIsNone(ow.summary(self.conn, TODAY, rows)["deadline"])  # a consultation was offered

    def test_a_simulation_is_not_a_contact(self):
        ids = outreach.seed_synthetic(self.conn)
        self.conn.execute("UPDATE outreach_recipients SET status='simulated' WHERE id=?", (ids[0],))
        self.assertEqual(ol.thread(self.conn, ids[0])["state"], "not_contacted")


class F14Refusals(LogBase):
    def test_a_safety_refusal_is_a_refusal_with_its_reason(self):
        ol.set_setting(self.conn, "posture", ol.settings(self.conn)["posture"]
                       | {"issue_general": "see exhibit 4", "callback_phone": "555 010 0100"})
        rid = self.add(email="avery@firm.example")
        for fn in (oc.next_email, oc.call_script, oc.voicemail_script):
            with self.assertRaises(ol.OutreachLogError) as cm:
                fn(self.conn, rid)
            self.assertIn("exhibit", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
