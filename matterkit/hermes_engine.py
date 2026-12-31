"""Hermes Agent as the assistant behind the local UI's panel (matterkit.assistant).

Hermes is started as `hermes -p corpus --ignore-rules acp`, in a Hermes profile that Matter Kit makes
and locks so the model is offered the case's tools and nothing else. A profile named corpus that
Matter Kit did not make is never changed, and nothing is said to the assistant until Hermes itself
says it offers only the case's tools.

Measured on Hermes v0.23.6 with a stand-in model, and the reason for what is here:

- Unlocked, the model was offered 18 built-in tools (terminal, file writes, web, browser, code,
  memory, delegation) and the case tools were hidden behind a search tool. With every LOCK value
  set it was offered only the case server's tools (mcp__editor_corpus_<hash>__matter_*), and a call
  to a tool it was not offered ran nothing.
- `/tools` is answered by Hermes with no model call: `Enabled toolsets: mcp-editor_corpus_<hash>`
  when locked, a list of built-in tools when not.
- Case tools run without a permission request, so the bridge's refusals cover the rest only because
  nothing else exists in the locked profile.
- Without --ignore-rules, an AGENTS.md in the conversation's folder went into the instructions.
- Side tasks (titles, reviews, compression) made further model calls, by default to a provider of
  Hermes's own choosing.
- A new profile shares the default profile's sign-ins and copies its model. Creating it also starts
  a program that installs Hermes's default plugin and turns it on, sometimes seconds later, over
  settings already made; a Hermes that started with the plugin kept naming its tools. The fix is
  three things together: Matter Kit's short commands run with HERMES_DISABLE_LAZY_INSTALLS=1, the
  locked profile sets security.allow_lazy_installs off for every later Hermes, and every setting
  is read back before the lock is recorded as holding.
- `gateway stop` parks a profile, and its next conversation hangs. A background service serves every
  profile unless it sets gateway.standalone, which keeps the assistant's program a child of ours.
- A first start in a new Hermes home took 29 s, later ones a few seconds.

Standard library only.
"""
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

from . import assistant

PROFILE = "corpus"
MIN_VERSION = MAX_VERSION = (0, 23, 6)        # the versions the real-Hermes contract test passed on
MARKER = "matterkit-assistant.json"            # written inside the profile folder Matter Kit made
REQUEST_TIMEOUT = 180.0                        # a first start can take half a minute
LOCK = (                                       # (key, value, needs --force), applied in this order
    ("gateway.standalone", "true", True),                         # first: not the shared background service
    ("security.allow_lazy_installs", "false", False),             # no plugin arrives by itself later
    ("platform_toolsets.acp", "[]", False),                       # no built-in tools
    ("tools.tool_search.enabled", "off", False),                  # case tools offered, not hidden
    ("approvals.mode", "manual", False),                          # anything that asks reaches the bridge
    ("plugins.enabled", "[]", False),                             # none of the person's plugins
    ("memory.memory_enabled", "false", False),                    # nothing carried between cases
    ("memory.user_profile_enabled", "false", False),              # the same, about the person
    ("auxiliary.title_generation.enabled", "false", False),       # sent the question a second time
    ("auxiliary.background_review.enabled", "false", False),      # may go to another provider
    ("compression.enabled", "false", False),                      # may go to another provider
)
TOOLS_REPLY = re.compile(r"Enabled toolsets: mcp-editor_corpus_[0-9a-f]{8}")   # fullmatch on the stripped reply

_KEEP_FOR = 30.0      # seconds engines() keeps its answer
_PRESENT_FOR = 600.0  # seconds present() keeps its answer: it is asked on every page load
_ROUNDS = 3           # times the lock is set and read back before giving up
_SETTLE = 1.0         # seconds between those
_DESCRIPTION = "Made by Matter Kit for its assistant. Locked to the case's tools."
_VERSION = re.compile(r"Hermes Agent v(\d+)\.(\d+)\.(\d+)")
_CASE_TOOL = re.compile(r"mcp__editor_corpus_[0-9a-f]{8}__matter_([a-z0-9_]+)")
_PROVIDERS = {"nous": "Nous Research", "openrouter": "OpenRouter", "anthropic": "Anthropic",
              "openai": "OpenAI", "openai-codex": "OpenAI (through a ChatGPT sign-in)",
              "codex": "OpenAI (through a ChatGPT sign-in)", "gemini": "Google", "google": "Google",
              "xai": "xAI", "deepseek": "DeepSeek", "ai-gateway": "Vercel AI Gateway"}
