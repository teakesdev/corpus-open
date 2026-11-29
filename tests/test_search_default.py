"""Case law search on by default for every case folder (2026-11-25), as the two cite checks are.

What could go wrong, and so what these tests pin:

- A case nobody has chosen for reports search off or refuses a search: a new case, a case made
  before this change with no consent.json at all, or a new subcase.
- The search default lets more than search words leave: passage or document text, or another host.
- On by default overrides a person's off: `courtlistener off` does not stick for search, or a case
  a person turned off with an older kit (whose off could only record case cites) comes back on.
- Something turns search off that no person chose: declining case cites alone, the first-run
  questions, or `consent activate --scope search` narrowing the grant to the person who typed it.
- A search stops being logged hash-only, or a saved search starts sending again.

Synthetic data only; no request leaves the machine (the transport is faked).
Run: python3 -m unittest tests.test_search_default -v
"""
import argparse
import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import matter  # noqa: E402
from matterkit import caselaw, cases, citelookup, consent, credentials, statutelookup, subcase  # noqa: E402
from test_easy_caselaw import KEY, IsolatedConfig  # noqa: E402

SEARCH = (caselaw.SEARCH_PROVIDER, caselaw.SEARCH_HOST)
HIT = {"cluster_id": 1, "caseName": "Example v. Sample", "citation": ["1 U.S. 1"],
       "absolute_url": "/opinion/1/example/", "dateFiled": "2001-01-01"}


def records(matter_dir, provider):
    return [g for g in consent.load_grants(matter_dir) if g.get("provider") == provider]


def fake_search(matter_dir, query="docket control", results=(HIT,)):
    from matterkit.adapters import courtlistener as cl
    with mock.patch.object(cl, "get_json", return_value={"results": list(results)}) as g:
        rows = caselaw.search(matter_dir, "agent", query, limit=3)
    return rows, g.call_count


class TestNeverChosen(IsolatedConfig):
    def test_a_new_case_has_search_on_by_default(self):
        new = os.path.join(self._tmp.name, "new case")
        cases.init(new)
        self.assertEqual(caselaw.check_label(new, caselaw.SEARCH_PROVIDER), "default")
        self.assertTrue(caselaw.search_on(new))
        [g] = records(new, caselaw.SEARCH_PROVIDER)
        self.assertEqual((g["kind"], g["endpoints"], g["payload_types"], g["daily_budget"], g["authorized_callers"]),
                         ("default", [caselaw.SEARCH_HOST], ["query_text"], 500, ["*"]))
        self.assertIn("Case law search: on (the default)", caselaw.describe(new))
        self.assertTrue(caselaw.state(new)["on"])
        self.assertFalse(os.path.exists(consent.egress_path(new)))  # nothing was sent, so no log line

    def test_an_older_case_with_no_consent_file_reports_search_on_and_writes_nothing(self):
        self.assertFalse(os.path.exists(consent.consent_path(self.dir)))
        self.assertEqual(caselaw.check_state(self.dir, caselaw.SEARCH_PROVIDER), "default")
        self.assertTrue(caselaw.search_on(self.dir))
        self.assertIn("Case law search: on (the default)", caselaw.describe(self.dir))
        self.assertFalse(os.path.exists(consent.consent_path(self.dir)))  # status reads, never writes

    def test_a_new_subcase_has_search_on_by_default(self):
        parent = os.path.join(self._tmp.name, "parent")
        cases.init(parent)
        sub = subcase.init(parent, "sub-one", "Sub one", "ty", cases.FOLDERS)
        self.assertEqual(caselaw.check_label(sub, caselaw.SEARCH_PROVIDER), "default")
        self.assertEqual({g["provider"] for g in consent.load_grants(sub)}, set(consent.CASE_DEFAULTS))

    def test_the_first_search_writes_the_default_once_and_logs_the_query_hash_only(self):
        credentials.save_courtlistener_token(KEY)
        query = "retaliation after a records request"
        rows, sent = fake_search(self.dir, query)
        self.assertEqual((sent, [r.name for r in rows]), (1, ["Example v. Sample"]))
        self.assertEqual([g["kind"] for g in records(self.dir, caselaw.SEARCH_PROVIDER)], ["default"])
        lines = [json.loads(x) for x in self.egress_lines()]
        self.assertEqual([(x.get("event"), x.get("grant_provider")) for x in lines if x.get("event")],
                         [("case-default-written", caselaw.SEARCH_PROVIDER)])
        [req] = [x for x in lines if not x.get("event")]
        self.assertEqual((req["provider"], req["payload_type"], req["sha256"]),
                         (caselaw.SEARCH_PROVIDER, "query_text", hashlib.sha256(query.encode()).hexdigest()))
        with open(consent.egress_path(self.dir)) as f:
            self.assertNotIn("records request", f.read())
        again, sent = fake_search(self.dir, query)  # saved in the case: nothing sent, nothing written
        self.assertEqual((sent, again[0].provenance.get("saved")), (0, True))
        self.assertEqual(len(self.egress_lines()), len(lines))

    def test_the_cli_search_path_writes_the_default_too(self):
        from matterkit import search as S
        from matterkit.adapters import courtlistener as cl
        credentials.save_courtlistener_token(KEY)
        with mock.patch.object(cl, "get_json", return_value={"results": [HIT]}) as g:
            S.manual_search(self.dir, "ty", "docket control", limit=3, auth_mode="auto")
        self.assertEqual(g.call_count, 1)
        self.assertEqual([g["kind"] for g in records(self.dir, caselaw.SEARCH_PROVIDER)], ["default"])


