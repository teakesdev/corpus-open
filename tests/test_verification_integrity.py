"""End-to-end checks on synthetic evidence before and after indexing."""
from contextlib import closing
import hashlib
import json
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
            docs = briefcheck.Docs(conn, self.folder, {}, transient)
            with closing(docs):
                self.assertEqual(timeline.check_quote(docs, self.rel, f"p. {page}", quote)["verdict"], verdict)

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
