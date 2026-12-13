"""Mail for counsel outreach: put the next email in your drafts, notice when you sent it, find replies.

matter-kit never sends mail. A person presses send in their own mail program. There is no send
method on any adapter, and the himalaya adapter refuses before it runs anything any command line
other than exactly these three: `message add --mailbox <drafts> --flag draft` (save a draft),
`envelope search` (find messages) and `message read --raw` (read one). A command line containing
`send` or `--send` anywhere is refused, and so is a draft that himalaya reports as sent.

Adapters:
  eml       writes `.matter/outreach/drafts/<id>.eml` in the case folder for any mail app. Local
            only: no consent needed, nothing leaves the computer, and it cannot read mail.
  himalaya  saves to your Drafts folder and searches your Sent folder and inbox through the
            himalaya CLI (https://github.com/pimalaya/himalaya). Himalaya keeps your login; matter-kit
            never reads its config. Needs a person to run `matter.py outreach mail CASE on`, which
            writes a human grant for provider "himalaya" in .matter/consent.json; each call appends a
            hash-only line to .matter/egress.jsonl, as every other path that sends case content does.

The mail check (`check`) searches only for this case's offices: the Sent folder for messages to an
office's address, and the inbox for messages from that address (or, for a firm's own domain, from
that domain; a free-mail domain is matched by exact address only), after the office was added. It
never lists a mailbox. A sent message it finds becomes an attempt at once (source mail_sent), since
it is evidence you sent it; a same-day email attempt you logged yourself is linked instead of
doubled. A reply becomes a pending finding with an offline keyword guess at the outcome; nothing
changes until a person confirms or dismisses it (`review`). Message-ID hashes keep a message from
being counted twice.

Saving a draft and confirming a finding are a person's acts. An agent may run the check: it only
records what is already in the mailbox and proposes the rest.
"""
import email
import email.policy
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from . import consent
from . import outreach_compose as oc
from . import outreach_log as ol
from .outreach_log import OutreachLogError
from .store import new_id, now_iso

PROVIDER = "himalaya"
ENDPOINTS = ("drafts", "search", "read")
PAYLOAD_TYPES = ("query_text", "passage_text")  # search words / message ids; a draft's text
DAILY_BUDGET = 1000
TIMEOUT = 90
PAGE_SIZE = "50"
ALLOWED = (("message", "add"), ("envelope", "search"), ("message", "read"))
FORBIDDEN_TOKENS = ("send",)
FREE_MAIL = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "aol.com", "icloud.com", "me.com", "mac.com", "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net",
    "mail.com", "yandex.com", "zoho.com", "comcast.net", "att.net", "verizon.net", "sbcglobal.net",
    "bellsouth.net", "cox.net", "charter.net", "earthlink.net", "fastmail.com",
})
EXCERPT = 1500
SUGGESTIONS = tuple(o for o in ol.OUTCOMES if o not in ol.NO_RESPONSE) + ("auto_reply", "unclear")
# Offline guess at what a reply says, first match wins. A guess only: a person confirms every one.
GUESSES = (
    ("auto_reply", ("out of the office", "out of office", "automatic reply", "auto-reply", "autoreply",
                    "away from the office", "limited access to email")),
    ("opted_out", ("do not contact", "don't contact", "remove me", "unsubscribe", "stop emailing",
                   "stop contacting")),
    ("declined", ("unable to assist", "unable to help", "not able to assist", "not able to help", "unable to take",
                  "not able to take", "cannot take", "can't take", "can not take", "not taking new",
                  "not accepting new", "must decline", "have to decline", "will have to pass", "not in a position to",
                  "we do not handle", "we don't handle", "outside our practice", "outside the scope of our")),
    ("consult_scheduled", ("consultation is scheduled", "consultation is confirmed", "appointment is confirmed",
                           "you are confirmed for", "you're confirmed for", "see you on")),
    ("conflict_check", ("conflict check", "conflicts check", "run a conflict", "check for conflicts")),
    ("consult_offered", ("schedule a consultation", "schedule a call", "free consultation", "book a time",
                         "set up a time", "set up a call", "available to meet", "happy to speak", "happy to talk")),
    ("needs_info", ("intake form", "intake questionnaire", "please provide", "please send", "please fill out",
                    "more information", "additional information")),
    ("referred_elsewhere", ("refer you to", "recommend contacting", "you may want to contact", "suggest contacting",
                            "lawyer referral service")),
    ("call_back", ("give us a call", "please call", "call our office", "call me at", "call us at")),
)

