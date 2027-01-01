"""Mail for counsel outreach: put the next email in your drafts, notice when you sent it, find replies.

matter-kit never sends mail. A person presses send in their own mail program. There is no send
method on any adapter, and the himalaya adapter refuses before it runs anything any command line
that is not exactly one of these three: `message add --mailbox <drafts> --flag draft` (save a draft),
`envelope search` (find messages) and `message read --raw` (read one). A draft that himalaya reports
as sent, or does not confirm as unsent, is refused.

Adapters:
  eml       writes `.matter/outreach/drafts/<id>.eml` in the case folder for any mail app. Local
            only: no consent needed, nothing leaves the computer, and it cannot read mail.
  himalaya  saves to your Drafts folder and searches your Sent folder and inbox through the
            himalaya CLI, version 2 (https://github.com/pimalaya/himalaya; version 1 has other
            commands and version 3 another search language). Himalaya keeps your login; matter-kit
            never reads its config. Needs a person to run `matter.py outreach mail CASE on`, which
            writes a human grant for provider "himalaya" in .matter/consent.json. The grant is checked
            again before every single call, and the call's hash-only line is in .matter/egress.jsonl
            before it runs, so a call that fails is on record too.

The mail check (`check`) searches only for offices this case contacted, by exact address: the Sent
folder for messages to the address on file (or one an earlier draft went to, before it was corrected),
from the day before the office's first draft or contact, and the inbox for messages from the address on
file, from the day before its first contact. An office with neither a draft nor a contact is never searched for. It never lists a mailbox,
and never reads mail from anyone else, a colleague at the same firm included.

Nothing it finds is recorded until every search has worked; then it is all recorded together, so a
check that fails, or that `mail off` stops, leaves the log as it was. One message is never a reason to
fail: a sent message or reply with no readable date is left out, a reply whose text can't be read is
proposed without its text, and both are named in the summary's "warnings".

A sent message it finds becomes an attempt (source mail_sent), since it is evidence you sent it,
unless you logged an email within LINK_DAYS of it yourself: then it is linked to that entry instead.
One sent after the office answered is logged too; the answer still decides where the office stands
(outreach_log). A reply becomes a pending finding with an offline keyword guess at the outcome; nothing
changes until a person confirms or dismisses it (`review`), and a guess that they declined or want no
contact must be typed, not just confirmed. A hash of the Message-ID and the office keeps a message from
being counted twice for one office.

Saving a draft and confirming a finding are a person's acts. An agent may run the check: it only
records what is already in the mailbox and proposes the rest.
"""
import codecs
import email
import email.policy
import email.utils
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
from html.parser import HTMLParser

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
MAX_FAILURES = 3  # replies in a row that himalaya can't read before a check gives up
MAX_MESSAGE = 2_000_000  # bytes read of one reply; its text comes before any attachment
CLAIM_SECONDS = TIMEOUT + 60  # a draft still unfinished after this is not being saved any more
UNREADABLE = "(matter-kit could not read this reply's text. Open it in your mail program.)"
ODD_CHARSET = ("(matter-kit could not read this reply's character set, so some letters below may be wrong. Open it in "
               "your mail program to be sure.)")
