// Behaviour tests for the "Finding a lawyer" tab of the real matterkit/webui_static/app.js, in the same vm
// and DOM shim as run.mjs. Run: node tests/webui_js/outreach.mjs        (Node 18 or newer; no packages)
// Everything is synthetic. The board is answered from `cfg`; every write, script and download is held
// until the test answers it by hand, so the order things finish in is the test's to choose.
//
// How the tab could fail, and the test that catches it: it offers an email it can't write (no address, no
// follow-up left, a closed office); it links to anything but a mailto: address; an older script answer
// replaces a newer one; a form sends twice, loses an error, or writes into another case's page after the
// user moved on; a withdrawal or a reply is saved without the reason or outcome it needs; the settings
// form drops a cleared field instead of clearing it; the efforts list downloads after the user left;
// saving one form loses what was typed in another; an emptied number box saves 0; the board keeps an old
// follow-up schedule; a page left open past midnight logs yesterday's date; a long address is cut short;
// a decline is picked for the person.
import test from "node:test";
import assert from "node:assert/strict";
import { A, B, Ev, boot, byText, caseHash, fixtureHandler, ok } from "./dom.mjs";

const OR1 = "or_" + "1".repeat(12), OR2 = "or_" + "2".repeat(12), OR3 = "or_" + "3".repeat(12), OR4 = "or_" + "4".repeat(12);
const OA1 = "oa_" + "1".repeat(12), OM1 = "om_" + "1".repeat(12), OM2 = "om_" + "2".repeat(12);
const CHOICES = {
  channels: [["email", "Email"], ["phone", "Phone call"], ["voicemail", "Voicemail"]],
  outcomes: [["no_answer", "No answer"], ["left_message", "Left a message"], ["awaiting_reply", "Sent; waiting for a reply"],
             ["call_back", "Asked you to call or write back"], ["consult_scheduled", "Consultation scheduled"], ["declined", "Declined"]],
  posture: ["court", "role", "issue_general", "sender_name", "callback_phone"],
  required: ["court", "role", "issue_general", "sender_name"],
};
const attempt = (over = {}) => ({ id: OA1, recipient_id: OR1, occurred_on: "2026-12-01", channel: "email", channel_label: "Email",
  direction: "out", outcome: "awaiting_reply", outcome_label: "Sent; waiting for a reply", due_on: null, note: "synthetic note",
  source: "person", created_by: "human:tester", status: "active", ...over });
const office = (over = {}) => ({ id: OR1, name: "Avery Example", org: "Example Law", email: "avery@example.org", phone: null,
  intake_url: null, source_url: "https://example.org/avery", found_via: "added to track contact", stage: "tracked",
  flags: ["manual-entry"], added_by: "human:tester", state: "waiting", state_label: "Waiting for a reply", closed: false,
  next_on: "2026-12-08", action: "send a follow-up (1 of 1)", due: true, overdue_days: 3, follow_ups_left: 1,
  attempt_count: 1, last: null, attempts: [attempt()], ...over });
const closedOffice = (over = {}) => office({ id: OR2, name: "Blake Example", email: null, state: "declined", state_label: "Declined",
  closed: true, due: false, action: null, next_on: null, overdue_days: 0, follow_ups_left: null, attempts: [], ...over });
const reply = (over = {}) => ({ id: OM1, recipient_id: OR1, name: "Avery Example", address: "avery@example.org", subject: "Re: inquiry",
  message_on: "2026-12-05", suggested_outcome: "unclear", excerpt: "Happy to talk next week.", review: "pending", ...over });
const isoToday = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };

