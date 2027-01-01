"""matter ui: a browser UI over a workspace of matters, for people who don't use a terminal.

A WSGI app, served locally by stdlib wsgiref on 127.0.0.1 only. It keeps the seams a later
private-server phase needs (design 2026-10-31 §2, §8) to host it behind a production WSGI server
and a TLS proxy:
- the person behind each request comes from `identify` (the launch operator now; whoever a
  trusted sign-in front end names later), never from a request body;
- every API route goes through one policy(identity, case_id, action), and the case list and
  status show only cases that policy lets the person read;
- allowed hosts and origins are configuration, loopback by default.
Sign-in, TLS, real per-case grants and hosting are that phase's work; none of it is here.

Every API call needs the per-launch token in the X-Matter-Token header. Pages set text with
textContent under a strict CSP. Nothing here sends, files or contacts anyone. The Case law lookups
panel is where a person turns CourtListener lookups on for a case and saves their key; the
lookups themselves run from the CLI and the MCP server, never from this server.
"""
import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import sqlite3
import stat
import sys
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from socketserver import TCPServer, ThreadingMixIn
from urllib.parse import parse_qs, quote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from . import amendments, caselaw, cases, conduct, credentials, deadlines, facts, ingest, order_review, passage, store, subcase, witnesses
from . import outreach_compose as oc, outreach_efforts as oe, outreach_log as ol, outreach_mail as om
from . import packet as pk

API = "/api/v0"
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui_static")
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8")}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = [("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
                    ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                    ("Cross-Origin-Resource-Policy", "same-origin")]
MAX_JSON = 1024 * 1024
MAX_UPLOAD = 200 * 1024 * 1024
BUSY_TIMEOUT = 5.0  # seconds to wait for a case store another program is writing to
BUSY = "Another program is writing to this case right now. Wait a moment and try again."
CHANGED = ("This case's folder was moved, renamed or replaced while Matter Kit was using it, so nothing "
           "was saved. Reload the page and try again.")
LAYERS = ("30s", "3min", "15min")
DRAFT_EXTS = (".md", ".markdown", ".txt", ".docx", ".pdf")
UNSUPPORTED_DRAFT_EXTS = (".doc", ".rtf", ".odt", ".pages")
# The server sets the author. A body naming one is refused, so a page can't write as someone else.
AUTHOR_KEYS = {"author", "by", "created_by", "directed_by", "identity", "operator", "recorded_by"}
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f/\\]")


@dataclass(frozen=True)
class Identity:
    """Who is acting. Locally: the operator named at launch. On a server: the signed-in user."""
    name: str

    @property
    def author(self) -> str:
        return f"human:{self.name}"


def allow_local_operator(identity, case_id, action):
    """v1 policy: the person who launched the UI on their own computer may do everything."""
    return True


def deny_all(identity, case_id, action):
    return False


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def check_operator(name):
    """The operator is recorded as the author of every write; store.attribution's rules apply."""
    name = (name or "").strip()
    if not name or len(name) > 80:
        raise ValueError("operator name must be 1-80 characters")
    store.attribution(f"human:{name}")  # raises on ';' or line breaks
    return name


def safe_filename(name):
    """A plain file name: no folders, no hidden files, no control characters."""
    name = (name or "").strip()
    if not name or len(name) > 200 or name in (".", "..") or name.startswith(".") or _NAME_BAD.search(name):
        raise HttpError(400, "That file name can't be used. Use a plain name such as 'letter-2026-10-01.pdf'.")
    return name


class Request:
    def __init__(self, environ):
        self.environ = environ
        self.method = environ.get("REQUEST_METHOD", "GET").upper()
        self.path = environ.get("PATH_INFO", "") or "/"
        self.query = {k: v[0] for k, v in parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True).items()}
        self.params = {}  # named groups of the matched route pattern, set by App.handle

    def header(self, name):
        return self.environ.get("HTTP_" + name.upper().replace("-", "_"))

    def content_length(self):
        try:
            n = int(self.environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise HttpError(400, "bad Content-Length") from None
        if n < 0:
            raise HttpError(400, "bad Content-Length")
        return n

    def json(self):
        if (self.environ.get("CONTENT_TYPE") or "").split(";")[0].strip() != "application/json":
            raise HttpError(415, "send JSON (Content-Type: application/json)")
        n = self.content_length()
        if n > MAX_JSON:
            raise HttpError(413, "request too large")
        try:
            body = json.loads(self.environ["wsgi.input"].read(n) or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "body is not valid JSON") from None
        if not isinstance(body, dict):
            raise HttpError(400, "body must be a JSON object")
        named = sorted(AUTHOR_KEYS & body.keys())
        if named:
            raise HttpError(400, f"the server records who did this; remove {', '.join(named)!s} from the request")
        return body


class App:
    """The WSGI application. `hosts` are the Host header values accepted (host:port); `origins`
    the Origin values (scheme://host[:port]), by default http:// plus each host. `identify(environ)`
    names the person behind a request (an Identity, or None to refuse it): by default the launch
    operator. A deployment passes one that reads only what its trusted sign-in front end sets,
    never a header a browser can send. The app keeps no per-request state of its own."""

    def __init__(self, workspace, operator, token, hosts=(), origins=None, policy=allow_local_operator,
                 identify=None, max_upload=MAX_UPLOAD):
        self.workspace = os.path.abspath(workspace)
        self.operator = Identity(check_operator(operator))
        self.token = token
        self.hosts = set(hosts)
        self.origins = None if origins is None else set(origins)
        self.policy = policy
        self.identify = identify or (lambda environ: self.operator)
        self.max_upload = max_upload
        self.routes = [(method, re.compile(pattern), action, fn) for method, pattern, action, fn in ROUTES]

    def set_port(self, port):
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def allowed_origins(self):
        return self.origins if self.origins is not None else {f"http://{h}" for h in self.hosts}

    # -- WSGI entry --
    def __call__(self, environ, start_response):
        req = Request(environ)
        try:
            status, headers, body = self.handle(req)
        except HttpError as e:
            status, headers, body = _json(e.status, {"error": e.message})
        except Exception:  # never leak a traceback to the page
            traceback.print_exc(file=sys.stderr)
            status, headers, body = _json(500, {"error": "Something went wrong inside Matter Kit. "
                                                         "Details are in the terminal window."})
        start_response(_STATUS.get(status, f"{status} Error"),
                       headers + SECURITY_HEADERS + [("Content-Length", str(len(body)))])
        return [body]

    def handle(self, req):
        if req.header("Host") not in self.hosts:  # DNS rebinding: a foreign name pointed at 127.0.0.1
            raise HttpError(403, "forbidden host")
        if not req.path.startswith(API + "/"):
            return self.static(req)
        token = req.header("X-Matter-Token") or ""
        if not hmac.compare_digest(token.encode(), self.token.encode()):
            raise HttpError(403, "missing or wrong token; open the link printed in the terminal")
        origin = req.header("Origin")
        if origin is not None and origin not in self.allowed_origins():
            raise HttpError(403, "forbidden origin")
        if req.header("Sec-Fetch-Site") == "cross-site":
            raise HttpError(403, "forbidden origin")
        req.identity = self.identify(req.environ)
        try:
            if not isinstance(req.identity, Identity) or check_operator(req.identity.name) != req.identity.name:
                raise ValueError("no usable identity")
        except ValueError:
            raise HttpError(401, "Sign in first.") from None
        path = req.path[len(API):]
        allowed = []
        for method, pattern, action, fn in self.routes:
            m = pattern.fullmatch(path)
            if not m:
                continue
            if method != req.method:
                allowed.append(method)
                continue
            req.params = m.groupdict()
            case_id = req.params.get("case")
            if not self.policy(req.identity, case_id, action):
                raise HttpError(403, "not allowed")
            case = self.case(case_id) if case_id else None
            return _json(200, fn(self, req, case))
        if allowed:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "not found")

    def static(self, req):
        if req.method != "GET" or req.path not in STATIC:
            raise HttpError(404, "not found")
        name, ctype = STATIC[req.path]
        with open(os.path.join(STATIC_DIR, name), "rb") as f:
            body = f.read()
        return 200, [("Content-Type", ctype), ("Cache-Control", "no-cache")], body

    def case(self, case_id):
        try:
            return cases.resolve(self.workspace, case_id)
        except cases.CaseError:
            raise HttpError(404, "That case isn't in this workspace.") from None


