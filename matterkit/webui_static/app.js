// Matter Kit local UI. Every bit of case text is set with textContent; nothing is parsed as HTML.
// The server checks the token, the host and who may do what; this file only draws and asks.

const TOKEN_KEY = "matterkit-token";
const LABELS = [
  ["DOCUMENTED FACT", "Documented fact", "A record in this case shows it. Pick the document and the page."],
  ["ALLEGATION", "Allegation", "Someone says it (a complaint, a letter, a witness), but no record shows it yet."],
  ["INFERENCE", "Inference", "You worked it out from documented facts. Say which ones."],
  ["HYPOTHESIS", "Hypothesis", "A theory about motive or cause. Keep it out of anything you send until a record supports it."],
  ["UNKNOWN", "Unknown", "Something you don't know yet. Writing it down beats assuming."],
];
const LABEL_NAME = Object.fromEntries(LABELS.map(([k, name]) => [k, name]));
const TABS = [
  ["overview", "Overview"], ["documents", "Documents"], ["facts", "Facts"], ["amend", "Next amendment"], ["conduct", "Conduct log"], ["witnesses", "Witnesses"],
  ["outreach", "Finding a lawyer"], ["deadlines", "Deadlines"], ["orders", "Review an order"], ["brief", "Brief check"], ["caselaw", "Case law lookups"], ["packet", "Packet"],
];
const LAYER_NAMES = { "30s": "30-second view", "3min": "3-minute view", "15min": "15-minute view" };

let token = null;
const state = { session: null, cases: [], caseId: null, tab: "overview", layer: "3min", factFilter: "all", amendFilter: "open", conductFilter: "active", conductGroup: false, witnessFilter: "open", outreachFilter: "open" };
const $ = (id) => document.getElementById(id);

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

// --- DOM: build nodes from parts; strings always become text ---
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return n;
}
const clear = (n) => { n.replaceChildren(); return n; };

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.textContent = ""; }, 5000);
}

function storage(fn) { try { return fn(window.sessionStorage); } catch { return null; } }

async function api(method, path, body, raw) {
  const headers = { "X-Matter-Token": token };
  let payload;
  if (raw !== undefined) payload = raw;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  let r;
  try {
    r = await fetch("/api/v0" + path, { method, headers, body: payload, credentials: "omit", cache: "no-store" });
  } catch {
    throw new ApiError(0, "Matter Kit isn't answering. Is the terminal window that started it still open?");
  }
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (!r.ok) throw new ApiError(r.status, (data && data.error) || `Matter Kit answered with error ${r.status}.`);
  return data;
}

// --- small formatters ---
function fmtDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return iso || "";
  return new Date(+m[1], +m[2] - 1, +m[3]).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}
function daysFromToday(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return null;
  const today = new Date(); today.setHours(0, 0, 0, 0);
  return Math.round((new Date(+m[1], +m[2] - 1, +m[3]) - today) / 86400000);
}
function fmtBytes(n) {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
function who(createdBy) {
  if (!createdBy) return "not recorded";
  if (createdBy.startsWith("human:")) return createdBy.slice(6);
  return createdBy.replace("; directed-by:", ", directed by ");
}
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const VERIFICATION = {
  "verified-official": "checked against an official source",
  "secondary-source": "from a secondary source",
  "unverified": "not checked",
};

// --- a small Markdown reader for the packet and brief-check report: headings, lists, quotes,
// bold, code and tables. It builds nodes; it never hands a string to an HTML parser. ---
function inline(s) {
  const out = [];
  // _italic_ only at word edges, so file names such as incident_report.md stay whole
  for (const part of s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[UNSUPPORTED\]|(?<!\w)_(?=\S).+?(?<=\S)_(?!\w))/)) {
    if (!part) continue;
    const bold = /^\*\*([^*]+)\*\*$/.exec(part);
    const code = /^`([^`]+)`$/.exec(part);
    const em = /^_(.+)_$/.exec(part);
    const text = bold ? bold[1] : part;
    if (text === "[UNSUPPORTED]") out.push(el("span", { class: "nosource", text: "No source" }));
    else if (bold) out.push(el("strong", { text }));
    else if (code) out.push(el("code", { text: code[1] }));
    else if (em) out.push(el("em", { text: em[1] }));
    else out.push(text);
  }
  return out;
}
// A row starts with a pipe. "\|" is a literal pipe inside a cell (brief-check escapes them); any other pipe ends the cell.
function tableCells(row) {
  const s = row.trim(), cells = [];
  let cur = "", open = false;  // open: there is text after the last separator
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "\\" && s[i + 1] === "|") { cur += "|"; i++; open = true; }
    else if (s[i] === "|") { cells.push(cur.trim()); cur = ""; open = false; }
    else { cur += s[i]; open = true; }
  }
  if (open) cells.push(cur.trim());
  return cells.slice(1);  // the piece before the leading pipe is empty
}
function mdTable(rows) {
  const head = tableCells(rows[0]);
  const n = Math.max(head.length, 1);
  // every row is exactly as wide as the header: short rows get empty cells, and extra pieces fold back into the last cell
  const fit = (cs) => cs.length > n ? [...cs.slice(0, n - 1), cs.slice(n - 1).join(" | ")] : [...cs, ...Array(n - cs.length).fill("")];
  const body = rows.slice(1).filter((r) => !/^\s*\|?[\s:|-]+\|?\s*$/.test(r));  // drop the |---| rule
  // the report joins several items in one cell with <br>; that exact token becomes a line break, nothing else is read as markup
  const cell = (tag, c) => el(tag, tag === "th" ? { scope: "col" } : {},
    c.split("<br>").map((part, i) => [i ? el("br") : null, inline(part)]));
  return el("div", { class: "wrap" }, el("table", {},
    el("thead", {}, el("tr", {}, fit(head).map((c) => cell("th", c)))),
    el("tbody", {}, body.map((r) => el("tr", {}, fit(tableCells(r)).map((c) => cell("td", c)))))));
}

function renderMarkdown(text) {
  const root = el("div", { class: "doc" });
  let list = null;
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*\|/.test(line)) {  // a run of | lines is one table
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
      i--;
      list = null;
      root.append(mdTable(rows));
      continue;
    }
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    const li = /^\s*[-*]\s+(.*)$/.exec(line);
    const quote = /^>\s?(.*)$/.exec(line);
    if (li) {
      if (!list) root.append(list = el("ul"));
      list.append(el("li", {}, inline(li[1])));
      continue;
    }
    list = null;
    if (h) root.append(el(`h${h[1].length + 1}`, {}, inline(h[2])));
    else if (quote) root.append(el("blockquote", {}, inline(quote[1])));
    else if (line.trim()) root.append(el("p", {}, inline(line)));
  }
  return root;
}

// --- routing: #/ is the case list; #/case/<id>/<tab> is one case ---
function go(hash) { if (location.hash === hash) render(); else location.hash = hash; }
function route() {
  const h = location.hash;
  if (!h.startsWith("#/")) return;
  const [kind, id, tab] = h.slice(2).split("/");
  if (kind === "case" && /^[0-9a-f]{16}$/.test(id || "")) {
    state.caseId = id;
    state.tab = TABS.some(([t]) => t === tab) ? tab : "overview";
  } else {
    state.caseId = null;
  }
  render();
}
const caseHref = (id, tab = "overview") => `#/case/${id}/${tab}`;
const currentCase = () => state.cases.find((c) => c.id === state.caseId);

async function loadCases() {
  state.cases = (await api("GET", "/cases")).cases;
  renderSidebar();
}

function renderSidebar() {
  const s = state.session;
  clear($("brand")).append("Matter Kit", el("small", { text: `Folder: ${s.workspace}` }), el("small", { text: `Working as ${s.operator}` }));
  const kids = (pid) => state.cases.filter((c) => c.parent_id === pid);
  const tree = (pid) => {
    const items = kids(pid);
    if (!items.length) return null;
    return el("ul", pid ? {} : { class: "case-list" }, items.map((c) => el("li", {},
      el("a", { href: caseHref(c.id), "aria-current": c.id === state.caseId ? "page" : null, text: c.title }),
      tree(c.id))));
  };
  clear($("cases")).append(tree(null) || el("p", { class: "muted", text: "No cases yet." }));
  renderNewCase(clear($("new-case")), false);
}

function renderNewCase(box, open) {
  if (!open) {
    box.append(el("button", { class: "btn quiet", type: "button", text: "New case", onclick: () => renderNewCase(clear(box), true) }));
    return;
  }
  const input = el("input", { type: "text", id: "new-case-name", maxlength: 80, autocomplete: "off" });
  const err = el("p", { class: "error", role: "alert" });
  // The first-run question (design 2026-11-09 §2): the key, only when this computer has none. Case law
  // search and cite checking are on for every new case either way.
  const keyInput = state.session && state.session.courtlistener_key ? null
    : el("input", { type: "password", id: "new-case-key", autocomplete: "off", spellcheck: "false", placeholder: "Paste your CourtListener key" });
  const form = el("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      try {
        const { case: made } = await api("POST", "/cases", { name: input.value.trim() });
        const notes = [];
        if (keyInput && keyInput.value.trim()) {
          try {
            await api("POST", "/courtlistener-key", { key: keyInput.value });
            state.session.courtlistener_key = "settings";
          } catch (ex) { notes.push(`Key not saved: ${ex.message}`); }
        }
        await loadCases();
        toast([`Created ${made.title}.`, ...notes].join(" "));
        go(caseHref(made.id));
      } catch (ex) { err.textContent = ex.message; }
    },
  },
  el("label", { for: "new-case-name", text: "Case folder name" }),
  input,
  el("p", { class: "hint", text: "For example: Smith v. City of Example. Letters, numbers, spaces and . , ( ) & ' - are fine." }),
  el("p", { class: "hint", text: "Case law search and citation checks are on for every case. Your AI agents' search words go to CourtListener, and they can describe your facts; for citation checks, only bare citations such as 550 U.S. 544 or 42 U.S.C. § 2000e-3(a) are sent, to CourtListener and Corpus. You can turn them off under Case law lookups." }),
  keyInput && el("div", { class: "field" }, el("label", { for: "new-case-key", text: "Your CourtListener key (free, optional)" }), keyInput,
    el("p", { class: "hint", text: "Case law search and checking case citations need one. It is kept on this computer, never in a case folder. " },
      el("a", { href: state.session.courtlistener_key_url, target: "_blank", rel: "noopener noreferrer", text: "Get a free key at CourtListener" }))),
  err,
  el("div", { class: "row" }, el("button", { class: "btn", type: "submit", text: "Create case" }),
    el("button", { class: "btn quiet", type: "button", text: "Cancel", onclick: () => renderNewCase(clear(box), false) })));
  box.append(form);
  input.focus();
}

// --- main area ---
// Every render bumps this. A request that outlives its view asks its view's `alive()` before it touches the page,
// so a late answer can't rebuild a form for a different case.
let viewGen = 0;
async function render() {
  const mine = ++viewGen;
  const alive = () => mine === viewGen;
  renderSidebar();
  const main = clear($("main"));
  if (!state.caseId) return renderHome(main);
  const c = currentCase();
  if (!c) {
    main.append(el("h1", { class: "center", text: "That case isn't in this workspace." }),
      el("p", {}, el("a", { href: "#/", text: "Back to the case list" })));
    return;
  }
  const parent = c.parent_id && state.cases.find((p) => p.id === c.parent_id);
  main.append(el("header", { class: "caption" },
    el("h1", { text: c.title }),
    el("p", { text: parent ? `Subcase of ${parent.title}. Folder: ${c.rel}` : `Folder: ${c.rel}` })));
  main.append(el("nav", { class: "tabs", "aria-label": "Case sections" }, TABS.map(([t, name]) =>
    el("a", { href: caseHref(c.id, t), "aria-current": t === state.tab ? "page" : null, text: name }))));
  const banner = el("div");
  const panel = el("div");
  main.append(banner, panel);
  pastDueBanner(banner, c.id);
  const views = { overview: viewOverview, documents: viewDocuments, facts: viewFacts, amend: viewAmend, conduct: viewConduct, witnesses: viewWitnesses, outreach: viewOutreach,
                  deadlines: viewDeadlines, orders: viewOrder, brief: viewBrief, caselaw: viewCaselaw, packet: viewPacket };
  try {
    await views[state.tab](panel, c, alive);
  } catch (ex) {
    panel.append(el("p", { class: "error", role: "alert", text: ex.message }));
  }
}

function renderHome(main) {
  main.append(el("header", { class: "caption" }, el("h1", { text: "Your cases" })));
  if (!state.cases.length) {
    main.append(el("p", { class: "lede", text: "There are no cases in this folder yet. Use New case to start one. Matter Kit makes a folder for it with places for filings, evidence, letters and research." }));
    return;
  }
  main.append(el("p", { class: "lede", text: "Pick a case to see what needs attention, add documents and facts, or check a draft before you file it." }),
    el("ul", { class: "attention" }, state.cases.filter((c) => !c.parent_id).map((c) => {
      const subs = state.cases.filter((s) => s.parent_id === c.id).length;
      return el("li", {}, el("a", { href: caseHref(c.id), text: c.title }),
        c.rel !== c.title ? el("span", { class: "muted", text: `Folder: ${c.rel}` }) : null,
        subs ? el("span", { class: "muted", text: plural(subs, "subcase", "subcases") }) : null);
    })));
}

async function pastDueBanner(box, caseId) {
  try {
    const { deadlines } = await api("GET", `/cases/${caseId}/deadlines`);
    const late = deadlines.filter((d) => d.overdue);
    if (!late.length || state.caseId !== caseId) return;
    box.append(el("div", { class: "pastdue", role: "alert" },
      el("strong", { text: late.length === 1 ? "A deadline has passed" : `${late.length} deadlines have passed` }),
      el("ul", {}, late.map((d) => el("li", { text: `${d.label}: was due ${fmtDate(d.due_date)}` }))),
      el("p", { class: "hint", text: "If it was met, extended or no longer applies, record that so this case's list stays accurate." })));
  } catch { /* the deadlines tab shows the error */ }
}

// --- overview: what needs attention ---
async function viewOverview(panel, c) {
  const [{ status }, { deadlines }, { facts }] = await Promise.all([
    api("GET", `/cases/${c.id}/status`), api("GET", `/cases/${c.id}/deadlines`), api("GET", `/cases/${c.id}/facts`)]);
  const next = deadlines.find((d) => !d.overdue);
  const nosource = facts.filter((f) => f.unsupported).length;
  const items = [];
  if (next) {
    const n = daysFromToday(next.due_date);
    items.push(el("li", {}, el("span", {}, el("b", { text: next.label }), ` is due ${fmtDate(next.due_date)}`,
      n != null ? ` (${n === 0 ? "today" : plural(n, "day", "days") + " from now"})` : ""),
    el("a", { href: caseHref(c.id, "deadlines"), text: "All deadlines" })));
  } else {
    items.push(el("li", {}, el("span", { class: "muted", text: "No upcoming deadlines are recorded." })));
  }
  items.push(el("li", {}, el("span", {},
    nosource ? el("span", { class: "nosource", text: plural(nosource, "fact has no source", "facts have no source") })
      : `${plural(status.assertions, "fact", "facts")}, each with a source`,
    nosource ? ` out of ${plural(status.assertions, "fact", "facts")}` : ""),
  el("a", { href: caseHref(c.id, "facts"), text: nosource ? "Find them" : "Facts" })));
  const queued = status.amendments_open || 0;
  if (queued) {
    items.push(el("li", {}, el("span", { text: `${plural(queued, "change", "changes")} queued for the next amended pleading` }),
      el("a", { href: caseHref(c.id, "amend"), text: "Review them" })));
  }
  const people = status.witnesses_open || 0;
  if (people) {
    items.push(el("li", {}, el("span", { text: `${plural(people, "potential witness", "potential witnesses")} still in play` }),
      el("a", { href: caseHref(c.id, "witnesses"), text: "Witnesses" })));
  }
  const lawyers = [status.outreach_due ? plural(status.outreach_due, "lawyer’s office needs a next step", "lawyers’ offices need a next step") : null,
    status.outreach_replies ? plural(status.outreach_replies, "reply from an office to review", "replies from offices to review") : null].filter(Boolean);
  if (lawyers.length) {
    items.push(el("li", {}, el("span", { text: lawyers.join("; ") }), el("a", { href: caseHref(c.id, "outreach"), text: "Finding a lawyer" })));
  }
  const verifyOut = el("span");
  items.push(el("li", {}, el("span", {}, `${plural(status.documents_total, "document", "documents")} registered. `, verifyOut),
    el("button", { class: "btn quiet", type: "button", text: "Check files for changes", onclick: (e) => runVerify(e.target, verifyOut, c) })));
  if (status.unverified_authorities) {
    items.push(el("li", {}, el("span", { text: `${plural(status.unverified_authorities, "cited authority hasn't", "cited authorities haven't")} been checked against a source yet` })));
  }
  panel.append(el("section", {}, el("h2", { text: "What needs attention" }), el("ul", { class: "attention" }, items)));
  const parent = c.parent_id && state.cases.find((p) => p.id === c.parent_id);
  const related = [parent ? [parent, "Main case"] : null,
    ...state.cases.filter((s) => s.parent_id === c.id).map((s) => [s, "Subcase"])].filter(Boolean);
  if (related.length) {
    panel.append(el("section", {}, el("h2", { text: "Related cases" }),
      el("ul", { class: "attention" }, related.map(([r, kind]) =>
        el("li", {}, el("a", { href: caseHref(r.id), text: r.title }), el("span", { class: "muted", text: kind }))))));
  }
}

