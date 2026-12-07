Verdict: REQUEST CHANGES

# Astra review: contract-auditor and invoice-auditor

## Scope and execution

Reviewed the pinned range `ae293a9..2e0de8e`, specifically head `2e0de8e4197d42b5b4c182b5116a313f71187f62`. All repository line references below are at that head unless explicitly described as external Hermes source. The live branch was `feat/contract-invoice-auditor`, with only the handoff commit above the review pin. A read-only git comparison confirmed that the reviewed working files match the pin. `v0.8.0` resolves to `ae293a938e801d4c2069720cf90ab0a33d03a259`.

This was a direct review by Astra, serving model `gpt-6-astra`, provider `openai-codex`, as reported by this session's runtime. No subagents or delegated reviewer sessions were used. The image-analysis tool was used solely to inspect the synthetic invoice PNG, not to delegate code review.

I did not start a server, connect to a local service or port, open any prohibited location, change implementation files, install anything, or execute a writing git command. This report is the only file I intentionally created. Python probes used `-I -B`, in-memory synthetic inputs, and, for the later harnesses, audit hooks rejecting disk writes and socket operations. Mocked I/O was used where necessary to exercise error handling and CSV serialization without creating files. No actual spreadsheet formula was executed.

### Verified evidence

- Ran 30 existing test methods from `tests/test_audit_skills.py`: all passed, with no skips. An AST-selected harness executed the original test bodies while avoiding the plugin test module's file-creating setup and the methods that create temporary files. This is a constrained test subset, not a normal full-module or full-gate run.
- Those tests included both real `pdftotext` fixture checks, the balanced contract, demo signals, numeric arithmetic, and several duplicate/rate checks. The executable resolved to `/opt/homebrew/bin/pdftotext`.
- Separately audited the reference invoice and rate card entirely in memory: 2 High, 0 Medium, 1 Low; reported line-level overbilling `810.00`; 9 ledger rows.
- Ran the four existing `TestVersionAgrees` test bodies in a read-only harness: all passed. Plugin, dashboard, and MCP version declarations agree on `0.8.0`.
- Checked both skills' linked-file inventories: no missing links or unlinked supporting files. Their descriptions are 656 and 655 characters, respectively, below the Hermes validator's 1,024-character limit.
- Inspected the synthetic PNG: the five rows, dates, and totals are legible and agree with the Markdown/reference extraction, including the planted duplicate and printed math error. The PDF text paths also passed the existing fixture tests.
- `git diff --check ae293a9..2e0de8e` passed.
- The Python interpreter used for my probes reported `3.11.15`. The existing Python-3.9 syntax-parse test passed; I did not independently run these probes under Python 3.9.
- Read the specifically permitted prior gate log. It records 2,533 tests in 105 files, one skip, both leak scans with zero findings, and `check: all passed`. It explicitly says no case patterns were configured. That is the author's prior execution evidence, not a gate I reran.
- Evidence correction: the handoff says 42 new tests. AST enumeration of the pinned test file finds 41 test methods. This does not invalidate the gate, but the handoff's count should not be repeated as verified.

Passing the demo and these existing tests does not resolve the counterexamples below.

## Ranked findings

### F01 — P1: Renewal deadlines are computed from the wrong term and can be too late

Locations: `skills/contract-auditor/scripts/scan_contract.py:265-283`, especially `:267`, `:275-280`; `skills/contract-auditor/SKILL.md:116-118`.

The scan takes the largest day count in renewal quotes, the first date in the first 3,000 characters, and the first month count after putting renewal quotes ahead of initial-term text. These values need not describe the same deadline. It also discards the distinction between business and calendar days.

Reproduced with an agreement effective September 1, 2026, an initial term of twenty-four (24) months, and successive twelve (12) month renewals with ninety (90) days' notice. The scan reports an initial term of 12 months, ending `2027-08-31`, with notice due `2027-06-02`. Using the explicitly stated initial term and the scanner's own end-of-term convention yields `2028-08-31` and `2028-06-02`.

A twelve-month agreement with sixty (60) business days' notice produces `2027-07-02`. Even excluding only weekends and no holidays, sixty business days before `2027-08-31` is `2027-06-08`: following the printed deadline can miss cancellation. A window of “no earlier than ninety (90) days and no later than thirty (30) days” is also incorrectly reduced to a 90-day deadline.

