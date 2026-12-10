"""Provider-neutral search interface (RFC 0001 §2.1).

R2: courtlistener-free adapter is registered by import path only — urllib
lives in matterkit.adapters, not this file. Construction still fail-closed
without a human-activated grant. Results are never source-checked.
"""
import dataclasses
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from . import consent, saved_lookups, vaquill
from .citations import now_iso

SOURCE_TYPES = {"statute", "regulation", "case", "local", "auto"}


@dataclass
class SearchQuery:
    text: str
    jurisdiction: str | None = None
    source_type: str = "auto"
    as_of_date: str | None = None
    limit: int = 10
    search_type: str = "opinions"   # "opinions", or "dockets" (CourtListener's RECAP docket entries)
    courts: tuple = ()              # court ids (CourtListener's: see parse_courts; Vaquill's: vaquill.parse_courts); empty means every court
    filters: dict = field(default_factory=dict)  # Vaquill's state, dateFrom and dateTo (vaquill.parse_filters)


@dataclass
class SearchResult:
    authority_id: str          # provider-scoped id
    citation: str
    name: str
    snippet: str
    jurisdiction: str | None
    provenance: dict           # {provider, url, retrieved_at}
    effective_date: str | None = None


SEARCH_TYPES = ("opinions", "dockets")
COURT_ID = re.compile(r"[A-Za-z0-9_-]{2,20}")


def parse_courts(value) -> tuple:
    """CourtListener court ids from "mssd,msnd", "mssd msnd" or a list: checked and de-duplicated, in the
    order given (the saved-answer key sorts them, so the same courts in another order are the same
    question). Case is kept (ids such as txctapp13A have capitals). Raises ValueError for anything that is not 2 to 20 letters, digits,
    underscores or hyphens, before anything is sent: a mistyped id mixed in with good ones is
    silently ignored by CourtListener, and an id it does not know alone finds nothing."""
    if value is None:
        return ()
    if isinstance(value, str):
        parts = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        parts = [p for v in value for p in v.replace(",", " ").split()]
    else:
        raise ValueError("courts must be court ids such as mssd,msnd")
    for p in parts:
        if not COURT_ID.fullmatch(p):
            raise ValueError(f"not a court id: {p[:30]!r} (court ids are 2 to 20 letters, digits, _ or -, "
                             "such as mssd or txctapp13A)")
    return tuple(dict.fromkeys(parts))


# R1 ships zero adapters by design (RFC §2.1/§2.5). R2/R3 register here only
# after a grant exists — construction refuses without one, fail-closed.
ADAPTERS: dict[str, str] = {
    # name -> import path relative to this package; urllib stays out of this file (isolation
    # scan). Relative because Hermes loads the kit under its own package name, not `matterkit`.
    "courtlistener-free": ".adapters.courtlistener.CourtListenerFreeAdapter",
    "corpus-search": ".adapters.corpus_search.CorpusSearchAdapter",
    "vaquill": ".adapters.vaquill.VaquillAdapter",  # paid; its own grant, off by default (RFC 0001 §10)
}


def _load_adapter(provider: str):
    spec = ADAPTERS.get(provider)
    if spec is None:
        raise LookupError(
            f"no adapter registered for {provider!r} — see RFC 0001 §6")
    mod_name, _, cls_name = spec.rpartition(".")
    import importlib
    return getattr(importlib.import_module(mod_name, __package__), cls_name)


def build_adapter(provider: str, matter_dir: str, caller_id: str,
                  auth_mode: str = "anonymous"):
    """Construct a registered adapter under a valid grant — or refuse."""
    cls = _load_adapter(provider)
    consent.authorize(matter_dir, provider, cls.endpoint, "query_text", caller_id,
                      hint=getattr(cls, "turn_on_hint", None))
    return cls(matter_dir=matter_dir, auth_mode=auth_mode)


# Providers whose answers are kept in the case (matterkit.saved_lookups). The provider is part of every
# saved key, so one provider's answer is never given for another's search.
SAVED_PROVIDERS = {"courtlistener-free", "vaquill"}


class SearchRows(list):
    """A search's results, with `meta`: what the provider said about the request itself. Vaquill: {"credits":
    charged or None}, and for a saved answer {"saved": True, "retrieved_at": ...}. A plain list otherwise."""

    def __init__(self, rows=(), meta: dict | None = None):
        super().__init__(rows)
        self.meta = dict(meta or {})


def _courts_for(provider: str, courts) -> tuple:
    """The court ids a search names, checked as the provider's own list (Vaquill's ids are not CourtListener's)."""
    return vaquill.parse_courts(courts) if provider == vaquill.PROVIDER else parse_courts(courts)


def saved_search(matter_dir: str, provider: str, text: str, limit: int,
                 jurisdiction: str | None = None, dockets: bool = False,
                 courts=(), filters: dict | None = None) -> SearchRows | None:
    """The case's saved answer to this search, marked provenance["saved"], or None. Sends nothing.
    An answer saved for docket entries is never one for opinions, and the reverse. Raises ValueError
    for a court id that is not one."""
    courts = _courts_for(provider, courts)
    if provider not in SAVED_PROVIDERS:
        return None
    hit = saved_lookups.find_search(matter_dir, provider, text, limit, jurisdiction,
                                    "dockets" if dockets else "opinions", courts, filters or None)
    if hit is None:
        return None
    names = {f.name for f in dataclasses.fields(SearchResult)}
    out = []
    for d in hit["results"]:
        try:
            r = SearchResult(**{k: v for k, v in d.items() if k in names})
        except TypeError:  # a damaged record: ask again rather than show half of it
            return None
        r.provenance = dict(r.provenance or {}, saved=True)
        out.append(r)
    return SearchRows(out, dict(hit.get("meta") or {}, saved=True, retrieved_at=hit.get("retrieved_at")))