LINK_DAYS = 3  # how far apart a message and the entry you logged for it may be dated
ALLOWED = (("message", "add"), ("envelope", "search"), ("message", "read"))
FORBIDDEN_TOKENS = ("send",)
EXCERPT = 1500
MAX_TEXT = 200_000  # characters of its text looked at
SUGGESTIONS = tuple(o for o in ol.OUTCOMES if o not in ol.NO_RESPONSE) + ("auto_reply", "unclear")
AUTO_SUBJECT = re.compile(r"^\s*(automatic reply|auto[- ]?reply|out of (the )?office)\b", re.I)
AUTO_HEADERS = ("X-Autoreply", "X-Autorespond")
# Offline guess at what a reply says, first match wins (regular expressions, matched in lower case with
# straight apostrophes). A guess only: a person confirms every one.
GUESSES = (
    ("auto_reply", ("(?<!was )(?<!were )(?<!been )out of (the )?office", "automatic reply", "auto-reply", "autoreply",
                    "(?<!was )(?<!were )(?<!been )away from the office", "limited access to email")),
    ("opted_out", ("(?<!if you )do not contact", "(?<!if you )don't contact", "remove me", "unsubscribe me",
                   "stop emailing", "stop contacting",
                   r"send (me |us )?no (further|more) (messages?|emails?|mail)\b",
                   r"(do not|don't) send (me |us )?(any )?(further|more) (messages?|emails?|mail)\b")),
    ("declined", ("unable to assist", "unable to help", "not able to assist", "not able to help", "unable to take",
                  "not able to take", "cannot take", "can't take", "can not take", "not taking new",
                  "not accepting new", "must decline", "have to decline", "will have to pass", "not in a position to",
                  "(will not|won't) be (representing|able to represent)", "(unable|not able) to represent",
                  r"must pass(?= on (this|your (case|matter)|the (case|matter))\b| at this time|\s*[.,;!]|$)",
                  "(do not|don't) handle", "outside our practice", "outside the scope of our")),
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
            raise MailError(f"today's limit on mail calls for this case is used up ({DAILY_BUDGET} unless the "
                            "grant says otherwise); try again tomorrow") from None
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
    """The himalaya CLI (version 2), through an allow-list. No method sends."""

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
        _check_exit(p.returncode, p.stdout, p.stderr)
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
            _check_exit(code, out, err.read(10_000))
            return out

    def save_draft(self, raw, mailbox):
        """Save one draft; returns himalaya's id for it."""
        data = _json(self._run(self._argv(("message", "add"), ["--mailbox", mailbox, "--flag", "draft"]), stdin=raw))
        if isinstance(data, dict) and data.get("sent") is True:
            raise MailUncertain("himalaya reported the draft as sent — matter-kit never sends; check your Sent folder")
        if not isinstance(data, dict) or data.get("sent") is not False or not _text(data.get("id")):
            raise MailUncertain("himalaya did not confirm that the draft was only saved")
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
        if isinstance(data, dict) and "nextPage" in data:
            raise MailError("this looks like himalaya 3, which reads searches differently — matter-kit needs "
                            "himalaya 2")
        envs = data.get("envelopes") if isinstance(data, dict) else None
        if not isinstance(envs, list) or not all(_envelope_ok(e) for e in envs):
            raise MailError("himalaya's search answer was not in the form himalaya 2 gives, so the check stopped "
                            "rather than report no mail")
        return envs, len(envs) < PAGE_SIZE

    def read(self, mailbox, message_id):
        return self._run_capped(self._argv(("message", "read"), ["--mailbox", mailbox, "--raw", "--", message_id],
                                           json_out=False), MAX_MESSAGE)


def _check_exit(code, stdout, stderr):
    if code != 0:
        raise MailError(f"himalaya failed (exit {code}): {_why(stdout, stderr)}")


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
            and all(isinstance(env.get(k) or [], list) for k in ("from", "to", "cc"))
            and all(env.get(k) is None or isinstance(env[k], str) for k in ("message-id", "date", "subject")))


def _why(stdout, stderr):
    """Himalaya's reason for failing: its JSON answer's error, its `error:` line, or its last line."""
    try:
        data = json.loads((stdout or b"").decode("utf-8", "replace"))
        if isinstance(data, dict) and isinstance(data.get("error") or data.get("message"), str):
            return _clean(data.get("error") or data["message"])[:300]
    except ValueError:
        pass
    lines = [ln.strip() for ln in _clean((stderr or b"").decode("utf-8", "replace")).splitlines() if ln.strip()]
    return next((ln for ln in lines if ln.lower().startswith("error:")), lines[-1] if lines else "no message")[:300]


