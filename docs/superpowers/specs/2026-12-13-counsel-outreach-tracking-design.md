# Counsel outreach tracking: design

**Date:** 2026-12-13 · **Author:** Claude (Opus 5.5), directed by ty · **Tier:** Large because it adds a subsystem across three surfaces, new tables, and the kit's first mailbox integration
**Builds on:** [RFC 0002](../../../rfcs/0002-counsel-outreach.md) (drafts, sha-gated approval, `nosend`) and [RFC 0003](../../../rfcs/0003-recipient-discovery.md) (sourced recipients, suppression). Synthetic examples only.

## 1. Problem and intent

Looking for a lawyer means weeks of emails, calls, voicemails, web forms and referral lines. `outreach` today vets recipients and records one simulated batch. Nothing records what actually happened, when to follow up, or what an office replied.

ty's intent (confirmed 2026-12-13): track every attempt and make the next one easy. matter-kit drafts and the person sends. Himalaya is the first mail integration, and others can follow. Replies are read from the person's mailbox and proposed as updates. Due follow-ups show in the morning check, the web UI and Hermes/MCP. The log exports a dated list of attempts for a motion to appoint counsel, since courts deciding those motions often weigh the movant's efforts to find a lawyer.

## 2. Decision

Add an **attempt log** to outreach, with a **mail adapter** that can save drafts and search mail but has no way to send.

- **Attempt log.** `outreach_attempts` is append-only. Each row has: recipient, channel (`email|phone|voicemail|web_form|portal|letter|in_person|referral_service`), date, outcome (`no_answer|left_message|awaiting_reply|declined|consult_offered|consult_scheduled|conflict_check|needs_info|referred_elsewhere|retained|opted_out`), an optional note, its source (`person|agent|mail_sent|mail_reply`), and who entered it. Rows are withdrawn, never deleted. A recipient's state (awaiting reply, follow-up due, no response, consult, declined, retained) is worked out from its attempts on each read. `declined` and `opted_out` call the existing `remember_suppression`.
- **Logging needs no source; drafting does.** Anyone may be logged, including an office found through a referral. Putting an address on a draft still requires RFC 0003's rule: an email or phone number published at the source URL, never guessed. A new `phone` column follows that rule.
- **Cadence** (per-case settings): a follow-up is due 7 days after a first contact with no reply, at most 1 follow-up, then the state becomes `no response`. A consultation gets a reminder the day before and the day of. Suppressed or retained recipients are never due.
- **Drafting.** Follow-up and phone or voicemail scripts are fixed templates, like `DRAFT_TEMPLATE`, behind the existing `refuse_if_unsafe` check.
- **Mail adapter** (`outreach_mail.py`): `save_draft`, `search`, `read`, and no send method.
  - `himalaya` runs with `--json` and an allow-list of exactly `message add --mailbox <drafts> --flag draft`, `envelope search` and `message read`. Any argv with `send`/`--send` is refused before exec. Himalaya keeps the credentials, and matter-kit never reads its config.
  - `eml` writes a `.eml` file for any mail app. The web UI also offers `mailto:`.
