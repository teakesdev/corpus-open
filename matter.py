#!/usr/bin/env python3
"""matter.py — CLI for the matter-kit case store.

Usage:
  matter.py init <case-dir>   # on a terminal, asks for your CourtListener key if none is saved
  matter.py ingest <case-dir> [paths...] [--exclude SUBSTR]...
  matter.py verify <case-dir>
  matter.py watch <case-dir>   # the morning check: overdue, due in 0/1/3/7 days, changed files
  matter.py capture <case-dir> --url URL --out Media/captures/YYYY-MM-DD_host/page.html [--kind media|research]
  matter.py capture list <case-dir>
  matter.py status <case-dir>
  matter.py fact add <dir> --text T --status LABEL [--source rel@loc]...
                           [--author agent:MODEL [--directed-by PERSON]]
                           # in a subcase, a source may be parent:<rel_path>@loc (hash-checked, no copy)
                           [--date YYYY[-MM[-DD]] [--date-end ...] [--approx] [--inferred] [--event NAME]]
                           [--quote "exact words"]...   # each --quote goes with the --source in its position
                           # a text file is cited by line: --source Evidence/log.txt@L12-L14
  matter.py fact list <dir> [--status LABEL]
  matter.py fact date <dir> <a_ID> --date YYYY[-MM[-DD]] [--date-end ...] [--approx] [--inferred]
                           [--event NAME] | --event NAME (rename only) | --clear
  matter.py timeline <dir> [--from DATE] [--to DATE] [--label LABEL] [--doc rel_path] [--hypotheses]
                           [--conflicts] [--out FILE] [--no-pdftotext]
                           # dated facts in order; each source's quote is checked against the record now;
                           # facts sharing an --event whose dates don't overlap are listed as conflicts
  matter.py amend add <dir> --text T [--para "¶¶ 37, 172"] [--reason R] [--target complaint]
                            [--fact a_ID]... [--source rel@loc]...
                            [--author agent:MODEL [--directed-by PERSON]]
                            # queue a change for the next version of a pleading
  matter.py amend list <dir> [--status open|all|proposed|approved|incorporated|dropped] [--target T]
  matter.py amend set <dir> <am_id> --status proposed|approved|incorporated|dropped [--note N]
                            [--author agent:MODEL [--directed-by PERSON]]   # appends a history row
  matter.py witness add <dir> (--name N | --description D) [--role R] [--knowledge K] [--subjects S]
                              [--when W] [--stance friendly|adverse|neutral|unknown] [--supports "¶¶ 12-15"]
                              [--status S] [--fact a_ID]... [--source rel@loc]... [--lead L]... [--contact C]
                              [--author agent:MODEL [--directed-by PERSON]]
  matter.py witness list <dir> [--status open|all|unidentified|identified|located|contacted|interviewed|
                               declined|unavailable] [--stance S]   # never prints contact details
  matter.py witness show <dir> <w_id> [--contact]
  matter.py witness set <dir> <w_id> [--status S] [--name N] [...same fields as add] [--clear-contact]
                              [--note N] [--author agent:MODEL [--directed-by PERSON]]   # appends a history row
  matter.py witness export <dir> [--out FILE] [--include-unidentified] [--stance S]...
                              # initial-disclosure Markdown: names, roles, subjects; no contact details
  matter.py conduct add <dir> --date YYYY-MM-DD --by WHO --text T --bears-on RULE_OR_ORDER
                            --source rel@page --quote "exact words" [--source ... --quote ...]...
                            [--sanctions-basis B] [--asked A] [--fact a_ID]...
                            [--warned-by court|other-party --warned-on YYYY-MM-DD
                             --warning-source rel@page --warning-quote "exact words"]
                            [--repeat-of ce_ID]... [--raised-then yes|no|unknown] [--raised-how H]
                            [--delay-days N] [--expense 12.50 --expense-for WHAT
                             [--expense-source rel@page --expense-quote "exact words"]]
                            [--route rule-11|28-usc-1927|inherent-power|local-rule|other]...
                            [--inference NOTE]   # a person's reading; an agent cannot add one
                            [--author agent:MODEL [--directed-by PERSON]]
                            # log what was observed; refused unless every source's quote is in its document
  matter.py conduct list <dir> [--status active|all|observed|raised-with-counsel|raised-with-court|ruled-on|withdrawn]
                            [--by TEXT] [--route R] [--rule TEXT]   # oldest first; each quote checked now
  matter.py conduct set <dir> <ce_id> --status observed|raised-with-counsel|raised-with-court|ruled-on|withdrawn
                            [--court-action WHAT_THE_COURT_DID] [--note N]
                            [--author human:PERSON]   # a person only; appends a history row
  matter.py conduct export <dir> [--format md|csv] [--sort date|rule] [--status active|all|...]
                            [--with-inference] [--out FILE] [--no-pdftotext]
                            # a table with the line "Not a finding, and not a legal conclusion"; --out never overwrites
  matter.py deadline add <dir> --label L --due YYYY-MM-DD [--rule R] [--confidence hard|working-estimate]
                              [--verification verified-official|secondary-source|unverified]
                              [--owner ours|theirs|court]   # who must act by the date
                              [--author agent:MODEL [--directed-by PERSON]]
  matter.py deadline list <dir> [--all] [--owner ours|theirs|court]   # open dates in the past are marked OVERDUE
  matter.py deadline ics <dir> [--out FILE]   # open deadlines as a calendar file, reminders 7, 3 and 1 days before
  matter.py deadline update <dir> <deadline_id> --reason TEXT
                              [--state open|met|superseded|lapsed|vacated] [--due YYYY-MM-DD]
                              [--owner ours|theirs|court]
                              [--verification verified-official|secondary-source|unverified]
                              [--confidence hard|working-estimate] [--source rel@loc]...
                              [--author agent:MODEL [--directed-by PERSON]]   # appends an events row
  matter.py trigger add <dir> --label L --waits-on TEXT --days N [--rule R] [--owner ours|theirs|court]
                              [--author agent:MODEL [--directed-by PERSON]]   # a deadline with no date yet
  matter.py trigger fire <dir> <trigger_id> --on YYYY-MM-DD
                              --service mail|clerk|consented-other|email|ecf|hand|none
                              --source rel@loc... --reason TEXT [--dry-run] [--author ...]
                              # counts the days (Fed. R. Civ. P. 6(a), 6(d)) into a working-estimate deadline
  matter.py trigger list <dir> [--all] [--owner ours|theirs|court]
  matter.py trigger withdraw <dir> <trigger_id> --reason TEXT [--author ...]
  matter.py holiday add <dir> --on YYYY-MM-DD --name NAME --kind state|declared|closure --source rel@loc...
  matter.py holiday year <dir> --year YYYY --jurisdiction NAME --source rel@loc...
                              # every state holiday of that year is recorded; a count refuses other years
  matter.py holiday list <dir> --year YYYY
  matter.py subcase init <parent_dir> <slug> --title TITLE [--author agent:MODEL [--directed-by PERSON]]
                              # own matter at <parent>/Subcases/<slug>/; ingest/verify treat it as a boundary
  matter.py authority add <dir> "<citation>" [--via HOW]
  matter.py authority check <dir> <auth_id|"<citation>"> --source-url U [--artifact PATH] [--pin P]...
                            [--quote Q] [--note N] [--stale REASON] [--author agent:MODEL [--directed-by PERSON]]
  matter.py authority import <dir> <ledger.md> [--apply] [--author ...]
  matter.py packet <dir> [--layer 30s|3min|15min] [--out FILE]
  matter.py party add <dir> --name NAME --role agency --capacity custodian
  matter.py correspondence add|list|render|manifest|export|status <dir> ...
  matter.py brief check <dir> <draft.md|.txt|.docx|.pdf> [--mode brief|complaint] [--out REPORT.md] [--docket MAP.json] [--no-pdftotext]
                        [--offline]   # never writes the store; checks the draft's case cites on CourtListener
                        # (bare cites, at most one request; a saved answer first); --offline sends nothing
  matter.py privacy check <dir> <file-or-folder>... [--out REPORT.md] [--no-pdftotext]
                        # Fed. R. Civ. P. 5.2(a): full SSNs/tax ids, birth dates, minors' names, account numbers
                        # (advisory: phones, addresses). Masks every match; changes no file; no network.
  matter.py cite lookup <dir> <draft.md> [--dry-run] [--record] [--out REPORT.md] [--max-requests N] [--fresh]
                        [--caller ID] [--author agent:MODEL [--directed-by PERSON]]
                        # sends the draft's case cites, nothing else, to CourtListener; on by default
                        # unless a person turned it off; needs a CourtListener key
                        # By default every case searches case law and checks bare case cites on
                        # CourtListener (once a key is set) and bare statute and code cites on Corpus
                        # (corpuslaw.us); nothing else is sent. A person can turn each off for a case.
  matter.py courtlistener on|off|status <dir>   # on: search + case cite checks back on (asks you to type yes);
                                                # off: both, and both stay off until a person turns them on
  matter.py courtlistener key [--forget]        # save your free CourtListener key (outside every case folder)
  matter.py search <dir> "WORDS" [--limit N] [--court mssd,msnd] [--dockets] [--fresh] [--record-resolved]
                       # CourtListener case law (opinions); --court narrows to court ids. --dockets searches
                       # the docket entries courts filed (RECAP) instead: one result per entry, labelled a
                       # docket entry, never an opinion, never source-checked; needs the key; refuses
                       # --record-resolved. A saved answer is read back, nothing sent
  matter.py search <dir> "WORDS" --provider vaquill [--limit N] [--court US_FED_CA5] [--state MS]
                       [--date-from YYYY-MM-DD] [--date-to YYYY-MM-DD] [--fresh]
                       # Vaquill case law (PAID: 4 credits a search): off until you run `consent activate <dir>
                       # --scope vaquill` and type ACTIVATE; needs your key (`vaquill key`); 25 requests a day;
                       # one page, never retried; --court takes Vaquill ids; refuses what Vaquill rejects
                       # (OR, NOT, *, leading -, NEAR/n, w/n, /p, /s, over 50 words, over 3 quoted phrases)
                       # and SSN-, email- or phone-shaped words, before sending; shows credits charged;
                       # never offered to agents over MCP; a saved answer is read back, nothing sent
  matter.py vaquill key [--forget]               # save your Vaquill key (outside every case folder; VAQUILL_API_KEY wins)
  matter.py vaquill status [<dir>]               # whether a key is set and where from (never shown), and with a
                                                 # case folder whether Vaquill search is on and today's use
  matter.py city <dir> [CODE | --clear]          # the case's city (TX-AUSTIN): city code cites that name no
                                                # city ("Municipal Code § 12.03") are checked on Corpus
                                                # under it; with no CODE, shows it. Sends nothing.
  matter.py city --list [TEXT]                   # Corpus city codes (matching TEXT)
  matter.py consent decline <dir> --scope statute-lookup|cite-lookup|search|corpus-search|vaquill
                                                # turn one off for the case; it stays off
  matter.py consent propose|activate <dir> [--scope search|cite-lookup|statute-lookup|corpus-search|vaquill] [--caller ID]...
                                                # narrower grants; activate asks you to type ACTIVATE
  matter.py research log <dir> --source S --query Q --outcome found|nothing|blocked|not-online|paywalled|error
                       [--jurisdiction XX] [--court C] [--years 1990-2005] [--url U] [--note N] [--by NAME]
                       # a search you did anywhere (Google Scholar, a court's site, a law library); after a
                       # miss with --jurisdiction it says where else to look
  matter.py research list <dir> [--outcome O] [--jurisdiction XX] [--json]   # also the searches the kit sent
  matter.py research save <dir> "TITLE" --why REASON [--revisit YYYY-MM-DD] [--citation C] [--url U]
                       [--jurisdiction XX] [--by NAME]      # a case that may matter later (a lead, not good law)
  matter.py research leads <dir> [--status open|all|saved|revisited|dropped|used] [--json]
  matter.py research due <dir> [--as-of YYYY-MM-DD] [--json]   # leads whose revisit date has come
  matter.py research set <dir> LEAD_ID [--status S] [--revisit D] [--note N] [--by NAME]
  matter.py research where XX [--level supreme|appellate|trial|federal-appellate|federal-district|bankruptcy]
                       [--year 2003|1990-2005] [--court WORDS] [--limit N] [--json]
                       # where a state's (or DC's, or US federal) opinions can be read free; a dated survey
  matter.py docket suggest <dir>
  matter.py rules build <source.txt|.pdf> <out_dir> --id ID --version V --title T --cite-prefix P
                        [--current-as-of YYYY-MM-DD] [--start-at LINE] [--stop-at LINE] [--court C]
                        [--source-url U] [--anchor-prefix A] [--heading-regex RE] [--review-after-days N]
  matter.py rules attach <dir> <pack_dir> [--replace] [--author agent:MODEL [--directed-by PERSON]]
  matter.py rules list|stale <dir> [--today YYYY-MM-DD]
  matter.py rules checked <dir> <pack_id> --on DATE --found none|amended --source REL[@LOC] [--source …]
                         [--next-review DATE]   # record a check of the court's website
  matter.py issue add <dir> --label LABEL --element TEXT [--element TEXT ...]
  matter.py issue link|unlink <dir> <issue_id> <element_number> <fact_id>
  matter.py issue map <dir> [issue_id] [--gaps]
  matter.py rules check "<federal cite>"   # local Corpus index, no case folder required
  matter.py rules show <dir> "<cite>|<anchor>" [--pack ID]   # exit 2: a bare "Rule 15" lists candidates
  matter.py ui <workspace> [--operator NAME] [--port N] [--no-open]
                              # browser UI on 127.0.0.1 only; <workspace> holds case folders (or is one)
"""
import argparse
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from matterkit import amendments, cases, conduct, ingest as ing, packet as pk, store  # noqa: E402

FOLDERS = cases.FOLDERS  # cmd_subcase hands these to subcase.init


def cmd_init(args):
    d = args.case_dir
    n = cases.init(d)
    print(f"initialized {d} (.matter/matter.db, {n} documents registered)")
    # A person at a terminal is told what is on and asked for the key, once (design 2026-11-09 §2).
    # Scripts, tests and pipes are asked nothing. Search and cite checking are on either way.
    if sys.stdin.isatty() and sys.stdout.isatty():
        import getpass
        from matterkit import caselaw

        def ask_key():
            try:
                return getpass.getpass("key: ")
            except (EOFError, KeyboardInterrupt):
                return ""
        caselaw.first_run(ask_key=ask_key)


