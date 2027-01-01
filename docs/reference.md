# Corpus Open reference: the kit underneath

This is the full reference for the kit that the [Hermes plugin](../README.md) is built on:
every command, the browser screen, the MCP server, the plugin's settings and network calls, the
brief check, case law lookups, court rules and deadlines. Start with the
[README](../README.md) if you are new.

The plugin is built on **Matter Kit**, which works on its own from a terminal, in a browser, or
through any MCP client (Claude Desktop, Codex and others). The public project name is **Corpus
Open**. The code, CLI, and skill stay `matter-kit`. Live case files never belong in this
repository.

<p align="center">
  <img src="../assets/CorpusOpenLegalKit.png" alt="Corpus Open Legal Kit — open-source legal tools for humans and AI agents" width="100%">
</p>

Matter Kit turns a folder of case files into a *matter*: hashed, tamper-evident
source documents plus a structured store where every substantive assertion is
either traceable to a document/page/timecode or visibly flagged `UNSUPPORTED`.
It renders layered counsel packets (30-second / 3-minute / 15-minute diligence
views), tracks deadlines with confidence labels, and exposes everything to
Hermes, Claude Desktop, Codex, or any MCP client through a zero-dependency
stdio MCP server.

Nothing here files, sends, or contacts anyone. Sources are never modified.
This is legal-organization software, not a lawyer and not legal advice.

## Why

AI-drafted court filings without verifiable provenance are generating sanctions
at scale (1,500+ documented cases of fabricated citations by mid-2026), and
self-represented litigants are the fastest-growing segment of that problem.
Meanwhile, lawyers decline meritorious cases from self-represented people mostly
because evaluating them costs hours of unpaid diligence. Matter Kit attacks both:
work product that survives hostile scrutiny, and counsel packets built to be
evaluated in minutes.

## Quick start

```bash
python3 matter.py init ~/cases/my-case
python3 matter.py ingest ~/cases/my-case          # hash + register every file
python3 matter.py verify ~/cases/my-case          # re-hash; non-zero exit on any drift
matter_fact=$(python3 matter.py fact add ~/cases/my-case \
  --text "Property records show plaintiff owns both parcels" \
  --status DOCUMENTED-FACT --source "Evidence/EVIDENCE_INVENTORY.md@Tier 1 #6")
python3 matter.py packet ~/cases/my-case --layer 3min --out COUNSEL_PACKET.md
```

## Using the kit without a terminal

```bash
python3 matter.py ui ~/cases --operator "Your Name"   # a folder of case folders, or one case folder
```

This opens the kit in your browser. It runs only on your computer (`127.0.0.1`),
with nothing to install and nothing fetched from the internet. One person can
keep several people's cases in one folder: each subfolder holding a `.matter/` is
a case, and subcases show under their parent. In the browser you can:

- create a case;
- add files by dragging them in, or register files you copied into the folder;
- check that no file has changed;
- review a scheduling order and save stated dates, with a link back to each source page;
- see deadlines, with any that have passed shown first;
- add facts with dates, event names and a quote for each source, then open
  **Facts → Timeline** to check the cited passages and compare dates,
- keep the list of changes for the next amended pleading (the "Next amendment"
  tab): add a change with the facts and documents behind it, then approve it,
  mark it "in the draft", drop it or reopen it, with a note if you like. The
  overview says how many are still queued;
