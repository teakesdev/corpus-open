"""formbook export: a brief-checked Markdown draft becomes the input file formbook's S.D. Miss. motion-brief
template reads. Nothing here renders a PDF or needs a formbook checkout.

Synthetic data only. Run: python3 -m unittest discover -s tests -v
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

from matterkit import formbook, store  # noqa: E402

DRAFT = """<!-- synthetic draft -->
# Plaintiff's Memorandum Brief in Opposition to the Motion to Dismiss

## Introduction

A complaint need only state a plausible claim. Bell Atl. Corp. v. Twombly, 550 U.S. 544, 570 (2007).[^plaus]
Under L.U.Civ.R. 7(b)(4), this memorandum answers each ground.

## Argument

### The complaint states a claim

The Court accepts the facts as true. *Ashcroft v. Iqbal*, 556 U.S. 662, 678 (2009). See Doe v. Roe, 2024 WL 123456, at *3 (S.D. Miss. Jan. 5, 2024). {fact:a_synth}

## Conclusion

The Court should deny the motion.[^next]

[^plaus]: Twombly retired the "no set of facts" standard.
[^next]: Leave to amend is freely given. Fed. R. Civ. P. 15(a)(2).
"""

CAPTION = {
    "case_number": "3:26-cv-00123-ABC-DEF",
    "division": "Northern",
    "parties": [{"names": ["PAT EXAMPLE"], "designation": "PLAINTIFF"},
                {"names": ["CITY OF EXAMPLETON"], "designation": "DEFENDANT"}],
    "pro_se": True,
    "signature": {"date": "29th day of November, 2026", "signer": "Pat Example",
                  "address": ["100 Example Street", "Exampleton, MS 39000"], "telephone": "(601) 555-0100",
                  "fax": "None", "email": "pat@example.org"},
    "certificate": {"date": "November 29, 2026", "text": "I hereby certify that I filed the foregoing."},
}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "case")
        conn = store.connect(self.dir)
        for cite in ("Bell Atl. Corp. v. Twombly, 550 U.S. 544 (2007)", "Ashcroft v. Iqbal, 556 U.S. 662 (2009)",
                     "Doe v. Roe, 2024 WL 123456 (S.D. Miss. Jan. 5, 2024)", "Fed. R. Civ. P. 15", "L.U.Civ.R. 7"):
            conn.execute("INSERT INTO authorities (id,citation,status,checked_via,check_evidence) VALUES (?,?,?,?,?)",
                         (store.new_id("auth_"), cite, "source-checked", "https://example.org/x", "opened official text"))
        conn.execute("INSERT INTO assertions (id,text,status,created_by,created_at) VALUES (?,?,?,?,?)",
                     ("a_synth", "A synthetic fact.", "ALLEGATION", "human", store.now_iso()))
        conn.execute("INSERT INTO parties (id,name,role) VALUES (?,?,?)", ("p_1", "Pat Example", "plaintiff"))
        conn.execute("INSERT INTO parties (id,name,role) VALUES (?,?,?)", ("p_2", "City of Exampleton", "defendant"))
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        p = os.path.join(self.dir, "Drafts", name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def caption(self, data=None):
        return self.write("caption.json", json.dumps(CAPTION if data is None else data))

    def export(self, draft=DRAFT, caption=None, name="memo.md"):
        return formbook.export(self.dir, self.write(name, draft), "mssd", "motion-brief", self.caption(caption),
                               use_pdftotext=False)


class ExportTest(Base):
    def test_refuses_edit_after_brief_check(self):
        check = formbook.briefcheck.check

        def edit_after_check(folder, path, **kwargs):
            report = check(folder, path, **kwargs)
            Path(path).write_text(DRAFT + "Unchecked addition.")
            return report

        with mock.patch.object(formbook.briefcheck, "check", side_effect=edit_after_check):
            with self.assertRaisesRegex(formbook.ExportRefused, "changed"):
                self.export()

    def test_invalid_utf8_refused(self):
        path = Path(self.dir, "memo.md")
        path.write_bytes(DRAFT.encode() + b"\xff")
        with self.assertRaisesRegex(formbook.ExportRefused, "UTF-8"):
            formbook.export(self.dir, str(path), "mssd", "motion-brief", self.caption(), use_pdftotext=False)

    def test_header_hashes_original_crlf_bytes(self):
        raw = DRAFT.replace("\n", "\r\n").encode()
        path = Path(self.dir, "memo.md")
        path.write_bytes(raw)
        result = formbook.export(self.dir, str(path), "mssd", "motion-brief", self.caption(),
                                 use_pdftotext=False)
        self.assertIn(hashlib.sha256(raw).hexdigest()[:16], result.text)

    def test_front_matter_is_the_templates_contract(self):
        r = self.export()
        head, body = r.text.split("\n---\n", 1)
        lines = head.splitlines()
        self.assertEqual(lines[0], "---")
        self.assertIn('case_number: "3:26-cv-00123-ABC-DEF"', lines)
        self.assertIn('division: "Northern"', lines)
        self.assertIn('    - names: ["PAT EXAMPLE"]', lines)
        self.assertIn('      designation: "PLAINTIFF"', lines)
        self.assertIn('brief_title: "Plaintiff\'s Memorandum Brief in Opposition to the Motion to Dismiss"', lines)
        self.assertIn('  bar_no: "Pro Se"', lines)  # a bar number is for counsel only (L.U.Civ.R. 11(a)); this fills the template's field
        self.assertIn('  firm: ""', lines)
        self.assertIn('  address: ["100 Example Street", "Exampleton, MS 39000"]', lines)
        cert = lines.index("certificate:")
        self.assertIn('  signer: "Pat Example"', lines[cert:])  # the certificate takes the signer's name

    def test_header_credits_formbook_and_names_the_draft(self):
        r = self.export()
        comments = [ln for ln in r.text.split("\n---\n")[0].splitlines() if ln.startswith("#")]
        joined = "\n".join(comments)
        self.assertIn("github.com/davidawad/formbook", joined)
        self.assertIn("GPL-3.0", joined)
        self.assertIn("not reviewed by a lawyer", joined)
        self.assertIn("Draft: memo.md (sha256 ", joined)
        self.assertIn("Not legal advice", joined)

    def test_body_is_cleaned_for_the_template(self):
        body = self.export().text.split("\n---\n", 1)[1]
        self.assertNotIn("<!--", body)
        self.assertNotIn("{fact:", body)
        self.assertNotIn("Memorandum Brief in Opposition", body)  # the title is printed by the template
        self.assertIn("\n# Introduction\n", body)  # headings move up one level
        self.assertIn("\n## The complaint states a claim\n", body)
        self.assertIn("(2007).[^1]", body)
        self.assertIn("deny the motion.[^2]", body)
        self.assertIn("\n[^1]: Twombly", body)
        self.assertIn("at \\*3 (S.D. Miss.", body)
        self.assertNotIn(" \n", body)  # no trailing space where a fact tag was

    def test_case_names_put_in_italics_once(self):
        r = self.export()
        body = r.text.split("\n---\n", 1)[1]
        self.assertIn("*Bell Atl. Corp. v. Twombly*, 550 U.S. 544", body)
        self.assertIn("See *Doe v. Roe*, 2024 WL 123456", body)
        self.assertIn("*Ashcroft v. Iqbal*, 556 U.S. 662", body)
        self.assertNotIn("**Ashcroft", body)
        self.assertEqual(sorted(r.italicized), ["Bell Atl. Corp. v. Twombly", "Doe v. Roe"])

    def test_unchecked_items_are_reported_not_hidden(self):
        r = self.export()
        self.assertTrue(r.unchecked > 0)  # the quotation in footnote 1 has no source in the store
        self.assertTrue(any("for a person to check" in n for n in r.notes))
        self.assertIn("NEEDS A HUMAN", r.text.split("\n---\n")[0])

    def test_render_command_names_the_template_folder(self):
        r = self.export()
        self.assertEqual(r.render_command("x/memo.md"),
                         "just render-filing courts/fifth-circuit/mississippi/federal/southern-district/motion-brief "
                         "x/memo.md x/memo.pdf")


class RefusalTest(Base):
    def assertRefused(self, fragment, **kw):
        with self.assertRaises(formbook.ExportRefused) as cm:
            self.export(**kw)
        self.assertIn(fragment, str(cm.exception))

    def test_blocking_brief_check_refuses(self):
        self.assertRefused("brief check blocks this draft",
                           draft=DRAFT + "\nSee Smith v. Jones, 100 F.4th 1 (5th Cir. 2024).\n")

    def test_placeholder_caption_refuses(self):
        conn = store.connect_readonly(self.dir)
        try:
            skeleton = formbook.caption_skeleton(conn, formbook.template_for("mssd", "motion-brief"))
        finally:
            conn.close()
        self.assertEqual(skeleton["parties"][0]["names"], ["PAT EXAMPLE"])
        self.assertRefused("signature.signer: still the example text", caption=skeleton)

    def test_missing_and_unknown_caption_fields_are_all_listed(self):
        cap = dict(CAPTION, pro_se=False, colour="blue")
        with self.assertRaises(formbook.ExportRefused) as cm:
            self.export(caption=cap)
        msg = str(cm.exception)
        for frag in ("unknown field 'colour'", "signature.bar_no", "signature.firm"):
            self.assertIn(frag, msg)

    def test_pro_se_note_says_to_file_on_paper_and_sign_by_hand(self):
        note = next(n for n in self.export().notes if n.startswith("pro se"))
        for frag in ("no bar number", "files on paper", "sign the printed page by hand", "how you served"):
            self.assertIn(frag, note)

    def test_a_lawyer_caption_needs_no_pro_se(self):
        sig = dict(CAPTION["signature"], bar_no="MSB# 100000", firm="EXAMPLE LAW, PLLC")
        r = self.export(caption=dict(CAPTION, pro_se=False, signature=sig))
        self.assertIn('  firm: "EXAMPLE LAW, PLLC"', r.text)
        self.assertFalse(any("pro se" in n for n in r.notes))

    def test_title_needed_when_draft_has_none(self):
        self.assertRefused("brief_title", draft=DRAFT.replace("# Plaintiff's", "Plaintiff's"))

    def test_tables_images_html_and_code_refuse(self):
        self.assertRefused("a table", draft=DRAFT + "\n| a | b |\n|---|---|\n")
        self.assertRefused("an image", draft=DRAFT + "\n![x](y.png)\n")
        self.assertRefused("raw HTML", draft=DRAFT + "\nText <br> more.\n")
        self.assertRefused("a code block", draft=DRAFT + "\n```\ncode\n```\n")

    def test_heading_too_deep_refuses(self):
        self.assertRefused("sets 3 levels", draft=DRAFT + "\n##### Too deep\n\nText.\n")

    def test_undefined_footnote_refuses(self):
        self.assertRefused("never defined", draft=DRAFT.replace("[^next]: Leave", "[^other]: Leave"))

    def test_docx_and_unknown_court_refuse(self):
        with self.assertRaises(formbook.ExportRefused):
            formbook.export(self.dir, self.write("memo.docx", "x"), "mssd", "motion-brief", self.caption())
        with self.assertRaises(formbook.ExportRefused) as cm:
            formbook.template_for("ca5", "opening-brief")
        self.assertIn("supported: mssd motion-brief", str(cm.exception))


class CliTest(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), "formbook", *args],
                              capture_output=True, text=True, timeout=60)

    def test_caption_then_export(self):
        p = self.run_cli("caption", self.dir)
        self.assertEqual(p.returncode, 0, p.stderr)
        cap_path = os.path.join(self.dir, "Drafts", "formbook", "caption.json")
        with open(cap_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["parties"][1]["names"], ["CITY OF EXAMPLETON"])
        self.assertEqual(self.run_cli("caption", self.dir).returncode, 1)  # never replaced without --force
        with open(cap_path, "w", encoding="utf-8") as f:
            json.dump(CAPTION, f)
        self.write("memo.md", DRAFT)
        p = self.run_cli("export", self.dir, "Drafts/memo.md", "--offline", "--no-pdftotext")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = os.path.join(self.dir, "Drafts", "formbook", "memo.mssd-motion-brief.md")
        self.assertTrue(os.path.isfile(out))
        self.assertIn("just render-filing courts/fifth-circuit/mississippi", p.stdout)
        p = self.run_cli("export", self.dir, "Drafts/memo.md", "--offline", "--no-pdftotext")
        self.assertEqual(p.returncode, 1)
        self.assertIn("--force", p.stderr)

    def test_refusal_is_a_message_not_a_traceback(self):
        self.write("memo.md", DRAFT + "\nSee Smith v. Jones, 100 F.4th 1 (5th Cir. 2024).\n")
        self.caption()
        p = self.run_cli("export", self.dir, "Drafts/memo.md", "--caption", os.path.join(self.dir, "Drafts", "caption.json"),
                         "--offline", "--no-pdftotext")
        self.assertEqual(p.returncode, 1)
        self.assertIn("formbook export refused: brief check blocks", p.stderr)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
