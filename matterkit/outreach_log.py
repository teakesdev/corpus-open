"""Counsel outreach attempt log: what was actually done to reach a lawyer, and what is due next.

Design: docs/superpowers/specs/2026-12-13-counsel-outreach-tracking-design.md. Builds on outreach.py
(RFC 0002: drafts, approval, nosend) and discovery.py (RFC 0003: sourced recipients, suppression).

An attempt is one contact with an office: a call, a voicemail, an email, a web form, a letter, a
referral line or a meeting, with the date it happened and what came of it. The CLI, the MCP server
and the web UI all call `add_contact`, `log_attempt`, `withdraw`, `thread`, `board` and `due`, so an
entry is refused or accepted the same way wherever it is made. A refusal writes nothing; a write
commits all its rows together. Nothing is ever deleted: an attempt logged by mistake is withdrawn,
keeps its row, and stops counting.

An office's state (waiting, your move, consultation scheduled, no response, declined, retained...)
is worked out from its active attempts on every read, never stored, so withdrawing or back-dating an
attempt changes it at once. The follow-up cadence is a per-case setting: by default a follow-up is
due 7 days after a contact that got no answer, at most one follow-up, and then the office counts as
"no response". A declined or opted-out office is suppressed (the outreach_suppression table RFC 0003
uses, whichever path recorded it) and is never due again.

Logging needs no source: an office can be added and logged with only a name. Writing to an address
does: an agent cannot record an email address or phone number at all (a person enters those, with
`add_contact` or later with `update_contact`), and an email is drafted only to an address with the
page that publishes it on file (`email_problem` says why not).
Agents may log what the person reports, labelled as agent work; withdrawing an attempt and changing
the cadence are a person's.

Additive tables only; no existing table or column changes meaning (columns are added to
outreach_recipients and outreach_suppression). `board`, `thread`, `due`, `attempts` and `settings` also work on a store opened
with `store.connect_readonly`, including one that predates these tables: they report nothing. No
network access of any kind.
"""
import json
import re
from datetime import date, timedelta

from . import outreach
from .discovery import normalize_intake, stable_id
from .store import new_id, now_iso

CHANNELS = ("email", "phone", "voicemail", "web_form", "portal", "letter", "in_person", "referral_service")
CHANNEL_LABELS = {"email": "Email", "phone": "Phone call", "voicemail": "Voicemail", "web_form": "Web form",
                  "portal": "Intake portal", "letter": "Letter", "in_person": "In person",
                  "referral_service": "Referral service"}
DIRECTIONS = ("out", "in")  # out: you contacted them; in: they contacted you
OUTCOMES = ("no_answer", "left_message", "awaiting_reply", "call_back", "needs_info", "consult_offered",
            "consult_scheduled", "conflict_check", "referred_elsewhere", "declined", "retained", "opted_out")
OUTCOME_LABELS = {
    "no_answer": "No answer", "left_message": "Left a message", "awaiting_reply": "Sent; waiting for a reply",
    "call_back": "Asked you to call or write back", "needs_info": "Asked for more information",
    "consult_offered": "Offered a consultation", "consult_scheduled": "Consultation scheduled",
    "conflict_check": "Running a conflict check", "referred_elsewhere": "Referred you elsewhere",
    "declined": "Declined", "retained": "Retained", "opted_out": "Asked not to be contacted",
}
NO_RESPONSE = frozenset({"no_answer", "left_message", "awaiting_reply"})  # still waiting on them
ON_YOU = frozenset({"call_back", "needs_info", "consult_offered"})  # they answered; the next step is yours
SUPPRESSING = frozenset({"declined", "opted_out"})
SOURCES = ("person", "agent", "mail_sent", "mail_reply")
ATTEMPT_STATUSES = ("active", "withdrawn")

STATES = ("not_contacted", "waiting", "your_move", "consult_scheduled", "conflict_check", "no_response",
          "referred_elsewhere", "declined", "opted_out", "retained")
STATE_LABELS = {
    "not_contacted": "Not contacted yet", "waiting": "Waiting for a reply", "your_move": "Your move",
    "consult_scheduled": "Consultation scheduled", "conflict_check": "Conflict check pending",
    "no_response": "No response", "referred_elsewhere": "Referred elsewhere", "declined": "Declined",
    "opted_out": "Asked not to be contacted", "retained": "Retained",
}
CLOSED_STATES = frozenset({"no_response", "referred_elsewhere", "declined", "opted_out", "retained"})
YOUR_MOVE_ACTIONS = {"call_back": "call or write back", "needs_info": "send what they asked for",
                     "consult_offered": "schedule the consultation"}

