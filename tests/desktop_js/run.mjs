// Behaviour tests for the real desktop/plugin.js (the Case pane in Hermes Desktop), under Node.
// Run: node tests/desktop_js/run.mjs        (needs Node 18 or newer; no packages)
//
// plugin.js imports only '@hermes/plugin-sdk', 'react' and 'react/jsx-runtime'. Those three lines are
// swapped for small stand-ins and the rest of the file runs as shipped: a fake PluginContext records
// every contribution, jsx() builds plain objects, and a component "renders" by calling it with
// hooks that hand back their first value. That is enough to press the pane's buttons and watch what
// the plugin registers, which is the part a static check can't see.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const KIT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const SOURCE = readFileSync(join(KIT, "desktop", "plugin.js"), "utf8");

const SDK = {
  PANES_AREA: "panes",
  PALETTE_AREA: "palette",
  KEYBINDS_AREA: "keybinds",
  STATUSBAR_AREAS: { left: "statusBar.left", right: "statusBar.right" },
  TITLEBAR_AREAS: { left: "titleBar.left", center: "titleBar.center", right: "titleBar.right" }
};

let loads = 0;
async function load(sdk = SDK) {
  const stubbed = SOURCE.replace(
    /^import \* as sdk from '@hermes\/plugin-sdk'\n/m,
    "const sdk = globalThis.__corpusOpenTest.sdk\n"
  )
    .replace(/^import \{ useEffect, useState \} from 'react'\n/m, "const { useEffect, useState } = globalThis.__corpusOpenTest.react\n")
    .replace(/^import \{ jsx, jsxs \} from 'react\/jsx-runtime'\n/m, "const { jsx, jsxs } = globalThis.__corpusOpenTest.jsx\n");
  assert.ok(!/^import /m.test(stubbed), "plugin.js has an import this harness does not stand in for");
  const el = (type, props, key) => ({ type, props: props || {}, key });
  globalThis.__corpusOpenTest = {
    sdk,
    react: { useState: (init) => [typeof init === "function" ? init() : init, () => {}], useEffect: () => {} },
    jsx: { jsx: el, jsxs: el }
  };
  // a fresh module each time: the plugin keeps its state at module level, as Hermes loads it once
  const url = "data:text/javascript;base64," + Buffer.from(stubbed + `\n// load ${++loads}\n`).toString("base64");
  return (await import(url)).default;
}

// A PluginContext that remembers what is registered now (a disposer takes it away again).
function fakeContext({ saved = {}, panel = null, error = "No case folder is set.", setup = true, storage = true } = {}) {
  const live = new Map();
  const store = { ...saved };
  const ctx = {
    live,
    store,
    rest: async (path) => (path === "/panel" ? (panel ? { ok: true, result: panel } : { ok: false, error, setup }) : { ok: true, result: { state: "intact", checked: 1 } }),
    register(c) {
      const token = Symbol(c.id);
      live.set(c.id, { ...c, token });
      return () => {
        if (live.get(c.id)?.token === token) live.delete(c.id);
      };
    },
    onEvent: () => () => {},
    onDispose: () => {},
    setInterval: () => () => {}
  };
  if (storage) ctx.storage = { get: (k, d) => (k in store ? store[k] : d), set: (k, v) => (store[k] = v) };
  return ctx;
}

// "Render" an element tree: call function components (hooks answer with their first value) until
// only host elements are left.
function render(node) {
  if (node === null || node === undefined || node === false || typeof node !== "object") return node;
  if (Array.isArray(node)) return node.map(render);
  if (typeof node.type === "function") return render(node.type(node.props));
  return { ...node, props: { ...node.props, children: render(node.props.children) } };
}

function find(tree, pred, out = []) {
  if (!tree || typeof tree !== "object") return out;
  if (Array.isArray(tree)) {
    tree.forEach((t) => find(t, pred, out));
    return out;
  }
  if (pred(tree)) out.push(tree);
  find(tree.props && tree.props.children, pred, out);
  return out;
}

const closeButton = (tree) => find(tree, (n) => n.type === "button" && n.props["aria-label"] === "Close the Case pane");
const paneTree = (ctx) => render(ctx.live.get("case").render());
const tick = () => new Promise((r) => setTimeout(r, 0));

