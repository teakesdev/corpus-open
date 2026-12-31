"""The quotations in a finished answer of the assistant, checked against the case's own documents.

matterkit.assistant calls check() after each answer and sends the result to the page as it is. The
checking itself is matterkit.quotecheck's; this only counts, orders and cuts what it says, because
an answer is the agent's text and can be any size. Read-only. Standard library only.
"""
import re

from . import quotecheck

MAX_CHECKED = 200_000  # characters of one reply that are checked
MAX_ITEMS = 40         # quotations listed
QUOTE_KEEP, CITE_KEEP, NOTE_KEEP = 300, 120, 200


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
