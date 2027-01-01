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