async function open(cfg = {}) {
  cfg.board ??= [office()];
  cfg.due ??= [];
  cfg.replies ??= [];
  cfg.settings ??= { posture: { court: "the District Court of Example", role: "a self-represented party" }, follow_up_days: 7, max_follow_ups: 1, watch_names: false };
  const handler = (req) => {
    if (req.method !== "GET") return undefined;
    if (/\/status$/.test(req.path)) {
      return ok({ case: A, status: { assertions: 0, documents_total: 1, unverified_authorities: 0, outreach_due: cfg.dueCount ?? 0, outreach_replies: cfg.replyCount ?? 0 } });
    }
    if (/\/outreach$/.test(req.path)) return ok({ board: cfg.board, due: cfg.due, replies: cfg.replies, settings: cfg.settings, choices: CHOICES });
    return fixtureHandler(req);
  };
  const env = await boot({ handler });
  env.cfg = cfg;
  return env;
}
const tab = (c) => caseHash(c, "outreach");
const $ = (env, id) => env.document.getElementById(id);
const card = (env, name) => {
  const hits = env.main().querySelectorAll(".outreach").filter((li) => li.querySelector(".amend-text").textContent === name);
  assert.equal(hits.length, 1, `one card for ${name}`);
  return hits[0];
};
const names = (env) => env.main().querySelectorAll(".outreach").map((li) => li.querySelector(".amend-text").textContent);
const actions = (li) => { const box = li.querySelector(".amend-actions"); return box ? box.querySelectorAll("button").map((b) => b.textContent) : []; };
const boardReads = (env) => env.find("GET", /\/outreach$/).length;

// --- what the tab shows ---

test("the tab lists each office with where it stands, how to reach it and what happened", async () => {
  const env = await open({ due: [{ recipient_id: OR1, name: "Avery Example", org: "Example Law", state: "waiting", state_label: "Waiting for a reply",
    due_on: "2026-12-08", action: "send a follow-up (1 of 1)", overdue_days: 3 }] });
  await env.go(tab(A));
  const text = env.main().textContent;
  for (const want of ["Finding a lawyer", "Needs a next step", "Avery Example (Example Law): send a follow-up (1 of 1), 3 days overdue",
    "Waiting for a reply", "avery@example.org", "https://example.org/avery", "Added by tester", "What happened (1)",
    "you contacted them. Sent; waiting for a reply", "Note: synthetic note", "never sends anything"]) {
    assert.ok(text.includes(want), `missing: ${want}`);
  }
  assert.equal(card(env, "Avery Example").getAttribute("data-state"), "waiting");
  const link = env.main().querySelectorAll("a").find((a) => a.textContent === "Finding a lawyer");
  assert.equal(link.getAttribute("href"), tab(A));
  assert.equal(link.getAttribute("aria-current"), "page");
});

test("the overview says how many offices need a next step and how many replies wait, and links to the tab", async () => {
  const env = await open({ dueCount: 2, replyCount: 1 });
  await env.go(caseHash(A, "overview"));
  assert.match(env.main().textContent, /2 lawyers’ offices need a next step; 1 reply from an office to review/);
  const link = env.main().querySelectorAll(".attention")[0].querySelectorAll("a").find((a) => a.textContent === "Finding a lawyer");
  assert.equal(link.getAttribute("href"), tab(A));

  const one = await open({ dueCount: 1 });
  await one.go(caseHash(A, "overview"));
  assert.match(one.main().textContent, /1 lawyer’s office needs a next step/);
  assert.doesNotMatch(one.main().textContent, /to review/);
  const none = await open();
  await none.go(caseHash(A, "overview"));
  assert.doesNotMatch(none.main().querySelector(".attention").textContent, /lawyer/);
});

test("closed offices are kept apart: open ones first, closed ones on their own, everyone under All offices", async () => {
  const env = await open({ board: [office(), closedOffice()] });
  await env.go(tab(A));
  assert.deepEqual(names(env), ["Avery Example"]);
  byText(env.main(), "button", "Closed").click();
  await env.flush();
  assert.deepEqual(names(env), ["Blake Example"]);
  assert.equal(byText(env.main(), "button", "Closed").getAttribute("aria-pressed"), "true");
  assert.equal(byText(env.main(), "button", "Still open").getAttribute("aria-pressed"), "false");
  byText(env.main(), "button", "All offices").click();
  await env.flush();
  assert.deepEqual(names(env), ["Avery Example", "Blake Example"]);
  assert.equal(boardReads(env), 1, "switching the filter asks the server nothing");
});

