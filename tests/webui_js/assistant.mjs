// Behaviour tests for the assistant panel of the real matterkit/webui_static/app.js, in the same vm and
// DOM shim as run.mjs. Run: node tests/webui_js/assistant.mjs        (Node 18 or newer; no packages)
// Everything is synthetic. Every /assistant request is held until the test answers it by hand.
import test from "node:test";
import assert from "node:assert/strict";
import { A, B, Ev, boot, byText, caseHash, fixtureHandler, ok } from "./dom.mjs";

const noticeFor = (name, provider) => `The assistant is a separate AI program on this computer: ${name}. When you ask it something, ` +
  `your question and whatever it reads from this case to answer are sent to ${provider}. That program may also keep its own ` +
  "record of the conversation on this computer. Nothing has been sent yet, and nothing " +
  "is sent until you choose Start. Matter Kit checks a quotation against your documents only when the answer names the " +
  "document it comes from. It does not check citations to cases or laws, and it cannot tell whether an answer is right, so " +
  "check every quote and citation yourself. It is not a lawyer, and this is not legal advice.";
const engine = (id, name, provider, notice_id) => ({ id, name, provider, notice: noticeFor(name, provider), notice_id });
const HERMES = engine("hermes", "Hermes", "the AI provider set up in Hermes on this computer", "0123456789abcdef");
const OTHER = engine("other", "Other Helper", "Acme Widgets", "fedcba9876543210");
const STANDING = "Quotations are checked only when the answer names the document. Check every quote and citation yourself.";

async function start({ assistant = true } = {}) {
  const handler = (req) => {
    if (req.method === "GET" && req.path === "/session") {
      return ok({ workspace: "/synthetic/workspace", operator: "tester", folders: ["Evidence"], layers: ["30s"], ...(assistant === null ? {} : { assistant }) });
    }
    return fixtureHandler(req);
  };
  return boot({ handler });
}
const panel = (env) => env.document.getElementById("assistant");
const shown = (env) => !panel(env).hidden && panel(env).textContent !== "";
const opener = (env) => env.main().querySelectorAll("button").find((b) => b.textContent === "Ask the assistant");
const button = (env, text) => byText(panel(env), "button", text);
const hasButton = (env, text) => panel(env).querySelectorAll("button").some((b) => b.textContent === text && !b.hidden);
const box = (env) => panel(env).querySelector("textarea");
const log = (env) => panel(env).querySelector("[role=log]");
// the words of the newest reply still arriving as plain text (the You blocks use the same class)
const plain = (env) => log(env).querySelectorAll(".assistant-plain").at(-1).textContent;
const alerts = (env) => panel(env).querySelectorAll("[role=alert]").map((e) => e.textContent).filter(Boolean);
const asked = (env) => env.requests.filter((r) => /\/assistant/.test(r.path));
// the one request still waiting for an answer that matches
function waiting(env, method, re) {
  const hits = env.find(method, re).filter((r) => !r.settled);
  assert.equal(hits.length, 1, `expected one waiting ${method} ${re}: ${asked(env).map((r) => `${r.method} ${r.path}${r.settled ? " (answered)" : ""}`).join(" | ")}`);
  return hits[0];
}
async function answer(env, req, body, status = 200) { req.respond(body, status); await env.flush(); }
const STATE = /\/assistant$/, EVENTS = /\/assistant\/events\?/;
const session = (state, next, id = "hermes") => ({ engine: id, state, next });
const feed = (env, events, state = "ready", next = events.length ? events[events.length - 1].n : 0) =>
  answer(env, waiting(env, "GET", EVENTS), { events, session: session(state, next) });
const ev = (n, type, more = {}) => ({ n, type, ...more });

async function openPanel(env, { engines = [HERMES], current = null, c = A } = {}) {
  await env.go(caseHash(c));
  opener(env).click();
  await env.flush();
  await answer(env, waiting(env, "GET", STATE), { engines, session: current });
}
// a panel on a live conversation that has only said "ready"
async function chat(env) {
  await openPanel(env, { current: session("ready", 1) });
  await feed(env, [ev(1, "ready")]);
}

// --- off, and where the button is ---

