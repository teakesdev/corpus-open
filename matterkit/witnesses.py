"""Potential witnesses: a per-case list of people who may know something, named or not yet named.

A witness is often known only by description at first ("the driver of the blue van parked across
the street; name unknown"). An entry records who they are (a name, a description, or
both), their role or affiliation, what they saw or heard, when, which way they are likely to lean
(friendly, adverse, neutral, unknown), which pleading paragraphs or claims they bear on, the facts
(assertion ids) and registered documents (with a page or place) that point to them, leads for
finding them, and where the effort to reach them stands:

    unidentified -> identified -> located -> contacted -> interviewed, or declined / unavailable

Every change writes a history row (who, when, what changed, optional note). Nothing is deleted.

Two kinds of text are kept apart on purpose:
- `knowledge` is the working account of what the person saw or heard. It stays in the case.
- `subjects` is the short, disclosure-ready line ("what the officers said at the corner that evening").
  `disclosure_markdown` prints only names, roles and subjects, never `knowledge`, leads, stance,
  status, links or contact details.

Contact details (address, phone, who knows where they are) live in their own table,
`witness_contacts`, and are read only by `get_contact`. `list_`, `get`, the MCP tools and every
export leave them out; an entry says only whether contact details are on file.

The CLI, the MCP server and the web UI all call these functions, so a change is refused or
accepted the same way wherever it is entered. A refusal writes nothing. Additive tables only
(store.SCHEMA); no existing table changes. Readers work on a store that predates the tables and
report nothing.
"""
import json
from collections.abc import Iterable

from . import subcase
from .amendments import AmendmentError, resolve_source as _resolve_source
from .store import new_id, now_iso

STATUSES = ("unidentified", "identified", "located", "contacted", "interviewed", "declined", "unavailable")
CLOSED = ("declined", "unavailable")
OPEN = tuple(s for s in STATUSES if s not in CLOSED)
NEEDS_NAME = ("identified", "located", "contacted", "interviewed", "declined")  # you can't reach someone unnamed
LABELS = {"unidentified": "Not yet identified", "identified": "Identified", "located": "Located",
          "contacted": "Contacted", "interviewed": "Interviewed", "declined": "Declined",
          "unavailable": "Unavailable"}
STANCES = ("friendly", "adverse", "neutral", "unknown")
MAX_LINE = 200
TABLES = ("witnesses", "witness_links", "witness_leads", "witness_history")
CONTACT_TABLE = "witness_contacts"
_FILTERS = ", ".join(("open", "all") + STATUSES)
# Fields a person or an agent may change with `update`. Contact details are handled apart.
LINE_FIELDS = ("name", "role", "when_text", "supports", "subjects")
TEXT_FIELDS = ("description", "knowledge")
FIELDS = LINE_FIELDS + TEXT_FIELDS + ("stance",)


class WitnessError(AmendmentError):
    """A refused witness operation; nothing was written. `kind` is "not-found" for an unknown id."""


# -- checking input (no database access) --

def _one_line(value, what):
    if value is None:
        return None
    if not isinstance(value, str):
        raise WitnessError(f"{what} must be text")
    value = value.strip()
    if not value:
        return None
    if len(value) > MAX_LINE or "\n" in value or "\r" in value:
        raise WitnessError(f"{what} must be one short line (at most {MAX_LINE} characters)")
    return value


def _text(value, what):
    if value is None:
        return None
    if not isinstance(value, str):
        raise WitnessError(f"{what} must be text")
    return value.strip() or None


def _clean(field, value):
    what = field.replace("_text", "").replace("_", " ")
    if field == "stance":
        return _stance(value)
    if field in LINE_FIELDS:
        return _one_line(value, what)
    return _text(value, what)