test("no email is offered while a reply waits for review", async () => {
  const env = await open({ board: [office({ reply_waiting: true, action: "review the reply they sent" })] });
  await env.go(tab(A));
  assert.deepEqual(actions(card(env, "Avery Example")), ["Call script", "Voicemail script"]);
});

test("an email is offered only when one can be written: an address, and not contacted or a follow-up left", async () => {
  const env = await open({ board: [
    office(),
    office({ id: OR2, name: "No Address", email: null, state: "not_contacted", state_label: "Not contacted yet", attempts: [], action: null, due: false }),
    office({ id: OR3, name: "Used Up", follow_ups_left: 0, action: null, due: false }),
    office({ id: OR4, name: "Fresh", state: "not_contacted", state_label: "Not contacted yet", attempts: [], action: null, due: false, follow_ups_left: null }),
  ] });
  await env.go(tab(A));
  assert.deepEqual(actions(card(env, "Avery Example")), ["Write a follow-up", "Call script", "Voicemail script"]);
  assert.deepEqual(actions(card(env, "No Address")), ["Call script", "Voicemail script"]);
  assert.deepEqual(actions(card(env, "Used Up")), ["Call script", "Voicemail script"]);
  assert.deepEqual(actions(card(env, "Fresh")), ["Write the first email", "Call script", "Voicemail script"]);

  const closed = await open({ board: [closedOffice()] });
  await closed.go(tab(A));
  byText(closed.main(), "button", "Closed").click();
  await closed.flush();
  assert.deepEqual(actions(card(closed, "Blake Example")), []);
});

// --- messages: shown, copied, handed to the person's mail program; never sent ---

test("the email comes back as text with a mailto: link and copy buttons", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(env.main(), "button", "Write a follow-up").click();
  await env.flush();
  const mailto = "mailto:avery@example.org?subject=Following%20up&body=Dear%20Avery%20Example%2C";
  env.only("GET", /\/outreach\/offices\/or_1{12}\/script\?kind=email$/).respond({ kind: "follow_up", recipient_id: OR1, to: "avery@example.org",
    name: "Avery Example", subject: "Following up", body: "Dear Avery Example,\n\nFollowing up.", mailto });
  await env.flush();
  const li = card(env, "Avery Example");
  assert.equal(li.querySelector(".outreach-text").textContent, "To: avery@example.org\nSubject: Following up\n\nDear Avery Example,\n\nFollowing up.");
  assert.equal(byText(li, "a", "Open in my mail program").getAttribute("href"), mailto);
  byText(li, "button", "Copy the message").click();
  await env.flush();
  assert.deepEqual(env.clipboard, ["Dear Avery Example,\n\nFollowing up."]);
  assert.match(li.textContent, /doesn't send it/);
  assert.equal(env.find("POST", /./).length, 0, "nothing is written by showing a message");
});

test("a link that is not mailto: is never made into a link", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(env.main(), "button", "Write a follow-up").click();
  await env.flush();
  env.only("GET", /script\?kind=email$/).respond({ kind: "follow_up", to: "avery@example.org", name: "Avery Example", subject: "S", body: "B",
    mailto: "javascript:alert(1)" });
  await env.flush();
  assert.equal(card(env, "Avery Example").querySelectorAll("a").length, 0);
  assert.ok(card(env, "Avery Example").querySelector(".outreach-text"), "the text is still shown");
});

