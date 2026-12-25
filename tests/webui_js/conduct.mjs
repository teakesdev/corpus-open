// Behaviour tests for the "Conduct log" tab of the real matterkit/webui_static/app.js, in the same
// vm and DOM shim as run.mjs. Run: node tests/webui_js/conduct.mjs        (Node 18 or newer; no packages)
// Everything is synthetic. The server's list replies are answered for the test; every write is held until
// the test answers it by hand, so the order things finish in is the test's to choose.
import test from "node:test";
import assert from "node:assert/strict";
import { A, B, Ev, boot, byText, caseHash, fixtureHandler, ok } from "./dom.mjs";

const same = (a, b, msg) => assert.ok(a === b, msg);
const NOTICE = "What was observed, with sources. Not a finding, and not a legal conclusion.";

const ID1 = "ce_" + "1".repeat(12), ID2 = "ce_" + "2".repeat(12);
const when = "2026-10-31T21:00:00+00:00";
const source = (over = {}) => ({ role: "event", document_id: "d1", rel_path: "Filings/motion.txt", locator: "p. 1",
  quote: "runs 40 pages", verdict: "exact", where: "p. 1", note: "", ...over });
const entry = (over = {}) => ({
  id: ID1, date: "2026-02-03", by: "counsel for the defendant", text: "Filed a brief longer than the page limit",
  bears_on: "Local Rule 99(a)", sanctions_basis: null, asked: null, court_action: null, status: "observed", status_label: "Observed",
  warned: null, after_warning: null, raised_then: "unknown", raised_how: null, delay_days: null, expense: null, inference_note: null,
  routes: [], repeats: [], facts: [], sources: [source()], created_by: "human:tester", created_at: when, updated_at: null,
  history: [{ from_status: null, to_status: "observed", note: null, court_action: null, recorded_by: "human:tester", created_at: when }], ...over,
});
const group = (entries, over = {}) => ({ heading: entries[0].bears_on, count: entries.length, first: entries[0].date, last: entries.at(-1).date,
  after_warning: { total: 0, court: 0, other_party: 0 }, delay_days: 0, expense_cents: 0, expense: "0.00", entry_ids: entries.map((e) => e.id), ...over });
const FACTS = [{ id: "a_1", text: "The brief runs 40 pages", status: "ALLEGATION", unsupported: true, sources: [], created_by: "human:t" }];
const DOCS = [{ id: "d1", rel_path: "Filings/motion.txt", kind: "other", bytes: 10 }, { id: "d2", rel_path: "Filings/order.txt", kind: "other", bytes: 10 }];

// A page whose reads are answered from `cfg`: the entries, and whether the list is held.
async function open(cfg = {}) {
  cfg.entries ??= [];
  cfg.hold = false;
  const handler = (req) => {
    if (req.method !== "GET") return undefined;
    if (/\/status$/.test(req.path)) return ok({ case: A, status: { assertions: 1, documents_total: 2, unverified_authorities: 0, amendments_open: 0 } });
    if (/\/facts$/.test(req.path)) return ok({ facts: FACTS });
    if (/\/documents$/.test(req.path)) return ok({ documents: DOCS });
    if (/\/conduct\/export\?/.test(req.path)) return cfg.hold ? undefined : (cfg.export ?? undefined);
    if (/\/conduct(\?|$)/.test(req.path)) {
      if (cfg.hold) return undefined;
      const all = /status=all/.test(req.path);
      const shown = cfg.entries.filter((e) => all || e.status !== "withdrawn");
      return ok({ notice: NOTICE, conduct: shown, groups: cfg.groups ?? (shown.length ? [group(shown)] : []), counts: {},
        suggestions: { bears_on: ["Local Rule 99(a)"], by_whom: ["counsel for the defendant"] } });
    }
    return fixtureHandler(req);
  };
  const env = await boot({ handler });
  env.cfg = cfg;
  return env;
}
const tab = (c) => caseHash(c, "conduct");
const posts = (env) => env.find("POST", /\/conduct$/);
const moves = (env) => env.find("POST", /\/conduct\/ce_[0-9a-f]{12}\/status$/);
const addButton = (env) => byText(env.main(), "button", "Add to the log");
const form = (env) => addButton(env).closest("form");
const $ = (env, id) => env.document.getElementById(id);
const ADDED = { entry: entry() };
const actions = (li) => li.querySelector(".conduct-actions").querySelectorAll("button");
const errorOf = (li) => li.querySelector(".error").textContent;
const sourceRow = (env) => $(env, "conduct-sources").querySelectorAll(".conduct-source")[0];

