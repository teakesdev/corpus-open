"""Vaquill case law search adapter. stdlib urllib + json only. RFC 0001 amendment 2026-12-09.

POST https://api.vaquill.ai/api/v1/us/cases/search with `Authorization: Bearer vq_key_...`, a JSON body
{query, limit, passages: 1, and optionally courtIds, state, dateFrom, dateTo}, one page, no paging. The
answer's results (id, opinionId, title, citation, jurisdiction, date, url, snippet, passages, a citator
status, and the case with its court, publication status, docket number and citations) become
SearchResults that say they came from Vaquill, are a lookup only and are not source-checked. Fields that
are missing or odd are tolerated. Docs read 2026-12-08; the shape was NOT tested against the live API.

Terms of use that bind this adapter (https://www.vaquill.ai/terms, last updated 2026-12-04):
- Results may be stored only to power your own product or work (the case's saved answers, section 21.3);
  they may not be redistributed as a dataset or an API, or used to build a competing product.
- Wherever output is shown to an end user it carries the credit line "Legal data by Vaquill AI"
  (section 21.9); the kit prints it with every Vaquill result list.
- API keys never go in a public repository (section 21.11): the key lives in the person's settings
  folder (matterkit.credentials) or VAQUILL_API_KEY, never in a case folder, a log or an error message.
- Vaquill states it writes none of the query text to its database or logs (its section 9).
- It is a paid API: a search costs 4 credits ($0.04) per page, and an empty page is charged too. Use that is
  not commercial can be free, as credit Vaquill grants on request: the email is contact@vaquill.ai (leak-scan: allow)
  and the credit is discretionary, so Vaquill may withdraw it (section 21.5).

Transport and money (decisions 2026-12-09): there is no automatic retry of anything, because a second request
can charge a second time, and no Idempotency-Key, which would make Vaquill store the response for 24 hours.
NO HTTP redirects: a 3xx is a ConsentError and produces no second request. One egress-log line is written
per request, hash only, before the request goes. The grant is off by default (never a case default), the
key is required (VAQUILL_API_KEY wins over the stored one) and `--auth anonymous` is refused. Every
failure ends in a RuntimeError that says what happened and, where Vaquill says so, whether it charged:
422 and 502 are not charged, 500 and 503 are refunded, a 504 or a timeout is unknown. Nothing the kit
raises, logs or prints contains the key, even if a server echoes it.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.request

from .. import credentials
from .. import vaquill as V
from ..citations import now_iso
from ..consent import ConsentError
from ..search import SearchQuery, SearchResult, log_egress

ENDPOINT_HOST = V.ENDPOINT
SEARCH_URL = V.SEARCH_URL
UA = "Corpus-Open-matter-kit/0.9 (manual lookup; not a commercial crawl)"
TIMEOUT_S = 60.0
NOTE = ("Vaquill AI case search result: a lookup only, not source-checked and not good law. Its red or yellow "
        "flag is Vaquill's, not the kit's. Read the case itself before relying on it.")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def timeout_s() -> float:
    """Seconds one request waits: MATTER_VAQUILL_TIMEOUT when it is a positive number."""
    try:
        v = float(os.environ.get("MATTER_VAQUILL_TIMEOUT", ""))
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


# -- reading an error --------------------------------------------------------------------------

def _clean(v, cap: int = 300) -> str:
    return _CONTROL.sub(" ", " ".join(v.split()))[:cap].strip() if isinstance(v, str) else ""


def _problem(raw: bytes) -> tuple[str, str]:
    """(detail, code) from a problem+json or plain JSON error body; "" for what is not there."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    detail = data.get("detail")
    if isinstance(detail, list):
        text = "; ".join(_clean(d.get("msg")) if isinstance(d, dict) else _clean(d) for d in detail[:5])
    elif isinstance(detail, dict):
        text = _clean(detail.get("message") or detail.get("msg") or detail.get("detail"))
    else:
        text = _clean(detail)
    text = text or _clean(data.get("title")) or _clean(data.get("message")) or _clean(data.get("error"))
    codes = [data.get(k) for k in ("code", "error_code", "error", "type")]
    if isinstance(detail, dict):
        codes.append(detail.get("code"))
    return text, " ".join(c for c in codes if isinstance(c, str)).lower()


