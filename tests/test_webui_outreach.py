"""Local UI: lawyer outreach (the "Finding a lawyer" tab). Board, add, log, withdraw, next message,
settings, replies to review and the efforts list.

How it could fail, and the test that catches it:
- the page sends mail -> there is no send route; the next email comes back as text and a mailto:
  link the person opens in their own mail program
- a write is recorded as someone the page names -> the server's operator is the author (and
  test_webui_security refuses a body naming one)
- a read creates or migrates outreach tables -> GET on a case that never used outreach leaves the
  store as it was
- a reply found in the mailbox changes an office on its own -> only the review route confirms it,
  once
- the efforts list leaks a note -> the sentinel never appears in it
- a write to one case touches another -> the other case's store is unchanged
Synthetic data only. Run: python3 -m unittest discover -s tests -p test_webui_outreach.py -v
"""
import hashlib
import os
import sys
import unittest
from datetime import date, timedelta
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webui_helpers import OPERATOR, ServerCase, store  # noqa: E402

from matterkit import outreach_mail as om  # noqa: E402

POSTURE = {"court": "U.S. District Court for the District of Example", "role": "a self-represented plaintiff",
           "issue_general": "a home-repair contract dispute", "sender_name": "Sam Example",
           "callback_phone": "555 010 0123"}
NOTE = "lilac-sentinel what they said about the case"
EIGHT_DAYS_AGO = (date.today() - timedelta(days=8)).isoformat()


