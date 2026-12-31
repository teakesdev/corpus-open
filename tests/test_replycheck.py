"""matterkit/replycheck.py: the quotations in a finished answer of the assistant, checked against the
case's own documents, and its citations looked up, each put into a shape the page can draw. Invented
data only. No test reaches the network.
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
from test_citecheck import Base as LookupBase  # noqa: E402  (a fresh case with the network kept out)
from test_hermes_plugin import REPLY, TOKEN, cl_answer, fake_rpc  # noqa: E402
from webui_helpers import tree_snapshot  # noqa: E402
from matterkit import caselaw, citecheck, citelookup, consent, quotecheck, replycheck, statutelookup, store  # noqa: E402
from matterkit.adapters import corpus_search, courtlistener_citations  # noqa: E402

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


SMITH, DOE = "Smith v. Jones, 123 F.4th 456", "Doe v. Roe Corp., 501 U.S. 1001"
HELD, MISSED = "Miss. Code Ann. § 89-7-27", "Miss. Code Ann. § 89-8-99"
RULE = "Rule 12(b)(6) of the Federal Rules of Civil Procedure applies."


class TestCitesInAReply(LookupBase):
    """How it could fail: something is sent for an answer that cites nothing to look up, or against a
    person's "off"; an answer changes the case's documents or store; a source's words or link reach
    the page unbounded, or a link leads somewhere else; a citation nobody looked up is counted as
    found; a problem is pushed off the end of the list without being counted."""

    def setUp(self):
        super().setUp()
        os.environ["COURTLISTENER_TOKEN"] = TOKEN  # LookupBase restores the environment
        self.asked = []  # queries that left for Corpus

        def rpc(adapter, payload):
            if payload["method"] != "initialize":
                self.asked.append(payload["params"]["arguments"]["query"])
            return fake_rpc(adapter, payload)

        patcher = mock.patch.object(corpus_search.CorpusSearchAdapter, "_rpc", rpc)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cites(self, text):
        return replycheck.cites(self.dir, text)

    def assert_nothing_sent(self):
        self.assertEqual((self.posted, self.asked), ([], []))

    def listed(self, got):
        return [(i["group"], i["kind"], i["cite"]) for i in got["items"]]

    def stubbed(self, rows, notes=()):
        check = citecheck.Check(rows=list(rows), notes=list(notes))
        return mock.patch.object(citecheck, "check_text", return_value=check)

    def test_cases_and_laws_are_looked_up(self):
        got = self.cites(REPLY)
        self.assertEqual((got["state"], got["found"], got["problems"], got["unlooked"], got["more"], got["cut"]),
                         ("problems", 2, 2, 0, 0, False))
        self.assertEqual(self.listed(got), [("problem", "case", DOE), ("problem", "statute", MISSED),
                                            ("found", "statute", HELD), ("found", "case", SMITH)])
        self.assertEqual(set(got["items"][0]), {"group", "kind", "cite", "outcome", "detail", "case_file", "url"})
        self.assertEqual(got["items"][0]["outcome"], citelookup.NOT_FOUND)
        self.assertTrue(got["items"][3]["url"].startswith("https://www.courtlistener.com/opinion/9001/"))
        self.assertTrue(got["items"][2]["url"].startswith("https://corpuslaw.us/"), got["items"][2])
        self.assertEqual((got["notes"], got["sent"]), ([], {"courtlistener": 1, "corpus": 2}))

    def test_an_answer_with_no_citations_sends_and_changes_nothing(self):
        before = tree_snapshot(self.dir)
        self.assertEqual(self.cites("The motion is set for hearing."),
                         {"state": "none", "found": 0, "problems": 0, "unlooked": 0, "items": [], "more": 0,
                          "notes": [], "sent": {"courtlistener": 0, "corpus": 0}, "cut": False})
        self.assert_nothing_sent()
        self.assertEqual(tree_snapshot(self.dir), before)

    def test_a_federal_rule_needs_no_lookup(self):
        before = tree_snapshot(self.dir)
        got = self.cites(RULE)
        self.assertEqual((got["state"], got["found"], got["sent"]), ("ok", 1, {"courtlistener": 0, "corpus": 0}))
        self.assert_nothing_sent()
        self.assertEqual(tree_snapshot(self.dir), before)

    def test_a_lookup_told_to_stop_sends_nothing_more(self):
        """The assistant was turned off, or gave up waiting, while this ran."""
        got = replycheck.cites(self.dir, REPLY, stopped=lambda: True)
        self.assertEqual((got["state"], got["unlooked"], got["sent"]), ("unlooked", 4, {"courtlistener": 0, "corpus": 0}))
        self.assert_nothing_sent()
        got = replycheck.cites(self.dir, REPLY, stopped=lambda: bool(self.asked))  # between two lookups
        self.assertEqual((len(self.posted), self.asked), (1, [HELD]))
        self.assertEqual(got["sent"], {"courtlistener": 1, "corpus": 1})

    def test_turned_off_for_the_case(self):
        caselaw.turn_off(self.dir)
        caselaw.decline(self.dir, statutelookup.PROVIDER)
        got = self.cites(REPLY)
        self.assertEqual((got["state"], got["unlooked"], got["found"]), ("unlooked", 4, 0))
        self.assertEqual([i["group"] for i in got["items"]], ["unlooked"] * 4)
        self.assertEqual(got["notes"], [
            "Citations to cases were not looked up: this check was turned off for this case. It can be "
            "turned back on under Case law lookups.",
            "Citations to laws were not looked up: this check was turned off for this case."])
        self.assert_nothing_sent()
        self.assertFalse(os.path.exists(consent.egress_path(self.dir)))
        self.assertEqual({g["kind"] for g in consent.load_grants(self.dir)}, {consent.DECLINED})

    def test_with_no_key_cases_wait_and_laws_are_looked_up(self):
        del os.environ["COURTLISTENER_TOKEN"]
        got = self.cites(REPLY)
        self.assertEqual(got["notes"], [citecheck.explain("case", "no_key")])
        self.assertEqual((got["unlooked"], got["found"], got["problems"]), (2, 1, 1))
        self.assertEqual((self.posted, got["sent"]), ([], {"courtlistener": 0, "corpus": 2}))

    def test_a_case_nobody_chose_for_gets_the_two_cite_check_defaults_only(self):
        if os.path.exists(consent.consent_path(self.dir)):
            os.remove(consent.consent_path(self.dir))
        self.cites(REPLY)
        grants = consent.load_grants(self.dir)
        self.assertEqual(sorted(g["provider"] for g in grants),
                         sorted([citelookup.PROVIDER, statutelookup.PROVIDER]))
        self.assertEqual({g["kind"] for g in grants}, {consent.DEFAULT})

    def test_only_a_link_to_a_known_source_is_kept(self):
        good = ["https://www.courtlistener.com/opinion/1/x/", "https://corpuslaw.us/law/x"]
        bad = ["javascript:alert(1)", "http://www.courtlistener.com/x", "https://example.com/x",
               "https://www.courtlistener.com.example.com/x", "https://corpuslaw.us.example.com/", None]
        rows = [citecheck.Row("case", f"c{n}", citelookup.FOUND, url=url) for n, url in enumerate(good + bad)]
        with self.stubbed(rows):
            got = self.cites("x")
        self.assertEqual([i["url"] for i in got["items"]], good + [""] * len(bad))

    def test_the_list_is_cut_and_says_how_much_was_left_out(self):
        with mock.patch.object(replycheck, "MAX_ITEMS", 2):
            got = self.cites(REPLY)
        self.assertEqual([i["cite"] for i in got["items"]], [DOE, MISSED])
        self.assertEqual((got["more"], got["found"], got["problems"]), (2, 2, 2))

    def test_long_words_are_cut(self):
        rows = [citecheck.Row("case", "c" * 500, "o" * 500, "d" * 900, None, "f" * 900)]
        with self.stubbed(rows, ["n" * 900] + [f"note {n}" for n in range(9)]):
            got = self.cites("x")
        item, = got["items"]
        self.assertEqual([len(item[k]) for k in ("cite", "outcome", "detail", "case_file")], [120, 120, 400, 200])
        self.assertEqual(([len(got["notes"][0]), len(got["notes"])]), [400, 6])
        with mock.patch.multiple(replycheck, DETAIL_KEEP=3, MAX_NOTES=1), self.stubbed(rows, ["abcdef", "g"]):
            got = self.cites("x")
        self.assertEqual((got["items"][0]["detail"], got["notes"]), ("ddd", ["abc"]))

    def test_only_the_first_part_of_a_long_reply_is_looked_at(self):
        first = f"Under {HELD} the landlord files."
        with mock.patch.object(replycheck, "MAX_CHECKED", len(first)):
            got = self.cites(first + f" See also {MISSED}.")
            whole = self.cites(first)
        self.assertEqual(([i["cite"] for i in got["items"]], got["cut"], whole["cut"]), ([HELD], True, False))
        self.assertEqual(len(self.asked), 2)

    def test_half_a_character(self):
        got = self.cites("\udfff " + REPLY + " \udfff")
        self.assertEqual((got["found"], got["problems"]), (2, 2))
        rows = [citecheck.Row("case", "c\udfff", "o\udfff", "d\udfff", None, "f\udfff")]
        with self.stubbed(rows, ["n\udfff"]):
            got = self.cites("x")
        json.dumps(got, ensure_ascii=False).encode("utf-8")
        self.assertEqual((got["items"][0]["cite"], got["notes"]), ("c?", ["n?"]))

    def test_with_lookups_only_the_kits_own_records_change(self):
        with open(os.path.join(self.dir, "memo.txt"), "w", encoding="utf-8") as f:
            f.write("An invented memo.\n")
        before = tree_snapshot(self.dir)
        self.cites(REPLY)
        after = tree_snapshot(self.dir)
        changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
        self.assertTrue(changed)
        self.assertEqual({p.split(os.sep)[0] for p in changed}, {".matter"}, changed)
        self.assertNotIn(os.path.relpath(store.db_path(self.dir), self.dir), changed)

    def test_what_goes_wrong_in_the_check_is_raised(self):
        with mock.patch.object(citecheck, "check_text", side_effect=KeyError("x")), self.assertRaises(KeyError):
            self.cites("x")


if __name__ == "__main__":
    unittest.main()
