"""Citation guard: find every citation in a piece of text and say what is known about each one.

Case cites (volume reporter page) go to CourtListener's citation lookup through the kit's own
adapter; statute and code cites go, one bare cite per request, to Corpus's law search through the
kit's statute lookup adapter (matterkit.statutelookup decides what may be sent). Both adapters
refuse to send anything unless .matter/consent.json allows it: the case's default grant, which
covers bare cites only and which a person can turn off for the case, or a person's own grant
(RFC 0001). Both log every request to .matter/egress.jsonl. Without a grant, a token or a case
folder, the guard still lists every cite it found and says plainly that it was not looked up.

Outcomes say what a source holds at a cite, never that the text says what a reply says or that
the authority is still good law.
"""
from __future__ import annotations

import os
import re
import shlex
import sys
from dataclasses import dataclass, field

from ..matterkit import authority, citations, citelookup, citescreen, federal_rules, municipal, statutelookup, store
from ..matterkit.consent import ConsentError

# Statute/code outcomes (case outcomes are citelookup's own words).
IN_CORPUS, NOT_MATCHED, NOT_LOOKED_UP = "IN CORPUS", "NOT MATCHED IN CORPUS", citelookup.NOT_LOOKED_UP
PARTIAL = ("not looked up: Corpus's search did not finish, so its answer says nothing about this cite. "
           "Check again later.")

PROBLEM = (*citescreen.LABELS,  # cites the offline screen says cannot exist as written
           citelookup.NOT_FOUND, citelookup.NAME_DIFFERS, citelookup.UNKNOWN_REPORTER, citelookup.AMBIGUOUS)
GOOD = (citelookup.FOUND, IN_CORPUS)

LIMITS = ("Found means a source holds something at that cite. It does not mean it says what this "
          "reply says, that it is still good law, or that a pin cite is right.")

KIT_CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "matter.py")


KEY_URL = "https://www.courtlistener.com/profile/api/"
HOW_TO_START = ("Type /matter demo to try a made-up case, or /matter init ~/cases/my-case to start "
                "your own.")


def python_cmd() -> str:
    """The Python running this plugin (Hermes's own), quoted for a shell. A printed command must not
    start with a bare `python3`: on a stock Mac that is Python 3.9, which the kit does not run on."""
    return shlex.quote(sys.executable) if sys.executable else "python3"


def grant_command(kind: str, matter_dir: str | None, caller: str) -> str:
    """The terminal command a person runs to turn a check on or off, with the interpreter's and the
    kit's full paths so it works from any folder. kind is "case" (CourtListener on: case cites and
    search), "case-off", "statute" (Corpus statute and code cites back on) or "statute-off". Both cite
    checks cover every caller, so `caller` no longer changes the line."""
    cli = python_cmd() + " " + shlex.quote(KIT_CLI)
    md = shlex.quote(os.path.abspath(os.path.expanduser(matter_dir))) if matter_dir else "<case folder>"
    if kind == "case":
        return f"{cli} courtlistener on {md}"
    if kind == "case-off":
        return f"{cli} courtlistener off {md}"
    if kind == "statute-off":
        return f"{cli} consent decline {md} --scope statute-lookup"
    return f"{cli} consent activate {md} --scope statute-lookup"


NO_KEY = ("Case cites were not looked up: there is no CourtListener key yet. The key is free: get one "
          f"at {KEY_URL} and add it in Hermes's settings for this plugin (COURTLISTENER_TOKEN), never in a "
          "chat. /matter grant shows how.")
NO_FOLDER = "no case folder is set up yet. " + HOW_TO_START
_WHAT = {"case": ("Case cites", "case law"), "statute": ("Statute and code cites", "statutes")}