const PANEL = {
  as_of: "2026-12-11",
  overview: { title: "Practice case", documents: 3, facts: 4, unsupported_facts: 1, open_deadlines: 2, passed_deadlines: 1, waiting_triggers: 0, next_deadline: null },
  deadlines: [{ id: "d1", label: "Answer due", due_date: "2026-12-01", days: -10, passed: true }]
};

test("the pane opens by default, with a title-bar button, a ⌘K command and a shortcut to toggle it", async () => {
  const plugin = await load();
  const ctx = fakeContext();
  plugin.register(ctx);
  assert.equal(ctx.live.get("case")?.area, "panes");
  const tool = ctx.live.get("case-toggle");
  assert.equal(tool.area, "titleBar.tools.right");
  assert.equal(tool.data.active, true);
  assert.equal(ctx.live.get("toggle-pane").area, "palette");
  assert.equal(ctx.live.get("toggle-pane-key").area, "keybinds");
  assert.ok(ctx.live.get("toggle-pane-key").data.defaults.length > 0);
});

test("the pane can be closed before any case folder is set", async () => {
  const plugin = await load();
  const ctx = fakeContext({ panel: null, setup: true });
  plugin.register(ctx);
  await tick();
  const tree = paneTree(ctx);
  assert.ok(find(tree, (n) => n.props && n.props.children === "Choose a case folder").length, "the setup message shows");
  assert.equal(closeButton(tree).length, 1, "and the pane still has its × button");
});

test("× closes the pane and keeps the plugin's other parts; the choice is saved", async () => {
  const plugin = await load();
  const ctx = fakeContext({ panel: PANEL });
  plugin.register(ctx);
  await tick();
  const [x] = closeButton(paneTree(ctx));
  assert.ok(x, "the loaded pane has a × button");
  x.props.onClick();
  assert.equal(ctx.live.has("case"), false, "the pane is unregistered");
  assert.equal(ctx.store.paneOpen, false, "the closed state is saved");
  for (const id of ["case-toggle", "toggle-pane", "toggle-pane-key", "passed"]) assert.ok(ctx.live.has(id), `${id} stays registered`);
  assert.equal(ctx.live.get("case-toggle").data.active, false, "the title-bar button shows the pane is closed");
});

test("the ⌘K command, the title-bar button and the shortcut each bring the pane back", async () => {
  const plugin = await load();
  const ctx = fakeContext({ panel: PANEL });
  plugin.register(ctx);
  const reopeners = [
    () => ctx.live.get("toggle-pane").data.run(),
    () => ctx.live.get("case-toggle").data.onSelect(),
    () => ctx.live.get("toggle-pane-key").data.run()
  ];
  for (const reopen of reopeners) {
    ctx.live.get("toggle-pane").data.run(); // close
    assert.equal(ctx.live.has("case"), false);
    reopen();
    assert.ok(ctx.live.has("case"), "the pane is registered again");
    assert.equal(ctx.store.paneOpen, true);
    assert.equal(ctx.live.get("case-toggle").data.active, true);
  }
});

test("a pane closed last time stays closed at the next start", async () => {
  const plugin = await load();
  const ctx = fakeContext({ saved: { paneOpen: false } });
  plugin.register(ctx);
  assert.equal(ctx.live.has("case"), false);
  assert.ok(ctx.live.has("case-toggle"), "the title-bar button is there to open it");
  assert.equal(ctx.live.get("case-toggle").data.active, false);
});

test("the status-bar chip opens a closed pane", async () => {
  const plugin = await load();
  const ctx = fakeContext({ panel: PANEL, saved: { paneOpen: false } });
  plugin.register(ctx);
  await tick();
  const chip = render(ctx.live.get("passed").render());
  assert.equal(chip.type, "button");
  assert.match(chip.props.children, /1 passed/);
  chip.props.onClick();
  assert.ok(ctx.live.has("case"));
});

test("an older Hermes without plugin storage, palette, keybinds or title bar still opens and closes the pane", async () => {
  const plugin = await load({ PANES_AREA: "panes" });
  const ctx = fakeContext({ storage: false, panel: PANEL });
  plugin.register(ctx);
  assert.ok(ctx.live.has("case"));
  await tick();
  closeButton(paneTree(ctx))[0].props.onClick();
  assert.equal(ctx.live.has("case"), false);
  assert.deepEqual([...ctx.live.keys()], [], "nothing else was registered on a host without those areas");
});
