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
            writes a human grant for provider "himalaya" in .matter/consent.json. The grant is checked
            again before every single call, and the call's hash-only line is in .matter/egress.jsonl
            before it runs, so a call that fails is on record too.

The mail check (`check`) searches only for offices this case contacted: the Sent folder for messages
to an office's address, from the day before its first draft or contact, and the inbox for messages
from that address (or, for a firm's own domain, from that domain; a free-mail domain is matched by
exact address only), from the day before its first contact. An office with neither a draft nor a
contact is never searched for, and it never lists a mailbox. Nothing it finds is recorded until every
search and read has worked; then it is all recorded together. A sent message it finds becomes an
attempt (source mail_sent), since it is evidence you sent it; a same-day email attempt you logged
yourself is linked instead of doubled. A reply becomes a pending finding with an offline keyword guess at the outcome; nothing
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
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone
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
PAGE_SIZE = 50
MAX_PAGES = 40  # per search; a longer one is reported as incomplete, never passed off as everything
MAX_MESSAGE = 2_000_000  # bytes read of one reply; its text comes before any attachment
CLAIM_SECONDS = TIMEOUT + 60  # a draft still unfinished after this is not being saved any more
UNREADABLE = "(matter-kit could not read this reply's text. Open it in your mail program.)"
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
    tripped). Nothing was recorded."""


class MailUncertain(MailError):
    """The mail program was asked to do something and did not say clearly whether it did."""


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
        if "daily budget" in str(e):
            raise MailError("today's limit on mail calls for this case is used up; try again tomorrow") from None
        raise MailError(f"mail is not on for this case — a person runs `matter.py outreach mail CASE on` "
                        f"({str(e).split(' — ')[0]})") from None


def _allow(matter_dir, endpoint, payload_type, text, caller):
    """Call this right before every himalaya call: check the person's switch now, then put the call on
    record (attempted, whatever comes of it)."""
    from .search import log_egress
    _authorize(matter_dir, endpoint, payload_type, caller)
    log_egress(matter_dir, PROVIDER, endpoint, payload_type, text)


# -- the himalaya adapter --

class Himalaya:
    """The himalaya CLI, through an allow-list. No method sends."""

    def __init__(self, account=None, binary=None):
        self.account = account
        self.binary = binary or shutil.which("himalaya")

    def require(self):
        if not self.binary:
            raise MailError("himalaya is not installed or not on PATH — https://github.com/pimalaya/himalaya")

    def _argv(self, command, args, json_out=True):
        self.require()
        argv = [self.binary] + (["--json"] if json_out else []) + (["-a", self.account] if self.account else [])
        argv += list(command) + list(args)
        guard(argv, command)
        return argv

    def _run(self, argv, stdin=None):
        try:
            p = subprocess.run(argv, input=stdin, capture_output=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise MailUncertain(f"himalaya did not answer within {TIMEOUT} seconds") from None
        except OSError as e:
            raise MailError(f"could not run himalaya: {e}") from None
        _check_exit(p.returncode, p.stderr)
        return p.stdout

    def _run_capped(self, argv, limit):
        """The first `limit` bytes of the output; a longer one is cut off and himalaya stopped."""
        with tempfile.TemporaryFile() as err:
            try:
                p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err)
            except OSError as e:
                raise MailError(f"could not run himalaya: {e}") from None
            late = threading.Event()
            timer = threading.Timer(TIMEOUT, lambda: (late.set(), p.kill()))
            timer.start()
            try:
                out = p.stdout.read(limit + 1)
                if len(out) > limit:
                    p.kill()
                    return out[:limit]
                code = p.wait()
            finally:
                timer.cancel()
                p.stdout.close()
                if p.poll() is None:
                    p.kill()
                p.wait()
            if late.is_set():
                raise MailError(f"himalaya did not answer within {TIMEOUT} seconds")
            err.seek(0)
            _check_exit(code, err.read(10_000))
            return out

    def save_draft(self, raw, mailbox):
        """Save one draft; returns himalaya's id for it."""
        out = self._run(self._argv(("message", "add"), ["--mailbox", mailbox, "--flag", "draft"]), stdin=raw)
        data = _json(out)
        if isinstance(data, dict) and data.get("sent") is True:
            raise MailUncertain("himalaya reported the draft as sent — matter-kit never sends; check your Sent folder")
        if not isinstance(data, dict) or data.get("sent") is not False or not _text(data.get("id")):
            raise MailUncertain("himalaya's answer to saving the draft was not in the form matter-kit knows")
        return data["id"]

    def search(self, mailbox, query, page=1):
        """One page of a search: (envelopes, whether it was the last page)."""
        try:
            out = self._run(self._argv(("envelope", "search"), ["--mailbox", mailbox, "--page", str(page),
                                                                "--page-size", str(PAGE_SIZE), "--", *query]))
        except MailError as e:
            if page > 1 and re.search(r"out of (bounds|range)", str(e), re.I):
                return [], True  # the page before was full and the last one
            raise
        data = _json(out)
        envs = data.get("envelopes") if isinstance(data, dict) else None
        if not isinstance(envs, list) or not all(_envelope_ok(e) for e in envs):
            raise MailError("himalaya's search answer was not in the form matter-kit knows, so the check stopped "
                            "rather than report no mail")
        return envs, len(envs) < PAGE_SIZE

    def read(self, mailbox, message_id):
        return self._run_capped(self._argv(("message", "read"), ["--mailbox", mailbox, "--raw", "--", message_id],
                                           json_out=False), MAX_MESSAGE)