- **Reading mail** (`outreach mail check`) searches only for what this case contacted: Sent for `to <address> and after <draft date>`, and the inbox for `from <address> and after <first contact>` (exact addresses only since the code review of 2026-12: a domain search read strangers' mail).
  - A Sent match becomes a `mail_sent` attempt automatically.
  - A reply becomes a pending finding with an offline keyword guess at the outcome. A person confirms or dismisses it.
  - Message-ID hashes dedupe.
- **Consent.** `outreach mail on --account NAME` writes a human grant for provider `himalaya` in `.matter/consent.json`. There is no default, and agent grants are inert. Each call appends a hash-only line to `egress.jsonl`.
- **Agents vs. person.** Agents may list what is due, log an attempt the person reports (labelled agent-entered), prepare draft text and render the export. Saving to the mailbox, confirming findings and withdrawing are the person's, in the CLI or UI, as with the conduct and amendment lists.
- **Efforts export** (`outreach efforts --format md|csv [--declaration]`): date, office, method, outcome category, and how it is known (Sent folder, logged by you, reply in mailbox). It leaves out notes, reply text, an office's reasons, withdrawn rows, `nosend` simulations and unsent drafts. `--declaration` adds an unsigned 28 U.S.C. § 1746 shell.
- **Morning check.** `outreach_watch.summary` is read-only and offline. `watch.render` appends counts: follow-ups due, consultations today or tomorrow, replies to review, and a warning when the next deadline is within 21 days with no consultation offered. It shows names only if the case turns them on, since the message may go to a chat app.

**Contracts created:**

- tables `outreach_attempts` and `outreach_mail_items`
- column `outreach_recipients.phone`
- consent provider `himalaya`
- CLI `outreach add|log|due|thread|script|draft|mail on|off|check|review|efforts`
- MCP `matter.outreach_due|_log|_list|_efforts`
- web UI routes and a Hermes registration

No existing table or column changes meaning.

## 3. Options considered

- **Attempt log plus a mail adapter in outreach (recommended).** It reuses vetted recipients, suppression, safe drafting and consent.
- Fold attempts into the correspondence ledger (RFC 0006). Rejected: its notices pin one exhibit and allow no free-form body.
- An external sheet or CRM. Rejected: case data would leave the machine, with no link to deadlines or the export.
- `imaplib` with stored credentials. Rejected: matter-kit would hold mail passwords, and himalaya already handles auth and OAuth.

## 4. Failure modes

| What could go wrong | How a test catches it |
|---|---|
| matter-kit sends mail | A fake `himalaya` on `PATH` records argv, and `send`/`--send` is refused before exec. |
| A simulated batch or unsent draft counts as an attempt | The export has zero rows after `nosend` and after a draft with no Sent match. |
| The export leaks an office's view of the merits, or case facts | A sentinel in a note or reply never appears in md, csv or the declaration. |
| The check reads unrelated mail | The search uses only exact office addresses. |
| A misread reply changes a state | The state is unchanged after `check` until a person confirms. |
| Nagging a declined office, or too many follow-ups | `due` and `draft --follow-up` refuse suppressed recipients, and the cap holds. |
| The morning check goes online or writes | It runs on a read-only connection with no `himalaya` on `PATH`. |
| A double count or double draft | Message-ID hashes are unique, and a draft's idempotency key is recipient, kind, body sha and day. |
| Himalaya is missing or fails auth | A plain error, and nothing is written. |
| A guessed address on a draft | The RFC 0003 refusal is extended to `phone` and to follow-ups. |
| Real names in this public repo | `example.org` fixtures only, and `leak_scan` runs in the gate. |

## 5. Cut line

Out of scope:

- Sending, by any adapter.
- Filling in forms or portals.
- Scraping directories.
- Gmail API, Outlook and other adapters, beyond the interface.
- AI-written pitches.
- RFC 0007/0008 handoff.
- Applying reply guesses automatically.
- Referral fees.
- Drafting the appointment motion itself.

## 6. Tasks

1. **Attempt log core.** Schema, `log_attempt`, `withdraw`, derived state, `due()`. Files: `outreach_log.py`, `store.py` (additive). Test: `test_outreach_log.py`.
2. **CLI** `add|log|due|thread|script`. Files: `matter.py`. Test: `test_outreach_cli.py`.
3. **Mail adapter and drafting.** `eml` and `himalaya` drafts, follow-up template, consent provider, egress, `mail on|off`. Test: `test_outreach_mail.py` with a fake binary.
4. **Reading mail.** `mail check` and `review`. Test: `test_outreach_mail_check.py`.
5. **Efforts export.** Test: `test_outreach_efforts.py`.
6. **Morning check section.** Files: `outreach_watch.py` plus a small hook in `watch.render`. Test: `test_outreach_watch.py`.
7. **MCP and Hermes tools**, plus `SKILL.md`, `docs/reference.md` and `CHANGELOG.md`. Tests: the existing tool-list tests, extended.
8. **Web UI Outreach tab.** Tests: `test_webui_outreach.py`, `webui_js/`. Land it after draft PR #43, which rewrites the same web UI files, or rebase onto it.

Gate: `bash scripts/check.sh`.

## 7. Revision 2 (2026-12-25): Astra's code review

The founder assigned the code (`b681857..a126f4d`) to Astra (`gpt-6-astra`, read-only). The verdict was **REQUEST CHANGES**, recorded in [the review](../reviews/2026-12-25-counsel-outreach-code/ASTRA-REVIEW.md). All 15 findings were checked first: 13 reproduced on synthetic cases, 2 confirmed by reading. The founder approved fixing all 15. Each has a regression test in `tests/test_outreach_review_fixes.py` or `tests/webui_js/outreach.mjs`.

| Finding | Amendment |
| --- | --- |
| **P1** 1. Consent checked once per mail check | §2 Consent: the grant is checked before every himalaya call, and the hash-only line is written before the call runs, so failed calls are on record. |
| **P1** 2. Mail searched for offices never contacted | §2 Reading mail, as first written: Sent from the first draft or contact, the inbox from the first contact, each less a day for time zones. An office with neither is never searched for. |
| **P2** 3. Unexpected answers read as "no mail" | §2 Mail adapter: an answer outside himalaya v2.0.0's own schema is an error. |
| **P2** 4. Only 50 results read | §2 Reading mail: every page is read, up to 40 per search. A search cut off there is reported as incomplete. |
| **P2** 5. Two saves at once made two drafts | §4: a draft is claimed in the store before himalaya is called. When himalaya never says whether it saved, the claim stays until the person looks and passes `--retry`. |
| **P2** 6. The declaration contradicted the log | §2 Efforts export: results come from logged events. Only offices the person contacted are counted as contacted, a follow-up needs an entry on a later day, and any logged agreement replaces "no attorney has agreed" with a CHECK note. |
| **P2** 7. A withdrawn decline could stick | §2 Attempt log: a suppression this log caused is marked (`origin`) and lifts when no active entry supports it. One recorded another way stays. |
| **P2** 8. Sources: logging needed one, drafting did not | §2 "Logging needs no source; drafting does", as first written. A person's address needs the page that publishes it (`email_source_url`), and only `email` destinations are drafted to. |
| **P2** 9. No way to add an address later | New: `outreach edit`, a person's act, with the old value kept in `outreach_contact_changes`. The browser has the same form. Agents have no such tool. |
| **P2** 10. Reimport dropped hand-added offices | §3: `tracked` is a contact state RFC 0003 imports keep, along with who entered what. |
| **P2** 11. Batch replies shown as "not contacted" | §2: they give the office's state and next step until something is logged. They have no date, so they never come due, and they are not attempts. |
| **P2** 12. One bad reply stopped every check | §2 Reading mail: an unreadable reply is listed as unreadable with no guess. At most 2 MB of a message is read. |
| **P2** 13. A failed check left entries | §4: everything found is recorded in one transaction after all calls succeed. Only the egress lines remain after a failure. |
| **P3** 14. Safety refusals crashed | They are ordinary refusals with their reason. |
| **P3** 15. Stale advice after a settings change | The browser reloads the board after saving. |

Contracts added: tables `outreach_contact_changes`; columns `email_source_url` and `phone_source_url` on `outreach_recipients`, `origin` and `prior_status` on `outreach_suppression`; CLI `outreach edit` and `outreach email --retry`; web route `POST .../outreach/offices/<id>/contact`.

Found while amending: an HTML reply with many unclosed tags could stall the check for minutes, so the HTML handling now runs in one pass.

Known limits: how himalaya answers a page past the last one has not been seen live; an "out of bounds" or "out of range" error there is read as the end.

Revision 2 has not been re-reviewed.

## 8. Revision 3 (2026-12-30): two sets of fixes merged

A second, independent review of the same code was fixed on another branch while revision 2 was written. The two were merged with revision 2's names and storage. Where they differed, the choice was the one under which a signed declaration can't state what the log contradicts, and no mail is read beyond an office's exact address.

- Mail: matching is by the exact address on file, never by a firm's domain. Sent is also searched for an address a draft went to before it was corrected; the inbox is not. One message to several offices counts for each. A message with no readable date is left out with a warning, not dated today. A reply that can't be read is still proposed. A check still records nothing unless all its searches work.
- Review: a guessed decline or opt-out needs its outcome typed. Nothing is drafted to an office while its reply waits for review.
- State: the office's latest answer decides. A later email of yours doesn't undo it, a call and its voicemail are one try, and `--as-of` leaves later entries out.
- Declaration: "contacted or tried to contact", in attempts, not contacts. It is refused while a mailbox reply waits for review or for a future date. An office with a reply on record is never said not to have responded.
- Contact details: `outreach edit` also takes `--org`; `outreach_contact_changes.field` accepts `org`, and a table made before is rebuilt with its rows.
- Posture text that no message could carry is refused when it is saved.
