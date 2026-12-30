"""Efforts to obtain counsel: the outreach log as a dated list a person can attach to a motion.

Courts deciding whether to appoint counsel often weigh how hard the movant tried to find a lawyer.
This turns the attempt log into (1) one line per office with its result, (2) every attempt you made in
date order and (3) every reply or contact from an office: date, office, method, outcome category, and
how it is known (found in your Sent folder, a reply in your mailbox, logged by you, or logged by an
assistant). Only contacts you made count as attempts, and an office counts as one you contacted or
tried to contact only when you made one; offices that only wrote in are counted apart. `declaration=True` adds an unsigned declaration shell under 28 U.S.C. § 1746 for the person
to check, edit and sign. It is refused while a reply found in the mailbox waits for review, because
what that reply says could make a statement in it untrue.

An office's result comes from its own active attempts up to the "as of" date: never from a batch
simulation, or from another office that shares its intake page. An office is never said not to have
answered when a reply from it is on record without an active attempt: one the mail check found (unless
it looked automatic) that was dismissed, or whose attempt was withdrawn, or one recorded with
`outreach respond` on a batch that was really sent.

Left out by construction, because they could hurt the person or say more than the list needs: notes,
message text, an office's stated reasons or view of the case, addresses and phone numbers, withdrawn
attempts, RFC 0002 `nosend` simulations and drafts that were never sent (neither is an attempt).
Read-only: it never writes the store. No network access.
"""
import csv
import io
import re
from datetime import date

from . import outreach_log as ol

KNOWN = {"mail_sent": "in your Sent folder", "mail_reply": "reply in your mailbox", "person": "logged by you",
         "agent": "logged by an assistant"}
OUTCOME = {"no_answer": "No answer", "left_message": "Left a message", "awaiting_reply": "Sent",
           "call_back": "Asked to call back", "needs_info": "Asked for more information",
           "consult_offered": "Offered a consultation", "consult_scheduled": "Consultation scheduled",
           "conflict_check": "Conflict check", "referred_elsewhere": "Referred elsewhere", "declined": "Declined",
           "retained": "Agreed to represent", "opted_out": "Asked not to be contacted"}
# An office's standing: the state, or for your_move the answer that made it your move.
RESULT = {"waiting": "No reply yet", "call_back": "Asked to call back", "needs_info": "Asked for more information",
          "consult_offered": "Offered a consultation", "consult_scheduled": "Consultation scheduled",
          "conflict_check": "Conflict check pending", "no_response": "No response",
          "no_response_after_follow_up": "No response after follow-up", "unreviewed": "Reply waiting for your review",
          "replied": "Replied; not recorded as an answer",
          "referred_elsewhere": "Referred elsewhere", "declined": "Declined", "opted_out": "Asked not to be contacted",
          "retained": "Agreed to represent"}
# The same standings as the declaration says them, after a number: (one office, several offices).
SWORN = (("declined", "declined", "declined"),
         ("opted_out", "asked me not to contact them again", "asked me not to contact them again"),
         ("no_response_after_follow_up", "did not respond after a follow-up", "did not respond after a follow-up"),
         ("no_response", "did not respond", "did not respond"),
         ("referred_elsewhere", "referred me elsewhere", "referred me elsewhere"),
         ("call_back", "asked me to call or write back", "asked me to call or write back"),
         ("needs_info", "asked for more information", "asked for more information"),
         ("consult_offered", "offered a consultation", "offered a consultation"),
         ("consult_scheduled", "scheduled a consultation", "scheduled a consultation"),
         ("conflict_check", "was running a conflict check", "were running a conflict check"),
         ("replied", "sent a reply that I have not recorded as an answer",
          "sent replies that I have not recorded as answers"),
         ("waiting", "has not yet given an answer", "have not yet given an answer"),
         ("retained", "agreed to represent me", "agreed to represent me"))