def _check_exit(code, stderr):
    if code != 0:
        err = (stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise MailError(f"himalaya failed (exit {code}): {err[-1] if err else 'no message'}")


def _json(out):
    try:
        return json.loads(out.decode("utf-8"))
    except ValueError:
        return None  # no answer himalaya gives; every caller refuses it


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _envelope_ok(env):
    """The fields the check uses, as himalaya's own schema has them (`himalaya json-schema`, v2.0.0):
    `id` is required, the rest may be missing."""
    return (isinstance(env, dict) and _text(env.get("id"))
            and all(isinstance(env.get(k) or [], list) for k in ("from", "to"))
            and all(env.get(k) is None or isinstance(env[k], str) for k in ("message-id", "date", "subject")))


def guard(argv, command):
    """Refuse any himalaya command line but the three allowed ones, and anything that could send."""
    if tuple(command) not in ALLOWED:
        raise MailError(f"refused: matter-kit does not run `himalaya {' '.join(command)}`")
    for tok in argv[1:]:
        low = str(tok).strip().lower()
        if low in FORBIDDEN_TOKENS or low.startswith("--send"):
            raise MailError("refused: matter-kit never sends mail (a command line contained 'send')")
    head = argv[1:argv.index("--")] if "--" in argv else argv[1:]
    values_ok = {"--json", "-a", "--mailbox", "--flag", "--page", "--page-size", "--raw"}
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


def save_draft(conn, matter_dir, recipient_id, *, by, today=None, retry=False):
    """Write the office's next email (outreach_compose.next_email) and put it where the case's
    adapter puts drafts: your mail Drafts folder (himalaya) or a .eml file in the case (eml). A
    person's act. Saving the same text for the same office twice in a day returns the first draft
    instead of making another: the draft is claimed in the store before the mail program is called,
    so two saves at once make one. When the mail program never said whether it saved the draft, the
    claim stays and the next save is refused until the person has looked in their Drafts folder and
    passes `retry`. Saving a draft is not an attempt: the attempt is logged when the mail check
    finds it in your Sent folder, or when you log it. Returns {"id", "adapter", "ref", "to",
    "subject", "kind", "already": bool}."""
    by = ol._person_only(by, "putting an email in your drafts")
    today = today or date.today()
    m = oc.next_email(conn, recipient_id, today=today)
    s = ol.settings(conn)
    raw = build_message(m, s["from_address"])
    key = _sha(f"{m['recipient_id']}|{m['kind']}|{_sha(m['body'])}|{today.isoformat()}")
    adapter = adapter_for(conn)
    if adapter:
        adapter.require()
    _ensure(conn)
    out = {"to": m["to"], "subject": m["subject"], "kind": m["kind"]}
    done = _claim(conn, m, key, "himalaya" if adapter else "eml", by, today, retry)
    if isinstance(done, dict):
        return out | done | {"already": True}
    iid = done
    try:
        if adapter:
            _allow(matter_dir, "drafts", "passage_text", raw.decode("utf-8", "replace"), by)
            ref = adapter.save_draft(raw, s["drafts_mailbox"])
        else:
            folder = os.path.join(matter_dir, ".matter", "outreach", "drafts")
            os.makedirs(folder, exist_ok=True)
            ref = os.path.join(folder, f"{iid}.eml")
            with open(ref, "wb") as f:
                f.write(raw)
    except MailUncertain as e:
        raise MailUncertain(f"{e}. The draft may or may not be in your Drafts folder: {LOOK_FIRST}") from None
    except Exception:  # it did not happen: let go of the claim so it can be tried again
        with conn:
            ol._begin(conn)
            conn.execute("DELETE FROM outreach_mail_items WHERE id=? AND ref IS NULL", (iid,))
        raise
    with conn:
        ol._begin(conn)
        conn.execute("UPDATE outreach_mail_items SET ref=? WHERE id=?", (ref, iid))
    return out | {"id": iid, "adapter": "himalaya" if adapter else "eml", "ref": ref, "already": False}


LOOK_FIRST = ("look there first, and if it is missing save it again with `matter.py outreach email CASE ID --retry`")


def _claim(conn, m, key, adapter, by, today, retry):
    """Reserve this draft before anything outside the store happens. Returns the new row's id, or the
    finished draft as a dict. A draft row with no `ref` is one whose save has not finished."""
    with conn:
        ol._begin(conn)
        rows = conn.execute("SELECT * FROM outreach_mail_items WHERE draft_key=?", (key,)).fetchall()
        if rows:
            old = rows[0]
            if old["ref"]:
                return {"id": old["id"], "adapter": old["adapter"], "ref": old["ref"]}
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(old["created_at"])).total_seconds()
            if age < CLAIM_SECONDS:
                raise MailError("this draft is being saved right now, or its save was just cut off; look in your "
                                "Drafts folder, or try again in a few minutes")
            if not retry:
                raise MailError("an earlier save of this draft never finished, so it may or may not be in your "
                                f"Drafts folder: {LOOK_FIRST}")
            conn.execute("UPDATE outreach_mail_items SET created_at=?, created_by=?, adapter=? WHERE id=?",
                         (now_iso(), by, adapter, old["id"]))
            return old["id"]
        iid = new_id("om_")
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,draft_key,compose_kind,address,"
                     "subject,body_sha256,message_on,review,created_by,created_at)"
                     " VALUES (?,?,'draft',?,?,?,?,?,?,?,'none',?,?)",
                     (iid, m["recipient_id"], adapter, key, m["kind"], m["to"], m["subject"], _sha(m["body"]),
                      today.isoformat(), by, now_iso()))
        return iid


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


