"""Extra scripted agents for tests/test_webui_assistant.py, for cases fake_acp_agent.py lacks.

Run as `python -u fake_acp_agent_panel.py <scenario> <log_path>`, like fake_acp_agent.py, whose
helpers it reuses. Everything here is invented.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fake_acp_agent as base  # noqa: E402  (it reads the scenario and log path from argv)

SCENARIO = base.SCENARIO


def prompt(request_id, count):
    if SCENARIO == "refuse_prompt" and count == 1:
        base.send({"id": request_id, "error": {"code": -32000, "message": "Acme refused " + "x" * 1000}})
        return
    if SCENARIO == "surrogate":  # half a character: legal in JSON, not encodable as UTF-8
        base.chunk("bad \ud800 text")
        base.update("tool_call", toolCallId="c\udfff", title="t\ud800", kind="k", status="pending")
    elif SCENARIO == "thoughts":
        for _ in range(3):
            base.chunk("private musing", kind="agent_thought_chunk")
        base.chunk("answer")
        base.chunk("private musing", kind="agent_thought_chunk")
    elif SCENARIO == "no_stop_reason":
        base.send({"id": request_id, "result": {}})
        return
    elif SCENARIO == "say":  # whatever the test wrote down, in pieces that split words
        with open(os.environ["FAKE_AGENT_SAY"], encoding="utf-8") as f:
            words = f.read()
        for start in range(0, len(words), 7):
            base.chunk(words[start:start + 7])
    else:
        base.chunk("ok")
    base.finish(request_id)


def main():
    prompts = 0
    while True:
        message = base.receive()
        method, request_id = message.get("method"), message.get("id")
        if method == "initialize":
            base.send({"id": request_id, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            base.send({"id": request_id, "result": {"sessionId": base.SESSION}})  # leak-scan: allow (ACP field name)
            if SCENARIO == "idle_exit":
                time.sleep(0.3)
                sys.stderr.write("idle boom\n")
                sys.stderr.flush()
                os._exit(4)
        elif method == "session/prompt":
            prompts += 1
            prompt(request_id, prompts)


if __name__ == "__main__":
    main()
