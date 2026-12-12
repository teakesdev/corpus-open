"""End-to-end checks on synthetic evidence before and after indexing."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from draft_builders import pdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from matterkit import briefcheck, cases, extract, ingest, quotecheck, store, timeline


class VerificationIntegrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        cases.init(self.folder)

    def register(self, data, ext="txt"):
        self.rel = "Evidence/receipt." + ext
        self.path = Path(self.folder, self.rel)
        self.path.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        with closing(store.connect(self.folder)) as conn:
            ingest.ingest_paths(conn, self.folder, [str(self.path)])
        Path(self.folder, ".matter/docket.json").write_text(json.dumps({"entries": {"12": self.rel}}))

    def index(self, *paths, expected=0):
        p = subprocess.run([sys.executable, str(ROOT / "matter.py"), "pages", self.folder, *paths],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def check_page(self, page, verdict, transient=False):
        quote = "Delivery confirmed"
        results = quotecheck.check_text(self.folder, f'The record states "{quote}" Doc. 12 at {page}.',
                                        use_pdftotext=transient)
        self.assertEqual([r.verdict for r in results], [verdict])
        with closing(store.connect_readonly(self.folder)) as conn:
            docket, _ = briefcheck.load_docket(self.folder)
            docs = briefcheck.Docs(conn, self.folder, docket, transient)
            with closing(docs):
                self.assertEqual(timeline.check_quote(docs, self.rel, f"p. {page}", quote)["verdict"], verdict)

    def add_copy(self, text):
        name = "Evidence/transcript.txt"
        copy = Path(self.folder, name)
        copy.write_text(text, encoding="utf-8")
        with closing(store.connect(self.folder)) as conn:
            ingest.ingest_paths(conn, self.folder, [str(copy)])
        Path(self.folder, ".matter/docket.json").write_text(json.dumps({
            "entries": {"12": self.rel}, "text_copies": {self.rel: name}}))

    def test_unpaged_copy_can_match_document_but_cannot_confirm_a_page(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.add_copy("Delivery confirmed")
        for page in (1, 2):
            self.check_page(page, timeline.CANT_CHECK)
        result, = quotecheck.check_text(self.folder, 'The record states "Delivery confirmed" Doc. 12.',
                                        use_pdftotext=False)
        self.assertEqual(result.verdict, timeline.EXACT)
        self.assertNotIn("p. 1", result.found_on)

    def test_matching_copy_preserves_blank_leading_page(self):
        self.register(pdf([[], []], compress=True), "pdf")
        self.add_copy("\fDelivery confirmed")
        self.check_page(1, timeline.WRONG_PAGE)
        self.check_page(2, timeline.EXACT)

    @unittest.skipUnless(shutil.which("pdftotext"), "requires Poppler")
    def test_physical_pages_override_unpaged_copy_before_and_after_indexing(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.add_copy("Delivery confirmed")
        for transient in (True, False):
            if not transient:
                self.index(self.rel)
            self.check_page(1, timeline.WRONG_PAGE, transient)
            self.check_page(2, timeline.EXACT, transient)

    @unittest.skipUnless(shutil.which("pdftotext"), "requires Poppler")
    def test_incomplete_page_breaks_do_not_shorten_pdf(self):
        self.register(pdf([[], [], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.add_copy("First page\fDelivery confirmed")
        self.index(self.rel)
        self.check_page(2, timeline.WRONG_PAGE)
        self.check_page(3, timeline.EXACT)
        draft = Path(self.folder, "draft.md")
        draft.write_text('The record states "Delivery confirmed" Doc. 12 at 3.')
        report = briefcheck.check(self.folder, str(draft), use_pdftotext=False)
        self.assertNotIn("pin-out-of-range", [f.code for f in report.findings])

    @unittest.skipUnless(shutil.which("pdftotext"), "requires Poppler")
    def test_blank_pages_survive_indexing_and_incomplete_cache_is_untrusted(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")], []], compress=True), "pdf")
        self.check_page(1, timeline.WRONG_PAGE, transient=True)
        self.index()
        self.check_page(1, timeline.WRONG_PAGE)
        self.check_page(2, timeline.EXACT)
        with closing(store.connect(self.folder)) as conn, conn:
            conn.execute("DELETE FROM document_pages WHERE page_number=3")
        self.check_page(2, timeline.CANT_CHECK)

    @unittest.skipUnless(shutil.which("pdftotext"), "requires Poppler")
    def test_failed_refresh_keeps_verified_pages_and_corruption_invalidates_them(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.index()
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIn("Kept existing verified page index", self.index())
        self.check_page(2, timeline.EXACT)
        with closing(store.connect(self.folder)) as conn, conn:
            text = "Substituted contents"
            conn.execute("UPDATE document_pages SET text=?,text_sha256=? WHERE page_number=2",
                         (text, hashlib.sha256(text.encode()).hexdigest()))
        self.check_page(2, timeline.CANT_CHECK)

    def test_absolute_path_through_link_checks_registered_hash(self):
        self.register(b"Original record")
        with tempfile.TemporaryDirectory() as base:
            link = Path(base, "linked")
            link.symlink_to(self.folder, target_is_directory=True)
            self.assertNotIn("not registered", self.index(str(link / self.rel)))
            self.path.write_text("Replacement words")
            self.assertIn("changed", self.index(str(link / self.rel), expected=1))

    def test_legacy_read_only_store_without_receipts(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.fake_cache()
        with closing(store.connect(self.folder)) as conn, conn:
            conn.execute("DROP TABLE pdf_page_sets")
        self.check_page(1, timeline.CANT_CHECK)

    def test_reindexing_docx_removes_stale_blocks(self):
        from draft_builders import docx, para
        self.register(docx(para("One paragraph.")), "docx")
        self.index()
        with closing(store.connect(self.folder)) as conn, conn:
            conn.execute("UPDATE document_blocks SET locator='word/document.xml#b99'")
        self.index()
        with closing(store.connect_readonly(self.folder)) as conn:
            self.assertEqual([r[0] for r in conn.execute("SELECT locator FROM document_blocks")],
                             ["word/document.xml#b0"])

    def test_changed_unsupported_file_is_also_reported(self):
        self.register(b"old", "bin")
        self.path.write_bytes(b"changed")
        self.assertIn("changed", self.index(expected=1))

    def test_pdf_replaced_after_verification_is_never_sent_to_reader(self):
        self.register(pdf([[(60, 500, "Original record")]]), "pdf")
        with closing(store.connect_readonly(self.folder)) as conn:
            with closing(briefcheck.Docs(conn, self.folder, {}, False)) as docs:
                row, problem = docs.verify(self.rel)
                self.assertIsNone(problem)
                self.path.write_bytes(pdf([[(60, 500, "Replacement")]]))
                with mock.patch.object(extract, "physical_pages") as reader:
                    self.assertIsNone(docs._load(self.rel, row)[0])
                    reader.assert_not_called()

    def test_lines_changed_after_read_are_uncheckable(self):
        self.register(b"Original record")
        with closing(store.connect_readonly(self.folder)) as conn:
            with closing(briefcheck.Docs(conn, self.folder, {}, False)) as docs:
                read = docs.text
                def swapped(rel):
                    pages = read(rel)
                    self.path.write_bytes(b"Delivery confirmed")
                    return pages
                with mock.patch.object(docs, "text", side_effect=swapped):
                    verdict = timeline.check_quote(docs, self.rel, "L1", "Delivery confirmed")
                self.assertEqual(verdict["verdict"], timeline.CANT_CHECK)

    def test_no_poppler_does_not_number_compressed_streams(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        with mock.patch.object(shutil, "which", return_value=None):
            doc = extract.extract_pdf(str(self.path))
        self.assertEqual(doc.status, "extraction-failed")
        self.assertFalse(any(p.text for p in doc.pages))

    def test_changed_between_verification_and_read(self):
        self.register(b"Original record")
        with closing(store.connect_readonly(self.folder)) as conn:
            with closing(briefcheck.Docs(conn, self.folder, {}, False)) as docs:
                load = docs._load

                def change_then_load(rel, row):
                    self.path.write_text("Delivery confirmed")
                    return load(rel, row)

                with mock.patch.object(docs, "_load", side_effect=change_then_load):
                    self.assertIsNone(docs.text(self.rel)[0])

    def test_old_cache_never_supplies_pdf_page_numbers(self):
        self.register(pdf([[], [(60, 500, "Delivery confirmed")]], compress=True), "pdf")
        self.fake_cache()
        self.check_page(1, timeline.CANT_CHECK)

    def fake_cache(self):
        text = "Delivery confirmed"
        with closing(store.connect(self.folder)) as conn, conn:
            conn.execute("INSERT INTO document_pages (document_sha256,page_number,text_sha256,text,status) "
                         "VALUES (?,1,?,?,'extracted')", (self.sha, hashlib.sha256(text.encode()).hexdigest(), text))

    def test_text_page_markers_survive_indexing(self):
        self.register(b"Page one\fDelivery confirmed")
        self.index(self.rel)
        with closing(store.connect_readonly(self.folder)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM document_pages").fetchone()[0], 1)
        self.check_page(1, timeline.WRONG_PAGE)
        self.check_page(2, timeline.EXACT)

    def test_changed_file_is_rejected_and_old_text_cache_cannot_override_original(self):
        self.register(b"Original record")
        self.path.write_text("Delivery confirmed")
        for args in [(), (self.rel,), (str(self.path),)]:
            self.assertIn("changed", self.index(*args, expected=1).lower())
        self.path.write_bytes(b"Original record")
        with closing(store.connect_readonly(self.folder)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM document_pages").fetchone()[0], 0)
        self.fake_cache()
        self.check_page(1, timeline.NOT_FOUND)
