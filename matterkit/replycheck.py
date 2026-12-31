"""The quotations in a finished answer of the assistant, checked against the case's own documents,
and its citations, looked up.

matterkit.assistant calls check() and then cites() after each answer and sends each result to the page
as it is. The checking is matterkit.quotecheck's and matterkit.citecheck's; this only counts, orders
and cuts what they say, because an answer is the agent's text and can be any size. check() is
read-only. cites() may send bare citations out, under the case's own grants. Standard library only.
"""
import os
import re

from . import citecheck, citelookup, consent, credentials, quotecheck, statutelookup, store

MAX_CHECKED = 200_000  # characters of one reply that are checked
MAX_ITEMS = 40         # quotations, or citations, listed
QUOTE_KEEP, CITE_KEEP, NOTE_KEEP = 300, 120, 200
DETAIL_KEEP = 400      # characters of what a source said about one citation
MAX_NOTES = 6
LINK_HOSTS = ("https://www.courtlistener.com/", "https://corpuslaw.us/")


# The start of a list item. The checker reads a paragraph at a time and lends a quotation with no
# document the one named just before it, which is right inside a paragraph of a brief and wrong
# between two items of a list, where an assistant puts most of what it quotes.
_ITEM = re.compile(r"(?m)^(?=[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+\S)")


def clean(value):
    """A string that can be sent as UTF-8: JSON allows half a character, which would break every
    later reply that carried it."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    return value


def _item(r) -> dict:
    return {"verdict": r.verdict, "quote": clean(r.quote)[:QUOTE_KEEP], "cite": clean(r.cite)[:CITE_KEEP],
            "found_on": clean(r.found_on)[:CITE_KEEP], "note": clean(r.note)[:NOTE_KEEP]}


def check(case_path: str, text: str) -> dict:
    """What to tell the person about one answer. Raises whatever quotecheck raises."""
    results = quotecheck.check_text(case_path, _ITEM.sub("\n", text[:MAX_CHECKED]))  # each item its own paragraph
    exact = sum(r.verdict == quotecheck.EXACT for r in results)
    problems = [r for r in results if r.verdict in quotecheck.PROBLEMS]
    unchecked = [r for r in results if r.verdict == quotecheck.CANT_CHECK]
    listed = (problems + unchecked)[:MAX_ITEMS]
    state = "problems" if problems else "unchecked" if unchecked else "ok" if results else "none"
    return {"state": state, "exact": exact, "problems": len(problems), "unchecked": len(unchecked),
            "items": [_item(r) for r in listed], "more": len(problems) + len(unchecked) - len(listed),
            "cut": len(text) > MAX_CHECKED}


def _cut(value, keep: int) -> str:
    return clean(value or "")[:keep]


def _place(text: str, cite: str) -> int:
    """Where a citation stands in the answer. A row may word it differently from the answer (a case
    name in italics, "Rule 12(b)(6) of ..." for a rule), so failing the whole cite, its last part."""
    for part in (cite, cite.rsplit(", ", 1)[-1], cite.rsplit(" ", 1)[-1]):
        at = text.find(part)
        if at >= 0:
            return at
    return len(text)


def _row(group: str, row) -> dict:
    url = clean(row.url or "")
    return {"group": group, "kind": row.kind, "cite": _cut(row.cite, CITE_KEEP),
            "outcome": _cut(row.outcome, CITE_KEEP), "detail": _cut(row.detail, DETAIL_KEEP),
            "case_file": _cut(row.case_file, NOTE_KEEP), "url": url if url.startswith(LINK_HOSTS) else ""}


def _looked_up(case_path: str, text: str, stopped=None):
    """The citations in `text`. First read with nothing sent, so an answer with nothing to look up
    sends nothing and leaves the case as it was (a federal rule is known without a lookup)."""
    how = {"matter_dir": case_path, "caller_id": "web-ui", "connect": store.connect_readonly}
    found = citecheck.check_text(text, lookup=False, **how)
    if not any(row.kind in ("case", "statute") for row in found.rows):
        return found
    try:  # a case nobody has chosen for gets its two cite-check defaults on first use; "off" stays off
        consent.ensure_defaults(case_path, providers=[citelookup.PROVIDER, statutelookup.PROVIDER])
    except Exception:  # noqa: BLE001 - without them the lookup says it is not turned on
        pass
    return citecheck.check_text(text, lookup=True, courtlistener_token=credentials.courtlistener_token() or None,
                                corpus_api_key=os.environ.get("CORPUS_API_KEY") or None, halt=stopped, **how)


def cites(case_path: str, text: str, stopped=None) -> dict:
    """What to tell the person about the citations in one answer. Raises whatever citecheck raises.
    A lookup can be several requests; `stopped()` is asked before each, and after a yes no more go out."""
    # cleaned first: half a character anywhere in the answer stops the citation reader
    cut, text = len(text) > MAX_CHECKED, clean(text[:MAX_CHECKED])
    found = _looked_up(case_path, text, stopped)
    bad = found.problems
    groups = {"problem": [], "unlooked": [], "found": []}
    for row in sorted(found.rows, key=lambda r: _place(text, r.cite)):  # the answer's order, not the kinds'
        groups["problem" if row in bad else "found" if row.outcome in citecheck.GOOD else "unlooked"].append(row)
    listed = [(group, row) for group, rows in groups.items() for row in rows][:MAX_ITEMS]
    state = ("none" if not found.rows else "problems" if groups["problem"]
             else "unlooked" if groups["unlooked"] else "ok")
    return {"state": state, "found": len(groups["found"]), "problems": len(groups["problem"]),
            "unlooked": len(groups["unlooked"]), "items": [_row(group, row) for group, row in listed],
            "more": len(found.rows) - len(listed), "notes": [_cut(n, DETAIL_KEEP) for n in found.notes[:MAX_NOTES]],
            "sent": {source: found.sent.get(source, 0) for source in ("courtlistener", "corpus")}, "cut": cut}
