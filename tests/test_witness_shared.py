"""Potential witness list: matterkit/witnesses.py, the `matter.py witness` commands and the MCP tools.

Synthetic data only: invented people, a tempdir case, made-up documents. Run:
python3 -m unittest tests.test_witness_shared -v
"""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

from matterkit import facts, ingest, store, witnesses as wi  # noqa: E402

CONTACT = "12 Example Lane, Sampletown; 555-0100"
TABLES = wi.TABLES + (wi.CONTACT_TABLE,)


def run(*args, env=None):
    e = dict(os.environ)
    e.pop("MATTER_AUTHOR", None)
    e.pop("MATTER_DIRECTED_BY", None)
    e.update(env or {})
    return subprocess.run([sys.executable, os.path.join(KIT, "matter.py"), *args], capture_output=True, text=True,
                          env=e, timeout=60)


def snapshot(conn):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mk-witness-")
        self.case = os.path.join(self.tmp, "Sample v. Town")
        os.makedirs(os.path.join(self.case, "Evidence"))
        with open(os.path.join(self.case, "Evidence", "note.txt"), "w") as f:
            f.write("A photo log from the street corner.\n")
        self.conn = store.connect(self.case)
        with contextlib.redirect_stdout(io.StringIO()):
            ingest.ingest_paths(self.conn, self.case, [os.path.join(self.case, "Evidence")])
        self.doc = self.conn.execute("SELECT id FROM documents WHERE rel_path='Evidence/note.txt'").fetchone()[0]
        self.fact = facts.add(self.conn, self.case, "A photo shows a van parked across the street", "ALLEGATION",
                              ["Evidence/note.txt@1"], by="human")["id"]

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def unnamed(self, **kw):
        kw.setdefault("description", "driver of the van across the street; name unknown")
        return wi.add(self.conn, **kw)


class TestAdd(Base):
    def test_unidentified_by_description_with_everything(self):
        w = self.unnamed(role="bystander", knowledge="watched from the van", subjects="what the officers said",
                         when_text="first three days of the month", stance="friendly", supports="¶¶ 12-15; Count I",
                         facts=[self.fact], documents=[(self.doc, "1")], leads=["parking permit list"],
                         contact=CONTACT, by="agent:test-model; directed-by:Pat Example")
        self.assertEqual(w["status"], "unidentified")
        self.assertIsNone(w["name"])
        self.assertTrue(w["display_name"].startswith("Unidentified: driver of the van"))
        self.assertEqual(w["stance"], "friendly")
        self.assertEqual(w["created_by"], "agent:test-model; directed-by:Pat Example")
        self.assertEqual([f["id"] for f in w["links"]["facts"]], [self.fact])
        self.assertEqual(w["links"]["documents"], [{"id": self.doc, "rel_path": "Evidence/note.txt", "locator": "1"}])
        self.assertEqual([lead["text"] for lead in w["leads"]], ["parking permit list"])
        self.assertTrue(w["has_contact"])
        self.assertNotIn(CONTACT, json.dumps(w))  # the entry never carries the details
        self.assertEqual(wi.get_contact(self.conn, w["id"]), CONTACT)
        self.assertEqual(len(w["history"]), 1)
        self.assertEqual((w["history"][0]["from_status"], w["history"][0]["to_status"]), (None, "unidentified"))

    def test_named_defaults_to_identified_and_unknown_stance(self):
        w = wi.add(self.conn, name="Sam Sample")
        self.assertEqual((w["status"], w["stance"]), ("identified", "unknown"))

    def test_refusals_write_nothing(self):
        before = snapshot(self.conn)
        bad = [dict(), dict(name="  ", description=""), dict(description="x", status="contacted"),
               dict(name="A", stance="hostile"), dict(name="A", status="found"), dict(name="A", facts=["a_nope"]),
               dict(name="A", documents=[("d_nope", None)]), dict(name="line\nbreak"), dict(name="A", role="x" * 201),
               dict(name="A", facts="a_x"), dict(name="A", leads="not a list"), dict(name="A", by="")]
        for kw in bad:
            with self.subTest(kw=kw), self.assertRaises(wi.WitnessError):
                wi.add(self.conn, **kw)
        self.assertEqual(snapshot(self.conn), before)

    def test_resolve_source(self):
        self.assertEqual(wi.resolve_source(self.conn, "Evidence/note.txt@p. 1"), (self.doc, "p. 1"))
        with self.assertRaises(wi.WitnessError):
            wi.resolve_source(self.conn, "Evidence/missing.txt@1")