NOTICE = ("Prepared from this case's outreach log. Each attempt is listed with how it is known. Notes, message "
          "text and offices' reasons are not included. Check every row before you rely on it.")


def _method(a):
    label = ol.CHANNEL_LABELS[a["channel"]]
    return f"{label} from them" if a["direction"] == "in" else label


def _who(t):
    return f"{t['name']} ({t['org']})" if t.get("org") and t["org"].lower() not in t["name"].lower() else t["name"]


def _known(a):
    if a["source"] == "agent" and "directed-by:" in a["created_by"]:
        return "logged by an assistant at your direction"
    return KNOWN[a["source"]]


def _standing(acts, conf, today):
    """The office's key in RESULT, from its own attempts alone."""
    state = ol._state(acts, None, conf, today)[0]
    if state == "your_move":
        return ol._last_answer(acts)[0]["outcome"]
    if state == "no_response" and ol._follow_ups(acts):
        return "no_response_after_follow_up"
    return state


def _unreviewed(conn):
    """Replies the mail check found that nobody has confirmed or dismissed, by office."""
    out = {}
    if ol._has(conn, "outreach_mail_items"):
        for rid, on in conn.execute("SELECT recipient_id, message_on FROM outreach_mail_items WHERE kind='reply' AND "
                                    "review='pending' ORDER BY message_on, created_at").fetchall():
            out.setdefault(rid, []).append(on or "")
    return out


def _replied(conn, recipient_id, today):
    """Whether a reply from this office is on record: any the mail check found that did not look
    automatic, whatever the review made of it, or one on a batch that was really sent."""
    if ol._has(conn, "outreach_mail_items") and conn.execute(
            "SELECT 1 FROM outreach_mail_items WHERE recipient_id=? AND kind='reply' AND "
            "COALESCE(suggested_outcome,'')<>'auto_reply' AND COALESCE(message_on,'')<=?",
            (recipient_id, today.isoformat())).fetchall():
        return True
    return ol.batch_reply(conn, recipient_id, today) is not None


def _batch_replies(conn):
    """Offices with a reply recorded through the batch flow, simulated batches included."""
    if not ol._has(conn, "outreach_batch_items"):
        return set()
    return {r[0] for r in conn.execute("SELECT recipient_id FROM outreach_batch_items WHERE response_state<>'none'")}


def collect(conn, today=None):
    """{"offices", "attempts", "replies", "counts", "unreviewed", "agreed"}, as of `today`. "attempts"
    are the contacts you made and "replies" the ones offices made. "counts" has the offices you
    contacted, your attempts, the offices only they contacted ("wrote_in") and the contacted offices by
    standing. "unreviewed" (mailbox replies waiting for review) and "agreed" (any active attempt says a
    lawyer agreed) look at the whole log, whatever `today` is; "later" says it has attempts after that.
    "batch_replies" names offices shown as silent though `outreach respond` recorded a reply."""
    today = ol._today(today)
    conf, waiting, everything = ol.settings(conn), _unreviewed(conn), ol.attempts(conn)
    batch, batch_replies, offices, attempts, replies = _batch_replies(conn), [], [], [], []
    for t in ol.board(conn, today=today):
        acts = t["attempts"]
        pending = [on for on in waiting.get(t["id"], []) if on <= today.isoformat()]
        if not acts and not pending:
            continue
        standing = _standing(acts, conf, today)
        if pending and standing in ("not_contacted", "waiting", "no_response", "no_response_after_follow_up"):
            standing = "unreviewed"
        elif standing in ("waiting", "no_response", "no_response_after_follow_up") and _replied(conn, t["id"], today):
            standing = "replied"
        if t["id"] in batch and standing in ("waiting", "no_response", "no_response_after_follow_up"):
            batch_replies.append(_who(t))
        offices.append({"office": _who(t), "first": min([a["occurred_on"] for a in acts[:1]] + pending),
                        "attempts": sum(a["direction"] == "out" for a in acts),
                        "from_them": sum(a["direction"] == "in" for a in acts) + len(pending), "standing": standing,
                        "result": RESULT[standing]})
        for a in acts:
            (attempts if a["direction"] == "out" else replies).append(
                {"date": a["occurred_on"], "office": _who(t), "method": _method(a), "outcome": OUTCOME[a["outcome"]],
                 "known": _known(a)})
        replies += [{"date": on, "office": _who(t), "method": "Email from them", "outcome": "Not reviewed yet",
                     "known": KNOWN["mail_reply"]} for on in pending]
    offices.sort(key=lambda o: (o["first"], o["office"]))
    for rows in (attempts, replies):
        rows.sort(key=lambda r: (r["date"], r["office"]))
    contacted = [o["standing"] for o in offices if o["attempts"]]
    counts = {"offices": len(contacted), "attempts": len(attempts), "wrote_in": len(offices) - len(contacted)}
    counts |= {k: contacted.count(k) for k in RESULT}
    return {"offices": offices, "attempts": attempts, "replies": replies, "counts": counts,
            "unreviewed": sum(len(v) for v in waiting.values()),
            "batch_replies": batch_replies,
            "agreed": any(a["outcome"] == "retained" for a in everything),
            "later": len(everything) > len(ol._until(everything, today)), "as_of": today.isoformat()}