async function runVerify(btn, out, c) {
  btn.disabled = true;
  out.className = "muted";
  out.textContent = "Checking…";
  try {
    const r = await api("POST", `/cases/${c.id}/verify`, {});
    if (!r.changed && !r.missing) {
      out.className = "done";
      out.textContent = `All ${r.ok} are unchanged since they were added.`;
    } else {
      out.className = "error";
      out.textContent = `${r.changed} changed and ${r.missing} missing: ${r.failures.map((f) => f.rel_path).join(", ")}`;
    }
  } catch (ex) { out.className = "error"; out.textContent = ex.message; }
  btn.disabled = false;
}

// --- documents ---
async function viewDocuments(panel, c) {
  const { documents } = await api("GET", `/cases/${c.id}/documents`);
  const folders = state.session.folders;
  const folder = el("select", { id: "upload-folder" }, folders.map((f) => el("option", { value: f, text: f.replace("_", " "), selected: f === "Evidence" || null })));
  const picker = el("input", { type: "file", multiple: true, id: "upload-files", hidden: true });
  const results = el("ul", { class: "uploads", "aria-live": "polite" });
  const drop = el("div", { class: "drop" },
    el("p", {}, "Drag files here, or ", el("button", { class: "btn quiet", type: "button", text: "choose files", onclick: () => picker.click() }), "."),
    el("div", { class: "row" }, el("label", { for: "upload-folder", text: "Put them in" }), folder),
    el("p", { class: "hint", text: "Matter Kit copies each file into the case folder and records a fingerprint of it, so you can later prove it hasn't changed. It never replaces a file that's already there." }),
    picker, results);
  const send = async (files) => {
    for (const f of files) {
      const line = el("li", { text: `Adding ${f.name} to ${c.title}…` });
      results.append(line);
      try {
        const r = await api("PUT", `/cases/${c.id}/files?folder=${encodeURIComponent(folder.value)}&name=${encodeURIComponent(f.name)}`, undefined, f);
        line.className = "done";
        line.textContent = `Added ${r.rel_path} to ${c.title}.`;
      } catch (ex) { line.className = "error"; line.textContent = `${f.name} was not added to ${c.title}: ${ex.message}`; }
    }
    renderDocTable(table, (await api("GET", `/cases/${c.id}/documents`)).documents);
  };
  picker.addEventListener("change", () => { send([...picker.files]); picker.value = ""; });
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); send([...e.dataTransfer.files]); });

  const scanOut = el("span", { "aria-live": "polite" });
  const verifyOut = el("span", { "aria-live": "polite" });
  const table = el("div", { class: "wrap" });
  panel.append(el("section", {}, el("h2", { text: "Add documents" }), drop,
    el("div", { class: "row" },
      el("button", { class: "btn quiet", type: "button", text: "Look for new files", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const r = await api("POST", `/cases/${c.id}/scan`, {});
          scanOut.className = "done";
          scanOut.textContent = r.added ? `Added ${plural(r.added, "file", "files")} found in ${c.title}'s folder.` : `No new files found in ${c.title}'s folder.`;
          renderDocTable(table, (await api("GET", `/cases/${c.id}/documents`)).documents);
        } catch (ex) { scanOut.className = "error"; scanOut.textContent = ex.message; }
        e.target.disabled = false;
      } }), scanOut),
    el("p", { class: "hint", text: "Copied files into the case folder yourself? Look for new files registers them." })),
  el("section", {}, el("h2", { text: "Documents in this case" }),
    el("div", { class: "row" }, el("button", { class: "btn quiet", type: "button", text: "Check files for changes", onclick: (e) => runVerify(e.target, verifyOut, c) }), verifyOut),
    table));
  renderDocTable(table, documents);
}

function renderDocTable(box, documents) {
  clear(box);
  if (!documents.length) { box.append(el("p", { class: "muted", text: "No documents yet. Add the complaint, orders, letters and evidence you have." })); return; }
  box.append(el("table", {}, el("thead", {}, el("tr", {}, ["Document", "Kind", "Size"].map((h) => el("th", { scope: "col", text: h })))),
    el("tbody", {}, documents.map((d) => el("tr", {}, el("td", { text: d.rel_path }), el("td", { text: d.kind }), el("td", { class: "num", text: fmtBytes(d.bytes) }))))));
}

// --- facts ---
let lastCitation = null;

async function viewTimeline(panel, c, alive, base) {
  panel.append(el("a", { href: caseHref(c.id, "facts"), text: "All facts" }),
    el("h2", { text: "Timeline" }));
  const { dated } = await api("GET", `/cases/${c.id}/timeline`);
  if (!alive()) return;
  if (!dated.length) {
    panel.append(el("p", { text: "Add a date to a new fact to see it here. Hypotheses stay in Facts." }));
    return;
  }
  const list = el("ol", { class: "facts" });
  for (const row of dated) {
    const sources = row.sources.map(s => {
      const label = [s.path, s.locator].filter(Boolean).join(", ");
      if (!s.ref) return el("li", {}, label, el("small", { text: " · Preview requires a PDF page or text line citation in this case." }));
      return el("li", {}, el("a", { href: base + "/" + row.id + "/" + s.ref,
        id: "citation-" + s.ref, text: label, onclick: () => { lastCitation = s.ref; } }));
    });
    list.append(el("li", { class: "fact", "data-label": row.status },
      el("strong", { text: row.date }), row.event && el("span", { class: "label", text: (row.conflict ? " · Dates disagree for " : " · ") + row.event }),
      el("p", { class: "fact-text", text: row.text }),
      el("span", { class: "label", text: LABEL_NAME[row.status] || row.status }),
      sources.length ? el("ul", {}, sources) : el("p", { text: "No source recorded." })));
  }
  panel.append(list);
  if (lastCitation) $("citation-" + lastCitation)?.focus();
}

function passageText(data) {
  const pre = el("pre", { class: "order-text" });
  let number = data.first_line;
  let line = number ? el("span", { class: "source-line" }) : pre;
  const label = () => el("span", { class: "line-number", text: String(number++) + " " });
  if (number) line.append(label());
  for (const [part, marked] of [[data.before, false], [data.match, true], [data.after, false]]) {
    const parts = data.first_line ? part.split("\n") : [part];
    parts.forEach((words, i) => {
      if (i) { pre.append(line); line = el("span", { class: "source-line" }, label()); }
      if (words) line.append(marked ? el("mark", { text: words }) : document.createTextNode(words));
    });
  }
  if (data.first_line) pre.append(line);
  return pre;
}

async function viewPassage(panel, c, alive, base, fact, ref, mode) {
  panel.append(el("a", { href: base, text: "Back to timeline" }));
  if (!/^a_[0-9a-f]{12}$/.test(fact) || !/^[0-9a-f]{64}$/.test(ref) || (mode && mode !== "found"))
    throw new Error("Choose a citation from the timeline.");
  lastCitation = ref;
  const data = await api("GET", `/cases/${c.id}/timeline/${fact}/${ref}` + (mode ? "?found=1" : ""));
  if (!alive()) return;
  const heading = el("h2", { tabindex: "-1", text: [data.path, data.location].join(", ") });
  panel.append(heading, el("p", {}, el("strong", { text: LABEL_NAME[data.status] || data.status }), " · " + data.fact),
    el("p", { text: "Cited location: " + data.locator }));
  if (data.quote) panel.append(el("blockquote", { text: data.quote }));
  if (data.reader) panel.append(el("p", { class: "hint", text: data.reader }));
  panel.append(el("p", { text: data.verdict }));
  const href = base + "/" + fact + "/" + ref;
  if (data.alternative) panel.append(el("a", mode ? { href, text: "Return to cited location" } :
    { href: href + "/found", text: "Open match at " + data.alternative }));
  if (data.image) panel.append(el("h3", { text: "Original page" }),
    el("img", { class: "order-page", src: "data:image/png;base64," + data.image, alt: heading.textContent }));
  if (data.before || data.match || data.after || data.first_line) {
    panel.append(el("h3", { text: data.first_line ? "Source lines" : "Page text" }), passageText(data));
  }
  heading.focus();
}

async function viewIssues(panel, c, alive) {
  const root = `/cases/${c.id}`;
  const [{ issues }, { facts }] = await Promise.all([api("GET", root + "/issues"), api("GET", root + "/facts")]);
  if (!alive()) return;
  const list = el("div");
  const label = el("input", { id: "issue-label", required: true });
  const elements = el("textarea", { id: "issue-elements", required: true });
  const message = el("p", { class: "error", role: "alert" });
  let saving = false;
  async function save(body, button) {
    if (saving || !alive()) return;
    saving = button.disabled = true;
    message.textContent = "";
    let saved = false;
    try {
      await api("POST", root + "/issues", body);
      saved = true;
      if (!alive()) return;
      if (body.action === "add") {
        label.value = "";
        elements.value = "";
      }
      const updated = await api("GET", root + "/issues");
      if (alive()) draw(updated.issues);
    } catch (ex) {
      if (alive()) {
        message.textContent = ex.message;
        // A refused link or unlink usually means the map on screen is out of date.
        if (ex.status === 400 && body.action !== "add") {
          const current = await api("GET", root + "/issues").catch(() => null);
          if (current && alive()) draw(current.issues);
        }
      } else if (!saved) toast(`Couldn't save the issue map change in ${c.title}: ${ex.message}`);  // this map is gone, so its error line can't be seen
    } finally {
      saving = button.disabled = false;
    }
  }
  function row(issue, item) {
    const target = { issue_id: issue.id, element: item.number };
    const box = el("li", { class: "fact" },
      el("strong", { text: item.label }), " · ", el("span", { class: item.gap ? "nosource" : "muted",
        text: item.gap ? "Gap" : "Source linked" }));
    for (const fact of item.links) {
      const unlink = el("button", { type: "button", class: "btn quiet", text: "Unlink",
        onclick: () => save({ ...target, action: "unlink", fact_id: fact.id }, unlink) });
      box.append(el("p", { class: "fact-text", text: fact.text }),
        el("p", { class: "fact-meta" }, LABEL_NAME[fact.status] || fact.status, " · ",
          fact.sources.join(", ") || "No registered source", " · Linked by ", who(fact.linked_by), " ", unlink));
    }
    // Build the case's fact list only when someone opens a picker.
    const chooser = el("div");
    function openPicker() {
      const linked = new Set(item.links.map((link) => link.id));
      const available = facts.filter((f) => !linked.has(f.id));
      if (!available.length) {
        clear(chooser).append(el("p", { class: "muted", text: facts.length ? "All facts linked." : "Add a fact first." }));
        return;
      }
      const choice = el("select", { required: true, "aria-label": "Fact for " + item.label },
        el("option", { value: "", text: "Choose a fact…" }),
        available.map((f) => el("option", { value: f.id, text: `${LABEL_NAME[f.status] || f.status} · ${f.text} (${f.id})` })));
      const link = el("button", { class: "btn", type: "submit", text: "Save link" });
      clear(chooser).append(el("form", { class: "form-panel", onsubmit: (e) => {
        e.preventDefault();
        if (choice.value) save({ ...target, action: "link", fact_id: choice.value }, link);
      } }, choice, link));
      choice.focus();
    }
    chooser.append(el("button", { type: "button", class: "btn quiet", text: "Link a fact", onclick: openPicker }));
    box.append(chooser);
    return box;
  }
  function draw(data) {
    clear(list).append(...data.map((issue) => issue.unreadable ? el("section", {},
      el("h3", { text: `${issue.label} · Unreadable` }), el("p", { class: "nosource", text: issue.unreadable })) : el("section", {},
      el("h3", { text: `${issue.label} · ${issue.elements.length ? issue.gaps + (issue.gaps === 1 ? " gap" : " gaps") : "No elements defined"}` }),
      el("ol", {}, issue.elements.map((item) => row(issue, item))))));
  }
  const add = el("button", { class: "btn", text: "Add issue", type: "submit" });
  panel.append(el("a", { href: caseHref(c.id, "facts"), text: "All facts" }),
    el("h2", { text: "Issue map" }),
    el("p", { text: "A gap means no documented fact with a registered source is linked. Read each source yourself to decide what it supports." }),
    message, list, el("section", {}, el("h3", { text: "Add an issue" }),
      el("form", { class: "form-panel", onsubmit: (e) => {
        e.preventDefault();
        save({ action: "add", label: label.value, elements: elements.value.split("\n").map((s) => s.trim()).filter(Boolean) }, add);
      } }, el("label", {}, "Issue", label), el("label", {}, "Elements, one per line", elements), add)));
  draw(issues);
}

async function viewFacts(panel, c, alive) {
  const base = caseHref(c.id, "facts") + "/timeline";
  const [, , , , section, fact, ref, mode] = location.hash.split("/");
  if (section === "issues") return viewIssues(panel, c, alive);
  if (section === "timeline") {
    if (fact || ref) return viewPassage(panel, c, alive, base, fact, ref, mode);
    return viewTimeline(panel, c, alive, base);
  }
  panel.append(el("a", { href: base, text: "Timeline" }), " · ",
    el("a", { href: caseHref(c.id, "facts") + "/issues", text: "Issue map" }));
  const [{ facts }, { documents }] = await Promise.all([api("GET", `/cases/${c.id}/facts`), api("GET", `/cases/${c.id}/documents`)]);
  panel.append(el("section", {}, el("h2", { text: "Add a fact" }), factForm(c, documents, alive)));
  const list = el("ul", { class: "facts" });
  const filters = [["all", "All"], ["nosource", "No source yet"], ...LABELS.map(([k, name]) => [k, name])];
  const bar = el("div", { class: "segmented", role: "group", "aria-label": "Show" });
  const draw = () => {
    clear(bar).append(...filters.map(([k, name]) => el("button", { type: "button", "aria-pressed": String(state.factFilter === k), text: name,
      onclick: () => { state.factFilter = k; draw(); } })));
    const shown = facts.filter((f) => state.factFilter === "all" || (state.factFilter === "nosource" ? f.unsupported : f.status === state.factFilter));
    clear(list).append(...(shown.length ? shown.map(factItem)
      : [el("li", { class: "muted", text: facts.length ? "No facts match." : "No facts yet. Start with what a document shows." })]));
  };
  panel.append(el("section", {}, el("h2", { text: `Facts in this case (${facts.length})` }),
    el("ul", { class: "legend", "aria-label": "How sure each fact is" }, LABELS.map(([k, name]) =>
      el("li", { class: "fact", "data-label": k }, el("b", { text: name })))),
    bar, list));
  draw();
}

function factItem(f) {
  const src = f.sources.map((s) => s.rel_path + (s.locator ? `, ${s.locator}` : "")).join("; ");
  return el("li", { class: "fact", "data-label": f.status },
    f.date && el("strong", { text: [f.date.date_start, f.date.date_end].filter(Boolean).join(" – ") }),
    el("p", { class: "fact-text", text: f.text }),
    el("p", { class: "fact-meta" }, el("span", { class: "label", text: LABEL_NAME[f.status] || f.status }),
      f.unsupported ? el("span", { class: "nosource", text: "No source yet" }) : src),
    el("p", { class: "fact-meta", text: `Added by ${who(f.created_by)}` }));
}