test("with no assistant there is no button, no panel and no assistant request", async () => {
  for (const assistant of [false, null]) {
    const env = await start({ assistant });
    for (const hash of ["#/", caseHash(A), caseHash(A, "documents"), caseHash(B)]) {
      await env.go(hash);
      assert.equal(env.main().querySelectorAll("button").filter((b) => b.textContent === "Ask the assistant").length, 0);
      assert.equal(panel(env).textContent, "");
    }
    assert.equal(asked(env).length, 0);
  }
});

test("the button is on a case and not on the case list, and nothing is posted until Start is pressed", async () => {
  const env = await start();
  await env.go("#/");
  assert.equal(opener(env), undefined);
  assert.equal(shown(env), false);
  await env.go(caseHash(A));
  assert.equal(opener(env).getAttribute("aria-expanded"), "false");
  assert.equal(shown(env), false);
  assert.equal(asked(env).length, 0);
  opener(env).click();
  await env.flush();
  assert.equal(shown(env), true);
  assert.match(panel(env).textContent, /Loading…/);
  assert.equal(opener(env).getAttribute("aria-expanded"), "true");
  assert.equal(env.document.activeElement.textContent, "Assistant");
  assert.equal(env.document.activeElement.getAttribute("tabindex"), "-1");
  const get = waiting(env, "GET", STATE);
  assert.ok(get.path === `/cases/${A.id}/assistant`);
  await answer(env, get, { engines: [HERMES], session: null });
  assert.ok(panel(env).textContent.includes(HERMES.notice));
  const go = button(env, "Start");
  const notice = panel(env).querySelector(`#${go.getAttribute("aria-describedby")}`);
  assert.equal(notice.textContent, HERMES.notice);
  assert.equal(env.find("POST", /\/assistant/).length, 0);
  go.click();
  await env.flush();
  const post = env.only("POST", /\/assistant/);
  assert.equal(post.path, `/cases/${A.id}/assistant/start`);
  assert.deepEqual(post.json(), { engine: "hermes", agreed: HERMES.notice_id });
  await answer(env, post, { session: session("starting", 0) });
  assert.match(panel(env).textContent, /Starting the assistant…/);
  assert.equal(box(env), null);
  await feed(env, [ev(1, "ready")]);
  assert.doesNotMatch(panel(env).textContent, /Starting the assistant/);
  assert.ok(box(env));
  assert.ok(panel(env).textContent.includes(STANDING));
  assert.equal(log(env).getAttribute("aria-live"), "polite");
  assert.equal(panel(env).querySelector("label").textContent, "Ask about this case");
});

test("with two assistants the chosen one's notice shows, and Start sends its id and notice id", async () => {
  const env = await start();
  await openPanel(env, { engines: [HERMES, OTHER] });
  assert.equal(byText(panel(env), "legend", "Which assistant?").tagName, "LEGEND");
  const radios = panel(env).querySelectorAll("input[type=radio]");
  assert.equal(radios.length, 2);
  assert.ok(panel(env).textContent.includes(HERMES.notice));
  radios[1].click();
  radios[1].dispatchEvent(new Ev("change"));
  assert.ok(panel(env).textContent.includes(OTHER.notice));
  assert.ok(!panel(env).textContent.includes(HERMES.notice));
  button(env, "Start").click();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/start$/).json(), { engine: "other", agreed: OTHER.notice_id });
});

test("a Start the server refuses shows its message and reads the panel again", async () => {
  const env = await start();
  await openPanel(env);
  button(env, "Start").click();
  await env.flush();
  await answer(env, env.only("POST", /\/start$/), { error: "Too many are running." }, 409);
  const newer = { ...HERMES, notice_id: "1111111111111111" };
  await answer(env, waiting(env, "GET", STATE), { engines: [newer], session: null });
  assert.deepEqual(alerts(env), ["Too many are running."]);
  button(env, "Start").click();
  await env.flush();
  assert.equal(env.find("POST", /\/start$/)[1].json().agreed, newer.notice_id);
});

// --- a conversation ---

