# Changelog

What changed in each version of Corpus Open, newest first. The version is the one in
`plugin.yaml`. Until 0.7.0 no version was tagged: Hermes installed whatever `main` held, so a
version below names the state of `main` between two bumps, not a download.

Pull request numbers link to https://github.com/teakesdev/corpus-open/pulls. Commit ids are on
`main`.

## [Unreleased]

### Added

- **Issue map.** Link facts to elements in the browser, CLI or MCP. See which
  elements lack a documented fact with a registered source. An issue that cannot be
  read is marked and does not hide the rest.
- **Federal rule checks.** Check civil and evidence rule numbers and subdivisions offline
  in draft reviews, Hermes replies, the CLI and MCP. Each match links to Corpus. Lists,
  no-break spaces and “Rule 12 of the Federal Rules…” are read too.
- **Facts and timeline.** Save an event, date range and quotes in the browser.
  Open a cited passage to see the original page or numbered lines. The practice
  case includes two examples.
- **Witness list.** Track people, leads and supporting documents through the CLI,
  MCP and browser. Contact details stay out of lists and disclosure drafts.
- **Browser brief check.** Word and PDF drafts now show findings by paragraph
  or page and line.
- **Lawyer outreach log.** `matter.py outreach add`, `edit`, `log`, `board`, `due`, `thread` and
  `withdraw` keep every attempt to find a lawyer (call, voicemail, email, web form, referral
  service and more) and work out where each office stands and what to do next: a follow-up after
  7 days, then "no response" after one unanswered follow-up, and consultation reminders. `script`
  writes the next email, call script or voicemail from the case posture, never from the evidence.
  `email` puts the next email in your drafts, as an `.eml` file or, with `mail on`, in your
  himalaya Drafts folder; matter-kit never sends mail and refuses any himalaya send. `mail check`
  (himalaya 2) finds the emails you sent offices you contacted and their replies, by exact address
  only, and a reply changes nothing until you confirm it with `review`. `efforts` writes the dated list of attempts for a motion to appoint
  counsel, with an optional unsigned declaration shell (28 U.S.C. § 1746). Deadline Watch adds a
  lawyer-outreach section, and agents get five tools (MCP `matter.outreach_*`, Hermes
  `matter_outreach_*`; the plugin now has twenty). The browser has a "Finding a lawyer" tab for
  all of it except mail: what is due, logging attempts and replies, each message with an **Open in
  my mail program** (`mailto:`) button, and the efforts list. See "Finding a lawyer" in the
  reference.
- **Correct an office's contact details.** `matter.py outreach edit CASE OFFICE --email/--phone/--org`
  (with `--source-url`, the page that publishes them), or **Edit contact details** on the office's card,
  changes the same office and keeps the old value, who and when. Agents cannot.
