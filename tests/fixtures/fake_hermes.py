#!/usr/bin/env python3
"""A stand-in for the `hermes` program, for tests/test_hermes_engine.py. Standard library only.

It keeps its profiles in the folder named by FAKE_HERMES_STATE: state.json holds each profile's
settings by dotted key, and each profile has a real folder with a config.yaml whose bytes change
whenever a setting is written. Every call is appended to calls.jsonl there. It knows only the
commands Matter Kit is meant to run and exits 2 for any other. Everything here is invented.

Like the real one, creating a profile turns a plugin on unless HERMES_DISABLE_LAZY_INSTALLS=1 is in
the environment, and `config get` prints a value the way `config set` was given it.

Test hooks: FAKE_HERMES_VERSION (the whole --version line), FAKE_HERMES_FAIL (a key that cannot be
set), FAKE_HERMES_UNLOCK_AT_START (a key undone as the assistant starts), FAKE_HERMES_UNDO_ONCE
("key@n": as the n-th setting of a profile is written, something else turns that key's plugin list
back on, once), FAKE_HERMES_STUCK (a key whose setting is accepted and does not hold).
"""
import json
import os
import sys

STATE = os.environ["FAKE_HERMES_STATE"]
VERSION = "Hermes Agent v0.23.6+1.gabc1234 (2026.9.24)"
PLUGIN_ON = "- hermes-mobile-app-connector"
LOCKED = {"security.allow_lazy_installs": "false", "platform_toolsets.acp": "[]", "tools.tool_search.enabled": "off", "approvals.mode": "manual",
          "plugins.enabled": "[]", "memory.memory_enabled": "false", "memory.user_profile_enabled": "false",
          "auxiliary.title_generation.enabled": "false", "auxiliary.background_review.enabled": "false",
          "compression.enabled": "false", "gateway.standalone": "true"}
CASE_TOOL = "mcp__editor_corpus_0a1b2c3d__matter_deadline_list"


def load():
    try:
        with open(os.path.join(STATE, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"writes": 0, "profiles": {}}


def sets_so_far(name):
    """How many settings of this profile were written, and whether the undo hook has fired."""
    try:
        with open(os.path.join(STATE, "sets-" + name + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"count": 0, "undone": False}


def folder(name):
    return os.path.join(STATE, "profiles", name)


def save(state, name):
    """Write the state, and the profile's config.yaml with bytes never seen before."""
    os.makedirs(folder(name), exist_ok=True)
    state["writes"] += 1
    with open(os.path.join(folder(name), "config.yaml"), "w", encoding="utf-8") as f:
        json.dump({"write": state["writes"], "config": state["profiles"][name]}, f, sort_keys=True)
    temp = os.path.join(STATE, "state.json.tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(temp, os.path.join(STATE, "state.json"))


def fail(message, code=1):
    sys.stderr.write(message + "\n")
    print(message)
    sys.exit(code)


def send(message):
    sys.stdout.write(json.dumps(dict(jsonrpc="2.0", **message)) + "\n")
    sys.stdout.flush()


def update(session, what_happened, **fields):
    send({"method": "session/update",
          "params": {"sessionId": session, "update": dict(sessionUpdate=what_happened, **fields)}})  # leak-scan: allow (ACP field name)


def acp(name):
    unlock = os.environ.get("FAKE_HERMES_UNLOCK_AT_START")
    if unlock:
        state = load()
        state["profiles"][name].pop(unlock, None)
        save(state, name)
    session = "acme-hermes-1"
    for line in sys.stdin:
        message = json.loads(line)
        method, request_id = message.get("method"), message.get("id")
        if method == "initialize":
            send({"id": request_id, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            send({"id": request_id, "result": {"sessionId": session, "configOptions": []}})  # leak-scan: allow (ACP field name)
        elif method == "session/prompt":
            text = message["params"]["prompt"][0]["text"]
            if text == "/tools":
                config = load()["profiles"][name]
                reply = ("Enabled toolsets: mcp-editor_corpus_0a1b2c3d"
                         if all(config.get(k) == v for k, v in LOCKED.items())
                         else "Available tools (18): terminal: terminal file: read_file, write_file")
            else:
                update(session, "tool_call", toolCallId="call-1", title=CASE_TOOL, kind="other", status="pending")
                update(session, "tool_call_update", toolCallId="call-1", title=CASE_TOOL, status="completed")
                reply = "The reply brief was due Jan 3."
            update(session, "agent_message_chunk", content={"type": "text", "text": reply})
            send({"id": request_id, "result": {"stopReason": "end_turn"}})


def main(argv):
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "calls.jsonl"), "a", encoding="utf-8") as log:
        log.write(json.dumps({"argv": argv, "env": sorted(k for k in os.environ if k.startswith("HERMES_"))}) + "\n")
    if argv == ["--version"]:
        print(os.environ.get("FAKE_HERMES_VERSION", VERSION))
        return
    if len(argv) < 3 or argv[0] != "-p":
        fail("unknown command", 2)
    name, rest = argv[1], argv[2:]
    state = load()
    profiles = state["profiles"]
    if rest[:2] == ["profile", "create"]:
        if (name != "default" or len(rest) != 7 or rest[3:6] != ["--no-alias", "--no-skills", "--description"]):
            fail("unknown command", 2)
        new = rest[2]
        if new in profiles:
            fail("Error: Profile '%s' already exists." % new)
        config = {k: v for k, v in profiles.get("default", {}).items() if k.startswith("model.")}
        config["plugins.enabled"] = "[]" if os.environ.get("HERMES_DISABLE_LAZY_INSTALLS") == "1" else PLUGIN_ON
        profiles[new] = config
        save(state, new)
        return
    if name not in profiles:
        fail("Error: Profile '%s' does not exist." % name)
    if rest == ["config", "path"]:
        print(os.path.join(folder(name), "config.yaml"))
    elif rest[:2] == ["config", "get"] and len(rest) == 3:
        if rest[2] not in profiles[name]:
            fail("Config key not set: " + rest[2])
        print(profiles[name][rest[2]])
    elif rest[:2] == ["config", "set"] and len(rest) in (4, 5) and rest[4:] in ([], ["--force"]):
        if rest[2] == os.environ.get("FAKE_HERMES_FAIL"):
            fail("could not set " + rest[2])
        if rest[2] != os.environ.get("FAKE_HERMES_STUCK"):
            profiles[name][rest[2]] = rest[3]
        so_far = sets_so_far(name)
        so_far["count"] += 1
        undo = os.environ.get("FAKE_HERMES_UNDO_ONCE", "@0").split("@")
        if not so_far["undone"] and so_far["count"] == int(undo[1]):
            profiles[name][undo[0]], so_far["undone"] = PLUGIN_ON, True
        with open(os.path.join(STATE, "sets-" + name + ".json"), "w", encoding="utf-8") as f:
            json.dump(so_far, f)
        save(state, name)
    elif rest == ["--ignore-rules", "acp"]:
        acp(name)
    else:
        fail("unknown command", 2)


if __name__ == "__main__":
    main(sys.argv[1:])