test("when two scripts are asked for, the newer one stays on screen whatever order the answers come in", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(env.main(), "button", "Call script").click();
  byText(env.main(), "button", "Voicemail script").click();
  await env.flush();
  const call = env.only("GET", /script\?kind=call$/), voicemail = env.only("GET", /script\?kind=voicemail$/);
  voicemail.respond({ kind: "voicemail", recipient_id: OR1, name: "Avery Example", text: "VOICEMAIL" });
  await env.flush();
  call.respond({ kind: "call", recipient_id: OR1, name: "Avery Example", text: "CALL" });
  await env.flush();
  assert.equal(card(env, "Avery Example").querySelector(".outreach-text").textContent, "VOICEMAIL");
});

test("a refused script says why, in the card", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(env.main(), "button", "Voicemail script").click();
  await env.flush();
  env.only("GET", /script\?kind=voicemail$/).respond({ error: "A voicemail needs your call-back number. Add it under About you and the case." }, 400);
  await env.flush();
  assert.match(card(env, "Avery Example").querySelector(".error").textContent, /call-back number/);
});

// --- logging, withdrawing ---

test("logging an attempt sends what was chosen, once, then reloads the board", async () => {
  const env = await open();
  await env.go(tab(A));
  $(env, `log-${OR1}-channel`).value = "phone";
  $(env, `log-${OR1}-outcome`).value = "left_message";
  $(env, `log-${OR1}-note`).value = "  rang twice  ";
  const li = card(env, "Avery Example");
  const form = li.querySelector(".outreach-log");
  form.dispatchEvent(new Ev("submit"));
  form.dispatchEvent(new Ev("submit"));  // Enter pressed twice in a field: the disabled button can't stop that
  await env.flush();
  const post = env.only("POST", /\/outreach\/offices\/or_1{12}\/attempts$/);
  assert.deepEqual(post.json(), { occurred_on: isoToday(), channel: "phone", direction: "out", outcome: "left_message", due_on: "", note: "rang twice" });
  post.respond({ attempt: attempt({ channel: "phone", outcome: "left_message" }), warning: null, office: office() });
  await env.flush();
  assert.equal(env.toast(), "Logged in Alpha v. City.");
  assert.equal(boardReads(env), 2, "the board was read again");
});

test("an email office starts the form on email and waiting; others on a phone call with no answer", async () => {
  const env = await open({ board: [office(), office({ id: OR2, name: "Phone Only", email: null })] });
  await env.go(tab(A));
  assert.equal($(env, `log-${OR1}-channel`).value, "email");
  assert.equal($(env, `log-${OR1}-outcome`).value, "awaiting_reply");
  assert.equal($(env, `log-${OR2}-channel`).value, "phone");
  assert.equal($(env, `log-${OR2}-outcome`).value, "no_answer");
  assert.equal($(env, `log-${OR1}-date`).getAttribute("max"), isoToday(), "no date in the future");
});

test("a refused attempt keeps the form and shows why; a warning rides along in the toast", async () => {
  const env = await open();
  await env.go(tab(A));
  const li = card(env, "Avery Example");
  byText(li, "button", "Log it").click();
  await env.flush();
  env.only("POST", /\/attempts$/).respond({ error: "give the consultation date as the due date (YYYY-MM-DD)" }, 400);
  await env.flush();
  assert.equal(li.querySelector(".outreach-log").querySelector(".error").textContent, "give the consultation date as the due date (YYYY-MM-DD)");
  assert.equal(boardReads(env), 1);
  assert.equal(byText(li, "button", "Log it").disabled, false);

  byText(li, "button", "Log it").click();
  await env.flush();
  env.find("POST", /\/attempts$/)[1].respond({ attempt: attempt(), warning: "This office already declined. The attempt is logged.", office: office() });
  await env.flush();
  assert.equal(env.toast(), "Logged in Alpha v. City. This office already declined. The attempt is logged.");
});