def not_allowed(kind: str, e: Exception) -> str:
    """Why a lookup was refused, in words for someone who has never seen a grant. The refusal's own
    text names providers, endpoints and payload types; none of that helps the reader, and
    `/matter grant` prints the steps. kind is "case" or "statute"."""
    cites, what = _WHAT[kind]
    text = str(e)
    if "turned off for this case by a person" in text:
        return (f"{cites} were not looked up: looking up {what} was turned off for this case by a person. "
                "Type /matter grant to see how to turn it back on.")
    if "daily budget" in text:
        return (f"{cites} were not looked up: today's limit for looking up {what} in this case is used "
                "up. The count starts over each day.")
    if "grant expired" in text:
        return (f"{cites} were not looked up: the permission to look up {what} for this case has run "
                "out. Type /matter grant to turn it on again.")
    if text.startswith("no valid grant"):
        return (f"{cites} were not looked up: looking up {what} is not turned on for this case yet. "
                "Type /matter grant to see how to turn it on.")
    return f"{cites} were not looked up: {_short(e)}"


CORPUS_KEY_URL = "https://corpuslaw.us/settings"


def corpus_trouble(e: Exception, has_key: bool) -> str:
    """Why Corpus gave no answer, in words for the person reading the block. Corpus allows a set
    number of searches a month without a key, counted per network, and its own text for a used-up
    allowance is written for an agent ("send it as `Authorization: Bearer <key>`"), so that one is
    said here instead. Any other failure keeps the error's own first line."""
    lead = "Statute and code cites were not looked up: "
    if "quota" in str(e).lower():
        if has_key:
            return (f"{lead}the lookups allowed on your Corpus key are used up for now. {CORPUS_KEY_URL} "
                    "shows your count and your choices.")
        return (f"{lead}this month's free Corpus lookups from your network are used up. They start over "
                f"next month. A free Corpus key raises the limit: get one at {CORPUS_KEY_URL} and add it "
                "in Hermes's settings for this plugin (CORPUS_API_KEY), never in a chat.")
    return lead + _short(e)


# Code-name prefix -> Corpus jurisdiction code. Unknown codes search every jurisdiction.
_JURIS = [
    (r"U\.\s?S\.\s?C|C\.\s?F\.\s?R|Pub\.\s?L", "US"),
    (r"Miss\.", "MS"), (r"Ala\.", "AL"), (r"Ark\.", "AR"), (r"La\.", "LA"), (r"Tenn\.", "TN"),
    (r"Tex\.", "TX"), (r"Fla\.", "FL"), (r"Ga\.", "GA"), (r"Del\.", "DE"), (r"Cal\.", "CA"),
    (r"N\.\s?Y\.", "NY"), (r"Wyo\.", "WY"), (r"Colo\.", "CO"), (r"Ill\.", "IL"), (r"Ohio", "OH"),
]


@dataclass
class Row:
    kind: str  # "case" | "statute" | "rule"
    cite: str  # what the text says, local only
    outcome: str
    detail: str = ""
    url: str | None = None
    case_file: str = ""  # what the matter's own authority ledger says, if anything


@dataclass
class Check:
    rows: list = field(default_factory=list)
    notes: list = field(default_factory=list)  # why something was not looked up, once each
    sent: dict = field(default_factory=dict)  # provider -> requests that left the machine

    @property
    def problems(self) -> list:
        return [r for r in self.rows if r.outcome in PROBLEM or r.outcome == NOT_MATCHED]

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


# Dash look-alikes: the United States Code prints "§ 2000e–3" with an en dash, briefs write a hyphen.
_DASHES = re.compile("[\u2010-\u2015\u2212]")


def _norm(cite: str) -> str:
    return re.sub(r"[\s.,]+", "", _DASHES.sub("-", cite)).lower()


def jurisdiction(cite: str) -> str | None:
    for pat, code in _JURIS:
        if re.search(pat, cite):
            return code
    return None


def statute_cites(text: str) -> list[str]:
    """Code and statute cites the kit's local parser finds, longest form only, in order, once each.
    A bare section ("§ 89-7-27") is the short form of a full cite in the same text that ends in that
    section ("Miss. Code Ann. § 89-7-27"), so only the full cite is listed and looked up. City code cites
    ("Austin City Code § 25-2-551") are read by matterkit.municipal and listed whole."""
    return [c for c, _city in _statute_items(text)]