def _stance(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return "unknown"
    if isinstance(value, str) and value.strip().lower() in STANCES:
        return value.strip().lower()
    raise WitnessError(f"invalid stance '{value}' — use one of: {', '.join(STANCES)}")


def _status(value):
    if isinstance(value, str) and value.strip().lower() in STATUSES:
        return value.strip().lower()
    raise WitnessError(f"invalid status '{value}' — use one of: {', '.join(STATUSES)}")


def _filter(value):
    if isinstance(value, str):
        v = value.strip().lower()
        if v == "open":
            return OPEN
        if v == "all":
            return STATUSES
        if v in STATUSES:
            return (v,)
    raise WitnessError(f"invalid filter '{value}' — use one of: {_FILTERS}")


def _by(value):
    if not isinstance(value, str) or not value.strip():
        raise WitnessError("who is making this change is missing")
    return value


def _ids(values, what):
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise WitnessError(f"{what} must be a list of ids")
    out = []
    for v in values:
        if not isinstance(v, str) or not v.strip():
            raise WitnessError(f"each of {what} must be an id")
        if v not in out:
            out.append(v)
    return out


def _leads(values):
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise WitnessError("leads must be a list of short notes")
    out = []
    for v in values:
        v = _text(v, "a lead")
        if v and v not in out:
            out.append(v)
    return out


def _doc_links(documents):
    if isinstance(documents, (str, bytes, dict)) or not isinstance(documents, Iterable):
        raise WitnessError("documents must be a list of (document id, page or place) pairs")
    out = []
    for entry in documents:
        if isinstance(entry, dict):
            doc_id, locator = entry.get("document_id"), entry.get("locator")
        elif isinstance(entry, (tuple, list)) and len(entry) == 2:
            doc_id, locator = entry
        else:
            raise WitnessError("each document must be a (document id, page or place) pair "
                               "or {\"document_id\", \"locator\"}")
        if not isinstance(doc_id, str) or not doc_id.strip():
            raise WitnessError("a document id is missing")
        link = (doc_id, _one_line(locator, "a document's page or place"))
        if link not in out:
            out.append(link)
    return out


def resolve_source(conn, ref):
    """'rel_path@page' -> (document id, page) for a registered document (see amendments.resolve_source)."""
    try:
        return _resolve_source(conn, ref)
    except WitnessError:
        raise
    except AmendmentError as e:
        raise WitnessError(str(e)) from None


# -- reading --

def _has_tables(conn):
    found = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN (?,?,?,?)",
                         TABLES).fetchall()[0][0]
    return found == len(TABLES)


def _has_contact_table(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                             (CONTACT_TABLE,)).fetchall())


def _has_contact(conn, wid):
    if not _has_contact_table(conn):
        return False
    return bool(conn.execute("SELECT 1 FROM witness_contacts WHERE witness_id=? AND contact IS NOT NULL",
                             (wid,)).fetchall())


def _links(conn, wid):
    fact_rows = conn.execute(
        "SELECT l.ref, a.text, a.status FROM witness_links l LEFT JOIN assertions a ON a.id=l.ref"
        " WHERE l.witness_id=? AND l.kind='fact' ORDER BY l.rowid", (wid,)).fetchall()
    doc_rows = conn.execute(
        "SELECT l.ref, d.rel_path, l.locator FROM witness_links l LEFT JOIN documents d ON d.id=l.ref"
        " WHERE l.witness_id=? AND l.kind='document' ORDER BY l.rowid", (wid,)).fetchall()
    return {"facts": [{"id": r[0], "text": r[1], "label": r[2]} for r in fact_rows],
            "documents": [{"id": r[0], "rel_path": r[1], "locator": r[2]} for r in doc_rows]}


def _lead_rows(conn, wid):
    rows = conn.execute("SELECT text, created_by, created_at FROM witness_leads WHERE witness_id=?"
                        " ORDER BY created_at, rowid", (wid,)).fetchall()
    return [{"text": r[0], "created_by": r[1], "created_at": r[2]} for r in rows]


def _history(conn, wid):
    rows = conn.execute(
        "SELECT from_status, to_status, changes, note, recorded_by, created_at FROM witness_history"
        " WHERE witness_id=? ORDER BY created_at, rowid", (wid,)).fetchall()
    return [{"from_status": r[0], "to_status": r[1], "changes": json.loads(r[2] or "[]"), "note": r[3],
             "recorded_by": r[4], "created_at": r[5]} for r in rows]


def display_name(w):
    """The name, or 'Unidentified: <description>' for someone not yet named."""
    if w.get("name"):
        return w["name"]
    return f"Unidentified: {w.get('description') or '(no description)'}"