MAIL_SCHEMA = """
CREATE TABLE IF NOT EXISTS outreach_mail_items (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL REFERENCES outreach_recipients(id),
  kind TEXT NOT NULL CHECK (kind IN ('draft','sent','reply')),
  adapter TEXT NOT NULL CHECK (adapter IN ('eml','himalaya')),
  ref TEXT,
  message_ref TEXT UNIQUE,
  draft_key TEXT UNIQUE,
  compose_kind TEXT,
  address TEXT,
  subject TEXT,
  body_sha256 TEXT,
  message_on TEXT,
  suggested_outcome TEXT,
  excerpt TEXT,
  review TEXT NOT NULL DEFAULT 'none' CHECK (review IN ('none','pending','confirmed','dismissed')),
  attempt_id TEXT REFERENCES outreach_attempts(id),
  reviewed_by TEXT,
  reviewed_at TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
"""


class MailError(OutreachLogError):
    """The mail program failed or refused (not installed, not set up, login failed, a guard
    tripped). Nothing was written."""


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _ensure(conn):
    ol._ensure(conn)
    conn.executescript(MAIL_SCHEMA)
    conn.commit()


def _has_items(conn):
    return ol._has(conn, "outreach_mail_items")


# -- consent: the person's switch --

def mail_on(matter_dir, conn, *, account=None, issuer, via):
    """Turn mail on for this case: a human grant for provider himalaya (drafts, search, read) and
    the mail_adapter / mail_account settings. The caller has already asked the person (a terminal
    prompt or the browser UI's button); this asks no one. A person's act."""
    issuer = ol._person_only(issuer, "turning mail on")
    ol.set_setting(conn, "mail_account", account, by=issuer)
    ol.set_setting(conn, "mail_adapter", "himalaya", by=issuer)
    return consent.write_human_grant(matter_dir, PROVIDER, list(ENDPOINTS), list(PAYLOAD_TYPES), issuer, via,
                                     daily_budget=DAILY_BUDGET, authorized_callers=[consent.ANY_CALLER])


def mail_off(matter_dir, conn, *, issuer):
    """Turn mail off: drop the grant and go back to .eml drafts. A person's act. Returns how many
    grants were dropped."""
    issuer = ol._person_only(issuer, "turning mail off")
    n = consent.revoke(matter_dir, [PROVIDER])
    ol.set_setting(conn, "mail_adapter", "eml", by=issuer)
    return n


def mail_status(matter_dir, conn):
    s = ol.settings(conn)
    granted = any(g.get("provider") == PROVIDER and g.get("kind") == "human" for g in consent.load_grants(matter_dir))
    return {"adapter": s["mail_adapter"], "account": s["mail_account"], "granted": granted,
            "himalaya_installed": bool(shutil.which("himalaya")), "drafts_mailbox": s["drafts_mailbox"],
            "sent_mailbox": s["sent_mailbox"], "inbox_mailbox": s["inbox_mailbox"]}


def _authorize(matter_dir, endpoint, payload_type, caller):
    try:
        consent.authorize(matter_dir, PROVIDER, endpoint, payload_type, caller)
    except consent.ConsentError as e:
        raise MailError(f"mail is not on for this case — a person runs `matter.py outreach mail CASE on` "
                        f"({str(e).split(' — ')[0]})") from None


def _egress(matter_dir, endpoint, payload_type, text):
    from .search import log_egress
    log_egress(matter_dir, PROVIDER, endpoint, payload_type, text)


# -- the himalaya adapter --