def _statute_items(text: str) -> list[tuple]:
    """statute_cites, each with its matterkit.municipal.CityCite (None for a state or federal cite). The
    city cite is kept as read in the whole text: "Carson City Code § 4-1" names a city Corpus does not
    list, which "City Code § 4-1" read alone would not show."""
    city = municipal.find(text)  # "Austin City Code § 25-2-551": one cite, not "§ 25-2-551" inside it
    rows = [r for r in citations.extract_citations(text)
            if r["status"] == "extracted" and "§" in (r["parsed_citation"] or "")
            and not any(c.start < r["char_end"] and r["char_start"] < c.end for c in city)]
    keep = [r for r in rows if not any(o is not r and o["char_start"] <= r["char_start"]
                                       and r["char_end"] <= o["char_end"]
                                       and (o["char_end"] - o["char_start"]) > (r["char_end"] - r["char_start"])
                                       for o in rows)]
    spans = sorted([(r["char_start"], r["parsed_citation"].strip(), None) for r in keep] +
                   [(c.start, _shown(c), c) for c in city], key=lambda t: t[0])
    out: list[tuple] = []
    for _, c, cc in spans:
        if c not in [o[0] for o in out]:
            out.append((c, cc))
    full = [_norm(c) for c, _cc in out if not c.startswith("§")]
    return [(c, cc) for c, cc in out if not (c.startswith("§") and any(f.endswith(_norm(c)) for f in full))]


def _shown(city) -> str:
    """A city cite as listed: with the unknown city's name in front ("Carson City Code § 4-1")."""
    return f"{city.name} {city.text}" if city.name and not city.known else city.text


def _heading_cite(heading: str) -> str:
    return re.split(r"\s+[—–-]\s+", heading, maxsplit=1)[0]


def _as_sent(cite: str) -> str:
    """The cite as it is sent to Corpus: without a trailing year or publisher note in parentheses."""
    try:
        return statutelookup.payload(cite)
    except ValueError:
        return cite


def match_statute(cite: str, hits: list) -> tuple | None:
    """The first Corpus hit whose citation is this cite, compared as the cite is sent to Corpus (so a
    trailing year in parentheses does not stop a match). Returns (heading, url) or None."""
    want = _norm(_as_sent(cite))
    for h in hits:
        if _norm(_heading_cite(h.citation)) == want:
            return h.citation, (h.provenance or {}).get("url")
    return None


_SUBSECTIONS = re.compile(r"(?:\([0-9A-Za-z]{1,4}\))+$")


def match_section(cite: str, hits: list) -> tuple | None:
    """For a cite to a subsection ("§ 2000e-3(a)(1)"), the first Corpus hit whose citation is the
    section it sits in. Returns (heading, url, subsection) or None. Only trailing markers are cut, so
    a parenthesis inside a CFR number ("§ 1.1031(a)-1") stays part of the number. Corpus holds
    sections, so this says the section exists; it does not check the subsection's text."""
    sent = _as_sent(cite)
    m = _SUBSECTIONS.search(sent)
    if not m or not sent[:m.start()].rstrip():
        return None
    want = _norm(sent[:m.start()])
    for h in hits:
        if _norm(_heading_cite(h.citation)) == want:
            return h.citation, (h.provenance or {}).get("url"), m.group(0)
    return None