def _json(status, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return status, [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store")], body


_STATUS = {200: "200 OK", 400: "400 Bad Request", 401: "401 Unauthorized", 403: "403 Forbidden",
           404: "404 Not Found", 405: "405 Method Not Allowed", 409: "409 Conflict", 413: "413 Payload Too Large",
           415: "415 Unsupported Media Type", 500: "500 Internal Server Error", 503: "503 Service Unavailable"}


def _public(entry):
    """A case as the page sees it: no absolute paths."""
    return {k: entry[k] for k in ("id", "rel", "title", "parent_id")}


def _as_seen(app, req, entry):
    """_public, as this person may see it: a case under a parent they may not read is shown on
    its own, without the parent's id or folder name."""
    out = _public(entry)
    if entry["parent_id"] and not app.policy(req.identity, entry["parent_id"], "read"):
        out.update(parent_id=None, rel=posixpath.basename(entry["rel"]))
    return out


def _busy(e):
    return isinstance(e, sqlite3.OperationalError) and ("locked" in str(e) or "busy" in str(e))


@contextmanager
def _pin(app, case):
    """The case pinned for this request (cases.pinned). A folder swapped part way is a 409."""
    try:
        with cases.pinned(app.workspace, case) as pin:
            yield pin
    except cases.CaseChanged:
        raise HttpError(409, CHANGED) from None


@contextmanager
def _open_store(pin, write=False):
    """The pinned case's own store, opened between two checks that its path still leads to the
    pinned folders. Never creates a store. A store another writer holds too long is a 503."""
    pin.check()
    try:
        conn = store.connect_existing(pin.path, timeout=BUSY_TIMEOUT) if write else store.connect_readonly(pin.path)
    except (FileNotFoundError, sqlite3.Error) as e:
        raise HttpError(503, BUSY) if _busy(e) else HttpError(404, "That case's store can't be opened.") from None
    try:
        pin.check()
        yield conn
    except sqlite3.OperationalError as e:
        if _busy(e):
            raise HttpError(503, BUSY) from None
        raise
    finally:
        conn.close()


@contextmanager
def _store(app, case, write=False):
    with _pin(app, case) as pin, _open_store(pin, write) as conn:
        yield conn, pin


# -- route handlers: fn(app, req, case) -> JSON-able --

def h_session(app, req, case):
    return {"operator": req.identity.name, "workspace": os.path.basename(app.workspace) or app.workspace,
            "api": "v0", "folders": list(cases.FOLDERS), "labels": sorted(store.VALID_STATUS),
            "layers": list(LAYERS), "max_upload_bytes": app.max_upload,
            # Whether this computer has a CourtListener key (where from, never the key): the new-case
            # form asks for one only when there is none.
            "courtlistener_key": credentials.courtlistener_token_source(),
            "courtlistener_key_url": caselaw.KEY_URL}


def h_cases(app, req, case):
    """The cases this person may read, and nothing about the others."""
    return {"cases": [_as_seen(app, req, c) for c in cases.discover(app.workspace)
                      if app.policy(req.identity, c["id"], "read")]}


def h_case_create(app, req, case):
    body = req.json()
    try:
        return {"case": _public(cases.create(app.workspace, body.get("name")))}
    except cases.CaseError as e:
        raise HttpError(400, str(e)) from None


def h_status(app, req, case):
    with _store(app, case) as (conn, pin):
        data = pk.status_data(conn, pin.path)
        data["amendments_open"] = amendments.counts(conn)["open"]  # 0 on a store that predates the tables
        data["witnesses_open"] = witnesses.counts(conn)["open"]  # likewise
        data["outreach_due"] = sum(d["action"] != ol.REVIEW_REPLY for d in ol.due(conn))  # likewise
        data["outreach_replies"] = len(om.findings(conn))  # replies the mail check found, not yet reviewed
    for k in ("matter_dir", "parent_line", "children_lines"):  # paths, and other cases' summaries
        data.pop(k, None)
    return {"case": _as_seen(app, req, case), "status": data}


def h_documents(app, req, case):
    with _store(app, case) as (conn, pin):
        rows = conn.execute("SELECT id, rel_path, kind, bytes, sha256, source_url FROM documents"
                            " ORDER BY rel_path COLLATE NOCASE").fetchall()
    return {"documents": [dict(r) for r in rows]}


def h_verify(app, req, case):
    with _store(app, case) as (conn, pin):
        ok, changed, missing, failures = ingest.verify_integrity(conn, pin.path)
        pin.check()
    return {"ok": ok, "changed": changed, "missing": missing,
            "failures": [{"kind": k, "rel_path": p} for k, p in failures]}


def h_scan(app, req, case):
    with _store(app, case, write=True) as (conn, pin):
        added, skipped, excluded = ingest.ingest_paths(conn, pin.path, [pin.path])
    return {"added": added, "already_registered": skipped, "excluded": excluded}


def _exists(rel):
    return f"{rel} already exists. Rename your file and try again; Matter Kit never replaces a file in a case."


def _receive(req, fd, n):
    """Write the n-byte body to fd (closing it) and return its sha256."""
    h, stream, left = hashlib.sha256(), req.environ["wsgi.input"], n
    with os.fdopen(fd, "wb") as f:
        while left:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                raise HttpError(400, "The upload stopped before the whole file arrived. Try again.")
            f.write(chunk)
            h.update(chunk)
            left -= len(chunk)
    return h.hexdigest()


def _insert_document(conn, rel, digest, st):
    conn.execute("INSERT INTO documents (id, sha256, rel_path, bytes, mtime, kind) VALUES (?,?,?,?,?,?)",
                 (store.new_id(), digest, rel, st.st_size, st.st_mtime, ingest.classify(rel)))


def _publish(pin, dest, incoming, part, staged, rel, digest):
    """Give the received file its name and its documents row together, under the store's write
    lock, so a scan, the CLI or MCP never sees one without the other. On any failure the row is
    rolled back and the name removed, but only while it is still this request's file."""
    name = rel.rpartition("/")[2]
    info = {"rel_path": rel, "sha256": digest, "bytes": staged.st_size, "kind": ingest.classify(rel)}
    with _open_store(pin, write=True) as conn:
        published = False
        try:
            conn.execute("BEGIN IMMEDIATE")  # other writers wait here until this request is done
            dup = conn.execute("SELECT rel_path FROM documents WHERE sha256=?", (digest,)).fetchone()
            if dup and dup["rel_path"] == rel:  # the same bytes under the same name: already done
                conn.rollback()
                return {**info, "already_registered": True}
            if dup:
                raise HttpError(409, f"This file is already in the case as {dup['rel_path']}.")
            if conn.execute("SELECT 1 FROM documents WHERE rel_path=?", (rel,)).fetchone():
                raise HttpError(409, _exists(rel))
            pin.check()
            try:
                dest.link_from(incoming, part, name)  # fails if the name exists: never replaces
            except FileExistsError:
                raise HttpError(409, _exists(rel)) from None
            published = True
            st = dest.lstat(name)
            if (st.st_dev, st.st_ino) != (staged.st_dev, staged.st_ino):
                raise cases.CaseChanged(f"{rel} was replaced while it was being saved")
            _insert_document(conn, rel, digest, st)
            pin.check()
            conn.commit()
            published = False
        except BaseException:
            conn.rollback()
            if published:
                dest.unlink_if(name, staged)
            raise
    return {**info, "already_registered": False}


def h_upload(app, req, case):
    folder = req.query.get("folder", "")
    if folder not in cases.FOLDERS:
        raise HttpError(400, f"Pick one of the case folders: {', '.join(cases.FOLDERS)}.")
    name = safe_filename(req.query.get("name"))
    n = req.content_length()
    if n == 0:
        raise HttpError(400, "That file is empty.")
    if n > app.max_upload:
        raise HttpError(413, f"That file is larger than {app.max_upload // (1024 * 1024)} MB. "
                             "Copy it into the case folder yourself, then use 'Look for new files'.")
    with _pin(app, case) as pin:
        try:
            linked = stat.S_ISLNK(pin.dir.lstat(folder).st_mode)
        except FileNotFoundError:
            linked = False
        if linked:
            raise HttpError(400, f"The {folder} folder is a link to somewhere else; Matter Kit won't write through it.")
        dest, incoming = pin.sub(folder, create=True), pin.incoming()
        part = f"upload-{secrets.token_hex(8)}.part"
        fd = incoming.create(part, 0o600)
        made = os.fstat(fd)
        try:
            digest = _receive(req, fd, n)
            staged = incoming.lstat(part)  # its size and time as written
            if (staged.st_dev, staged.st_ino) != (made.st_dev, made.st_ino):
                raise cases.CaseChanged("the upload's own file was replaced while it arrived")
            return _publish(pin, dest, incoming, part, staged, f"{folder}/{name}", digest)
        finally:
            incoming.unlink_if(part, made)


def _verified_bytes(pin, doc):
    rel = doc["rel_path"]
    path = ingest.resolve_document_path(pin.path, rel)
    if (not path or rel.startswith(ingest.PARENT_PREFIX) or any(p.startswith(".") for p in rel.split("/"))
            or ingest.nested_matter_root(path, pin.path)):
        raise HttpError(404, "Choose a document registered in this case.")
    try:
        raw = pin.read(rel)
    except cases.CaseChanged:
        raise HttpError(404, "The original file is missing or cannot be opened safely.") from None
    if hashlib.sha256(raw).hexdigest() != doc["sha256"]:
        raise HttpError(409, "The document has changed since registration. Find the original to review this citation.")
    return raw


def _order_page(conn, pin, req, preview):
    digest, page = req.params["digest"], int(req.params["page"])
    doc = conn.execute("SELECT * FROM documents WHERE sha256=?", (digest,)).fetchone()
    if doc is None:
        raise HttpError(404, "This version of the order is no longer registered in this case.")
    raw = _verified_bytes(pin, doc)
    try:
        data = order_review.read_page(raw, doc["rel_path"], page, preview=preview)
    except order_review.OrderError as e:
        raise HttpError(400, str(e)) from None
    pin.check()
    return doc, data


def h_order_page(app, req, case):
    with _store(app, case) as (conn, pin):
        doc, data = _order_page(conn, pin, req, preview=True)
        return {**data, "path": doc["rel_path"]}


def h_order_date(app, req, case):
    body = req.json()
    if body.get("confirmed") is not True or not deadlines.parse_date(body.get("date")):
        raise HttpError(400, "Confirm a calendar date written on this page.")
    label, actor = body.get("instruction"), body.get("actor")
    if not all(isinstance(v, str) and 0 < len(v.strip()) <= n for v, n in ((label, 500), (actor, 120))):
        raise HttpError(400, "Enter who must act and what the order asks them to do.")
    with _store(app, case, write=True) as (conn, pin):
        doc, data = _order_page(conn, pin, req, preview=False)
        due = body["date"]
        if due not in data["dates"] and body.get("transcribed") is not True:
            raise HttpError(400, "Read the date on the original page and confirm the transcription.")
        source = f"{doc['rel_path']}@p. {data['page']}"
        did = deadlines.add(conn, label.strip(), due, req.identity.author, rule=source,
                            order_source=(doc["id"], doc["sha256"], data["page"], actor.strip()))
        row = conn.execute("SELECT id, due_date, state FROM deadlines WHERE id=?", (did,)).fetchone()
        return dict(row)


def h_deadlines(app, req, case):
    show_all = req.query.get("all") in ("1", "true")
    with _store(app, case) as (conn, pin):
        rows = conn.execute("SELECT * FROM deadlines" + ("" if show_all else " WHERE state='open'")
                            + " ORDER BY due_date").fetchall()
        sources = {}
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deadline_order_sources'").fetchone():
            sources = {r["deadline_id"]: dict(r) for r in conn.execute("SELECT * FROM deadline_order_sources")}
    return {"deadlines": [{"id": r["id"], "label": r["label"], "due_date": r["due_date"],
                           "rule_source": r["rule_source"], "confidence": r["confidence"],
                           "verification": r["verification_status"], "state": r["state"],
                           "owner": r["owner"] if "owner" in r.keys() else None,
                           "order": sources.get(r["id"]),
                           "overdue": deadlines.is_overdue(r["due_date"], r["state"])} for r in rows]}


def h_timeline(app, req, case):
    with _store(app, case) as (conn, pin):
        rows = passage.rows(conn, case["id"])
        pin.check()
        return {"dated": rows}


def _passage_text(conn, pin, src):
    """Use only a registered, verified in-case text copy or a complete physical-page cache."""
    from . import briefcheck, extract
    if not src["rel_path"].lower().endswith(".pdf"):
        return None, None
    try:
        raw = pin.meta.read("docket.json")
    except cases.CaseChanged:
        raw = b"{}"
    cached = extract.cached_pdf_pages(conn, src["sha256"])
    name = briefcheck.parse_docket(raw).get("text_copies", {}).get(src["rel_path"])
    if name:
        copy = conn.execute("SELECT rel_path,sha256 FROM documents WHERE rel_path=?", (name,)).fetchone()
        if copy:
            try:
                data = _verified_bytes(pin, copy)
            except HttpError:
                pass  # a missing or changed copy cannot supply the quote
            else:
                pages, _ = briefcheck._split_pages(data.decode("utf-8", "replace"))
                # Without an index, preview compares the copy to pdfinfo's page count.
                if not cached or len(pages) == len(cached[0]):
                    return pages, "Registered text copy · " + name
    if cached:
        pages, version = cached
        return pages, "Indexed PDF text · " + (version or "pdftotext")
    return None, None


def h_passage(app, req, case):
    with _store(app, case) as (conn, pin):
        src = passage.source(conn, case["id"], req.params["fact"], req.params["ref"])
        if src is None:
            raise HttpError(404, "That citation is unavailable in this case.")
        raw = _verified_bytes(pin, src)
        try:
            pages, reader = _passage_text(conn, pin, src)
            data = passage.preview(raw, src["rel_path"], src["locator"], src["quote"],
                                   req.query.get("found") == "1", pages=pages, reader=reader)
        except ValueError as e:
            raise HttpError(400, str(e)) from None
        pin.check()
        return {**data, "path": src["rel_path"], "locator": src["locator"], "quote": src["quote"],
                "fact": src["text"], "status": src["status"]}


def h_issues(app, req, case):
    from . import issues
    with _store(app, case) as (conn, pin):
        try:
            return {"issues": issues.map_(conn)}
        except ValueError as e:
            raise HttpError(400, str(e)) from None


def h_issue_update(app, req, case):
    from . import issues
    body = req.json()
    action = body.get("action")
    if action not in ("add", "link", "unlink"):
        raise HttpError(400, "Choose add, link or unlink.")
    with _store(app, case, write=True) as (conn, pin):
        try:
            by = store.attribution(req.identity.author)
            if action == "add":
                return {"id": issues.add(conn, body.get("label"), body.get("elements"), by)}
            issues.link(conn, body.get("issue_id"), body.get("element"), body.get("fact_id"), by,
                        remove=action == "unlink")
            return {"ok": True}
        except ValueError as e:
            raise HttpError(400, str(e)) from None


def h_facts(app, req, case):
    with _store(app, case) as (conn, pin):
        return {"facts": facts.list_(conn)}


def h_fact_add(app, req, case):
    body = req.json()
    if not isinstance(body.get("text"), str) or not isinstance(body.get("status", ""), str):
        raise HttpError(400, "A fact needs its text and a label.")
    for field in ("date", "date_end", "event"):
        if body.get(field) is not None and not isinstance(body[field], str):
            raise HttpError(400, f"{field} must be text")
    for field in ("approximate", "inferred"):
        if not isinstance(body.get(field, False), bool):
            raise HttpError(400, f"{field} must be true or false")
    if not isinstance(body.get("sources", []), list):
        raise HttpError(400, "sources must be a list")
    sources, quotes = [], []
    for s in body.get("sources", []):
        if not isinstance(s, dict) or not isinstance(s.get("document_id"), str):
            raise HttpError(400, "each source needs a document_id")
        loc = s.get("locator") if s.get("locator") is not None else ""
        if not isinstance(loc, str) or len(loc) > 200 or "\n" in loc or "\r" in loc:
            raise HttpError(400, "a source's page or location must be one short line")
        source = {"document_id": s["document_id"], "locator": loc.strip() or None}
        if source in sources:
            raise HttpError(400, "Use one quote per location. Combine the words or choose another location.")
        sources.append(source)
        quotes.append(s.get("quote"))
    if "quotes" in body:
        if not isinstance(body["quotes"], list) or any("quote" in s for s in body.get("sources", [])):
            raise HttpError(400, "Use either a list of quotes or a quote on each source.")
        quotes = body["quotes"]
    with _store(app, case, write=True) as (conn, pin):
        known = {r["id"] for r in conn.execute("SELECT id FROM documents")}
        if any(s["document_id"] not in known for s in sources):
            # the picker only offers this case's documents; anything else is refused, not dropped
            raise HttpError(400, "That source isn't a document registered in this case.")
        try:
            return {"fact": facts.add(conn, pin.path, body.get("text"), body.get("status") or "",
                                      sources, by=store.attribution(req.identity.author), quotes=quotes,
                                      date=body.get("date"), date_end=body.get("date_end"), event=body.get("event"),
                                      approximate=body.get("approximate", False), inferred=body.get("inferred", False))}
        except (facts.FactError, subcase.SubcaseError) as e:
            raise HttpError(400, str(e)) from None


def h_amendments(app, req, case):
    with _store(app, case) as (conn, pin):
        try:
            items = amendments.list_(conn, req.query.get("status", "open"))
        except amendments.AmendmentError as e:
            raise HttpError(400, str(e)) from None
        return {"amendments": items, "counts": amendments.counts(conn)}


def h_amendment_add(app, req, case):
    body = req.json()
    facts_in, docs_in = body.get("facts", []), body.get("documents", [])
    if not isinstance(facts_in, list):
        raise HttpError(400, "facts must be a list of fact ids")
    if not isinstance(docs_in, list):
        raise HttpError(400, "documents must be a list")
    pairs = []
    for d in docs_in:
        # named as the fact form names a source: {"document_id", "locator"}; the first spec's "id" still works
        doc_id = d.get("document_id", d.get("id")) if isinstance(d, dict) else None
        if not isinstance(doc_id, str) or d.get("document_id", doc_id) != d.get("id", doc_id):
            raise HttpError(400, "each document needs a document_id")
        pairs.append((doc_id, d.get("locator")))  # the page or place is checked by amendments.add
    with _store(app, case, write=True) as (conn, pin):
        try:  # a subcase's reference to a parent document is re-hashed against the parent, as a fact's is
            made = amendments.add(conn, body.get("text"), body.get("paragraphs"), body.get("reason"),
                                  body.get("target", amendments.DEFAULT_TARGET), facts_in, pairs,
                                  by=store.attribution(req.identity.author), matter_dir=pin.path)
        except (amendments.AmendmentError, subcase.SubcaseError) as e:
            raise HttpError(400, str(e)) from None
        return {"amendment": made}


def h_amendment_status(app, req, case):
    body = req.json()
    item_id = req.params["item"]
    with _store(app, case, write=True) as (conn, pin):
        try:
            amendments.set_status(conn, item_id, body.get("status"), body.get("note"),
                                  by=store.attribution(req.identity.author))
        except amendments.AmendmentError as e:
            raise HttpError(404 if e.kind == "not-found" else 400, str(e)) from None
        return {"amendment": amendments.get(conn, item_id)}


def h_conduct(app, req, case):
    with _store(app, case) as (conn, pin):
        try:
            entries = conduct.list_(conn, pin.path, req.query.get("status", "active"), req.query.get("by"),
                                    req.query.get("route"), req.query.get("rule"))
        except conduct.ConductError as e:
            raise HttpError(400, str(e)) from None
        return {"notice": conduct.NOTICE, "conduct": entries, "groups": conduct.groups(entries),
                "counts": conduct.counts(conn), "suggestions": conduct.suggestions(conn)}


_CONDUCT_FIELDS = ("date", "by_whom", "text", "bears_on", "sources", "sanctions_basis", "asked", "facts", "warned_by",
                   "warned_on", "warning_sources", "repeat_of", "raised_then", "raised_how", "delay_days", "expense",
                   "expense_for", "expense_sources", "routes", "inference_note")


def h_conduct_add(app, req, case):
    body = req.json()
    with _store(app, case, write=True) as (conn, pin):
        try:  # a subcase's reference to a parent document is re-hashed against the parent, as a fact's is
            made = conduct.add(conn, pin.path, by=store.attribution(req.identity.author),
                               **{k: body.get(k) for k in _CONDUCT_FIELDS})
        except (conduct.ConductError, subcase.SubcaseError) as e:
            raise HttpError(400, str(e)) from None
        return {"entry": conduct.get(conn, pin.path, made["id"])}


def h_conduct_status(app, req, case):
    body = req.json()
    entry_id = req.params["entry"]
    with _store(app, case, write=True) as (conn, pin):
        try:
            conduct.set_status(conn, entry_id, body.get("status"), court_action=body.get("court_action"),
                               note=body.get("note"), by=store.attribution(req.identity.author))
        except conduct.ConductError as e:
            raise HttpError(404 if e.kind == "not-found" else 400, str(e)) from None
        return {"entry": conduct.get(conn, pin.path, entry_id)}


def h_conduct_export(app, req, case):
    flag = req.query.get("with_inference", "0")
    if flag not in ("0", "1", "true", "false"):
        raise HttpError(400, "with_inference must be 1 or 0")
    with _store(app, case) as (conn, pin):
        try:
            fmt = req.query.get("format", "md")
            made = conduct.export(conn, pin.path, fmt, req.query.get("status", "active"),
                                  req.query.get("sort", "date"), flag in ("1", "true"))
        except conduct.ConductError as e:
            raise HttpError(400, str(e)) from None
    return {"format": fmt.strip().lower(), "filename": "conduct-log." + fmt.strip().lower(), "text": made["text"],
            "summary_text": made["summary_text"], "count": made["count"], "notice": conduct.NOTICE}
def _typed_documents(docs_in):
    if not isinstance(docs_in, list):
        raise HttpError(400, "documents must be a list")
    out = []
    for d in docs_in:
        if not isinstance(d, dict) or not isinstance(d.get("document_id"), str):
            raise HttpError(400, "each document needs a document_id")
        out.append((d["document_id"], d.get("locator")))  # the page or place is checked by witnesses
    return out


def _list_of(body, key, what):
    value = body.get(key, [])
    if not isinstance(value, list):
        raise HttpError(400, f"{key} must be a list of {what}")
    return value


def h_witnesses(app, req, case):
    """The witness list without contact details (has_contact says whether some are on file)."""
    with _store(app, case) as (conn, pin):
        try:
            items = witnesses.list_(conn, req.query.get("status", "open"))
        except witnesses.WitnessError as e:
            raise HttpError(400, str(e)) from None
        return {"witnesses": items, "counts": witnesses.counts(conn)}


def h_witness_add(app, req, case):
    body = req.json()
    facts_in, leads = _list_of(body, "facts", "fact ids"), _list_of(body, "leads", "notes")
    pairs = _typed_documents(body.get("documents", []))
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = witnesses.add(conn, body.get("name"), body.get("description"), body.get("role"),
                                 body.get("knowledge"), body.get("subjects"), body.get("when"), body.get("stance"),
                                 body.get("supports"), body.get("status"), facts_in, pairs, leads,
                                 body.get("contact"), by=store.attribution(req.identity.author), matter_dir=pin.path)
        except (witnesses.WitnessError, subcase.SubcaseError) as e:
            raise HttpError(400, str(e)) from None
        return {"witness": made}


def h_witness_update(app, req, case):
    body = req.json()
    keys = {"name": "name", "description": "description", "role": "role", "knowledge": "knowledge",
            "subjects": "subjects", "when": "when_text", "stance": "stance", "supports": "supports"}
    fields = {field: body[k] for k, field in keys.items() if k in body}
    facts_in, leads = _list_of(body, "facts", "fact ids"), _list_of(body, "leads", "notes")
    pairs = _typed_documents(body.get("documents", []))
    contact = body["contact"] if "contact" in body else witnesses._UNSET
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = witnesses.update(conn, req.params["witness"], store.attribution(req.identity.author),
                                    body.get("status"), body.get("note"), fields, facts_in, pairs, leads, contact,
                                    matter_dir=pin.path)
        except (witnesses.WitnessError, subcase.SubcaseError) as e:
            raise HttpError(404 if e.kind == "not-found" else 400, str(e)) from None
        return {"witness": made}


def h_witness_contact(app, req, case):
    """One witness's contact details, asked for on purpose; never part of a list."""
    with _store(app, case) as (conn, pin):
        if witnesses.get(conn, req.params["witness"]) is None:
            raise HttpError(404, "No such witness in this case.")
        return {"contact": witnesses.get_contact(conn, req.params["witness"])}


def h_witness_disclosure(app, req, case):
    with _store(app, case) as (conn, pin):
        md, warnings = witnesses.disclosure_markdown(conn, req.query.get("unidentified") in ("1", "true"),
                                                     case_title=case.get("title"))
    return {"markdown": md, "warnings": warnings}


# -- finding a lawyer (outreach log): the person's side. The page drafts nothing it sends: a
# message comes back as text and a mailto: link for the person's own mail program. Reading mail
# and saving drafts stay in the terminal (`matter.py outreach mail`), behind their own consent.

OUTREACH_SETTABLE = ("follow_up_days", "max_follow_ups", "watch_names")
OUTREACH_FIELD = {"court": "the court", "role": "your role", "issue_general": "what the case is about",
                  "sender_name": "your name"}
OUTREACH_CHOICES = {"channels": [[k, ol.CHANNEL_LABELS[k]] for k in ol.CHANNELS],
                    "outcomes": [[k, ol.OUTCOME_LABELS[k]] for k in ol.OUTCOMES],
                    "posture": list(ol.POSTURE_KEYS), "required": list(oc.REQUIRED)}
ABOUT = "About you and the case"  # the page's section for the posture; errors point to it by name


OUTREACH_LABEL = {  # a refusal's field name -> the page's label for it
    "follow_up_days": "Days to wait for an answer",
    "max_follow_ups": "Follow-ups before an office counts as no response",
    "org": "Firm or organization", "intake_url": "Intake or contact page", "source_url": "A page about them",
    "case_type": "Kind of case", "issue_general": "What the case is about", "deadline": "Next deadline",
    "deadline_label": "What is due then", "fee": "Fee arrangements you can consider",
    "representation": "What help you want", "sender_name": "Your name", "callback_phone": "Your call-back number"}


def _outreach_error(e, conn=None):
    """The refusal in the page's words: its field labels, and names instead of ids."""
    msg = re.sub(r"^no (office|attempt|reply) with id '.*?'(?: in this case)?$", r"No such \1 in this case.", str(e))
    field, _, rest = msg.partition(" ")
    if field in OUTREACH_LABEL:
        msg = f"{OUTREACH_LABEL[field]} {rest}"

    def named(m):
        t = ol.thread(conn, m[0]) if conn is not None else None
        return t["name"] if t else "that office"
    msg = re.sub(r"\bor_[0-9a-f]{12}\b", named, msg)
    msg = re.sub(r"\boa_[0-9a-f]{12}\b", "that entry", msg)
    msg = re.sub(r"\bom_[0-9a-f]{12}\b", "that reply", msg)
    if msg.startswith("that "):
        msg = "T" + msg[1:]
    return HttpError(404 if e.kind == "not-found" else 409 if e.kind == "duplicate" else 400, msg)


def _mailto(to, subject, body):
    """A mailto: link (RFC 6068): the address, then the subject and body percent-encoded, line
    breaks as CRLF. Opening it hands the message to the person's mail program; nothing is sent here."""
    enc = lambda s: quote(s.replace("\r\n", "\n").replace("\n", "\r\n"), safe="")  # noqa: E731
    return f"mailto:{quote(to, safe='@')}?subject={enc(subject)}&body={enc(body)}"


def h_outreach(app, req, case):
    """Every office with its attempts and where it stands, what is due, replies waiting for review,
    the settings this page changes, and the choices its forms offer. Never creates the tables."""
    with _store(app, case) as (conn, pin):
        conf = ol.settings(conn)
        return {"board": ol.board(conn), "due": ol.due(conn), "replies": om.findings(conn),
                "settings": {k: conf[k] for k in ("posture",) + OUTREACH_SETTABLE}, "choices": OUTREACH_CHOICES}


def h_outreach_add(app, req, case):
    body = req.json()
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = ol.add_contact(conn, name=body.get("name"), org=body.get("org"), email=body.get("email"),
                                  phone=body.get("phone"), intake_url=body.get("intake_url"),
                                  source_url=body.get("source_url"), found_via=body.get("found_via"),
                                  practice_area=body.get("practice_area"), jurisdiction=body.get("jurisdiction"),
                                  by=store.attribution(req.identity.author))
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        return {"office": ol.thread(conn, made["id"])}


def h_outreach_contact(app, req, case):
    """Set, correct or clear an office's email, phone and organization. A field left out is kept and an
    empty one is cleared; `source_url` is the page that publishes what is sent."""
    body = req.json()
    office = req.params["office"]
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = ol.update_contact(conn, office, email=body.get("email"), phone=body.get("phone"),
                                     org=body.get("org"), source_url=body.get("source_url"),
                                     by=store.attribution(req.identity.author))
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        return {"office": made}


def h_outreach_log(app, req, case):
    body = req.json()
    office = req.params["office"]
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = ol.log_attempt(conn, office, channel=body.get("channel"), outcome=body.get("outcome"),
                                  occurred_on=body.get("occurred_on"), direction=body.get("direction") or "out",
                                  due_on=body.get("due_on"), note=body.get("note"),
                                  by=store.attribution(req.identity.author))
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        warning = made.pop("warning")
        return {"attempt": made, "warning": warning, "office": ol.thread(conn, office)}


def h_outreach_withdraw(app, req, case):
    body = req.json()
    with _store(app, case, write=True) as (conn, pin):
        try:
            made = ol.withdraw(conn, req.params["attempt"], reason=body.get("reason"),
                               by=store.attribution(req.identity.author))
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        return {"attempt": made, "office": ol.thread(conn, made["recipient_id"])}


def h_outreach_script(app, req, case):
    """The next email (with a mailto: link), a call script or a voicemail, for one office."""
    kind = req.query.get("kind", "email")
    if kind not in ("email", "call", "voicemail"):
        raise HttpError(400, "kind must be email, call or voicemail")
    office = req.params["office"]
    with _store(app, case) as (conn, pin):
        t = ol.thread(conn, office)
        if t is None:
            raise HttpError(404, "No such office in this case.")
        p = ol.settings(conn)["posture"]
        missing = [OUTREACH_FIELD[k] for k in oc.REQUIRED if not p.get(k)]
        if missing:
            raise HttpError(400, f"Fill in {ABOUT} first. Missing: {', '.join(missing)}.")
        if kind == "voicemail" and not p.get("callback_phone"):
            raise HttpError(400, f"A voicemail needs your call-back number. Add it under {ABOUT}.")
        if kind == "email" and not t["email"]:
            raise HttpError(400, f"{t['name']} has no email address yet. Add one under Edit contact details.")
        if kind == "email" and t["email_problem"] and t["state"] not in ol.SUPPRESSING:
            raise HttpError(400, f"No email can be written yet: {t['name']} {t['email_problem']}. Add the page under Edit "
                                 "contact details, or call.")
        if kind == "email" and t["reply_waiting"]:
            raise HttpError(400, f"{t['name']} sent a reply that waits for your review. Confirm or dismiss it under "
                                 "Replies to review before you write again.")
        try:
            if kind == "email":
                made = oc.next_email(conn, office)
                return made | {"mailto": _mailto(made["to"], made["subject"], made["body"])}
            return (oc.call_script if kind == "call" else oc.voicemail_script)(conn, office, log_hint=False)
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None


def h_outreach_settings(app, req, case):
    """The case posture (merged: an empty field clears it) and the follow-up cadence. Everything is
    checked before anything is saved. Mail settings stay with `matter.py outreach set`."""
    body = req.json()
    unknown = sorted(set(body) - {"posture", *OUTREACH_SETTABLE})
    if unknown:
        raise HttpError(400, f"unknown setting {', '.join(unknown)}: this page changes the case posture, "
                             "follow_up_days, max_follow_ups and watch_names; mail settings are set in the terminal")
    if "posture" in body and not isinstance(body["posture"], dict):
        raise HttpError(400, "posture must be a set of fields")
    by = store.attribution(req.identity.author)
    with _store(app, case, write=True) as (conn, pin):
        changes = {k: body[k] for k in OUTREACH_SETTABLE if k in body}
        if "posture" in body:
            changes["posture"] = ol.settings(conn)["posture"] | body["posture"]
        try:
            for key, value in changes.items():
                ol._check_setting(key, value)
            oc.check_posture(body.get("posture") or {})
            conf = ol.settings(conn)
            for key, value in changes.items():
                conf = ol.set_setting(conn, key, value, by=by)
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        return {"settings": {k: conf[k] for k in ("posture",) + OUTREACH_SETTABLE}}


def h_outreach_review(app, req, case):
    """Confirm what a reply found by the mail check says (it becomes an inbound email attempt) or
    dismiss it. A person's decision, made once."""
    body = req.json()
    with _store(app, case, write=True) as (conn, pin):
        try:
            item = om.review(conn, req.params["reply"], body.get("decision"), outcome=body.get("outcome") or None,
                             due_on=body.get("due_on") or None, by=store.attribution(req.identity.author))
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
        return {"reply": item, "office": ol.thread(conn, item["recipient_id"])}


def h_outreach_efforts(app, req, case):
    """The list of efforts to find a lawyer, as Markdown (optionally with an unsigned declaration
    draft) or a spreadsheet. Notes never appear in it."""
    fmt, decl = req.query.get("format", "md"), req.query.get("declaration", "0")
    if decl not in ("0", "1"):
        raise HttpError(400, "declaration must be 0 or 1")
    if fmt == "csv" and decl == "1":
        raise HttpError(400, "The declaration draft comes with the Markdown list, not the spreadsheet.")
    with _store(app, case) as (conn, pin):
        waiting = len(om.findings(conn)) if decl == "1" else 0
        if waiting:  # one of them may be the lawyer who said yes
            raise HttpError(400, f"{waiting} {'reply waits' if waiting == 1 else 'replies wait'} for your review. "
                                 "Confirm or dismiss each one under Replies to review, then make the declaration draft.")
        try:
            text = oe.export(conn, fmt, decl == "1")
        except ol.OutreachLogError as e:
            raise _outreach_error(e, conn) from None
    return {"format": fmt, "filename": f"efforts-to-obtain-counsel.{fmt}", "text": text}


def _drafts(root):
    out = []
    for fp in ingest.walk_files(root):
        if fp.lower().endswith(DRAFT_EXTS + UNSUPPORTED_DRAFT_EXTS) and not os.path.islink(fp):
            out.append(os.path.relpath(fp, root).replace(os.sep, "/"))
    return sorted(out, key=str.lower)


def h_drafts(app, req, case):
    with _pin(app, case) as pin:
        return {"drafts": [{"path": p, "supported": p.lower().endswith(DRAFT_EXTS)} for p in _drafts(pin.path)]}


def h_brief_check(app, req, case):
    from . import briefcheck, draftdocs
    body = req.json()
    path, mode = body.get("path"), body.get("mode") or "brief"
    if mode not in ("brief", "complaint"):
        raise HttpError(400, "mode must be brief or complaint")
    with _pin(app, case) as pin:
        if not isinstance(path, str) or path not in _drafts(pin.path):  # only names this case's own walk produced
            raise HttpError(400, "Pick a draft from this case.")
        if path.lower().endswith(UNSUPPORTED_DRAFT_EXTS):
            raise HttpError(400, "Save the draft as .docx, .pdf, .md or .txt and select that copy.")
        limit = draftdocs.MAX_DRAFT_BYTES if path.lower().endswith((".pdf", ".docx")) else None
        draft = pin.read(path, limit=limit)
        if limit is not None and len(draft) > limit:
            raise HttpError(400, f"This draft exceeds the {limit}-byte size limit.")
        cites = briefcheck.CiteCheck(caller_id=req.identity.name)  # bare case cites to CourtListener, by default
        try:
            rep = briefcheck.check(pin.path, os.path.join(pin.path, path), mode=mode, cites=cites,
                                   draft_bytes=draft)
        except (ValueError, FileNotFoundError) as e:
            raise HttpError(400, f"Brief check refused: {e}") from None
        if rep.draft_sha256 != hashlib.sha256(pin.read(path, limit=len(draft))).hexdigest():
            raise HttpError(409, "The draft changed while it was being checked. Save it, then run the check again.")
        pin.check()
    return {"exit_code": rep.exit_code, "summary": rep.summary(), "report": rep.render()}


def h_packet(app, req, case):
    layer = req.query.get("layer") or "3min"
    if layer not in LAYERS:
        raise HttpError(400, f"layer must be one of {', '.join(LAYERS)}")
    with _store(app, case) as (conn, pin):
        return {"layer": layer, "text": pk.packet(conn, pin.path, layer=layer)}


def h_caselaw(app, req, case):
    with _pin(app, case) as pin:
        pin.check()
        return {"caselaw": caselaw.state(pin.path)}


def h_caselaw_set(app, req, case):
    """The person's button press: on or off. The server names the issuer; the body can't."""
    on = req.json().get("on")
    if not isinstance(on, bool):
        raise HttpError(400, "Send on: true or on: false.")
    with _pin(app, case) as pin:
        pin.check()
        if on:
            caselaw.turn_on(pin.path, req.identity.name, "web-ui")
        else:
            caselaw.turn_off(pin.path, req.identity.name, "web-ui")
        pin.check()
        return {"caselaw": caselaw.state(pin.path)}


def h_courtlistener_key(app, req, case):
    """Save or forget the operator's CourtListener key. The key is never sent back."""
    body = req.json()
    if body.get("forget") is True:
        credentials.forget_courtlistener_token()
    else:
        try:
            credentials.save_courtlistener_token(body.get("key"))
        except ValueError as e:
            raise HttpError(400, str(e)) from None
    return {"key": credentials.courtlistener_token_source()}


CASE = r"/cases/(?P<case>[0-9a-f]{16})"
ORDER_PAGE = CASE + r"/orders/(?P<digest>[0-9a-f]{64})/(?P<page>[1-9][0-9]{0,6})"
PASSAGE = CASE + r"/timeline/(?P<fact>a_[0-9a-f]{12})/(?P<ref>[0-9a-f]{64})"
ITEM = r"(?P<item>am_[0-9a-f]{12})"  # an amendment-list item id
CITEM = r"(?P<entry>ce_[0-9a-f]{12})"  # a conduct-log entry id
WITNESS = r"(?P<witness>w_[0-9a-f]{12})"  # a witness-list entry id
OFFICE = r"(?P<office>or_[0-9a-f]{12})"  # an office on the outreach board
ATTEMPT = r"(?P<attempt>oa_[0-9a-f]{12})"  # an outreach attempt
REPLY = r"(?P<reply>om_[0-9a-f]{12})"  # a reply the mail check found
# (method, path under /api/v0, action, handler). Every API route is here, and App.handle runs
# the policy before any handler, so no route can skip authorization.
ROUTES = [
    ("GET", r"/session", "read", h_session),
    ("GET", r"/cases", "read", h_cases),
    ("POST", r"/cases", "create-case", h_case_create),
    ("GET", CASE + r"/status", "read", h_status),
    ("GET", CASE + r"/documents", "read", h_documents),
    ("POST", CASE + r"/verify", "read", h_verify),
    ("POST", CASE + r"/scan", "write", h_scan),
    ("PUT", CASE + r"/files", "write", h_upload),
    ("GET", ORDER_PAGE, "read", h_order_page),
    ("POST", ORDER_PAGE + "/dates", "write", h_order_date),
    ("GET", CASE + r"/deadlines", "read", h_deadlines),
    ("GET", CASE + r"/timeline", "read", h_timeline),
    ("GET", PASSAGE, "read", h_passage),
    ("GET", CASE + r"/issues", "read", h_issues),
    ("POST", CASE + r"/issues", "write", h_issue_update),
    ("GET", CASE + r"/facts", "read", h_facts),
    ("POST", CASE + r"/facts", "write", h_fact_add),
    ("GET", CASE + r"/amendments", "read", h_amendments),
    ("POST", CASE + r"/amendments", "write", h_amendment_add),
    ("POST", CASE + r"/amendments/" + ITEM + r"/status", "write", h_amendment_status),
    ("GET", CASE + r"/conduct", "read", h_conduct),
    ("POST", CASE + r"/conduct", "write", h_conduct_add),
    ("GET", CASE + r"/conduct/export", "read", h_conduct_export),
    ("POST", CASE + r"/conduct/" + CITEM + r"/status", "write", h_conduct_status),
    ("GET", CASE + r"/witnesses", "read", h_witnesses),
    ("POST", CASE + r"/witnesses", "write", h_witness_add),
    ("GET", CASE + r"/witnesses/disclosure", "read", h_witness_disclosure),
    ("POST", CASE + r"/witnesses/" + WITNESS, "write", h_witness_update),
    ("GET", CASE + r"/witnesses/" + WITNESS + r"/contact", "read", h_witness_contact),
    ("GET", CASE + r"/outreach", "read", h_outreach),
    ("POST", CASE + r"/outreach/offices", "write", h_outreach_add),
    ("POST", CASE + r"/outreach/offices/" + OFFICE + r"/attempts", "write", h_outreach_log),
    ("POST", CASE + r"/outreach/offices/" + OFFICE + r"/contact", "write", h_outreach_contact),
    ("GET", CASE + r"/outreach/offices/" + OFFICE + r"/script", "read", h_outreach_script),
    ("POST", CASE + r"/outreach/attempts/" + ATTEMPT + r"/withdraw", "write", h_outreach_withdraw),
    ("POST", CASE + r"/outreach/settings", "write", h_outreach_settings),
    ("POST", CASE + r"/outreach/replies/" + REPLY, "write", h_outreach_review),
    ("GET", CASE + r"/outreach/efforts", "read", h_outreach_efforts),
    ("GET", CASE + r"/drafts", "read", h_drafts),
    ("POST", CASE + r"/brief-check", "read", h_brief_check),
    ("GET", CASE + r"/packet", "read", h_packet),
    ("GET", CASE + r"/caselaw", "read", h_caselaw),
    ("POST", CASE + r"/caselaw", "write", h_caselaw_set),
    ("POST", r"/courtlistener-key", "account", h_courtlistener_key),
]


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer.server_bind runs socket.getfqdn(host): a reverse DNS lookup that can reach a
        # resolver. The name is always 127.0.0.1 here, so skip the lookup.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]
        self.setup_environ()


class QuietHandler(WSGIRequestHandler):
    server_version = "MatterKit"

    def log_message(self, fmt, *args):  # one short line per request; never headers (the token lives there)
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write(f"  {self.command} {self.path.split('?')[0]} -> {args[1] if len(args) > 1 else ''}\n")


def make(workspace, operator, port=0, policy=allow_local_operator):
    """Bind 127.0.0.1 (never another address) and return (server, app, url)."""
    if not os.path.isdir(workspace):
        raise ValueError(f"not a folder: {workspace}")
    token = secrets.token_urlsafe(32)
    app = App(workspace, operator, token, policy=policy)
    server = make_server("127.0.0.1", port, app, server_class=ThreadingWSGIServer, handler_class=QuietHandler)
    app.set_port(server.server_port)
    return server, app, f"http://127.0.0.1:{server.server_port}/#t={token}"


def serve(workspace, operator, port=0, open_browser=True):
    server, app, url = make(workspace, operator, port)
    print(f"Matter Kit is open at {url}", flush=True)
    print("Keep this window open while you work. Press Ctrl+C to stop.", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