Required change: bind each date, term, and notice interval to explicit source evidence; distinguish initial and renewal terms and earliest/latest notice boundaries. Respect explicit expiration dates. Do not publish a business-day deadline without the necessary calendar rules, or any deadline whose operands are ambiguous. Require verification of these operands before copying a date into the final summary. Add regressions for these cases and month-end/leap-year conventions.

### F02 — P1: The headline overbilling total double-counts overlapping findings

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:581-589`; contributing flags at `:364-383`, `:460-468`, and `:505-510`; `skills/invoice-auditor/templates/audit-ledger.md:37-44`.

`summary()` sums every finding's `overbilled` value, even when several findings describe the same dollars. The skill then requires the model to show this summary as written and use its numbers in payment recommendations.

Reproduced with two identical lines, each quantity 1, unit price 120, printed amount 150, against a contract rate of 100. The audit sums two math errors of 30, two rate differences of 20, and the duplicate amount of 150: `250.00` overbilling. If one legitimate service at the contract rate is owed, the actual difference is `300 - 100 = 200.00`. The duplicate line's math and rate differences cannot be recovered a second time.

Another probe, two copies of a 200 invoice each containing the same 100 charge twice, reports `400.00` line-level overbilling: both within-invoice and cross-invoice duplicate findings contribute. The statement that a duplicate invoice “is not counted here” is misleading because its lines still contribute.

Required change: keep separate check findings, but compute any monetary aggregate from non-overlapping charge adjustments with explicit duplicate-group identity. Suppress the aggregate when unresolved duplicate hypotheses prevent a defensible calculation; distinguish suspected charges from confirmed overbilling. Add overlapping math/rate/duplicate and duplicate-file regressions.

### F03 — P1: “Nothing leaves this computer” is not a property of the installed skill workflow

Locations: `README.md:132` and `:172-175`; `plugin.yaml:26-30`; `skills/contract-auditor/SKILL.md:15-18,37-38`; `skills/invoice-auditor/SKILL.md:15-18,37-38`. Relevant unchanged paths: `hermes_plugin/__init__.py:223-238,253-265,759-761`; `hermes_plugin/guard.py:359-376`.

The scripts themselves contain no network client. The skills, however, neither require a verified local text/vision backend before reading documents nor isolate the audit from the plugin's existing automatic citation-lookup hook. Registering these skills does not change that hook.

An exact contract quotation containing a statutory citation is processed by `on_reply()` with the ordinary `lookup` setting. With a configured case and its default lookup consent, the existing statute adapter path can send the bare citation to Corpus without the optional search confirmation described by the contract skill. An in-memory execution of the actual hook methods, with the adapter boundary stubbed, confirmed `lookup=True` for a synthetic quoted citation. No lookup was actually made; a missing case folder blocks that particular adapter path. The failure scenario is an installed plugin with a configured case, not every installation.

Separately, using a hosted main model or hosted vision tool sends document content to that provider regardless of the Markdown instruction “No upload.” The new instructions contain no preflight establishing the claimed local-only configuration.

Required change: make local text processing, local vision when used, and disabled/local-only automatic egress explicit prerequisites before opening confidential papers. Provide an executable safe workflow or fail closed when those prerequisites cannot be established. Scope documentation to what the scripts guarantee versus what the configured Hermes session guarantees. Add a regression covering audit replies containing citations with lookup-enabled plugin settings. This preserves D1's offline requirement rather than weakening it.

### F04 — P2: Incompatible units, currencies, and vendors still produce monetary overcharges

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:482-510`; currency-less cross-invoice keys at `:445,461,471`; currency-less totals at `:580-586` and ledger fields at `:533-534`.

Mismatch warnings do not prevent subsequent numerical comparison. A probe billing one day at 800 against a 100/hour rate produces both `UNIT_MISMATCH` and a High `RATE_ABOVE_CONTRACT` for `700.00`, with advice to pay the contract rate. The script has no day-to-hour conversion supporting that amount. An invoice in EUR from a different vendor likewise produces an alleged 20 overcharge against a USD rate card for the original vendor.

Across invoices, a USD 100 charge and a EUR 100 charge with matching vendor/date/description are flagged as a duplicate charge and summed as `200.00 billed in total`. The ledger does not preserve a currency column.

Required change: stop monetary rate/cap comparison when currency, unit, or vendor identity is incompatible or unresolved. Require an explicit conversion/mapping before resuming. Keep cross-invoice monetary comparisons and totals separated by currency, include currency in the ledger, and report unknown currency rather than treating it as interchangeable. Test these mismatch and mixed-currency cases.

