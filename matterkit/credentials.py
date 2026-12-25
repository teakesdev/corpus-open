"""The person's own API keys, kept outside every case folder.

A case folder may be zipped up and handed to a lawyer, so a key never goes in one. It lives in
the person's settings folder (~/.config/matter-kit, or $XDG_CONFIG_HOME/matter-kit, or
$MATTER_KIT_CONFIG), readable by that user only. COURTLISTENER_TOKEN, when set, wins over the
stored key. Nothing here prints or logs a key; status reports only whether one is set and where.

The Vaquill key (a paid service; matterkit.vaquill) is kept the same way, in its own file, and
VAQUILL_API_KEY wins over it. Its shape is checked only as far as the prefix Vaquill's keys carry
(`vq_key_`) and that nothing in it could break an HTTP header; no message ever repeats a key.
"""
import os
import re

TOKEN_FILE = "courtlistener-token"
_TOKEN = re.compile(r"[A-Za-z0-9]{20,100}")  # CourtListener keys are 40 hex characters


def config_dir() -> str:
    explicit = os.environ.get("MATTER_KIT_CONFIG", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "matter-kit")


def _token_path() -> str:
    return os.path.join(config_dir(), TOKEN_FILE)


def _stored() -> str:
    try:
        with open(_token_path(), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def courtlistener_token() -> str:
    """The key to send, or "" when there is none."""
    return os.environ.get("COURTLISTENER_TOKEN", "").strip() or _stored()


def saved_courtlistener_token() -> str:
    """Only the key Matter Kit saved (`matter.py courtlistener key`, the browser UI), never the
    environment: what the Hermes plugin falls back to when Hermes has its own secret route, since a
    bare environment read there can be another profile's key."""
    return _stored()


def courtlistener_token_source() -> str | None:
    """'environment', 'settings' or None. Never the key itself."""
    if os.environ.get("COURTLISTENER_TOKEN", "").strip():
        return "environment"
    return "settings" if _stored() else None


def save_courtlistener_token(token: str) -> str:
    """Store the key (owner-only file). Returns where it went. Refuses anything that isn't key-shaped,
    so a pasted sentence or a stray line break is caught before it is saved."""
    token = (token or "").strip()
    if token.lower().startswith("token "):
        token = token[6:].strip()  # pasted with the header word in front
    if not _TOKEN.fullmatch(token):
        raise ValueError("That doesn't look like a CourtListener API key. Copy the key from "
                         "courtlistener.com/profile/api/ (40 letters and numbers) and paste only that.")
    d = config_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    path = _token_path()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    os.chmod(path, 0o600)  # an older file keeps its mode through O_TRUNC
    return path


def forget_courtlistener_token() -> bool:
    try:
        os.remove(_token_path())
        return True
    except FileNotFoundError:
        return False


VAQUILL_FILE = "vaquill-key"
VAQUILL_PREFIX = "vq_key_"
_VAQUILL = re.compile(re.escape(VAQUILL_PREFIX) + r"[\x21-\x7e]{1,200}")  # printable, no space or control character


def _vaquill_path() -> str:
    return os.path.join(config_dir(), VAQUILL_FILE)


def _vaquill_stored() -> str:
    try:
        with open(_vaquill_path(), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def vaquill_key() -> str:
    """The Vaquill key to send, or "" when there is none. VAQUILL_API_KEY wins over the stored key."""
    return os.environ.get("VAQUILL_API_KEY", "").strip() or _vaquill_stored()


def vaquill_key_source() -> str | None:
    """'environment', 'settings' or None. Never the key itself."""
    if os.environ.get("VAQUILL_API_KEY", "").strip():
        return "environment"
    return "settings" if _vaquill_stored() else None


def vaquill_key_ok(key: str) -> bool:
    """The key starts with vq_key_ and holds nothing that could break a header. No other check."""
    return isinstance(key, str) and bool(_VAQUILL.fullmatch(key))


def save_vaquill_key(key: str) -> str:
    """Store the Vaquill key (owner-only file). Returns where it went. Refuses anything that does not
    start with vq_key_ or that holds a space or line break, and says so without repeating it."""
    key = key.strip() if isinstance(key, str) else ""
    if not vaquill_key_ok(key):
        raise ValueError("That doesn't look like a Vaquill API key: keys start with vq_key_ and have no spaces. "
                         "Copy the key from your Vaquill account (https://www.vaquill.ai) and paste only that.")
    d = config_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    path = _vaquill_path()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    os.chmod(path, 0o600)
    return path


def forget_vaquill_key() -> bool:
    try:
        os.remove(_vaquill_path())
        return True
    except FileNotFoundError:
        return False
