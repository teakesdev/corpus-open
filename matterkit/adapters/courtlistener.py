"""CourtListener REST search adapter (R2). stdlib urllib only.

Terms reviewed 2026-09-09: not legal advice; queries you send are yours;
do not present results as FLP-verified analysis; free authenticated
throttle 5/min · 50/hr · 125/day; no extra paid tier in this adapter.
Lookup never writes source-checked — only resolved with provenance.

Transport (chair 2026-09-09): NO HTTP redirects. A 3xx is ConsentError and
must not produce a second request. Auth mode: authenticated fails before
egress if there is no key (COURTLISTENER_TOKEN or the stored one, see
matterkit.credentials); auto is authenticated, and with no key it refuses
before egress too (CourtListener answers keyless search with 401, seen
2026-11-06). Only an explicit anonymous sends without a key, and only under a
grant a person issued: the case's default grant (consent.CASE_DEFAULTS) sends
with a key or not at all, as the case cite default does. Anonymous never
sends Authorization. Mode is recorded; the token
is not.

Docket entries: a query with search_type "dockets" asks the RECAP index (type=r, highlights on) and
maps one result per matching docket entry, labelled a docket entry and never an opinion. RECAP search
answers 401 without a key (seen 2026-12-08), so it always needs one: no key, or --auth anonymous,
refuses before egress. A `courts` list narrows opinion or docket search (the court parameter,
space-separated); CourtListener ignores an id it does not know when others are good.

Waiting: CourtListener's search has answered in 50 to 95 seconds under load
(measured 2026-12-08), so one request waits TIMEOUT_S (MATTER_COURTLISTENER_TIMEOUT
sets another number of seconds). A timeout or a 502/503/504 is tried once more,
to the same URL, after a short pause. A redirect, a refused key and a throttle
(429) are never tried again. Every failure ends in a RuntimeError that says what
happened, because a search that did not answer says nothing about the law.
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import credentials
from ..citations import now_iso
from ..consent import ConsentError
from ..search import SEARCH_TYPES, SearchQuery, SearchResult, log_egress, parse_courts

ENDPOINT_HOST = "www.courtlistener.com"
SEARCH_URL = "https://www.courtlistener.com/api/rest/v4/search/"
UA = "Corpus-Open-matter-kit/0.2 (R2 manual lookup; not a commercial crawl)"
AUTH_MODES = {"anonymous", "authenticated"}
TIMEOUT_S = 120.0
ATTEMPTS = 2
RETRY_WAIT_S = 3.0
RETRY_HTTP = {502, 503, 504}
_sleep = time.sleep  # a name of its own so tests can stand in for it


def timeout_s() -> float:
    """Seconds one request waits: MATTER_COURTLISTENER_TIMEOUT when it is a positive number."""
    try:
        v = float(os.environ.get("MATTER_COURTLISTENER_TIMEOUT", ""))
    except ValueError:
        return TIMEOUT_S
    return v if v > 0 else TIMEOUT_S


def _timed_out(e: BaseException) -> bool:
    if isinstance(e, TimeoutError):
        return True
    reason = getattr(e, "reason", None)
    return isinstance(reason, TimeoutError) or "timed out" in str(reason or e).lower()


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ConsentError(
            f"refusing HTTP {code} redirect to {newurl} — destination is not "
            "in the grant's endpoints; no follow")


def opener():
    """HTTPS/HTTP opener with redirects disabled. Shared so tests can wrap it."""
    return urllib.request.build_opener(_RefuseRedirects)


class CourtListenerFreeAdapter:
    provider = "courtlistener-free"
    endpoint = ENDPOINT_HOST

    def __init__(self, matter_dir: str, auth_mode: str = "anonymous"):
        mode = (auth_mode or "anonymous").strip().lower()
        # auto means "use the key". CourtListener refuses keyless search (401, seen 2026-11-06), so
        # auto with no key refuses in search(), after the consent check and before any egress.
        # Only an explicit "anonymous" sends without one.
        self._auto = mode == "auto"
        if mode == "auto":
            mode = "authenticated"
        if mode not in AUTH_MODES:
            raise ConsentError(f"auth_mode must be anonymous|authenticated|auto, not {auth_mode!r}")
        self.matter_dir = matter_dir
        self.auth_mode = mode

    def search(self, query: SearchQuery, caller_id: str) -> list[SearchResult]:
        from .. import consent
        if query.search_type not in SEARCH_TYPES:
            raise ValueError(f"search_type must be one of {', '.join(SEARCH_TYPES)}, not {query.search_type!r}")
        dockets = query.search_type == "dockets"
        courts = parse_courts(query.courts)
        grant = consent.authorize(
            self.matter_dir, self.provider, self.endpoint, "query_text", caller_id)
        if self.auth_mode == "anonymous" and grant.get("kind") == consent.DEFAULT:
            raise ConsentError(
                "a search without a CourtListener key needs case law search turned on by a person for this "
                "case; the case's default sends searches only with a key — refusing egress")
        if dockets and self.auth_mode == "anonymous":
            raise ConsentError(
                "docket search needs a free CourtListener key: RECAP search refuses a request without one, "
                "and an anonymous request never carries it — refusing egress")
        q = (query.text or "").strip()
        if not q:
            raise ValueError("empty query")
        token = credentials.courtlistener_token() if self.auth_mode == "authenticated" else ""
        if dockets and not token:
            raise ConsentError(
                "docket search requires a free CourtListener key (RECAP search refuses a request without "
                "one), saved in Matter Kit's Case law lookups panel, with `matter.py courtlistener key`, or "
                "set as COURTLISTENER_TOKEN; get one at https://www.courtlistener.com/profile/api/ — "
                "refusing egress")
        if self._auto and not token:
            raise ConsentError(
                "case law search requires a free CourtListener key (CourtListener refuses searches without "
                "one), saved in Matter Kit's Case law lookups panel, with `matter.py courtlistener key`, or "
                "set as COURTLISTENER_TOKEN; get one at https://www.courtlistener.com/profile/api/ — "
                "refusing egress. (--auth anonymous sends without a key anyway.)")
        if self.auth_mode == "authenticated" and not token:
            raise ConsentError(
                "authenticated mode requires a CourtListener key (COURTLISTENER_TOKEN or one saved "
                "with Matter Kit) — refusing egress (no silent anonymous fallback)")
        params = {"q": q, "type": "r" if dockets else "o"}
        if dockets:
            params["highlight"] = "on"  # <mark> tags in the text, stripped below; page_size is not read
        elif query.limit:
            params["page_size"] = str(min(int(query.limit), 20))
        if courts:
            params["court"] = " ".join(courts)
        url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
        log_egress(self.matter_dir, self.provider, self.endpoint, "query_text", q)
        body = get_json(url, auth_mode=self.auth_mode, token=token)
        if dockets:
            return docket_entries(body, query.limit, self.provider, self.auth_mode == "authenticated")
        out = []
        for hit in (body.get("results") or [])[: query.limit]:
            cites = hit.get("citation") or []
            citation = cites[0] if cites else (hit.get("caseName") or "")
            path = hit.get("absolute_url") or ""
            src = "https://www.courtlistener.com" + path if path.startswith("/") else path
            out.append(SearchResult(
                authority_id=f"cl:{hit.get('cluster_id') or hit.get('id')}",
                citation=str(citation),
                name=str(hit.get("caseName") or hit.get("caseNameFull") or ""),
                snippet=_snippet(hit),
                jurisdiction=str(hit.get("court_citation_string") or hit.get("court") or "") or None,
                provenance={
                    "provider": self.provider,
                    "url": src,
                    "retrieved_at": now_iso(),
                    "cluster_id": hit.get("cluster_id"),
                    "dateFiled": hit.get("dateFiled"),
                    "status": hit.get("status"),
                    "authenticated": self.auth_mode == "authenticated",
                },
                effective_date=hit.get("dateFiled"),
            ))
        return out


_TAG = re.compile(r"</?[A-Za-z][^>]*>")
NOT_AN_OPINION = ("RECAP docket entry, not an opinion; not source-checked. Only what someone uploaded to "
                  "RECAP is here: read the filing or the court's own docket before relying on it.")


def _clean(v, cap: int = 500) -> str:
    """Text from CourtListener's highlighted HTML: tags removed, entities unescaped, blanks collapsed."""
    if not isinstance(v, str):
        return ""
    return " ".join(html.unescape(_TAG.sub("", v)).split())[:cap]