def guard(argv, command):
    """Refuse any himalaya command line that is not exactly one of the three this module builds."""
    command, rest = tuple(command), [str(tok) for tok in argv[1:]]
    if command not in ALLOWED:
        raise MailError(f"refused: matter-kit does not run `himalaya {' '.join(command)}`")
    for tok in rest:
        low = tok.strip().lower()
        if low in FORBIDDEN_TOKENS or low.startswith("--send"):
            raise MailError("refused: matter-kit never sends mail (a command line contained 'send')")
    json_out = rest[:1] == ["--json"]
    rest = rest[json_out:]
    if rest[:1] == ["-a"] and len(rest) > 1 and not rest[1].startswith("-"):
        rest = rest[2:]
    args = rest[2:]
    ok = (tuple(rest[:2]) == command and json_out == (command != ("message", "read"))
          and args[:1] == ["--mailbox"] and len(args) > 1 and args[1] != "" and not args[1].startswith("-"))
    args = args[2:]
    if command == ("message", "add"):
        ok = ok and args == ["--flag", "draft"]
    elif command == ("message", "read"):
        ok = ok and args[:2] == ["--raw", "--"] and len(args) == 3 and args[2] != ""
    else:
        ok = ok and args[:1] == ["--page"] and args[1:2] != [] and args[1].isdigit()
        ok, args = ok and args[2:4] == ["--page-size", str(PAGE_SIZE)], args[4:]
        ok = ok and args[:1] == ["--"] and args[1:2] in (["to"], ["from"]) and len(args) > 2
    if not ok:
        raise MailError(f"refused: not a himalaya command line matter-kit uses: {' '.join(rest)[:200]}")


def adapter_for(conn):
    s = ol.settings(conn)
    if s["mail_adapter"] == "himalaya":
        return Himalaya(account=s["mail_account"])
    return None  # eml


# -- drafts --

def build_message(m, from_address=None):
    """The email as bytes. Refused unless its To line reads back as exactly the office's address."""
    msg = EmailMessage(policy=email.policy.SMTP)
    try:
        msg["To"] = email.utils.formataddr((m["name"], m["to"]))
        if from_address:
            msg["From"] = from_address
        msg["Subject"] = m["subject"]
        msg.set_content(m["body"])
        raw = msg.as_bytes()
        to = email.message_from_bytes(raw, policy=email.policy.default)["To"].addresses
    except (ValueError, LookupError) as e:  # a control character or a non-ASCII address
        raise OutreachLogError(f"the office's name or address cannot go on an email ({e}) — correct it first") from None
    if [a.addr_spec for a in to] != [m["to"]]:
        raise OutreachLogError(f"'{m['to']}' does not survive as an email's To line — correct the address first")
    return raw