// Fill in the shortest entry the form accepts.
function fill(env, over = {}) {
  $(env, "conduct-date").value = over.date ?? "2026-02-03";
  $(env, "conduct-by").value = over.by ?? "counsel for the defendant";
  $(env, "conduct-text").value = over.text ?? "Filed a brief longer than the page limit";
  $(env, "conduct-bears").value = over.bears ?? "Local Rule 99(a)";
  const row = sourceRow(env);
  row.querySelector("select").value = over.doc ?? "d1";
  row.querySelector("input").value = over.locator ?? " p. 1 ";
  row.querySelector("textarea").value = over.quote ?? " runs 40 pages ";
}

// --- the tab is there, and says what is logged ---

test("the tab is called Conduct log and never anything about sanctions", async () => {
  const env = await open();
  await env.go(tab(A));
  const nav = env.main().querySelector(".tabs").querySelectorAll("a").map((a) => a.textContent);
  assert.ok(nav.includes("Conduct log"));
  assert.ok(!nav.some((n) => /sanction/i.test(n)));
  assert.equal(env.main().querySelector(".tabs").querySelectorAll("a").find((a) => a.textContent === "Conduct log").getAttribute("aria-current"), "page");
});

test("the tab says what was observed and what it is not, and an empty log says so", async () => {
  const env = await open();
  await env.go(tab(A));
  assert.ok(env.main().textContent.includes(NOTICE));
  assert.match(env.main().textContent, /Nothing has been logged yet/);
});

test("an entry shows its date, who, what, rule, status, source with its quote and the check of it", async () => {
  const env = await open({ entries: [entry({ sanctions_basis: "Local Rule 99(c)", asked: "strike the brief" })] });
  await env.go(tab(A));
  const li = env.main().querySelector(".conduct");
  assert.equal(li.getAttribute("data-status"), "observed");
  const text = li.textContent;
  for (const want of ["Observed", "counsel for the defendant", "Filed a brief longer than the page limit", "Local Rule 99(a)",
    "Filings/motion.txt, p. 1", "runs 40 pages", "exact", "Possible sanctions basis: Local Rule 99(c)", "Asked: strike the brief",
    "Added by tester", "History (1)"]) {
    assert.ok(text.includes(want), `missing: ${want}`);
  }
  assert.ok(env.main().textContent.includes(NOTICE));
});

test("each check result is written out in words and carries its own marker, not only a colour", async () => {
  const verdicts = [["exact", ""], ["wrong page", "the words are at p. 1"], ["not found", ""], ["can't check", "no readable text"]];
  const env = await open({ entries: [entry({ sources: verdicts.map(([v, note]) => source({ verdict: v, note })) })] });
  await env.go(tab(A));
  const tags = env.main().querySelectorAll(".verdict-tag");
  assert.deepEqual(tags.map((t) => t.getAttribute("data-verdict")), verdicts.map(([v]) => v));
  assert.deepEqual(tags.map((t) => t.textContent.replace(/^\S+ /, "")), ["exact", "wrong page", "not found", "can't check"]);
  assert.match(env.main().textContent, /no readable text/);
});

