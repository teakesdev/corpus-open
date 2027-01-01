**Verdict: REQUEST CHANGES. PR 44 is not ready to merge.**

Reviewed `b681857ed9e986a3bc4c0de5761bb6540708725d..a126f4df081f77963fa51526b3399bcd13f16b83` in `~/dev/.worktrees/matter-kit/outreach-tracking`. All code locations below refer to `a126f4d`, read directly from Git rather than the newer checkout HEAD.

The review was read-only. I modified no files, started no servers, called no local ports, accessed none of the prohibited paths, and ran Himalaya only with `--help` or `--version`.

**Findings, ranked**

1. **P1 — Mail checks do not enforce consent on every invocation.**  
   [outreach_mail.py:390](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:390). Design §2, “Consent.”

   `check()` authorizes search and read once before its loops. Subsequent searches and message reads never recheck revocation, expiry or budget. An in-memory probe with a one-call budget performed two searches; another revoked the grant during the first search and still reached the second. Egress logging also happens only after successful returns, leaving failed invocations unrecorded.

   **Required change:** authorize immediately before each adapter invocation and audit attempted egress even when the invocation fails.

2. **P1 — Mail selection includes uncontacted offices and uses the wrong starting date.**  
   [outreach_mail.py:365](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:365). Design §2, “Reading mail”; §4, unrelated-mail failure mode.

   `_offices()` selects every board office with an email address, including offices with no draft or contact attempt. It searches from the day before the office was added. A probe searched both mailboxes for an entirely uncontacted office. A contact logged as October 1 but added December 25 was searched only after December 24.

   This can read unrelated correspondence and automatically count unrelated Sent messages, while missing the actual historical outreach.

   **Required change:** derive eligibility and search dates from the case’s drafts and actual contacts, following the approved Sent/inbox distinction.

3. **P2 — Unexpected adapter JSON can silently become “no mail found.”**  
   [outreach_mail.py:202](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:202). Design §2, mail adapter; §4, adapter failures.

   Probes showed that a nonempty bare search list, `{}`, and an object with an unexpected key all return `[]`. Draft responses `null` and `[]` raise uncaught `AttributeError`; `{"sent":false}` succeeds with an empty message reference. These are neither validated success nor useful failure.

   **Required change:** validate response types and required fields, reject unsupported shapes explicitly, and establish fixtures from the supported Himalaya version’s actual contract. I did not establish that the installed version returns any particular incompatible shape.

4. **P2 — Searches never advance beyond the first 50 messages.**  
   [outreach_mail.py:213](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:213). Design §2, reading mail and recording attempts.

   Every search requests page size 50 without a page number or pagination loop. With an unchanged result ordering, matches outside that first page remain undiscovered on every check. Himalaya’s permitted help output confirms a `--page` option exists.

   **Required change:** paginate with per-call consent checks, or explicitly report an incomplete check rather than silently presenting partial results.

5. **P2 — Draft idempotency does not cover concurrent requests.**  
   [outreach_mail.py:273](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:273). Design §4, double-draft failure mode.

   The existing-key lookup precedes the external save, while the unique-key insert follows it. An in-memory interleaving produced two adapter saves, one recorded draft, and an `IntegrityError` for the other request.

   **Required change:** atomically claim or serialize the draft key before the external operation, with an explicit recovery strategy for uncertain external results.

6. **P2 — The efforts declaration makes statements contradicted by the log.**  
   [outreach_efforts.py:101](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_efforts.py:101), [outreach_log.py:588](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:588). Design §2, efforts export; D4.

   Reproduced cases:

   - One initial contact with `max_follow_ups=0` becomes “did not respond after a follow-up.”
   - A consultation offer becomes “has not yet given an answer.”
   - An active decline followed by an active `retained` entry produces “no attorney has agreed,” because suppression hides retention in the derived state.
   - An inbound-only entry is described as an attempt in which “I contacted” the office.

   **Required change:** derive declaration statements from the supporting events, distinguishing outbound efforts, received responses, actual follow-ups and any active retention evidence. The unsigned-draft notice does not correct false generated statements.

7. **P2 — Withdrawing multiple declines can leave permanent suppression.**  
   [outreach_log.py:567](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:567). Design §2, withdrawn attempts and derived state.

   Suppression preserves the earliest creation timestamp, but lifting compares it with the entry currently being withdrawn. Log two declines at different times, withdraw the older one, then the newer one: the probe ended with zero active attempts and state `declined`.

   **Required change:** track suppression provenance and recompute whether an active cause remains, while preserving independent legacy suppression. Add a regression test with distinct timestamps and both withdrawal orders.