def _drop_blocks(text):
    """The HTML without its <script> and <style> blocks, in one pass (an unclosed one drops the rest)."""
    out, at = [], 0
    while True:
        a = re.compile(r"<(script|style)\b", re.I).search(text, at)
        if not a:
            return "".join(out) + text[at:]
        out.append(text[at:a.start()])
        end = re.compile(rf"</{a.group(1)}\s*>", re.I).search(text, a.end())
        if not end:
            return "".join(out)
        at = end.end()


def excerpt(raw):
    """The reply's own words: plain text, quoted lines and the quoted thread dropped, cut short. None
    when the text can't be read (an unknown character set, a broken message)."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        part = msg.get_body(preferencelist=("plain", "html"))
        text = part.get_content() if part is not None else ""
        html = part is not None and part.get_content_type() == "text/html"
    except Exception:  # a stranger's bytes: whatever the parser trips on, one reply never stops the check
        return None
    if html:
        text = _drop_blocks(text)
        text = re.sub(r"<br\b[^<>]*>|</p>", "\n", text, flags=re.I)
        text = re.sub(r"<[^<>]+>", " ", text)
    lines = []
    for ln in text.splitlines():
        if ln.lstrip().startswith(">"):
            continue
        ln = ln[:EXCERPT].rstrip()
        if (re.match(r"\s*On ", ln) and ln.endswith("wrote:")) or re.match(r"\s*-+\s*Original Message\s*-+", ln, re.I):
            break
        lines.append(ln)
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out[:EXCERPT]


def guess(text):
    low = (text or "").lower()
    for outcome, phrases in GUESSES:
        if any(p in low for p in phrases):
            return outcome
    return "unclear"


class _Office:
    """One office on the board as the check sees it: its addresses, and when this case first wrote to
    or contacted it."""

    def __init__(self, t, drafts):
        self.id, self.name, self.email = t["id"], t["name"], t["email"]
        # the address on file, and any an earlier draft went to before it was corrected
        self.addresses = list(dict.fromkeys(a.lower() for a in [t["email"], *(d[0] for d in drafts)] if a))
        self.contacts = [date.fromisoformat(a["occurred_on"]) for a in t["attempts"]]
        self.drafted = [date.fromisoformat(d[1]) for d in drafts]

    def sent_since(self):
        first = min(self.contacts + self.drafted, default=None)
        return first and first - timedelta(days=1)

    def inbox_since(self):
        first = min(self.contacts, default=None)
        return first and first - timedelta(days=1)

    def last_contact(self, on):
        """The latest contact by the time of a message dated `on` (a day's slack for time zones)."""
        return max((d for d in self.contacts if d <= on + timedelta(days=1)), default=None)


def _offices(conn):
    drafts = {}
    for rid, address, on in conn.execute("SELECT recipient_id, address, message_on FROM outreach_mail_items "
                                         "WHERE kind='draft' ORDER BY message_on").fetchall():
        drafts.setdefault(rid, []).append((address, on))
    return [o for o in (_Office(t, drafts.get(t["id"], [])) for t in ol.board(conn)) if o.addresses]


def check(conn, matter_dir, *, by, today=None, adapter=None):
    """Search the case's Sent folder and inbox for the offices this case contacted (see the module
    docstring). All or nothing: a failure part way records no attempt and no reply. Returns
    {"searched", "sent_logged", "sent_linked", "replies", "skipped", "incomplete"}, where `searched`
    counts searches (not pages) and `incomplete` those cut off at MAX_PAGES."""
    by = ol._by(by)
    today = today or date.today()
    s = ol.settings(conn)
    adapter = adapter or adapter_for(conn)
    if adapter is None:
        raise MailError("reading mail needs himalaya — a person runs `matter.py outreach mail CASE on`")
    adapter.require()
    _authorize(matter_dir, "search", "query_text", by)  # say so now if mail is off, with nothing to search too
    _ensure(conn)
    summary = dict.fromkeys(("searched", "sent_logged", "sent_linked", "replies", "skipped", "incomplete"), 0)
    offices = _offices(conn)
    sent, replies, refs = [], [], set()

    def search(mailbox, query):
        summary["searched"] += 1
        seen = set()
        for page in range(1, MAX_PAGES + 1):
            _allow(matter_dir, "search", "query_text", " ".join([mailbox, *query, f"page {page}"]), by)
            envs, last = adapter.search(mailbox, query, page)
            fresh = [e for e in envs if e["id"] not in seen]
            seen.update(e["id"] for e in fresh)
            yield from fresh
            if last or not fresh:
                return
        summary["incomplete"] += 1

    def is_new(ref):
        if ref in refs or _seen(conn, ref):
            return False
        refs.add(ref)
        return True

    # 1. your Sent folder: messages to an office's exact address
    for o in offices:
        since = o.sent_since()
        for addr in o.addresses if since else ():
            for env in search(s["sent_mailbox"], ["to", addr, "and", "after", since.isoformat()]):
                on = _message_on(env, today)
                if addr not in _addresses(env, "to") or on < since:
                    summary["skipped"] += 1
                    continue
                ref = _message_ref(env, s["sent_mailbox"])
                if is_new(ref):
                    sent.append((o, env, ref, on, addr))
                    o.contacts.append(on)
    # 2. your inbox: messages from an office's address, or its firm's own domain
    by_address = {a: o for o in offices for a in o.addresses}
    by_domain = {}
    for o in offices:
        for d in {_domain(a) for a in o.addresses} - FREE_MAIL:
            by_domain.setdefault(d, []).append(o)
    for o in offices:
        since = o.inbox_since()
        patterns = dict.fromkeys(a if _domain(a) in FREE_MAIL else f"@{_domain(a)}" for a in o.addresses)
        for pattern in patterns if since else ():
            for env in search(s["inbox_mailbox"], ["from", pattern, "and", "after", since.isoformat()]):
                on = _message_on(env, today)
                owner = _owner(_addresses(env, "from"), by_address, by_domain, on)
                if owner is not o or on < since:
                    summary["skipped"] += 1  # not this office's message (another office's search finds it)
                    continue
                ref = _message_ref(env, s["inbox_mailbox"])
                if is_new(ref):
                    _allow(matter_dir, "read", "query_text", f"{s['inbox_mailbox']} {env['id']}", by)
                    replies.append((o, env, ref, on, excerpt(adapter.read(s["inbox_mailbox"], env["id"]))))
    # 3. everything worked: record it together
    with conn:
        ol._begin(conn)
        for found in sent:
            _record_sent(conn, *found, by, today, summary)
        for found in replies:
            _record_reply(conn, *found, by, summary)
    return summary


def _owner(senders, by_address, by_domain, on):
    """Whose reply this is: the office with the sender's exact address; else, for a sender at a
    firm's own (not free-mail) domain, the office there contacted most recently before it came."""
    for a in senders:
        if a in by_address:
            return by_address[a]
    for a in senders:
        candidates = [(o.last_contact(on), o.id, o) for o in by_domain.get(_domain(a), []) if o.last_contact(on)]
        if candidates:
            return max(candidates, key=lambda c: c[:2])[2]
    return None


def _seen(conn, ref):
    return bool(conn.execute("SELECT 1 FROM outreach_mail_items WHERE message_ref=?", (ref,)).fetchall()
                or conn.execute("SELECT 1 FROM outreach_attempts WHERE mail_ref=?", (ref,)).fetchall())


def _record_sent(conn, o, env, ref, on, address, by, today, summary):
    if _seen(conn, ref):  # another check recorded it while this one was searching
        return
    f = ol._validate_attempt(channel="email", outcome="awaiting_reply", occurred_on=on, direction="out",
                             due_on=None, note=None, by=by, source="mail_sent", mail_ref=ref, today=today)
    mine = conn.execute("SELECT id FROM outreach_attempts WHERE recipient_id=? AND channel='email' AND "
                        "direction='out' AND occurred_on=? AND mail_ref IS NULL AND status='active' AND id NOT IN "
                        "(SELECT attempt_id FROM outreach_mail_items WHERE attempt_id IS NOT NULL)",
                        (o.id, on.isoformat())).fetchall()
    if mine:
        attempt_id = mine[0][0]
        summary["sent_linked"] += 1
    else:
        attempt_id = ol._write_attempt(conn, o.id, f)[0]["id"]
        summary["sent_logged"] += 1
    conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                 "message_on,review,attempt_id,created_by,created_at)"
                 " VALUES (?,?,'sent','himalaya',?,?,?,?,?,'none',?,?,?)",
                 (new_id("om_"), o.id, env["id"], ref, address, (env.get("subject") or "")[:300], on.isoformat(),
                  attempt_id, by, now_iso()))


def _record_reply(conn, o, env, ref, on, text, by, summary):
    if _seen(conn, ref):
        return
    sender = next(iter(_addresses(env, "from")), o.email)
    conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                 "body_sha256,message_on,suggested_outcome,excerpt,review,created_by,created_at)"
                 " VALUES (?,?,'reply','himalaya',?,?,?,?,?,?,?,?,'pending',?,?)",
                 (new_id("om_"), o.id, env["id"], ref, sender, (env.get("subject") or "")[:300], _sha(text),
                  on.isoformat(), "unclear" if text is None else guess(text), UNREADABLE if text is None else text,
                  by, now_iso()))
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