# Recipient stages (RFC 0003) that belong on the outreach board even with no attempt yet. Bare
# `candidate` / `source-checked` rows are research leads: `outreach candidates` lists them.
BOARD_STAGES = frozenset({"shortlisted", "tracked", "simulated", "declined", "consultation", "conflict_check",
                          "follow_up", "opted_out"})
MANUAL_STAGE = "tracked"  # a person added this office to track contact with; not part of the RFC 0002 batch flow

POSTURE_KEYS = ("court", "role", "case_type", "issue_general", "deadline", "deadline_label", "fee",
                "representation", "jurisdiction", "sender_name", "callback_phone")
DEFAULTS = {"follow_up_days": 7, "max_follow_ups": 1, "watch_names": False,
            "drafts_mailbox": "drafts", "sent_mailbox": "sent", "inbox_mailbox": "inbox", "posture": {},
            "mail_adapter": "eml", "mail_account": None, "from_address": None}
MAIL_ADAPTERS = ("eml", "himalaya")  # eml: a .eml file in the case; himalaya: your mail drafts (needs `mail on`)
LIMITS = {"follow_up_days": (1, 60), "max_follow_ups": (0, 3)}
MAX_LINE = 200
MAX_NOTE = 2000

LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS outreach_attempts (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL REFERENCES outreach_recipients(id),
  occurred_on TEXT NOT NULL,
  channel TEXT NOT NULL CHECK (channel IN ('email','phone','voicemail','web_form','portal','letter',
                                           'in_person','referral_service')),
  direction TEXT NOT NULL CHECK (direction IN ('out','in')),
  outcome TEXT NOT NULL CHECK (outcome IN ('no_answer','left_message','awaiting_reply','call_back',
                                           'needs_info','consult_offered','consult_scheduled','conflict_check',
                                           'referred_elsewhere','declined','retained','opted_out')),
  due_on TEXT,
  note TEXT,
  source TEXT NOT NULL CHECK (source IN ('person','agent','mail_sent','mail_reply')),
  mail_ref TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','withdrawn')),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  withdrawn_by TEXT,
  withdrawn_at TEXT,
  withdrawn_reason TEXT
);
CREATE INDEX IF NOT EXISTS outreach_attempts_recipient ON outreach_attempts(recipient_id, occurred_on);
CREATE TABLE IF NOT EXISTS outreach_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  set_by TEXT NOT NULL,
  set_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outreach_contact_changes (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL REFERENCES outreach_recipients(id),
  field TEXT NOT NULL CHECK (field IN ('email','phone')),
  old TEXT,
  new TEXT,
  source_url TEXT,
  changed_by TEXT NOT NULL,
  changed_at TEXT NOT NULL
);
"""
# Columns added to tables RFC 0002/0003 created.
ADDED_COLUMNS = {
    "outreach_recipients": (
        "phone",
        "created_by",         # who added an office by hand (RFC 0002/0003 rows have none)
        "email_source_url",   # the page that publishes the address / number a person entered
        "phone_source_url"),
    "outreach_suppression": (
        "origin",             # 'attempt': only logged attempts caused it, so withdrawing them lifts it
        "prior_status"),      # the office's stage before the first of those attempts
}
TABLES = ("outreach_recipients", "outreach_attempts")

EMAIL_RE = re.compile(r"^[^@\s<>\"',;:]+@[^@\s<>\"',;:]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9().\-\s]+?(?:\s*(?:ext\.?|x)\s*[0-9]{1,6})?$", re.I)
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class OutreachLogError(ValueError):
    """A refused outreach-log operation; nothing was written. `kind` is "not-found" for an unknown
    office or attempt (a front end answers 404) and "duplicate" for a mail message already logged."""

    def __init__(self, msg, kind=None):
        super().__init__(msg)
        self.kind = kind


# -- checking input (no database access) --

def _line(value, what, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise OutreachLogError(f"{what} is missing")
        return None
    if not isinstance(value, str):
        raise OutreachLogError(f"{what} must be text")
    value = value.strip()
    if len(value) > MAX_LINE or "\n" in value or "\r" in value:
        raise OutreachLogError(f"{what} must be one short line (at most {MAX_LINE} characters)")
    return value


def _note(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise OutreachLogError("note must be text")
    value = value.strip()
    if len(value) > MAX_NOTE:
        raise OutreachLogError(f"note is too long (at most {MAX_NOTE} characters)")
    return value or None


def _by(value):
    if not isinstance(value, str) or not value.strip() or any(c in value for c in "\n\r"):
        raise OutreachLogError("who is making this entry is missing")
    return value.strip()


def is_agent(by):
    """`agent:<model>`, or the bare `agent` some callers default to."""
    return isinstance(by, str) and (by.strip() == "agent" or by.strip().startswith("agent:"))


def _person_only(by, what):
    by = _by(by)
    if is_agent(by):
        raise OutreachLogError(f"{what} is a person's decision — use `matter.py outreach` or the browser UI")
    return by


def _http(value, what):
    value = _line(value, what)
    if value is None:
        return None
    if not re.match(r"^https?://[^\s/]+", value, re.I):
        raise OutreachLogError(f"{what} must be an http(s) address")
    return value


def _choice(value, allowed, what):
    if isinstance(value, str) and value.strip().lower() in allowed:
        return value.strip().lower()
    raise OutreachLogError(f"invalid {what} '{value}' — use one of: {', '.join(allowed)}")


def _date(value, what):
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", value.strip()):
        raise OutreachLogError(f"{what} must be a date written YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise OutreachLogError(f"{what} {value} is not a real date") from None


def _email(value):
    value = _line(value, "email")
    if value is None:
        return None
    if value.lower().startswith("mailto:") or not EMAIL_RE.match(value):
        raise OutreachLogError(f"'{value}' is not an email address — enter it as name@example.org")
    return value


def _phone(value):
    value = _line(value, "phone")
    if value is None:
        return None
    main = re.split(r"(?i)\s*(?:ext\.?|x)\s*", value)[0]
    digits = sum(c.isdigit() for c in main)
    if not PHONE_RE.match(value) or not 7 <= digits <= 15:
        raise OutreachLogError(f"'{value}' is not a phone number")
    return value


def _today(today):
    return today if isinstance(today, date) else date.today()


# -- the store --

def _has(conn, table):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchall())


def _has_tables(conn):
    return all(_has(conn, t) for t in TABLES)


def _ensure(conn):
    """Create the outreach tables (RFC 0002/0003) and this log's tables. Commits; call it before a
    write transaction starts, never inside one."""
    outreach._ensure(conn)
    conn.executescript(LOG_SCHEMA)
    for table, wanted in ADDED_COLUMNS.items():
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        for col in wanted:
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    conn.commit()


def _begin(conn):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _col(row, name):
    return row[name] if name in row.keys() else None


def _flags(row):
    try:
        return list(json.loads(_col(row, "flags_json") or "[]"))
    except ValueError:
        return []


def _recipient(conn, recipient_id):
    if not isinstance(recipient_id, str) or not recipient_id.strip() or not _has(conn, "outreach_recipients"):
        return None
    rows = conn.execute("SELECT * FROM outreach_recipients WHERE id=?", (recipient_id.strip(),)).fetchall()
    return rows[0] if rows else None


def _suppression_keys(row):
    keys = [f"recipient:{row['id']}"]
    intake = _col(row, "intake_url") or ""
    if intake.lower().startswith("http"):
        try:
            keys.insert(0, normalize_intake(intake))
        except ValueError:
            pass
    return keys


def _suppressing(conn, recipient_id):
    """The outcomes of the office's active declines and opt-outs, as a set."""
    if not _has(conn, "outreach_attempts"):
        return set()
    return {r[0] for r in conn.execute("SELECT DISTINCT outcome FROM outreach_attempts WHERE recipient_id=? AND "
                                       "status='active' AND outcome IN ('declined','opted_out')", (recipient_id,))}