function factForm(c, documents, alive) {
  const err = el("p", { class: "error", role: "alert" });
  const text = el("textarea", { id: "fact-text", required: true });
  const date = el("input", { id: "fact-date", type: "text", placeholder: "2026-11-06" });
  const until = el("input", { id: "fact-until", type: "text", placeholder: "For a range" });
  const event = el("input", { id: "fact-event", type: "text", placeholder: "Notice delivered" });
  const approximate = el("input", { type: "checkbox" });
  const inferred = el("input", { type: "checkbox" });
  const sources = el("div");
  const addSource = () => {
    const row = el("div", { class: "source-row" },
      el("select", { "aria-label": "Document" }, el("option", { value: "", text: "Pick a document…" }),
        documents.map((d) => el("option", { value: d.id, text: d.rel_path }))),
      el("input", { type: "text", "aria-label": "Page or place in the document", placeholder: "p. 2 or L4-L6", maxlength: 200 }),
      el("button", { class: "btn quiet", type: "button", text: "Remove", onclick: () => row.remove() }),
      el("label", { class: "source-quote" }, "Exact words from this source (optional)",
        el("textarea", { placeholder: "Copy the passage as written." })));
    sources.append(row);
  };
  if (documents.length) addSource();
  const submit = el("button", { class: "btn", type: "submit", text: "Add fact" });
  const form = el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;  // a second Enter or click while the first request is still out
      err.textContent = "";
      const status = form.querySelector("input[name=label]:checked");
      if (!status) { err.textContent = "Pick how sure this fact is."; return; }
      const picked = [...sources.querySelectorAll(".source-row")].map((r) => ({
        document_id: r.querySelector("select").value, locator: r.querySelector("input").value.trim(),
        quote: r.querySelector("textarea").value.trim() })).filter((s) => s.document_id || s.locator || s.quote);
      if (picked.some(s => !s.document_id)) {
        err.textContent = "Pick a document for each location or quote."; return;
      }
      submit.disabled = true;
      try {
        const { fact } = await api("POST", `/cases/${c.id}/facts`, { text: text.value, status: status.value, sources: picked,
          date: date.value.trim(), date_end: until.value.trim(), event: event.value.trim(),
          approximate: approximate.checked, inferred: inferred.checked });
        toast(`Fact added to ${c.title}.${fact.unsupported ? " It has no source yet." : ""}`);
        if (alive()) {
          if (fact.date && fact.status !== "HYPOTHESIS") location.hash = caseHref(c.id, "facts") + "/timeline";
          else render();
        }
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't add the fact to ${c.title}: ${ex.message}`);  // this form is gone, so its error line can't be seen
      }
      submit.disabled = false;
    } },
  el("div", { class: "field" }, el("label", { for: "fact-text", text: "What happened, or what is true?" }), text,
    el("p", { class: "hint", text: "One fact at a time, in plain words. Include the date and who, if you know them." })),
  el("fieldset", {}, el("legend", { text: "How sure is it?" }), LABELS.map(([k, name, help]) =>
    el("label", { class: "choice" }, el("input", { type: "radio", name: "label", value: k }), el("span", {}, el("b", { text: name }), ` ${help}`)))),
  el("fieldset", {}, el("legend", { text: "When did it happen? (optional)" }),
    el("p", { class: "hint", text: "Use a year, month or day (2026, 2026-11 or 2026-11-06). Dated facts appear on the timeline. Hypotheses stay off the timeline." }),
    el("div", { class: "fact-dates" }, el("label", {}, "Date", date), el("label", {}, "End date", until)),
    el("label", { class: "choice" }, approximate, "The date is approximate"),
    el("label", { class: "choice" }, inferred, "I worked out the date from other facts"),
    el("label", {}, "Event name (optional)", event),
    el("p", { class: "hint", text: "Reuse this name to compare dates for the same event." })),
  el("fieldset", {}, el("legend", { text: "Where does it come from?" }),
    el("p", { class: "hint", text: "To open a source from the timeline, enter one PDF page (p. 2) or text lines (L4-L6)." }),
    documents.length ? sources : el("p", { class: "hint", text: "Add documents to this case first; then you can point to them here." }),
    documents.length ? el("button", { class: "btn quiet", type: "button", text: "Add another source", onclick: addSource }) : null),
  err, submit);
  return form;
}

// --- next amendment: changes to make the next time a pleading is amended ---
const AMEND_STATUS = { proposed: "Proposed", approved: "Approved", incorporated: "In the draft", dropped: "Dropped" };
const AMEND_FILTERS = [["open", "Still to do"], ["all", "All changes"]];
// What a person can do from each status: [the status it moves to, the button's words]
const AMEND_ACTIONS = {
  proposed: [["approved", "Approve"], ["incorporated", "Mark “in the draft”"], ["dropped", "Drop"]],
  approved: [["incorporated", "Mark “in the draft”"], ["dropped", "Drop"], ["proposed", "Back to proposed"]],
  incorporated: [["proposed", "Reopen"]],
  dropped: [["proposed", "Reopen"]],
};

function fmtWhen(iso) {
  const d = new Date(iso || "");
  return Number.isNaN(d.getTime()) ? (iso || "") : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

async function viewAmend(panel, c, alive) {
  const [{ facts }, { documents }] = await Promise.all([api("GET", `/cases/${c.id}/facts`), api("GET", `/cases/${c.id}/documents`)]);
  const heading = el("h2", { tabindex: "-1" });
  // built once, so keyboard focus stays on the toggle that was pressed
  const toggles = AMEND_FILTERS.map(([k, name]) => el("button", { type: "button", text: name, onclick: () => { state.amendFilter = k; draw(false); } }));
  const bar = el("div", { class: "segmented", role: "group", "aria-label": "Show" }, toggles);
  const list = el("ul", { class: "amend-list" });
  let latest = 0;  // loads can finish out of order; only the newest request may touch the page
  const draw = async (keepFocus) => {
    const mine = ++latest;
    toggles.forEach((b, i) => b.setAttribute("aria-pressed", String(AMEND_FILTERS[i][0] === state.amendFilter)));
    try {
      const { amendments } = await api("GET", `/cases/${c.id}/amendments?status=${encodeURIComponent(state.amendFilter)}`);
      if (mine !== latest || !alive()) return;  // a newer load, or this view is gone
      heading.textContent = state.amendFilter === "all" ? `All changes (${amendments.length})` : `Changes still to make (${amendments.length})`;
      clear(list).append(...(amendments.length ? amendments.map((a) => amendItem(c, a, () => draw(true), alive))
        : [el("li", { class: "muted", text: state.amendFilter === "all" ? "Nothing has been added yet." : "Nothing is waiting. Add a change above, or choose All changes to see finished and dropped ones." })]));
    } catch (ex) {
      if (mine === latest && alive()) clear(list).append(el("li", { class: "error", role: "alert", text: ex.message }));
      return;
    }
    if (keepFocus) heading.focus();  // the button that was pressed is gone; keep the keyboard in this part of the page
  };
  panel.append(el("section", {}, el("h2", { text: "Add a change" }),
    el("p", { class: "lede", text: "Keep a list of what you want to change the next time you amend a pleading, for example: “attribute all three ER injuries to the jail beating, ¶¶ 37 and 172.” This only keeps the list. It doesn't change your draft or file anything. When you've made a change in the new draft, mark it “in the draft.”" }),
    amendForm(c, facts, documents, alive)),
  el("section", {}, heading, bar, list));
  await draw(false);
}

function amendItem(c, a, redraw, alive) {
  const textId = `amend-text-${a.id}`;
  const noteId = `amend-note-${a.id}`;
  const note = el("input", { type: "text", id: noteId, maxlength: 500, autocomplete: "off" });
  const err = el("p", { class: "error", role: "alert" });
  const actions = el("div", { class: "amend-actions" });
  actions.append(...(AMEND_ACTIONS[a.status] || []).map(([to, name]) => el("button", {
    class: to === "approved" ? "btn" : "btn quiet", type: "button", text: name, "aria-describedby": textId,
    onclick: async () => {
      const buttons = [...actions.querySelectorAll("button")];
      buttons.forEach((b) => { b.disabled = true; });  // one click, one change
      err.textContent = "";
      const label = AMEND_STATUS[to] || to;
      try {
        await api("POST", `/cases/${c.id}/amendments/${a.id}/status`, { status: to, note: note.value.trim() });
        toast(`Marked ${label} in ${c.title}.`);
        if (alive()) await redraw();  // only if this list is still the one on screen
      } catch (ex) {
        if (alive()) {
          err.textContent = ex.message;
          buttons.forEach((b) => { b.disabled = false; });
        } else toast(`Couldn't mark the change ${label} in ${c.title}: ${ex.message}`);  // this list is gone, so its error line can't be seen
      }
    } })));
  const factLinks = a.links.facts.map((f) => el("li", {}, el("span", { class: "label", text: LABEL_NAME[f.label] || f.label || "Unknown" }), " ", f.text || ""));
  const docLinks = a.links.documents.map((d) => el("li", { text: (d.rel_path || d.id) + (d.locator ? `, ${d.locator}` : "") }));
  return el("li", { class: "amend", "data-status": a.status },
    el("p", { class: "amend-head" },
      el("span", { class: "amend-status", text: AMEND_STATUS[a.status] || a.status }),
      a.paragraphs ? el("span", { class: "amend-paras", text: a.paragraphs }) : null,
      a.target !== "complaint" ? el("span", { class: "muted", text: `For: ${a.target}` }) : null),
    el("p", { class: "amend-text", id: textId, text: a.text }),
    a.reason ? el("p", { class: "amend-reason" }, el("b", { text: "Why: " }), a.reason) : null,
    factLinks.length ? el("div", {}, el("p", { class: "amend-label", text: "Facts behind it" }), el("ul", { class: "amend-links" }, factLinks)) : null,
    docLinks.length ? el("div", {}, el("p", { class: "amend-label", text: "Documents" }), el("ul", { class: "amend-links" }, docLinks)) : null,
    el("p", { class: "fact-meta", text: `Added by ${who(a.created_by)}, ${fmtWhen(a.created_at)}` }),
    el("details", { class: "amend-history" }, el("summary", { text: `History (${a.history.length})` }),
      el("ol", {}, a.history.map((h) => el("li", { text: amendHistoryLine(h) })))),
    el("div", { class: "field" }, el("label", { for: noteId, text: "Note (optional)" }), note),
    actions, err);
}

function amendHistoryLine(h) {
  const to = AMEND_STATUS[h.to_status] || h.to_status;
  const what = h.from_status ? `${AMEND_STATUS[h.from_status] || h.from_status} → ${to}` : `Added as ${to}`;
  return `${what}, by ${who(h.recorded_by)}, ${fmtWhen(h.created_at)}${h.note ? `. Note: ${h.note}` : ""}`;
}

function amendForm(c, facts, documents, alive) {
  const err = el("p", { class: "error", role: "alert" });
  const text = el("textarea", { id: "amend-text", required: true });
  const paragraphs = el("input", { type: "text", id: "amend-paras", maxlength: 200, autocomplete: "off" });
  const reason = el("textarea", { id: "amend-reason", class: "short" });
  // facts: a find box over a scrollable list of check boxes, so a case with hundreds of facts stays usable
  const find = el("input", { type: "text", id: "amend-find", autocomplete: "off" });
  const picks = facts.map((f) => ({ f, row: el("label", { class: "choice" }, el("input", { type: "checkbox", name: "amend-fact", value: f.id }),
    el("span", {}, el("b", { text: LABEL_NAME[f.status] || f.status }), ` ${f.text}`)) }));
  find.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    picks.forEach(({ f, row }) => { row.hidden = !!q && !f.text.toLowerCase().includes(q); });
  });
  // documents: the same picker the facts form uses; each row is a document and the page or place in it
  const docs = el("div");
  const addDoc = () => {
    const row = el("div", { class: "source-row" },
      el("select", { "aria-label": "Document" }, el("option", { value: "", text: "Pick a document…" }),
        documents.map((d) => el("option", { value: d.id, text: d.rel_path }))),
      el("input", { type: "text", "aria-label": "Page or place in the document", placeholder: "Page or ¶", maxlength: 200 }),
      el("button", { class: "btn quiet", type: "button", text: "Remove", onclick: () => row.remove() }));
    docs.append(row);
  };
  if (documents.length) addDoc();
  const submit = el("button", { class: "btn", type: "submit", text: "Add to the list" });
  const form = el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;  // a second Enter or click while the first request is still out
      err.textContent = "";
      if (!text.value.trim()) { err.textContent = "Say what should change."; text.focus(); return; }
      submit.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/amendments`, {
          text: text.value, paragraphs: paragraphs.value.trim(), reason: reason.value.trim(),
          facts: [...form.querySelectorAll("input[name=amend-fact]:checked")].map((i) => i.value),
          documents: [...docs.querySelectorAll(".source-row")].map((r) => ({
            document_id: r.querySelector("select").value, locator: r.querySelector("input").value.trim() })).filter((d) => d.document_id) });
        toast(`Change added to ${c.title}.`);
        if (alive()) render();  // only if this form is still the one on screen; otherwise it would wipe whatever the user moved on to
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't add the change to ${c.title}: ${ex.message}`);  // this form is gone, so its error line can't be seen
      }
      submit.disabled = false;
    } },
  el("div", { class: "field" }, el("label", { for: "amend-text", text: "What should change?" }), text,
    el("p", { class: "hint", text: "Say what to add, fix or take out, in plain words." })),
  el("div", { class: "field" }, el("label", { for: "amend-paras", text: "Which paragraphs? (optional)" }), paragraphs,
    el("p", { class: "hint", text: "For example: ¶¶ 37, 172" })),
  el("div", { class: "field" }, el("label", { for: "amend-reason", text: "Why? (optional)" }), reason),
  el("fieldset", {}, el("legend", { text: "Facts behind it (optional)" }),
    facts.length ? el("div", {}, el("label", { for: "amend-find", text: "Find a fact" }), find,
      el("div", { class: "pick-list", role: "group", "aria-label": "Facts in this case" }, picks.map((p) => p.row)))
      : el("p", { class: "hint", text: "This case has no facts yet. Add facts first if you want to point to them here." })),
  el("fieldset", {}, el("legend", { text: "Documents behind it (optional)" }),
    documents.length ? docs : el("p", { class: "hint", text: "Add documents to this case first; then you can point to them here." }),
    documents.length ? el("button", { class: "btn quiet", type: "button", text: "Add another document", onclick: addDoc }) : null),
  err, submit);
  return form;
}

// --- conduct log: what was observed about the other side's conduct, each entry tied to a document and its exact words ---
const CONDUCT_NOTICE = "What was observed, with sources. Not a finding, and not a legal conclusion.";
const CONDUCT_STATUS = { observed: "Observed", "raised-with-counsel": "Raised with counsel", "raised-with-court": "Raised with court", "ruled-on": "Ruled on", withdrawn: "Withdrawn" };
const CONDUCT_FILTERS = [["active", "Everything but withdrawn"], ["all", "Everything, including withdrawn"], ...Object.entries(CONDUCT_STATUS)];
// What a person can do from each status: [the status it moves to, the button's words]
const CONDUCT_ACTIONS = {
  observed: [["raised-with-counsel", "Raised with counsel"], ["raised-with-court", "Raised with court"], ["ruled-on", "Ruled on"], ["withdrawn", "Withdraw"]],
  "raised-with-counsel": [["raised-with-court", "Raised with court"], ["ruled-on", "Ruled on"], ["observed", "Back to observed"], ["withdrawn", "Withdraw"]],
  "raised-with-court": [["raised-with-counsel", "Raised with counsel"], ["ruled-on", "Ruled on"], ["observed", "Back to observed"], ["withdrawn", "Withdraw"]],
  "ruled-on": [["raised-with-counsel", "Raised with counsel"], ["raised-with-court", "Raised with court"], ["observed", "Back to observed"], ["withdrawn", "Withdraw"]],
  withdrawn: [["observed", "Reopen"]],
};
const CONDUCT_ROUTES = [["rule-11", "Rule 11"], ["28-usc-1927", "28 U.S.C. § 1927"], ["inherent-power", "Inherent power"], ["local-rule", "Local rule"], ["other", "Other"]];
// A mark beside the words, so a verdict never rests on colour alone
const VERDICT_MARK = { "exact": "✓", "wrong page": "▲", "not found": "✕", "can't check": "?" };
const WARNER = { "court": "court", "other-party": "other party" };

