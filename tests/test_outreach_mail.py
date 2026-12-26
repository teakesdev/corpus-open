"""Outreach mail: drafts (eml / himalaya), the send guard, the mail check, reviewing replies.

A fake `himalaya` on PATH records every command line and answers like the real one (`--json`
shapes from `himalaya json-schema`). It ignores search filters and returns everything in a mailbox,
like the least helpful server, so the kit's own checks are what keep other mail out.

How it could fail, and the test that catches it:
- matter-kit sends mail -> the guard refuses send/--send and any unlisted command; himalaya saying
  "sent": true is refused; the only commands run are message add / envelope search / message read
- mail is read or drafts saved without the person's switch -> no grant, no call (fake log empty)
- case text goes out without a record, or the record holds the text -> one hash-only egress line
- unrelated mail is read or logged -> narrow queries; strangers and other free-mail senders skipped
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
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from matterkit import outreach_log as ol, outreach_mail as om, store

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
    print(json.dumps({{"id": "77", "sent": data.get("report_sent", False)}}))
elif "search" in argv:
    box = argv[argv.index("--mailbox") + 1]
    page, size = (int(argv[argv.index(o) + 1]) if o in argv else d for o, d in (("--page", 1), ("--page-size", 25)))
    rows = data.get(box, [])
    if data.get("strict_pages") and page > 1 and (page - 1) * size >= len(rows):
        sys.stderr.write("page 2 out of bounds\n")
        sys.exit(1)
    print(json.dumps({{"envelopes": rows[(page - 1) * size:page * size]}}))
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
        # A reserved stand-in for a free-mail provider (gmail and the like), whose senders are matched
        # by exact address, never by domain.
        patch = mock.patch.object(om, "FREE_MAIL", om.FREE_MAIL | {"freemail.example"})
        patch.start()
        self.addCleanup(patch.stop)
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
        ok = h._argv(("envelope", "search"), ["--mailbox", "sent", "--page-size", "50", "--", "to", "sender@example.org"])
        self.assertEqual(ok[1:4], ["--json", "envelope", "search"])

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
            "inbox": [env("r1", "r1", "paralegal@firm.example", "sam@example.net", 2),
                      env("r2", "r2", "blake.example@freemail.example", "sam@example.net", 1),
                      env("r3", "r3", "stranger@unrelated.example", "sam@example.net", 1),
                      env("r4", "r4", "someone.else@freemail.example", "sam@example.net", 1)],
            "raw": {"r1": raw("paralegal@firm.example", "Thank you. We are unable to take your matter."),
                    "r2": raw("blake.example@freemail.example", "Please call our office to set this up."),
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
            ["from", "@firm.example", "and", "after", firm],
            ["to", "blake.example@freemail.example", "and", "after", drafted],
            ["from", "blake.example@freemail.example", "and", "after", solo],  # free mail: exact address only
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
        done = om.review(self.conn, items[self.firm], "confirm", by="Pat Person")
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
        box["raw"]["r1"] = raw("paralegal@firm.example", "Thanks for writing.")
        self.set_data(box)
        om.check(self.conn, self.d, by="Pat Person")
        item = next(f for f in om.findings(self.conn) if f["recipient_id"] == self.firm)
        with self.assertRaises(ol.OutreachLogError):
            om.review(self.conn, item["id"], "confirm", by="Pat Person")
        om.review(self.conn, item["id"], "confirm", outcome="consult_offered", by="Pat Person")
        self.assertEqual(ol.thread(self.conn, self.firm)["state"], "your_move")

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
