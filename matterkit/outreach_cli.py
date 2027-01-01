"""`matter.py outreach ...`: the command line for counsel outreach.

The RFC 0002/0003 subcommands (seed-demo, draft, manifest, send, respond, ledger, import, shortlist,
candidates) keep every flag they had and still run matter.py's cmd_outreach. The attempt-log
subcommands (add, edit, log, withdraw, board, due, thread, script, posture, set) run here and call
outreach_log / outreach_compose, the same functions the MCP server and the web UI call.
"""
import os
import sys
from datetime import date

from . import outreach_compose as oc
from . import outreach_log as ol
from . import store

LEGACY = ("seed-demo", "draft", "manifest", "send", "respond", "ledger", "import", "shortlist", "candidates")


def _legacy_flags(c):
    c.add_argument("case_dir")
    c.add_argument("--sha")
    c.add_argument("--issuer", default=os.environ.get("USER", "human"))
    c.add_argument("--transport", default="nosend")
    c.add_argument("--recipient")
    c.add_argument("--state")
    c.add_argument("--note", default="")
    c.add_argument("--brief")
    c.add_argument("--court")
    c.add_argument("--role")
    c.add_argument("--case-type", dest="case_type")
    c.add_argument("--issue")
    c.add_argument("--deadline")
    c.add_argument("--deadline-label", dest="deadline_label")
    c.add_argument("--fee")
    c.add_argument("--representation")
    c.add_argument("--jurisdiction")


def _author_flags(c):
    c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who is making the entry: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")


def _as_of(c):
    c.add_argument("--as-of", dest="as_of", help="work out what is due as of this date (YYYY-MM-DD; default today)")