def _scalar(v):
    return v if isinstance(v, (int, str)) and not isinstance(v, bool) else None


def _url(path) -> str:
    """A CourtListener page from its path. Anything that is not a path on the site is not followed."""
    return "https://www.courtlistener.com" + path if isinstance(path, str) and path.startswith("/") else ""


def docket_entries(body, limit, provider: str = "courtlistener-free", authenticated: bool = True) -> list[SearchResult]:
    """One SearchResult per docket entry in a RECAP (type=r) answer, at most `limit`. A docket CourtListener
    returns with no entry text is one result for the docket. Missing or odd fields are tolerated."""
    dockets = body.get("results") if isinstance(body, dict) else None
    out: list[SearchResult] = []
    now = now_iso()
    for d in dockets if isinstance(dockets, list) else []:
        if not isinstance(d, dict):
            continue
        docs = d.get("recap_documents")
        docs = [x for x in docs if isinstance(x, dict)] if isinstance(docs, list) else []
        meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
        name = _clean(d.get("caseName")) or _clean(d.get("case_name_full"))
        number = _clean(d.get("docketNumber"), 100)
        docket_url = _url(d.get("docket_absolute_url"))
        if not (docs or name or number or docket_url):
            continue
        base = {
            "provider": provider, "retrieved_at": now, "authenticated": authenticated, "note": NOT_AN_OPINION,
            "court_id": _clean(d.get("court_id"), 40) or None, "docket_number": number or None,
            "docket_id": _scalar(d.get("docket_id")), "docket_url": docket_url or None,
            "docket_filed": _scalar(d.get("dateFiled")), "more_entries": meta.get("more_docs") is True,
        }
        court = _clean(d.get("court_citation_string"), 100) or _clean(d.get("court"), 100) or None
        for doc in docs or [None]:
            doc = doc or {}
            entry = _scalar(doc.get("entry_number"))
            if entry is None:
                entry = _scalar(doc.get("document_number"))
            doc_url = _url(doc.get("absolute_url"))
            prov = dict(base, url=doc_url or docket_url, kind="docket entry" if docs else "docket",
                        entry_number=entry, attachment_number=_scalar(doc.get("attachment_number")),
                        entry_filed=_scalar(doc.get("entry_date_filed")),
                        description=_clean(doc.get("description")) or _clean(doc.get("short_description")),
                        is_available=doc.get("is_available") is True, page_count=_scalar(doc.get("page_count")))
            ident = doc.get("id") if _scalar(doc.get("id")) is not None else None
            out.append(SearchResult(
                authority_id=f"cl-recap:{ident}" if ident is not None else f"cl-docket:{base['docket_id']}:{entry}",
                citation=", ".join(x for x in (number, f"entry {entry}" if entry is not None else "") if x) or name,
                name=name,
                snippet=_clean(doc.get("snippet")),
                jurisdiction=court,
                provenance=prov,
                effective_date=prov["entry_filed"] or base["docket_filed"],
            ))
    return out[: int(limit)] if limit else out


