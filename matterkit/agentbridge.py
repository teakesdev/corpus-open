"""The agent bridge: a client for the Agent Client Protocol (ACP), used to drive an AI agent process.

The local web server can start an agent (for example `hermes acp`), open a session, send a question
and read the reply as it arrives. ACP is JSON-RPC 2.0, one object per line, over the agent's stdin
and stdout; stderr is the agent's own logging.

This is a safety boundary. Everything the agent sends is untrusted. The bridge passes text through
and otherwise refuses:

- it advertises no file and no terminal capability, and answers every request other than a
  permission request with "Method not found". Nothing here reads or writes a file for the agent or
  runs a command for it;
- a permission request is refused unless the policy returns exactly True, and even then only
  "allow once" is chosen, never "allow always";
- permission is only considered for the session being prompted, and never after a cancel.

The limit of this: the bridge can refuse only what the agent asks about. The agent is a separate
program with the person's own rights, and a tool it runs without asking is not stopped here.

Stop means stopped. A turn is asked to stop when the caller cancels it, when the caller stops
reading it, when the agent goes silent, or when a refusal could only be given as "cancelled". The
agent then has `cancel_grace` seconds to end the turn, and is killed if it does not. So however
prompt() ends, the turn is over or the agent is dead. An oversized line also kills it, and a crash
is reported with its exit code.

The bridge writes nothing to disk and logs no message contents. No network access of its own.
Standard library only: threads and pipes, so it also runs on Windows.

Threads: one reads stdout, one reads stderr, one writes stdin (so a stuck agent can never block the
caller). All protocol logic runs on the thread that called start(), new_session() or prompt().
Only cancel() and close() are meant to be called from another thread. Only the agent process itself
is terminated; processes the agent started are its own.
"""
import copy
import json
import os
import queue
import subprocess
import threading
import time

PROTOCOL_VERSION = 1

_CHUNK = 65536
_STDERR_KEEP = 64 * 1024
_MESSAGE_KEEP = 2000
_POLL = 0.1
_GONE_AFTER = 0.5  # a dead agent whose pipe is held open by its own child
_EOF = object()
_TOO_LONG = object()


class BridgeError(Exception):
    """Anything that went wrong between the bridge and the agent."""


class AgentExited(BridgeError):
    """The agent process is gone."""

    def __init__(self, returncode, stderr_tail=""):
        super().__init__("the agent process exited (return code %s)" % returncode)
        self.returncode = returncode
        self.stderr_tail = stderr_tail


class AgentStalled(BridgeError):
    """The agent went silent, or did not stop when asked. `killed` says whether it had to be killed."""

    def __init__(self, killed):
        super().__init__("the agent did not respond in time" + (" and was killed" if killed else ""))
        self.killed = killed


class ProtocolError(BridgeError):
    """The agent did not speak the protocol."""


class AgentRefused(BridgeError):
    """The agent answered one of our requests with a JSON-RPC error."""

    def __init__(self, code, message):
        super().__init__("the agent refused the request: %s (%s)" % (message, code))
        self.code = code
        self.message = message


def refuse_all(request: dict) -> bool:
    """The default permission policy: nothing is allowed."""
    return False


def _text(value):
    return value if isinstance(value, str) else None


def _mcp_server(entry):
    """One MCP server in the ACP shape, or ValueError."""
    if not isinstance(entry, dict) or set(entry) - {"name", "command", "args", "env"}:
        raise ValueError("an MCP server is a dict of name, command, args and env")
    name, command = entry.get("name"), entry.get("command")
    args, env = entry.get("args", []), entry.get("env", {})
    if not (isinstance(name, str) and name and isinstance(command, str) and command):
        raise ValueError("an MCP server needs a name and a command")
    if not (isinstance(args, (list, tuple)) and all(isinstance(a, str) for a in args)):
        raise ValueError("MCP server args must be a list of strings")
    if not (isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())):
        raise ValueError("MCP server env must be a dict of strings")
    return {"name": name, "command": command, "args": list(args),
            "env": [{"name": k, "value": v} for k, v in env.items()]}