class Himalaya:
    """The himalaya CLI, through an allow-list. No method sends."""

    def __init__(self, account=None, binary=None):
        self.account = account
        self.binary = binary or shutil.which("himalaya")

    def _argv(self, command, args, json_out=True):
        if not self.binary:
            raise MailError("himalaya is not installed or not on PATH — https://github.com/pimalaya/himalaya")
        argv = [self.binary] + (["--json"] if json_out else []) + (["-a", self.account] if self.account else [])
        argv += list(command) + list(args)
        guard(argv, command)
        return argv

    def _run(self, argv, stdin=None):
        try:
            p = subprocess.run(argv, input=stdin, capture_output=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise MailError(f"himalaya did not answer within {TIMEOUT} seconds") from None
        except OSError as e:
            raise MailError(f"could not run himalaya: {e}") from None
        if p.returncode != 0:
            err = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            raise MailError(f"himalaya failed (exit {p.returncode}): {err[-1] if err else 'no message'}")
        return p.stdout

    def save_draft(self, raw, mailbox):
        out = self._run(self._argv(("message", "add"), ["--mailbox", mailbox, "--flag", "draft"]), stdin=raw)
        try:
            data = json.loads(out.decode("utf-8"))
        except ValueError:
            raise MailError("himalaya's answer to saving the draft was not JSON") from None
        if data.get("sent") is not False:
            raise MailError("himalaya reported the draft as sent — matter-kit never sends; check your Sent folder")
        return str(data.get("id") or "")

    def search(self, mailbox, query):
        out = self._run(self._argv(("envelope", "search"), ["--mailbox", mailbox, "--page-size", PAGE_SIZE, "--",
                                                            *query]))
        try:
            data = json.loads(out.decode("utf-8"))
        except ValueError:
            raise MailError("himalaya's search answer was not JSON") from None
        return data.get("envelopes") or [] if isinstance(data, dict) else []

    def read(self, mailbox, message_id):
        return self._run(self._argv(("message", "read"), ["--mailbox", mailbox, "--raw", "--", message_id],
                                    json_out=False))


def guard(argv, command):
    """Refuse any himalaya command line but the three allowed ones, and anything that could send."""
    if tuple(command) not in ALLOWED:
        raise MailError(f"refused: matter-kit does not run `himalaya {' '.join(command)}`")
    for tok in argv[1:]:
        low = str(tok).strip().lower()
        if low in FORBIDDEN_TOKENS or low.startswith("--send"):
            raise MailError("refused: matter-kit never sends mail (a command line contained 'send')")
    head = argv[1:argv.index("--")] if "--" in argv else argv[1:]
    values_ok = {"--json", "-a", "--mailbox", "--flag", "--page-size", "--raw"}
    for i, tok in enumerate(head):
        if tok.startswith("-") and tok not in values_ok:
            raise MailError(f"refused: unexpected option {tok!r} on a himalaya command line")


def adapter_for(conn):
    s = ol.settings(conn)
    if s["mail_adapter"] == "himalaya":
        return Himalaya(account=s["mail_account"])
    return None  # eml


# -- drafts --

def build_message(m, from_address=None):
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["To"] = email.utils.formataddr((m["name"], m["to"]))
    if from_address:
        msg["From"] = from_address
    msg["Subject"] = m["subject"]
    msg.set_content(m["body"])
    return msg.as_bytes()


def save_draft(conn, matter_dir, recipient_id, *, by, today=None):
    """Write the office's next email (outreach_compose.next_email) and put it where the case's
    adapter puts drafts: your mail Drafts folder (himalaya) or a .eml file in the case (eml). A
    person's act. Saving the same text for the same office twice in a day returns the first draft
    instead of making another. Saving a draft is not an attempt: the attempt is logged when the mail
    check finds it in your Sent folder, or when you log it. Returns {"id", "adapter", "ref", "to",
    "subject", "kind", "already": bool}."""
    by = ol._person_only(by, "putting an email in your drafts")
    today = today or date.today()
    m = oc.next_email(conn, recipient_id, today=today)
    s = ol.settings(conn)
    raw = build_message(m, s["from_address"])
    key = _sha(f"{m['recipient_id']}|{m['kind']}|{_sha(m['body'])}|{today.isoformat()}")
    _ensure(conn)
    old = conn.execute("SELECT * FROM outreach_mail_items WHERE draft_key=?", (key,)).fetchall()
    if old:
        o = old[0]
        return {"id": o["id"], "adapter": o["adapter"], "ref": o["ref"], "to": m["to"], "subject": m["subject"],
                "kind": m["kind"], "already": True}
    iid = new_id("om_")
    adapter = adapter_for(conn)
    if adapter is None:
        folder = os.path.join(matter_dir, ".matter", "outreach", "drafts")
        os.makedirs(folder, exist_ok=True)
        ref = os.path.join(folder, f"{iid}.eml")
        with open(ref, "wb") as f:
            f.write(raw)
        name = "eml"
    else:
        _authorize(matter_dir, "drafts", "passage_text", by)
        ref = adapter.save_draft(raw, s["drafts_mailbox"])
        _egress(matter_dir, "drafts", "passage_text", raw.decode("utf-8", "replace"))
        name = "himalaya"
    with conn:
        ol._begin(conn)
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,draft_key,compose_kind,address,"
                     "subject,body_sha256,message_on,review,created_by,created_at)"
                     " VALUES (?,?,'draft',?,?,?,?,?,?,?,?,'none',?,?)",
                     (iid, m["recipient_id"], name, ref, key, m["kind"], m["to"], m["subject"], _sha(m["body"]),
                      today.isoformat(), by, now_iso()))
    return {"id": iid, "adapter": name, "ref": ref, "to": m["to"], "subject": m["subject"], "kind": m["kind"],
            "already": False}


