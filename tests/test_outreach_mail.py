"""Outreach mail: drafts (eml / himalaya), the send guard, the mail check, reviewing replies.

A fake `himalaya` on PATH records every command line and answers like the real one (`--json`
shapes from `himalaya json-schema`). It ignores search filters and returns everything in a mailbox,
like the least helpful server, so the kit's own checks are what keep other mail out.

How it could fail, and the test that catches it:
- matter-kit sends mail -> the guard refuses send/--send and any unlisted command; himalaya saying
  "sent": true is refused; the only commands run are message add / envelope search / message read
- mail is read or drafts saved without the person's switch -> no grant, no call (fake log empty)
- case text goes out without a record, or the record holds the text -> one hash-only egress line
- unrelated mail is read or logged -> only an office's exact address counts, never its domain
- one unreadable message or office stops every check -> it is skipped with a warning, the rest goes on
- the quoted original decides the guess -> quotes and the kit's own sentences are dropped first
- an answer from himalaya in another shape reads as "no replies" -> refused
- a reply changes an office's state on its own -> pending until a person confirms
- a message is counted twice, or a sent email you also logged is doubled -> dedupe and linking
- an agent saves drafts or confirms replies -> refused
Synthetic offices only (reserved domains: example.org, *.example).
"""
import email
import email.policy
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from matterkit import outreach_compose as oc, outreach_log as ol, outreach_mail as om, store

KIT = Path(__file__).resolve().parent.parent
TODAY = date.today()
POSTURE = {"court": "U.S. District Court for the District of Example", "role": "a self-represented plaintiff",
           "issue_general": "a home-repair contract dispute", "sender_name": "Sam Example"}
SENTINEL = "zebra-sentinel-issue"

FAKE = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
data = json.load(open(os.environ["FAKE_HIMALAYA_DATA"])) if os.environ.get("FAKE_HIMALAYA_DATA") else {{}}
stdin = sys.stdin.buffer.read().decode("utf-8", "replace") if "add" in argv else ""
with open(os.environ["FAKE_HIMALAYA_LOG"], "a") as f:
    f.write(json.dumps({{"argv": argv, "stdin": stdin}}) + "\n")
if data.get("fail") or ("search" in argv and data.get("fail_box") == argv[argv.index("--mailbox") + 1]):
    sys.stderr.write("authentication failed\n")
    sys.exit(1)
if "add" in argv:
    print(json.dumps(data.get("add_answer", {{"id": "77", "sent": data.get("report_sent", False)}})))
elif "search" in argv:
    box = argv[argv.index("--mailbox") + 1]
    page, size = (int(argv[argv.index(o) + 1]) if o in argv else d for o, d in (("--page", 1), ("--page-size", 25)))
    rows = data.get(box, [])
    if data.get("strict_pages") and page > 1 and (page - 1) * size >= len(rows):
        sys.stderr.write("page 2 out of bounds\n")
        sys.exit(1)
    print(json.dumps(data.get("search_answer", {{"envelopes": rows[(page - 1) * size:page * size]}})))
elif "read" in argv:
    sys.stdout.write(data["raw"][argv[-1]])