test("a whole answer draws one You block and one Assistant block, and says it is not checked", async () => {
  const env = await start();
  await chat(env);
  assert.match(waiting(env, "GET", EVENTS).path, /after=1&wait=20$/);
  box(env).value = "What happened on the corner?";
  button(env, "Ask").click();
  await env.flush();
  const post = env.only("POST", /\/ask$/);
  assert.deepEqual(post.json(), { text: "What happened on the corner?" });
  assert.doesNotMatch(log(env).textContent, /What happened/, "drawn before its event");
  await answer(env, post, { session: session("answering", 2) });
  assert.equal(box(env).value, "");
  assert.equal(button(env, "Ask").disabled, true);
  assert.equal(hasButton(env, "Stop this answer"), true);
  await feed(env, [ev(2, "user", { text: "What happened on the corner?" })], "answering");
  await feed(env, [ev(3, "text", { text: "The officers " })], "answering");
  await feed(env, [ev(4, "text", { text: "spoke first." }), ev(5, "done", { stop_reason: "end_turn" })]);
  assert.equal(all(env, "You").length, 1);
  assert.equal(all(env, "Assistant").length, 1);
  assert.match(log(env).textContent, /What happened on the corner\?/);
  assert.match(log(env).textContent, /The officers spoke first\./);
  assert.match(log(env).textContent, /Not checked against your documents\./);
  assert.equal(button(env, "Ask").disabled, false);
  assert.equal(hasButton(env, "Stop this answer"), false);
  assert.match(waiting(env, "GET", EVENTS).path, /after=5&wait=20$/);
});
const all = (env, head) => log(env).querySelectorAll("h3").filter((h) => h.textContent === head);

test("line breaks are kept while a reply arrives, and the finished reply is laid out", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), ev(3, "text", { text: "- one\n- two" })], "answering");
  assert.ok(plain(env) === "- one\n- two");
  await feed(env, [ev(4, "done", { stop_reason: "end_turn" })]);
  assert.equal(log(env).querySelectorAll("li").length, 2);
});

test("each way an answer can end has its own words", async () => {
  const words = { cancelled: "You stopped this answer.", refusal: "The assistant declined to answer.", max_tokens: "The answer was cut short.",
    max_turn_requests: "The answer was cut short.", stalled: "The assistant went quiet, so this answer was stopped.",
    something_new: "The answer ended.", constructor: "The answer ended." };
  for (const [stop_reason, want] of Object.entries(words)) {
    const env = await start();
    await chat(env);
    await feed(env, [ev(2, "user", { text: "q" }), ev(3, "done", { stop_reason })]);
    assert.ok(log(env).textContent.endsWith(want), `${stop_reason}: ${log(env).textContent}`);
  }
});

test("thinking shows until text arrives or the answer ends, and a failed answer says why", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), ev(3, "thinking")], "answering");
  assert.match(log(env).textContent, /Thinking…/);
  await feed(env, [ev(4, "text", { text: "Part" })], "answering");
  assert.doesNotMatch(log(env).textContent, /Thinking…/);
  await feed(env, [ev(5, "thinking")], "answering");
  await feed(env, [ev(6, "failed", { message: "the provider is busy" })]);
  assert.doesNotMatch(log(env).textContent, /Thinking…/);
  assert.match(log(env).textContent, /The assistant could not answer: the provider is busy/);
  await feed(env, [ev(7, "user", { text: "again" }), ev(8, "text", { text: "New reply" })], "answering");
  assert.equal(all(env, "Assistant").length, 2);
});

test("a reply holding markup is text, and makes no element", async () => {
  const env = await start();
  await chat(env);
  const evil = '<img src=x onerror=alert(1)><script>alert(2)</script>';
  const none = () => assert.equal(panel(env).querySelectorAll("img").length + panel(env).querySelectorAll("script").length, 0);
  await feed(env, [ev(2, "user", { text: evil }), ev(3, "text", { text: evil }), ev(4, "tool_call", { id: "t", title: evil })], "answering");
  none();
  assert.ok(plain(env) === evil);
  await feed(env, [ev(5, "done", { stop_reason: "end_turn" }), ev(6, "ended", { reason: "exited", message: evil })], "ended");
  none();
  assert.ok(log(env).textContent.includes(evil));
  assert.deepEqual(alerts(env), [evil]);
});