class TestUpdate(Base):
    def test_identify_then_progress_keeps_history(self):
        w = self.unnamed()
        with self.assertRaises(wi.WitnessError):  # cannot be identified without a name
            wi.update(self.conn, w["id"], "human", status="identified")
        w = wi.update(self.conn, w["id"], "human", status="identified", fields={"name": "Sam Sample"}, note="permit list")
        self.assertEqual((w["status"], w["name"]), ("identified", "Sam Sample"))
        for s in ("located", "contacted", "interviewed"):
            w = wi.update(self.conn, w["id"], "human", status=s)
        self.assertEqual([h["to_status"] for h in w["history"]],
                         ["unidentified", "identified", "located", "contacted", "interviewed"])
        named = w["history"][1]
        self.assertEqual(named["note"], "permit list")
        self.assertEqual(named["changes"], [{"field": "name", "from": None, "to": "Sam Sample"}])

    def test_leads_links_and_contact_are_added_and_recorded_without_details(self):
        w = self.unnamed(leads=["permit list"])
        w = wi.update(self.conn, w["id"], "agent:test-model", leads=["permit list", "visitor log"], facts=[self.fact],
                      documents=[{"document_id": self.doc, "locator": "2"}], contact=CONTACT)
        self.assertEqual([lead["text"] for lead in w["leads"]], ["permit list", "visitor log"])
        marks = w["history"][-1]["changes"]
        self.assertIn({"field": "leads", "added": 1}, marks)
        self.assertIn({"field": "links", "added": 2}, marks)
        self.assertIn({"field": "contact", "note": "contact details updated"}, marks)
        raw = self.conn.execute("SELECT changes FROM witness_history").fetchall()
        self.assertFalse(any(CONTACT in r[0] for r in raw))
        w = wi.update(self.conn, w["id"], "human", contact="")
        self.assertFalse(w["has_contact"])
        self.assertIsNone(wi.get_contact(self.conn, w["id"]))

    def test_refusals(self):
        w = self.unnamed()
        before = snapshot(self.conn)
        with self.assertRaises(wi.WitnessError) as e:
            wi.update(self.conn, "w_000000000000", "human", status="located")
        self.assertEqual(e.exception.kind, "not-found")
        for kw in (dict(), dict(status="unidentified"), dict(fields={"description": ""}),
                   dict(fields={"colour": "x"}), dict(status="declined"), dict(facts=["a_nope"])):
            with self.subTest(kw=kw), self.assertRaises(wi.WitnessError):
                wi.update(self.conn, w["id"], "human", **kw)
        self.assertEqual(snapshot(self.conn), before)

    def test_unavailable_needs_no_name(self):
        w = self.unnamed()
        w = wi.update(self.conn, w["id"], "human", status="unavailable", note="no record found")
        self.assertEqual(w["status"], "unavailable")