def cmd_ingest(args):
    conn = store.connect(args.case_dir)
    paths = args.paths or [args.case_dir]
    added, skipped, excluded = ing.ingest_paths(conn, args.case_dir, paths, exclude=args.exclude)
    print(f"ingested: +{added} new, {skipped} already registered, {excluded} excluded")


def cmd_verify(args):
    abs_matter = os.path.abspath(args.case_dir)
    print(f"root={abs_matter}")
    if not os.path.isdir(abs_matter):
        print(f"error: case_dir is not a directory: {args.case_dir}", file=sys.stderr)
        sys.exit(1)
    conn = store.connect(args.case_dir)
    ok, bad, missing, failures = ing.verify_integrity(conn, args.case_dir)
    print(f"integrity: {ok} ok · {bad} changed · {missing} missing")
    for kind, path in failures:
        print(f"  ⚠ {kind}: {path}")
    if bad or missing:
        sys.exit(1)


def cmd_status(args):
    conn = store.connect(args.case_dir)
    print(pk.status_report(conn, args.case_dir))


def cmd_issue(args):
    from matterkit import issues
    if not os.path.isfile(store.db_path(args.case_dir)):
        sys.exit("Open an existing case folder.")
    try:
        if args.sub == "map":
            conn = store.connect_readonly(args.case_dir)
            print(issues.render(issues.map_(conn, args.issue_id), args.gaps))
            return
        conn = store.connect_existing(args.case_dir)
        by = store.attribution(args.author, args.directed_by)
        if args.sub == "add":
            key = issues.add(conn, args.label, args.element, by)
        else:
            key = args.issue_id
            issues.link(conn, key, args.element, args.fact_id, by, remove=args.sub == "unlink")
        print(issues.render(issues.map_(conn, key)))
    except ValueError as e:
        sys.exit(f"refused: {e}")


def cmd_fact(args):
    from matterkit import facts, timeline
    conn = store.connect(args.case_dir)
    if args.sub == "add":
        from matterkit import subcase
        try:
            facts.normalize_status(args.status)
        except facts.FactError as e:
            sys.exit(str(e))
        try:
            by = store.attribution(args.author, args.directed_by)
        except ValueError as e:
            sys.exit(f"invalid attribution: {e}")
        if len(args.quote) > len(args.source):
            sys.exit("refused: each --quote goes with the --source in the same position; there are more quotes "
                     "than sources")
        try:  # parent: refs are re-hashed against the parent before anything is written
            r = facts.add(conn, args.case_dir, args.text, args.status, args.source, by, date=args.date,
                          date_end=args.date_end, approximate=args.approx, inferred=args.inferred,
                          quotes=args.quote, event=args.event)
        except (facts.FactError, subcase.SubcaseError) as e:
            sys.exit(f"refused: {e}")
        warn = "\n⚠ UNSUPPORTED — no recognized sources attached." if r["unsupported"] else ""
        bad = f"\n⚠ unrecognized source refs: {r['unrecognized']}" if r["unrecognized"] else ""
        when = f"\n  dated {_dated(r['date'])}" if r["date"] else ""
        print(f"{r['id']} [{r['status']}] by {r['created_by']}{warn}{bad}{when}"
              + "".join(f"\n  ↳ {note}" for note in r["notes"]))
        if r["quotes"]:
            print(f"  {r['quotes']} quote(s) saved; `matter.py timeline {args.case_dir}` checks them against the record")
    elif args.sub == "date":
        if not args.fact_id:
            sys.exit("usage: matter.py fact date <dir> <a_ID> --date YYYY[-MM[-DD]] [--date-end ...] [--approx] "
                     "[--inferred] [--event NAME] | --event NAME | --clear")
        try:
            by = store.attribution(args.author, args.directed_by)
        except ValueError as e:
            sys.exit(f"invalid attribution: {e}")
        try:
            d = timeline.set_date(conn, args.fact_id, args.date, args.date_end, args.approx, args.inferred, by,
                                  clear=args.clear, event=args.event)
        except timeline.TimelineError as e:
            sys.exit(f"refused: {e}")
        print(f"{args.fact_id}: date cleared" if d is None else f"{args.fact_id}: dated {_dated(d)} by {by}")
    else:
        st = args.status.upper().replace("-", " ") if args.status else None
        for r in facts.list_(conn, st):
            s = "; ".join(x["rel_path"] + (f"@{x['locator']}" if x["locator"] else "")
                          for x in r["sources"]) or "**[UNSUPPORTED]**"
            when = f"\n                dated {_dated(r['date'])}" if r.get("date") else ""
            print(f"[{r['status']:15}] {r['text']}\n                ↳ {s}"
                  f"\n                by {r['created_by'] or 'unrecorded'}{when}")


def _dated(d):
    from matterkit import timeline
    return timeline.display_date(d) + (f" (event: {d['event']})" if d.get("event") else "")


def _amend_line(item):
    import textwrap
    head = f"{item['id']} [{item['status_label']}]"
    if item["paragraphs"]:
        head += f" {item['paragraphs']}"
    if item["target"] != amendments.DEFAULT_TARGET:
        head += f" (for: {item['target']})"
    lines = [head, textwrap.indent(item["text"], "  ")]
    if item["reason"]:
        lines.append(textwrap.indent("why: " + item["reason"], "  "))
    for f in item["links"]["facts"]:
        lines.append(f"  fact {f['id']} [{f['label']}]: {f['text']}")
    for d in item["links"]["documents"]:
        lines.append(f"  source: {d['rel_path']}" + (f"@{d['locator']}" if d["locator"] else ""))
    lines.append(f"  added by {item['created_by'] or 'unrecorded'}, {item['created_at']}")
    if len(item["history"]) > 1:
        last = item["history"][-1]
        note = f" — {last['note']}" if last["note"] else ""
        lines.append(f"  last change: {amendments.LABELS.get(last['to_status'], last['to_status'])} by "
                     f"{last['recorded_by']}, {last['created_at']}{note}")
    return "\n".join(lines)


def cmd_amend(args):
    if args.sub == "list":  # a read: never creates a store or its tables
        try:
            conn = store.connect_readonly(args.case_dir)
        except FileNotFoundError as e:
            sys.exit(str(e))
        try:
            items = amendments.list_(conn, args.status, args.target)
        except amendments.AmendmentError as e:
            sys.exit(f"refused: {e}")
        finally:
            conn.close()
        print("\n\n".join(_amend_line(i) for i in items) if items else "No changes queued.")
        return
    conn = store.connect(args.case_dir)
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    from matterkit import subcase
    try:
        if args.sub == "add":
            documents = [amendments.resolve_source(conn, ref) for ref in args.source]
            r = amendments.add(conn, args.text, args.para, args.reason, args.target, args.fact, documents, by,
                               matter_dir=args.case_dir)  # re-hashes a subcase's parent: references
            print(f"{r['id']} [{r['status_label']}] by {r['created_by']}")
        else:
            r = amendments.set_status(conn, args.item_id, args.status, args.note, by)
            print(f"{r['id']}: {amendments.LABELS[r['from_status']]} -> {r['status_label']} by {r['recorded_by']}")
    except (amendments.AmendmentError, subcase.SubcaseError) as e:
        sys.exit(f"refused: {e}")


def _witness_lines(w, contact=None):
    import textwrap
    from matterkit import witnesses as wi
    head = f"{w['id']} [{w['status_label']}] {w['display_name']}"
    if w["name"] and w["description"]:
        head += f" ({w['description']})" if "\n" not in w["description"] else ""
    lines = [head]
    for label, key in (("role", "role"), ("when", "when_text"), ("supports", "supports"),
                       ("subjects", "subjects")):
        if w[key]:
            lines.append(f"  {label}: {w[key]}")
    lines.append(f"  stance: {w['stance']}")
    if w["knowledge"]:
        lines.append(textwrap.indent("saw/heard: " + w["knowledge"], "  "))
    for lead in w["leads"]:
        lines.append(f"  lead: {lead['text']}")
    for f in w["links"]["facts"]:
        lines.append(f"  fact {f['id']} [{f['label']}]: {f['text']}")
    for d in w["links"]["documents"]:
        lines.append(f"  source: {d['rel_path']}" + (f"@{d['locator']}" if d["locator"] else ""))
    if contact is not None:
        lines.append(textwrap.indent("contact (local only): " + contact, "  "))
    elif w["has_contact"]:
        lines.append("  contact details on file (local only; `witness show --contact` prints them)")
    lines.append(f"  added by {w['created_by'] or 'unrecorded'}, {w['created_at']}")
    if len(w["history"]) > 1:
        last = w["history"][-1]
        moved = (f"{wi.LABELS.get(last['from_status'], last['from_status'])} -> "
                 f"{wi.LABELS.get(last['to_status'], last['to_status'])}"
                 if last["from_status"] != last["to_status"] else "updated")
        note = f" — {last['note']}" if last["note"] else ""
        lines.append(f"  last change: {moved} by {last['recorded_by']}, {last['created_at']}{note}")
    return "\n".join(lines)


def cmd_witness(args):
    from matterkit import subcase, witnesses as wi
    if args.sub in ("list", "show", "export"):  # reads: never create a store or its tables
        try:
            conn = store.connect_readonly(args.case_dir)
        except FileNotFoundError as e:
            sys.exit(str(e))
        try:
            if args.sub == "list":
                items = wi.list_(conn, args.status, args.stance)
                print("\n\n".join(_witness_lines(w) for w in items) if items else "No potential witnesses listed.")
            elif args.sub == "show":
                w = wi.get(conn, args.witness_id)
                if w is None:
                    sys.exit(f"refused: no witness with id '{args.witness_id}' in this case")
                print(_witness_lines(w, (wi.get_contact(conn, w["id"]) or "(none on file)") if args.contact else None))
                if len(w["history"]) > 1 or args.contact:
                    print("  history:")
                    for h in w["history"]:
                        what = ", ".join(c["field"] for c in h["changes"])
                        print(f"    {h['created_at']} {h['from_status'] or '—'} -> {h['to_status']}"
                              f"{' (' + what + ')' if what else ''} by {h['recorded_by']}"
                              f"{' — ' + h['note'] if h['note'] else ''}")
            else:
                title = os.path.basename(os.path.abspath(args.case_dir))
                md, warnings = wi.disclosure_markdown(conn, args.include_unidentified, args.stance or None, title)
                for w in warnings:
                    print(f"warning: {w}", file=sys.stderr)
                if args.out:
                    with open(args.out, "w", encoding="utf-8") as f:
                        f.write(md)
                    print(f"wrote {args.out} (no contact details, no internal notes)", file=sys.stderr)
                else:
                    sys.stdout.write(md)
        except wi.WitnessError as e:
            sys.exit(f"refused: {e}")
        finally:
            conn.close()
        return
    conn = store.connect(args.case_dir)
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    try:
        documents = [wi.resolve_source(conn, ref) for ref in args.source]
        if args.sub == "add":
            w = wi.add(conn, args.name, args.description, args.role, args.knowledge, args.subjects, args.when,
                       args.stance, args.supports, args.status, args.fact, documents, args.lead, args.contact, by,
                       matter_dir=args.case_dir)
            print(f"{w['id']} [{w['status_label']}] {w['display_name']} by {w['created_by']}")
        else:
            fields = {k: v for k, v in (("name", args.name), ("description", args.description), ("role", args.role),
                                        ("knowledge", args.knowledge), ("subjects", args.subjects),
                                        ("when_text", args.when), ("stance", args.stance),
                                        ("supports", args.supports)) if v is not None}
            contact = "" if args.clear_contact else (args.contact if args.contact is not None else wi._UNSET)
            w = wi.update(conn, args.witness_id, by, args.status, args.note, fields, args.fact, documents, args.lead,
                          contact, matter_dir=args.case_dir)
            last = w["history"][-1]
            print(f"{w['id']}: {wi.LABELS[last['from_status']]} -> {w['status_label']} "
                  f"({', '.join(c['field'] for c in last['changes']) or 'status only'}) by {last['recorded_by']}")
    except (wi.WitnessError, subcase.SubcaseError) as e:
        sys.exit(f"refused: {e}")


def _conduct_store(case_dir):
    """The read-write store of a case that already has one: the conduct log never starts a case."""
    try:
        return store.connect_existing(case_dir)
    except sqlite3.OperationalError:
        sys.exit(f"no matter store at {store.db_path(case_dir)}")


def _write_new(path, text):
    """Write `text` to a file that must not exist yet (not even as a dangling link)."""
    with open(path, "x", encoding="utf-8", newline="") as f:
        f.write(text)


def cmd_conduct(args):
    if args.sub in ("list", "export"):  # reads: never create a store or its tables
        try:
            conn = store.connect_readonly(args.case_dir)
        except FileNotFoundError as e:
            sys.exit(str(e))
        try:
            if args.sub == "list":
                sys.stdout.write(conduct.render_list(conduct.list_(conn, args.case_dir, args.status, args.by,
                                                                   args.route, args.rule)))
                return
            result = conduct.export(conn, args.case_dir, args.format, args.status, args.sort, args.with_inference,
                                    use_pdftotext=not args.no_pdftotext)
        except conduct.ConductError as e:
            sys.exit(f"refused: {e}")
        finally:
            conn.close()
        if not args.out:
            sys.stdout.write(result["text"])
            return
        out = os.path.abspath(args.out)
        summary = None
        if result["summary_text"] is not None:
            root, ext = os.path.splitext(out)
            summary = f"{root}.summary{ext}"
        for path in (out, summary):
            if path and os.path.lexists(path):
                sys.exit(f"refused: {path} already exists; this never replaces a file. Choose another --out or "
                         "move the old one")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        try:
            _write_new(out, result["text"])
            if summary:
                _write_new(summary, result["summary_text"])
        except FileExistsError as e:
            sys.exit(f"refused: {e.filename} already exists; this never replaces a file")
        n = result["count"]
        print(f"wrote {n} {'entry' if n == 1 else 'entries'} to {out}"
              + (f" and the summary to {summary}" if summary else ""))
        return
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    conn = _conduct_store(args.case_dir)
    from matterkit import subcase
    try:
        if args.sub == "add":
            r = conduct.add(
                conn, args.case_dir, date=args.date, by_whom=args.by, text=args.text, bears_on=args.bears_on,
                sources=conduct.sources_from_refs(conn, args.source, args.quote),
                sanctions_basis=args.sanctions_basis, asked=args.asked, facts=args.fact, warned_by=args.warned_by,
                warned_on=args.warned_on,
                warning_sources=conduct.sources_from_refs(conn, args.warning_source, args.warning_quote),
                repeat_of=args.repeat_of, raised_then=args.raised_then, raised_how=args.raised_how,
                delay_days=args.delay_days, expense=args.expense, expense_for=args.expense_for,
                expense_sources=conduct.sources_from_refs(conn, args.expense_source, args.expense_quote),
                routes=args.route, inference_note=args.inference, by=by, use_pdftotext=not args.no_pdftotext)
            sys.stdout.write(conduct.describe_add(r))  # re-hashes a subcase's parent: references
        else:
            r = conduct.set_status(conn, args.entry_id, args.status, court_action=args.court_action,
                                   note=args.note, by=by)
            print(f"{r['id']}: {conduct.LABELS[r['from_status']]} -> {r['status_label']} by {r['recorded_by']}")
    except (conduct.ConductError, subcase.SubcaseError) as e:
        sys.exit(f"refused: {e}")
    finally:
        conn.close()


