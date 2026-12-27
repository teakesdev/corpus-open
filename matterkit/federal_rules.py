"""Exact, offline matches for explicitly named federal civil and evidence rules.

The dated index holds Corpus node IDs and USLM subdivision identifiers. It
does not establish currency, verify quotations or change an authority status.
"""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re

# At most one line break, so nothing is read across a blank line. Unicode spaces count.
_GAP = r"[^\S\n]*(?:\n[^\S\n]*)?"
_NAME = (r"(?:(?P<civil>(?i:\bF(?:ed)?\.?~R\.?~Civ\.?~P\b\.?)|\bFRCP\b|\bF\.R\.C\.P\b\.?"
         r"|(?i:\bFederal\s~Rules?\s~of\s~Civil\s~Procedure\b))"
         r"|(?i:\bF(?:ed)?\.?~R\.?~Evid\b\.?)|\bFRE\b|\bF\.R\.E\b\.?|(?i:\bFederal\s~Rules?\s~of\s~Evidence\b))")
_NAME = _NAME.replace(r"\s~", r"(?=\s)" + _GAP).replace("~", _GAP)
# An underscore may be Markdown emphasis, which \b would treat as part of the word.
_NAME = _NAME.replace(r"\bF", r"(?<![^\W_])(?<!\w\.)F").replace(r"\b", r"(?![^\W_])")
_NUMBER = (r"(?<![^\W_])(?P<number>(?!(?:19|20)[0-9]{2}(?![0-9]))[0-9]+(?:\.[0-9]+)?[A-Z]?)"
           r"(?![^\W_]|[-\u2010\u2011]|\.[0-9])")
_CITE = re.compile(_NAME + r"(?P<gap>[*_]{0,3}(?:,?" + _GAP + r"(?i:Rules?)(?=\s))?" + _GAP + ")" + _NUMBER)
_REVERSED = re.compile(r"(?<![^\W_])Rules?(?=\s)" + _GAP + _NUMBER)
_OF_NAME = re.compile(_GAP + r"of" + _GAP + r"the" + _GAP + r"[*_]{0,3}(?P<name>" + _NAME + ")")
_NEXT = re.compile(_GAP + r"(?:(?P<slash>/)|,?" + _GAP + r"(?:\b(?:and|or)\b|&)|,(?=\s))" + _GAP + _NUMBER)
_TOKEN = r"\((?:[0-9]{1,3}[a-zA-Z]?|[a-zA-Z]|([a-zA-Z])\1|[ivx]{2,5}|[IVX]{2,5})\)"
_PARTS = re.compile(f"(?:{_TOKEN})+")
_SPACE = re.compile(_GAP)
# "12(b" or "12(b)(6.1)": a subdivision this module cannot read, unlike "(2015)" or "(emphasis added)".
_UNREAD = re.compile(r"\((?![0-9]{4}(?!\w))\s*(?:[0-9]|[a-zA-Z](?!\w))|[^\W_]")
_COUNTED = re.compile(_GAP +
                      r"(?i:(?:business|calendar|court)?\s?(?:days?|hours?|weeks?|months?|years?)|ed\.|edition)(?!\w)")
_END = re.compile(r"[*_]{0,3}(?:[.;:?!](?!\w)|\s*\Z|[^\S\n]*\n[^\S\n]*\n)")
_OTHER_LAW = re.compile(_GAP + r"of\b")
_MOVED = {("803", "(24)"), ("804", "(b)(5)")}