_OWN_SERVER = ("custom", "ollama", "vllm", "llamacpp", "lmstudio")

_COULD_NOT = ("Matter Kit could not set up its assistant in Hermes. Check that Hermes works by running "
              "`hermes` in a terminal.")
_NOT_OURS = ("Hermes already has a profile named corpus that Matter Kit did not make, so Matter Kit will "
             "not change it. Rename or remove that profile in Hermes, then try again.")
_CHANGED = ("The model Hermes uses for the assistant has changed since you read the notice. Close the "
            "assistant, open it again and read the notice.")
_UPDATED = ("Hermes has been updated to a version that has not been checked with Matter Kit, so the "
            "assistant was not started.")
_TOO_MANY_TOOLS = ("Hermes offered the assistant tools that Matter Kit does not allow, so it was shut down. "
                   "Nothing from your case was sent.")

_cache = {}                     # (hermes, HERMES_HOME) -> (when, engines)
_present = {}                   # (hermes, HERMES_HOME) -> (when, whether a supported Hermes is there)
_preparing = threading.Lock()   # two cases must not make or lock the one profile at once


# -- the program --

def find(environ=os.environ):
    """The full path of the hermes program, or None."""
    named = environ.get("MATTERKIT_HERMES")
    if named and os.path.isfile(named):
        return os.path.abspath(named)  # it is run from another folder
    found = shutil.which("hermes", path=environ.get("PATH"))
    if found:
        return os.path.abspath(found)
    home = environ.get("HOME") or os.path.expanduser("~")
    usual = os.path.join(home, ".local", "bin", "hermes")
    return usual if os.path.isfile(usual) and os.access(usual, os.X_OK) else None


def child_env(environ=os.environ) -> dict:
    """The environment for Hermes: no HERMES_ setting but where its home is."""
    return {k: v for k, v in environ.items() if not k.startswith("HERMES_") or k == "HERMES_HOME"}