- keep the conduct log (the "Conduct log" tab): record what the other side did, each
  entry with the document, the place in it and the exact words that show it, mark where it
  stands, group it by rule, and download it as a table (see
  [Conduct log](#conduct-log-what-the-other-side-did-with-sources));
- keep a list of potential witnesses (the "Witnesses" tab), including people
  known only by description: what they saw or heard, leads for finding them,
  where the effort stands, and contact details that are shown only on request
  and never listed or exported; draft the initial-disclosure list from it;
- keep track of the lawyers' offices you contact (the "Finding a lawyer" tab): add an
  office, log each call, email or reply, see which offices need a follow-up or a call-back,
  read the next email, call script or voicemail, open that email in your own mail program,
  confirm or dismiss replies the mail check found, and download the list of efforts (see
  [Finding a lawyer](#finding-a-lawyer-outreach-log));
- run brief check on Markdown, text, Word (`.docx`) or PDF drafts. Word reports
  identify paragraphs. PDF reports identify pages and lines and require Poppler.
- turn case law lookups on or off for a case, and save your free CourtListener
  key (the "Case law lookups" tab; see below);
- read, copy or save the counsel packet.

Under **Review an order**, choose a registered document or drop a PDF, Markdown, or plain text
file into Filings. PDF review uses the local Poppler tools `pdfinfo`, `pdftotext`, and
`pdftoppm`. Text files can mark pages with a form feed or `<!-- PAGEBREAK -->`.
Read the page, choose or transcribe a calendar date, and record who must act and what the
order asks them to do. Check the confirmation box and save each date individually. For a
scanned PDF, read the displayed page image. Relative instructions stay on the page until
the event and rule can be checked. For service, find the date and method. The order page
explains how to request a dry run of a matching federal civil deadline trigger in Hermes. Saving creates an ordinary unverified deadline and
records the operator and source. Open its page link under **Deadlines** to review the same
registered version later. Other deadline additions and updates are available in the CLI. In the browser page, Word and PDF drafts still need a `.txt` copy before
brief check can read them; the command line reads `.docx` and `.pdf` drafts
directly (see "Word and PDF drafts" below).

Your name is recorded as the author of everything you add (`human:Your Name`).
The page can't choose a different author. The link the command prints carries a
one-time key: other websites open in the same browser can't use the kit, and the
server answers only to `127.0.0.1` and `localhost`. The UI is a WSGI app built
with the seams a private server shared with a lawyer would need: the server, not
the page, says who is acting on each request; one policy check runs on every
route and also decides which cases a person sees at all; and the allowed
addresses are settings. That server still needs sign-in, TLS and real per-case
access rules, and none of that is built yet: see
[the design](superpowers/specs/2026-10-31-local-frontend-design.md).

## Case law lookups (CourtListener)

Your AI agent can search case law and check that the cases your draft cites
are real, using [CourtListener](https://www.courtlistener.com/), a free case
law site run by the nonprofit Free Law Project. Both are on for every case
once a key is saved, and a person can turn them off for a case. Search words
can describe your facts, so every search is logged (hash only) in the case.

**In the browser** (`matter.py ui`): open the case and click **Case law
lookups**. Paste your free CourtListener key there. To get one, sign up at
CourtListener, then copy the key from
[your API page](https://www.courtlistener.com/profile/api/). Both search and
checking citations need the key: CourtListener refuses searches without one,
and Matter Kit sends nothing to CourtListener without it.
Searches and citations saved in the case still answer without a key.

**In a terminal**, the same:

```bash
python3 matter.py courtlistener key [--forget]           # save, replace or remove the key (not shown as you paste it)
python3 matter.py courtlistener status ~/cases/my-case   # what is on, today's use, whether a key is saved
python3 matter.py courtlistener off ~/cases/my-case      # search and case cite checks off for this case; off stays off
python3 matter.py consent decline ~/cases/my-case --scope search   # search alone off (you use another source)
python3 matter.py courtlistener on ~/cases/my-case       # both back on after an off: asks you to type yes
```

`matter.py init`, run by a person at a terminal, asks for the key if this
computer has none.

- **What is sent:** case citations such as `550 U.S. 544`, and the search
  words your agent chooses, which can describe your facts. Your documents and
  drafts are never sent. Every request is logged (hash only) in the case's
  `.matter/egress.jsonl`.
- **Who may use it:** search and cite checks are on for any AI agent or command
  working on the case. Only a person can turn them off, or back on after a
  person turned them off: the browser button, or typing `yes` at the terminal.
  No MCP tool can do either. A case whose lookups were turned off with a Matter
  Kit from before search was on by default keeps search off too.
- **Limits:** 500 searches and 100 citation checks a day per case. CourtListener's
  free account allows about 125 citation lookups a day and throttles past its own
  limits; a throttled lookup stops and says so.
- **Saved in the case:** every answer CourtListener gives is kept in the case's
  `.matter/caselaw/`. Asking the same search again, or checking a cite that was
  checked before, reads the saved answer: nothing is sent, nothing counts against
  the daily limit, and it works even with lookups off. Only new cites in a draft
  are sent. Add `--fresh` (or `fresh: true` over MCP) to ask CourtListener again.
- **The key** is saved in your settings folder (`~/.config/matter-kit/`, readable
  only by your user account), never in a case folder, so sharing a case with a
  lawyer doesn't share your key. `COURTLISTENER_TOKEN`, if set, is used instead.

### Searching docket entries (RECAP)

`search` looks at opinions by default. Add `--dockets` to search the docket entries
courts filed instead (orders, motions, notices), from CourtListener's RECAP index,
for example every order mentioning "qualified immunity" in two districts:

```bash
python3 matter.py search ~/cases/my-case "qualified immunity" --dockets --court mssd,msnd --limit 10
python3 matter.py search ~/cases/my-case "qualified immunity" --court mssd,msnd   # opinions from the same courts
```

- **One result per docket entry**, and `--limit` counts entries. Each shows the case
  name, court, docket number, entry number, filing date, description, the text that
  matched when CourtListener holds the filing, and a link to the document (or, if it
  has none, to the docket). When more entries on the same docket match, it says so.
  A docket that matches without any entry text comes back as one result for the docket.
- **A docket entry is not an opinion.** Every result is labelled as one and is never
  source-checked. `--record-resolved` is refused with `--dockets`, because a docket
  entry is not an authority.
- **RECAP holds only part of what courts filed.** It has what someone uploaded to it,
  so no hits does not mean an entry was never filed; the court's own docket (PACER)
  is the record.
- **It needs your CourtListener key**, because CourtListener refuses RECAP searches
  without one: with no key, or with `--auth anonymous`, nothing is sent. Everything
  else is as for opinion search: the same on/off switch, the same hash-only log in
  `.matter/egress.jsonl`, the same wait and one retry.
- **`--court`** takes CourtListener court ids separated by commas or spaces (`mssd`,
  `txctapp13A`; 2 to 20 letters, digits, `_` or `-`, capitals kept). It narrows opinion
  search too. An id with other characters is refused before anything is sent. A
  misspelled id mixed in with good ones is silently ignored by CourtListener, and an
  id it does not know, alone, finds nothing, so check the spelling when results look
  too few.
- **Saved answers** record the kind of search and its courts, so a saved docket answer
  is never given for an opinion search or the reverse, and `research list` says which
  was which. Answers saved before this option still answer plain opinion searches.

Over MCP, `matter.search` takes `dockets` (true or false) and `courts` (a list of ids).
Vaquill, a second and paid source, is in [its own section](#searching-vaquill-paid-off-until-you-turn-it-on).

### Searching Vaquill (paid, off until you turn it on)

[Vaquill](https://www.vaquill.ai) is a paid case law search with its own index of US
opinions, a citator flag on each hit and the matching passage. It is a second source beside
CourtListener, and unlike CourtListener it costs money, so it is the most guarded lookup in
the kit: **no case has it on by default, nothing an agent does can turn it on or run it, and it
is not offered over MCP.** Legal data by Vaquill AI (https://www.vaquill.ai).

**Cost.** A search costs 4 credits ($0.04) from your Vaquill account, and a page with no hits
is charged too. Use that is not commercial (a person handling their own case, say) can be free:
Vaquill grants credit to non-commercial users on request, by email to contact@vaquill.ai <!-- leak-scan: allow -->.
That credit is at Vaquill's discretion and it may withdraw it (its terms, section 21.5), so check
your balance on your Vaquill account. The terms were last updated 2026-12-04.

**Set up, once:**

1. Create an account at https://www.vaquill.ai and, if your use is non-commercial, email
   contact@vaquill.ai <!-- leak-scan: allow --> to ask for credit.
2. Save your key. It starts with `vq_key_`, is not shown as you paste it, and is kept in your settings
   folder (`~/.config/matter-kit/vaquill-key`, readable only by you), never in a case folder.
   `VAQUILL_API_KEY`, if set, is used instead:

   ```bash
   python3 matter.py vaquill key [--forget]
   python3 matter.py vaquill status [~/cases/my-case]   # is a key set and from where (never the key); with a case, is Vaquill on and today's use
   ```

3. Turn it on for the case. It prints what is sent and what it costs, then asks you to type
   `ACTIVATE`. The grant is yours alone (name anyone else with `--caller`) and allows 25 requests a
   day for the case:

   ```bash
   python3 matter.py consent activate ~/cases/my-case --scope vaquill
   python3 matter.py consent decline ~/cases/my-case --scope vaquill   # off again, and it stays off
   ```

4. Try one harmless search, then look at the charge it reports:

   ```bash
   python3 matter.py search ~/cases/my-case "qualified immunity" --provider vaquill --limit 5
   python3 matter.py search ~/cases/my-case "qualified immunity" --provider vaquill --court US_FED_CA5 \
       --state MS --date-from 2000-01-01 --date-to 2010-12-31 --limit 20
   ```

**What leaves the computer:** the search words, and the court ids, state and dates you give, to
`api.vaquill.ai`, with your key. The words can describe your facts. The kit refuses, before
anything is sent or charged, words shaped like a Social Security number, an email address or a
phone number. Your documents and drafts never go. Every request is logged (hash only) in the
case's `.matter/egress.jsonl`; Vaquill's terms say it keeps none of the query text.

**What it shows:** each hit with its citation, case name, court, date, publication status, a link,
and the matching passage; a red or yellow citator flag with Vaquill's label (a green one is not
shown); the credits charged, also when nothing matched; and the credit line "Legal data by Vaquill
AI". A result is a lookup, never source-checked, and `--record-resolved` is refused with it.

- **Only what Vaquill accepts is sent.** The kit refuses these itself, so they cost nothing:
  more than 50 words or 1,000 characters, more than 3 quoted phrases, an unclosed or empty quote,
  uppercase `OR` or `NOT`, a word starting with `-`, `*`, and `NEAR/n`, `w/n`, `/p` or `/s`.
- **One page, `--limit` 1 to 100.** There is no paging.
- **`--court` takes Vaquill court ids** (`US_FED_CA5`: `US_`, then capitals, digits and
  underscores), separated by commas or spaces. CourtListener's ids (`mssd`) are another list and are
  not translated; Vaquill lists its ids at its `/api/v1/us/courts` endpoint. `--state` is two letters;
  `--date-from` and `--date-to` are `YYYY-MM-DD`.
- **`--auth anonymous` and `--dockets` are refused.** Vaquill holds opinions, not docket entries.
- **One request, never retried.** A search is never retried, because a retry could charge a second time, so a timeout, a 503 or any other failure
  ends with `no answer:` and a sentence saying whether Vaquill charged: a 422 and a 502 are not
  charged, a 500 and a 503 are refunded, and a 504 or a timeout is unknown (check your Vaquill
  account before asking again). A 401, 402, 403 and 429 say what to fix, and a 429 gives Vaquill's
  Retry-After. Your key is never in any message.
- **Saved answers.** A Vaquill answer is kept in the case like CourtListener's, with the credits
  charged, so the same search again costs nothing, even with Vaquill off or no key (`--fresh` asks
  again and is charged). A saved Vaquill answer is never given for a CourtListener search, or the
  reverse, and `research list` says which provider each search used. The terms let you keep results
  for your own work, not hand them on as a dataset or API or build a competing product.
- **A failed CourtListener search never calls Vaquill.** When one gets no answer and Vaquill is
  on for you with a key set, it prints the exact `--provider vaquill` command to run if you want
  to; running it is your call.
- **Agents.** Vaquill is not over MCP: no MCP tool and no Hermes tool searches it, and an agent is not
  named in the grant unless you add it with `--caller`.

### Case law research log

Case law is rarely all in one place: you also look in Google Scholar, on a court's
own website, at a law library. The research log keeps what you tried and what came
of it, the cases you want to look at again, and where else to look when a search
comes up short. It lives in the case, in `.matter/caselaw/research.jsonl`, and
sends nothing anywhere. The searches the kit itself sends to CourtListener are
already saved, and `research list` shows them beside the ones you log by hand.

```bash
# 1. A search you did anywhere, and what came of it (found, nothing, blocked, not-online, paywalled, error).
#    After a miss, with --jurisdiction (a state code, DC, or US for the federal courts), it says where else to look.
python3 matter.py research log ~/cases/my-case --source "google scholar" --query "inherent authority docket" \
  --outcome nothing --jurisdiction OH --years 1995-2000
python3 matter.py research list ~/cases/my-case [--outcome blocked] [--jurisdiction OH]

# 2. A case that may matter later: a reason is required, a date to look again is optional.
python3 matter.py research save ~/cases/my-case "Smith v. Jones, docket control" \
  --why "Treats a missed scheduling order as waiver; check whether still followed" --revisit 2026-12-01
python3 matter.py research due ~/cases/my-case         # leads whose date has come, and the ones with none
python3 matter.py research set ~/cases/my-case rl_1a2b3c4d --status revisited --note "still good"

# 3. Where else to look, for a court and year. No case folder needed.
python3 matter.py research where OH --level appellate --year 1998
python3 matter.py research where US --level federal-district --court Maryland
```

`research leads` lists saved cases (`--status all` to include ones marked
revisited, dropped or used), and `research list`, `leads`, `due` and `where` take
`--json`. A saved case is a note to yourself: it is not checked and is not good
law, so read the opinion before relying on it.

The "where else to look" data is a survey taken on **2026-11-07** of what each
state's courts, CourtListener, Google Scholar, Harvard's Caselaw Access Project
and GovInfo publish for free. It records public metadata only (which website, from
what year, whether it has full-text search, and whether the survey's own check
could open the page); it logged in nowhere and needed no CourtListener key.
Court websites change: every answer says when it was checked,
and "blocked" means only that the survey's automated check was refused, so the
page may still open in your browser. The data is `matterkit/data/caselaw_coverage.json`
(schema 2, public: other projects read the same file, among them the case-law map on corpuslaw.us);
`scripts/build_caselaw_coverage.py` rebuilds it from a newer survey. For CourtListener it carries
the years, the opinion count and the newest opinion's date, counted from CourtListener's public bulk
files (Public Domain Mark, no key): `scripts/cl_bulk_years.py <snapshot>` streams two of them, saves
nothing, and writes the per-court summary that `build_caselaw_coverage.py --cl-years` folds in. A
mistyped early date in the files (a Minnesota opinion dated 1665) is corrected, and only when it falls
before both the court's own start and the Caselaw Access Project's earliest year for the state: it is
raised to the project's year. A real predecessor court's history (Kentucky's 1881) is kept.

## Capturing a web page

```bash
python3 matter.py capture ~/cases/my-case --url https://example.org/press/release \
  --out Media/captures/2026-09-18_example.org/page.html   # --out is matter-relative, never cwd
python3 matter.py capture list ~/cases/my-case            # the provenance table, as Markdown
```

`capture` writes the fetched bytes, registers them through `ingest` with
`source_url` and `kind=media|research`, and records
`url · retrieved_at · sha256 · rel_path` in the `captures` table. It refuses to
overwrite, refuses redirects (the recorded URL is the URL that served the
bytes), and refuses URLs carrying credentials. A page whose bytes are already in
the store records the retrieval without writing a duplicate file. Derived text
goes to `.matter/out/captures/<sha256>.txt` — never beside the source, never
ingested. Network: one GET to the URL the operator named, logged hash-only to
`.matter/egress.jsonl`. Unlike `search` it takes no consent grant — the URL on
the command line is the instruction, and nothing else leaves. Then `verify` from
a foreign cwd, as after any write.

## Custodian correspondence

Create a notice for a custodian party, then generate a packet for human review:

```bash
custodian=$(python3 matter.py party add ~/cases/my-case \
  --name "Example Records Office" --role agency --capacity custodian)
python3 matter.py ingest ~/cases/my-case ~/cases/my-case/Correspondence/esi-schedule.txt
notice=$(python3 matter.py correspondence add ~/cases/my-case --kind hold \
  --addressee "$custodian" --address "100 Example Street, Example City" \
  --exhibit Correspondence/esi-schedule.txt --confirm-due 2026-10-01)
# Add --assertion a_ID (repeatable) to select assertion rows for this addressee.
python3 matter.py correspondence export ~/cases/my-case "$notice"
python3 matter.py correspondence list ~/cases/my-case
```

Kinds: `hold|mpra|foia|touhy|letter|other`. The export contains `packet.md`, an
exact Exhibit A copy, and `approval.json` under `.matter/out/correspondence/`.
Letter bodies include only selected `DOCUMENTED FACT` and `UNKNOWN` assertions;
HYPOTHESIS rows are omitted even when explicitly selected. Exhibits themselves
require human review. Missing or changed sources block generation.

After reviewing the exact bundle, a human records signing with the printed
manifest hash. Sending happens outside the kit. An ingested receipt is required
to record mailing:

```bash
python3 matter.py correspondence status ~/cases/my-case "$notice" signed \
  --issuer "Human Name" --sha REVIEWED_MANIFEST_SHA256
# The human sends, saves their receipt in the matter, then registers it:
python3 matter.py ingest ~/cases/my-case ~/cases/my-case/Correspondence/mailing-receipt.pdf
python3 matter.py correspondence status ~/cases/my-case "$notice" mailed \
  --issuer "Human Name" --sha REVIEWED_MANIFEST_SHA256 \
  --receipt Correspondence/mailing-receipt.pdf
```

Delivery confirmation (`receipt-hashed`) and response states (`answered|refused`)
also require ingested evidence via `--receipt`. All transports remain `nosend`.
The issuer is an operator attestation, not identity authentication. Confirmation
dates create linked deadlines marked `working-estimate`; mailing does not make
them verified legal deadlines. See [RFC 0006](../rfcs/0006-correspondence-ledger.md)
for the lifecycle and approval contract. This ledger is separate from counsel
outreach.

## Finding a lawyer (outreach log)

Keep track of every attempt to find a lawyer, see what to do next, and get the list a court asks
for in a motion to appoint counsel. matter-kit drafts; you send. It never sends an email itself.

```bash
python3 matter.py outreach posture ~/cases/my-case --court "U.S. District Court for the District of Example" \
  --role "a self-represented plaintiff" --issue "a home-repair contract dispute" --sender-name "Sam Example"
python3 matter.py outreach add ~/cases/my-case --name "Avery Example" --org "Example Law" \
  --email avery@example.org --source-url https://example.org/attorneys/avery
python3 matter.py outreach edit ~/cases/my-case OFFICE_ID --phone "555 010 0100"
python3 matter.py outreach log ~/cases/my-case OFFICE_ID --channel phone --outcome left_message
python3 matter.py outreach due ~/cases/my-case
python3 matter.py outreach board ~/cases/my-case
python3 matter.py outreach script ~/cases/my-case OFFICE_ID --kind call
python3 matter.py outreach efforts ~/cases/my-case --declaration --out efforts.md
```

- **Offices.** `add` needs only a name. Say where you found the office when you can
  (`--source-url`, a page about them, or `--found-via`, for example "the bar referral line"). Only a
  person can enter an email address or phone number, with `add` or later with
  `edit OFFICE_ID --email/--phone/--org ... --source-url ...`, which works on the same office and keeps
  its history, the old value, who changed it and when (`--clear email`, or `""`, removes one).
  An email is drafted only to an address with the page that publishes it on file, and never to a
  directory or to an office listed as taking inquiries through a form or portal. Offices on the
  RFC 0002/0003 shortlist show on the board too, with any reply recorded there. A name already there
  with the same organization, the same source or nothing to tell the two apart is refused, with the id
  of the office to log to instead; so is an organization that would make an office such a duplicate.
- **Attempts.** `log` records one contact: the channel (email, phone, voicemail, web form,
  portal, letter, in person, referral service), the outcome, the date (`--on`, default today),
  `--inbound` when they reached you, and `--due` for a consultation date or a promised call-back.
  Entries are never edited or deleted. `withdraw ATTEMPT_ID --reason "..."` withdraws a mistake,
  keeps the row, lifts a decline once no active entry says so any more, and then puts the office back
  at the stage it had.
- **Where each office stands** is worked out from its attempts every time: not contacted,
  waiting, your move, consultation scheduled, conflict check, no response, referred elsewhere,
  declined, asked not to be contacted, or retained. The office's latest answer decides: an email you
  send afterwards keeps it, moves the next reminder and never cancels a consultation reminder. A
  lawyer who agrees after declining counts as retained. "Waiting" and "no response" are only for
  offices that have never answered. While a reply the mail check found waits for your review, reviewing
  it is what is due, not a follow-up. A follow-up is a try on a later day; a call and the voicemail
  left the same day are one. After a first contact with no answer a
  follow-up is due in 7 days, and after one follow-up with no answer the office counts as no
  response (`set follow_up_days 10`, `set max_follow_ups 2`). Consultations come up the day
  before, the day of, and afterwards until you log how it went. An office that declines or asks
  not to be contacted gets no more drafts.
- **What to send.** `script --kind email|call|voicemail` writes the next message from the case
  posture (which refuses exhibit references and evidence wording when you save it), never from your
  evidence or your story: a first inquiry about availability and a
  conflict check, or a follow-up that names your first contact. `email OFFICE_ID` puts the next
  email in your drafts: an `.eml` file under `.matter/outreach/drafts/` by default, which you open
  in your mail program and send yourself. While a reply from an office waits for your review, no
  email is written to that office. A message that trips the safety check (evidence, exhibits, marketing) is
  refused, and the refusal names the `posture` field to change.
- **Your mailbox (himalaya).** You need [himalaya](https://github.com/pimalaya/himalaya) version 2
  (`himalaya --version`; version 1 has other commands, and version 3 reads searches differently, so
  matter-kit refuses its answers). With it set up for your account, `mail on` (typed `yes` at a terminal) lets `email` save straight to your Drafts folder
  and lets `mail check` find the emails you sent your offices and their replies. The check
  searches only for offices you contacted or saved a draft for, and only for the exact address on file,
  so a reply from a paralegal's or any other address is not found: log it yourself. It looks in Sent
  from the day before the first draft or contact (also for an address a draft went to before you
  corrected it), and in the inbox from the day before the first contact. It logs the emails you sent (or
  links one you already logged within three days) and turns each reply into a proposal with a suggested
  outcome. An email you sent after an office answered is logged too, and their answer still stands. One
  email to several offices counts for each; one where the office is only in Cc is found only when
  another office you contacted is in To and himalaya reports the Cc line, which version 2 does not. A
  message with no readable date is left out with a note. A reply that can't be read is still proposed,
  with a note to open it in your mail program. A reply
  changes nothing until you confirm it with `review ITEM_ID --confirm` (or `--dismiss`). When the
  suggestion is `declined` or `opted_out`, which closes the office, confirm it with `--outcome`.
  matter-kit runs only three himalaya commands (`message add` into Drafts, `envelope search`,
  `message read`) and refuses anything else, including any send. Your permission is checked before
  every call, and each call is recorded by size and hash in `.matter/egress.jsonl` before it runs. A
  check that fails or is stopped part way logs nothing else, and one with more messages than it can
  read says it is incomplete. If himalaya never says whether it saved a draft, `email` refuses to save
  it again until you have looked in your Drafts folder and add `--retry`. `mail off` stops it, even
  during a check; `mail status` says what is on.
- **The morning check.** Deadline Watch adds a "Lawyer outreach" section when a follow-up,
  call-back or consultation is due, or replies wait for review. It gives counts unless you turn
  on names (`set watch_names on`), because the message may go to a chat app. When the next
  deadline is three weeks off or less and no lawyer has ever offered a consultation, a message that
  goes out anyway says so too.
- **Efforts to obtain counsel.** `efforts` writes every attempt as a dated list: date, office,
  method, outcome, and how it is known (found in your Sent folder, a reply in your mailbox, logged
  by you, or logged by an assistant, "at your direction" when the entry names who directed it), as
  Markdown or `--format csv`. `--out FILE` never replaces a file unless you add `--force`. Only contacts you made count as attempts. Replies are listed
  separately (in the CSV their method ends "from them"), and an office that only contacted you is not
  counted as one you contacted. Each result comes from that office's own entries, up to `--as-of`.
  `--declaration` adds an unsigned declaration shell under 28 U.S.C. § 1746 for you to check,
  edit and sign. Its statements come from the entries themselves: it counts only offices you contacted
  or tried to contact, counts apart those that only contacted you, and claims a follow-up only when one
  is logged on a later day. Replies in your mailbox that you have not reviewed are flagged in the list, and
  the declaration is refused until you review them. An office whose reply you dismissed, or confirmed and
  then withdrew, is never said not to have responded: the declaration says it "sent a reply that I have
  not recorded as an answer" (a reply that looks automatic does not count). A reply recorded with
  `outreach respond` counts the same way only for a batch that was really sent. Batches today are
  `nosend` simulations, so log a real answer with `outreach log`; the draft carries a `[CHECK]` note when
  such a reply exists for an office it calls silent. With an earlier `--as-of` the
  declaration gives its numbers as of that date; a future date is refused. It says no attorney has
  agreed only when no entry says one did, at any date; otherwise it asks you to check. The list leaves
  out notes, message text, what offices said about your case, addresses,
  phone numbers, withdrawn entries, drafts you never sent and RFC 0002 `nosend` simulations.
- **In the browser** (`matter.py ui`, the "Finding a lawyer" tab): what is due, every office with
  what happened, and forms to add an office, correct its contact details, log an attempt, withdraw
  one with a reason, confirm or dismiss a reply, and set what every message says about the case
  ("About you and the case") and how long to wait for an answer. **Write the first email** or
  **Write a follow-up** shows the next email with an **Open in my mail program** button (a `mailto:`
  link) and copy buttons; the call script and voicemail come with a copy button. The page sends
  nothing. It also downloads the list of efforts, with or without the declaration draft. Saving
  drafts to your mailbox, `mail on` and `mail check` stay in the terminal.
- **Agents** (the `matter.outreach_*` MCP tools and the `matter_outreach_*` Hermes tools) can read
  the board (without email addresses, phone numbers or notes; asking for one office returns those
  too), add an office (saying where it was found), log an attempt you report and produce the efforts
  list. Their entries are labelled as an agent's. Contact details, withdrawing, settings, drafts,
  turning mail on and confirming replies are yours.

## MCP (Hermes / Claude Desktop / Codex / anything)

```json
{ "mcpServers": { "matter": { "command": "python3",
    "args": ["/path/to/matter-kit/matter-mcp.py"],
    "env": { "MATTER_DIR": "/absolute/path/to/case-dir" } } } }
```

Tools: `matter.status` · `matter.fact_add` · `matter.fact_list` ·
`matter.fact_date` · `matter.timeline` ·
`matter.issue_add` · `matter.issue_link` · `matter.issue_map` ·
`matter.amend_add` · `matter.amend_list` ·
`matter.witness_add` · `matter.witness_note` · `matter.witness_list` ·
`matter.conduct_add` · `matter.conduct_list` · `matter.conduct_export` ·
`matter.deadline_list` · `matter.deadline_update` · `matter.trigger_list` · `matter.trigger_fire` ·
`matter.packet_render` · `matter.cite_extract` ·
`matter.ingest_path` · `matter.verify` · `matter.hold_render` ·
`matter.brief_check` · `matter.privacy_check` · `matter.rules_show` · `matter.rules_check` ·
`matter.correspondence_list` · `matter.caselaw_status` · `matter.search` ·
`matter.cite_lookup` · `matter.research_list` · `matter.research_leads` ·
`matter.research_due` · `matter.research_where` · `matter.research_log` ·
`matter.research_save` · `matter.outreach_due` · `matter.outreach_list` · `matter.outreach_add` ·
`matter.outreach_log` · `matter.outreach_efforts`.
The `matter.outreach_*` tools read the lawyer-outreach log, add an office (saying where it was
found), record an attempt the person reports (stored as the agent's entry) and produce the
efforts list; they send nothing and cannot enter or change an email address or phone number, withdraw an
entry, save a draft or confirm a reply. See [Finding a lawyer](#finding-a-lawyer-outreach-log).
`matter.fact_date` and `matter.timeline` date facts and show the case timeline with each quote
checked; see [Case timeline](#case-timeline-dated-facts).
`matter.privacy_check` reads a file or folder inside `MATTER_DIR`, changes nothing and sends
nothing; see [Checking a filing for private information](#checking-a-filing-for-private-information-rule-52).
`matter.cite_lookup` and `matter.brief_check` send a draft's bare case cites to
CourtListener unless a person turned that check off for the case;
`matter.search` (opinions, or with `dockets` the docket entries in RECAP, and
`courts` to narrow either) reaches CourtListener unless a person turned search off for
the case (see above). When a check is off or there is no key, the tools send nothing and
reply with the steps, for the agent to pass on. `matter.caselaw_status` says
what is on.
The `matter.research_*` tools never reach the network: `research_log` and
`research_save` append one line to the case's `.matter/caselaw/research.jsonl`
(an agent saves leads; marking one revisited or dropped is for a person), and the
rest read it and the dated "where else to look" survey.
When `MATTER_DIR` is not a case, tools that read or add to the case return an error and create nothing.
In a folder with no case yet, `matter.status` and `matter.verify` say so, and `matter.ingest_path` starts one.
`matter.ingest_path` refuses paths that escape `MATTER_DIR`. `matter.verify`
prints absolute `root=` and ok/changed/missing; it does not send network.
`matter.hold_render` takes a `notice_id` and returns a filtered custodian packet.
MCP cannot approve a notice, record mailing, or send it. `matter.amend_add`
can only propose a change to the amendment list; approving or dropping one is a
person's step (CLI or browser). The witness tools can add people, leads and
links, but cannot change where the effort stands (located, contacted,
interviewed) and never read or write contact details.
`matter.conduct_add` can only log an observation, labelled as agent work, with a source and
its exact quote; changing where an entry stands and writing the inference note are a person's
steps. `matter.conduct_list` and `matter.conduct_export` only read; see
[Conduct log](#conduct-log-what-the-other-side-did-with-sources).

## Hermes plugin (citation guard, source guard, deadline brief, Deadline Watch, /matter)

This repo is also a native [Hermes Agent](https://hermes-agent.nousresearch.com) plugin
(`plugin.yaml` and `__init__.py` at the root, code in `hermes_plugin/`). It adds what a skill or
the MCP server above can't:

- **Citation guard.** Under every reply that cites anything, a block lists each case, statute and
  code cite with what is known about it: `FOUND` or `NOT FOUND` / `NAME DIFFERS` on CourtListener,
  `IN CORPUS` or `NOT MATCHED IN CORPUS` on [Corpus](https://corpuslaw.us), and what your case
  file's authority ledger says. A case cite that cannot exist as written is flagged on your own
  computer, with no lookup and no key: `NO SUCH VOLUME`, `YEAR DOES NOT FIT` or `NO SUCH PAGE`,
  from a table of 31 reporters (`matterkit/citescreen.py`). Problems come first. Found means a
  source holds something at that cite, not that it says what the reply says or is still good law.
- **Source guard.** Hermes's `write_file` and `patch` can't change a registered source document
  or anything in the case store (`.matter/`): the call is refused with the file's name and hash,
  and the agent is told to write a new file instead. A `terminal` command or `execute_code` run
  that names a source or the store and looks like it changes files (`rm`, `mv`, `sed -i`, `>`,
  `open(..., 'w')` and the like) goes to your approval first. If the store can't be read, the call
  goes to approval too. New files and unregistered drafts in the case folder are untouched. This
  catches an agent's mistakes; it is not a sandbox, and the `source_guard` setting turns it off.
- **Quote guard.** Before `write_file` or `patch` puts text into a draft (`.md`, `.txt`) in the
  case folder, each quotation and record page cite in the new text ("… never saw the warrant."
  Doc. 16 at 2) is looked up in the cited document's page text, the same way `/matter check` does.
  Each gets a verdict: **exact**, **wrong page** (the words are on another page, or the page is past
  the end), **not found**, or **can't check** (no text for that document, it changed since it was
  registered, or the quotation cites case law or nothing). A not found or wrong page refuses the
  write and tells the agent what is wrong and where the words really are; exact and can't check
  pass. A `terminal` command or `execute_code` run that looks like it changes files and names a
  draft is checked the same way on its own text, read as the text it would write, and refused
  before it runs, even when the source guard would only have asked about the same command. A
  command that builds its text in pieces, encodes it, or writes through a file
  it doesn't name is not caught: this catches an agent's mistakes; it is not a sandbox. Exact means
  the words are in the registered document on that page, not that they prove the point. The
  `quote_guard` setting turns it off.
- **Deadline brief.** On a session's first turn, overdue deadlines and those due within
  `deadline_window_days` go to the agent, so it raises them before anything else.
- **Deadline Watch.** `/matter watch on [HH:MM]` writes a small script to Hermes's `scripts/`
  folder and prints the one command that schedules it:
  `hermes cron create '0 8 * * *' --no-agent --script corpus-open-watch-<case>.py --deliver telegram`.
  Each morning Hermes runs it with no model, so the message arrives exactly as the case records it:
  open deadlines that are overdue or due today, tomorrow, or in 3 or 7 days, each with its
  confidence label, and a count of registered files that changed or went missing. On a day with
  none of that it sends nothing. The heading names the case folder, so a folder named after the
  parties sends their names too. `/matter watch` shows the same check now; `/matter watch off`
  removes the script and says how to remove the job. `/matter calendar`
  writes `.matter/exports/deadlines.ics`, the open deadlines as calendar events with reminders 7, 3
  and 1 days before; importing a newer export updates the same events.
- **`/matter`** shows status and deadlines. Before any case exists it says what the plugin is and
  the two ways to start (`/matter demo`, `/matter init`), and the agent is told the same on a
  session's first turn. `/matter packet 30s` renders the counsel packet. `/matter check Drafts/x.md`
  lists the draft's cites with what the citation guard knows, then each quotation and record page
  cite with its verdict (exact, wrong page, not found, can't check), problems first. `/matter grant`
  shows what is sent, where the CourtListener key goes in Hermes, and the terminal commands, with
  full paths, that turn each cite check off or back on. In the classic terminal
  (`hermes chat --cli`) `/matter` answers in plain text, since that surface prints a command's
  answer as typed. When a running Hermes gateway owns the session, the terminal, the TUI and
  Desktop look the same to a command, so all three get the plain form. The citation block under
  a reply is plain in the terminal too, because Hermes prints what a plugin adds under a streamed
  reply as typed; there a link reads as the cite and then its address in angle brackets.
  `/matter intake` prints a short intake checklist (case folder, facts, deadlines, papers, cite
  checks, draft), each step done or not from what the case folder holds, and the next step.
  `/matter init <folder>` makes a case folder, points the plugin at it and says what to do next.
  `/matter demo [folder]` makes a practice case (default `~/cases/corpus-open-demo`): three source
  files recorded with a hash, two made-up deadlines (one overdue), four labeled facts (one with no
  source), and an unregistered draft with three planted mistakes: a case that does not exist, a
  quotation that is not in the record, and a quotation cited to the wrong page. It never writes
  into a folder that already has files.
- **Skill.** The plugin registers the `matter-kit` skill (`corpus-open:matter-kit`), which teaches
  the agent the labeling rules for facts and sources, and the `case-intake` skill, a first
  interview, one question at a time, that records what the person says as facts with no source
  and ends with `/matter intake`.
- **Case pane (Hermes Desktop).** A pane beside the chat (`desktop/plugin.js`) shows the case at a
  glance: open deadlines with passed ones first, a tamper badge that re-hashes every registered
  file against the hash taken when it was added (Intact / Tampered / Files missing), and how many
  facts have no source. A status-bar chip shows passed deadlines and a failed check from anywhere
  (in Hermes's redesigned interface, which has no status bar, Hermes lists it in the rail's System
  menu in Advanced mode). It updates when the agent's `matter_*` tools run, and once a minute.
  Close the pane with its own **×**: Hermes's Close in the tab's right-click menu turns off the
  whole plugin, tools and cite checks included, because the pane is its only one. The ⚖ button in
  the title bar, the ⌘K command "Corpus Open: Show or hide the Case pane", a shortcut (⌘⌥⇧K, or
  Ctrl+Alt+Shift+K; change it in Settings > Keyboard Shortcuts) or a click on the chip opens it
  again where it was. Hermes remembers whether it was open. It reads the case through this plugin's own
  read-only backend (`dashboard/plugin_api.py`, mounted at `/api/plugins/corpus-open/`), which
  Hermes loads only for plugins in `plugins.enabled` (`hermes plugins enable corpus-open` adds
  it). It never writes to the case and makes no network calls.
- **Twenty tools** in the `corpus_open` toolset: `matter_status`, `matter_fact_add`,
  `matter_fact_list`, `matter_fact_date`, `matter_timeline`, `matter_deadline_list`, `matter_trigger_list`, `matter_trigger_fire`,
  `matter_packet_render`, `matter_brief_check`, `matter_privacy_check`, `matter_rules_show`,
  `matter_cite_check`, `matter_verify`, `matter_ingest_path`, and the lawyer-outreach tools
  `matter_outreach_due`, `matter_outreach_list`, `matter_outreach_add`, `matter_outreach_log` and
  `matter_outreach_efforts` (see [Finding a lawyer](#finding-a-lawyer-outreach-log)).

Install and set it up:

```sh
hermes plugins install https://github.com/teakesdev/corpus-open
hermes plugins enable corpus-open
```

Then, in Hermes, type `/matter`: with no case yet, it offers `/matter demo` (a practice case) and
`/matter init ~/cases/my-case` (your own). Case, statute and code cites are checked by default,
and only the bare cites are sent. Case cites need a free CourtListener key: add it in Hermes's
settings for this plugin (Desktop: Settings > Plugins > corpus-open > `courtlistener_token`; CLI:
`hermes config set COURTLISTENER_TOKEN <your key>`), never in a chat. Until then case cites are
listed as `NOT LOOKED UP`, except one that cannot exist as written, which is flagged anyway.
`/matter grant` shows what is sent and prints the terminal commands that turn each check off or
back on, with full paths, so they work from any folder:

```sh
<python> <kit>/matter.py courtlistener off ~/cases/my-case                         # case cites off for this case
<python> <kit>/matter.py consent decline ~/cases/my-case --scope statute-lookup    # statute and code cites off
<python> <kit>/matter.py courtlistener on ~/cases/my-case                          # case cites back on, and case law search: type yes
<python> <kit>/matter.py consent activate ~/cases/my-case --scope statute-lookup   # statutes back on: type ACTIVATE
```

### City code cites

A cite to a city's code is checked on Corpus under that city's jurisdiction
code when the cite names a city Corpus lists (`Austin City Code § 25-2-551`, `Municipal Code of
Chicago § 5-12-080`, `St. Louis Rev. Code 26.80.060`). A cite that names no city
(`Municipal Code § 12.03`) is checked only once a person sets the case's city: `/matter city
TX-AUSTIN` in Hermes or `matter.py city ~/cases/my-case TX-AUSTIN` (`matter.py city --list austin`
finds a code). Setting it sends nothing. A name several Corpus cities share (`Springfield`,
`Columbus`, `Portland`) is checked only when the case's city is one of them; a city Corpus does not
list is never sent. The city list is a snapshot of Corpus's `law.list_coverage`
(`matterkit/data/corpus_cities.json`, rebuilt with `scripts/refresh-corpus-cities.py`).

`<kit>` is where Hermes installed the plugin and `<python>` is the Python Hermes itself runs on;
`/matter grant` prints both real paths. The kit needs Python 3.10 or newer, and a bare `python3`
on a Mac can be 3.9.

To try the Case pane on synthetic data, make a demo case, set `matter_dir` to it, and edit one of
its files on cue to watch the badge turn:

```sh
python3 scripts/panel_demo.py setup ~/cases/panel-demo
python3 scripts/panel_demo.py tamper ~/cases/panel-demo
```

Settings (Desktop: Settings > Plugins > corpus-open): `matter_dir`, `citation_guard`
(`lookup` / `local` / `off`), `source_guard` and `quote_guard` (both on by default), `caller_id`, `deadline_window_days`, `max_statute_checks`, and two
secrets read through Hermes's secret store: `COURTLISTENER_TOKEN` (free, for case cites; without
it case cites are listed but not looked up. A key saved with `matter.py courtlistener key` is used
when Hermes holds none) and `CORPUS_API_KEY` (optional).

**Network calls (disclosure).** The plugin makes two kinds of lookup, both on by default for each
case and both carrying only bare cites: case cites from the citation guard, `/matter check`,
`matter_cite_check` and `matter_brief_check`; statute and code cites from the first three. A
person can turn each off for a case from a terminal (`courtlistener off`,
`consent decline --scope statute-lookup`), and off sticks: no tool and no agent can turn a check
back on, and a grant an agent writes is refused. The plugin itself never searches case law;
`matter.search`, the MCP tool, is on by default for each case and sends search words to
CourtListener only with a key (see [Case law lookups](#case-law-lookups-courtlistener)):

| To | What is sent | Limit |
|---|---|---|
| `www.courtlistener.com` citation lookup | the bare case cites (`123 F.4th 456`), up to 60 per reply, with your token; nothing without a token | 100 lookups a day per case (CourtListener's free account allows about 125) |
| `corpuslaw.us` law search | one statute or code cite per request (`Miss. Code Ann. § 89-7-27`), re-read by the kit's own parser before it is sent | `max_statute_checks` per reply, 50 a day per case; Corpus allows 250 searches a month without a key |
| `corpuslaw.us` law search, city codes | one city code cite per request (`Austin City Code § 25-2-551`) and the city's Corpus jurisdiction code (`TX-AUSTIN`), and only when the cite names a city Corpus lists or a person set the case's city; a bare `§ 25-2-551` is never taken for a city cite | the same limits, from the same grant |
| Hermes cron delivery (Deadline Watch, only if you create the job) | the case folder's name (the message heading, e.g. `Smith v Acme`), deadline names, dates and confidence labels, and counts of changed or missing files; never file names, paths or contents | once a day, only on days with something to report |

No reply text, facts or documents leave the machine. Every request, and every Deadline Watch
message, is logged (hash only) to `.matter/egress.jsonl`. With `citation_guard: local`, nothing is sent and cites are only listed. The
plugin files and approves nothing, sends no telemetry, and sends a Deadline Watch message only
through a cron job you create.

## Document extraction and locators (RFC 0004, RFC 0005)

```bash
python3 matter.py pages ~/cases/my-case                       # every ingested document
python3 matter.py pages ~/cases/my-case Filings/motion.docx    # one file
```

Run `pages` again to refresh older indexes. For PDF pages, install Poppler
(`pdftotext`). Blank pages keep their position. Checks ignore older or incomplete
PDF indexes and read the verified source when possible. Plain text checks read
the source directly to preserve page breaks. Changed or missing registered files
are refused and the command exits with status 1. Paths are relative to the case.
A failed PDF refresh preserves a verified index for the same bytes. If an old
registration used a path relative to your working directory, verify the original
and register it under its case-relative path before retrying.

| scheme | format | locator | stored in |
|---|---|---|---|
| `pdf-page` | PDF | 1-based physical page number from Poppler | `document_pages` |
| `docx-structural` | DOCX | path through the OOXML block tree, e.g. `word/document.xml#b3/r1/c0/b0` | `document_blocks` |
| `whole-file` | `.txt` / `.md` | the file is one unit | `document_pages` |

**DOCX never gets a page number.** Pagination is produced by the renderer at
layout time and is not in the file, so one would have to be invented — see
RFC 0005. Extraction that cannot be done honestly fails and says why
(`extraction-failed` with a reason); it is never a silent empty string.
Sources are read-only and are never rewritten.

## Citations and stages (v0.2, RFC 0001)

```bash
python3 matter.py cite extract ~/cases/my-case Evidence/complaint.txt  # local parse; offsets keyed to the parsed text's sha256
python3 matter.py cite list ~/cases/my-case --status extraction-failed # unparsed fragments, first-class, never dropped
python3 matter.py stage ~/cases/my-case auth_xxx source-checked \
  --via "courtlistener:id=123" --evidence "DL #123 text matches; still good law as of 2026-09-08"
```

Stages: `unverified` → `resolved` → (`research-pending`) → `source-checked` /
`stale-flagged`. Transitions are validated — a check status without a resolved
source, or evidence-free "checked," is refused. These tokens mean *a defined
source was checked*, never *this is correct law*.

**What reaches the network.** `capture` sends one GET to the URL you name;
search sends your query to CourtListener's search API; cite lookup and
`brief check` send a draft's case cites, and nothing else, to CourtListener's
citation-lookup API. They run from the CLI, the browser UI and the MCP server's
`matter.search`, `matter.cite_lookup` and `matter.brief_check`. Cite lookup and
brief check use the case's default grant for bare case cites in
`.matter/consent.json` (`kind: "default"`) unless a person turned it off, which
leaves a `declined` record that only a person's own grant removes. Search works
the same way: its default grant carries search words (`query_text`) and nothing
else, and sends only with a CourtListener key. The browser UI's Case law lookups
switch and `courtlistener on` grant every caller on the case (`kind: "human"`);
`consent activate --caller` writes a narrower grant naming its callers. Agent-authored
grants are inert proposals. If `.matter/consent.json` is damaged, every lookup stays off and the refusal
says so, until a person turns it on again; the damaged file is kept beside the new one. Each request is logged hash-only to
`.matter/egress.jsonl`. All outbound code lives in `matterkit/adapters/`;
everything else, including `verify`, makes no outbound calls.
See `rfcs/0001-provider-neutral-search-adapters.md`.
The conduct log sends nothing: each quote is looked up in a file in the case folder, and a
table is built on your computer.

## Checking a brief before it is filed

```bash
python3 matter.py docket suggest ~/cases/my-case > ~/cases/my-case/.matter/docket.json  # then review it
python3 matter.py authority import ~/cases/my-case Research/AUTHORITY_LEDGER.md         # dry run; --apply writes
python3 matter.py authority check ~/cases/my-case "Dietz v. Bouldin, 579 U.S. 40 (2016)" \
  --source-url https://example.org/official-opinion.pdf --pin 45-47 \
  --artifact Research/authorities/dietz.pdf --quote "inherent authority" --author agent:MODEL --directed-by "Your Name"
python3 matter.py brief check ~/cases/my-case Filings/drafts/RESPONSE_v1.md --out RESPONSE_v1_CHECK.md
```

`brief check` reads a Markdown, text, Word (`.docx`) or PDF draft and the store
(read-only) and reports every record cite (`Doc. 16 at 2`, `Docs. 16 and 18`, `ECF No. 19`),
pleading cite (`Compl. ¶ 59`), authority (`X v. Y, 579 U.S. 40, 45`, short
forms, `Id.`, `Fed. R. Civ. P.`, `Rule 15`, `L.U.Civ.R.`, statutes), quotation
and fact tag (`<!-- fact:a_… -->`) that is not tied to a hash-verified source.
Quotations are searched on the pinned page of the cited document: Markdown and
text sources directly, PDFs through a text copy named in `docket.json`
(`text_copies`), a verified page index, or a temporary `pdftotext` extraction.
If the copy's page count cannot be matched to the PDF, page checks use the
index or temporary extraction instead. Without either, the copy can confirm
words in the document but cannot confirm a page. Uncited sentences in a Facts/Background section are flagged. It also
asks CourtListener whether each case cite is real: a saved answer first, else
one request of bare cites; a cite CourtListener does not have, or that names a
different case there, blocks, and a cite with no answer (no key, turned off,
offline, a network error) is marked NOT VERIFIED with the reason. `--offline`
sends nothing. Exit 1 means blocking findings, 2 means items only a person can
check, 0 means every item is tied to a source in the store. That never means
the brief is legally correct or that an authority is still good law.

For a complaint, pass `--mode complaint`. Allegations need no record cite, so
uncited sentences are not flagged, and quoted speech with no cite is listed for
the pleader to confirm rather than flagged. Every record cite, ¶ cite,
authority and sourced quotation is still checked, and a fact tag labeled
HYPOTHESIS, INFERENCE or UNKNOWN is flagged.

Headings mark where fact sections start and end.
Headings are still read for cites and quotations, in either mode, and for fact
tags; only the uncited-sentence rule skips them, so "II. Argument Under Rule
12" has its rule checked. A numbered line (and, in complaint mode, a lettered
one other than I, V, X, L or C) counts as a heading only when it is short,
carries no record, ¶ or case cite, short-form or Westlaw cite, Id., statute
sign or quotation, and is either unpunctuated ("1. Background") or a title
ending in a period or colon ("1. Statement of Facts."); "1. On January 1,
officers …" and "12. See Doc. 16 at 3" are paragraphs. After any other single
letter, the rest of the line must read as a title: short and unpunctuated, or
Title Case, with no cite and no abbreviation at the start. So "J. Smith
testified …", "W. Va. Code § 21-23-7 controls." and "I. Leave is proper under
Rule 99(z)." are sentences; number such a point heading "II." or give it a
title. In brief mode, a short lettered line naming a fact section ("A. Factual
background.", "A. Background Doc. 16") is always a heading, even with a cite.
Known limit: the same line numbered or in roman ("1. Statement of Facts Doc.
16", "II. Facts Established At The Hearing Doc. 16"), or lettered in complaint
mode, is text when it carries a cite, so the fact section it names does not
open and the uncited facts under it are not flagged. Inside a fact section, a
numbered title at the same level ("2. Plaintiff Was Arrested.") is a
subheading, and one naming a non-fact section ("2. Argument.") ends it. A fact
section never narrows: "I. FACTS" stays open through "A." and "B." subsections
until a heading at its own level or higher.

## Formatting a brief for the court (formbook)

`matter.py formbook export` turns a Markdown draft that passed brief check into
the input file of a [formbook](https://github.com/davidawad/formbook) court
template. formbook (David Awad and contributors, GPL-3.0) is a separate project:
Typst templates that lay a filing out the way one court's rules ask. Corpus Open
copies none of its files and renders nothing; you render the exported file in
your own formbook checkout. formbook's templates are machine-checked against
filed examples, not reviewed by a lawyer, and they check neither arguments nor
cites.

One template so far: the memorandum brief in support of a motion in the U.S.
District Court for the Southern District of Mississippi (`--court mssd --doc
motion-brief`, the defaults).

```bash
python3 matter.py formbook caption ~/cases/my-case     # writes Drafts/formbook/caption.json to fill in
python3 matter.py formbook export ~/cases/my-case Drafts/response.md
# then, in your formbook checkout:
just render-filing courts/fifth-circuit/mississippi/federal/southern-district/motion-brief \
  ~/cases/my-case/Drafts/formbook/response.mssd-motion-brief.md response.pdf
```

The export runs brief check first, with the same options (`--offline`,
`--mode`, `--no-pdftotext`), and refuses a draft with any blocking finding.
Items brief check leaves for a person are listed, and the export goes ahead.

The caption file is JSON: `case_number`, `division` (optional), `parties`
(each `{"names": [...], "designation": "PLAINTIFF"}`), `brief_title`
(optional when the draft starts with a single `# ` title), `signature`
(`date`, `signer`, `bar_no`, `firm`, `address` as a list of lines,
`telephone`, `fax` ("None" if you have none), `email`) and `certificate`
(`date`, `text`; the signer comes from `signature`). `formbook caption` fills
the parties from the case and example text everywhere else, and the export
refuses while any example text is left. `"pro_se": true` signs as
"NAME, PRO SE" with no bar number or firm. L.U.Civ.R. 11(a) asks a party
without a lawyer for name, address, telephone, fax and e-mail, and no bar
number. In S.D. Miss. a pro se party files on paper, not through ECF
(Administrative Procedures for Electronic Case Filing, March 2025, 1.E), so
sign the printed page by hand where the template prints "s/ name", and say in
the certificate of service how you served each party (for example by mail).

In the body the export drops HTML comments and fact tags, takes a lone first
`# ` heading as the title and moves the other headings up a level, renumbers
footnotes 1, 2, 3, escapes star pages (`at \*3`), and puts in italics the case
name in front of each full case cite (L.U.Civ.R. 7(b)(5)(C)). Short forms,
signals and "Id." stay as written. It refuses tables, images, raw HTML, code
blocks and headings deeper than three levels. This template has no table of
contents or table of authorities. The output goes to `Drafts/formbook/` and is
never replaced without `--force`.

## Checking a filing for private information (Rule 5.2)

```bash
python3 matter.py privacy check ~/cases/my-case Filings/drafts/RESPONSE_v1.docx
python3 matter.py privacy check ~/cases/my-case Filings --out ~/Desktop/privacy-check.md
```

Fed. R. Civ. P. 5.2(a) says a court filing may show only the last four digits of a Social
Security or taxpayer identification number, only the year of a birth date, only the initials
of a minor, and only the last four digits of a financial account number. `privacy check`
reads a draft or filing (Markdown, text, Word `.docx`, PDF; a folder is read file by file) and
lists:

- **Restricted by Rule 5.2(a):** Social Security and taxpayer ID numbers shown in full, birth
  dates with more than the year, names of people the text calls a minor or a child, and
  account or card numbers with more than the last four digits.
- **Advisory:** phone numbers and street addresses. The rule does not list them, but you may
  not want them public.

Every match is masked in the report (`***-**-4329`, `[month and day hidden] 1988`, `E. S.`), so
the report never repeats what it found and is safe to save or share. Files it could not read
(images, old `.doc` files, a scanned PDF with no text layer, a Word file with tracked changes,
whose deleted text is still inside the file) are listed with the reason, and so is anything it
read only in part. In a Word file it reads the body, footnotes, endnotes, headers, footers,
comments and text boxes; in a PDF, every line `pdftotext` gives, running headers included.

It matches patterns. A birth date or an account number is flagged only near words that say what
it is ("born", "DOB", "account"), a nine-digit number only when the text calls it a Social
Security or tax number, and a name only near words that say the person is a minor or a child.
So it misses things and flags things that are fine: **a clean scan is not proof that a filing
complies with the rule.** It does not decide the rule's exemptions, sealing or waiver, and
local or state rules can ask for more. It changes no file and sends nothing anywhere.

The rule's own words are quoted only from a rules pack attached to the case (see
[Court rules attached to a case](#court-rules-attached-to-a-case)). The local index checks numbers only. With no pack the report links the
official text at uscourts.gov instead of quoting from memory.

Exit codes: 0 nothing found, 1 something Rule 5.2(a) restricts, 2 only advisory items or
files not (fully) read. The MCP tool is `matter.privacy_check`; the Hermes tool is
`matter_privacy_check`.

## Checking that cited cases exist

The store alone cannot tell that "Smith v. Jones, 123 F.4th 456" names no real
case, so `brief check` asks CourtListener about each case cite, in one request.
`cite lookup` does only that part: it takes a longer draft across several
requests, shows what would be sent first, and can record what it finds. Both are
on for every case unless a person turned case cite checks off, and both need a
CourtListener key.

```bash
python3 matter.py cite lookup ~/cases/my-case Filings/drafts/RESPONSE_v1.md --dry-run  # shows exactly what would be sent
python3 matter.py courtlistener key                                                   # once per computer: your free CourtListener key
python3 matter.py cite lookup ~/cases/my-case Filings/drafts/RESPONSE_v1.md --out RESPONSE_v1_LOOKUP.md
python3 matter.py cite lookup ~/cases/my-case Filings/drafts/RESPONSE_v1.md --record   # found cites -> resolved
```

- **What is sent:** each full case cite in the draft (reporter and WL cites),
  rebuilt as `volume reporter page`, one per line. Case names, pins,
  parentheticals and every other word of the draft stay on your machine, and
  a check refuses the request if any line is not a bare cite. Short forms,
  `Id.`, statutes and rules are not sent.
- **Limits:** up to 60 cites a request, at least 61 seconds apart, at most
  `--max-requests` (default 3) a run and the grant's daily budget (100).
  A throttled run stops and does not retry.
- **Results:** FOUND (with the opinion's name, date and CourtListener link),
  NAME DIFFERS (an opinion exists at that cite but its name shares no
  distinctive word with the draft's; generic words such as "Board", "Bank",
  "Steel", "Trustee" or "Doe", and suffixes such as "Limited", count only when
  a whole party matches), NOT FOUND, UNKNOWN REPORTER,
  AMBIGUOUS and NOT LOOKED UP. Exit 1 means a cite to check by hand, 2 one a
  person must resolve (or a found cite `--record` could not write), 0 every
  cite found or none in the draft.
- **Not found is a lead, not proof:** CourtListener lacks some reporters and
  many slip, unpublished, Westlaw-only and older state opinions. Found means an
  opinion sits at that volume, reporter and page. It does not mean the case
  says what the draft says, that it is still good law, or that a pin is right.
- **`--record`** moves a found cite's authority from `unverified` to
  `resolved`, with `checked_via` `courtlistener:id=…` and the lookup (cluster,
  link, `retrieved_at`) in its evidence, or adds a `resolved` row. Rows already
  past `unverified` are left alone, and nothing is ever marked
  `source-checked`. A found cite that several store rows answer to is not
  written; resolve those rows by hand. The next `brief check` then shows the cite as located but
  not source-checked instead of blocking it.

### Word and PDF drafts

```bash
python3 matter.py brief check ~/cases/my-case Filings/drafts/RESPONSE_v1.docx --out RESPONSE_v1_CHECK.md
python3 matter.py brief check ~/cases/my-case Filings/drafts/RESPONSE_v1.pdf
```

The report says `Where` instead of `Line`, and every finding has a location a
person can find: `para. 14`, `fn. 3`, `endnote ii`, or `p. 3:12`. The `.md` and
`.txt` path is unchanged. `.doc`, `.rtf` and `.odt` drafts are refused: in Word,
File > Save As > Word Document (`.docx`). A file whose bytes are some other
format than its name says is refused rather than read as garbage.

**Word (`.docx`).**

- Read: body paragraphs, tables, footnotes and endnotes, with the numbers Word
  prints for auto-numbered headings and lists ("II.", "A.", "1.") rendered from
  the document's numbering, so the Facts-section and heading rules work as they
  do for a `.md` draft. A Word heading style (or outline level) marks a heading
  the text alone does not show.
- Footnotes and endnotes sit right after the paragraph that cites them, so a
  Facts section governs them, and are reported as `fn. N` / `endnote ii` (in the
  order the references appear; a warning says when the document restarts
  numbering). An `Id.` in a note refers only to an earlier note, never to the
  text: with none, it is a blocking `id-unbound`. Give the full cite.
- `para. N` counts the non-empty paragraphs in reading order (a table cell says
  which table, row and cell; a numbered one says its number, as `numbered II.`).
  Word has no paragraph numbers or page numbers to read, so none is invented:
  look for the quoted sentence next to the location.
- Refused: tracked changes (insertions, deletions, moves). The file holds two
  versions of the text and brief check will not guess which one you mean; accept
  or reject them in Word, save a copy and check that.
- Warned, never silent: comments (not part of the filing), hidden text, text
  boxes, symbol-font characters (their code means nothing outside that font, so
  none is guessed at), formatting-only tracked changes (also in the styles,
  numbering and settings, which are never refused), a list whose numbers could
  not be rendered, a list whose numbers may not match Word's (a sub-level set
  not to restart the usual way, a level redefined for one list, a list that
  takes its numbers from a list style, or a style tied to a list but carrying
  no number; the warning names the first paragraph affected, and `para. N`
  stays right), a reference to a missing note, content in elements brief
  check does not read (including a table directly inside a table or row). Said in the report as not read:
  headers and footers, table-of-contents and table-of-authorities lines (by
  style), unreferenced notes.
- Smart quotes, non-breaking spaces and thin spaces around `§` and in
  `Fed. R. Civ. P.` are normalized so the cite is read, and `’` in `App’x` is
  read as `'`.
- The package is opened defensively (stdlib only): a DOCTYPE or entity, a
  non-UTF-8 part, a duplicated or encrypted part, a forged or oversized zip
  directory, or a decompression bomb is refused with a reason (RFC 0005 §4a,
  ported from `feat/docx-structural-extraction`, and applied to every part
  read). Nothing is written or stored.

**PDF.** Reads with `pdftotext -layout`, which must be installed (poppler);
without it, or with `--no-pdftotext`, a PDF draft is refused with the reason.
The text is held in memory for one check and never stored. Page numbers (a lone
number at a page's top or bottom that follows the page sequence) and running
headers and footers (the same line, digits aside, on most pages) are dropped.
Locations are `p. PAGE:LINE`: the PDF's page order (the first page is 1, not
the printed number) and the text line counted from the top of the page,
running header included. Paragraphs are rebuilt from spacing and indentation,
so check the headings the report recognized. Known limits: footnote text in a PDF
is read where it sits on the page and can split a sentence that crosses a page;
pleading-paper margin numbers are not recognized; a scan with no text layer is
refused (no OCR). A `.docx` gives the more reliable check.

## Changes for the next amended pleading

```bash
python3 matter.py amend add ~/cases/my-case --para "¶¶ 37, 172" \
  --text "Attribute all three ER injuries to the jail beating" \
  --reason "The ER notes tie them to one event" \
  --fact a_0123456789ab --source "Evidence/er-notes.pdf@p. 2"      # add --target for another pleading
python3 matter.py amend list ~/cases/my-case                       # open changes: approved first, then proposed
python3 matter.py amend list ~/cases/my-case --status all --target complaint
python3 matter.py amend set ~/cases/my-case am_0123456789ab --status approved --note "checked against the ER notes"
```

The amendment list is a queue of what to change in the next version of a
pleading: what to add or fix, which paragraphs it touches, why, and what it
rests on. `--fact` takes the `a_…` id that `fact add` printed (over MCP,
`matter.fact_list` lists them). `--source` takes `rel_path@page` for a
registered document, split on the last `@`; a file name that has an `@` and no
page ends in `@`. In a subcase, linking a document that is a reference to a
parent document first re-hashes it against the parent, as `fact add` does, and
refuses it if the parent's file changed or went missing. Every item starts as
`proposed`. A person moves it to `approved`, to `incorporated` (shown as "In the
draft", once the change is in the new draft) or to `dropped`, and back to
`proposed` if they change their mind. Each move records who, when and an
optional note; nothing is ever deleted. `add` and `set` take
`--author agent:MODEL [--directed-by PERSON]` like `fact add`. `list` shows open
changes (proposed and approved) unless `--status` asks for `all` or one status,
and it never writes to the case. The list only records changes: it does not
edit a draft, and brief check does not read it.

## Conduct log (what the other side did, with sources)

```bash
python3 matter.py conduct add ~/cases/my-case --date 2026-02-03 --by "counsel for the defendant" \
  --text "Filed a brief longer than the page limit" --bears-on "Local Rule 99(a)" \
  --source "Filings/motion.txt@p. 1" --quote "runs 40 pages"        # refused unless the quote is in that document
python3 matter.py conduct list ~/cases/my-case                          # oldest first; each quote checked now
python3 matter.py conduct list ~/cases/my-case --status all --by counsel --route rule-11 --rule "99(a)"
python3 matter.py conduct set ~/cases/my-case ce_0123456789ab --status raised-with-court --note "filed a motion"
python3 matter.py conduct set ~/cases/my-case ce_0123456789ab --status ruled-on --court-action "Granted"
python3 matter.py conduct export ~/cases/my-case --sort rule --out ~/cases/my-case/Research/conduct.md
python3 matter.py conduct export ~/cases/my-case --format csv --with-inference --out ~/cases/my-case/Research/conduct.csv
```

The conduct log is a record of what was observed about the other side's conduct. It is
**not a finding, and not a legal conclusion**: every list and every table says so ("What was
observed, with sources. Not a finding, and not a legal conclusion."), and the log never says
that anyone broke a rule. It is named for what it holds, not for what it might be used for.

**An entry cannot be saved without a source.** A source is a registered document, a page or
place in it (`--source` takes `rel_path@page`, split on the last `@`, as `amend add` does) and
the exact quote, one `--quote` for each `--source`, in the same order. The quote is looked up in
the document with the same check the timeline uses. If the words are not in a readable document,
nothing is saved. If the document has no readable text (a scan), the entry is saved and labelled
"can't check". If the words are in the document but not on the page given, it is saved and
labelled "wrong page". A file that went missing or changed since it was registered refuses the
entry: register it again first. A refusal writes nothing. In a subcase, a source that is a
reference to a parent document is re-hashed against the parent first, as `fact add` does.

**Nothing about a check is stored.** Every `list`, every screen and every export looks each quote
up again, so a document that changes afterwards changes the verdict shown: exact, wrong page, not
found (only possible after a change) or can't check.

Each entry has a date, who did it, what happened (one sentence), and the rule or order it bears
on. Beyond that, `--sanctions-basis` and `--asked` are notes in your words. `--fact a_…` ties it to facts
in the case. `--warned-by court|other-party`, `--warned-on` and `--warning-source` with
`--warning-quote` record an earlier warning, and all three parts are needed; an entry dated after
the warning is shown as "after a warning", and the two kinds of warning are counted separately.
`--repeat-of ce_…` points at an earlier entry that is not withdrawn. `--raised-then yes|no|unknown`
and `--raised-how` say whether it was raised at the time. `--delay-days` and `--expense` (dollars,
kept in whole cents, with `--expense-for` and optional `--expense-source` and `--expense-quote`
for the receipt) are as the person states them, and are labelled that way. `--route` (repeatable:
`rule-11`, `28-usc-1927`, `inherent-power`, `local-rule`, `other`) says what the entry could
support, shown as "a legal judgment, not a finding". `--inference` is your reading of what the
entry shows, kept apart as "Inference (not an observed fact)". Only a person can write it, and it
is left out of an export unless asked for.

An entry starts as `observed`. A person moves it to `raised-with-counsel`, `raised-with-court`,
`ruled-on` (which needs `--court-action`, what the court did, unless one is already recorded) or
`withdrawn`, and back. Each move records who, when and an optional `--note`; nothing is ever
deleted, and a withdrawn entry stays in the case and its history. `add` and `set` take `--author`
and `--directed-by` as `fact add` does, but an agent can add an entry and cannot change a
status or write an inference.

`export` writes a table, to the screen or to `--out`, in `--format md` (default) or `csv`, with
the line above at the top, the check of each quote and a summary: the number of entries, the first
and last date, how many came after a warning, and the delay and expense as stated. `--sort date`
(default) lists oldest first; `--sort rule` groups the entries by the rule or order they bear on,
with a summary for each group. Withdrawn entries are left out unless `--status all` or
`--status withdrawn` asks for them. `--out` never replaces a file that is there: it refuses, and a
CSV also writes its summary to a second file beside it (`name.summary.csv`) and refuses if either
exists. Pipes, line breaks and the characters a spreadsheet would run as a formula (a cell that
starts with `=`, `+`, `-` or `@`) are escaped. `list` and `export` never write to the case, and
work on a case that predates the log.

In the browser, the **Conduct log** tab does the same: an add form with a required box for the
exact words, a status filter, a button for each move, the history of each entry, **Group by rule**
and **Download table**. Over MCP, `matter.conduct_add` takes `sources` and `quotes` as two lists of
the same length, `matter.conduct_list` returns JSON, and `matter.conduct_export` returns the
table. Check every entry against the document before you rely on it.
## Potential witnesses

```bash
python3 matter.py witness add ~/cases/my-case \
  --description "driver of the blue van parked across the street; name unknown" \
  --role "bystander" --knowledge "watched the stop from the van; heard what the officers said" \
  --subjects "the stop and what the officers said" --when "one evening" \
  --stance friendly --supports "¶¶ 12-15; Count I" \
  --fact a_0123456789ab --source "Evidence/photos.pdf@p. 3" --lead "parking permit list for that block"
python3 matter.py witness list ~/cases/my-case                     # everyone not declined or unavailable
python3 matter.py witness set ~/cases/my-case w_0123456789ab --name "Sam Sample" --status identified \
  --note "named on the permit list"
python3 matter.py witness set ~/cases/my-case w_0123456789ab --contact "address and phone"   # stored apart
python3 matter.py witness show ~/cases/my-case w_0123456789ab --contact                      # local only
python3 matter.py witness export ~/cases/my-case --out Filings/drafts/initial-disclosures-witnesses.md
```

A potential witness can start as a description and get a name later. Status
runs `unidentified` → `identified` → `located` → `contacted` → `interviewed`,
or `declined` / `unavailable`; any move is allowed, every change writes a
history row (who, when, which fields changed, optional note) and nothing is
deleted. Every status after `unidentified` except `unavailable` needs a name.
`--knowledge` is your working account of what they saw or heard; `--subjects`
is the one disclosure-ready line. Contact details sit in their own table:
`list`, the MCP tools, the browser list and every export leave them out, and
the history records only that they changed. `export` prints names, roles and
subjects as Markdown for Rule 26(a)(1)(A)(i)-style initial disclosures, with a
note to add addresses and phone numbers by hand; it never prints working
notes, leads, stance, status or sources. `--include-unidentified` adds people
known only by description. `add` and `set` take
`--author agent:MODEL [--directed-by PERSON]` like `fact add`. The tables are
added the first time a case is opened for writing; `list`, `show` and `export`
open the store read-only and never write to it.

## Issue map

Open **Facts → Issue map** in the browser. Name an issue, put each element on
its own line, then choose **Link a fact** beside an element. One fact can
support several elements. Unlinking leaves the fact and its sources intact.

The map shows a gap until you link a `DOCUMENTED FACT` with a registered source.
An allegation, inference, hypothesis, unknown or unsourced entry remains visible
and leaves the gap open. Check the cited material yourself. The map counts links
and makes no judgment about relevance, accuracy or legal sufficiency. If a stored
issue cannot be read, the map marks it unreadable and still shows the others. Over MCP
that issue has an `unreadable` message and `gaps` is `null`.

Issue and element names take one line each. Tabs and special spaces from pasted text
become ordinary spaces. Line breaks inside a name and control characters are refused.

```sh
python3 matter.py issue add ~/cases/my-case --label "Delivery" --element "Sent" --element "Received"
python3 matter.py fact list ~/cases/my-case
# Use the issue and fact IDs printed above. Element numbers start at 1.
python3 matter.py issue link ~/cases/my-case i_ID 1 a_ID
python3 matter.py issue map ~/cases/my-case
python3 matter.py issue map ~/cases/my-case i_ID --gaps
python3 matter.py issue unlink ~/cases/my-case i_ID 1 a_ID
```

MCP clients can use `matter.issue_add` with a label and elements, `matter.issue_link`
with an issue ID, element number and fact ID, and `matter.issue_map` with an optional
issue ID. The map reads the current case only. Each change records who made it.
Use the browser or CLI to remove a link.

## Federal rule citations

Run `python3 matter.py rules check "Fed. R. Civ. P. 12(b)(6)"` or use the MCP tool
`matter.rules_check` with a single `cite`. Brief check and the Hermes reply guard also
check explicit Civil and Evidence rule citations offline, including `FRCP` and `FRE`.
A bare “Rule 12” names no rule set. The index excludes supplemental rules.

Brief check and the guard read `Fed. R. Civ. P.`, `F.R.C.P.`, `FRCP`, the full name, their
evidence counterparts and “Rule 12 of the Federal Rules of Civil Procedure”. They also read later
rules in a list, such as `FRCP 12(b)(1) and 12(b)(6)`. They prefer to miss a cite than to
warn about an ordinary number, so check these by hand:

- A later bare number followed by more words, as in “FRCP 8 and 99 require”.
- A later subdivision without its rule number, as in “12(b)(1) and (6)”.
- The end of a range. `12(b)(1)-(6)` checks only `12(b)(1)`, and `12-15` is skipped.
- A subdivision after a space that the rule does not have, as in `12(b) (99)`. Only `12(b)` is
  checked, because the rest may be prose or a numbered paragraph. The report shows what was checked.

`rules check` takes one cite and no year or other text after it.

A match means the rule number and each case-sensitive subdivision occur together in
this edition. Open the Corpus link to read the whole rule. Check the current wording
and whether it supports your statement. A missing entry calls for review and can
reflect an edition change. The command exits 0 on a match and 1 otherwise. No
authority is marked verified. An attached rules pack remains the source for quotations.

The index pairs the December 25, 2026 Corpus browse list with subdivision labels
from [OLRC release 119-142](https://uscode.house.gov/download/releasepoints/us/pl/119/142/xml_usc28a@119-142.zip).
It predates the [amendment to Evidence Rule 801](https://www.supremecourt.gov/orders/courtorders/frev26_da3i.pdf)
that the Supreme Court ordered to take effect on December 1, 2026. Rules 803(24) and 804(b)(5) match
only as “Transferred to Rule 807” placeholders, and the result says so. To reproduce it, extract `usc28a.xml` and run
`python3 scripts/refresh_federal_rules.py path/to/usc28a.xml > candidate.json`.
Compare with `matterkit/data/federal_rules.json` before replacing it. For a new edition,
first verify the XML hash, the Corpus rule inventory and any changed designations.
Only the maintainer script calls the browse API.

## Court rules attached to a case

```bash
pdftotext -layout local_rules.pdf local_rules.txt
python3 matter.py rules build local_rules.txt ~/rules/local-2024-12-01 --id my-district-local \
  --version 2024-12-01 --title "Local Civil Rules" --cite-prefix "L.U.Civ.R." --current-as-of 2024-12-01 \
  --start-at PREAMBLE --stop-at "OFFICIAL FORMS"
python3 matter.py rules attach ~/cases/my-case ~/rules/local-2024-12-01 --author agent:MODEL --directed-by "Your Name"
python3 matter.py rules show ~/cases/my-case "L.U.Civ.R. 7(b)(4)"   # the subsection's text, pack and version
python3 matter.py rules stale ~/cases/my-case                       # exit 1 when a pack is past its review window
```

A rules pack is one rule set at one version: `manifest.json` and `rules.md`,
with one heading per rule and an anchor per subsection (`L.U.Civ.R. 7(b)(4)` is
`#lucivr-7-b-4`). The build fails unless the Markdown's words, with the added
headings, anchors and labels removed, are the source text's words in the same
order. It drops only page numbers (a lone number at a page's top or bottom, such
as `3`, `- 3 -`, `Page 3 of 40` or `iii`, that follows the page sequence) and
keeps everything between `--start-at` and `--stop-at`. The manifest's `dropped`
lists each page number it left out. A level it had to guess, or a marker out of
sequence, is listed in the manifest's `notes`; when a marker repeats one that is
already anchored, the note names the earlier line, which may be a wrapped
cross-reference holding the anchor. A line that starts with a list's next marker
but is indented unlike that list stays text when the same marker follows at the
list's own indentation (a wrapped `Rule 26(b)(1) and` / `(2) if needed`), and is
listed in `notes`. A line that opens an item and its first child together
(`(A)(i) deliver ...`) anchors both: the item gets a label line of its own and
the child the text. A page that looks like two columns, a word
that seems to have lost letters, or a page number with no sequence to check it
against is listed in `warnings`, because the word check cannot see any of them.
A pack is derived text, not the official copy.

Rules numbered `(a)(1)(A)(i)` build as above. For a document numbered as an
outline (`Section 4.`, then `A.`, `1.`, `a.` or `i.`), pass `--markers dotted`
with a `--heading-regex` for its sections and `--unit Section`, so the Markdown
reads `## Section 4.` and `§ 4(A)(5)` is `#<prefix>-4-A-5`. In that mode a marker
starts a list only with its first item (`A.`, `1.`, `a.`, `i.`) or continues an
open list in sequence, whatever its indentation; parenthesized markers may sit
under the outline. Anything else, such as a wrapped line beginning `R. CIV. P.`,
stays text and is listed in `notes`.

`rules attach` copies the pack to `Research/Rules/<id>_<version>/`, registers
both files so `verify` covers them, and records it in `.matter/rules.json` and
`events`. One pack per cite prefix and per anchor prefix; a new version needs
`--replace`, and the old entry is kept as history. `.matter/rules.json` is not a
registered document, so its entries are checked each time it is read. `rules
show` reads `Fed. R. Civ. P. 15(a)(2)`, `Local Rule 7(b)(4)` and the other
"Local … Rule(s)" words that brief check reads (as the docket map's
`local_rule`), or an anchor id. A bare
`Rule 15` names no rule set, so it lists every pack that has it, exits 2 and
picks none unless you pass `--pack`. With packs attached, `brief check` looks up
each rule cite's subsection and warns when the pack lacks it; what blocks is
unchanged. A list member that is only subsection marks is a sibling of the
last cite's mark of the same kind: `7(b) and (c)` checks 7(c), and
`26(a)(1)(A)(i), (ii)` checks 26(a)(1)(A)(ii). `deadline add --rule` stores a rule found in a pack as
`L.U.Civ.R. 7(b)(4) [pack@version#anchor]`, and anything else as the text you
gave. The MCP tool is `matter.rules_show`. `rules stale` exits 1 for a pack
past its review window, with no date or a date after today, or that cannot be
used (changed since it was attached). It compares dates only; it does not check
the court's website.

When you have checked the court's website, record it so `stale` stops asking:

```bash
python3 matter.py rules checked ~/cases/my-case my-district-local --on 2025-11-30 --found none \
  --source Research/Rules/site-check/CHECK_2025-11-30.md --next-review 2026-12-01
```

Each `--source` must be a registered file (a note, a saved copy of the court's
page) and is re-hashed before the check is recorded; the check goes into
`.matter/rules.json` with its sources' sha256, plus an `events` row. A pack past
its window then reads `CHECKED` (and `stale` exits 0) until `--next-review` or
the check date plus the pack's review window, whichever comes first. A check
applies to the pack version it was recorded for, never vouches for an undated
pack, and `--found amended` keeps the pack `STALE` until you attach the new
version.

## Case timeline (dated facts)

A fact can carry the date it happened, and each of its sources can carry the
exact words that support it. `timeline` lists dated facts oldest first, then the
undated ones, and checks every quote against the registered document each time
it is shown.

```bash
python3 matter.py fact add ~/cases/my-case --text "Landlord taped the notice to the door" \
  --status ALLEGATION --date 2026-03-14 \
  --source Filings/complaint.pdf@p.3 --quote "taped a notice to the door on March 14"
python3 matter.py fact date ~/cases/my-case a_… --date 2026-03 --approx   # date a fact you already have
python3 matter.py fact date ~/cases/my-case a_… --clear                   # take it off the timeline
python3 matter.py timeline ~/cases/my-case [--from 2026-03] [--to 2026-06] [--out TIMELINE.md]
python3 matter.py fact add ~/cases/my-case --text "Notice posted" --status ALLEGATION --date 2026-03-16 \
  --event "notice served" --source Evidence/log.txt@L12-L14 --quote "posted the notice on March 16"
python3 matter.py timeline ~/cases/my-case --conflicts          # only the events whose dates disagree
python3 matter.py timeline ~/cases/my-case --label allegation    # or --doc Filings/complaint.pdf, --hypotheses
```

- **Add a dated fact in the browser.** Under **Facts**, enter the date and optionally
  the end date. Reuse an event name to compare two accounts of the same event.
  Select the document, enter a location such as `p. 4` for PDF or `L3-L5` for text,
  and paste the exact words. Choose **Add fact** to see it on the timeline.
  Hypotheses stay off this timeline. To practice, try the two dated sources in a new
  `/matter demo` case.
- **Open a cited passage.** In the local browser choose **Facts → Timeline**, then a source.
  A PDF citation opens the original page alongside selectable text. A text or Markdown citation
  opens numbered lines in context. The reader checks the registered fingerprint each time.
  PDF previews label registered text copies and indexed text. If the page counts
  disagree, the reader tries the physical PDF pages. If it cannot confirm a page,
  check the original image. A quote spanning two pages is flagged for review.
  Highlighting identifies a unique passage in the displayed text. If the quote is on a
  different page or line, follow **Open match** to inspect it. **Back to timeline** returns
  to the citation. Supported locations are one physical PDF page or a text line or range.
- **Dates** are `YYYY-MM-DD`, `YYYY-MM` or `YYYY`, only as precise as a source is.
  `--date-end` makes a range, `--approx` marks "on or about", and `--inferred`
  marks a date worked out rather than stated by any source. A month sorts before
  the days of that month. `--from`/`--to` keep facts whose dates overlap the window.
- **Quotes** pair with sources in order: the first `--quote` belongs to the first
  `--source`. A quote on a source that can't be resolved refuses the whole fact.
  When the date is on a different page from the event (a dated cover letter),
  cite that page as a second source with its own quote; both are checked.
- **Line cites.** A text or Markdown file is cited by line: `@L12`, `@L12-L14` or
  `@lines 12-14`, counted in the file as registered. If the words are on other
  lines the timeline names them (`⚠ words on L40-L41`), and a cite past the end
  of the file says how many lines it has. Because a changed file can't be
  checked, a line cite can't silently drift.
- **Events and conflicts.** `--event "notice served"` names the happening a fact
  dates. Facts that share an event and whose dates don't overlap are listed
  under "Dates that disagree", each side with its label and sources; a range
  that covers the other date is not a conflict. The timeline never picks a
  side. `fact date <dir> <a_id> --event NAME` renames the event alone.
- **What each row shows.** How many documents back the fact ("2 documents: …").
  Hypotheses are left out unless you pass `--hypotheses` or `--label hypothesis`;
  the timeline says how many it left out.
- **Checks** run when the timeline is shown, never stored, so editing a file
  after the fact was saved can never keep an old ✓. ✓ the words are on the cited
  page, paragraph or lines; ⚠ they are elsewhere in the document (named); ✗ not
  found; · can't check (file changed, missing, or no text); – no quote saved. A
  locator that is none of those (a heading, "Tier 1 #6") gets a search of the
  whole document. A ✓ means the words are in the document, not that the fact is
  true.
- Over MCP: `matter.fact_add` takes `date`, `date_end`, `approximate`, `inferred`
  and `quotes` (parallel to `sources`); `matter.fact_date` and `matter.timeline`
  (read-only). In Hermes: `/matter timeline [from DATE] [to DATE]`, and `/matter`
  status says how many facts are dated, how many dates disagree and how many
  sources have no quote to check. `/matter timeline` takes `conflicts`,
  `hypotheses`, `from DATE`, `to DATE`, `label LABEL` and `doc FILE`; the MCP and
  Hermes tools take the same as `conflicts`, `hypotheses`, `from`, `to`, `label`,
  `doc`, and `event` on `fact_add` / `fact_date`.

## Deadlines and subcases

```bash
python3 matter.py deadline list ~/cases/my-case            # open dates already past are marked ⚠ OVERDUE
python3 matter.py deadline list ~/cases/my-case --owner theirs   # only what the other side must do
python3 matter.py watch ~/cases/my-case                    # overdue, due in 0/1/3/7 days, changed files
python3 matter.py deadline ics ~/cases/my-case --out deadlines.ics   # calendar file, reminders 7/3/1 days before
python3 matter.py deadline update ~/cases/my-case d_abc123 --owner theirs --reason "their answer, not ours"
python3 matter.py deadline update ~/cases/my-case d_abc123 --state superseded \
  --reason "extension granted by text-only order" --source Filings/docket_sheet.pdf@entry-27
python3 matter.py holiday year ~/cases/my-case --year 2026 --jurisdiction "Example State" \
  --source Research/state-holidays-2026.pdf@p.1      # after adding each state holiday with holiday add
python3 matter.py trigger add ~/cases/my-case --label "Reply brief" --days 7 \
  --waits-on "the response to the motion is served" --rule "L.U.Civ.R. 7(b)(4)" --owner ours
python3 matter.py trigger fire ~/cases/my-case t_abc123 --on 2026-11-02 --service ecf \
  --source Filings/response.pdf@p.1 --reason "response filed and served through ECF"
python3 matter.py subcase init ~/cases/my-case Related-Claim --title "Related state-court claim"
python3 matter.py fact add ~/cases/my-case/Subcases/Related-Claim --text "…" --status documented-fact \
  --source parent:Media/article.html@para3
```

Every deadline change needs a reason and is recorded in `events` with who made
it. A deadline's owner says who must act by it: `ours`, `theirs` (the other
side) or `court`. It is unset unless you give `--owner` to `add` or `update`, and
`list` prints `owner=` only when it is set.

A trigger is a deadline that waits on an event, such as "7 days after the
response is served". It has no date until `trigger fire` records when the event
happened and how the paper was served. Fire then counts the days under Fed. R.
Civ. P. 6(a)(1): it skips the trigger day, counts every day, and runs past a
Saturday, Sunday or legal holiday. Under 6(d) it adds 3 days only for service by
mail, by leaving the paper with the clerk, or by other consented means, then
rolls again. It inserts one ordinary deadline, `working-estimate/unverified`,
and records every counting step in `events`, so check the count before you
mark it verified. `--dry-run` shows the count and writes nothing. It also takes
a date after today, so you can see what an order entered that day would make
due; without it, `fire` refuses a date after today.

Legal holidays are the federal holidays of 5 U.S.C. § 6103, computed with the
weekday observed for one on a weekend, plus the days you record with a source:
state holidays, days the President or Congress declares, and days the clerk's
office was inaccessible (6(a)(3)). Record each state holiday that is not
already a federal one with `holiday add`, then say the year is complete with
`holiday year`; a count refuses any year without that record. Backward counts
("7 days before the hearing") and the hour a day ends (6(a)(4)) are not
computed.
`deadline list` shows waiting triggers after the dated rows.

A subcase is its own matter under `Subcases/<slug>/` with a `matter.json`
pointing at its parent. The parent's `ingest` stops at any folder holding its
own `.matter/`. A subcase cites the parent's documents in place as
`parent:<rel_path>`, re-hashed against the parent on every use and never
copied. `status` on the parent lists its subcases and their overdue deadlines.

## Command index

Every `matter.py` command, and every `/matter` command in Hermes, with where it is
explained. `matter.py <command> -h` prints its options.

| Command | What it does | Example or section |
|---|---|---|
| `matter.py init` · `ingest` · `verify` | make a case folder, register its files with a hash, re-check them | [Quick start](#quick-start) |
| `matter.py status` | documents by kind, facts, open deadlines, unverified authorities, how many facts are dated | `python3 matter.py status ~/cases/my-case` |
| `matter.py fact add` · `fact list` · `fact date` | labeled facts with their sources; `list` shows each with its sources and author | `python3 matter.py fact list ~/cases/my-case`; [Case timeline](#case-timeline-dated-facts) |
| `matter.py timeline` | dated facts oldest first, each quote checked now | [Case timeline](#case-timeline-dated-facts) |
| `matter.py amend add` · `list` · `set` | changes queued for the next amended pleading | [Changes for the next amended pleading](#changes-for-the-next-amended-pleading) |
| `matter.py conduct add` · `list` · `set` · `export` | a log of what the other side did, each entry tied to a document and its exact quote; a table to download | [Conduct log](#conduct-log-what-the-other-side-did-with-sources) |
| `matter.py brief check` | check a draft's record cites, quotations and authorities | [Checking a brief](#checking-a-brief-before-it-is-filed) |
| `matter.py formbook caption` · `formbook export` | a brief-checked draft as the input of a formbook court template (S.D. Miss. motion brief); renders nothing | [Formatting a brief](#formatting-a-brief-for-the-court-formbook) |
| `matter.py privacy check` | Rule 5.2 filing privacy check, masked report | [Rule 5.2](#checking-a-filing-for-private-information-rule-52) |
| `matter.py cite extract` · `list` · `lookup` | cites found in a document; case cites checked on CourtListener | [Citations](#citations-and-stages-v02-rfc-0001), [cited cases](#checking-that-cited-cases-exist) |
| `matter.py city` | set the case's city for city code cites; `--list` finds a code | `python3 matter.py city ~/cases/my-case TX-AUSTIN`; [City code cites](#city-code-cites) |
| `matter.py docket suggest` · `authority add` · `check` · `import` | docket entries and the authority ledger behind brief check | `python3 matter.py authority add ~/cases/my-case "Bell Atl. Corp. v. Twombly, 550 U.S. 544 (2007)"` logs a cite as unverified; [Checking a brief](#checking-a-brief-before-it-is-filed) |
| `matter.py stage` · `pages` | move an authority through its stages; page text of a document | [Citations](#citations-and-stages-v02-rfc-0001), [Document extraction](#document-extraction-and-locators-rfc-0004-rfc-0005) |
| `matter.py rules build` · `attach` · `checked` · `list` · `show` · `stale` | court rules packs attached to a case; `list` names the attached packs | `python3 matter.py rules list ~/cases/my-case`; [Court rules](#court-rules-attached-to-a-case) |
| `matter.py deadline add` · `list` · `update` · `ics` | deadlines with owner, confidence and a reason for every change | [Deadlines](#deadlines-and-subcases) |
| `matter.py trigger add` · `fire` · `list` · `withdraw` | deadlines that wait on an event; `withdraw` needs a reason | `python3 matter.py trigger withdraw ~/cases/my-case t_abc123 --reason "motion withdrawn"`; `trigger list --all` shows fired and withdrawn ones |
| `matter.py holiday add` · `year` · `list` | legal holidays for day counts | `python3 matter.py holiday list ~/cases/my-case --year 2026` |
| `matter.py subcase init` · `party add` · `party list` | subcases; the case's parties | [Deadlines and subcases](#deadlines-and-subcases), [Custodian correspondence](#custodian-correspondence) |
| `matter.py watch` | overdue and soon-due deadlines and changed files, now | [Deadlines](#deadlines-and-subcases) |
| `matter.py packet` | the counsel packet at 30s, 3min or 15min | [Quick start](#quick-start) |
| `matter.py correspondence add` · `list` · `render` · `manifest` · `export` · `status` | custodian notices; `render` prints one notice's packet, `manifest` its hashes for review before signing | `python3 matter.py correspondence render ~/cases/my-case "$notice"`; [Custodian correspondence](#custodian-correspondence) |
| `matter.py capture` | save a web page into the case with a hash | [Capturing a web page](#capturing-a-web-page) |
| `matter.py courtlistener on` · `off` · `status` · `key` | case law lookups for a case, and the saved key | [Case law lookups](#case-law-lookups-courtlistener) |
| `matter.py search` | search CourtListener's case law, or with `--dockets` its docket entries (RECAP), unless a person turned search off for the case | `python3 matter.py search ~/cases/my-case "inherent authority docket" --limit 5` · [Searching docket entries](#searching-docket-entries-recap) |
| `matter.py research log` · `list` · `save` · `leads` · `due` · `set` · `where` | the case law research log and saved leads | [Case law research log](#case-law-research-log) |
| `matter.py consent propose` · `activate` · `decline` | network grants: an agent can only propose (inert); a person activates or declines | `python3 matter.py consent decline ~/cases/my-case --scope statute-lookup`; [Hermes plugin](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter) |
| `matter.py outreach add` · `edit` · `log` · `withdraw` · `board` · `due` · `thread` · `script` · `posture` · `set` · `email` · `mail` · `review` · `efforts` | lawyer outreach: every attempt, what is next, drafts you send yourself, replies from your mailbox, the efforts list for a motion to appoint counsel | [Finding a lawyer](#finding-a-lawyer-outreach-log) |
| `matter.py outreach draft` · `manifest` · `send` · `respond` · `ledger` · `import` · `shortlist` · `candidates` | the earlier batch flow (shortlist, approval manifest, `nosend` outbox) | [RFC 0002](../rfcs/0002-counsel-outreach.md) |
| `matter.py ui` | the browser screen, on this computer only | [Using the kit without a terminal](#using-the-kit-without-a-terminal) |
| `/matter` · `/matter status` · `/matter deadlines` | status and deadlines in Hermes | [Hermes plugin](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter) |
| `/matter intake` · `/matter init` · `/matter demo` | first steps, a new case, a practice case | [Hermes plugin](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter) |
| `/matter check <draft>` · `/matter grant` · `/matter packet` | cites and quotations in a draft; what is sent; the counsel packet | [Hermes plugin](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter) |
| `/matter timeline` | the case timeline | [Case timeline](#case-timeline-dated-facts) |
| `/matter city` | set or clear the case's city (`/matter city TX-AUSTIN`, `/matter city clear`) | [City code cites](#city-code-cites) |
| `/matter watch` · `/matter calendar` | Deadline Watch and the `.ics` export | [Hermes plugin](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter) |

## Skills

`skills/matter-kit/SKILL.md` teaches agents the operating discipline: the five
epistemic labels, media-before-strategy rule, citation-verification habit,
date-discrepancy preservation, and the folder taxonomy. Copy or symlink it into
your agent's skill directory:

```bash
ln -s /path/to/matter-kit/skills/matter-kit ~/.hermes/skills/matter-kit
```

`skills/case-intake/SKILL.md` is a first interview, one question at a time, that records what the
person says as facts with no source and ends with `/matter intake`.

### Contract and invoice audits

Two more skills work on business papers rather than a case folder. Hermes registers them with
the plugin as `corpus-open:contract-auditor` and `corpus-open:invoice-auditor`; in another agent,
copy the folder into its skills directory. Each SKILL.md loads its checklists and templates only
when a step needs them. Nothing is signed, paid or approved.

What stays on this computer, and what decides it:

| Part | Guarantee |
|---|---|
| `scan_contract.py`, `audit_invoices.py` | Standard library only; no network client; the only program run is `pdftotext`. They read the files named and write only under `--out`. |
| The model reading the papers | Local only if Hermes runs a local model (and a local vision model for photos and scans). A hosted model receives what it reads. |
| The citation guard (`transform_llm_output`) | Runs on every reply, audits included. With a case folder and `citation_guard: lookup`, bare statute and case cites in a reply, and section numbers written like `§9.4`, are looked up as in [Network calls](#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter); with `local`, `off` or no case folder, nothing is sent. |

Step 0 of each skill tells the person where the last two send the paper's text before any paper
is opened, then goes on without waiting; it stops before opening the paper if the person says to
stop, to switch to a local model or to change the setting. The summary's "Reviewed on" line says
where the audit ran. A code-level block (for example, the guard skipping lookups while an audit
skill is loaded) is not in place.

- **`skills/contract-auditor/`** reads a contract (`.md`, `.txt`, `.docx`, a PDF with a text
  layer, or a photo the model reads first) and writes `<contract>-risk-summary.md`: each finding
  with a severity, the exact clause and its line, what it means, and a suggested redline.
  `scripts/scan_contract.py` does the first pass with code and reports candidates, not
  conclusions: where the renewal, liability, indemnity, IP, fee and termination clauses are, the
  parties a cap, an indemnity or an assignment seems to name, and which usual protections are
  absent. It gives a notice deadline only when the effective date, the first term (or an explicit
  end date) and a calendar-day notice period each have one reading, and lists the line of each so
  the model can check them; business days, notice windows and ambiguous terms get no date. Quotes
  longer than 600 characters end in `[…]`; `--find WORD` prints every line of the same extracted
  text holding a word, which is also how a missing protection is searched for in a PDF or DOCX.
  Limits: 50 MB per file and per DOCX part, 3 million characters of text, 120 seconds for
  `pdftotext`. `references/clause-checklist.md` holds the severity tables,
  `references/redline-library.md` the starting redlines, `templates/risk-summary.md` the format.
- **`skills/invoice-auditor/`** has the model copy each invoice, exactly as printed, into JSON
  (`templates/invoice.schema.json`), and optionally a contract's rate table into
  `templates/rate-card.schema.json`. `scripts/audit_invoices.py` then does all the arithmetic in
  exact decimals: line math, subtotal, tax, total and balance, repeated lines, repeated invoice
  numbers and dated charges across a folder, changed payment details, prices above the rate card,
  quantity caps per invoice or per calendar month across invoices (`cap_period`), missing fields,
  and text on an invoice aimed at an AI. Prices are compared only when the currency, vendor and
  unit match; otherwise the check says why it did not run. Money is reported per currency in two
  columns that never overlap: overbilling on charges billed once, and possible repeat charges. A
  check that could not run is `NOT CHECKED`, never `OK`. Numbers must be whole tokens in one of
  the documented forms (`1,950.00`, `$1,950.00`, `1,950.00 USD`, or `1.950,00` with
  `"decimal_comma": true`); anything else stops the run with exit 2 and the file and field. Text
  cells in the CSV that a spreadsheet would run as a formula get a leading apostrophe. With
  `--sources <folder>` the summary compares the folder's files with the extractions'
  `source_file`. Limits: 5 MB per extraction, 1,000 extractions, 5,000 lines per invoice. Exit
  status: 0 ran, 2 bad input, 3 the report could not be written. It writes
  `invoice-audit/audit-summary.md` and `invoice-audit/audit-ledger.csv`.
  `references/audit-checks.md` explains every check code and its usual false alarms.

```bash
python3 skills/contract-auditor/scripts/scan_contract.py demo-audit/contracts/vendor-services-agreement_synthetic.pdf
python3 skills/invoice-auditor/scripts/audit_invoices.py tests/fixtures/audit/INV-2026-1130.json \
  --rates tests/fixtures/audit/rates.json --out /tmp/invoice-audit
```

The scripts are tested on the synthetic demo papers (`tests/test_audit_skills.py`). A full run of
either skill with a local model has not been recorded yet.

The scripts need Python 3.9 or newer and the standard library; PDFs also need `pdftotext`
(Poppler). `demo-audit/` holds a synthetic contract and invoice with planted mistakes; the answer
key is in [audit-demo.md](audit-demo.md). These skills are not legal, accounting or tax advice.

## Design rules

1. **Plain files + SQLite.** No server, no lock-in; any agent can read the store.
2. **Sources immutable.** Everything derivable lives in `.matter/`; originals never change.
3. **Labels are enforced, not suggested.** Unsupported assertions render `[UNSUPPORTED]`.
4. **Read-mostly MCP.** Agents register facts and render packets; humans act.
5. **Adverse facts are first-class.** A packet that hides them is worthless and dishonest.

## Running the tests

GitHub Actions is turned off for this repository, so there is no live CI status: the badge on
the README says so instead of showing a stale result. Before you push, run the local gate, with
Python 3.10 or later and nothing to install:

```
scripts/check.sh
```

It runs what CI would: every test, with `ResourceWarning` as an error, then `scripts/leak_scan.py`
over the working tree and over the commits your branch adds to `origin/main` (`CHECK_BASE` names
another base). Any `ResourceWarning` in the test output fails it, because an unclosed sqlite
connection, file or socket is reported when it is collected, which cannot fail the test that
left it open. `--no-range` skips the commit scan and `--no-tests` skips the tests. The sample
hook `scripts/pre-push.sample` runs it on every push once you copy it into `.git/hooks/pre-push`
(its header says how).

To run only the tests:

```
python3 scripts/run_tests.py
```

That runs each test file in its own process, one per CPU at a time, and prints one summary: about
80 seconds on four cores, against about 265 seconds for the same tests run one after
another. It runs every test the serial command runs, file by file, exactly as
`python3 -m unittest discover -s tests -p <file>` would; `-j N` sets how many run at once and
`-v` prints each file's output. The serial command, `python3 -m unittest discover -s tests`,
still works.

`.github/workflows/ci.yml` still describes the CI run (Python
3.10 to 3.12, plus the leak scan) for when Actions is turned back on.

## Status

Version 0.9.0 (see [CHANGELOG.md](../CHANGELOG.md)). Still young: the case store's schema may
change between versions; file hashing is stable.

License: Apache-2.0. Not affiliated with any bar association; nothing here is
legal advice or a substitute for a licensed attorney.

Built while running [Corpus](https://corpuslaw.us). The kit is free and local;
optional `law.*` search against Corpus is the only paid hook, never required
to organize a matter.
