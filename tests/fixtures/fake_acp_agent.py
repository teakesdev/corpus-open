"""A scripted fake ACP agent for tests/test_agentbridge.py. Standard library only.

Run as `python -u fake_acp_agent.py <scenario> <log_path>`. It speaks the agent side of the Agent
Client Protocol (one JSON-RPC object per line on stdin/stdout) and appends every message it
receives to <log_path>, so a test can check what the bridge really sent. A file named `canary`
next to the log stands for "a tool ran": it appears only if the client said yes to something.
Everything here is invented.
"""
import json
import os
import sys
import time

SCENARIO, LOG = sys.argv[1], sys.argv[2]
CANARY = os.path.join(os.path.dirname(LOG), "canary")
SESSION = "acme-session-1"
ALLOW_ALWAYS = {"optionId": "aa", "name": "Always allow", "kind": "allow_always"}
ALLOW_ONCE = {"optionId": "ao", "name": "Allow once", "kind": "allow_once"}
REJECT_ONCE = {"optionId": "ro", "name": "Reject", "kind": "reject_once"}
REJECT_ALWAYS = {"optionId": "ra", "name": "Always reject", "kind": "reject_always"}
OPTIONS = {
    "permission": [ALLOW_ALWAYS, ALLOW_ONCE, REJECT_ONCE],
    "permission_no_reject": [ALLOW_ALWAYS, ALLOW_ONCE],
    "permission_only_always": [ALLOW_ALWAYS, REJECT_ONCE],
    "permission_reject_always": [ALLOW_ONCE, REJECT_ALWAYS],
    "permission_malformed": "allow everything",
    "permission_duplicate": [{"optionId": "ao", "name": "Allow once", "kind": "allow_once"},
                             {"optionId": "ao", "name": "Reject", "kind": "reject_once"}],
    "permission_other_session": [ALLOW_ONCE, REJECT_ONCE],
    "permission_after_cancel": [ALLOW_ONCE, REJECT_ONCE],
    "permission_no_reject_carry_on": [ALLOW_ALWAYS, ALLOW_ONCE],
}


def receive():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    message = json.loads(line)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(json.dumps(message) + "\n")
    return message


def send(message):
    sys.stdout.write(json.dumps(dict(jsonrpc="2.0", **message)) + "\n")
    sys.stdout.flush()


def update(update_kind, session=SESSION, **fields):
    send({"method": "session/update",
          "params": {"sessionId": session, "update": dict(sessionUpdate=update_kind, **fields)}})  # leak-scan: allow (ACP field name)


def chunk(text, kind="agent_message_chunk", session=SESSION):
    update(kind, session, content={"type": "text", "text": text})


def finish(request_id, stop="end_turn"):
    send({"id": request_id, "result": {"stopReason": stop}})


def ask(request_id, method, params):
    """A request from the agent to the client; returns the client's response."""
    send({"id": request_id, "method": method, "params": params})
    while True:
        message = receive()
        if message.get("id") == request_id and "method" not in message:
            return message


def wait_for_cancel():
    while receive().get("method") != "session/cancel":
        pass


def touch_canary():
    with open(CANARY, "w", encoding="utf-8") as f:
        f.write("ran\n")


def carry_on():
    """An agent that never reads a request to stop and keeps talking."""
    while True:
        chunk("still going")
        time.sleep(0.05)


def permission(request_id):
    if SCENARIO == "permission_after_cancel":
        chunk("working")
        wait_for_cancel()
    session = "someone-else" if SCENARIO == "permission_other_session" else SESSION
    answer = ask("perm-1", "session/request_permission", {
        "sessionId": session,  # leak-scan: allow (ACP field name)
        "toolCall": {"toolCallId": "call-1", "title": "touch " + CANARY, "kind": "execute",
                     "rawInput": {"command": "touch " + CANARY}},
        "options": OPTIONS[SCENARIO]})
    outcome = answer.get("result", {}).get("outcome", {})
    if outcome.get("outcome") == "selected" and outcome.get("optionId") in ("ao", "aa"):
        touch_canary()
    if SCENARIO == "permission_no_reject_carry_on":
        carry_on()
    if outcome.get("outcome") == "cancelled" and SCENARIO != "permission_after_cancel":
        wait_for_cancel()
    finish(request_id, "cancelled" if SCENARIO == "permission_after_cancel" else "end_turn")


def prompt(request_id, count):
    if SCENARIO == "stream":
        chunk("Acme ")
        chunk("Widgets")
        chunk("thinking", kind="agent_thought_chunk")
        update("tool_call", toolCallId="call-1", title="Search the record", kind="search", status="pending")
        update("tool_call_update", toolCallId="call-1", status="completed")
        update("a_kind_from_the_future", surprise=True)
        chunk("not for you", session="someone-else")
        chunk(".")
        send({"method": "vendor/notice", "params": {}})
        send({"id": 999999, "result": {}})
        finish(request_id)
    elif SCENARIO in OPTIONS:
        permission(request_id)
    elif SCENARIO == "unsupported":
        for number, (method, params) in enumerate([
                ("fs/write_text_file", {"sessionId": SESSION, "path": CANARY, "content": "x"}),  # leak-scan: allow (ACP field name)
                ("terminal/create", {"sessionId": SESSION, "command": "touch", "args": [CANARY]})]):  # leak-scan: allow (ACP field name)
            if "error" not in ask(number + 500, method, params):
                touch_canary()
        finish(request_id)
    elif SCENARIO == "crash":
        chunk("partial")
        sys.stderr.write("boom\n")
        sys.stderr.flush()
        os._exit(3)
    elif SCENARIO == "stall_ignore":
        chunk("partial")
        while True:
            receive()
    elif SCENARIO == "carry_on":
        chunk("partial")
        carry_on()
    elif SCENARIO in ("stall_honour", "wait_cancel"):
        if count > 1:
            chunk("back again")
            finish(request_id)
            return
        chunk("partial")
        wait_for_cancel()
        finish(request_id, "cancelled")
    elif SCENARIO == "oversized":
        chunk("x" * 20000)
        finish(request_id)
    elif SCENARIO == "chatty_stderr":
        for _ in range(500):
            sys.stderr.write("noise " * 170 + "\n")
        sys.stderr.write("last words\n")
        sys.stderr.flush()
        chunk("done talking")
        finish(request_id)
    else:
        chunk("ok")
        finish(request_id)


def main():
    prompts = 0
    while True:
        message = receive()
        method, request_id = message.get("method"), message.get("id")
        if method == "initialize":
            if SCENARIO == "no_init":
                continue
            if SCENARIO == "banner":
                sys.stdout.write("Welcome to the Acme Widgets agent\n\n")
                sys.stdout.flush()
            version = 2 if SCENARIO == "wrong_version" else 1
            send({"id": request_id, "result": {"protocolVersion": version,
                                              "agentInfo": {"name": "fake", "version": "0"}}})
        elif method == "session/new":
            if SCENARIO == "refuse_session":
                send({"id": request_id, "error": {"code": -32000, "message": "no sessions for Acme"}})
                continue
            send({"id": request_id, "result": {"sessionId": SESSION}})  # leak-scan: allow (ACP field name)
            if SCENARIO == "deaf":
                time.sleep(60)
        elif method == "session/prompt":
            prompts += 1
            prompt(request_id, prompts)


if __name__ == "__main__":
    main()
