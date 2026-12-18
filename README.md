# Corpus Open

**Your AI made up a case. Corpus Open catches it before the judge does.**

A [Hermes Agent](https://hermes-agent.nousresearch.com) plugin for people handling their own
court case. It checks every citation and quotation your AI writes, protects the documents you
have filed, and keeps your deadlines in front of you. Your case file stays on your computer.

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Tests: run locally, CI is off](https://img.shields.io/badge/tests-run%20locally%2C%20CI%20is%20off-lightgrey.svg)](docs/reference.md#running-the-tests)
[![Listed on mcpservers.org](https://mcpservers.org/badge.svg)](https://mcpservers.org/servers/teakesdev/corpus-open)

<p align="center">
  <img src="docs/media/banner.png" alt="Corpus Open for Hermes. Catches made-up citations before the judge does." width="100%">
</p>

Corpus Open organizes a case. It is not a lawyer, and nothing it says is legal advice. It never
files, sends or contacts anyone, and it never changes a source document.

## Try it in two minutes

You need [Hermes Agent](https://hermes-agent.nousresearch.com) 0.21.6 or newer. In a terminal:

```sh
hermes plugins install teakesdev/corpus-open --enable
```

Then, in Hermes, type these two lines:

```
/matter demo
/matter check Drafts/response_draft_synthetic.md
```

`/matter demo` makes a practice case in `~/cases/corpus-open-demo`. Nothing in it is real. Its
draft has three planted mistakes: a case that does not exist, a quotation that is not in the
record, and a real quotation cited to the wrong page. `/matter check` finds all three. It needs
no account and no key. With citation checks set to local, `...` stands for the draft's two real
cites and the notes under them:

```
Citation check: 1 flagged · 2 not looked up
- ⚠ NO SUCH VOLUME · Harlow v. Demo Freight Lines, Inc., 812 F.4th 1099: F.4th has no volume 812 (it had about 161 volumes in November 2025). This cite is likely made up or mistyped. Check it by hand.
...
Quotations and page cites: 2 of 3 to fix
- ⚠ not found: “the plant manager ordered the file changed to hide the firing.” (Doc. 12 at 3) is on no page of Filings/12-declaration_synthetic.md
- ⚠ wrong page: “No one at that meeting gave a reason for the termination.” (Doc. 12 at 3) is really at p. 2
- ✓ exact: “Plaintiff received no written warnings before January 5, 2026.” (Doc. 12 at 2) is at p. 2
```

<p align="center">
  <img src="docs/media/01-matter-check.png" alt="/matter check in the Hermes terminal with a CourtListener key: the made-up case NOT FOUND and flagged as an impossible volume, Ashcroft v. Iqbal FOUND, the statute IN CORPUS, and the two bad quotations caught" width="100%">
</p>

Next, ask the agent to add a quotation from Doc. 12 to the draft. If the words are not in that
document, the write is refused before it happens.

<p align="center">
  <img src="docs/media/02-quote-guard-refused.png" alt="Hermes reports that the quote check blocked the write: the quoted words are on no page of Doc. 12, and the draft is unchanged" width="100%">
</p>

When you are ready for your own case, type `/matter init ~/cases/my-case`. It makes the folder
and says what to do next: copy your papers into it, then say "register my files".

### Check real cases too (free key)

Case cites are checked against [CourtListener](https://www.courtlistener.com), which needs a
free key:

1. Get a key at <https://www.courtlistener.com/profile/api/>.
2. Add it in Hermes, never in a chat. In Hermes Desktop: Settings > Plugins > corpus-open >
   `courtlistener_token`. In a terminal: `hermes config set COURTLISTENER_TOKEN <your key>`.

Statute and code cites are checked on [Corpus](https://corpuslaw.us) with no key, up to 250
lookups a month from one network. A free Corpus key from <https://corpuslaw.us/settings> raises
that; it goes in the same place (`corpus_api_key`, or `hermes config set CORPUS_API_KEY <your
key>`).

`/matter grant` shows where the key goes, what is sent, and how to turn each check off.

## What it does that a prompt cannot

A prompt asks the AI to be careful. These run on every turn whether the AI remembers or not,
because Hermes runs them and the model cannot skip them:

- **After every reply, each citation is listed with what the sources hold.** Case cites are
  looked up on CourtListener, and statute and code cites on [Corpus](https://corpuslaw.us). A
  case cite whose volume, year or page cannot exist is flagged on your own computer, with no
  lookup at all.
- **Before the AI writes to a draft in your case folder, each quotation is checked against the
  document it cites.** A quotation that is not there, or is on a different page, stops the
  write, and the AI is told where the words really are.
- **The AI cannot quietly overwrite a document you registered.** Its file tools are refused
  when they aim at one, and a terminal command that looks like it would change one is put to
  you for approval first. This catches mistakes; it is not a sandbox.
- **At the start of every session, your deadlines go to the AI first**, overdue ones on top.
  Deadline Watch can also send them to you each morning through Hermes, with no model in
  between.

It also adds fifteen tools for the case folder (facts labeled with their sources, a dated case
timeline, deadlines, a
brief check, a filing privacy check for Social Security, birth-date and account numbers and
minors' names, a packet for a lawyer who might take the case, court rules, file fingerprints),
the `/matter` command, and a Case pane in Hermes Desktop. The details are under
[Hermes plugin](docs/reference.md#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter)
in the reference.

<p align="center">
  <img src="docs/media/05-case-pane.png" alt="The Case pane in Hermes Desktop: source files intact, 3 documents, 4 facts with 1 lacking a source, and two deadlines, one passed" width="49%">
  <img src="docs/media/04-deadlines.png" alt="/matter deadlines in the Hermes terminal: one overdue deadline and one due next week, both marked unverified" width="49%">
</p>

## What leaves your computer

Only bare citations, and only to check them:

| Goes to | What is sent | When |
|---|---|---|
| CourtListener | case cites such as `556 U.S. 662` | only after you add your free key |
| Corpus (corpuslaw.us) | statute and code cites such as `42 U.S.C. § 2000e-3(a)`, one per request | by default; no key needed |
| Corpus (corpuslaw.us) | city code cites such as `Austin City Code § 25-2-551`, one per request, with the city's Corpus code (`TX-AUSTIN`) | by default, only when the cite names the city or you set the case's city (`/matter city TX-AUSTIN`) |

No reply text, facts, file names or documents are sent. Every request is logged in your case
folder (`.matter/egress.jsonl`). You can turn each check off for a case from a terminal, and
off sticks: no tool and no AI can turn it back on. Setting `citation_guard` to `local` keeps
every cite on your computer in every case. Case law search (`matter.search`), which sends the
words your agent searches for, is on for every case once a key is saved, and `courtlistener off`
turns it off with the case cites. Deadline Watch sends the case folder's name and your
deadline names and dates through Hermes, and only if you create that job. The full table is
under
[Network calls](docs/reference.md#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter).

The contract and invoice audit scripts make no network calls. A whole audit stays on your
computer when the model runs there too and `citation_guard` is `local` or `off` (or no case
folder is set); each audit skill tells you which before it opens a paper. With a hosted model,
that model's provider receives the paper's text.

## What the labels mean

| Label | What it means |
|---|---|
| `FOUND` | CourtListener holds an opinion at that cite. |
| `NOT FOUND` | CourtListener holds nothing at that cite. Check it by hand before relying on it. |
| `NAME DIFFERS` | CourtListener holds an opinion at that cite under a different name from the one written. |
| `NO SUCH VOLUME`, `YEAR DOES NOT FIT`, `NO SUCH PAGE` | The cite cannot exist as written. Found on your computer, with no lookup. |
| `IN CORPUS` | Corpus holds a section with that exact cite. For a city code cite: Corpus holds a section with that number in that city's code, and the block names the city. |
| `NOT MATCHED IN CORPUS` | Corpus returned no section with that exact cite. It may be cited in another form. |
| `NOT LOOKED UP` | Nothing was checked, and the block says why. |

Found means a source holds something at that cite. It does not mean the source says what your
draft says, that it is still good law, or that a pin cite is right. Read the source before you
rely on it.

## Use it without Hermes

Corpus Open also works with no Hermes: as a **Claude plugin** (Claude Code and Claude Desktop),
from a terminal, in a browser on your own computer, or through any MCP client (Codex and others).

### Claude Code and Claude Desktop (plugin)

Install directly from this repository without editing a JSON settings file by hand (needs Python
3.10 or newer):

```text
/plugin marketplace add teakesdev/corpus-open
/plugin install corpus-open@corpus-open
```

In **Claude Desktop**, open **Plugins → Add → Add marketplace → Add from a repository**, enter
`teakesdev/corpus-open`, and install `corpus-open` (requires a Claude plan/org that permits custom
marketplaces; manual `claude_desktop_config.json` setup still works on every plan).

Configure your case folder and optional CourtListener key via `/plugin configure corpus-open` (or
the plugin's settings panel in Claude Desktop; the key is marked sensitive so Claude stores it in
system credential storage instead of plain JSON):

- **How the case folder (`MATTER_DIR`) is chosen:** if you set `case_folder` (or `MATTER_DIR`),
  the server uses that existing folder (and refuses to create a fresh store directly inside your
  home directory or filesystem root). If you leave it unset, Claude Code uses your current project
  folder **only when `.matter/` already exists there**; otherwise tools that need a case store
  refuse cleanly without creating `.matter/` somewhere surprising. Claude Desktop has no project
  folder, so set `case_folder` in plugin settings.
- **Python 3.10+ check:** if Claude launches macOS's built-in Python 3.9 (`/usr/bin/python3`),
  `matter-mcp.py` automatically hands off to an installed Python 3.10+ interpreter if one is
  present, or exits with a plain-English message pointing to `https://www.python.org/downloads/`.
- **What the plugin adds in Claude Code:** all 29 `matter.*` MCP tools, all four skills
  (`matter-kit`, `case-intake`, `contract-auditor`, `invoice-auditor`), plus Claude Code hooks:
  `PreToolUse` runs the **source guard** (blocks `Write`/`Edit`/`MultiEdit`/`NotebookEdit` on
  registered sources and `.matter/`, asks approval on `Bash` writes) and the **quote guard**
  (blocks draft writes with unverified or wrong-page quotations), and `SessionStart` injects the
  **deadline brief** (read-only) when an initialized case is active.
- **What stays Hermes-only:** the automatic **per-reply citation guard** appended beneath every
  reply (Claude has no output-transform hook that forces a plugin-authored block under replies),
  **statute and code citation checks on Corpus** (`corpuslaw.us`), offline impossible-volume
  flags (`NO SUCH VOLUME`) on replies, the `/matter` slash commands, Deadline Watch morning cron,
  and the Hermes Desktop Case pane. In **Claude Desktop**, only the MCP tools and skills run (not
  Claude Code hooks; Claude Desktop has no built-in local file-write tools unless you add another
  filesystem connector). Ask Claude to run `matter.brief_check` or `matter.cite_lookup` before
  relying on a draft.

### Terminal and local browser

```sh
python3 matter.py init ~/cases/my-case
python3 matter.py ingest ~/cases/my-case     # fingerprint and register every file
python3 matter.py verify ~/cases/my-case     # re-check every file; fails if one changed
python3 matter.py ui ~/cases/my-case         # the same case in a browser, on this computer only
```

Other MCP clients (such as Codex) get the same 29 tools from `matter-mcp.py`, where the AI decides
when to call them and no hooks run on their own.

In the local browser, open **Review an order** to register a scheduling order, read each page,
and save its stated dates. Each date saved this way links from **Deadlines** back to the original page.
PDF review uses Poppler on your computer. Plain text and Markdown work without it.

## Contract and invoice audits, private by default

Corpus Open also ships two skills for business papers. They work with any model, and a small
local one such as Qwen running in Hermes keeps up, because every date and every sum is done by a
small script, not by the model's own arithmetic. The scripts read and write files on your
computer and make no network calls, with no key and no account. A client contract or a vendor's
bill stays on your computer when two more things hold, and before it opens anything each skill
tells you whether they do, then goes on (tell it to stop, and it stops):

- the model reading the papers (and, for photos and scans, the one reading images) runs on your
  computer, not a hosted service;
- Corpus Open's `citation_guard` is `local` or `off`, or no case folder is set. With a case folder
  and `lookup`, a bare statute or case cite in a reply, such as one quoted from a contract, is
  looked up as described in the table above, and so is a section number written like `§9.4`.

What the skills do:

- **contract-auditor** reads an NDA, a SaaS or vendor agreement, a master services agreement or a
  freelance contract and writes a risk summary: auto-renewal traps (with the date notice is due,
  when the contract states it plainly enough to count), uncapped or one-sided liability and
  indemnity, ownership of the work you pay for, fee increases, termination rights and missing
  protections. The scan points at candidate clauses; the model reads each one before it becomes a
  finding with a severity, the exact clause and its line, what it means, and a suggested redline.
- **invoice-auditor** reads one invoice or a folder of them, PDFs or photos, and checks the line
  math, subtotal, tax and total, repeated lines and invoices, changed payment details, and prices
  and caps from your contract's rate card. Money is reported per currency, with overbilling kept
  apart from possible repeat charges, and a check that could not run is marked not checked. It
  writes a summary and a CSV ledger you can open in any spreadsheet.

So far the scripts are tested on the synthetic practice papers; a full run with a local model has
not been recorded yet.

Once the plugin is installed, ask in plain words:

```
Audit this contract before I sign it: ~/Documents/vendor-msa.pdf. I'm the customer.
Check the invoices in ~/Documents/invoices against the rate schedule in that contract.
```

Practice papers with planted mistakes are in [`demo-audit/`](demo-audit/). Neither skill sends,
signs, pays or approves anything, and neither is legal, accounting or tax advice. Details:
[Contract and invoice audits](docs/reference.md#contract-and-invoice-audits) in the reference.

### Forming the business itself

Corpus also forms companies. The [Corpus plugin for Hermes](https://github.com/teakesdev/corpus-hermes)
(`hermes plugins install teakesdev/corpus-hermes --no-enable`, then `hermes plugins enable corpus`)
lets your agent run the intake for an LLC or a nonprofit and hands you a prefilled link to review
and pay; it can also run Corpus's free law scan. To start with no install, the free
[Formation Autopilot](https://corpuslaw.us/autopilot) is a founder intake that begins with a
checklist and needs no account, card or commitment.

## Reference

Everything else is in **[docs/reference.md](docs/reference.md)**:

- [Quick start](docs/reference.md#quick-start) and
  [using the kit without a terminal](docs/reference.md#using-the-kit-without-a-terminal)
- [MCP server](docs/reference.md#mcp-hermes--claude-desktop--codex--anything) and
  [Claude plugin](docs/reference.md#claude-plugin-claude-code-and-claude-desktop) for Claude Code,
  Claude Desktop, Codex and other clients
- [Hermes plugin](docs/reference.md#hermes-plugin-citation-guard-source-guard-deadline-brief-deadline-watch-matter): every
  setting, command and network call
- [Checking a brief before it is filed](docs/reference.md#checking-a-brief-before-it-is-filed) and
  [checking that cited cases exist](docs/reference.md#checking-that-cited-cases-exist)
- [Checking a filing for private information](docs/reference.md#checking-a-filing-for-private-information-rule-52)
  (Rule 5.2: Social Security, birth-date and account numbers, minors' names)
- [The case timeline](docs/reference.md#case-timeline-dated-facts): dated facts, each quote checked
  against its document, and dates that disagree
- [City code cites](docs/reference.md#city-code-cites) such as `Austin City Code § 25-2-551`,
  checked on Corpus
- [Case law lookups](docs/reference.md#case-law-lookups-courtlistener),
  [court rules](docs/reference.md#court-rules-attached-to-a-case) and
  [deadlines](docs/reference.md#deadlines-and-subcases)
- [Contract and invoice audits](docs/reference.md#contract-and-invoice-audits), offline, and the
  [demo answer key](docs/audit-demo.md)
- [Command index](docs/reference.md#command-index): every `matter.py` and `/matter` command
- [Design rules](docs/reference.md#design-rules) and [status](docs/reference.md#status)

The code, the command-line tool and the skill are still named `matter-kit`, the project's
first name. Live case files never belong in this repository.
