"""Scheduling-order review through the same case-scoped API the browser uses."""
import hashlib
import os
import shutil
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from webui_helpers import OPERATOR, build_workspace, call, direct_app
from draft_builders import text_pdf
from matterkit import cases, deadlines, ingest, order_review, store


class TestOrderReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.case, _ = build_workspace(tmp.name)
        self.app = direct_app(tmp.name)
        case_id = next(c["id"] for c in cases.discover(tmp.name) if c["title"] == "Alpha v. City")
        self.base = f"/cases/{case_id}"
        self.file = Path(self.case, "Filings/order.txt")
        self.file.write_text("Hearing on January 9, 2027.\fFile a reply by February 3, 2027.\n"
                             "Serve exhibits ten days after service of the notice.")
        with closing(store.connect(self.case)) as conn:
            ingest.ingest_paths(conn, self.case, [str(self.file)])
        digest = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.pages = self.base + "/orders/" + digest
        self.body = dict(date="2027-02-03", actor="Both parties", instruction="File a reply", confirmed=True)

    def save(self, **changes):
        return call(self.app, "POST", self.pages + "/2/dates", {**self.body, **changes})

    def test_source_survives_reopen_and_retry(self):
        status, page = call(self.app, "GET", self.pages + "/2")
        self.assertEqual(status, 200)
        self.assertEqual(page["dates"], {"2027-02-03": "February 3, 2027"})
        self.assertIn("ten days after service", page["conditional"][0])
        status, first = self.save()
        self.assertEqual(status, 200)
        self.assertEqual(self.save(), (200, first))
        app = direct_app(os.path.dirname(self.case))
        rows = call(app, "GET", self.base + "/deadlines")[1]["deadlines"]
        row, = [r for r in rows if r["id"] == first["id"]]
        self.assertEqual((row["order"]["actor"], row["order"]["page"], row["verification"]),
                         ("Both parties", 2, "unverified"))
        link = f"{self.base}/orders/{row['order']['sha256']}/{row['order']['page']}"
        self.assertEqual(call(app, "GET", link)[1]["text"], page["text"])
        with closing(store.connect_readonly(self.case)) as conn:
            event, = conn.execute("SELECT actors, sources FROM events WHERE text LIKE ?", ("%"+first["id"]+"%",))
            self.assertEqual(event["actors"], "human:" + OPERATOR)
            self.assertIn("Filings/order.txt@p. 2", event["sources"])
        self.assertEqual(self.save(actor="Court")[0], 200)

    def test_retry_reports_the_current_deadline_after_a_change(self):
        _, saved = self.save()
        with closing(store.connect(self.case)) as conn:
            deadlines.update(conn, self.case, saved["id"], "Court continued hearing", "human:Reviewer",
                             due="2027-03-01")
        status, moved = self.save()
        self.assertEqual((status, moved), (200, {**saved, "due_date": "2027-03-01"}))
        with closing(store.connect(self.case)) as conn:
            deadlines.update(conn, self.case, saved["id"], "Order vacated", "human:Reviewer", state="vacated")
        self.assertEqual(self.save(), (200, {**moved, "state": "vacated"}))

    def test_refusals(self):
        self.assertEqual(self.save(confirmed=False)[0], 400)
        self.assertEqual(self.save(date="2027-01-09")[0], 400)
        self.assertEqual(self.save(date="2027-02-30", transcribed=True)[0], 400)
        self.assertEqual(call(self.app, "GET", self.pages+"/3")[0], 400)
        beta = next(c["id"] for c in cases.discover(os.path.dirname(self.case)) if c["title"] == "Beta Matter")
        self.assertEqual(call(self.app, "GET", self.pages.replace(self.base, "/cases/" + beta)+"/1")[0], 404)
        self.file.write_text("Different order")
        self.assertEqual(self.save()[0], 409)
        self.assertEqual(call(self.app, "GET", self.pages+"/2")[0], 409)
        with closing(store.connect_readonly(self.case)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM deadline_order_sources").fetchone()[0], 0)

    def test_old_store_read(self):
        with closing(store.connect(self.case)) as conn:
            conn.execute("DROP TABLE deadline_order_sources")
            conn.commit()
        rows = call(self.app, "GET", self.base + "/deadlines")[1]["deadlines"]
        self.assertTrue(all(r["order"] is None for r in rows))
        self.assertEqual(self.save()[0], 200)

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm")), "needs Poppler")
    def test_original_pdf_page_including_scan(self):
        pdf = text_pdf([["The hearing is on January 9, 2027."], []])
        for n in (1, 2):
            page = order_review.read_page(pdf, "order.pdf", n, preview=True)
            self.assertEqual(page["count"], 2)
            self.assertTrue(page["image"].startswith("iVBOR"))
            self.assertEqual(bool(page["dates"]), n == 1)