def register(sub, legacy_fn):
    """Add the `outreach` command and its subcommands to matter.py's parser."""
    p = sub.add_parser("outreach", help="Counsel outreach: offices to contact, every attempt, what is due next")
    commands = p.add_subparsers(dest="sub", required=True)
    legacy_help = {
        "seed-demo": "Load three SYNTHETIC example.org recipients (demo)",
        "draft": "Batch flow: draft inquiries to shortlisted recipients",
        "manifest": "Batch flow: print the exact approval manifest and its sha256",
        "send": "Batch flow: approve a manifest by sha (nosend: writes an outbox, never mails)",
        "respond": "Batch flow: record a reply state on the latest batch",
        "ledger": "Batch flow: recipients and batch items",
        "import": "Import source-backed candidates from a brief (RFC 0003)",
        "shortlist": "Mark a candidate as a research lead",
        "candidates": "List imported candidates and their flags",
    }
    for name in LEGACY:
        c = commands.add_parser(name, help=legacy_help[name])
        _legacy_flags(c)
        c.set_defaults(fn=legacy_fn)

    c = commands.add_parser("add", help="Add an office to track contact with")
    c.add_argument("case_dir")
    c.add_argument("--name", required=True, help="the lawyer's or office's name")
    c.add_argument("--org", help="firm or organization")
    c.add_argument("--email", help="their address (a person enters this; agents cannot). Drafting to it "
                                     "needs --source-url, the page that publishes it")
    c.add_argument("--phone", help="a phone number you have for them (a person enters this; agents cannot)")
    c.add_argument("--intake-url", dest="intake_url", help="their published intake or contact page (http...)")
    c.add_argument("--source-url", dest="source_url", help="the page about them that also publishes the address "
                                                           "or number you give (http...)")
    c.add_argument("--found-via", dest="found_via", help="how you found them when there is no page, "
                                                         "e.g. 'named by the bar referral line'")
    c.add_argument("--practice-area", dest="practice_area")
    c.add_argument("--jurisdiction")
    _author_flags(c)
    c.set_defaults(fn=cmd_add)

    c = commands.add_parser("edit", help="Add, correct or clear an office's email, phone or organization (a person's "
                                         "step; agents cannot)")
    c.add_argument("case_dir")
    c.add_argument("recipient_id", help="the or_... id from `outreach board`")
    c.add_argument("--email", help="the address you have for them ('' clears it)")
    c.add_argument("--phone", help="the number you have for them ('' clears it)")
    c.add_argument("--org", help="firm or organization ('' clears it)")
    c.add_argument("--source-url", dest="source_url", help="the page that publishes the address or number (http...); "
                                                           "alone, the page for what is already on file. A draft needs it")
    c.add_argument("--clear", action="append", default=[], choices=ol.CONTACT_FIELDS, help="remove one")
    _author_flags(c)
    c.set_defaults(fn=cmd_edit)

    c = commands.add_parser("log", help="Record one attempt to reach an office, or their answer")
    c.add_argument("case_dir")
    c.add_argument("recipient_id", help="the or_... id from `outreach board`")
    c.add_argument("--channel", required=True, choices=ol.CHANNELS)
    c.add_argument("--outcome", required=True, choices=ol.OUTCOMES)
    c.add_argument("--on", help="the date it happened (YYYY-MM-DD; default today)")
    c.add_argument("--inbound", action="store_true", help="they contacted you (default: you contacted them)")
    c.add_argument("--due", help="next date this office needs attention: the consultation date (required for "
                                 "consult_scheduled), a promised call-back, or your own next step")
    c.add_argument("--note", help="anything worth remembering (never exported to the court list)")
    _author_flags(c)
    c.set_defaults(fn=cmd_log)

    c = commands.add_parser("withdraw", help="Withdraw an attempt logged by mistake (it keeps its row)")
    c.add_argument("case_dir")
    c.add_argument("attempt_id", help="the oa_... id from `outreach thread`")
    c.add_argument("--reason", required=True)
    _author_flags(c)
    c.set_defaults(fn=cmd_withdraw)

    c = commands.add_parser("board", help="Every office being tracked and where it stands")
    c.add_argument("case_dir")
    _as_of(c)
    c.set_defaults(fn=cmd_board)

    c = commands.add_parser("due", help="What needs doing today or is overdue")
    c.add_argument("case_dir")
    _as_of(c)
    c.set_defaults(fn=cmd_due)

    c = commands.add_parser("thread", help="One office: details, every attempt, what is next")
    c.add_argument("case_dir")
    c.add_argument("recipient_id")
    c.add_argument("--withdrawn", action="store_true", help="also show withdrawn attempts")
    _as_of(c)
    c.set_defaults(fn=cmd_thread)

    c = commands.add_parser("script", help="Text for the next contact: an email, a call script or a voicemail")
    c.add_argument("case_dir")
    c.add_argument("recipient_id")
    c.add_argument("--kind", default="email", choices=("email", "call", "voicemail"),
                   help="email (default: the first inquiry or the follow-up that is due), call or voicemail")
    _as_of(c)
    c.set_defaults(fn=cmd_script)

    c = commands.add_parser("posture", help="Show or set where the case stands, for outreach messages")
    c.add_argument("case_dir")
    for flag, key, text in (("--court", "court", "the court, e.g. 'U.S. District Court for the District of Example'"),
                            ("--role", "role", "e.g. 'a self-represented plaintiff'"),
                            ("--case-type", "case_type", "e.g. 'a contract matter'"),
                            ("--issue", "issue_general", "the issue in general terms, no facts"),
                            ("--deadline", "deadline", "the next deadline (a date)"),
                            ("--deadline-label", "deadline_label", "what the deadline is"),
                            ("--fee", "fee", "fee arrangements you can consider"),
                            ("--representation", "representation", "the help you want"),
                            ("--jurisdiction", "jurisdiction", "state or district"),
                            ("--sender-name", "sender_name", "your name, to sign messages"),
                            ("--callback-phone", "callback_phone", "the number offices should call back")):
        c.add_argument(flag, dest=f"posture_{key}", help=text)
    c.add_argument("--clear", action="append", default=[], choices=ol.POSTURE_KEYS, help="clear one field")
    _author_flags(c)
    c.set_defaults(fn=cmd_posture)

    c = commands.add_parser("set", help="Show or change a setting: follow_up_days, max_follow_ups, watch_names, "
                                        "drafts_mailbox, sent_mailbox, inbox_mailbox")
    c.add_argument("case_dir")
    c.add_argument("key", nargs="?", choices=[k for k in ol.DEFAULTS if k not in ("posture", "mail_adapter")])
    c.add_argument("value", nargs="?")
    _author_flags(c)
    c.set_defaults(fn=cmd_set)

    c = commands.add_parser("email", help="Put the office's next email (first inquiry or follow-up) in your drafts. "
                                          "Never sends: you press send in your mail program")
    c.add_argument("case_dir")
    c.add_argument("recipient_id")
    c.add_argument("--retry", action="store_true", help="save again a draft whose first save never finished (look in "
                                                        "your Drafts folder first)")
    _as_of(c)
    _author_flags(c)
    c.set_defaults(fn=cmd_email)

    c = commands.add_parser("mail", help="Mail through himalaya: on, off, status, or check (find what you sent "
                                         "and replies from your offices)")
    c.add_argument("case_dir")
    c.add_argument("action", choices=("on", "off", "status", "check"))
    c.add_argument("--account", help="for `on`: the himalaya account to use (default: himalaya's default)")
    _author_flags(c)
    c.set_defaults(fn=cmd_mail)

    c = commands.add_parser("review", help="Replies the mail check found: list them, or confirm or dismiss one")
    c.add_argument("case_dir")
    c.add_argument("item_id", nargs="?", help="the om_... id from `outreach review CASE`")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--confirm", action="store_true", help="log it as their answer (outcome: the guess, or --outcome)")
    g.add_argument("--dismiss", action="store_true", help="not an answer worth logging (e.g. an automatic reply)")
    c.add_argument("--outcome", choices=[o for o in ol.OUTCOMES if o not in ol.NO_RESPONSE])
    c.add_argument("--due", help="with --confirm: the consultation date or a promised date (YYYY-MM-DD)")
    _author_flags(c)
    c.set_defaults(fn=cmd_review)

    c = commands.add_parser("efforts", help="Efforts to obtain counsel: every attempt as a dated list for a motion "
                                            "to appoint counsel (no notes, message text or reasons)")
    c.add_argument("case_dir")
    c.add_argument("--format", default="md", choices=("md", "csv"))
    c.add_argument("--declaration", action="store_true", help="add an unsigned declaration shell (28 U.S.C. § 1746)")
    c.add_argument("--out", help="write to this file instead of printing")
    c.add_argument("--force", action="store_true", help="with --out: replace an existing file")
    _as_of(c)
    c.set_defaults(fn=cmd_efforts)
    return p


