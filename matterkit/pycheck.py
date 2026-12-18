"""Check that Python is 3.10 or newer before importing 3.10+ modules.

This module MUST stay compatible with Python 3.6+ syntax (no PEP 604 `X | Y`
annotations, no `match`, no walrus operator) so an older interpreter such as
macOS's built-in /usr/bin/python3 (3.9.6) reaches this check instead of
crashing with a syntax or TypeError at import time.
"""
import os
import shutil
import subprocess
import sys

MIN_VERSION = (3, 10)
DOWNLOAD_URL = "https://www.python.org/downloads/"
NO_REEXEC_ENV = "MATTER_NO_REEXEC"


def format_error(version_info=None, executable=None, platform=None):
    """Plain-English startup message when only Python < 3.10 is available."""
    ver = version_info or sys.version_info
    found = "%d.%d.%d" % (ver[0], ver[1], ver[2]) if len(ver) >= 3 else "%d.%d" % (ver[0], ver[1])
    exe = executable or sys.executable or "python3"
    plat = platform or sys.platform
    lines = [
        "Corpus Open needs Python 3.10 or newer, but started with Python %s (%s)." % (found, exe),
    ]
    if plat == "darwin":
        lines.append("On a Mac, the built-in /usr/bin/python3 is Python 3.9 and cannot run Corpus Open.")
    lines.append(
        "Install Python 3.10 or newer from %s (free), then restart Claude." % DOWNLOAD_URL
    )
    return "\n".join(lines)


def _candidate_pythons():
    """Plausible Python 3.10+ interpreter paths, newest first, without duplicates."""
    seen = set()
    cur = os.path.realpath(sys.executable) if sys.executable else ""
    names = ("python3.14", "python3.13", "python3.12", "python3.11", "python3.10")
    candidates = []
    for name in names:
        hit = shutil.which(name)
        if hit:
            candidates.append(hit)
    candidates.extend([
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        os.path.expanduser("~/.local/bin/python3"),
    ])
    for minor in (14, 13, 12, 11, 10):
        candidates.append(
            "/Library/Frameworks/Python.framework/Versions/3.%d/bin/python3" % minor
        )
    out = []
    for path in candidates:
        if not path or not (os.path.isfile(path) and os.access(path, os.X_OK)):
            continue
        real = os.path.realpath(path)
        if real == cur or real in seen:
            continue
        seen.add(real)
        out.append(path)
    return out


def find_python_310():
    """Return the first usable Python >= 3.10 executable, or None."""
    probe = "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    for cand in _candidate_pythons():
        try:
            r = subprocess.run(
                [cand, "-c", probe],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if r.returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def ensure_python_310(argv=None):
    """If running under Python < 3.10, hand off to a 3.10+ Python or exit clearly."""
    if sys.version_info >= MIN_VERSION:
        return
    if not os.environ.get(NO_REEXEC_ENV):
        newer = find_python_310()
        if newer:
            env = dict(os.environ)
            env[NO_REEXEC_ENV] = "1"
            args = [newer] + list(sys.argv if argv is None else argv)
            try:
                os.execve(newer, args, env)
            except OSError:
                pass
    sys.stderr.write(format_error() + "\n")
    sys.stderr.flush()
    raise SystemExit(1)