def _strongest(reasons):
    """An office that both declined and asked not to be contacted asked not to be contacted."""
    return "opted_out" if "opted_out" in reasons else "declined" if reasons else None


def _suppression_rows(conn, row):
    if not _has(conn, "outreach_suppression"):
        return []
    keys = _suppression_keys(row)
    return conn.execute("SELECT * FROM outreach_suppression WHERE key IN (%s) ORDER BY created_at"
                        % ",".join("?" * len(keys)), keys).fetchall()


def _suppression(conn, row):
    """'declined' / 'opted_out' when the office is suppressed by either path, else None."""
    reasons = {r["reason"] if r["reason"] in SUPPRESSING else "declined" for r in _suppression_rows(conn, row)}
    if _col(row, "status") in SUPPRESSING:
        reasons.add(row["status"])
    return _strongest(reasons | _suppressing(conn, row["id"]))


def _sync_suppression(conn, recipient_id):
    """Make the office's suppression follow its active declines and opt-outs, inside the caller's
    write transaction. A suppression some other path recorded (a batch reply, an import) is never
    changed or lifted here: only the row this log wrote itself (origin 'attempt') is."""
    row = _recipient(conn, recipient_id)
    reason = _strongest(_suppressing(conn, row["id"]))
    rows = _suppression_rows(conn, row)
    own = next((r for r in rows if r["origin"] == "attempt" and r["recipient_id"] == row["id"]), None)
    others = {r["reason"] for r in rows if own is None or r["key"] != own["key"]}
    if own is None and row["status"] in SUPPRESSING:
        others.add(row["status"])
    if reason:
        if own:
            conn.execute("UPDATE outreach_suppression SET reason=? WHERE key=?", (reason, own["key"]))
        elif not rows:
            conn.execute("INSERT INTO outreach_suppression (key,reason,recipient_id,created_at,origin,prior_status)"
                         " VALUES (?,?,?,?,?,?)",
                         (_suppression_keys(row)[0], reason, row["id"], now_iso(), None if others else "attempt",
                          None if others else row["status"]))
        status = reason if not others else row["status"]
    elif own:
        conn.execute("DELETE FROM outreach_suppression WHERE key=?", (own["key"],))
        status = _strongest(others) or own["prior_status"] or (
            MANUAL_STAGE if "manual-entry" in _flags(row) else "candidate")
    else:
        return
    conn.execute("UPDATE outreach_recipients SET status=? WHERE id=?", (status, row["id"]))


