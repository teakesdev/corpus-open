"""Provider-neutral search interface (RFC 0001 §2.1).

R2: courtlistener-free adapter is registered by import path only — urllib
lives in matterkit.adapters, not this file. Construction still fail-closed
without a human-activated grant. Results are never source-checked.
"""
import dataclasses
import hashlib
import json
import os
from dataclasses import dataclass

from . import consent, saved_lookups
from .citations import now_iso

SOURCE_TYPES = {"statute", "regulation", "case", "local", "auto"}


@dataclass
class SearchQuery:
    text: str
    jurisdiction: str | None = None
    source_type: str = "auto"
    as_of_date: str | None = None
    limit: int = 10


@dataclass
class SearchResult:
    authority_id: str          # provider-scoped id
    citation: str
    name: str
    snippet: str
    jurisdiction: str | None
    provenance: dict           # {provider, url, retrieved_at}
    effective_date: str | None = None


# R1 ships zero adapters by design (RFC §2.1/§2.5). R2/R3 register here only
# after a grant exists — construction refuses without one, fail-closed.
ADAPTERS: dict[str, str] = {
    # name -> import path relative to this package; urllib stays out of this file (isolation
    # scan). Relative because Hermes loads the kit under its own package name, not `matterkit`.
    "courtlistener-free": ".adapters.courtlistener.CourtListenerFreeAdapter",
    "corpus-search": ".adapters.corpus_search.CorpusSearchAdapter",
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
    consent.authorize(matter_dir, provider, cls.endpoint, "query_text", caller_id)
    return cls(matter_dir=matter_dir, auth_mode=auth_mode)


# Providers whose answers are kept in the case (matterkit.saved_lookups).
SAVED_PROVIDERS = {"courtlistener-free"}


def saved_search(matter_dir: str, provider: str, text: str, limit: int,
                 jurisdiction: str | None = None) -> list[SearchResult] | None:
    """The case's saved answer to this search, marked provenance["saved"], or None. Sends nothing."""
    if provider not in SAVED_PROVIDERS:
        return None
    hit = saved_lookups.find_search(matter_dir, provider, text, limit, jurisdiction)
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
    return out


def manual_search(matter_dir: str, caller_id: str, text: str,
                  provider: str = "courtlistener-free",
                  limit: int = 5, auth_mode: str = "anonymous",
                  jurisdiction: str | None = None, fresh: bool = False) -> list[SearchResult]:
    """Manual query/citation lookup. Results are provenance records only —
    never written as source-checked. A search asked before is answered from the
    case's saved lookups, sending nothing, unless `fresh`."""
    if not fresh:
        rows = saved_search(matter_dir, provider, text, limit, jurisdiction)
        if rows is not None:
            return rows
    if provider in consent.CASE_DEFAULTS:
        consent.ensure_defaults(matter_dir, [provider])  # a never-chosen case: its default, once
    adapter = build_adapter(provider, matter_dir, caller_id, auth_mode=auth_mode)
    rows = adapter.search(SearchQuery(text=text, source_type="case",
                                      jurisdiction=jurisdiction, limit=limit),
                          caller_id=caller_id)
    if provider in SAVED_PROVIDERS:
        saved_lookups.save_search(matter_dir, provider, text, limit, jurisdiction,
                                  [dataclasses.asdict(r) for r in rows])
    return rows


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