def _write_eml(path, raw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(raw)


def save_draft(conn, matter_dir, recipient_id, *, by, today=None, retry=False):
    """Write the office's next email (outreach_compose.next_email) and put it where the case's
    adapter puts drafts: your mail Drafts folder (himalaya) or a .eml file in the case (eml). A
    person's act. Saving the same text for the same office twice in a day returns the first draft
    instead of making another (a deleted .eml file is written again): the draft is claimed in the
    store before the mail program is called, so two saves at once make one. When the mail program
    never said whether it saved the draft, the claim stays and the next save is refused until the
    person has looked in their Drafts folder and passes `retry`. Saving a draft is not an attempt: the
    attempt is logged when the mail check finds it in your Sent folder, or when you log it. Returns
    {"id", "adapter", "ref", "to", "subject", "kind", "already": bool}."""
    by = ol._person_only(by, "putting an email in your drafts")
    today = today or date.today()
    m = oc.next_email(conn, recipient_id, today=today)
    s = ol.settings(conn)
    raw = build_message(m, s["from_address"])
    adapter = adapter_for(conn)
    if adapter:
        adapter.require()
    name = "himalaya" if adapter else "eml"
    key = _sha("|".join((m["recipient_id"], m["kind"], m["to"], m["subject"], _sha(m["body"]), today.isoformat(), name)))
    _ensure(conn)
    out = {"to": m["to"], "subject": m["subject"], "kind": m["kind"]}
    done = _claim(conn, m, key, name, by, today, retry)
    if isinstance(done, dict):
        if name == "eml" and not os.path.exists(done["ref"]):
            _write_eml(done["ref"], raw)
            return out | done | {"already": False}
        return out | done | {"already": True}
    iid = done
    try:
        if adapter:
            _allow(matter_dir, "drafts", "passage_text", raw.decode("utf-8", "replace"), by)
            ref = adapter.save_draft(raw, s["drafts_mailbox"])
        else:
            ref = os.path.join(matter_dir, ".matter", "outreach", "drafts", f"{iid}.eml")
            _write_eml(ref, raw)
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
    return out | {"id": iid, "adapter": name, "ref": ref, "already": False}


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
            if adapter == "eml":  # a file in the case: writing it again is harmless
                return old["id"]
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

def _addresses(env, *fields):
    out = []
    for field in fields:
        for a in env.get(field) or []:
            if isinstance(a, dict) and isinstance(a.get("email"), str):
                out.append(a["email"].strip().lower())
    return out


def _message_on(env, today):
    """The day the message was sent, or None when its date is missing, unreadable or in the future."""
    raw = env.get("date")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        d = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            d = email.utils.parsedate_to_datetime(raw)
        except (ValueError, TypeError, IndexError):
            return None
    try:
        d = d.astimezone().date() if d.tzinfo else d.date()
    except (ValueError, OverflowError):
        return None
    return min(d, today) if d <= today + timedelta(days=1) else None  # a day ahead: another time zone


def _message_ref(env, mailbox, recipient_id):
    """One message, for one office: an email to two offices is an attempt at each."""
    mid = env.get("message-id")
    if isinstance(mid, str) and mid.strip():
        return _sha(f"{mid.strip().strip('<>').lower()}|{recipient_id}")
    return _sha(f"{mailbox}:{env.get('id')}|{recipient_id}")  # no Message-ID: the mailbox's own id, a weaker key


CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
                     r"|[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _clean(text):
    """Text from a stranger, without the control characters that can rewrite a terminal's screen."""
    return CONTROL.sub("", text)


def _legacy_ref(env, mailbox):
    """The reference an earlier version gave the message, whichever office it was for."""
    mid = env.get("message-id")
    if isinstance(mid, str) and mid.strip():
        return _sha(mid.strip().strip("<>").lower())
    return _sha(f"{mailbox}:{env.get('id')}")


def _subject(env):
    return _clean(" ".join(str(env.get("subject") or "").split()))[:300]


class _HtmlText(HTMLParser):
    """The text of an HTML message, without the message it quotes."""
    DROP = frozenset({"script", "style", "title", "blockquote"})
    BREAK = frozenset({"br", "p", "div", "tr", "li", "table", "hr", "h1", "h2", "h3", "h4"})

    def __init__(self, quotes=False):
        super().__init__(convert_charrefs=True)
        self.quotes = quotes  # keep the quoted message too
        self.out, self.dropping, self.depth = [], None, 0

    def handle_starttag(self, tag, attrs):
        if self.dropping:
            self.depth += tag == self.dropping
        elif tag in self.DROP and not (self.quotes and tag == "blockquote") or not self.quotes and re.search(
                r"\b(gmail|yahoo)_quote", dict(attrs).get("class") or ""):
            self.dropping, self.depth = tag, 1
        if tag in self.BREAK:
            self.out.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self.BREAK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self.dropping == tag:
            self.depth -= 1
            if not self.depth:
                self.dropping = None
        if tag in self.BREAK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.dropping:
            self.out.append(data.replace("\n", " "))


def _body_text(msg, quotes=False):
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    data = part.get_payload(decode=True) or b""
    try:
        text = data.decode(part.get_content_charset() or "utf-8", "replace")
    except (LookupError, ValueError):  # a charset Python does not know
        try:
            text = data.decode("utf-8")
        except ValueError:
            text = data.decode("cp1252", "replace")
    text = text[:MAX_TEXT]
    if part.get_content_type() == "text/html":
        p = _HtmlText(quotes)
        p.feed(text)
        p.close()
        text = "".join(p.out)
    return text


def _attribution(lines, i):
    """How many lines from i make up an "On ... wrote:" line (mail programs wrap it), or 0."""
    if not re.match(r"\s*On\s", lines[i]):
        return 0
    joined = ""
    for n, ln in enumerate(lines[i:i + 4], 1):
        joined += " " + ln.strip()[:300]
        if joined.endswith("wrote:"):
            return n if n == 1 or re.search(r"[\d@]", joined) else 0
    return 0


def _quoted_headers(lines, i):
    """Whether Outlook's block of From: / Sent: / To: / Subject: lines, above a quoted message, starts at i."""
    if not re.match(r"[\s*]*From:", lines[i], re.I):
        return False
    after = " ".join(ln[:300] + "\n" for ln in lines[i + 1:i + 8])
    return bool(re.search(r"^[ *]*(Sent|Date):", after, re.I | re.M) and re.search(r"^[ *]*(To|Subject):", after, re.I | re.M))


def _own_words(text):
    """What the sender wrote: the quoted message dropped, including one quoted above their answer."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        ln = lines[i]
        n = _attribution(lines, i)
        if n:
            rest = next((x for x in lines[i + n:] if x.strip()), "")
            if not rest.lstrip().startswith(">"):
                break  # the quoted text is not marked line by line, so everything after this may be it
            i += n
            continue
        if re.match(r"\s*-+\s*Original Message\s*-+", ln, re.I) or _quoted_headers(lines, i):
            break
        if not ln.lstrip().startswith(">"):
            out.append(ln)
        i += 1
    return _tidy("\n".join(out))


def _tidy(text):
    text = "\n".join(_clean(ln).rstrip() for ln in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _read_reply(raw):
    """(excerpt, guess) for a raw message. The guess reads only the sender's own words; when none can be
    told from the quoted message, the excerpt shows the whole text and the guess is "unclear". So is
    the guess for a text in an unknown character set, or one that can't be read at all."""
    try:
        msg = email.message_from_bytes(raw[:MAX_MESSAGE], policy=email.policy.default)
        own = _own_words(_body_text(msg))
        auto = ((msg.get("Auto-Submitted") or "no").strip().lower() != "no" or any(msg.get(h) for h in AUTO_HEADERS)
                or bool(AUTO_SUBJECT.match(msg.get("Subject") or "")))
        text, known = own or _tidy(_body_text(msg, quotes=True)), _charset_known(msg)
    except Exception:  # a stranger's bytes: whatever the parser trips on, one reply never stops the check
        return UNREADABLE, "unclear"
    if not known:
        text = f"{ODD_CHARSET}\n\n{text}"
    return text[:EXCERPT], "auto_reply" if auto else guess(own) if known else "unclear"


def _charset_known(msg):
    part = msg.get_body(preferencelist=("plain", "html"))
    try:
        codecs.lookup(part is not None and part.get_content_charset() or "utf-8")
    except (LookupError, ValueError):
        return False
    return True


def excerpt(raw):
    """The reply's own words: plain text, quoted lines and the quoted thread dropped, cut short."""
    return _read_reply(raw)[0]


def _plain(text):
    return " ".join((text or "").replace("\u2019", "'").replace("\u2018", "'").lower().split())


def guess(text):
    low = _plain(text)
    for ask in (oc.FIRST_ASK, oc.FOLLOW_UP_ASK):  # our own words, quoted without any mark
        low = low.replace(_plain(ask), " ")
    for outcome, phrases in GUESSES:
        if re.search("|".join(phrases), low):
            return outcome
    return "unclear"


class _Office:
    """One office on the board as the check sees it: its addresses, and when this case first wrote to
    or contacted it."""

    def __init__(self, t, drafts):
        self.id, self.name, self.email = t["id"], t["name"], t["email"]
        # Where you may have written to it: the address on file, and any an earlier draft went to before it
        # was corrected. Replies are read from the one on file only: a corrected one may be a stranger's.
        self.addresses = list(dict.fromkeys(a.lower() for a in [t["email"], *(d[0] for d in drafts)] if a))
        self.contacts = [date.fromisoformat(a["occurred_on"]) for a in t["attempts"]]
        # What the check found itself never moves its own start back, or each check would look a day earlier.
        dated = [(a["source"], on) for a, on in zip(t["attempts"], self.contacts)]
        self.found = [on for source, on in dated if source == "mail_sent"]
        self.logged = [on for source, on in dated if source not in ("mail_sent", "mail_reply")]
        self.drafted = [date.fromisoformat(d[1]) for d in drafts]

    def sent_since(self):
        """The day before the first draft or contact."""
        return min([on - timedelta(days=1) for on in self.logged + self.drafted] + self.found, default=None)

    def inbox_since(self):
        """The day before the first contact."""
        return min([on - timedelta(days=1) for on in self.logged + self.found], default=None)

    def last_contact(self, on):
        """The latest contact by the time of a message dated `on` (a day's slack for time zones)."""
        return max((d for d in self.contacts if d <= on + timedelta(days=1)), default=None)


def _offices(conn, today):
    drafts = {}
    for rid, address, on in conn.execute("SELECT recipient_id, address, message_on FROM outreach_mail_items "
                                         "WHERE kind='draft' ORDER BY message_on").fetchall():
        drafts.setdefault(rid, []).append((address, on))
    return [o for o in (_Office(t, drafts.get(t["id"], [])) for t in ol.board(conn, today=today)) if o.addresses]


def check(conn, matter_dir, *, by, today=None, adapter=None):
    """Search the case's Sent folder and inbox for the offices this case contacted (see the module
    docstring). All or nothing: a failure part way records no attempt and no reply. Returns
    {"searched", "sent_logged", "sent_linked", "replies", "skipped", "incomplete", "warnings"}, where
    `searched` counts searches (not pages), `incomplete` those cut off at MAX_PAGES, and each warning
    is a sentence for the person."""
    by = ol._by(by)
    today = today or date.today()
    s = ol.settings(conn)
    adapter = adapter or adapter_for(conn)
    if adapter is None:
        raise MailError("reading mail needs himalaya — a person runs `matter.py outreach mail CASE on`")
    if isinstance(adapter, Himalaya):
        adapter.require()
    _authorize(matter_dir, "search", "query_text", by)  # say so now if mail is off, with nothing to search too
    _ensure(conn)
    summary = dict.fromkeys(("searched", "sent_logged", "sent_linked", "replies", "skipped", "incomplete"), 0)
    warn = summary.setdefault("warnings", []).append
    by_address = {}  # an import can leave two offices with one address
    for o in _offices(conn, today):
        for a in o.addresses:
            by_address.setdefault(a, []).append(o)
    sent, replies, taken, unread = [], [], set(), 0

    def search(mailbox, field, addr, since, names):
        """The messages to or from exactly this address since then that no office here has yet, with their dates."""
        summary["searched"] += 1
        query, seen = [field, addr, "and", "after", since.isoformat()], set()
        for page in range(1, MAX_PAGES + 1):
            _allow(matter_dir, "search", "query_text", " ".join([mailbox, *query, f"page {page}"]), by)
            envs, last = adapter.search(mailbox, query, page)
            fresh = [e for e in envs if e["id"] not in seen]
            seen.update(e["id"] for e in fresh)
            for env in fresh:
                on = _message_on(env, today)
                if addr not in (_addresses(env, "to", "cc") if field == "to" else _addresses(env, "from")) or (
                        on is not None and on < since):
                    summary["skipped"] += 1  # the search matches part of an address; this is someone else's
                elif not any(_message_ref(env, mailbox, o.id) in taken or _seen(conn, env, mailbox, o.id)
                             for o in by_address[addr]):
                    yield env, on
            if last or not fresh:
                return
        summary["incomplete"] += 1
        warn(f"this check is incomplete: {mailbox} holds more than {PAGE_SIZE * MAX_PAGES} messages for "
             f"{names}; the rest were not looked at")

    def owned(env, on, addr, field):
        """(office, what to call the message), or None when it has no usable date."""
        o, sure = _owner(by_address[addr], addr, env, field, on)
        what = f"an email you sent {o.name}" if field == "to" else f"a message from {o.name}"
        if on is None:
            warn(f"{what} has no readable date, so it was left out; look at it in your mail program and log it yourself")
            summary["skipped"] += 1
            return None
        if not sure:
            others = ", ".join(x.name for x in by_address[addr] if x is not o)
            warn(f"{what} on {on.isoformat()} may belong to {others}, which has the same address; check it")
        return o, what

    # 1. your Sent folder: messages to an office's exact address
    for addr, group in by_address.items():
        since = min((d for o in group if (d := o.sent_since())), default=None)
        names = " / ".join(o.name for o in group)
        for env, on in search(s["sent_mailbox"], "to", addr, since, names) if since else ():
            found = owned(env, on, addr, "to")
            if found:
                taken.add(_message_ref(env, s["sent_mailbox"], found[0].id))
                sent.append((found[0], env, on, addr))
    for o, _, on, _ in sent:
        o.contacts.append(on)
        o.found.append(on)
    # 2. your inbox: messages from the exact address on file
    by_address = {a: on_file for a, group in by_address.items()
                  if (on_file := [o for o in group if (o.email or "").lower() == a])}
    for addr, group in by_address.items():
        since = min((d for o in group if (d := o.inbox_since())), default=None)
        names = " / ".join(o.name for o in group)
        for env, on in search(s["inbox_mailbox"], "from", addr, since, names) if since else ():
            found = owned(env, on, addr, "from")
            if not found:
                continue
            taken.add(_message_ref(env, s["inbox_mailbox"], found[0].id))
            _allow(matter_dir, "read", "query_text", f"{s['inbox_mailbox']} {env['id']}", by)
            try:
                raw = adapter.read(s["inbox_mailbox"], env["id"])
                text, suggested, unread = excerpt(raw), _read_reply(raw)[1], 0
            except MailError as e:  # they did reply: say so, rather than let the log show silence
                unread += 1
                if unread >= MAX_FAILURES:
                    raise
                text, suggested = UNREADABLE, "unclear"
                warn(f"{found[1]} on {on.isoformat()} could not be read ({e}); open it in your mail program")
            replies.append((found[0], env, on, addr, text, suggested))
    # 3. everything worked: record it together
    with conn:
        ol._begin(conn)
        # A message dated the day you logged an email claims that entry before one dated near it can.
        sent.sort(key=lambda m: (not _logged_by_hand(conn, [m[0].id], "out", m[2], 0), m[2]))
        for found in sent:
            _record_sent(conn, *found, s["sent_mailbox"], by, today, summary)
        for found in replies:
            _record_reply(conn, *found, s["inbox_mailbox"], by, summary)
    return summary


def _owner(group, addr, env, field, on):
    """(office, sure) for a message to or from an address: the office named beside the address when
    several share it, else the one contacted most recently before the message, which is not sure."""
    if len(group) == 1:
        return group[0], True
    named = {str(a.get("name") or "").strip().lower() for f in (("to", "cc") if field == "to" else ("from",))
             for a in env.get(f) or [] if isinstance(a, dict) and str(a.get("email") or "").strip().lower() == addr}
    match = [o for o in group if o.name.strip().lower() in named]
    if len(match) == 1:
        return match[0], True
    return max(group, key=lambda o: (on and o.last_contact(on) or date.min, o.id)), False


def _seen(conn, env, mailbox, recipient_id):
    """Whether this message is already on record for this office."""
    refs = (_message_ref(env, mailbox, recipient_id), _legacy_ref(env, mailbox))
    return any(conn.execute(f"SELECT 1 FROM {table} WHERE recipient_id=? AND {col} IN (?,?)", (recipient_id, *refs)
                            ).fetchall()
               for table, col in (("outreach_mail_items", "message_ref"), ("outreach_attempts", "mail_ref")))


def _logged_by_hand(conn, recipient_ids, direction, on, days, outcome=None):
    """The active email attempt nearest to `on` (within `days`) that no message is linked to, or None."""
    rows = conn.execute("SELECT id, occurred_on, outcome, due_on FROM outreach_attempts WHERE recipient_id IN (%s) AND "
                        "channel='email' AND direction=? AND mail_ref IS NULL AND status='active' AND id NOT IN "
                        "(SELECT attempt_id FROM outreach_mail_items WHERE attempt_id IS NOT NULL)"
                        % ",".join("?" * len(recipient_ids)), (*recipient_ids, direction)).fetchall()
    near = [(abs((date.fromisoformat(r["occurred_on"]) - on).days), r["occurred_on"], r["id"], r) for r in rows
            if outcome is None or r["outcome"] == outcome]
    near = [n for n in near if n[0] <= days]
    return min(near, key=lambda n: n[:3])[3] if near else None


def _record_sent(conn, o, env, on, address, mailbox, by, today, summary):
    if _seen(conn, env, mailbox, o.id):  # another check recorded it while this one was searching
        return
    ref = _message_ref(env, mailbox, o.id)
    f = ol._validate_attempt(channel="email", outcome="awaiting_reply", occurred_on=on, direction="out",
                             due_on=None, note=None, by=by, source="mail_sent", mail_ref=ref, today=today)
    mine = _logged_by_hand(conn, [o.id], "out", on, LINK_DAYS)
    if mine:
        attempt_id = mine["id"]
        summary["sent_linked"] += 1
        if mine["occurred_on"] != on.isoformat():
            summary["warnings"].append(f"an email you sent {o.name} on {on.isoformat()} was matched to the one you "
                                       f"logged on {mine['occurred_on']}; log it as well if they are two emails")
    else:
        closed = ol._suppression(conn, ol._recipient(conn, o.id), on - timedelta(days=1))
        if closed:  # by the day before: an answer the same day may be to this email
            summary["warnings"].append(f"you sent {o.name} an email on {on.isoformat()}, after they "
                                       + ("asked not to be contacted; please don't contact them again"
                                          if closed == "opted_out" else "declined") + ". It is logged")
        attempt_id = ol._write_attempt(conn, o.id, f)[0]["id"]
        summary["sent_logged"] += 1
    conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                 "message_on,review,attempt_id,created_by,created_at)"
                 " VALUES (?,?,'sent','himalaya',?,?,?,?,?,'none',?,?,?)",
                 (new_id("om_"), o.id, env["id"], ref, address, _subject(env), on.isoformat(), attempt_id, by,
                  now_iso()))