def _item(conn, row):
    w = {k: row[k] for k in ("id", "name", "description", "role", "knowledge", "subjects", "when_text",
                             "stance", "supports", "status", "created_by", "created_at", "updated_at")}
    w["status_label"] = LABELS.get(w["status"], w["status"])
    w["display_name"] = display_name(w)
    w["has_contact"] = _has_contact(conn, row["id"])
    w["leads"] = _lead_rows(conn, row["id"])
    w["links"] = _links(conn, row["id"])
    w["history"] = _history(conn, row["id"])
    return w


def get(conn, wid):
    """One witness with links, leads and history, without contact details; or None."""
    if not _has_tables(conn) or not isinstance(wid, str):
        return None
    row = conn.execute("SELECT * FROM witnesses WHERE id=?", (wid,)).fetchall()
    return _item(conn, row[0]) if row else None


def get_contact(conn, wid):
    """The contact details on file for one witness, or None. The only reader of witness_contacts."""
    if not _has_contact_table(conn):
        return None
    row = conn.execute("SELECT contact FROM witness_contacts WHERE witness_id=?", (wid,)).fetchall()
    return row[0][0] if row else None


def list_(conn, status="open", stance=None):
    """Witnesses without contact details. `status` is "open" (everyone not declined or unavailable),
    "all", or one exact status; `stance` limits the list to one stance. Ordered by how far along the
    effort is (interviewed first, unidentified last among the open ones), then by when they were
    added. Returns [] on a store that predates the tables."""
    wanted = _filter(status)
    stance = None if stance is None else _stance(stance)
    if not _has_tables(conn):
        return []
    sql = "SELECT * FROM witnesses WHERE status IN (%s)" % ",".join("?" * len(wanted))
    params = list(wanted)
    if stance is not None:
        sql += " AND stance=?"
        params.append(stance)
    order = " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(
        ("interviewed", "contacted", "located", "identified", "unidentified", "declined", "unavailable")))
    sql += f" ORDER BY CASE status {order} END, created_at, rowid"
    return [_item(conn, r) for r in conn.execute(sql, params).fetchall()]


def counts(conn):
    """{status: n} for every status plus "open". All zero on a store that predates the tables."""
    out = dict.fromkeys(STATUSES, 0)
    if _has_tables(conn):
        for r in conn.execute("SELECT status, COUNT(*) FROM witnesses GROUP BY status").fetchall():
            out[r[0]] = r[1]
    out["open"] = sum(out[s] for s in OPEN)
    return out


# -- writing --

def _begin(conn):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _check_refs(conn, fact_ids, doc_links):
    for fid in fact_ids:
        if not conn.execute("SELECT 1 FROM assertions WHERE id=?", (fid,)).fetchall():
            raise WitnessError(f"unknown fact {fid} — link only facts recorded in this case")
    for doc_id, _ in doc_links:
        if not conn.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchall():
            raise WitnessError(f"unknown document {doc_id} — link only documents registered in this case")


def _write_links(conn, wid, fact_ids, doc_links):
    have = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT kind, ref, locator FROM witness_links WHERE witness_id=?", (wid,)).fetchall()}
    added = 0
    for fid in fact_ids:
        if ("fact", fid, None) not in have:
            conn.execute("INSERT INTO witness_links (witness_id,kind,ref,locator) VALUES (?,'fact',?,NULL)", (wid, fid))
            added += 1
    for doc_id, locator in doc_links:
        if ("document", doc_id, locator) not in have:
            conn.execute("INSERT INTO witness_links (witness_id,kind,ref,locator) VALUES (?,'document',?,?)",
                         (wid, doc_id, locator))
            added += 1
    return added


def _write_leads(conn, wid, leads, by, when):
    have = {r[0] for r in conn.execute("SELECT text FROM witness_leads WHERE witness_id=?", (wid,)).fetchall()}
    new = [t for t in leads if t not in have]
    for t in new:
        conn.execute("INSERT INTO witness_leads (id,witness_id,text,created_by,created_at) VALUES (?,?,?,?,?)",
                     (new_id("wl_"), wid, t, by, when))
    return len(new)


def _write_contact(conn, wid, contact, by, when):
    conn.execute("INSERT INTO witness_contacts (witness_id,contact,updated_by,updated_at) VALUES (?,?,?,?)"
                 " ON CONFLICT(witness_id) DO UPDATE SET contact=excluded.contact,"
                 " updated_by=excluded.updated_by, updated_at=excluded.updated_at", (wid, contact, by, when))


