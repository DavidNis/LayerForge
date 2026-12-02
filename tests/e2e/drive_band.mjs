// Perimeter band texts in a headless Chromium browser: the import note follows the typed sheet size and grid
// scale (generic for an unusable size), and the Layer settings rim tooltip / width limit show the reviewed
// project's band and follow the rim setting.  No npm packages: Node >= 22.
//
//   node tests/e2e/drive_band.mjs <app url> <browser exe> <project>
//
// The project (reviewed) is prepared by tests/test_band_texts.py.  Prints one JSON line.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, browserExe, project] = process.argv.slice(2);
const results = { console_errors: [] };
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const profile = mkdtempSync(join(tmpdir(), "lf-e2e-"));
const browser = spawn(browserExe, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--disable-sync", "--no-default-browser-check", "--disable-extensions", "--window-size=1280,1000", "about:blank"],
  { stdio: ["ignore", "ignore", "pipe"] });
const wsUrl = await new Promise((ok, fail) => {
  let buf = "";
  const timer = setTimeout(() => fail(new Error("browser did not start")), 30000);
  browser.stderr.on("data", (d) => { buf += d; const m = buf.match(/DevTools listening on (ws:\/\/\S+)/); if (m) { clearTimeout(timer); ok(m[1]); } });
});
const ws = new WebSocket(wsUrl);
await new Promise((ok) => ws.addEventListener("open", ok, { once: true }));
let nextId = 1;
const waiting = new Map();
let session;
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && waiting.has(msg.id)) { const { ok, fail } = waiting.get(msg.id); waiting.delete(msg.id); msg.error ? fail(new Error(JSON.stringify(msg.error))) : ok(msg.result); }
  else if (msg.method === "Page.javascriptDialogOpening") send("Page.handleJavaScriptDialog", { accept: true }).catch(() => {});
  else if (msg.method === "Runtime.exceptionThrown") results.console_errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
});
const send = (method, params = {}, sessionId = session) => new Promise((ok, fail) => {
  const id = nextId++; waiting.set(id, { ok, fail });
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
});
const { targetId } = await send("Target.createTarget", { url: "about:blank" }, null);
session = (await send("Target.attachToTarget", { targetId, flatten: true }, null)).sessionId;
await send("Page.enable");
await send("Runtime.enable");
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}
async function waitFor(expression, what, ms = 60000) {
  const start = Date.now();
  while (Date.now() - start < ms) { try { if (await evaluate(expression)) return; } catch { /* rendering */ } await sleep(100); }
  throw new Error(`timed out waiting for: ${what}`);
}
const note = () => evaluate(`document.querySelector('[data-testid="import-band"]')?.textContent || ""`);
const typeSize = (id, value) => evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(String(value))};
  el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
const noteHas = (re) => waitFor(`${re}.test(document.querySelector('[data-testid="import-band"]')?.textContent || "")`, `import note ${re}`);

try {
  await send("Page.navigate", { url: `${url}#/` });
  await waitFor(`!!document.querySelector('[data-testid="import-band"]')`, "import form");
  await noteHas(/mm border/);
  results.import_default = await note();
  // Import form (UX stage 4): the sheet size is the visible choice; the rest is folded under Advanced settings.
  results.import_form = await evaluate(`(() => ({ size_visible: document.getElementById("f-outer").checkVisibility(),
    scale_visible: document.getElementById("f-scale").checkVisibility(), advanced_open: document.querySelector('[data-testid="import-advanced"]').open,
    label: document.querySelector('[data-action="create"]').textContent.trim() }))()`);
  await typeSize("f-outer", 300);
  await noteHas(/16\.67 mm border/);
  results.import_300 = await note();
  await typeSize("f-outer", 120);
  await noteHas(/6\.67 mm border/);
  results.import_120 = await note();
  await evaluate(`(() => { const el = document.getElementById("f-scale"); el.value = "4"; el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await waitFor(`document.querySelector('[data-testid="import-band"]').dataset.measured === "120|4"`, "scale 4 measured");
  results.import_120_scale4 = await note();
  await typeSize("f-outer", 0);
  await waitFor(`document.querySelector('[data-testid="import-band"]').dataset.measured === "0|4"`, "unusable size answered");
  results.import_invalid = await note();
  await evaluate(`document.getElementById("f-scale").value = "2"; true`);
  await typeSize("f-scale", "2");
  await typeSize("f-outer", 300);
  await noteHas(/16\.67 mm border/);
  await evaluate(`document.getElementById("f-plan-later").click(); true`);  // re-renders the form
  await waitFor(`/prepare artwork/.test(document.querySelector('[data-action="create"]')?.textContent || "")`, "form re-rendered");
  results.outer_after_rerender = await evaluate(`document.getElementById("f-outer").value`);
  await evaluate(`document.getElementById("f-plan-later").click(); true`);  // and back: the same label as at first
  results.label_after_toggle_back = await evaluate(`document.querySelector('[data-action="create"]').textContent.trim()`);
  await noteHas(/16\.67 mm border/);
  results.import_after_rerender = await note();

  await send("Page.navigate", { url: `${url}#/${encodeURIComponent(project)}/review` });
  await waitFor(`!!document.querySelector('[data-testid="rim-tip"] .info-tip')`, "rim tooltip");
  const tip = () => evaluate(`document.querySelector('[data-testid="rim-tip"] .info-tip').dataset.tip`);
  results.rim_tip = await tip();
  results.rim_max = await evaluate(`document.getElementById("p-rim-w").getAttribute("max")`);
  // Turn the rim on at the full band width through the panel; the tooltip then names this layer's rim.
  await evaluate(`(() => { document.getElementById("p-rim").checked = true; const w = document.getElementById("p-rim-w"); w.value = w.getAttribute("max");
    document.querySelector('[data-action="rim"]').click(); return true; })()`);
  await waitFor(`/This layer:/.test(document.querySelector('[data-testid="rim-tip"] .info-tip')?.dataset.tip || "")`, "rim applied", 120000);
  results.rim_tip_after_rim = await tip();
  results.ok = true;
} catch (err) {
  results.ok = false;
  results.error = String(err?.stack || err);
} finally {
  try { browser.kill(); } catch { /* gone */ }
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* locked */ }
  console.log(JSON.stringify(results));
  process.exit(0);
}