test("warning, repeat, raised at the time, delay, expense, routes and inference are labelled for what they are", async () => {
  const env = await open({ entries: [entry({
    warned: { by: "court", on: "2026-01-10" }, after_warning: { by: "court", on: "2026-01-10" },
    repeats: [{ id: ID2, date: "2026-01-05", text: "First late notice", status: "observed" }],
    raised_then: "yes", raised_how: "said so in the next email", delay_days: 3,
    expense: { cents: 1250, amount: "12.50", for: "printing" }, routes: [{ route: "rule-11", label: "Rule 11" }],
    inference_note: "seems to be stalling",
    sources: [source(), source({ role: "warning", rel_path: "Filings/order.txt", quote: "within 35 pages" })] })] });
  await env.go(tab(A));
  const text = env.main().textContent;
  for (const want of ["After the court’s warning of", "Warned by the court", "Filings/order.txt, p. 1", "Repeat of ce_" + "2".repeat(12),
    "First late notice", "Raised at the time: yes (said so in the next email)", "3 days (as stated by the person)",
    "$12.50 for printing (as stated by the person)", "Could support (a legal judgment, not a finding): Rule 11",
    "Inference (not an observed fact): seems to be stalling"]) {
    assert.ok(text.includes(want), `missing: ${want}`);
  }
});

test("case text is set as text, never parsed", async () => {
  const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  const env = await open({ entries: [entry({ text: evil, by: evil, bears_on: evil, sources: [source({ quote: evil })], inference_note: evil })] });
  await env.go(tab(A));
  assert.equal(env.main().querySelectorAll("img").length + env.main().querySelectorAll("script").length, 0);
  assert.ok(env.main().querySelector(".conduct-text").textContent === evil);
});

// --- the add form ---

test("the form has a required quote box for every source, and says why", async () => {
  const env = await open();
  await env.go(tab(A));
  const row = sourceRow(env);
  assert.ok(row.querySelector("textarea").hasAttribute("required"));
  assert.match(env.main().textContent, /Exact words from the document/);
  assert.match(env.main().textContent, /can’t be saved without a source/);
});

test("adding an entry sends only what was typed and picked, and names the case when it is saved", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  addButton(env).click();
  await env.flush();
  const post = env.only("POST", /\/conduct$/);
  assert.ok(post.url.includes(A.id) && !post.url.includes(B.id));
  assert.deepEqual(post.json(), { date: "2026-02-03", by_whom: "counsel for the defendant", text: "Filed a brief longer than the page limit",
    bears_on: "Local Rule 99(a)", sources: [{ document_id: "d1", locator: "p. 1", quote: "runs 40 pages" }] });
  post.respond(ADDED);
  await env.flush();
  assert.equal(env.toast(), "Entry added to Alpha v. City.");
  assert.equal($(env, "conduct-text").value, "", "the form should reset after a save");
});

test("the optional details are sent only when they are filled in", async () => {
  const env = await open({ entries: [entry({ id: ID2 })] });
  await env.go(tab(A));
  fill(env);
  $(env, "conduct-sanctions").value = "Local Rule 99(c)";
  $(env, "conduct-asked").value = "strike the brief";
  $(env, "conduct-warned-by").value = "court";
  $(env, "conduct-warned-on").value = "2026-01-10";
  const w = $(env, "conduct-warning-source").querySelector(".conduct-source");
  w.querySelector("select").value = "d2";
  w.querySelector("input").value = "p. 1";
  w.querySelector("textarea").value = "within 35 pages";
  $(env, "conduct-raised-then").value = "yes";
  $(env, "conduct-raised-how").value = "said so";
  $(env, "conduct-delay").value = "3";
  $(env, "conduct-expense").value = "12.50";
  $(env, "conduct-expense-for").value = "printing";
  $(env, "conduct-inference").value = "seems to be stalling";
  form(env).querySelectorAll("input[name=conduct-route]").find((i) => i.value === "rule-11").checked = true;
  form(env).querySelectorAll("input[name=conduct-fact]").find((i) => i.value === "a_1").checked = true;
  form(env).querySelectorAll("input[name=conduct-repeat]").find((i) => i.value === ID2).checked = true;
  addButton(env).click();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/conduct$/).json(), {
    date: "2026-02-03", by_whom: "counsel for the defendant", text: "Filed a brief longer than the page limit", bears_on: "Local Rule 99(a)",
    sources: [{ document_id: "d1", locator: "p. 1", quote: "runs 40 pages" }], sanctions_basis: "Local Rule 99(c)", asked: "strike the brief",
    warned_by: "court", warned_on: "2026-01-10", warning_sources: [{ document_id: "d2", locator: "p. 1", quote: "within 35 pages" }],
    raised_then: "yes", raised_how: "said so", delay_days: "3", expense: "12.50", expense_for: "printing",
    inference_note: "seems to be stalling", routes: ["rule-11"], facts: ["a_1"], repeat_of: [ID2] });
});