# -- helpers --

def _by(args):
    try:
        return store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")


def _ro(args):
    try:
        return store.connect_readonly(args.case_dir)
    except FileNotFoundError as e:
        sys.exit(str(e))


def _rw(args):
    if not os.path.isfile(store.db_path(args.case_dir)):
        sys.exit(f"no matter store at {store.db_path(args.case_dir)} — run `matter.py init` first")
    return store.connect(args.case_dir)


def _today(args):
    if not getattr(args, "as_of", None):
        return date.today()
    try:
        return ol._date(args.as_of, "--as-of")
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")


def _who(t):
    return f"{t['name']} ({t['org']})" if t.get("org") and t["org"].lower() not in t["name"].lower() else t["name"]


def _last(t):
    a = t["last"]
    if not a:
        return "no attempts yet"
    return f"last {a['occurred_on']} {a['channel_label'].lower()}: {a['outcome_label'].lower()}"


def _next(t):
    if t["action"] and t["next_on"]:
        return f"{t['action']} — {'due ' if t['due'] else ''}{t['next_on']}"
    if t["next_on"]:
        return f"until {t['next_on']}"
    if t["action"]:
        return t["action"]
    return ""


def board_text(rows, today):
    if not rows:
        return "No offices tracked yet. Add one with `matter.py outreach add CASE --name ... --source-url ...`."
    groups = (("DUE", lambda t: t["due"]), ("OPEN", lambda t: not t["due"] and not t["closed"]
                                            and t["state"] != "not_contacted"),
              ("NOT CONTACTED", lambda t: not t["due"] and t["state"] == "not_contacted"),
              ("CLOSED", lambda t: t["closed"]))
    out = [f"Counsel outreach, as of {today.isoformat()}"]
    for title, keep in groups:
        part = [t for t in rows if keep(t)]
        if part:
            out += ["", title]
            for t in part:
                bits = [t["state_label"], _last(t)] + ([_next(t)] if _next(t) else [])
                out.append(f"  {t['id']}  {_who(t)}\n      " + " · ".join(bits))
    return "\n".join(out)