test("a tool is one line that changes, and refusals and permissions are said", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), ev(3, "tool_call", { id: "t1", title: "Read facts", kind: "read", status: "pending" }),
    ev(4, "tool_call", { id: "t2", title: "Search", kind: "read", status: "pending" })], "answering");
  await feed(env, [ev(5, "tool_update", { id: "t1", title: "Read facts", status: "completed" }),
    ev(6, "tool_update", { id: "t2", title: "Search", status: "failed" }),
    ev(7, "refused", { what: "permission", title: "Delete a file", kind: "delete", id: "t3" }),
    ev(8, "refused", { what: "method", method: "fs/write_text_file" }),
    ev(9, "allowed", { title: "Look up a case", kind: "fetch", id: "t4" })], "answering");
  const lines = log(env).querySelectorAll("p").map((p) => p.textContent);
  assert.deepEqual(lines.filter((l) => l.includes("Read facts")), ["Used a tool: Read facts (done)"]);
  assert.deepEqual(lines.filter((l) => l.includes("Search")), ["Used a tool: Search (failed)"]);
  assert.ok(lines.includes("The assistant asked to do something Matter Kit does not allow (Delete a file). It was refused."));
  assert.ok(lines.includes("The assistant asked to do something Matter Kit does not allow (fs/write_text_file). It was refused."));
  assert.ok(lines.includes("Allowed once: Look up a case."));
});

test("an event already drawn is not drawn again", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "once" }), ev(3, "text", { text: "Only." })], "answering");
  await feed(env, [ev(2, "user", { text: "once" }), ev(3, "text", { text: "Only." }), ev(4, "text", { text: " More." })], "answering");
  assert.equal(all(env, "You").length, 1);
  assert.equal(plain(env), "Only. More.");
});

// --- asking ---

test("Enter sends, Shift+Enter and a blank box do not, and one press sends once", async () => {
  const env = await start();
  await chat(env);
  const key = (more) => { const e = new Ev("keydown", { key: "Enter", ...more }); box(env).dispatchEvent(e); return e; };
  box(env).value = "   ";
  key();
  box(env).value = "line";
  assert.equal(key({ shiftKey: true }).defaultPrevented, false);
  key({ isComposing: true });
  assert.equal(env.find("POST", /\/ask$/).length, 0);
  assert.equal(key().defaultPrevented, true);
  key();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/ask$/).json(), { text: "line" });
});

test("a question the server refuses shows its message and keeps what was typed", async () => {
  const env = await start();
  await chat(env);
  box(env).value = "Keep me";
  button(env, "Ask").click();
  await env.flush();
  await answer(env, env.only("POST", /\/ask$/), { error: "It is still answering." }, 409);
  assert.deepEqual(alerts(env), ["It is still answering."]);
  assert.equal(box(env).value, "Keep me");
  assert.equal(button(env, "Ask").disabled, false);
});

test("an older news reply does not turn Ask back on after a question was accepted", async () => {
  const env = await start();
  await chat(env);
  const old = waiting(env, "GET", EVENTS);
  box(env).value = "q";
  button(env, "Ask").click();
  await env.flush();
  await answer(env, env.only("POST", /\/ask$/), { session: session("answering", 2) });
  await answer(env, old, { events: [], session: session("ready", 1) });
  assert.equal(button(env, "Ask").disabled, true);
});

test("Stop this answer posts cancel, and Turn the assistant off posts stop", async () => {
  const env = await start();
  await openPanel(env, { current: session("answering", 2) });
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "q" })], "answering");
  button(env, "Stop this answer").click();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/cancel$/).json(), {});
  await answer(env, env.only("POST", /\/cancel$/), { session: session("answering", 2) });
  button(env, "Turn the assistant off").click();
  await env.flush();
  assert.equal(env.only("POST", /\/stop$/).path, `/cases/${A.id}/assistant/stop`);
  await answer(env, env.only("POST", /\/stop$/), { session: session("ended", 3) });
  await feed(env, [ev(3, "ended", { reason: "stopped", message: "The assistant was turned off." })], "ended");
  assert.deepEqual(alerts(env), ["The assistant was turned off."]);
  assert.ok(button(env, "Start"));
});

// --- ending ---