class OutreachRoutes(ServerCase):
    def setUp(self):
        super().setUp()
        self.A = "Alpha v. City"
        self.base = self.case_path(self.A, "/outreach")

    def ok(self, method, path, body=None):
        status, _, data = self.api(method, path, body)
        self.assertEqual(status, 200, data)
        return data

    def refused(self, method, path, body=None, status=400):
        got, _, data = self.api(method, path, body)
        self.assertEqual(got, status, data)
        return data["error"]

    def add(self, **body):
        body.setdefault("name", "Avery Example")
        body.setdefault("source_url", "https://example.org/avery")
        return self.ok("POST", self.base + "/offices", body)["office"]

    def tables(self, case_dir):
        conn = store.connect_readonly(case_dir)
        try:
            return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()

    def test_empty_case_reads_without_writing(self):
        before = self.tables(self.alpha)
        data = self.ok("GET", self.base)
        self.assertEqual((data["board"], data["due"], data["replies"]), ([], [], []))
        self.assertEqual(data["settings"]["follow_up_days"], 7)
        self.assertIn(["voicemail", "Voicemail"], data["choices"]["channels"])
        self.assertIn(["declined", "Declined"], data["choices"]["outcomes"])
        self.assertEqual(data["choices"]["posture"][:3], ["court", "role", "case_type"])
        self.ok("GET", self.base + "/efforts")
        self.assertEqual(self.tables(self.alpha), before)  # a read never creates the outreach tables

    def test_add_log_due_and_status(self):
        office = self.add(org="Example Law", email="avery@example.org", phone="555 010 0100")
        self.assertEqual(office["added_by"], f"human:{OPERATOR}")
        self.assertEqual(office["state"], "not_contacted")
        made = self.ok("POST", self.base + f"/offices/{office['id']}/attempts",
                       {"channel": "email", "outcome": "awaiting_reply", "occurred_on": EIGHT_DAYS_AGO, "note": NOTE})
        self.assertEqual(made["attempt"]["created_by"], f"human:{OPERATOR}")
        self.assertEqual(made["attempt"]["source"], "person")
        self.assertEqual(made["office"]["state"], "waiting")
        data = self.ok("GET", self.base)
        (item,) = data["due"]
        self.assertEqual((item["recipient_id"], item["action"]), (office["id"], "send a follow-up (1 of 1)"))
        self.assertEqual(data["board"][0]["attempts"][0]["note"], NOTE)
        status = self.ok("GET", self.case_path(self.A, "/status"))["status"]
        self.assertEqual((status["outreach_due"], status["outreach_replies"]), (1, 0))
        self.assertNotIn(NOTE, self.ok("GET", self.base + "/efforts?declaration=1")["text"])
        self.assertEqual(self.ok("GET", self.case_path("Beta Matter", "/outreach"))["board"], [])

    def test_refusals(self):
        self.assertIn("name is missing", self.refused("POST", self.base + "/offices", {"found_via": "x"}))
        self.assertIn("no-source", self.ok("POST", self.base + "/offices", {"name": "No Source"})["office"]["flags"])
        office = self.add(email="avery@example.org")
        self.assertIn("already on office", self.refused("POST", self.base + "/offices",
                                                        {"name": "Again", "found_via": "x", "email": "avery@example.org"}))
        attempts = self.base + f"/offices/{office['id']}/attempts"
        self.assertIn("future", self.refused("POST", attempts, {"channel": "phone", "outcome": "no_answer",
                                                                "occurred_on": "2999-01-01"}))
        self.refused("POST", attempts, {"channel": "pigeon", "outcome": "no_answer"})
        self.refused("POST", attempts, {"channel": "phone", "outcome": "no_answer", "direction": "sideways"})
        self.refused("POST", self.base + "/offices/or_000000000000/attempts", {"channel": "phone", "outcome": "no_answer"},
                     status=404)
        self.refused("POST", self.base + "/attempts/oa_000000000000/withdraw", {"reason": "x"}, status=404)

    def test_withdraw_needs_a_reason_and_lifts_a_mistaken_decline(self):
        office = self.add()
        made = self.ok("POST", self.base + f"/offices/{office['id']}/attempts",
                       {"channel": "phone", "outcome": "declined", "direction": "in"})
        self.assertEqual(made["office"]["state"], "declined")
        again = self.ok("POST", self.base + f"/offices/{office['id']}/attempts", {"channel": "phone", "outcome": "no_answer"})
        self.assertIn("already declined", again["warning"])
        withdraw = self.base + f"/attempts/{made['attempt']['id']}/withdraw"
        self.assertIn("reason", self.refused("POST", withdraw, {}))
        done = self.ok("POST", withdraw, {"reason": "that was a different office"})
        self.assertEqual(done["office"]["state"], "waiting")
        self.assertIn("already withdrawn", self.refused("POST", withdraw, {"reason": "again"}))

    def test_next_message_needs_the_posture_and_is_never_sent(self):
        office = self.add(email="avery@example.org")
        script = self.base + f"/offices/{office['id']}/script"
        self.assertIn("Fill in About you and the case first", self.refused("GET", script + "?kind=email"))
        self.assertIn("unknown setting", self.refused("POST", self.base + "/settings", {"mail_adapter": "himalaya"}))
        self.assertIn("unknown posture field", self.refused("POST", self.base + "/settings", {"posture": {"mood": "x"}}))
        self.assertIn("from 1 to 60", self.refused("POST", self.base + "/settings", {"follow_up_days": 0}))
        saved = self.ok("POST", self.base + "/settings", {"posture": POSTURE, "follow_up_days": 10, "watch_names": True})
        self.assertEqual((saved["settings"]["posture"]["sender_name"], saved["settings"]["follow_up_days"],
                          saved["settings"]["watch_names"]), ("Sam Example", 10, True))
        cleared = self.ok("POST", self.base + "/settings", {"posture": {"callback_phone": ""}})
        self.assertNotIn("callback_phone", cleared["settings"]["posture"])
        self.assertEqual(cleared["settings"]["posture"]["court"], POSTURE["court"])  # other fields kept
        email = self.ok("GET", script + "?kind=email")
        self.assertEqual((email["kind"], email["to"]), ("first", "avery@example.org"))
        self.assertTrue(email["mailto"].startswith("mailto:avery@example.org?subject="))
        self.assertIn("%0D%0A", email["mailto"])
        self.assertIn("not a law-firm advertisement", unquote(email["mailto"]))
        call = self.ok("GET", script + "?kind=call")
        self.assertIn("Sam Example", call["text"])
        self.assertNotIn("matter.py", call["text"])  # the page has its own log form
        self.assertIn("call-back number", self.refused("GET", script + "?kind=voicemail"))
        self.refused("GET", script + "?kind=fax")
        self.ok("POST", self.base + f"/offices/{office['id']}/attempts", {"channel": "phone", "outcome": "declined"})
        self.assertIn("declined", self.refused("GET", script + "?kind=email"))

    def test_a_safety_refusal_says_why(self):
        office = self.add(email="avery@example.org")
        self.ok("POST", self.base + "/settings", {"posture": POSTURE | {"issue_general": "see attached exhibit 4"}})
        for kind in ("email", "call", "voicemail"):
            self.assertIn("draft refused", self.refused("GET", self.base + f"/offices/{office['id']}/script?kind={kind}"))

    def test_edit_an_offices_address(self):
        office = self.add(source_url="", found_via="a friend's referral")
        path = self.base + f"/offices/{office['id']}/contact"
        got = self.ok("POST", path, {"email": "avery@example.org"})["office"]
        self.assertEqual((got["id"], got["email"]), (office["id"], "avery@example.org"))
        self.assertIn("no page on file", got["email_problem"])
        got = self.ok("POST", path, {"email": "avery@example.org", "source_url": "https://example.org/avery"})["office"]
        self.assertIsNone(got["email_problem"])
        got = self.ok("POST", path, {"email": "", "phone": "555 010 0100"})["office"]
        self.assertEqual((got["email"], got["phone"]), (None, "555 010 0100"))  # an emptied field clears it
        self.assertIn("nothing to change", self.refused("POST", path, {"phone": "555 010 0100"}))
        self.refused("POST", self.base + "/offices/or_000000000000/contact", {"phone": "555 010 0100"}, status=404)

    def test_review_a_reply_once(self):
        office = self.add(email="avery@example.org")
        self.ok("POST", self.base + f"/offices/{office['id']}/attempts", {"channel": "email", "outcome": "awaiting_reply"})
        conn = store.connect(self.alpha)
        om._ensure(conn)
        for iid, guess in (("om_111111111111", "consult_offered"), ("om_222222222222", "unclear")):
            conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,message_ref,address,subject,"
                         "message_on,suggested_outcome,excerpt,review,created_by,created_at) VALUES "
                         "(?,?,'reply','himalaya',?,'avery@example.org','Re: inquiry',?,?,'We can talk Tuesday.',"
                         "'pending','agent:test','t')",
                         (iid, office["id"], hashlib.sha256(iid.encode()).hexdigest(), date.today().isoformat(), guess))
        conn.commit()
        conn.close()
        replies = self.ok("GET", self.base)["replies"]
        self.assertEqual({r["id"] for r in replies}, {"om_111111111111", "om_222222222222"})
        self.assertEqual(self.ok("GET", self.case_path(self.A, "/status"))["status"]["outreach_replies"], 2)
        self.assertIn("decision", self.refused("POST", self.base + "/replies/om_111111111111", {"decision": "maybe"}))
        self.assertIn("outcome", self.refused("POST", self.base + "/replies/om_222222222222", {"decision": "confirm"}))
        done = self.ok("POST", self.base + "/replies/om_111111111111", {"decision": "confirm"})
        self.assertEqual(done["office"]["state"], "your_move")
        self.assertEqual(done["office"]["last"]["source"], "mail_reply")
        self.refused("POST", self.base + "/replies/om_111111111111", {"decision": "dismiss"})
        self.ok("POST", self.base + "/replies/om_222222222222", {"decision": "dismiss"})
        self.assertEqual(self.ok("GET", self.base)["replies"], [])
        self.refused("POST", self.base + "/replies/om_000000000000", {"decision": "dismiss"}, status=404)

    def test_efforts_formats(self):
        office = self.add(org="Example Law")
        self.ok("POST", self.base + f"/offices/{office['id']}/attempts", {"channel": "phone", "outcome": "left_message"})
        self.ok("POST", self.base + "/settings", {"posture": POSTURE})
        csv_out = self.ok("GET", self.base + "/efforts?format=csv")
        self.assertEqual((csv_out["format"], csv_out["filename"]), ("csv", "efforts-to-obtain-counsel.csv"))
        self.assertTrue(csv_out["text"].startswith("date,office,method,outcome,how_known\n"))
        md = self.ok("GET", self.base + "/efforts?format=md&declaration=1")
        self.assertIn("DECLARATION OF SAM EXAMPLE", md["text"])
        self.assertEqual(md["filename"], "efforts-to-obtain-counsel.md")
        self.refused("GET", self.base + "/efforts?format=pdf")
        self.refused("GET", self.base + "/efforts?format=csv&declaration=1")
        self.refused("GET", self.base + "/efforts?declaration=maybe")


if __name__ == "__main__":
    unittest.main()
