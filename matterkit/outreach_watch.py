"""The lawyer-outreach lines in Deadline Watch's morning message.

`summary` reads the store (read-only, offline: it never runs the mail check and never writes) and
counts what needs doing: follow-ups and call-backs due, consultations today or tomorrow, replies the
mail check found that wait for review, and whether the next open deadline is close (21 days or less)
while no office has ever offered a consultation. Office names appear only when the case turns
`watch_names` on (`matter.py outreach set CASE watch_names on`), because the message may go to a chat
app. The deadline line rides along with other news only: it is standing state, not news.
"""
from datetime import date

from . import deadlines
from . import outreach_log as ol

DEADLINE_WINDOW = 21
HELP_IN_SIGHT = ol.CONSULT_OFFERED | {"retained"}  # logged at any time: the line says none was offered


def summary(conn, today, deadline_rows=()):
    """{"due", "overdue", "items", "consults", "replies", "deadline", "names"} or None when the case
    does not track outreach (or retained a lawyer and has nothing due)."""
    board = ol.board(conn, today=today)
    if not board:
        return None
    names = bool(ol.settings(conn)["watch_names"])
    due = [t for t in board if t["due"]]
    consults = [t for t in due if t["state"] == "consult_scheduled" and t["action"] in ("consultation today",
                                                                                        "consultation tomorrow")]
    others = [t for t in due if t not in consults and t["action"] != ol.REVIEW_REPLY]  # replies are counted below
    replies = 0
    if ol._has(conn, "outreach_mail_items"):
        replies = conn.execute("SELECT COUNT(*) FROM outreach_mail_items WHERE kind='reply' AND review='pending'"
                               ).fetchall()[0][0]
    help_in_sight = any(t["stage"] == "consultation" or any(a["outcome"] in HELP_IN_SIGHT for a in t["attempts"])
                        for t in board)
    deadline = None
    if not help_in_sight:
        upcoming = []
        for r in deadline_rows:
            d = deadlines.parse_date(r["due_date"])
            if d is not None and 0 <= (d - today).days <= DEADLINE_WINDOW:
                upcoming.append((d, r["label"]))
        if upcoming:
            d, label = min(upcoming)
            deadline = {"label": label, "due": d.isoformat(), "days": (d - today).days}
    if any(t["state"] == "retained" for t in board) and not due and not replies:
        return None
    return {"due": len(others), "overdue": sum(1 for t in others if t["overdue_days"]),
            "items": [{"name": t["name"], "action": t["action"], "due_on": t["next_on"]} for t in others] if names else [],
            "consults": [{"name": t["name"] if names else None, "action": t["action"]} for t in consults],
            "replies": replies, "deadline": deadline, "names": names}


def has_news(s):
    return bool(s and (s["due"] or s["consults"] or s["replies"]))


def lines(s):
    """The message lines for the summary, or [] when there is nothing to say."""
    if not s or not (has_news(s) or s["deadline"]):
        return []
    out = ["Lawyer outreach:"]
    if s["due"]:
        late = f" ({s['overdue']} overdue)" if s["overdue"] else ""
        out.append(f"- {s['due']} office{'s need' if s['due'] != 1 else ' needs'} a next step{late}: a follow-up, a "
                   "call-back or how a consultation went. See matter.py outreach due.")
        out += [f"  - {i['name']}: {i['action']} (due {i['due_on']})" for i in s["items"]]
    for c in s["consults"]:
        what = c["action"][0].upper() + c["action"][1:]
        out.append(f"- {what}" + (f" with {c['name']}." if c["name"] else "."))
    if s["replies"]:
        out.append(f"- {s['replies']} repl{'ies' if s['replies'] != 1 else 'y'} from offices to review: "
                   "matter.py outreach review.")
    if s["deadline"]:
        d = s["deadline"]
        when = {0: "today", 1: "tomorrow"}.get(d["days"], f"in {d['days']} days")
        out.append(f"- The next deadline ({d['label']}) is {when} and no lawyer has offered a consultation yet.")
    return out