class TestListAndExport(Base):
    def test_list_filters_and_order(self):
        a = self.unnamed()
        b = wi.add(self.conn, name="Alex Example", stance="adverse")
        c = wi.add(self.conn, name="Casey Example")
        wi.update(self.conn, c["id"], "human", status="interviewed")
        wi.update(self.conn, b["id"], "human", status="declined")
        self.assertEqual([w["id"] for w in wi.list_(self.conn)], [c["id"], a["id"]])
        self.assertEqual([w["id"] for w in wi.list_(self.conn, "all")], [c["id"], a["id"], b["id"]])
        self.assertEqual([w["id"] for w in wi.list_(self.conn, "all", "adverse")], [b["id"]])
        self.assertEqual(wi.counts(self.conn)["open"], 2)
        with self.assertRaises(wi.WitnessError):
            wi.list_(self.conn, "everything")

    def test_disclosure_has_only_names_roles_and_subjects(self):
        wi.add(self.conn, name="Sam Sample", role="bystander", subjects="what the officers said",
               knowledge="PRIVATE-WORKING-NOTE", leads=["PRIVATE-LEAD"], contact=CONTACT, supports="¶ 41",
               stance="friendly", facts=[self.fact], by="agent:test-model")
        self.unnamed(subjects="the note")
        md, warnings = wi.disclosure_markdown(self.conn, case_title="Sample v. Town", today="2000-01-01")
        self.assertIn("1. **Sam Sample**, bystander", md)
        self.assertIn("Subjects of information: what the officers said", md)
        for secret in (CONTACT, "PRIVATE-WORKING-NOTE", "PRIVATE-LEAD", "friendly", "agent:test-model",
                       "Evidence/note.txt", "¶ 41", "Unidentified"):
            self.assertNotIn(secret, md)
        self.assertEqual(warnings, [])
        md, _ = wi.disclosure_markdown(self.conn, include_unidentified=True)
        self.assertIn("Unidentified individual: driver of the van", md)
        md, _ = wi.disclosure_markdown(self.conn, stances=["adverse"])
        self.assertIn("No individuals are listed yet.", md)

    def test_disclosure_warns_on_missing_subjects(self):
        wi.add(self.conn, name="Sam Sample", knowledge="PRIVATE-WORKING-NOTE")
        md, warnings = wi.disclosure_markdown(self.conn)
        self.assertIn("[subjects to be stated]", md)
        self.assertNotIn("PRIVATE-WORKING-NOTE", md)
        self.assertEqual(len(warnings), 1)


class TestLegacyStore(unittest.TestCase):
    """A store made before these tables (user_version 0) still reads, and gains them additively."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mk-witness-legacy-")
        self.case = os.path.join(self.tmp, "Old Case")
        os.makedirs(os.path.join(self.case, ".matter"))
        conn = sqlite3.connect(store.db_path(self.case))
        conn.executescript("""
            CREATE TABLE documents (id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, rel_path TEXT NOT NULL UNIQUE,
              bytes INTEGER, mtime REAL, kind TEXT DEFAULT 'other', source_url TEXT, notes TEXT);
            CREATE TABLE assertions (id TEXT PRIMARY KEY, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'UNKNOWN',
              contested_by TEXT, created_by TEXT, created_at TEXT);
            CREATE TABLE parties (id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, capacity TEXT, notes TEXT);
            INSERT INTO parties VALUES ('p_1', 'Old Witness', 'witness', NULL, NULL);
            INSERT INTO assertions VALUES ('a_1', 'old fact', 'UNKNOWN', NULL, 'human', '2000-01-01');
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_readonly_reads_empty_and_writes_nothing(self):
        conn = store.connect_readonly(self.case)
        try:
            self.assertEqual(wi.list_(conn, "all"), [])
            self.assertEqual(wi.counts(conn)["open"], 0)
            self.assertIsNone(wi.get(conn, "w_000000000000"))
            self.assertIsNone(wi.get_contact(conn, "w_000000000000"))
            md, _ = wi.disclosure_markdown(conn)
            self.assertIn("No individuals", md)
        finally:
            conn.close()
        r = run("witness", "list", self.case)
        self.assertEqual(r.returncode, 0, r.stderr)
        conn = sqlite3.connect(store.db_path(self.case))
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        self.assertFalse(names & set(TABLES))

    def test_connect_adds_tables_and_keeps_old_rows_and_version(self):
        conn = store.connect(self.case)
        try:
            w = wi.add(conn, name="New Person", facts=["a_1"])
            self.assertEqual(w["links"]["facts"][0]["text"], "old fact")
            self.assertEqual(conn.execute("SELECT name FROM parties").fetchall()[0][0], "Old Witness")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 0)
        finally:
            conn.close()


