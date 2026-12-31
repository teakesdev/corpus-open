"""The assistant panel of the local UI: a person asks an AI agent about the open case.

matterkit.webui calls this; matterkit.agentbridge drives the agent process. One session is one
person's conversation about one case. A worker thread per session owns the bridge; request threads
only call the bridge's cancel() and close(), and never while holding the lock here.

- Nothing starts until the person has accepted the engine's notice: who receives what is sent.
- The agent works in a new empty folder, never the case folder, and reaches the case only through
  the case's MCP server.
- What the agent says is untrusted and is passed on as plain text. Its thoughts are not passed on,
  and its stderr never goes into an event.
- After an answer, its quotations are checked against the case's documents and then its citations
  are looked up (both matterkit.replycheck); each result follows as one more event.

Nothing here is kept on disk. Standard library only.
"""
import collections
import hashlib
import itertools
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

from . import agentbridge, replycheck
from .replycheck import clean as _clean

MAX_TEXT = 20000      # characters in one question
CHECK_KEEP = 20000    # characters of a reply to an engine's own check
CHECK_SECONDS = 60.0  # how long the check of one answer's quotations may take
CITE_SECONDS = 45.0   # how long looking up one answer's citations may take
TITLE_KEEP = 200      # characters of a tool's title rewritten by an engine
NOT_READY_KEEP = 300  # characters of why an engine was not ready
MAX_WAIT = 25         # seconds one events() call may wait
MAX_EVENTS = 20000    # kept per session
MAX_KEPT = 4_000_000  # characters of events kept per session; the oldest go first
FAILED_KEEP = 300     # characters of the agent's own words about a refused answer
_IDLE_CHECK = 0.5     # how often a waiting worker looks whether its agent is still there
_JOIN = 10.0          # seconds stop() waits for a worker
_ENGINE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")

MCP_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "matter-mcp.py")

NOTICE = ("The assistant is a separate AI program on this computer: {name}. When you ask it something, "
          "your question and whatever it reads from this case to answer are sent to {provider}. That "
          "program may also keep its own record of the conversation on this computer. Nothing has been "
          "sent yet, and nothing is sent until you choose Start. After each answer, Matter Kit checks a "
          "quotation against your documents when the answer names the document it comes from, and looks "
          "up the answer's citations. To look one up it sends the citation alone, and nothing else from "
          "your case: citations to cases go to CourtListener when you have saved a CourtListener key, and "
          "citations to laws go to Corpus (corpuslaw.us). Case law lookups shows how to turn these off for "
          "a case. A citation that is found can still be wrong for the point it is cited for, and Matter "
          "Kit cannot tell whether an answer is right, so check every quote and citation yourself. It is "
          "not a lawyer, and this is not legal advice.")

ENDED = {
    "stopped": "The assistant was turned off.",
    "exited": "The assistant stopped unexpectedly.",
    "stalled": "The assistant stopped responding, so it was shut down.",
    "failed": "The assistant could not be started. Is {name} installed on this computer?",
    "protocol": "The assistant answered in a way Matter Kit does not understand, so it was shut down.",
}

_FIELDS = {"tool_call": ("id", "title", "kind", "status"), "tool_update": ("id", "title", "status"),
           "allowed": ("title", "kind", "id"), "text": ("text",)}


# A check that could not be made, and the fields a "checked" event may carry.
_CHECKED = {"state": "failed", "exact": 0, "problems": 0, "unchecked": 0, "items": [], "more": 0, "cut": False}

# The same for a citation lookup and its "cited" event.
_CITED = {"state": "failed", "found": 0, "problems": 0, "unlooked": 0, "items": [], "more": 0, "notes": [],
          "sent": {}, "cut": False}


class EngineNotReady(Exception):
    """An engine cannot be used now. The message is plain words for the person, written by Matter
    Kit's own code, never the agent's text."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class _NotStarted(Exception):
    """An engine's own step failed in a way it did not explain."""