def cmd_deadline(args):
    from matterkit import deadlines as dl
    if args.sub == "ics":  # read-only: never opens the store for writing
        from matterkit import calendar_export
        text, count = calendar_export.build(args.case_dir)
        if not args.out:
            sys.stdout.write(text)
            return
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print(f"wrote {count} deadline{'' if count == 1 else 's'} to {os.path.abspath(args.out)} "
              "(reminders 7, 3 and 1 days before; deadlines waiting on an event are left out)")
        return
    conn = store.connect(args.case_dir)
    if args.sub == "list":
        try:
            rows = dl.select(conn, include_closed=args.all, owner=args.owner)
        except dl.DeadlineError as e:
            sys.exit(f"refused: {e}")
        for r in rows:
            print(dl.list_line(r, show_state=args.all))
        from matterkit import triggers
        waiting = triggers.select(conn, owner=args.owner)
        if waiting:
            print("waiting on (no date until the event happens; matter.py trigger fire):")
            for r in waiting:
                print("  " + triggers.list_line(r))
        return
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    try:
        if args.sub == "add":
            if not args.label or not args.due:
                sys.exit("deadline add requires --label and --due")
            rule, note = args.rule, None
            if rule:  # a rule found in an attached rules pack is stored with its pack, version and anchor
                from matterkit import rules
                try:
                    rule, note = rules.rule_source(args.case_dir, rule)
                except rules.RulesError as e:
                    sys.exit(f"refused: {e}")
            dl.add(conn, args.label, args.due, by, rule=rule,
                   confidence=args.confidence or "working-estimate",
                   verification=args.verification or "unverified", owner=args.owner)
            print(f"deadline registered: {args.due} — {args.label}" + (f"\n  ↳ {note}" if note else ""))
        else:
            if not args.deadline_id:
                sys.exit("deadline update requires <deadline_id>")
            dl.update(conn, args.case_dir, args.deadline_id, args.reason, by, state=args.state,
                      verification=args.verification, confidence=args.confidence, due=args.due,
                      sources=args.source, owner=args.owner)
            print(f"deadline {args.deadline_id} updated by {by}; events row recorded")
    except dl.DeadlineError as e:
        sys.exit(f"refused: {e}")


def cmd_watch(args):
    from matterkit import watch
    text = watch.render(watch.report(args.case_dir))
    print(text or "Nothing to report: no open deadline is overdue or due in 0, 1, 3 or 7 days, and every "
                  "registered file matches its hash.")


def cmd_trigger(args):
    from matterkit import triggers
    conn = store.connect(args.case_dir)
    if args.sub == "list":
        for r in triggers.select(conn, include_closed=args.all, owner=args.owner):
            print(triggers.list_line(r))
        return
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    try:
        if args.sub == "add":
            rule, note = args.rule, None
            if rule:  # stored with its pack, version and anchor when an attached pack has it, as deadline add does
                from matterkit import rules
                try:
                    rule, note = rules.rule_source(args.case_dir, rule)
                except rules.RulesError as e:
                    sys.exit(f"refused: {e}")
            tid = triggers.add(conn, args.label, args.waits_on, args.days, by, rule=rule, owner=args.owner)
            print(f"trigger {tid} waiting: {args.label} — {args.days} days after {args.waits_on}"
                  + (f"\n  ↳ {note}" if note else ""))
            return
        if not args.trigger_id:
            sys.exit(f"trigger {args.sub} requires <trigger_id>")
        if args.sub == "withdraw":
            print(triggers.withdraw(conn, args.trigger_id, args.reason, by))
            return
        did, due, steps = triggers.fire(conn, args.case_dir, args.trigger_id, args.on, args.service, args.source,
                                        args.reason, by, dry_run=args.dry_run)
        for step in steps:
            print(f"  {step}")
        if did is None:
            print(f"dry run: the last day would be {due.isoformat()}; nothing was written")
        else:
            print(f"deadline {did} registered: {due.isoformat()} (working-estimate/unverified: computed, not "
                  "checked; check the count, then deadline update --verification)")
    except triggers.TriggerError as e:
        sys.exit(f"refused: {e}")


def cmd_holiday(args):
    from matterkit import triggers
    conn = store.connect(args.case_dir)
    try:
        if args.sub == "list":
            if args.year is None:
                sys.exit("holiday list requires --year")
            print("\n".join(triggers.holiday_lines(conn, args.year)))
            return
        try:
            by = store.attribution(args.author, args.directed_by)
        except ValueError as e:
            sys.exit(f"invalid attribution: {e}")
        if args.sub == "add":
            print(triggers.holiday_add(conn, args.case_dir, args.on, args.name, args.kind, args.source, by))
        else:
            print(triggers.holiday_year(conn, args.case_dir, args.year, args.jurisdiction, args.source, by))
    except triggers.TriggerError as e:
        sys.exit(f"refused: {e}")


def cmd_subcase(args):
    """subcase init <parent_dir> <slug> --title T — a matter of its own at <parent>/Subcases/<slug>/."""
    from matterkit import subcase
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    try:
        path = subcase.init(args.parent_dir, args.slug, args.title, by, FOLDERS)
    except subcase.SubcaseError as e:
        sys.exit(f"refused: {e}")
    print(f"subcase created: {path}\n  own store .matter/matter.db; matter.json names the parent; "
          f"cite parent documents there as parent:<rel_path>@<locator>")


def cmd_party(args):
    if not os.path.isdir(args.case_dir):
        sys.exit(f"error: case_dir is not a directory: {args.case_dir}")
    conn = store.connect(args.case_dir)
    if args.sub == "list":
        print(json.dumps([dict(r) for r in conn.execute("SELECT * FROM parties ORDER BY name")], indent=2))
        return
    if not args.name or not args.name.strip() or not args.role:
        sys.exit("party add requires --name and --role")
    pid = store.new_id("p_")
    with conn:
        conn.execute("INSERT INTO parties (id,name,role,capacity) VALUES (?,?,?,?)",
                     (pid, args.name.strip(), args.role, args.capacity))
    print(pid)


def cmd_correspondence(args):
    from matterkit import correspondence as co
    if not os.path.isdir(args.case_dir):
        sys.exit(f"error: case_dir is not a directory: {args.case_dir}")
    with store.connect(args.case_dir) as conn:
        try:
            if args.sub == "add":
                print(co.create_notice(conn, args.case_dir, kind=args.kind, addressee=args.addressee,
                                       address=args.address, exhibit=args.exhibit,
                                       assertion_ids=args.assertion, confirm_due=args.confirm_due))
            elif args.sub == "list":
                print(co.ledger(conn))
            elif args.sub == "render":
                print(co.render_packet(conn, args.case_dir, args.notice))
            elif args.sub == "manifest":
                print(json.dumps(co.build_manifest(conn, args.case_dir, args.notice), indent=2, ensure_ascii=False))
            elif args.sub == "export":
                print(json.dumps(co.export_packet(conn, args.case_dir, args.notice), indent=2))
            elif args.sub == "status":
                status = co.transition(conn, args.case_dir, args.notice, args.state,
                                       issuer=args.issuer, expected_sha=args.sha, receipt=args.receipt)
                print(f"{args.notice} → {status}; transport=nosend (operator action recorded; nothing sent)")
        except (ValueError, OSError) as e:
            sys.exit(f"refused: {e}")


def cmd_authority(args):
    """authority add|check|import. The legacy form `authority <dir> <citation>` still means add."""
    if args.sub_or_dir in ("add", "check", "import"):
        sub, rest = args.sub_or_dir, args.rest
    else:
        sub, rest = "add", [args.sub_or_dir, *args.rest]
    if len(rest) != 2:
        sys.exit(f"usage: matter.py authority {sub} <dir> " + ("<ledger.md>" if sub == "import" else '"<citation>"'))
    case_dir, target = rest
    try:
        by = store.attribution(args.author, args.directed_by)
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    from matterkit import authority, briefcheck
    try:
        rules = briefcheck.rule_prefixes(briefcheck.load_docket(case_dir)[0])
    except ValueError as e:
        sys.exit(f"refused: {e}")
    conn = store.connect_readonly(case_dir) if sub == "import" and not args.apply else store.connect(case_dir)
    if sub == "add":
        from matterkit.store import new_id
        conn.execute("INSERT INTO authorities (id,citation,status,checked_via,note) VALUES (?,?,?,?,?)",
                     (new_id("auth_"), target, "unverified", args.via, f"added by {by}"))
        conn.commit()
        print(f"authority logged (unverified): {target} by {by} — record what you opened with: matter.py authority check")
        return
    if sub == "check":
        try:
            aid, status = authority.check(conn, case_dir, target, source_url=args.source_url, artifact=args.artifact,
                                          pins=args.pin, quote=args.quote, note=args.note, stale=args.stale,
                                          by=by, use_pdftotext=not args.no_pdftotext, rules=rules)
        except (ValueError, citations_error()) as e:
            sys.exit(f"refused: {e}")
        print(f"authority {aid} → [{status}] pins={args.pin or []} by {by}")
        return
    planned, skipped = authority.import_ledger(conn, case_dir, target, apply=args.apply, by=by, rules=rules)
    print(("APPLIED" if args.apply else "DRY RUN — nothing written; re-run with --apply") +
          f": {len(planned)} to add, {len(skipped)} skipped")
    for r in planned:
        pins = f" pins={r['pins']}" if r["pins"] else (" pins unconfirmed" if r["pins_unconfirmed"] else "")
        print(f"  + [{r['status']}] {r['citation']}{pins}  ← {r['ledger_status'] or '—'}")
    for r in skipped:
        print(f"  = {r['citation']}  ({r['reason']})")


def citations_error():
    from matterkit.citations import StageOrderError
    return StageOrderError


def cmd_timeline(args):
    from matterkit import timeline
    conn = store.connect(args.case_dir)
    try:
        data = timeline.build(conn, args.case_dir, since=getattr(args, "from"), until=args.to,
                              use_pdftotext=not args.no_pdftotext, label=args.label, doc=args.doc,
                              hypotheses=args.hypotheses)
    except timeline.TimelineError as e:
        sys.exit(f"refused: {e}")
    text = timeline.render(data, conflicts_only=args.conflicts)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w") as f:
            f.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)


def cmd_packet(args):
    conn = store.connect(args.case_dir)
    text = pk.packet(conn, args.case_dir, layer=args.layer)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w") as f:
            f.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)


def draft_path(case_dir, path):
    """A relative draft path names a file in the case folder, as the README shows. One the case
    folder lacks but the current directory has is read from there; an absolute path is used as is."""
    if os.path.isabs(path):
        return path
    in_case = os.path.join(case_dir, path)
    return path if not os.path.exists(in_case) and os.path.exists(path) else in_case


def existing_draft(case_dir, path):
    """draft_path, refusing with a message (not a traceback) when there is no such file."""
    resolved = draft_path(case_dir, path)
    if not os.path.isfile(resolved):
        sys.exit(f"no such draft: {path} (looked in {case_dir} and the current directory)")
    return resolved


def cmd_brief(args):
    """brief check: tie every cite, quotation and factual sentence in a draft to the store, and check
    the draft's case cites on CourtListener (bare cites only; --offline sends nothing). Never writes the
    store. Exit 1 = blocking findings, 2 = items a human must check, 0 = all tied."""
    from matterkit import briefcheck
    cites = briefcheck.CiteCheck(caller_id=os.environ.get("USER", "human"), offline=args.offline)
    try:
        report = briefcheck.check(args.case_dir, draft_path(args.case_dir, args.draft), use_pdftotext=not args.no_pdftotext,
                                  docket_path=args.docket, mode=args.mode, cites=cites)
    except (ValueError, FileNotFoundError) as e:
        sys.exit(f"brief check refused: {e}")
    text = report.render()
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{report.summary()}\nwrote {args.out}")
    else:
        print(text)
    sys.exit(report.exit_code)


def cmd_formbook(args):
    """formbook export: run brief check on a Markdown draft and, if nothing blocks, write the Markdown file
    formbook's template for that court reads (front matter from a caption file, the body cleaned for the
    template). formbook caption: write a caption file to fill in. Renders nothing; copies no formbook file."""
    from matterkit import briefcheck, formbook, store
    if not os.path.isdir(args.case_dir):
        sys.exit(f"no such case folder: {args.case_dir}")
    try:
        template = formbook.template_for(args.court, args.doc)
    except formbook.ExportRefused as e:
        sys.exit(f"formbook {args.sub} refused: {e}")
    if args.sub == "caption":
        out = args.out or os.path.join(args.case_dir, "Drafts", "formbook", "caption.json")
        if os.path.exists(out) and not args.force:
            sys.exit(f"{out} already exists; pass --force to replace it")
        try:
            conn = store.connect_readonly(args.case_dir)
        except FileNotFoundError:
            sys.exit(f"{args.case_dir} has no matter store; run `matter.py init {args.case_dir}` first")
        try:
            data = formbook.caption_skeleton(conn, template)
        finally:
            conn.close()
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        print(f"wrote {out}\nFill in every field (set \"pro_se\": false and add bar_no and firm if a lawyer signs), "
              f"then: matter.py formbook export {args.case_dir} <draft.md> --caption {out}")
        return
    if not args.draft:
        sys.exit("formbook export needs a draft: matter.py formbook export <case_dir> <draft.md> --caption <file>")
    draft = existing_draft(args.case_dir, args.draft)
    caption = args.caption or os.path.join(args.case_dir, "Drafts", "formbook", "caption.json")
    stem = os.path.splitext(os.path.basename(draft))[0]
    out = args.out or os.path.join(args.case_dir, "Drafts", "formbook", f"{stem}.{template.alias}-{template.doctype}.md")
    if os.path.exists(out) and not args.force:
        sys.exit(f"{out} already exists; pass --force to replace it")
    cites = briefcheck.CiteCheck(caller_id=os.environ.get("USER", "human"), offline=args.offline)
    try:
        result = formbook.export(args.case_dir, draft, template.alias, template.doctype, caption, mode=args.mode,
                                 use_pdftotext=not args.no_pdftotext, cites=cites)
    except formbook.ExportRefused as e:
        sys.exit(f"formbook export refused: {e}")
    except (ValueError, FileNotFoundError) as e:
        sys.exit(f"formbook export refused: brief check could not run: {e}")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(result.text)
    print(f"wrote {out}")
    print(result.brief_summary.splitlines()[0])
    for n in result.notes:
        print(f"  - {n}")
    print(f"Render it in your formbook checkout ({formbook.FORMBOOK_URL}):\n  {result.render_command(out)}")
    print(formbook.CREDIT)