test("an answer that arrives after the user moved to another case only shows in the toast", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(card(env, "Avery Example"), "button", "Log it").click();
  await env.flush();
  const post = env.only("POST", /\/attempts$/);
  await env.go(tab(B));
  post.respond({ error: "Could not save that." }, 500);
  await env.flush();
  assert.equal(card(env, "Avery Example").querySelector(".outreach-log").querySelector(".error").textContent, "", "Alpha's error must not appear on Beta's page");
  assert.match(env.toast(), /Alpha v\. City/);
  assert.match(env.toast(), /Could not save that\./);
});

test("withdrawing an entry needs a reason, and sends it", async () => {
  const env = await open();
  await env.go(tab(A));
  const form = card(env, "Avery Example").querySelector(".outreach-withdraw-form");
  byText(form, "button", "Withdraw this entry").click();
  await env.flush();
  assert.equal(env.find("POST", /withdraw$/).length, 0);
  assert.match(form.querySelector(".error").textContent, /Say why/);
  $(env, `withdraw-${OA1}`).value = " logged twice ";
  byText(form, "button", "Withdraw this entry").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/attempts\/oa_1{12}\/withdraw$/);
  assert.deepEqual(post.json(), { reason: "logged twice" });
  post.respond({ attempt: attempt({ status: "withdrawn" }), office: office({ attempts: [] }) });
  await env.flush();
  assert.match(env.toast(), /^Withdrawn in Alpha v\. City\./);
});

// --- replies the mail check found ---

test("a reply is logged only once a person says what it says; dismissing sends nothing else", async () => {
  const env = await open({ replies: [reply(), reply({ id: OM2, name: "Blake Example", suggested_outcome: "declined", excerpt: "We can't take it." })] });
  await env.go(tab(A));
  assert.match(env.main().textContent, /Replies to review \(2\)/);
  assert.match(env.main().textContent, /Happy to talk next week\./);
  const items = env.main().querySelectorAll(".outreach-reply");
  assert.equal($(env, `reply-outcome-${OM1}`).value, "", "an unclear guess is not picked for the person");
  assert.equal($(env, `reply-outcome-${OM2}`).value, "", "a guess that would close the office is never picked for the person");
  assert.match(items[1].textContent, /thinks this says: Declined/);
  assert.ok(!$(env, `reply-outcome-${OM1}`).querySelectorAll("option").some((o) => o.value === "awaiting_reply"), "a reply is never 'still waiting'");

  byText(items[0], "button", "Confirm and log it").click();
  await env.flush();
  assert.equal(env.find("POST", /replies/).length, 0);
  assert.match(items[0].querySelector(".error").textContent, /Pick what the reply says/);

  $(env, `reply-outcome-${OM1}`).value = "call_back";
  byText(items[0], "button", "Confirm and log it").click();
  await env.flush();
  const confirm = env.only("POST", /\/outreach\/replies\/om_1{12}$/);
  assert.deepEqual(confirm.json(), { decision: "confirm", outcome: "call_back", due_on: "" });

  byText(items[1], "button", "Dismiss").click();
  await env.flush();
  assert.deepEqual(env.only("POST", /\/outreach\/replies\/om_2{12}$/).json(), { decision: "dismiss" });
});

test("no replies, no replies section", async () => {
  const env = await open();
  await env.go(tab(A));
  assert.doesNotMatch(env.main().textContent, /Replies to review/);
});

// --- adding an office, the case's details, the list of efforts ---

test("an office needs a name before anything is sent", async () => {
  const env = await open();
  await env.go(tab(A));
  const form = byText(env.main(), "button", "Add the office").closest("form");
  byText(form, "button", "Add the office").click();
  await env.flush();
  assert.match(form.querySelector(".error").textContent, /name/);
  $(env, "outreach-add-name").value = "Casey Example";
  assert.equal(env.find("POST", /offices$/).length, 0);

  $(env, "outreach-add-found").value = "named by the bar referral line";
  $(env, "outreach-add-phone").value = "555 010 0100";
  byText(form, "button", "Add the office").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/offices$/);
  assert.deepEqual(post.json(), { name: "Casey Example", org: "", email: "", phone: "555 010 0100", intake_url: "", source_url: "",
    found_via: "named by the bar referral line", practice_area: "", jurisdiction: "" });
  post.respond({ office: office({ id: OR3, name: "Casey Example" }) });
  await env.flush();
  assert.equal(env.toast(), "Casey Example added to Alpha v. City.");
});