async function viewConduct(panel, c, alive) {
  const [{ facts }, { documents }] = await Promise.all([api("GET", `/cases/${c.id}/facts`), api("GET", `/cases/${c.id}/documents`)]);
  const heading = el("h2", { tabindex: "-1" });
  const list = el("div", { class: "conduct-list" });
  const filter = el("select", { id: "conduct-filter" }, CONDUCT_FILTERS.map(([k, name]) => el("option", { value: k, text: name })));
  filter.value = state.conductFilter;
  const groupBtn = el("button", { type: "button", text: "Group by rule", onclick: () => { state.conductGroup = !state.conductGroup; paint(); } });
  const byList = el("datalist", { id: "conduct-by-list" });
  const bearsList = el("datalist", { id: "conduct-bears-list" });
  const repeatBox = el("div", { class: "pick-list", role: "group", "aria-label": "Earlier entries" });
  let shown = null, latest = 0;  // loads can finish out of order; only the newest request may touch the page
  const checkedRepeats = () => new Set([...repeatBox.querySelectorAll("input[name=conduct-repeat]:checked")].map((i) => i.value));
  const offerRepeats = (entries) => {
    const keep = checkedRepeats();
    clear(repeatBox).append(...(entries.length ? entries.map((e) => el("label", { class: "choice" },
      el("input", { type: "checkbox", name: "conduct-repeat", value: e.id, checked: keep.has(e.id) }),
      el("span", {}, el("b", { text: fmtDate(e.date) }), ` ${e.text}`)))
      : [el("p", { class: "hint", text: "Nothing logged yet to repeat." })]));
  };
  const paint = () => {
    if (!shown) return;
    groupBtn.setAttribute("aria-pressed", String(state.conductGroup));
    heading.textContent = `Entries (${shown.conduct.length})`;
    const redraw = () => draw(true);
    const items = (entries) => el("ul", { class: "conduct-items" }, entries.map((e) => conductItem(c, e, redraw, alive)));
    if (!shown.conduct.length) {
      clear(list).append(el("p", { class: "muted", text: state.conductFilter === "active" || state.conductFilter === "all"
        ? "Nothing has been logged yet. Use the form above to add what you have seen, with the document and the exact words that show it."
        : "No entries have this status." }));
      return;
    }
    if (!state.conductGroup) { clear(list).append(items(shown.conduct)); return; }
    const byId = new Map(shown.conduct.map((e) => [e.id, e]));
    clear(list).append(...shown.groups.flatMap((g) => [
      el("h3", { class: "conduct-group-head" }, el("span", { text: g.heading }), " ", el("span", { class: "muted", text: conductSummary(g) })),
      items(g.entry_ids.map((id) => byId.get(id)).filter(Boolean))]));
  };
  const draw = async (keepFocus) => {
    const mine = ++latest;
    try {
      const data = await api("GET", `/cases/${c.id}/conduct?status=${encodeURIComponent(state.conductFilter)}`);
      if (mine !== latest || !alive()) return;  // a newer load, or this view is gone
      shown = data;
      clear(byList).append(...data.suggestions.by_whom.map((v) => el("option", { value: v })));
      clear(bearsList).append(...data.suggestions.bears_on.map((v) => el("option", { value: v })));
      if (state.conductFilter === "active" || state.conductFilter === "all") offerRepeats(data.conduct.filter((e) => e.status !== "withdrawn"));
      paint();
    } catch (ex) {
      if (mine === latest && alive()) clear(list).append(el("p", { class: "error", role: "alert", text: ex.message }));
      return;
    }
    if (keepFocus) heading.focus();  // the button that was pressed is gone; keep the keyboard in this part of the page
  };
  filter.addEventListener("change", () => { state.conductFilter = filter.value; draw(false); });

  // the table: what is shown now, as a file
  const format = el("select", { id: "conduct-format" }, el("option", { value: "md", text: "Markdown (reads in any text editor)" }), el("option", { value: "csv", text: "Spreadsheet (CSV)" }));
  const withInference = el("input", { type: "checkbox", id: "conduct-with-inference" });
  const dlErr = el("p", { class: "error conduct-download-error", role: "alert" });
  const dlBtn = el("button", { class: "btn quiet", type: "button", text: "Download table" });
  const saveFile = (name, text, type) => {
    const url = URL.createObjectURL(new Blob([text.endsWith("\n") ? text : text + "\n"], { type }));
    el("a", { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  dlBtn.addEventListener("click", async () => {
    if (dlBtn.disabled) return;
    dlErr.textContent = "";
    dlBtn.disabled = true;
    const query = `format=${format.value}&sort=${state.conductGroup ? "rule" : "date"}&status=${encodeURIComponent(state.conductFilter)}${withInference.checked ? "&with_inference=1" : ""}`;
    try {
      const table = await api("GET", `/cases/${c.id}/conduct/export?${query}`);
      if (!alive()) { toast(`The table for ${c.title} arrived after you left it, so it was not saved. Choose Download table again.`); return; }
      const type = table.format === "csv" ? "text/csv" : "text/markdown";
      saveFile(table.filename, table.text, type);
      if (table.summary_text) saveFile(table.filename.replace(/\.csv$/, ".summary.csv"), table.summary_text, type);
      toast(`Saved the table of ${plural(table.count, "entry", "entries")} from ${c.title}.`);
    } catch (ex) {
      if (alive()) dlErr.textContent = ex.message;
      else toast(`Couldn't make the table for ${c.title}: ${ex.message}`);  // this view is gone, so its error line can't be seen
    }
    dlBtn.disabled = false;
  });

  panel.append(el("section", {}, el("h2", { text: "Add what was observed" }),
    el("p", { class: "lede", text: "Log one thing the other side did, with the document that shows it. An entry can’t be saved without a source: a document in this case, where in it, and the exact words. Matter Kit looks the words up in the document and refuses the entry if they are not there. This is a record of what was observed. It is not a finding, and it does not say that anyone broke a rule." }),
    conductForm(c, facts, documents, { byList, bearsList, repeatBox }, alive)),
  el("section", {}, heading,
    el("p", { class: "conduct-notice", text: CONDUCT_NOTICE }),
    el("div", { class: "row" },
      el("div", { class: "field" }, el("label", { for: "conduct-filter", text: "Show" }), filter),
      el("div", { class: "segmented", role: "group", "aria-label": "Layout" }, groupBtn)),
    el("div", { class: "row" },
      el("div", { class: "field" }, el("label", { for: "conduct-format", text: "Table format" }), format),
      el("div", { class: "field" }, el("label", { class: "choice" }, withInference, el("span", { text: "Include my inference notes (left out unless you ask)" }))),
      el("div", { class: "field" }, dlBtn)),
    dlErr, list));
  await draw(false);
}

function conductSummary(g) {
  const span = g.first === g.last ? fmtDate(g.first) : `${fmtDate(g.first)} to ${fmtDate(g.last)}`;
  const a = g.after_warning;
  return [`${plural(g.count, "entry", "entries")}, ${span}`, `after a warning: ${a.total} (court ${a.court}, other party ${a.other_party})`,
    g.delay_days > 0 ? `delay as stated: ${plural(g.delay_days, "day", "days")}` : null,
    g.expense_cents > 0 ? `expense as stated: $${g.expense}` : null].filter(Boolean).join("; ");
}

function conductSource(s) {
  const note = s.note || (s.verdict === "wrong page" && s.where ? `the words are at ${s.where}` : "");
  return el("li", {}, `${s.rel_path || "A document no longer in this case"}, ${s.locator}: `, el("span", { class: "conduct-quoted", text: `“${s.quote}”` }), " ",
    el("span", { class: "verdict-tag", "data-verdict": s.verdict, text: `${VERDICT_MARK[s.verdict] || "•"} ${s.verdict}` }),
    note ? el("span", { class: "muted", text: ` ${note}` }) : null);
}

function conductItem(c, e, redraw, alive) {
  const textId = `conduct-item-${e.id}`;
  const note = el("input", { type: "text", id: `conduct-note-${e.id}`, maxlength: 500, autocomplete: "off" });
  const courtAction = e.status === "withdrawn" ? null : el("input", { type: "text", name: "conduct-court-action", id: `conduct-court-${e.id}`, maxlength: 300, autocomplete: "off" });
  const err = el("p", { class: "error", role: "alert" });
  const actions = el("div", { class: "conduct-actions" });
  actions.append(...(CONDUCT_ACTIONS[e.status] || []).map(([to, name]) => el("button", {
    class: to === "withdrawn" ? "btn quiet" : "btn", type: "button", text: name, "aria-describedby": textId,
    onclick: async () => {
      const buttons = [...actions.querySelectorAll("button")];
      if (buttons.some((b) => b.disabled)) return;  // one click, one change
      err.textContent = "";
      const action = courtAction ? courtAction.value.trim() : "";
      if (to === "ruled-on" && !action && !e.court_action) { err.textContent = "Say what the court did before marking this ruled on."; courtAction.focus(); return; }
      buttons.forEach((b) => { b.disabled = true; });
      const label = CONDUCT_STATUS[to] || to;
      const sent = { status: to, note: note.value.trim() };
      if (action) sent.court_action = action;
      try {
        await api("POST", `/cases/${c.id}/conduct/${e.id}/status`, sent);
        toast(`Marked ${label} in ${c.title}.`);
        if (alive()) await redraw();  // only if this list is still the one on screen
      } catch (ex) {
        if (alive()) {
          err.textContent = ex.message;
          buttons.forEach((b) => { b.disabled = false; });
        } else toast(`Couldn't mark the entry ${label} in ${c.title}: ${ex.message}`);  // this list is gone, so its error line can't be seen
      }
    } })));
  const kind = (r) => WARNER[r] || r;
  const sourcesOf = (role) => e.sources.filter((s) => s.role === role);
  const lines = [];
  if (e.warned) lines.push(el("div", {}, el("p", { class: "conduct-label", text: `Warned by the ${kind(e.warned.by)} on ${fmtDate(e.warned.on)}` }),
    el("ul", { class: "conduct-sources" }, sourcesOf("warning").map(conductSource))));
  const facts = e.facts.map((f) => el("li", {}, el("span", { class: "label", text: LABEL_NAME[f.label] || f.label || "Unknown" }), " ", f.text || ""));
  return el("li", { class: "conduct", "data-status": e.status },
    el("p", { class: "conduct-head" },
      el("span", { class: "conduct-status", text: CONDUCT_STATUS[e.status] || e.status }),
      el("span", { class: "conduct-date", text: fmtDate(e.date) }),
      el("span", { class: "conduct-by", text: e.by }),
      el("span", { class: "muted", text: e.id })),
    el("p", { class: "conduct-text", id: textId, text: e.text }),
    el("p", { class: "conduct-line" }, el("b", { text: "Rule or order: " }), e.bears_on),
    e.after_warning ? el("p", { class: "conduct-line conduct-after" }, el("b", { text: `After the ${kind(e.after_warning.by)}’s warning of ${fmtDate(e.after_warning.on)}` })) : null,
    el("div", {}, el("p", { class: "conduct-label", text: "Source check" }), el("ul", { class: "conduct-sources" }, sourcesOf("event").map(conductSource))),
    ...lines,
    ...e.repeats.map((r) => el("p", { class: "conduct-line", text: `Repeat of ${r.id}: ${fmtDate(r.date)}, ${r.text}` })),
    e.raised_then !== "unknown" ? el("p", { class: "conduct-line", text: `Raised at the time: ${e.raised_then}${e.raised_how ? ` (${e.raised_how})` : ""}` }) : null,
    e.delay_days != null ? el("p", { class: "conduct-line", text: `Delay: ${plural(e.delay_days, "day", "days")} (as stated by the person)` }) : null,
    e.expense ? el("div", {}, el("p", { class: "conduct-line", text: `Expense: $${e.expense.amount} for ${e.expense.for} (as stated by the person)` }),
      sourcesOf("expense").length ? el("ul", { class: "conduct-sources" }, sourcesOf("expense").map(conductSource)) : null) : null,
    e.routes.length ? el("p", { class: "conduct-line", text: `Could support (a legal judgment, not a finding): ${e.routes.map((r) => r.label).join(", ")}` }) : null,
    e.sanctions_basis ? el("p", { class: "conduct-line", text: `Possible sanctions basis: ${e.sanctions_basis}` }) : null,
    e.asked ? el("p", { class: "conduct-line", text: `Asked: ${e.asked}` }) : null,
    e.court_action ? el("p", { class: "conduct-line", text: `Court did: ${e.court_action}` }) : null,
    e.inference_note ? el("p", { class: "conduct-line conduct-inference", text: `Inference (not an observed fact): ${e.inference_note}` }) : null,
    facts.length ? el("div", {}, el("p", { class: "conduct-label", text: "Facts it relates to" }), el("ul", { class: "amend-links" }, facts)) : null,
    el("p", { class: "fact-meta", text: `Added by ${who(e.created_by)}, ${fmtWhen(e.created_at)}` }),
    el("details", { class: "amend-history" }, el("summary", { text: `History (${e.history.length})` }),
      el("ol", {}, e.history.map((h) => el("li", { text: conductHistoryLine(h) })))),
    el("div", { class: "field" }, el("label", { for: note.getAttribute("id"), text: "Note (optional)" }), note),
    courtAction ? el("div", { class: "field" }, el("label", { for: courtAction.getAttribute("id"), text: "What the court did (needed for “Ruled on”)" }), courtAction) : null,
    actions, err);
}

function conductHistoryLine(h) {
  const to = CONDUCT_STATUS[h.to_status] || h.to_status;
  const what = h.from_status ? `${CONDUCT_STATUS[h.from_status] || h.from_status} → ${to}` : `Added as ${to}`;
  return `${what}, by ${who(h.recorded_by)}, ${fmtWhen(h.created_at)}${h.court_action ? `. The court: ${h.court_action}` : ""}${h.note ? `. Note: ${h.note}` : ""}`;
}

// One source: the document, where in it, and the exact words. The words are required unless the row is an optional one.
function conductSourceRow(documents, { required, onRemove }) {
  return el("div", { class: "conduct-source" },
    el("select", { "aria-label": "Document" }, el("option", { value: "", text: "Pick a document…" }), documents.map((d) => el("option", { value: d.id, text: d.rel_path }))),
    el("input", { type: "text", "aria-label": "Page or place in the document", placeholder: "Page or ¶, for example p. 4", maxlength: 200, autocomplete: "off" }),
    el("textarea", { class: "conduct-quote short", "aria-label": "Exact words from the document", placeholder: "Paste the exact words from the document", required: required ? true : null }),
    onRemove ? el("button", { class: "btn quiet", type: "button", text: "Remove", onclick: onRemove }) : null);
}

// -> {document_id, locator, quote} for a filled row, null for an untouched one; throws a sentence for a half-filled one
function conductReadRow(row) {
  const document_id = row.querySelector("select").value;
  const locator = row.querySelector("input").value.trim();
  const quote = row.querySelector("textarea").value.trim();
  if (!document_id && !locator && !quote) return null;
  if (!document_id) throw new Error("Pick the document this comes from.");
  if (!locator) throw new Error("Say where in the document: a page, a line or a paragraph.");
  if (!quote) throw new Error("Paste the exact words from the document. An entry can’t be saved without them.");
  return { document_id, locator, quote };
}

function conductForm(c, facts, documents, parts, alive) {
  const err = el("p", { class: "error", role: "alert" });
  const field = (id, label, control, hint) => el("div", { class: "field" }, el("label", { for: id, text: label }), control, hint ? el("p", { class: "hint", text: hint }) : null);
  const date = el("input", { type: "date", id: "conduct-date", required: true });
  const by = el("input", { type: "text", id: "conduct-by", list: "conduct-by-list", maxlength: 200, autocomplete: "off" });
  const text = el("textarea", { id: "conduct-text", class: "short", maxlength: 300, required: true });
  const bears = el("input", { type: "text", id: "conduct-bears", list: "conduct-bears-list", maxlength: 200, autocomplete: "off" });
  const sources = el("div", { id: "conduct-sources" });
  const addSource = () => {
    const row = conductSourceRow(documents, { required: true, onRemove: () => { if (sources.querySelectorAll(".conduct-source").length > 1) row.remove(); } });
    sources.append(row);
  };
  if (documents.length) addSource();
  const sanctions = el("input", { type: "text", id: "conduct-sanctions", maxlength: 300, autocomplete: "off" });
  const asked = el("input", { type: "text", id: "conduct-asked", maxlength: 300, autocomplete: "off" });
  const warnedBy = el("select", { id: "conduct-warned-by" }, el("option", { value: "", text: "No warning" }),
    el("option", { value: "court", text: "The court warned them" }), el("option", { value: "other-party", text: "The other party warned them" }));
  const warnedOn = el("input", { type: "date", id: "conduct-warned-on" });
  const warning = el("div", { id: "conduct-warning-source" });
  const expenseSource = el("div", { id: "conduct-expense-source" });
  if (documents.length) {
    warning.append(conductSourceRow(documents, { required: false }));
    expenseSource.append(conductSourceRow(documents, { required: false }));
  }
  const raisedThen = el("select", { id: "conduct-raised-then" }, el("option", { value: "", text: "Not stated" }),
    el("option", { value: "yes", text: "Yes" }), el("option", { value: "no", text: "No" }));
  const raisedHow = el("input", { type: "text", id: "conduct-raised-how", maxlength: 300, autocomplete: "off" });
  const delay = el("input", { type: "text", id: "conduct-delay", inputmode: "numeric", autocomplete: "off" });
  const expense = el("input", { type: "text", id: "conduct-expense", inputmode: "decimal", autocomplete: "off" });
  const expenseFor = el("input", { type: "text", id: "conduct-expense-for", maxlength: 300, autocomplete: "off" });
  const inference = el("textarea", { id: "conduct-inference", class: "short" });
  const more = el("details", { class: "conduct-more" }, el("summary", { text: "More detail (optional)" }),
    field("conduct-sanctions", "Possible sanctions basis", sanctions, "A basis you think might apply, in your words. It is kept as your note, not as a finding."),
    field("conduct-asked", "What you asked for in response", asked),
    el("fieldset", {}, el("legend", { text: "An earlier warning" }),
      el("p", { class: "hint", text: "If the court or the other party had already warned them about this, say who, when, and show it in a document. All three are needed." }),
      field("conduct-warned-by", "Who warned them", warnedBy), field("conduct-warned-on", "Date of the warning", warnedOn),
      el("div", { class: "field" }, el("p", { class: "conduct-label", text: "Where the warning is shown" }), warning)),
    el("fieldset", {}, el("legend", { text: "Repeats" }),
      el("p", { class: "hint", text: "Is this the same thing they did before? Tick the earlier entries." }), parts.repeatBox),
    field("conduct-raised-then", "Was it raised at the time?", raisedThen), field("conduct-raised-how", "How it was raised", raisedHow),
    field("conduct-delay", "Delay, in days (as you state it)", delay), field("conduct-expense", "Expense, in dollars (as you state it)", expense, "For example 12.50. Needs what it was for."),
    field("conduct-expense-for", "What the expense was for", expenseFor),
    el("div", { class: "field" }, el("p", { class: "conduct-label", text: "Receipt or proof of the expense" }), expenseSource),
    el("fieldset", {}, el("legend", { text: "What this could support (a legal judgment, not a finding)" }),
      CONDUCT_ROUTES.map(([k, name]) => el("label", { class: "choice" }, el("input", { type: "checkbox", name: "conduct-route", value: k }), el("span", { text: name })))),
    el("fieldset", {}, el("legend", { text: "Facts it relates to" }),
      facts.length ? el("div", { class: "pick-list", role: "group", "aria-label": "Facts in this case" }, facts.map((f) =>
        el("label", { class: "choice" }, el("input", { type: "checkbox", name: "conduct-fact", value: f.id }), el("span", {}, el("b", { text: LABEL_NAME[f.status] || f.status }), ` ${f.text}`))))
        : el("p", { class: "hint", text: "This case has no facts yet." })),
    field("conduct-inference", "Your reading of what this shows", inference, "Kept apart from what was observed, marked as your reading, and left out of a table unless you ask for it."));
  const submit = el("button", { class: "btn", type: "submit", text: "Add to the log" });
  const form = el("form", { class: "form-panel", id: "conduct-form",
    onsubmit: async (ev) => {
      ev.preventDefault();
      if (submit.disabled) return;  // a second Enter or click while the first request is still out
      err.textContent = "";
      const need = (ok, say, node) => { if (!ok) { err.textContent = say; node.focus(); } return ok; };
      if (!need(date.value.trim(), "Add the date it happened.", date) || !need(by.value.trim(), "Say who did it: the party or counsel.", by)
        || !need(text.value.trim(), "Say what happened, in one sentence.", text) || !need(bears.value.trim(), "Say which rule or order it bears on.", bears)) return;
      const body = { date: date.value.trim(), by_whom: by.value.trim(), text: text.value.trim(), bears_on: bears.value.trim() };
      try {
        const rows = [...sources.querySelectorAll(".conduct-source")].map(conductReadRow).filter(Boolean);
        if (!rows.length) throw new Error(documents.length ? "Paste the exact words from the document. An entry can’t be saved without a source." : "Add documents to this case first. An entry can’t be saved without a source.");
        body.sources = rows;
        const warnSource = conductReadRow(warning.querySelector(".conduct-source") || el("div"));
        if (warnedBy.value || warnedOn.value.trim() || warnSource) {
          if (!warnedBy.value || !warnedOn.value.trim() || !warnSource) { more.setAttribute("open", ""); throw new Error("A warning needs who warned, the date, and a document with the exact words that show it."); }
          Object.assign(body, { warned_by: warnedBy.value, warned_on: warnedOn.value.trim(), warning_sources: [warnSource] });
        }
        const receipt = conductReadRow(expenseSource.querySelector(".conduct-source") || el("div"));
        if (receipt) body.expense_sources = [receipt];
      } catch (ex) { err.textContent = ex.message; return; }
      const optional = { sanctions_basis: sanctions.value.trim(), asked: asked.value.trim(), raised_then: raisedThen.value, raised_how: raisedHow.value.trim(),
        delay_days: delay.value.trim(), expense: expense.value.trim(), expense_for: expenseFor.value.trim(), inference_note: inference.value.trim() };
      for (const [k, v] of Object.entries(optional)) if (v) body[k] = v;
      const ticked = (name) => [...form.querySelectorAll(`input[name=${name}]:checked`)].map((i) => i.value);
      for (const [k, name] of [["routes", "conduct-route"], ["facts", "conduct-fact"], ["repeat_of", "conduct-repeat"]]) if (ticked(name).length) body[k] = ticked(name);
      submit.disabled = true;
      try {
        const { entry } = await api("POST", `/cases/${c.id}/conduct`, body);
        const unchecked = entry.sources.some((s) => s.verdict === "can't check");
        toast(`Entry added to ${c.title}.` + (unchecked ? " One or more quotes could not be checked (the document has no readable text), so they were saved without a check." : ""));
        if (alive()) render();  // only if this form is still the one on screen; otherwise it would wipe whatever the user moved on to
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't add the entry to ${c.title}: ${ex.message}`);  // this form is gone, so its error line can't be seen
      }
      submit.disabled = false;
    } },
  field("conduct-date", "Date it happened", date),
  field("conduct-by", "Who did it", by, "The party or counsel, as the record names them."),
  field("conduct-text", "What happened", text, "One sentence, in plain words. Say what was done, not what it means."),
  field("conduct-bears", "Rule or order it bears on", bears, "For example: Local Rule 99(a), or the order of March 3."),
  parts.byList, parts.bearsList,
  el("fieldset", {}, el("legend", { text: "Where is it shown?" }),
    el("p", { class: "hint", text: "Pick the document, say where in it, and paste the exact words. Exact words from the document: copy them as they appear. Matter Kit looks them up and refuses the entry if they are not there." }),
    documents.length ? sources : el("p", { class: "hint", text: "Add documents to this case first; then you can point to them here." }),
    documents.length ? el("button", { class: "btn quiet", type: "button", text: "Add another source", onclick: addSource }) : null),
  more, err, submit);
  return form;
}

// --- deadlines ---
function deadlineBasis(d) {
  let basis = d.confidence === "hard" ? "Firm date" : "Estimate";
  if (d.order && d.order.stated_date === d.due_date) basis = "Date stated on the order";
  return `${basis}, ${VERIFICATION[d.verification] || d.verification}`;
}
// --- witnesses: people who may know something, named or known only by description ---
const WITNESS_STATUS = { unidentified: "Not yet identified", identified: "Identified", located: "Located", contacted: "Contacted",
  interviewed: "Interviewed", declined: "Declined", unavailable: "Unavailable" };
const WITNESS_STANCE = { friendly: "Friendly", adverse: "Adverse", neutral: "Neutral", unknown: "Stance unknown" };
const WITNESS_FILTERS = [["open", "Still in play"], ["all", "Everyone"]];
const WITNESS_FIELD = { name: "name", description: "description", role: "role", knowledge: "what they know", subjects: "subjects",
  when_text: "when", stance: "stance", supports: "supports", leads: "leads", links: "facts or documents", contact: "contact details" };

async function viewWitnesses(panel, c, alive) {
  const [{ facts }, { documents }] = await Promise.all([api("GET", `/cases/${c.id}/facts`), api("GET", `/cases/${c.id}/documents`)]);
  const heading = el("h2", { tabindex: "-1" });
  const toggles = WITNESS_FILTERS.map(([k, name]) => el("button", { type: "button", text: name, onclick: () => { state.witnessFilter = k; draw(false); } }));
  const bar = el("div", { class: "segmented", role: "group", "aria-label": "Show" }, toggles);
  const list = el("ul", { class: "amend-list witness-list" });
  const out = el("div", { "aria-live": "polite" });
  const exportBtn = el("button", { class: "btn quiet", type: "button", text: "Draft the initial-disclosure list",
    onclick: async () => {
      exportBtn.disabled = true;
      try {
        const { markdown, warnings } = await api("GET", `/cases/${c.id}/witnesses/disclosure`);
        if (!alive()) return;
        clear(out).append(
          el("p", { class: "hint", text: "Names, roles and subjects only. Contact details and your notes are left out. Review it before you serve anything." }),
          ...warnings.map((w) => el("p", { class: "error", text: w })),
          el("pre", { class: "witness-export", tabindex: "0", text: markdown }));
      } catch (ex) {
        if (alive()) clear(out).append(el("p", { class: "error", role: "alert", text: ex.message }));
      }
      exportBtn.disabled = false;
    } });
  let latest = 0;
  const draw = async (keepFocus) => {
    const mine = ++latest;
    toggles.forEach((b, i) => b.setAttribute("aria-pressed", String(WITNESS_FILTERS[i][0] === state.witnessFilter)));
    try {
      const { witnesses } = await api("GET", `/cases/${c.id}/witnesses?status=${encodeURIComponent(state.witnessFilter)}`);
      if (mine !== latest || !alive()) return;
      heading.textContent = state.witnessFilter === "all" ? `Everyone (${witnesses.length})` : `Still in play (${witnesses.length})`;
      clear(list).append(...(witnesses.length ? witnesses.map((w) => witnessItem(c, w, () => draw(true), alive))
        : [el("li", { class: "muted", text: state.witnessFilter === "all" ? "No one has been added yet." : "No one is in play. Add someone above, or choose Everyone to see people who declined or can't be reached." })]));
    } catch (ex) {
      if (mine === latest && alive()) clear(list).append(el("li", { class: "error", role: "alert", text: ex.message }));
      return;
    }
    if (keepFocus) heading.focus();
  };
  panel.append(el("section", {}, el("h2", { text: "Add a potential witness" }),
    el("p", { class: "lede", text: "List anyone who may know something, even if you don't know their name yet. Describe them (“the driver of the blue van across the street”), say what they saw or heard, and how you might find them. Contact details stay on this computer and are never put in a list or an export." }),
    witnessForm(c, facts, documents, alive)),
  el("section", {}, heading, bar, list),
  el("section", {}, el("h2", { text: "Initial disclosures" }), exportBtn, out));
  await draw(false);
}

function witnessHistoryLine(h) {
  const to = WITNESS_STATUS[h.to_status] || h.to_status;
  const what = !h.from_status ? `Added as ${to}` : h.from_status !== h.to_status ? `${WITNESS_STATUS[h.from_status] || h.from_status} → ${to}` : "Updated";
  const fields = (h.changes || []).map((ch) => WITNESS_FIELD[ch.field] || ch.field);
  return `${what}${fields.length ? ` (${fields.join(", ")})` : ""}, by ${who(h.recorded_by)}, ${fmtWhen(h.created_at)}${h.note ? `. Note: ${h.note}` : ""}`;
}

function witnessItem(c, w, redraw, alive) {
  const nameId = `witness-name-${w.id}`;
  const err = el("p", { class: "error", role: "alert" });
  const status = el("select", { id: `witness-status-${w.id}`, "aria-describedby": nameId },
    Object.entries(WITNESS_STATUS).map(([k, name]) => el("option", { value: k, text: name, selected: k === w.status || null })));
  const newName = el("input", { type: "text", id: `witness-newname-${w.id}`, maxlength: 200, autocomplete: "off", value: w.name || "" });
  const lead = el("input", { type: "text", id: `witness-lead-${w.id}`, maxlength: 500, autocomplete: "off" });
  const note = el("input", { type: "text", id: `witness-note-${w.id}`, maxlength: 500, autocomplete: "off" });
  const contactBox = el("div");
  const save = el("button", { class: "btn", type: "submit", text: "Save", "aria-describedby": nameId });
  const form = el("form", { class: "witness-update",
    onsubmit: async (e) => {
      e.preventDefault();
      if (save.disabled) return;
      err.textContent = "";
      const body = { note: note.value.trim() };
      if (status.value !== w.status) body.status = status.value;
      if (newName.value.trim() !== (w.name || "")) body.name = newName.value.trim();
      if (lead.value.trim()) body.leads = [lead.value.trim()];
      save.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/witnesses/${w.id}`, body);
        toast(`Saved in ${c.title}.`);
        if (alive()) await redraw();
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't save the change in ${c.title}: ${ex.message}`);
      }
      save.disabled = false;
    } },
    el("div", { class: "field" }, el("label", { for: newName.id, text: "Name" }), newName),
    el("div", { class: "field" }, el("label", { for: status.id, text: "Where it stands" }), status),
    el("div", { class: "field" }, el("label", { for: lead.id, text: "Add a lead (optional)" }), lead),
    el("div", { class: "field" }, el("label", { for: note.id, text: "Note (optional)" }), note),
    save, err);
  const showContact = el("button", { class: "btn quiet", type: "button", text: "Show contact details",
    onclick: async () => {
      try {
        const { contact } = await api("GET", `/cases/${c.id}/witnesses/${w.id}/contact`);
        if (alive()) clear(contactBox).append(el("p", { class: "witness-contact", text: contact || "None on file." }));
      } catch (ex) { if (alive()) clear(contactBox).append(el("p", { class: "error", text: ex.message })); }
    } });
  const factLinks = w.links.facts.map((f) => el("li", {}, el("span", { class: "label", text: LABEL_NAME[f.label] || f.label || "Unknown" }), " ", f.text || ""));
  const docLinks = w.links.documents.map((d) => el("li", { text: (d.rel_path || d.id) + (d.locator ? `, ${d.locator}` : "") }));
  const line = (label, value) => value ? el("p", { class: "amend-reason" }, el("b", { text: `${label}: ` }), value) : null;
  return el("li", { class: "amend witness", "data-status": w.status },
    el("p", { class: "amend-head" },
      el("span", { class: "amend-status", text: WITNESS_STATUS[w.status] || w.status }),
      el("span", { class: "witness-stance", text: WITNESS_STANCE[w.stance] || w.stance }),
      w.supports ? el("span", { class: "amend-paras", text: w.supports }) : null),
    el("p", { class: "amend-text", id: nameId, text: w.name || `Not yet named: ${w.description || ""}` }),
    w.name && w.description ? line("Description", w.description) : null,
    line("Role", w.role), line("When", w.when_text), line("What they saw or heard", w.knowledge),
    line("Subjects (for disclosures)", w.subjects),
    w.leads.length ? el("div", {}, el("p", { class: "amend-label", text: "Leads" }), el("ul", { class: "amend-links" }, w.leads.map((l) => el("li", { text: l.text })))) : null,
    factLinks.length ? el("div", {}, el("p", { class: "amend-label", text: "Facts" }), el("ul", { class: "amend-links" }, factLinks)) : null,
    docLinks.length ? el("div", {}, el("p", { class: "amend-label", text: "Documents" }), el("ul", { class: "amend-links" }, docLinks)) : null,
    w.has_contact ? el("div", {}, showContact, contactBox) : null,
    el("p", { class: "fact-meta", text: `Added by ${who(w.created_by)}, ${fmtWhen(w.created_at)}` }),
    el("details", { class: "amend-history" }, el("summary", { text: `History (${w.history.length})` }),
      el("ol", {}, w.history.map((h) => el("li", { text: witnessHistoryLine(h) })))),
    el("details", { class: "witness-edit" }, el("summary", { text: "Update" }), form));
}

function witnessForm(c, facts, documents, alive) {
  const err = el("p", { class: "error", role: "alert" });
  const f = {
    name: el("input", { type: "text", id: "witness-name", maxlength: 200, autocomplete: "off" }),
    description: el("textarea", { id: "witness-description", class: "short" }),
    role: el("input", { type: "text", id: "witness-role", maxlength: 200, autocomplete: "off" }),
    knowledge: el("textarea", { id: "witness-knowledge" }),
    subjects: el("input", { type: "text", id: "witness-subjects", maxlength: 200, autocomplete: "off" }),
    when: el("input", { type: "text", id: "witness-when", maxlength: 200, autocomplete: "off" }),
    supports: el("input", { type: "text", id: "witness-supports", maxlength: 200, autocomplete: "off" }),
    stance: el("select", { id: "witness-stance" }, Object.entries(WITNESS_STANCE).map(([k, name]) => el("option", { value: k, text: name, selected: k === "unknown" || null }))),
    leads: el("textarea", { id: "witness-leads", class: "short" }),
    contact: el("textarea", { id: "witness-contact", class: "short", autocomplete: "off" }),
  };
  const find = el("input", { type: "text", id: "witness-find", autocomplete: "off" });
  const picks = facts.map((x) => ({ x, row: el("label", { class: "choice" }, el("input", { type: "checkbox", name: "witness-fact", value: x.id }),
    el("span", {}, el("b", { text: LABEL_NAME[x.status] || x.status }), ` ${x.text}`)) }));
  find.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    picks.forEach(({ x, row }) => { row.hidden = !!q && !x.text.toLowerCase().includes(q); });
  });
  const docs = el("div");
  const addDoc = () => {
    const row = el("div", { class: "source-row" },
      el("select", { "aria-label": "Document" }, el("option", { value: "", text: "Pick a document…" }),
        documents.map((d) => el("option", { value: d.id, text: d.rel_path }))),
      el("input", { type: "text", "aria-label": "Page or place in the document", placeholder: "Page or ¶", maxlength: 200 }),
      el("button", { class: "btn quiet", type: "button", text: "Remove", onclick: () => row.remove() }));
    docs.append(row);
  };
  if (documents.length) addDoc();
  const submit = el("button", { class: "btn", type: "submit", text: "Add to the list" });
  const field = (input, label, hint) => el("div", { class: "field" }, el("label", { for: input.id, text: label }), input,
    hint ? el("p", { class: "hint", text: hint }) : null);
  const form = el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      err.textContent = "";
      if (!f.name.value.trim() && !f.description.value.trim()) { err.textContent = "Give a name, or describe the person if you don't know the name yet."; f.name.focus(); return; }
      submit.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/witnesses`, {
          name: f.name.value.trim(), description: f.description.value.trim(), role: f.role.value.trim(),
          knowledge: f.knowledge.value.trim(), subjects: f.subjects.value.trim(), when: f.when.value.trim(),
          supports: f.supports.value.trim(), stance: f.stance.value, contact: f.contact.value.trim(),
          leads: f.leads.value.split("\n").map((l) => l.trim()).filter(Boolean),
          facts: [...form.querySelectorAll("input[name=witness-fact]:checked")].map((i) => i.value),
          documents: [...docs.querySelectorAll(".source-row")].map((r) => ({
            document_id: r.querySelector("select").value, locator: r.querySelector("input").value.trim() })).filter((d) => d.document_id) });
        toast(`Witness added to ${c.title}.`);
        if (alive()) render();
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't add the witness to ${c.title}: ${ex.message}`);
      }
      submit.disabled = false;
    } },
  field(f.name, "Name (if known)"),
  field(f.description, "Who are they? (if there's no name yet)", "For example: the driver of the blue van parked across the street"),
  field(f.role, "Role or affiliation (optional)", "For example: bystander, store clerk, neighbor"),
  field(f.knowledge, "What did they see or hear? (optional)", "Your working notes. This stays in the case and is never exported."),
  field(f.subjects, "Subjects, in one line (optional)", "What goes on the initial-disclosure list, for example: what the officers said at the corner that evening"),
  field(f.when, "When? (optional)", "A date or a window"),
  field(f.stance, "Likely to help, hurt or neither?"),
  field(f.supports, "Which paragraphs or claims? (optional)", "For example: ¶¶ 12–15; Count I"),
  field(f.leads, "Leads for finding them (optional, one per line)", "For example: the parking permit list for that block"),
  field(f.contact, "Contact details (optional, kept on this computer only)", "Never shown in a list or put in an export. Use Show contact details on the entry to see them."),
  el("fieldset", {}, el("legend", { text: "Facts that point to them (optional)" }),
    facts.length ? el("div", {}, el("label", { for: "witness-find", text: "Find a fact" }), find,
      el("div", { class: "pick-list", role: "group", "aria-label": "Facts in this case" }, picks.map((p) => p.row)))
      : el("p", { class: "hint", text: "This case has no facts yet." })),
  el("fieldset", {}, el("legend", { text: "Documents that mention them (optional)" }),
    documents.length ? docs : el("p", { class: "hint", text: "Add documents to this case first; then you can point to them here." }),
    documents.length ? el("button", { class: "btn quiet", type: "button", text: "Add another document", onclick: addDoc }) : null),
  err, submit);
  return form;
}