def cmd_privacy(args):
    """privacy check: list what Fed. R. Civ. P. 5.2(a) restricts in drafts or filings (and, as advisory, phone
    numbers and street addresses), every match masked. Reads the files once; writes none of them, sends
    nothing. Exit 1 = something restricted, 2 = advisory items or files not (fully) scanned, 0 = nothing found."""
    from matterkit import privacy
    if not os.path.isdir(args.case_dir):
        sys.exit(f"no such case folder: {args.case_dir}")
    targets = [draft_path(args.case_dir, p) for p in args.paths]
    if args.out:
        out = os.path.abspath(args.out)
        for t in targets:
            t = os.path.abspath(t)
            if out == t or (os.path.isdir(t) and out.startswith(t.rstrip(os.sep) + os.sep)):
                sys.exit("privacy check refused: --out would write inside what is being checked; "
                         "name a report file somewhere else")
    report = privacy.check(targets, case_dir=args.case_dir, use_pdftotext=not args.no_pdftotext)
    text = report.render()
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{report.summary()}\nwrote {args.out}")
    else:
        print(text)
    sys.exit(report.exit_code)


def cmd_rules(args):
    """rules build|attach|checked|list|show|stale: a court's rules as Markdown with anchors, attached to a matter.
    show exits 1 when nothing is found and 2 when a bare cite has candidates; stale exits 1 when a pack
    is past its review window (with no current recorded check) or undated."""
    from datetime import date
    from matterkit import federal_rules, rules
    if args.sub == "check":
        try:
            match = federal_rules.lookup(args.cite)
        except ValueError as e:
            sys.exit(str(e))
        print(match.render())
        sys.exit(0 if match.matched else 1)
    today = None
    if getattr(args, "today", None):
        try:
            today = date.fromisoformat(args.today)
        except ValueError:
            sys.exit(f"--today must be YYYY-MM-DD (got {args.today!r})")
    try:
        if args.sub == "build":
            m = rules.build_pack(args.source, args.out_dir, pack_id=args.pack_id, version=args.version,
                                 title=args.title, cite_prefix=args.cite_prefix, court=args.court,
                                 anchor_prefix=args.anchor_prefix, current_as_of=args.current_as_of,
                                 source_url=args.source_url, start_at=args.start_at, stop_at=args.stop_at,
                                 heading_re=args.heading_regex, review_after_days=args.review_after_days,
                                 use_pdftotext=not args.no_pdftotext, marker_style=args.markers, unit=args.unit)
            print(f"built {m['id']}@{m['version']} in {args.out_dir}: {m['rules']} rules, {m['anchors']} anchors; "
                  f"{m['words']['body']} words identical to the source text")
            for kind, items in (("note", m["notes"]), ("⚠", m["warnings"])):
                for item in items[:10]:
                    print(f"  {kind} {item}")
                if len(items) > 10:
                    print(f"  {kind} … {len(items) - 10} more in {os.path.join(args.out_dir, 'manifest.json')}")
            return
        if not os.path.isdir(args.case_dir):
            sys.exit(f"error: case_dir is not a directory: {args.case_dir}")
        if args.sub == "attach":
            try:
                by = store.attribution(args.author, args.directed_by)
            except ValueError as e:
                sys.exit(f"invalid attribution: {e}")
            print(rules.attach(args.case_dir, args.pack_dir, by, replace=args.replace)[1])
        elif args.sub == "checked":
            try:
                by = store.attribution(args.author, args.directed_by)
            except ValueError as e:
                sys.exit(f"invalid attribution: {e}")
            print(rules.record_check(args.case_dir, args.pack_id, args.on, args.found, args.source, by,
                                     next_review=args.next_review, today=today)[1])
        elif args.sub == "list":
            print(rules.list_text(args.case_dir, today))
        else:
            code, text = (rules.show(args.case_dir, args.cite, args.pack, today) if args.sub == "show"
                          else rules.stale_report(args.case_dir, today))
            print(text)
            sys.exit(code)
    except rules.RulesError as e:
        sys.exit(f"refused: {e}")


def cmd_docket(args):
    """docket suggest: docket numbers derived from registered filenames, as docket.json JSON."""
    from matterkit import briefcheck
    print(json.dumps(briefcheck.suggest_docket(store.connect_readonly(args.case_dir)), indent=2))


CAPTURE_USAGE = ("usage: matter capture <case-dir> --url URL --out REL_PATH [--kind media|research]\n"
                 "       matter capture list <case-dir>")


def cmd_capture(args):
    """capture <case-dir> --url URL --out REL_PATH | capture list <case-dir>

    --out is matter-relative (joined to the matter root, never cwd). The fetcher —
    the only network code — is imported for a capture, never for `list`.
    """
    from matterkit import capture as cap
    target = args.target
    listing = target[0] == "list" and len(target) == 2
    if not listing and (len(target) != 1 or not args.url or not args.out):
        sys.exit(CAPTURE_USAGE)
    case_dir = target[-1]
    if not os.path.isdir(case_dir):
        # never let a typo'd path become a fresh store that a fetch then lands in
        sys.exit(f"error: case_dir is not a directory: {case_dir}")
    if listing:
        print(cap.render_list(store.connect(case_dir)))
        return
    from matterkit.adapters.capture_fetch import make_fetch
    try:
        res = cap.capture_url(store.connect(case_dir), case_dir, args.url, args.out,
                              fetch=make_fetch(case_dir), kind=args.kind)
    except (cap.CaptureError, OSError) as e:
        sys.exit(f"refused: {e}")
    if res["unchanged"]:
        print(f"unchanged: {args.url} returned bytes already registered as {res['rel_path']}\n"
              f"  sha256={res['sha256']} retrieved_at={res['retrieved_at']}\n"
              f"  retrieval recorded; no file written at {args.out}")
    else:
        print(f"captured {args.url}\n  → {res['rel_path']}\n"
              f"  sha256={res['sha256']} retrieved_at={res['retrieved_at']}")
        if res["extract"]:
            print(f"  derived text: {res['extract']} (cite the source, not the extract)")
        if res.get("extract_error"):
            print(f"  ⚠ derived text NOT written ({res['extract_error']}); the capture itself is registered")
    print(f"next, from a cwd that is neither the matter nor the kit: "
          f"matter.py verify {os.path.abspath(case_dir)}   # MISSING/CHANGED is a blocker")