test("the case details save every field, so emptying one clears it, with the follow-up cadence", async () => {
  const env = await open();
  await env.go(tab(A));
  assert.equal($(env, "about-court").value, "the District Court of Example");
  const label = (id) => env.main().querySelectorAll("label").find((l) => l.getAttribute("for") === id).textContent;
  assert.equal(label("about-court"), "Court");
  assert.equal(label("about-callback_phone"), "Your call-back number (optional)");
  $(env, "about-court").value = "";
  $(env, "about-sender_name").value = " Sam Example ";
  $(env, "about-follow-up-days").value = "10";
  $(env, "about-watch-names").checked = true;
  byText(env.main(), "button", "Save").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/settings$/);
  assert.deepEqual(post.json(), { posture: { court: "", role: "a self-represented party", issue_general: "", sender_name: "Sam Example", callback_phone: "" },
    follow_up_days: 10, max_follow_ups: 1, watch_names: true });
  post.respond({ settings: {} });
  await env.flush();
  assert.equal(env.toast(), "Saved for Alpha v. City.");
});

test("a new follow-up limit changes the advice on the page at once, and keeps what is typed elsewhere", async () => {
  const env = await open();
  await env.go(tab(A));
  assert.ok(byText(env.main(), "button", "Write a follow-up"));
  $(env, "outreach-add-name").value = "half typed";
  $(env, "about-max-follow-ups").value = "0";
  byText(env.main(), "button", "Save").click();
  await env.flush();
  env.cfg.board = [office({ state: "no_response", state_label: "No response", closed: true, due: false, action: null, next_on: null, follow_ups_left: 0 })];
  env.only("POST", /\/outreach\/settings$/).respond({ settings: {} });
  await env.flush();
  assert.equal(boardReads(env), 2);
  assert.deepEqual(names(env), []);
  assert.doesNotMatch(env.main().textContent, /send a follow-up/);
  assert.equal($(env, "outreach-add-name").value, "half typed");
});

test("settings saved after the user moved on do not touch the other case's page", async () => {
  const env = await open();
  await env.go(tab(A));
  byText(env.main(), "button", "Save").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/settings$/);
  await env.go(tab(B));
  const reads = boardReads(env);
  post.respond({ settings: {} });
  await env.flush();
  assert.equal(boardReads(env), reads);
  assert.equal(env.toast(), "Saved for Alpha v. City.");
});

test("an address with no page behind it is not written to, and the page says how to fix that", async () => {
  const env = await open({ board: [office({ email_problem: "has an email address but no page on file that publishes it" })] });
  await env.go(tab(A));
  const li = card(env, "Avery Example");
  assert.deepEqual(actions(li), ["Call script", "Voicemail script"]);
  assert.match(li.textContent, /No email can be written yet: this office has an email address but no page on file/);
});