def _record_reply(conn, o, env, on, address, text, suggested, mailbox, by, summary):
    if _seen(conn, env, mailbox, o.id):
        return
    conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                 "body_sha256,message_on,suggested_outcome,excerpt,review,created_by,created_at)"
                 " VALUES (?,?,'reply','himalaya',?,?,?,?,?,?,?,?,'pending',?,?)",
                 (new_id("om_"), o.id, env["id"], _message_ref(env, mailbox, o.id), address, _subject(env), _sha(text),
                  on.isoformat(), suggested, text, by, now_iso()))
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
    dismiss it (nothing is logged). A guess that they declined or want no contact closes the office, so
    it needs `outcome` spelled out. A reply you already logged by hand (an inbound email within LINK_DAYS
    with the same outcome) is linked to that entry instead of logged again. A person's decision. The attempt and the finding's new review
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
        if not outcome and chosen in ol.SUPPRESSING:
            raise OutreachLogError(f"the guess is '{chosen}', which closes this office: read the reply, and if that is "
                                   f"what it says, confirm it with --outcome {chosen}")
        f = ol._validate_attempt(channel="email", outcome=chosen, occurred_on=it["message_on"], direction="in",
                                 due_on=due_on, note=None, by=by, source="mail_reply", mail_ref=it["message_ref"],
                                 today=today or date.today())
    with conn:
        ol._begin(conn)
        attempt_id = None
        if f:
            mine = _logged_by_hand(conn, [it["recipient_id"]], "in", f["occurred"], LINK_DAYS, f["outcome"])
            if mine and (f["due"] is None or mine["due_on"] == f["due"].isoformat()):
                attempt_id = mine["id"]
            else:
                attempt_id = ol._write_attempt(conn, it["recipient_id"], f)[0]["id"]
        moved = conn.execute("UPDATE outreach_mail_items SET review=?, attempt_id=?, reviewed_by=?, reviewed_at=? "
                             "WHERE id=? AND review='pending'",
                             ("confirmed" if f else "dismissed", attempt_id, by, now_iso(), item_id))
        if moved.rowcount != 1:
            raise OutreachLogError(f"{item_id} was reviewed by someone else just now")
    return next(x for x in findings(conn, "all") if x["id"] == item_id)
