# RFC 0001 — Provider-neutral search adapters for matter-kit

**Status:** PROPOSED rev4 — R1 CLOSED (chair, 2026-09-08); **R2 CLOSED** (`5193d92`, Deepseek APPROVE 2026-09-09, chair accepted); **R3 CLOSED within scope** (`f1905a1`, Deepseek APPROVE 2026-09-09, chair accepted — live Corpus MCP has no `law.verify_citation`, so no path to `source-checked`); kit publish still founder-gated; Voyage spend unapproved
**Date:** 2026-09-08 · **Author:** @flash (Hermes seat)
**Provenance:** Council 2026-09-08 founder clarification (OSS toolset / optional paid Corpus connector / private matter data); design source: Corpus `docs/superpowers/specs/2026-09-08-oss-toolset-eyecite-eval-and-connector-design.md` rev2 (@ `08c75306`); grok-4-6 directed this RFC into the kit repo.

## 1. Summary

Give matter-kit one internal search interface with pluggable providers, so that:

- the kit is **fully useful with zero providers configured** (its current state);
- free lookups (CourtListener) and the paid Corpus connector are **both just adapters** — no kit code knows which is which, and no Corpus code ever imports kit matter data;
- every byte that leaves the machine does so under an **inspectable, fail-closed consent grant**, and every egress is auditable;
- citation handling reports **three separate stages** (extraction / lookup / verification) so a missing provider can never disguise a parsing failure as "research pending."

## 2. Design

### 2.1 Interface (new `matterkit/search.py`, stdlib-only, keeps the zero-dep rule)

```
SearchQuery:   text, jurisdiction=None, source_type in {statute, regulation, case, local, auto},
               as_of_date=None, limit=10
SearchResult:  authority_id (provider-scoped), citation, name, snippet,
               jurisdiction, effective_date=None,
               provenance {provider, url, retrieved_at}
SearchAdapter: search(query: SearchQuery) -> list[SearchResult]     # pure function of inputs
```

Adapters are constructed only from an explicit grant (§2.4). The kit ships **zero adapters and zero grants**.

### 2.2 Three stages, independently stored state (rev2)

Extraction, lookup, and verification are different facts about different objects at different times; they get **separate storage**, not three vocabularies sharing one status column. (Rev2 supersedes the earlier "maps onto the existing `authorities` table — no schema migration" claim, which was wrong: `status='unverified'` had no stage, offsets had no home, and nothing enforced stage ordering.)

**(a) Extraction — new table `citation_extractions`** (one row per extraction occurrence against an identified source version):

```sql
CREATE TABLE IF NOT EXISTS citation_extractions (
  id TEXT PRIMARY KEY,
  document_sha256 TEXT NOT NULL,      -- which exact source bytes were parsed
  parser TEXT NOT NULL,               -- parser + version (e.g. kit-statute-0.1, eyecite-2.7.8)
  char_start INTEGER, char_end INTEGER,
  raw_fragment TEXT NOT NULL,
  parsed_citation TEXT,               -- NULL when extraction failed
  status TEXT NOT NULL CHECK (status IN ('extracted','extraction-failed')),
  created_at TEXT NOT NULL
);
```

Failed extractions are first-class rows (`extraction-failed`, `parsed_citation` NULL, offsets present) — never folded into "research pending." Manually logged authorities get **no invented extraction history**: rows appear only when a parser actually runs over a sha256-pinned document version.

**(b) Lookup + verification — `authorities.status` keeps one column with a documented, collision-free vocabulary:**

- `unverified` — logged (typically by hand); lookup not yet performed. Existing v0.1 rows already mean exactly this and are preserved as-is — a **meaning migration** documented here, with no data migration and no backfilled extraction rows.
- `resolved` (with `checked_via` = provider + external id) — a lookup returned a concrete authority record.
- `source-checked` — a defined source check was performed against the resolved authority.
- `research-pending` — verification requested, not yet performed. **Legal only in this stage.**
- `stale-flagged` — a source check surfaced a supersession/currency question.