class TestCli(Base):
    def test_add_set_show_list_export(self):
        r = run("witness", "add", self.case, "--description", "onlooker at the gate; name unknown", "--role", "visitor",
                "--knowledge", "PRIVATE-WORKING-NOTE", "--subjects", "who came and went", "--when", "one evening",
                "--stance", "neutral", "--supports", "¶ 12", "--fact", self.fact, "--source", "Evidence/note.txt@1",
                "--lead", "visitor sign-in sheet", "--contact", CONTACT,
                "--author", "agent:test-model", "--directed-by", "Pat Example")
        self.assertEqual(r.returncode, 0, r.stderr)
        wid = r.stdout.split()[0]
        self.assertTrue(wid.startswith("w_"))
        self.assertIn("by agent:test-model; directed-by:Pat Example", r.stdout)
        r = run("witness", "set", self.case, wid, "--status", "identified", "--name", "Sam Sample", "--note", "found",
                env={"MATTER_AUTHOR": "agent:env-model"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("by agent:env-model", r.stdout)
        r = run("witness", "set", self.case, wid, "--status", "identified")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refused: nothing to change", r.stderr)
        listed = run("witness", "list", self.case)
        self.assertIn("Sam Sample", listed.stdout)
        self.assertIn("contact details on file", listed.stdout)
        self.assertNotIn(CONTACT, listed.stdout)
        self.assertNotIn(CONTACT, run("witness", "show", self.case, wid).stdout)
        self.assertIn(CONTACT, run("witness", "show", self.case, wid, "--contact").stdout)
        out = os.path.join(self.tmp, "disclosures.md")
        r = run("witness", "export", self.case, "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            md = f.read()
        self.assertIn("**Sam Sample**, visitor", md)
        for secret in (CONTACT, "PRIVATE-WORKING-NOTE", "visitor sign-in sheet"):
            self.assertNotIn(secret, md)

    def test_bad_attribution_and_unknown_source_are_refused(self):
        r = run("witness", "add", self.case, "--name", "A", "--directed-by", "Pat Example")
        self.assertIn("invalid attribution", r.stderr)
        r = run("witness", "add", self.case, "--name", "A", "--source", "Evidence/missing.txt@1")
        self.assertIn("refused:", r.stderr)
        self.assertEqual(wi.list_(self.conn, "all"), [])


class TestMcp(Base):
    def call(self, name, arguments):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        env = {k: v for k, v in os.environ.items() if k not in ("MATTER_AUTHOR", "MATTER_DIRECTED_BY")}
        p = subprocess.run([sys.executable, os.path.join(KIT, "matter-mcp.py")], input=json.dumps(req) + "\n",
                           capture_output=True, text=True, timeout=60, env=dict(env, MATTER_DIR=self.case),
                           cwd=self.tmp)
        line = [x for x in p.stdout.splitlines() if x.strip()][-1]
        return json.loads(line)["result"]

    def test_agent_adds_and_notes_but_never_touches_status_or_contact(self):
        res = self.call("matter.witness_add", {"description": "caller on the recorded line; name unknown",
                                               "sources": ["Evidence/note.txt@1"], "leads": ["call log"]})
        self.assertFalse(res.get("isError"), res)
        text = res["content"][0]["text"]
        self.assertIn("by agent", text)  # agent work is never stored as the person's
        wid = text.split()[0]
        res = self.call("matter.witness_note", {"witness_id": wid, "leads": ["phone records"],
                                                "created_by": "agent:test-model", "directed_by": "Pat Example"})
        self.assertFalse(res.get("isError"), res)
        for args in ({"witness_id": wid, "status": "located"}, {"witness_id": wid, "contact": CONTACT}):
            with self.subTest(args=args):
                self.assertTrue(self.call("matter.witness_note", args).get("isError"))
        self.assertTrue(self.call("matter.witness_add", {"name": "A", "contact": CONTACT}).get("isError"))
        wi.update(self.conn, wid, "human", contact=CONTACT)
        listed = self.call("matter.witness_list", {"status": "all"})["content"][0]["text"]
        self.assertIn("phone records", listed)
        self.assertNotIn(CONTACT, listed)
        self.assertIn('"has_contact": true', listed)
        w = wi.get(self.conn, wid)
        self.assertEqual(w["status"], "unidentified")
        self.assertEqual(w["history"][-2]["recorded_by"], "agent:test-model; directed-by:Pat Example")
        self.assertEqual(w["history"][0]["recorded_by"], "agent")  # no created_by: agent, never human


if __name__ == "__main__":
    unittest.main()