8. **P2 — The approved distinction between logging and draft eligibility is not implemented.**  
   [outreach_log.py:405](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:405), [outreach_compose.py:124](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_compose.py:124). Design §2, “Logging needs no source; drafting does”; §4, guessed addresses.

   Logging a new office requires a source URL or discovery explanation. Conversely, a person-entered address with only `found_via` produces an addressed draft with no source URL. Composition checks only whether an email exists; a shortlisted RFC 0003 `directory` recipient with an email also produced a draft in a probe.

   **Required change:** allow source-less contact logging, and enforce the approved channel/provenance requirements when composing addressed messages. `entered-by-person` is attribution, not evidence that an address was published.

9. **P2 — There is no supported way to add contact details to an existing office.**  
   [outreach_log.py:426](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:426), [outreach_compose.py:125](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_compose.py:125). Design §2, person/agent workflow; §6, tasks 1, 7 and 8.

   Agents can create offices without addresses, and the error tells the person to add an address with `outreach add`. That command only inserts. Reusing the intake page is refused as a duplicate; omitting it creates a separate office instead of updating the existing history.

   **Required change:** provide a person-only contact-detail update operation, preserving the office ID, history and provenance.

10. **P2 — Reimporting a manually tracked office can remove it from the board.**  
    [outreach_log.py:75](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:75), interacting with [discovery.py:209](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/discovery.py:209). Design §2, compatibility with existing recipients; §6, task 1.

    The new `tracked` stage is absent from discovery’s preserved contact states. Reimporting the same intake page changed a manually tracked office to `candidate`, replaced its flags, and reduced the board from one office to zero when it had no attempts.

    **Required change:** preserve manually tracked records and their attribution/provenance during reimport; add an integration regression test.

11. **P2 — Existing consultation and conflict-check responses appear as “not contacted.”**  
    [outreach_log.py:592](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_log.py:592). Design §§1–2, existing outreach integration, state and reminders.

    Legacy `consultation`, `conflict_check` and `follow_up` recipients are included on the board, but their response states are ignored when there are no new attempt rows. Probes returned `not_contacted` and generated a first-inquiry email for each.

    **Required change:** represent genuine legacy responses in the derived state without counting `nosend` simulations as actual attempts.

12. **P2 — A malformed reply can repeatedly abort mail checking.**  
    [outreach_mail.py:341](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:341). Design §2, reading untrusted replies and proposing findings.

    A synthetic reply declaring `charset=invalid-charset` raises an uncaught `LookupError`. It is not recorded as handled, so subsequent checks encounter the same failure. The 1,500-character excerpt limit also applies only after the entire message is captured, parsed and decoded.

    **Required change:** handle malformed encodings explicitly and bound message processing. Report an unreadable reply without fabricating an outcome or repeatedly blocking the entire check.

13. **P2 — A failed mail check can leave committed attempts despite the failure contract.**  
    [outreach_mail.py:412](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:412), [outreach_mail.py:455](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_mail.py:455). Design §4, “Himalaya is missing or fails auth.”

    A probe returned one Sent message, then raised an authentication error on the inbox search. The check failed, but one attempt remained committed. The caller receives no partial-result summary.

    **Required change:** stage discoveries and commit case-record changes after a successful check, consistent with the approved “nothing is written” failure contract. Egress auditing should remain independent.

14. **P3 — Expected drafting refusals become tracebacks or HTTP 500 errors.**  
    [outreach_compose.py:65](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/outreach_compose.py:65), [webui.py:889](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/webui.py:889). Design §2, safe templates; §6, task 8.

    `refuse_if_unsafe` raises plain `ValueError`, while the new CLI and browser handlers catch `OutreachLogError`. A posture containing `see attached exhibit 4` reproduces this mismatch.

    **Required change:** translate the expected safety refusal into `OutreachLogError`, preserving its explanation.

15. **P3 — Saving cadence settings leaves stale advice on the page.**  
    [app.js:1616](~/dev/.worktrees/matter-kit/outreach-tracking/matterkit/webui_static/app.js:1616). Design §2, cadence; §6, task 8.

    The settings form displays a success toast without refreshing the board. An in-memory DOM probe changed the follow-up limit to zero; the old due advice and “Write a follow-up” button remained visible.

    **Required change:** refresh derived board/due state after a successful save, respecting the existing late-response protections.

**Answers to handoff points 1–12**

1. **No sending:** I found no reachable send operation through the implemented adapter call paths. Commands are fixed, subprocess execution uses argv rather than a shell, option-like account/mailbox values are refused, and queries/message IDs follow `--`. Probes rejected `send`, `save`, `sr`, `--send=true`, mixed-case `--SeNd` and an unexpected short option. This does not establish live interoperability; F3 covers response handling.

