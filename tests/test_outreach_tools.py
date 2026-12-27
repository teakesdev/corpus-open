"""Lawyer outreach for agents: MCP matter.outreach_* and Hermes matter_outreach_*.

How it could fail:
- an agent's entry is stored as the person's, so the court list says "logged by you" -> every
  entry made through a tool is agent:<...>; a person's name as created_by is refused
- an agent enters a guessed email address or phone number -> refused, nothing written
- a read tool creates or migrates a store -> it opens read-only and errors on a missing store
- the two surfaces drift apart -> both are built from matterkit.outreach_tools and tested here
- a tool reaches the network -> the MCP server runs with sockets blocked
Synthetic offices only.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta

from test_hermes_plugin import PluginCase  # loads the plugin as a package, as Hermes does

from matterkit import outreach_log as ol, store

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NETBLOCK = os.path.join(KIT, "tests", "netblock_sitecustomize")
NAMES = ("due", "list", "add", "log", "efforts")
EIGHT_DAYS_AGO = (date.today() - timedelta(days=8)).isoformat()


def mcp(matter_dir, *calls):
    msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}]
    for i, (name, args) in enumerate(calls, 1):
        msgs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
    msgs.append({"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
    env = dict(os.environ, MATTER_DIR=matter_dir, PYTHONPATH=NETBLOCK)
    r = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input="\n".join(map(json.dumps, msgs)) + "\n",
                       capture_output=True, text=True, env=env, cwd=tempfile.gettempdir(), timeout=60)
    assert r.returncode == 0, r.stderr
    out = {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}
    return out


def text(out, i):
    return out[i]["result"]["content"][0]["text"]


def failed(out, i):
    return out[i]["result"].get("isError", False)


class McpTests(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(prefix="mk-otools-"), "case")
        subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), "init", self.dir], capture_output=True, check=True)

    def test_listed_with_schemas(self):
        tools = {t["name"]: t for t in mcp(self.dir)[99]["result"]["tools"]}
        for n in NAMES:
            self.assertIn(f"matter.outreach_{n}", tools)
        log = tools["matter.outreach_log"]["inputSchema"]
        self.assertEqual(log["required"], ["recipient_id", "channel", "outcome"])
        self.assertIn("voicemail", log["properties"]["channel"]["enum"])
        self.assertNotIn("email", tools["matter.outreach_add"]["inputSchema"]["properties"])

    def test_reads_on_a_case_without_outreach(self):
        out = mcp(self.dir, ("matter.outreach_due", {}), ("matter.outreach_list", {}), ("matter.outreach_efforts", {}))
        self.assertEqual((json.loads(text(out, 1)), json.loads(text(out, 2))), ([], []))
        self.assertIn("No contact attempts are logged", text(out, 3))
        missing = os.path.join(tempfile.mkdtemp(prefix="mk-otools-none-"), "nothing")
        out = mcp(missing, ("matter.outreach_due", {}))
        self.assertTrue(failed(out, 1))
        self.assertFalse(os.path.exists(os.path.join(missing, ".matter")))  # a read never creates a store

    def test_add_log_due_efforts_as_the_agent(self):
        out = mcp(self.dir, ("matter.outreach_add", {"name": "Avery Example", "source_url": "https://example.org/a",
                                                    "directed_by": "Pat Person"}))
        rid = json.loads(text(out, 1))["id"]
        out = mcp(self.dir,
                  ("matter.outreach_log", {"recipient_id": rid, "channel": "phone", "outcome": "left_message",
                                           "occurred_on": EIGHT_DAYS_AGO, "created_by": "agent:test-model"}),
                  ("matter.outreach_due", {}),
                  ("matter.outreach_list", {"state": "due"}),
                  ("matter.outreach_list", {"recipient_id": rid}),
                  ("matter.outreach_efforts", {"format": "csv"}))
        self.assertFalse(failed(out, 1), text(out, 1))
        self.assertEqual(json.loads(text(out, 1))["source"], "agent")
        (item,) = json.loads(text(out, 2))
        self.assertEqual((item["recipient_id"], item["action"]), (rid, "send a follow-up (1 of 1)"))
        self.assertEqual([t["id"] for t in json.loads(text(out, 3))], [rid])
        self.assertNotIn("attempts", json.loads(text(out, 3))[0])
        self.assertEqual(len(json.loads(text(out, 4))["attempts"]), 1)
        self.assertIn("logged by an assistant at your direction", text(out, 5))
        conn = store.connect_readonly(self.dir)
        self.addCleanup(conn.close)
        rows = conn.execute("SELECT created_by FROM outreach_attempts").fetchall()
        self.assertEqual([r[0] for r in rows], ["agent:test-model"])
        office = conn.execute("SELECT created_by FROM outreach_recipients WHERE id=?", (rid,)).fetchone()[0]
        self.assertEqual(office, "agent:mcp; directed-by:Pat Person")

    def test_board_leaves_out_contact_details_and_notes(self):
        conn = store.connect(self.dir)
        rid = ol.add_contact(conn, name="Avery Example", found_via="a friend", email="avery@example.org",
                             phone="555 010 0100")["id"]
        ol.log_attempt(conn, rid, channel="phone", outcome="left_message", note="lilac-sentinel")
        conn.close()
        out = mcp(self.dir, ("matter.outreach_list", {}), ("matter.outreach_list", {"recipient_id": rid}))
        for secret in ("avery@example.org", "555 010 0100", "lilac-sentinel"):
            self.assertNotIn(secret, text(out, 1))
            self.assertIn(secret, text(out, 2))
        self.assertEqual(json.loads(text(out, 1))[0]["last"]["outcome"], "left_message")
        listed = {t["name"]: t["description"] for t in out[99]["result"]["tools"]}["matter.outreach_list"]
        self.assertIn("email address, phone number", listed)

    def test_no_contact_details_smuggled_in_other_fields(self):
        base = {"name": "Avery Example", "found_via": "the bar referral line"}
        bad = [{"name": "Avery <guess@example.org>"}, {"org": "Law, 555-010-0199"}, {"found_via": "call (555) 010 0199"},
               {"found_via": "+44 20 7946 0958"}, {"org": "5550100199"}, {"found_via": "ask at 010-0199"}]
        fine = [{"name": "Law Office 1201", "found_via": "bar list of 2026-12-01, 39201-1234"},
                {"name": "Class of 2019-2023 Clinic", "org": "Suite 200, 1200 Example St"}]
        out = mcp(self.dir, *[("matter.outreach_add", base | b) for b in bad + fine])
        for i, b in enumerate(bad, 1):
            self.assertTrue(failed(out, i), b)
            self.assertIn("a person", text(out, i))
        for i, b in enumerate(fine, len(bad) + 1):
            self.assertFalse(failed(out, i), (b, text(out, i)))

    def test_created_by_names_a_model_and_declaration_is_a_boolean(self):
        add = {"name": "Avery Example", "found_via": "a friend"}
        out = mcp(self.dir, ("matter.outreach_add", add | {"created_by": "agent"}),
                  ("matter.outreach_add", add | {"created_by": "agent:"}),
                  ("matter.outreach_add", add | {"created_by": "agent: "}),
                  ("matter.outreach_efforts", {"declaration": "false"}),
                  ("matter.outreach_efforts", {"declaration": False}))
        for i in (1, 2, 3):
            self.assertTrue(failed(out, i), text(out, i))
            self.assertIn("agent:<model>", text(out, i))
        self.assertTrue(failed(out, 4))
        self.assertIn("true or false", text(out, 4))
        self.assertFalse(failed(out, 5))

    def test_no_tool_changes_contact_details(self):
        names = [t["name"] for t in mcp(self.dir)[99]["result"]["tools"] if "outreach" in t["name"]]
        self.assertEqual(sorted(names), sorted(f"matter.outreach_{n}" for n in NAMES))
        out = mcp(self.dir, ("matter.outreach_contact", {"recipient_id": "or_x", "email": "guess@example.org"}))
        self.assertIn("unknown tool", json.dumps(out[1]))

    def test_refusals_write_nothing(self):
        out = mcp(self.dir,
                  ("matter.outreach_add", {"name": "Avery Example", "source_url": "https://example.org/a",
                                           "email": "guess@example.org"}),
                  ("matter.outreach_add", {"name": "Blake Example", "found_via": "a friend", "created_by": "Pat Person"}),
                  ("matter.outreach_log", {"recipient_id": "o_missing", "channel": "phone", "outcome": "no_answer"}),
                  ("matter.outreach_list", {"state": "someday"}),
                  ("matter.outreach_due", {"as_of": "next week"}))
        for i in range(1, 6):
            self.assertTrue(failed(out, i), (i, text(out, i)))
        self.assertIn("cannot enter an email address", text(out, 1))
        self.assertIn("agent:<model>", text(out, 2))
        conn = store.connect_readonly(self.dir)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM outreach_recipients").fetchone()[0], 0)


class HermesTests(PluginCase):
    def test_registered_and_labelled_as_hermes(self):
        self.plugin()
        for n in NAMES:
            self.assertIn(f"matter_outreach_{n}", self.ctx.tools)
            self.assertEqual(self.ctx.tools[f"matter_outreach_{n}"][0], "corpus_open")
        r = self.call("matter_outreach_add", {"name": "Avery Example", "found_via": "the bar referral line",
                                              "directed_by": "Tau"})
        self.assertTrue(r["ok"], r)
        rid = r["result"]["id"]
        r = self.call("matter_outreach_log", {"recipient_id": rid, "channel": "email", "outcome": "awaiting_reply",
                                              "occurred_on": EIGHT_DAYS_AGO, "directed_by": "Tau"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["created_by"], "agent:hermes; directed-by:Tau")
        self.assertEqual(len(self.call("matter_outreach_due")["result"]), 1)
        self.assertIn("logged by an assistant", self.call("matter_outreach_efforts")["result"])
        r = self.call("matter_outreach_add", {"name": "Blake Example", "found_via": "a friend", "phone": "555 010 0100"})
        self.assertFalse(r["ok"])
        self.assertIn("phone number", r["error"])
        conn = store.connect_readonly(self.dir)
        self.addCleanup(conn.close)
        self.assertEqual([a["source"] for a in ol.attempts(conn)], ["agent"])


if __name__ == "__main__":
    unittest.main()