def add(conn, name=None, description=None, role=None, knowledge=None, subjects=None, when_text=None,
        stance=None, supports=None, status=None, facts=(), documents=(), leads=(), contact=None, by="human",
        matter_dir=None):
    """Add a potential witness. Needs a name or a description (or both). `status` defaults to
    "identified" when there is a name and "unidentified" when there is not; a status that means
    someone was reached (identified, located, contacted, interviewed, declined) needs a name.
    `facts` are assertion ids; `documents` are (document id, page) pairs or {"document_id",
    "locator"}; `leads` are notes on how to find or identify the person; `contact` is stored apart
    and never listed or exported. `by` is the store.attribution value. `matter_dir`, given,
    re-hashes a subcase's parent: reference before anything is written (as amendments.add does).
    Returns the new entry as `get` would."""
    name = _one_line(name, "name")
    description = _text(description, "description")
    if not name and not description:
        raise WitnessError("say who this is: a name, or a description if the name is not known yet")
    fields = {"name": name, "description": description, "role": _one_line(role, "role"),
              "knowledge": _text(knowledge, "what they saw or heard"), "subjects": _one_line(subjects, "subjects"),
              "when_text": _one_line(when_text, "when"), "stance": _stance(stance),
              "supports": _one_line(supports, "supports")}
    status = _status(status) if status is not None and str(status).strip() else (
        "identified" if name else "unidentified")
    if status in NEEDS_NAME and not name:
        raise WitnessError(f"'{status}' needs a name — add the name once it is known, or keep the status unidentified")
    fact_ids, doc_links, lead_list = _ids(facts, "facts"), _doc_links(documents), _leads(leads)
    contact = _text(contact, "contact details")
    by = _by(by)
    if matter_dir is not None and doc_links:
        subcase.resolve_parent_sources(matter_dir, [{"document_id": d} for d, _ in doc_links], conn)
    wid, when = new_id("w_"), now_iso()
    with conn:
        _begin(conn)
        _check_refs(conn, fact_ids, doc_links)
        conn.execute("INSERT INTO witnesses (id,name,description,role,knowledge,subjects,when_text,stance,supports,"
                     "status,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (wid, *(fields[k] for k in ("name", "description", "role", "knowledge", "subjects",
                                                 "when_text", "stance", "supports")), status, by, when))
        _write_links(conn, wid, fact_ids, doc_links)
        _write_leads(conn, wid, lead_list, by, when)
        if contact:
            _write_contact(conn, wid, contact, by, when)
        conn.execute("INSERT INTO witness_history (id,witness_id,from_status,to_status,changes,note,recorded_by,"
                     "created_at) VALUES (?,?,NULL,?,?,NULL,?,?)", (new_id("wh_"), wid, status, "[]", by, when))
    return get(conn, wid)


_UNSET = object()


