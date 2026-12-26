"""Efforts to obtain counsel: the outreach log as a dated list a person can attach to a motion.

Courts deciding whether to appoint counsel often weigh how hard the movant tried to find a lawyer.
This turns the attempt log into (1) one line per office with its result and (2) every attempt in date
order: date, office, method, outcome category, and how it is known (found in your Sent folder, a
reply in your mailbox, logged by you, or logged by an assistant at your direction). `declaration=True`
adds an unsigned declaration shell under 28 U.S.C. § 1746 for the person to check, edit and sign.

An office's result comes from what the log says happened, not from where it stands on the board: its
last answer, or that none came. An offer is an answer; a follow-up is claimed only when one is
logged on a later day; an office that only ever contacted the person is not one they contacted; and
a logged agreement to represent is never left out, even when a decline came before or after it.

Left out by construction, because they could hurt the person or say more than the list needs: notes,
message text, an office's stated reasons or view of the case, addresses and phone numbers, withdrawn
attempts, RFC 0002 `nosend` simulations and drafts that were never sent (neither is an attempt).
Read-only: it never writes the store. No network access.
"""
import csv
import io
from datetime import date

from . import outreach_log as ol

KNOWN = {"mail_sent": "in your Sent folder", "mail_reply": "reply in your mailbox", "person": "logged by you",
         "agent": "logged by an assistant at your direction"}
OUTCOME = {"no_answer": "No answer", "left_message": "Left a message", "awaiting_reply": "Sent",
           "call_back": "Asked to call back", "needs_info": "Asked for more information",
           "consult_offered": "Offered a consultation", "consult_scheduled": "Consultation scheduled",
           "conflict_check": "Conflict check", "referred_elsewhere": "Referred elsewhere", "declined": "Declined",
           "retained": "Agreed to represent", "opted_out": "Asked not to be contacted"}
# result: (what the table says, what the declaration says after a count of 1, and of more)
RESULTS = {
    "declined": ("Declined", "declined", "declined"),
    "opted_out": ("Asked not to be contacted", "asked me not to contact them again", "asked me not to contact them again"),
    "no_response_after_follow_up": ("No response after follow-up", "did not respond after a follow-up",
                                    "did not respond after a follow-up"),
    "no_response": ("No response", "did not respond", "did not respond"),
    "referred_elsewhere": ("Referred elsewhere", "referred me elsewhere", "referred me elsewhere"),
    "consult_offered": ("Offered a consultation", "offered a consultation", "offered a consultation"),
    "consult_scheduled": ("Scheduled a consultation", "scheduled a consultation", "scheduled a consultation"),
    "conflict_check": ("Conflict check", "said it would check for conflicts", "said they would check for conflicts"),
    "needs_info": ("Asked for more information", "asked for more information", "asked for more information"),
    "call_back": ("Asked for a call or message back", "asked me to call or write back", "asked me to call or write back"),
    "waiting": ("No reply yet", "has not yet answered", "have not yet answered"),
    "retained": ("Agreed to represent", "agreed to represent me", "agreed to represent me"),
}
NOTICE = ("Prepared from this case's outreach log. Each attempt is listed with how it is known. Notes, message "
          "text and offices' reasons are not included. Check every row before you rely on it.")


def _method(a):
    label = ol.CHANNEL_LABELS[a["channel"]]
    return f"{label} from them" if a["direction"] == "in" else label


def _who(t):
    return f"{t['name']} ({t['org']})" if t.get("org") and t["org"].lower() not in t["name"].lower() else t["name"]


def _result(t):
    """A RESULTS key for an office with at least one active attempt."""
    if t["state"] == "retained":
        return "retained"
    answers = [a["outcome"] for a in t["attempts"] if a["outcome"] not in ol.NO_RESPONSE]
    if answers:
        return answers[-1]
    if t["state"] in ol.SUPPRESSING:  # a reply recorded in the RFC 0002 batch flow, not in this log
        return t["state"]
    if t["state"] != "no_response":
        return "waiting"
    days = {a["occurred_on"] for a in t["attempts"]}
    return "no_response_after_follow_up" if len(days) > 1 else "no_response"


def collect(conn, today=None):
    """{"offices": [...], "attempts": [...], "counts": {...}}: offices with at least one active
    attempt. `counts`: "offices" and "attempts" in all; "contacted" offices the person contacted, by
    "contacts" attempts of theirs; "results" of those offices; "inbound_only" offices that only
    contacted them; "agreed" offices with any logged agreement to represent."""
    offices, rows = [], []
    for t in ol.board(conn, today=today):
        if not t["attempts"]:
            continue
        mine = [a for a in t["attempts"] if a["direction"] == "out"]
        offices.append({"office": _who(t), "first": t["attempts"][0]["occurred_on"], "contacts": len(mine),
                        "from_them": len(t["attempts"]) - len(mine), "result": _result(t), "state": t["state"],
                        "agreed": any(a["outcome"] == "retained" for a in t["attempts"])})
        for a in t["attempts"]:
            rows.append({"date": a["occurred_on"], "office": _who(t), "method": _method(a), "direction": a["direction"],
                         "outcome": OUTCOME[a["outcome"]], "known": KNOWN[a["source"]]})
    offices.sort(key=lambda o: (o["first"], o["office"]))
    rows.sort(key=lambda r: (r["date"], r["office"]))
    contacted = [o for o in offices if o["contacts"]]
    counts = {"offices": len(offices), "attempts": len(rows), "contacted": len(contacted),
              "contacts": sum(o["contacts"] for o in offices), "from_them": sum(o["from_them"] for o in offices),
              "inbound_only": len(offices) - len(contacted), "agreed": sum(o["agreed"] for o in offices),
              "results": {k: n for k in RESULTS if (n := sum(o["result"] == k for o in contacted))}}
    return {"offices": offices, "attempts": rows, "counts": counts}