def _snippet(hit: dict) -> str:
    ops = hit.get("opinions") or []
    if ops and ops[0].get("snippet"):
        return str(ops[0]["snippet"]).replace("\n", " ").strip()[:500]
    return str(hit.get("caseName") or "")[:500]


def get_json(url: str, auth_mode: str = "anonymous", token: str = "") -> dict:
    if auth_mode not in AUTH_MODES:
        raise ConsentError(f"auth_mode must be anonymous|authenticated, not {auth_mode!r}")
    if auth_mode == "authenticated" and not token:
        raise ConsentError("authenticated mode requires a token — no egress")
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if auth_mode == "authenticated":
        headers["Authorization"] = "Token " + token
    req = urllib.request.Request(url, headers=headers, method="GET")
    wait = timeout_s()
    for attempt in range(1, ATTEMPTS + 1):
        again = attempt < ATTEMPTS
        try:
            with opener().open(req, timeout=wait) as resp:
                raw = resp.read()
            break
        except ConsentError:
            raise
        except urllib.error.HTTPError as e:
            e.close()  # the error holds the response's open socket; headers stay readable
            if 300 <= int(e.code) < 400:
                loc = e.headers.get("Location", "") if e.headers else ""
                raise ConsentError(
                    f"refusing HTTP {e.code} redirect to {loc} — no follow") from e
            if int(e.code) in (401, 403):
                raise RuntimeError(
                    f"CourtListener HTTP {e.code}: it refused the request without a valid key. Save a free "
                    "CourtListener key (https://www.courtlistener.com/profile/api/) in Matter Kit's Case law "
                    "lookups panel or set COURTLISTENER_TOKEN") from e
            if int(e.code) in RETRY_HTTP and again:
                _sleep(RETRY_WAIT_S)
                continue
            raise RuntimeError(f"CourtListener HTTP {e.code}: {e.reason}") from e
        except (OSError, http.client.HTTPException) as e:  # URLError and TimeoutError are OSErrors
            if not _timed_out(e):
                raise RuntimeError(
                    f"CourtListener could not be reached ({getattr(e, 'reason', None) or e}). Nothing was "
                    "searched; this says nothing about whether cases exist.") from e
            if again:
                _sleep(RETRY_WAIT_S)
                continue
            raise RuntimeError(
                f"CourtListener did not answer within {wait:g} seconds ({ATTEMPTS} tries). Its search can be "
                "slow under load; this says nothing about whether cases exist. Try again later, narrow the "
                "query (a court or a quoted phrase), or set MATTER_COURTLISTENER_TIMEOUT to wait longer.") from e
    return json.loads(raw.decode("utf-8"))