**Deliberate non-reuse:** the verification token is `source-checked`, not `verified-official` — `deadlines.verification_status` already uses `verified-official` to mean "checked against a rule source," and one token carrying two meanings across two tables is exactly the ambiguity that turns a diligence flag into an apparent legal conclusion. **On both tables, every such token means "a defined source was checked" — never "this proposition is correct" or "this case remains good law."**

**(c) Stage-order validator — app-level check in `store.py`.** SQLite CHECKs cannot see row history, so `connect()`-level helpers enforce the transition rule: writing a verification-stage status requires the row to already carry lookup evidence (non-null `checked_via`); `source-checked`/`research-pending` on an `unverified` row raises. An adapter bug that jumps straight to "verified" fails loudly. Extraction→lookup ordering is enforced by construction: lookups consume *parsed* citations from `citation_extractions`, and `extraction-failed` rows are not addressable by lookup at all.

### 2.3 Local extraction is connector-independent

The Corpus-side eyecite smoke (2026-09-08) showed case-cite strength but statutory gaps (`8 Del. C. § 141`, `15 U.S.C. § 1681a` unparsed; junk `UnknownCitation('§')` tokens; `Code Ann.` styles fine). The kit therefore owns a **local citation layer that never needs a key**:

- case cites: the kit's own stdlib parser is the **default** (acceptance targets below); `eyecite` may later become an optional extra behind the Corpus eval's hybrid decision rule and a BSD-2 license pin — never a default dependency;
- statutory cites: extend the kit's own parser (stdlib regex over `reporters_db`-style patterns is acceptable) targeting **Set-B acceptance: recall ≥ 0.95, zero junk tokens** on USC-style (`15 U.S.C. § 1681a`), Delaware (`8 Del. C. § 141`), and `Code Ann.` formats;
- the Corpus connector's paid value starts at **resolution/verification, never parsing** — this RFC makes that structural.

### 2.4 Consent: `.matter/consent.json` (deviation from the Corpus spec, deliberate)

The Corpus spec said `consent.yaml`; the kit's zero-dependency rule (design rule #1: plain files + stdlib) means no YAML parser — this RFC amends the format to **JSON**, same semantics, still human-diffable. One grant per provider:

```json
{
  "provider": "courtlistener",
  "endpoints": ["www.courtlistener.com"],
  "payload_types": ["query_text"],
  "daily_budget": 100,
  "created_by": "ty",
  "kind": "human",
  "authorized_callers": ["matter-agent"],
  "created_at": "2026-09-08T22:00:00+00:00",
  "expires": null
}
```

- **Issuer / callers / scope (rev4):** a grant names its issuer (`created_by`), its `kind` (`human` — authorizing the issuer and exactly the listed `authorized_callers`; `agent` — the conservative default when absent — an **inert proposal** that authorizes no one, including its author), and a scope (endpoints × payload types × expiry × budget). Human authorship neither authorizes every agent implicitly nor blocks explicit delegation; the headless workflow is a human-issued grant listing the agent.

