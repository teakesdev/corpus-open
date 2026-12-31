"""matterkit/replycheck.py: the quotations in a finished answer of the assistant, checked against the
case's own documents and put into a shape the page can draw. Invented data only.
Run: python3 -m unittest tests.test_replycheck
"""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_quotecheck import Base  # noqa: E402  (the case with a docket that the checker's tests use)
from webui_helpers import tree_snapshot  # noqa: E402
from matterkit import quotecheck, replycheck  # noqa: E402

EXACT = 'He "never saw the warrant before the arrest" (Doc. 16 at 2). '
INVENTED = 'He "forged the warrant himself" (Doc. 16 at 2). '
WRONG_PAGE = 'He "never saw the warrant before the arrest" (Doc. 16 at 1). '
NO_CITE = 'Someone said "nobody knows where this came from at all". '


class TestReplyCheck(Base):
    """How it could fail: a made-up quotation is called fine; a problem is buried under the ones that
    merely could not be checked, or cut off without saying so; the counts stop at what is listed;
    half a character breaks the reply that carries it; checking writes to the case."""

    def check(self, text):
        return replycheck.check(self.case, text)

    def test_an_exact_quotation(self):
        self.assertEqual(self.check(EXACT), {"state": "ok", "exact": 1, "problems": 0, "unchecked": 0,
                                             "items": [], "more": 0, "cut": False})

    def test_a_quotation_that_is_not_in_the_document(self):
        got = self.check(INVENTED)
        self.assertEqual((got["state"], got["exact"], got["problems"], got["unchecked"]), ("problems", 0, 1, 0))
        self.assertEqual(got["items"], [{"verdict": "not found", "quote": "forged the warrant himself",
                                         "cite": "Doc. 16 at 2", "found_on": "", "note": ""}])

    def test_a_quotation_on_the_wrong_page(self):
        got = self.check(WRONG_PAGE)
        self.assertEqual(got["state"], "problems")
        item, = got["items"]
        self.assertEqual((item["verdict"], item["found_on"], item["cite"]), ("wrong page", "p. 2", "Doc. 16 at 1"))

    def test_a_quotation_that_names_no_document(self):
        got = self.check(NO_CITE)
        self.assertEqual((got["state"], got["unchecked"], got["problems"]), ("unchecked", 1, 0))
        item, = got["items"]
        self.assertEqual((item["verdict"], item["cite"], item["note"]), ("can't check", "", "no cite in the sentence"))

    def test_a_reply_with_no_quotations(self):
        self.assertEqual(self.check("The motion is set for hearing."),
                         {"state": "none", "exact": 0, "problems": 0, "unchecked": 0, "items": [], "more": 0,
                          "cut": False})

    def test_counts_and_problems_come_before_what_could_not_be_checked(self):
        got = self.check(NO_CITE + INVENTED + EXACT + WRONG_PAGE)
        self.assertEqual((got["state"], got["exact"], got["problems"], got["unchecked"], got["more"]),
                         ("problems", 1, 2, 1, 0))
        self.assertEqual([i["verdict"] for i in got["items"]], ["not found", "wrong page", "can't check"])

    def test_a_list_item_does_not_borrow_the_document_named_in_the_item_before(self):
        """An assistant answers in lists. The checker reads a paragraph at a time and gives a
        quotation with no document the one named just before it, so without this the neighbor's
        words below are called missing from a document nobody said they were in."""
        bare = 'A neighbor said "nobody was home that night".'
        for mark in ("- ", "* ", "+ ", "1. ", "2) ", "  - "):
            with self.subTest(mark=mark):
                got = self.check(f"Three things:\n{mark}{EXACT}\n{mark}{bare}\n{mark}{INVENTED}")
                self.assertEqual((got["state"], got["exact"], got["problems"], got["unchecked"]), ("problems", 1, 1, 1))
                self.assertEqual([(i["verdict"], i["quote"], i["cite"]) for i in got["items"]],
                                 [("not found", "forged the warrant himself", "Doc. 16 at 2"),
                                  ("can't check", "nobody was home that night", "")])

    def test_a_list_item_keeps_the_document_named_on_its_own_next_line(self):
        got = self.check('- He "never saw the warrant before the arrest"\n  (Doc. 16 at 2).\n- Nothing else.')
        self.assertEqual((got["state"], got["exact"]), ("ok", 1))

    def test_the_list_is_cut_and_says_how_much_was_left_out(self):
        with mock.patch.object(replycheck, "MAX_ITEMS", 2):
            got = self.check(NO_CITE + INVENTED + EXACT + WRONG_PAGE + NO_CITE)
        self.assertEqual([i["verdict"] for i in got["items"]], ["not found", "wrong page"])
        self.assertEqual((got["more"], got["exact"], got["problems"], got["unchecked"]), (2, 1, 2, 2))

    def test_long_words_are_cut(self):
        with mock.patch.multiple(replycheck, QUOTE_KEEP=6, CITE_KEEP=3, NOTE_KEEP=5):
            got = self.check(NO_CITE + INVENTED)
        first, second = got["items"]
        self.assertEqual((first["quote"], first["cite"]), ("forged", "Doc"))
        self.assertEqual(second["note"], "no ci")

    def test_only_the_first_part_of_a_long_reply_is_checked(self):
        with mock.patch.object(replycheck, "MAX_CHECKED", len(EXACT)):
            got = self.check(EXACT + INVENTED)
            whole = self.check(EXACT)
        self.assertEqual((got["state"], got["exact"], got["problems"], got["cut"]), ("ok", 1, 0, True))
        self.assertFalse(whole["cut"])

    def test_half_a_character_in_the_reply(self):
        got = self.check('He "forged \udfff the warrant himself" (Doc. 16 at 2).')
        self.assertEqual(got["problems"], 1)
        json.dumps(got, ensure_ascii=False).encode("utf-8")

    def test_half_a_character_in_what_the_checker_says(self):
        bad = quotecheck.Result(quotecheck.NOT_FOUND, "q\udfff", "c\udfff", "f\udfff", "", "n\udfff")
        with mock.patch.object(quotecheck, "check_text", return_value=[bad]):
            got = self.check("x")
        self.assertEqual(got["items"], [{"verdict": "not found", "quote": "q?", "cite": "c?", "found_on": "f?",
                                         "note": "n?"}])

    def test_the_case_is_not_written_to(self):
        before = tree_snapshot(self.case)
        self.check(NO_CITE + INVENTED + EXACT + WRONG_PAGE + 'A "scan says so" (Doc. 19 at 1). See Doc. 16 at 40.')
        self.assertEqual(tree_snapshot(self.case), before)


if __name__ == "__main__":
    unittest.main()