def _attempt(row):
    return {k: row[k] for k in row.keys()} | {
        "outcome_label": OUTCOME_LABELS.get(row["outcome"], row["outcome"]),
        "channel_label": CHANNEL_LABELS.get(row["channel"], row["channel"]),
    }


def attempts(conn, recipient_id=None, include_withdrawn=False):
    """Attempts oldest first (by the date they happened, then by entry). Withdrawn ones only when asked."""
    if not _has(conn, "outreach_attempts"):
        return []
    sql, params = "SELECT * FROM outreach_attempts WHERE 1=1", []
    if recipient_id is not None:
        sql += " AND recipient_id=?"
        params.append(recipient_id)
    if not include_withdrawn:
        sql += " AND status='active'"
    sql += " ORDER BY occurred_on, created_at, rowid"
    return [_attempt(r) for r in conn.execute(sql, params).fetchall()]


# -- settings --

def settings(conn):
    """The case's outreach settings, defaults filled in. Read-only; works on any store."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    if _has(conn, "outreach_settings"):
        for key, value in conn.execute("SELECT key, value FROM outreach_settings").fetchall():
            if key in DEFAULTS:
                try:
                    out[key] = json.loads(value)
                except ValueError:
                    pass
    return out


def _check_setting(key, value):
    if key not in DEFAULTS:
        raise OutreachLogError(f"unknown setting '{key}' — use one of: {', '.join(DEFAULTS)}")
    if key in LIMITS:
        lo, hi = LIMITS[key]
        if isinstance(value, int) and not isinstance(value, bool):
            n = value
        elif isinstance(value, str) and re.fullmatch(r"\s*\d{1,3}\s*", value):
            n = int(value)
        else:
            n = None
        if n is None or not lo <= n <= hi:
            raise OutreachLogError(f"{key} must be a whole number from {lo} to {hi}")
        return n
    if key == "watch_names":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("on", "off", "true", "false", "yes", "no"):
            return value.strip().lower() in ("on", "true", "yes")
        raise OutreachLogError("watch_names must be on or off")
    if key == "posture":
        if not isinstance(value, dict):
            raise OutreachLogError("posture must be a set of fields")
        unknown = sorted(set(value) - set(POSTURE_KEYS))
        if unknown:
            raise OutreachLogError(f"unknown posture field(s) {', '.join(unknown)} — use: {', '.join(POSTURE_KEYS)}")
        return {k: v for k, v in ((k, _line(value[k], k)) for k in POSTURE_KEYS if k in value) if v}
    if key == "mail_adapter":
        return _choice(value, MAIL_ADAPTERS, "mail_adapter")
    if key == "from_address":
        return _email(value)
    if key == "mail_account":
        value = _line(value, key)
        if value is not None and (value.startswith("-") or not re.fullmatch(r"[\w.@+ -]+", value)):
            raise OutreachLogError("mail_account must be the name of an account in your himalaya config")
        return value
    value = _line(value, key, required=True)  # mailbox names
    if value.startswith("-"):
        raise OutreachLogError(f"{key} cannot start with '-'")
    return value


def set_setting(conn, key, value, by="human"):
    """Change one setting. A person's decision. Returns the new settings."""
    by = _person_only(by, "changing outreach settings")
    value = _check_setting(key, value)
    _ensure(conn)
    with conn:
        _begin(conn)
        conn.execute("INSERT OR REPLACE INTO outreach_settings (key,value,set_by,set_at) VALUES (?,?,?,?)",
                     (key, json.dumps(value, sort_keys=True), by, now_iso()))
    return settings(conn)


# -- adding an office --