def update(conn, wid, by="human", status=None, note=None, fields=None, facts=(), documents=(), leads=(),
           contact=_UNSET, matter_dir=None):
    """Change a witness: a new status, new values for `fields` (a dict over FIELDS; None or "" clears
    a field), more facts, documents and leads (added, never removed), and the contact details
    (`contact` None or "" clears them). One history row records the status move, the names of the
    fields that changed with their old and new values, "leads +n", "links +n", and "contact details
    updated" without the details. Refuses an unknown id (kind "not-found"), a change that changes
    nothing, a status that needs a name when there is none, and an entry left with neither a name
    nor a description. Returns the entry as `get` would."""
    if not isinstance(wid, str) or not wid:
        raise WitnessError(f"no witness with id '{wid}'", kind="not-found")
    fields = dict(fields or {})
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown:
        raise WitnessError(f"unknown field(s): {', '.join(unknown)} — use: {', '.join(FIELDS)}")
    clean = {k: _clean(k, v) for k, v in fields.items()}
    new_status = _status(status) if status is not None and str(status).strip() else None
    note = _text(note, "note")
    fact_ids, doc_links, lead_list = _ids(facts, "facts"), _doc_links(documents), _leads(leads)
    if contact is not _UNSET:
        contact = _text(contact, "contact details")
    by = _by(by)
    if matter_dir is not None and doc_links:
        subcase.resolve_parent_sources(matter_dir, [{"document_id": d} for d, _ in doc_links], conn)
    with conn:
        _begin(conn)
        row = conn.execute("SELECT * FROM witnesses WHERE id=?", (wid,)).fetchall() if _has_tables(conn) else []
        if not row:
            raise WitnessError(f"no witness with id '{wid}' in this case", kind="not-found")
        row = row[0]
        changes = [{"field": k, "from": row[k], "to": v} for k, v in clean.items() if row[k] != v]
        after = {k: row[k] for k in FIELDS}
        after.update({c["field"]: c["to"] for c in changes})
        if not after["name"] and not after["description"]:
            raise WitnessError("an entry needs a name or a description; keep one of them")
        current = row["status"]
        to = new_status or current
        if to in NEEDS_NAME and not after["name"]:
            raise WitnessError(f"'{to}' needs a name — give the name in the same change")
        _check_refs(conn, fact_ids, doc_links)
        when = now_iso()
        marks = []
        n_leads = _write_leads(conn, wid, lead_list, by, when)
        if n_leads:
            marks.append({"field": "leads", "added": n_leads})
        n_links = _write_links(conn, wid, fact_ids, doc_links)
        if n_links:
            marks.append({"field": "links", "added": n_links})
        if contact is not _UNSET and contact != get_contact(conn, wid):
            _write_contact(conn, wid, contact, by, when)
            marks.append({"field": "contact", "note": "contact details updated" if contact else "contact details cleared"})
        if to == current and not changes and not marks:
            raise WitnessError(f"nothing to change — {wid} already says that")
        if changes or to != current:
            sets = [f"{c['field']}=?" for c in changes] + ["status=?", "updated_at=?"]
            moved = conn.execute(f"UPDATE witnesses SET {', '.join(sets)} WHERE id=? AND status=?",
                                 [c["to"] for c in changes] + [to, when, wid, current])
            if moved.rowcount != 1:
                raise WitnessError(f"{wid} was changed by someone else just now — look at the list again")
        else:
            conn.execute("UPDATE witnesses SET updated_at=? WHERE id=?", (when, wid))
        conn.execute("INSERT INTO witness_history (id,witness_id,from_status,to_status,changes,note,recorded_by,"
                     "created_at) VALUES (?,?,?,?,?,?,?,?)",
                     (new_id("wh_"), wid, current, to, json.dumps(changes + marks, ensure_ascii=False), note, by, when))
    return get(conn, wid)


# -- export --

def disclosure_markdown(conn, include_unidentified=False, stances=None, case_title=None, today=None):
    """Markdown for a Rule 26(a)(1)(A)(i)-style list: each person's name, role or affiliation and the
    subjects of what they know. Never prints `knowledge`, leads, stance, status, links, who added
    the entry, or contact details. Declined and unavailable people are listed (they may still know
    something); unidentified ones only with `include_unidentified`, by description. `stances`
    limits the list (for example ("friendly", "neutral")). Returns (markdown, warnings)."""
    wanted = None if stances is None else {_stance(s) for s in stances}
    people = [w for w in list_(conn, "all") if wanted is None or w["stance"] in wanted]
    named = [w for w in people if w["name"]]
    unnamed = [w for w in people if not w["name"]] if include_unidentified else []
    warnings = [f"{w['id']} ({display_name(w)}) has no subjects line; it reads [subjects to be stated]"
                for w in named + unnamed if not w["subjects"]]
    when = today or now_iso()[:10]
    out = ["# Individuals likely to have discoverable information" + (f" — {case_title}" if case_title else ""),
           "",
           f"DRAFT generated {when} from the case's witness list. Review every entry before it is served.",
           "",
           "Contact details are deliberately left out of this export. Rule 26(a)(1)(A)(i) asks for each "
           "person's address and telephone number if known; add them by hand, or write \"may be contacted "
           "through counsel\" where that is true.",
           ""]
    if not named and not unnamed:
        out.append("No individuals are listed yet.")
    for i, w in enumerate(named + unnamed, 1):
        head = w["name"] or f"Unidentified individual: {w['description']}"
        out.append(f"{i}. **{head}**" + (f", {w['role']}" if w["role"] else ""))
        out.append(f"   - Subjects of information: {w['subjects'] or '[subjects to be stated]'}")
    return "\n".join(out) + "\n", warnings