test("contact details send only what changed, and a refusal stays on the form", async () => {
  const env = await open();
  await env.go(tab(A));
  $(env, `contact-${OR1}-phone`).value = " 555 010 0100 ";
  byText(env.main(), "button", "Save contact details").click();
  byText(env.main(), "button", "Save contact details").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/offices\/or_1{12}\/contact$/);
  assert.deepEqual(post.json(), { phone: "555 010 0100" });
  post.respond({ office: office({ phone: "555 010 0100" }) });
  await env.flush();
  assert.equal(env.toast(), "Avery Example updated in Alpha v. City.");
  assert.equal(boardReads(env), 2);

  $(env, `contact-${OR1}-email`).value = "";
  $(env, `contact-${OR1}-source`).value = "https://example.org/avery/contact";
  byText(env.main(), "button", "Save contact details").click();
  await env.flush();
  const again = env.find("POST", /contact$/).at(-1);
  assert.deepEqual(again.json(), { email: "", source_url: "https://example.org/avery/contact" });
  again.respond({ error: "refused for a test" }, 400);
  await env.flush();
  const form = byText(env.main(), "button", "Save contact details").closest("form");
  assert.equal(form.querySelector(".error").textContent, "refused for a test");
});

test("the list of efforts downloads under the server's name; the spreadsheet has no declaration", async () => {
  const env = await open();
  await env.go(tab(A));
  const decl = $(env, "efforts-declaration");
  decl.checked = true;
  $(env, "efforts-format").value = "csv";
  $(env, "efforts-format").dispatchEvent(new Ev("change"));
  assert.equal(decl.disabled, true);
  assert.equal(decl.checked, false);
  byText(env.main(), "button", "Download the list").click();
  await env.flush();
  env.only("GET", /\/outreach\/efforts\?format=csv&declaration=0$/).respond({ format: "csv", filename: "efforts-to-obtain-counsel.csv", text: "date,office\n" });
  await env.flush();
  assert.deepEqual(env.downloads.map((d) => [d.download, d.text]), [["efforts-to-obtain-counsel.csv", "date,office\n"]]);
  assert.match(env.toast(), /Check every row/);
});

test("a list that arrives after the user moved on is not downloaded, and the toast says so", async () => {
  const env = await open();
  await env.go(tab(A));
  $(env, "efforts-declaration").checked = true;
  byText(env.main(), "button", "Download the list").click();
  await env.flush();
  const req = env.only("GET", /\/outreach\/efforts\?format=md&declaration=1$/);
  await env.go(tab(B));
  req.respond({ format: "md", filename: "efforts-to-obtain-counsel.md", text: "# list" });
  await env.flush();
  assert.equal(env.downloads.length, 0);
  assert.match(env.toast(), /Alpha v\. City/);
});

// --- typed work survives a save elsewhere on the tab ---

test("saving one form keeps what was typed in the others, and empties the one that was saved", async () => {
  const env = await open({ board: [office(), office({ id: OR2, name: "Blake Example", email: null, attempts: [] })], replies: [reply()] });
  await env.go(tab(A));
  $(env, `log-${OR2}-note`).value = "half-written";
  $(env, `log-${OR2}-outcome`).value = "call_back";
  $(env, `withdraw-${OA1}`).value = "typed reason";
  $(env, `reply-due-${OM1}`).value = "2026-12-20";
  $(env, "about-court").value = "unsaved court";
  $(env, "outreach-add-name").value = "Casey Example";
  $(env, "outreach-add-found").value = "a friend";
  $(env, `log-${OR1}-note`).value = "saved note";
  byText(card(env, "Avery Example"), "button", "Log it").click();
  await env.flush();
  env.only("POST", /or_1{12}\/attempts$/).respond({ attempt: attempt(), warning: null, office: office() });
  await env.flush();
  const kept = () => {
    assert.equal($(env, `log-${OR2}-note`).value, "half-written");
    assert.equal($(env, `log-${OR2}-outcome`).value, "call_back");
    assert.equal($(env, `reply-due-${OM1}`).value, "2026-12-20");
    assert.equal($(env, "about-court").value, "unsaved court");
  };
  kept();
  assert.equal($(env, `withdraw-${OA1}`).value, "typed reason");
  assert.equal($(env, "outreach-add-name").value, "Casey Example");
  assert.equal($(env, `log-${OR1}-note`).value, "", "the saved form starts again");
  assert.ok($(env, `log-${OR2}-note`).closest("details").hasAttribute("open"), "a half-filled form stays open");

  byText(env.main(), "button", "Add the office").click();
  await env.flush();
  env.only("POST", /offices$/).respond({ office: office({ id: OR3 }) });
  await env.flush();
  kept();
  assert.equal($(env, "outreach-add-name").value, "");
  byText(env.main(), "button", "Closed").click();
  byText(env.main(), "button", "Still open").click();
  await env.flush();
  kept();
});