2. **Consent and egress:** Initial consent, inert agent grants and the controlling-TTY confirmation are present. Nothing in the reviewed normal paths invokes Himalaya before initial authorization. Successful audit records contain hashes and sizes rather than clear case text. Per-invocation enforcement and failed-call auditing need F1.

3. **Untrusted mail:** `EmailMessage` rejected a CRLF header-injection probe. Exact address/domain checks and pending human review are present. F2–F4 and F12–F13 remain. Same-day Sent linking is heuristic, as is choosing the most recently contacted office when several share a domain. Missing Message-ID falls back to a weaker mailbox/ID key. Global message deduplication also means one Sent message addressed to two tracked recipients records only the first office; that behavior needs an explicit multi-recipient contract.

4. **Person/agent boundary:** The new MCP/Hermes tools enforce agent attribution and expose no withdrawal, settings, mailbox-draft, mail-enable or reply-confirm operation. Extra supplied source/author fields cannot turn their log entries into person entries. Browser writes use server identity, and request JSON rejects author keys. These are cooperative controls, consistent with the existing trust model. F9 blocks the intended address-completion workflow.

5. **State and compatibility:** Basic cadence limits 0–3, consultation reminders, inbound reset and withdrawal within a no-answer run passed additional in-memory checks. Read paths operated with SQLite `query_only` enabled and made zero changes. Suppression, retention/export interaction and legacy integration require F6–F7 and F10–F11.

6. **Message contents:** Templates use posture and contact history rather than notes or evidence. Suppressed offices are refused; email follow-ups enforce the remaining count; voicemail requires a callback field and repeats it. Source/destination eligibility and error presentation need F8 and F14.

7. **Efforts export:** Notes, reply excerpts, reasons, separate contact fields, withdrawn attempts, unsent drafts and simulations are excluded by the collection path. CSV guards common formula prefixes. Statements and counts need F6. The execution clause matches the domestic §1746 form; it does not provide the distinct foreign-execution wording. [Official statutory text](https://uscode.house.gov/us/usc/t28/s1746/).

8. **Morning check:** The hook is read-only and offline, hides office names by default, and allows the 21-day warning to accompany other news rather than trigger a message alone. The `OperationalError` fallback preserves deadline reporting. Incorrect underlying legacy/retention state can still affect its conclusions.

9. **Browser:** All eight routes use the central policy. Author attribution, setting prevalidation, refusal of mail settings, text-only DOM construction, mailto prefix checking, duplicate-submit protection and late-response handling are present. An encoding probe kept injected `&cc=`/`&bcc=` text inside subject/body values. F14–F15 remain. The UI hides call scripts for all closed states, while the CLI permits them for nonsuppressed closed states.

10. **Tests:** There is substantial behavioral coverage, particularly the browser race and submission tests. Missing cases correspond to the findings: per-call consent, malformed schemas, pagination, concurrent drafts, distinct-time withdrawals, reimport integration, declaration predicates and malformed replies. I found no new obvious Python 3.10 syntax incompatibility, but did not run the Linux matrix. Fake-mail tests do not establish actual Himalaya response compatibility.

11. **Docs:** The five added tools and “Twenty tools” count agree. Command names and browser/terminal division generally match implementation. Claims about every-call auditing, safe failure, accurate state/export and lifting suppression need correction through the fixes above. The test module’s reference to authoritative JSON-schema shapes should be backed by retained contract evidence.

12. **Decisions and departures:** `call_back`, naming the command `email`, separate modules, the settings table, additive columns, the fifth `add` tool, board-carried threads, `log_hint=False`, browser prechecks and the DOM `id` property are reasonable. Lifting mistaken suppression is reasonable but broken in F7. Searching from office-add time and replacing published-source requirements with person entry do not satisfy the approved design. Requiring provenance merely to log an office also contradicts it.

**Validation and readiness**

At the pinned commit:

- All **19 committed JavaScript outreach tests passed** under Node **22.23.1**, loading Git-sourced application/test files entirely in memory. One additional DOM probe confirmed F15.
- All **3 committed mail guard tests passed** in memory.
- **17 additional cadence/watch cases passed.**
- All **24 changed Python files compiled in memory** under Python **3.14.7**.
- Separate synthetic probes reproduced the findings described above.

I did not rerun the full gate, disk-backed tests, server tests, live mailbox integration, live Hermes integration or a real mail-client handoff. Those were outside this review’s execution constraints. The author’s reported gate totals remain handoff evidence, not independently reproduced results.

**Not ready to merge.** Address the P1/P2 findings, add regression coverage, and run the full applicable gate at the resulting commit.

Reviewer: **Astra**. The runtime identifies this agent as **Codex, based on GPT-6**; no more specific serving-model identifier is exposed. **No subagents or delegated reviewers were used.**