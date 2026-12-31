# Corpus desktop app with an assistant: design

**Date:** 2026-12-29 · **Author:** Claude (Fable 5.2), for ty · **Tier:** Large because it is a new subsystem and creates a new distribution contract (signed installers and an update feed)

**Status:** approved by ty on 2026-12-29 ("ok sounds good ... Start task 1"). Not reviewed by a reviewer seat.

## 1. Problem and intent

Corpus Open works today for people who can install Python, run a terminal command and set up an AI agent themselves. ty wants people who aren't typical AI users to be able to use it: one app they download and open, which shows the case UI we already have in the browser beside an assistant that can work on the case.

ty's decisions on 2026-12-29: build on Hermes Agent without forking it; the model is whatever provider the user has, anything Hermes accepts, with Nous's free model as the default; the shell is Tauri 2. ty also asked whether a person who already has Claude Code or Codex could use that instead of installing Hermes. This design says yes, with one limit in §2.

## 2. Decision

Three pieces, each testable alone.

1. **Agent bridge, in matter-kit.** A standard-library client for the Agent Client Protocol (ACP, JSON-RPC over stdio), run by the existing local server. It starts one agent process per case session, hands it the Corpus MCP server (`matter-mcp.py`) at session start, streams the reply to the browser and answers the agent's permission requests.
2. **Assistant panel, in the browser UI.** A panel beside the case view in `app.js`, fed by a new streaming route in `webui.py`. It also works under plain `matter.py ui`.
3. **Tauri shell.** A native window on the local server, with a bundled Python that runs matter-kit. It starts and stops the server, installs Hermes the first time the assistant is turned on, and updates itself from a signed feed. Hermes stays out of the installer because its Python environment is 969 MB on ty's machine.

**ACP is the engine contract.** Adding an engine is a launch recipe, not new panel code.

| Engine | How it speaks ACP | Who pays for the model | Status |
|---|---|---|---|
| Hermes (default) | `hermes acp`, built in | Any Hermes provider. Nous's free tier needs no account and serves one model, `nous/welcome` | Task 3 |
| Codex | `codex-acp` from the ACP registry | The user's ChatGPT plan or API key. OpenAI documents a "Sign in with ChatGPT" path for other apps | Task 8, terms to confirm |
| Claude Code | `claude-acp` from the ACP registry, built on the Claude Agent SDK | An Anthropic API key or linked billing | Task 8 |

**The limit:** Anthropic's docs say that, unless previously approved, other developers may not offer Claude subscription login for products built on the Agent SDK. The Claude engine therefore takes an API key only, until Anthropic approves subscription use in writing. ty's decision (2026-12-29): a person who wants to use a Claude subscription is directed to the Hermes engine and attaches Claude there.

**Checks live in the bridge, so they apply to every engine.** The bridge refuses any permission request for a tool outside the Corpus set, and runs the quote and citation checks on each finished reply before the panel marks it checked. Under Hermes the existing plugin hooks (`pre_tool_call`, `transform_llm_output`) stay on as a second layer.

Contracts created: the ACP version the bridge speaks; an `/agent` route family on the local server; an engine settings file kept with the app, not in the case folder; the pinned Hermes version and a `corpus` Hermes profile; the update feed and its signing key.

## 3. Options considered

- **Fork Hermes Desktop.** Lost: upstream took about 23,000 commits between Nov 1 and Dec 7, so patches would not hold. Its Electron main process alone is 848 files.
- **Electron shell.** Lost: a much larger download (one comparison: 85 MB against 3 MB), and Chromium fixes become ours to ship. It is the fallback if the UI fails on Safari's engine.
- **Hermes's own gateway protocol.** Lost: richer, but Hermes-only, so Claude Code and Codex would each need a second client.
- **ACP client in the Tauri shell, in Rust.** Lost: the panel would not work in a plain browser, and the Python checks would sit a process away.
- **Recommended:** the three pieces above.

## 4. Failure modes

| What could go wrong | How a test catches it |
|---|---|
| The agent asks to run a shell command or use a tool outside the Corpus set | A scripted fake agent requests one. The bridge test asserts it is refused and nothing runs |
| A reply quotes words that are not in the record | The fake agent sends such a reply. The panel test asserts it is flagged, not marked checked |
| The agent process dies or hangs mid-reply | The fake agent exits or stalls. The test asserts the panel says so and the case UI still works |
| Case text reaches a model provider before the person agreed | Test asserts no agent process starts until the disclosure naming the engine and provider is accepted |
| A new Hermes release changes the protocol | A contract test runs `hermes acp` at the pinned version through initialize and session creation. The pin moves only when it passes |
| The UI breaks on Safari's engine or WebView2 | `tests/webui_js/practice.cjs` runs on Playwright WebKit as well as Chromium, plus a clean-machine check on Mac and Windows before each release |
| The assistant and a person write to the case at the same moment | A test races an MCP tool write against a browser write through the store's write transactions and asserts neither is lost |
| An update is tampered with | Tauri's updater refuses a bundle with a bad signature. Checked by hand with a wrongly signed build |

