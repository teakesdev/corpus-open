"""Week 0: documents.rel_path is matter-root-relative and cwd-independent.

Synthetic tmp matters only. Never a live case directory.
Run: python3 -m pytest tests/test_ingest_verify_cwd.py -v
     python3 -m unittest tests.test_ingest_verify_cwd -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matterkit import ingest, store  # noqa: E402
from matterkit.store import new_id  # noqa: E402

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATTER_PY = os.path.join(KIT, "matter.py")
MATTER_MCP = os.path.join(KIT, "matter-mcp.py")


class CaseBase(unittest.TestCase):
    def setUp(self):
        self._matter = tempfile.TemporaryDirectory()
        self._foreign = tempfile.TemporaryDirectory()
        self.addCleanup(self._matter.cleanup)
        self.addCleanup(self._foreign.cleanup)
        self.dir = self._matter.name
        self.foreign = self._foreign.name
        r = subprocess.run(
            [sys.executable, MATTER_PY, "init", self.dir],
            check=True, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        os.makedirs(os.path.join(self.dir, "Research"), exist_ok=True)
        self.foo = os.path.join(self.dir, "Research", "foo.md")
        with open(self.foo, "w") as f:
            f.write("hello week0\n")

    def _cli(self, args, cwd):
        return subprocess.run(
            [sys.executable, MATTER_PY, *args],
            cwd=cwd, capture_output=True, text=True)

    def _rel_paths(self):
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        return [r["rel_path"] for r in conn.execute(
            "SELECT rel_path FROM documents ORDER BY rel_path")]


class TestIngestVerifyCwd(CaseBase):
    def test_ingest_from_three_cwds_identical_rel_path(self):
        saved = os.getcwd()
        rels = []
        cwds = ("/tmp", self.dir, KIT)
        try:
            for cwd in cwds:
                os.chdir(cwd)
                conn = store.connect(self.dir)
                self.addCleanup(conn.close)
                conn.execute("DELETE FROM documents")
                conn.commit()
                added, skipped, excluded = ingest.ingest_paths(
                    conn, self.dir, [self.foo])
                self.assertEqual((added, skipped, excluded), (1, 0, 0), cwd)
                rel = conn.execute("SELECT rel_path FROM documents").fetchone()["rel_path"]
                rels.append(rel)
                cwd_rel = os.path.relpath(self.foo, os.getcwd())
                # Compare via realpath: macOS tempfile is often /var vs /private/var.
                if os.path.realpath(os.getcwd()) != os.path.realpath(self.dir):
                    self.assertNotEqual(rel, cwd_rel, cwd)
                else:
                    self.assertEqual(
                        rel,
                        os.path.relpath(os.path.abspath(self.foo),
                                        os.path.abspath(self.dir)))
        finally:
            os.chdir(saved)
        expected = os.path.join("Research", "foo.md")
        self.assertEqual(set(rels), {expected})
        for rel in rels:
            self.assertFalse(os.path.isabs(rel))
            self.assertNotIn("..", rel.split(os.sep))
            self.assertNotIn(os.path.abspath(self.dir), rel)

    def test_cli_ingest_from_tmp_stores_research_foo(self):
        r = self._cli(["ingest", self.dir, self.foo], cwd="/tmp")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        rels = self._rel_paths()
        self.assertEqual(rels, [os.path.join("Research", "foo.md")])
        self.assertNotIn("..", rels[0])
        self.assertFalse(os.path.isabs(rels[0]))
        self.assertNotIn(os.path.abspath(self.dir), rels[0])

    def test_verify_from_three_cwds_identical_counts(self):
        r = self._cli(["ingest", self.dir, self.foo], cwd="/tmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        abs_matter = os.path.abspath(self.dir)
        outputs = []
        for cwd in ("/tmp", self.dir, KIT):
            r = self._cli(["verify", abs_matter], cwd=cwd)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
            self.assertEqual(lines[0], f"root={abs_matter}")
            self.assertIn("· 0 changed · 0 missing", r.stdout)
            outputs.append(r.stdout)
        self.assertEqual(len(set(outputs)), 1)

    def test_delete_after_ingest_is_missing_nonzero(self):
        self._cli(["ingest", self.dir, self.foo], cwd="/tmp")
        os.remove(self.foo)
        r = self._cli(["verify", os.path.abspath(self.dir)], cwd="/tmp")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MISSING", r.stdout)

    def test_bytes_change_is_changed_nonzero(self):
        self._cli(["ingest", self.dir, self.foo], cwd="/tmp")
        with open(self.foo, "w") as f:
            f.write("tampered\n")
        r = self._cli(["verify", os.path.abspath(self.dir)], cwd=KIT)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CHANGED", r.stdout)

    def test_missing_case_dir_nonzero_and_does_not_create(self):
        missing = os.path.join(self.foreign, "no-such-matter")
        self.assertFalse(os.path.exists(missing))
        r = self._cli(["verify", missing], cwd="/tmp")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(r.stdout.startswith("root="), r.stdout)
        self.assertFalse(os.path.exists(missing))

    def test_case_dir_not_a_directory_nonzero(self):
        path = os.path.join(self.foreign, "not-a-dir")
        with open(path, "w") as f:
            f.write("x\n")
        r = self._cli(["verify", path], cwd="/tmp")
        self.assertNotEqual(r.returncode, 0)

    def test_old_cwd_relative_row_missing_until_reingest_no_silent_update(self):
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        # Relative to a sibling folder, not /tmp: where the temp dir is under /tmp (Linux), a path
        # relative to /tmp has no "..", and the row this test needs is one that climbs out.
        bogus = os.path.relpath(self.foo, self.foreign)
        self.assertIn("..", bogus.split(os.sep) or [bogus])
        conn.execute(
            "INSERT INTO documents (id, sha256, rel_path, bytes, mtime, kind)"
            " VALUES (?,?,?,?,?,?)",
            (new_id(), "0" * 64, bogus, 1, 0, "research"))
        conn.commit()
        ok, bad, missing, failures = ingest.verify_integrity(conn, self.dir)
        self.assertGreater(missing, 0)
        kinds = {k for k, _ in failures}
        self.assertTrue(kinds & {"MISSING", "ESCAPED"})
        still = conn.execute("SELECT rel_path FROM documents").fetchone()["rel_path"]
        self.assertEqual(still, bogus)

    def test_escaped_locator_is_not_read(self):
        secret = os.path.join(self.foreign, "secret.txt")
        with open(secret, "w") as f:
            f.write("do-not-hash-me\n")
        digest = ingest.sha256_file(secret)
        escaped = os.path.relpath(secret, self.dir)
        self.assertTrue(escaped.startswith(".."), escaped)
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        conn.execute(
            "INSERT INTO documents (id, sha256, rel_path, bytes, mtime, kind)"
            " VALUES (?,?,?,?,?,?)",
            (new_id(), digest, escaped, os.path.getsize(secret), 0, "research"))
        conn.commit()
        ok, bad, missing, failures = ingest.verify_integrity(conn, self.dir)
        self.assertEqual(ok, 0)
        self.assertGreater(missing, 0)
        self.assertIn(("ESCAPED", escaped), failures)


class TestMcpIngestVerify(unittest.TestCase):
    def setUp(self):
        self._matter = tempfile.TemporaryDirectory()
        self.addCleanup(self._matter.cleanup)
        self.dir = self._matter.name
        subprocess.run(
            [sys.executable, MATTER_PY, "init", self.dir],
            check=True, capture_output=True)
        os.makedirs(os.path.join(self.dir, "Research"), exist_ok=True)
        self.foo = os.path.join(self.dir, "Research", "foo.md")
        with open(self.foo, "w") as f:
            f.write("mcp ingest\n")

    def _mcp(self, msgs, extra_env=None, cwd=None):
        env = dict(os.environ, MATTER_DIR=os.path.abspath(self.dir))
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, MATTER_MCP],
            input="\n".join(json.dumps(m) for m in msgs) + "\n",
            capture_output=True, text=True, env=env,
            cwd=cwd or "/tmp", timeout=30)

    def test_tools_list_includes_ingest_path_and_verify(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        r = self._mcp(msgs)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [json.loads(l) for l in r.stdout.strip().splitlines() if l.strip()]
        tools = [t["name"] for t in lines[-1]["result"]["tools"]]
        self.assertIn("matter.ingest_path", tools)
        self.assertIn("matter.verify", tools)

    def test_ingest_path_and_verify_from_foreign_cwd(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "matter.ingest_path",
                        "arguments": {"path": self.foo}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "matter.verify", "arguments": {}}},
        ]
        r = self._mcp(msgs, cwd="/tmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [json.loads(l) for l in r.stdout.strip().splitlines() if l.strip()]
        ingest_text = lines[1]["result"]["content"][0]["text"]
        counts = json.loads(ingest_text)
        self.assertEqual(counts["added"], 1)
        verify_text = lines[2]["result"]["content"][0]["text"]
        self.assertIn(f"root={os.path.abspath(self.dir)}", verify_text)
        self.assertIn("· 0 changed · 0 missing", verify_text)
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        rel = conn.execute("SELECT rel_path FROM documents").fetchone()["rel_path"]
        self.assertEqual(rel, os.path.join("Research", "foo.md"))

    def test_ingest_path_refuses_escape(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "matter.ingest_path",
                        "arguments": {"path": "/etc/passwd"}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "matter.ingest_path",
                        "arguments": {"path": "../outside.md"}}},
        ]
        r = self._mcp(msgs, cwd="/tmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [json.loads(l) for l in r.stdout.strip().splitlines() if l.strip()]
        for msg in lines[1:]:
            self.assertTrue(msg["result"].get("isError"), msg)
            self.assertIn("escape", msg["result"]["content"][0]["text"].lower())
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        n = conn.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"]
        self.assertEqual(n, 0)


class TestChangedOrMovedFile(CaseBase):
    def ingest(self):
        p = self._cli(["ingest", self.dir], self.foreign)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_a_changed_file_is_reported_and_its_record_kept(self):
        self.ingest()
        with open(self.foo, "w") as f:
            f.write("a corrected version\n")
        out = self.ingest()
        self.assertIn("+0 new", out)
        self.assertIn("changed since it was registered", out)
        self.assertIn(os.path.join("Research", "foo.md"), out)
        # the advice works: new version under a new name, earlier one back in place
        os.rename(self.foo, os.path.join(self.dir, "Research", "foo-v2.md"))
        with open(self.foo, "w") as f:
            f.write("hello week0\n")
        self.assertIn("+1 new", self.ingest())
        self.assertEqual(self._cli(["verify", self.dir], self.foreign).returncode, 0)

    def test_a_moved_file_is_reported_with_its_old_place(self):
        self.ingest()
        os.rename(self.foo, os.path.join(self.dir, "foo.md"))
        out = self.ingest()
        self.assertIn(f"moved from {os.path.join('Research', 'foo.md')}", out)
        self.assertEqual(self._rel_paths(), [os.path.join("Research", "foo.md")])

    def test_an_unchanged_file_or_a_second_copy_gets_no_note(self):
        self.ingest()
        with open(os.path.join(self.dir, "copy.md"), "w") as f:
            f.write("hello week0\n")
        out = self.ingest()
        self.assertIn("2 already registered", out)
        self.assertNotIn("  ! ", out)

    def test_a_copy_of_a_file_cited_from_the_parent_case_has_not_moved(self):
        conn = store.connect(self.dir)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO documents (id, sha256, rel_path, bytes, mtime, kind) VALUES (?,?,?,?,?,?)",
                     (new_id("d_"), ingest.sha256_file(self.foo), "parent:foo.md", 1, 0.0, "other"))
        conn.commit()
        self.assertNotIn("moved from", self.ingest())


class TestWrongCasePath(unittest.TestCase):
    """A path that is not a case is an error and stays as it was: never a new, empty case with no deadlines."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.missing = os.path.join(tmp.name, "moved case")
        self.plain = os.path.join(tmp.name, "plain folder")
        os.makedirs(self.plain)
        with open(os.path.join(self.plain, "note.md"), "w") as f:
            f.write("synthetic\n")

    def mcp(self, case_dir, name, args=None):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}
        p = subprocess.run([sys.executable, MATTER_MCP], input=json.dumps(req) + "\n", capture_output=True,
                           text=True, env=dict(os.environ, MATTER_DIR=case_dir), check=True)
        res = json.loads(p.stdout.strip().splitlines()[-1])["result"]
        return bool(res.get("isError")), res["content"][0]["text"]

    def assertUntouched(self):
        self.assertFalse(os.path.exists(self.missing))
        self.assertEqual(os.listdir(self.plain), ["note.md"])

    def test_cli_refuses_and_creates_nothing(self):
        for case_dir in (self.missing, self.plain):
            for cmd in (["status"], ["verify"], ["deadline", "list"], ["trigger", "list"], ["fact", "list"], ["party", "list"],
                        ["timeline"], ["packet"]):
                with self.subTest(cmd=cmd, case_dir=case_dir):
                    p = subprocess.run([sys.executable, MATTER_PY, *cmd, case_dir], capture_output=True, text=True)
                    self.assertEqual(p.returncode, 1, p.stdout)
                    self.assertIn("error: ", p.stderr)
                    self.assertNotIn("Traceback", p.stderr)
                    self.assertUntouched()
        p = subprocess.run([sys.executable, MATTER_PY, "ingest", self.missing], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertUntouched()

    def test_consent_refuses_and_creates_nothing(self):
        for case_dir in (self.missing, self.plain):
            for sub in ("propose", "activate", "decline"):
                with self.subTest(sub=sub, case_dir=case_dir):
                    p = subprocess.run([sys.executable, MATTER_PY, "consent", sub, "--scope", "search", case_dir],
                                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
                    self.assertEqual(p.returncode, 1, p.stdout)
                    self.assertIn("is not a case folder", p.stderr)
                    self.assertUntouched()

    def test_mcp_refuses_and_creates_nothing(self):
        for case_dir in (self.missing, self.plain):
            for name, args in (("matter.deadline_list", {}), ("matter.fact_list", {}),
                               ("matter.fact_add", {"text": "x", "status": "ALLEGATION"})):
                with self.subTest(name=name, case_dir=case_dir):
                    error, text = self.mcp(case_dir, name, args)
                    self.assertTrue(error, text)
                    self.assertIn(f"no case at {case_dir}", text)
                    self.assertUntouched()
        for name, args in (("matter.status", {}), ("matter.ingest_path", {"path": "."})):
            error, text = self.mcp(self.missing, name, args)
            self.assertTrue(error, text)
            self.assertUntouched()
        self.assertIn("not a directory", self.mcp(self.missing, "matter.verify")[1])

    def test_mcp_names_a_folder_with_no_case_yet_and_ingest_starts_one(self):
        """The setup guide's order for a new folder: which folder is connected, then register files."""
        for name in ("matter.verify", "matter.status"):
            error, text = self.mcp(self.plain, name)
            self.assertFalse(error, text)
            self.assertIn(self.plain, text)
            self.assertIn("No case here yet", text)
            self.assertNotIn("Open deadlines", text)
            self.assertUntouched()
        error, text = self.mcp(self.plain, "matter.ingest_path", {"path": "note.md"})
        self.assertFalse(error, text)
        self.assertEqual(json.loads(text)["added"], 1)
        self.assertEqual(self.mcp(self.plain, "matter.deadline_list"), (False, "[]"))


if __name__ == "__main__":
    unittest.main()
