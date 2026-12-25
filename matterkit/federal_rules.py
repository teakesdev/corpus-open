"""Exact, offline matches for explicitly named federal civil and evidence rules.

The dated index holds Corpus node IDs and USLM subdivision identifiers. It
does not establish currency, verify quotations or change an authority status.
"""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re

_CITE = re.compile(
    r"(?<!\w)(?:(?P<civil>Fed\.?\s*R\.?\s*Civ\.?\s*P\.?|FRCP|Federal Rules? of Civil Procedure)"
    r"|Fed\.?\s*R\.?\s*Evid\.?|FRE|Federal Rules? of Evidence)"
    r"\s+(?P<number>[0-9]+(?:\.[0-9]+)?[A-Z]?)(?![\w-]|\.\d)"
    r"(?P<parts>(?:(?!\s+\(\d{4}\))\s*\([a-zA-Z0-9]{1,4}\))*)(?!\(|[\w-])", re.ASCII)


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


def _resolve(hit):
    data = index()
    code = "FRCP" if hit["civil"] else "FRE"
    row = data["rules"][code].get(hit["number"])
    cite = " ".join(hit[0].split())
    version = f"Corpus {code} index {data['retrieved']}, OLRC {data['release']}"
    if code == "FRE" and hit["number"] == "801":
        version += ", predates December 2026 amendments"
    if not row:
        return Match(cite, False, f"Rule missing from {version}. Check the citation and edition.")
    url = "https://corpuslaw.us/code/" + row["id"]
    path = re.sub(r"\s+", "", hit["parts"])
    if path and path not in row["subdivisions"]:
        return Match(cite, False, f"Rule found, subdivision {path} missing from {version}. Check the source.", url)
    return Match(cite, True, f"{row['title']} ({version}). Number matched. Check wording and currency.", url)


def lookup(cite):
    hit = _CITE.fullmatch(cite.strip()) if isinstance(cite, str) else None
    if not hit:
        raise ValueError('Name one federal rule, for example "Fed. R. Civ. P. 12(b)(6)" or "Fed. R. Evid. 801".')
    return _resolve(hit)


def scan(text):
    """Yield (character offset, match), including unknown numbers. Never infer a bare Rule."""
    for hit in _CITE.finditer(text):
        yield hit.start(), _resolve(hit)