def _md(text):
    """Text a person or a web page supplied, as plain text in Markdown: no markup, links or HTML."""
    return re.sub(r"([\\`*_\[\]<>~])", r"\\\1", " ".join(str(text).split()).replace("|", "/"))


OFFICES = ("attorney or legal organization", "attorneys or legal organizations")


def _n(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _contacted(c):
    return _n(c["offices"], *OFFICES)


def markdown(data, today):
    c = data["counts"]
    out = ["# Efforts to obtain counsel", "", f"As of {today.isoformat()}. {NOTICE}", ""]
    if data["unreviewed"]:
        out += [f"**{_n(data['unreviewed'], 'reply', 'replies')} found in your mailbox not reviewed yet.** Say what "
                "each one says (`matter.py outreach review`, or the browser) before you rely on this list.", ""]
    if not data["offices"]:
        return "\n".join(out + ["No contact attempts are logged.", ""])
    results = "".join(f" {label}: {c[k]}." for k, label in RESULT.items() if c[k])
    out += [f"{_contacted(c)} contacted or tried, with {_n(c['attempts'], 'attempt', 'attempts')} by you and "
            f"{len(data['replies'])} from them.{' Of those you contacted or tried:' if results else ''}{results}"]
    if c["wrote_in"]:
        out += ["", f"{_n(c['wrote_in'], 'more office', 'more offices')} contacted you, with no attempt of yours "
                    "logged (0 in the table)."]
    out += ["", "## By office", "", "| Office | First contact | By you | From them | Result |",
            "|---|---|---|---|---|"]
    out += [f"| {_md(o['office'])} | {o['first']} | {o['attempts']} | {o['from_them']} | {o['result']} |"
            for o in data["offices"]]
    for title, rows in (("Every attempt", data["attempts"]), ("Replies and contacts from them", data["replies"])):
        if rows:
            out += ["", f"## {title}", "", "| Date | Office | Method | Outcome | How it is known |",
                    "|---|---|---|---|---|"]
            out += [f"| {r['date']} | {_md(r['office'])} | {r['method']} | {r['outcome']} | {r['known']} |"
                    for r in rows]
    return "\n".join(out) + "\n"


def _cell(text):
    """A spreadsheet must not read an office name as a formula."""
    text = str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def to_csv(data):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["date", "office", "method", "outcome", "how_known"])
    for r in sorted(data["attempts"] + data["replies"], key=lambda r: (r["date"], r["office"])):
        w.writerow([_cell(r["date"]), _cell(r["office"]), r["method"], r["outcome"], r["known"]])
    return buf.getvalue()