// --- finding a lawyer: every office contacted, when, how and what they said. Nothing is sent from here ---
const OUTREACH_FILTERS = [["open", "Still open"], ["closed", "Closed"], ["all", "All offices"]];
const OUTREACH_DIRECTION = [["out", "I contacted them"], ["in", "They contacted me"]];
const OUTREACH_SOURCE = { agent: "entered by an assistant", mail_sent: "found in your sent mail", mail_reply: "found in your inbox" };
const OUTREACH_WAITING = ["no_answer", "left_message", "awaiting_reply"];  // outcomes that mean you are still waiting on them
const OUTREACH_FINAL = ["declined", "opted_out"];  // outcomes that stop all contact: never picked for the person
const OUTREACH_POSTURE = {
  court: ["Court", "For example: the U.S. District Court for the District of Example"],
  role: ["Your role", "For example: a self-represented plaintiff"],
  case_type: ["Kind of case", "For example: a civil case"],
  issue_general: ["What the case is about, in general words", "One line, with no facts and no names. For example: a home-repair contract dispute"],
  deadline: ["Next deadline", "For example: March 3, 2027"],
  deadline_label: ["What is due then", "For example: a response to a motion to dismiss"],
  fee: ["Fee arrangements you can consider", "For example: contingency or a reduced fee"],
  representation: ["What help you want", "Left empty, messages ask for a consultation or limited-scope representation"],
  jurisdiction: ["State or area", ""],
  sender_name: ["Your name, as you sign messages", ""],
  callback_phone: ["Your call-back number", "Needed for a voicemail"],
};
const isoToday = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };

