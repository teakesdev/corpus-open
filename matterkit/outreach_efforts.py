"""Efforts to obtain counsel: the outreach log as a dated list a person can attach to a motion.

Courts deciding whether to appoint counsel often weigh how hard the movant tried to find a lawyer.
This turns the attempt log into (1) one line per office with its result and (2) every attempt in date
order: date, office, method, outcome category, and how it is known (found in your Sent folder, a
reply in your mailbox, logged by you, or logged by an assistant at your direction). `declaration=True`
adds an unsigned declaration shell under 28 U.S.C. § 1746 for the person to check, edit and sign.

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
RESULT = {"waiting": "No reply yet", "your_move": "Pending", "consult_scheduled": "Consultation scheduled",
          "conflict_check": "Conflict check pending", "no_response": "No response after follow-up",
          "referred_elsewhere": "Referred elsewhere", "declined": "Declined", "opted_out": "Declined",
          "retained": "Agreed to represent"}
NOTICE = ("Prepared from this case's outreach log. Each attempt is listed with how it is known. Notes, message "
          "text and offices' reasons are not included. Check every row before you rely on it.")


def _method(a):
    label = ol.CHANNEL_LABELS[a["channel"]]
    return f"{label} from them" if a["direction"] == "in" else label


def _who(t):
    return f"{t['name']} ({t['org']})" if t.get("org") and t["org"].lower() not in t["name"].lower() else t["name"]


def collect(conn, today=None):
    """{"offices": [...], "attempts": [...], "counts": {...}}: offices with at least one active attempt."""
    offices, rows = [], []
    for t in ol.board(conn, today=today):
        if not t["attempts"]:
            continue
        offices.append({"office": _who(t), "first": t["attempts"][0]["occurred_on"], "attempts": len(t["attempts"]),
                        "result": RESULT.get(t["state"], t["state_label"]), "state": t["state"]})
        for a in t["attempts"]:
            rows.append({"date": a["occurred_on"], "office": _who(t), "method": _method(a),
                         "outcome": OUTCOME[a["outcome"]], "known": KNOWN[a["source"]]})
    offices.sort(key=lambda o: (o["first"], o["office"]))
    rows.sort(key=lambda r: (r["date"], r["office"]))
    states = [o["state"] for o in offices]
    counts = {"offices": len(offices), "attempts": len(rows),
              "declined": sum(s in ("declined", "opted_out") for s in states),
              "no_response": states.count("no_response"), "referred": states.count("referred_elsewhere"),
              "retained": states.count("retained"),
              "pending": sum(s in ("waiting", "your_move", "consult_scheduled", "conflict_check") for s in states)}
    return {"offices": offices, "attempts": rows, "counts": counts}


def _md_cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def markdown(data, today):
    c = data["counts"]
    out = ["# Efforts to obtain counsel", "", f"As of {today.isoformat()}. {NOTICE}", ""]
    if not data["offices"]:
        return "\n".join(out + ["No contact attempts are logged.", ""])
    out += [f"{c['offices']} attorneys or legal organizations contacted, {c['attempts']} attempts in all. "
            f"Declined: {c['declined']}. No response after follow-up: {c['no_response']}. Referred elsewhere: "
            f"{c['referred']}. Still pending: {c['pending']}. Agreed to represent: {c['retained']}.", "",
            "## By office", "", "| Office | First contact | Attempts | Result |", "|---|---|---|---|"]
    out += [f"| {_md_cell(o['office'])} | {o['first']} | {o['attempts']} | {o['result']} |" for o in data["offices"]]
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
    """An unsigned declaration shell. Every statement in it comes from the counts above; the person
    checks and edits it before signing. Says no attorney has agreed only when none has."""
    c = data["counts"]
    name = posture.get("sender_name") or "[YOUR NAME]"
    role = posture.get("role") or "[a party]"
    if not data["offices"]:
        return ""
    first, last = data["attempts"][0]["date"], data["attempts"][-1]["date"]
    paras = [
        f"I am {role} in this case. I make this declaration from personal knowledge.",
        f"Between {first} and {last}, I contacted {c['offices']} attorneys or legal organizations "
        f"({c['attempts']} attempts in all) to ask about representing me in this case. Each one is listed in the "
        "attached table, with the date, how I contacted them and the result.",
    ]
    parts = [text for n, text in ((c["declined"], f"{c['declined']} declined"),
                                  (c["no_response"], f"{c['no_response']} did not respond after a follow-up"),
                                  (c["referred"], f"{c['referred']} referred me elsewhere"),
                                  (c["pending"], f"{c['pending']} {'has' if c['pending'] == 1 else 'have'} not yet "
                                                 "given an answer")) if n]
    if parts:
        joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        paras.append(f"Of those, {joined}.")
    if c["retained"]:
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