def match_city(city, hits: list) -> tuple | None:
    """For a city code cite, the one Corpus hit (from a search scoped to that city) whose heading cites the
    same section number. City codes are headed many ways ("Municipal Code of Chicago § 5-12-080", "Seattle
    Mun. Code ch. 22.206, subch. VI, § 22.206.160"), so the number is compared, not the words. Returns
    (heading, url, where) or None; two different sections with that number (two codes of one city) is
    None too, since we cannot tell which one the cite means."""
    found = {}
    for h in hits:
        if municipal.same_section(municipal.heading_section(_heading_cite(h.citation)), city.section):
            nid = (h.provenance or {}).get("node_id") or h.citation
            found.setdefault(nid, h)
    if len(found) != 1:
        return None
    h = next(iter(found.values()))
    where = ((h.provenance or {}).get("where") or "").split(" · ")[0]
    return h.citation, (h.provenance or {}).get("url"), where


def _city_matches(city, hits: list) -> int:
    return len({(h.provenance or {}).get("node_id") or h.citation for h in hits
                if municipal.same_section(municipal.heading_section(_heading_cite(h.citation)), city.section)})


def _ledger(conn, cite: str) -> str:
    """What the matter's own authority ledger records for this cite (source-checked, resolved...)."""
    if conn is None:
        return ""
    try:
        row = authority.find(conn, cite)
    except Exception:  # noqa: BLE001 - several rows or an unparseable cite: say nothing
        return ""
    if row is None:
        return ""
    via = f" via {row['checked_via']}" if row["checked_via"] else ""
    return f"your case file has it as {row['status']}{via}"


def check_text(*args, **kwargs) -> Check:
    """Every cite in `text`, with what CourtListener, Corpus and the case file say about it.
    See _check_text; this wrapper closes the case-file connection."""
    holder: dict = {}
    try:
        return _check_text(*args, _holder=holder, **kwargs)
    finally:
        if holder.get("conn") is not None:
            holder["conn"].close()