def add_contact(conn, *, name, org=None, email=None, phone=None, intake_url=None, source_url=None,
                found_via=None, practice_area=None, jurisdiction=None, by="human"):
    """Add an office to track contact with. Only `name` is required: `source_url` (an http(s) page
    about the office) or `found_via` (how a person found it, e.g. "named by the bar referral line")
    says where it came from, and without a page the office is flagged self-asserted-source or
    no-source. `email` and `phone` may only be entered by a person, and are flagged as such: an
    agent's address could be a guess. `source_url` is also taken as the page that publishes them; an
    email without one can be logged but not drafted to. Refuses an email or intake page that is
    already on another office. Starts as `tracked` (outside the RFC 0002 batch flow).
    Returns {"id", "name", "status", "flags"}."""
    by = _by(by)
    name = _line(name, "name", required=True)
    org = _line(org, "org")
    practice_area = _line(practice_area, "practice area")
    jurisdiction = _line(jurisdiction, "jurisdiction")
    source_url = _http(source_url, "source_url")
    found_via = _line(found_via, "how you found them")
    email, phone = _email(email), _phone(phone)
    if is_agent(by) and (email or phone):
        raise OutreachLogError("an agent cannot record an email address or phone number — a person enters those "
                               "(`matter.py outreach add` or `edit`, or the browser UI)")
    intake = _http(intake_url, "intake_url")
    if intake:
        try:
            intake = normalize_intake(intake)
        except ValueError as e:
            raise OutreachLogError(str(e)) from None
    flags = ["manual-entry"]
    if email or phone:
        flags.append("entered-by-person")
    if not source_url:
        flags.append("self-asserted-source" if found_via else "no-source")
    rid = stable_id(intake) if intake else new_id("or_")
    _ensure(conn)
    with conn:
        _begin(conn)
        if intake and conn.execute("SELECT 1 FROM outreach_recipients WHERE id=? OR intake_url=?",
                                   (rid, intake)).fetchall():
            raise OutreachLogError(f"that intake page is already on office {rid} — log attempts there")
        if email:
            _refuse_taken(conn, email)
        conn.execute(
            "INSERT INTO outreach_recipients (id,name,org,jurisdiction,practice_area,intake_channel,intake_url,"
            "match_reason,source_url,status,created_at,flags_json,email,phone,destination_type,created_by,"
            "email_source_url,phone_source_url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, name, org, jurisdiction, practice_area, "entered by a person" if not is_agent(by) else "entered by an agent",
             intake or "", found_via or "added to track contact", source_url or "", MANUAL_STAGE, now_iso(),
             json.dumps(flags), email, phone, "email" if email else "unknown", by,
             source_url if email else None, source_url if phone else None))
    return {"id": rid, "name": name, "status": MANUAL_STAGE, "flags": flags, "created_by": by}


def _refuse_taken(conn, email, except_id=None):
    dup = conn.execute("SELECT id FROM outreach_recipients WHERE lower(email)=? AND id IS NOT ?",
                       (email.lower(), except_id)).fetchall()
    if dup:
        raise OutreachLogError(f"{email} is already on office {dup[0][0]} — log attempts there")


def update_contact(conn, recipient_id, *, email=None, phone=None, source_url=None, clear=(), by, today=None):
    """Set, correct or clear (`clear`: "email", "phone") an office's email address and phone number,
    keeping its id, history and where it came from. A person's act: an agent's address could be a
    guess. `source_url` is the page that publishes what this call sets, or, given alone, the page
    for what is already on file; a new address without one can be logged but not drafted to. Every
    change keeps the old value, who and when in outreach_contact_changes. Returns the thread."""
    by = _person_only(by, "changing an office's email address or phone number")
    new = {k: v for k, v in (("email", _email(email)), ("phone", _phone(phone))) if v}
    page = _http(source_url, "source_url")
    clear = [_choice(k, ("email", "phone"), "field to clear") for k in clear]
    if set(clear) & set(new):
        raise OutreachLogError("set an address or clear it, not both")
    if _recipient(conn, recipient_id) is None:
        raise OutreachLogError(f"no office with id '{recipient_id}' in this case", kind="not-found")
    _ensure(conn)
    with conn:
        _begin(conn)
        row = _recipient(conn, recipient_id)
        flags = _flags(row)
        if not new and not clear and page:
            new = {k: row[k] for k in ("email", "phone") if row[k]}
        if "email" in new:
            _refuse_taken(conn, new["email"], row["id"])
        changes = [(k, v, page) for k, v in new.items()
                   if v != row[k] or (page and page != _address_page(row, k))]
        changes += [(k, None, None) for k in clear if row[k]]
        if not changes:
            raise OutreachLogError("nothing to change: give a new email address or phone number, or the page "
                                   "(http...) that publishes the ones on file")
        changed = {k for k, _, _ in changes}
        sets = {}
        for k in ("email", "phone"):  # an imported address keeps the page it was quoted from
            if k not in changed and row[k] and not row[f"{k}_source_url"]:
                sets[f"{k}_source_url"] = _address_page(row, k)
        for k, value, src in changes:
            sets |= {k: value, f"{k}_source_url": src}
            conn.execute("INSERT INTO outreach_contact_changes (id,recipient_id,field,old,new,source_url,changed_by,"
                         "changed_at) VALUES (?,?,?,?,?,?,?,?)",
                         (new_id("oc_"), row["id"], k, row[k], value, src, by, now_iso()))
        if "email" in changed:
            sets["destination_type"] = "email" if sets["email"] else "unknown"
        if new and "entered-by-person" not in flags:
            flags.append("entered-by-person")
        sets["flags_json"] = json.dumps(flags)
        conn.execute("UPDATE outreach_recipients SET " + ", ".join(f"{k}=?" for k in sets) + " WHERE id=?",
                     (*sets.values(), row["id"]))
    return thread(conn, row["id"], today=today)