function saveText(name, text, type) {
  const url = URL.createObjectURL(new Blob([text.endsWith("\n") ? text : text + "\n"], { type }));
  el("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// A field holds typed work when it differs from what the page first put in it.
function edited(n) {
  if (n.tagName !== "SELECT") return n.value !== n.defaultValue;
  const first = n.querySelector("option[selected]") || n.querySelector("option");
  return n.value !== (first ? first.value : "");
}
function copyButton(text, label) {
  return el("button", { class: "btn quiet", type: "button", text: label, onclick: async () => {
    try { await navigator.clipboard.writeText(text); toast("Copied."); } catch { toast("Copying isn't allowed here. Select the text and copy it instead."); }
  } });
}

async function viewOutreach(panel, c, alive) {
  let current = await api("GET", `/cases/${c.id}/outreach`);
  const { choices } = current;
  const dueBox = el("div"), repliesBox = el("section");
  const heading = el("h2", { tabindex: "-1" });
  const toggles = OUTREACH_FILTERS.map(([k, name]) => el("button", { type: "button", text: name, onclick: () => { state.outreachFilter = k; show(false); } }));
  const list = el("ul", { class: "amend-list outreach-list" });
  let latest = 0;
  const drafts = new Map();  // typed but unsaved, by field id: redrawing the cards must not lose it
  const fields = () => [repliesBox, list].flatMap((box) => ["input", "select", "textarea"].flatMap((tag) => [...box.querySelectorAll(tag)]));
  const keepDrafts = () => fields().forEach((n) => { if (edited(n)) drafts.set(n.id, n.value); else drafts.delete(n.id); });
  const show = (keepFocus) => {
    keepDrafts();
    const typingIn = document.activeElement && document.activeElement.id;
    toggles.forEach((b, i) => b.setAttribute("aria-pressed", String(OUTREACH_FILTERS[i][0] === state.outreachFilter)));
    const { board, due, replies } = current;
    clear(dueBox).append(due.length
      ? el("ul", { class: "attention outreach-next" }, due.map((d) => el("li", {}, el("span", {}, el("b", { text: d.name }), d.org ? ` (${d.org})` : "", `: ${d.action}`,
        d.overdue_days ? `, ${plural(d.overdue_days, "day", "days")} overdue` : d.due_on ? `, ${fmtDate(d.due_on)}` : ""))))
      : el("p", { class: "muted", text: board.length ? "Nothing needs doing today." : "No offices yet. Add one below." }));
    clear(repliesBox);
    if (replies.length) {
      repliesBox.append(el("h2", { text: `Replies to review (${replies.length})` }),
        el("p", { class: "hint", text: "The mail check found these replies in your inbox. Nothing is logged until you confirm what each one says." }),
        el("ul", { class: "amend-list" }, replies.map((r) => outreachReply(c, r, choices, reload, alive))));
    }
    const shown = board.filter((t) => state.outreachFilter === "all" || (state.outreachFilter === "closed") === t.closed);
    heading.textContent = `${OUTREACH_FILTERS.find(([k]) => k === state.outreachFilter)[1]} (${shown.length})`;
    clear(list).append(...(shown.length ? shown.map((t) => outreachOffice(c, t, choices, reload, alive))
      : [el("li", { class: "muted", text: state.outreachFilter === "closed" ? "No office has closed yet." : board.length ? "Nothing here. Choose All offices to see the rest." : "No offices yet. Add one below." })]));
    const back = fields().filter((n) => drafts.has(n.id));
    back.forEach((n) => {
      n.value = drafts.get(n.id);
      for (let d = n.closest("details"); d; d = d.parentNode.closest("details")) d.setAttribute("open", "");
    });
    const typing = back.find((n) => n.id === typingIn);
    if (typing) typing.focus();
    else if (keepFocus) heading.focus();  // the control that was pressed may be gone; keep the keyboard in this part of the page
  };
  const reload = async (keepFocus) => {
    const mine = ++latest;
    try {
      const fresh = await api("GET", `/cases/${c.id}/outreach`);
      if (mine !== latest || !alive()) return;
      current = fresh;
    } catch (ex) {
      if (mine === latest && alive()) { keepDrafts(); clear(list).append(el("li", { class: "error", role: "alert", text: ex.message })); }
      return;
    }
    show(keepFocus);
  };
  panel.append(el("section", {}, el("h2", { text: "Finding a lawyer" }),
    el("p", { class: "lede", text: "Keep track of every lawyer’s office you contact: when, how, and what they said. Matter Kit works out when a follow-up or call-back is due and writes the messages. It never sends anything: you send each one yourself, from your own mail program or phone, then log it here." }),
    el("h3", { text: "Needs a next step" }), dueBox),
  repliesBox,
  el("section", {}, heading, el("div", { class: "segmented", role: "group", "aria-label": "Show" }, toggles), list),
  el("section", {}, el("h2", { text: "Add an office" }), outreachAddForm(c, reload, alive)),
  el("section", {}, el("h2", { text: "About you and the case" }),
    el("p", { class: "lede", text: "Every message is written from these lines. They say where the case stands and what help you want, never the facts or your evidence." }),
    outreachAboutForm(c, current.settings, choices, reload, alive)),
  el("section", {}, el("h2", { text: "List of efforts for the court" }), outreachEfforts(c, alive)));
  show(false);
}

function outreachAttemptLine(a) {
  const dir = a.direction === "in" ? "they contacted you" : "you contacted them";
  const src = OUTREACH_SOURCE[a.source] ? `, ${OUTREACH_SOURCE[a.source]}` : "";
  return `${fmtDate(a.occurred_on)}: ${a.channel_label}, ${dir}. ${a.outcome_label}${a.due_on ? ` (date given: ${fmtDate(a.due_on)})` : ""}. Logged by ${who(a.created_by)}${src}.`;
}

function outreachAttempt(c, a, reload, alive) {
  const reason = el("input", { type: "text", id: `withdraw-${a.id}`, maxlength: 200, autocomplete: "off" });
  const err = el("p", { class: "error", role: "alert" });
  const btn = el("button", { class: "btn quiet", type: "submit", text: "Withdraw this entry" });
  const form = el("form", { class: "outreach-withdraw-form",
    onsubmit: async (e) => {
      e.preventDefault();
      if (btn.disabled) return;
      err.textContent = "";
      if (!reason.value.trim()) { err.textContent = "Say why, for example: logged twice."; reason.focus(); return; }
      btn.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/outreach/attempts/${a.id}/withdraw`, { reason: reason.value.trim() });
        toast(`Withdrawn in ${c.title}. It no longer counts; the record keeps who withdrew it and why.`);
        form.reset();
        if (alive()) await reload(true);
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't withdraw it in ${c.title}: ${ex.message}`);
      }
      btn.disabled = false;
    } },
  el("div", { class: "field" }, el("label", { for: reason.id, text: "Why?" }), reason), btn, err);
  return el("li", { class: "outreach-attempt" }, el("span", { text: outreachAttemptLine(a) }),
    a.note ? el("p", { class: "outreach-note", text: `Note: ${a.note}` }) : null,
    el("details", { class: "outreach-withdraw" }, el("summary", { text: "Logged by mistake?" }), form));
}

function outreachOffice(c, t, choices, reload, alive) {
  const nameId = `office-name-${t.id}`;
  const out = el("div", { "aria-live": "polite" });
  let latest = 0;  // the newest script request wins, whatever order the answers come in
  const showScript = async (btn, kind) => {
    const mine = ++latest;
    btn.disabled = true;
    try {
      const m = await api("GET", `/cases/${c.id}/outreach/offices/${t.id}/script?kind=${kind}`);
      if (mine === latest && alive()) clear(out).append(kind === "email" ? outreachEmail(m) : outreachScript(m));
    } catch (ex) {
      if (mine === latest && alive()) clear(out).append(el("p", { class: "error", role: "alert", text: ex.message }));
    }
    btn.disabled = false;
  };
  const action = (label, kind) => {
    const b = el("button", { class: "btn quiet", type: "button", text: label, "aria-describedby": nameId, onclick: () => { if (!b.disabled) showScript(b, kind); } });
    return b;
  };
  const logForm = outreachLogForm(c, t, choices, nameId, reload, alive);
  const buttons = [];
  if (t.email && !t.email_problem && !t.reply_waiting && (t.state === "not_contacted" || (t.state === "waiting" && t.follow_ups_left))) {
    buttons.push(action(t.state === "not_contacted" ? "Write the first email" : "Write a follow-up", "email"));
  }
  if (!t.closed) buttons.push(action("Call script", "call"), action("Voicemail script", "voicemail"));
  const line = (label, value) => value ? el("p", { class: "amend-reason" }, el("b", { text: `${label}: ` }), value) : null;
  const when = t.action
    ? `${t.action}${t.overdue_days ? `, ${plural(t.overdue_days, "day", "days")} overdue` : t.next_on ? `, ${fmtDate(t.next_on)}` : ""}`
    : t.next_on ? `Next: ${fmtDate(t.next_on)}` : null;
  return el("li", { class: "amend outreach", "data-state": t.state },
    el("p", { class: "amend-head" },
      el("span", { class: "amend-status", text: t.state_label }),
      when ? el("span", { class: t.due ? "outreach-due" : "muted", text: when }) : null),
    el("p", { class: "amend-text", id: nameId, text: t.name }),
    line("Office", t.org), line("Email", t.email), line("Phone", t.phone), line("Intake page", t.intake_url),
    line("Where it came from", t.source_url || t.found_via),
    t.added_by ? el("p", { class: "fact-meta", text: `Added by ${who(t.added_by)}${(t.flags || []).some((x) => x === "self-asserted-source" || x === "no-source") ? ", with no source page" : ""}` }) : null,
    buttons.length ? el("div", { class: "amend-actions" }, buttons) : null,
    t.email && t.email_problem && !t.closed ? el("p", { class: "hint", text: `No email can be written yet: this office ${t.email_problem}. Add the page under Edit contact details, or call.` }) : null,
    out,
    el("details", { class: "amend-history" }, el("summary", { text: `What happened (${t.attempts.length})` }),
      t.attempts.length ? el("ol", {}, t.attempts.map((a) => outreachAttempt(c, a, reload, alive))) : el("p", { class: "muted", text: "Nothing logged yet." })),
    el("details", { class: "witness-edit", ontoggle: logForm.newDay }, el("summary", { text: "Log a call, message or reply" }), logForm.form),
    el("details", { class: "witness-edit" }, el("summary", { text: "Edit contact details" }), outreachContactForm(c, t, nameId, reload, alive)));
}

function outreachContactForm(c, t, nameId, reload, alive) {
  const input = (k, type, value) => el("input", { type, id: `contact-${t.id}-${k}`, maxlength: type === "url" ? 2000 : 200, autocomplete: "off", value: value || "" });
  const f = { email: input("email", "email", t.email), phone: input("phone", "tel", t.phone), org: input("org", "text", t.org), source_url: input("source", "url", "") };
  const err = el("p", { class: "error", role: "alert" });
  const submit = el("button", { class: "btn", type: "submit", text: "Save contact details", "aria-describedby": nameId });
  const field = (k, label, hint) => el("div", { class: "field" }, el("label", { for: f[k].id, text: label }), f[k], hint ? el("p", { class: "hint", text: hint }) : null);
  const form = el("form", { class: "outreach-contact",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      err.textContent = "";
      // Send only what changed: the page vouches for what is sent with it. With no new address or number, it is for the ones on file.
      const body = Object.fromEntries(["email", "phone", "org"].map((k) => [k, f[k].value.trim()]).filter(([k, v]) => v !== (t[k] || "")));
      if (f.source_url.value.trim()) body.source_url = f.source_url.value.trim();
      if (!Object.keys(body).length) { err.textContent = "Nothing has changed yet."; return; }
      submit.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/outreach/offices/${t.id}/contact`, body);
        toast(`${t.name} updated in ${c.title}.`);
        form.reset();
        if (alive()) await reload(true);
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't update ${t.name} in ${c.title}: ${ex.message}`);
      }
      submit.disabled = false;
    } },
  field("email", "Email", "Only an address you were given or saw on their own page. Never a guess. Empty it to remove it."),
  field("phone", "Phone"), field("org", "Firm or organization"),
  field("source_url", "The page that shows it (http…)", "Needed before an email can be written to them."),
  submit, err);
  return form;
}