def _offices(n):
    return f"{n} attorney or legal organization" if n == 1 else f"{n} attorneys or legal organizations"


def _md_cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def markdown(data, today):
    c = data["counts"]
    out = ["# Efforts to obtain counsel", "", f"As of {today.isoformat()}. {NOTICE}", ""]
    if not data["offices"]:
        return "\n".join(out + ["No contact attempts are logged.", ""])
    total = (f"{_offices(c['contacted'])} contacted or tried, with {c['contacts']} contact"
             f"{'' if c['contacts'] == 1 else 's'} by you and {c['from_them']} from them.")
    if c["inbound_only"]:
        total += f" {c['inbound_only']} of the offices below only contacted you."
    if c["results"]:
        total += " Of those you contacted: " + ", ".join(f"{RESULTS[k][0].lower()} {n}" for k, n in c["results"].items()) + "."
    out += [total, "", "## By office", "", "| Office | First contact | By you | From them | Result |", "|---|---|---|---|---|"]
    out += [f"| {_md_cell(o['office'])} | {o['first']} | {o['contacts']} | {o['from_them']} | {RESULTS[o['result']][0]} |"
            for o in data["offices"]]
    out += ["", "## Every attempt", "", "| Date | Office | Method | Outcome | How it is known |", "|---|---|---|---|---|"]
    out += [f"| {r['date']} | {_md_cell(r['office'])} | {r['method']} | {r['outcome']} | {r['known']} |"
            for r in data["attempts"]]
    return "\n".join(out) + "\n"


def _cell(text):
    """A spreadsheet must not read an office name as a formula."""
    text = str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def to_csv(data):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["date", "office", "method", "outcome", "how_known"])
    for r in data["attempts"]:
        w.writerow([_cell(r["date"]), _cell(r["office"]), r["method"], r["outcome"], r["known"]])
    return buf.getvalue()


def declaration(data, posture):
    """An unsigned declaration shell. Every statement in it comes from logged events (collect); the
    person checks and edits it before signing. Says no attorney has agreed only when no active entry
    says one did."""
    c = data["counts"]
    name = posture.get("sender_name") or "[YOUR NAME]"
    role = posture.get("role") or "[a party]"
    if not data["offices"]:
        return ""
    paras = [f"I am {role} in this case. I make this declaration from personal knowledge."]
    dates = [r["date"] for r in data["attempts"] if r["direction"] == "out"]
    if dates:
        when = f"On {dates[0]}" if dates[0] == dates[-1] else f"Between {dates[0]} and {dates[-1]}"
        paras.append(f"{when}, I contacted or tried to contact {_offices(c['contacted'])} ({c['contacts']} contact"
                     f"{'' if c['contacts'] == 1 else 's'} in all) to ask about representing me in this case. Each one is "
                     "listed in the attached table, with the date, how I contacted them and the result.")
        parts = [f"{n} {RESULTS[k][1 if n == 1 else 2]}" for k, n in c["results"].items() if k != "retained"]
        if parts:
            joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
            paras.append(f"Of those I contacted or tried to contact, {joined}.")
    else:
        paras.append("[CHECK: the log shows no contact you made, only offices that contacted you. Log your own "
                     "contacts first, or do not use this declaration.]")
    if c["inbound_only"]:
        more = "In addition, " if dates else ""
        paras.append(f"{more}{_offices(c['inbound_only'])} contacted me.")
    if c["agreed"]:
        paras.append("[CHECK: the log shows an attorney who agreed to represent you. Describe that here, with what "
                     "happened since, or do not use this declaration.]")
    else:
        paras.append("As of the date below, no attorney has agreed to represent me.")
    out = ["UNSIGNED DRAFT — read every statement and change anything that is not exactly right before you sign.",
           "", f"DECLARATION OF {name.upper()} REGARDING EFFORTS TO OBTAIN COUNSEL", "", f"I, {name}, declare:", ""]
    out += [f"{i}. {p}" for i, p in enumerate(paras, 1)]
    out += ["", "I declare under penalty of perjury that the foregoing is true and correct. (28 U.S.C. § 1746)", "",
            "Executed on ________________ at ________________.", "", "______________________________", name, ""]
    return "\n".join(out)


def export(conn, fmt="md", with_declaration=False, today=None):
    """The export as text: fmt "md" (default) or "csv"; with_declaration adds the shell (md only)."""
    fmt = ol._choice(fmt, ("md", "csv"), "format")
    today = today if isinstance(today, date) else date.today()
    data = collect(conn, today)
    if fmt == "csv":
        if with_declaration:
            raise ol.OutreachLogError("the declaration goes with the Markdown export (--format md)")
        return to_csv(data)
    text = markdown(data, today)
    if with_declaration and data["offices"]:
        text += "\n---\n\n" + declaration(data, ol.settings(conn)["posture"])
    return text