test("when it stops unexpectedly the message, notice and Start show, and the case tabs still work", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), ev(3, "ended", { reason: "exited", message: "The assistant stopped unexpectedly." })], "ended");
  assert.deepEqual(alerts(env), ["The assistant stopped unexpectedly."]);
  assert.ok(panel(env).textContent.includes(HERMES.notice));
  assert.ok(button(env, "Start"));
  assert.equal(box(env), null);
  assert.equal(env.find("GET", EVENTS).filter((r) => !r.settled).length, 0, "still asking after the end");
  const link = env.main().querySelectorAll("a").find((a) => a.textContent === "Documents");
  link.click();
  await env.flush();
  assert.match(env.main().textContent, /Add documents/);
  assert.match(env.main().textContent, /Complaint\.pdf/);

  // starting again numbers its news from 1
  button(env, "Start").click();
  await env.flush();
  await answer(env, env.only("POST", /\/start$/), { session: session("starting", 0) });
  assert.match(waiting(env, "GET", EVENTS).path, /after=0&/);
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "second time" })], "answering");
  assert.match(log(env).textContent, /second time/);
  assert.deepEqual(alerts(env), []);
});

test("reopening on an ended conversation shows how it ended", async () => {
  const env = await start();
  await openPanel(env, { current: session("ended", 2) });
  await feed(env, [ev(1, "ready"), ev(2, "ended", { reason: "stalled", message: "It was shut down." })], "ended");
  assert.deepEqual(alerts(env), ["It was shut down."]);
  assert.ok(button(env, "Start"));
  assert.equal(env.find("GET", EVENTS).length, 1);
});

test("news numbered from the start again is read from the start", async () => {
  const env = await start();
  await openPanel(env, { current: session("ready", 3) });
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "old" }), ev(3, "done", { stop_reason: "end_turn" })]);
  await answer(env, waiting(env, "GET", EVENTS), { events: [], session: session("ready", 1) });
  assert.match(waiting(env, "GET", EVENTS).path, /after=0&/);
  assert.doesNotMatch(log(env).textContent, /old/);
});

// --- which case, which tab, open or closed ---

test("a late reply for one case does not draw in another case's panel", async () => {
  const env = await start();
  await chat(env);
  const late = waiting(env, "GET", EVENTS);
  box(env).value = "for Alpha";
  button(env, "Ask").click();
  await env.flush();
  const lateAsk = env.only("POST", /\/ask$/);
  await env.go(caseHash(B));
  await answer(env, waiting(env, "GET", STATE), { engines: [HERMES], session: session("ready", 1) });
  await answer(env, waiting(env, "GET", new RegExp(`${B.id}/assistant/events`)), { events: [ev(1, "ready")], session: session("ready", 1) });
  box(env).value = "for Beta";
  await answer(env, late, { events: [ev(2, "user", { text: "ALPHA ONLY" })], session: session("answering", 2) });
  await answer(env, lateAsk, { error: "ALPHA ERROR" }, 409);
  assert.doesNotMatch(panel(env).textContent, /ALPHA/);
  assert.equal(box(env).value, "for Beta");
  assert.equal(button(env, "Ask").disabled, false);
  assert.equal(env.find("GET", new RegExp(`${A.id}/assistant/events`)).filter((r) => !r.settled).length, 0);
});

test("moving between tabs keeps the conversation and the typed text, and asks nothing again", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "kept question" }), ev(3, "done", { stop_reason: "end_turn" })]);
  box(env).value = "half typed";
  const same = box(env), count = asked(env).length;
  for (const tab of ["documents", "facts", "overview"]) await env.go(caseHash(A, tab));
  assert.ok(box(env) === same);
  assert.equal(box(env).value, "half typed");
  assert.match(log(env).textContent, /kept question/);
  assert.equal(asked(env).length, count);
  assert.equal(opener(env).getAttribute("aria-expanded"), "true");
});