- **formbook export.** `matter.py formbook export` writes a Markdown draft that passed brief
  check as the input file of a [formbook](https://github.com/davidawad/formbook) court template
  (David Awad and contributors, GPL-3.0), and `matter.py formbook caption` writes the caption
  file to fill in. First template: the S.D. Miss. memorandum brief in support of a motion. The
  export refuses a draft brief check blocks, renders nothing and copies no formbook file; you
  render it with `just render-filing` in your own formbook checkout. A `pro_se` caption option
  signs without a bar number or firm, and the export says to sign by hand: in S.D. Miss. a party
  without a lawyer files on paper, not through ECF.
- **Docket-entry search.** `matter.py search <case> "qualified immunity" --dockets --court mssd,msnd`
  searches CourtListener's RECAP index of what courts filed (orders, motions, notices) instead of
  opinions. One result per matching docket entry (`--limit` counts entries): case, court, docket
  number, entry number, filing date, description, the matching text when CourtListener holds the
  filing, and a link to the document or the docket. Each is labelled a docket entry, not an opinion,
  and is never source-checked; `--record-resolved` is refused with `--dockets`. It needs the
  CourtListener key (RECAP refuses keyless searches) and otherwise follows opinion search: the same
  consent, the same hash-only egress log, the same wait and retry. Finding nothing says RECAP holds
  only part of what courts filed.
- **`--court`** narrows opinion search and docket search to CourtListener court ids. An id with
  characters other than letters, digits, `_` and `-` is refused before anything is sent; the help says
  CourtListener silently ignores a misspelled id mixed in with good ones.
- Saved lookups remember the kind of search and its courts, so a saved docket answer is never given
  for an opinion search or the reverse; answers saved earlier still answer plain opinion searches.
  `research list` shows which kind each kit search was and which courts. Over MCP, `matter.search`
  takes `dockets` and `courts`.
- **Vaquill case law search (paid, off until a person turns it on).** `matter.py search <case>
  "qualified immunity" --provider vaquill` searches [Vaquill](https://www.vaquill.ai) as a second
  source beside CourtListener, with `--court` (Vaquill's own ids, such as `US_FED_CA5`; nothing is guessed
  from CourtListener's), `--state`, `--date-from` and `--date-to`, one page of 1 to 100 results. A search costs
  4 credits ($0.04), an empty page too; non-commercial users can ask Vaquill for free credit (its
  discretion). It has its own grant that no case has by default: `matter.py consent activate <case>
  --scope vaquill` (typed `ACTIVATE`, the person who types it only unless `--caller` names others, 25
  requests a day), and `consent decline --scope vaquill` turns it off for good. The key is saved with
  `matter.py vaquill key` (outside every case folder, never shown) or set as `VAQUILL_API_KEY`;
  `matter.py vaquill status` says whether one is set and, for a case, whether Vaquill is on.
  What Vaquill rejects (over 50 words or 3 quoted phrases, uppercase OR and NOT, a leading `-`, `*`,
  `NEAR/n`, `w/n`, `/p`, `/s`, an unclosed or empty quote) and words shaped like a Social Security
  number, email address or phone number are refused before anything is sent or charged. A request is
  never retried (a retry could charge twice) and never follows a redirect; each failure ends in
  `no answer:` and a sentence that says whether Vaquill charged (401, 402, 403, 422, 429 with its
  Retry-After, 500, 502, 503, 504, a timeout, an answer that is not JSON). Results show the credits charged
  (also when nothing matched), the red and yellow citator flags, the publication status and "Legal data by
  Vaquill AI"; they are lookups, never source-checked. Answers are saved in the case with the provider
  named, so a repeat costs nothing and never mixes with CourtListener's, and `research list` says which
  provider each search used. A CourtListener search that gets no answer prints the exact Vaquill command
  when Vaquill is on and a key is set, and never runs it. Vaquill is not offered over MCP or to the Hermes
  plugin. RFC 0001 has an amendment for the new recipient.
- A conduct log: a per-case record of what was observed about the other side's conduct, with
  `matter.py conduct add | list | set | export`, a **Conduct log** tab in the browser, and the MCP
  tools `matter.conduct_add`, `matter.conduct_list` and `matter.conduct_export`. An entry cannot
  be saved without a source: a registered document, a page or place in it and the exact quote,
  which is looked up in the document with the timeline's check. A quote that is not in a readable
  document refuses the entry and writes nothing; a document with no readable text is saved and
  labelled "can't check". Nothing about a check is stored, so every list, screen and table looks
  each quote up again. Every list and table carries the line "What was observed, with sources.
  Not a finding, and not a legal conclusion." An entry can note an earlier warning by the court or
  the other party (counted separately as "after a warning"), the entry it repeats, whether it was
  raised at the time, a delay and an expense as the person states them, what it could support,
  and the person's own inference, which an agent cannot write and a table leaves out unless asked.
  A person moves an entry between observed, raised with counsel, raised with court, ruled on and
  withdrawn, with who, when and why recorded; nothing is deleted. `export` writes markdown or CSV,
  oldest first or grouped by rule with a summary for each, never replaces a file, and escapes
  pipes, line breaks and spreadsheet formula characters. Six new tables, all additive: an older
  case gets them on its next write and reads as empty until then. Nothing is sent over the network.

### Fixed

- **Brief check and the quote guard read a straight-quoted quotation that wraps over a line.** They
  skipped it without saying so, so an invented quotation could pass. Curly quotes were not affected.
- **Ingest says when a registered file changed or moved** instead of only counting it as already
  registered, and says what to do. The record itself is still never rewritten. The source guard now
  says to save a new version under a new name; its earlier advice did nothing.
- **A wrong case path is an error, not an empty case.** With a mistyped, moved or renamed case folder, the
  CLI and the MCP server made a new empty case there and reported no deadlines. They now say there is
  no case at that path and create nothing. `matter.py init`, and `ingest` in a folder that exists, still start one.
- **A damaged consent file keeps lookups off.** When `.matter/consent.json` was empty, cut short or held a
  merge conflict, the next lookup treated the case as new and turned the defaults back on, even if a
  person had turned them off. Lookups now stay off, the message says the file is damaged, and a copy
  is kept when a person chooses again. The file is replaced in one step, so a crash no longer cuts it short.
- **Filing privacy check finds more of what it looked past.** It now reads a label in the table cell to the
  left, or alone on the line before, for birth dates, Social Security, tax and account numbers, and
  a label cell for a minor's name. It also finds children's names with accents, inner capitals or all
  capitals, Social Security numbers written with dots or no-break spaces, and account numbers with a
  letter prefix. A clean scan is still not proof.
- **Efforts to obtain counsel says only what the log shows.** Replies no longer count as your
  attempts, and an office that only wrote to you is not one you contacted. Each kind of answer has
  its own wording, "after a follow-up" needs one on a later day, and a logged retainer always blocks
  "no attorney has agreed". The declaration is refused while mailbox replies wait for review and for a
  future `--as-of`, and never says that an office did not respond when a reply from it was dismissed or
  withdrawn. A past `--as-of` leaves out later entries and says so, and names cannot add markup.
- **Lawyer outreach: a reply waiting for review comes before a follow-up** in `board`, `due`, `thread`,
  after `log` and in the browser, also for an office already counted as no response.
- **Lawyer outreach: `mail check` logs an email you sent after an office answered**, so a reminder to
  send what they asked for ends. It suggests "declined" or "asked not to be contacted" for more wordings.
- **Outreach log: an email you send after an office answers keeps the answer** and the consultation
  reminder. A lawyer who agrees after declining counts as retained.
- **Outreach log: withdrawing a mistaken decline** works in any order and puts the office back at the
  stage it had. An office asked not to be contacted stays so after a later decline.
- **Outreach log:** adding the same office twice, or changing its organization to make a duplicate, is
  refused with its id. A reply recorded with `outreach respond` shows on the board until you log an
  attempt there, and after that only when the batch was really sent, not simulated (`nosend`). The morning message no longer says no lawyer offered a
  consultation after one did, and two programs opening an older case at once no longer crash.

- **Verification.** PDF indexes preserve blank pages and ignore incomplete or older
  indexes. Run `matter.py pages` with Poppler to rebuild them. Changed sources are
  refused before indexing. Formbook checks the draft fingerprint again before export.
- **The Case pane in Hermes Desktop can be closed.** It had no close control, and the only one
  Hermes offers (Close in the tab's right-click menu) turns off a plugin whose only pane it is,
  taking the tools and the cite and quote guards with it. The pane now has its own × in every
  state, before a case folder is set too. Closing it hides only the pane. The ⚖ button in the
  title bar, the ⌘K command "Corpus Open: Show or hide the Case pane", a rebindable shortcut
  (⌘⌥⇧K, Ctrl+Alt+Shift+K on Windows and Linux) or a click on the status-bar chip brings it back,
  and the choice is kept across restarts. The chip now stays current while the pane is closed.
- **Case law search no longer dies after 30 seconds.** CourtListener's search answered in 50 to
  95 seconds under load on 2026-12-08, and every `matter.py search` that day ended in a Python
  traceback. A request now waits 120 seconds (`MATTER_COURTLISTENER_TIMEOUT` sets another
  number), a timeout or a 502/503/504 is tried once more, and a search that still gets no answer
  ends with `no answer:` and a sentence saying that this tells you nothing about whether cases
  exist. A redirect, a refused key and a throttle are never tried again.
- **Lawyer outreach: refusals and forms.** `outreach efforts --out` no longer replaces a file without
  `--force`. Text no message may carry is refused when the case details are saved. In the browser, saving
  one form keeps what you typed in the others, an emptied follow-up box is refused instead of saving 0,
  a new schedule shows at once, long page addresses are not cut short, and a page left open overnight
  moves to the new date. A reply that looks like a decline is no longer picked for you.
- **Lawyer outreach: agents.** The board an agent reads leaves out email addresses, phone numbers and
  notes, and says that asking for one office returns them. An agent cannot put an address or phone
  number in a name, organization or source.

### Changed

- **The earlier `matter.py outreach` batch commands take their flags after the subcommand**:
  `outreach draft CASE --court X`, not `outreach --court X draft CASE`.

## [0.9.0] (2026-12-07)

### Added

- Two skills for business papers. **contract-auditor** writes a risk summary of a contract
  (auto-renewal windows, uncapped or one-sided liability and indemnity, IP ownership, fee
  increases, termination, missing protections), each finding with a severity, the exact clause
  and line, and a suggested redline. `scripts/scan_contract.py` makes the first pass with code and
  reports candidates to confirm, not conclusions: a renewal notice date only when every operand
  has one reading (with the line of each), none for business days or notice windows; `--find`
  searches the same extracted text, including PDF and DOCX. **invoice-auditor** has the model copy
  invoices into JSON exactly as printed (one extraction per source file, named after its path),
  and `scripts/audit_invoices.py` checks the math, duplicates, rates and per-invoice or monthly
  caps from a contract's rate card, and changed payment details in exact decimals. Prices are
  compared only when currency, vendor and unit match; money is reported per currency, with
  overbilling apart from possible repeat charges; a check that could not run is NOT CHECKED; CSV
  text cells cannot run as spreadsheet formulas; malformed numbers stop the run with exit 2.
  Neither script makes a network call, and both have size and time limits. Before it opens a
  paper, each skill tells the person where the paper's text will go: it stays on this computer
  with a local model, and a hosted model receives it; with a case folder and `citation_guard`
  `lookup`, section numbers in its replies go out as cites. It goes on without waiting, and stops
  if the person says to. Any model works. Both are registered with Hermes beside the case
  skills. `demo-audit/` holds a synthetic contract and invoice with planted mistakes;
  `docs/audit-demo.md` is the answer key (#31; the tell-first step 0 replaced a confirmation
  gate before release).

### Changed

- The plugin's marketplace description leads with pro se litigation and legal research, says
  the auditors work with any model, and names the formation plugin Corpus Business & LLC
  Formation (`corpus` in the Hermes Marketplace).
- **Case law search is on by default** (#32) for every case, as the cite checks are. A new case and a
  new subcase get its default grant (search words to CourtListener, `query_text` only, 500 a
  day, sent only with a CourtListener key); a case made earlier gets it on its first search. A
  person turns it off with `courtlistener off` or the browser's Turn off button, which now
  record search's off as well as the case cites', and off stays off. Someone who uses another
  source turns off search alone with `matter.py consent decline <case folder> --scope search`.
  A case turned off with an earlier version keeps search off. `matter.py init` and the browser's new-case form no longer
  ask whether to turn search on, and `consent activate --scope search` opens search to every
  caller unless callers are named. Searches are still logged hash-only and saved searches still
  answer without sending. `consent.json` now carries a `version`.

## [0.8.0] (2026-12-01)

- Review a registered scheduling order one page at a time in the local browser. Each date
  the reader saves carries the original file fingerprint, page, responsible person, and task.
- Intake now leads with an overdue date when one needs attention. Citation summaries show
  separate counts for flagged citations, matches, and citations left unlooked-up.

## [0.7.1] (2026-12-01)

### Fixed

- Refresh the offline municipal citation map from Corpus coverage (295 to 673 city and county codes).
  An unqualified Jackson city-code cite now requires a case city instead of defaulting to Mississippi.
  Unindexed placeholders are still excluded, and no lookup occurs for unresolved citations.

## [0.7.0] (2026-11-28)

### Added

- **Case timeline** (#20). Facts can carry a date (`YYYY-MM-DD`, `YYYY-MM` or `YYYY`, a range,
  "on or about", or worked out), a quote from each source and a short event name. Two new Hermes
  tools, `matter_fact_date` and `matter_timeline`, and the MCP tools `matter.fact_date` and
  `matter.timeline`. The timeline lists dated facts oldest first, checks each quote against the
  registered document every time it is shown, cites text files by line (`L12-L14`), says how many
  documents back each row, and lists events whose sources give dates that disagree without
  picking a side.
- **City code cites** (#21). The citation guard checks a cite such as
  `Austin City Code § 25-2-551` against Corpus's city codes, with the city's Corpus code
  (`TX-AUSTIN`), when the cite names the city or the case has one set with `/matter city`.
  `matterkit/data/corpus_cities.json` lists the cities Corpus holds, and
  `scripts/refresh-corpus-cities.py` refreshes it. This is a new kind of request to Corpus; it
  can be turned off with the other cite checks.
- **Filing privacy check** (#22). The Hermes tool `matter_privacy_check` and the MCP tool
  `matter.privacy_check` read a draft or a folder inside the case and list what Fed. R. Civ. P.
  5.2 restricts in a filing: Social Security and taxpayer numbers, birth dates, financial account
  numbers and minors' names. It changes nothing and sends nothing.
- **Case-law research log** (#19). `matter.py research` and the MCP tools
  `matter.research_save`, `matter.research_log`, `matter.research_list`,
  `matter.research_leads`, `matter.research_due` and `matter.research_where` keep a record of
  what was searched, where, and what is still to check.
- **Case-law coverage dataset** (#19). `matterkit/data/caselaw_coverage.json` (schema 2) says
  which courts' opinions CourtListener and the Caselaw Access Project hold and for which years,
  with CourtListener's bulk-data counts. `scripts/build_caselaw_coverage.py` and
  `scripts/cl_bulk_years.py` build it. This is the data behind corpuslaw.us/case-law, and #19
  is a true merge so that its source commit `142d044` stays on `main`.
- `CHANGELOG.md` and `docs/releases/`, one page per release.
- `scripts/run_tests.py` runs the test files side by side, one process per file: the same 2,312
  tests in about 80 seconds on four cores instead of about 265. `docs/reference.md` says how to
  run the tests, which it did not before.
- `scripts/check.sh`, the local gate: the tests with `ResourceWarning` as an error, failing on
  any that is printed, then the leak scan over the tree and the branch's commits, as CI would.
  `scripts/pre-push.sample` runs it after its own commit scan.
- `tests/test_release.py` keeps the version in `plugin.yaml`, the Desktop panel's manifest and
  the MCP server equal, requires a changelog section and release notes for it, and checks that
  `provides_tools`, the tool schemas, their handlers, the manual and the tool count in words
  agree.

### Changed

- The README's CI badge is captioned: GitHub Actions is off for this repository, so the badge
  does not show a current test run. Run the tests yourself as shown in `docs/reference.md`.
- The tool count in the README, `plugin.yaml` and the manual is fifteen, with the two timeline
  tools and the privacy check.
- The stdio MCP server reports its version as 0.7.0, the plugin's version. It said 0.1.0.
- The manual's closing status line describes this version instead of the v0.1 dogfooding stage.

### Fixed

- The tests close every file they open, so a run with warnings on prints no
  `ResourceWarning: unclosed file`. Three tests wrote a JSON file without closing it and then
  read it back, which worked only because CPython happens to close it at once; they now close
  it first. `matter.py cite extract` closes the draft it reads.
- Case stores are closed: a run of the tests printed about 180 `ResourceWarning: unclosed
  database` lines. `matter.py` and the stdio MCP server close every store connection a command
  or tool call opened when it ends (`store.closing_scope`), and the tests close theirs.
- The CourtListener, Corpus and page-capture adapters close an HTTP error's response, which
  held its socket open until it was collected.
- A link to the mcpservers.org listing in the README (#18).

## [0.6.0] (2026-11-10)

Cite checks went on by default, which changed what leaves the computer, so the version moved.
The later fixes in this section landed on `main` while it still said 0.6.0.

### Added

- **Cite checks on by default** for each case (#8): bare case cites go to CourtListener once a
  key is set, and bare statute and code cites go to Corpus. Each check can be turned off per
  case, and off sticks. `citation_guard local` keeps every cite on the computer.
- **An offline screen for impossible cites** (#8): `NO SUCH VOLUME`, `YEAR DOES NOT FIT` and
  `NO SUCH PAGE`, found with no lookup.
- **Case intake** (#16): a `case-intake` skill and the `/matter intake` checklist.

### Changed

- Plain text in the terminal instead of Markdown tables (#8).
- The README leads with the Hermes plugin, with screenshots from real runs (#15), and the full
  manual moved to `docs/reference.md` (#17). `plugin.yaml` has search tags (#17).

### Fixed

- A statute cite with a year in parentheses matches Corpus's section (#11).
- A statute cite matches Corpus across dash styles and from a subsection (#12).
- The practice case's Title VII statute reads `IN CORPUS`, and Corpus headings with no final full
  stop are read (#10).
- The quote guard refuses a shell command or code run that writes a bad quotation into a draft
  (#13).
- The case panel says why its backend returned 404 instead of always "backend is off" (#14).

## [0.5.0] (2026-11-05 to 2026-11-10)

### Added

- **Case pane for Hermes Desktop**: deadlines (passed first), a tamper badge for the case's files
  and how many facts have no source (`bb7d176`).
- **Source guard**: Hermes's file tools cannot change a registered source document or the case
  store (`2420458`), matched by file identity, not path (#4).
- **Quote guard**: a write into the case folder is refused when a quotation is not in the cited
  document or is on another page (`5dfa555`).
- **Deadline Watch**: a morning check that Hermes cron runs with no model, and a calendar export
  (`4318775`).
- **One switch per case for CourtListener lookups**, MCP search and cite lookup, and saved
  answers so a lookup is never sent twice (`8e7d1ad`, `72c57bd`).
- `/matter init` and `/matter demo`, skill registration and runnable grant commands (`d18914e`).
- A first run a newcomer can follow, and a practice case that shows the checks (#6, #7, #9).

### Fixed

- Search needs a CourtListener key and says so before sending; `--auth auto` with no key refuses
  before any request (`622884d`, `01bf1ae`).
- The citation check cannot be suppressed (#4).
- Search adapters load under Hermes's package name (#5).

## [0.4.0] (2026-11-05)

### Added

- **Native Hermes plugin** (`dbbc75d`): the citation guard under each reply, a deadline brief at
  the start of each session, `/matter`, and the case-folder tools.

## Before 0.4.0 (2026-08-23 to 2026-11-01)

The kit had no version field. Commit messages name v0.1 and v0.2; nothing names 0.3. The main
steps:

- **v0.1** (2026-08-23, `e0cb25a`): case store schema, the `matter.py` CLI, a stdio MCP server
  with no dependencies, the skill and a synthetic demo case.
- **v0.2** (2026-09-08, `140f888`, RFC 0001): local citation extraction with staged diligence and
  consent scaffolding, with no network.
- CourtListener search behind a grant a person activates at a terminal, and a Corpus search
  adapter (2026-09-09, `d38313d`, `864a3ce`).
- Counsel outreach shortlist with a send gate (RFC 0002, RFC 0003), PDF and Word text extraction
  with page and structure locators (RFC 0004, RFC 0005), matter capture and a custodian notice
  ledger (RFC 0006), 2026-09-09 to 2026-09-22.
- Brief check, which ties each cite, quote and fact in a draft to the case store; deadline
  updates with reasons; subcases; agent attribution (2026-10-23 to 2026-10-26).
- Court rules packs (2026-10-30), a local browser UI and a per-case amendment list (2026-10-31).
- Trigger deadlines that count Fed. R. Civ. P. 6(a) and 6(d) days, cite lookup against
  CourtListener, brief check on Word and PDF drafts, and the leak scanner (2026-11-01).

[0.7.0]: https://github.com/teakesdev/corpus-open/compare/1d5d29f...v0.7.0
[0.6.0]: https://github.com/teakesdev/corpus-open/commit/c83d285
[0.5.0]: https://github.com/teakesdev/corpus-open/commit/bb7d176
[0.4.0]: https://github.com/teakesdev/corpus-open/commit/dbbc75d

[0.7.1]: https://github.com/teakesdev/corpus-open/compare/v0.7.0...v0.7.1