test("changing the follow-up schedule redraws the board; an emptied number box is refused, not saved as 0", async () => {
  const env = await open();
  await env.go(tab(A));
  const form = $(env, "about-court").closest("form");
  for (const [id, back] of [["about-max-follow-ups", "1"], ["about-follow-up-days", "7"]]) {
    $(env, id).value = "";
    byText(form, "button", "Save").click();
    await env.flush();
    assert.equal(env.find("POST", /settings$/).length, 0);
    assert.match(form.querySelector(".error").textContent, /^Say how many/);
    $(env, id).value = back;
  }
  env.cfg.board = [office({ action: "send a follow-up (1 of 2)" })];
  $(env, "about-max-follow-ups").value = "2";
  byText(form, "button", "Save").click();
  await env.flush();
  env.only("POST", /settings$/).respond({ settings: {} });
  await env.flush();
  assert.equal(boardReads(env), 2);
  assert.match(card(env, "Avery Example").textContent, /1 of 2/);
});

test("contact details are corrected on the office's own card, sending only what changed", async () => {
  const env = await open({ board: [office({ phone: "555 010 0100" })] });
  await env.go(tab(A));
  const form = card(env, "Avery Example").querySelector(".outreach-contact");
  assert.equal($(env, `contact-${OR1}-email`).value, "avery@example.org");
  byText(form, "button", "Save contact details").click();
  await env.flush();
  assert.equal(env.find("POST", /contact$/).length, 0);
  assert.match(form.querySelector(".error").textContent, /Nothing has changed/);
  $(env, `contact-${OR1}-email`).value = " new@example.org ";
  $(env, `contact-${OR1}-phone`).value = "";
  byText(form, "button", "Save contact details").click();
  await env.flush();
  const post = env.only("POST", /\/outreach\/offices\/or_1{12}\/contact$/);
  assert.deepEqual(post.json(), { email: "new@example.org", phone: "" });
  env.cfg.board = [office({ email: "new@example.org" })];
  post.respond({ office: env.cfg.board[0] });
  await env.flush();
  assert.equal(env.toast(), "Avery Example updated in Alpha v. City.");
  assert.equal($(env, `contact-${OR1}-email`).value, "new@example.org");
});

test("a page left open past midnight moves to the new day, and says so before logging", async () => {
  const env = await open();
  await env.go(tab(A));
  const date = $(env, `log-${OR1}-date`), li = card(env, "Avery Example");
  const later = Date.now() + 86400000;
  env.run(`globalThis.Date = class extends Date { constructor(...a) { super(...(a.length ? a : [${later}])); } }`);
  const d = new Date(later), want = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  byText(li, "button", "Log it").click();
  await env.flush();
  assert.equal(env.find("POST", /attempts$/).length, 0);
  assert.match(li.querySelector(".outreach-log").querySelector(".error").textContent, /new day/);
  assert.equal(date.value, want);
  assert.equal(date.getAttribute("max"), want);
  byText(li, "button", "Log it").click();
  await env.flush();
  assert.equal(env.only("POST", /attempts$/).json().occurred_on, want);
});

test("page addresses are not cut short by the browser", async () => {
  const env = await open();
  await env.go(tab(A));
  assert.equal($(env, "outreach-add-source").getAttribute("maxlength"), null);
  assert.equal($(env, "outreach-add-intake").getAttribute("maxlength"), null);
  assert.equal($(env, "outreach-add-name").getAttribute("maxlength"), "200");
});