test("an entry with no quote, no source, no text, no date or a half-filled warning is not sent", async () => {
  const env = await open();
  await env.go(tab(A));
  const tries = [
    [{ quote: "   " }, /exact words/i], [{ doc: "" }, /document/i], [{ text: "   " }, /what happened/i],
    [{ date: "" }, /date/i], [{ by: " " }, /who/i], [{ bears: "" }, /rule/i], [{ locator: "" }, /where/i],
  ];
  for (const [over, re] of tries) {
    fill(env, over);
    addButton(env).click();
    await env.flush();
    assert.equal(posts(env).length, 0, `sent anyway: ${JSON.stringify(over)}`);
    assert.match(form(env).querySelector(".error").textContent, re);
  }
  fill(env);
  $(env, "conduct-warned-by").value = "court";  // a warning needs all three parts
  addButton(env).click();
  await env.flush();
  assert.equal(posts(env).length, 0);
  assert.match(form(env).querySelector(".error").textContent, /warning needs/i);
});

test("an entry saved on one case leaves another case's unsaved form alone", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  addButton(env).click();
  await env.flush();
  const post = env.only("POST", /\/conduct$/);

  await env.go(tab(B));
  fill(env, { text: "UNSAVED BETA WORK" });
  const betaBox = $(env, "conduct-text");
  post.respond(ADDED);
  await env.flush();

  assert.ok(post.url.includes(A.id) && !post.url.includes(B.id), "the write must name Alpha");
  same($(env, "conduct-text"), betaBox, "Beta's form was rebuilt by Alpha's answer");
  assert.equal(betaBox.value, "UNSAVED BETA WORK");
  assert.match(env.main().textContent, /Beta v\. County/);
  assert.equal(env.toast(), "Entry added to Alpha v. City.");
});

test("the add button is off while an entry is being saved, and a second submit sends nothing", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  const btn = addButton(env);
  btn.click();
  await env.flush();
  assert.equal(btn.disabled, true);
  btn.click();
  form(env).dispatchEvent(new Ev("submit"));  // Enter in a text box submits without the button
  await env.flush();
  assert.equal(posts(env).length, 1, "a second submit must not send a second request");
});

test("an entry the server refuses shows the reason, keeps what was typed and can be sent again", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  const box = $(env, "conduct-text");
  const btn = addButton(env);
  btn.click();
  await env.flush();
  env.only("POST", /\/conduct$/).respond({ error: "That quote is not in Filings/motion.txt, so nothing was saved." }, 400);
  await env.flush();
  same($(env, "conduct-text"), box, "a failure must not rebuild the form");
  assert.equal(box.value, "Filed a brief longer than the page limit");
  assert.equal(form(env).querySelector(".error").textContent, "That quote is not in Filings/motion.txt, so nothing was saved.");
  assert.equal(btn.disabled, false);
  btn.click();
  await env.flush();
  assert.equal(posts(env).length, 2);
});

test("a refusal that arrives after the user moved on does not touch the page they are on, and still says so", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  addButton(env).click();
  await env.flush();
  const post = env.only("POST", /\/conduct$/);

  await env.go(tab(B));
  fill(env, { text: "UNSAVED BETA WORK" });
  const before = env.main().childNodes[0];
  post.respond({ error: "Could not save that entry." }, 500);
  await env.flush();

  assert.equal($(env, "conduct-text").value, "UNSAVED BETA WORK");
  same(env.main().childNodes[0], before, "the page was rebuilt");
  assert.equal(form(env).querySelector(".error").textContent, "", "Alpha's error must not appear on Beta's form");
  assert.match(env.toast(), /Alpha v\. City/);
  assert.match(env.toast(), /Could not save that entry\./);
});