def declaration(data, posture):
    """An unsigned declaration shell. Every statement in it comes from the counts above; the person
    checks and edits it before signing. Says no attorney has agreed only when none has."""
    c = data["counts"]
    name = _md(posture["sender_name"]) if posture.get("sender_name") else "[YOUR NAME]"
    role = _md(posture["role"]) if posture.get("role") else "[a party]"
    if not data["offices"]:
        return ""
    asof = f"as of {data['as_of']}, " if data["later"] else ""
    paras = [f"I am {role} in this case. I make this declaration from personal knowledge."]
    if data["attempts"]:
        first, last = data["attempts"][0]["date"], data["attempts"][-1]["date"]
        upto = f"as of {data['as_of']}" if data["later"] else "in all"
        paras.append(
            f"{f'On {first}' if first == last else f'Between {first} and {last}'}, I contacted or tried to contact "
            f"{_contacted(c)} ({_n(c['attempts'], 'attempt', 'attempts')} {upto}) to ask about representing me in this case. Each "
            "one is listed in the attached table, with the date, how I contacted them and the result.")
    else:
        paras.append("[CHECK: the log shows no attempt by you to contact an attorney. Log your attempts, or do not "
                     "use this declaration.]")
    parts = [_n(c[k], one, many) for k, one, many in SWORN if c[k]]
    if parts:
        joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        paras.append(f"Of those I contacted or tried to contact, {asof}{joined}.")
    if c["wrote_in"]:
        said = f"{asof}{_n(c['wrote_in'], *OFFICES)} contacted me."
        paras.append(f"In addition, {said}" if data["attempts"] else said[0].upper() + said[1:])
    if data["batch_replies"]:
        paras.append(f"[CHECK: `outreach respond` recorded a reply from {'; '.join(_md(o) for o in data['batch_replies'])}, "
                     "which this list does not count. If an office really answered, log that with `outreach log` and "
                     "make this again.]")
    if data["agreed"]:
        paras.append("[CHECK: the log shows an attorney who agreed to represent you. Describe that here, or "
                     "do not use this declaration.]")
    else:
        paras.append("As of the date below, no attorney has agreed to represent me.")
    out = ["UNSIGNED DRAFT — read every statement and change anything that is not exactly right before you sign.",
           "", f"DECLARATION OF {name.upper()} REGARDING EFFORTS TO OBTAIN COUNSEL", "", f"I, {name}, declare:", ""]
    out += [f"{i}. {p}" for i, p in enumerate(paras, 1)]
    out += ["", "I declare under penalty of perjury that the foregoing is true and correct. (28 U.S.C. § 1746)", "",
            "Executed on ________________ at ________________.", "", "______________________________", name, ""]
    return "\n".join(out)


def export(conn, fmt="md", with_declaration=False, today=None):
    """The export as text: fmt "md" (default) or "csv"; with_declaration adds the shell (md only), and
    is refused while a mailbox reply waits for review, and for a date that has not come yet."""
    fmt = ol._choice(fmt, ("md", "csv"), "format")
    today = today if isinstance(today, date) else date.today()
    if with_declaration and today > date.today():
        raise ol.OutreachLogError(f"{today.isoformat()} is in the future — a declaration can only say what has happened")
    data = collect(conn, today)
    if fmt == "csv":
        if with_declaration:
            raise ol.OutreachLogError("the declaration goes with the Markdown export (--format md)")
        return to_csv(data)
    if with_declaration and data["unreviewed"]:
        raise ol.OutreachLogError(f"{_n(data['unreviewed'], 'reply', 'replies')} found in your mailbox not reviewed "
                                  "yet — say what each one says (`matter.py outreach review`, or the browser), then "
                                  "make the declaration")
    text = markdown(data, today)
    if with_declaration and data["offices"]:
        text += "\n---\n\n" + declaration(data, ol.settings(conn)["posture"])
    return text
