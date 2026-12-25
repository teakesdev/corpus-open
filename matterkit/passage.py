"""Read-only navigation from a dated fact to a registered source in the local browser."""
import hashlib
import json
import re
import shutil
from pathlib import Path

from . import briefcheck, extract, order_review, timeline


def _reference(case_id, source):
    fields = [case_id, source["assertion_id"], source["document_id"], source["sha256"], source["locator"]]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode()).hexdigest()


def _location(name, locator):
    """One physical PDF page or one inclusive text line range."""
    ext = Path(name).suffix.lower()
    loc = (locator or "").strip()
    if ext == ".pdf":
        match = re.fullmatch(r"(?:(?:pp?|pages?)\.?\s*)?([1-9][0-9]{0,6})", loc, re.I)
        if match:
            return "page", int(match[1]), int(match[1])
    elif ext in timeline._TEXT_EXTS:
        match = timeline._LINE_LOC.fullmatch(loc)
        if match and all(len(n) <= 9 for n in match.groups() if n):
            lo, hi = int(match[1]), int(match[2] or match[1])
            if 1 <= lo <= hi:
                return "lines", lo, hi
    return None


_FIELDS = "s.assertion_id, d.id AS document_id, d.rel_path, d.sha256, s.locator"
_JOIN = " FROM assertion_sources s JOIN documents d ON d.id=s.document_id"


def rows(conn, case_id):
    if not timeline._has_tables(conn):
        return []
    dated = []
    for record in conn.execute("""SELECT a.rowid, a.id, a.status, a.text, a.created_at, d.*
                                  FROM assertions a JOIN fact_dates d ON d.assertion_id=a.id"""):
        dated.append({**dict(record), **timeline._date_dict(record), "sources": []})
    conflicts = {r["id"] for group in timeline._conflicts(dated) for r in group["facts"]}
    visible = {r["id"]: r for r in dated if r["status"] != "HYPOTHESIS"}
    for s in conn.execute(f"SELECT {_FIELDS}" + _JOIN + " ORDER BY s.assertion_id, d.rel_path, s.locator"):
        row = visible.get(s["assertion_id"])
        if row is None:
            continue
        name, loc = s["rel_path"], s["locator"]
        supported = not name.startswith("parent:") and bool(_location(name, loc))
        row["sources"].append({"path": name, "locator": loc, "ref": _reference(case_id, s) if supported else None})
    return [{"id": r["id"], "date": timeline.display_date(r), "text": r["text"], "status": r["status"],
             "event": r["event"], "conflict": r["id"] in conflicts, "sources": r["sources"]}
            for r in sorted(visible.values(), key=timeline._sort_key)]


def source(conn, case_id, fact_id, ref):
    if not timeline._has_tables(conn):
        return None
    query = (f"SELECT {_FIELDS}, q.quote, a.text, a.status" + _JOIN
             + """ JOIN assertions a ON a.id=s.assertion_id JOIN fact_dates f ON f.assertion_id=a.id
                   LEFT JOIN fact_quotes q ON q.assertion_id=a.id AND q.document_id=d.id
                     AND q.locator=COALESCE(s.locator,'')
                   WHERE a.id=? AND a.status!='HYPOTHESIS'""")
    return next((s for s in conn.execute(query, (fact_id,)) if _reference(case_id, s) == ref), None)


def _marked(text, frags):
    """Return actual display strings. A normalized matcher offset is never a display offset."""
    if len(frags) != 1:
        return None
    tokens = list(re.finditer(r"[\w'‘’]+", text))
    words = [m[0].translate(briefcheck._QUOTE_TRANS).lower() for m in tokens]
    if words != briefcheck._words(text):
        return None
    hay = " " + " ".join(words) + " "
    hit = frags[0].search(hay)
    if not hit or frags[0].search(hay, hit.start() + 1):
        return None
    first = hay.count(" ", 0, hit.start())
    last = first + hit[0].strip().count(" ")
    start, end = tokens[first].start(), tokens[last].end()
    return [text[:start], text[start:end], text[end:]]


def preview(raw, name, locator, quote, found=False, *, pages=None, reader=None):
    location = _location(name, locator)
    if not location:
        raise ValueError("This viewer opens a single PDF page or numbered text lines.")
    kind, lo, hi = location
    frags = briefcheck._fragments(quote or "")
    alternative = None
    image = None
    before = after = ""
    first_line = None
    span_note = None
    if kind == "page":
        page = order_review.pdf_page(raw, lo, preview=True, read_text=False)
        image = page["image"]
        if pages is None or len(pages) != page["count"]:
            pages = extract.physical_pages(raw, shutil.which("pdftotext"))
            reader = None
        if not pages or len(pages) != page["count"]:
            if found:
                raise ValueError("No verified alternative page is available.")
            return {"location": locator, "image": image, "alternative": None, "first_line": None,
                    "verdict": "Cannot check this quote. The text could not be aligned to the original pages.",
                    "reader": reader, "before": "", "match": "", "after": ""}
        text = pages[lo - 1]
        if frags and briefcheck._find(frags, text) is None:
            for number, contents in enumerate(pages, 1):
                if briefcheck._find(frags, contents) is not None:
                    alternative = f"p. {number}"
                    if found:
                        image = order_review.pdf_page(raw, number, preview=True, read_text=False)["image"]
                        text = contents
                    break
            else:
                for n in range(len(pages) - 1):
                    if briefcheck._find(frags, pages[n] + "\n" + pages[n + 1]) is not None:
                        span_note = f"The quote spans pages {n + 1} and {n + 2}. Check both pages."
                        break
                if not span_note and briefcheck._find(frags, "\n".join(pages)) is not None:
                    span_note = "The words span several pages. Check the original document."
    else:
        try:
            lines = raw.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            raise ValueError("This text document needs UTF-8 encoding for a preview.") from None
        if hi > len(lines):
            raise ValueError(f"The citation is outside this document of {len(lines)} lines.")
        text = "\n".join(lines[lo-1:hi])
        if frags and briefcheck._find(frags, text) is None:
            span = timeline._line_span(frags, lines)
            if span:
                alternative = timeline._fmt_lines(*span)
                if found:
                    lo, hi = span
                    text = "\n".join(lines[lo-1:hi])
        first_line = max(1, lo-3)
        before = "".join(line + "\n" for line in lines[first_line-1:lo-1])
        after = "".join("\n" + line for line in lines[hi:hi+3])

    if found and not alternative:
        raise ValueError("There is no separate verified location for this citation.")
    mark = None
    if not quote or not quote.strip():
        verdict = "No quote recorded."
    elif alternative and not found:
        verdict = f"The quote is outside the cited location. Found at {alternative}."
    elif span_note:
        verdict = span_note
    elif not text.strip():
        verdict = "No searchable text at this location."
    elif not frags:
        verdict = "The saved quote has no searchable words."
    elif briefcheck._find(frags, text) is None:
        verdict = "Quote not found at the cited location."
    else:
        mark = _marked(text, frags)
        verdict = "Quote matches here." if mark else "Words matched here. A unique continuous highlight is unavailable."
    prefix, match, suffix = mark or (text, "", "")
    return {"reader": reader, "location": alternative if found else locator, "alternative": alternative, "verdict": verdict,
            "first_line": first_line, "image": image, "before": before + prefix, "match": match, "after": suffix + after}
