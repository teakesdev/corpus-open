"""Map user-defined claim elements to case facts. A link is never a legal finding."""
import json
import unicodedata

from . import store


def _text(value, name):
    text = " ".join(value.split()) if isinstance(value, str) else ""
    # A pasted no-break space or soft hyphen is fine. A label of only such characters would look empty.
    if not any(ch.isprintable() for ch in text) or len(value.strip().splitlines()) > 1:
        raise ValueError(f"Enter {name} on one line.")
    if any(unicodedata.category(ch) in ("Cc", "Cs") for ch in text):
        raise ValueError(f"Remove control characters from {name}.")
    return text


def _elements(values):
    if not isinstance(values, list) or not values:
        raise ValueError("Enter at least one element.")
    labels = [_text(v, "each element") for v in values]
    if len(set(s.casefold() for s in labels)) != len(labels):
        raise ValueError("Give each element a distinct name.")
    return labels


def _labels(row):
    try:
        values = json.loads(row["elements_json"] or "[]")
        # The original schema allowed issues to be recorded before any elements were entered.
        return [] if values == [] else _elements(values)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"Cannot read the element list for {row['id']}. Check the original issue.") from exc


def _event(conn, action, by):
    conn.execute("INSERT INTO events (id,occurred_on,text,actors,sources) VALUES (?,?,?,?,?)",
                 (store.new_id("ev_"), store.now_iso()[:10], action, by, "[]"))


def add(conn, label, elements, by):
    label = _text(label, "an issue")
    labels = _elements(elements)
    key = store.new_id("i_")
    with conn:
        conn.execute("INSERT INTO issues (id,label,elements_json) VALUES (?,?,?)", (key, label, json.dumps(labels)))
        _event(conn, f"Added issue {key} with {len(labels)} elements", by)
    return key


def link(conn, issue_id, element, fact_id, by, *, remove=False):
    """One-based in all user interfaces. Store the zero-based index per RFC 0007."""
    issue_id = _text(issue_id, "an issue ID")
    fact_id = _text(fact_id, "a fact ID")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown issue in this case.")
        if type(element) is not int or not 1 <= element <= len(_labels(row)):
            raise ValueError("Choose an element number from this issue, starting at 1.")
        if not conn.execute("SELECT 1 FROM assertions WHERE id=?", (fact_id,)).fetchone():
            raise ValueError("Unknown fact in this case.")
        ids = (issue_id, element - 1, fact_id)
        if remove:
            cursor = conn.execute("DELETE FROM issue_element_links WHERE issue_id=? AND element_index=?"
                                  " AND assertion_id=?", ids)
            if not cursor.rowcount:
                raise ValueError("That fact is not linked to this element.")
        else:
            cursor = conn.execute("INSERT INTO issue_element_links"
                                  " (issue_id,element_index,assertion_id,created_by,created_at)"
                                  " VALUES (?,?,?,?,?) ON CONFLICT(issue_id,element_index,assertion_id) DO NOTHING",
                                  (*ids, by, store.now_iso()))
            if not cursor.rowcount:
                raise ValueError("That fact is already linked to this element.")
        action = "Unlinked" if remove else "Linked"
        _event(conn, f"{action} fact {fact_id} / issue {issue_id} element {element}", by)


def map_(conn, issue_id=None):
    """Read links and current source references, including old stores opened read-only.

    An issue whose stored row cannot be read has an "unreadable" message, no elements and no gap count.
    """
    params = () if issue_id is None else (_text(issue_id, "an issue ID"),)
    where = " WHERE id=?" if params else ""
    rows = conn.execute("SELECT * FROM issues" + where + " ORDER BY rowid", params).fetchall()
    if params and not rows:
        raise ValueError("Unknown issue in this case.")
    mapping = {}
    for row in rows:
        try:
            if not isinstance(row["label"], str):
                raise ValueError(f"Cannot read the name of {row['id']}. Check the original issue.")
            labels = _labels(row)
        except ValueError as exc:
            label = row["label"] if isinstance(row["label"], str) else row["id"]
            mapping[row["id"]] = {"id": row["id"], "label": label, "elements": [], "unreadable": str(exc)}
            continue
        items = [{"number": i, "label": s, "links": [], "gap": True} for i, s in enumerate(labels, 1)]
        mapping[row["id"]] = {"id": row["id"], "label": row["label"], "elements": items}
    if mapping and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='issue_element_links'").fetchone():
        query = """SELECT l.*, a.text, a.status, d.rel_path, s.locator
                   FROM issue_element_links l
                   LEFT JOIN assertions a ON a.id=l.assertion_id
                   LEFT JOIN assertion_sources s ON s.assertion_id=a.id
                   LEFT JOIN documents d ON d.id=s.document_id"""
        if params:
            query += " WHERE l.issue_id=?"
        links = {}
        for row in conn.execute(query + " ORDER BY l.rowid, d.rel_path, s.locator", params):
            iid, index, aid = row["issue_id"], row["element_index"], row["assertion_id"]
            if iid in mapping and "unreadable" in mapping[iid]:
                continue
            if (iid not in mapping or type(index) is not int or not 0 <= index < len(mapping[iid]["elements"])
                    or row["status"] is None):
                raise ValueError("A stored issue link no longer identifies an element and fact. Review the store.")
            item = mapping[iid]["elements"][index]
            key = (iid, index, aid)
            if key not in links:
                entry = {"id": aid, "text": row["text"], "status": row["status"], "sources": [],
                         "linked_by": row["created_by"], "linked_at": row["created_at"]}
                links[key] = entry
                item["links"].append(entry)
            if row["rel_path"]:
                locator = "@" + row["locator"] if row["locator"] else ""
                links[key]["sources"].append(row["rel_path"] + locator)
                if row["status"] == "DOCUMENTED FACT":
                    item["gap"] = False
    for issue in mapping.values():
        issue["gaps"] = None if "unreadable" in issue else sum(item["gap"] for item in issue["elements"])
    return list(mapping.values())


def render(data, gaps_only=False):
    if not data:
        return "No issues yet. Add an issue and list its elements first."
    lines = ["A gap means no documented fact with a registered source is linked.",
             "Check the sources yourself. This map does not assess legal sufficiency."]
    for issue in data:
        if "unreadable" in issue:
            lines.append(f"\n{issue['id']}  {issue['label']}  (Unreadable)\n  {issue['unreadable']}")
            continue
        n = issue["gaps"]
        summary = f"{n} gap" + ("" if n == 1 else "s") if issue["elements"] else "No elements defined"
        lines.append(f"\n{issue['id']}  {issue['label']}  ({summary})")
        for item in issue["elements"]:
            if gaps_only and not item["gap"]:
                continue
            lines.append(f"  {item['number']}. {item['label']}  [{'GAP' if item['gap'] else 'SOURCE LINKED'}]")
            for fact in item["links"]:
                lines.append(f"     {fact['id']} [{fact['status']}] {fact['text']} (linked by {fact['linked_by']})")
                lines.append("       " + (", ".join(fact["sources"]) or "No registered source"))
    return "\n".join(lines)
