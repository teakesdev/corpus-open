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
            writes a human grant for provider "himalaya" in .matter/consent.json; each call appends a
            hash-only line to .matter/egress.jsonl, as every other path that sends case content does.

The mail check (`check`) searches only for this case's offices, after each was added: the Sent folder
for messages to an office's exact address, and the inbox for messages from that exact address. It
never lists a mailbox, and never reads mail from anyone else, a colleague at the same firm included.
Consent is checked before every call, so `mail off` stops a check that is running. A message or an
office that cannot be read is skipped and named in the summary's "warnings"; the rest goes on.

A sent message it finds becomes an attempt at once (source mail_sent), since it is evidence you sent
it, unless you logged an email within LINK_DAYS of it yourself: then it is linked to that entry
instead. One sent after the office answered is kept but not logged as an attempt, because it is
not a contact still waiting for a first answer. A reply becomes a pending finding with an offline
keyword guess at the outcome; nothing changes until a person confirms or dismisses it (`review`),
and a guess that they declined or want no contact must be typed, not just confirmed. A hash of the
Message-ID and the office keeps a message from being counted twice for one office.

Saving a draft and confirming a finding are a person's acts. An agent may run the check: it only
records what is already in the mailbox and proposes the rest.
"""
import email
import email.policy
import email.utils
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta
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
MAX_PAGES = 20
MAX_FAILURES = 3  # searches in a row that fail before a check gives up
LINK_DAYS = 3  # how far apart a message and the entry you logged for it may be dated
ALLOWED = (("message", "add"), ("envelope", "search"), ("message", "read"))
FORBIDDEN_TOKENS = ("send",)
EXCERPT = 1500
MAX_RAW = 5_000_000  # bytes of a message parsed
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
                   "stop emailing", "stop contacting")),
    ("declined", ("unable to assist", "unable to help", "not able to assist", "not able to help", "unable to take",
                  "not able to take", "cannot take", "can't take", "can not take", "not taking new",
                  "not accepting new", "must decline", "have to decline", "will have to pass", "not in a position to",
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
    tripped)."""


class _NotRun(MailError):
    """Refused before himalaya ran, so nothing left this process."""


class _NotAllowed(_NotRun):
    """The person's switch is off, or the day's limit is used up."""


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
            raise _NotAllowed(f"today's limit on mail calls for this case is used up ({DAILY_BUDGET} unless the "
                              "grant says otherwise); try again tomorrow") from None
        raise _NotAllowed(f"mail is not on for this case — a person runs `matter.py outreach mail CASE on` "
                        f"({str(e).split(' — ')[0]})") from None


def _egress(matter_dir, endpoint, payload_type, text):
    from .search import log_egress
    log_egress(matter_dir, PROVIDER, endpoint, payload_type, text)


def _call(matter_dir, by, endpoint, payload_type, text, fn, *args):
    """One himalaya call: consent first, and an egress line whenever it ran, even if it then failed."""
    _authorize(matter_dir, endpoint, payload_type, by)
    ran = True
    try:
        return fn(*args)
    except _NotRun:
        ran = False
        raise
    finally:
        if ran:
            _egress(matter_dir, endpoint, payload_type, text)


# -- the himalaya adapter --

class Himalaya:
    """The himalaya CLI (version 2), through an allow-list. No method sends."""

    def __init__(self, account=None, binary=None):
        self.account = account
        self.binary = binary or shutil.which("himalaya")

    def _argv(self, command, args, json_out=True):
        if not self.binary:
            raise _NotRun("himalaya is not installed or not on PATH — https://github.com/pimalaya/himalaya")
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
            raise _NotRun(f"could not run himalaya: {e}") from None
        if p.returncode != 0:
            raise MailError(f"himalaya failed (exit {p.returncode}): {_why(p.stdout, p.stderr)}")
        return p.stdout

    def save_draft(self, raw, mailbox):
        out = self._run(self._argv(("message", "add"), ["--mailbox", mailbox, "--flag", "draft"]), stdin=raw)
        data = _answer(out, "saving the draft")
        if data.get("sent") is True:
            raise MailError("himalaya reported the draft as sent — matter-kit never sends; check your Sent folder")
        if data.get("sent") is not False:
            raise MailError("himalaya did not confirm that the draft was only saved — check your Drafts and Sent "
                            "folders before trying again")
        return str(data.get("id") or "")

    def search(self, mailbox, query, page=1):
        out = self._run(self._argv(("envelope", "search"), ["--mailbox", mailbox, "--page-size", str(PAGE_SIZE),
                                                            *(["--page", str(page)] if page > 1 else []), "--",
                                                            *query]))
        data = _answer(out, "the search")
        envs = data.get("envelopes")
        if "nextPage" in data:
            raise MailError("this looks like himalaya 3, which reads searches differently — matter-kit needs "
                            "himalaya 2")
        if not isinstance(envs, list) or not all(isinstance(e, dict) for e in envs):
            raise MailError("himalaya's answer to the search had no list of messages — matter-kit needs himalaya 2")
        return envs

    def read(self, mailbox, message_id):
        return self._run(self._argv(("message", "read"), ["--mailbox", mailbox, "--raw", "--", message_id],
                                    json_out=False))


