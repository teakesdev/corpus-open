"""Timeline to cited source, using the read-only API and synthetic registered originals."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import unittest

from webui_helpers import build_workspace, call, direct_app
from draft_builders import text_pdf
from matterkit import cases, facts, ingest, passage, store


class TestCitedPassage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.case, _ = build_workspace(tmp.name)
        self.app = direct_app(tmp.name)
        ids = {c["title"]: c["id"] for c in cases.discover(tmp.name)}
        self.base = "/cases/" + ids["Alpha v. City"] + "/timeline"
        self.other = "/cases/" + ids["Beta Matter"] + "/timeline"
        self.file = Path(self.case, "Evidence/declaration.md")
        self.file.write_text("Introduction\n😀 Notice   arrived November 6.\nClosing.\n")
        with closing(store.connect(self.case)) as conn:
            ingest.ingest_paths(conn, self.case, [str(self.file)])
            self.fact = facts.add(conn, self.case, "Declaration reports November 6.", "ALLEGATION",
                                  ["Evidence/declaration.md@L1", "Evidence/declaration.md@L2"],
                                  quotes=["Notice arrived November 6"] * 2, date="2026-11-06",
                                  event="delivery")["id"]

    def get(self, path):
        return call(self.app, "GET", path)

    def links(self):
        row, = self.get(self.base)[1]["dated"]
        return [self.base + "/" + self.fact + "/" + s["ref"] for s in row["sources"]]

    def test_identity_integrity_and_line_navigation(self):
        wrong, right = self.links()
        status, view = self.get(wrong)
        self.assertEqual((status, view["alternative"], view["match"]), (200, "L2", ""))
        for path in (wrong + "?found=1", right):
            status, view = self.get(path)
            self.assertEqual((status, view["match"], view["location"]), (200, "Notice   arrived November 6", "L2"))
            self.assertIn("😀", view["before"])
        self.assertEqual(self.get(right.replace(self.base, self.other))[0], 404)
        self.assertEqual(self.get(right.replace(self.fact, "a_000000000000"))[0], 404)
        self.file.write_text("replacement words")
        self.assertEqual(self.links(), [wrong, right])
        code, error = self.get(right)
        self.assertEqual(code, 409)
        self.assertNotIn("replacement words", str(error))
        self.file.unlink()
        self.assertIn("missing", self.get(right)[1]["error"])

    def test_legacy_empty(self):
        with closing(store.connect(self.case)) as conn:
            conn.execute("DROP TABLE fact_quotes")
            conn.execute("DROP TABLE fact_dates")
            conn.commit()
        self.assertEqual(self.get(self.base), (200, {"dated": []}))

    def test_marks_and_unsupported_references(self):
        for text, quote in [("Notice arrived. Notice arrived.", "Notice arrived"),
                            ("Notice actually arrived.", "Notice … arrived")]:
            view = passage.preview(text.encode(), "record.txt", "lines 1-1", quote)
            self.assertIn("matched", view["verdict"])
            self.assertEqual(view["match"], "")
        self.assertEqual(passage.preview(b"Notice.", "x.txt", "L1", None)["verdict"], "No quote recorded.")
        self.assertIn("not found", passage.preview(b"Notice.", "x.txt", "L1", "gone")["verdict"])
        for name, loc in [("x.docx", "p. 1"), ("x.pdf", "pp. 1-2"), ("x.txt", "L8")]:
            with self.assertRaises(ValueError):
                passage.preview(b"Notice.", name, loc, None)

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm")), "needs Poppler")
    def test_two_accounts_wrong_pdf_page_and_scan(self):
        pdf = Path(self.case, "Evidence/receipt.pdf")
        pdf.write_bytes(text_pdf([["Receipt"], ["Delivery on November 4."], []]))
        with closing(store.connect(self.case)) as conn:
            ingest.ingest_paths(conn, self.case, [str(pdf)])
            facts.add(conn, self.case, "Receipt reports November 4.", "DOCUMENTED FACT",
                      ["Evidence/receipt.pdf@p. 1", "Evidence/receipt.pdf@p. 3"],
                      date="2026-11-04", event="delivery", quotes=["Delivery on November 4", "unseen"])
        dated = self.get(self.base)[1]["dated"]
        self.assertEqual([r["date"] for r in dated], ["2026-11-04", "2026-11-06"])
        self.assertTrue(all(r["conflict"] for r in dated))
        row = dated[0]
        pages = [self.base + "/" + row["id"] + "/" + s["ref"] for s in row["sources"]]
        view = self.get(pages[0])[1]
        self.assertEqual((view["location"], view["alternative"], view["match"]), ("p. 1", "p. 2", ""))
        actual = self.get(pages[0] + "?found=1")[1]
        self.assertEqual(actual["match"], "Delivery on November 4")
        self.assertTrue(actual["image"].startswith("iVBOR"))
        scan = self.get(pages[1])[1]
        self.assertIn("No searchable text", scan["verdict"])
        self.assertTrue(scan["image"].startswith("iVBOR"))
