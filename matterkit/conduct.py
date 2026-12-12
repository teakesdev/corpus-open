"""The conduct log: a per-case record of what was observed about the other side's conduct.

Example entry: on 2026-02-03 counsel for the defendant filed a brief longer than the page limit;
it bears on Local Rule 99(a); the source is Filings/motion.txt, p. 1, quoting "runs 40 pages". The CLI,
the MCP server and the web UI all call `add`, `list_`, `get`, `set_status`, `counts`, `suggestions` and
`export`, so an entry is refused or accepted the same way wherever it is entered.

The core rule: an entry cannot be saved without at least one source. A source is a registered
document, a page or place in it and an exact, non-empty quote, and the quote is looked up in the
document with the same check the timeline uses. "Not found" in a readable document refuses the entry.
"Can't check" (the document has no readable text) is allowed and labelled. Nothing about a check is
stored: every list, view and export looks each quote up again, so a document that changes afterwards
changes the verdict. A refusal writes nothing; an add or a status change commits all its rows
together. Nothing is ever deleted: an entry that is no longer wanted is marked withdrawn and keeps its
history.

The log records what was observed. It is not a finding and not a legal conclusion, and every list and
export says so. A person's reading of what an entry shows is kept apart, as an inference note that
only a person can write, and it is left out of an export unless asked for.

Additive tables only (store.SCHEMA); no existing table changes. `list_`, `get`, `counts`,
`suggestions` and `export` also work on a store opened with `store.connect_readonly` that predates
these tables: they report nothing. No network access of any kind.
"""
import csv
import io
import re
from collections.abc import Iterable
from datetime import date as _date
from decimal import Decimal, InvalidOperation

from . import briefcheck, subcase, timeline
from .quotecheck import CANT_CHECK, EXACT, NOT_FOUND, WRONG_PAGE
from .store import new_id, now_iso

STATUSES = ("observed", "raised-with-counsel", "raised-with-court", "ruled-on", "withdrawn")
LABELS = {"observed": "Observed", "raised-with-counsel": "Raised with counsel",
          "raised-with-court": "Raised with court", "ruled-on": "Ruled on", "withdrawn": "Withdrawn"}
ROUTES = ("rule-11", "28-usc-1927", "inherent-power", "local-rule", "other")
ROUTE_LABELS = {"rule-11": "Rule 11", "28-usc-1927": "28 U.S.C. § 1927", "inherent-power": "Inherent power",
                "local-rule": "Local rule", "other": "Other"}
WARNED_BY = ("court", "other-party")
WARNED_LABELS = {"court": "Court", "other-party": "Other party"}
RAISED = ("yes", "no", "unknown")
ROLES = ("event", "warning", "expense")
TABLES = ("conduct_entries", "conduct_sources", "conduct_fact_links", "conduct_history", "conduct_routes",
          "conduct_repeats")
NOTICE = "What was observed, with sources. Not a finding, and not a legal conclusion."
MAX_LINE = 200
MAX_TEXT = 300
MAX_QUOTE = 4000
MAX_NOTE = 1000
MAX_DAYS = 100000
MAX_CENTS = 9_999_999_999
_FILTERS = ", ".join(("active", "all") + STATUSES)
_FORMATS = ("md", "csv")
_SORTS = ("date", "rule")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONEY = re.compile(r"^\d+(\.\d{1,2})?$")

# The columns of a table (the nine the plan names first, then what a reader needs to weigh each entry).
COLUMNS = ("Date", "By", "What happened", "Rule/order", "Source and quote", "Source check", "Status",
           "Asked / court did", "Possible sanctions basis", "Warning", "Repeats", "Raised at the time",
           "Delay (as stated by the person)", "Expense (as stated by the person)",
           "Could support (a legal judgment, not a finding)")
GROUP_COLUMN = "Group (rule or order it bears on)"
INFERENCE_COLUMN = "Inference (not an observed fact)"
INFERENCE_PREFIX = "Inference (not an observed fact): "
SUMMARY_COLUMNS = ("Group", "Entries", "First date", "Last date", "After a warning", "After a court warning",
                   "After an other-party warning", "Delay as stated (days)", "Expense as stated (dollars)")
EXPLAINER = ("“Exact” in the source check means the quoted words were found in the registered document when this "
             "table was made, on the page or place given. It does not mean the document is true or complete, "
             "that the event was improper, or that any rule was broken. “Wrong page” means the words are in "
             "the document but not where the entry says; “can’t check” means the document has no readable text "
             "or has changed since it was registered; a quote that is not found is never saved. Delay and "
             "expense are as stated by the person who entered them. The last column is a legal judgment for a "
             "lawyer or the court to make, not something that was observed.")


class ConductError(ValueError):
    """A refused conduct-log operation; nothing was written. `kind` is "not-found" for an unknown
    entry id, so a front end can answer 404 instead of 400."""

    def __init__(self, msg, kind=None):
        super().__init__(msg)
        self.kind = kind


# -- checking input (no database access) --

def _line(value, what, limit=MAX_TEXT, required=False):
    """A short single-line field. Optional: None or blank -> None. Required: missing, blank or not
    text is refused. Anything not a string, with a line break or over `limit` is refused."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ConductError(f"{what} is missing")
        return None
    if not isinstance(value, str):
        raise ConductError(f"{what} must be text")
    value = value.strip()
    if len(value) > limit or "\n" in value or "\r" in value:
        raise ConductError(f"{what} must be one short line (at most {limit} characters)")
    return value


def _long_text(value, what, limit=MAX_NOTE):
    """An optional free-text field that may span lines: None or blank -> None."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConductError(f"{what} must be text")
    value = value.strip()
    if len(value) > limit:
        raise ConductError(f"{what} must be at most {limit} characters")
    return value or None