def _http_failure(code: int, headers, raw: bytes, wait: float) -> RuntimeError:
    detail, reason = _problem(raw)
    more = f" Vaquill said: {detail}" if detail else ""
    head = f"Vaquill HTTP {code}: "
    if code == 401:
        return RuntimeError(head + "it refused the key, so no search ran. Check it at " + V.SITE + " and save it again "
                            "with `matter.py vaquill key` (or set VAQUILL_API_KEY)." + more)
    if code == 402:
        return RuntimeError(head + f"your Vaquill account does not have the credits for a search ({V.CREDITS_PER_SEARCH} "
                            "needed), so no search ran. Add credits at " + V.SITE + "; non-commercial users can ask "
                            f"{V.CREDIT_EMAIL} for free credit." + more)
    if code == 403:
        return RuntimeError(head + "it did not allow this key to search cases, so no search ran." + more)
    if code == 422:
        return RuntimeError(head + "it refused the request as malformed. No search ran and the request was not charged "
                            "(no credits)." + more)
    if code == 429:
        after = _clean(headers.get("Retry-After") if headers else None, 40)
        wait_for = f"Wait {after} seconds before asking again." if after.isdigit() else (
            f"Wait {after} before asking again." if after else "Wait a while before asking again.")
        text = (reason + " " + detail.lower())
        if "daily_cap" in text or "daily cap" in text:
            what = "its daily request limit was reached."
        elif "quota" in text:
            what = "your quota is used up."
        elif "rate_limited" in text or "rate limit" in text:
            what = "its per-minute request limit was reached."
        else:
            what = "it is limiting requests (per-minute, daily or quota)."
        return RuntimeError(head + what + " " + wait_for + " The kit does not retry." + more)
    if code == 500:
        return RuntimeError(head + "it had an internal error. The credits for this search are refunded "
                            "(Vaquill's statement for a 500), so it should not be charged. Try again later." + more)
    if code == 502:
        return RuntimeError(head + "its upstream service failed. This search was not charged. Try again later." + more)
    if code == 503:
        return RuntimeError(head + "it is unavailable. The credits for this search are refunded (Vaquill's "
                            "statement for a 503), so it should not be charged. Try again later, or with a narrower "
                            "query (fewer words, one court, a date range)." + more)
    if code == 504:
        return RuntimeError(head + "it timed out answering. Whether credits were charged is unknown: check your Vaquill "
                            "account before asking again. The kit does not retry." + more)
    return RuntimeError(head + f"unexpected answer ({_clean(str(code))}). Whether credits were charged is unknown: "
                        "check your Vaquill account." + more)


def post_json(body: dict, key: str) -> dict:
    """One POST of `body` to Vaquill, and its answer as a dict. No retry, no redirect, no message with the key."""
    def fail(message: str, cls=RuntimeError):
        return cls(message.replace(key, "[your key]") if key else message)

    req = urllib.request.Request(
        SEARCH_URL, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json",
                 "Authorization": "Bearer " + key})
    wait = timeout_s()
    try:
        with opener().open(req, timeout=wait) as resp:
            raw = resp.read()
    except ConsentError:
        raise
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read(20000) or b""
        except (OSError, http.client.HTTPException):
            err_body = b""
        e.close()  # the error holds the response's open socket; headers stay readable
        if 300 <= int(e.code) < 400:
            loc = e.headers.get("Location", "") if e.headers else ""
            raise fail(f"refusing HTTP {e.code} redirect to {loc} — no follow", ConsentError) from None
        raise fail(str(_http_failure(int(e.code), e.headers, err_body, wait))) from None
    except (OSError, http.client.HTTPException) as e:  # URLError and TimeoutError are OSErrors
        if _timed_out(e):
            raise fail(f"Vaquill did not answer within {wait:g} seconds. The search may still have run, so whether "
                       "credits were charged is unknown: check your Vaquill account before asking again. This says "
                       "nothing about whether cases exist, and the kit does not retry (a retry could charge twice). "
                       "Narrow the query (fewer words, one court, a date range), or set MATTER_VAQUILL_TIMEOUT to "
                       "wait longer.") from None
        raise fail(f"Vaquill could not be reached ({_clean(str(getattr(e, 'reason', None) or e), 150)}). No answer "
                   "came back, so nothing was searched; this says nothing about whether cases exist.") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise fail("Vaquill answered with something that is not JSON, so the answer cannot be read. The search may have run, so "
                   "whether credits were charged is unknown: check your Vaquill account.") from None
    if not isinstance(data, dict):
        raise fail("Vaquill gave an unexpected answer (not an object), so it cannot be read. Whether credits were "
                   "charged is unknown: check your Vaquill account.")
    return data


# -- reading an answer -------------------------------------------------------------------------

def _text(v, cap: int = 500) -> str:
    return _clean(v, cap)


def _ident(v):
    return str(v) if isinstance(v, (int, str)) and not isinstance(v, bool) and str(v).strip() else None


