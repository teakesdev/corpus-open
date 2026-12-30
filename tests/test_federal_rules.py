"""Offline rule index, end-to-end draft reporting and Hermes. No provider calls."""
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from matterkit import briefcheck, federal_rules, store
from test_hermes_plugin import guard


def found(text):
    return [(m.cite, m.matched) for _, m in federal_rules.scan(text)]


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
        self.assertEqual(found("FRE 801(2026) and FRCP 26(b)(1)(2015)"), [("FRE 801", True), ("FRCP 26(b)(1)", True)])
        self.assertRaises(ValueError, federal_rules.lookup, "FRE 801(2026)")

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

    def test_prose_after_a_cite_is_not_a_subdivision(self):
        for tail in (" (same)", "\n\n(1) The standard", "\n(1) The standard", " (West)", " (ECF)", "(same)",
                     "(emphasis added)", " (2d Cir. 2015)", "-based motion"):
            self.assertEqual(found("FRCP 12(b)(6)" + tail), [("FRCP 12(b)(6)", True)], tail)
        self.assertEqual(found("FRCP 56 (West)"), [("FRCP 56", True)])
        # A spaced group that the rule really has is read, and what is attached to it is checked.
        self.assertEqual(found("FRCP 12 (b)(99)-(100)"), [("FRCP 12(b)(99)", False)])
        self.assertEqual(found("FRCP 12(b)(6), FRCP 12(b"), [("FRCP 12(b)(6)", True)])
        self.assertFalse(federal_rules.lookup("FRCP 12 (99)").matched)

    def test_each_rule_in_a_list(self):
        for text, want in (
                ("FRCP 12(b)(1) and 12(b)(99)", ["12(b)(1)", "12(b)(99)"]),
                ("FRCP 8, 99.", ["8", "99"]),
                ("FRCP 8, 9, and 12(b)(6) apply", ["8", "9", "12(b)(6)"]),
                ("FRCP 12(b)(6)/56.", ["12(b)(6)", "56"]),
                ("FRCP 8 & 9(b) or 12(c)", ["8", "9(b)", "12(c)"])):
            self.assertEqual([c for c, _ in found(text)], ["FRCP " + w for w in want], text)
        self.assertEqual(found("Federal Rules of Civil Procedure 8 and 99."),
                         [("Federal Rules of Civil Procedure 8", True), ("Federal Rules of Civil Procedure 99", False)])

    def test_ordinary_numbers_after_a_rule_are_left_alone(self):
        for tail in (", 12 days later", ", 13 F.3d 5", " and 28 U.S.C. \u00a7 1331", ", 12/3/2024.", ", 2024.",
                     ", and 3) the rest", ", 10:30", " and 99 others", ", 99\n\nNext", " and 16(b) of the Exchange Act",
                     " and 10b-5", ", 1,000."):
            want = ["FRCP 56", "FRCP 99"] if "Next" in tail else ["FRCP 56"]
            self.assertEqual([c for c, _ in found("FRCP 56" + tail)], want, tail)

    def test_full_name_before_an_unrelated_number(self):
        for text in ("Federal Rules of Evidence\n\n12. Plaintiff lives", "Federal Rules of Evidence\n12. Plaintiff lives",
                     "Federal Rules of Civil Procedure 2025 edition", "Federal Rules of Civil Procedure 30 days after"):
            self.assertEqual(found(text), [], text)
        self.assertEqual(found("Federal Rules of Evidence\n403"), [("Federal Rules of Evidence 403", True)])

    def test_written_forms(self):
        for space in "\u00a0\u202f\u2009":
            text = "Fed. R. Civ. P. 12(b)(99)".replace(" ", space)
            self.assertEqual(found(text), [("Fed. R. Civ. P. 12(b)(99)", False)])
            self.assertFalse(federal_rules.lookup(text).matched)
        for text in ("Fed.R.Civ.P.99", "FED. R. CIV. P. 99", "F.R.C.P. 99", "F.R.E. 99", "*Fed. R. Civ. P.* 99",
                     "_Fed. R. Civ. P._ 99", "_Fed. R. Civ. P. 99_", "**FRCP 99**", "Fed. R. Civ. P. Rule 99",
                     "Fed. R. Civ. P., Rule 99", "Rule 99 of the Federal Rules of Civil Procedure"):
            self.assertEqual([ok for _, ok in found(text)], [False], text)
        self.assertEqual(found("Rules 12(b)(6) and 99 of the Federal Rules of Civil Procedure require"),
                         [("Federal Rules of Civil Procedure 12(b)(6)", True),
                          ("Federal Rules of Civil Procedure 99", False)])
        self.assertEqual(federal_rules.lookup("Fed. R. Civ. P. 56(a).").cite, "Fed. R. Civ. P. 56(a)")
        for text in ("FRCP12", "FRCP 12-15", "Rule 7 of the Local Rules", "Rule 12, the Federal Rules of Evidence"):
            self.assertEqual(found(text), [], text)

    def test_offsets_are_in_order_and_point_at_each_rule(self):
        text = "Rule 8 of the Federal Rules of Civil Procedure; FRE 403, 99."
        self.assertEqual([text[at:at + 3] for at, _ in federal_rules.scan(text)], ["8 o", "FRE", "99."])

    def test_moved_hearsay_exceptions_say_so(self):
        for cite in ("FRE 803(24)", "FRE 804(b)(5)"):
            self.assertIn("Transferred to Rule 807", federal_rules.lookup(cite).detail)
        self.assertNotIn("Transferred", federal_rules.lookup("FRE 803(23)").detail)

    def test_long_input_is_linear(self):
        for text in ("Fed." + " " * 200000, "FRCP 8" + ", 8" * 50000 + " x", "FRCP 12" + "(a" * 50000,
                     "Rule 1, " * 20000, "FRCP 1" + " (a)" * 50000):
            start = time.perf_counter()
            found(text)
            self.assertLess(time.perf_counter() - start, 5)


if __name__ == "__main__":
    unittest.main()