function outreachEmail(m) {
  const open = typeof m.mailto === "string" && m.mailto.startsWith("mailto:") ? el("a", { class: "btn", href: m.mailto, text: "Open in my mail program" }) : null;
  return el("div", { class: "outreach-message" },
    el("p", { class: "hint", text: m.kind === "first" ? "A first inquiry. It says where the case stands and what help you want, never the facts or your evidence." : "A follow-up to an office that hasn't answered." }),
    el("pre", { class: "outreach-text", tabindex: "0", text: `To: ${m.to}\nSubject: ${m.subject}\n\n${m.body}` }),
    el("div", { class: "row" }, open, copyButton(m.body, "Copy the message"), copyButton(m.subject, "Copy the subject")),
    el("p", { class: "hint", text: "Matter Kit doesn't send it. Send it yourself, then log it as an email you sent." }));
}

function outreachScript(m) {
  return el("div", { class: "outreach-message" },
    el("pre", { class: "outreach-text", tabindex: "0", text: m.text }),
    el("div", { class: "row" }, copyButton(m.text, "Copy")),
    el("p", { class: "hint", text: m.kind === "voicemail" ? "After you leave it, log it as a voicemail." : "After the call, log what they said." }));
}

function outreachLogForm(c, t, choices, nameId, reload, alive) {
  const p = `log-${t.id}`;
  let today = isoToday();
  const f = {
    occurred_on: el("input", { type: "date", id: `${p}-date`, value: today, max: today }),
    channel: el("select", { id: `${p}-channel` }, choices.channels.map(([k, name]) => el("option", { value: k, text: name, selected: k === (t.email ? "email" : "phone") || null }))),
    direction: el("select", { id: `${p}-direction` }, OUTREACH_DIRECTION.map(([k, name]) => el("option", { value: k, text: name }))),
    outcome: el("select", { id: `${p}-outcome` }, choices.outcomes.map(([k, name]) => el("option", { value: k, text: name, selected: k === (t.email ? "awaiting_reply" : "no_answer") || null }))),
    due_on: el("input", { type: "date", id: `${p}-due` }),
    note: el("textarea", { id: `${p}-note`, class: "short" }),
  };
  const err = el("p", { class: "error", role: "alert" });
  const submit = el("button", { class: "btn", type: "submit", text: "Log it", "aria-describedby": nameId });
  const field = (input, label, hint) => el("div", { class: "field" }, el("label", { for: input.id, text: label }), input, hint ? el("p", { class: "hint", text: hint }) : null);
  // A page left open past midnight: today can be picked, and a date nobody touched becomes today.
  const newDay = () => {
    const now = isoToday(), untouched = f.occurred_on.value === today;
    if (now === today) return false;
    today = now;
    f.occurred_on.setAttribute("max", now);
    f.occurred_on.setAttribute("value", now);
    if (untouched) f.occurred_on.value = now;
    return untouched;
  };
  const form = el("form", { class: "outreach-log",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      err.textContent = "";
      if (newDay()) { err.textContent = `It is a new day, so the date is now ${fmtDate(today)}. Check it, then press Log it again.`; f.occurred_on.focus(); return; }
      submit.disabled = true;
      try {
        const made = await api("POST", `/cases/${c.id}/outreach/offices/${t.id}/attempts`, {
          occurred_on: f.occurred_on.value, channel: f.channel.value, direction: f.direction.value,
          outcome: f.outcome.value, due_on: f.due_on.value, note: f.note.value.trim() });
        toast(`Logged in ${c.title}.${made.warning ? ` ${made.warning}` : ""}`);
        form.reset();
        if (alive()) await reload(true);
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't log it in ${c.title}: ${ex.message}`);
      }
      submit.disabled = false;
    } },
  field(f.occurred_on, "When"), field(f.channel, "How"), field(f.direction, "Who reached out"), field(f.outcome, "What happened"),
  field(f.due_on, "Date they gave (optional)", "A consultation date (needed for a scheduled consultation), a promised call-back, or your own next step. Left empty, the follow-up schedule decides."),
  field(f.note, "Note (optional)", "Stays in this case. Never put in the list of efforts."),
  submit, err);
  form.addEventListener("focusin", (e) => { if (e.target !== submit) newDay(); });
  return { form, newDay };
}

function outreachReply(c, r, choices, reload, alive) {
  const real = choices.outcomes.filter(([k]) => !OUTREACH_WAITING.includes(k));
  const named = real.find(([k]) => k === r.suggested_outcome);
  const guess = named && !OUTREACH_FINAL.includes(named[0]) ? named[0] : "";
  const outcome = el("select", { id: `reply-outcome-${r.id}` }, el("option", { value: "", text: "Pick what it says…" }),
    real.map(([k, name]) => el("option", { value: k, text: name, selected: k === guess || null })));
  const dueOn = el("input", { type: "date", id: `reply-due-${r.id}` });
  const err = el("p", { class: "error", role: "alert" });
  const buttons = [];
  const send = async (decision) => {
    if (buttons.some((b) => b.disabled)) return;
    err.textContent = "";
    if (decision === "confirm" && !outcome.value) { err.textContent = "Pick what the reply says, or dismiss it."; outcome.focus(); return; }
    buttons.forEach((b) => { b.disabled = true; });
    try {
      await api("POST", `/cases/${c.id}/outreach/replies/${r.id}`, decision === "confirm" ? { decision, outcome: outcome.value, due_on: dueOn.value } : { decision });
      toast(decision === "confirm" ? `Logged the reply from ${r.name || "the office"} in ${c.title}.` : "Dismissed. Nothing was logged.");
      if (alive()) await reload(true);
    } catch (ex) {
      if (alive()) err.textContent = ex.message;
      else toast(`Couldn't save that in ${c.title}: ${ex.message}`);
    }
    buttons.forEach((b) => { b.disabled = false; });
  };
  buttons.push(el("button", { class: "btn", type: "button", text: "Confirm and log it", onclick: () => send("confirm") }),
    el("button", { class: "btn quiet", type: "button", text: "Dismiss", onclick: () => send("dismiss") }));
  return el("li", { class: "amend outreach-reply" },
    el("p", { class: "amend-head" }, el("span", { class: "amend-status", text: "Reply" }), r.message_on ? el("span", { text: fmtDate(r.message_on) }) : null),
    el("p", { class: "amend-text", text: r.name || r.address || "An office" }),
    r.subject ? el("p", { class: "amend-reason" }, el("b", { text: "Subject: " }), r.subject) : null,
    r.excerpt ? el("blockquote", { class: "outreach-excerpt", text: r.excerpt }) : null,
    el("div", { class: "field" }, el("label", { for: outcome.id, text: "What it says" }), outcome,
      named && !guess ? el("p", { class: "hint", text: `The mail check thinks this says: ${named[1]}. That would close the office, so read the reply and pick it yourself.` }) : null),
    el("div", { class: "field" }, el("label", { for: dueOn.id, text: "Date it gives (optional)" }), dueOn,
      el("p", { class: "hint", text: "Needed when it schedules a consultation." })),
    el("div", { class: "amend-actions" }, buttons), err);
}

function outreachAddForm(c, reload, alive) {
  // no maxlength on a page address: a browser cuts a longer one short without saying so
  const input = (id, type = "text") => el("input", { type, id: `outreach-add-${id}`, maxlength: type === "url" ? null : 200, autocomplete: "off" });
  const f = { name: input("name"), org: input("org"), email: input("email", "email"), phone: input("phone", "tel"),
    intake_url: input("intake", "url"), source_url: input("source", "url"), found_via: input("found"),
    practice_area: input("practice"), jurisdiction: input("jurisdiction") };
  const err = el("p", { class: "error", role: "alert" });
  const submit = el("button", { class: "btn", type: "submit", text: "Add the office" });
  const field = (k, label, hint) => el("div", { class: "field" }, el("label", { for: f[k].id, text: label }), f[k], hint ? el("p", { class: "hint", text: hint }) : null);
  const form = el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      err.textContent = "";
      const body = Object.fromEntries(Object.entries(f).map(([k, i]) => [k, i.value.trim()]));
      if (!body.name) { err.textContent = "Give the lawyer's or the office's name."; f.name.focus(); return; }
      submit.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/outreach/offices`, body);
        toast(`${body.name} added to ${c.title}.`);
        form.reset();
        if (alive()) await reload(true);
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't add ${body.name} to ${c.title}: ${ex.message}`);
      }
      submit.disabled = false;
    } },
  field("name", "Lawyer or office name"), field("org", "Firm or organization (optional)"),
  field("email", "Email (optional)", "Only an address you were given or saw on their own page. Never a guess. To write to it, give the page that shows it below."),
  field("phone", "Phone (optional)"), field("intake_url", "Intake or contact page (optional)"),
  field("source_url", "A page about them (http…, optional)", "Where you found them: their own page, a bar directory, a referral list."),
  field("found_via", "How you found them (optional)", "If there is no page. For example: named by the bar referral line"),
  field("practice_area", "Kind of law (optional)"), field("jurisdiction", "State or area (optional)"),
  err, submit);
  return form;
}

function outreachAboutForm(c, settings, choices, reload, alive) {
  const inputs = choices.posture.map((k) => [k, el("input", { type: "text", id: `about-${k}`, maxlength: 200, autocomplete: "off", value: settings.posture[k] || "" })]);
  const days = el("input", { type: "number", id: "about-follow-up-days", min: 1, max: 60, value: settings.follow_up_days });
  const most = el("input", { type: "number", id: "about-max-follow-ups", min: 0, max: 3, value: settings.max_follow_ups });
  const names = el("input", { type: "checkbox", id: "about-watch-names", checked: settings.watch_names || null });
  const err = el("p", { class: "error", role: "alert" });
  const submit = el("button", { class: "btn", type: "submit", text: "Save" });
  return el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      err.textContent = "";
      const blank = [[days, "Say how many days to wait for an answer, from 1 to 60."], [most, "Say how many follow-ups to send, from 0 to 3. 0 means none."]]
        .find(([i]) => !i.value.trim());  // Number("") is 0, which would save as "no follow-ups"
      if (blank) { err.textContent = blank[1]; blank[0].focus(); return; }
      submit.disabled = true;
      try {
        await api("POST", `/cases/${c.id}/outreach/settings`, {
          posture: Object.fromEntries(inputs.map(([k, i]) => [k, i.value.trim()])),
          follow_up_days: Number(days.value), max_follow_ups: Number(most.value), watch_names: names.checked });
        toast(`Saved for ${c.title}.`);
        if (alive()) await reload(false);  // the cadence decides what is due and what can be written
      } catch (ex) {
        if (alive()) err.textContent = ex.message;
        else toast(`Couldn't save the outreach details for ${c.title}: ${ex.message}`);
      }
      submit.disabled = false;
    } },
  inputs.map(([k, i]) => {
    const [label, hint] = OUTREACH_POSTURE[k] || [k, ""];
    return el("div", { class: "field" }, el("label", { for: i.id, text: choices.required.includes(k) ? label : `${label} (optional)` }), i,
      hint ? el("p", { class: "hint", text: hint }) : null);
  }),
  el("fieldset", {}, el("legend", { text: "Follow-ups" }),
    el("div", { class: "field" }, el("label", { for: days.id, text: "Days to wait for an answer" }), days),
    el("div", { class: "field" }, el("label", { for: most.id, text: "Follow-ups before an office counts as no response" }), most),
    el("div", { class: "field" }, el("label", { class: "choice" }, names, el("span", { text: "Name offices in the morning check" })),
      el("p", { class: "hint", text: "Off unless you turn it on, because the morning check may go to a chat app." }))),
  err, submit);
}

function outreachEfforts(c, alive) {
  const format = el("select", { id: "efforts-format" }, el("option", { value: "md", text: "Markdown (reads in any text editor)" }), el("option", { value: "csv", text: "Spreadsheet (CSV)" }));
  const decl = el("input", { type: "checkbox", id: "efforts-declaration" });
  format.addEventListener("change", () => { decl.disabled = format.value === "csv"; if (decl.disabled) decl.checked = false; });
  const err = el("p", { class: "error", role: "alert" });
  const btn = el("button", { class: "btn quiet", type: "button", text: "Download the list" });
  btn.addEventListener("click", async () => {
    if (btn.disabled) return;
    err.textContent = "";
    btn.disabled = true;
    try {
      const got = await api("GET", `/cases/${c.id}/outreach/efforts?format=${format.value}&declaration=${decl.checked ? 1 : 0}`);
      if (!alive()) { toast(`The list for ${c.title} arrived after you left it, so it was not saved. Choose Download the list again.`); return; }
      saveText(got.filename, got.text, got.format === "csv" ? "text/csv" : "text/markdown");
      toast(`Saved ${got.filename}. Check every row before you file it.`);
    } catch (ex) {
      if (alive()) err.textContent = ex.message;
      else toast(`Couldn't make the list for ${c.title}: ${ex.message}`);
    } finally {
      btn.disabled = false;
    }
  });
  return el("div", {},
    el("p", { class: "lede", text: "Some courts ask what you did to find a lawyer before they will appoint one. This is every office you contacted, with the date, how, and the result. Your notes are left out." }),
    el("div", { class: "row" },
      el("div", { class: "field" }, el("label", { for: format.id, text: "Format" }), format),
      el("div", { class: "field" }, el("label", { class: "choice" }, decl, el("span", { text: "Add an unsigned declaration draft (Markdown only)" }))),
      el("div", { class: "field" }, btn)),
    err);
}

async function viewDeadlines(panel, c) {
  const { deadlines } = await api("GET", `/cases/${c.id}/deadlines?all=1`);
  const box = el("div", { class: "wrap" });
  if (!deadlines.length) box.append(el("p", { class: "muted", text: "No deadlines are recorded for this case." }));
  else box.append(el("table", {}, el("thead", {}, el("tr", {}, ["Due", "What", "How sure", "Rule", "State"].map((h) => el("th", { scope: "col", text: h })))),
    el("tbody", {}, deadlines.map((d) => el("tr", { class: d.overdue ? "overdue" : null },
      el("td", { class: "num", text: fmtDate(d.due_date) + (d.overdue ? " (passed)" : "") }),
      el("td", {}, d.label, d.order && el("div", { class: "hint", text: d.order.actor })),
      el("td", { text: deadlineBasis(d) }),
      el("td", {}, d.order ? el("a", { href: orderHref(c.id, d.order.sha256, d.order.page),
        text: d.rule_source + (d.order.stated_date === d.due_date ? "" : " (original date " + d.order.stated_date + ")") })
        : d.rule_source || ""),
      el("td", { text: d.state }))))));
  panel.append(el("section", {}, el("h2", { text: "Deadlines" }),
    el("p", { class: "lede", text: "Dates here are only as good as their source. Check every date against the court's order or rule before you rely on it. Open the source to review a date saved from an order." }),
    el("a", { href: caseHref(c.id, "orders"), text: "Review a scheduling order" }), box));
}

// --- scheduling orders ---
const orderHref = (caseId, digest, page) => caseHref(caseId, "orders") + `/${digest}/${page}`;