def _https(v) -> str | None:
    return v[:500] if isinstance(v, str) and v.startswith("https://") and not _CONTROL.search(v) else None


def _first_text(items) -> str:
    for it in items if isinstance(items, list) else []:
        t = _text(it.get("text") if isinstance(it, dict) else it)
        if t:
            return t
    return ""


def credits_consumed(body: dict):
    """creditsConsumed from the answer (top level, or under meta or usage), or None when it says nothing usable."""
    for box in (body, body.get("meta"), body.get("usage")):
        if isinstance(box, dict):
            v = box.get("creditsConsumed", box.get("credits_consumed"))
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                return v
    return None


def parse_answer(body, limit: int, authenticated: bool = True) -> tuple[list[SearchResult], dict]:
    """(results, {"credits": n or None}) from Vaquill's answer, at most `limit` results. Missing or odd fields
    are tolerated; a hit with nothing to name it by is left out."""
    body = body if isinstance(body, dict) else {}
    hits = body.get("results")
    now = now_iso()
    out: list[SearchResult] = []
    for hit in hits if isinstance(hits, list) else []:
        if not isinstance(hit, dict):
            continue
        case = hit.get("case") if isinstance(hit.get("case"), dict) else {}
        court = case.get("court") if isinstance(case.get("court"), dict) else {}
        status = hit.get("status")
        flag, label = (status.get("status"), status.get("label")) if isinstance(status, dict) else (status, None)
        flag = flag.strip().lower() if isinstance(flag, str) else None
        name = _text(case.get("caseName")) or _text(hit.get("title"))
        cites = hit.get("citation")
        citation = (_text(cites) if isinstance(cites, str) else _first_text(cites)) \
            or _first_text(case.get("citations")) or name
        ident = _ident(hit.get("id")) or _ident(hit.get("opinionId")) or _ident(case.get("caseId"))
        url = _https(hit.get("url"))
        if not (ident or name or citation or url):
            continue
        court_id = _text(court.get("courtId"), 60) or (_text(hit.get("jurisdiction"), 60) or None)
        court_name = _text(court.get("name"), 120) or _text(hit.get("jurisdiction"), 120) or None
        date = _text(hit.get("date"), 20) or _text(case.get("decisionDate"), 20) or None
        out.append(SearchResult(
            authority_id=f"vaquill:{ident or len(out) + 1}",
            citation=citation,
            name=name,
            snippet=_first_text(hit.get("passages")) or _text(hit.get("snippet")),
            jurisdiction=court_name,
            effective_date=date,
            provenance={
                "provider": V.PROVIDER, "url": url, "retrieved_at": now, "authenticated": authenticated,
                "kind": "case law (Vaquill)", "note": NOTE, "verified": False,
                "citator_status": flag, "citator_label": _text(label, 120) or None,
                "publication_status": _text(case.get("publicationStatus"), 60) or None,
                "court_id": court_id, "case_id": _ident(case.get("caseId")), "opinion_id": _ident(hit.get("opinionId")),
                "docket_number": _text(case.get("docketNumber"), 100) or None,
            }))
    return out[: int(limit)] if limit else out, {"credits": credits_consumed(body)}


def _key() -> str:
    key = credentials.vaquill_key()
    if not key:
        raise ConsentError(V.NO_KEY)
    if not credentials.vaquill_key_ok(key):
        raise ConsentError(V.BAD_KEY)
    return key


class VaquillAdapter:
    provider = V.PROVIDER
    endpoint = ENDPOINT_HOST
    turn_on_hint = V.TURN_ON_HINT

    def __init__(self, matter_dir: str, auth_mode: str = "auto"):
        self.auth_mode = V.check_auth(auth_mode)  # ConsentError for anonymous
        self.matter_dir = matter_dir
        self.last_meta: dict = {}

    def search(self, query: SearchQuery, caller_id: str) -> list[SearchResult]:
        from .. import consent
        consent.authorize(self.matter_dir, self.provider, self.endpoint, V.PAYLOAD_TYPE, caller_id,
                          hint=self.turn_on_hint)
        req = V.check_request(query.text, query.limit, query.courts, query.filters, self.auth_mode,
                              query.search_type == "dockets")
        key = _key()
        body = {"query": req["text"], "limit": req["limit"], "passages": 1}
        if req["courts"]:
            body["courtIds"] = list(req["courts"])
        body.update(req["filters"])
        log_egress(self.matter_dir, self.provider, self.endpoint, V.PAYLOAD_TYPE, req["text"])
        rows, self.last_meta = parse_answer(post_json(body, key), req["limit"])
        return rows
