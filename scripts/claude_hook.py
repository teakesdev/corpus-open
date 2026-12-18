#!/usr/bin/env python3
"""Claude Code plugin hooks for Corpus Open (SessionStart and PreToolUse).

Reuses the existing source guard, quote guard, and deadline store checks:
- SessionStart: prints overdue and upcoming (14-day) deadlines to stdout when the
  active folder is an initialized Corpus Open case (.matter/matter.db exists).
  Read-only: never creates a store or writes files.
- PreToolUse: blocks Write/Edit/MultiEdit/NotebookEdit aimed at a registered source
  document or .matter/ store, asks approval on Bash commands that look like writes
  to sources or .matter/, and blocks Write/Edit/MultiEdit/Bash writes to drafts
  whose quotations or page cites do not match the cited document in the record.
"""
import os
import sys

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if KIT not in sys.path:
    sys.path.insert(0, KIT)

from matterkit import pycheck  # noqa: E402

pycheck.ensure_python_310()

import datetime as _dt  # noqa: E402
import importlib  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402

from matterkit import deadlines as _dl  # noqa: E402
from matterkit import store as _store  # noqa: E402
from matterkit import triggers as _triggers  # noqa: E402

DEADLINE_WINDOW_DAYS = 14
_PKG = "_corpus_open_claude_hook_pkg"


def _load_guards():
    """Load hermes_plugin.source_guard and quote_guard as a package (stdlib only)."""
    if _PKG not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            _PKG,
            os.path.join(KIT, "__init__.py"),
            submodule_search_locations=[KIT],
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[_PKG] = mod
        spec.loader.exec_module(mod)
    sg = importlib.import_module(_PKG + ".hermes_plugin.source_guard")
    qg = importlib.import_module(_PKG + ".hermes_plugin.quote_guard")
    return sg, qg


def _clean_env_path(value):
    s = (value or "").strip()
    if not s or (s.startswith("${") and s.endswith("}")):
        return None
    return os.path.abspath(os.path.expanduser(s))


def _configured_case(payload):
    """Return an existing initialized case folder (.matter/matter.db present), or None."""
    for raw in (
        os.environ.get("CLAUDE_PLUGIN_OPTION_CASE_FOLDER"),
        os.environ.get("MATTER_DIR"),
        payload.get("cwd") if isinstance(payload, dict) else None,
        os.environ.get("CLAUDE_PROJECT_DIR"),
        os.getcwd(),
    ):
        cand = _clean_env_path(raw)
        if cand and os.path.isfile(_store.db_path(cand)):
            return cand
    return None


def _read_payload():
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _session_start(payload):
    md = _configured_case(payload)
    if not md:
        return 0
    try:
        conn = _store.connect_readonly(md)
        try:
            rows = list(_dl.select(conn))
            waiting = len(_triggers.select(conn))
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - never block session startup on an unreadable store
        return 0
    today = _dt.date.today()
    overdue, soon = [], []
    for r in rows:
        due = _dl.parse_date(r["due_date"])
        if due is None:
            continue
        label = (
            f"{r['label']}: {due.isoformat()} "
            f"({r['confidence'] or 'working-estimate'}, {r['verification_status'] or 'unverified'})"
        )
        if due < today:
            overdue.append(label + f", {(today - due).days} days ago")
        elif (due - today).days <= DEADLINE_WINDOW_DAYS:
            soon.append(label + f", in {(due - today).days} days")
    if not (overdue or soon or waiting):
        return 0
    lines = [f"[Corpus Open] Active case folder: {md}. As of {today.isoformat()}:"]
    if overdue:
        lines.append("OVERDUE (still open): " + "; ".join(overdue))
    if soon:
        lines.append(f"Due within {DEADLINE_WINDOW_DAYS} days: " + "; ".join(soon))
    if waiting:
        lines.append(
            f"{waiting} deadline(s) wait on an event that has not been recorded yet "
            "(matter.trigger_list)."
        )
    lines.append(
        "Mention overdue and upcoming deadlines to the user once, briefly, at the start of "
        "your reply. Dates marked working-estimate or unverified are not confirmed."
    )
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()
    return 0


def _emit_decision(action, message):
    decision = "deny" if action == "block" else "ask"
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": message,
        }
    }
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def _mapped_calls(tool_name, tool_input):
    """Map one Claude Code PreToolUse call to (hermes_tool_name, args) pairs."""
    if not isinstance(tool_input, dict):
        return []
    if tool_name == "Write":
        path = tool_input.get("file_path")
        content = tool_input.get("content")
        return [("write_file", {"path": path, "content": content})]
    if tool_name == "Edit":
        return [(
            "patch",
            {
                "path": tool_input.get("file_path"),
                "mode": "replace",
                "old_string": tool_input.get("old_string"),
                "new_string": tool_input.get("new_string"),
                "replace_all": bool(tool_input.get("replace_all")),
            },
        )]
    if tool_name == "MultiEdit":
        path = tool_input.get("file_path")
        edits = tool_input.get("edits")
        calls = [("patch", {"path": path, "mode": "replace", "old_string": "", "new_string": ""})]
        if isinstance(edits, list):
            calls = [
                (
                    "patch",
                    {
                        "path": path,
                        "mode": "replace",
                        "old_string": e.get("old_string"),
                        "new_string": e.get("new_string"),
                        "replace_all": bool(e.get("replace_all")),
                    },
                )
                for e in edits
                if isinstance(e, dict)
            ] or calls
        return calls
    if tool_name == "NotebookEdit":
        return [("write_file", {"path": tool_input.get("notebook_path")})]
    if tool_name == "Bash":
        return [("terminal", {"command": tool_input.get("command")})]
    return []


def _pre_tool_use(payload):
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    calls = _mapped_calls(tool_name, tool_input)
    if not calls:
        return 0
    cwd = _clean_env_path(payload.get("cwd"))
    prev_cwd = None
    if cwd and os.path.isdir(cwd):
        prev_cwd = os.getcwd()
        os.chdir(cwd)
    try:
        matter_dir = (
            _clean_env_path(os.environ.get("CLAUDE_PLUGIN_OPTION_CASE_FOLDER"))
            or _clean_env_path(os.environ.get("MATTER_DIR"))
            or _clean_env_path(os.environ.get("CLAUDE_PROJECT_DIR"))
        )
        sg, qg = _load_guards()
        ask_hit = None
        for h_tool, h_args in calls:
            try:
                hit = sg.check(h_tool, h_args, matter_dir=matter_dir)
            except Exception:  # noqa: BLE001
                hit = sg.fallback(h_tool, h_args, matter_dir)
            if isinstance(hit, dict) and hit.get("action") == "block":
                _emit_decision("block", hit.get("message", "Blocked by Corpus Open source guard."))
                return 0
            if isinstance(hit, dict) and hit.get("action") == "approve" and ask_hit is None:
                ask_hit = hit
            try:
                refused = qg.check(h_tool, h_args, matter_dir=matter_dir)
            except Exception:  # noqa: BLE001
                refused = None
            if isinstance(refused, dict) and refused.get("action") == "block":
                _emit_decision("block", refused.get("message", "Blocked by Corpus Open quote guard."))
                return 0
        if ask_hit:
            _emit_decision("approve", ask_hit.get("message", "Corpus Open source guard asks for approval."))
    finally:
        if prev_cwd:
            os.chdir(prev_cwd)
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        return 0
    payload = _read_payload()
    if args[0] == "session-start":
        return _session_start(payload)
    if args[0] == "pre-tool-use":
        return _pre_tool_use(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