@dataclass(frozen=True)
class Engine:
    """An agent program the person may choose."""
    id: str
    name: str      # shown to the person
    provider: str  # who receives what is sent, in words
    argv: tuple    # the agent command, never a shell line
    env: dict | None = None  # None: the server's own environment
    permission_policy: object = agentbridge.refuse_all
    prepare: object = None         # () -> None, run before the agent is started
    check: object = None           # (ask, info) -> None, run before the conversation is ready
    bridge_options: dict | None = None  # over the Assistant's own
    tool_words: object = None      # (title) -> str, how a tool's title is shown

    def __post_init__(self):
        if not (isinstance(self.id, str) and _ENGINE_ID.fullmatch(self.id)):
            raise ValueError("an engine id is 1-32 of a-z, 0-9 and '-', starting with a letter")
        if not (isinstance(self.argv, tuple) and self.argv and all(isinstance(a, str) for a in self.argv)):
            raise ValueError("argv must be a non-empty tuple of strings, never a command line")
        for name in ("prepare", "check", "tool_words"):
            if getattr(self, name) is not None and not callable(getattr(self, name)):
                raise ValueError(f"{name} must be a function or None")
        if self.bridge_options is not None and not isinstance(self.bridge_options, dict):
            raise ValueError("bridge_options must be a dict or None")

    def notice(self) -> str:
        return NOTICE.format(name=self.name, provider=self.provider)

    def notice_id(self) -> str:
        return hashlib.sha256(self.notice().encode("utf-8")).hexdigest()[:16]


class AssistantError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def case_mcp_servers(case_path):
    """The default: matter-mcp.py over the one case."""
    if not os.path.isfile(MCP_SCRIPT):
        raise FileNotFoundError(MCP_SCRIPT)
    return [{"name": "corpus", "command": sys.executable, "args": [MCP_SCRIPT], "env": {"MATTER_DIR": case_path}}]