class AgentBridge:
    def __init__(self, argv, *, cwd, env=None, permission_policy=refuse_all, stall_timeout=300.0,
                 cancel_grace=5.0, request_timeout=30.0, max_line=8 * 1024 * 1024,
                 client_name="corpus-open", client_version="0"):
        if not (isinstance(argv, (list, tuple)) and argv and all(isinstance(a, str) for a in argv)):
            raise ValueError("argv must be a non-empty list of strings, never a command line")
        self._argv = list(argv)
        self._cwd = cwd
        self._env = env
        self._policy = permission_policy
        self._stall_timeout = stall_timeout
        self._cancel_grace = cancel_grace
        self._request_timeout = request_timeout
        self._max_line = max_line
        self._client = {"name": client_name, "version": client_version}

        self._proc = None
        self._threads = []
        self._inbox = queue.Queue(maxsize=64)
        self._outbox = queue.Queue(maxsize=256)
        self._closing = threading.Event()
        self._write_failed = threading.Event()
        self._busy = threading.Lock()        # one request or turn at a time
        self._state = threading.Lock()       # _turn, _cancelled, _stop_by, _next_id
        self._closer = threading.Lock()
        self._stderr_lock = threading.Lock()
        self._stderr = bytearray()
        self._turn = None
        self._cancelled = False
        self._stop_by = None                 # when a turn that was asked to stop must have ended
        self._next_id = 0
        self._dead = None                    # (returncode, stderr_tail) once the agent is gone
        self._ignored = 0
        self._sessions = {}                  # id -> what session/new returned

    # ----- public -----

    @property
    def alive(self):
        return (self._proc is not None and self._dead is None and not self._closing.is_set()
                and self._proc.poll() is None)

    @property
    def ignored_lines(self):
        return self._ignored

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def start(self) -> dict:
        """Start the agent and shake hands. Returns the agent's initialize result."""
        self._acquire()
        try:
            if self._closing.is_set() or self._proc is not None:
                raise BridgeError("this bridge was already started or closed")
            try:
                self._spawn()
                result = self._request("initialize", {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                           "terminal": False},
                    "clientInfo": self._client})
                version = result.get("protocolVersion")
                if type(version) is not int or version != PROTOCOL_VERSION:
                    self._kill_and_bury()
                    raise ProtocolError("the agent speaks a different protocol version")
            except BaseException:
                self.close()
                raise
            return result
        finally:
            self._busy.release()

    def new_session(self, cwd, mcp_servers=()) -> str:
        if not (isinstance(cwd, str) and os.path.isabs(cwd)):
            raise ValueError("the session folder must be an absolute path")
        if not isinstance(mcp_servers, (list, tuple)):
            raise ValueError("mcp_servers must be a list")
        servers = [_mcp_server(entry) for entry in mcp_servers]
        self._acquire()
        try:
            self._check_usable()
            result = self._request("session/new", {"cwd": cwd, "mcpServers": servers})
            session_id = result.get("sessionId")
            if not (isinstance(session_id, str) and session_id):
                raise ProtocolError("the agent gave no session id")
            self._sessions[session_id] = result
            return session_id
        finally:
            self._busy.release()

    def session_info(self, session_id) -> dict:
        """A copy of what the agent returned when it made this session; {} for any other id."""
        return copy.deepcopy(self._sessions.get(session_id, {}))

    def prompt(self, session_id, text):
        """Send one question and yield events until {"type": "done", "stop_reason": ...}.

        Keep reading until it ends, or close the generator: closing it early stops the turn. However
        this ends, the turn is over or the agent has been killed. A turn that is neither read nor
        closed is not watched.
        """
        if not (isinstance(session_id, str) and isinstance(text, str)):
            raise ValueError("session_id and text must be strings")
        self._acquire()
        finished = False
        try:
            self._check_usable()
            with self._state:
                self._turn, self._cancelled, self._stop_by = session_id, False, None
                request_id = self._send_request("session/prompt", {
                    "sessionId": session_id, "prompt": [{"type": "text", "text": text}]})  # leak-scan: allow (ACP field name)
            quiet_by = time.monotonic() + self._stall_timeout
            stalled = False
            while True:
                stop_by = self._stop_by
                message = self._receive(quiet_by if stop_by is None else stop_by)
                if message is not None and self._answers(message, request_id):
                    finished = True
                    break
                if message is not None:
                    for event in self._handle(message):
                        paused = time.monotonic()
                        yield event
                        self._give_back(time.monotonic() - paused)  # the caller's time is not the agent's
                    quiet_by = time.monotonic() + self._stall_timeout
                stop_by = self._stop_by
                if stop_by is None:
                    if message is None:  # silence: ask it to stop
                        stalled = True
                        self._stop_turn(session_id)
                elif time.monotonic() >= stop_by:  # it was asked to stop and did not
                    self._kill_and_bury()
                    raise AgentStalled(killed=True)
            if stalled:
                raise AgentStalled(killed=False)
            stop = self._result(message).get("stopReason")
            if not isinstance(stop, str):
                raise ProtocolError("the agent ended the turn without a stop reason")
        finally:
            if not finished and self.alive:
                self._abandon(session_id, request_id)
            with self._state:
                self._turn, self._stop_by = None, None
            self._busy.release()
        yield {"type": "done", "stop_reason": stop}

    def cancel(self, session_id) -> None:
        """Ask the agent to stop the turn. Safe from another thread while prompt() runs.

        If it is the turn being read, the agent has cancel_grace to end it before it is killed.
        """
        if self._proc is None:
            raise BridgeError("the agent was not started")
        if self._dead is not None or self._closing.is_set() or self._proc.poll() is not None:
            raise AgentExited(*(self._dead or (self._proc.poll(), self._stderr_tail())))
        with self._state:
            if session_id == self._turn:
                self._mark_cancelled()
            self._notify("session/cancel", {"sessionId": session_id})  # leak-scan: allow (ACP field name)

    def close(self) -> None:
        """Stop the agent. Safe to call twice, from another thread, or after a crash."""
        with self._closer:
            self._closing.set()
            proc = self._proc
            if proc is None:
                return
            # The writer thread closes stdin when it sees _closing; a polite agent then exits.
            for stop in (None, proc.terminate, proc.kill):
                try:
                    if stop is not None:
                        stop()
                    proc.wait(timeout=1.0 if stop != proc.kill else 5.0)
                    break
                except (OSError, subprocess.TimeoutExpired):
                    continue
            for thread in self._threads:
                thread.join(0.5)

    # ----- process and pipes -----

    def _spawn(self):
        try:
            self._proc = subprocess.Popen(self._argv, cwd=self._cwd, env=self._env, shell=False, bufsize=0,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE)
        except (OSError, ValueError) as error:
            raise BridgeError("could not start the agent: %s" % error) from error
        for target in (self._read_stdout, self._read_stderr, self._write_stdin):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def _deliver(self, item):
        while not self._closing.is_set():
            try:
                self._inbox.put(item, timeout=_POLL)
                return
            except queue.Full:
                continue

    def _read_stdout(self):
        """Turn stdout into lines. No protocol logic here."""
        pipe = self._proc.stdout
        buffer = bytearray()
        try:
            while True:
                data = os.read(pipe.fileno(), _CHUNK)
                if not data:
                    break
                searched = len(buffer)
                buffer += data
                start = 0
                end = buffer.find(b"\n", searched)
                while end >= 0:
                    if end - start > self._max_line:
                        self._deliver(_TOO_LONG)
                        return
                    self._deliver(bytes(buffer[start:end]))
                    start = end + 1
                    end = buffer.find(b"\n", start)
                del buffer[:start]
                if len(buffer) > self._max_line:
                    self._deliver(_TOO_LONG)
                    return
            if buffer:
                self._deliver(bytes(buffer))
        except OSError:
            pass
        finally:
            self._deliver(_EOF)
            pipe.close()

    def _read_stderr(self):
        pipe = self._proc.stderr
        try:
            while True:
                data = os.read(pipe.fileno(), _CHUNK)
                if not data:
                    break
                with self._stderr_lock:
                    self._stderr += data
                    del self._stderr[:-_STDERR_KEEP]
        except OSError:
            pass
        finally:
            pipe.close()

    def _write_stdin(self):
        """The only code that touches stdin, so a blocked write blocks only this thread."""
        pipe = self._proc.stdin
        try:
            while True:
                try:
                    line = self._outbox.get(timeout=_POLL)
                except queue.Empty:
                    if self._closing.is_set():
                        break
                    continue
                view = memoryview(line)
                while view:
                    view = view[pipe.write(view) or 0:]
        except (OSError, ValueError):
            self._write_failed.set()
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    def _stderr_tail(self):
        with self._stderr_lock:
            return self._stderr.decode("utf-8", "replace")[-_STDERR_KEEP:]

    def _kill_and_bury(self):
        """Kill the agent and remember that it is gone."""
        try:
            self._proc.kill()
            self._proc.wait(timeout=5.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self._bury()

    def _bury(self):
        """Record the exit and return the exception to raise."""
        if self._dead is None:
            try:
                self._proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:  # it closed its output but kept running
                self._proc.kill()
                try:
                    self._proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    pass
            if len(self._threads) > 1:
                self._threads[1].join(0.5)  # let the last of stderr arrive
            self._dead = (self._proc.returncode, self._stderr_tail())
        return AgentExited(*self._dead)

    # ----- protocol -----

    def _acquire(self):
        if not self._busy.acquire(blocking=False):
            raise BridgeError("the bridge is busy with another request or prompt")

    def _check_usable(self):
        if self._proc is None:
            raise BridgeError("the agent was not started")
        if self._dead is not None:
            raise AgentExited(*self._dead)
        if self._closing.is_set():
            raise self._bury()

    def _send(self, message):
        line = json.dumps(dict(jsonrpc="2.0", **message), separators=(",", ":")).encode("ascii") + b"\n"
        try:
            self._outbox.put(line, timeout=self._cancel_grace)
        except queue.Full:  # hundreds of messages unread: the agent is not listening
            self._write_failed.set()

    def _notify(self, method, params):
        self._send({"method": method, "params": params})

    def _send_request(self, method, params):
        """Call with _state held."""
        self._next_id += 1
        self._send({"id": self._next_id, "method": method, "params": params})
        return self._next_id

    def _request(self, method, params):
        with self._state:
            request_id = self._send_request(method, params)
        deadline = time.monotonic() + self._request_timeout
        while True:
            message = self._receive(deadline)
            if message is not None:
                if self._answers(message, request_id):
                    return self._result(message)
                self._handle(message)  # no turn is running, so there are no events to give
            if message is None or time.monotonic() >= deadline:
                self._kill_and_bury()
                raise AgentStalled(killed=True)

    def _mark_cancelled(self):
        """The running turn was asked to stop and now has cancel_grace to end. Call with _state held."""
        self._cancelled = True
        if self._stop_by is None:
            self._stop_by = time.monotonic() + self._cancel_grace

    def _stop_turn(self, session_id):
        """Ask the agent to stop the running turn, once."""
        with self._state:
            if not self._cancelled:
                self._notify("session/cancel", {"sessionId": session_id})  # leak-scan: allow (ACP field name)
            self._mark_cancelled()

    def _give_back(self, seconds):
        with self._state:
            if self._stop_by is not None:
                self._stop_by += seconds

    def _abandon(self, session_id, request_id):
        """The caller stopped reading before the turn ended: stop the turn, or failing that the agent.

        Never raises a BridgeError: a close or another exception is already on its way out.
        """
        try:
            self._stop_turn(session_id)
            while True:
                message = self._receive(self._stop_by)
                if message is not None and self._answers(message, request_id):
                    return
                if message is None or time.monotonic() >= self._stop_by:
                    self._kill_and_bury()
                    return
                self._handle(message)  # a permission request is answered "cancelled" now
        except BridgeError:
            pass

    def _receive(self, deadline):
        """The next JSON-RPC message, or None once the deadline passes with nothing to read.

        A turn that was asked to stop has a nearer deadline of its own, which cancel() can set from
        another thread while this waits.
        """
        gone_since = None
        while True:
            if self._closing.is_set():
                raise self._bury()
            stop_by = self._stop_by
            until = deadline if stop_by is None else min(deadline, stop_by)
            wait = min(_POLL, until - time.monotonic())
            try:
                item = self._inbox.get(timeout=wait) if wait > 0 else self._inbox.get_nowait()
            except queue.Empty:
                now = time.monotonic()
                if self._write_failed.is_set() or self._proc.poll() is not None:
                    gone_since = gone_since or now
                    if now - gone_since >= _GONE_AFTER:
                        raise self._bury()
                if now >= until:
                    return None
                continue
            if item is _EOF:
                raise self._bury()
            if item is _TOO_LONG:
                self._kill_and_bury()
                raise ProtocolError("the agent sent a line longer than the limit")
            if item.strip():
                try:
                    message = json.loads(item)
                except (ValueError, RecursionError):
                    message = None
                if not isinstance(message, dict):
                    self._ignored += 1
                elif "method" in message or "id" in message:
                    return message
            if time.monotonic() >= until:
                return None

    @staticmethod
    def _answers(message, request_id):
        return "method" not in message and type(message.get("id")) is int and message["id"] == request_id

    @staticmethod
    def _result(message):
        error = message.get("error")
        if error is not None:
            error = error if isinstance(error, dict) else {}
            raise AgentRefused(error.get("code"), str(error.get("message", ""))[:_MESSAGE_KEEP])
        result = message.get("result")
        if not isinstance(result, dict):
            raise ProtocolError("the agent sent a response without a result")
        return result

    def _handle(self, message):
        """Deal with anything that is not the awaited response. Returns the events to yield."""
        method, params = message.get("method"), message.get("params")
        params = params if isinstance(params, dict) else {}
        if "method" not in message:
            return []  # a response to nothing we are waiting for
        if "id" not in message:
            return self._update(params) if method == "session/update" else []
        request_id = message["id"]
        if not isinstance(request_id, (str, int, float)):
            request_id = None
        if method == "session/request_permission":
            return self._permission(request_id, params)
        self._send({"id": request_id, "error": {"code": -32601, "message": "Method not found"}})
        return [{"type": "refused", "what": "method", "method": str(method)[:_MESSAGE_KEEP]}]

    def _update(self, params):
        update = params.get("update")
        if self._turn is None or params.get("sessionId") != self._turn or not isinstance(update, dict):
            return []
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            content = update.get("content")
            if (isinstance(content, dict) and content.get("type") == "text"
                    and isinstance(content.get("text"), str)):
                return [{"type": "text" if kind == "agent_message_chunk" else "thought",
                         "text": content["text"]}]
        elif kind in ("tool_call", "tool_call_update"):
            event = {"type": "tool_call" if kind == "tool_call" else "tool_update",
                     "id": _text(update.get("toolCallId")), "title": _text(update.get("title"))}
            if kind == "tool_call":
                event["kind"] = _text(update.get("kind"))
            event["status"] = _text(update.get("status"))
            return [event]
        return []

    def _permission(self, request_id, params):
        """Answer a permission request. Anything doubtful is a refusal."""
        call, options = params.get("toolCall"), params.get("options")
        session_id = _text(params.get("sessionId"))
        well_formed = (isinstance(call, dict) and isinstance(options, list)
                       and all(isinstance(o, dict) and isinstance(o.get("optionId"), str)
                               and isinstance(o.get("kind"), str) for o in options)
                       and len({o["optionId"] for o in options}) == len(options))
        call = call if isinstance(call, dict) else {}
        event = {"title": _text(call.get("title")), "kind": _text(call.get("kind")),
                 "id": _text(call.get("toolCallId"))}
        first = {}
        for option in options if well_formed else []:
            first.setdefault(option["kind"], option["optionId"])

        in_turn = self._turn is not None and session_id == self._turn
        allowed = False
        if well_formed and in_turn and not self._cancelled and "allow_once" in first:
            try:
                allowed = self._policy(params) is True
            except Exception:
                allowed = False
        # A cancel may have arrived while the policy was deciding.
        chosen = None
        if allowed and not self._cancelled:
            chosen = first["allow_once"]
        else:
            allowed = False
            if in_turn and not self._cancelled:
                chosen = first.get("reject_once", first.get("reject_always"))

        outcome = {"outcome": "cancelled"} if chosen is None else {"outcome": "selected", "optionId": chosen}
        self._send({"id": request_id, "result": {"outcome": outcome}})
        if chosen is None:  # "cancelled" has to be true: stop the turn it belongs to
            target = session_id or self._turn
            if target is not None and target == self._turn:
                self._stop_turn(target)
            elif target:
                self._notify("session/cancel", {"sessionId": target})  # leak-scan: allow (ACP field name)
        if allowed:
            return [dict(type="allowed", **event)]
        return [dict(type="refused", what="permission", **event)]