test("Close stops the asking, and reopening draws the conversation again from the server", async () => {
  const env = await start();
  await chat(env);
  const pending = waiting(env, "GET", EVENTS);
  button(env, "Close").click();
  await env.flush();
  assert.equal(shown(env), false);
  assert.equal(opener(env).getAttribute("aria-expanded"), "false");
  assert.ok(env.document.activeElement === opener(env));
  const count = asked(env).length;
  await answer(env, pending, { events: [ev(2, "user", { text: "unseen" })], session: session("answering", 2) });
  env.runTimers();
  await env.flush();
  assert.equal(asked(env).length, count);
  assert.equal(env.find("POST", /\/assistant\//).length, 0, "closing must not turn it off");
  opener(env).click();
  await env.flush();
  await answer(env, waiting(env, "GET", STATE), { engines: [HERMES], session: session("ready", 2) });
  assert.match(waiting(env, "GET", EVENTS).path, /after=0&wait=0$/);
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "from the server" })]);
  assert.match(log(env).textContent, /from the server/);
});

test("the case list and a case that isn't here never show the panel", async () => {
  const env = await start();
  await chat(env);
  const pending = waiting(env, "GET", EVENTS);
  for (const hash of ["#/", `#/case/${"c".repeat(16)}/overview`]) {
    await env.go(hash);
    assert.equal(shown(env), false);
    assert.equal(env.document.getElementById("shell").className.includes("with-assistant"), false);
  }
  const count = asked(env).length;
  await answer(env, pending, { events: [], session: session("ready", 1) });
  assert.equal(asked(env).length, count);
});

// --- a server that stops answering ---

test("a network failure is shown and tried again after 2, 4, 8 and then 10 seconds", async () => {
  const env = await start();
  await chat(env);
  env.delays.length = 0;
  for (let i = 0; i < 5; i++) {
    waiting(env, "GET", EVENTS).fail();
    await env.flush();
    assert.match(alerts(env).join(), /isn't answering/);
    env.runTimers();
    await env.flush();
  }
  assert.deepEqual(env.delays, [2000, 4000, 8000, 10000, 10000]);
  assert.match(waiting(env, "GET", EVENTS).path, /after=1&wait=0$/);
  await feed(env, [], "ready", 1);
  assert.deepEqual(alerts(env), []);
  waiting(env, "GET", EVENTS).fail();
  await env.flush();
  assert.equal(env.delays.at(-1), 2000);
});

test("the first read is tried again too, and not after the panel is closed", async () => {
  const env = await start();
  await env.go(caseHash(A));
  opener(env).click();
  await env.flush();
  waiting(env, "GET", STATE).fail();
  await env.flush();
  env.runTimers();
  await env.flush();
  waiting(env, "GET", STATE).fail();
  await env.flush();
  button(env, "Close").click();
  const count = asked(env).length;
  env.runTimers();
  await env.flush();
  assert.equal(asked(env).length, count);
});

test("the panel's own words are plain", async () => {
  const env = await start();
  const seen = [];
  await openPanel(env, { engines: [HERMES, OTHER] });
  seen.push(panel(env).textContent);
  button(env, "Start").click();
  await env.flush();
  await answer(env, env.only("POST", /\/start$/), { session: session("starting", 0) });
  seen.push(panel(env).textContent);
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "q" }), ev(3, "thinking"), ev(4, "refused", { what: "method", method: "x" })], "answering");
  seen.push(panel(env).textContent);
  for (const text of seen) assert.doesNotMatch(text, /\b(ACP|MCP|sessions?|engines?|tokens?|agents?)\b/i);
});

test("a Start refused after a conversation ended still shows why", async () => {
  const env = await start();
  await openPanel(env, { current: session("ended", 1) });
  const over = [ev(1, "ended", { reason: "stopped", message: "The assistant was turned off." })];
  await feed(env, over, "ended");
  button(env, "Start").click();
  await env.flush();
  await answer(env, env.only("POST", /\/start$/), { error: "Too many are running." }, 409);
  await answer(env, waiting(env, "GET", STATE), { engines: [HERMES], session: session("ended", 1) });
  await feed(env, over, "ended");
  assert.deepEqual(alerts(env), ["The assistant was turned off.", "Too many are running."]);
});