test("a saved entry whose quote could not be checked says so", async () => {
  const env = await open();
  await env.go(tab(A));
  fill(env);
  addButton(env).click();
  await env.flush();
  env.only("POST", /\/conduct$/).respond({ entry: entry({ sources: [source({ verdict: "can't check", note: "no readable text for Filings/motion.txt" })] }) });
  await env.flush();
  assert.match(env.toast(), /Entry added to Alpha v\. City\./);
  assert.match(env.toast(), /could not be checked/);
});

// --- the status buttons ---

test("each status offers the moves that make sense, and a move posts the status and the note", async () => {
  const env = await open({ entries: [entry(), entry({ id: ID2, status: "raised-with-court", status_label: "Raised with court", text: "Second" })] });
  await env.go(tab(A));
  const buttons = (li) => actions(li).map((b) => b.textContent);
  const [first, second] = env.main().querySelectorAll(".conduct");
  assert.deepEqual(buttons(first), ["Raised with counsel", "Raised with court", "Ruled on", "Withdraw"]);
  assert.deepEqual(buttons(second), ["Raised with counsel", "Ruled on", "Back to observed", "Withdraw"]);
  first.querySelector("input[type=text]").value = " asked in an email ";
  actions(first).find((b) => b.textContent === "Raised with counsel").click();
  await env.flush();
  const move = env.only("POST", /\/conduct\/ce_1{12}\/status$/);
  assert.ok(move.url.includes(A.id));
  assert.deepEqual(move.json(), { status: "raised-with-counsel", note: "asked in an email" });
});

test("ruled on needs what the court did, and sends it", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  const li = env.main().querySelector(".conduct");
  actions(li).find((b) => b.textContent === "Ruled on").click();
  await env.flush();
  assert.equal(moves(env).length, 0);
  assert.match(errorOf(li), /what the court did/i);
  assert.equal(actions(li).every((b) => !b.disabled), true, "the buttons come back after a refusal that never left the page");
  li.querySelector("input[name=conduct-court-action]").value = " Granted the motion to strike ";
  actions(li).find((b) => b.textContent === "Ruled on").click();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/status$/).json(), { status: "ruled-on", note: "", court_action: "Granted the motion to strike" });
});

test("a withdrawn entry can only be put back", async () => {
  const env = await open({ entries: [entry({ status: "withdrawn", status_label: "Withdrawn" })] });
  await env.go(tab(A));
  env.document.getElementById("conduct-filter").value = "all";
  env.document.getElementById("conduct-filter").dispatchEvent(new Ev("change"));
  await env.flush();
  const labels = env.main().querySelectorAll(".conduct").map((li) => actions(li).map((b) => b.textContent));
  assert.deepEqual(labels, [["Reopen"]]);
});

test("a status change saved on one case leaves another case's page alone, and names the case", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  byText(env.main(), "button", "Withdraw").click();
  await env.flush();
  const move = env.only("POST", /\/status$/);

  await env.go(tab(B));
  fill(env, { text: "UNSAVED BETA WORK" });
  const before = env.main().childNodes[0];
  const requests = env.requests.length;
  move.respond({ entry: entry({ status: "withdrawn", status_label: "Withdrawn" }) });
  await env.flush();

  assert.ok(move.url.includes(A.id) && !move.url.includes(B.id));
  assert.equal($(env, "conduct-text").value, "UNSAVED BETA WORK");
  same(env.main().childNodes[0], before);
  assert.equal(env.requests.length, requests, "a gone view must not reload its list");
  assert.equal(env.toast(), "Marked Withdrawn in Alpha v. City.");
});

