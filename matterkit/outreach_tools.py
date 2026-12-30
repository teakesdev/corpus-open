"""Lawyer outreach for agents: one set of operations behind MCP's `matter.outreach_*` tools and
Hermes's `matter_outreach_*` tools, so both behave the same.

An agent may read the board, see what is due, add an office (saying where it was found), record an
attempt the person reports, and produce the efforts list. Every entry it makes is labelled as an
agent's (`created_by` must be `agent:<model>`), so the court list says "logged by an assistant at
your direction" and never passes agent work off as the person's. An agent cannot enter an email
address or phone number (in its own field or inside another), change one, withdraw an entry, change settings, save a draft, turn mail reading on, or
confirm a reply found in the mailbox: those are a person's steps (`matter.py outreach`, or the
browser UI). Nothing here sends anything or reaches the network.
"""
import re

from . import outreach_efforts as oe
from . import outreach_log as ol
from . import store

STATE_FILTERS = ("open", "closed", "due") + ol.STATES

DESCRIPTIONS = {
    "due": "What lawyer outreach needs doing today or is overdue: replies the person must review, "
           "follow-ups, call-backs, and consultations (the day before, the day of, and afterwards until how it went is logged). Each item has the office id, "
           "name, state, due date, action and days overdue. Read-only; no network.",
    "list": "The lawyer-outreach board: every office being tracked, with its state (not contacted, waiting, "
            "your move, consultation scheduled, conflict check, no response, referred elsewhere, declined, asked "
            "not to be contacted, retained), next date and action, and its last attempt, without contact details "
            "or notes. recipient_id returns one office in full: its email address, phone number, and every attempt "
            "with its note. state filters the board: one state, or open, closed or due. "
            "Read-only.",
    "add": "Add a lawyer or legal organization to track: a name, and where it was found when known (source_url, the "
           "page that lists them, or found_via, e.g. 'a friend's referral'); org and intake_url are optional. Never "
           "make up a source. Agents cannot "
           "enter an email address or phone number: a person adds those, so a draft never goes to a guessed "
           "address. Refuses a duplicate. Returns the office with its id. Sends nothing.",
    "log": "Record one contact attempt with a tracked office, as the person reported it. channel: email, phone, "
           "voicemail, web_form, portal, letter, in_person or referral_service. outcome: no_answer, left_message, "
           "awaiting_reply, call_back, needs_info, consult_offered, consult_scheduled, conflict_check, "
           "referred_elsewhere, declined, retained or opted_out. occurred_on is YYYY-MM-DD (default today, never "
           "in the future); direction is out (default) or in when they contacted the person; due_on is the "
           "consultation date (required for consult_scheduled) or a promised call-back. Stored as an agent's "
           "entry. Sends nothing. Withdrawing an entry, settings, drafting emails and confirming replies found in "
           "the mailbox are a person's steps (matter.py outreach).",
    "efforts": "Efforts to obtain counsel: every logged attempt as a dated list (date, office, method, outcome, how "
               "it is known) for a motion to appoint counsel, as Markdown (default) or CSV. declaration=true adds "
               "an unsigned declaration shell under 28 U.S.C. § 1746 for the person to check, edit and sign. Leaves "
               "out notes, message text, offices' reasons, addresses, phone numbers, withdrawn entries and drafts "
               "never sent. Read-only.",
}

PROPERTIES = {
    "due": {"as_of": {"type": "string", "description": "YYYY-MM-DD; default today"}},
    "list": {"recipient_id": {"type": "string"}, "state": {"type": "string", "enum": list(STATE_FILTERS)},
             "as_of": {"type": "string", "description": "YYYY-MM-DD; default today"}},
    "add": {"name": {"type": "string"}, "org": {"type": "string"},
            "source_url": {"type": "string", "description": "the page that lists them (http or https)"},
            "found_via": {"type": "string", "description": "how they were found when there is no page"},
            "intake_url": {"type": "string", "description": "their intake form, if any"}},
    "log": {"recipient_id": {"type": "string"}, "channel": {"type": "string", "enum": list(ol.CHANNELS)},
            "outcome": {"type": "string", "enum": list(ol.OUTCOMES)},
            "occurred_on": {"type": "string", "description": "YYYY-MM-DD; default today"},
            "direction": {"type": "string", "enum": list(ol.DIRECTIONS)},
            "due_on": {"type": "string", "description": "YYYY-MM-DD"}, "note": {"type": "string"}},
    "efforts": {"format": {"type": "string", "enum": ["md", "csv"]}, "declaration": {"type": "boolean"},
                "as_of": {"type": "string", "description": "YYYY-MM-DD; default today"}},
}
REQUIRED = {"due": [], "list": [], "add": ["name"], "log": ["recipient_id", "channel", "outcome"], "efforts": []}
WRITES = frozenset({"add", "log"})
PRIVATE = frozenset({"email", "phone", "attempts"})  # the board leaves these out; one office's form has them