## 5. Cut line

Out of scope: forking or patching Hermes; installing Claude Code or Codex for someone who doesn't have them (an existing install only); phones and tablets; the shared private server; Linux packages; voice; any change to the Hermes plugin or the catalog entry.

Needs ty before the task it blocks:

- Task 3: whether Nous accepts another app defaulting to its free tier.
- Task 7: an Apple Developer Program membership ($99 a year) and a Windows signing certificate (price not checked).
- Task 8: OpenAI's terms for "Sign in with ChatGPT" in this app, and Anthropic's written answer on subscription use.

Not verified: that `hermes acp` under a locked profile behaves as its docs say; that `nous/welcome` can drive the Corpus tools well enough; that the UI passes on WebKit; that each engine sends a permission request for every tool call the bridge needs to refuse.

## 6. Tasks

Each task is its own PR.

1. Agent bridge: `matterkit/agentbridge.py`, a fake-agent fixture in `tests/`. Tests: stream, refusal, crash, stall.
2. Assistant panel: `/agent` routes in `matterkit/webui.py`, `webui_static/app.js`, `app.css`. Page tests and the disclosure test.
3. Hermes engine: `corpus` profile, launch recipe, pin. Contract test. ty runs the practice case on `nous/welcome`.
4. Reply checks in the bridge, reusing `matterkit/quotecheck.py` and the cite checks. Tests with the fake agent.
5. Tauri shell for Mac: new `shell/` folder, bundled Python. WebKit walkthrough and a clean-machine check.
6. Hermes install on first use, modelled on Nous's Hermes Setup (`apps/bootstrap-installer`, MIT). Tests for progress, failure and retry.
7. Signing and updates for Mac, then the Windows build. Clean-machine checks.
8. Codex and Claude Code engines, existing installs only. Fake-agent tests and one live run each.

Gate: `python -m unittest discover -s tests -v` and `python scripts/leak_scan.py --tree . --redact`

## 7. Addendum, 2026-12-31: what tasks 2 and 3 found

Added after the design was approved. Sections 1 to 6 are unchanged. Everything about Hermes here was measured on Hermes v0.23.6 in a throwaway Hermes home with a stand-in model on 127.0.0.1, and is kept as a test in `tests/test_hermes_contract.py`.

**The bridge's refusals are not what contains Hermes.** Section 2 says the bridge refuses any permission request for a tool outside the Corpus set. Hermes does not ask before most tool calls: with its default settings the model was offered 18 built-in tools (terminal, file writes, web, browser, code execution, memory, delegation), and the case's own tools ran without a question. What contains it is a locked Hermes profile in which those tools do not exist:

| Measured | Consequence |
|---|---|
| With the lock, the model is offered only the case's tools (39). A call to `terminal`, which it was never offered, gets "does not exist in this session" and nothing runs | The lock is eleven settings in a profile named `corpus` that Matter Kit creates. It will not change a profile it did not create |
| Hermes answers `/tools` itself, without a model call: one line naming the case's tool server when locked, a list of built-in tools when not | Every start asks `/tools` before the person can type, and shuts Hermes down unless the answer is that one line |
| Creating a profile starts a program that installs Hermes's default plugin and turns it on, sometimes seconds later, over settings already made. A Hermes started with it named the plugin's tools beside the case's (the `/tools` check refused it) | Matter Kit's own short Hermes commands run with `HERMES_DISABLE_LAZY_INSTALLS=1`, the lock sets `security.allow_lazy_installs` off so no later Hermes installs into the profile, and every setting is read back before the lock is recorded as holding |
| An `AGENTS.md` in the conversation's folder is put in the model's instructions unless `--ignore-rules` is given | The launch line is `hermes -p corpus --ignore-rules acp`, in an empty scratch folder |
| Side tasks (a title for the conversation, a review, compression) are separate model calls, and by default may go to a different provider than the main model | The lock turns them off, so what the notice says about who receives the question stays true. A very long conversation ends in an error instead of being compressed |
| Closing Hermes without a cancel leaves the answer running at the model; a cancel makes Hermes hang up at once | Turning the assistant off cancels first (task 2) |
| On a machine running Hermes's background service, one long-lived process serves every profile | The lock sets `gateway.standalone`, so the assistant's background program is the one Matter Kit starts |
| `hermes -p corpus gateway stop` parks the profile and the next start hangs | Matter Kit never runs it, and clears the parked mark on its own profile |
| A brand-new Hermes home downloads about 1.2 GB on first use; a profile inside an existing home is about 200 KB | The assistant uses a profile in the person's Hermes, never a second Hermes home. Task 6 has to plan for the first download |
| Hermes copies any provider key in its environment into the home it is using | Tests give Hermes a bare environment |