test("a status change that fails shows its error under the entry and can be tried again", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  const btn = byText(env.main(), "button", "Withdraw");
  btn.click();
  await env.flush();
  assert.equal(actions(env.main().querySelector(".conduct")).every((b) => b.disabled), true, "every move is off while one is out");
  btn.click();
  await env.flush();
  assert.equal(moves(env).length, 1, "a second click must not send a second request");
  env.only("POST", /\/status$/).respond({ error: "That entry was changed by someone else just now." }, 400);
  await env.flush();
  assert.equal(errorOf(env.main().querySelector(".conduct")), "That entry was changed by someone else just now.");
  assert.equal(btn.disabled, false);
  btn.click();
  await env.flush();
  assert.equal(moves(env).length, 2);
});

test("a status change that fails after the user moved on still says so", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  byText(env.main(), "button", "Withdraw").click();
  await env.flush();
  const move = env.only("POST", /\/status$/);
  await env.go(tab(B));
  const before = env.main().childNodes[0];
  move.respond({ error: "Could not save that entry." }, 500);
  await env.flush();
  same(env.main().childNodes[0], before, "the page was rebuilt");
  assert.match(env.toast(), /Alpha v\. City/);
  assert.match(env.toast(), /Could not save that entry\./);
});

test("after a status change the list reloads and keyboard focus stays in the list", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  byText(env.main(), "button", "Raised with court").click();
  await env.flush();
  env.cfg.entries = [entry({ status: "raised-with-court", status_label: "Raised with court" })];
  env.only("POST", /\/status$/).respond({ entry: env.cfg.entries[0] });
  await env.flush();
  assert.equal(env.main().querySelector(".conduct").getAttribute("data-status"), "raised-with-court");
  assert.match(env.document.activeElement.textContent, /Entries \(1\)/, "focus was lost with the button that was pressed");
});

// --- the filter and the grouping ---

test("the status filter asks the server, and the newest answer wins when replies arrive out of order", async () => {
  const env = await open({ entries: [entry(), entry({ id: ID2, status: "withdrawn", status_label: "Withdrawn", text: "Withdrawn one" })] });
  await env.go(tab(A));
  const select = env.document.getElementById("conduct-filter");
  env.cfg.hold = true;
  select.value = "all";
  select.dispatchEvent(new Ev("change"));
  await env.flush();
  const slowAll = env.only("GET", /conduct\?status=all$/);
  select.value = "active";
  select.dispatchEvent(new Ev("change"));
  await env.flush();
  const latest = env.find("GET", /conduct\?status=active$/).filter((r) => !r.settled).at(-1);

  latest.respond({ notice: NOTICE, conduct: [entry()], groups: [group([entry()])], counts: {}, suggestions: { bears_on: [], by_whom: [] } });
  await env.flush();
  slowAll.respond({ notice: NOTICE, conduct: [entry(), entry({ id: ID2, status: "withdrawn", status_label: "Withdrawn", text: "Withdrawn one" })],
    groups: [], counts: {}, suggestions: { bears_on: [], by_whom: [] } });
  await env.flush();

  assert.match(env.main().textContent, /Entries \(1\)/);
  assert.doesNotMatch(env.main().textContent, /Withdrawn one/);
  assert.equal(select.value, "active");
});

