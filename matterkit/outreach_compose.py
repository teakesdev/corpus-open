"""Text for reaching a lawyer's office: the first email, a follow-up, a call script and a voicemail.

Every message is a fixed template filled from the case's outreach posture (`outreach posture`), the
office's name and the attempt log, and passes outreach.refuse_if_unsafe (no evidence, no exhibits, no
Corpus marketing). Messages say only where the case stands and what help is wanted: never the facts,
never evidence. Nothing here sends, saves or reads mail; outreach_mail does that with what this
returns. No network access, and no writes: everything here reads the store.

An email needs an address with the page that publishes it on file (outreach_log.email_problem). A
follow-up is written only while the office is waiting with a follow-up left, and never to a declined
or opted-out office. No email is written to an office whose reply still waits for review: it may be
asking not to be contacted.
"""
from datetime import date

from . import outreach
from .outreach_log import OutreachLogError, NO_RESPONSE, _has, settings, thread

REQUIRED = ("court", "role", "issue_general", "sender_name")
DEFAULT_REPRESENTATION = "a consultation or limited-scope representation"
FOOTER = "This message is from the prospective client, not a law-firm advertisement."
HOW = {"email": "email", "phone": "call", "voicemail": "voicemail", "web_form": "web-form inquiry",
       "portal": "intake-portal inquiry", "letter": "letter", "in_person": "visit",
       "referral_service": "referral request"}
# The asks every first email and follow-up carry. The mail check drops them from a reply that quotes one
# of these emails before it guesses at an outcome (outreach_mail.guess).
FIRST_ASK = ("I am not sending evidence or a narrative of the facts. This is a first inquiry about availability and "
             "conflicts only. Could you tell me whether your office takes this kind of matter, whether you need to "
             "run a conflict check first, and what your intake process is?")
FOLLOW_UP_ASK = ("If you are not able to help, a one-line reply saying so is appreciated, and I will not write again. "
                 "If you know of another attorney or program that handles this kind of matter, I would be grateful for "
                 "the name.")
POSTURE_HINT = ("set the case posture first: matter.py outreach posture CASE --court '...' --role '...' "
                "--issue '...' --sender-name '...'")
POSTURE_FLAGS = {"court": "--court", "role": "--role", "issue_general": "--issue", "deadline": "--deadline",
                 "deadline_label": "--deadline-label", "fee": "--fee", "representation": "--representation",
                 "sender_name": "--sender-name", "callback_phone": "--callback-phone"}


def posture(conn):
    """The case's outreach posture; REQUIRED fields must be set before anything is written."""
    p = dict(settings(conn)["posture"])
    missing = [k for k in REQUIRED if not p.get(k)]
    if missing:
        raise OutreachLogError(f"{POSTURE_HINT} (missing: {', '.join(missing)})")
    p.setdefault("representation", DEFAULT_REPRESENTATION)
    court = p["court"]
    p["court_phrase"] = court[4:] if court.lower().startswith("the ") else court
    return p


def check_posture(values):
    """Refuse posture text no message could carry, when it is saved instead of when one is written."""
    for key, value in values.items():
        try:
            outreach.refuse_if_unsafe("", value if isinstance(value, str) else "")
        except ValueError as e:
            why = str(e).removeprefix("draft refused: ")
            raise OutreachLogError(f"{key} goes into every message, and this can't: {why}") from None


def _deadline(p):
    if not p.get("deadline"):
        return ""
    label = f" ({p['deadline_label']})" if p.get("deadline_label") else ""
    return f" The next deadline in the case is {p['deadline']}{label}."


def _fee(p):
    return f" Fee arrangements I can consider: {p['fee']}." if p.get("fee") else ""


def _sign(p):
    phone = f"\n{p['callback_phone']}" if p.get("callback_phone") else ""
    return f"Thank you,\n{p['sender_name']}{phone}"


def _office(conn, recipient_id, today):
    t = thread(conn, recipient_id, today=today)
    if t is None:
        raise OutreachLogError(f"no office with id '{recipient_id}' in this case", kind="not-found")
    if t["state"] in ("declined", "opted_out"):
        raise OutreachLogError(f"{t['name']} {t['state_label'].lower()} — nothing is written to them")
    return t


def _checked(p, subject, body):
    """refuse_if_unsafe, as a refusal that names the posture field (or the office name) to change."""
    try:
        outreach.refuse_if_unsafe(subject, body)
    except ValueError as e:
        raise OutreachLogError(f"{e} — change {_unsafe_field(p)}") from None
    return subject, body


def _unsafe_field(p):
    for key, flag in POSTURE_FLAGS.items():
        try:
            outreach.refuse_if_unsafe("", p.get(key) or "")
        except ValueError:
            return f"{key.replace('_', ' ')} (`matter.py outreach posture CASE {flag} '...'`)"
    return "the case posture or the office's name"


def _no_reply_waiting(conn, t):
    """Refuse an email to an office whose reply is not reviewed yet."""
    if _has(conn, "outreach_mail_items") and conn.execute(
            "SELECT 1 FROM outreach_mail_items WHERE recipient_id=? AND kind='reply' AND review='pending'",
            (t["id"],)).fetchall():
        raise OutreachLogError(f"{t['name']} has sent a reply that waits for your review — read it, then confirm or "
                               "dismiss it, before emailing them again (`matter.py outreach review CASE`)")