# -- reading mail --

def _domain(address):
    return address.rsplit("@", 1)[-1].lower() if address and "@" in address else ""


def _addresses(env, field):
    out = []
    for a in env.get(field) or []:
        if isinstance(a, dict) and isinstance(a.get("email"), str):
            out.append(a["email"].strip().lower())
    return out


def _message_on(env, today):
    raw = env.get("date")
    if isinstance(raw, str) and raw:
        try:
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            d = d.astimezone().date() if d.tzinfo else d.date()
            return min(d, today)
        except ValueError:
            pass
    return today


def _message_ref(env, mailbox):
    mid = env.get("message-id")
    if isinstance(mid, str) and mid.strip():
        return _sha(mid.strip().strip("<>").lower())
    return _sha(f"{mailbox}:{env.get('id')}")  # no Message-ID: the mailbox's own id, a weaker key


def excerpt(raw):
    """The reply's own words: plain text, quoted lines and the quoted thread dropped, cut short."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    part = msg.get_body(preferencelist=("plain", "html"))
    text = part.get_content() if part is not None else ""
    if part is not None and part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?s)<br\s*/?>|</p>", "\n", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
    lines = []
    for ln in text.splitlines():
        if ln.lstrip().startswith(">"):
            continue
        if re.match(r"^\s*On .+wrote:\s*$", ln) or re.match(r"^\s*-+\s*Original Message\s*-+", ln, re.I):
            break
        lines.append(ln.rstrip())
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out[:EXCERPT]


def guess(text):
    low = (text or "").lower()
    for outcome, phrases in GUESSES:
        if any(p in low for p in phrases):
            return outcome
    return "unclear"


def _offices(conn):
    """Offices with an email address that are on the board, with the date to search from."""
    out = []
    for t in ol.board(conn):
        if not t["email"]:
            continue
        row = ol._recipient(conn, t["id"])
        added = (row["created_at"] or "")[:10]
        try:
            since = date.fromisoformat(added) - timedelta(days=1)
        except ValueError:
            since = date.today() - timedelta(days=90)
        out.append((t, since))
    return out


def check(conn, matter_dir, *, by, today=None, adapter=None):
    """Search the case's Sent folder and inbox for this case's offices (see the module docstring).
    Returns {"searched", "sent_logged", "sent_linked", "replies", "skipped"}."""
    by = ol._by(by)
    today = today or date.today()
    s = ol.settings(conn)
    adapter = adapter or adapter_for(conn)
    if adapter is None:
        raise MailError("reading mail needs himalaya — a person runs `matter.py outreach mail CASE on`")
    _authorize(matter_dir, "search", "query_text", by)
    _authorize(matter_dir, "read", "query_text", by)
    _ensure(conn)
    summary = {"searched": 0, "sent_logged": 0, "sent_linked": 0, "replies": 0, "skipped": 0}
    offices = _offices(conn)
    by_address = {t["email"].lower(): t for t, _ in offices}
    by_domain = {}
    for t, _ in offices:
        d = _domain(t["email"])
        if d and d not in FREE_MAIL:
            by_domain.setdefault(d, []).append(t)
    for t, since in offices:
        addr = t["email"].lower()
        # 1. your Sent folder: messages to this office's exact address
        q = ["to", addr, "and", "after", since.isoformat()]
        envs = adapter.search(s["sent_mailbox"], q)
        _egress(matter_dir, "search", "query_text", " ".join([s["sent_mailbox"], *q]))
        summary["searched"] += 1
        for env in envs:
            if addr not in _addresses(env, "to"):
                summary["skipped"] += 1
                continue
            _record_sent(conn, t, env, s["sent_mailbox"], by, today, summary)
        # 2. your inbox: messages from this office's address, or its firm's own domain
        d = _domain(addr)
        pattern = f"@{d}" if d and d not in FREE_MAIL else addr
        q = ["from", pattern, "and", "after", since.isoformat()]
        envs = adapter.search(s["inbox_mailbox"], q)
        _egress(matter_dir, "search", "query_text", " ".join([s["inbox_mailbox"], *q]))
        summary["searched"] += 1
        for env in envs:
            owner = _owner(_addresses(env, "from"), by_address, by_domain)
            if owner is None or owner["id"] != t["id"]:
                summary["skipped"] += 1  # not this office's message (another office's search finds it)
                continue
            _record_reply(conn, matter_dir, adapter, t, env, s["inbox_mailbox"], by, today, summary)
    return summary


def _owner(senders, by_address, by_domain):
    """Whose reply this is: the office with the sender's exact address; else, for a sender at a
    firm's own (not free-mail) domain, the office there with the most recent attempt."""
    for a in senders:
        if a in by_address:
            return by_address[a]
    for a in senders:
        candidates = by_domain.get(_domain(a), [])
        if candidates:
            return max(candidates, key=lambda c: ((c["last"] or {}).get("occurred_on") or "", c["id"]))
    return None