def due_text(items, today):
    if not items:
        return f"Nothing due as of {today.isoformat()}."
    out = [f"Due as of {today.isoformat()}:"]
    for d in items:
        late = f"  [{d['overdue_days']} day{'s' if d['overdue_days'] != 1 else ''} overdue]" if d["overdue_days"] else ""
        out.append(f"  {d['due_on']}  {d['name']} ({d['recipient_id']}): {d['action']}{late}")
    return "\n".join(out)


def thread_text(t, withdrawn=()):
    out = [f"{t['id']}  {_who(t)}", f"  state: {t['state_label']}" + (f" · next: {_next(t)}" if _next(t) else "")]
    for label, key in (("email", "email"), ("phone", "phone"), ("intake", "intake_url"), ("source", "source_url"),
                       ("found via", "found_via"), ("added by", "added_by")):
        if t.get(key):
            out.append(f"  {label}: {t[key]}")
    if t["flags"]:
        out.append(f"  flags: {', '.join(t['flags'])}")
    rows = sorted(list(t["attempts"]) + list(withdrawn), key=lambda a: (a["occurred_on"], a["created_at"]))
    out.append("")
    out.append("Attempts:" if rows else "No attempts yet.")
    for a in rows:
        arrow = "you →" if a["direction"] == "out" else "→ you"
        tail = f" (due {a['due_on']})" if a["due_on"] else ""
        mark = f"  [withdrawn: {a['withdrawn_reason']}]" if a["status"] == "withdrawn" else ""
        out.append(f"  {a['id']}  {a['occurred_on']}  {arrow} {a['channel_label']}: {a['outcome_label']}{tail}"
                   f"  ({a['source']}, {a['created_by']}){mark}")
        if a["note"] and a["status"] == "active":
            out.append("      " + a["note"].replace("\n", "\n      "))
    return "\n".join(out)


# -- commands --