class TestDefaultScope(IsolatedConfig):
    def setUp(self):
        super().setUp()
        cases.init(self.dir)

    def test_the_default_covers_search_words_to_courtlistener_and_nothing_more(self):
        for caller in ("agent", "hermes", "someone"):
            consent.authorize(self.dir, *SEARCH, "query_text", caller)
        for payload in ("passage_text", "document_text"):
            with self.subTest(payload=payload), self.assertRaises(consent.ConsentError):
                consent.authorize(self.dir, *SEARCH, payload, "agent")
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, caselaw.SEARCH_PROVIDER, "evil.example", "query_text", "agent")
        with self.assertRaises(consent.ConsentError):  # Corpus free-text search is not a default
            consent.authorize(self.dir, "corpus-search", "corpuslaw.us", "query_text", "agent")

    def test_a_forged_wider_default_is_refused(self):
        # Written by hand (as a compromised agent could): a "default" for search carrying documents.
        consent.save_grants(self.dir, [{"provider": caselaw.SEARCH_PROVIDER, "endpoints": [caselaw.SEARCH_HOST],
                                        "payload_types": ["document_text"], "kind": "default",
                                        "authorized_callers": ["*"], "created_by": "matter-kit default"}])
        with self.assertRaises(consent.ConsentError):
            consent.authorize(self.dir, *SEARCH, "document_text", "agent")


class TestOffAndLegacyOff(IsolatedConfig):
    def test_courtlistener_off_keeps_search_off_until_a_person_turns_it_on(self):
        cases.init(self.dir)
        credentials.save_courtlistener_token(KEY)
        caselaw.turn_off(self.dir)
        self.assertEqual(caselaw.check_state(self.dir, caselaw.SEARCH_PROVIDER), "declined")
        self.assertFalse(caselaw.search_on(self.dir))
        cases.init(self.dir)
        self.assertEqual(consent.ensure_defaults(self.dir), [])
        with self.assertRaises(consent.ConsentError):
            fake_search(self.dir)
        self.assertIn("Case law search: turned off for this case by a person", caselaw.describe(self.dir))
        caselaw.turn_on(self.dir, "ty", "tty")
        self.assertEqual(caselaw.check_label(self.dir, caselaw.SEARCH_PROVIDER), "on")

    def test_turning_case_cites_off_alone_leaves_search_on(self):
        caselaw.decline(self.dir, citelookup.PROVIDER)
        self.assertEqual(caselaw.check_state(self.dir, caselaw.SEARCH_PROVIDER), "default")
        consent.ensure_defaults(self.dir)
        self.assertEqual(caselaw.check_label(self.dir, caselaw.SEARCH_PROVIDER), "default")

    def write_old_file(self, grants):
        """consent.json as a kit from before this change wrote it: no version."""
        with open(consent.consent_path(self.dir), "w") as f:
            json.dump({"grants": grants}, f)

    def test_an_off_from_an_older_kit_keeps_search_off(self):
        # The older `courtlistener off` turned search and case cites off together, but could record
        # only the case cites: search had no default to keep off.
        self.write_old_file([{"provider": citelookup.PROVIDER, "kind": "declined", "created_by": "ty",
                              "created_at": "2026-11-12T10:00:00+00:00", "activated_via": "cli"}])
        self.assertEqual(caselaw.check_state(self.dir, caselaw.SEARCH_PROVIDER), "declined")
        self.assertFalse(caselaw.search_on(self.dir))
        written = consent.ensure_defaults(self.dir)
        self.assertEqual([g["provider"] for g in written], [statutelookup.PROVIDER])
        with open(consent.consent_path(self.dir)) as f:
            data = json.load(f)
        self.assertEqual(data["version"], consent.FILE_VERSION)  # the carried-over off is now on disk
        self.assertEqual([g["kind"] for g in data["grants"] if g["provider"] == caselaw.SEARCH_PROVIDER], ["declined"])
        caselaw.turn_on(self.dir, "ty", "tty")
        self.assertTrue(caselaw.search_on(self.dir))

    def test_an_older_file_with_no_off_gets_search_on(self):
        cases.init(self.dir)
        old = [g for g in consent.load_grants(self.dir) if g["provider"] != caselaw.SEARCH_PROVIDER]
        self.write_old_file(old)
        self.assertEqual(caselaw.check_state(self.dir, caselaw.SEARCH_PROVIDER), "default")

    def test_first_run_asks_only_for_the_key(self):
        cases.init(self.dir)
        asked = []
        with redirect_stdout(io.StringIO()) as out:
            caselaw.first_run(ask_key=lambda: asked.append("key") or "", say=print)
        self.assertEqual(asked, ["key"])
        self.assertNotIn("[y/N]", out.getvalue())
        self.assertIn("Case law search", out.getvalue())
        self.assertTrue(caselaw.search_on(self.dir))

    def test_consent_activate_for_search_opens_it_to_every_caller(self):
        # A person turning search back on by scope must not narrow it to themselves.
        cases.init(self.dir)
        args = argparse.Namespace(sub="activate", case_dir=self.dir, scope="search", issuer="ty", caller=None,
                                  as_user="ty")
        with mock.patch.object(consent, "confirm_on_tty"), redirect_stdout(io.StringIO()):
            matter.cmd_consent(args)
        [g] = records(self.dir, caselaw.SEARCH_PROVIDER)
        self.assertEqual((g["kind"], g["authorized_callers"]), ("human", ["*"]))
        self.assertTrue(caselaw.search_on(self.dir))


if __name__ == "__main__":
    unittest.main()