def manual_search(matter_dir: str, caller_id: str, text: str,
                  provider: str = "courtlistener-free",
                  limit: int = 5, auth_mode: str = "anonymous",
                  jurisdiction: str | None = None, fresh: bool = False,
                  dockets: bool = False, courts=(), filters: dict | None = None) -> SearchRows:
    """Manual query/citation lookup. Results are provenance records only —
    never written as source-checked. A search asked before is answered from the
    case's saved lookups, sending nothing, unless `fresh`. `dockets` searches CourtListener's
    RECAP docket entries instead of opinions (one result per entry); `courts` narrows either to
    those court ids (ValueError, before anything else, for a bad one).

    provider "vaquill" (paid; RFC 0001 §10): everything Vaquill would reject is refused first, before a saved
    answer is looked for, the grant is read or anything is sent (`filters` is {state, dateFrom, dateTo}, and
    `courts` are Vaquill's own ids); the answer's `meta` says the credits charged. No other provider takes filters."""
    if provider == vaquill.PROVIDER:
        req = vaquill.check_request(text, limit, courts, filters, auth_mode, dockets)
        text, limit, courts, filters = req["text"], req["limit"], req["courts"], req["filters"]
    else:
        if filters:
            raise ValueError("--state, --date-from and --date-to are Vaquill's filters: use --provider vaquill")
        courts, filters = parse_courts(courts), {}
    kind = "dockets" if dockets else "opinions"
    if not fresh:
        rows = saved_search(matter_dir, provider, text, limit, jurisdiction, dockets, courts, filters)
        if rows is not None:
            return rows
    if provider in consent.CASE_DEFAULTS:
        consent.ensure_defaults(matter_dir, [provider])  # a never-chosen case: its default, once
    adapter = build_adapter(provider, matter_dir, caller_id, auth_mode=auth_mode)
    rows = adapter.search(SearchQuery(text=text, source_type="case",
                                      jurisdiction=jurisdiction, limit=limit,
                                      search_type=kind, courts=courts, filters=filters),
                          caller_id=caller_id)
    meta = dict(getattr(adapter, "last_meta", None) or {})
    if provider in SAVED_PROVIDERS:
        saved_lookups.save_search(matter_dir, provider, text, limit, jurisdiction,
                                  [dataclasses.asdict(r) for r in rows], kind, courts, filters or None, meta or None)
    return SearchRows(rows, meta)


NO_DOCKET_HITS = ("RECAP holds only part of what courts filed, so an entry missing here may still be on the "
                  "court's own docket. This does not mean it was never filed.")


def docket_heading(n: int, query: str) -> str:
    return (f"{n} docket {'entry' if n == 1 else 'entries'} (RECAP) for {query!r} "
            "(docket entries, not opinions; lookup only — not source-checked, not good law)")


def docket_entry_lines(r: SearchResult, snippet_chars: int = 300) -> list[str]:
    """One docket-entry result as text lines: case, court and docket number, the entry and its date and
    description, the text CourtListener holds (if any), its link, and whether more entries match."""
    p = r.provenance or {}
    court = f" ({r.jurisdiction})" if r.jurisdiction else ""
    out = [f"{r.name or 'case name unknown'}{court}" + (f", {p['docket_number']}" if p.get("docket_number") else "")]
    entry = f"entry {p['entry_number']}" if p.get("entry_number") is not None else "docket (no entry text returned)"
    if p.get("attachment_number") is not None:
        entry += f", attachment {p['attachment_number']}"
    if p.get("entry_filed"):
        entry += f", filed {p['entry_filed']}"
    out.append(f"  {entry}" + (f": {p['description']}" if p.get("description") else ""))
    if r.snippet:
        out.append(f"  text: {r.snippet[:snippet_chars]}")
    elif p.get("entry_number") is not None:
        out.append("  (no text of this filing on CourtListener)")
    if p.get("url"):
        out.append(f"  {p['url']}")
    if p.get("more_entries"):
        out.append("  (more entries on this docket match)")
    return out


def log_egress(matter_dir: str, provider: str, endpoint: str,
               payload_type: str, payload_text: str) -> dict:
    """Append the hash-only egress record. Asserted digest of what the kit
    sent — never a second copy of matter content, never an authorization
    proof (RFC §2.4 rev3)."""
    record = {
        "ts": now_iso(),
        "provider": provider,
        "endpoint": endpoint,
        "payload_type": payload_type,
        "bytes": len(payload_text or ""),
        "sha256": hashlib.sha256((payload_text or "").encode("utf-8")).hexdigest(),
    }
    os.makedirs(os.path.dirname(consent.egress_path(matter_dir)), exist_ok=True)
    with open(consent.egress_path(matter_dir), "a") as f:
        f.write(json.dumps(record) + "\n")
    return record