test("a reply that says it ended, ahead of the news, does not lose the reason", async () => {
  const env = await start();
  await openPanel(env, { current: session("answering", 2) });
  await feed(env, [ev(1, "ready"), ev(2, "user", { text: "q" })], "answering");
  button(env, "Stop this answer").click();
  await env.flush();
  await answer(env, env.only("POST", /\/cancel$/), { session: session("ended", 3) });
  await feed(env, [ev(3, "ended", { reason: "exited", message: "The assistant stopped unexpectedly." })], "ended");
  assert.deepEqual(alerts(env), ["The assistant stopped unexpectedly."]);
});

// --- the sidebar's standing promise about what leaves this computer ---
const PROMISE = "sends nothing unless you turn on case law lookups";

test("the sidebar's promise about what is sent names the assistant only when there is one", async () => {
  // the shim's index.html has ids but no words, so "left as index.html wrote it" reads as empty here
  const without = await start({ assistant: false });
  assert.equal(without.document.getElementById("disclaimer").textContent, "");
  const withOne = await start();
  assert.ok(withOne.document.getElementById("disclaimer").textContent.endsWith(`${PROMISE} or start the assistant.`),
    withOne.document.getElementById("disclaimer").textContent);
});

test("the panel says which state it is in, so an empty conversation takes no room before one starts", async () => {
  const env = await start();
  await openPanel(env);
  assert.equal(panel(env).getAttribute("data-mode"), "off");
  const env2 = await start();
  await chat(env2);
  assert.equal(panel(env2).getAttribute("data-mode"), "chat");
});

// --- the check of a finished answer's quotations ---
// How it could fail: a made-up quotation is drawn as fine, or its warning lands under another answer; the
// counts or plurals mislead; "checking" stays up for ever once no result can come; the quoted words, which
// are the assistant's and the documents' own, become markup.
const CHECKING = "Checking quotations against your documents…";
const UNCHECKED = "Not checked against your documents.";
const CASE_LAW = "Citations to cases and laws are not checked here.";
const result = (state, more = {}) => ({ state, exact: 0, problems: 0, unchecked: 0, items: [], more: 0, cut: false, ...more });
const item = (verdict, quote, more = {}) => ({ verdict, quote, cite: "", found_on: "", note: "", ...more });
const done = (n, stop_reason = "end_turn") => ev(n, "done", { stop_reason, checking: true });
const checks = (env) => log(env).querySelectorAll(".assistant-checked");
// what one check's place says: a line as its words, a list as the words of its items
const said = (box) => box.childNodes.map((n) => (n.tagName === "UL" ? n.querySelectorAll("li").map((li) => li.textContent) : n.textContent));

async function answeredAndChecked(found) {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), ev(3, "text", { text: "a" }), done(4)]);
  assert.deepEqual(checks(env).map(said), [[CHECKING]]);
  assert.doesNotMatch(log(env).textContent, /Not checked/);
  await feed(env, [ev(5, "checked", found)]);
  assert.equal(checks(env).length, 1);
  return { env, lines: said(checks(env)[0]) };
}

test("a check of an answer that quotes nothing says so", async () => {
  const { lines } = await answeredAndChecked(result("none"));
  assert.deepEqual(lines, ["This answer quotes nothing from a named document, so nothing was checked.", CASE_LAW]);
});

test("quotations that all match are counted", async () => {
  assert.deepEqual((await answeredAndChecked(result("ok", { exact: 1 }))).lines,
    ["Checked: 1 quotation matches your documents.", CASE_LAW]);
  assert.deepEqual((await answeredAndChecked(result("ok", { exact: 3 }))).lines,
    ["Checked: all 3 quotations match your documents.", CASE_LAW]);
});

test("one quotation that does not match is listed", async () => {
  const { env, lines } = await answeredAndChecked(result("problems", { problems: 1, exact: 1,
    items: [item("not found", "made up", { cite: "Doc. 16 at 2" })] }));
  assert.deepEqual(lines, ["1 quotation does not match your documents:", ["“made up” (Doc. 16 at 2) is not in that document."],
    "1 other quotation matches.", CASE_LAW]);
  const head = checks(env)[0].querySelector(".error");
  assert.equal(head.textContent, lines[0]);
  assert.equal(head.getAttribute("role"), null);
});