def _answer(out, what):
    try:
        data = json.loads(out.decode("utf-8"))
    except ValueError:
        raise MailError(f"himalaya's answer to {what} was not JSON") from None
    if not isinstance(data, dict):
        raise MailError(f"himalaya's answer to {what} was not what himalaya 2 gives")
    return data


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
        raise _NotRun(f"refused: matter-kit does not run `himalaya {' '.join(command)}`")
    for tok in rest:
        low = tok.strip().lower()
        if low in FORBIDDEN_TOKENS or low.startswith("--send"):
            raise _NotRun("refused: matter-kit never sends mail (a command line contained 'send')")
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
        ok = ok and args[:2] == ["--page-size", str(PAGE_SIZE)]
        args = args[2:]
        if args[:1] == ["--page"]:
            ok, args = ok and len(args) > 1 and args[1].isdigit(), args[2:]
        ok = ok and args[:1] == ["--"] and args[1:2] in (["to"], ["from"]) and len(args) > 2
    if not ok:
        raise _NotRun(f"refused: not a himalaya command line matter-kit uses: {' '.join(rest)[:200]}")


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


def save_draft(conn, matter_dir, recipient_id, *, by, today=None):
    """Write the office's next email (outreach_compose.next_email) and put it where the case's
    adapter puts drafts: your mail Drafts folder (himalaya) or a .eml file in the case (eml). A
    person's act. Saving the same text for the same office twice in a day returns the first draft
    instead of making another (a deleted .eml file is written again). Saving a draft is not an attempt: the attempt is logged when the mail
    check finds it in your Sent folder, or when you log it. Returns {"id", "adapter", "ref", "to",
    "subject", "kind", "already": bool}."""
    by = ol._person_only(by, "putting an email in your drafts")
    today = today or date.today()
    m = oc.next_email(conn, recipient_id, today=today)
    s = ol.settings(conn)
    raw = build_message(m, s["from_address"])
    adapter = adapter_for(conn)
    name = "eml" if adapter is None else "himalaya"
    key = _sha("|".join((m["recipient_id"], m["kind"], m["to"], m["subject"], _sha(m["body"]), today.isoformat(), name)))
    _ensure(conn)
    old = conn.execute("SELECT * FROM outreach_mail_items WHERE draft_key=?", (key,)).fetchall()
    if old:
        o = old[0]
        already = name == "himalaya" or os.path.exists(o["ref"])
        if not already:
            _write_eml(o["ref"], raw)
        return {"id": o["id"], "adapter": o["adapter"], "ref": o["ref"], "to": m["to"], "subject": m["subject"],
                "kind": m["kind"], "already": already}
    iid = new_id("om_")
    if adapter is None:
        ref = os.path.join(matter_dir, ".matter", "outreach", "drafts", f"{iid}.eml")
        _write_eml(ref, raw)
    else:
        ref = _call(matter_dir, by, "drafts", "passage_text", raw.decode("utf-8", "replace"),
                    adapter.save_draft, raw, s["drafts_mailbox"])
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
    told from the quoted message, the excerpt shows the whole text and the guess is "unclear"."""
    msg = email.message_from_bytes(raw[:MAX_RAW], policy=email.policy.default)
    own = _own_words(_body_text(msg))
    auto = ((msg.get("Auto-Submitted") or "no").strip().lower() != "no" or any(msg.get(h) for h in AUTO_HEADERS)
            or bool(AUTO_SUBJECT.match(msg.get("Subject") or "")))
    return (own or _tidy(_body_text(msg, quotes=True)))[:EXCERPT], "auto_reply" if auto else guess(own)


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


def _offices(conn):
    """Offices on the board by email address, each with the date to search from: {address: [(office, since)]}.
    An import can leave two offices with one address."""
    out = {}
    for t in ol.board(conn):
        if not t["email"]:
            continue
        row = ol._recipient(conn, t["id"])
        added = (row["created_at"] or "")[:10]
        try:
            since = date.fromisoformat(added) - timedelta(days=1)
        except ValueError:
            since = date.today() - timedelta(days=90)
        out.setdefault(t["email"].lower(), []).append((t, since))
    return out


def check(conn, matter_dir, *, by, today=None, adapter=None):
    """Search the case's Sent folder and inbox for this case's offices (see the module docstring).
    Returns {"searched", "sent_logged", "sent_linked", "sent_after_answer", "replies", "skipped",
    "warnings"}; each warning is a sentence for the person. Raises MailError when nothing could be
    searched; a check stopped part way keeps what it found and says so in "warnings"."""
    by = ol._by(by)
    today = today or date.today()
    s = ol.settings(conn)
    adapter = adapter or adapter_for(conn)
    if adapter is None:
        raise MailError("reading mail needs himalaya — a person runs `matter.py outreach mail CASE on`")
    _authorize(matter_dir, "search", "query_text", by)
    _ensure(conn)
    summary = {"searched": 0, "sent_logged": 0, "sent_linked": 0, "sent_after_answer": 0, "replies": 0, "skipped": 0,
               "warnings": []}
    warn = summary["warnings"].append
    failures = 0
    error = None
    try:
        for addr, group in _offices(conn).items():
            names = " / ".join(t["name"] for t, _ in group)
            since = min(d for _, d in group).isoformat()
            for mailbox, field in ((s["sent_mailbox"], "to"), (s["inbox_mailbox"], "from")):
                try:
                    envs = _search(matter_dir, by, adapter, mailbox, [field, addr, "and", "after", since], names, warn)
                except _NotRun:
                    raise
                except MailError as e:
                    failures, error = failures + 1, e
                    if failures >= MAX_FAILURES:
                        raise
                    warn(f"could not search {mailbox} for {names}: {e}")
                    continue
                failures = 0
                summary["searched"] += 1
                _record(conn, matter_dir, adapter, group, addr, field, envs, mailbox, by, today, summary)
    except MailError as e:
        if not summary["searched"]:
            raise
        warn(f"the check stopped before the end: {e}")
    if error and not summary["searched"]:
        raise error
    return summary


def _search(matter_dir, by, adapter, mailbox, q, names, warn):
    """Every message a search finds, page by page."""
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        envs = _call(matter_dir, by, "search", "query_text", " ".join([mailbox, *q]), adapter.search, mailbox, q, page)
        new = [e for e in envs if str(e.get("id")) not in seen]
        seen.update(str(e.get("id")) for e in new)
        out += new
        if len(envs) < PAGE_SIZE or not new:
            return out
    warn(f"{mailbox} holds more than {PAGE_SIZE * MAX_PAGES} messages for {names}; the rest were not looked at")
    return out


def _record(conn, matter_dir, adapter, group, addr, field, envs, mailbox, by, today, summary):
    """Log or propose each message one search found that is really to (or from) `addr` and is new."""
    warn = summary["warnings"].append
    found = []
    for env in envs:
        if addr not in (_addresses(env, "to", "cc") if field == "to" else _addresses(env, "from")):
            summary["skipped"] += 1  # the search matches part of an address; this is someone else's
        elif not any(_seen(conn, _message_ref(env, mailbox, t["id"])) for t, _ in group):
            found.append((env, _message_on(env, today)))
    # A message dated the day you logged an email claims that entry before one dated near it can.
    found.sort(key=lambda m: (m[1] is None or not _logged_by_hand(conn, [t["id"] for t, _ in group], "out", m[1], 0),
                              m[1] or today))
    for env, on in found:
        t, sure = _owner(conn, group, addr, env, field)
        kind = f"an email you sent {t['name']}" if field == "to" else f"a message from {t['name']}"
        if on is None:
            warn(f"{kind} has no readable date, so it was left out; look at it in your mail program and log it yourself")
            summary["skipped"] += 1
            continue
        try:
            if field == "to":
                _record_sent(conn, t, env, on, mailbox, by, today, summary)
            else:
                _record_reply(conn, matter_dir, adapter, t, env, on, mailbox, by, summary)
        except _NotRun:
            raise
        except OutreachLogError as e:
            warn(f"{kind} on {on.isoformat()} could not be logged: {e}")
            continue
        if not sure:
            others = ", ".join(o["name"] for o, _ in group if o["id"] != t["id"])
            warn(f"{kind} on {on.isoformat()} may belong to {others}, which has the same address; check it")


def _owner(conn, group, addr, env, field):
    """(office, sure) for a message to or from an address: the office named beside the address when
    several share it, else the one contacted most recently, which is not sure."""
    offices = [t for t, _ in group]
    if len(offices) == 1:
        return offices[0], True
    named = {str(a.get("name") or "").strip().lower() for f in (("to", "cc") if field == "to" else ("from",))
             for a in env.get(f) or [] if isinstance(a, dict) and str(a.get("email") or "").strip().lower() == addr}
    match = [t for t in offices if t["name"].strip().lower() in named]
    if len(match) == 1:
        return match[0], True
    return max(offices, key=lambda t: (max((a["occurred_on"] for a in ol.attempts(conn, t["id"])), default=""), t["id"])), False


def _seen(conn, ref):
    return bool(conn.execute("SELECT 1 FROM outreach_mail_items WHERE message_ref=?", (ref,)).fetchall()
                or conn.execute("SELECT 1 FROM outreach_attempts WHERE mail_ref=?", (ref,)).fetchall())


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


def _answered(conn, recipient_id, on):
    """Whether the office had answered when you sent a message on `on`. An answer the same day counts
    only when an earlier contact is logged; otherwise the message may be what they answered."""
    acts = [a for a in ol.attempts(conn, recipient_id) if a["occurred_on"] <= on.isoformat()]
    contacted = any(a["direction"] == "out" for a in acts)
    return any(a["outcome"] not in ol.NO_RESPONSE and (contacted or a["occurred_on"] < on.isoformat()) for a in acts)


def _record_sent(conn, t, env, on, mailbox, by, today, summary):
    ref = _message_ref(env, mailbox, t["id"])
    f = ol._validate_attempt(channel="email", outcome="awaiting_reply", occurred_on=on, direction="out",
                             due_on=None, note=None, by=by, source="mail_sent", mail_ref=ref, today=today)
    warning = None
    with conn:
        ol._begin(conn)
        mine = _logged_by_hand(conn, [t["id"]], "out", on, LINK_DAYS)
        if mine:
            attempt_id, counted = mine["id"], "sent_linked"
            if mine["occurred_on"] != on.isoformat():
                warning = (f"an email you sent {t['name']} on {on.isoformat()} was matched to the one you logged on "
                           f"{mine['occurred_on']}; log it as well if they are two emails")
        elif _answered(conn, t["id"], on):
            attempt_id, counted = None, "sent_after_answer"
            warning = (f"an email you sent {t['name']} on {on.isoformat()} came after they answered, so it was not "
                       "logged as an attempt; log it yourself if it changes what happens next")
        else:
            attempt_id, counted = ol._write_attempt(conn, t["id"], f)[0]["id"], "sent_logged"
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                     "message_on,review,attempt_id,created_by,created_at)"
                     " VALUES (?,?,'sent','himalaya',?,?,?,?,?,'none',?,?,?)",
                     (new_id("om_"), t["id"], str(env.get("id") or ""), ref, t["email"], _subject(env), on.isoformat(),
                      attempt_id, by, now_iso()))
    summary[counted] += 1
    if warning:
        summary["warnings"].append(warning)


def _record_reply(conn, matter_dir, adapter, t, env, on, mailbox, by, summary):
    mid = str(env.get("id") or "")
    raw = _call(matter_dir, by, "read", "query_text", f"{mailbox} {mid}", adapter.read, mailbox, mid)
    try:
        text, suggested = _read_reply(raw)
    except Exception:  # Python's email parser can fail on a malformed message; the reply still counts
        text, suggested = "(matter-kit could not read this message; open it in your mail program)", "unclear"
    with conn:
        ol._begin(conn)
        conn.execute("INSERT INTO outreach_mail_items (id,recipient_id,kind,adapter,ref,message_ref,address,subject,"
                     "body_sha256,message_on,suggested_outcome,excerpt,review,created_by,created_at)"
                     " VALUES (?,?,'reply','himalaya',?,?,?,?,?,?,?,?,'pending',?,?)",
                     (new_id("om_"), t["id"], mid, _message_ref(env, mailbox, t["id"]), t["email"].lower(),
                      _subject(env), _sha(text), on.isoformat(), suggested, text, by, now_iso()))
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