async function viewOrder(panel, c, alive) {
  const [, , , , digest, page] = location.hash.split("/");
  if (digest || page) {
    if (!/^[a-f0-9]{64}$/.test(digest) || !/^[1-9][0-9]{0,6}$/.test(page))
      throw new Error("This order page link is incomplete. Choose the order again.");
    const path = `/cases/${c.id}/orders/${digest}/${page}`;
    const data = await api("GET", path);
    if (!alive()) return;
    const nav = el("nav", { class: "row", "aria-label": "Order pages" },
      data.page > 1 && el("a", { href: orderHref(c.id, digest, data.page - 1), text: "Previous page" }),
      el("strong", { text: `Page ${data.page} of ${data.count}` }),
      data.page < data.count && el("a", { href: orderHref(c.id, digest, data.page + 1), text: "Next page" }));
    const original = el("section", {}, el("h3", { text: "Original page" }));
    if (data.image) original.append(el("img", { class: "order-page", src: "data:image/png;base64," + data.image,
      alt: `Original page ${data.page} of ${data.path}` }));
    if (data.text.trim()) {
      const text = el("pre", { class: "order-text", text: data.text });
      original.append(data.image ? el("details", {}, el("summary", { text: "Read or select the page text" }), text) : text);
    } else {
      original.append(el("p", { class: "hint", text: "This page has no readable text layer. Read the image and enter a written date by hand." }));
    }
    if (data.conditional.length) original.append(el("h4", { text: "Timing that depends on an event" }),
      ...data.conditional.map(words => el("blockquote", { text: words })),
      orderTimingHelp());
    panel.append(el("a", { href: caseHref(c.id, "orders"), text: "Choose another order" }),
      el("h2", { text: data.path }), nav, el("div", { class: "order-review" }, original, orderForm(c, path, data, alive)));
    return;
  }
  const { documents } = await api("GET", `/cases/${c.id}/documents`);
  if (!alive()) return;
  const supported = (name) => /\.(pdf|md|txt)$/i.test(name);
  const files = documents.filter(d => supported(d.rel_path) && !d.rel_path.startsWith("parent:"));
  const picker = el("input", { type: "file", accept: ".pdf,.md,.txt", id: "order-upload" });
  const status = el("p", { role: "status" });
  const upload = async (file) => {
    if (!file || picker.disabled) return;
    if (!supported(file.name)) { status.textContent = "Choose a PDF, plain text, or Markdown file."; return; }
    picker.disabled = true;
    status.textContent = "Registering the order in Filings…";
    try {
      const saved = await api("PUT", `/cases/${c.id}/files?folder=Filings&name=${encodeURIComponent(file.name)}`, undefined, file);
      if (alive()) go(orderHref(c.id, saved.sha256, 1));
    } catch (err) { status.textContent = err.message; }
    finally { picker.disabled = false; picker.value = ""; }
  };
  picker.addEventListener("change", () => upload(picker.files[0]));
  const drop = el("div", { class: "drop" },
    el("label", { for: "order-upload", text: "Drop or choose a scheduling order" }), picker, status);
  drop.addEventListener("dragover", e => e.preventDefault());
  drop.addEventListener("drop", e => { e.preventDefault(); upload(e.dataTransfer.files[0]); });
  panel.append(el("h2", { text: "Review a scheduling order" }),
    el("p", { class: "lede", text: "Read each page, identify who must act, and save dates stated by the court." }), drop,
    el("h3", { text: "Already in this case" }), files.length
      ? el("ul", {}, files.map(d => el("li", {}, el("a", { href: orderHref(c.id, d.sha256, 1), text: d.rel_path }))))
      : el("p", { class: "muted", text: "No registered PDF or text orders to choose from." }));
}

function orderTimingHelp() {
  return el("details", {}, el("summary", { text: "How do I check a date that depends on an event?" }),
    el("p", { text: "Find the paper that records when the event happened. For service, check the date and how the paper was served. Identify the counting rule that applies to this order." }),
    el("p", { text: "For a federal civil period counted forward in days, you can preview an existing deadline trigger. In Hermes, open this case and ask: “Show my waiting deadline triggers.” Pick the one that matches the order. Give the event date and service method and ask for a dry run. Review its counting steps before recording a deadline." }));
}

function orderForm(c, path, data, alive) {
  const choices = Object.entries(data.dates);
  const manual = el("input", { type: "date", id: "order-date" });
  const choice = el("select", { id: "order-choice", required: true },
    choices.length > 0 && el("option", { value: "", text: "Choose a date" }),
    choices.map(([iso, written]) => el("option", { value: iso, text: written })),
    el("option", { value: "manual", text: "Enter a date I can read on this page" }));
  if (!choices.length) choice.value = "manual";
  const manualField = el("label", { hidden: choice.value !== "manual" }, "Date written on the page", manual);
  const actor = el("input", { type: "text", required: true, maxlength: 120 });
  const task = el("textarea", { required: true, maxlength: 500, rows: 2 });
  const confirm = el("input", { type: "checkbox", required: true });
  const sync = () => {
    manualField.hidden = choice.value !== "manual";
    manual.required = !manualField.hidden;
    confirm.checked = false;
  };
  choice.addEventListener("change", sync);
  manual.addEventListener("input", () => { confirm.checked = false; });
  sync();
  const result = el("p", { role: "status" });
  const save = el("button", { class: "btn", type: "submit", text: "Save date" });
  const form = el("form", { class: "order-form" }, el("h3", { text: "Record a date" }),
    el("label", { for: "order-choice", text: "Calendar date on this page" }), choice, manualField,
    el("label", {}, "Who must act or attend?", actor), el("label", {}, "What does the order ask them to do?", task),
    !data.conditional.length && orderTimingHelp(),
    el("label", {}, confirm, " I checked this page. It states this date for this hearing or task."),
    save, result, el("a", { href: caseHref(c.id, "deadlines"), text: "View saved deadlines" }));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (save.disabled) return;
    save.disabled = true;
    const transcribed = choice.value === "manual";
    const date = transcribed ? manual.value : choice.value;
    try {
      const saved = await api("POST", path + "/dates", { date, actor: actor.value, instruction: task.value, confirmed: confirm.checked, transcribed });
      if (!alive()) return;
      if (saved.state !== "open" || saved.due_date !== date) {
        result.textContent = `This order date was already recorded. The deadline is marked ${saved.state} and lists ${fmtDate(saved.due_date)}. See its entry under Deadlines.`;
      } else {
        result.textContent = `Saved ${fmtDate(date)} with its link to page ${data.page}. You can record another date.`;
      }
      form.reset();
      sync();
    } catch (err) { result.textContent = err.message; }
    finally { save.disabled = false; }
  });
  return form;
}

// --- brief check ---
async function viewBrief(panel, c) {
  const { drafts } = await api("GET", `/cases/${c.id}/drafts`);
  const out = el("div", { "aria-live": "polite" });
  if (!drafts.length) {
    panel.append(el("section", {}, el("h2", { text: "Check a draft" }), el("p", { class: "lede", text: "There are no drafts in this case yet. Save your draft as a .docx, .pdf, .txt or .md file in the Filings folder, then come back." })));
    return;
  }
  // drafts usually live under Filings/; list those first and start on the first one that can be checked
  const ordered = [...drafts.filter((d) => d.path.startsWith("Filings/")), ...drafts.filter((d) => !d.path.startsWith("Filings/"))];
  const first = ordered.find((d) => d.supported);
  const pick = el("select", { id: "draft" }, ordered.map((d) => el("option", { value: d.path, disabled: !d.supported || null,
    selected: d === first || null, text: d.supported ? d.path : `${d.path} (save a .docx or .txt copy to check it)` })));
  const mode = (v, name, help) => el("label", { class: "choice" }, el("input", { type: "radio", name: "mode", value: v, checked: v === "brief" || null }),
    el("span", {}, el("b", { text: name }), ` ${help}`));
  const form = el("form", { class: "form-panel",
    onsubmit: async (e) => {
      e.preventDefault();
      const btn = form.querySelector("button[type=submit]");
      btn.disabled = true;
      clear(out).append(el("p", { class: "muted", text: "Checking…" }));
      try {
        const r = await api("POST", `/cases/${c.id}/brief-check`, { path: pick.value, mode: form.querySelector("input[name=mode]:checked").value });
        clear(out).append(el("p", { class: "verdict", "data-exit": String(r.exit_code), text: r.summary }), renderMarkdown(r.report));
      } catch (ex) { clear(out).append(el("p", { class: "error", role: "alert", text: ex.message })); }
      btn.disabled = false;
    } },
  el("div", { class: "field" }, el("label", { for: "draft", text: "Draft" }), pick,
    el("p", { class: "hint", text: "Word reports use paragraph numbers. PDF reports use pages and lines and need Poppler installed." })),
  el("fieldset", {}, el("legend", { text: "What kind of paper is it?" }),
    mode("brief", "Brief or motion", "Every factual sentence needs a cite to the record."),
    mode("complaint", "Complaint", "Allegations don't need record cites; every cite and quotation is still checked.")),
  el("button", { class: "btn", type: "submit", disabled: !first, text: "Check this draft" }));
  panel.append(el("section", {}, el("h2", { text: "Check a draft" }),
    el("p", { class: "lede", text: "Brief check looks at every cite, quotation and fact in your draft and tells you which ones aren't tied to a document in this case. Passing doesn't mean the law is right or still good law." }),
    form), el("section", {}, out));
}

// --- case law lookups: the person's one switch, their CourtListener key, and today's use ---
// The three checks a case has (design 2026-11-09; search on by default since 2026-11-25): all three are
// on by default. The server's on/off route switches search and case cite checking together.
const SCOPE_NAMES = { "cite-lookup": "Case cites, to CourtListener", "statutes": "Statute and code cites, to Corpus (corpuslaw.us)",
  "search": "Case law search, to CourtListener" };
const checkWords = (s) => (s.state === "declined" ? "off for this case (a person turned it off)"
  : s.state === "damaged" ? "off (this case's saved lookup choices are damaged; turn it on again if you want it)"
  : !s.on ? "off" : s.by_default ? "on by default" : "on");

async function viewCaselaw(panel, c, alive) {
  const box = el("div");
  panel.append(box);
  const draw = (cl) => {
    if (!alive()) return;
    const busy = (btn) => { btn.disabled = true; };
    const cite = cl.scopes["cite-lookup"];
    const switchButton = (on, label, done) => {
      const b = el("button", { class: "btn", type: "button", text: label,
        onclick: async () => {
          busy(b);
          try {
            draw((await api("POST", `/cases/${c.id}/caselaw`, { on })).caselaw);
            toast(done);
          } catch (ex) { toast(ex.message); b.disabled = false; }
        } });
      return b;
    };
    const offButton = cite.on && (cl.search_on
      ? switchButton(false, "Turn off citation checks and search", "Case cite checks and case law search are off for this case.")
      : switchButton(false, "Turn off citation checks", "Case cite checks are off for this case."));
    const onButton = !cl.search_on && (cite.on
      ? switchButton(true, "Turn on case law search", "Case law search is on for this case.")
      : switchButton(true, "Turn on case law search and citation checks", "Case law search and case cite checks are on for this case."));
    const row = (k, s) => el("li", { text: `${SCOPE_NAMES[k]}: ${checkWords(s)}`
      + (s.on ? ` · ${s.used_today} used today` + (s.daily_limit != null ? ` of ${s.daily_limit} a day` : "") : "") });
    const usage = el("ul", {}, row("cite-lookup", cite), row("statutes", cl.statutes), row("search", cl.scopes.search));
    const keyInput = el("input", { id: "cl-key", type: "password", autocomplete: "off", spellcheck: "false",
      placeholder: "Paste your CourtListener key" });
    const keyForm = el("form", { class: "form-panel",
      onsubmit: async (e) => {
        e.preventDefault();
        const btn = keyForm.querySelector("button[type=submit]");
        busy(btn);
        try {
          await api("POST", "/courtlistener-key", { key: keyInput.value });
          keyInput.value = "";
          toast("Key saved on this computer.");
          draw((await api("GET", `/cases/${c.id}/caselaw`)).caselaw);
        } catch (ex) { toast(ex.message); btn.disabled = false; }
      } },
      el("div", { class: "field" }, el("label", { for: "cl-key", text: cl.key ? "Replace your CourtListener key" : "Your CourtListener key" }), keyInput),
      el("button", { class: "btn", type: "submit", text: "Save key" }));
    const forget = cl.key === "settings" && el("button", { class: "btn quiet", type: "button", text: "Remove saved key",
      onclick: async () => {
        try {
          await api("POST", "/courtlistener-key", { forget: true });
          toast("Key removed.");
          draw((await api("GET", `/cases/${c.id}/caselaw`)).caselaw);
        } catch (ex) { toast(ex.message); }
      } });
    const keyLine = cl.key === "environment" ? "A key is set in this computer's COURTLISTENER_TOKEN setting, so lookups use that."
      : cl.key ? "Your key is saved on this computer (only your user account can read it, and it is never put in a case folder)."
      : "No key yet. Search and citation checks both need one: it's free. Sign up or sign in at CourtListener, open the API page, copy the key and paste it here.";
    clear(box).append(
      el("section", {}, el("h2", { text: `Cite checking: ${checkWords(cite)}` }),
        el("p", { class: "lede", text: cl.by_default }),
        usage,
        cite.on && !cl.key ? el("p", { text: "Case cites are listed in brief check but not looked up until a CourtListener key is saved below." }) : null,
        offButton || null, onButton || null,
        onButton ? el("p", { text: cl.what_is_sent }) : null,
        el("p", { text: "Statute and code cite checks are turned off for a case in a terminal: "
          + "matter.py consent decline <case folder> --scope statute-lookup" }),
        el("p", { text: `Saved in this case: ${cl.saved.searches} search${cl.saved.searches === 1 ? "" : "es"} and `
          + `${cl.saved.cites} citation answer${cl.saved.cites === 1 ? "" : "s"}. Asking these again sends nothing, even with lookups off.` })),
      el("section", {}, el("h2", { text: "CourtListener key" }),
        el("p", { text: keyLine }),
        el("p", {}, el("a", { href: cl.key_url, target: "_blank", rel: "noopener noreferrer", text: "Get a free key at CourtListener" })),
        keyForm, forget || null));
  };
  draw((await api("GET", `/cases/${c.id}/caselaw`)).caselaw);
}

// --- counsel packet ---
async function viewPacket(panel, c) {
  const out = el("div");
  const layers = state.session.layers;
  // `loaded` is the packet on screen: its layer and its text together. It is null while one is building or after a
  // failure, so Copy and Save can never export text that isn't what the reader is looking at.
  let loaded = null;
  let latest = 0;  // loads can finish out of order; only the newest request may touch the page
  const save = () => {
    if (!loaded) return;
    const url = URL.createObjectURL(new Blob([loaded.text + "\n"], { type: "text/markdown" }));
    el("a", { href: url, download: `counsel-packet-${loaded.layer}.md` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const copy = async () => {
    if (!loaded) return;
    try { await navigator.clipboard.writeText(loaded.text); toast("Packet copied."); } catch { toast("Copying isn't allowed here. Use Save instead."); }
  };
  const copyBtn = el("button", { class: "btn quiet", type: "button", text: "Copy text", disabled: true, onclick: copy });
  const saveBtn = el("button", { class: "btn quiet", type: "button", text: "Save as a file", disabled: true, onclick: save });
  // built once, so keyboard focus stays on the button that was pressed
  const buttons = layers.map((l) => el("button", { type: "button", text: LAYER_NAMES[l] || l, onclick: () => load(l) }));
  const bar = el("div", { class: "segmented", role: "group", "aria-label": "Packet length" }, buttons);
  const load = async (layer) => {
    const mine = ++latest;
    state.layer = layer;
    loaded = null;
    copyBtn.disabled = saveBtn.disabled = true;
    buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(layers[i] === layer)));
    clear(out).append(el("p", { class: "muted", text: "Building…" }));
    try {
      const { text } = await api("GET", `/cases/${c.id}/packet?layer=${encodeURIComponent(layer)}`);
      if (mine !== latest) return;
      const body = renderMarkdown(text);
      loaded = { layer, text };
      clear(out).append(body);
      copyBtn.disabled = saveBtn.disabled = false;
    } catch (ex) {
      if (mine === latest) clear(out).append(el("p", { class: "error", role: "alert", text: ex.message }));
    }
  };
  panel.append(el("section", {}, el("h2", { text: "Counsel packet" }),
    el("p", { class: "lede", text: "A summary a lawyer can read quickly. Every claim keeps its label, and anything without a source says so." }),
    el("div", { class: "row" }, bar),
    el("div", { class: "row" }, copyBtn, saveBtn),
    out));
  await load(state.layer);
}

// --- start ---
function noToken(msg) {
  document.body.replaceChildren(el("div", { class: "center" },
    el("h1", { text: "Open Matter Kit from its link" }),
    el("p", { text: msg || "For your privacy, this page only works from the link Matter Kit printed in the terminal window when it started. Copy that whole link into your browser." }),
    el("p", { class: "muted", text: "Not legal advice. Matter Kit organizes your case. It doesn't file anything, and sends nothing unless you turn on case law lookups." })));
}

async function boot() {
  const m = /^#t=([A-Za-z0-9_-]+)$/.exec(location.hash);
  if (m) {
    storage((s) => s.setItem(TOKEN_KEY, m[1]));
    token = m[1];
    history.replaceState(null, "", location.pathname + "#/");
  } else {
    token = storage((s) => s.getItem(TOKEN_KEY));
  }
  if (!token) return noToken();
  try {
    state.session = await api("GET", "/session");
    await loadCases();
  } catch (ex) {
    if (ex.status === 403) storage((s) => s.removeItem(TOKEN_KEY));
    return noToken(ex.status === 403 ? "This link is from an earlier session. Use the link printed in the terminal the last time Matter Kit started." : ex.message);
  }
  $("skip").addEventListener("click", (e) => { e.preventDefault(); $("main").focus(); });
  window.addEventListener("hashchange", route);
  if (!location.hash.startsWith("#/")) history.replaceState(null, "", location.pathname + "#/");
  route();
}

boot();
