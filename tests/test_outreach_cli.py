"""`matter.py outreach` attempt-log subcommands, and the text they compose.

How it could fail:
- the RFC 0002 batch flow stops parsing its old flags after the parser change -> legacy end-to-end run
- a typo'd case folder silently becomes a new case -> write commands refuse a missing store
- read commands write, or crash on a case that never used outreach -> board/due on a fresh case
- a message goes out with the synthetic placeholder court, or before the posture is set -> refused
- a message carries evidence language or Corpus marketing -> refuse_if_unsafe runs on every text
- a follow-up is written to an office that declined, or past the cadence -> refused
- a wrong address can only be fixed by adding a second office -> `contact` changes the same office
- the efforts list replaces an edited file, or tracebacks on a bad path -> refused
- a voicemail leaves no call-back number -> refused
Synthetic offices on example.org only.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from matterkit import outreach, outreach_compose as oc, outreach_log as ol, outreach_mail as om, store

KIT = Path(__file__).resolve().parent.parent
D0 = date(2026, 3, 2)
POSTURE = {"court": "U.S. District Court for the District of Example", "role": "a self-represented plaintiff",
           "issue_general": "a home-repair contract dispute", "sender_name": "Sam Example",
           "deadline": "2026-04-01", "deadline_label": "response to a motion"}


def run(*args, env=None):
    return subprocess.run([sys.executable, str(KIT / "matter.py"), *args], cwd="/tmp", capture_output=True,
                          text=True, env={**os.environ, "MATTER_AUTHOR": "", **(env or {})})


class CliTests(unittest.TestCase):
    def setUp(self):
        self.case = os.path.join(tempfile.mkdtemp(prefix="mk-ocli-"), "case")
        r = run("init", self.case)
        self.assertEqual(r.returncode, 0, r.stderr)

    def ok(self, *args, **kw):
        r = run("outreach", *args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r.stdout

    def refused(self, *args, **kw):
        r = run("outreach", *args, **kw)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        return r.stderr

    def test_add_log_due_thread_withdraw(self):
        out = self.ok("add", self.case, "--name", "Avery Example, Esq.", "--source-url",
                      "https://example.org/avery", "--email", "intake@example.org")
        rid = out.split()[0]
        self.assertTrue(rid.startswith("or_"))
        out = self.ok("log", self.case, rid, "--channel", "email", "--outcome", "awaiting_reply",
                      "--on", D0.isoformat())
        aid = out.split()[0]
        self.assertIn("Waiting for a reply", out)
        self.assertIn("Nothing due", self.ok("due", self.case, "--as-of", "2026-03-05"))
        self.assertIn("send a follow-up", self.ok("due", self.case, "--as-of", "2026-03-09"))
        self.assertIn("DUE", self.ok("board", self.case, "--as-of", "2026-03-09"))
        self.assertIn(aid, self.ok("thread", self.case, rid))
        self.assertIn("person's decision", self.refused("withdraw", self.case, aid, "--reason", "x",
                                                         "--author", "agent:test"))
        self.ok("withdraw", self.case, aid, "--reason", "wrong office")
        self.assertIn("Not contacted yet", self.ok("thread", self.case, rid))
        self.assertIn("withdrawn: wrong office", self.ok("thread", self.case, rid, "--withdrawn"))

    def test_a_waiting_reply_shows_everywhere_instead_of_the_follow_up(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--found-via", "a friend").split()[0]
        conn = store.connect(self.case)
        om._ensure(conn)
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,message_ref,message_on,review,"
                     "created_by,created_at) VALUES ('om_x',?,'reply','himalaya','r','2026-03-04','pending','t','t')", (rid,))
        conn.commit()
        conn.close()
        out = self.ok("board", self.case)
        self.assertIn("review the reply they sent", out)
        self.assertEqual(out.count(rid), 1)  # in one group only
        self.assertIn("review the reply they sent", self.ok("log", self.case, rid, "--channel", "email", "--outcome",
                                                              "awaiting_reply", "--on", D0.isoformat()))
        self.assertIn("review the reply they sent", self.ok("thread", self.case, rid))
        self.assertIn("review the reply they sent", self.ok("due", self.case))
        self.assertIn("send a follow-up", self.ok("board", self.case, "--as-of", "2026-03-03"))  # before it came

    def test_agent_log_is_labelled(self):
        rid = self.ok("add", self.case, "--name", "Blake Example", "--found-via", "a friend's referral").split()[0]
        self.ok("log", self.case, rid, "--channel", "phone", "--outcome", "no_answer",
                "--author", "agent:claude-test", "--directed-by", "Sam Example")
        self.assertIn("(agent, agent:claude-test; directed-by:Sam Example)", self.ok("thread", self.case, rid))

    def test_refusals(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--source-url", "https://example.org/a").split()[0]
        self.refused("log", self.case, rid, "--channel", "email", "--outcome", "awaiting_reply", "--on", "2999-01-01")
        self.refused("log", self.case, "or_nope", "--channel", "email", "--outcome", "awaiting_reply")
        self.assertIn("no-source", self.ok("add", self.case, "--name", "No Source"))
        self.refused("add", self.case, "--name", "X", "--found-via", "y", "--email", "a@example.org",
                     "--author", "agent:test")
        self.assertIn("no matter store", self.refused("add", self.case + "-typo", "--name", "X", "--found-via", "y"))
        self.assertFalse(os.path.exists(self.case + "-typo"))

    def test_edit_adds_an_address_to_an_office(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--author", "agent:test").split()[0]
        page = ("--source-url", "https://example.org/avery")
        self.assertIn("person's decision", self.refused("edit", self.case, rid, "--email", "avery@example.org",
                                                        "--author", "agent:test"))
        self.assertIn("can't be drafted", self.ok("edit", self.case, rid, "--email", "avery@example.org"))
        self.assertNotIn("can't be drafted", self.ok("edit", self.case, rid, *page))
        self.assertIn("email: avery@example.org", self.ok("thread", self.case, rid))
        self.assertIn("nothing to change", self.refused("edit", self.case, rid, *page))
        self.assertNotIn("email:", self.ok("edit", self.case, rid, "--clear", "email"))

    def test_an_older_batch_reply_shows_its_next_step(self):
        self.ok("seed-demo", self.case)
        rid = next(w for w in self.ok("candidates", self.case).split() if w.startswith("or_"))
        self.ok("respond", self.case, "--recipient", rid, "--state", "consultation")
        self.assertIn("schedule the consultation", self.ok("board", self.case))

    def test_a_safety_refusal_is_not_a_traceback(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--source-url", "https://example.org/a",
                      "--email", "intake@example.org").split()[0]
        conn = store.connect(self.case)  # saved by an older version: `posture` refuses this text now
        ol.set_setting(conn, "posture", POSTURE | {"issue_general": "see attached exhibit 4"})
        conn.close()
        for args in (("script", self.case, rid), ("script", self.case, rid, "--kind", "call"), ("email", self.case, rid)):
            err = self.refused(*args)
            self.assertIn("refused: draft refused", err)
            self.assertNotIn("Traceback", err)

    def test_edit_corrects_the_same_office(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--source-url", "https://example.org/a").split()[0]
        self.ok("posture", self.case, "--court", POSTURE["court"], "--role", POSTURE["role"],
                "--issue", POSTURE["issue_general"], "--sender-name", POSTURE["sender_name"])
        err = self.refused("script", self.case, rid)
        self.assertIn("matter.py outreach edit", err)
        self.assertNotIn("outreach add", err)
        self.assertIn("avery@example.org", self.ok("edit", self.case, rid, "--email", "avery@example.org",
                                                    "--phone", "555 010 0100", "--org", "Example Law",
                                                 "--source-url", "https://example.org/a"))
        self.assertIn("<avery@example.org>", self.ok("script", self.case, rid))
        self.assertEqual(self.ok("board", self.case).count("or_"), 1)
        self.assertIn("person's decision", self.refused("edit", self.case, rid, "--email", "guess@example.org",
                                                        "--author", "agent:test"))
        self.assertIn("nothing to change", self.refused("edit", self.case, rid))
        self.ok("edit", self.case, rid, "--clear", "phone")
        self.assertNotIn("phone:", self.ok("thread", self.case, rid))

    def test_unsafe_posture_text_is_refused_when_it_is_saved(self):
        err = self.refused("posture", self.case, "--issue", "see Exhibit 4", "--court", POSTURE["court"])
        self.assertIn("issue_general", err)
        self.assertNotIn("Traceback", err)
        self.assertIn("No posture set", self.ok("posture", self.case))

    def test_efforts_out_never_replaces_a_file_or_tracebacks(self):
        out = os.path.join(os.path.dirname(self.case), "efforts.md")
        self.ok("efforts", self.case, "--out", out)
        with open(out, "w", encoding="utf-8") as f:
            f.write("my edited list")
        self.assertIn("--force", self.refused("efforts", self.case, "--out", out))
        self.assertEqual(Path(out).read_text(encoding="utf-8"), "my edited list")
        self.ok("efforts", self.case, "--out", out, "--force")
        self.assertIn("Efforts to obtain counsel", Path(out).read_text(encoding="utf-8"))
        for bad in (os.path.join(self.case, "no-such-folder", "x.md"), self.case):
            err = self.refused("efforts", self.case, "--out", bad, "--force")
            self.assertIn("refused: can't write", err)
            self.assertNotIn("Traceback", err)

    def test_read_commands_on_a_case_that_never_used_outreach(self):
        self.assertIn("No offices tracked yet", self.ok("board", self.case))
        self.assertIn("Nothing due", self.ok("due", self.case))
        self.assertIn("No posture set", self.ok("posture", self.case))

    def test_posture_settings_and_script(self):
        rid = self.ok("add", self.case, "--name", "Avery Example", "--source-url", "https://example.org/a",
                      "--email", "intake@example.org").split()[0]
        self.assertIn("set the case posture first", self.refused("script", self.case, rid))
        self.ok("posture", self.case, "--court", POSTURE["court"], "--role", POSTURE["role"],
                "--issue", POSTURE["issue_general"], "--sender-name", POSTURE["sender_name"])
        out = self.ok("script", self.case, rid)
        self.assertIn("To: Avery Example <intake@example.org>", out)
        self.assertIn("nothing was sent", out)
        self.assertIn("Calling Avery Example", self.ok("script", self.case, rid, "--kind", "call"))
        self.assertIn("call-back number", self.refused("script", self.case, rid, "--kind", "voicemail"))
        self.ok("set", self.case, "follow_up_days", "3")
        self.assertIn("follow_up_days: 3", self.ok("set", self.case))
        self.refused("set", self.case, "max_follow_ups", "9")
        self.refused("set", self.case, "follow_up_days", "5", "--author", "agent:test")
        self.assertIn("role:", self.ok("posture", self.case, "--clear", "deadline"))

    def test_legacy_batch_flow_still_parses(self):
        self.ok("seed-demo", self.case)
        out =self.ok("draft", self.case, "--court", "Example District Court", "--issue", "a civil dispute")
        self.assertIn("drafted", out)
        out = self.ok("manifest", self.case)
        sha = [ln.split()[1] for ln in out.splitlines() if ln.startswith("sha256:")][0]
        self.assertIn("transport=nosend", self.ok("send", self.case, "--sha", sha))
        self.assertIn("Counsel-outreach ledger", self.ok("ledger", self.case))
        self.assertIn("Outreach candidates", self.ok("candidates", self.case))


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mk-ocomp-")
        self.conn = store.connect(self.d)
        self.addCleanup(self.conn.close)
        ol.set_setting(self.conn, "posture", POSTURE)
        self.rid = ol.add_contact(self.conn, name="Avery Example, Esq.", source_url="https://example.org/a",
                                  email="intake@example.org")["id"]

    def at(self, n):
        return D0 + timedelta(days=n)

    def test_first_email_is_posture_only(self):
        m = oc.next_email(self.conn, self.rid, today=D0)
        self.assertEqual(m["kind"], "first")
        self.assertEqual(m["to"], "intake@example.org")
        self.assertIn("before the U.S. District Court for the District of Example", m["body"])
        self.assertIn("The next deadline in the case is 2026-04-01 (response to a motion).", m["body"])
        self.assertIn("not a law-firm advertisement", m["body"])
        self.assertNotIn("Example District Court", m["body"])
        self.assertNotIn("attached", m["body"].lower())

    def test_follow_up_names_the_first_contact_and_respects_the_cadence(self):
        ol.log_attempt(self.conn, self.rid, channel="phone", outcome="left_message", occurred_on=D0, today=D0)
        m = oc.next_email(self.conn, self.rid, today=self.at(7))
        self.assertEqual(m["kind"], "follow_up")
        self.assertIn(f"my call of {D0.isoformat()}", m["body"])
        ol.log_attempt(self.conn, self.rid, channel="email", outcome="awaiting_reply", occurred_on=self.at(7),
                       today=self.at(7))
        with self.assertRaises(ol.OutreachLogError):
            oc.next_email(self.conn, self.rid, today=self.at(10))  # the one follow-up is used

    def test_nothing_is_written_to_a_declined_office(self):
        ol.log_attempt(self.conn, self.rid, channel="email", outcome="declined", direction="in", today=D0)
        for fn in (oc.next_email, oc.call_script):
            with self.assertRaises(ol.OutreachLogError):
                fn(self.conn, self.rid, today=D0)

    def test_no_address_no_email(self):
        rid = ol.add_contact(self.conn, name="Phone Only", found_via="bar referral line", phone="555 010 0199")["id"]
        with self.assertRaises(ol.OutreachLogError):
            oc.next_email(self.conn, rid, today=D0)
        self.assertIn("555 010 0199", oc.call_script(self.conn, rid, today=D0)["text"])

    def test_unsafe_posture_text_is_refused(self):
        ol.set_setting(self.conn, "posture", POSTURE | {"issue_general": "see attached exhibit 4"})
        with self.assertRaises(ValueError):
            oc.first_email(self.conn, self.rid, today=D0)
        ol.set_setting(self.conn, "posture", POSTURE | {"issue_general": "something Corpus Open found"})
        with self.assertRaises(ValueError):
            oc.call_script(self.conn, self.rid, today=D0)

    def test_a_refusal_names_the_field_to_change(self):
        ol.set_setting(self.conn, "posture", POSTURE | {"fee": "see attached"})
        for fn in (oc.first_email, oc.call_script):
            try:
                fn(self.conn, self.rid, today=D0)
            except ol.OutreachLogError as e:
                self.assertIn("--fee", str(e))
            else:
                self.assertIs(fn, oc.call_script)  # a call script does not mention the fee
        ol.set_setting(self.conn, "posture", POSTURE | {"issue_general": "a museum exhibit agreement"})
        oc.first_email(self.conn, self.rid, today=D0)

    def test_a_follow_up_claims_only_a_contact_that_reached_them(self):
        ol.log_attempt(self.conn, self.rid, channel="phone", outcome="no_answer", occurred_on=D0, today=D0)
        body = oc.next_email(self.conn, self.rid, today=D0)["body"]
        self.assertIn(f"I tried to reach your office by phone on {D0.isoformat()} without an answer", body)
        self.assertNotIn("following up on my", body)

    def test_voicemail_leaves_the_number_twice(self):
        ol.set_setting(self.conn, "posture", POSTURE | {"callback_phone": "555 010 0100"})
        self.assertEqual(oc.voicemail_script(self.conn, self.rid, today=D0)["text"].count("555 010 0100"), 2)

    def test_legacy_seeded_rows_are_untouched_by_compose(self):
        ids = outreach.seed_synthetic(self.conn)
        with self.assertRaises(ol.OutreachLogError):  # no email on synthetic rows
            oc.next_email(self.conn, ids[0], today=D0)


if __name__ == "__main__":
    unittest.main()