def _check_text(text: str, *, matter_dir: str | None = None, caller_id: str = "hermes",
               lookup: bool = True, courtlistener_token: str | None = None,
               corpus_api_key: str | None = None, max_statutes: int = 5,
               cl_factory=None, corpus_factory=None, _holder=None) -> Check:
    """
    `cl_factory(matter_dir, caller_id, token)` and `corpus_factory(matter_dir, api_key)` build the
    adapters; tests pass fakes. Nothing here raises for a refused grant or a failed request: the
    affected cites come back NOT LOOKED UP with a note.
    """
    result = Check()
    conn = None
    if matter_dir:
        try:
            conn = store.connect(matter_dir)
            if _holder is not None:
                _holder["conn"] = conn
        except Exception:  # noqa: BLE001
            conn = None

    # Case cites -------------------------------------------------------------------------------
    cites = citelookup.draft_cites(text)
    screened = _screen(text)  # cites that cannot exist as written, known with no lookup
    payloads = citelookup.payloads(cites)
    answers, stopped = [], None
    why = None
    if cites:
        if not lookup:
            why = "Case cites were not looked up: the guard is set to local only."
        elif not matter_dir:
            why = "Case cites were not looked up: " + NO_FOLDER
        elif not courtlistener_token:
            why = NO_KEY
        else:
            try:
                if cl_factory is None:
                    from ..matterkit.adapters.courtlistener_citations import CitationLookupAdapter

                    def cl_factory(md, cid, tok):
                        return CitationLookupAdapter(md, cid, token=tok)
                adapter = cl_factory(matter_dir, caller_id, courtlistener_token)
                answers, stopped = adapter.lookup(payloads[:1])  # one request per check: 60 cites
                result.sent["courtlistener"] = getattr(adapter, "sent", len(answers))
                if len(payloads) > 1 and stopped is None:
                    stopped = "more than 60 case cites; only the first 60 were looked up"
            except ConsentError as e:
                why = not_allowed("case", e)
            except Exception as e:  # noqa: BLE001
                why = f"Case cites were not looked up: {_short(e)}"
        if why:
            result.note(why)
        if stopped:
            result.note(f"CourtListener lookup stopped early: {stopped}")
        for r in citelookup.interpret(cites, payloads, answers, stopped):
            detail = r.note
            url = None
            if r.cluster:
                name = r.cluster.get("case_name") or "an opinion"
                year = (r.cluster.get("date_filed") or "")[:4]
                detail = f"CourtListener: {name}" + (f" ({year})" if year else "")
                if r.note and r.outcome != citelookup.FOUND:
                    detail += f". {r.note}"
                url = r.cluster.get("url")
            elif r.outcome == citelookup.NOT_FOUND:
                detail = "CourtListener has no opinion at this cite. Check it by hand before relying on it."
            elif r.outcome == citelookup.NOT_LOOKED_UP and why:
                detail = "not looked up"
            for w in r.warnings:
                detail += f" ⚠ {w}"
            outcome, detail = _screened(r, screened.get(r.cite.sent), detail.strip())
            result.rows.append(Row("case", r.cite.display, outcome, detail, url,
                                   _ledger(conn, r.cite.sent)))

    # Explicit federal rule citations never need a grant or a network request.
    seen = set()
    for _, match in federal_rules.scan(text):
        if match.cite not in seen:
            seen.add(match.cite)
            result.rows.append(Row("rule", match.cite, IN_CORPUS if match.matched else NOT_MATCHED,
                                   match.detail, match.url, _ledger(conn, match.cite)))

    # Statute and code cites -------------------------------------------------------------------
    items = _statute_items(text)
    statutes = [c for c, _city in items]
    adapter = None
    why = None
    if statutes:
        if not lookup:
            why = "Statute and code cites were not looked up: the guard is set to local only."
        elif not matter_dir:
            why = "Statute and code cites were not looked up: " + NO_FOLDER
        else:
            try:
                if corpus_factory is None:
                    from ..matterkit.adapters.corpus_search import CorpusStatuteLookupAdapter

                    def corpus_factory(md, key):
                        return CorpusStatuteLookupAdapter(md, "authenticated" if key else "anonymous", api_key=key)
                adapter = corpus_factory(matter_dir, corpus_api_key)
            except ConsentError as e:
                why = not_allowed("statute", e)
            except Exception as e:  # noqa: BLE001
                why = corpus_trouble(e, bool(corpus_api_key))
        from ..matterkit.search import SearchQuery
        home = municipal.case_city(matter_dir)
        tried = 0
        for cite, city in items:
            row = Row("statute", cite, NOT_LOOKED_UP, "not looked up", None, _ledger(conn, cite))
            juris = jurisdiction(cite)
            if city is not None:
                juris, unsent = municipal.resolve(city, home)
                if juris is None:
                    row.detail = f"not looked up: {unsent}"
                    result.rows.append(row)
                    continue
            if adapter is not None and why is None and tried < max(0, int(max_statutes)):
                tried += 1
                try:
                    hits = adapter.search(SearchQuery(text=cite, jurisdiction=juris, limit=5), caller_id)
                    result.sent["corpus"] = result.sent.get("corpus", 0) + 1
                    if city is not None:
                        mc = match_city(city, hits)
                        if mc:
                            heading, url, _where = mc
                            row.outcome, row.url = IN_CORPUS, url
                            row.detail = f"Corpus, {municipal.label(juris)}: {heading}"
                            if city.subsection:
                                row.detail += f". Subsection {city.subsection} not checked against its text"
                        elif getattr(adapter, "last_partial", False):
                            row.detail = PARTIAL
                        else:
                            row.outcome = NOT_MATCHED
                            row.detail = (f"Corpus returned no section {city.section} in {municipal.label(juris)}"
                                          + (" (more than one code there has a section with that number)"
                                             if _city_matches(city, hits) > 1 else "")
                                          + ". It may be outside Corpus's coverage of that city or cited in "
                                          "another form; check it by hand.")
                        result.rows.append(row)
                        continue
                    m = match_statute(cite, hits)
                    sub = None
                    if not m:
                        ms = match_section(cite, hits)
                        if ms:
                            m, sub = ms[:2], ms[2]
                    if not m and getattr(adapter, "last_partial", False):
                        row.detail = PARTIAL
                    elif m:
                        heading, url = m
                        title = heading[len(_heading_cite(heading)):].strip(" —–-")
                        detail = f"Corpus: {title}" if title else "Corpus holds this section"
                        if sub:
                            detail += (f". Corpus holds {_heading_cite(heading)}; subsection {sub} not "
                                       "checked against its text")
                        row.outcome, row.detail, row.url = IN_CORPUS, detail, url
                    else:
                        row.outcome = NOT_MATCHED
                        row.detail = ("Corpus returned no section with this exact cite. It may be outside "
                                      "Corpus's coverage or cited in another form; check it by hand.")
                except ConsentError as e:
                    why = not_allowed("statute", e)
                except Exception as e:  # noqa: BLE001
                    why = corpus_trouble(e, bool(corpus_api_key))
            elif adapter is not None and why is None:
                result.note(f"Only the first {max_statutes} statute cites were looked up.")
            result.rows.append(row)
        if why:
            result.note(why)
    return result