def first_email(conn, recipient_id, today=None):
    """The first inquiry to an office not yet contacted. {"kind", "to", "name", "subject", "body"}."""
    today = today or date.today()
    t = _office(conn, recipient_id, today)
    _no_reply_waiting(conn, t)
    if t["state"] != "not_contacted":
        raise OutreachLogError(f"{t['name']} has already been contacted — write a follow-up instead")
    p = posture(conn)
    subject = f"Inquiry about possible representation: {p['court_phrase']}"
    body = (f"Dear {t['name']},\n\n"
            f"I am {p['role']} in a matter before the {p['court_phrase']}, involving {p['issue_general']}, and I am "
            f"looking for {p['representation']}.{_deadline(p)}{_fee(p)}\n\n"
            f"{FIRST_ASK}\n\n"
            f"{_sign(p)}\n\n{FOOTER}\n")
    return _email(t, "first", *_checked(p, subject, body))


def follow_up_email(conn, recipient_id, today=None):
    """A follow-up to an office that has not answered and has a follow-up left (the case's cadence)."""
    today = today or date.today()
    t = _office(conn, recipient_id, today)
    _no_reply_waiting(conn, t)
    if t["state"] != "waiting" or not t["follow_ups_left"]:
        why = ("no follow-up is left under this case's cadence" if t["state"] in ("waiting", "no_response")
               else f"it is '{t['state_label']}', not waiting for a reply")
        raise OutreachLogError(f"no follow-up for {t['name']}: {why}")
    run = []
    for a in reversed(t["attempts"]):
        if a["outcome"] not in NO_RESPONSE:
            break
        run.append(a)
    if not run:
        raise OutreachLogError(f"no follow-up for {t['name']}: they answered your last contact")
    # Only a contact that reached them asked anything: an unanswered call did not.
    asked = next((a for a in reversed(run) if a["outcome"] != "no_answer"), None)
    p = posture(conn)
    if asked:
        opening = f"I am following up on my {HOW[asked['channel']]} of {asked['occurred_on']} asking"
    else:
        how = " by phone" if run[-1]["channel"] == "phone" else ""
        opening = f"I tried to reach your office{how} on {run[-1]['occurred_on']} without an answer. I am writing to ask"
    subject = f"Following up: inquiry about possible representation, {p['court_phrase']}"
    body = (f"Dear {t['name']},\n\n"
            f"{opening} whether your office "
            f"could consult on or take my matter before the {p['court_phrase']}, involving "
            f"{p['issue_general']}.{_deadline(p)}\n\n"
            f"{FOLLOW_UP_ASK}\n\n"
            f"{_sign(p)}\n\n{FOOTER}\n")
    return _email(t, "follow_up", *_checked(p, subject, body))


def next_email(conn, recipient_id, today=None):
    """The first email if the office has not been contacted, otherwise a follow-up if one is due or
    allowed; refused (with the reason) otherwise."""
    t = _office(conn, recipient_id, today or date.today())
    if t["state"] == "not_contacted":
        return first_email(conn, recipient_id, today)
    return follow_up_email(conn, recipient_id, today)


def _email(t, kind, subject, body):
    if t["email_problem"]:
        raise OutreachLogError(f"{t['name']} {t['email_problem']} — a person adds an address and the page that "
                               f"publishes it with `matter.py outreach edit CASE {t['id']} --email ... "
                               "--source-url ...` (or call, using `outreach script`)")
    return {"kind": kind, "recipient_id": t["id"], "to": t["email"], "name": t["name"], "subject": subject,
            "body": body}


def call_script(conn, recipient_id, today=None, log_hint=True):
    """What to say when calling an office, and what to keep back until a conflict check. `log_hint`
    adds the `matter.py outreach log` line; the browser UI has its own form and leaves it off."""
    t = _office(conn, recipient_id, today or date.today())
    p = posture(conn)
    unsourced = "" if t["phone_source_url"] else " (check the number: no page on file publishes it)"
    text = (f"Calling {t['name']}" + (f" at {t['phone']}{unsourced}" if t["phone"] else "") + "\n\n"
            f"\"Hello, my name is {p['sender_name']}. I'm {p['role']} in a matter before the {p['court_phrase']}, "
            f"involving {p['issue_general']}. I'm calling to ask whether your office takes this kind of case or "
            f"offers consultations. I'm looking for {p['representation']}.{_deadline(p)} Could you tell me your "
            "intake process, and whether you need to run a conflict check first?\"\n\n"
            "Before a conflict check, keep to where the case stands. The parties' names are fine for a conflict "
            "check; the facts and your evidence wait until they say they can talk about it.\n")
    if log_hint:
        text += (f"\nAfterwards, log it: matter.py outreach log CASE {t['id']} --channel phone --outcome "
                 "<no_answer|left_message|call_back|needs_info|consult_offered|consult_scheduled|conflict_check|"
                 "referred_elsewhere|declined>\n")
    _checked(p, "", text)
    return {"kind": "call", "recipient_id": t["id"], "name": t["name"], "text": text}


def voicemail_script(conn, recipient_id, today=None, log_hint=True):
    """A short voicemail that leaves a call-back number twice. Needs callback_phone in the posture.
    `log_hint` as for call_script."""
    t = _office(conn, recipient_id, today or date.today())
    p = posture(conn)
    if not p.get("callback_phone"):
        raise OutreachLogError(f"a voicemail needs your call-back number: {POSTURE_HINT} --callback-phone '...'")
    text = (f"\"Hello, this is {p['sender_name']}. I'm {p['role']} in a matter before the {p['court_phrase']}, "
            f"involving {p['issue_general']}, and I'm looking for {p['representation']}.{_deadline(p)} "
            f"Please call me back at {p['callback_phone']}. Again, that's {p['sender_name']}, "
            f"{p['callback_phone']}. Thank you.\"\n")
    if log_hint:
        text += f"\nAfterwards, log it: matter.py outreach log CASE {t['id']} --channel voicemail --outcome left_message\n"
    _checked(p, "", text)
    return {"kind": "voicemail", "recipient_id": t["id"], "name": t["name"], "text": text}