EMAIL_IN_TEXT = re.compile(r"[^\s@<>]+@[^\s@<>]+\.[A-Za-z]{2,}")
PHONE_IN_TEXT = re.compile(r"""(?<!\d)(?:\+\d[\d().\-\s]{5,}\d                                # +44 20 7946 0958
                               |(?:1[\s.\-]?)?\(?\d{3}\)?[\s.\-/]*\d{3}[\s.\-]*\d{4}  # (555) 010-0100
                               |\d{3}[.\-]\d{4})(?!\d)""", re.X)                       # 010-0100


def agent_by(created_by, directed_by, default):
    """The created_by value for an agent tool's entry: always `agent:<...>`, never a person's name."""
    by = store.attribution(created_by or default, directed_by)
    if not re.match(r"agent:\s*[^\s;]", by):
        raise ol.OutreachLogError("entries made through an agent tool are an agent's: created_by must be "
                                  "'agent:<model>'")
    return by


def _as_of(args):
    value = args.get("as_of")
    return ol._date(value, "as_of") if value else None


def due(conn, args):
    return ol.due(conn, today=_as_of(args))


def list_(conn, args):
    today = _as_of(args)
    if args.get("recipient_id"):
        t = ol.thread(conn, args["recipient_id"], today=today)
        if t is None:
            raise ol.OutreachLogError(f"no office {args['recipient_id']}", "not-found")
        return t
    state = args.get("state")
    if state is not None and state not in STATE_FILTERS:
        raise ol.OutreachLogError(f"state must be one of {', '.join(STATE_FILTERS)}")
    rows = ol.board(conn, today=today)
    if state == "open":
        rows = [t for t in rows if not t["closed"]]
    elif state == "closed":
        rows = [t for t in rows if t["closed"]]
    elif state == "due":
        rows = [t for t in rows if t["due"]]
    elif state:
        rows = [t for t in rows if t["state"] == state]
    out = [{k: v for k, v in t.items() if k not in PRIVATE} for t in rows]
    for t in out:
        if t["last"]:
            t["last"] = {k: v for k, v in t["last"].items() if k != "note"}
    return out


def add(conn, args, by):
    if args.get("email") or args.get("phone"):
        raise ol.OutreachLogError("an agent cannot enter an email address or phone number; the person adds it with "
                                  "`matter.py outreach edit` (or the browser UI), so a draft never goes to a guessed "
                                  "address")
    for key in ("name", "org", "found_via"):
        value = args.get(key)
        if isinstance(value, str) and (EMAIL_IN_TEXT.search(value) or PHONE_IN_TEXT.search(value)):
            raise ol.OutreachLogError(f"{key} looks like it holds an email address or phone number; leave it out — a "
                                      "person adds those with `matter.py outreach edit` (or the browser UI)")
    return ol.add_contact(conn, name=args.get("name"), org=args.get("org"), intake_url=args.get("intake_url"),
                          source_url=args.get("source_url"), found_via=args.get("found_via"), by=by)


def log(conn, args, by):
    return ol.log_attempt(conn, args.get("recipient_id"), channel=args.get("channel"), outcome=args.get("outcome"),
                          occurred_on=args.get("occurred_on"), direction=args.get("direction") or "out",
                          due_on=args.get("due_on"), note=args.get("note"), by=by)


def efforts(conn, args):
    declaration = args.get("declaration")
    if declaration is not None and not isinstance(declaration, bool):  # "false" is not false
        raise ol.OutreachLogError("declaration must be true or false")
    return oe.export(conn, args.get("format") or "md", bool(declaration), today=_as_of(args))


READS = {"due": due, "list": list_, "efforts": efforts}
WRITERS = {"add": add, "log": log}