def cmd_cite(args):
    """cite extract|list — local citation extraction (RFC 0001 §2.2/§2.3).

    Offsets are meaningful against the exact decoded text parsed; its sha256
    is stored per row (`text_sha256`). The document (container) sha256 is
    recorded separately and never used to define offsets.
    """
    if args.status is not None and args.sub != "list":
        sys.exit(f"--status applies to cite list, not cite {args.sub}")
    if args.sub == "lookup":
        return cmd_cite_lookup(args)
    lookup_only = [flag for flag, value in (
        ("--dry-run", args.dry_run), ("--record", args.record), ("--out", args.out),
        ("--max-requests", args.max_requests), ("--caller", args.caller), ("--author", args.author),
        ("--directed-by", args.directed_by), ("--fresh", args.fresh)) if value is not None and value is not False]  # 0 is given too
    if lookup_only:
        sys.exit(f"{', '.join(lookup_only)} applies to cite lookup, not cite {args.sub}")
    conn = store.connect(args.case_dir)
    from matterkit import citations
    if args.sub == "extract":
        args.path = existing_draft(args.case_dir, args.path)
        with open(args.path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        import hashlib
        doc_sha = hashlib.sha256(raw).hexdigest()
        rows = citations.extract_citations(text, document_sha256=doc_sha)
        n = citations.record_extractions(conn, rows)
        ok = sum(1 for r in rows if r["status"] == "extracted")
        print(f"extracted {ok}/{n} citation(s) from {args.path} "
              f"(text sha256 {rows[0]['text_sha256'][:12]}…)" if rows
              else f"0 citations found in {args.path}")
        for r in rows:
            mark = "✓" if r["status"] == "extracted" else "✗ unparsed"
            print(f"  {mark} [{r['char_start']}:{r['char_end']}] {r['raw_fragment']!r}")
    else:
        q, params = "SELECT * FROM citation_extractions", ()
        if args.status:
            q, params = q + " WHERE status=?", (args.status,)
        for r in conn.execute(q + " ORDER BY created_at, char_start", params):
            print(f"[{r['status']:17}] {r['raw_fragment']!r} "
                  f"@ {r['char_start']}:{r['char_end']} "
                  f"(text {r['text_sha256'][:12]}, parser {r['parser']})")


def cmd_cite_lookup(args):
    """cite lookup: send a draft's case cites, and nothing else, to CourtListener's citation lookup.
    Exit 1 = a cite to check by hand (not found, name differs, unknown reporter), 2 = ambiguous, not
    looked up, or a found cite --record could not write (several store rows answer to it, or the write
    failed), 0 = every case cite found (or the draft has
    none). --dry-run prints the exact payload and sends nothing."""
    from matterkit import citelookup
    if not args.path:
        sys.exit("usage: matter.py cite lookup <dir> <draft.md> [--dry-run] [--record] [--out REPORT.md]")
    if args.path.lower().endswith((".docx", ".pdf", ".doc")):
        sys.exit("cite lookup reads Markdown or plain text; use the .md copy of the draft")
    args.path = existing_draft(args.case_dir, args.path)
    max_requests = 3 if args.max_requests is None else args.max_requests
    try:
        by = store.attribution(args.author or os.environ.get("MATTER_AUTHOR"),
                               args.directed_by or os.environ.get("MATTER_DIRECTED_BY"))
    except ValueError as e:
        sys.exit(f"invalid attribution: {e}")
    if max_requests < 1:
        sys.exit("--max-requests must be at least 1")
    with open(args.path, "rb") as f:
        raw = f.read()
    if b"\0" in raw:  # a Word, OpenDocument or other binary file, whatever its name
        sys.exit("cite lookup reads Markdown or plain text, and this file has binary content; "
                 "use the .md copy of the draft")
    cites = citelookup.draft_cites(raw.decode("utf-8", "replace"))
    payloads = citelookup.payloads(cites)
    if args.dry_run:
        _write_or_print(citelookup.render_dry_run(args.path, payloads), args.out, "dry run: nothing sent")
        return
    if not os.path.isdir(os.path.join(args.case_dir, ".matter")):
        sys.exit(f"refused: {args.case_dir} is not a matter (no .matter/)")
    from matterkit import caselaw
    from matterkit.consent import ConsentError
    try:
        report = caselaw.check_draft(args.case_dir, args.path, raw, args.caller or os.environ.get("USER", "human"),
                                     max_requests=max_requests, fresh=args.fresh, limit_name="--max-requests")
    except (ConsentError, ValueError) as e:
        sys.exit(f"refused: {e}")
    code = report.exit_code
    if args.record:
        report.recorded = citelookup.record(store.connect(args.case_dir), report.results, by)
        unwritten = sum(action.startswith("not written") for _, action in report.recorded)
        if unwritten:
            print(f"{unwritten} found cite(s) could not be recorded; the report says why", file=sys.stderr)
            code = code or 2  # a cite to check by hand (1) still comes first
    if report.stopped:
        print(f"lookup stopped early: {report.stopped}", file=sys.stderr)
    _write_or_print(report.render(), args.out, report.summary())
    sys.exit(code)


def _write_or_print(text, out, summary):
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{summary}\nwrote {out}")
    else:
        print(text)


def _extract_snapshot(path, expected):
    """Hash and extract one private copy. DOCX readers need a seekable file."""
    import hashlib
    import tempfile
    from matterkit import extract, ingest

    suffix = os.path.splitext(path)[1].lower()
    if suffix not in (".pdf", ".txt", ".md", ".docx"):
        if expected is not None and ingest.sha256_file(path) != expected:
            raise ValueError("source changed since registration. Check it with matter.py verify.")
        return None, extract.extract_text(path)
    with tempfile.TemporaryDirectory() as folder:
        snapshot = os.path.join(folder, "source" + suffix)
        digest = hashlib.sha256()
        with open(path, "rb") as src, open(snapshot, "wb") as dst:
            for chunk in iter(lambda: src.read(1 << 20), b""):
                digest.update(chunk)
                dst.write(chunk)
        sha = digest.hexdigest()
        if expected is not None and sha != expected:
            raise ValueError("source changed since registration. Check it with matter.py verify.")
        return sha, extract.extract_text(snapshot)


def cmd_pages(args):
    """Index physical PDF pages, text files and structural DOCX blocks."""
    import sqlite3
    from matterkit import extract, ingest
    conn = store.connect(args.case_dir)
    files = {r["rel_path"]: r["sha256"] for r in conn.execute("SELECT rel_path, sha256 FROM documents")
             if not r["rel_path"].startswith("parent:")}
    if args.path:
        candidate = ingest.resolve_in_matter(args.path, args.case_dir)
        if candidate is None or not os.path.isfile(candidate):
            raise SystemExit("Cannot index a missing file or a path outside the case folder.")
        rel = ingest.to_rel_path(candidate, args.case_dir)
        if rel not in files:
            print(f"{rel} is not registered. Any extracted text will be indexed by content hash only.", file=sys.stderr)
        files = {rel: files.get(rel)}
    total_ok = total_fail = refused = 0
    for rel, expected in files.items():
        path = ingest.resolve_document_path(args.case_dir, rel)
        try:
            if (not path or not os.path.isfile(path)
                    or not ingest.is_within_matter(os.path.realpath(path), os.path.realpath(args.case_dir))):
                raise ValueError("missing or outside the case folder. Check the case-relative path and registration.")
            sha, doc = _extract_snapshot(path, expected)
            if sha is not None:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if doc.locator_scheme == extract.LOCATOR_SCHEME_DOCX:
                        conn.execute("DELETE FROM document_blocks WHERE document_sha256=?", (sha,))
                        extract.record_blocks(conn, sha, doc)
                    elif doc.status != "extracted" and extract.cached_pdf_pages(conn, sha):
                        total_fail += 1
                        print(f"⚠ {rel}: {doc.reason} Kept existing verified page index.")
                        continue
                    else:
                        extract.record_pages(conn, sha, doc)
        except (ValueError, OSError, sqlite3.OperationalError) as exc:
            refused += 1
            print(f"Cannot index {rel}: {exc}", file=sys.stderr)
            continue
        if sha is None:
            total_fail += 1
            print(f"✗ {rel}: {doc.reason}")
            continue
        if doc.locator_scheme == extract.LOCATOR_SCHEME_DOCX:
            name = os.path.basename(path)
            if doc.status == "extracted":
                total_ok += len(doc.blocks)
                print(f"✓ {name}: {len(doc.blocks)} block(s) "
                      f"[{doc.locator_scheme}; DOCX carries no page numbers]")
                if doc.parts and doc.parts.skipped:
                    print(f"   · skipped by design: "
                          f"{', '.join(doc.parts.skipped)}")
                if doc.parts and doc.parts.unhandled:
                    print(f"   ⚠ not descended into: "
                          f"{', '.join(doc.parts.unhandled)}")
            else:
                total_fail += 1
                print(f"✗ {name}: extraction failed (0 block(s))")
                print(f"   ⚠ {doc.reason}")
            continue
        for pg in doc.pages:
            if pg.status == "extracted":
                total_ok += 1
            else:
                total_fail += 1
        n = len(doc.pages)
        mark = "✓" if doc.status == "extracted" else "✗"
        print(f"{mark} {os.path.basename(path)}: {n} page(s) "
              f"({total_ok} ok / {total_fail} failed so far)")
        for pg in doc.pages:
            if pg.status == "extraction-failed":
                print(f"   ⚠ page {pg.number}: {pg.reason}")
    print(f"located units: {total_ok} extracted · {total_fail} failed "
          f"· {refused} file(s) refused")
    if refused:
        raise SystemExit(1)


def cmd_auth_stage(args):
    """Stage-validated authority status change (RFC 0001 §2.2c)."""
    conn = store.connect(args.case_dir)
    from matterkit import citations
    try:
        citations.transition_authority(
            conn, args.authority_id, args.status,
            checked_via=args.via, check_evidence=args.evidence)
    except citations.StageOrderError as e:
        sys.exit(f"refused: {e}")
    row = conn.execute("SELECT status, checked_via, check_evidence FROM authorities WHERE id=?",
                       (args.authority_id,)).fetchone()
    print(f"authority {args.authority_id} → [{row['status']}] "
          f"via={row['checked_via']!r} evidence={'recorded' if row['check_evidence'] else '—'}")


def cmd_consent(args):
    """consent propose|activate|decline. --scope search: the R2 search adapter (query_text to the host);
    --scope cite-lookup: bare case cites to the citation-lookup URL, and nothing else;
    --scope statute-lookup: bare statute and code cites to corpuslaw.us, and nothing else;
    --scope corpus-search: query_text (free text) to corpuslaw.us.
    --scope vaquill: query_text to api.vaquill.ai (paid; 25 requests a day; never on by default, issuer only).
    search, cite-lookup and statute-lookup are on by default; decline turns a scope off for the case and
    it stays off until a person activates it (or, for search and cite-lookup, runs `courtlistener on`)."""
    import getpass
    from matterkit import caselaw, consent, vaquill
    scopes = dict(caselaw.SCOPES)
    scopes["statute-lookup"] = caselaw.STATUTE_SCOPE
    scopes["corpus-search"] = ("corpus-search", ["corpuslaw.us"], ["query_text"], 50)
    scopes["vaquill"] = vaquill.SCOPE
    provider, endpoints, payloads, budget = scopes[args.scope]
    if args.sub == "decline":
        if not os.path.isdir(os.path.join(args.case_dir, ".matter")):
            sys.exit(f"refused: {args.case_dir} is not a case folder (no .matter/)")
        caselaw.decline(args.case_dir, provider, args.issuer or getpass.getuser(), "cli")
        print(f"{args.scope} is off for this case and stays off, whatever the default, until a person turns it "
              f"on again (`matter.py consent activate {args.case_dir} --scope {args.scope}`).")
        return
    if args.sub == "propose":
        g = consent.stage_proposal(
            args.case_dir, provider, endpoints, payloads, args.as_user, daily_budget=budget)
        print(f"staged INERT proposal for {provider} by {g['created_by']!r} "
              "(authorizes no one until human TTY activate)")
    elif args.sub == "activate":
        if args.scope == "vaquill":
            print(vaquill.WHAT_IS_SENT)
        try:
            # statute-lookup and search carry what their defaults carry (bare statute cites, search
            # words), so a person turning one back on opens it to every caller, as the default was,
            # unless they name callers: activating never narrows search to the person who typed it.
            callers = args.caller or ([consent.ANY_CALLER] if args.scope in ("statute-lookup", "search") else [])
            g = consent.activate_human_grant(
                args.case_dir, provider, endpoints, payloads, args.issuer, daily_budget=budget,
                authorized_callers=callers)
        except consent.ConsentError as e:
            sys.exit(f"refused: {e}")
        print(f"activated human grant issuer={g['created_by']!r} "
              f"callers={g['authorized_callers']}")


def cmd_city(args):
    """city: the case's city for city code cites (matterkit.municipal). Local only."""
    import getpass
    from matterkit import municipal
    if args.list is not None:
        codes = municipal.suggest(args.list) if args.list else sorted(municipal.CITIES)
        for code in codes:
            print(f"{code}\t{municipal.CITIES[code]['name']}")
        if not codes:
            print(f"no Corpus city matches {args.list!r}")
        return
    if not args.case_dir:
        sys.exit("usage: matter.py city <case folder> [CODE | --clear]  (or matter.py city --list [TEXT])")
    if args.clear or args.code:
        try:
            rec = municipal.set_case_city(args.case_dir, None if args.clear else args.code,
                                          args.issuer or getpass.getuser(), "cli")
        except ValueError as e:
            sys.exit(f"refused: {e}")
        if rec is None:
            print("The case has no city now. City code cites that name no city are listed, not looked up.")
        else:
            print(f"The case's city is {municipal.label(rec['jurisdiction'])}. City code cites that name no "
                  "city are checked on Corpus under it; a cite that names another city is checked under that one.")
        return
    code = municipal.case_city(args.case_dir)
    print(f"The case's city: {municipal.label(code)}" if code else
          "The case has no city set (`matter.py city <case folder> TX-AUSTIN` sets one).")


def cmd_courtlistener(args):
    """courtlistener on|off|status|key: the one switch for case law lookups (search and cite lookup),
    the same switch as the browser UI's Case law lookups panel."""
    import getpass
    from matterkit import caselaw, consent, credentials
    if args.sub == "key":
        if args.forget:
            print("CourtListener key removed." if credentials.forget_courtlistener_token() else "No saved key.")
            return
        _ask_and_save_key()
        return
    if not os.path.isdir(os.path.join(args.case_dir, ".matter")):
        sys.exit(f"refused: {args.case_dir} is not a case folder (no .matter/)")
    if args.sub == "status":
        print(caselaw.describe(args.case_dir))
        return
    if args.sub == "off":
        caselaw.turn_off(args.case_dir, args.issuer or getpass.getuser(), "cli")
        print("Case cite checking and case law search are off for this case, and both stay off until a "
              "person runs `matter.py courtlistener on` for it. (Statute and code cites: "
              "`matter.py consent decline <case folder> --scope statute-lookup`.)")
        return
    print(caselaw.WHAT_IS_SENT)
    try:
        consent.confirm_on_tty(f"Turn case law search and case cite checking on for "
                               f"{os.path.abspath(args.case_dir)}?", word="yes")
    except consent.ConsentError as e:
        sys.exit(f"refused: {e}")
    caselaw.turn_on(args.case_dir, args.issuer or getpass.getuser(), "tty")
    print("Case law lookups are on. Your agents can now search case law and check case cites for this case.")
    if not credentials.courtlistener_token():
        _ask_and_save_key(optional=True)


def _ask_and_save_key(optional=False):
    """Read the key from the terminal without echoing it (it never goes in shell history)."""
    import getpass
    from matterkit import caselaw, credentials
    print(f"Paste your free CourtListener key (from {caselaw.KEY_URL})"
          + (", or press Enter to skip:" if optional else ":"))
    try:
        key = getpass.getpass("key: ")
    except (EOFError, KeyboardInterrupt):
        key = ""
    if not key.strip():
        if optional:
            print("No key saved. Search and cite checking both need one "
                  "(`matter.py courtlistener key` adds it later).")
            return
        sys.exit("no key given; nothing saved")
    try:
        where = credentials.save_courtlistener_token(key)
    except ValueError as e:
        sys.exit(str(e))
    print(f"Key saved in {where} (only you can read it; never in a case folder).")


def cmd_vaquill(args):
    """vaquill key|status: the Vaquill key (kept outside every case folder, never shown) and, with a case
    folder, whether Vaquill search is on for it. Sends nothing."""
    import getpass
    from matterkit import credentials, vaquill
    if args.sub == "key":
        if args.forget:
            print("Vaquill key removed." if credentials.forget_vaquill_key() else "No saved key.")
            return
        print(f"Paste your Vaquill key (it starts with vq_key_; accounts are made at {vaquill.SITE}). "
              f"Vaquill is paid: {vaquill.COST}. Non-commercial users can ask {vaquill.CREDIT_EMAIL} for free credit.")
        try:
            key = getpass.getpass("key: ")
        except (EOFError, KeyboardInterrupt):
            key = ""
        if not key.strip():
            sys.exit("no key given; nothing saved")
        try:
            where = credentials.save_vaquill_key(key)
        except ValueError as e:
            sys.exit(str(e))
        print(f"Key saved in {where} (only you can read it; never in a case folder).")
        return
    print(vaquill.key_status())
    if args.case_dir:
        if not os.path.isdir(os.path.join(args.case_dir, ".matter")):
            sys.exit(f"refused: {args.case_dir} is not a case folder (no .matter/)")
        print(vaquill.describe(args.case_dir))


def _print_vaquill(rows, args, kept):
    from matterkit import vaquill
    print(vaquill.heading(len(rows), args.query) + kept)
    line = vaquill.credits_line(rows.meta)
    if line:
        print(f"  {line}")
    for r in rows:
        print("\n".join("  " + x for x in vaquill.result_lines(r, 160)))
    print(vaquill.ATTRIBUTION)


def cmd_search(args):
    from matterkit import search as S
    from matterkit import vaquill
    from matterkit.consent import ConsentError
    provider = getattr(args, "provider", None) or "courtlistener-free"  # a caller that builds its own args may omit it
    if args.dockets and args.record_resolved:
        sys.exit("refused: --record-resolved cannot be used with --dockets: a docket entry is not an "
                 "authority, and nothing was sent")
    if provider == vaquill.PROVIDER and args.record_resolved:
        sys.exit("refused: --record-resolved cannot be used with --provider vaquill: a Vaquill hit is a lead, "
                 "not an authority, and nothing was sent")
    filters = {k: v for k, v in (("state", getattr(args, "state", None)), ("dateFrom", getattr(args, "date_from", None)),
                                 ("dateTo", getattr(args, "date_to", None))) if v is not None}
    try:
        rows = S.manual_search(
            args.case_dir, args.caller, args.query, provider=provider, limit=args.limit,
            auth_mode=args.auth, fresh=args.fresh, dockets=args.dockets, courts=args.court, filters=filters)
    except (LookupError, ConsentError, ValueError) as e:
        sys.exit(f"refused: {e}")
    except RuntimeError as e:  # the provider answered with an error, or did not answer
        hint = vaquill.suggestion(args.case_dir, args.query, args.limit, args.caller) \
            if provider != vaquill.PROVIDER else None
        sys.exit(f"no answer: {e}" + (f"\n{hint}" if hint else ""))
    paid = provider == vaquill.PROVIDER
    saved = rows.meta.get("saved") if paid else (rows and rows[0].provenance.get("saved"))
    when = rows.meta.get("retrieved_at") if paid else (rows[0].provenance.get("retrieved_at") if rows else None)
    kept = (f"; saved in this case {str(when)[:10]}, nothing sent"
            + (f", no credits charged (--fresh asks again and costs {vaquill.CREDITS_PER_SEARCH} credits)" if paid
               else " (--fresh asks again)")) if saved else ""
    if paid:
        _print_vaquill(rows, args, kept)
        return
    if args.dockets:
        print(S.docket_heading(len(rows), args.query) + kept)
        for r in rows:
            print("\n".join("  " + line for line in S.docket_entry_lines(r, 160)))
        if not rows:
            print(f"  {S.NO_DOCKET_HITS}")
        return
    print(f"{len(rows)} CourtListener hit(s) for {args.query!r} "
          "(lookup only — not source-checked, not good law)" + kept)
    for r in rows:
        print(f"  {r.citation}  {r.name}")
        print(f"    {r.provenance.get('url')}")
        if r.snippet:
            print(f"    {r.snippet[:160]}")
    if args.record_resolved and rows:
        conn = store.connect(args.case_dir)
        from matterkit.store import new_id
        from matterkit.citations import now_iso
        for r in rows:
            aid = new_id("auth_")
            via = f"{r.provenance.get('provider')}:{r.authority_id}"
            note = json.dumps({"url": r.provenance.get("url"),
                               "retrieved_at": r.provenance.get("retrieved_at")})
            conn.execute(
                "INSERT INTO authorities (id,citation,status,checked_via,note) "
                "VALUES (?,?,?,?,?)",
                (aid, r.citation or r.name, "resolved", via, note))
        conn.commit()
        print(f"recorded {len(rows)} authorities as resolved (not source-checked)")


def _research_case(args):
    if not os.path.isdir(os.path.join(args.case_dir, ".matter")):
        sys.exit(f"refused: {args.case_dir} is not a case folder (no .matter/)")


def cmd_research(args):
    """research log|list|save|leads|due|set|where: the case law research log (matterkit.research_log)."""
    from matterkit import research_log as rl
    try:
        if args.sub == "where":
            res = rl.where(args.jurisdiction, args.level, args.year, args.court,
                           limit=args.limit if args.limit is not None else (None if args.json else 25))
            print(json.dumps(res, indent=1) if args.json else rl.render_where(res))
            return
        _research_case(args)
        if args.sub in ("log", "save", "set"):
            try:
                by = store.attribution(args.by or os.environ.get("USER"))
            except ValueError as e:
                sys.exit(f"invalid attribution: {e}")
        if args.sub == "log":
            r = rl.log_search(args.case_dir, by, args.source, args.query, args.outcome, args.jurisdiction,
                              args.court, args.years, args.url, args.note)
            print(f"{r['id']} [{r['outcome']}] {r['source']}: {r['query']}")
            if r["outcome"] in rl.MISSES and r["jurisdiction"]:
                print(rl.render_hints(rl.hints(r["jurisdiction"], r["source"], years=r["years"], court=r["court"]),
                                      r["outcome"]))
            elif r["outcome"] in rl.MISSES:
                print("Add --jurisdiction XX (a state code, DC, or US) and this says where else to look.")
        elif args.sub == "list":
            rows = rl.list_searches(args.case_dir, args.outcome, args.jurisdiction)
            print(json.dumps(rows, indent=1) if args.json else rl.render_searches(rows))
        elif args.sub == "save":
            r = rl.save_lead(args.case_dir, by, args.title, args.why, args.revisit, args.citation, args.url,
                             args.jurisdiction)
            print(f"{r['id']} [{r['status']}] {r['title']}" + (f" (look again {r['revisit']})" if r["revisit"] else ""))
        elif args.sub == "leads":
            rows = rl.leads(args.case_dir, args.status)
            print(json.dumps(rows, indent=1) if args.json else rl.render_leads(rows))
        elif args.sub == "due":
            res = rl.due(args.case_dir, args.as_of)
            print(json.dumps(res, indent=1) if args.json else rl.render_due(res))
        else:
            r = rl.update_lead(args.case_dir, by, args.lead_id, args.status, args.revisit, args.note)
            print(f"{r['id']} [{r['status']}] {r['title']}" + (f" (look again {r['revisit']})" if r["revisit"] else ""))
    except ValueError as e:
        sys.exit(f"refused: {e}")


def cmd_ui(args):
    """ui: a browser UI over a workspace of cases, served to this computer only (127.0.0.1)."""
    from matterkit import webui
    name = args.operator
    if not name:
        if not sys.stdin.isatty():
            sys.exit("matter ui needs --operator NAME: the person recorded as the author of what is added")
        name = input("Your name (recorded as the author of what you add): ")
    offer = {}
    if args.assistant:
        from matterkit import hermes_engine
        why = hermes_engine.why_not()
        if why:
            print(f"The assistant is off: {why}", file=sys.stderr)
        offer["engines"] = hermes_engine.engines
    try:
        webui.serve(args.workspace, webui.check_operator(name), port=args.port, open_browser=not args.no_open,
                    **offer)
    except (ValueError, OSError) as e:
        sys.exit(f"matter ui: {e}")


def cmd_outreach(args):
    from matterkit import outreach as ou
    conn = store.connect(args.case_dir)
    if args.sub == "seed-demo":
        ids = ou.seed_synthetic(conn)
        print(f"seeded {len(ids)} SYNTHETIC recipients (example.org — not real attorneys)")
        return
    if args.sub == "draft":
        posture = {
            "court": args.court or "Example District Court",
            "role": args.role or "a self-represented plaintiff",
            "case_type": args.case_type or "a civil matter",
            "issue_general": args.issue or "a civil dispute",
            "deadline": args.deadline or "unknown",
            "deadline_label": args.deadline_label or "next known date",
            "fee": args.fee or "limited-scope / consult; to be discussed",
            "representation": args.representation or "a consultation or limited-scope representation",
            "jurisdiction": args.jurisdiction or "this court",
        }
        try:
            ids = ou.draft_all(conn, posture)
        except ValueError as e:
            sys.exit(str(e))
        print(f"drafted {len(ids)} inquiries (no attachments, no Corpus marketing)")
        return
    if args.sub == "manifest":
        man = ou.build_manifest(conn)
        path = ou.write_manifest(args.case_dir, man)
        print(f"approval manifest: {path}")
        print(f"sha256: {man['sha256']}")
        print(f"recipients: {man['n']}")
        for it in man["items"]:
            print(f"  - {it['recipient_id']}  {it['name']} <{it['intake_url']}>")
            print(f"    destination_type: {it.get('destination_type') or 'unknown'}")
            if it.get("preparation_only"):
                print("    PREPARATION ONLY — not permission to submit a form or portal")
            print(f"    why: {it['match_reason']}")
            print(f"    source: {it['source_url']}")
            print(f"    subject: {it['subject']}")
        return
    if args.sub == "send":
        if not args.sha:
            sys.exit("pass --sha <manifest sha256> after inspecting approval.json")
        bid = ou.approve_and_simulate(
            conn, args.case_dir, issuer=args.issuer, expected_sha=args.sha,
            transport=args.transport)
        print(f"batch {bid} transport={args.transport} (not delivered unless later transport exists)")
        return
    if args.sub == "respond":
        if not args.recipient or not args.state:
            sys.exit("respond needs --recipient ID --state declined|consultation|conflict_check|follow_up|opted_out")
        ou.set_response(conn, args.recipient, args.state, args.note)
        print(f"{args.recipient} → {args.state}")
        return
    if args.sub == "ledger":
        print(ou.ledger(conn))
        return
    if args.sub == "import":
        from matterkit import discovery as disc
        path = args.brief or disc.load_bundled_brief()
        result = disc.import_brief(conn, path)
        print(f"imported={len(result['imported'])} reused={len(result['reused'])} "
              f"rejected={len(result['rejected'])} flagged={len(result['flagged'])}")
        for r in result["rejected"]:
            print(f"  rejected {r['name']}: {r['error']}")
        print(disc.candidate_report(conn))
        return
    if args.sub == "shortlist":
        from matterkit import discovery as disc
        if not args.recipient:
            sys.exit("shortlist needs --recipient ID")
        try:
            disc.shortlist(conn, args.recipient)
        except ValueError as e:
            sys.exit(str(e))
        print(f"{args.recipient} → shortlisted (still unsendable until an approved batch)")
        return
    if args.sub == "candidates":
        from matterkit import discovery as disc
        print(disc.candidate_report(conn))
        return


def main():
    ap = argparse.ArgumentParser(prog="matter")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.add_argument("case_dir"); p.set_defaults(fn=cmd_init)
    p = sub.add_parser("ingest"); p.add_argument("case_dir"); p.add_argument("paths", nargs="*")
    p.add_argument("--exclude", action="append", default=[]); p.set_defaults(fn=cmd_ingest)
    p = sub.add_parser("verify"); p.add_argument("case_dir"); p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("watch"); p.add_argument("case_dir"); p.set_defaults(fn=cmd_watch)
    p = sub.add_parser("status"); p.add_argument("case_dir"); p.set_defaults(fn=cmd_status)

    p = sub.add_parser("issue", help="Map claim elements to facts and see gaps")
    commands = p.add_subparsers(dest="sub", required=True)
    for action in ("add", "link", "unlink", "map"):
        c = commands.add_parser(action)
        c.set_defaults(fn=cmd_issue)
        c.add_argument("case_dir")
        if action == "map":
            c.add_argument("issue_id", nargs="?")
            c.add_argument("--gaps", action="store_true")
            continue
        c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"))
        c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"))
        if action == "add":
            c.add_argument("--label", required=True)
            c.add_argument("--element", action="append", required=True)
        else:
            c.add_argument("issue_id")
            c.add_argument("element", type=int, help="element number starting at 1")
            c.add_argument("fact_id")

    p = sub.add_parser("fact"); p.add_argument("sub", choices=["add", "list", "date"]); p.add_argument("case_dir")
    p.add_argument("fact_id", nargs="?", help="for 'date': the a_ID of the fact to date")
    p.add_argument("--text"); p.add_argument("--status"); p.add_argument("--source", action="append", default=[])
    p.add_argument("--quote", action="append", default=[],
                   help="the exact words the --source in the same position holds for the fact")
    p.add_argument("--date", help="YYYY-MM-DD, YYYY-MM or YYYY: as precise as the source is")
    p.add_argument("--date-end", help="the last date of a range, same forms")
    p.add_argument("--approx", action="store_true", help="the source says 'on or about' or similar")
    p.add_argument("--inferred", action="store_true", help="worked out, not stated by any source")
    p.add_argument("--clear", action="store_true", help="for 'date': take the fact off the timeline")
    p.add_argument("--event", help="a short name for the happening ('notice served'); facts sharing one are "
                                   "compared, and dates that don't overlap are listed as a conflict")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_fact)

    p = sub.add_parser("amend", help="Changes queued for the next version of a pleading")
    commands = p.add_subparsers(dest="sub", required=True)
    c = commands.add_parser("add", help="Queue a change")
    c.add_argument("case_dir")
    c.add_argument("--text", help="what to add or change (required)")
    c.add_argument("--para", help='where, e.g. "¶¶ 37, 172"')
    c.add_argument("--reason", help="why the change is needed")
    c.add_argument("--target", default="complaint", help="which pleading (default: complaint)")
    c.add_argument("--fact", action="append", default=[], help="a_ID of a fact in this case that supports the change")
    c.add_argument("--source", action="append", default=[],
                   help="rel_path@page of a registered document; split on the last '@' "
                        "(a file name containing '@' and no page needs a trailing '@')")
    c = commands.add_parser("list", help="Show the queue (default: open changes, approved first)")
    c.add_argument("case_dir")
    c.add_argument("--status", default="open", choices=["open", "all", *amendments.STATUSES],
                   help="open = proposed + approved (default)")
    c.add_argument("--target", help="only changes for this pleading")
    c = commands.add_parser("set", help="Move a change to another status; the old status stays in its history")
    c.add_argument("case_dir")
    c.add_argument("item_id", help="the am_... id from `amend list`")
    c.add_argument("--status", required=True, choices=amendments.STATUSES)
    c.add_argument("--note", help="why (kept in the history)")
    for c in (commands.choices["add"], commands.choices["set"]):
        c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                       help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
        c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                       help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    for c in commands.choices.values():
        c.set_defaults(fn=cmd_amend)

    from matterkit import witnesses as wi
    p = sub.add_parser("witness", help="Potential witnesses, named or known only by description")
    commands = p.add_subparsers(dest="sub", required=True)
    for action, text in (("add", "Add a potential witness (a name, or a description until the name is known)"),
                         ("set", "Change a witness: status, fields, more leads, facts, sources or contact; "
                                 "every change is kept in its history")):
        c = commands.add_parser(action, help=text)
        c.add_argument("case_dir")
        if action == "set":
            c.add_argument("witness_id", help="the w_... id from `witness list`")
        c.add_argument("--name", help="the person's name, once known")
        c.add_argument("--description", help='who they are while unnamed, e.g. "driver of the blue van across the street; name unknown"')
        c.add_argument("--role", help="role or affiliation, e.g. 'bystander', 'store clerk'")
        c.add_argument("--knowledge", help="what they saw or heard (kept in the case; never exported)")
        c.add_argument("--subjects", help="one disclosure-ready line on the subjects they know about (exported)")
        c.add_argument("--when", help="event or date window, e.g. '2025-01-01 to 2025-01-03'")
        c.add_argument("--stance", choices=wi.STANCES, help="friendly, adverse, neutral or unknown (default unknown)")
        c.add_argument("--supports", help='pleading paragraphs or claims, e.g. "¶¶ 12-15; Count I"')
        c.add_argument("--status", choices=wi.STATUSES,
                       help="default on add: identified with a name, unidentified without")
        c.add_argument("--fact", action="append", default=[], help="a_ID of a fact that points to this person")
        c.add_argument("--source", action="append", default=[],
                       help="rel_path@page of a registered document; split on the last '@'")
        c.add_argument("--lead", action="append", default=[],
                       help="how to identify or find them, e.g. 'parking permit list for that block'")
        c.add_argument("--contact", help="address, phone, e-mail: stored apart, local only, never listed or exported")
        if action == "set":
            c.add_argument("--clear-contact", action="store_true", help="remove the contact details on file")
            c.add_argument("--note", help="why (kept in the history)")
        c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                       help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
        c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                       help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    c = commands.add_parser("list", help="Show the list (default: everyone not declined or unavailable); "
                                         "contact details are never shown here")
    c.add_argument("case_dir")
    c.add_argument("--status", default="open", choices=["open", "all", *wi.STATUSES])
    c.add_argument("--stance", choices=wi.STANCES)
    c = commands.add_parser("show", help="One witness with its history")
    c.add_argument("case_dir")
    c.add_argument("witness_id")
    c.add_argument("--contact", action="store_true", help="also print the contact details (local only)")
    c = commands.add_parser("export", help="Markdown for initial disclosures: names, roles and subjects only")
    c.add_argument("case_dir")
    c.add_argument("--out", help="write to this file instead of standard output")
    c.add_argument("--include-unidentified", action="store_true", help="also list people known only by description")
    c.add_argument("--stance", action="append", choices=wi.STANCES, help="only these stances (repeatable)")
    for c in commands.choices.values():
        c.set_defaults(fn=cmd_witness)

    p = sub.add_parser("conduct", help="Log what was observed about the other side's conduct, with sources",
                       formatter_class=argparse.RawDescriptionHelpFormatter,
                       description=conduct.NOTICE + "\n\nEach entry needs a registered document, a page or place, and the\n"
                       "exact quote; a quote that is not in the document is refused. Every list and\nexport looks the quotes up "
                       "again. Nothing is deleted: an entry is marked withdrawn.")
    commands = p.add_subparsers(dest="sub", required=True)
    c = commands.add_parser("add", help="Log one observation (refused unless every quote is in its document)")
    c.add_argument("case_dir")
    c.add_argument("--date", help="YYYY-MM-DD, the day it happened (required)")
    c.add_argument("--by", help="who did it: the party or counsel, as the record names them (required)")
    c.add_argument("--text", help="one sentence, at most 300 characters, of what was observed (required)")
    c.add_argument("--bears-on", help='the rule or order it bears on, e.g. "Local Rule 99(a)" (required)')
    c.add_argument("--source", action="append", default=[],
                   help="rel_path@page of a registered document; split on the last '@' (at least one; "
                        "a file name containing '@' and no page needs a trailing '@')")
    c.add_argument("--quote", action="append", default=[],
                   help="the exact words from the document; one per --source, in the same order (required)")
    c.add_argument("--sanctions-basis", help="a possible basis, as you write it (not a finding)")
    c.add_argument("--asked", help="what was asked for in response")
    c.add_argument("--fact", action="append", default=[], help="a_ID of a fact in this case this relates to")
    c.add_argument("--warned-by", choices=conduct.WARNED_BY, help="who warned the other side first")
    c.add_argument("--warned-on", help="YYYY-MM-DD of that warning (a warning needs --warned-by, --warned-on and --warning-source)")
    c.add_argument("--warning-source", action="append", default=[], help="rel_path@page showing the warning")
    c.add_argument("--warning-quote", action="append", default=[], help="the exact words of the warning")
    c.add_argument("--repeat-of", action="append", default=[], help="ce_ID of an earlier entry this repeats")
    c.add_argument("--raised-then", choices=conduct.RAISED, help="whether it was raised at the time")
    c.add_argument("--raised-how", help="how it was raised")
    c.add_argument("--delay-days", help="delay in days, as you state it")
    c.add_argument("--expense", help="dollars, like 12.50, as you state it (needs --expense-for)")
    c.add_argument("--expense-for", help="what the expense was for")
    c.add_argument("--expense-source", action="append", default=[], help="rel_path@page of a receipt")
    c.add_argument("--expense-quote", action="append", default=[], help="the exact words from the receipt")
    c.add_argument("--route", action="append", default=[], choices=conduct.ROUTES,
                   help="what it could support: a legal judgment, not a finding (repeatable)")
    c.add_argument("--inference", help="your reading of what it shows, kept apart from what was observed "
                                       "(a person only; left out of an export unless asked for)")
    c.add_argument("--no-pdftotext", action="store_true")
    c = commands.add_parser("list", help="Show the log, oldest first, each quote checked now")
    c.add_argument("case_dir")
    c.add_argument("--status", default="active", choices=["active", "all", *conduct.STATUSES],
                   help="active = everything but withdrawn (default)")
    c.add_argument("--by", help="only entries whose actor contains this text")
    c.add_argument("--route", choices=conduct.ROUTES, help="only entries tagged with this route")
    c.add_argument("--rule", help="only entries whose rule or order contains this text")
    c.add_argument("--no-pdftotext", action="store_true")
    c = commands.add_parser("set", help="Move an entry to another status; the old status stays in its history")
    c.add_argument("case_dir")
    c.add_argument("entry_id", help="the ce_... id from `conduct list`")
    c.add_argument("--status", required=True, choices=conduct.STATUSES)
    c.add_argument("--court-action", help="what the court did (required for ruled-on unless already recorded)")
    c.add_argument("--note", help="why (kept in the history)")
    c = commands.add_parser("export", help="The log as a table (markdown or CSV), with the check of each quote")
    c.add_argument("case_dir")
    c.add_argument("--format", default="md", choices=["md", "csv"])
    c.add_argument("--sort", default="date", choices=["date", "rule"], help="date: oldest first; rule: grouped, with a summary")
    c.add_argument("--status", default="active", choices=["active", "all", *conduct.STATUSES],
                   help="active = everything but withdrawn (default)")
    c.add_argument("--with-inference", action="store_true", help="include the inference notes (left out by default)")
    c.add_argument("--out", help="write to this file instead of the screen; never replaces a file (a CSV also "
                                 "writes <name>.summary.csv beside it)")
    c.add_argument("--no-pdftotext", action="store_true")
    for c in (commands.choices["add"], commands.choices["set"]):
        c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                       help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
        c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                       help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    for c in commands.choices.values():
        c.set_defaults(fn=cmd_conduct)

    p = sub.add_parser("brief"); p.add_argument("sub", choices=["check"]); p.add_argument("case_dir")
    p.add_argument("draft"); p.add_argument("--out"); p.add_argument("--no-pdftotext", action="store_true")
    p.add_argument("--docket", help="docket map JSON to use instead of <dir>/.matter/docket.json")
    p.add_argument("--mode", choices=["brief", "complaint"], default="brief",
                   help="complaint: allegations need no record cite; cites, authorities and sourced quotes still checked")
    p.add_argument("--offline", action="store_true",
                   help="send nothing: case cites with no saved CourtListener answer are marked NOT VERIFIED "
                        "(by default their bare cites, nothing else, go to CourtListener in at most one request)")
    p.set_defaults(fn=cmd_brief)

    p = sub.add_parser("formbook", help="Export a brief-checked draft for a formbook court template (renders nothing)")
    p.add_argument("sub", choices=["export", "caption"]); p.add_argument("case_dir")
    p.add_argument("draft", nargs="?", help="for 'export': the Markdown draft")
    p.add_argument("--court", default="mssd", help="formbook court alias (CourtListener id); default mssd")
    p.add_argument("--doc", default="motion-brief", help="formbook document type; default motion-brief")
    p.add_argument("--caption", help="caption JSON (default <dir>/Drafts/formbook/caption.json)")
    p.add_argument("--out"); p.add_argument("--force", action="store_true", help="replace an existing output file")
    p.add_argument("--mode", choices=["brief", "complaint"], default="brief")
    p.add_argument("--no-pdftotext", action="store_true")
    p.add_argument("--offline", action="store_true", help="as for brief check: send nothing to CourtListener")
    p.set_defaults(fn=cmd_formbook)

    p = sub.add_parser("privacy", help="Filing privacy check (Fed. R. Civ. P. 5.2): masked report, changes no file")
    p.add_argument("sub", choices=["check"]); p.add_argument("case_dir")
    p.add_argument("paths", nargs="+", metavar="file-or-folder",
                   help="drafts or filings (.md, .txt, .docx, .pdf); a folder is scanned file by file")
    p.add_argument("--out", help="write the (masked) report here instead of printing it")
    p.add_argument("--no-pdftotext", action="store_true", help="do not run pdftotext: PDFs are listed as not scanned")
    p.set_defaults(fn=cmd_privacy)

    p = sub.add_parser("docket"); p.add_argument("sub", choices=["suggest"]); p.add_argument("case_dir")
    p.set_defaults(fn=cmd_docket)

    p = sub.add_parser("rules", help="A court's rules as Markdown with anchors, attached to a matter")
    commands = p.add_subparsers(dest="sub", required=True)
    c = commands.add_parser("build", help="Build a rules pack from a .txt or .pdf (no matter needed)")
    c.add_argument("source"); c.add_argument("out_dir")
    c.add_argument("--id", dest="pack_id", required=True, help="lowercase pack id, e.g. district-local")
    c.add_argument("--version", required=True, help="usually the current-as-of date")
    c.add_argument("--title", required=True); c.add_argument("--cite-prefix", required=True, help="e.g. L.U.Civ.R.")
    c.add_argument("--current-as-of", help="YYYY-MM-DD the source says it is current as of")
    c.add_argument("--court"); c.add_argument("--source-url"); c.add_argument("--anchor-prefix")
    c.add_argument("--start-at", help="exact text of the first line to keep (skips title page and contents)")
    c.add_argument("--stop-at", help="exact text of the first line not to keep (e.g. the forms section)")
    c.add_argument("--heading-regex", help="rule heading pattern with a (?P<num>...) group")
    c.add_argument("--review-after-days", type=int, default=365)
    c.add_argument("--markers", choices=("paren", "dotted"), default="paren",
                   help='subsection markers: "(a)(1)(A)" (paren) or an outline numbered "A.", "1.", "a." (dotted)')
    c.add_argument("--unit", default="Rule", help="word for a heading in the Markdown, e.g. Section (default: Rule)")
    c.add_argument("--no-pdftotext", action="store_true")
    c = commands.add_parser("attach", help="Copy a pack into the matter, register it and record it")
    c.add_argument("case_dir"); c.add_argument("pack_dir")
    c.add_argument("--replace", action="store_true", help="attach a new version in place of the attached one")
    c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"))
    c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"))
    c = commands.add_parser("checked", help="Record a check of the court's website for amendments to an attached pack")
    c.add_argument("case_dir"); c.add_argument("pack_id")
    c.add_argument("--on", required=True, help="YYYY-MM-DD the court's website was checked")
    c.add_argument("--found", required=True, choices=("none", "amended"), help="whether an amendment was found")
    c.add_argument("--source", action="append", required=True,
                   help="registered file showing what was found, rel_path[@locator]; repeat for more")
    c.add_argument("--next-review", help="YYYY-MM-DD to check again by (e.g. the court's next amendment date)")
    c.add_argument("--today", help="YYYY-MM-DD to treat as today (default: today)")
    c.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"))
    c.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"))
    c = commands.add_parser("check", help="Check a federal civil or evidence rule citation offline")
    c.add_argument("cite")
    for action in ("list", "show", "stale"):
        c = commands.add_parser(action)
        c.add_argument("case_dir")
        if action == "show":
            c.add_argument("cite", help='"L.U.Civ.R. 7(b)(4)", "Local Rule 7(b)(4)", an anchor id, or "Rule 15"')
            c.add_argument("--pack", help="pack id, to read a bare rule number in that rule set")
        c.add_argument("--today", help="YYYY-MM-DD to measure staleness against (default: today)")
    for c in commands.choices.values():
        c.set_defaults(fn=cmd_rules)

    p = sub.add_parser("deadline"); p.add_argument("sub", choices=["add", "list", "update", "ics"]); p.add_argument("case_dir")
    p.add_argument("deadline_id", nargs="?", help="update: the deadline to change")
    p.add_argument("--out", help="ics: write the calendar file here (default: print it)")
    p.add_argument("--label"); p.add_argument("--due"); p.add_argument("--rule")
    # defaults are applied in cmd_deadline: `update` must see "not given" as None
    p.add_argument("--confidence", choices=["hard", "working-estimate"])
    p.add_argument("--verification", choices=["verified-official", "secondary-source", "unverified"])
    p.add_argument("--state", choices=["open", "met", "superseded", "lapsed", "vacated"])
    p.add_argument("--owner", choices=["ours", "theirs", "court"],
                   help="who must act by the date; list: show only that owner's deadlines")
    p.add_argument("--reason", help="update: why the deadline changed (required)")
    p.add_argument("--source", action="append", default=[], help="update: rel_path@locator of a registered document")
    p.add_argument("--all", action="store_true")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_deadline)

    p = sub.add_parser("trigger"); p.add_argument("sub", choices=["add", "fire", "list", "withdraw"])
    p.add_argument("case_dir"); p.add_argument("trigger_id", nargs="?", help="fire/withdraw: the trigger")
    p.add_argument("--label"); p.add_argument("--waits-on", dest="waits_on", help="add: the event it waits on")
    p.add_argument("--days", type=int, help="add: days after the event (Fed. R. Civ. P. 6(a)(1))")
    p.add_argument("--rule"); p.add_argument("--owner", choices=["ours", "theirs", "court"])
    p.add_argument("--on", help="fire: the date the event happened, YYYY-MM-DD (with --dry-run, any date)")
    p.add_argument("--service", choices=["mail", "clerk", "consented-other", "email", "ecf", "hand", "none"],
                   help="fire: how the paper was served (6(d) adds 3 days for mail, clerk, consented-other); "
                        "none: the period runs from the event itself")
    p.add_argument("--source", action="append", default=[], help="fire: rel_path@locator of a registered document")
    p.add_argument("--reason", help="fire/withdraw: why (required)")
    p.add_argument("--dry-run", action="store_true",
                   help="fire: show the count and write nothing; the date may be after today")
    p.add_argument("--all", action="store_true", help="list: include fired and withdrawn triggers")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_trigger)

    p = sub.add_parser("holiday"); p.add_argument("sub", choices=["add", "year", "list"]); p.add_argument("case_dir")
    p.add_argument("--on", help="add: the day, YYYY-MM-DD"); p.add_argument("--name")
    p.add_argument("--kind", choices=["state", "declared", "closure"],
                   help="add: state holiday (6(a)(6)(C)), declared by the President or Congress (6(a)(6)(B)), "
                        "or clerk's office inaccessible (6(a)(3))")
    p.add_argument("--year", type=int); p.add_argument("--jurisdiction", help="year: whose state holidays")
    p.add_argument("--source", action="append", default=[], help="rel_path@locator of a registered document")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_holiday)

    p = sub.add_parser("subcase"); p.add_argument("sub", choices=["init"])
    p.add_argument("parent_dir"); p.add_argument("slug")
    p.add_argument("--title", required=True, help="human title of the subcase")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"),
                   help="who did the work: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"),
                   help="person who directed an agent author (not an approval); env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_subcase)

    p = sub.add_parser("party")
    p.add_argument("sub", choices=["add", "list"]); p.add_argument("case_dir")
    p.add_argument("--name")
    p.add_argument("--role", choices=["plaintiff", "defendant", "witness", "counsel", "court", "agency", "other"])
    p.add_argument("--capacity")
    p.set_defaults(fn=cmd_party)

    from matterkit import correspondence as co
    p = sub.add_parser("correspondence", help="Custodian notices; humans send, software records evidence")
    commands = p.add_subparsers(dest="sub", required=True)
    for action in ("add", "list", "render", "manifest", "export", "status"):
        c = commands.add_parser(action)
        c.add_argument("case_dir")
        c.set_defaults(fn=cmd_correspondence)
        if action == "add":
            c.add_argument("--kind", choices=co.KINDS, required=True)
            c.add_argument("--addressee", required=True, help="Existing agency|other party with capacity=custodian")
            c.add_argument("--address", required=True, help="Human-selected mailing address")
            c.add_argument("--exhibit", required=True, help="Ingested document ID, SHA-256, or matter-relative path")
            c.add_argument("--assertion", action="append", default=[], help="Explicit assertion ID; repeat to select")
            c.add_argument("--confirm-due", help="Requested confirmation date, YYYY-MM-DD")
        elif action != "list":
            c.add_argument("notice")
        if action == "status":
            c.add_argument("state", choices=co.STATUSES)
            c.add_argument("--issuer", required=True, help="Name of human attesting to this action")
            c.add_argument("--sha", help="Reviewed manifest SHA-256, required for signed and mailed")
            c.add_argument("--receipt", help="Ingested mailing receipt, delivery confirmation, response, or refusal")

    p = sub.add_parser("authority", usage="matter.py authority add|check|import <dir> <citation|ledger.md> ...")
    p.add_argument("sub_or_dir"); p.add_argument("rest", nargs="+")
    p.add_argument("--via", default=None)
    p.add_argument("--source-url"); p.add_argument("--artifact"); p.add_argument("--pin", action="append", default=[])
    p.add_argument("--quote"); p.add_argument("--note"); p.add_argument("--stale", metavar="REASON")
    p.add_argument("--apply", action="store_true"); p.add_argument("--no-pdftotext", action="store_true")
    p.add_argument("--author", default=os.environ.get("MATTER_AUTHOR"))
    p.add_argument("--directed-by", default=os.environ.get("MATTER_DIRECTED_BY"))
    p.set_defaults(fn=cmd_authority)

    p = sub.add_parser("capture", usage=CAPTURE_USAGE[len("usage: "):])
    p.add_argument("target", nargs="+", metavar="[list] case_dir")
    p.add_argument("--url"); p.add_argument("--out")
    p.add_argument("--kind", choices=["media", "research"])
    p.set_defaults(fn=cmd_capture)

    p = sub.add_parser("cite"); p.add_argument("sub", choices=["extract", "list", "lookup"]); p.add_argument("case_dir")
    p.add_argument("path", nargs="?")
    p.add_argument("--status", choices=["extracted", "extraction-failed"])
    p.add_argument("--dry-run", action="store_true", help="lookup: print the exact payload; send nothing")
    p.add_argument("--record", action="store_true",
                   help="lookup: move found cites' authorities rows from unverified to resolved")
    # Lookup-only flags default to None, so cmd_cite can refuse them on extract and list.
    p.add_argument("--out"); p.add_argument("--max-requests", type=int, help="lookup: default 3")
    p.add_argument("--fresh", action="store_true",
                   help="lookup: ask CourtListener again instead of using this case's saved answers")
    p.add_argument("--caller", help="lookup: grant caller; default $USER")
    p.add_argument("--author", help="lookup --record: 'human' (default) or 'agent:<model>'; env MATTER_AUTHOR")
    p.add_argument("--directed-by", help="lookup --record: person who directed an agent; env MATTER_DIRECTED_BY")
    p.set_defaults(fn=cmd_cite)

    p = sub.add_parser("research", help="Case law research log: what you searched, leads to revisit, where else to look")
    commands = p.add_subparsers(dest="sub", required=True)
    from matterkit import research_log as rlog
    by_help = "who is recording this (default: your login name)"
    c = commands.add_parser("log", help="Record a search you did by hand, and what came of it")
    c.add_argument("case_dir")
    c.add_argument("--source", required=True,
                   help='where you looked, e.g. "google scholar", courtlistener, "court website", "law library"; '
                        "the ids `research where` prints work best")
    c.add_argument("--query", required=True, help="the words or citation you searched for")
    c.add_argument("--outcome", required=True, choices=rlog.OUTCOMES,
                   help="found, nothing, blocked (the site refused you), not-online, paywalled or error")
    c.add_argument("--jurisdiction", help="state code, DC, or US (federal); after a miss this shows where else to look")
    c.add_argument("--court", help="which court, in words")
    c.add_argument("--years", help="the years searched: 2003 or 1990-2005")
    c.add_argument("--url", help="the page you searched or found")
    c.add_argument("--note", default="", help="anything you want to remember")
    c.add_argument("--by", help=by_help)
    c = commands.add_parser("list", help="Searches logged by hand plus the ones the kit sent to CourtListener")
    c.add_argument("case_dir")
    c.add_argument("--outcome", choices=rlog.OUTCOMES)
    c.add_argument("--jurisdiction", help="only searches scoped to this state code, DC, or US")
    c.add_argument("--json", action="store_true")
    c = commands.add_parser("save", help="Keep a case that may matter later (a lead, not good law)")
    c.add_argument("case_dir"); c.add_argument("title", help="the case, in your words")
    c.add_argument("--why", required=True, help="why it may matter (required: you will not remember)")
    c.add_argument("--revisit", help="YYYY-MM-DD to look at it again")
    c.add_argument("--citation"); c.add_argument("--url")
    c.add_argument("--jurisdiction", help="state code, DC, or US")
    c.add_argument("--by", help=by_help)
    c = commands.add_parser("leads", help="List saved leads, soonest revisit date first")
    c.add_argument("case_dir")
    c.add_argument("--status", default="open", choices=["open", "all", *rlog.LEAD_STATUSES],
                   help="open = still saved (default)")
    c.add_argument("--json", action="store_true")
    c = commands.add_parser("due", help="Leads whose revisit date has come, and the ones with no date")
    c.add_argument("case_dir")
    c.add_argument("--as-of", help="YYYY-MM-DD to count from (default: today)")
    c.add_argument("--json", action="store_true")
    c = commands.add_parser("set", help="Mark a lead revisited, dropped or used, or move its revisit date")
    c.add_argument("case_dir"); c.add_argument("lead_id", help="the rl_... id from `research leads`")
    c.add_argument("--status", choices=rlog.LEAD_STATUSES)
    c.add_argument("--revisit", help="YYYY-MM-DD")
    c.add_argument("--note", default="", help="what happened (kept with the lead)")
    c.add_argument("--by", help=by_help)
    c = commands.add_parser("where", help="Where a state's (or DC's, or the federal) opinions can be read for free, "
                                          "from a dated survey; needs no case folder")
    c.add_argument("jurisdiction", help="two-letter state code, DC, or US for the federal courts")
    c.add_argument("--level", choices=rlog.LEVELS, help="only this kind of court")
    c.add_argument("--year", help="a year (2003) or a range (1990-2005): marks which places cover it")
    c.add_argument("--court", help="only courts whose name has these words, e.g. Maryland (federal courts are many)")
    c.add_argument("--limit", type=int, help="most places to show (default 25; --json shows all)")
    c.add_argument("--json", action="store_true")
    for c in commands.choices.values():
        c.set_defaults(fn=cmd_research)

    p = sub.add_parser("pages"); p.add_argument("case_dir"); p.add_argument("path", nargs="?")
    p.set_defaults(fn=cmd_pages)

    p = sub.add_parser("stage"); p.add_argument("case_dir"); p.add_argument("authority_id"); p.add_argument("status")
    p.add_argument("--via", default=None); p.add_argument("--evidence", default=None)
    p.set_defaults(fn=cmd_auth_stage)

    p = sub.add_parser("timeline", help="dated facts in order, each quote checked against the record now")
    p.add_argument("case_dir"); p.add_argument("--from", help="YYYY[-MM[-DD]]: only dates on or after")
    p.add_argument("--to", help="YYYY[-MM[-DD]]: only dates on or before"); p.add_argument("--out")
    p.add_argument("--label", help="only this label (e.g. ALLEGATION); HYPOTHESIS shows hypotheses")
    p.add_argument("--doc", help="only facts with a source in this registered file (rel_path)")
    p.add_argument("--hypotheses", action="store_true", help="include hypotheses (left out by default)")
    p.add_argument("--conflicts", action="store_true", help="only the events whose dates disagree")
    p.add_argument("--no-pdftotext", action="store_true"); p.set_defaults(fn=cmd_timeline)

    p = sub.add_parser("packet"); p.add_argument("case_dir")
    p.add_argument("--layer", default="3min", choices=["30s", "3min", "15min"])
    p.add_argument("--out"); p.set_defaults(fn=cmd_packet)

    p = sub.add_parser("consent"); p.add_argument("sub", choices=["propose", "activate", "decline"])
    p.add_argument("case_dir")
    p.add_argument("--scope", choices=["search", "cite-lookup", "statute-lookup", "corpus-search", "vaquill"], default="search")
    p.add_argument("--as-user", dest="as_user", default="agent")
    p.add_argument("--issuer", default=os.environ.get("USER", "human"))
    p.add_argument("--caller", action="append", default=[])
    p.set_defaults(fn=cmd_consent)

    p = sub.add_parser("city", help="The case's city, for city code cites (local only)")
    p.add_argument("case_dir", nargs="?")
    p.add_argument("code", nargs="?", help="a Corpus city code such as TX-AUSTIN")
    p.add_argument("--clear", action="store_true", help="remove the case's city")
    p.add_argument("--list", nargs="?", const="", default=None, metavar="TEXT", help="list Corpus city codes")
    p.add_argument("--issuer", help="who is setting it; default your login name")
    p.set_defaults(fn=cmd_city)

    p = sub.add_parser("courtlistener", help="Turn case law lookups on or off for a case, or save your key")
    p.add_argument("sub", choices=["on", "off", "status", "key"])
    p.add_argument("case_dir", nargs="?", default=".")
    p.add_argument("--issuer", help="on/off: who is turning it on or off; default your login name")
    p.add_argument("--forget", action="store_true", help="key: remove the saved key")
    p.set_defaults(fn=cmd_courtlistener)

    p = sub.add_parser("vaquill", help="Save your Vaquill key, or see whether Vaquill search is on (paid; sends nothing)")
    p.add_argument("sub", choices=["key", "status"])
    p.add_argument("case_dir", nargs="?", default=None, help="status: also say whether Vaquill search is on for this case")
    p.add_argument("--forget", action="store_true", help="key: remove the saved key")
    p.set_defaults(fn=cmd_vaquill)

    p = sub.add_parser("search"); p.add_argument("case_dir")
    p.add_argument("query",
                   help="words to send to CourtListener: its opinion search, or with --dockets its index of "
                        "docket entries (RECAP). Narrow to courts with --court. With --provider vaquill, the words "
                        "to send to Vaquill instead")
    p.add_argument("--provider", choices=["courtlistener-free", "vaquill"], default="courtlistener-free",
                   help="courtlistener-free (default): CourtListener, free. vaquill: Vaquill's case law search, a PAID "
                        "service (a search costs 4 credits, an empty page too). It is off until a person runs "
                        "`matter.py consent activate <case folder> --scope vaquill` and types ACTIVATE, needs your "
                        "Vaquill key (`matter.py vaquill key` or VAQUILL_API_KEY), allows 25 requests a day per case, "
                        "returns one page (--limit 1 to 100) and is never retried, so a failure cannot charge twice. "
                        "A failed CourtListener search only suggests this command; it never runs it. "
                        "--auth anonymous, --dockets and --record-resolved are refused with it. Output carries "
                        "Vaquill's credit line, the credits charged, and red or yellow citator flags")
    p.add_argument("--dockets", action="store_true",
                   help="search the docket entries courts filed (orders, motions, notices: CourtListener's RECAP "
                        "index) instead of opinions. One result per entry, labelled a docket entry, not an "
                        "opinion, and never source-checked; --limit counts entries. Needs a CourtListener key. "
                        "RECAP holds only part of what courts filed, so finding nothing is not proof an entry "
                        "does not exist. Cannot be combined with --record-resolved")
    p.add_argument("--state", metavar="XX", help="--provider vaquill only: two-letter state code, e.g. MS")
    p.add_argument("--date-from", dest="date_from", metavar="YYYY-MM-DD",
                   help="--provider vaquill only: decisions on or after this day")
    p.add_argument("--date-to", dest="date_to", metavar="YYYY-MM-DD",
                   help="--provider vaquill only: decisions on or before this day")
    p.add_argument("--court", metavar="IDS",
                   help="only these courts, as CourtListener court ids separated by commas or spaces, e.g. "
                        "mssd,msnd (2 to 20 letters, digits, _ or -; ids can have capitals, as in txctapp13A). "
                        "Narrows opinion search and --dockets alike. A misspelled id mixed in with good ones is "
                        "silently ignored by CourtListener, and an id it does not know, alone, finds nothing: "
                        "check the spelling if results look too few. With --provider vaquill, give Vaquill court ids "
                        "instead (US_FED_CA5; CourtListener's ids are not translated)")
    p.add_argument("--caller", default=os.environ.get("USER", "human"))
    p.add_argument("--limit", type=int, default=5, help="how many results (Vaquill: 1 to 100, one page)")
    p.add_argument("--auth", choices=["auto", "anonymous", "authenticated"], default="auto",
                   help="auto (default): use the saved or set CourtListener key; refuses, sending nothing, when there is none. anonymous: send without a key (CourtListener now refuses keyless search)")
    p.add_argument("--record-resolved", action="store_true",
                   help="record each opinion found as a resolved authority (not source-checked); refused with --dockets")
    p.add_argument("--fresh", action="store_true",
                   help="ask CourtListener again instead of using this case's saved answer")
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("outreach")
    p.add_argument("sub", choices=["seed-demo", "draft", "manifest", "send", "respond", "ledger",
                                   "import", "shortlist", "candidates"])
    p.add_argument("case_dir")
    p.add_argument("--sha")
    p.add_argument("--issuer", default=os.environ.get("USER", "human"))
    p.add_argument("--transport", default="nosend")
    p.add_argument("--recipient")
    p.add_argument("--state")
    p.add_argument("--note", default="")
    p.add_argument("--brief")
    p.add_argument("--court")
    p.add_argument("--role")
    p.add_argument("--case-type", dest="case_type")
    p.add_argument("--issue")
    p.add_argument("--deadline")
    p.add_argument("--deadline-label", dest="deadline_label")
    p.add_argument("--fee")
    p.add_argument("--representation")
    p.add_argument("--jurisdiction")
    p.set_defaults(fn=cmd_outreach)

    p = sub.add_parser("ui", help="Open a browser UI for the cases in a folder (this computer only)")
    p.add_argument("workspace", help="a folder of case folders, or one case folder")
    p.add_argument("--operator", help="your name, recorded as the author of what you add")
    p.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: any free port)")
    p.add_argument("--no-open", action="store_true", help="print the link instead of opening the browser")
    p.add_argument("--assistant", action="store_true",
                   help="offer the assistant panel when a supported Hermes is installed")
    p.set_defaults(fn=cmd_ui)

    args = ap.parse_args()
    with store.closing_scope():  # commands hand their connection on; close them all on the way out
        args.fn(args)


if __name__ == "__main__":
    main()
