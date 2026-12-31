"""Citation guard: the Hermes side of the kit's citation check.

The check itself is matterkit.citecheck (it lived here until 2026-12-31, and moved so the browser
UI's assistant can use it too): every citation in a piece of text, and what CourtListener, Corpus
and the case file say about each one. What stays here is what only Hermes needs: the words that
say why a cite was not looked up and how to change that from inside Hermes (/matter grant, the
plugin's settings), and the terminal commands /matter grant prints.

Everything the plugin and its tests used from this module is still here under the same name.
"""
from __future__ import annotations

import os
import shlex
import sys

from ..matterkit import citecheck
from ..matterkit.citecheck import (  # noqa: F401 - the names this module has always had
    GOOD, IN_CORPUS, LIMITS, NOT_LOOKED_UP, NOT_MATCHED, PARTIAL, PROBLEM, Check, Row, _short, jurisdiction,
    match_city, match_section, match_statute, render, statute_cites)

KIT_CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "matter.py")


KEY_URL = "https://www.courtlistener.com/profile/api/"
HOW_TO_START = ("Type /matter demo to try a made-up case, or /matter init ~/cases/my-case to start "
                "your own.")


def python_cmd() -> str:
    """The Python running this plugin (Hermes's own), quoted for a shell. A printed command must not
    start with a bare `python3`: on a stock Mac that is Python 3.9, which the kit does not run on."""
    return shlex.quote(sys.executable) if sys.executable else "python3"


def grant_command(kind: str, matter_dir: str | None, caller: str) -> str:
    """The terminal command a person runs to turn a check on or off, with the interpreter's and the
    kit's full paths so it works from any folder. kind is "case" (CourtListener on: case cites and
    search), "case-off", "statute" (Corpus statute and code cites back on) or "statute-off". Both cite
    checks cover every caller, so `caller` no longer changes the line."""
    cli = python_cmd() + " " + shlex.quote(KIT_CLI)
    md = shlex.quote(os.path.abspath(os.path.expanduser(matter_dir))) if matter_dir else "<case folder>"
    if kind == "case":
        return f"{cli} courtlistener on {md}"
    if kind == "case-off":
        return f"{cli} courtlistener off {md}"
    if kind == "statute-off":
        return f"{cli} consent decline {md} --scope statute-lookup"
    return f"{cli} consent activate {md} --scope statute-lookup"


NO_KEY = ("Case cites were not looked up: there is no CourtListener key yet. The key is free: get one "
          f"at {KEY_URL} and add it in Hermes's settings for this plugin (COURTLISTENER_TOKEN), never in a "
          "chat. /matter grant shows how.")
NO_FOLDER = "no case folder is set up yet. " + HOW_TO_START
_WHAT = {"case": ("Case cites", "case law"), "statute": ("Statute and code cites", "statutes")}


def not_allowed(kind: str, e: Exception) -> str:
    """Why a lookup was refused, in words for someone who has never seen a grant. The refusal's own
    text names providers, endpoints and payload types; none of that helps the reader, and
    `/matter grant` prints the steps. kind is "case" or "statute"."""
    cites, what = _WHAT[kind]
    text = str(e)
    if "turned off for this case by a person" in text:
        return (f"{cites} were not looked up: looking up {what} was turned off for this case by a person. "
                "Type /matter grant to see how to turn it back on.")
    if "daily budget" in text:
        return (f"{cites} were not looked up: today's limit for looking up {what} in this case is used "
                "up. The count starts over each day.")
    if "grant expired" in text:
        return (f"{cites} were not looked up: the permission to look up {what} for this case has run "
                "out. Type /matter grant to turn it on again.")
    if text.startswith("no valid grant"):
        return (f"{cites} were not looked up: looking up {what} is not turned on for this case yet. "
                "Type /matter grant to see how to turn it on.")
    return f"{cites} were not looked up: {_short(e)}"


CORPUS_KEY_URL = "https://corpuslaw.us/settings"


def corpus_trouble(e: Exception, has_key: bool) -> str:
    """Why Corpus gave no answer, in words for the person reading the block. Corpus allows a set
    number of searches a month without a key, counted per network, and its own text for a used-up
    allowance is written for an agent ("send it as `Authorization: Bearer <key>`"), so that one is
    said here instead. Any other failure keeps the error's own first line."""
    lead = "Statute and code cites were not looked up: "
    if "quota" in str(e).lower():
        if has_key:
            return (f"{lead}the lookups allowed on your Corpus key are used up for now. {CORPUS_KEY_URL} "
                    "shows your count and your choices.")
        return (f"{lead}this month's free Corpus lookups from your network are used up. They start over "
                f"next month. A free Corpus key raises the limit: get one at {CORPUS_KEY_URL} and add it "
                "in Hermes's settings for this plugin (CORPUS_API_KEY), never in a chat.")
    return lead + _short(e)


def _explain(kind: str, reason: str, error: Exception | None = None, has_key: bool = False) -> str:
    """matterkit.citecheck's reasons in Hermes's words (see citecheck.explain for the reasons)."""
    if reason == "local":
        return f"{_WHAT[kind][0]} were not looked up: the guard is set to local only."
    if reason == "no_folder":
        return f"{_WHAT[kind][0]} were not looked up: " + NO_FOLDER
    if reason == "no_key":
        return NO_KEY
    if reason == "stopped":  # the plugin never asks a check to stop; said for whoever does
        return f"{_WHAT[kind][0]} were not looked up: the check was stopped first."
    if reason == "refused":
        return not_allowed(kind, error)
    if kind == "statute":
        return corpus_trouble(error, has_key)
    return f"Case cites were not looked up: {_short(error)}"


def check_text(text: str, *, caller_id: str = "hermes", **kwargs) -> Check:
    """Every cite in `text`, with what CourtListener, Corpus and the case file say about it, and
    Hermes's words for whatever was not looked up. See matterkit.citecheck.check_text."""
    return citecheck.check_text(text, caller_id=caller_id, explain=_explain, **kwargs)
