"""SQLite matter store. Plain file next to the case material — no server required."""
import contextlib
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  sha256 TEXT NOT NULL UNIQUE,
  rel_path TEXT NOT NULL UNIQUE,
  bytes INTEGER, mtime REAL,
  kind TEXT DEFAULT 'other',
  source_url TEXT,
  notes TEXT
);
CREATE TABLE IF NOT EXISTS assertions (
  id TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'UNKNOWN',
  contested_by TEXT, created_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS assertion_sources (
  assertion_id TEXT NOT NULL REFERENCES assertions(id),
  document_id TEXT NOT NULL REFERENCES documents(id),
  locator TEXT,
  PRIMARY KEY (assertion_id, document_id, locator)
);
CREATE TABLE IF NOT EXISTS deadlines (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, due_date TEXT NOT NULL,
  rule_source TEXT, confidence TEXT DEFAULT 'working-estimate',
  verification_status TEXT DEFAULT 'unverified', state TEXT DEFAULT 'open',
  owner TEXT
);
CREATE TABLE IF NOT EXISTS deadline_order_sources (
  deadline_id TEXT PRIMARY KEY REFERENCES deadlines(id), document_id TEXT NOT NULL REFERENCES documents(id),
  sha256 TEXT NOT NULL, page INTEGER NOT NULL, stated_date TEXT NOT NULL,
  actor TEXT NOT NULL, instruction TEXT NOT NULL,
  UNIQUE(document_id, sha256, page, stated_date, actor, instruction)
);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, occurred_on TEXT NOT NULL, text TEXT NOT NULL,
  actors TEXT, sources TEXT
);
CREATE TABLE IF NOT EXISTS parties (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
  capacity TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS issues (
  id TEXT PRIMARY KEY, label TEXT NOT NULL,
  elements_json TEXT DEFAULT '[]', status TEXT DEFAULT 'considered'
);
CREATE TABLE IF NOT EXISTS issue_element_links (
  issue_id TEXT NOT NULL REFERENCES issues(id),
  element_index INTEGER NOT NULL CHECK (element_index >= 0),
  assertion_id TEXT NOT NULL REFERENCES assertions(id),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (issue_id, element_index, assertion_id)
);
CREATE TABLE IF NOT EXISTS authorities (
  id TEXT PRIMARY KEY, citation TEXT NOT NULL,
  status TEXT DEFAULT 'unverified', checked_via TEXT, note TEXT,
  check_evidence TEXT
);
CREATE TABLE IF NOT EXISTS citation_extractions (
  id TEXT PRIMARY KEY,
  document_sha256 TEXT,
  text_sha256 TEXT NOT NULL,
  parser TEXT NOT NULL,
  char_start INTEGER, char_end INTEGER,
  raw_fragment TEXT NOT NULL,
  parsed_citation TEXT,
  status TEXT NOT NULL CHECK (status IN ('extracted','extraction-failed')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS correspondence_notices (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('hold','mpra','foia','touhy','letter','other')),
  status TEXT NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','signed','mailed','receipt-hashed','answered','refused')),
  addressee TEXT NOT NULL REFERENCES parties(id),
  address TEXT NOT NULL CHECK (length(trim(address)) > 0),
  exhibit_document_id TEXT NOT NULL REFERENCES documents(id),
  exhibit_sha256 TEXT NOT NULL CHECK (length(exhibit_sha256)=64),
  confirm_due TEXT,
  deadline_id TEXT UNIQUE REFERENCES deadlines(id),
  transport TEXT NOT NULL DEFAULT 'nosend' CHECK (transport='nosend'),
  approval_id TEXT REFERENCES correspondence_approvals(id),
  receipt_document_id TEXT REFERENCES documents(id),
  receipt_sha256 TEXT CHECK (receipt_sha256 IS NULL OR length(receipt_sha256)=64),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK ((confirm_due IS NULL) = (deadline_id IS NULL)),
  CHECK (status='draft' OR approval_id IS NOT NULL),
  CHECK (status IN ('draft','signed') OR
         (receipt_document_id IS NOT NULL AND receipt_sha256 IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS correspondence_assertions (
  notice_id TEXT NOT NULL REFERENCES correspondence_notices(id),
  assertion_id TEXT NOT NULL REFERENCES assertions(id),
  position INTEGER NOT NULL,
  PRIMARY KEY (notice_id, assertion_id)
);
CREATE TABLE IF NOT EXISTS correspondence_approvals (
  id TEXT PRIMARY KEY,
  notice_id TEXT NOT NULL REFERENCES correspondence_notices(id),
  sha256 TEXT NOT NULL,
  manifest_json TEXT NOT NULL,
  approved_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS correspondence_history (
  id TEXT PRIMARY KEY,
  notice_id TEXT NOT NULL REFERENCES correspondence_notices(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  evidence_document_id TEXT REFERENCES documents(id),
  evidence_sha256 TEXT,
  approval_id TEXT REFERENCES correspondence_approvals(id),
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS amendment_items (
  id TEXT PRIMARY KEY,
  target TEXT NOT NULL DEFAULT 'complaint',
  text TEXT NOT NULL,
  paragraphs TEXT,
  reason TEXT,
  status TEXT NOT NULL DEFAULT 'proposed'
    CHECK (status IN ('proposed','approved','incorporated','dropped')),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS amendment_item_links (
  item_id TEXT NOT NULL REFERENCES amendment_items(id),
  kind TEXT NOT NULL CHECK (kind IN ('fact','document')),
  ref TEXT NOT NULL,
  locator TEXT,
  PRIMARY KEY (item_id, kind, ref, locator)
);
CREATE TABLE IF NOT EXISTS amendment_item_history (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES amendment_items(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  note TEXT,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
-- Potential witnesses (matterkit/witnesses.py). Additive: existing stores gain these tables on
-- the next connect; nothing else is read or rewritten. A person may be known only by description
-- until named. Contact details sit in their own table so no list or export query touches them.
CREATE TABLE IF NOT EXISTS witnesses (
  id TEXT PRIMARY KEY,
  name TEXT,
  description TEXT,
  role TEXT,
  knowledge TEXT,
  subjects TEXT,
  when_text TEXT,
  stance TEXT NOT NULL DEFAULT 'unknown' CHECK (stance IN ('friendly','adverse','neutral','unknown')),
  supports TEXT,
  status TEXT NOT NULL DEFAULT 'unidentified'
    CHECK (status IN ('unidentified','identified','located','contacted','interviewed','declined','unavailable')),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  CHECK (name IS NOT NULL OR description IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS witness_links (
  witness_id TEXT NOT NULL REFERENCES witnesses(id),
  kind TEXT NOT NULL CHECK (kind IN ('fact','document')),
  ref TEXT NOT NULL,
  locator TEXT
);
CREATE TABLE IF NOT EXISTS witness_leads (
  id TEXT PRIMARY KEY,
  witness_id TEXT NOT NULL REFERENCES witnesses(id),
  text TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS witness_history (
  id TEXT PRIMARY KEY,
  witness_id TEXT NOT NULL REFERENCES witnesses(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  changes TEXT NOT NULL DEFAULT '[]',
  note TEXT,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS witness_contacts (
  witness_id TEXT PRIMARY KEY REFERENCES witnesses(id),
  contact TEXT,
  updated_by TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deadline_triggers (
  id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  waits_on TEXT NOT NULL,
  days INTEGER NOT NULL CHECK (days > 0),
  rule_source TEXT,
  owner TEXT,
  state TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting','fired','withdrawn')),
  fired_on TEXT,
  service TEXT,
  deadline_id TEXT REFERENCES deadlines(id),
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holidays (
  day TEXT NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('state','declared','closure')),
  sources TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (day, kind)
);
CREATE TABLE IF NOT EXISTS holiday_years (
  year INTEGER PRIMARY KEY,
  jurisdiction TEXT NOT NULL,
  sources TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_pages (
  document_sha256 TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  text_sha256 TEXT,
  text TEXT,
  status TEXT NOT NULL CHECK (status IN ('extracted','extraction-failed')),
  PRIMARY KEY (document_sha256, page_number)
);
-- A complete physical-page extraction. Older rows lack this receipt.
CREATE TABLE IF NOT EXISTS pdf_page_sets (
  document_sha256 TEXT PRIMARY KEY,
  pages_sha256 TEXT NOT NULL,
  reader TEXT
);
-- RFC 0005: DOCX content, addressed by STRUCTURAL locator.
-- Deliberately a sibling of document_pages rather than a reuse of it: DOCX
-- has no rendered page numbers (pagination is produced by the renderer, not
-- stored in the file), so a page_number here would be a fabricated citation.
-- There is therefore no page_number column, and locator_scheme is constrained
-- to the one scheme this table can honestly hold. Purely additive: existing
-- stores gain the table on next connect; no data migration, and nothing in
-- document_pages is read or rewritten.
CREATE TABLE IF NOT EXISTS document_blocks (
  document_sha256 TEXT NOT NULL,
  locator_scheme TEXT NOT NULL CHECK (locator_scheme IN ('docx-structural')),
  part TEXT NOT NULL,                -- OOXML part, e.g. word/document.xml
  locator TEXT NOT NULL,             -- canonical path, e.g. word/document.xml#b3/r1/c0/b0
  block_index INTEGER NOT NULL,      -- reading-order ordinal; -1 on a failure row
  container_type TEXT NOT NULL
    CHECK (container_type IN ('paragraph','table-cell','part')),
  path TEXT NOT NULL,                -- JSON array of the locator's integer path
  char_start INTEGER, char_end INTEGER,   -- offsets into the extracted part text
  text TEXT,
  text_sha256 TEXT,
  status TEXT NOT NULL CHECK (status IN ('extracted','extraction-failed')),
  reason TEXT,
  PRIMARY KEY (document_sha256, part, locator)
);
-- The timeline: a fact's date, and the exact words each source holds for it. Siblings of
-- assertions and assertion_sources rather than new columns on them, because older code inserts
-- into assertion_sources by position. Purely additive: an old store gains both tables on its next
-- connect, and nothing already stored is read or rewritten. `events` is the store's audit trail
-- (deadline changes, rule packs), not the case's story, so the timeline does not use it.
CREATE TABLE IF NOT EXISTS fact_dates (
  assertion_id TEXT PRIMARY KEY REFERENCES assertions(id),
  date_start TEXT NOT NULL,          -- YYYY-MM-DD, YYYY-MM or YYYY: as precise as a source is
  date_end TEXT,                     -- a range's last date, same forms; NULL for one date
  precision TEXT NOT NULL CHECK (precision IN ('day','month','year')),
  approximate INTEGER NOT NULL DEFAULT 0 CHECK (approximate IN (0,1)),   -- "on or about"
  date_basis TEXT NOT NULL DEFAULT 'stated' CHECK (date_basis IN ('stated','inferred')),
  event_key TEXT,                    -- a short name for the happening ("notice served"); facts that
                                     -- share one and whose dates don't overlap are a date conflict
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_quotes (
  assertion_id TEXT NOT NULL REFERENCES assertions(id),
  document_id TEXT NOT NULL REFERENCES documents(id),
  locator TEXT NOT NULL DEFAULT '',  -- the source's locator as cited ('' when it names none)
  quote TEXT NOT NULL CHECK (length(trim(quote)) > 0),
  PRIMARY KEY (assertion_id, document_id, locator)
);
-- The conduct log (matterkit/conduct.py): what was observed about the other side's conduct, each
-- entry tied to registered documents and the exact words they hold. Purely additive: an old store
-- gains these tables on its next connect, and nothing already stored is read or rewritten. No table
-- keeps a check result: every list and export looks each quote up in the document again.
CREATE TABLE IF NOT EXISTS conduct_entries (
  id TEXT PRIMARY KEY,
  occurred_on TEXT NOT NULL,         -- YYYY-MM-DD
  by_whom TEXT NOT NULL,             -- the party or counsel, as the person writes it
  what TEXT NOT NULL,                -- one sentence of what was observed
  bears_on TEXT NOT NULL,            -- the rule, order or statute it bears on, as the person writes it
  sanctions_basis TEXT,
  relief_asked TEXT,
  court_action TEXT,                 -- what the court did, once it did something
  status TEXT NOT NULL DEFAULT 'observed'
    CHECK (status IN ('observed','raised-with-counsel','raised-with-court','ruled-on','withdrawn')),
  warned_by TEXT CHECK (warned_by IS NULL OR warned_by IN ('court','other-party')),
  warned_on TEXT,
  raised_then TEXT NOT NULL DEFAULT 'unknown' CHECK (raised_then IN ('yes','no','unknown')),
  raised_how TEXT,
  delay_days INTEGER CHECK (delay_days IS NULL OR delay_days >= 0),
  expense_cents INTEGER CHECK (expense_cents IS NULL OR expense_cents >= 0),
  expense_for TEXT,
  inference_note TEXT,               -- a person's reading, never an observed fact
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS conduct_sources (
  entry_id TEXT NOT NULL REFERENCES conduct_entries(id),
  role TEXT NOT NULL CHECK (role IN ('event','warning','expense')),
  document_id TEXT NOT NULL REFERENCES documents(id),
  locator TEXT NOT NULL,
  quote TEXT NOT NULL CHECK (length(trim(quote)) > 0),
  PRIMARY KEY (entry_id, role, document_id, locator, quote)
);
CREATE TABLE IF NOT EXISTS conduct_fact_links (
  entry_id TEXT NOT NULL REFERENCES conduct_entries(id),
  assertion_id TEXT NOT NULL REFERENCES assertions(id),
  PRIMARY KEY (entry_id, assertion_id)
);
CREATE TABLE IF NOT EXISTS conduct_history (
  id TEXT PRIMARY KEY,
  entry_id TEXT NOT NULL REFERENCES conduct_entries(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  note TEXT,
  court_action TEXT,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conduct_routes (
  entry_id TEXT NOT NULL REFERENCES conduct_entries(id),
  route TEXT NOT NULL CHECK (route IN ('rule-11','28-usc-1927','inherent-power','local-rule','other')),
  PRIMARY KEY (entry_id, route)
);
CREATE TABLE IF NOT EXISTS conduct_repeats (
  entry_id TEXT NOT NULL REFERENCES conduct_entries(id),
  earlier_id TEXT NOT NULL REFERENCES conduct_entries(id),
  PRIMARY KEY (entry_id, earlier_id)
);
"""

VALID_STATUS = {"DOCUMENTED FACT", "ALLEGATION", "INFERENCE", "HYPOTHESIS", "UNKNOWN"}


def attribution(author: str | None, directed_by: str | None = None, default: str = "human") -> str:
    """Compose the assertions.created_by value.

    `author` is who did the work ("human", or "agent:<model>"). `directed_by`
    records the person who instructed an agent to do it, so agent work is never
    stored as if the person wrote it. Direction is not review or approval.
    Result: "agent:claude-opus-5-5; directed-by:Jane Doe".
    """
    author = (author or default).strip()
    directed_by = (directed_by or "").strip() or None
    for label, value in (("author", author), ("directed-by", directed_by)):
        if value is not None and (not value or any(c in value for c in ";\n\r")):
            raise ValueError(f"{label} must be non-empty and contain no ';' or line breaks")
    if directed_by is None:
        return author
    if not author.startswith("agent:"):
        raise ValueError("directed-by applies to agent work; set author to 'agent:<model>'")
    return f"{author}; directed-by:{directed_by}"


def db_path(matter_dir: str) -> str:
    return os.path.join(matter_dir, ".matter", "matter.db")


_scopes = threading.local()


def _track(conn: sqlite3.Connection) -> sqlite3.Connection:
    stack = getattr(_scopes, "stack", None)
    if stack:
        stack[-1].append(conn)
    return conn


@contextlib.contextmanager
def closing_scope():
    """Close every store connection this thread opens inside the block when the block ends.

    For one-shot entry points (a CLI command, one MCP tool call) that open a store and hand the
    connection on without closing it. sqlite3 never commits on close, so this changes nothing
    that was not already lost when the connection was garbage-collected; it only closes the
    file at a known point instead of leaving it to the collector (and its ResourceWarning).
    Closing a connection twice is harmless, so code that closes its own is unaffected."""
    stack = getattr(_scopes, "stack", None)
    if stack is None:
        stack = _scopes.stack = []
    opened: list[sqlite3.Connection] = []
    stack.append(opened)
    try:
        yield
    finally:
        stack.pop()
        for conn in opened:
            conn.close()


def create(matter_dir: str) -> None:
    """Create (or migrate) the store and close it again: `connect` for its side effect only."""
    connect(matter_dir).close()


def connect(matter_dir: str) -> sqlite3.Connection:
    path = db_path(matter_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = _track(sqlite3.connect(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def connect_existing(matter_dir: str, timeout: float = 5.0) -> sqlite3.Connection:
    """`connect` for a store that must already exist: never creates one. The web UI writes only
    to stores inside cases it has checked, so a missing store is an error, not a new matter."""
    from urllib.parse import quote
    conn = _track(sqlite3.connect(f"file:{quote(os.path.abspath(db_path(matter_dir)))}?mode=rw", uri=True,
                                  timeout=timeout))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


class NoCase(ValueError):
    """The folder named is not a case: it is missing, or nothing was ever registered in it."""


def open_case(matter_dir: str) -> sqlite3.Connection:
    """`connect_existing` with a plain refusal. For everything that reads or adds to a case: a mistyped or
    moved folder must not become an empty case with no deadlines."""
    if not os.path.isfile(db_path(matter_dir)):
        where = os.path.abspath(matter_dir)
        why = "it has no .matter/matter.db" if os.path.isdir(where) else "there is no such folder"
        raise NoCase(f"no case at {where}: {why}. If the case folder was moved or renamed, use its new path")
    return connect_existing(matter_dir)


def connect_readonly(matter_dir: str) -> sqlite3.Connection:
    """Open an existing store without creating, migrating or writing anything.

    `connect` runs the schema script and migrations on every open; checkers
    and cross-matter lookups (a subcase reading its parent) must not.
    """
    path = db_path(matter_dir)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"no matter store at {path}")
    from urllib.parse import quote
    conn = _track(sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True))
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Backward-compatible migrations for stores created before v0.2 (RFC 0001)."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(pdf_page_sets)")]
    if cols and "reader" not in cols:  # pre-release indexes without a recorded Poppler version
        conn.execute("ALTER TABLE pdf_page_sets ADD COLUMN reader TEXT")
        conn.commit()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(authorities)")]
    if cols and "check_evidence" not in cols:
        conn.execute("ALTER TABLE authorities ADD COLUMN check_evidence TEXT")
        conn.commit()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(deadlines)")]
    if cols and "owner" not in cols:  # who must act by the deadline (deadlines.OWNERS); NULL = not set
        conn.execute("ALTER TABLE deadlines ADD COLUMN owner TEXT")
        conn.commit()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(fact_dates)")]
    if cols and "event_key" not in cols:  # stores made by the first timeline build
        conn.execute("ALTER TABLE fact_dates ADD COLUMN event_key TEXT")
        conn.commit()


def new_id(prefix: str = "") -> str:
    return f"{prefix}{secrets.token_hex(6)}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
