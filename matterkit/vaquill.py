"""Vaquill case law search: what the kit checks and says, with no network code in it.

Vaquill (https://www.vaquill.ai, api.vaquill.ai) is a paid case law API, so it is the most guarded lookup
the kit has (RFC 0001, amendment 2026-12-09). The transport is matterkit.adapters.vaquill; this module
holds everything that must be decided before anything is sent, so a refusal never loads network code:

- the query forms Vaquill rejects (refused here, before a request or a charge), and text shaped like a
  Social Security number, an email address or a phone number, which never goes to a paid third party;
- Vaquill's own court ids, the state and date filters, and the 1 to 100 limit;
- the person's grant (off by default, issuer only, 25 requests a day) and how to turn it on;
- the words the kit prints: what leaves the computer, what it costs, the attribution Vaquill's terms
  require where output is shown, and the command suggested after a CourtListener search fails.

Nothing here calls Vaquill, and nothing here calls it on an agent's behalf: a failed CourtListener
search only prints the command a person may run.
"""
import datetime as _dt
import re
import shlex

from . import consent, credentials

PROVIDER = "vaquill"
ENDPOINT = "api.vaquill.ai"
PAYLOAD_TYPE = "query_text"
DAILY_BUDGET = 25  # requests a day per case, in the grant
SCOPE = (PROVIDER, [ENDPOINT], [PAYLOAD_TYPE], DAILY_BUDGET)  # what `consent activate --scope vaquill` grants
SEARCH_URL = "https://api.vaquill.ai/api/v1/us/cases/search"
SITE = "https://www.vaquill.ai"
ATTRIBUTION = f"Legal data by Vaquill AI ({SITE})"  # their terms (21.9): shown wherever output reaches a person
CREDITS_PER_SEARCH = 4  # $0.04; an empty page is charged too
CREDIT_EMAIL = "contact" "@vaquill.ai"  # leak-scan: allow (Vaquill's public address for non-commercial credit)
LIMIT_MIN, LIMIT_MAX = 1, 100
MAX_CHARS, MAX_WORDS, MAX_PHRASES = 1000, 50, 3
FILTER_KEYS = ("state", "dateFrom", "dateTo")