def _weight(value):
    """The characters an event holds, those in a list of quotations too."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(map(_weight, value.values()))
    if isinstance(value, list):
        return sum(map(_weight, value))
    return 0


class _Session:
    """One conversation. Every field is read and written with Assistant._cond held, except that
    the worker thread alone calls the bridge (but for cancel() and close())."""

    def __init__(self, engine):
        self.engine = engine
        self.state = "starting"
        self.events = collections.deque()
        self.kept = 0               # characters in self.events
        self.next = 0
        self.question = None
        self.stop = False           # a stop was asked for
        self.cancel = False         # the answer under way was asked to stop
        self.bridge = None
        self.agent_session = None
        self.running = False        # an agent process may be running
        self.thread = None

    def view(self):
        return {"engine": self.engine.id, "state": self.state, "next": self.next}


class Assistant:
    def __init__(self, engines=(), *, mcp_servers=None, bridge_options=None, max_sessions=4,
                 # run after an answer; None turns that one off. reply_check(case_path, text) -> dict.
                 # cite_check(case_path, text, stopped) -> dict, where stopped() says to send nothing more
                 reply_check=replycheck.check, cite_check=replycheck.cites):
        self._reply_check, self._cite_check = reply_check, cite_check
        self._engines, self._find_engines = {}, None
        if callable(engines):  # asked again each time, for an engine that comes and goes
            self._find_engines, engines = engines, ()
        for engine in engines:
            if engine.id in self._engines:
                raise ValueError(f"two engines are called {engine.id!r}")
            self._engines[engine.id] = engine
        self._mcp_servers = mcp_servers or case_mcp_servers
        self._bridge_options = dict(bridge_options or {})
        self._max_sessions = max_sessions
        self._cond = threading.Condition()
        self._sessions = {}
        self._closed = False

    # -- what webui calls --

    def engines(self) -> list:
        return [{"id": e.id, "name": e.name, "provider": e.provider, "notice": e.notice(),
                 "notice_id": e.notice_id()} for e in self._current().values()]

    def offered(self) -> bool:
        """Whether there is any engine. A function given as the list may carry a cheaper answer as
        its `present` attribute, for a list that is costly to read."""
        if self._find_engines is None:
            return bool(self._engines)
        present = getattr(self._find_engines, "present", None)
        if present is None:
            return bool(self._current())
        try:
            return bool(present())
        except Exception as e:
            print(f"assistant: the list of assistants could not be read ({type(e).__name__})", file=sys.stderr)
            return False

    def _current(self) -> dict:
        """The engines there are now, by id."""
        if self._find_engines is None:
            return self._engines
        found = {}
        try:
            for engine in self._find_engines():
                found.setdefault(engine.id, engine)
        except Exception as e:
            print(f"assistant: the list of assistants could not be read ({type(e).__name__})", file=sys.stderr)
            return {}
        return found

    def session(self, key):
        with self._cond:
            s = self._sessions.get(key)
            return s and s.view()

    def start(self, key, case_path, engine_id, agreed) -> dict:
        engine = self._current().get(engine_id) if isinstance(engine_id, str) else None
        if engine is None:
            raise AssistantError(400, "That assistant isn't set up on this computer.")
        if not isinstance(agreed, str):
            raise AssistantError(400, "Read the notice and choose Start first.")
        if agreed != engine.notice_id():
            raise AssistantError(409, "The notice has changed. Reload the page and read it again.")
        with self._cond:
            if self._closed:
                raise AssistantError(409, "Matter Kit is closing.")
            old = self._sessions.get(key)
            if old is not None and old.state != "ended":
                raise AssistantError(409, "The assistant is already on for this case.")
            if sum(s.state != "ended" for s in self._sessions.values()) >= self._max_sessions:
                raise AssistantError(409, "Too many assistants are on. Turn one off first.")
            s = _Session(engine)
            s.thread = threading.Thread(target=self._run, args=(s, case_path), daemon=True)
            s.thread.start()  # it waits for the lock before doing anything
            self._sessions[key] = s
            self._cond.notify_all()
            return s.view()

    def ask(self, key, text) -> dict:
        with self._cond:
            s = self._sessions.get(key)
            if s is None or s.state != "ready" or s.stop:
                raise AssistantError(409, "The assistant isn't ready for a question.")
            if not isinstance(text, str) or not text.strip():
                raise AssistantError(400, "Type a question first.")
            if len(text) > MAX_TEXT:
                raise AssistantError(400, f"That question is too long. Keep it under {MAX_TEXT:,} characters.")
            s.question, s.cancel, s.state = text, False, "answering"
            self._add(s, "user", text=text)
            return s.view()

    def events(self, key, after=0, wait=0.0) -> dict:
        deadline = time.monotonic() + max(0.0, min(wait, MAX_WAIT))
        with self._cond:
            while True:
                s = self._sessions.get(key)
                if s is None:
                    return {"events": [], "session": None}
                new = []
                if s.events:  # numbers run without gaps, so the first one wanted is found by counting
                    skip = max(0, after - s.events[0]["n"] + 1)
                    new = list(itertools.islice(s.events, min(skip, len(s.events)), None))
                left = deadline - time.monotonic()
                if new or left <= 0 or self._closed:
                    return {"events": new, "session": s.view()}
                self._cond.wait(left)

    def cancel(self, key):
        with self._cond:
            s = self._sessions.get(key)
            if s is None or s.state != "answering":
                return s and s.view()
            s.cancel = True
            bridge, agent_session = s.bridge, s.agent_session
        self._cancel(bridge, agent_session)
        return self.session(key)

    def stop(self, key):
        with self._cond:
            s = self._sessions.get(key)
            if s is None:
                return None
        self._stop([s])
        with self._cond:
            return s.view()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            sessions = list(self._sessions.values())
            self._cond.notify_all()
        self._stop(sessions)

    def live(self) -> int:
        with self._cond:
            return sum(s.running for s in self._sessions.values())

    # -- stopping --

    @staticmethod
    def _cancel(bridge, agent_session):
        try:
            bridge.cancel(agent_session)
        except agentbridge.BridgeError:
            pass  # the agent is gone; the worker reports that

    def _stop(self, sessions):
        """End these sessions. An answer under way is asked to stop first, because an agent can be
        only a window onto a program that works on after the window shuts. The bridge gives a
        cancelled answer cancel_grace seconds and then kills the agent, so this cannot wait for ever."""
        with self._cond:
            sessions = [s for s in sessions if s.state != "ended"]
            answering = []
            for s in sessions:
                s.stop = True
                if s.state == "answering" and s.bridge is not None and s.agent_session is not None:
                    s.cancel = True  # the worker repeats a cancel that raced the question
                    answering.append((s, s.bridge, s.agent_session))
            idle = [s.bridge for s in sessions if s.bridge is not None and not s.cancel]
            self._cond.notify_all()
        for bridge in idle:
            bridge.close()
        for _, bridge, agent_session in answering:
            self._cancel(bridge, agent_session)
        longest = max((float(self._options(s.engine).get("cancel_grace", 5.0)) for s, _, _ in answering),
                      default=0.0)
        grace = time.monotonic() + longest + 1.0
        for s, _, _ in answering:
            s.thread.join(max(0.0, grace - time.monotonic()))
        with self._cond:
            bridges = [s.bridge for s in sessions if s.bridge is not None]
        for bridge in bridges:
            bridge.close()  # whatever is still there; closing twice is fine
        deadline = time.monotonic() + _JOIN
        for s in sessions:
            s.thread.join(max(0.0, deadline - time.monotonic()))

    # -- the worker --

    def _add(self, s, what_happened, /, **fields):
        """Call with _cond held. (A field may be called "kind", as a tool call's is.)"""
        s.next += 1
        event = dict({k: _clean(v) for k, v in fields.items()}, n=s.next, type=what_happened)
        s.events.append(event)
        s.kept += _weight(event)
        while len(s.events) > 1 and (len(s.events) > MAX_EVENTS or s.kept > MAX_KEPT):
            s.kept -= _weight(s.events.popleft())  # the page is given what is left
        self._cond.notify_all()

    def _emit(self, s, what_happened, /, state=None, **fields):
        with self._cond:
            if state:
                s.state = state
            self._add(s, what_happened, **fields)

    def _options(self, engine):
        return dict(self._bridge_options, **(engine.bridge_options or {}))

    def _run(self, s, case_path):
        scratch, bridge, reason, not_ready = None, None, "stopped", ""
        try:
            with self._cond:
                if s.stop:
                    return
            if s.engine.prepare is not None:
                self._getting_ready(s, s.engine.prepare)
                with self._cond:
                    if s.stop:  # asked for while it ran, which could not be interrupted
                        return
            scratch = tempfile.mkdtemp(prefix="matterkit-assistant-")
            servers = self._mcp_servers(case_path)
            engine = s.engine
            bridge = agentbridge.AgentBridge(engine.argv, cwd=scratch, env=engine.env,
                                             permission_policy=engine.permission_policy, **self._options(engine))
            with self._cond:
                if s.stop:
                    return
                s.bridge, s.running = bridge, True
            bridge.start()
            agent_session = bridge.new_session(scratch, servers)
            with self._cond:
                s.agent_session = agent_session
            if engine.check is not None:
                self._getting_ready(s, engine.check, lambda text: self._ask_quietly(bridge, agent_session, text),
                                    bridge.session_info(agent_session))
                with self._cond:
                    if s.stop:
                        return
            self._emit(s, "ready", state="ready")
            self._converse(s, case_path, bridge, agent_session)
        except Exception as e:  # every way the agent can fail ends the session, and says so plainly
            reason = self._reason(s, e)
            if reason == "not_ready":
                not_ready = str(e.message)[:NOT_READY_KEEP]
        finally:
            try:
                if bridge is not None:
                    bridge.close()
                if scratch is not None:
                    shutil.rmtree(scratch, ignore_errors=True)
            finally:
                with self._cond:
                    if s.stop:
                        reason = "stopped"
                    s.running, s.state, s.question = False, "ended", None
                    message = not_ready if reason == "not_ready" else ENDED[reason].format(name=s.engine.name)
                    self._add(s, "ended", reason=reason, message=message)

    def _getting_ready(self, s, step, *args):
        """Run an engine's own step. What it raises other than EngineNotReady is only named."""
        try:
            step(*args)
        except (EngineNotReady, agentbridge.BridgeError):
            raise  # the bridge's own failures (the agent died, went quiet) keep their own reason
        except Exception as e:
            with self._cond:
                stopped = s.stop
            if not stopped:
                print(f"assistant {s.engine.id}: {type(e).__name__} while getting ready", file=sys.stderr)
            raise _NotStarted() from e

    @staticmethod
    def _ask_quietly(bridge, agent_session, text):
        """One question of the engine's own: (reply, stop reason). Nothing of it reaches the page."""
        reply, kept, stop = [], 0, None
        for event in bridge.prompt(agent_session, text):
            if event["type"] == "text":
                reply.append(event["text"][:CHECK_KEEP - kept])
                kept += len(reply[-1])
            elif event["type"] == "done":
                stop = event["stop_reason"]
        return "".join(reply), stop

    def _reason(self, s, error):
        """Why the session ended, with a note in the terminal where one helps. The exception's own
        words are never used: they can carry the agent's text or a path."""
        with self._cond:
            if s.stop:
                return "stopped"
            starting = s.state == "starting"
        if isinstance(error, EngineNotReady):
            return "not_ready"
        if isinstance(error, _NotStarted):
            return "failed"
        if isinstance(error, agentbridge.AgentExited):
            print(f"assistant {s.engine.id}: the agent exited (code {error.returncode})", file=sys.stderr)
            if os.environ.get("MATTERKIT_ASSISTANT_DEBUG") == "1":
                print(error.stderr_tail, file=sys.stderr)
            return "exited"
        if isinstance(error, agentbridge.AgentStalled):
            return "stalled"
        if isinstance(error, agentbridge.BridgeError):
            # the bridge chains the OSError or ValueError of a command that would not run
            return "failed" if isinstance(error.__cause__, (OSError, ValueError)) else "protocol"
        if not (starting and isinstance(error, OSError)):  # not one of the expected ways to fail
            print(f"assistant {s.engine.id}: {type(error).__name__} inside Matter Kit", file=sys.stderr)
        return "failed" if starting else "protocol"

    def _converse(self, s, case_path, bridge, agent_session):
        """Answer questions until a stop is asked for. Raises when the agent cannot go on."""
        while True:
            with self._cond:
                if s.question is None and not s.stop:
                    self._cond.wait(_IDLE_CHECK)
                if s.stop:
                    return
                question, s.question = s.question, None
                cancelled = s.cancel
            if question is None:
                if not bridge.alive:
                    bridge.cancel(agent_session)  # raises AgentExited, with the exit code
                    raise agentbridge.AgentExited(None)
                continue
            if cancelled:  # stopped before it was sent
                self._emit(s, "done", state="ready", stop_reason="cancelled")
                continue
            reply = self._answer(s, bridge, agent_session, question)
            if reply is not None:
                self._check_reply(s, case_path, reply)

    def _answer(self, s, bridge, agent_session, question):
        """Pass one answer on. Returns its text when something is to check it, otherwise None."""
        repeated = False
        reply, kept = [], 0  # no more is kept than is checked, and one over to show it was cut
        try:
            for event in bridge.prompt(agent_session, question):
                kind = event["type"]
                if kind == "done":
                    return self._done(s, event["stop_reason"], "".join(reply))
                if kind == "text":
                    reply.append(_clean(event.get("text"))[:replycheck.MAX_CHECKED + 1 - kept])
                    kept += len(reply[-1])
                with self._cond:
                    again, repeated = s.cancel and not repeated, repeated or s.cancel
                if again:  # a cancel that arrived before the question was on its way was not heard
                    self._cancel(bridge, agent_session)
                self._forward(s, kind, event)
        except agentbridge.AgentStalled as e:
            if e.killed:
                raise
            return self._done(s, "stalled", "".join(reply))
        except agentbridge.AgentRefused as e:
            self._emit(s, "failed", state="ready", message=e.message[:FAILED_KEEP])

    def _done(self, s, stop_reason, reply):
        """Say the answer ended, and which checks of it follow."""
        follows = stop_reason != "cancelled" and bool(reply.strip())
        checks = (("checking", self._reply_check), ("citing", self._cite_check))
        more = {key: True for key, check in checks if follows and check is not None}
        self._emit(s, "done", state="ready", stop_reason=stop_reason, **more)
        return reply if more else None

    def _check_reply(self, s, case_path, reply):
        """The quotations, then the citations. Each is its own: one that breaks or takes too long
        does not stop the other."""
        if self._reply_check is not None:
            self._run_aside(s, lambda left: self._reply_check(case_path, reply), CHECK_SECONDS,
                            "checked", _CHECKED, "checking a reply")
        if self._cite_check is not None:  # a lookup sends, so it is told when it has been left
            self._run_aside(s, lambda left: self._cite_check(case_path, reply, left.is_set), CITE_SECONDS,
                            "cited", _CITED, "looking up citations")

    def _run_aside(self, s, check, seconds, kind, failed, doing):
        """One event about one answer. A check reads documents or waits on a source, which can take a
        while, so it runs aside: turning the assistant off does not wait for it, and after `seconds`
        it is given up. Either way `left` is set, which is how a check that sends learns to send
        nothing more. Nothing that goes wrong here ends the conversation, and the exception's own
        words are not used: they can carry the reply or a path."""
        with self._cond:
            if s.stop:  # asked for during the check before this one
                return
        found, left = {}, threading.Event()

        def run():
            try:
                found["result"] = dict(check(left))
            except Exception as e:
                found["error"] = type(e).__name__
            with self._cond:
                self._cond.notify_all()

        aside = threading.Thread(target=run, name=f"assistant-{kind}", daemon=True)
        aside.start()
        give_up = time.monotonic() + seconds
        with self._cond:
            while aside.is_alive() and not s.stop and time.monotonic() < give_up:
                self._cond.wait(min(_IDLE_CHECK, max(0.0, give_up - time.monotonic())))
            late = aside.is_alive()
            if late:
                left.set()
            if s.stop:
                return
            result = None if late else found.get("result")
            if late:
                print(f"assistant {s.engine.id}: {doing} took too long", file=sys.stderr)
            elif result is None:
                print(f"assistant {s.engine.id}: {found.get('error')} while {doing}", file=sys.stderr)
            # only the event's own fields, so that what a check returns cannot pass for another event.
            # _add, not _emit: the result's "state" is its own, not the conversation's
            self._add(s, kind, **{key: (result or {}).get(key, default) for key, default in failed.items()})

    def _forward(self, s, kind, event):
        if kind == "thought":
            with self._cond:
                if not (s.events and s.events[-1]["type"] == "thinking"):
                    self._add(s, "thinking")
            return
        if kind == "refused":
            names = ("what", "method") if event.get("what") == "method" else ("what", "title", "kind", "id")
        elif kind in _FIELDS:
            names = _FIELDS[kind]
        else:
            return
        fields = {name: event.get(name) for name in names}
        if s.engine.tool_words is not None and fields.get("title") is not None:
            fields["title"] = self._words(s.engine.tool_words, fields["title"])
        self._emit(s, kind, **fields)

    @staticmethod
    def _words(tool_words, title):
        try:
            words = tool_words(title)
            return _clean(words)[:TITLE_KEEP] if isinstance(words, str) else "a tool"
        except Exception:
            return "a tool"