'''


def env(i, mid, frm, to, days_ago, subject="Re: inquiry"):
    when = (TODAY - timedelta(days=days_ago)).isoformat() + "T16:00:00+00:00"
    return {"id": i, "message-id": f"<{mid}@mail.example.org>", "date": when, "subject": subject,
            "from": [{"email": frm, "name": None}], "to": [{"email": to, "name": None}], "flags": []}


def parsed(data):
    msg = email.message_from_bytes(data if isinstance(data, bytes) else data.encode(), policy=email.policy.default)
    return msg, msg.get_body(preferencelist=("plain",)).get_content()


def raw(frm, body):
    return f"From: {frm}\nTo: sam@example.net\nSubject: Re: inquiry\n\n{body}\n"


class MailBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-omail-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)
        ol.set_setting(self.conn, "posture", POSTURE | {"issue_general": f"a home-repair contract dispute ({SENTINEL})"})
        self.firm = ol.add_contact(self.conn, name="Avery Example, Esq.", source_url="https://example.org/avery",
                                   email="avery@firm.example")["id"]
        self.solo = ol.add_contact(self.conn, name="Blake Example", source_url="https://example.org/blake",
                                   email="blake.example@freemail.example")["id"]
        bindir = tempfile.mkdtemp(prefix="mk-fakebin-")
        self.fake = os.path.join(bindir, "himalaya")
        with open(self.fake, "w") as f:
            f.write(FAKE.format(python=sys.executable))
        os.chmod(self.fake, os.stat(self.fake).st_mode | stat.S_IEXEC)
        self.log = os.path.join(bindir, "calls.jsonl")
        self.data = os.path.join(bindir, "data.json")
        self.set_data({})
        for k, v in (("PATH", bindir + os.pathsep + os.environ.get("PATH", "")), ("FAKE_HIMALAYA_LOG", self.log),
                     ("FAKE_HIMALAYA_DATA", self.data)):
            old = os.environ.get(k)
            os.environ[k] = v
            self.addCleanup(lambda k=k, old=old: os.environ.__setitem__(k, old) if old is not None
                            else os.environ.pop(k, None))

    def set_data(self, data):
        with open(self.data, "w") as f:
            json.dump(data, f)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(ln) for ln in f]

    def egress(self):
        p = os.path.join(self.d, ".matter", "egress.jsonl")
        if not os.path.exists(p):
            return ""
        with open(p) as f:
            return f.read()

    def turn_on(self):
        om.mail_on(self.d, self.conn, issuer="Pat Person", via="test")


class GuardTests(unittest.TestCase):
    def test_only_three_commands_and_never_send(self):
        h = om.Himalaya(binary="/bin/himalaya")
        for cmd, args in ((("message", "send"), []), (("smtp", "send"), []), (("message", "add"), ["--send"]),
                          (("message", "add"), ["--mailbox", "drafts", "--send"]),
                          (("envelope", "search"), ["--", "send"]), (("message", "delete"), [])):
            with self.assertRaises(om.MailError, msg=(cmd, args)):
                h._argv(cmd, args)
        with self.assertRaises(om.MailError):  # an option that is not on the list
            h._argv(("message", "read"), ["--config", "/tmp/x", "--", "1"])
        ok = h._argv(("envelope", "search"), ["--mailbox", "sent", "--page", "1", "--page-size", "50", "--", "to",
                                                      "sender@example.org"])
        self.assertEqual(ok[1:4], ["--json", "envelope", "search"])

    def test_only_the_exact_shapes(self):
        h = om.Himalaya(binary="/bin/himalaya")
        for cmd, args in ((("message", "add"), []), (("message", "add"), ["--mailbox", "sent", "--flag", "seen"]),
                          (("message", "add"), ["--mailbox", "drafts", "--flag", "draft", "extra"]),
                          (("message", "add"), ["--", "--sen"]), (("message", "add"), ["smtp"]),
                          (("envelope", "search"), ["--mailbox", "inbox", "--page-size", "50"]),
                          (("envelope", "search"), ["--mailbox", "inbox", "--page-size", "50", "--", "body", "x"])):
            with self.assertRaises(om.MailError, msg=(cmd, args)):
                h._argv(cmd, args)
        with self.assertRaises(om.MailError):
            h._argv(("message", "read"), ["--mailbox", "inbox", "--raw", "--", "1", "2"], json_out=False)
        h._argv(("message", "read"), ["--mailbox", "inbox", "--raw", "--", "-1"], json_out=False)
        om.Himalaya(account="work", binary="/x")._argv(("message", "add"), ["--mailbox", "drafts", "--flag", "draft"])

    def test_missing_binary(self):
        h = om.Himalaya()
        h.binary = None  # what shutil.which gives when himalaya is not installed
        with self.assertRaises(om.MailError) as cm:
            h._argv(("envelope", "search"), [])
        self.assertIn("not installed", str(cm.exception))

    def test_guess_and_excerpt(self):
        self.assertEqual(om.guess("I am out of the office until Monday. We cannot take new cases."), "auto_reply")
        self.assertEqual(om.guess("Unfortunately we are unable to take your matter. Try the lawyer referral service."),
                         "declined")
        self.assertEqual(om.guess("We'd need to run a conflict check first."), "conflict_check")
        self.assertEqual(om.guess("Happy to talk; you can book a time here."), "consult_offered")
        self.assertEqual(om.guess("Thanks for writing."), "unclear")
        text = om.excerpt(raw("x@example.org", "We can help.\n\nOn Mon, Sam wrote:\n> my original message"
                                               ).encode())
        self.assertEqual(text, "We can help.")

    def test_guess_reads_only_the_senders_words(self):
        m = {"first": f"{oc.FIRST_ASK}", "follow": f"{oc.FOLLOW_UP_ASK}"}
        for quoted in m.values():
            self.assertEqual(om.guess(quoted), "unclear")  # quoted with no mark at all
            outlook = f"Please call our office.\n\nFrom: Sam <sam@example.net>\nSent: Monday\nTo: Avery\nSubject: x\n\n{quoted}"
            wrapped = f"Please call our office.\n\nOn Mon, Dec 1, 2026 at 10:00 AM Sam Example\n<sam@example.net> wrote:\n\n{quoted}"
            for body in (outlook, wrapped):
                text, got = om._read_reply(raw("a@example.org", body).encode())
                self.assertEqual((text, got), ("Please call our office.", "call_back"))
            for page in (f"<div>Please call our office.</div><blockquote>{quoted}</blockquote>",
                         f'<div>Please call our office.</div><div class="gmail_quote">On Mon<div>{quoted}</div></div>'):
                self.assertEqual(om._read_reply(self.html(page)), ("Please call our office.", "call_back"))

    @staticmethod
    def html(page):
        return f"From: a@example.org\nContent-Type: text/html; charset=utf-8\n\n{page}".encode()

    def test_an_answer_below_the_quote_is_kept(self):
        text, got = om._read_reply(raw("a@example.org", "On Mon, Sam wrote:\n> hello\n\nPlease do not contact us."
                                       ).encode())
        self.assertEqual((text, got), ("Please do not contact us.", "opted_out"))
        text, got = om._read_reply(self.html("<blockquote>We are unable to help.</blockquote>"))
        self.assertEqual((text, got), ("We are unable to help.", "unclear"))  # shown, but not guessed from

    def test_guess_wording(self):
        for text, want in (("Happy to talk next week.\n\nTo unsubscribe from firm news click here", "consult_offered"),
                           ("Please unsubscribe me.", "opted_out"),
                           ("We can\u2019t take new cases. Please call our office if questions.", "declined"),
                           ("We don\u2019t handle this.", "declined"),
                           ("Our firm will not be representing you. Please call with questions.", "declined"),
                           ("We must pass on this. You may call the bar's lawyer referral service.", "declined"),
                           ("Unfortunately we must pass.", "declined"),
                           ("We must pass this on to our intake team. Please call our office.", "call_back"),
                           ("Please send no further messages; more information is not needed.", "opted_out"),
                           ("Please don't send us any more emails.", "opted_out"),
                           ("Sorry, I was out of the office. We are unable to take your case.", "declined")):
            self.assertEqual(om.guess(text), want, text)
        self.assertEqual(om._read_reply(self.html("<p>We can&#39;t take your case. Please call.</p>"))[1], "declined")
        for head in ("Auto-Submitted: auto-replied", "Subject: Automatic reply: Inquiry", "X-Autoreply: yes"):
            self.assertEqual(om._read_reply(f"{head}\n\nPlease call our office.".encode())[1], "auto_reply", head)

    def test_excerpt_cannot_drive_a_terminal(self):
        self.assertEqual(om.excerpt(raw("a@example.org", "ok \x1b[2J\x1b]0;x\x07hi\u202e").encode()), "ok hi")

    def test_hostile_html_is_quick(self):
        for piece in ("<", "<script", "<br ", "<!--", "On ", "&"):
            start = time.monotonic()
            om.excerpt(self.html(piece * 100000))
            self.assertLess(time.monotonic() - start, 5, piece)


class DraftTests(MailBase):
    def test_eml_draft_is_local_and_idempotent(self):
        r = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual(r["adapter"], "eml")
        with open(r["ref"], "rb") as f:
            msg, body = parsed(f.read())
        self.assertEqual(msg["To"].addresses[0].addr_spec, "avery@firm.example")
        self.assertEqual(msg["To"].addresses[0].display_name, "Avery Example, Esq.")
        self.assertTrue(msg["Subject"].startswith("Inquiry about possible representation"))
        self.assertIn(SENTINEL, body)
        self.assertNotIn("Message-ID", msg)  # the mail program assigns one; none that names this computer
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.egress(), "")
        again = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertTrue(again["already"])
        self.assertEqual(again["id"], r["id"])
        self.assertEqual(ol.thread(self.conn, self.firm)["state"], "not_contacted")  # a draft is not an attempt

    def test_agents_cannot_save_drafts(self):
        with self.assertRaises(ol.OutreachLogError):
            om.save_draft(self.conn, self.d, self.firm, by="agent:test")

    def test_himalaya_needs_the_switch(self):
        ol.set_setting(self.conn, "mail_adapter", "himalaya")
        with self.assertRaises(om.MailError):
            om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual(self.calls(), [])

    def test_himalaya_draft_exact_command_and_hash_only_egress(self):
        self.turn_on()
        r = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual((r["adapter"], r["ref"]), ("himalaya", "77"))
        (call,) = self.calls()
        self.assertEqual(call["argv"], ["--json", "message", "add", "--mailbox", "drafts", "--flag", "draft"])
        msg, body = parsed(call["stdin"])
        self.assertEqual(msg["To"].addresses[0].addr_spec, "avery@firm.example")
        self.assertIn(SENTINEL, body)
        lines = [json.loads(ln) for ln in self.egress().splitlines()]
        self.assertEqual([(x["provider"], x["endpoint"], x["payload_type"]) for x in lines],
                         [("himalaya", "drafts", "passage_text")])
        self.assertEqual(set(lines[0]), {"ts", "provider", "endpoint", "payload_type", "bytes", "sha256"})

    def test_a_draft_reported_as_sent_is_refused(self):
        self.turn_on()
        self.set_data({"report_sent": True})
        for _ in range(2):  # and it is not tried again on its own
            with self.assertRaises(om.MailError):
                om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(om.findings(self.conn, "all"), [])

    def test_a_failed_save_is_still_recorded_as_a_call(self):
        self.turn_on()
        self.set_data({"add_answer": {"id": "1"}})
        with self.assertRaises(om.MailError) as cm:
            om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertIn("did not confirm", str(cm.exception))
        self.set_data({"add_answer": []})
        with self.assertRaises(om.MailError):
            om.save_draft(self.conn, self.d, self.solo, by="Pat Person")
        self.assertEqual(len(self.egress().splitlines()), 2)
        with mock.patch.object(om.shutil, "which", return_value=None), self.assertRaises(om.MailError):
            om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual(len(self.egress().splitlines()), 2)  # himalaya never ran

    def test_a_saved_draft_counts_only_where_it_is(self):
        r = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        os.remove(r["ref"])
        again = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual((again["already"], again["id"], os.path.exists(again["ref"])), (False, r["id"], True))
        self.turn_on()
        moved = om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertEqual((moved["adapter"], moved["already"]), ("himalaya", False))

    def test_an_address_that_changes_on_the_to_line_is_refused(self):
        for bad in ("a(b)@firm.example", "jos\u00e9@firm.example"):
            with self.assertRaises(ol.OutreachLogError):
                ol.add_contact(self.conn, name="X", found_via="f", email=bad)
            with self.assertRaises(ol.OutreachLogError):  # one an older version or an import let in
                om.build_message({"name": "X", "to": bad, "subject": "s", "body": "b"})
        with self.assertRaises(ol.OutreachLogError):
            om.build_message({"name": "A\x0bBcc: q@q.example", "to": "a@firm.example", "subject": "s", "body": "b"})
        om.build_message({"name": 'X" <evil@e.example>, "Y', "to": "o'b+c@firm.example", "subject": "s", "body": "b"})

    def test_no_draft_while_a_reply_waits(self):
        ol.log_attempt(self.conn, self.firm, channel="phone", outcome="no_answer", occurred_on=TODAY - timedelta(days=9))
        self.turn_on()
        self.set_data({"inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 1)],
                       "raw": {"r1": raw("avery@firm.example", "Please do not contact us again.")}})
        om.check(self.conn, self.d, by="Pat Person")
        with self.assertRaises(ol.OutreachLogError) as cm:
            om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertIn("review", str(cm.exception))
        om.review(self.conn, om.findings(self.conn)[0]["id"], "dismiss", by="Pat Person")
        om.save_draft(self.conn, self.d, self.firm, by="Pat Person")

    def test_a_waiting_reply_replaces_the_follow_up(self):
        ol.log_attempt(self.conn, self.firm, channel="email", outcome="awaiting_reply", occurred_on="2026-03-02", by="Pat Person")
        due = lambda: [d["action"] for d in ol.due(self.conn, date(2026, 3, 20)) if d["recipient_id"] == self.firm]
        self.assertIn("send a follow-up", due()[0])
        self.turn_on()
        self.set_data({"inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 1)],
                       "raw": {"r1": raw("avery@firm.example", "Please do not contact us again.")}})
        om.check(self.conn, self.d, by="Pat Person")
        self.assertIn("send a follow-up", due()[0])  # on that day the reply had not come
        t = ol.thread(self.conn, self.firm)  # by now no follow-up is left, and the office would be closed
        self.assertEqual((t["action"], t["due"], t["next_on"], t["reply_waiting"]),
                         ("review the reply they sent", True, (TODAY - timedelta(days=1)).isoformat(), True))
        ol.log_attempt(self.conn, self.firm, channel="phone", outcome="left_message", occurred_on="2026-03-20")
        t = ol.thread(self.conn, self.firm)
        self.assertEqual((t["state"], t["closed"]), ("no_response", False))
        self.assertEqual([d["action"] for d in ol.due(self.conn)], ["review the reply they sent"])
        om.review(self.conn, om.findings(self.conn)[0]["id"], "dismiss", by="Pat Person")
        self.assertTrue(ol.thread(self.conn, self.firm)["closed"])
        self.assertEqual(ol.due(self.conn), [])

    def test_himalayas_reason_is_shown(self):
        clap = b"error: unexpected argument '--json' found\n\nUsage: himalaya\n\nFor more information, try '--help'.\n"
        self.assertIn("unexpected argument", om._why(b"", clap))
        self.assertEqual(om._why(b'{"error": "cannot log in"}', b"log line"), "cannot log in")

    def test_himalaya_failure_writes_nothing(self):
        self.turn_on()
        self.set_data({"fail": True})
        with self.assertRaises(om.MailError) as cm:
            om.save_draft(self.conn, self.d, self.firm, by="Pat Person")
        self.assertIn("authentication failed", str(cm.exception))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM outreach_mail_items").fetchall()[0][0], 0)

    def test_mail_off_returns_to_eml(self):
        self.turn_on()
        om.mail_off(self.d, self.conn, issuer="Pat Person")
        self.assertEqual(om.save_draft(self.conn, self.d, self.firm, by="Pat Person")["adapter"], "eml")
        with self.assertRaises(ol.OutreachLogError):
            om.mail_on(self.d, self.conn, issuer="agent:test", via="test")


class CheckTests(MailBase):
    """Both offices have a draft from five days ago; the check looks for it in Sent, then for replies."""

    def setUp(self):
        super().setUp()
        for rid in (self.firm, self.solo):
            om.save_draft(self.conn, self.d, rid, by="Pat Person", today=TODAY - timedelta(days=5))

    def mailbox(self):
        return {
            "sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 4),
                     env("s2", "s2", "sam@example.net", "blake.example@freemail.example", 3),
                     env("s3", "s3", "sam@example.net", "landlord@unrelated.example", 2)],
            "inbox": [env("r1", "r1", "avery@firm.example", "sam@example.net", 2),
                      env("r5", "r5", "paralegal@firm.example", "sam@example.net", 2),
                      env("r2", "r2", "blake.example@freemail.example", "sam@example.net", 1),
                      env("r3", "r3", "stranger@unrelated.example", "sam@example.net", 1),
                      env("r4", "r4", "someone.else@freemail.example", "sam@example.net", 1)],
            "raw": {"r1": raw("avery@firm.example", "Thank you. We are unable to take your matter."),
                    "r2": raw("blake.example@freemail.example", "Please call our office to set this up."),
                    "r5": raw("paralegal@firm.example", "private"),
                    "r3": raw("stranger@unrelated.example", "private"),
                    "r4": raw("someone.else@freemail.example", "private")},
        }

    def test_check_logs_sent_proposes_replies_and_reads_nothing_else(self):
        self.turn_on()
        self.set_data(self.mailbox())
        r = om.check(self.conn, self.d, by="Pat Person")
        self.assertEqual((r["sent_logged"], r["replies"]), (2, 2))
        # Sent: from the day before the draft. Inbox: from the day before the first contact, the sent email.
        drafted, firm, solo = ((TODAY - timedelta(days=n)).isoformat() for n in (6, 5, 4))
        searches = [c["argv"][c["argv"].index("--") + 1:] for c in self.calls() if "search" in c["argv"]]
        self.assertCountEqual(searches, [
            ["to", "avery@firm.example", "and", "after", drafted],
            ["from", "avery@firm.example", "and", "after", firm],
            ["to", "blake.example@freemail.example", "and", "after", drafted],
            ["from", "blake.example@freemail.example", "and", "after", solo],
        ])
        reads = [c["argv"][-1] for c in self.calls() if "read" in c["argv"]]
        self.assertCountEqual(reads, ["r1", "r2"])
        firm = ol.thread(self.conn, self.firm)
        self.assertEqual(firm["state"], "waiting")  # the reply waits for a person
        self.assertEqual(firm["last"]["source"], "mail_sent")
        self.assertEqual(firm["last"]["occurred_on"], (TODAY - timedelta(days=4)).isoformat())
        guesses = {f["recipient_id"]: f["suggested_outcome"] for f in om.findings(self.conn)}
        self.assertEqual(guesses, {self.firm: "declined", self.solo: "call_back"})
        self.assertNotIn("private", json.dumps(om.findings(self.conn, "all")))
        self.assertEqual(len(self.egress().splitlines()), 4 + 2)  # four searches, two reads
        again = om.check(self.conn, self.d, by="Pat Person")
        self.assertEqual((again["sent_logged"], again["replies"]), (0, 0))

    def test_a_sent_email_you_logged_is_linked_not_doubled(self):
        self.turn_on()
        self.set_data(self.mailbox())
        ol.log_attempt(self.conn, self.firm, channel="email", outcome="awaiting_reply",
                       occurred_on=TODAY - timedelta(days=4), by="Pat Person")
        r = om.check(self.conn, self.d, by="Pat Person")
        self.assertEqual((r["sent_logged"], r["sent_linked"]), (1, 1))
        self.assertEqual(ol.thread(self.conn, self.firm)["attempt_count"], 1)

    def test_review_confirm_dismiss_and_refusals(self):
        self.turn_on()
        self.set_data(self.mailbox())
        om.check(self.conn, self.d, by="agent:cron-test")  # an agent may run the check
        items = {f["recipient_id"]: f["id"] for f in om.findings(self.conn)}
        with self.assertRaises(ol.OutreachLogError):
            om.review(self.conn, items[self.firm], "confirm", by="agent:test")
        with self.assertRaises(ol.OutreachLogError) as cm:  # a guess that closes the office is typed out
            om.review(self.conn, items[self.firm], "confirm", by="Pat Person")
        self.assertIn("--outcome declined", str(cm.exception))
        done = om.review(self.conn, items[self.firm], "confirm", outcome="declined", by="Pat Person")
        self.assertEqual(done["review"], "confirmed")
        t = ol.thread(self.conn, self.firm)
        self.assertEqual(t["state"], "declined")
        self.assertEqual((t["last"]["direction"], t["last"]["source"]), ("in", "mail_reply"))
        with self.assertRaises(ol.OutreachLogError):
            om.review(self.conn, items[self.firm], "dismiss", by="Pat Person")
        om.review(self.conn, items[self.solo], "dismiss", by="Pat Person")
        self.assertEqual(ol.thread(self.conn, self.solo)["state"], "waiting")
        self.assertEqual(om.findings(self.conn), [])

    def test_unclear_needs_an_outcome(self):
        self.turn_on()
        box = self.mailbox()
        box["raw"]["r1"] = raw("avery@firm.example", "Thanks for writing.")
        self.set_data(box)
        om.check(self.conn, self.d, by="Pat Person")
        item = next(f for f in om.findings(self.conn) if f["recipient_id"] == self.firm)
        with self.assertRaises(ol.OutreachLogError):
            om.review(self.conn, item["id"], "confirm", by="Pat Person")
        om.review(self.conn, item["id"], "confirm", outcome="consult_offered", by="Pat Person")
        self.assertEqual(ol.thread(self.conn, self.firm)["state"], "your_move")

    def called(self, rid, days=10):
        ol.log_attempt(self.conn, rid, channel="phone", outcome="no_answer", occurred_on=TODAY - timedelta(days=days))

    def one(self, sent=(), inbox=(), raws=None, **kw):
        """Run a check over these messages."""
        self.turn_on()
        self.set_data({"sent": list(sent), "inbox": list(inbox), "raw": raws or {}} | kw)
        return om.check(self.conn, self.d, by="Pat Person")

    def test_an_email_after_their_answer_is_logged_and_keeps_the_answer(self):
        for outcome in ("consult_scheduled", "needs_info", "consult_offered", "conflict_check", "referred_elsewhere"):
            rid = ol.add_contact(self.conn, name=outcome, found_via="f", email=f"{outcome}@other.example")["id"]
            ol.log_attempt(self.conn, rid, channel="phone", outcome="left_message", occurred_on=TODAY - timedelta(days=5))
            ol.log_attempt(self.conn, rid, channel="phone", direction="in", outcome=outcome,
                           occurred_on=TODAY - timedelta(days=2),
                           due_on=TODAY + timedelta(days=1) if outcome == "consult_scheduled" else None)
            before = ol.thread(self.conn, rid)["state"]
            r = self.one([env(outcome, outcome, "sam@example.net", f"{outcome}@other.example", 1)])
            self.assertEqual((r["sent_logged"], r["warnings"]), (1, []), outcome)
            t = ol.thread(self.conn, rid)
            self.assertEqual((t["state"], t["attempt_count"], t["last"]["source"]), (before, 3, "mail_sent"))
        self.assertEqual(self.one([env(outcome, outcome, "sam@example.net", f"{outcome}@other.example", 1)])["warnings"], [])

    def test_what_you_sent_after_they_asked_ends_the_reminder(self):
        ol.log_attempt(self.conn, self.firm, channel="phone", direction="in", outcome="needs_info",  # they wrote first
                       occurred_on=TODAY - timedelta(days=3))
        self.assertEqual([d["action"] for d in ol.due(self.conn)], ["send what they asked for"])
        self.assertEqual(self.one([env("s1", "s1", "sam@example.net", "avery@firm.example", 1)])["sent_logged"], 1)
        self.assertEqual(ol.due(self.conn), [])
        self.assertIn("check back on what you sent", ol.thread(self.conn, self.firm)["action"])

    def test_the_count_does_not_depend_on_when_the_check_ran(self):
        self.called(self.firm)
        sent = [env(f"s{n}", f"s{n}", "sam@example.net", "avery@firm.example", n) for n in (9, 3)]
        got = env("r1", "r1", "avery@firm.example", "sam@example.net", 5)
        raws = {"r1": raw("avery@firm.example", "Please send more information.")}
        self.one(sent[:1], [got], raws)
        om.review(self.conn, om.findings(self.conn)[0]["id"], "confirm", by="Pat Person")
        self.one(sent, [got], raws)
        t = ol.thread(self.conn, self.firm)
        self.assertEqual((t["attempt_count"], t["state"]), (4, "your_move"))

    def test_an_email_after_an_opt_out_is_logged_with_a_warning(self):
        ol.log_attempt(self.conn, self.firm, channel="phone", direction="in", outcome="opted_out",
                       occurred_on=TODAY - timedelta(days=3))
        sent = [env(f"s{n}", f"s{n}", "sam@example.net", "avery@firm.example", n) for n in (1, 5)]
        r = self.one(sent)
        self.assertEqual((r["sent_logged"], len(r["warnings"])), (2, 1))  # the one before it is no mistake
        self.assertIn("asked not to be contacted", r["warnings"][0])

    def test_the_first_email_counts_when_they_answered_the_same_day(self):
        ol.log_attempt(self.conn, self.firm, channel="phone", direction="in", outcome="consult_offered")
        self.assertEqual(self.one([env("s1", "s1", "sam@example.net", "avery@firm.example", 0)])["sent_logged"], 1)

    def test_one_bad_message_does_not_stop_the_rest(self):
        self.called(self.firm)
        self.called(self.solo)
        odd = "Content-Type: text/plain; charset=unknown-8bit\n\nPlease call our office."
        r = self.one(inbox=[env("gone", "gone", "avery@firm.example", "sam@example.net", 1),
                            env("odd", "odd", "avery@firm.example", "sam@example.net", 1),
                            env("r2", "r2", "blake.example@freemail.example", "sam@example.net", 1)],
                     raws={"odd": odd, "r2": raw("blake.example@freemail.example", "Please call.")})
        self.assertEqual(r["replies"], 3)
        self.assertEqual(len(r["warnings"]), 1)  # "gone" could not be read, but they did reply: it waits for review
        found = {f["ref"]: (f["suggested_outcome"], f["excerpt"]) for f in om.findings(self.conn)}
        self.assertEqual({k: v[0] for k, v in found.items()}, {"gone": "unclear", "odd": "unclear", "r2": "call_back"})
        self.assertEqual(found["gone"][1], om.UNREADABLE)
        self.assertIn("could not read this reply's character set", found["odd"][1])
        self.assertIn("Please call our office.", found["odd"][1])  # shown, but no guess is made from it
        with mock.patch.object(om, "_body_text", side_effect=IndexError):  # the parser itself fails
            r = self.one(inbox=[env("x", "x", "avery@firm.example", "sam@example.net", 1)], raws={"x": odd})
        self.assertEqual(r["replies"], 1)

    def test_turning_mail_off_or_the_daily_limit_stops_a_running_check(self):
        self.turn_on()
        calls = []

        class Stops:
            def search(_, mailbox, query, page=1):
                calls.append(mailbox)
                om.mail_off(self.d, self.conn, issuer="Pat Person")
                return [], True
        with self.assertRaisesRegex(om.MailError, "mail is not on"):
            om.check(self.conn, self.d, by="Pat Person", adapter=Stops())
        self.assertEqual(calls, ["sent"])
        with mock.patch.object(om, "DAILY_BUDGET", 3):
            self.turn_on()  # one call is already recorded today
        self.set_data({"sent": [env("s1", "s1", "sam@example.net", "avery@firm.example", 1)]})
        with self.assertRaisesRegex(om.MailError, "limit"):
            om.check(self.conn, self.d, by="Pat Person")
        self.assertEqual((len(self.calls()), ol.attempts(self.conn)), (2, []))  # nothing recorded part way

    def test_every_page_is_read(self):
        self.called(self.firm)
        many = [env(f"n{i}", f"n{i}", "avery@firm.example", "sam@example.net", 1) for i in range(60)]
        r = self.one(inbox=many, raws={f"n{i}": raw("avery@firm.example", "Hello.") for i in range(60)})
        self.assertEqual((r["replies"], r["incomplete"], r["warnings"]), (60, 0, []))
        with mock.patch.object(om, "MAX_PAGES", 1):
            self.assertIn("more than 50", self.one(inbox=many)["warnings"][0])

    def test_one_email_to_two_offices_counts_for_each(self):
        both = env("s1", "s1", "sam@example.net", "avery@firm.example", 1)
        both["cc"] = [{"email": "blake.example@freemail.example"}]
        self.assertEqual(self.one([both])["sent_logged"], 2)
        self.assertEqual(self.one([both])["sent_logged"], 0)
        self.assertEqual({ol.thread(self.conn, i)["attempt_count"] for i in (self.firm, self.solo)}, {1})

    def test_mail_logged_by_an_earlier_version_is_not_logged_again(self):
        """Its references had no office in them."""
        self.called(self.firm)
        self.called(self.solo)
        old = env("s1", "s1", "sam@example.net", "avery@firm.example", 2)
        ol.log_attempt(self.conn, self.firm, channel="email", outcome="awaiting_reply", source="mail_sent",
                       occurred_on=TODAY - timedelta(days=2), mail_ref=om._legacy_ref(old, "sent"))
        old["cc"] = [{"email": "blake.example@freemail.example"}]
        self.assertEqual(self.one([old])["sent_logged"], 1)  # the office it skipped then
        self.assertEqual([ol.thread(self.conn, i)["attempt_count"] for i in (self.firm, self.solo)], [2, 2])

    def test_a_second_check_never_looks_further_back(self):
        """What the first check found the day before the first contact is not a new first contact."""
        rid = ol.add_contact(self.conn, name="Casey Example", email="casey@other.example")["id"]
        self.called(rid, days=10)
        sent = [env(f"s{n}", f"s{n}", "sam@example.net", "casey@other.example", n) for n in (9, 11, 12, 13)]
        self.assertEqual([self.one(sent)["sent_logged"] for _ in range(3)], [2, 0, 0])

    def test_replies_that_cannot_be_read_stop_the_check_when_none_can(self):
        self.called(self.firm)
        with self.assertRaises(om.MailError):
            self.one(inbox=[env(f"r{n}", f"r{n}", "avery@firm.example", "sam@example.net", 1) for n in range(3)])
        self.assertEqual(om.findings(self.conn), [])

    def test_a_corrected_address_is_looked_for_in_sent_but_never_read_from(self):
        self.called(self.firm)
        ol.update_contact(self.conn, self.firm, email="right@firm.example", by="Pat Person")
        r = self.one([env("s1", "s1", "sam@example.net", "avery@firm.example", 4)],
                     [env("r1", "r1", "avery@firm.example", "sam@example.net", 1)])
        self.assertEqual((r["sent_logged"], r["replies"]), (1, 0))
        asked = [c["argv"][c["argv"].index("--") + 1:][:2] for c in self.calls() if "search" in c["argv"]]
        self.assertIn(["from", "right@firm.example"], asked)
        self.assertNotIn(["from", "avery@firm.example"], asked)

    def test_dates(self):
        for i, (when, want) in enumerate((("Tue, 01 Dec 2026 10:00:00 +0000", date(2026, 12, 1)),
                                          ("2026-12-01T10:00:00Z", date(2026, 12, 1)), (None, None), ("soon", None),
                                          ("2099-01-01T00:00:00Z", None))):
            self.assertEqual(om._message_on({"date": when}, date(2026, 12, 27)), want, when)
        r = self.one([env("s1", "s1", "sam@example.net", "avery@firm.example", 1) | {"date": None}])
        self.assertEqual((r["sent_logged"], ol.thread(self.conn, self.firm)["attempt_count"]), (0, 0))
        self.assertIn("no readable date", r["warnings"][0])

    def test_an_answer_in_another_shape_is_not_no_replies(self):
        for answer in ([{"id": "1"}], {"items": []}, {"envelopes": {"a": 1}}, {"envelopes": ["a"]},
                       {"envelopes": [], "nextPage": None, "total": None, "errors": []}):
            with self.assertRaises(om.MailError, msg=answer):
                self.one(search_answer=answer)

    def test_an_email_or_reply_you_logged_a_day_off_is_linked(self):
        ol.log_attempt(self.conn, self.firm, channel="email", outcome="awaiting_reply", occurred_on=TODAY - timedelta(days=5))
        r = self.one([env("s2", "s2", "sam@example.net", "avery@firm.example", 4),
                      env("s1", "s1", "sam@example.net", "avery@firm.example", 5)])
        self.assertEqual((r["sent_linked"], r["sent_logged"], r["warnings"]), (1, 1, []))  # the exact day wins
        ol.log_attempt(self.conn, self.solo, channel="email", outcome="awaiting_reply", occurred_on=TODAY - timedelta(days=5))
        ol.log_attempt(self.conn, self.solo, channel="email", direction="in", outcome="declined", occurred_on=TODAY)
        r = self.one([env("s3", "s3", "sam@example.net", "blake.example@freemail.example", 4)],
                     [env("r1", "r1", "blake.example@freemail.example", "sam@example.net", 1)],
                     {"r1": raw("blake.example@freemail.example", "We must decline.")})
        self.assertEqual(r["sent_linked"], 1)
        self.assertIn("matched to the one you logged", r["warnings"][0])
        om.review(self.conn, om.findings(self.conn)[0]["id"], "confirm", outcome="declined", by="Pat Person")
        self.assertEqual(ol.thread(self.conn, self.solo)["attempt_count"], 2)

    def test_two_offices_with_one_address(self):
        self.conn.execute("UPDATE outreach_recipients SET email='avery@firm.example' WHERE id=?", (self.solo,))
        self.conn.commit()
        named = env("s1", "s1", "sam@example.net", "avery@firm.example", 2)
        named["to"][0]["name"] = "Blake Example"
        r = self.one([named], [env("r1", "r1", "avery@firm.example", "sam@example.net", 1)],
                     {"r1": raw("avery@firm.example", "Hello.")})
        self.assertEqual((r["sent_logged"], r["replies"]), (1, 1))
        self.assertEqual(ol.thread(self.conn, self.solo)["attempt_count"], 1)
        self.assertEqual(len(r["warnings"]), 1)
        self.assertIn("may belong to Avery Example", r["warnings"][0])
        ol.log_attempt(self.conn, self.firm, channel="phone", outcome="no_answer")
        self.assertEqual(om.check(self.conn, self.d, by="Pat Person")["replies"], 0)  # not counted for the other now

    def test_check_needs_the_switch_and_himalaya(self):
        with self.assertRaises(om.MailError):
            om.check(self.conn, self.d, by="Pat Person")
        ol.set_setting(self.conn, "mail_adapter", "himalaya")
        with self.assertRaises(om.MailError):
            om.check(self.conn, self.d, by="Pat Person")
        self.assertEqual(self.calls(), [])


class MailCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(KIT / "matter.py"), "outreach", *args], cwd="/tmp",
                              capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={**os.environ, "MATTER_AUTHOR": ""}, start_new_session=True)

    def test_mail_on_needs_a_terminal_and_email_saves_an_eml(self):
        case = os.path.join(tempfile.mkdtemp(prefix="mk-omcli-"), "case")
        subprocess.run([sys.executable, str(KIT / "matter.py"), "init", case], capture_output=True, check=True)
        conn = store.connect(case)
        ol.set_setting(conn, "posture", POSTURE)
        rid = ol.add_contact(conn, name="Avery Example", source_url="https://example.org/a",
                             email="avery@firm.example")["id"]
        conn.close()
        r = self.run_cli("mail", case, "on")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("TTY", r.stderr)
        r = self.run_cli("email", case, rid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".eml", r.stdout)
        self.assertIn("send it yourself", r.stdout)
        r = self.run_cli("email", case, rid, "--author", "agent:test")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("No replies waiting", self.run_cli("review", case).stdout)
        self.assertIn("mail on for this case: no", self.run_cli("mail", case, "status").stdout)


if __name__ == "__main__":
    unittest.main()