test("problems come first, then what could not be checked, then the rest", async () => {
  const { lines } = await answeredAndChecked(result("problems", { problems: 3, unchecked: 2, exact: 2, more: 1, cut: true, items: [
    item("wrong page", "real words", { cite: "Doc. 16 at 1", found_on: "p. 2" }),
    item("wrong page", "", { cite: "Doc. 16 at 40", note: "the document has 4 pages" }),
    item("can't check", "no home", {}),
    item("can't check", "a scan", { cite: "Doc. 19 at 1", note: "no readable text" })] }));
  assert.deepEqual(lines, ["3 quotations do not match your documents:",
    ["“real words” (Doc. 16 at 1) is on p. 2, not the page given.", "Doc. 16 at 40: the document has 4 pages"],
    "2 quotations could not be checked:",
    ["“no home”: the answer does not say which document it is from", "“a scan” (Doc. 19 at 1): no readable text"],
    "2 other quotations match.", "…and 1 more.", "Only the first part of this answer was checked.", CASE_LAW]);
});

test("quotations that could not be checked are not called problems", async () => {
  const { env, lines } = await answeredAndChecked(result("unchecked", { unchecked: 1, items: [item("can't check", "words", { note: "no cite in the sentence" })] }));
  // the checker's own note for a quotation with no document is in a lawyer's shorthand, so the page says it plainly
  assert.deepEqual(lines, ["1 quotation could not be checked:", ["“words”: the answer does not say which document it is from"], CASE_LAW]);
  assert.equal(checks(env)[0].querySelectorAll(".error").length, 0);
  assert.equal(checks(env)[0].querySelector(".assistant-note").textContent, lines[0]);
});

test("a check that failed says so", async () => {
  const { env, lines } = await answeredAndChecked(result("failed"));
  assert.deepEqual(lines, ["The quotations in this answer could not be checked.", CASE_LAW]);
  assert.equal(checks(env)[0].childNodes.at(-1).className, "assistant-note");
});

test("an answer that was cut short keeps its words and is checked after them", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "q" }), done(3, "max_tokens")]);
  assert.ok(log(env).textContent.endsWith(`The answer was cut short.${CHECKING}`), log(env).textContent);
  await feed(env, [ev(4, "checked", result("ok", { exact: 1 }))]);
  assert.match(log(env).textContent, /The answer was cut short\.Checked: 1 quotation matches/);
});

test("the result goes under its own answer when the next question is already showing", async () => {
  const env = await start();
  await chat(env);
  await feed(env, [ev(2, "user", { text: "first" }), ev(3, "text", { text: "one" }), done(4), ev(5, "user", { text: "second" })], "answering");
  await feed(env, [ev(6, "checked", result("ok", { exact: 1 })), ev(7, "text", { text: "two" }), done(8)]);
  const text = log(env).textContent;
  assert.ok(text.indexOf("Checked: 1 quotation") < text.indexOf("second"), text);
  assert.deepEqual(checks(env).map((c) => said(c)[0]), ["Checked: 1 quotation matches your documents.", CHECKING]);
});

test("a check nothing more can come of says the answer is not checked", async () => {
  for (const [state, next] of [["ended", [ev(4, "ended", { reason: "stopped", message: "The assistant was turned off." })]], ["ready", null]]) {
    const env = await start();
    await chat(env);
    await feed(env, [ev(2, "user", { text: "q" }), done(3)]);
    const held = checks(env)[0];
    if (next) await feed(env, next, state);
    else await answer(env, waiting(env, "GET", EVENTS), { events: [], session: null });  // the server forgot it
    assert.deepEqual(said(held), [UNCHECKED]);
  }
});

test("what a check says about markup is text, and makes no element", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  const { env, lines } = await answeredAndChecked(result("problems", { problems: 2, unchecked: 1, items: [
    item("wrong page", evil, { cite: evil, found_on: evil }),
    item("wrong page", "", { cite: evil, note: evil }),
    item("can't check", evil, { cite: evil, note: evil })] }));
  assert.equal(panel(env).querySelectorAll("img").length, 0);
  assert.deepEqual(lines[1], [`“${evil}” (${evil}) is on ${evil}, not the page given.`, `${evil}: ${evil}`]);
  assert.deepEqual(lines[3], [`“${evil}” (${evil}): ${evil}`]);
});