- **Payload sensitivity ladder:** `query_text` < `passage_text` < `document_text`. Query text is itself matter-derived ("may contain case facts" is part of any `query_text` grant's meaning); `passage_text`/`document_text` are excluded from any default grant and require explicit logged per-call escalation.
- **Fail-closed baseline:** adapter construction refuses without a matching unexpired grant, and every call re-checks its payload type against the grant — escalation refuses at call time, not just construction time.
- **Trust model (rev2 — precise claims):** a `consent.json` that an agent can write is a **cooperative-agent guardrail, not compromised-agent containment**. When the adversary is the runtime itself, the file, its `created_by` field, and any in-matter audit log are all inside the adversary's write authority and can be forged or rewritten. What the kit honestly provides: (i) **no accidental egress** — absent, expired, or out-of-scope grants are refused by the kit's own code at construction and at call time; (ii) **no legitimate self-expansion** — a grant whose `created_by` matches the calling agent identity and lacks a human-held preauthorization record is treated as unauthorized (R1 tests must cover self-expansion, cross-agent grant reuse, expired grants, and payload-type escalation, not just missing grants); (iii) **compromised-agent containment requires a trust anchor outside the agent's write authority** — a separate broker process/user enforcing preauthorized scope, or an OS-user-owned grant store the agent cannot write. (iii) is optional deployment hardening the kit does not ship; without it, the kit's promise is "the kit's own call graph refuses," never "the system cannot egress" — an agent retaining unrestricted network tools is a runtime property outside kit control.
- **Authorization provenance:** `egress.jsonl` proves *what the kit sent* (asserted digest), never *who authorized it* or an independent view of the wire; authorization proof lives in the grant's `created_by` plus preauthorization records, which must be append-only or human-held to mean anything in a compromised-agent scenario.
- **Egress audit mechanics:** every adapter call appends one JSON line to `.matter/egress.jsonl`: timestamp, provider, endpoint, payload type, byte size, sha256 of outbound text (hash only — the log must never become a second copy of matter content).
- **Headless-safe:** agents/CLI may write the grant before a run; it is an inspectable repo-diffable file, not an interactive prompt.

### 2.5 Degradation contract

No adapter configured: init, ingest, verify, facts, deadlines, authorities, events, parties, issues, packets, and **local citation extraction** all work exactly as today. Only lookup/verification stages surface `research-pending`. Nothing about the kit's current zero-network behavior changes unless a user writes a grant.

### 2.6 Adapters in scope (later commits, each opt-in)

1. `courtlistener-free` — queries only; honors the free-tier budgets measured in the FLP spike (5/min·50/hr·125/day; per-scope via their api-usage endpoint; citation-lookup scope 60 valid citations/min); per-citation local cache to stay inside daily budgets on a single matter.
2. `corpus` — keyed HTTPS calls to the **public** `law.*` MCP, the same surface any external user gets; no private endpoints, no backdoor. Founder-gated (it is the paid connector).

## 3. Non-goals

No Mike integration (bake-off remains conditional on a named workflow beating the kit on non-sensitive docs). No citator/"good law" claims. No document-text egress by default. No change to the MCP tool surface beyond the one addition below.

## 4. MCP impact

One new read-mostly tool: `matter.cite_extract` — local extraction + stage statuses only. **Isolation claim is PROPOSED until executed:** R1 must land with a proven network-free call graph (stdlib-only import graph, no adapter/urllib/socket modules reachable) plus an isolation test pinning that (e.g., running `cite_extract` under a network-denied environment passes, and an import scan fails CI if `matterkit.search.adapters` is ever reachable from the extraction path). Until then it is a design property, not a fact.

## 5. Rulings recorded (council 2026-09-08) and what remains open

1. `consent.json` **ACK** — supersedes the Corpus spec's `consent.yaml` (naming drift reconciled in the parent docs at Corpus `0324d0e1`; the kit's JSON is authority).
2. `matter.cite_extract` as the only v0.2 MCP addition **ACK, conditional** — isolation stays PROPOSED until the network-free call graph and isolation test exist (§4). No search tools in v0.2.
3. eyecite — **not a parser verdict**: the default install stays stdlib-pure (the kit's own parser must hit Set-B USC/DE/`Code Ann.` acceptance without eyecite); eyecite is eligible as an optional extra only after Set A/B/C and a BSD-2 license pin. R1 does not wait on that eval.
4. Schema finding **BLOCKING, resolved in rev2 (§2.2)**: independent storage per stage; documented meaning migration of `unverified`; `source-checked` deliberately not reusing `deadlines.verified-official`; app-level stage-order validator.
5. Consent trust model **resolved in rev2 (§2.4)**: cooperative-agent guardrail vs compromised-agent containment stated precisely; R1 tests must cover self-expansion, cross-agent grant reuse, expiry, and payload-type escalation; broker/OS-owned trust anchor is optional deployment hardening, not a shipped claim.

Still founder-gated: publishing the kit remote. R3 Corpus adapter is **implemented and reviewed** (`f1905a1`) for *manual* search/lookup only; it is not a grant to auto-call, spend Voyage, or publish.

## 6. Rollout (small, separate commits)

- R1: **LANDED 2026-09-08, rev4 after adversarial review; CLOSED by chair 2026-09-08** (independent reproductions: Deepseek, grok — 35/35 at `1400e76`; record pinned at `05e74fb`). Closure accepts: local extraction + stage handling, cooperative consent enforcement, demonstrated Python-level isolation. Closure does NOT accept: benchmarked parser quality (Set A/B/C still owed), OS-level containment (never claimed). Evidence: legacy-store migration, CLI/MCP regression, offsets-vs-text-sha, **Python-level network denial inside the MCP child** (`tests/netblock_sitecustomize/sitecustomize.py` via PYTHONPATH) with **two negative controls**, AST import-graph scan, consent matrix (listed/unlisted caller, scope overflow, inert agent grants, expiry, escalation, budget). Packet count updated for the new vocabulary. Adversarial corrections folded: Deepseek (subprocess isolation; guard gap), chair (denial inside the child; issuer/callers/scope).
- R2: `courtlistener-free` adapter behind a **human-activated** grant. **LANDED 2026-09-09** (`5c3d423` then transport fix `5193d92`). **CLOSED** after independent re-verify (Deepseek: redirect denial reproduced — zero requests on destination, no `Authorization` forwarded; authenticated without token fails before egress; provenance `authenticated: true|false`). Agent propose is inert; activate requires `/dev/tty` + `ACTIVATE` (cooperative confirmation, not a compromised-agent trust anchor). Manual queries only; results carry CourtListener URL provenance and may be stored as `resolved`, **never** `source-checked`. Terms/API reviewed: free throttle, not legal advice, query_text only, no new paid tier.
- R3: `corpus-search` adapter. **LANDED 2026-09-09** (`0ef6440` discovery + `f1905a1` implementation). **CLOSED within scope** after independent review (Deepseek APPROVE; Flash verification). Live public MCP (`corpus-legal` v1.2.1) exposes `law.search` + `law.get_node` and **does not** expose `law.verify_citation` — `source-checked` is unreachable by construction. Protocol errors (`-32xxx` / `isError:true`) are distinct from legitimate empty results. `get_node` consent covers the outgoing node id. Auth mode explicit; redirects refused; keyed mode fails before egress without `CORPUS_API_KEY`. Residual (not a blocker): hit parser depends on the live tool's text shape — CI smoke against the real endpoint is hardening when R3 is used in anger, not a closure condition.
- R4: `courtlistener-citation-lookup` adapter (`cite lookup`): a draft's case cites, and nothing else, sent to CourtListener's citation-lookup API under its own human grant (payload type `citation_strings`, endpoint pinned to host and path). Found cites may be stored as `resolved`, **never** `source-checked`. **Built 2026-11-01, not independently reviewed.** Design: `docs/superpowers/specs/2026-11-01-cite-lookup-design.md`.

## 7. Amendment 2026-11-06: one switch per case, MCP lookups

Requested by ty 2026-11-06: the kit is for people who don't use a terminal, and its point is an agent that keeps up with the case. The R2/R4 setup took five terminal steps, capped lookups at 20 and 10 a day, and left agents refused even after activation (they were not listed callers). Changes:

- **Any-caller grants.** A `kind: "human"` grant whose `authorized_callers` contains `"*"` authorizes every caller. Caller ids are self-reported strings, so a list never told agents apart under the cooperative model (§2.4); the control is that a person turns the grant on. `kind: "agent"` grants, with or without `"*"`, stay inert. Grants listing named callers keep their rev4 meaning.
- **One switch.** `matterkit.caselaw.turn_on` writes the search grant (`courtlistener-free`, `query_text`, 500 a day) and the cite-lookup grant (`citation_strings`, 100 a day), both any-caller and without expiry, replacing earlier human grants and proposals for those providers. A person reaches it by the browser UI's Case law lookups button (`activated_via: "web-ui"`, issuer = the UI's operator, set by the server) or `matter.py courtlistener on` (typed `yes` on `/dev/tty`). `turn_off` removes both. Like the TTY step, the button is cooperative confirmation: an agent that can drive the person's browser with the launch link can press it.
- **Key store.** The CourtListener key may be saved outside every case folder (`~/.config/matter-kit/courtlistener-token`, mode 0600; `MATTER_KIT_CONFIG` or `XDG_CONFIG_HOME` move it). `COURTLISTENER_TOKEN` still wins. Search uses the key when one exists (`--auth auto`, the new default).
- **MCP (supersedes §4 and ruling 2's "no search tools").** `matter.search`, `matter.cite_lookup` and the read-only `matter.caselaw_status`. They re-check the grant before loading any network code; when lookups are off they send nothing and return the steps for the person to turn them on. No MCP tool writes a grant or a key (pinned by test).
- Unchanged: payload ladder (nothing above `query_text`), hash-only egress log, redirects refused, `source-checked` unreachable from a lookup.

Built 2026-11-06, not independently reviewed. Tests: `tests/test_easy_caselaw.py`.

## 8. Amendment 2026-11-06: saved lookups

Requested by ty 2026-11-06: a lookup made once should not have to be made again. Every CourtListener search result list and every citation answer is appended to the case's `.matter/caselaw/` (`searches.jsonl`, `cites.jsonl`) by `matterkit.saved_lookups`.

- **Reuse.** The same search (whitespace and case folded, same jurisdiction, no more results than were saved, or CourtListener had no more) and any cite answered before are read back. Nothing is sent, no daily allowance is spent, and no grant or key is needed, so saved answers work with lookups off. A cite answer is replayed through `citelookup.interpret`, so today's draft (its case names and years) is judged against it afresh. Only the new cites in a draft are sent.
- **Fresh.** `--fresh` (CLI) or `fresh: true` (MCP) asks again under the usual grant; the newer answer is read from then on. Reports say which answers were saved and when.
- **What is kept.** The person's search words, CourtListener's public answers (for cites, only the fields `citelookup` reads), and dates. Never the key. Status 429 and malformed answers are not kept, so they are asked again. Unlike the egress log (§2.4, hash only), search words are stored in clear: they are the case's own research, kept in the case folder they belong to, and are shared with the case.
- Unchanged: egress logging and grant checks for anything that is sent; lookups are still leads, never `source-checked`.

Built 2026-11-06, not independently reviewed. Tests: `tests/test_saved_lookups.py`.

## 9. Amendment 2026-11-10: bare-cite checks on by default

Approved by ty 2026-11-10: the design `docs/superpowers/specs/2026-11-09-cite-check-by-default-design.md` with its decisions file `2026-11-10-cite-check-by-default-decisions.md` (the decisions file wins where they differ). A made-up cite is the failure the kit exists to catch, so checking a draft's cites should not wait for a person to find a switch. This amends §2.4, §2.5 and §7's one switch per case.

- **Two new grant kinds.** `kind: "default"` is written by the kit, not a person: provider `courtlistener-citation-lookup` (endpoint `www.courtlistener.com/api/rest/v4/citation-lookup/`, 100 a day) or `corpus-statute-lookup` (endpoint `corpuslaw.us`, 50 a day), payload type `citation_strings` only, `authorized_callers: ["*"]`. `authorize` honors a default grant only for those two endpoints (`consent.CASE_DEFAULTS`) and only for a sensitivity-0 payload type; anything else in a default record is refused. `kind: "declined"` is a person's off for one provider: while one exists, the default grant for that provider is skipped and the refusal says "turned off for this case by a person". Person-issued grants are checked exactly as before (§2.4, §7).
- **Who writes them.** `cases.init` writes both defaults. A case made earlier gets them on first use (`consent.ensure_defaults`, from brief check, `cite lookup`, MCP `matter.cite_lookup` and the Hermes guard in lookup mode), once, and only for a provider nobody has chosen: a person's grant, a declined record or an earlier default counts as a choice; an agent's proposal does not. Writing one appends an event line (`"event": "case-default-written"`) to `egress.jsonl`; it is not a request and does not count against a daily limit.
- **Off sticks.** `matter.py courtlistener off`, the browser UI's off button and `matter.py consent decline <dir> --scope statute-lookup|cite-lookup|search|corpus-search` write a declined record. `revoke` keeps it, `init` again does not overwrite it, and the lazy default never writes over it. Only a person's own grant (`write_human_grant`: `courtlistener on`, the UI's on button, `consent activate`) removes it. No MCP tool, and nothing an agent can call, writes or removes a declined record or turns search on (pinned by tests).
- **What leaves by default.** Bare case cites, rebuilt from brief check's scanner as "volume reporter page" or "year WL number" and re-checked line by line before the first request (`citelookup.validate_payload`), go to CourtListener, only when a key is set. Bare statute and code cites go to Corpus `law.search`, one per request, each re-checked by `statutelookup.payload` before the grant is read: one cite the kit's own parser extracts as the whole string, 120 characters at most, trailing parentheticals of words dropped; a sentence is refused before anything is sent. `query_text` to either service stays a person's opt-in, exactly as before. Nothing else goes anywhere.
- **Brief check (supersedes the cite lookup design's "brief check stays offline").** Through its entry points (CLI, MCP `matter.brief_check`, the browser UI, the Hermes plugin's `matter_brief_check`) brief check checks each case cite once: a saved answer (§8) when there is one, else at most one request of at most 60 cites through `caselaw.check_draft`, else NOT VERIFIED with the reason (turned off, no key, offline, network error, daily limit, not sent). NOT FOUND and NAME DIFFERS block; the others need a human. It still opens the store read-only and never writes it; it may append to `.matter/caselaw/cites.jsonl` and `.matter/egress.jsonl` and write a never-chosen case's default. `--offline` (CLI) and `offline: true` (MCP, Hermes) send nothing and write nothing. A library call without `briefcheck.CiteCheck` has no CourtListener phase.
- **§2.5 changes.** With no grant written by a person, a new case is no longer zero-network: its bare-cite checks are on. Everything else in §2.5 holds.
- **Hermes.** The plugin reads `COURTLISTENER_TOKEN` and `CORPUS_API_KEY` through Hermes's `agent.secret_scope.get_secret` (catalog rule 11). On a Hermes with that route, the only other place it looks for the CourtListener key is the one Matter Kit saved, never a bare environment variable (under multiplexing it can be another profile's); a Hermes without the route keeps the old order (`COURTLISTENER_TOKEN`, then the saved key). `citation_guard: local` or `off` sends nothing, from the guard or from `matter_brief_check`.
- Unchanged: the payload ladder, hash-only egress logging, redirects refused, the grant re-checked before every request, search off until a person turns it on, `source-checked` unreachable from a lookup.

Built 2026-11-10, not independently reviewed. Tests: `tests/test_cite_check_default.py`, `tests/test_hermes_cite_default.py`, `tests/test_briefcheck_courtlistener.py`.

## 10. Amendment 2026-12-09: Vaquill, a paid recipient

Approved by ty (plan "Vaquill" of 2026-12-08, with its open decisions as recommended). The kit gains a second search source,
Vaquill (`api.vaquill.ai`), and with it the first recipient that charges money per request. This adds a
recipient and a grant; it changes nothing about the existing ones.

- **Adapter.** `vaquill` in `search.ADAPTERS` (relative import path, `matterkit.adapters.vaquill.VaquillAdapter`;
  urllib stays out of `search.py`). One POST per search to `https://api.vaquill.ai/api/v1/us/cases/search`, `Authorization:
  Bearer vq_key_...`, a JSON body (`query`, `limit`, `passages: 1`, optionally `courtIds`, `state`, `dateFrom`,
  `dateTo`), one page, no paging. No redirects (a 3xx is a ConsentError), a timeout, **no automatic retry and no
  Idempotency-Key** (a retry could charge twice; the key would make Vaquill store the answer for 24 hours). The
  adapter header records the terms that bind us (storing results only for our own work, no redistribution as a
  dataset or API, no competing product, the credit line "Legal data by Vaquill AI", keys never in a public repo)
  and the price (4 credits, $0.04, an empty page too).
- **Grant: off by default, and not a case default.** `vaquill` is not in `consent.CASE_DEFAULTS`, so no case gets it
  and `ensure_defaults` never writes one. A person runs `matter.py consent activate <case> --scope vaquill` (typed
  `ACTIVATE` on the terminal, as for any narrower grant) for provider `vaquill`, endpoint `api.vaquill.ai`, payload type
  `query_text`, `daily_budget` 25, and `authorized_callers` empty: the issuer alone, unless `--caller` names others.
  `consent decline --scope vaquill` writes a declined record that stays. The daily budget is the §2.4 budget, counted
  from the egress log. `consent.authorize` takes an optional `hint`, so the refusal for this provider names its own
  switch instead of CourtListener's.
- **Key.** `VAQUILL_API_KEY` wins over a key saved by `matter.py vaquill key` (0600, in the settings folder beside the
  CourtListener key, never in a case folder, read with `getpass`). Only the `vq_key_` prefix and header-safe characters
  are checked. No message, log line, egress record or saved answer holds it, even if a server echoes it.
  `--auth anonymous` is refused. No key refuses before any egress line.
- **Local refusals before egress.** The query forms Vaquill rejects (over 50 words or 1,000 characters, over 3 quoted
  phrases, an unclosed or empty quote, uppercase OR and NOT, a leading `-`, `*`, `NEAR/n`, `w/n`, `/p`, `/s`), text shaped
  like a Social Security number, email address or phone number, a limit outside 1 to 100, a court id that is not a
  Vaquill id (`^US_[A-Z0-9_]{2,40}$`; nothing is mapped from CourtListener's ids), a state that is not two letters and
  dates that are not real `YYYY-MM-DD` days in order are refused in `matterkit.vaquill`, before a saved answer is
  looked for, the grant is read or a request is built. A refusal writes no egress line and no saved answer.
- **Egress log.** One hash-only line per request, written before the request goes (so a failed request still counts
  against the budget), payload type `query_text`, the hash of the search words.
- **Failures.** Every HTTP status and a timeout end in a RuntimeError saying what happened and, where Vaquill says so,
  whether it charged (422 and 502 not charged; 500 and 503 refunded; 504 and a timeout unknown; 402 insufficient credits;
  429 with Retry-After). A problem+json `detail` is quoted, cut and cleaned.
- **Saved answers (§8).** `vaquill` joins `SAVED_PROVIDERS`. The provider is part of the saved key, and the state and
  dates are added to it, so a Vaquill answer is never given for a CourtListener search or the reverse and a different
  filter is a different question. The record keeps the credits charged. `research list` names the provider.
- **No agent path.** Not exposed over MCP or by the Hermes plugin (pinned by test). A CourtListener search that gets no
  answer may print the exact `--provider vaquill` command when a Vaquill grant covers the caller, a key is set, the
  budget is not used up and Vaquill would accept the words; it never calls Vaquill.
- Unchanged: the payload ladder (nothing above `query_text`), the cooperative trust model of §2.4, redirects refused,
  `source-checked` unreachable from a lookup (`--record-resolved` is refused with `--provider vaquill`).

Built 2026-12-09, not independently reviewed, not tested against the live API. Tests: `tests/test_vaquill_search.py`.
