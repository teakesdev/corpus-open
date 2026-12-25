"""Local UI: the witness list ("Witnesses" tab). List, add, update, contact and disclosure routes.

The server sets the author; a body naming one is refused (see test_webui_security). Contact details
come back only from the contact route, never from the list or the disclosure export. A write to one
case never touches another. Synthetic data only. Run: python3 -m unittest tests.test_webui_witness -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webui_helpers import OPERATOR, ServerCase, facts_add_direct, shipped_text, store, tree_snapshot  # noqa: E402

CONTACT = "12 Example Lane, Sampletown; 555-0100"


class WitnessRoutes(ServerCase):
    def setUp(self):
        super().setUp()
        self.A = "Alpha v. City"
        self.url = self.case_path(self.A, "/witnesses")
        conn = store.connect_readonly(self.alpha)
        self.did = conn.execute("SELECT id FROM documents WHERE rel_path='Evidence/memo.md'").fetchone()["id"]
        conn.close()
        self.fid = facts_add_direct(self.alpha, "The officer arrived at 9:14 PM", "DOCUMENTED FACT",
                                    ["Evidence/memo.md@para 1"])["id"]

    def add(self, **body):
        body.setdefault("description", "person at the front desk; name unknown")
        status, _, data = self.api("POST", self.url, body)
        self.assertEqual(status, 200, data)
        return data["witness"]

    def test_add_with_links_and_contact_then_list_hides_contact(self):
        w = self.add(role="clerk", knowledge="saw the arrival", subjects="arrival time", when="that evening",
                     stance="neutral", supports="¶ 12", leads=["shift schedule"], facts=[self.fid],
                     documents=[{"document_id": self.did, "locator": "para 1"}], contact=CONTACT)
        self.assertEqual(w["created_by"], f"human:{OPERATOR}")
        self.assertEqual(w["status"], "unidentified")
        self.assertTrue(w["has_contact"])
        status, _, data = self.api("GET", self.url + "?status=all")
        self.assertEqual(status, 200)
        self.assertEqual([x["id"] for x in data["witnesses"]], [w["id"]])
        self.assertNotIn(CONTACT, str(data))
        status, _, data = self.api("GET", self.url + f"/{w['id']}/contact")
        self.assertEqual((status, data["contact"]), (200, CONTACT))
        status, _, data = self.api("GET", self.case_path(self.A, "/status"))
        self.assertEqual(data["status"]["witnesses_open"], 1)

    def test_update_identifies_and_records_operator(self):
        w = self.add()
        status, _, data = self.api("POST", self.url + f"/{w['id']}", {"status": "located"})
        self.assertEqual(status, 400)
        self.assertIn("needs a name", data["error"])
        status, _, data = self.api("POST", self.url + f"/{w['id']}",
                                   {"status": "located", "name": "Sam Sample", "leads": ["front desk log"], "note": "ok"})
        self.assertEqual(status, 200, data)
        got = data["witness"]
        self.assertEqual((got["status"], got["name"]), ("located", "Sam Sample"))
        self.assertEqual(got["history"][-1]["recorded_by"], f"human:{OPERATOR}")
        status, _, _ = self.api("POST", self.url + "/w_000000000000", {"status": "located"})
        self.assertEqual(status, 404)
        status, _, _ = self.api("GET", self.url + "/w_000000000000/contact")
        self.assertEqual(status, 404)

    def test_disclosure_leaves_out_private_fields(self):
        self.add(name="Sam Sample", role="clerk", subjects="arrival time", knowledge="PRIVATE-NOTE",
                 leads=["PRIVATE-LEAD"], contact=CONTACT)
        status, _, data = self.api("GET", self.url + "/disclosure")
        self.assertEqual(status, 200)
        md = data["markdown"]
        self.assertIn("**Sam Sample**, clerk", md)
        for secret in (CONTACT, "PRIVATE-NOTE", "PRIVATE-LEAD"):
            self.assertNotIn(secret, md)

    def test_refusals_write_nothing_and_other_case_untouched(self):
        beta = tree_snapshot(self.beta)
        self.add()
        before = tree_snapshot(self.alpha)
        for body in ({}, {"name": "A", "facts": "a_x"}, {"name": "A", "documents": [{"id": "x"}]},
                     {"name": "A", "stance": "hostile"}, {"name": "A", "facts": ["a_000000000000"]}):
            with self.subTest(body=body):
                status, _, _ = self.api("POST", self.url, body)
                self.assertEqual(status, 400)
        self.assertEqual(tree_snapshot(self.alpha), before)
        self.assertEqual(tree_snapshot(self.beta), beta)

    def test_page_has_the_tab_and_sets_text_safely(self):
        js = shipped_text("app.js")
        self.assertIn('["witnesses", "Witnesses"]', js)
        self.assertIn("/witnesses/disclosure", js)
        self.assertNotIn("innerHTML", js)


if __name__ == "__main__":
    unittest.main()
