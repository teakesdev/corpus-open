"""Timeline to cited source, using the read-only API and synthetic registered originals."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import unittest

from webui_helpers import build_workspace, call, direct_app
from draft_builders import text_pdf
from matterkit import cases, extract, facts, ingest, passage, store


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

    def test_add_dated_fact_then_open_both_sources(self):
        case = self.base.removesuffix("/timeline")
        docs = self.get(case + "/documents")[1]["documents"]
        ids = {d["rel_path"]: d["id"] for d in docs}
        body = {"text": "Two accounts of arrival.", "status": "ALLEGATION", "date": "2026-11-03",
                "date_end": "2026-11-04", "approximate": True, "inferred": True, "event": "Delivery",
                "sources": [{"document_id": ids["Evidence/memo.md"], "locator": "L3", "quote": "arrived at 9:14 PM"},
                            {"document_id": ids["Evidence/declaration.md"], "locator": "L2", "quote": "Notice arrived"}]}
        code, result = call(self.app, "POST", case + "/facts", body)
        self.assertEqual(code, 200, result)
        fact = result["fact"]
        self.assertEqual(fact["quotes"], 2)
        self.assertTrue(fact["date"]["inferred"] and fact["date"]["approximate"])
        row, other = self.get(self.base)[1]["dated"]
        self.assertEqual(row["id"], fact["id"])
        self.assertTrue(row["conflict"] and other["conflict"])
        for source in row["sources"]:
            code, preview = self.get(self.base + "/" + fact["id"] + "/" + source["ref"])
            self.assertEqual(code, 200)
            self.assertEqual(preview["match"].split(), preview["quote"].split())

    def test_malformed_fact_fields_do_not_partially_save(self):
        case = self.base.removesuffix("/timeline")
        doc = self.get(case + "/documents")[1]["documents"][0]
        source = {"document_id": doc["id"], "locator": "L1"}
        original = self.get(case + "/facts")
        for fields in [{"date": "2026-02-30"}, {"event": "arrival"}, {"quotes": ["orphan"]},
                       {"inferred": "false"}, {"sources": [dict(source, quote=123)]},
                       {"sources": [source, source]}, {"sources": [dict(source, quote="one")], "quotes": ["two"]}]:
            with self.subTest(fields=fields):
                code, _ = call(self.app, "POST", case + "/facts", {"text": "Event", "status": "UNKNOWN", **fields})
                self.assertEqual(code, 400)
                self.assertEqual(self.get(case + "/facts"), original)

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
    def test_unpaged_copy_falls_back_to_real_pages_with_and_without_index(self):
        pdf = Path(self.case, "Evidence/receipt.pdf")
        pdf.write_bytes(text_pdf([[], ["Delivery confirmed"]]))
        copy = Path(self.case, "Evidence/copy.txt")
        copy.write_text("Delivery confirmed")
        Path(self.case, ".matter/docket.json").write_text(json.dumps(
            {"text_copies": {"Evidence/receipt.pdf": "Evidence/copy.txt"}}))
        with closing(store.connect(self.case)) as conn:
            ingest.ingest_paths(conn, self.case, [str(pdf), str(copy)])
            facts.add(conn, self.case, "Receipt arrived.", "DOCUMENTED FACT", ["Evidence/receipt.pdf@p. 1"],
                      date="2026-11-01", quotes=["Delivery confirmed"])
            sha = ingest.sha256_file(str(pdf))
        row = self.get(self.base)[1]["dated"][0]
        url = self.base + "/" + row["id"] + "/" + row["sources"][0]["ref"]
        for indexed in (False, True):
            if indexed:
                with closing(store.connect(self.case)) as conn, conn:
                    extract.record_pages(conn, sha, extract.extract_pdf(str(pdf)))
            view = self.get(url)[1]
            self.assertEqual(view["alternative"], "p. 2")
            self.assertNotIn("copy.txt", view["reader"] or "")
            if indexed:
                self.assertIn("Indexed PDF", view["reader"])
            self.assertEqual(self.get(url + "?found=1")[1]["match"], "Delivery confirmed")

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm")), "needs Poppler")
    def test_cross_page_quote_is_identified(self):
        data = text_pdf([["Delivery was"], ["confirmed Tuesday."]])
        view = passage.preview(data, "record.pdf", "p. 2", "Delivery was confirmed Tuesday")
        self.assertIn("spans pages 1 and 2", view["verdict"])
        self.assertFalse(view["match"])

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm")), "needs Poppler")
    def test_registered_transcript_is_labelled_and_revalidated(self):
        pdf = Path(self.case, "Evidence/scan.pdf")
        pdf.write_bytes(text_pdf([[], []]))
        transcript = Path(self.case, "Evidence/copy.txt")
        transcript.write_text("First page\fReceipt signed")
        with closing(store.connect(self.case)) as conn:
            ingest.ingest_paths(conn, self.case, [str(pdf), str(transcript)])
            facts.add(conn, self.case, "Receipt signed.", "DOCUMENTED FACT", ["Evidence/scan.pdf@p. 2"],
                      date="2026-11-01", quotes=["Receipt signed"])
        Path(self.case, ".matter/docket.json").write_text(json.dumps(
            {"text_copies": {"Evidence/scan.pdf": "Evidence/copy.txt"}}))
        row = self.get(self.base)[1]["dated"][0]
        url = self.base + "/" + row["id"] + "/" + row["sources"][0]["ref"]
        view = self.get(url)[1]
        self.assertIn("copy.txt", view["reader"])
        self.assertEqual(view["match"], "Receipt signed")
        transcript.write_text("First page\fReceipt signed by someone else")
        self.assertIn("No searchable text", self.get(url)[1]["verdict"])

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
