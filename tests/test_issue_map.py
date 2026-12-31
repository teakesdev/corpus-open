"""Issue coverage is a record of links, never a conclusion about a claim."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from matterkit import facts, issues, store
from webui_helpers import ServerCase


class IssueMap(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.md = temp.name
        self.db = store.connect(self.md)
        self.addCleanup(self.db.close)
        self.id = issues.add(self.db, "Delivery", ["Sent", "Received"], "human:Pat")
        self.db.execute("INSERT INTO documents (id,sha256,rel_path) VALUES ('d_1','hash','letter.txt')")
        self.fact = facts.add(self.db, self.md, "A letter was sent", "documented-fact", ["letter.txt@L1"])["id"]

    def test_links_can_cover_more_than_one_element_and_unlink(self):
        for n in [1, 2]:
            issues.link(self.db, self.id, n, self.fact, "human:Pat")
        data = issues.map_(self.db)[0]
        self.assertEqual(data["gaps"], 0)
        self.assertIn("letter.txt@L1", issues.render([data]))
        issues.link(self.db, self.id, 2, self.fact, "human:Pat", remove=True)
        self.assertEqual(issues.map_(self.db)[0]["gaps"], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM assertions").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE actors='human:Pat'").fetchone()[0], 4)

    def test_unsupported_and_unconfirmed_are_gaps(self):
        for label in ["HYPOTHESIS", "ALLEGATION", "UNKNOWN", "INFERENCE", "DOCUMENTED FACT"]:
            aid = facts.add(self.db, self.md, label, label, [] if label == "DOCUMENTED FACT" else ["letter.txt"])["id"]
            issues.link(self.db, self.id, 1, aid, "agent:demo")
        self.assertEqual(issues.map_(self.db)[0]["gaps"], 2)
        self.assertIn("ALLEGATION", issues.render(issues.map_(self.db)))

    def test_failures_do_not_change_the_map_or_history(self):
        for elements in ([], "", [" "], ["Sent", "sent"], [12]):
            with self.assertRaises(ValueError):
                issues.add(self.db, "Test", elements, "human:Pat")
        for key, n, fact in [(self.id, i, self.fact) for i in (0, -1, 3, True, "1")] + [
                ("no_issue", 1, self.fact), (self.id, 1, "absent")]:
            with self.assertRaises(ValueError):
                issues.link(self.db, key, n, fact, "human:Pat")
        issues.link(self.db, self.id, 1, self.fact, "human:Pat")
        with self.assertRaises(ValueError):
            issues.link(self.db, self.id, 1, self.fact, "human:Pat")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)

    def test_cli_and_mcp_share_facts_and_gap_numbers(self):
        root = Path(__file__).resolve().parents[1]

        def cli(action, *args):
            return subprocess.check_output([sys.executable, str(root / "matter.py"), "issue", action, self.md,
                                            *args], text=True)

        cli("add", "--label", "Notice", "--element", "Served", "--author", "human:Alex")
        calls = [("issue_link", dict(issue_id=self.id, element=1, fact_id=self.fact)),
                 ("issue_add", dict(label="Timing", elements=["Before arrival"])), ("issue_map", {})]
        stream = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                     "params": {"name": "matter." + name, "arguments": args}}) + "\n"
                         for i, (name, args) in enumerate(calls))
        raw = subprocess.check_output([sys.executable, str(root / "matter-mcp.py")], text=True, input=stream,
                                      env=dict(os.environ, MATTER_DIR=self.md))
        replies = [json.loads(line)["result"] for line in raw.splitlines()]
        for reply in replies:
            self.assertFalse(reply.get("isError"), reply)
        delivery, notice, timing = json.loads(replies[-1]["content"][0]["text"])
        self.assertEqual(notice["label"], "Notice")
        self.assertEqual(timing["gaps"], 1)
        self.assertEqual(delivery["elements"][0]["links"][0]["linked_by"], "agent:mcp")
        gaps = cli("map", self.id, "--gaps")
        self.assertIn("2. Received", gaps)
        self.assertNotIn("1. Sent", gaps)
        self.assertIn("1. Sent  [GAP]", cli("unlink", self.id, "1", self.fact))
        self.assertIn("letter.txt@L1", cli("link", self.id, "1", self.fact))

    def test_old_readonly_case_and_issue_without_elements(self):
        self.db.execute("DROP TABLE issue_element_links")
        self.db.commit()
        old = store.connect_readonly(self.md)
        self.addCleanup(old.close)
        self.assertEqual(issues.map_(old)[0]["gaps"], 2)
        self.db.execute("INSERT INTO issues (id,label) VALUES ('legacy', 'Empty')")
        self.assertIn("No elements defined", issues.render(issues.map_(self.db)))

    def test_one_unreadable_issue_does_not_hide_the_rest(self):
        issues.link(self.db, self.id, 1, self.fact, "human:Pat")
        for n, (label, stored) in enumerate([("Odd", "bad json"), ("Odd", '["Sent", 5]'), (b"\xff", '["Sent"]')]):
            self.db.execute("INSERT INTO issues (id,label,elements_json) VALUES (?,?,?)", (f"odd_{n}", label, stored))
        self.db.execute("INSERT INTO issue_element_links (issue_id,element_index,assertion_id,created_by,created_at)"
                        " VALUES ('odd_0',0,?,'human:Pat','2026-01-01')", (self.fact,))
        self.db.commit()
        good, *odd = json.loads(json.dumps(issues.map_(self.db)))
        self.assertEqual((good["gaps"], len(good["elements"][0]["links"])), (1, 1))
        for row in odd:
            self.assertEqual((row["elements"], row["gaps"]), ([], None))
            self.assertIn(row["id"], row["unreadable"])
        text = issues.render([good, *odd])
        self.assertIn("SOURCE LINKED", text)
        self.assertEqual(text.count("(Unreadable)"), 3)
        self.assertNotIn("No elements defined", text)
        with self.assertRaises(ValueError):
            issues.link(self.db, "odd_0", 1, self.fact, "human:Pat")

    def test_pasted_spacing_is_accepted_and_control_characters_are_not(self):
        key = issues.add(self.db, "42 U.S.C. \u00a7\u00a01983", ["Under\tcolor", "de\u00adprived", "\u0645\u06cc\u200c\u0634"],
                         "human:Pat")
        saved, = issues.map_(self.db, key)
        self.assertEqual(saved["label"], "42 U.S.C. \u00a7 1983")
        self.assertEqual([e["label"] for e in saved["elements"]],
                         ["Under color", "de\u00adprived", "\u0645\u06cc\u200c\u0634"])
        for bad in ("a\nb", "a\rb", "a\u2028b", "a\x00b", "a\x1bb", "a\x7fb", "a\ud800b", "\u200b", "\u00a0"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                issues.add(self.db, bad, ["Sent"], "human:Pat")
        with self.assertRaises(ValueError):
            issues.add(self.db, "Notice", ["Was sent", "Was\u00a0sent"], "human:Pat")


class BrowserMap(ServerCase):
    def test_visible_only_in_this_matter(self):
        route = self.case_path("Alpha v. City", "/issues")
        status, _, result = self.api("POST", route, {"action": "add", "label": "Notice", "elements": ["Delivery"]})
        self.assertEqual(status, 200, result)
        key = result["id"]
        _, _, row = self.api("POST", self.case_path("Alpha v. City", "/facts"), {"text": "Notice", "status": "UNKNOWN"})
        link = {"action": "link", "issue_id": key, "element": 1, "fact_id": row["fact"]["id"]}
        self.assertEqual(self.api("POST", route, link)[0], 200)
        self.assertEqual(self.api("POST", self.case_path("Beta Matter", "/issues"), link)[0], 400)
        self.assertEqual(self.api("GET", self.case_path("Beta Matter", "/issues"))[2]["issues"], [])
        self.assertEqual(self.api("GET", route)[2]["issues"][0]["gaps"], 1)
        self.assertEqual(self.api("POST", route, dict(link, action="unlink"))[0], 200)
        self.assertEqual(self.api("POST", route, dict(link, action="delete"))[0], 400)


if __name__ == "__main__":
    unittest.main()