def cmd_add(args):
    conn = _rw(args)
    try:
        r = ol.add_contact(conn, name=args.name, org=args.org, email=args.email, phone=args.phone,
                           intake_url=args.intake_url, source_url=args.source_url, found_via=args.found_via,
                           practice_area=args.practice_area, jurisdiction=args.jurisdiction, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    print(f"{r['id']}  {r['name']} added ({', '.join(r['flags'])})")


def cmd_edit(args):
    conn = _rw(args)
    try:
        t = ol.update_contact(conn, args.recipient_id, email=args.email, phone=args.phone, org=args.org,
                              source_url=args.source_url, clear=args.clear, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    print(f"{t['id']}  {_who(t)}")
    for k in ("email", "phone"):
        if t[k]:
            print(f"  {k}: {t[k]}" + (f" (from {t[k + '_source_url']})" if t[f"{k}_source_url"] else ""))
    if t["email"] and t["email_problem"]:
        print(f"note: an email can't be drafted to them yet: the office {t['email_problem']}")


def cmd_log(args):
    conn = _rw(args)
    try:
        a = ol.log_attempt(conn, args.recipient_id, channel=args.channel, outcome=args.outcome, occurred_on=args.on,
                           direction="in" if args.inbound else "out", due_on=args.due, note=args.note, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    print(f"{a['id']}  {a['occurred_on']} {a['channel_label']}: {a['outcome_label']}")
    if a["warning"]:
        print(f"warning: {a['warning']}")
    t = ol.thread(conn, args.recipient_id)
    print(f"now: {t['state_label']}" + (f" · next: {_next(t)}" if _next(t) else ""))


def cmd_withdraw(args):
    conn = _rw(args)
    try:
        a = ol.withdraw(conn, args.attempt_id, reason=args.reason, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    print(f"{a['id']} withdrawn by {a['withdrawn_by']}: {a['withdrawn_reason']}")


def cmd_board(args):
    conn, today = _ro(args), _today(args)
    print(board_text(ol.board(conn, today=today), today))


def cmd_due(args):
    conn, today = _ro(args), _today(args)
    print(due_text(ol.due(conn, today=today), today))


def cmd_thread(args):
    conn, today = _ro(args), _today(args)
    t = ol.thread(conn, args.recipient_id, today=today)
    if t is None:
        sys.exit(f"no office with id '{args.recipient_id}' in this case")
    gone = [a for a in ol.attempts(conn, args.recipient_id, include_withdrawn=True)
            if a["status"] == "withdrawn"] if args.withdrawn else []
    print(thread_text(t, gone))


def cmd_script(args):
    conn, today = _ro(args), _today(args)
    try:
        if args.kind == "email":
            m = oc.next_email(conn, args.recipient_id, today=today)
            print(f"To: {m['name']} <{m['to']}>\nSubject: {m['subject']}\n\n{m['body']}")
            print("(Text only: nothing was sent or saved. `outreach email` puts it in your mail drafts.)")
        else:
            s = (oc.call_script if args.kind == "call" else oc.voicemail_script)(conn, args.recipient_id, today=today)
            print(s["text"])
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")


def cmd_posture(args):
    changes = {k: getattr(args, f"posture_{k}") for k in ol.POSTURE_KEYS if getattr(args, f"posture_{k}", None)}
    if not changes and not args.clear:
        p = ol.settings(_ro(args))["posture"]
        if not p:
            print("No posture set. " + oc.POSTURE_HINT)
        for k in ol.POSTURE_KEYS:
            if p.get(k):
                print(f"{k}: {p[k]}")
        return
    conn = _rw(args)
    p = {k: v for k, v in ol.settings(conn)["posture"].items() if k not in args.clear} | changes
    try:
        oc.check_posture(changes)
        p = ol.set_setting(conn, "posture", p, by=_by(args))["posture"]
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    for k in ol.POSTURE_KEYS:
        if p.get(k):
            print(f"{k}: {p[k]}")


def cmd_set(args):
    if args.key is None:
        s = ol.settings(_ro(args))
        for k, v in s.items():
            if k != "posture":
                print(f"{k}: {'on' if v is True else 'off' if v is False else v}")
        return
    if args.value is None:
        sys.exit(f"give a value for {args.key}")
    conn = _rw(args)
    try:
        s = ol.set_setting(conn, args.key, args.value, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    v = s[args.key]
    print(f"{args.key}: {'on' if v is True else 'off' if v is False else v}")


def cmd_email(args):
    from . import outreach_mail as om
    conn, today = _rw(args), _today(args)
    try:
        r = om.save_draft(conn, args.case_dir, args.recipient_id, by=_by(args), today=today, retry=args.retry)
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    again = " (already saved earlier today; nothing new was saved)" if r["already"] else ""
    print(f"{'Follow-up' if r['kind'] == 'follow_up' else 'First inquiry'} to {r['to']}: {r['subject']}{again}")
    if r["adapter"] == "eml":
        print(f"Saved as {r['ref']}\nOpen it in your mail program (Apple Mail: Message > Send Again), check it, "
              "and send it yourself. Then log it with `outreach log`, or turn mail on so `outreach mail check` "
              "finds it in your Sent folder.")
    else:
        print(f"Saved in your drafts (himalaya message {r['ref']}). Open your mail program, check it and press "
              "send. Nothing was sent. `outreach mail CASE check` logs it once it is in your Sent folder.")


def cmd_mail(args):
    import getpass
    from . import consent
    from . import outreach_mail as om
    conn = _rw(args)
    try:
        if args.action == "status":
            st = om.mail_status(args.case_dir, conn)
            print(f"drafts go to: {'your mail drafts through himalaya' if st['adapter'] == 'himalaya' else '.eml files in the case'}")
            print(f"mail on for this case: {'yes' if st['granted'] else 'no'}"
                  + (f" (account: {st['account']})" if st["account"] else ""))
            print(f"himalaya installed: {'yes' if st['himalaya_installed'] else 'no'}")
            print(f"mailboxes: drafts={st['drafts_mailbox']} sent={st['sent_mailbox']} inbox={st['inbox_mailbox']}")
            return
        if args.action == "off":
            by = _by(args)
            om.mail_off(args.case_dir, conn, issuer=by)
            print("Mail is off for this case. Drafts go to .eml files in the case again; nothing reads your mail.")
            return
        if args.action == "on":
            by = args.author or getpass.getuser()
            if ol.is_agent(by):
                sys.exit("refused: turning mail on is a person's decision")
            print("With mail on, matter-kit uses himalaya to put drafts in your Drafts folder, and to search your "
                  "Sent folder and inbox only for messages to and from the offices in this case. It never sends "
                  "mail. Each call is logged, without its contents, in .matter/egress.jsonl.")
            consent.confirm_on_tty(f"Turn mail on for {os.path.abspath(args.case_dir)}"
                                   + (f" with himalaya account '{args.account}'" if args.account else "") + "?",
                                   word="yes")
            om.mail_on(args.case_dir, conn, account=args.account, issuer=by, via="tty")
            print("Mail is on. `outreach email CASE ID` saves drafts; `outreach mail CASE check` finds what you "
                  "sent and replies.")
            return
        r = om.check(conn, args.case_dir, by=_by(args))
    except (ol.OutreachLogError, consent.ConsentError) as e:
        sys.exit(f"refused: {e}")
    print(f"searched {r['searched']} time{'s' if r['searched'] != 1 else ''}: {r['sent_logged']} sent message"
          f"{'s' if r['sent_logged'] != 1 else ''} logged, {r['sent_linked']} matched to attempts you logged, "
          f"{r['replies']} new repl{'ies' if r['replies'] != 1 else 'y'} to review")
    for w in r["warnings"]:
        print(f"note: {w}")
    if r["replies"]:
        print("Review them: matter.py outreach review CASE")


def cmd_review(args):
    from . import outreach_mail as om
    if not args.item_id:
        items = om.findings(_ro(args))
        if not items:
            print("No replies waiting for review.")
        for it in items:
            text = (it["excerpt"] or "").strip().replace("\n", " ")
            print(f"{it['id']}  {it['message_on']}  from {it['address']} ({it['name']})\n"
                  f"    subject: {it['subject']}\n    guess: {it['suggested_outcome']}\n"
                  f"    {text[:300]}{'…' if len(text) > 300 else ''}")
        return
    if not (args.confirm or args.dismiss):
        sys.exit("say --confirm (log it as their answer) or --dismiss")
    conn = _rw(args)
    try:
        it = om.review(conn, args.item_id, "confirm" if args.confirm else "dismiss", outcome=args.outcome,
                       due_on=args.due, by=_by(args))
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    print(f"{it['id']} {it['review']}" + (f": logged as {it['attempt_id']}" if it["attempt_id"] else ""))


def cmd_efforts(args):
    from . import outreach_efforts as oe
    conn, today = _ro(args), _today(args)
    try:
        text = oe.export(conn, args.format, args.declaration, today=today)
    except ol.OutreachLogError as e:
        sys.exit(f"refused: {e}")
    if not args.out:
        sys.stdout.write(text)
        return
    try:
        with open(args.out, "w" if args.force else "x", encoding="utf-8", newline="") as f:
            f.write(text)
    except FileExistsError:
        sys.exit(f"{args.out} already exists; pass --force to replace it")
    except OSError as e:
        sys.exit(f"refused: can't write {args.out}: {e.strerror or e}")
    print(f"wrote {os.path.abspath(args.out)} — check every row before you file it")