def _name(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ConductError(f"{what} is missing")
    return value


def _day(value, what):
    if not isinstance(value, str) or not _DAY.match(value.strip()):
        raise ConductError(f"{what} must be a day written like 2026-02-03")
    try:
        _date.fromisoformat(value.strip())
    except ValueError:
        raise ConductError(f"{what} is not a real day: {value!r}") from None
    return value.strip()


def _status(value, what="status"):
    """'Raised-with-court ' -> 'raised-with-court'. ConductError for anything that is not one of the statuses."""
    if isinstance(value, str) and value.strip().lower() in STATUSES:
        return value.strip().lower()
    raise ConductError(f"invalid {what} '{value}' — use one of: {', '.join(STATUSES)}")


def _filter(value):
    """'active' (everything but withdrawn), 'all' or one exact status -> the statuses it means."""
    if isinstance(value, str):
        v = value.strip().lower()
        if v == "active":
            return tuple(s for s in STATUSES if s != "withdrawn")
        if v == "all":
            return STATUSES
        if v in STATUSES:
            return (v,)
    raise ConductError(f"invalid status filter '{value}' — use one of: {_FILTERS}")


def _route(value):
    if isinstance(value, str) and value.strip().lower() in ROUTES:
        return value.strip().lower()
    raise ConductError(f"unknown route '{value}' — use one of: {', '.join(ROUTES)}")


def _routes(values):
    if values is None:
        return []
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise ConductError("routes must be a list; each is one of: " + ", ".join(ROUTES))
    out = []
    for v in values:
        r = _route(v)
        if r not in out:
            out.append(r)
    return out


def _ids(values, what, noun):
    if values is None:
        return []
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise ConductError(f"{what} must be a list of {noun} ids")
    out = []
    for v in values:
        if not isinstance(v, str) or not v.strip():
            raise ConductError(f"each of {what} must be a {noun} id")
        if v.strip() not in out:
            out.append(v.strip())
    return out


def _delay(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConductError("delay must be a whole number of days")
    if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        value = int(value.strip())
    if not isinstance(value, int) or value < 0 or value > MAX_DAYS:
        raise ConductError(f"delay must be a whole number of days, 0 to {MAX_DAYS}")
    return value


def _cents(value):
    """An amount in dollars -> whole cents. Refuses negatives, more than two decimals, a currency
    sign, a thousands comma or an exponent."""
    if value is None:
        return None
    bad = ConductError("expense must be an amount in dollars, like 12.50")
    if isinstance(value, bool):
        raise bad
    if isinstance(value, int):
        cents = value * 100
    elif isinstance(value, float):
        try:
            d = Decimal(repr(value))
        except InvalidOperation:
            raise bad from None
        if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.01")):
            raise bad
        cents = int(d * 100)
    elif isinstance(value, str) and _MONEY.match(value.strip()):
        cents = int(Decimal(value.strip()) * 100)
    else:
        raise bad
    if cents < 0 or cents > MAX_CENTS:
        raise ConductError("expense is out of range")
    return cents


def _is_agent(by):
    return isinstance(by, str) and (by.strip() == "agent" or by.strip().startswith("agent:"))


def _sources(value, what, required):
    """A list of typed {"document_id", "locator", "quote"} -> a cleaned list (repeats dropped).
    Shape only; the document and the quote are checked against the case afterwards."""
    if value is None or isinstance(value, (str, bytes, dict)) or not isinstance(value, Iterable):
        raise ConductError(f"{what} must be a list of sources: a registered document, a page or place and the exact quote")
    out = []
    for s in value:
        if not isinstance(s, dict):
            raise ConductError(f"each source must be a document, a page or place and the exact quote ({what})")
        doc = s.get("document_id")
        if not isinstance(doc, str) or not doc.strip():
            raise ConductError("a source needs a document: the id of a document registered in this case")
        loc = s.get("locator")
        if loc is None or (isinstance(loc, str) and not loc.strip()):
            raise ConductError("a source needs a page or place in the document (for example p. 4)")
        if not isinstance(loc, str):
            raise ConductError("a source's page or place must be text")
        loc = loc.strip()
        if len(loc) > MAX_LINE or "\n" in loc or "\r" in loc:
            raise ConductError(f"a source's page or place must be one short line (at most {MAX_LINE} characters)")
        quote = s.get("quote")
        if quote is None or (isinstance(quote, str) and not quote.strip()):
            raise ConductError("a source needs the exact quote from the document: the words that show it")
        if not isinstance(quote, str):
            raise ConductError("a source's quote must be text")
        quote = quote.strip()
        if len(quote) > MAX_QUOTE:
            raise ConductError(f"a source's quote must be at most {MAX_QUOTE} characters")
        if not briefcheck._fragments(quote):
            raise ConductError("a source's quote has no words in it to look for")
        item = {"document_id": doc.strip(), "locator": loc, "quote": quote}
        if item not in out:
            out.append(item)
    if required and not out:
        raise ConductError(f"an entry needs at least one source ({what}): a registered document, a page or "
                           "place and the exact quote")
    return out


def sources_from_refs(conn, refs, quotes):
    """['rel_path@page', ...] and ['exact quote', ...] -> typed sources, each quote paired with the
    source in its position. A source with no quote comes back with quote None (add refuses it). The
    split is on the LAST '@', so a file name that has an '@' needs a trailing '@' when it is cited
    without a page. Refuses a document that is not registered here, and more quotes than sources."""
    for value, what in ((refs, "sources"), (quotes if quotes is not None else [], "quotes")):
        if isinstance(value, (str, bytes, dict)) or not isinstance(value, Iterable):
            raise ConductError(f"{what} must be a list")
    refs, quotes = list(refs), list(quotes if quotes is not None else [])
    if len(quotes) > len(refs):
        raise ConductError("more quotes than sources: give each source its own quote, in the same order")
    out = []
    for i, ref in enumerate(refs):
        if not isinstance(ref, str) or not ref.strip():
            raise ConductError("a source needs a document: rel_path@page")
        rel, at, locator = ref.rpartition("@")
        if not at:
            rel, locator = ref, ""
        row = conn.execute("SELECT id FROM documents WHERE rel_path=?", (rel,)).fetchone()
        if row is None:
            raise ConductError(f"'{rel}' is not a document registered in this case — add the file to the case "
                               "(ingest) or check the name; use rel_path@page, splitting on the last '@'")
        out.append({"document_id": row[0], "locator": locator.strip() or None,
                    "quote": quotes[i] if i < len(quotes) else None})
    return out


# -- reading --

def _has_tables(conn):
    marks = ",".join("?" * len(TABLES))
    found = conn.execute(f"SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN ({marks})",
                         TABLES).fetchall()[0][0]
    return found == len(TABLES)


def _status_of(conn, entry_id):
    """The stored status of an entry, or None if there is no such entry."""
    rows = conn.execute("SELECT status FROM conduct_entries WHERE id=?", (entry_id,)).fetchall()
    return rows[0][0] if rows else None


def _amount(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def _norm(text):
    return " ".join(str(text).lower().split())


class _Docs:
    """One briefcheck.Docs for a whole list or export, so each document is read once."""

    def __init__(self, conn, matter_dir, use_pdftotext):
        try:
            docket, _ = briefcheck.load_docket(matter_dir)
        except ValueError as e:
            raise ConductError(str(e)) from None
        self.docs = briefcheck.Docs(conn, matter_dir, docket, use_pdftotext)

    def check(self, rel, locator, quote):
        return timeline.check_quote(self.docs, rel, locator, quote)

    def close(self):
        self.docs.close()


def _history(conn, entry_id):
    rows = conn.execute(
        "SELECT from_status, to_status, note, court_action, recorded_by, created_at FROM conduct_history"
        " WHERE entry_id=? ORDER BY created_at, rowid", (entry_id,)).fetchall()
    return [{"from_status": r[0], "to_status": r[1], "note": r[2], "court_action": r[3], "recorded_by": r[4],
             "created_at": r[5]} for r in rows]


def _entry(conn, row, docs):
    eid = row["id"]
    sources = []
    for s in conn.execute("SELECT s.role, s.document_id, d.rel_path, s.locator, s.quote FROM conduct_sources s"
                          " LEFT JOIN documents d ON d.id=s.document_id WHERE s.entry_id=?"
                          " ORDER BY CASE s.role WHEN 'event' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, s.rowid",
                          (eid,)).fetchall():
        rel = s[2] or ""
        got = docs.check(rel, s[3], s[4]) if rel else {"verdict": CANT_CHECK, "where": "",
                                                       "note": "not registered in this case"}
        sources.append({"role": s[0], "document_id": s[1], "rel_path": rel, "locator": s[3], "quote": s[4],
                        "verdict": got["verdict"], "where": got["where"], "note": got["note"]})
    warned = {"by": row["warned_by"], "on": row["warned_on"]} if row["warned_by"] and row["warned_on"] else None
    after = warned if warned and warned["on"] < row["occurred_on"] else None
    expense = None
    if row["expense_cents"] is not None:
        expense = {"cents": row["expense_cents"], "amount": _amount(row["expense_cents"]), "for": row["expense_for"]}
    repeats = [{"id": r[0], "date": r[1], "text": r[2], "status": r[3]} for r in conn.execute(
        "SELECT e.id, e.occurred_on, e.what, e.status FROM conduct_repeats r JOIN conduct_entries e ON e.id=r.earlier_id"
        " WHERE r.entry_id=? ORDER BY r.rowid", (eid,)).fetchall()]
    facts = [{"id": r[0], "text": r[1], "label": r[2]} for r in conn.execute(
        "SELECT l.assertion_id, a.text, a.status FROM conduct_fact_links l LEFT JOIN assertions a ON a.id=l.assertion_id"
        " WHERE l.entry_id=? ORDER BY l.rowid", (eid,)).fetchall()]
    routes = [{"route": r[0], "label": ROUTE_LABELS.get(r[0], r[0])} for r in conn.execute(
        "SELECT route FROM conduct_routes WHERE entry_id=? ORDER BY rowid", (eid,)).fetchall()]
    return {"id": eid, "date": row["occurred_on"], "by": row["by_whom"], "text": row["what"],
            "bears_on": row["bears_on"], "sanctions_basis": row["sanctions_basis"], "asked": row["relief_asked"],
            "court_action": row["court_action"], "status": row["status"],
            "status_label": LABELS.get(row["status"], row["status"]), "warned": warned, "after_warning": after,
            "raised_then": row["raised_then"], "raised_how": row["raised_how"], "delay_days": row["delay_days"],
            "expense": expense, "inference_note": row["inference_note"], "routes": routes, "repeats": repeats,
            "facts": facts, "sources": sources, "created_by": row["created_by"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "history": _history(conn, eid)}


def _entries(conn, matter_dir, rows, use_pdftotext):
    if not rows:
        return []
    docs = _Docs(conn, matter_dir, use_pdftotext)
    try:
        return [_entry(conn, r, docs) for r in rows]
    finally:
        docs.close()


def get(conn, matter_dir, entry_id, use_pdftotext=True):
    """One entry with its sources (each checked against its document now), links and history, or None."""
    if not _has_tables(conn) or not isinstance(entry_id, str):
        return None
    rows = conn.execute("SELECT * FROM conduct_entries WHERE id=?", (entry_id,)).fetchall()
    return _entries(conn, matter_dir, rows, use_pdftotext)[0] if rows else None


def list_(conn, matter_dir, status="active", by=None, route=None, rule=None, use_pdftotext=True):
    """Entries oldest first (then in the order they were added), each source checked against its
    document now. `status` is "active" (everything but withdrawn), "all" or one exact status. `by`
    and `rule` keep entries whose actor or rule/order contains that text, ignoring case and spacing;
    `route` keeps entries tagged with that route. Returns [] on a store that predates the tables, so
    a read-only caller never crashes."""
    wanted = _filter(status)
    for value, what in ((by, "by"), (rule, "rule")):
        if value is not None and not isinstance(value, str):
            raise ConductError(f"{what} must be text")
    route = _route(route) if route is not None else None
    if not _has_tables(conn):
        return []
    sql = "SELECT * FROM conduct_entries WHERE status IN (%s)" % ",".join("?" * len(wanted))
    params = list(wanted)
    if route:
        sql += " AND id IN (SELECT entry_id FROM conduct_routes WHERE route=?)"
        params.append(route)
    sql += " ORDER BY occurred_on, created_at, rowid"
    rows = conn.execute(sql, params).fetchall()
    if by is not None and _norm(by):
        rows = [r for r in rows if _norm(by) in _norm(r["by_whom"])]
    if rule is not None and _norm(rule):
        rows = [r for r in rows if _norm(rule) in _norm(r["bears_on"])]
    return _entries(conn, matter_dir, rows, use_pdftotext)


def counts(conn):
    """{status: n} for the five statuses plus "active" (everything but withdrawn). All zero on a
    store that predates the tables."""
    out = dict.fromkeys(STATUSES, 0)
    if _has_tables(conn):
        for r in conn.execute("SELECT status, COUNT(*) FROM conduct_entries GROUP BY status").fetchall():
            out[r[0]] = r[1]
    out["active"] = sum(n for s, n in out.items() if s != "withdrawn")
    return out


def suggestions(conn):
    """Actors and rules already used in this case, most used first, to offer for the next entry."""
    out = {"bears_on": [], "by_whom": []}
    if _has_tables(conn):
        for key, col in (("bears_on", "bears_on"), ("by_whom", "by_whom")):
            out[key] = [r[0] for r in conn.execute(
                f"SELECT {col} FROM conduct_entries GROUP BY {col} ORDER BY COUNT(*) DESC, {col}").fetchall()]
    return out


# -- writing --

def _begin(conn):
    """Take the write lock before reading what the write depends on, so two people changing the same
    case at once wait for each other instead of deadlocking or acting on a stale read."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


_LOST = (timeline._PROBLEMS["changed"], timeline._PROBLEMS["missing"])


def _resolve_documents(conn, sources, what):
    """Add each source's registered rel_path; refuse a document that is not registered here."""
    out = []
    for s in sources:
        row = conn.execute("SELECT rel_path FROM documents WHERE id=?", (s["document_id"],)).fetchone()
        if row is None:
            raise ConductError(f"unknown document {s['document_id']} — cite only documents registered in this "
                               f"case ({what})")
        out.append(dict(s, rel_path=row[0]))
    return out


def _check_sources(conn, matter_dir, tagged, use_pdftotext):
    """[(role, source)] -> the check of each, read from the documents now. A quote that is not found
    in a readable document, or a document that went missing or changed since it was registered,
    refuses the entry; wrong page and can't-check (no readable text) are kept and labelled."""
    docs = _Docs(conn, matter_dir, use_pdftotext)
    try:
        checks = []
        for role, s in tagged:
            got = docs.check(s["rel_path"], s["locator"], s["quote"])
            where = f"{s['rel_path']}, {s['locator']}"
            if got["verdict"] == NOT_FOUND:
                raise ConductError(f"the quote was not found in {where} ({got['note']}), so nothing was saved: "
                                   f"“{s['quote'][:80]}”")
            if got["verdict"] == CANT_CHECK and got["note"] in _LOST:
                raise ConductError(f"{s['rel_path']}: {got['note']} — add the file to the case again (ingest) "
                                   "so the quote can be checked, then enter this again")
            checks.append({"role": role, "rel_path": s["rel_path"], "locator": s["locator"],
                           "verdict": got["verdict"], "where": got["where"], "note": got["note"]})
        return checks
    finally:
        docs.close()


def add(conn, matter_dir, date=None, by_whom=None, text=None, bears_on=None, sources=None, sanctions_basis=None,
        asked=None, facts=(), warned_by=None, warned_on=None, warning_sources=(), repeat_of=(), raised_then=None,
        raised_how=None, delay_days=None, expense=None, expense_for=None, expense_sources=(), routes=(),
        inference_note=None, by="human", use_pdftotext=True):
    """Log one observation. `sources` are typed {"document_id", "locator", "quote"}: at least one, each a
    registered document, a page or place and the exact quote, and each quote is looked up in its
    document (timeline.check_quote). A warning needs all three of `warned_by` ("court" or
    "other-party"), `warned_on` and `warning_sources`; an expense needs `expense` (dollars, kept in
    whole cents) and `expense_for`, with receipts in `expense_sources`. `facts` are assertion ids,
    `repeat_of` ids of earlier entries that are not withdrawn, `routes` some of ROUTES. `inference_note`
    is a person's reading, never an agent's. `by` is the caller's store.attribution value.
    `matter_dir` is the case folder: a source that is a subcase's reference to a parent document is
    re-hashed against the parent before anything is written, and a parent that changed or went
    missing raises subcase.SubcaseError (propagated).

    Refuses anything malformed, an unregistered document, a quote that is not in a readable document
    and a document that changed since it was registered (ConductError). The entry, its sources, links
    and its first history row (None -> observed) commit together, so a refusal or a failure writes
    nothing. Returns {"id", "status", "status_label", "created_by", "checks"}, one check per source:
    {"role", "rel_path", "locator", "verdict", "where", "note"}."""
    by = _name(by, "who is making this entry")
    day = _day(date, "date")
    who = _line(by_whom, "by whom", MAX_LINE, required=True)
    what = _line(text, "what happened", MAX_TEXT, required=True)
    rule = _line(bears_on, "the rule or order it bears on", MAX_LINE, required=True)
    event = _sources(sources, "sources", required=True)
    basis = _line(sanctions_basis, "possible sanctions basis", MAX_TEXT)
    relief = _line(asked, "what was asked for", MAX_TEXT)
    fact_ids = _ids(facts, "facts", "fact")
    earlier = _ids(repeat_of, "repeat_of", "earlier entry")
    route_list = _routes(routes)

    w_by = None if warned_by is None or (isinstance(warned_by, str) and not warned_by.strip()) else warned_by
    w_on = None if warned_on is None or (isinstance(warned_on, str) and not warned_on.strip()) else warned_on
    w_src = [] if warning_sources is None or (isinstance(warning_sources, (list, tuple)) and not warning_sources) \
        else _sources(warning_sources, "warning sources", required=False)
    if w_by is not None or w_on is not None or w_src:
        if w_by is None or w_on is None or not w_src:
            raise ConductError("a warning needs all three: who warned (court or other-party), the date of the "
                               "warning and a source with its exact quote")
        if not isinstance(w_by, str) or w_by.strip().lower() not in WARNED_BY:
            raise ConductError(f"a warning is from the court or the other-party, not '{w_by}'")
        w_by = w_by.strip().lower()
        w_on = _day(w_on, "the warning date")

    then = "unknown" if raised_then is None else raised_then
    if not isinstance(then, str) or then.strip().lower() not in RAISED:
        raise ConductError("raised at the time must be yes, no or unknown")
    then = then.strip().lower()
    how = _line(raised_how, "how it was raised", MAX_TEXT)
    days = _delay(delay_days)
    cents = _cents(expense)
    why = _line(expense_for, "what the expense was for", MAX_TEXT)
    e_src = [] if expense_sources is None or (isinstance(expense_sources, (list, tuple)) and not expense_sources) \
        else _sources(expense_sources, "expense sources", required=False)
    if cents is None and (why or e_src):
        raise ConductError("an expense needs its amount: say how much it was, in dollars")
    if cents is not None and not why:
        raise ConductError("an expense needs what it was for")
    inference = _long_text(inference_note, "the inference note")
    if inference and _is_agent(by):
        raise ConductError("only a person can add an inference note: it is a reading of what the entry shows, "
                           "not something that was observed")

    entry_id, when = new_id("ce_"), now_iso()
    if entry_id in earlier:
        raise ConductError("an entry cannot repeat itself")

    tagged = ([("event", s) for s in event] + [("warning", s) for s in w_src] + [("expense", s) for s in e_src])
    resolved = _resolve_documents(conn, [s for _, s in tagged], "sources")
    tagged = [(role, r) for (role, _), r in zip(tagged, resolved)]
    if matter_dir is not None:  # parents are re-hashed before the write lock is taken
        ids = []
        for _, s in tagged:
            if {"document_id": s["document_id"]} not in ids:
                ids.append({"document_id": s["document_id"]})
        subcase.resolve_parent_sources(matter_dir, ids, conn)
    checks = _check_sources(conn, matter_dir, tagged, use_pdftotext)

    with conn:
        _begin(conn)
        for fid in fact_ids:
            if not conn.execute("SELECT 1 FROM assertions WHERE id=?", (fid,)).fetchall():
                raise ConductError(f"unknown fact {fid} — link only facts recorded in this case")
        for rid in earlier:
            row = conn.execute("SELECT status FROM conduct_entries WHERE id=?", (rid,)).fetchall()
            if not row:
                raise ConductError(f"unknown earlier entry {rid} — repeat only entries logged in this case")
            if row[0][0] == "withdrawn":
                raise ConductError(f"earlier entry {rid} is withdrawn — it cannot be repeated")
        conn.execute(
            "INSERT INTO conduct_entries (id,occurred_on,by_whom,what,bears_on,sanctions_basis,relief_asked,status,"
            "warned_by,warned_on,raised_then,raised_how,delay_days,expense_cents,expense_for,inference_note,"
            "created_by,created_at) VALUES (?,?,?,?,?,?,?,'observed',?,?,?,?,?,?,?,?,?,?)",
            (entry_id, day, who, what, rule, basis, relief, w_by, w_on, then, how, days, cents,
             why if cents is not None else None, inference, by, when))
        for role, s in tagged:
            conn.execute("INSERT OR IGNORE INTO conduct_sources (entry_id,role,document_id,locator,quote)"
                         " VALUES (?,?,?,?,?)", (entry_id, role, s["document_id"], s["locator"], s["quote"]))
        for fid in fact_ids:
            conn.execute("INSERT INTO conduct_fact_links (entry_id,assertion_id) VALUES (?,?)", (entry_id, fid))
        for r in route_list:
            conn.execute("INSERT INTO conduct_routes (entry_id,route) VALUES (?,?)", (entry_id, r))
        for rid in earlier:
            conn.execute("INSERT INTO conduct_repeats (entry_id,earlier_id) VALUES (?,?)", (entry_id, rid))
        conn.execute("INSERT INTO conduct_history (id,entry_id,from_status,to_status,note,court_action,recorded_by,"
                     "created_at) VALUES (?,?,NULL,'observed',NULL,NULL,?,?)", (new_id("ch_"), entry_id, by, when))
    return {"id": entry_id, "status": "observed", "status_label": LABELS["observed"], "created_by": by,
            "checks": checks}


def set_status(conn, entry_id, status, court_action=None, note=None, by="human"):
    """Move an entry to another status and record who, when and why. Any move between the five
    statuses is allowed (a withdrawn entry can be put back as observed). Refuses an unknown id (kind
    "not-found"), an invalid status, a change to the status it already has, "ruled-on" with no
    account of what the court did (given now, or already on the entry) and any change made by an
    agent: only a person decides where an entry stands. The update and its history row commit
    together; an entry that someone else changed in the meantime is refused rather than overwritten.
    Returns {"id", "from_status", "status", "status_label", "note", "court_action", "recorded_by",
    "created_at"}."""
    status = _status(status)
    note = _long_text(note, "note")
    court_action = _line(court_action, "what the court did", MAX_TEXT)
    by = _name(by, "who is making this change")
    if _is_agent(by):
        raise ConductError("only a person can change an entry's status")
    if not isinstance(entry_id, str) or not entry_id:
        raise ConductError(f"no entry with id '{entry_id}'", kind="not-found")
    with conn:
        _begin(conn)
        current = _status_of(conn, entry_id) if _has_tables(conn) else None
        if current is None:
            raise ConductError(f"no entry with id '{entry_id}' in this case", kind="not-found")
        if current == status:
            raise ConductError(f"{entry_id} is already {LABELS[status]}")
        stored = conn.execute("SELECT court_action FROM conduct_entries WHERE id=?", (entry_id,)).fetchone()[0]
        if status == "ruled-on" and not (court_action or stored):
            raise ConductError("ruled on needs what the court did: say what the court ruled or ordered")
        when = now_iso()
        moved = conn.execute("UPDATE conduct_entries SET status=?, updated_at=?, court_action=COALESCE(?, court_action)"
                             " WHERE id=? AND status=?", (status, when, court_action, entry_id, current))
        if moved.rowcount != 1:
            raise ConductError(f"{entry_id} was changed by someone else just now — look at the list again")
        conn.execute("INSERT INTO conduct_history (id,entry_id,from_status,to_status,note,court_action,recorded_by,"
                     "created_at) VALUES (?,?,?,?,?,?,?,?)",
                     (new_id("ch_"), entry_id, current, status, note, court_action, by, when))
    return {"id": entry_id, "from_status": current, "status": status, "status_label": LABELS[status],
            "note": note, "court_action": court_action or stored, "recorded_by": by, "created_at": when}


# -- showing: groups, text listing, tables --

def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def groups(entries):
    """Entries (in date order) grouped by the rule or order they bear on, spacing and case ignored, in
    the order each group's first entry occurs. Each group: {"heading", "count", "first", "last",
    "after_warning": {"total", "court", "other_party"}, "delay_days", "expense_cents", "expense",
    "entry_ids"}. The totals count only what was entered: a blank delay or expense adds nothing."""
    order, by_key = [], {}
    for e in entries:
        key = _norm(e["bears_on"])
        if key not in by_key:
            by_key[key] = []
            order.append(key)
        by_key[key].append(e)
    return [summarize(by_key[k], heading=by_key[k][0]["bears_on"]) for k in order]


def summarize(entries, heading):
    after = [e["after_warning"] for e in entries if e["after_warning"]]
    cents = sum(e["expense"]["cents"] for e in entries if e["expense"])
    dates = [e["date"] for e in entries]
    return {"heading": heading, "count": len(entries), "first": min(dates) if dates else None,
            "last": max(dates) if dates else None,
            "after_warning": {"total": len(after), "court": sum(1 for a in after if a["by"] == "court"),
                              "other_party": sum(1 for a in after if a["by"] == "other-party")},
            "delay_days": sum(e["delay_days"] or 0 for e in entries),
            "delay_stated": any(e["delay_days"] is not None for e in entries),
            "expense_cents": cents, "expense": _amount(cents),
            "expense_stated": any(e["expense"] for e in entries), "entry_ids": [e["id"] for e in entries]}


def _summary_line(g):
    span = g["first"] if g["first"] == g["last"] else f"{g['first']} to {g['last']}"
    a = g["after_warning"]
    parts = [f"{_plural(g['count'], 'entry', 'entries')}, {span}",
             f"after a warning: {a['total']} (court {a['court']}, other party {a['other_party']})"]
    if g["delay_stated"]:
        parts.append(f"delay as stated: {_plural(g['delay_days'], 'day', 'days')}")
    if g["expense_stated"]:
        parts.append(f"expense as stated: ${g['expense']}")
    return "; ".join(parts)


def _source_text(s):
    return f"{s['rel_path']}, {s['locator']}: “{s['quote']}”"


def _verdict_text(s):
    extra = s["note"] or (f"found at {s['where']}" if s["verdict"] == WRONG_PAGE and s["where"] else "")
    return f"{s['verdict']} ({extra})" if extra else s["verdict"]


def _days(n):
    return f"{_plural(n, 'day', 'days')} (as stated by the person)"


def _expense_text(x):
    return f"${x['amount']} for {x['for']} (as stated by the person)"


def render_list(entries):
    """The entries as plain text for the terminal, led by the line that says what a list is and is not."""
    out = [NOTICE, ""]
    if not entries:
        return "\n".join(out) + "\nNo entries.\n"
    for e in entries:
        out.append(f"{e['id']} [{e['status_label']}] {e['date']}, {e['by']}")
        out.append(f"  {e['text']}")
        out.append(f"  Rule/order: {e['bears_on']}")
        ev = [s for s in e["sources"] if s["role"] == "event"]
        for i, s in enumerate(ev, 1):
            out.append(f"  Source{f' {i}' if len(ev) > 1 else ''}: {_source_text(s)} — {_verdict_text(s)}")
        for s in e["sources"]:
            if s["role"] == "warning" and e["warned"]:
                who = e["warned"]["by"].replace("-", " ")
                out.append(f"  Warned by the {who} on {e['warned']['on']}: {_source_text(s)} — {_verdict_text(s)}")
        if e["after_warning"]:
            out.append(f"  After the warning of {e['after_warning']['on']} ({e['after_warning']['by']})")
        for r in e["repeats"]:
            out.append(f"  Repeats {r['id']} ({r['date']}: {r['text']})")
        if e["raised_then"] != "unknown":
            out.append(f"  Raised at the time: {e['raised_then']}" + (f" ({e['raised_how']})" if e["raised_how"] else ""))
        if e["delay_days"] is not None:
            out.append(f"  Delay: {_days(e['delay_days'])}")
        if e["expense"]:
            out.append(f"  Expense: {_expense_text(e['expense'])}")
            for s in e["sources"]:
                if s["role"] == "expense":
                    out.append(f"    Receipt: {_source_text(s)} — {_verdict_text(s)}")
        if e["routes"]:
            out.append("  Could support (a legal judgment, not a finding): " + ", ".join(r["label"] for r in e["routes"]))
        if e["sanctions_basis"]:
            out.append(f"  Possible sanctions basis: {e['sanctions_basis']}")
        if e["asked"]:
            out.append(f"  Asked: {e['asked']}")
        if e["court_action"]:
            out.append(f"  Court did: {e['court_action']}")
        if e["inference_note"]:
            out.append(f"  {INFERENCE_PREFIX}{e['inference_note']}")
        line = f"  added by {e['created_by']} on {e['created_at']}"
        if len(e["history"]) > 1:
            h = e["history"][-1]
            line += (f"; last change: {LABELS.get(h['to_status'], h['to_status'])} by {h['recorded_by']} on {h['created_at']}"
                     + (f": {h['note']}" if h["note"] else ""))
        out.append(line)
        out.append("")
    return "\n".join(out)


def describe_add(result):
    """What `add` did, as plain text for the terminal and the MCP server: the entry, then what each
    quote checked to. A source whose document has no readable text says it was saved without a check."""
    out = [f"{result['id']} [{result['status_label']}] by {result['created_by']}"]
    for c in result["checks"]:
        tag = "" if c["role"] == "event" else f" ({c['role']})"
        if c["verdict"] == CANT_CHECK:
            what = f"{c['verdict']} ({c['note']}) — saved without a check"
        else:
            what = _verdict_text(c)
        out.append(f"  {c['rel_path']}, {c['locator']}{tag}: {what}")
    return "\n".join(out) + "\n"


def escape_cell(text, fmt):
    """One table cell as safe text. Line breaks become spaces, so a cell stays on its row. A cell that
    starts with =, +, - or @ (after any leading space) gets a leading apostrophe, so a spreadsheet
    does not run it as a formula. For markdown a pipe is escaped and <, > and & are written as HTML
    entities, so a cell cannot add a column or markup."""
    if text is None:
        return ""
    s = re.sub(r"\s*[\r\n]+\s*", " ", str(text)).strip()
    if s[:1] in ("=", "+", "-", "@"):
        s = "'" + s
    if fmt == "md":
        s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
    return s


def _cells(e, with_inference):
    ev = [s for s in e["sources"] if s["role"] == "event"]
    many = len(ev) > 1
    tag = (lambda i: f"[{i}] ") if many else (lambda i: "")
    source = " ; ".join(f"{tag(i)}{_source_text(s)}" for i, s in enumerate(ev, 1))
    check = " ; ".join(f"{tag(i)}{_verdict_text(s)}" for i, s in enumerate(ev, 1))
    asked = "; ".join(p for p in (f"Asked: {e['asked']}" if e["asked"] else "",
                                  f"Court did: {e['court_action']}" if e["court_action"] else "") if p)
    warning = ""
    if e["warned"]:
        ws = [s for s in e["sources"] if s["role"] == "warning"]
        warning = (f"{WARNED_LABELS[e['warned']['by']]} warned on {e['warned']['on']}: "
                   + " ; ".join(f"{_source_text(s)} [{s['verdict']}]" for s in ws))
    repeats = "; ".join(f"Repeats {r['id']} ({r['date']}: {r['text']})" for r in e["repeats"])
    raised = "" if e["raised_then"] == "unknown" and not e["raised_how"] else (
        e["raised_then"] + (f" ({e['raised_how']})" if e["raised_how"] else ""))
    expense = ""
    if e["expense"]:
        expense = _expense_text(e["expense"])
        rs = [s for s in e["sources"] if s["role"] == "expense"]
        if rs:
            expense += " — receipt: " + " ; ".join(f"{_source_text(s)} [{s['verdict']}]" for s in rs)
    row = [e["date"], e["by"], e["text"], e["bears_on"], source, check, e["status_label"], asked,
           e["sanctions_basis"] or "", warning, repeats, raised,
           _days(e["delay_days"]) if e["delay_days"] is not None else "", expense,
           ", ".join(r["label"] for r in e["routes"])]
    if with_inference:
        row.append(INFERENCE_PREFIX + e["inference_note"] if e["inference_note"] else "")
    return row


def _md_table(rows, with_inference):
    head = list(COLUMNS) + ([INFERENCE_COLUMN] if with_inference else [])
    line = lambda cells: "| " + " | ".join(cells) + " |"  # noqa: E731
    out = [line([escape_cell(h, "md") for h in head]), line(["---"] * len(head))]
    out += [line([escape_cell(c, "md") for c in r]) for r in rows]
    return out


def _csv_text(rows):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def export(conn, matter_dir, fmt="md", status="active", sort="date", with_inference=False, use_pdftotext=True):
    """The log as a table: "md" (markdown) or "csv", oldest first (`sort="date"`) or grouped by the
    rule or order each entry bears on (`sort="rule"`), withdrawn entries left out unless `status`
    asks for them. Every table opens with the line that says what it is and is not, shows the check
    of each quote as the documents stand now, and carries a summary of the rows shown. An inference
    note is included only with `with_inference`. Markdown carries the summary in the text; a CSV
    carries it in `summary_text`, to be saved beside it. Escapes pipes, line breaks and the leading
    characters a spreadsheet would run as a formula. Returns {"text", "summary_text", "count"} and
    writes nothing."""
    if not isinstance(fmt, str) or fmt.strip().lower() not in _FORMATS:
        raise ConductError(f"invalid format '{fmt}' — use one of: {', '.join(_FORMATS)}")
    if not isinstance(sort, str) or sort.strip().lower() not in _SORTS:
        raise ConductError(f"invalid sort '{sort}' — use one of: {', '.join(_SORTS)}")
    if not isinstance(with_inference, bool):
        raise ConductError("with_inference must be true or false")
    fmt, sort = fmt.strip().lower(), sort.strip().lower()
    entries = list_(conn, matter_dir, status, use_pdftotext=use_pdftotext)
    by_rule = groups(entries) if sort == "rule" else None
    shown = ([e for g in by_rule for e in entries if e["id"] in g["entry_ids"]] if by_rule else entries)
    if fmt == "md":
        text = _export_md(entries, by_rule, with_inference)
        return {"text": text, "summary_text": None, "count": len(entries)}
    head = ([GROUP_COLUMN] if by_rule else []) + list(COLUMNS) + ([INFERENCE_COLUMN] if with_inference else [])
    rows = [[NOTICE], head]
    heading_of = {i: g["heading"] for g in (by_rule or []) for i in g["entry_ids"]}
    for e in shown:
        cells = [escape_cell(c, "csv") for c in _cells(e, with_inference)]
        rows.append(([escape_cell(heading_of[e["id"]], "csv")] if by_rule else []) + cells)
    summary = [[NOTICE], list(SUMMARY_COLUMNS)]
    for g in (by_rule if by_rule else ([summarize(entries, "All entries")] if entries else [])):
        a = g["after_warning"]
        summary.append([escape_cell(g["heading"], "csv"), str(g["count"]), g["first"], g["last"], str(a["total"]),
                        str(a["court"]), str(a["other_party"]),
                        str(g["delay_days"]) if g["delay_stated"] else "",
                        g["expense"] if g["expense_stated"] else ""])
    return {"text": _csv_text(rows), "summary_text": _csv_text(summary), "count": len(entries)}


def _export_md(entries, by_rule, with_inference):
    out = ["# Conduct log", "", NOTICE, "", EXPLAINER, ""]
    if not entries:
        return "\n".join(out + ["No entries.", ""])
    by_id = {e["id"]: e for e in entries}
    if by_rule is None:
        out += [_summary_line(summarize(entries, "All entries")), ""]
        out += _md_table([_cells(e, with_inference) for e in entries], with_inference) + [""]
    else:
        for g in by_rule:
            out += [f"## {escape_cell(g['heading'], 'md')} ({_plural(g['count'], 'entry', 'entries')})", "",
                    _summary_line(g), ""]
            out += _md_table([_cells(by_id[i], with_inference) for i in g["entry_ids"]], with_inference) + [""]
    return "\n".join(out)