def _short(e: Exception, limit: int = 240) -> str:
    """The error's first line, cut at a word (never mid-word) when it is long."""
    s = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    if len(s) <= limit:
        return s
    head = s[:limit]
    return (head[:head.rfind(" ")] if " " in head else head).rstrip(" ,;:(—-") + "…"


def _screen(text: str) -> dict:
    """The offline screen's findings for the text's case cites (citescreen); none if the screen fails."""
    try:
        return citescreen.screen_text(text)
    except Exception:  # noqa: BLE001 - the screen must never cost a reply its citation block
        return {}


def _screened(r, finding, detail: str) -> tuple:
    """A case row's (outcome, detail) once the offline screen has spoken. CourtListener outranks the
    table: an opinion at the cite (FOUND, NAME DIFFERS, AMBIGUOUS) keeps CourtListener's outcome and
    the contradiction is logged. NOT FOUND and the like keep their outcome and add the screen's
    sentence; a cite that was not looked up takes the screen's label (NO SUCH VOLUME...)."""
    if finding is None:
        return r.outcome, detail
    if r.cluster or r.candidates:
        citescreen.contradicted(r.cite.sent, finding, (r.cluster or r.candidates[0]).get("date_filed"))
        return r.outcome, detail
    if r.outcome == citelookup.NOT_LOOKED_UP:
        return finding.label, finding.text
    return r.outcome, f"{detail} {finding.text}".strip()


_MARK = {citelookup.FOUND: "✓", IN_CORPUS: "✓", citelookup.NOT_LOOKED_UP: "·"}


def render(check: Check, *, footer: bool = True) -> str:
    """Markdown block listing every cite, problems first. Empty string when there are no cites."""
    if not check.rows:
        return ""
    order = {o: i for i, o in enumerate((*PROBLEM, NOT_MATCHED, citelookup.NOT_LOOKED_UP, *GOOD))}
    rows = sorted(check.rows, key=lambda r: order.get(r.outcome, 99))
    n_bad = len(check.problems)
    matched = sum(r.outcome in GOOD for r in rows)
    counts = ((n_bad, "flagged"), (len(rows) - n_bad - matched, "not looked up"), (matched, "matched"))
    head = "**Citation check: " + " · ".join(f"{n} {label}" for n, label in counts if n) + "**"
    out = (["", "---"] if footer else []) + [head]
    for r in rows:
        mark = _MARK.get(r.outcome, "⚠")
        cite = f"[{r.cite}]({r.url})" if r.url else r.cite
        line = f"- {mark} **{r.outcome}** · {cite}"
        if r.detail and r.detail != "not looked up":
            line += f": {r.detail}"
        if r.case_file:
            line += f" ({r.case_file})"
        out.append(line)
    out += [f"_{n}_" for n in check.notes]
    out.append(f"_{LIMITS} Checked by Corpus Open; not legal advice._")
    return "\n".join(out)