### F05 — P2: Monthly quantity caps are silently converted into per-invoice caps

Locations: `skills/invoice-auditor/templates/rate-card.schema.json:21`; `skills/invoice-auditor/SKILL.md:79-83`; `skills/invoice-auditor/scripts/audit_invoices.py:488-520`.

The schema explicitly maps “40 hours a month” to a “cap per invoice.” `used` is reset for each invoice and ignores service periods. This changes the contract, not merely its representation; the shipped fixture has precisely such a calendar-month cap.

Two November invoices for distinct 30-hour services produce no `QUANTITY_ABOVE_CAP` despite exceeding the 40-hour monthly cap. Conversely, one invoice containing 30 October hours and 30 November hours raises a High cap violation even though neither month exceeds 40. The reference acknowledges the latter false alarm, but the main skill does not load that reference during ordinary confirmation and treats faithful transcription as sufficient to retain a High finding.

Required change: preserve the cap's period/scope, aggregate matching quantities across invoices within that period, and handle missing or spanning service periods as not checkable. Alternatively, accept only explicit per-invoice caps and report monthly caps as unsupported; do not silently reinterpret them. Add split-month and multi-month tests.

### F06 — P2: Untrusted invoice text is exported as executable spreadsheet formulas

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:544-556,566-570`; `README.md:184-185`.

The ledger directly emits source-controlled vendor names, file labels, invoice numbers, descriptions, and notes through `csv.DictWriter`. CSV quoting does not force spreadsheet text semantics.

A clean synthetic invoice whose description is the harmless string `=1+1` produces an `OK` ledger row containing that string unchanged. Calling the actual `write_csv()` with an in-memory output handle also emits `=1+1` unchanged. Formula-capable spreadsheet applications can interpret such values on opening the advertised CSV. This violates the intended data-only boundary even though Python itself never evaluates the text.

Required change: serialize untrusted textual cells using a documented spreadsheet-safe strategy, covering formula prefixes and leading control/whitespace variants while preserving real numeric fields. Add tests for every untrusted text column. Do not equate ordinary CSV escaping with formula neutralization.

### F07 — P2: Numeric parsing silently changes ambiguous or malformed printed values

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:110-115,124-133`.

`money()` strips all commas without validating grouping; `quantity()` accepts an arbitrary numeric prefix and discards the rest. These behaviors contradict “anything else is an InputError, never a guess” and the extraction rule to copy printed numbers faithfully.

Observed results:

- `money("EUR 1.234,56", ...)` -> `Decimal("1.23456")`.
- `money("1,95", ...)` -> `Decimal("195")`.
- `quantity("1/2 hour", ...)` -> `Decimal("1")`.
- `quantity("1e3", ...)` -> `Decimal("1")`.
- `quantity("12O hrs", ...)` -> `Decimal("12")`.

These are successful parses, so the retry rule never gets a chance to correct them. Depending on the other printed fields, they either invent discrepancies or miss real ones.

Required change: define the supported number formats; validate grouping and the entire quantity token, allowing only recognized unit suffixes. Reject unsupported locale formats, fractions, exponent notation, and OCR artifacts rather than consuming a plausible prefix. Locale-aware parsing is also acceptable when the locale is explicit and tested.