def _address_page(row, field):
    """The page that publishes the office's email address or phone number, or None. An address a
    person entered counts only with the page they gave for it; an import's was quoted from its
    source page (RFC 0003 refuses it otherwise)."""
    if not _col(row, field):
        return None
    page = _col(row, f"{field}_source_url")
    if page or "entered-by-person" in _flags(row):
        return page
    return _col(row, "source_url") or None


def email_problem(row):
    """Why no email may be drafted to this office, or None. RFC 0003's rule: a published address on
    an office whose channel is email, never a directory's, a form's or a guessed one."""
    if not _col(row, "email"):
        return "has no email address on file"
    kind = _col(row, "destination_type") or "unknown"
    if kind != "email":
        return f"takes inquiries another way (its listing is of type '{kind}'), so its address is not written to"
    if not _address_page(row, "email"):
        return "has an email address but no page on file that publishes it"
    return None


# -- logging and withdrawing attempts --

def _warning(suppressed):
    if suppressed == "opted_out":
        return "This office asked not to be contacted. The attempt is logged; please don't contact them again."
    if suppressed == "declined":
        return "This office already declined. The attempt is logged."
    return None


def _validate_attempt(*, channel, outcome, occurred_on, direction, due_on, note, by, source, mail_ref, today):
    """Check an attempt's fields without touching the store. Returns the cleaned fields."""
    by = _by(by)
    channel = _choice(channel, CHANNELS, "channel")
    outcome = _choice(outcome, OUTCOMES, "outcome")
    direction = _choice(direction, DIRECTIONS, "direction")
    today = _today(today)
    occurred = _date(occurred_on, "date") or today
    if occurred > today:
        raise OutreachLogError(f"{occurred.isoformat()} is in the future — log an attempt once it has happened")
    due = _date(due_on, "due date")
    if direction == "in" and outcome in NO_RESPONSE:
        raise OutreachLogError(f"'{outcome}' describes a contact you made — an office that contacted you said something")
    if outcome == "consult_scheduled" and due is None:
        raise OutreachLogError("give the consultation date as the due date (YYYY-MM-DD)")
    if due is not None and due < occurred:
        raise OutreachLogError("the due date is before the attempt happened")
    note = _note(note)
    if source is None:
        source = "agent" if is_agent(by) else "person"
    source = _choice(source, SOURCES, "source")
    if source == "person" and is_agent(by):
        raise OutreachLogError("an agent's entry is labelled as agent work")
    if source in ("mail_sent", "mail_reply"):
        if not isinstance(mail_ref, str) or not HEX64.match(mail_ref):
            raise OutreachLogError("a mail-derived attempt needs the sha256 of its Message-ID")
    elif mail_ref is not None:
        raise OutreachLogError("only the mail check records a message reference")
    return {"channel": channel, "outcome": outcome, "direction": direction, "occurred": occurred, "due": due,
            "note": note, "source": source, "mail_ref": mail_ref, "by": by}