def _seen(conn, ref):
    return bool(conn.execute("SELECT 1 FROM outreach_mail_items WHERE message_ref=?", (ref,)).fetchall()
                or conn.execute("SELECT 1 FROM outreach_attempts WHERE mail_ref=?", (ref,)).fetchall())


def _record_sent(conn, t, env, mailbox, by, today, summary):
    ref = _message_ref(env, mailbox)
    if _seen(conn, ref):
        return
    on = _message_on(env, today)
    subject = str(env.get("subject") or "")[:300]
    f = ol._validate_attempt(channel="email", outcome="awaiting_reply", occurred_on=on, direction="out",
                             due_on=None, note=None, by=by, source="mail_sent", mail_ref=ref, today=today)
    with conn:
        ol._begin(conn)
        mine = conn.execute("SELECT id FROM outreach_attempts WHERE recipient_id=? AND channel='email' AND "
                            "direction='out' AND occurred_on=? AND mail_ref IS NULL AND status='active' AND id NOT IN "
                            "(SELECT attempt_id FROM outreach_mail_items WHERE attempt_id IS NOT NULL)",
                            (t["id"], on.isoformat())).fetchall()
        if mine:
            attempt_id = mine[0][0]
            summary["sent_linked"] += 1
        else:
            a, _ = ol._write_attempt(conn, t["id"], f)
            attempt_id = a["id"]
            summary["sent_logged"] += 1
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                     "message_on,review,attempt_id,created_by,created_at)"
                     " VALUES (?,?,'sent','himalaya',?,?,?,?,?,'none',?,?,?)",
                     (new_id("om_"), t["id"], str(env.get("id") or ""), ref, t["email"], subject, on.isoformat(),
                      attempt_id, by, now_iso()))