test("group by rule shows one heading per rule with its summary, from the server's groups, without asking again", async () => {
  const e1 = entry({ id: ID1, date: "2026-01-05", text: "First" }), e2 = entry({ id: ID2, date: "2026-03-01", text: "Third" });
  const e3 = entry({ id: "ce_" + "3".repeat(12), date: "2026-02-03", text: "Other", bears_on: "Order of March 3" });
  const env = await open({ entries: [e1, e3, e2], groups: [
    group([e1, e2], { after_warning: { total: 1, court: 1, other_party: 0 }, delay_days: 10, expense_cents: 2000, expense: "20.00" }),
    group([e3]),
  ] });
  await env.go(tab(A));
  const requests = env.requests.length;
  const toggle = byText(env.main(), "button", "Group by rule");
  assert.equal(toggle.getAttribute("aria-pressed"), "false");
  toggle.click();
  await env.flush();
  assert.equal(toggle.getAttribute("aria-pressed"), "true");
  assert.equal(env.requests.length, requests, "grouping must not reload");
  const heads = env.main().querySelectorAll(".conduct-group-head").map((h) => h.textContent);
  assert.equal(heads.length, 2);
  assert.match(heads[0], /Local Rule 99\(a\)/);
  assert.match(heads[0], /2 entries, Jan 5, 2026 to Mar 1, 2026/);
  assert.match(heads[0], /after a warning: 1 \(court 1, other party 0\)/);
  assert.match(heads[0], /delay as stated: 10 days/);
  assert.match(heads[0], /expense as stated: \$20\.00/);
  assert.match(heads[1], /Order of March 3/);
  assert.equal(env.main().querySelectorAll(".conduct").length, 3);
  toggle.click();
  await env.flush();
  assert.equal(env.main().querySelectorAll(".conduct-group-head").length, 0);
  assert.equal(env.main().querySelectorAll(".conduct").length, 3);
});

// --- download ---

test("download table asks for the table the page is showing and saves it as a file", async () => {
  const env = await open({ entries: [entry()], export: ok({ format: "md", filename: "conduct-log.md", text: "| table |", summary_text: null,
    count: 1, notice: NOTICE }) });
  await env.go(tab(A));
  const btn = byText(env.main(), "button", "Download table");
  btn.click();
  await env.flush();
  const req = env.only("GET", /\/conduct\/export\?/);
  assert.ok(req.url.includes(A.id));
  assert.equal(req.path.split("?")[1], "format=md&sort=date&status=active");
  assert.deepEqual(env.downloads.map((d) => [d.download, d.text]), [["conduct-log.md", "| table |\n"]]);
  assert.equal(btn.disabled, false);
});

test("download follows the grouping, the filter, the format and the inference box", async () => {
  const env = await open({ entries: [entry()], export: ok({ format: "csv", filename: "conduct-log.csv", text: "a,b", summary_text: "s,t",
    count: 1, notice: NOTICE }) });
  await env.go(tab(A));
  byText(env.main(), "button", "Group by rule").click();
  const select = env.document.getElementById("conduct-filter");
  select.value = "all";
  select.dispatchEvent(new Ev("change"));
  env.document.getElementById("conduct-format").value = "csv";
  env.document.getElementById("conduct-with-inference").checked = true;
  await env.flush();
  byText(env.main(), "button", "Download table").click();
  await env.flush();
  assert.equal(env.only("GET", /\/conduct\/export\?/).path.split("?")[1], "format=csv&sort=rule&status=all&with_inference=1");
  assert.deepEqual(env.downloads.map((d) => d.download), ["conduct-log.csv", "conduct-log.summary.csv"]);
});

test("the download button is off while the table is being made, and a refusal is shown", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  const btn = byText(env.main(), "button", "Download table");
  btn.click();
  await env.flush();
  assert.equal(btn.disabled, true);
  btn.click();
  await env.flush();
  assert.equal(env.find("GET", /\/conduct\/export\?/).length, 1);
  env.only("GET", /\/conduct\/export\?/).respond({ error: "Could not make the table." }, 500);
  await env.flush();
  assert.equal(env.downloads.length, 0);
  assert.equal(env.main().querySelector(".conduct-download-error").textContent, "Could not make the table.");
  assert.equal(btn.disabled, false);
});

test("a table that arrives after the user moved on is not downloaded, and the page says so", async () => {
  const env = await open({ entries: [entry()] });
  await env.go(tab(A));
  byText(env.main(), "button", "Download table").click();
  await env.flush();
  const req = env.only("GET", /\/conduct\/export\?/);
  await env.go(tab(B));
  req.respond({ format: "md", filename: "conduct-log.md", text: "| table |", summary_text: null, count: 1, notice: NOTICE });
  await env.flush();
  assert.equal(env.downloads.length, 0);
  assert.match(env.toast(), /Alpha v\. City/);
});