def _write_attempt(conn, recipient_id, f):
    """Insert a validated attempt inside the caller's write transaction. Returns (attempt, warning)."""
    row = _recipient(conn, recipient_id)
    if row is None:
        raise OutreachLogError(f"no office with id '{recipient_id}' in this case", kind="not-found")
    if f["mail_ref"] and conn.execute("SELECT 1 FROM outreach_attempts WHERE mail_ref=?", (f["mail_ref"],)).fetchall():
        raise OutreachLogError("that message is already in the log", kind="duplicate")
    suppressed = _suppression(conn, row)
    aid, when = new_id("oa_"), now_iso()
    conn.execute(
        "INSERT INTO outreach_attempts (id,recipient_id,occurred_on,channel,direction,outcome,due_on,note,source,"
        "mail_ref,status,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
        (aid, row["id"], f["occurred"].isoformat(), f["channel"], f["direction"], f["outcome"],
         f["due"].isoformat() if f["due"] else None, f["note"], f["source"], f["mail_ref"], f["by"], when))
    if f["outcome"] in SUPPRESSING:
        _sync_suppression(conn, row["id"])
    out = _attempt(conn.execute("SELECT * FROM outreach_attempts WHERE id=?", (aid,)).fetchone())
    return out, _warning(suppressed)


def log_attempt(conn, recipient_id, *, channel, outcome, occurred_on=None, direction="out", due_on=None,
                note=None, by="human", source=None, mail_ref=None, today=None):
    """Record one attempt. `occurred_on` defaults to today and may not be in the future. `due_on` is
    the next date this office needs attention: the consultation date (required for
    consult_scheduled), a promised call-back, or your own next step; when absent the cadence decides.
    An inbound contact cannot be a no-answer outcome. `source` is worked out from `by` (person or
    agent); only the mail check passes mail_sent / mail_reply, with `mail_ref`, the sha256 of the
    message's Message-ID, which can be logged only once (kind "duplicate"). A declined or opted-out
    outcome suppresses the office (RFC 0003's table, keyed by its intake page, or by its id when it
    has none). Logging an attempt to a suppressed office is allowed, because it happened, and comes
    back with a warning. Returns the attempt as a dict, plus "warning"."""
    f = _validate_attempt(channel=channel, outcome=outcome, occurred_on=occurred_on, direction=direction,
                          due_on=due_on, note=note, by=by, source=source, mail_ref=mail_ref, today=today)
    _ensure(conn)
    with conn:
        _begin(conn)
        out, warning = _write_attempt(conn, recipient_id, f)
    out["warning"] = warning
    return out


def withdraw(conn, attempt_id, *, reason, by):
    """Mark an attempt withdrawn (logged by mistake). A person's decision; a reason is required. The
    row stays, with who, when and why. Withdrawing a decline or opt-out lifts
    the suppression, and puts the office's earlier stage back, once no active attempt says so any
    more; one recorded another way (a batch reply, an import) is left alone. Returns the withdrawn
    attempt."""
    by = _person_only(by, "withdrawing an attempt")
    reason = _line(reason, "reason", required=True)
    if not isinstance(attempt_id, str) or not attempt_id.strip() or not _has(conn, "outreach_attempts"):
        raise OutreachLogError(f"no attempt with id '{attempt_id}'", kind="not-found")
    _ensure(conn)
    with conn:
        _begin(conn)
        rows = conn.execute("SELECT * FROM outreach_attempts WHERE id=?", (attempt_id.strip(),)).fetchall()
        if not rows:
            raise OutreachLogError(f"no attempt with id '{attempt_id}' in this case", kind="not-found")
        a = rows[0]
        if a["status"] == "withdrawn":
            raise OutreachLogError(f"{a['id']} is already withdrawn")
        conn.execute("UPDATE outreach_attempts SET status='withdrawn', withdrawn_by=?, withdrawn_at=?, "
                     "withdrawn_reason=? WHERE id=? AND status='active'", (by, now_iso(), reason, a["id"]))
        if a["outcome"] in SUPPRESSING:
            _sync_suppression(conn, a["recipient_id"])
        return _attempt(conn.execute("SELECT * FROM outreach_attempts WHERE id=?", (a["id"],)).fetchone())


# -- working out where each office stands --

def _office(row):
    return {"id": row["id"], "name": row["name"], "org": _col(row, "org"), "email": _col(row, "email"),
            "phone": _col(row, "phone"), "intake_url": _col(row, "intake_url") or None,
            "source_url": _col(row, "source_url") or None, "found_via": _col(row, "match_reason"),
            "stage": _col(row, "status"), "destination_type": _col(row, "destination_type") or "unknown",
            "flags": _flags(row), "added_by": _col(row, "created_by"),
            "email_source_url": _address_page(row, "email"), "phone_source_url": _address_page(row, "phone"),
            "email_problem": email_problem(row)}


# Replies recorded with the RFC 0002 `respond` command, for an office with no logged attempt:
# (state, action). They have no date, so they are shown but never come due.
BATCH_REPLIES = {"consultation": ("your_move", "schedule the consultation, or log how it went"),
                 "conflict_check": ("conflict_check", "ask whether the conflict check is done"),
                 "follow_up": ("your_move", "get back to them, then log it")}


