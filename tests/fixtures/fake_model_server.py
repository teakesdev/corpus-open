"""A stand-in for a model provider, for tests/test_hermes_contract.py. Standard library only.

It is an OpenAI-compatible endpoint on 127.0.0.1 that follows a script, so a real agent program can
be driven through a whole turn without anything being sent to a real provider. It keeps what the
agent sent: which tools the model was offered and the instructions it was given.

The reply is decided by the last user message:

    CALL <part of a tool name> <json arguments>    a call to the first offered tool whose name has that part
    RAWCALL <exact tool name> <json arguments>     a call to that name, offered or not
    SLOW ...                                       forty words, one a second, then the plain reply
    anything else                                  a plain reply saying how many tools were offered

After a tool result it replies with the start of that result. Everything here is invented.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "stand-in-model"


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _arguments(raw):
    try:
        value = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def decide(messages, names):
    """(tool call or None, reply text or None, slow)."""
    last = messages[-1] if messages else {}
    said = text_of(last.get("content")).strip()
    if last.get("role") == "tool":
        return None, "TOOL RESULT: " + said[:400], False
    if last.get("role") == "user":
        if "RAWCALL " in said:
            name, _, raw = said[said.rfind("RAWCALL ") + 8:].strip().partition(" ")
            return (name, _arguments(raw)), None, False
        if "CALL " in said:
            part, _, raw = said[said.rfind("CALL ") + 5:].strip().partition(" ")
            hit = next((n for n in names if n and part in n), None)
            if hit is None:
                return None, "NO TOOL MATCHING %s." % part, False
            return (hit, _arguments(raw)), None, False
    return None, "Plain reply from the stand-in model. Tools offered: %d." % len(names), "SLOW" in said


class FakeModel:
    """`FakeModel(port).start()`; then `.url`, `.calls` (one dict per model call) and `.notes`."""

    def __init__(self, port=0):
        self._lock = threading.Lock()
        self.calls, self.notes, self.other = [], [], []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _json(self, obj, status=200):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                owner._keep(owner.other, "GET " + self.path)
                if self.path.rstrip("/").endswith("/models"):
                    return self._json({"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "tests"}]})
                self._json({"error": {"message": "not here"}}, 404)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if "chat/completions" not in self.path:
                    owner._keep(owner.other, "POST " + self.path)
                    return self._json({"error": {"message": "the stand-in only speaks chat completions"}}, 404)
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {}
                messages = body.get("messages") or []
                names = [(t.get("function") or t).get("name") for t in body.get("tools") or []]
                system = " ".join(text_of(m.get("content")) for m in messages if m.get("role") in ("system", "developer"))
                call, reply, slow = decide(messages, names)
                owner._keep(owner.calls, {
                    "stream": bool(body.get("stream")), "tool_names": names, "system": system,
                    "roles": [m.get("role") for m in messages],
                    "last": text_of((messages[-1] if messages else {}).get("content")), "call": call})
                stamp, ident = int(time.time()), "chatcmpl-standin%d" % int(time.time() * 1000)
                usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
                if call:
                    message = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": "call_standin1", "type": "function",
                        "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}
                    finish = "tool_calls"
                else:
                    message, finish = {"role": "assistant", "content": reply}, "stop"
                if not body.get("stream"):
                    return self._json({"id": ident, "object": "chat.completion", "created": stamp, "model": MODEL,
                                       "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                                       "usage": usage})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def chunk(delta, finish_reason=None, choices=True):
                    obj = {"id": ident, "object": "chat.completion.chunk", "created": stamp, "model": MODEL,
                           "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}] if choices else [],
                           "usage": None if choices else usage}
                    self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode())
                    self.wfile.flush()

                try:
                    chunk({"role": "assistant", "content": None if call else ""})
                    if call:
                        chunk({"tool_calls": [dict(message["tool_calls"][0], index=0)]})
                    else:
                        for i in range(40) if slow else ():
                            chunk({"content": "tick%d " % i})
                            time.sleep(1)
                        for word in reply.split(" "):
                            chunk({"content": word + " "})
                    chunk({}, finish)
                    chunk({}, choices=False)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except OSError:
                    owner._keep(owner.notes, "the caller hung up mid-answer")
                    return
                if slow:
                    owner._keep(owner.notes, "the slow answer ran to its end")

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.url = "http://127.0.0.1:%d/v1" % self.port
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _keep(self, where, what):
        with self._lock:
            where.append(what)

    def seen(self):
        """Copies of (calls, notes), safe to read while the server runs."""
        with self._lock:
            return list(self.calls), list(self.notes)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)
