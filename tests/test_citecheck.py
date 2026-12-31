"""matterkit/citecheck.py: the citation check, which used to live in the Hermes plugin
(hermes_plugin/guard.py) where nothing but Hermes could reach it.

The plugin's own tests (test_hermes_plugin.py and the rest) are the proof that the move changed
nothing for Hermes. These check what the move was for: the kit can check cites with no plugin
loaded, in words that fit a person who is not in Hermes, and the plugin holds no second copy.
CourtListener and Corpus answers are synthetic. No test reaches the network.
Run: python3 -m unittest tests.test_citecheck
"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from test_hermes_plugin import REPLY, TOKEN, cl_answer, clc, corpus, fake_rpc, guard, no_network, PKG  # noqa: E402
from webui_helpers import tree_snapshot  # noqa: E402
from matterkit import caselaw, cases, citecheck, citelookup, consent, statutelookup, store  # noqa: E402
from matterkit.adapters import corpus_search, courtlistener_citations  # noqa: E402

ONE_CASE = "See Doe v. Roe Corp., 501 U.S. 1001 (1991)."
HERMES_WORDS = ("Hermes", "/matter", "matter.py", "plugin", "guard")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(os.path.realpath(self._tmp.name), "matter")
        with redirect_stdout(io.StringIO()):
            cases.init(self.dir)
        env = {k: v for k, v in os.environ.items() if k not in ("COURTLISTENER_TOKEN", "CORPUS_API_KEY")}
        env["MATTER_KIT_CONFIG"] = os.path.join(self._tmp.name, "config", "matter-kit")
        self.posted = []

        def post(url, data, token, timeout=None):
            self.posted.append((url, data, token))
            return cl_answer(data["text"])

        # The plugin's package holds its own copy of each adapter module, so those are shut too: a
        # check made through the plugin with a key must fail here, not reach CourtListener.
        for p in (mock.patch("urllib.request.urlopen", no_network),
                  mock.patch.object(corpus_search.CorpusSearchAdapter, "_rpc", fake_rpc),
                  mock.patch.object(courtlistener_citations, "post_form", post),
                  mock.patch.object(corpus.CorpusSearchAdapter, "_rpc", no_network),
                  mock.patch.object(clc, "post_form", no_network),
                  mock.patch.dict(os.environ, env, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def outcomes(self, check):
        return [(r.kind, r.cite, r.outcome) for r in check.rows]


class TestWithoutThePlugin(Base):
    """How it could fail: the moved code still reaches for the plugin's package, so it works under
    Hermes and nowhere else; or it answers differently from the plugin for the same text."""

    def test_cases_and_laws_are_looked_up(self):
        check = citecheck.check_text(REPLY, matter_dir=self.dir, caller_id="web-ui", courtlistener_token=TOKEN)
        self.assertEqual(self.outcomes(check), [
            ("case", "Smith v. Jones, 123 F.4th 456", citelookup.FOUND),
            ("case", "Doe v. Roe Corp., 501 U.S. 1001", citelookup.NOT_FOUND),
            ("statute", "Miss. Code Ann. § 89-7-27", citecheck.IN_CORPUS),
            ("statute", "Miss. Code Ann. § 89-8-99", citecheck.NOT_MATCHED)])
        self.assertEqual(check.sent, {"courtlistener": 1, "corpus": 2})
        self.assertEqual([token for _url, _data, token in self.posted], [TOKEN])
        self.assertEqual(check.notes, [])
        self.assertEqual([r.cite for r in check.problems],
                         ["Doe v. Roe Corp., 501 U.S. 1001", "Miss. Code Ann. § 89-8-99"])

    def test_the_plugin_answers_the_same_and_holds_no_second_copy(self):
        ours = citecheck.check_text(ONE_CASE, matter_dir=self.dir, courtlistener_token=None)
        theirs = guard.check_text(ONE_CASE, matter_dir=self.dir, courtlistener_token=None)
        self.assertEqual(self.outcomes(ours), self.outcomes(theirs))
        self.assertEqual(self.outcomes(ours), [("case", "Doe v. Roe Corp., 501 U.S. 1001", citelookup.NOT_LOOKED_UP)])
        moved = sys.modules[PKG + ".matterkit.citecheck"]
        self.assertIsInstance(theirs, moved.Check)
        self.assertIs(guard.render, moved.render)
        with open(os.path.join(os.path.dirname(HERE), "hermes_plugin", "guard.py"), encoding="utf-8") as f:
            source = f.read()
        for gone in ("def _check_text", "def render", "def match_statute", "class Check"):
            self.assertNotIn(gone, source)

    def test_a_block_can_be_written_from_the_kits_check(self):
        block = citecheck.render(citecheck.check_text(REPLY, matter_dir=self.dir, courtlistener_token=TOKEN))
        self.assertIn("**Citation check: 2 flagged · 2 matched**", block)
        self.assertIn("NOT FOUND", block)


class TestWords(Base):
    """How it could fail: a person in the browser is told to type a Hermes command, or to put a key
    in Hermes's settings; or the plugin's own words changed in the move."""

    def assert_plain(self, text):
        for word in HERMES_WORDS:
            self.assertNotIn(word, text)

    def test_every_reason_in_the_kits_own_words(self):
        off = consent.ConsentError("lookups were turned off for this case by a person")
        want = {
            ("case", "local", None): "Citations to cases were not looked up: lookups are switched off here.",
            ("statute", "local", None): "Citations to laws were not looked up: lookups are switched off here.",
            ("case", "no_folder", None): "Citations to cases were not looked up: there is no case folder.",
            ("case", "no_key", None): ("Citations to cases were not looked up: there is no CourtListener key "
                                       "yet. The key is free: add one under Case law lookups."),
            ("case", "refused", off): ("Citations to cases were not looked up: this check was turned off for "
                                       "this case. It can be turned back on under Case law lookups."),
            ("statute", "refused", off): ("Citations to laws were not looked up: this check was turned off "
                                          "for this case."),
            ("case", "refused", consent.ConsentError("daily budget of 10 used up")):
                ("Citations to cases were not looked up: today's limit for this case is used up. The count "
                 "starts over each day."),
            ("statute", "refused", consent.ConsentError("grant expired 2026-01-01")):
                "Citations to laws were not looked up: the permission for this case has run out.",
            ("case", "refused", consent.ConsentError("no valid grant for courtlistener")):
                "Citations to cases were not looked up: this check is not turned on for this case.",
            ("case", "refused", consent.ConsentError("something new")):
                "Citations to cases were not looked up: something new",
            ("case", "failed", OSError("the line dropped\nand more")):
                "Citations to cases were not looked up: the line dropped",
            ("statute", "failed", OSError("the line dropped")): "Citations to laws were not looked up: the line dropped",
        }
        for (kind, reason, error), words in want.items():
            with self.subTest(kind=kind, reason=reason, error=error):
                self.assertEqual(citecheck.explain(kind, reason, error), words)
                self.assert_plain(words)
        quota = RuntimeError("Monthly quota exceeded. Send it as `Authorization: Bearer <key>`")
        self.assertEqual(citecheck.explain("statute", "failed", quota, has_key=False),
                         "Citations to laws were not looked up: this month's free Corpus lookups from your "
                         "network are used up. They start over next month.")
        self.assertEqual(citecheck.explain("statute", "failed", quota, has_key=True),
                         "Citations to laws were not looked up: the lookups allowed on your Corpus key are "
                         "used up for now.")

    def test_no_key(self):
        check = citecheck.check_text(ONE_CASE, matter_dir=self.dir, courtlistener_token=None)
        self.assertEqual(check.notes, [citecheck.explain("case", "no_key")])
        self.assertEqual(self.posted, [])
        theirs = guard.check_text(ONE_CASE, matter_dir=self.dir, courtlistener_token=None)
        self.assertEqual(theirs.notes, [guard.NO_KEY])  # the plugin still says where Hermes keeps a key
        self.assertIn("Hermes's settings", guard.NO_KEY)

    def test_turned_off_for_the_case(self):
        caselaw.turn_off(self.dir)
        caselaw.decline(self.dir, statutelookup.PROVIDER)
        check = citecheck.check_text(REPLY, matter_dir=self.dir, courtlistener_token=TOKEN)
        self.assertEqual(check.notes, [
            "Citations to cases were not looked up: this check was turned off for this case. It can be "
            "turned back on under Case law lookups.",
            "Citations to laws were not looked up: this check was turned off for this case."])
        self.assertEqual({r.outcome for r in check.rows}, {citelookup.NOT_LOOKED_UP})
        self.assertEqual((self.posted, check.sent), ([], {}))
        self.assertFalse(os.path.exists(consent.egress_path(self.dir)))

    def test_lookups_off_and_no_case_folder(self):
        off = citecheck.check_text(REPLY, matter_dir=self.dir, lookup=False)
        self.assertEqual(off.notes, [citecheck.explain("case", "local"), citecheck.explain("statute", "local")])
        nowhere = citecheck.check_text(REPLY)
        self.assertEqual(nowhere.notes, [citecheck.explain("case", "no_folder"),
                                         citecheck.explain("statute", "no_folder")])
        self.assertEqual(len(nowhere.rows), 4)
        self.assertEqual(self.posted, [])

    def test_a_host_brings_its_own_words(self):
        said = []

        def explain(kind, reason, error=None, has_key=False):
            said.append((kind, reason))
            return f"{kind}: {reason}"

        check = citecheck.check_text(REPLY, matter_dir=self.dir, lookup=False, explain=explain)
        self.assertEqual((check.notes, said), (["case: local", "statute: local"], [("case", "local"), ("statute", "local")]))


class TestStopped(Base):
    """How it could fail: a person turns the assistant off while an answer's citations are being
    looked up, and the ones not yet sent still go out."""

    def test_nothing_is_sent_once_stopped(self):
        check = citecheck.check_text(REPLY, matter_dir=self.dir, courtlistener_token=TOKEN, halt=lambda: True)
        self.assertEqual((self.posted, check.sent), ([], {}))
        self.assertEqual({r.outcome for r in check.rows}, {citelookup.NOT_LOOKED_UP})
        self.assertEqual(check.notes, ["Citations to cases were not looked up: the check was stopped first.",
                                       "Citations to laws were not looked up: the check was stopped first."])
        self.assertFalse(os.path.exists(consent.egress_path(self.dir)))

    def test_a_stop_between_two_lookups_is_heeded(self):
        searched = []

        def rpc(adapter, payload):
            if payload["method"] != "initialize":
                searched.append(payload["params"]["arguments"]["query"])
            return fake_rpc(adapter, payload)

        with mock.patch.object(corpus_search.CorpusSearchAdapter, "_rpc", rpc):
            check = citecheck.check_text(REPLY, matter_dir=self.dir, courtlistener_token=TOKEN,
                                         halt=lambda: bool(searched))
        self.assertEqual(searched, ["Miss. Code Ann. § 89-7-27"])
        self.assertEqual(check.sent, {"courtlistener": 1, "corpus": 1})
        self.assertEqual([(r.cite, r.outcome) for r in check.rows if r.kind == "statute"],
                         [("Miss. Code Ann. § 89-7-27", citecheck.IN_CORPUS),
                          ("Miss. Code Ann. § 89-8-99", citelookup.NOT_LOOKED_UP)])
        self.assertEqual(check.notes, ["Citations to laws were not looked up: the check was stopped first."])

    def test_the_plugin_has_words_for_it_too(self):
        check = guard.check_text(ONE_CASE, matter_dir=self.dir, courtlistener_token=TOKEN, halt=lambda: True)
        self.assertEqual(check.notes, ["Case cites were not looked up: the check was stopped first."])


class TestReadOnly(Base):
    """How it could fail: a check made from the browser opens the case's store the way the plugin
    does, which creates and migrates it."""

    TEXT = ONE_CASE + " Rule 12(b)(6) of the Federal Rules of Civil Procedure applies."

    def test_a_read_only_store_leaves_the_case_as_it_was(self):
        before = tree_snapshot(self.dir)
        check = citecheck.check_text(self.TEXT, matter_dir=self.dir, lookup=False, connect=store.connect_readonly)
        self.assertEqual([(r.kind, r.cite) for r in check.rows],
                         [("case", "Doe v. Roe Corp., 501 U.S. 1001"), ("rule", "Federal Rules of Civil Procedure 12(b)(6)")])
        self.assertEqual(tree_snapshot(self.dir), before)

    def test_a_folder_that_is_no_case_is_not_made_into_one(self):
        empty = os.path.join(self._tmp.name, "empty")
        os.makedirs(empty)
        check = citecheck.check_text(self.TEXT, matter_dir=empty, lookup=False, connect=store.connect_readonly)
        self.assertTrue(check.rows)
        self.assertEqual(os.listdir(empty), [])


if __name__ == "__main__":
    unittest.main()