def _record_reply(conn, matter_dir, adapter, t, env, mailbox, by, today, summary):
    ref = _message_ref(env, mailbox)
    if _seen(conn, ref):
        return
    mid = str(env.get("id") or "")
    raw = adapter.read(mailbox, mid)
    _egress(matter_dir, "read", "query_text", f"{mailbox} {mid}")
    text = excerpt(raw)
    sender = next(iter(_addresses(env, "from")), t["email"])
    with conn:
        ol._begin(conn)
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                     "body_sha256,message_on,suggested_outcome,excerpt,review,created_by,created_at)"
                     " VALUES (?,?,'reply','himalaya',?,?,?,?,?,?,?,?,'pending',?,?)",
                     (new_id("om_"), t["id"], mid, ref, sender, str(env.get("subject") or "")[:300], _sha(text),
                      _message_on(env, today).isoformat(), guess(text), text, by, now_iso()))
    summary["replies"] += 1


# -- reviewing replies --

def _item(row, names):
    out = {k: row[k] for k in row.keys()}
    out["name"] = names.get(row["recipient_id"])
    return out


def findings(conn, review="pending"):
    """Replies found by the mail check: "pending" (default), "all", or one review state."""
    if not _has_items(conn):
        return []
    sql = "SELECT * FROM outreach_mail_items WHERE kind='reply'"
    params = []
    if review != "all":
        sql += " AND review=?"
        params.append(review)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM outreach_recipients").fetchall()}
    return [_item(r, names) for r in conn.execute(sql + " ORDER BY message_on, created_at", params).fetchall()]


def review(conn, item_id, decision, *, outcome=None, due_on=None, by, today=None):
    """Confirm a reply (it becomes an inbound email attempt with `outcome`, by default the guess) or
    dismiss it (nothing is logged). A person's decision. The attempt and the finding's new review
    state commit together. Returns the finding."""
    by = ol._person_only(by, "confirming what a reply says")
    decision = ol._choice(decision, ("confirm", "dismiss"), "decision")
    if not isinstance(item_id, str) or not _has_items(conn):
        raise OutreachLogError(f"no reply with id '{item_id}'", kind="not-found")
    rows = conn.execute("SELECT * FROM outreach_mail_items WHERE id=? AND kind='reply'", (item_id,)).fetchall()
    if not rows:
        raise OutreachLogError(f"no reply with id '{item_id}' in this case", kind="not-found")
    it = rows[0]
    if it["review"] != "pending":
        raise OutreachLogError(f"{item_id} was already {it['review']}")
    f = None
    if decision == "confirm":
        chosen = outcome or it["suggested_outcome"]
        if chosen in ("auto_reply", "unclear", None):
            raise OutreachLogError("say what the reply says: --outcome one of "
                                   + ", ".join(o for o in ol.OUTCOMES if o not in ol.NO_RESPONSE)
                                   + " (or dismiss an automatic reply)")
        f = ol._validate_attempt(channel="email", outcome=chosen, occurred_on=it["message_on"], direction="in",
                                 due_on=due_on, note=None, by=by, source="mail_reply", mail_ref=it["message_ref"],
                                 today=today or date.today())
    with conn:
        ol._begin(conn)
        attempt_id = ol._write_attempt(conn, it["recipient_id"], f)[0]["id"] if f else None
        moved = conn.execute("UPDATE outreach_mail_items SET review=?, attempt_id=?, reviewed_by=?, reviewed_at=? "
                             "WHERE id=? AND review='pending'",
                             ("confirmed" if f else "dismissed", attempt_id, by, now_iso(), item_id))
        if moved.rowcount != 1:
            raise OutreachLogError(f"{item_id} was reviewed by someone else just now")
    return next(x for x in findings(conn, "all") if x["id"] == item_id)
