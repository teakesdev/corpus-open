"""Claude Code / Claude Desktop plugin packaging, Python 3.10+ startup check,
safe MATTER_DIR resolution, and Claude Code hooks (source guard, quote guard,
session-start deadline brief).

Synthetic temp matters only; never touches live cases or network.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

from matterkit import cases, deadlines as dl, ingest, store  # noqa: E402

MATTER_MCP = os.path.join(KIT, "matter-mcp.py")
CLAUDE_HOOK = os.path.join(KIT, "scripts", "claude_hook.py")
COLLIDING_NAMES = {"corpus", "corpuslaw-formation", "corpuslaw-legal-research"}
EXPECTED_SKILLS = ("matter-kit", "case-intake", "contract-auditor", "invoice-auditor")


def _plugin_yaml_version() -> str:
    with open(os.path.join(KIT, "plugin.yaml"), encoding="utf-8") as f:
        m = re.search(r'^version:\s*"([^"]+)"', f.read(), re.M)
    assert m, "version missing from plugin.yaml"
    return m.group(1)


def _old_python() -> str | None:
    """Return a real local Python < 3.10 interpreter (e.g. macOS /usr/bin/python3 = 3.9.6), if present."""
    for cand in ("/usr/bin/python3",):
        if not (os.path.isfile(cand) and os.access(cand, os.X_OK)):
            continue
        r = subprocess.run(
            [cand, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0:
            parts = r.stdout.strip().split()
            if len(parts) == 2 and (int(parts[0]), int(parts[1])) < (3, 10):
                return cand
    return None


def _mcp_call(msgs, *, env=None, cwd=None, python=None):
    base_env = {k: v for k, v in os.environ.items()
                if k not in ("MATTER_DIR", "CLAUDE_PROJECT_DIR", "COURTLISTENER_TOKEN",
                             "MATTER_NO_REEXEC")}
    if env:
        base_env.update(env)
    return subprocess.run(
        [python or sys.executable, MATTER_MCP],
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True, text=True, env=base_env,
        cwd=cwd or tempfile.gettempdir(), timeout=30,
    )


class TestClaudePluginManifests(unittest.TestCase):
    def test_plugin_json_valid_and_non_colliding(self):
        path = os.path.join(KIT, ".claude-plugin", "plugin.json")
        self.assertTrue(os.path.isfile(path), "missing .claude-plugin/plugin.json")
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(manifest["name"], "corpus-open")
        self.assertNotIn(manifest["name"], COLLIDING_NAMES)
        self.assertEqual(manifest["version"], _plugin_yaml_version())
        self.assertEqual(manifest["license"], "Apache-2.0")
        self.assertIn("not legal advice", manifest["description"].lower())
        uc = manifest.get("userConfig") or {}
        self.assertIn("case_folder", uc)
        self.assertFalse(uc["case_folder"].get("sensitive", False))
        self.assertIn("courtlistener_token", uc)
        self.assertTrue(uc["courtlistener_token"].get("sensitive"))

    def test_marketplace_json_valid_and_matches_plugin(self):
        path = os.path.join(KIT, ".claude-plugin", "marketplace.json")
        self.assertTrue(os.path.isfile(path), "missing .claude-plugin/marketplace.json")
        with open(path, encoding="utf-8") as f:
            mp = json.load(f)
        self.assertEqual(mp["name"], "corpus-open")
        self.assertNotIn(mp["name"], COLLIDING_NAMES)
        plugins = mp.get("plugins") or []
        self.assertEqual(len(plugins), 1)
        entry = plugins[0]
        self.assertEqual(entry["name"], "corpus-open")
        self.assertEqual(entry["source"], "./")
        self.assertEqual(entry["version"], _plugin_yaml_version())

    def test_mcp_json_uses_plugin_root_and_user_config(self):
        path = os.path.join(KIT, ".mcp.json")
        self.assertTrue(os.path.isfile(path), "missing .mcp.json")
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        srv = cfg["mcpServers"]["corpus-open"]
        self.assertEqual(srv["command"], "python3")
        self.assertEqual(srv["args"], ["${CLAUDE_PLUGIN_ROOT}/matter-mcp.py"])
        self.assertEqual(srv["env"]["MATTER_DIR"], "${user_config.case_folder}")
        self.assertEqual(srv["env"]["COURTLISTENER_TOKEN"], "${user_config.courtlistener_token}")

    def test_hooks_json_wires_session_start_and_pre_tool_use(self):
        path = os.path.join(KIT, "hooks", "hooks.json")
        self.assertTrue(os.path.isfile(path), "missing hooks/hooks.json")
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        hooks = cfg["hooks"]
        self.assertIn("SessionStart", hooks)
        self.assertIn("PreToolUse", hooks)
        ss_cmds = [h["command"] for g in hooks["SessionStart"] for h in g["hooks"]]
        self.assertTrue(any("${CLAUDE_PLUGIN_ROOT}/scripts/claude_hook.py" in c and "session-start" in c for c in ss_cmds))
        ptu = hooks["PreToolUse"][0]
        for tool in ("Write", "Edit", "Bash"):
            self.assertIn(tool, ptu["matcher"])
        ptu_cmds = [h["command"] for h in ptu["hooks"]]
        self.assertTrue(any("${CLAUDE_PLUGIN_ROOT}/scripts/claude_hook.py" in c and "pre-tool-use" in c for c in ptu_cmds))

    def test_four_skills_present_for_plugin(self):
        for name in EXPECTED_SKILLS:
            self.assertTrue(os.path.isfile(os.path.join(KIT, "skills", name, "SKILL.md")), name)

    def test_claude_cli_validates_strict_when_installed(self):
        claude = shutil.which("claude")
        if not claude:
            self.skipTest("claude CLI not installed")
        for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
            r = subprocess.run(
                [claude, "plugin", "validate", "--strict", os.path.join(KIT, rel)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, f"{rel}: {r.stdout}\n{r.stderr}")


class TestPythonVersionGuard(unittest.TestCase):
    def test_pycheck_formats_clear_non_technical_error(self):
        from matterkit import pycheck
        msg = pycheck.format_error((3, 9, 6), "/usr/bin/python3", platform="darwin")
        self.assertIn("3.10", msg)
        self.assertIn("3.9.6", msg)
        self.assertIn("https://www.python.org/downloads/", msg)
        self.assertIn("Mac", msg)

    def test_mcp_fails_clearly_under_old_python_without_traceback(self):
        old_py = _old_python()
        if not old_py:
            self.skipTest("no Python < 3.10 interpreter on this machine")
        r = _mcp_call(
            [{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
            env={"MATTER_NO_REEXEC": "1"},
            python=old_py,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("TypeError", r.stderr)
        self.assertIn("Python 3.10", r.stderr)
        self.assertIn("https://www.python.org/downloads/", r.stderr)

    def test_mcp_reexecs_under_old_python_when_newer_python_exists(self):
        old_py = _old_python()
        if not old_py:
            self.skipTest("no Python < 3.10 interpreter on this machine")
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        r = _mcp_call(msgs, python=old_py)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [json.loads(ln) for ln in r.stdout.splitlines() if ln.strip()]
        tools = lines[-1]["result"]["tools"]
        self.assertEqual(len(tools), 29)


class TestSafeMatterDirResolution(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def test_empty_matter_dir_in_non_case_cwd_never_creates_store(self):
        non_case = os.path.join(self.root, "random-project")
        os.makedirs(non_case)
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "matter.status", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "matter.research_where", "arguments": {"jurisdiction": "MS"}}},
        ]
        r = _mcp_call(msgs, env={"MATTER_DIR": "", "CLAUDE_PROJECT_DIR": non_case}, cwd=non_case)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = [json.loads(ln) for ln in r.stdout.splitlines() if ln.strip()]
        self.assertTrue(out[0]["result"].get("isError"), out[0])
        self.assertIn("case folder", out[0]["result"]["content"][0]["text"].lower())
        self.assertFalse(os.path.exists(os.path.join(non_case, ".matter")),
                         "must not create .matter/ in a non-case working directory")
        # Packaged case-law survey needs no case store and still succeeds.
        self.assertFalse(out[1]["result"].get("isError"), out[1])

    def test_empty_matter_dir_uses_initialized_claude_project_dir(self):
        case_dir = os.path.join(self.root, "my-case")
        cases.init(case_dir)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "matter.status", "arguments": {}}}]
        r = _mcp_call(msgs, env={"MATTER_DIR": "", "CLAUDE_PROJECT_DIR": case_dir}, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip())
        self.assertFalse(out["result"].get("isError"), out)
        text = out["result"]["content"][0]["text"]
        self.assertIn("Documents registered", text)
        self.assertIn(os.path.basename(case_dir), text)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".matter")))

    def test_unexpanded_user_config_placeholder_never_creates_folder(self):
        non_case = os.path.join(self.root, "workspace")
        os.makedirs(non_case)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "matter.status", "arguments": {}}}]
        r = _mcp_call(msgs, env={"MATTER_DIR": "${user_config.case_folder}"}, cwd=non_case)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip())
        self.assertTrue(out["result"].get("isError"), out)
        self.assertFalse(os.path.exists(os.path.join(non_case, "${user_config.case_folder}")))
        self.assertFalse(os.path.exists(os.path.join(non_case, ".matter")))

    def test_missing_explicit_matter_dir_refused_without_creating_dir(self):
        missing = os.path.join(self.root, "does-not-exist")
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "matter.status", "arguments": {}}}]
        r = _mcp_call(msgs, env={"MATTER_DIR": missing}, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip())
        self.assertTrue(out["result"].get("isError"), out)
        self.assertFalse(os.path.exists(missing))

    def test_home_directory_without_store_is_refused(self):
        fake_home = os.path.join(self.root, "fake-home")
        os.makedirs(fake_home)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "matter.status", "arguments": {}}}]
        r = _mcp_call(msgs, env={"HOME": fake_home, "MATTER_DIR": fake_home}, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip())
        self.assertTrue(out["result"].get("isError"), out)
        self.assertFalse(os.path.exists(os.path.join(fake_home, ".matter")))


class TestClaudeHooks(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.case = os.path.join(self._tmp.name, "demo-case")
        shutil.copytree(os.path.join(KIT, "demo-matter"), self.case)
        cases.init(self.case)
        with store.closing_scope():
            conn = store.connect(self.case)
            ingest.ingest_paths(conn, self.case, [self.case], exclude=("Drafts/", "README.md"))
            today = dt.date.today()
            dl.add(conn, "Initial disclosures (demo)", (today - dt.timedelta(days=2)).isoformat(),
                   "test", rule="synthetic")
            dl.add(conn, "Response due (demo)", (today + dt.timedelta(days=5)).isoformat(),
                   "test", rule="synthetic")
        with open(os.path.join(self.case, ".matter", "docket.json"), "w", encoding="utf-8") as f:
            json.dump({"entries": {"12": "Filings/12-declaration_synthetic.md"}}, f)

    def _hook(self, subcmd, payload, *, env=None, cwd=None):
        base_env = {k: v for k, v in os.environ.items()
                    if k not in ("MATTER_DIR", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_OPTION_CASE_FOLDER")}
        if env:
            base_env.update(env)
        return subprocess.run(
            [sys.executable, CLAUDE_HOOK, subcmd],
            input=json.dumps(payload), capture_output=True, text=True,
            env=base_env, cwd=cwd or self._tmp.name, timeout=30,
        )

    def test_pre_tool_use_denies_write_to_registered_source_and_store(self):
        src = os.path.join(self.case, "Filings", "12-declaration_synthetic.md")
        r = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {"file_path": src, "content": "overwritten"},
            "cwd": self.case,
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        hso = data["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("12-declaration_synthetic.md", hso["permissionDecisionReason"])

        db = os.path.join(self.case, ".matter", "matter.db")
        r2 = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Edit",
            "tool_input": {"file_path": db, "old_string": "a", "new_string": "b"},
            "cwd": self.case,
        })
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(json.loads(r2.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

        r3 = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "MultiEdit",
            "tool_input": {"file_path": src, "edits": [{"old_string": "a", "new_string": "b"}]},
            "cwd": self.case,
        })
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(json.loads(r3.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

        r4 = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "NotebookEdit",
            "tool_input": {"notebook_path": src},
            "cwd": self.case,
        })
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertEqual(json.loads(r4.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_pre_tool_use_asks_on_shell_write_to_source(self):
        r = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "rm Filings/12-declaration_synthetic.md"},
            "cwd": self.case,
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_pre_tool_use_denies_bad_quote_and_allows_exact_quote_in_draft(self):
        draft = os.path.join(self.case, "Drafts", "new_draft.md")
        r_bad = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {
                "file_path": draft,
                "content": 'She swore "the plant manager ordered the file changed to hide the firing." Doc. 12 at 3.\n',
            },
            "cwd": self.case,
        })
        self.assertEqual(r_bad.returncode, 0, r_bad.stderr)
        hso = json.loads(r_bad.stdout)["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("not found", hso["permissionDecisionReason"].lower())

        r_ok = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {
                "file_path": draft,
                "content": 'She swore "Plaintiff received no written warnings before January 5, 2026." Doc. 12 at 2.\n',
            },
            "cwd": self.case,
        })
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertEqual(r_ok.stdout.strip(), "")

    def test_pre_tool_use_passes_outside_case_folder(self):
        other = os.path.join(self._tmp.name, "other-repo")
        os.makedirs(other)
        r = self._hook("pre-tool-use", {
            "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {"file_path": os.path.join(other, "notes.md"), "content": "hi"},
            "cwd": other,
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")
        self.assertFalse(os.path.exists(os.path.join(other, ".matter")))

    def test_session_start_prints_deadlines_for_case_and_stays_silent_otherwise(self):
        r = self._hook("session-start", {"hook_event_name": "SessionStart", "cwd": self.case})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OVERDUE", r.stdout)
        self.assertIn("Initial disclosures (demo)", r.stdout)
        self.assertIn("Response due (demo)", r.stdout)

        other = os.path.join(self._tmp.name, "plain-dir")
        os.makedirs(other)
        r2 = self._hook("session-start", {"hook_event_name": "SessionStart", "cwd": other})
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(r2.stdout.strip(), "")
        self.assertFalse(os.path.exists(os.path.join(other, ".matter")))


if __name__ == "__main__":
    unittest.main()