def _state(acts, suppressed, conf, today, stage=None):
    """(state, next_on, action, due, follow_ups_left) from active attempts, oldest first. `stage` is
    the recipient's RFC 0002/0003 status, which matters only while nothing is logged."""
    final = [a["outcome"] for a in acts if a["outcome"] == "retained" or a["outcome"] in SUPPRESSING]
    if final and final[-1] == "retained":  # agreed, even after an earlier no
        return "retained", None, None, False, None
    if suppressed:
        return suppressed, None, None, False, None
    if not acts:
        state, action = BATCH_REPLIES.get(stage, ("not_contacted", None))
        return state, None, action, False, None
    last = acts[-1]
    o = last["outcome"]
    occurred = date.fromisoformat(last["occurred_on"])
    promised = date.fromisoformat(last["due_on"]) if last["due_on"] else None
    cadence = timedelta(days=conf["follow_up_days"])
    if o == "referred_elsewhere":
        return o, None, None, False, None
    if o in ON_YOU:
        when = promised or occurred
        return "your_move", when.isoformat(), YOUR_MOVE_ACTIONS[o], when <= today, None
    if o == "consult_scheduled":
        when = promised
        if today > when:
            return "consult_scheduled", when.isoformat(), "record how the consultation went", True, None
        if today == when:
            return "consult_scheduled", when.isoformat(), "consultation today", True, None
        if today == when - timedelta(days=1):
            return "consult_scheduled", when.isoformat(), "consultation tomorrow", True, None
        return "consult_scheduled", when.isoformat(), None, False, None
    if o == "conflict_check":
        when = promised or occurred + cadence
        return "conflict_check", when.isoformat(), "ask whether the conflict check is done", when <= today, None
    # still waiting on them: count the contacts made since they last answered
    trailing = 0
    for a in reversed(acts):
        if a["outcome"] not in NO_RESPONSE:
            break
        trailing += 1
    left = max(conf["max_follow_ups"] - (trailing - 1), 0)
    when = promised or occurred + cadence
    if left:
        n = trailing  # the follow-up about to be sent is number `trailing` of max
        return "waiting", when.isoformat(), f"send a follow-up ({n} of {conf['max_follow_ups']})", when <= today, left
    if today >= when:
        return "no_response", None, None, False, 0
    return "waiting", when.isoformat(), None, False, 0


def _thread(conn, row, conf, today, acts=None):
    acts = attempts(conn, row["id"]) if acts is None else acts
    state, next_on, action, due, left = _state(acts, _suppression(conn, row), conf, today, _col(row, "status"))
    overdue = (today - date.fromisoformat(next_on)).days if due and next_on and date.fromisoformat(next_on) < today else 0
    return _office(row) | {
        "state": state, "state_label": STATE_LABELS[state], "closed": state in CLOSED_STATES,
        "next_on": next_on, "action": action, "due": due, "overdue_days": overdue, "follow_ups_left": left,
        "attempt_count": len(acts), "last": acts[-1] if acts else None, "attempts": acts,
    }


def thread(conn, recipient_id, today=None):
    """One office with its active attempts and where it stands, or None."""
    row = _recipient(conn, recipient_id)
    if row is None:
        return None
    return _thread(conn, row, settings(conn), _today(today))


def board(conn, today=None):
    """Every office being tracked (shortlisted, added to track, or with any attempt), due ones first,
    then open ones by next date, then not contacted, then closed. [] on a store without the tables."""
    if not _has(conn, "outreach_recipients"):
        return []
    today, conf = _today(today), settings(conn)
    by_office = {}
    for a in attempts(conn):
        by_office.setdefault(a["recipient_id"], []).append(a)
    rows = conn.execute("SELECT * FROM outreach_recipients ORDER BY name, id").fetchall()
    out = [_thread(conn, r, conf, today, by_office.get(r["id"], [])) for r in rows
           if r["id"] in by_office or r["status"] in BOARD_STAGES]
    order = {"not_contacted": 1}
    out.sort(key=lambda t: (t["closed"], not t["due"], order.get(t["state"], 0), t["next_on"] or "9999", t["name"]))
    return out


def due(conn, today=None):
    """What needs doing today or is overdue: follow-ups, call-backs, consultations (the day before,
    the day of, and afterwards until how it went is logged). Oldest first."""
    items = [{"recipient_id": t["id"], "name": t["name"], "org": t["org"], "state": t["state"],
              "state_label": t["state_label"], "due_on": t["next_on"], "action": t["action"],
              "overdue_days": t["overdue_days"]}
             for t in board(conn, today) if t["due"]]
    items.sort(key=lambda d: (d["due_on"] or "", d["name"]))
    return items
