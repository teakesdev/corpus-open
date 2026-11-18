#!/usr/bin/env python3
"""matter-mcp — zero-dependency stdio MCP server exposing a matter store to any MCP client.

Set MATTER_DIR to the case workspace root before launching. Tools are deliberately
read-mostly: agents can register facts and render packets, but nothing here files or
contacts anyone. What leaves the machine goes to CourtListener: bare case cites
(matter.cite_lookup, matter.brief_check), on for every case unless a person turned that
check off, and query text (matter.search), only after a person turned search on. No tool
here can turn a check on, or undo a person's off.
"""
import contextlib
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from matterkit import ingest as ing, store, packet as pk  # noqa: E402

MATTER_DIR = os.environ.get("MATTER_DIR", os.getcwd())

TOOLS = [
    {"name": "matter.status", "description": "Counts of documents by kind, assertions by label, open deadlines, unverified authorities.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "matter.fact_add", "description": "Register an assertion with an epistemic label and optional source refs ('rel_path@locator'). Refuses sources not present in the store. In a subcase, a source may be 'parent:<rel_path>@locator': resolved against the parent matter, re-hashed, refused if it escapes the parent or no longer matches; the document is referenced, never copied.",
     "inputSchema": {"type": "object", "required": ["text", "status"],
                     "properties": {"text": {"type": "string"}, "status": {"enum": ["DOCUMENTED FACT", "ALLEGATION", "INFERENCE", "HYPOTHESIS", "UNKNOWN"]},
                                    "sources": {"type": "array", "items": {"type": "string"}}, "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
    {"name": "matter.fact_list", "description": "List assertions, optionally filtered by label, with their provenance.",
     "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}}}},
    {"name": "matter.amend_add", "description": "Queue a change for the next version of a pleading (the amendment list): what to add or change, the paragraphs it touches, why, and the facts (assertion ids) and registered documents ('rel_path@page', split on the last '@') that support it. Starts as 'proposed'. Refuses empty text, an empty target, an unknown fact id and a document that is not registered; changes nothing when it refuses. Agents only propose: approving, dropping or marking a change as in the draft is a person's decision, made with `matter.py amend set` or in the browser UI.",
     "inputSchema": {"type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string", "description": "what to add or change"},
                                    "paragraphs": {"type": "string", "description": "e.g. '¶¶ 37, 172'"},
                                    "reason": {"type": "string"},
                                    "target": {"type": "string", "description": "which pleading; default 'complaint'"},
                                    "facts": {"type": "array", "items": {"type": "string"}, "description": "assertion ids (a_...) in this case"},
                                    "sources": {"type": "array", "items": {"type": "string"}},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
    {"name": "matter.amend_list", "description": "List the amendment list with each change's status, paragraphs, text, reason, linked facts and documents, and history. status: 'open' (default: proposed + approved, approved first), 'all', or one of proposed|approved|incorporated|dropped. target limits it to one pleading. Read-only.",
     "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}, "target": {"type": "string"}}}},
    {"name": "matter.witness_add", "description": "Add a potential witness to the case's witness list: a name, or a description while the name is unknown (e.g. 'driver of the blue van across the street; name unknown'), role or affiliation, what they saw or heard (knowledge: kept in the case, never exported), a one-line disclosure-ready subjects line, the event or date window, stance (friendly|adverse|neutral|unknown), the pleading paragraphs or claims they support, leads for identifying or finding them, and the facts (assertion ids) and registered documents ('rel_path@page', split on the last '@') that point to them. Status starts at 'identified' with a name and 'unidentified' without. There is deliberately no contact-details field here: addresses and phone numbers are entered by a person with `matter.py witness set --contact` or in the browser UI and never pass through this tool. Refuses an entry with neither a name nor a description, an unknown fact id and an unregistered document; changes nothing when it refuses.",
     "inputSchema": {"type": "object",
                     "properties": {"name": {"type": "string"}, "description": {"type": "string"},
                                    "role": {"type": "string"}, "knowledge": {"type": "string"},
                                    "subjects": {"type": "string"}, "when": {"type": "string"},
                                    "stance": {"enum": ["friendly", "adverse", "neutral", "unknown"]},
                                    "supports": {"type": "string", "description": "e.g. '¶¶ 12-15; Count I'"},
                                    "facts": {"type": "array", "items": {"type": "string"}},
                                    "sources": {"type": "array", "items": {"type": "string"}},
                                    "leads": {"type": "array", "items": {"type": "string"}},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
    {"name": "matter.witness_note", "description": "Add to an existing potential witness: more leads, facts (assertion ids) or registered documents ('rel_path@page'), or fill in fields (name, description, role, knowledge, subjects, when, stance, supports). Each call writes a history row. It cannot change the status (whether someone was located, contacted or interviewed is a person's record, made with `matter.py witness set` or in the browser UI) and cannot read or write contact details.",
     "inputSchema": {"type": "object", "required": ["witness_id"],
                     "properties": {"witness_id": {"type": "string"},
                                    "name": {"type": "string"}, "description": {"type": "string"},
                                    "role": {"type": "string"}, "knowledge": {"type": "string"},
                                    "subjects": {"type": "string"}, "when": {"type": "string"},
                                    "stance": {"enum": ["friendly", "adverse", "neutral", "unknown"]},
                                    "supports": {"type": "string"},
                                    "facts": {"type": "array", "items": {"type": "string"}},
                                    "sources": {"type": "array", "items": {"type": "string"}},
                                    "leads": {"type": "array", "items": {"type": "string"}},
                                    "note": {"type": "string"},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string"}}}},
    {"name": "matter.witness_list", "description": "List potential witnesses with status, stance, what they know, leads, linked facts and documents and history. Contact details are never included (has_contact says only whether some are on file). status: 'open' (default: everyone still in play), 'all', or one status name as `matter.py witness list --help` lists them. Read-only.",
     "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}, "stance": {"type": "string"}}}},
    {"name": "matter.deadline_list", "description": "List deadlines (open only unless all=true) with confidence, verification status and owner (who must act: ours, theirs or court; null when not set). owner limits the list to one owner. Open deadlines dated before today carry overdue=true and marker '⚠ OVERDUE'.",
     "inputSchema": {"type": "object", "properties": {"all": {"type": "boolean"},
                                                      "owner": {"enum": ["ours", "theirs", "court"]}}}},
    {"name": "matter.deadline_update", "description": "Change a deadline's state (open|met|superseded|lapsed|vacated), verification, confidence, due date or owner (ours|theirs|court). A reason is required; each change appends an events row (old->new, reason, sources, actor). Sources are 'rel_path@locator' refs that must be registered documents. Refuses unknown ids, invalid values, no-op updates and unregistered sources, and changes nothing when it refuses.",
     "inputSchema": {"type": "object", "required": ["deadline_id", "reason"],
                     "properties": {"deadline_id": {"type": "string"}, "reason": {"type": "string"},
                                    "state": {"enum": ["open", "met", "superseded", "lapsed", "vacated"]},
                                    "verification": {"enum": ["verified-official", "secondary-source", "unverified"]},
                                    "confidence": {"enum": ["hard", "working-estimate"]},
                                    "due": {"type": "string", "description": "YYYY-MM-DD"},
                                    "owner": {"enum": ["ours", "theirs", "court"]},
                                    "sources": {"type": "array", "items": {"type": "string"}},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
    {"name": "matter.trigger_list", "description": "List deadlines that wait on an event and have no date yet (waiting only unless all=true): label, the event, days, rule, owner, state, and for a fired trigger its date, service and the deadline it made. owner limits the list to one owner. Read-only.",
     "inputSchema": {"type": "object", "properties": {"all": {"type": "boolean"},
                                                      "owner": {"enum": ["ours", "theirs", "court"]}}}},
    {"name": "matter.trigger_fire", "description": "The event a waiting trigger was waiting on happened on `on` (YYYY-MM-DD, not after today unless dry_run), served as `service`. Counts the days under Fed. R. Civ. P. 6(a)(1) (exclude the trigger day, count every day, roll past a Saturday, Sunday or legal holiday) and 6(d) (3 more days only for mail, clerk or consented-other service, then roll again), and inserts one deadline, working-estimate/unverified, with every counting step in its event. Requires a reason and registered, unchanged source documents. Refuses a year whose state holidays are not recorded as complete, a fired or withdrawn trigger, and a date after today; changes nothing when it refuses. dry_run=true returns the count and writes nothing (no reason or sources needed), and takes a date after today to show what an event on that day would make due. The date is computed, not checked: a person verifies it.",
     "inputSchema": {"type": "object", "required": ["trigger_id", "on", "service"],
                     "properties": {"trigger_id": {"type": "string"},
                                    "on": {"type": "string", "description": "YYYY-MM-DD the event happened"},
                                    "service": {"enum": ["mail", "clerk", "consented-other", "email", "ecf", "hand",
                                                         "none"],
                                                "description": "how the paper was served; none: the period runs from the event itself"},
                                    "reason": {"type": "string"},
                                    "sources": {"type": "array", "items": {"type": "string"}},
                                    "dry_run": {"type": "boolean"},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
    {"name": "matter.packet_render", "description": "Render the counsel packet markdown at a given layer (30s | 3min | 15min). Read-only; returns text.",
     "inputSchema": {"type": "object", "properties": {"layer": {"type": "string"}}}},
    {"name": "matter.cite_extract", "description": "Local citation extraction (RFC 0001 §2.2/§2.3): stdlib parser, zero network, no adapter imports reachable; needs no consent grant. Records rows with character offsets keyed to the parsed text's sha256; unparsed section fragments are first-class extraction-failed rows, never dropped.",
     "inputSchema": {"type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string"},
                                    "document_sha256": {"type": "string"}}}},
    {"name": "matter.ingest_path", "description": "Hash and register one path that must resolve inside MATTER_DIR. Refuses path escape. Returns added/skipped/excluded, notes (why each excluded file was left out) and recorded_as (the case-relative name facts cite). No network.",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string"}}}},
    {"name": "matter.verify", "description": "Re-hash the store against files under MATTER_DIR. Returns absolute root= plus ok/changed/missing. MISSING/CHANGED is a blocker. No network.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "matter.hold_render", "description": "Render one custodian notice packet by notice_id (all correspondence kinds). Only DOCUMENTED FACT and UNKNOWN assertion rows; HYPOTHESIS omitted. Validates source hashes. Read-only, nosend; no approval or mailing writes.",
     "inputSchema": {"type": "object", "required": ["notice_id"],
                     "properties": {"notice_id": {"type": "string"}}, "additionalProperties": False}},
    {"name": "matter.brief_check", "description": "Check a draft brief (Markdown, text, Word .docx or PDF inside MATTER_DIR; findings are located as para. N, fn. N or p. N:LINE for Word and PDF): every record cite (Doc. 16 at 2), pleading cite (Compl. ¶ 59), authority, quotation and fact tag is tied to a hash-verified source in the store or flagged. It also checks each case cite on CourtListener: a saved answer first, else at most one request that sends only the bare citations (e.g. '550 U.S. 544'), never the draft's text, else the cite is marked NOT VERIFIED with the reason (turned off for the case, no CourtListener key, offline, a network error, the daily limit). A cite CourtListener does not have, or that names a different case there, blocks. offline=true sends nothing. It never writes the store; it may add CourtListener's answers and a hash-only request log to the case's .matter folder. Returns the report; first line gives exit=0 (all tied), 1 (blocking), 2 (needs a human). Tied to a source or found on CourtListener is not legal correctness or good law.",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string"}, "pdftotext": {"type": "boolean"},
                                    "mode": {"type": "string", "enum": ["brief", "complaint"], "description": "complaint: allegations need no record cite"},
                                    "offline": {"type": "boolean", "description": "send nothing to CourtListener; cites with no saved answer are NOT VERIFIED (default false)"}}}},
    {"name": "matter.rules_show", "description": "Text of a rule or subsection from a rules pack attached to this matter (.matter/rules.json), with the pack id, version and current-as-of date. Cite as 'L.U.Civ.R. 7(b)(4)', 'Fed. R. Civ. P. 15(a)(2)', 'Local Rule 7(b)(4)' or an anchor id. A bare 'Rule 15' names no rule set: it lists every attached pack that has it and picks none unless `pack` is given. Derived text, not the official copy. Read-only. No network.",
     "inputSchema": {"type": "object", "required": ["cite"],
                     "properties": {"cite": {"type": "string"}, "pack": {"type": "string", "description": "pack id"}}}},
    {"name": "matter.correspondence_list", "description": "Read the custodian notice ledger, including status, exhibit hashes, confirmation dates, and receipt evidence. No network.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "matter.caselaw_status", "description": "Which lookups are on for this case, today's use against each daily limit, and whether a CourtListener key is saved. Case cite checking (bare case cites to CourtListener) and statute and code cite checking (bare cites to Corpus, corpuslaw.us) are on for every case unless a person turned them off; case law search (query words to CourtListener) is on only when a person turned it on. The text says exactly how the person turns each on or off: tell them that in plain words. Read-only. No network.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "matter.search", "description": "Search CourtListener's case law (court opinions) for a question or phrase, e.g. 'inherent authority to manage docket'. Sends only the query text; returns case names, citations, CourtListener links and snippets. Results are leads, not good law and not source-checked: read the opinion before relying on one. Needs case law search turned on by the person: it is off by default (if off, the reply explains how; pass that on). Uses the saved CourtListener key when there is one. A search asked before is answered from the case's saved lookups: nothing is sent and it works even with lookups off.",
     "inputSchema": {"type": "object", "required": ["query"],
                     "properties": {"query": {"type": "string"},
                                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "default 5"},
                                    "fresh": {"type": "boolean", "description": "ask CourtListener again instead of using the answer saved in this case (default false)"}}}},
    {"name": "matter.cite_lookup", "description": "Check every case citation in a Markdown or text draft inside MATTER_DIR against CourtListener: is each cite real, and does the case name match? Sends only the bare citations (e.g. '550 U.S. 544'), never the draft's text. Returns the report; first line gives exit=0 (all found and matching), 1 (a cite not found or a name differs: check by hand), 2 (needs a human). record=true adds found cases to the matter's authorities as 'resolved' (not good law). Case cite checking is on for every case unless a person turned it off; it needs a CourtListener key (if it is off or there is no key, the reply explains how; pass that on). One request covers a whole short draft; max_requests above 1 waits about a minute between requests. Cites CourtListener answered before come from the case's saved lookups and are not sent again.",
     "inputSchema": {"type": "object", "required": ["path"],
                     "properties": {"path": {"type": "string"},
                                    "max_requests": {"type": "integer", "minimum": 1, "maximum": 3, "description": "default 1"},
                                    "record": {"type": "boolean"},
                                    "fresh": {"type": "boolean", "description": "ask CourtListener again instead of using the answer saved in this case (default false)"},
                                    "created_by": {"type": "string"},
                                    "directed_by": {"type": "string", "description": "Person who directed the agent to do this work (not an approval). Requires created_by 'agent:<model>'."}}}},
]


def _resolve_in_matter(path: str) -> str:
    """Resolve path inside MATTER_DIR. Relative paths are joined to the matter root, not cwd."""
    if not path:
        raise ValueError("path required")
    abs_matter = ing.abs_path(MATTER_DIR)
    candidate = ing.resolve_in_matter(path, abs_matter)
    if candidate is None:
        raise ValueError("path escapes MATTER_DIR")
    if candidate == abs_matter:
        raise ValueError("that is the case folder itself (MATTER_DIR); name a folder or a file in it")
    try:
        ing.to_rel_path(candidate, abs_matter)
    except ValueError as e:
        raise ValueError("path escapes MATTER_DIR") from e
    return candidate


def _readable_in_matter(path: str) -> str:
    """_resolve_in_matter for a file the server reads: a link is followed only when its target is
    inside MATTER_DIR too, so a link in the case cannot read a file from elsewhere on the disk."""
    candidate = _resolve_in_matter(path)
    if not ing.reads_inside(candidate, MATTER_DIR):
        raise ValueError(f"{path} is a link to a file outside MATTER_DIR, so it is not read")
    return candidate


def _off_reply(err, on) -> str:
    """Lookups refused (off, a limit reached, no key): say so in words the agent can pass on. `on` is
    whether the check asked for is on for the case; when it is off, the status says why and how."""
    from matterkit import caselaw
    why = f" {err}" if on(MATTER_DIR) else ""
    return f"Nothing was sent.{why}\n\n{caselaw.describe(MATTER_DIR)}"


def call(name: str, args: dict):
    if name == "matter.verify":
        abs_matter = os.path.abspath(MATTER_DIR)
        if not os.path.isdir(abs_matter):
            return f"root={abs_matter}\nerror: MATTER_DIR is not a directory"
        conn = store.connect(MATTER_DIR)
        ok, bad, missing, failures = ing.verify_integrity(conn, MATTER_DIR)
        lines = [f"root={abs_matter}",
                 f"integrity: {ok} ok · {bad} changed · {missing} missing"]
        for kind, path in failures:
            lines.append(f"  {kind}: {path}")
        return "\n".join(lines)
    if name == "matter.ingest_path":
        candidate = _resolve_in_matter(args.get("path", ""))
        conn = store.connect(MATTER_DIR)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):  # ingest prints "! ..." notes; stdout is the JSON-RPC channel
            added, skipped, excluded = ing.ingest_paths(conn, MATTER_DIR, [candidate])
        sys.stderr.write(said.getvalue())
        # notes say why each excluded file was left out; recorded_as is the name facts cite.
        return json.dumps({"added": added, "skipped": skipped, "excluded": excluded,
                           "notes": ing.case_relative_notes(said.getvalue(), MATTER_DIR),
                           "recorded_as": ing.recorded_name(conn, MATTER_DIR, candidate)})
    if name == "matter.brief_check":
        from matterkit import briefcheck
        cites = briefcheck.CiteCheck(caller_id="agent", offline=bool(args.get("offline")))
        with contextlib.redirect_stdout(sys.stderr):  # stdout is the JSON-RPC channel
            report = briefcheck.check(MATTER_DIR, _readable_in_matter(args["path"]),
                                      use_pdftotext=args.get("pdftotext", True), mode=args.get("mode", "brief"),
                                      cites=cites)
        return f"exit={report.exit_code} · {report.summary()}\n\n{report.render()}"
    if name == "matter.rules_show":
        from matterkit import rules
        code, text = rules.show(MATTER_DIR, args.get("cite", ""), args.get("pack"))
        if code == 1:
            raise ValueError(text)
        return text
    if name == "matter.caselaw_status":
        from matterkit import caselaw
        return caselaw.describe(MATTER_DIR)
    if name == "matter.search":
        from matterkit import caselaw
        from matterkit.consent import ConsentError
        query = (args.get("query") or "").strip()
        if not query:
            raise ValueError("query required")
        limit = max(1, min(int(args.get("limit") or 5), 20))
        try:
            rows = caselaw.search(MATTER_DIR, "agent", query, limit=limit, fresh=bool(args.get("fresh")))
        except ConsentError as e:
            return _off_reply(e, caselaw.search_on)
        saved = rows and rows[0].provenance.get("saved")
        out = [f"{len(rows)} CourtListener result(s) for {query!r} (leads only: not source-checked, not good law)"
               + (f"; saved in this case {str(rows[0].provenance.get('retrieved_at'))[:10]}, nothing sent"
                  " (fresh=true asks again)" if saved else "")]
        for r in rows:
            out.append(f"- {r.name}, {r.citation} ({r.effective_date or 'date unknown'}) {r.provenance.get('url')}")
            if r.snippet:
                out.append(f"  {r.snippet[:300]}")
        return "\n".join(out)
    if name == "matter.cite_lookup":
        from matterkit import caselaw, citelookup
        from matterkit.consent import ConsentError
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        path = _readable_in_matter(args.get("path", ""))
        if not os.path.isfile(path):
            raise ValueError(f"no such draft: {args.get('path')}")
        max_requests = max(1, min(int(args.get("max_requests") or 1), 3))
        try:
            with contextlib.redirect_stdout(sys.stderr):
                report = caselaw.lookup_draft(MATTER_DIR, path, "agent", max_requests=max_requests,
                                             fresh=bool(args.get("fresh")))
        except ConsentError as e:
            return _off_reply(e, caselaw.cite_check_on)
        if args.get("record"):
            report.recorded = citelookup.record(store.connect(MATTER_DIR), report.results, by)
        return f"exit={report.exit_code} · {report.summary()}\n\n{report.render()}"
    conn = store.connect(MATTER_DIR)
    if name == "matter.status":
        return pk.status_report(conn, MATTER_DIR)
    if name == "matter.fact_add":
        from matterkit import facts
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        # raises -> isError, nothing written: invalid label, empty text, an uncitable parent: ref
        r = facts.add(conn, MATTER_DIR, args["text"], args.get("status", "UNKNOWN"), args.get("sources", []), by)
        warn = "\n⚠ UNSUPPORTED — no recognized sources." if r["unsupported"] else ""
        bad = f"\n⚠ Unrecognized source refs ignored: {r['unrecognized']}" if r["unrecognized"] else ""
        return (f"{r['id']} [{r['status']}] by {r['created_by']}{warn}{bad}"
                + "".join(f"\n  ↳ {note}" for note in r["notes"]))
    if name == "matter.fact_list":
        from matterkit import facts
        out = [{"id": f["id"], "status": f["status"], "text": f["text"],
                "supported": not f["unsupported"],
                "sources": [x["rel_path"] + (f"@{x['locator']}" if x["locator"] else "") for x in f["sources"]]}
               for f in facts.list_(conn, args.get("status"))]
        return json.dumps(out, indent=1)
    if name == "matter.amend_add":
        from matterkit import amendments
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        sources = args.get("sources") or []
        if not isinstance(sources, list):
            raise ValueError("sources must be a list of 'rel_path@page' strings")
        documents = [amendments.resolve_source(conn, ref) for ref in sources]  # raises -> isError, nothing written
        r = amendments.add(conn, args.get("text"), args.get("paragraphs"), args.get("reason"),
                           args.get("target", amendments.DEFAULT_TARGET), args.get("facts") or [], documents, by,
                           matter_dir=MATTER_DIR)  # raises SubcaseError (-> isError) if a parent: reference changed
        return f"{r['id']} [{r['status_label']}] by {r['created_by']}"
    if name == "matter.amend_list":
        from matterkit import amendments
        return json.dumps(amendments.list_(conn, args.get("status", "open"), args.get("target")), indent=1)
    if name in ("matter.witness_add", "matter.witness_note"):
        from matterkit import witnesses as wi
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        if "contact" in args:
            raise ValueError("contact details are entered by a person (matter.py witness set --contact or the "
                             "browser UI), never through this tool")
        for key in ("sources", "facts", "leads"):
            if not isinstance(args.get(key) or [], list):
                raise ValueError(f"{key} must be a list")
        documents = [wi.resolve_source(conn, ref) for ref in args.get("sources") or []]  # raises -> isError
        if name == "matter.witness_add":
            w = wi.add(conn, args.get("name"), args.get("description"), args.get("role"), args.get("knowledge"),
                       args.get("subjects"), args.get("when"), args.get("stance"), args.get("supports"), None,
                       args.get("facts") or [], documents, args.get("leads") or [], None, by, matter_dir=MATTER_DIR)
        else:
            if "status" in args:
                raise ValueError("a witness's status is a person's record: use matter.py witness set or the browser UI")
            keys = {"name": "name", "description": "description", "role": "role", "knowledge": "knowledge",
                    "subjects": "subjects", "when": "when_text", "stance": "stance", "supports": "supports"}
            fields = {field: args[k] for k, field in keys.items() if k in args}
            w = wi.update(conn, args.get("witness_id"), by, None, args.get("note"), fields, args.get("facts") or [],
                          documents, args.get("leads") or [], matter_dir=MATTER_DIR)
        return f"{w['id']} [{w['status_label']}] {w['display_name']} by {w['history'][-1]['recorded_by']}"
    if name == "matter.witness_list":
        from matterkit import witnesses as wi
        return json.dumps(wi.list_(conn, args.get("status", "open"), args.get("stance")), indent=1)
    if name == "matter.deadline_list":
        from matterkit import deadlines as dl
        rows = []
        for r in dl.select(conn, include_closed=bool(args.get("all")), owner=args.get("owner")):
            od = dl.is_overdue(r["due_date"], r["state"])
            rows.append(dict(r, overdue=od, marker=dl.OVERDUE_MARK if od else None))
        return json.dumps(rows, indent=1)
    if name == "matter.deadline_update":
        from matterkit import deadlines as dl
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        dl.update(conn, MATTER_DIR, args.get("deadline_id"), args.get("reason"), by, state=args.get("state"),
                  verification=args.get("verification"), confidence=args.get("confidence"),
                  due=args.get("due"), sources=args.get("sources") or [], owner=args.get("owner"))
        return f"deadline {args['deadline_id']} updated by {by}; events row recorded"
    if name == "matter.trigger_list":
        from matterkit import triggers
        rows = triggers.select(conn, include_closed=bool(args.get("all")), owner=args.get("owner"))
        return json.dumps([dict(r) for r in rows], indent=1)
    if name == "matter.trigger_fire":
        from matterkit import triggers
        by = store.attribution(args.get("created_by"), args.get("directed_by"), default="agent")  # raises -> isError
        sources = args.get("sources") or []
        if not isinstance(sources, list):
            raise ValueError("sources must be a list of 'rel_path@locator' strings")
        did, due, steps = triggers.fire(conn, MATTER_DIR, args.get("trigger_id"), args.get("on"), args.get("service"),
                                        sources, args.get("reason"), by, dry_run=bool(args.get("dry_run")))
        head = (f"dry run: the last day would be {due.isoformat()}; nothing was written" if did is None else
                f"deadline {did} registered: {due.isoformat()} (working-estimate/unverified: computed, not checked)")
        return head + "\n" + "\n".join(f"- {s}" for s in steps)
    if name == "matter.packet_render":
        return pk.packet(conn, MATTER_DIR, layer=args.get("layer", "3min"))
    if name == "matter.hold_render":
        from matterkit import correspondence
        return correspondence.render_packet(conn, MATTER_DIR, args["notice_id"])
    if name == "matter.correspondence_list":
        from matterkit import correspondence
        return correspondence.ledger(conn)
    if name == "matter.cite_extract":
        from matterkit import citations
        text = args.get("text", "")
        rows = citations.extract_citations(
            text, document_sha256=args.get("document_sha256"))
        citations.record_extractions(conn, rows)
        return json.dumps(rows, indent=1)
    raise ValueError(f"unknown tool: {name}")


def handle(req: dict) -> dict:
    method = req.get("method")
    rid = req.get("id")
    def result(res): return {"jsonrpc": "2.0", "id": rid, "result": res}
    if method == "initialize":
        return result({"protocolVersion": req["params"].get("protocolVersion", "2025-06-18"),
                       "capabilities": {"tools": {}},
                       "serverInfo": {"name": "matter-kit", "version": "0.1.0"}})
    if method == "notifications/initialized":
        return {}
    if method == "tools/list":
        return result({"tools": TOOLS})
    if method == "tools/call":
        params = req.get("params", {})
        try:
            text = call(params["name"], params.get("arguments", {}))
            return result({"content": [{"type": "text", "text": str(text)}]})
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": rid,
                    "result": {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}}
    if method == "ping":
        return result({})
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method: {method}"}}


if __name__ == "__main__":
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle(json.loads(line))
        except Exception as e:  # noqa: BLE001
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}
        if resp:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