### F08 — P2: Uncheckable line arithmetic is reported as clean, and a missing quantity becomes one

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:363-372,505-510,549-555,609-615`.

When a line has an amount but no quantity or unit price, `computed` is `None` and no `LINE_INCOMPLETE` finding is recorded. A complete-header invoice with a 100 amount and both factors null yields zero findings, an `OK` line with an empty computed amount, and a summary saying each line's quantity-times-price was checked. Null factors are legitimate schema inputs, not malformed JSON.

When an above-contract unit price is present but quantity is null, rate comparison invents quantity 1 for the monetary overcharge. A missing amount can also make subsequent subtotal checks compare against an incomplete line sum as though it were complete.

Required change: distinguish not checked from checked-and-OK, record missing calculation operands and incomplete aggregates, and do not report a line overcharge amount without its quantity. A rate-only difference can still be reported with the monetary impact unknown. Add null-operand and incomplete-line-sum regressions.

### F09 — P2: Lexical matches are promoted into confident, incorrect contract facts

Locations: `skills/contract-auditor/scripts/scan_contract.py:225-238,268,290-310,315-324`; reliance encouraged by `skills/contract-auditor/SKILL.md:71-73,84-100`.

The scanner is described as a map, but its emitted signals assert semantic facts that the regexes have not established. Reproduced examples with Vendor and Customer defined:

- “This Agreement does not automatically renew. Renewal requires a new signed agreement.” -> “The agreement renews automatically.”
- “Neither Vendor nor Customer shall have unlimited liability. Each party's aggregate liability is limited to $100,000.” -> “Uncapped: Vendor, Customer.” and the no-limit flag.
- “For claims against Vendor, Customer shall indemnify Vendor.” -> indemnitors `[Vendor, Customer]`, suppressing the one-sided signal. `who()` matches a preceding object, not just the subject.
- Vendor keeps its pre-existing tools while assigning all deliverables to Customer on payment, and Customer pays the fees -> “The work Customer pays for is owned by Vendor.” This is exactly the balanced ownership arrangement the checklist says should not be flagged.
- Defining a software platform as `(“Platform”)` adds Platform to the party list and makes an otherwise mutual named cap appear to protect only a subset of the purported parties.

Required change: emit candidate passages rather than affirmative renewal/uncapped/one-sided/IP conclusions unless polarity, actual contracting parties, subject, and property scope are established. Explicitly require the model to verify these distinctions against the surrounding clause and cross-references. Add the negative and balanced counterexamples above. A disclaimer does not make an incorrect assertion safe to treat as a code-derived fact.

### F10 — P2: The extraction naming rule overwrites invoices sharing a basename

Location: `skills/invoice-auditor/SKILL.md:69-70`.

Every extraction is named using the source filename without its extension. `INV-1.pdf` and `INV-1.png` therefore both become `invoice-audit/extracted/INV-1.json`. The second write replaces the first rather than preserving both inputs for duplicate detection. These could be two versions with different totals or payment instructions, not only harmless identical copies. Same-named sources from multiple named directories pose the same problem when collected into one output folder.

Required change: use a collision-safe identifier preserving the source-relative path and extension, or an explicit per-source mapping. Refuse to overwrite a different source's extraction. Reconcile the discovered input inventory with the extraction inventory before running the audit, and test PDF/photo and same-basename cases.

### F11 — P2: Invalid inputs escape the promised field-specific exit-2 recovery path

Locations: `skills/invoice-auditor/scripts/audit_invoices.py:200-207,240-267,640-649`; `skills/contract-auditor/scripts/scan_contract.py:118-124,393-398`.

The JSON schema is a model template, not an enforced parser boundary. In-memory calls through the real invoice `main()` with mocked JSON reads showed that `vendor_name: 123` raises `AttributeError`, and `notes: 123` raises `TypeError`, rather than returning 2. Invalid UTF-8 raises uncaught `UnicodeDecodeError`. Oversized or nonfinite numerical values can raise `decimal.InvalidOperation` during audit/formatting outside the `InputError` handler. Python's default JSON reader also accepts nonstandard nonfinite numeric constants.

A DOCX archive with malformed `word/document.xml`, constructed entirely in memory, produces uncaught `ElementTree.ParseError` through the actual contract `main()` rather than its documented read-error status.

Required change: validate field types, numeric finiteness and supported magnitude/precision, and unique rate keys before auditing; translate decode/XML/input errors into path-and-field diagnostics with status 2. Keep those validation failures inside the recoverable boundary. Distinguish output I/O failures from bad extraction so users are not told to keep changing faithful JSON. Add CLI-level negative-input regressions.

### F12 — P3: Document ingestion has no resource bounds

Locations: `skills/contract-auditor/scripts/scan_contract.py:114-124,134`; `skills/invoice-auditor/scripts/audit_invoices.py:200-203`.

The reader loads entire text/JSON files, reads and expands DOCX XML without checking its uncompressed size, and runs `pdftotext` without a timeout or output limit. A highly compressed `word/document.xml` or pathological PDF can consume unbounded local resources. No destructive or exhaustion probe was run; this finding follows directly from the unbounded operations.

Suggested change: impose documented input, uncompressed-XML, collection-size, extracted-output, and processing-time limits, returning an actionable error when exceeded. Add bounded synthetic tests rather than allocating a real bomb. `ZipFile.read()` does not extract archive paths, so this is not a claim of ZIP path traversal.

### F13 — P3: Missing-protection review has contradictory rules and no usable native-PDF/DOCX search step

Locations: `skills/contract-auditor/SKILL.md:46-49,55-67,102-106`; `skills/contract-auditor/templates/risk-summary.md:20-22`.

Every finding must quote exact words or be dropped, but a truly absent protection must be a finding. The separate missing-protections template implies an exception without stating it. Also, the skill tells the model to `search_files` on the original contract for alternate wording. For direct PDF/DOCX input, the scanner's extracted, line-numbered text is not saved or otherwise exposed as a searchable text file; byte-searching the original binary document is not the specified fallback.

Suggested change: explicitly exempt verified absence findings from exact-clause quotation, identify the search scope/evidence instead, and supply a deterministic way to search the same normalized text that produced the scan's line numbers. Preserve relevant surrounding text and identify truncated quotations; do not infer absence from a partial quote.

### F14 — P3: D5 is only implemented in the README, and external product claims lack repository evidence

Locations: `plugin.yaml:5-30`; `README.md:200-205`.

The marketplace description adds the audit skills but never mentions the Corpus Hermes formation plugin or Formation Autopilot. That leaves the marketplace half of D5 unimplemented. A literal check of the manifest finds none of `corpus-hermes`, `Formation Autopilot`, or `autopilot`.

The README does link both products, but this repository does not establish the external plugin's installation commands, nationwide availability, live all-in pricing, optional EIN service, or the free Autopilot checklist behavior. I did not contact those services. This is an evidence gap, not a finding that those claims are false.

Required D5 edit: feature the two requested products in the marketplace text as well. Before publishing the detailed capabilities, obtain founder/authoritative-product confirmation or narrow the copy to verified, attributed links. Do not add paid calls to the offline audit workflow to satisfy the marketing requirement.

### F15 — P3: The demo README points at files in the wrong folders

Location: `demo-audit/README.md:5-8`.

It says the contract Markdown is under `contracts/` and the invoice Markdown and PNG are under `invoices/`. The actual tree, confirmed by the existing fixture-folder test, has only the PDF in each of those directories; Markdown is under `source/`, and PNG is under `photos/`.

Exact edit: list `contracts/vendor-services-agreement_synthetic.pdf`, `invoices/INV-2026-1130_synthetic.pdf`, `photos/INV-2026-1130_synthetic.png`, and their actual `source/` Markdown paths. Keep the separated demo inputs so a normal demonstration does not ingest all representations as separate invoices.

## Answers to the handoff's points 1–7

### 1. Contract scanner correctness

The intended three-trap demo works on Markdown and PDF, and the supplied balanced example is clean. The implementation is a useful clause locator, not a dependable semantic or deadline engine as currently presented. F01 and F09 are consequential wrong-positive and wrong-negative examples, not demands for comprehensive contract-language coverage.

`add_months()` correctly clamps the day for the tested calendar operations: January 31, 2024 plus one month returns February 29, 2024; February 29, 2024 plus twelve months returns February 28, 2025. The problematic step is selecting the term and deadline rule, then universally subtracting a day and treating all day counts as calendar days. Ordinary word-only terms such as “twelve months,” “two years,” and “one year” produce no month count; that absence is preferable to inventing a confident date, but the skill needs an explicit unresolved-date path.

`CATEGORIES`, `EXPECTED`, and heading/sentence regexes are lexical heuristics. Matching a confidentiality or IP sentence does not establish that every expected protection within that category exists. `SPAN` limits punctuation crossings but does not parse subjects or ownership. `PARTY_DEF_RE` recognizes defined terms, not necessarily parties. Quotation strings are whitespace-normalized and truncated at 600 characters, with paragraph-level line spans. The existing quote test verifies substring provenance on the synthetic fixture, not complete legal context. Cross-references, exceptions, and unquoted adjacent sentences still need deliberate review.

Prompt-injection detection flags some obvious phrases; it is not exhaustive. All source text must remain untrusted regardless of whether `INJECTION_RE` matched. The script does not execute source text.

### 2. Invoice auditor correctness

Ordinary supported decimal amounts and half-up cent rounding behave correctly in the existing tests. The subtotal/total/balance checks independently compare printed values; they do not silently repair the source. Tax is modeled as `(subtotal - discount) × rate`, with a discrepancy flagged only beyond one cent. That tolerance is intentional and documented; mixed taxable/non-taxable lines, taxable shipping, and per-line tax rounding remain limitations, not supported tax calculations.

`rate()` uses the documented threshold: `"8.25"` becomes `0.0825`, while `"1"` remains `1` and `"1%"` becomes `0.01`. Extraction should preserve an explicit percent sign; a bare boundary value must not be silently assumed to mean one percent. F07 addresses the more general silent numeric corruption.

Within-invoice duplicates use description/date/quantity/price/amount. Cross-invoice charge duplicates use a much weaker vendor/description/date/amount key. Invoice-number comparison uses normalized strings; vendor matching removes punctuation and corporate suffixes; unit aliases normalize common spellings. These are candidates for investigation, not proof that a service was billed twice. Missing vendor names and non-ASCII-only normalized names can also collapse identity keys. Preserve identity uncertainty and avoid monetary conclusions when the match is unresolved.

Payment-detail changes are compared to the first observed invoice for that vendor, not necessarily the chronologically latest one. This can usefully flag inconsistency, but should not imply a verified historical change. `PRICE_CHANGED` similarly compares the first matching observed price and currently ignores unit/currency compatibility. F04 covers the necessary comparison boundaries.

F02, F04–F08, and F11 cover the material arithmetic, period, export, coverage, and validation defects. Printed row labels are also used as finding/ledger grouping keys; input validation should prevent repeated labels from ambiguously attaching findings to multiple physical rows. Duplicate rate keys currently overwrite earlier entries and should be rejected.

The invoice program writes by default even without `--out`: it creates an `invoice-audit/` directory beside the first input and overwrites its two named outputs. With `--out`, it writes those two files under the supplied directory. JSON `source_file` is a display/provenance label, not a path that the script opens or writes. It does not fetch remote paths embedded in JSON. Successful completion returns 0 regardless of findings; that documented exit-code convention is appropriate. F11 explains where status 2 is not upheld.

### 3. Skill instructions and small-model executability

The modular layout, clear triggers, ordered steps, on-demand schemas/checklists, explicit script commands, and “copy what is printed” rule are good fits for D1. The linked files exist. The external Hermes source inspected supports namespaced plugin skill loading and linked-file serving and routes skill content through preprocessing. I did not rerun Hermes doctor or the live loader because that would expand the review beyond the permitted read-only execution; the prior loader/substitution result remains author evidence.

The principal issues are reliance on unverified scan facts, extraction collisions, the malformed-input retry gap, and F13's missing-protection flow. The contract skill asks for redlines only for High/Medium findings even though D2 and the output table describe redlines per finding: explicitly cover actionable Low findings or explain when no wording change is proposed.

Invoice confirmation needs more than “the original prints the same number, therefore the finding stands.” Faithful extraction does not resolve legitimate repeated sessions, incompatible units, or period-scoped caps. Load the applicable false-alarm guidance before finalizing such findings, not only if the person asks why. Keep pending questions separate from confirmed adjustments.

There has still been no local Qwen-driven end-to-end run of either skill. My PNG inspection is not evidence that Qwen's extraction or tool orchestration works. A future smoke run must use a verified local vision-capable path or explicitly decline unsupported scans/photos; no local serving port was contacted in this review.

### 4. Offline behavior and safety claims

At the standalone-script level, the standard-library-only and no-network-client claims are supported by source inspection and the existing tests. The contract script's only subprocess is `pdftotext`, called without a shell. The invoice script invokes no subprocess. Neither evaluates text or commands from a document. DOCX is read from the fixed `word/document.xml` member, not extracted to arbitrary paths.

Those facts do not establish whole-session privacy or safe spreadsheet consumption: see F03 and F06. The offline tests inspect imports and subprocess call text; they do not test Hermes hooks, model/vision routing, CSV formulas, hostile inputs, or output containment.

The contract script writes only when `--out` is supplied, but that option accepts an arbitrary path. The skill itself additionally creates an adjacent Markdown transcription for scans/photos and then the risk summary, so “summary file only” is not an accurate description of the complete skill. The invoice skill's documented commands stay under `invoice-audit/`, but the CLI is not a sandbox: arbitrary `--out` paths and normal symlink-following behavior remain possible. Neither script derives output destinations from JSON `source_file`.

F11 covers odd encodings and malformed XML/numbers. F12 covers unbounded file sizes and compressed input. No actual bomb, hostile spreadsheet, private document, credential lookup, or outbound network probe was used.

### 5. Tests and Linux CI

The tests provide worthwhile regression coverage of the demos, basic decimal arithmetic, simple duplicates, rates, registration/file layout, and supported syntax. They do not cover the interaction cases driving this verdict: mixed term lengths, business-day windows, negation, subject/object confusion, background versus deliverable IP, overlapping overbilling, incompatible comparison dimensions, monthly aggregation, spreadsheet formulas, ambiguous numeric formats, incomplete arithmetic, or extraction collisions.

The one balanced contract does not substitute for adversarial examples of ordinary balanced language. The reference-rate test explicitly checks the “calendar month” phrase but never tests aggregation across invoices. A few assertions, such as exact demo finding counts or one file per demo folder, are intentionally fixture-specific; keep them, but do not treat them as general correctness evidence.

The workflow specifies Ubuntu with Python 3.10–3.12 and does not install Poppler. Both new PDF tests use `skipUnless(shutil.which("pdftotext"))`, so absent Poppler skips that coverage rather than failing CI. Installing Poppler in at least one intended CI job would ensure the advertised PDF path is exercised. I found no demonstrated Linux-specific failure in the reviewed code, but did not run a Linux matrix.

I did not execute `scripts/check.sh`: it creates a temporary log and runs the whole repository test set, which is incompatible with this review's tightly limited writes and no-service constraint. The prior full-gate log and my constrained test results are distinguished above.

### 6. Documentation and bookkeeping

The synthetic answer key matches the reference fixture execution. Correct the actual demo paths (F15), the offline guarantees (F03), numerical/coverage claims implicated by the correctness findings, and D5's missing marketplace promotion (F14). External formation product capabilities remain unverified here; do not interpret repository text as proof of live external behavior.

The versioning decision is appropriate for this unshipped change: add an `Unreleased` entry, do not rewrite the already-tagged 0.8.0 release notes, and leave coordinated version declarations at 0.8.0 until the next release bump. The base/tag relationship and the existing version-agreement checks support that approach. The hard frontmatter validator requires name, description, and a body, not a per-skill version. Omitting a skill version is not a blocker. Do not later market these new skills as present in the existing `v0.8.0` artifact; bump the release coherently when shipping them.

### 7. D1–D5 coverage and gaps

- D1: Modular skills, progressive loading, deterministic arithmetic, and standalone offline scripts exist. The complete offline/local-model workflow is not yet guaranteed or exercised; F03 is blocking.
- D2: All requested broad review areas, severity guidance, quotation/redline templates, and disclaimers are present. Reliable dates and party/IP/liability signals are not; missing-protection and Low-redline instructions need alignment. F01 and F09 are blocking.
- D3: Markdown and CSV outputs and the named families of checks exist. Rate-card matching is only a partial scope check: an unpriced item is flagged, but allowed expenses, conditional scope, approvals, and period caps are not fully represented. The financial totals, comparison boundaries, input handling, CSV safety, and “not checked” semantics need the corrections above.
- D4: Satisfied at the synthetic fixture level. The contract's three trap families and invoice's math mismatch/duplicate are present and reproduced by the scripts. This does not constitute a local-model end-to-end acceptance test.
- D5: README promotion is present; marketplace promotion of formation/Autopilot is missing. Detailed external product claims require separate confirmation, not new audit network calls.

## Merge readiness

Not ready to merge.

The blocking issues are not style preferences or a request to reopen D1–D5. These are reproducible cases in which the proposed workflow supplies a wrong actionable deadline, an inflated or dimensionally invalid payment amount, a clean result for unperformed checks, or a privacy/safety assurance the integration does not enforce.

Before approval:

1. Resolve F01–F11 with regression tests for the demonstrated counterexamples. Prefer an explicit unknown/not-checked result to an unsupported financial or legal conclusion.
2. Complete the marketplace half of D5 and reconcile the documentation with actual execution boundaries. Apply the small workflow/path corrections; add reasonable resource bounds or clearly document an accepted limitation.
3. Rerun the relevant full tests and gate outside this read-only review, with honest coverage of the PDF path.
4. Validate the revised skills on the synthetic text/PDF/photo workflow with the intended local model and verified local processing configuration, or explicitly narrow the supported workflow until that is done. Report actual extraction, tool use, and artifacts, not only the script fixture result.

No implementation changes were made during this review.