COURT_ID = re.compile(r"US_[A-Z0-9_]{2,40}")
STATE = re.compile(r"[A-Za-z]{2}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

TURN_ON_HINT = ("Vaquill search is off for this case until a person turns it on, and no case has it on by default "
                "(it is a paid service): run `python3 matter.py consent activate <case folder> --scope vaquill` "
                "(it asks you to type ACTIVATE). It needs your Vaquill key too (`python3 matter.py vaquill key`).")
NO_KEY = ("Vaquill search needs your Vaquill key (VAQUILL_API_KEY, or saved with `matter.py vaquill key`; accounts "
          f"are made at {SITE}) — refusing egress")
BAD_KEY = ("the Vaquill key must start with vq_key_ and have no spaces (check VAQUILL_API_KEY, or save the key "
           "again with `matter.py vaquill key`) — refusing egress")
COST = (f"a search costs {CREDITS_PER_SEARCH} credits ($0.04) from your Vaquill account, an empty page too")
WHAT_IS_SENT = (
    "Vaquill (api.vaquill.ai) is a paid case law search. Turning it on lets the person who types ACTIVATE "
    "(and anyone named with --caller) run `matter.py search <case folder> \"WORDS\" --provider vaquill` for "
    "this case. Each search sends the search words, and any court, state or date filter, to Vaquill; the "
    "words can describe your facts, so the kit sends none that look like a Social Security number, email "
    f"address or phone number. {COST[0].upper() + COST[1:]}; the case allows at most {DAILY_BUDGET} requests a day. "
    "The kit never retries a search, so a failed one is not charged twice. Vaquill's terms let you store "
    "results to run your own work, not to redistribute them, and ask that output carry its credit line. "
    "If you use it for non-commercial work you can ask Vaquill for free credit at "
    f"{CREDIT_EMAIL} (their discretion, and they can withdraw it). Every request is logged "
    "(hash only) in the case's .matter/egress.jsonl. Agents are not given this over MCP, and a failed "
    "CourtListener search only suggests the command; it never runs it.")

_QUOTED = re.compile(r'"[^"]*"')
_SENSITIVE = (
    (re.compile(r"(?<!\d)\d{3}[- ]\d{2}[- ]\d{4}(?!\d)"), "a Social Security number"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"), "an email address"),
    (re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"), "a phone number"),
)


def validate_query(text) -> str:
    """The search words as Vaquill will get them (trimmed), or ValueError saying which of Vaquill's rules
    they break. Nothing here repeats text that looks like a number, address or phone number."""
    if not isinstance(text, str):
        raise ValueError("search words must be text")
    q = text.strip()
    if not q:
        raise ValueError("empty query")
    if len(q) > MAX_CHARS:
        raise ValueError(f"Vaquill takes 1 to {MAX_CHARS} characters of search words; this is {len(q)}")
    for rx, what in _SENSITIVE:
        if rx.search(q):
            raise ValueError(f"the search words look like {what}: a paid third party is sent search words only, "
                             "never one of those; take it out")
    if q.count('"') % 2:
        raise ValueError('a quote mark is not closed: Vaquill rejects an unclosed "quote"')
    phrases = re.findall(r'"([^"]*)"', q)
    if any(not p.strip() for p in phrases):
        raise ValueError('a "quoted phrase" is empty: Vaquill rejects an empty quote')
    if len(phrases) > MAX_PHRASES:
        raise ValueError(f"Vaquill takes at most {MAX_PHRASES} quoted phrases; this has {len(phrases)}")
    if len(q.split()) > MAX_WORDS:
        raise ValueError(f"Vaquill takes at most {MAX_WORDS} words; this has {len(q.split())}")
    if "*" in q:
        raise ValueError("Vaquill does not take * wildcards")
    outside = _QUOTED.sub(" ", q)  # an operator word inside a "phrase" is part of the phrase
    if re.search(r"\b(?:OR|NOT)\b", outside):
        raise ValueError("Vaquill rejects uppercase OR and NOT; leave the word out, or write it in lowercase")
    if re.search(r"(?<!\S)-", outside):
        raise ValueError("Vaquill rejects a word that starts with - (an exclusion); leave it out")
    if re.search(r"(?i)\bnear\s*/\s*\d", outside) or re.search(r"(?i)(?<![\w/])w\s*/\s*\d", outside) \
            or re.search(r"(?i)(?<!\S)/[ps](?!\w)", outside):
        raise ValueError("Vaquill rejects proximity operators (NEAR/n, w/n, /p, /s); use a quoted phrase instead")
    return q


def parse_limit(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not LIMIT_MIN <= value <= LIMIT_MAX:
        raise ValueError(f"--limit for Vaquill is a whole number from {LIMIT_MIN} to {LIMIT_MAX} (one page, no paging)")
    return value


def parse_courts(value) -> tuple:
    """Vaquill court ids (US_FED_CA5) from "US_FED_CA5,US_FED_CA3", "US_FED_CA5 US_FED_CA3" or a list, checked
    and de-duplicated in the order given. Nothing is guessed from a CourtListener id: those are another list.
    ValueError for anything that is not US_ then 2 to 40 capitals, digits or underscores."""
    if value is None:
        return ()
    if isinstance(value, str):
        parts = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        parts = [p for v in value for p in v.replace(",", " ").split()]
    else:
        raise ValueError("courts must be Vaquill court ids such as US_FED_CA5")
    for p in parts:
        if not COURT_ID.fullmatch(p):
            raise ValueError(f"not a Vaquill court id: {p[:50]!r}. Vaquill court ids look like US_FED_CA5 (US_, then "
                             "capitals, digits and underscores); CourtListener's ids (mssd) are another list and are "
                             "not translated")
    return tuple(dict.fromkeys(parts))


def parse_filters(filters) -> dict:
    """{state, dateFrom, dateTo} checked and normalised (state upper-cased), only the ones given. ValueError
    for an unknown key, a state that is not two letters, a date that is not a real YYYY-MM-DD day, or dates
    out of order."""
    if not filters:
        return {}
    if not isinstance(filters, dict):
        raise ValueError("filters must be state, dateFrom and dateTo")
    out = {}
    for k, v in filters.items():
        if k not in FILTER_KEYS:
            raise ValueError(f"unknown Vaquill filter {str(k)[:30]!r}; the filters are --state, --date-from and --date-to")
        if v is None or v == "":
            continue
        if k == "state":
            if not isinstance(v, str) or not STATE.fullmatch(v.strip()):
                raise ValueError("--state is a two-letter state code such as MS")
            out[k] = v.strip().upper()
        else:
            flag = "--date-from" if k == "dateFrom" else "--date-to"
            if not isinstance(v, str) or not DATE.fullmatch(v.strip()):
                raise ValueError(f"{flag} is a day written YYYY-MM-DD")
            try:
                _dt.date.fromisoformat(v.strip())
            except ValueError:
                raise ValueError(f"{flag} is not a real day: {v.strip()[:12]!r}") from None
            out[k] = v.strip()
    if "dateFrom" in out and "dateTo" in out and out["dateFrom"] > out["dateTo"]:
        raise ValueError("--date-from is after --date-to")
    return out


def check_auth(auth_mode) -> str:
    mode = (auth_mode or "").strip().lower() if isinstance(auth_mode, str) else ""
    if mode == "anonymous":
        raise consent.ConsentError("Vaquill search is never anonymous: it needs your Vaquill key, and an anonymous "
                                   "request carries none — refusing egress")
    if mode not in ("auto", "authenticated"):
        raise consent.ConsentError(f"auth_mode must be auto|authenticated for Vaquill, not {auth_mode!r}")
    return "authenticated"


def check_request(text, limit, courts, filters, auth_mode, dockets: bool = False) -> dict:
    """Everything that can be refused before the grant is read, a saved answer is looked for or a request is
    built: {"text", "limit", "courts", "filters"}, normalised. ValueError (the request is wrong) or
    ConsentError (anonymous)."""
    if dockets:
        raise ValueError("Vaquill searches opinions, not docket entries; --dockets is CourtListener's")
    check_auth(auth_mode)
    return {"text": validate_query(text), "limit": parse_limit(limit), "courts": parse_courts(courts),
            "filters": parse_filters(filters)}


def suggestion(matter_dir: str, text: str, limit, caller_id: str) -> str | None:
    """After a CourtListener search got no answer: the exact command that would try Vaquill, as a sentence for
    the person, or None unless Vaquill search is on for this caller, a usable key is set, today's cap is not
    used up and Vaquill would accept the words. Calls nothing."""
    try:
        q = validate_query(text)
        n = parse_limit(limit)
        if not credentials.vaquill_key_ok(credentials.vaquill_key()):
            return None
        consent.authorize(matter_dir, PROVIDER, ENDPOINT, PAYLOAD_TYPE, caller_id)
    except (ValueError, consent.ConsentError):
        return None
    argv = ["python3", "matter.py", "search", matter_dir, q, "--provider", PROVIDER]
    if n != 5:
        argv += ["--limit", str(n)]
    return ("Vaquill search is on for this case and your Vaquill key is set (nothing was sent to Vaquill). To try the "
            f"same words there, run: {shlex.join(argv)}\n"
            f"It is a paid service: {COST}.")


# -- what the person sees ------------------------------------------------------------------------

def heading(n: int, query: str) -> str:
    return f"{n} Vaquill hit(s) for {query!r} (lookup only — not source-checked, not good law)"


def credits_line(meta: dict) -> str | None:
    """What was charged for this request, or None for a saved answer (nothing was sent)."""
    meta = meta or {}
    if meta.get("saved"):
        return None
    c = meta.get("credits")
    note = f"a search costs {CREDITS_PER_SEARCH} credits, an empty page too"
    if isinstance(c, int) and not isinstance(c, bool):
        return f"Credits charged: {c} ({note})"
    return f"Credits charged: not reported by Vaquill ({note})"


def result_lines(r, snippet_chars: int = 300) -> list:
    """One result as text lines: citation and name, court and date and publication status, a red or yellow
    citator flag (a green one is not shown), the link and the matching text."""
    p = r.provenance or {}
    out = [f"{r.citation}  {r.name}" if r.name and r.name != r.citation else f"{r.citation or r.name}"]
    where = ", ".join(x for x in (r.jurisdiction, r.effective_date) if x)
    status = p.get("publication_status")
    if where or status:
        out.append(f"  {where}" + (f"; {status}" if where and status else (status or "")))
    flag = str(p.get("citator_status") or "").lower()
    if flag in ("red", "yellow"):
        label = p.get("citator_label")
        out.append(f"  CITATOR {flag.upper()}" + (f": {label}" if label else "")
                   + " (Vaquill's flag: read the case itself before relying on it)")
    if p.get("url"):
        out.append(f"  {p['url']}")
    if r.snippet:
        out.append(f"  {r.snippet[:snippet_chars]}")
    return out


# -- the grant, in words -------------------------------------------------------------------------

def _grant(matter_dir: str):
    now = _dt.datetime.now(_dt.timezone.utc)
    for g in consent.load_grants(matter_dir):
        if g.get("provider") != PROVIDER or g.get("kind") != "human":
            continue
        exp = g.get("expires")
        if exp:
            try:
                if _dt.datetime.fromisoformat(exp) < now:
                    continue
            except ValueError:
                continue
        return g
    return None


def describe(matter_dir: str) -> str:
    """Whether Vaquill search is on for the case, who may use it and today's use. Never the key."""
    used = consent._today_usage(matter_dir, PROVIDER)
    g = _grant(matter_dir)
    if g:
        cap = g.get("daily_budget")
        callers = [c for c in (g.get("authorized_callers") or []) if c != consent.ANY_CALLER]
        who = f"{g.get('created_by')}" + (f" and {', '.join(callers)}" if callers else "") \
            + (" (every caller)" if consent.ANY_CALLER in (g.get("authorized_callers") or []) else "")
        return (f"Vaquill search: on for this case, turned on by a person; may be used by {who}. {used} used today, "
                f"{cap if isinstance(cap, int) else 'no'} a day allowed. {COST[0].upper() + COST[1:]}.")
    if consent.damaged(matter_dir):
        return (f"Vaquill search: {consent.DAMAGED}: `python3 matter.py consent activate <case folder> --scope vaquill` "
                "(it asks you to type ACTIVATE).")
    if consent.declined(matter_dir, PROVIDER):
        return ("Vaquill search: turned off for this case by a person. To turn it on again: "
                "`python3 matter.py consent activate <case folder> --scope vaquill` (it asks you to type ACTIVATE).")
    return ("Vaquill search: off for this case. It is a paid service, so no case has it on by default. A person turns it "
            "on with `python3 matter.py consent activate <case folder> --scope vaquill` (it asks you to type ACTIVATE).")


def key_status() -> str:
    key = credentials.vaquill_key()
    src = credentials.vaquill_key_source()
    if not key:
        return (f"Vaquill key: not set. Create an account at {SITE}, then save the key with `matter.py vaquill key` "
                "(it is not shown as you paste it) or set VAQUILL_API_KEY.")
    where = "VAQUILL_API_KEY in the environment" if src == "environment" else "saved on this computer"
    bad = "" if credentials.vaquill_key_ok(key) else " It does not start with vq_key_, so it will not be used."
    return f"Vaquill key: set ({where}).{bad}"
