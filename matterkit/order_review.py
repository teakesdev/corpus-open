"""Read a registered scheduling order one page at a time, using local tools only."""
import base64
import os
import re
import subprocess
from datetime import date
from pathlib import Path

from .briefcheck import _split_pages

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
_MONTH = "|".join(MONTHS)
_DATES = re.compile(rf"\b(?:(?P<iso>[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})|"
                    rf"(?P<month>{_MONTH})\s+(?P<day>[0-9]{{1,2}}),?\s+(?P<year>[0-9]{{4}}))\b", re.I)


# Show the source wording for event-dependent timing. Never turn a duration into a calendar date.
_RELATIVE = re.compile(r"\b(?:business\s+|calendar\s+)?(?:days?|weeks?|months?|hours?)\s+"
                       r"(?:after|before|from|following|of|prior to)\b", re.I)


class OrderError(ValueError):
    pass


def dates_in(text):
    """Offer literal calendar dates. An order may mention dates unrelated to an obligation."""
    found = {}
    for hit in _DATES.finditer(text):
        try:
            value = (date.fromisoformat(hit["iso"]) if hit["iso"] else
                     date(int(hit["year"]), MONTHS.index(hit["month"].title()) + 1, int(hit["day"])))
        except ValueError:
            continue
        found[value.isoformat()] = hit[0]
    return found


def _poppler(tool, args, raw):
    try:
        result = subprocess.run([tool, *args], input=raw, capture_output=True, timeout=25,
                                env={**os.environ, "LC_ALL": "C"})
    except FileNotFoundError:
        raise OrderError(f"PDF review needs {tool}. Install Poppler on this computer to review the original pages.") from None
    except subprocess.TimeoutExpired:
        raise OrderError("This PDF took too long to open.") from None
    if result.returncode:
        raise OrderError("This PDF page could not be opened. Check whether the original is damaged or password protected.")
    return result.stdout


def pdf_page(raw, page, *, preview, read_text=True):
    image = None
    info = _poppler("pdfinfo", ["-"], raw)
    total = re.search(rb"^Pages:\s*(\d+)\s*$", info, re.M)
    if not total:
        raise OrderError("Could not determine how many pages this PDF contains.")
    count = int(total[1])
    if not 1 <= page <= count:
        raise OrderError("That page is outside the document.")
    args = ["-f", str(page), "-l", str(page)]
    text = ""
    if read_text:
        text = _poppler("pdftotext", [*args, "-layout", "-enc", "UTF-8", "-", "-"], raw).decode("utf-8").rstrip("\f")
    if preview:
        png = _poppler("pdftoppm", [*args, "-scale-to", "1400", "-singlefile", "-png", "-"], raw)
        image = base64.b64encode(png).decode("ascii")
    return {"page": page, "count": count, "text": text, "image": image}


def read_page(raw, name, page, *, preview):
    ext = Path(name).suffix.lower()
    image = None
    if ext == ".pdf":
        data = pdf_page(raw, page, preview=preview)
        count, text, image = data["count"], data["text"], data["image"]
    elif ext in (".md", ".txt"):
        try:
            pages, _ = _split_pages(raw.decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise OrderError("The text order must be saved as UTF-8.") from None
        count = len(pages)
        if not 1 <= page <= count:
            raise OrderError("That page is outside the order.")
        text = pages[page - 1]
    else:
        raise OrderError("Choose a PDF, plain text, or Markdown order.")
    conditional = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n\s*\n", text) if _RELATIVE.search(s)]
    return {"conditional": conditional, "page": page, "count": count, "text": text, "image": image, "dates": dates_in(text)}
