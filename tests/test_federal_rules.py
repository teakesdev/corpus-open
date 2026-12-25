"""Offline rule index, end-to-end draft reporting and Hermes. No provider calls."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from matterkit import briefcheck, federal_rules, store
from test_hermes_plugin import guard


class TestFederalRules(unittest.TestCase):
    def test_explicit_cites(self):
        for cite in ("Fed. R. Civ. P. 5.2(a)(1)", "FRCP 12(b)(6)", "Fed.R.Evid. 801(d)(2)(A)",
                     "FRE 1101", "Fed. R.\nCiv. P. 15 (a) (2)"):
            check = federal_rules.lookup(cite)
            self.assertTrue(check.matched, cite)
            self.assertRegex(check.url, r"^https://corpuslaw.us/code/[0-9a-f-]{36}$")
        self.assertNotEqual(federal_rules.lookup("FRCP 5").url, federal_rules.lookup("FRCP 5.2").url)

    def test_year_after_a_cite_is_not_a_subdivision(self):
        matches = [match for _, match in federal_rules.scan("See FRCP 12(b)(6) (2025) and FRE 801 (2026).")]
        self.assertEqual([m.cite for m in matches], ["FRCP 12(b)(6)", "FRE 801"])
        self.assertTrue(all(m.matched for m in matches))
        self.assertIn("predates December 2026", matches[-1].detail)
        self.assertFalse(federal_rules.lookup("FRE 801(2026)").matched)

    def test_no_guessing(self):
        for cite in ("Rule 12", "L.U. Civ. R. 5.2", "Fed. R. Crim. P. 12", "FRCP 12 plus prose",
                     "FRCP 12(b", "sFRE 403", "FRCP 5.2.1", "FRE 801x"):
            self.assertRaises(ValueError, federal_rules.lookup, cite)
        for cite in ("FRCP 84", "FRCP 801", "FRE 12", "FRE 801(d)(2)(a)", "FRCP 12(b)(99)"):
            self.assertFalse(federal_rules.lookup(cite).matched, cite)

    def test_guard_and_draft(self):
        text = "Under Fed. R. Civ. P. 12(b)(6), see Fed. R. Evid. 801(d)(2)(Z)."
        checked = guard.check_text(text, lookup=False)
        self.assertEqual([r.outcome for r in checked.rows], [guard.IN_CORPUS, guard.NOT_MATCHED])
        self.assertFalse(checked.sent)
        with tempfile.TemporaryDirectory() as md:
            store.create(md)
            draft = Path(md, "draft.md")
            draft.write_text(text)
            report = briefcheck.check(md, str(draft)).render()
            self.assertIn("https://corpuslaw.us/code/", report)
            self.assertIn("801(d)(2)(Z)", report)
            self.assertIn("federal-rule-unmatched", report)
            self.assertNotIn("source-checked", report.lower().split("## Federal rule citations")[-1])

    def test_no_partial_match_inside_bad_numbers(self):
        self.assertEqual(list(federal_rules.scan("FRCP 5.2.1 or FRE 801x or Rule 15")), [])
        self.assertEqual(len(list(federal_rules.scan("FRCP 12(b)(6). FRE 801."))), 2)


if __name__ == "__main__":
    unittest.main()