def run(hermes, args, *, environ=os.environ, timeout=60.0):
    """One short Hermes command: (return code, stdout); (None, "") if it could not be run or took
    too long. It is told to install nothing, which is what keeps creating a profile from turning
    a plugin on."""
    debug = environ.get("MATTERKIT_ASSISTANT_DEBUG") == "1"
    try:
        done = subprocess.run([hermes, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout,
                              env=dict(child_env(environ), HERMES_DISABLE_LAZY_INSTALLS="1"))
    except (OSError, subprocess.TimeoutExpired) as e:
        if debug:
            print(f"hermes did not run: {e}", file=sys.stderr)
        return None, ""
    if done.returncode != 0 and debug:
        print(done.stderr.decode("utf-8", "replace"), file=sys.stderr)
    return done.returncode, done.stdout.decode("utf-8", "replace")


def _version_line(hermes, environ):
    """(the line of `hermes --version` that names it, the version) or None."""
    code, out = run(hermes, ["--version"], environ=environ)
    for line in out.splitlines() if code == 0 else ():
        found = _VERSION.search(line)
        if found:
            return line.strip(), tuple(int(part) for part in found.groups())
    return None


def version(hermes, environ=os.environ):
    found = _version_line(hermes, environ)
    return found and found[1]


def supported(v) -> bool:
    return v is not None and MIN_VERSION <= v <= MAX_VERSION


# -- the model, and who receives what is sent --

def _last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def model_of(hermes, profile, environ=os.environ):
    """(provider id, model, base url) of a profile; "" for what is not set."""
    values = []
    for key in ("model.provider", "model.default", "model.base_url"):
        code, out = run(hermes, ["-p", profile, "config", "get", key], environ=environ)
        values.append(_last_line(out) if code == 0 else "")
    return tuple(values)


def _where(base_url):
    """(host, or host:port on this computer; whether it is this computer), or None for no usable address."""
    try:
        url = urllib.parse.urlsplit(base_url)
        host, port = url.hostname, url.port
    except ValueError:
        return None
    if not host:
        return None
    if host not in ("127.0.0.1", "localhost", "::1"):
        return host, False
    where = f"[{host}]" if ":" in host else host
    if port is not None:
        where += f":{port}"
    return where, True


def _own_server(base_url):
    found = _where(base_url)
    if found is None:
        return "a model server Hermes is set up to use"
    return f"a model program on this computer ({found[0]})" if found[1] else f"the model server at {found[0]}"


def provider_words(provider_id, model, base_url) -> str:
    """Who receives what is sent, for the notice."""
    if provider_id in ("", "auto"):
        return ("a model provider Hermes picks by itself from the ones set up in it "
                "(Matter Kit cannot tell which), through Hermes")
    if provider_id in _PROVIDERS:
        name = _PROVIDERS[provider_id]
        found = _where(base_url)  # a known provider can be pointed at another address, such as a proxy
        if found is not None:
            name += f", at {found[0]}" + (" on this computer" if found[1] else "")
    elif provider_id in _OWN_SERVER:
        name = _own_server(base_url)
    else:
        name = 'the provider Hermes calls "%s"' % re.sub(r"[^A-Za-z0-9._-]", "", provider_id[:40])
    if model:
        name += f" (model {model[:80]})"
    return f"{name}, through Hermes"


# -- the profile --

def profile_dir(hermes, environ=os.environ):
    """The folder of Matter Kit's profile name, or None if Hermes has no such profile."""
    code, out = run(hermes, ["-p", PROFILE, "config", "path"], environ=environ)
    path = _last_line(out) if code == 0 else ""
    return os.path.dirname(path) if os.path.isabs(path) and os.path.isfile(path) else None


def _marker(folder) -> dict:
    try:
        with open(os.path.join(folder, MARKER), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def ours(folder) -> bool:
    return _marker(folder).get("made_by") == "matter-kit"


def _write_marker(folder, marker):
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".marker-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(marker, f)
        os.replace(temp, os.path.join(folder, MARKER))
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def _digest(folder):
    with open(os.path.join(folder, "config.yaml"), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _make(hermes, environ):
    code, _ = run(hermes, ["-p", "default", "profile", "create", PROFILE, "--no-alias", "--no-skills",
                           "--description", _DESCRIPTION], environ=environ)
    folder = profile_dir(hermes, environ) if code == 0 else None
    if folder is None:
        raise assistant.EngineNotReady(_COULD_NOT)
    _write_marker(folder, {"made_by": "matter-kit", "version": 1})
    return folder


def _not_holding(hermes, environ):
    """The LOCK entries whose value in the profile is not the locked one. `config get` prints a
    value the way `config set` was given it (measured for every entry)."""
    def wrong(entry):
        code, out = run(hermes, ["-p", PROFILE, "config", "get", entry[0]], environ=environ)
        return code != 0 or out.strip() != entry[1]

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return tuple(entry for entry, bad in zip(LOCK, pool.map(wrong, LOCK)) if bad)


def _lock(hermes, folder, version_line, environ):
    """Apply LOCK, unless the marker says it holds for this config, this LOCK and this Hermes.
    It is recorded as holding only after every value was read back from a file that did not change
    meanwhile: another Hermes program can write the same file."""
    marker = _marker(folder)
    done = {"config_sha256": _digest(folder), "lock_id": hashlib.sha256(repr(LOCK).encode()).hexdigest(),
            "hermes": version_line}
    if all(marker.get(k) == v for k, v in done.items()):
        return
    todo = LOCK
    for attempt in range(_ROUNDS):
        if attempt:
            time.sleep(_SETTLE)
        for key, value, force in todo:
            args = ["-p", PROFILE, "config", "set", key, value] + (["--force"] if force else [])
            if run(hermes, args, environ=environ)[0] != 0:
                raise assistant.EngineNotReady(_COULD_NOT)
        read = _digest(folder)
        todo = _not_holding(hermes, environ)
        if not todo and _digest(folder) == read:
            _write_marker(folder, dict(marker, **dict(done, config_sha256=read)))
            return
    raise assistant.EngineNotReady(_COULD_NOT)


def prepare(hermes, expected_words, environ=os.environ) -> None:
    """Make sure the locked profile exists and still sends to whom the notice said."""
    with _preparing:
        found = _version_line(hermes, environ)
        if found is None:
            raise assistant.EngineNotReady(_COULD_NOT)
        if not supported(found[1]):  # Hermes can be updated while Matter Kit is open
            forget()
            raise assistant.EngineNotReady(_UPDATED)
        try:
            folder = profile_dir(hermes, environ)
            if folder is None:
                folder = _make(hermes, environ)
            elif not ours(folder):
                raise assistant.EngineNotReady(_NOT_OURS)
            _lock(hermes, folder, found[0], environ)
            parked = os.path.join(folder, "gateway.parked")  # left by `gateway stop`: it would hang
            if os.path.lexists(parked):
                os.remove(parked)
        except OSError:
            raise assistant.EngineNotReady(_COULD_NOT) from None
        if provider_words(*model_of(hermes, PROFILE, environ)) != expected_words:
            forget()  # so that opening it again shows the new notice at once
            raise assistant.EngineNotReady(_CHANGED)


def check(ask, info) -> None:
    """Ask Hermes, not the model, what it offers. `info` is not used yet."""
    reply, stop = ask("/tools")
    if stop != "end_turn" or not TOOLS_REPLY.fullmatch(reply.strip()):
        if os.environ.get("MATTERKIT_ASSISTANT_DEBUG") == "1":
            print(f"assistant hermes: /tools ended {stop!r} with {reply[:400]!r}", file=sys.stderr)
        raise assistant.EngineNotReady(_TOO_MANY_TOOLS)


def tool_words(title) -> str:
    """A case tool's name in plain words; any other title as it is."""
    found = _CASE_TOOL.fullmatch(title)
    return found.group(1).replace("_", " ") if found else title


# -- what webui is given --

def forget() -> None:
    """Look for Hermes afresh next time."""
    _cache.clear()
    _present.clear()


def present(environ=os.environ) -> bool:
    """Whether a supported Hermes is installed: at most one `hermes --version` in ten minutes.
    A wrong yes costs nothing, because starting looks again."""
    hermes = find(environ)
    if hermes is None:
        return False
    key = (hermes, environ.get("HERMES_HOME"))
    kept = _present.get(key)
    if kept is None or time.monotonic() - kept[0] >= _PRESENT_FOR:
        kept = _present[key] = (time.monotonic(), supported(version(hermes, environ)))
    return kept[1]


def engines(environ=os.environ) -> list:
    """The Hermes engine if a supported Hermes is installed, else nothing. Looking changes nothing."""
    hermes = find(environ)
    if hermes is None:
        return []
    key = (hermes, environ.get("HERMES_HOME"))
    kept = _cache.get(key)
    if kept is not None and time.monotonic() - kept[0] < _KEEP_FOR:
        return list(kept[1])
    found = []
    is_supported = supported(version(hermes, environ))
    _present[key] = (time.monotonic(), is_supported)
    if is_supported:
        folder = profile_dir(hermes, environ)
        source = PROFILE if folder is not None and ours(folder) else "default"
        words = provider_words(*model_of(hermes, source, environ))
        found = [assistant.Engine(
            id="hermes", name="Hermes", provider=words,
            argv=(hermes, "-p", PROFILE, "--ignore-rules", "acp"), env=child_env(environ),
            prepare=lambda: prepare(hermes, words, environ), check=check,
            bridge_options={"request_timeout": REQUEST_TIMEOUT}, tool_words=tool_words)]
    _cache[key] = (time.monotonic(), found)
    return list(found)


engines.present = present  # what the assistant asks on a page load, in place of the whole list


def why_not(environ=os.environ) -> str:
    """Why engines() gives nothing, in one sentence; "" when it gives Hermes."""
    hermes = find(environ)
    if hermes is None:
        return "Hermes was not found on this computer."
    v = version(hermes, environ)
    if v is None:
        return "Hermes did not say which version it is."
    if supported(v):
        return ""
    checked = "v%d.%d.%d" % MIN_VERSION
    if MIN_VERSION != MAX_VERSION:
        checked += " to v%d.%d.%d" % MAX_VERSION
    return "This Hermes (v%d.%d.%d) has not been checked with Matter Kit, which was checked with %s." % (*v, checked)