@lru_cache(maxsize=1)
def index():
    return json.loads((Path(__file__).with_name("data") / "federal_rules.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Match:
    cite: str
    matched: bool
    detail: str
    url: str | None = None

    def render(self):
        return f"{self.cite} — {self.detail}" + (f" {self.url}" if self.url else "")


def _subdivision(text, at, code, number, strict=False):
    """Return (path, end), or None when a subdivision is there but cannot be read.

    Groups after a space may be prose or a new list. Keep them only if the rule has that path,
    unless strict: then the whole text is meant as one cite.
    """
    known = index()["rules"][code].get(number, {}).get("subdivisions", ())
    path = ""
    while True:
        hit = _PARTS.match(text, at)
        if hit:
            path, at = path + hit[0], hit.end()
        if _UNREAD.match(text, at):
            return None
        hit = _PARTS.match(text, _SPACE.match(text, at).end())
        if not hit or not (strict or path + hit[0][:hit[0].index(")") + 1] in known):
            return path, at
        at = hit.start()


def _resolve(name, code, number, path):
    data = index()
    row = data["rules"][code].get(number)
    cite = f"{' '.join(name.split())} {number}{path}"
    version = f"Corpus {code} index {data['retrieved']}, OLRC {data['release']}"
    if code == "FRE" and number == "801":
        version += ", predates December 2026 amendment to Rule 801"
    if not row:
        return Match(cite, False, f"Rule missing from {version}. Check the citation and edition.")
    url = "https://corpuslaw.us/code/" + row["id"]
    if path and path not in row["subdivisions"]:
        return Match(cite, False, f"Rule found, subdivision {path} missing from {version}. Check the source.", url)
    moved = " Placeholder only: [Transferred to Rule 807]." if code == "FRE" and (number, path) in _MOVED else ""
    return Match(cite, True, f"{row['title']} ({version}). Number matched.{moved} Check wording and currency.", url)


def _code(hit):
    return "FRCP" if hit["civil"] else "FRE"


def lookup(cite):
    text = re.sub(r"(?<=[\w)])\.\Z", "", cite.strip()) if isinstance(cite, str) else ""
    hit = _CITE.match(text)
    found = hit and _subdivision(text, hit.end(), _code(hit), hit["number"], strict=True)
    if not found or found[1] != len(text):
        raise ValueError('Name one federal rule, for example "Fed. R. Civ. P. 12(b)(6)" or "Fed. R. Evid. 801".')
    return _resolve(text[:hit.start("gap")], _code(hit), hit["number"], found[0])


def _list(text, at, code):
    """Yield (offset, number, path) for later rules in "12(b)(1), 12(c) and 56".

    A bare number may be a day, a volume or a count. It needs a subdivision, the end of the
    sentence or a later rule that has one of these. When unsure, say nothing.
    """
    waiting = []
    first, slash = True, False
    while hit := _NEXT.match(text, at):
        if hit["slash"] and not (first or slash):
            return
        first, slash = False, bool(hit["slash"])
        found = _subdivision(text, hit.end(), code, hit["number"])
        if not found or _OTHER_LAW.match(text, found[1]):
            return
        path, at = found
        waiting.append((hit.start("number"), hit["number"], path))
        if path or _END.match(text, at):
            yield from waiting
            waiting = []


def _reversed(text):
    """Yield the rules in "Rules 12(b)(6) and 56 of the Federal Rules of Civil Procedure"."""
    done = 0
    for first in _REVERSED.finditer(text):
        if first.start() < done:
            continue
        hit, items, at = first, [], 0
        while hit:
            items.append((hit.start("number"), hit["number"], hit.end()))
            # Which rules these are is not known yet. Read the subdivisions once the name is.
            tight = _PARTS.match(text, hit.end())
            done = at = tight.end() if tight else hit.end()
            hit = _NEXT.match(text, at)
        name = _OF_NAME.match(text, at)
        if name:
            for start, number, end in items:
                found = _subdivision(text, end, _code(name), number)
                if found:
                    yield start, _resolve(name["name"], _code(name), number, found[0])


def scan(text):
    """Yield (character offset, match), including unknown numbers. Never infer a bare Rule."""
    matches = list(_reversed(text))
    for hit in _CITE.finditer(text):
        name, code, gap = text[hit.start():hit.start("gap")], _code(hit), hit["gap"]
        # "the Federal Rules of Evidence" also names the whole set, so a number may be unrelated.
        if _COUNTED.match(text, hit.end()) or (re.search(r"(?i)rules\s", name) and "\n" in gap
                                               and re.match(r"\.\s", text[hit.end():hit.end() + 2])):
            continue
        found = _subdivision(text, hit.end(), code, hit["number"])
        if not found:
            continue
        matches.append((hit.start(), _resolve(name, code, hit["number"], found[0])))
        matches += [(at, _resolve(name, code, number, path)) for at, number, path in _list(text, found[1], code)]
    yield from sorted(matches, key=lambda item: item[0])