**Departures from sections 2 and 6.**

- Task 2 uses a long poll instead of a streaming route, names its routes `/assistant`, keeps consent in each start request instead of a settings file, and gives the agent an empty scratch folder. The reasons are in that commit.
- Section 2 says the plugin's hooks stay on under Hermes as a second layer. The locked profile turns every plugin off, because a plugin can add tools and hooks Matter Kit has not read, and a new profile comes with one of Hermes's own turned on. The reply checks therefore rest on the bridge alone (task 4).
- With `security.allow_lazy_installs` off, Hermes fetches nothing by itself in the assistant's profile. A provider that needs a component Hermes has not installed yet would fail there until the person has used it once in Hermes itself. Not seen; the stand-in model needs none.
- The pin is a range of checked versions (`MIN_VERSION`, `MAX_VERSION` in `matterkit/hermes_engine.py`), today v0.23.6 only. Another version is not offered. The range moves when the contract test passes on it.
- The assistant is off unless `matter.py ui` is started with `--assistant`.

**Still open.** Whether Nous accepts another app defaulting to its free tier (ty). How a person with no provider gets one: Hermes hands out the free `nous/welcome` model only from its own desktop app or its interactive setup, never to a program talking to `hermes acp`, so task 6 needs its own step. Whether fallback providers a person has set up in Hermes can receive a question (not checked). Nothing here was run with a real model, on Windows, or on a machine with Hermes's background service serving the profile.

## 8. Addendum, 2026-12-31: task 4, reply checks

Added after the design was approved. Sections 1 to 7 are unchanged.

**Built.** After each finished answer, `matterkit/replycheck.py` runs the brief checker's quotation check (`matterkit/quotecheck.py`, unchanged) over the answer's text against the case's documents, and the panel shows the result under the answer: which quotations match, which do not (flagged, with the document and page), and which could not be checked. The check reads the case and writes nothing.

**Departures from sections 2 and 6.**

- Section 2 says the checks live in the bridge. They live one layer up, in `matterkit/assistant.py`, which owns the bridge and knows which case the conversation is about. The bridge still knows nothing about cases. The check applies to every engine either way.
- The panel does not hold an answer back until it is checked. The answer is shown as it arrives and the result follows under it, because the check can take a while on large documents. A check is given up after 60 seconds, and turning the assistant off does not wait for one.
- A stopped answer is not checked.
- Task 4 was built in two halves. The citation half is described below.

**Limits of the quotation check.**

- A quotation is checked only when the answer names the document it comes from, in the form the brief checker reads (such as "Doc. 16 at 2"). One with no document is reported as not checked, never as fine.
- Words set off as a Markdown block quote, with no quotation marks, are not seen.
- An answer can paraphrase wrongly without quoting. Nothing here catches that, and the notice says the check cannot tell whether an answer is right.
- Each item of a list is read as its own paragraph. Without that, a quotation in one item was given the document named in the item above and reported as missing from it.

**The citation half.** ty decided on 2026-12-31 that the citation check moves out of the Hermes plugin. It is now `matterkit/citecheck.py`; `hermes_plugin/guard.py` imports it and keeps only Hermes's own wording. No plugin test was edited for the move. After each answer the assistant also looks up the answer's citations and the panel lists them: flagged, not looked up, and found (with a link to the source).

- This is the first lookup the browser UI's server makes itself. Until now lookups ran only from the terminal, the MCP server and the plugin. It follows the same rule as those: the case's own grants decide, every request is logged in the case, and only the bare citation is sent. The notice a person accepts before Start now says so, and names CourtListener and Corpus.
- An answer with no case or statute citation sends nothing and changes no file in the case. The answer is read once with lookups off to find that out.
- A case nobody has chosen for gets its two cite-check defaults on first use, as everywhere else in the kit. A case a person turned off stays off.
- A lookup can be several requests. It is given up after 45 seconds, turning the assistant off does not wait for it, and in both cases it is told to stop, so requests not yet sent do not go out. One already on its way is not interrupted.
- The quotation result comes first and does not wait for the network. One check failing does not stop the other.
- Links are shown only to CourtListener and Corpus addresses.

**Limits of the citation half.** Found means a source holds something at that citation, not that it supports the point; every result says so. The store is opened read-only, but the lookups write the case's consent file, request log and saved answers, as they do from the terminal. Not run against the real CourtListener or Corpus from the panel: the tests and the browser check used stand-ins.
