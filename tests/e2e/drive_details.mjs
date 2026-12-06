// Drives the "Details changed by intake" panel of the Plan screen of the real LayerForge app in a headless
// Chromium browser (Edge or Chrome) through the DevTools protocol (D-V3-072): details of near-identical color
// are one group row with one choice for all pieces; the pieces stay listed (collapsed) with their own choices;
// a group choice, one piece's own choice, and the re-run.  No npm packages: Node >= 22.  Same bootstrap as
// drive_cleanup.mjs.
//
//   node tests/e2e/drive_details.mjs <app url> <browser exe> <unused> <screenshot dir> <project>
//
// The project (an original drawing with ribbing missing from the palette, intake only) is prepared through
// the API by tests/test_color_matching.py.  Prints one JSON line.

import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
const [url, browserExe, imagePath, shotDir] = process.argv.slice(2);
const results = { steps: [] };
mkdirSync(shotDir, { recursive: true });

const profile = mkdtempSync(join(tmpdir(), "lf-e2e-"));
const browser = spawn(browserExe, [
  "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--no-default-browser-check", "--disable-extensions", "--window-size=1440,1000", "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });
const wsUrl = await new Promise((ok, fail) => {
  let buf = "";
  const timer = setTimeout(() => fail(new Error("browser did not start: " + buf)), 30000);
  browser.stderr.on("data", (d) => {
    buf += d;
    const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
    if (m) { clearTimeout(timer); ok(m[1]); }
  });
});
const ws = new WebSocket(wsUrl);
await new Promise((ok) => ws.addEventListener("open", ok, { once: true }));
let nextId = 1;
const waiting = new Map();
const consoleErrors = [];
const dialogs = [];
let dialogAccept = true;
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && waiting.has(msg.id)) {
    const { ok, fail } = waiting.get(msg.id);
    waiting.delete(msg.id);
    msg.error ? fail(new Error(JSON.stringify(msg.error))) : ok(msg.result);
  } else if (msg.method === "Page.javascriptDialogOpening") {  // confirm() / beforeunload: recorded, then answered
    dialogs.push({ type: msg.params.type, message: msg.params.message });
    send("Page.handleJavaScriptDialog", { accept: dialogAccept });
  } else if (msg.method === "Runtime.exceptionThrown") {
    consoleErrors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
  } else if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
    consoleErrors.push(msg.params.args.map((a) => a.value ?? a.description).join(" "));
  }
});
let session;
const send = (method, params = {}, sessionId = session) => new Promise((ok, fail) => {
  const id = nextId++;
  waiting.set(id, { ok, fail });
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
});
const { targetId } = await send("Target.createTarget", { url: "about:blank" }, null);
({ sessionId: session } = await send("Target.attachToTarget", { targetId, flatten: true }, null));
await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`evaluate failed: ${expression}: ${r.exceptionDetails.exception?.description}`);
  return r.result.value;
}
async function shot(name) {
  await evaluate("window.scrollTo(0, 0)");
  await sleep(100);
  const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  writeFileSync(join(shotDir, `${name}.png`), Buffer.from(data, "base64"));
}
// One element only (for the user guide), from the page laid out at full height.
async function shotEl(name, selector) {
  const r = await evaluate(`(() => { const b = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return {x: b.left + scrollX, y: b.top + scrollY, w: b.width, h: b.height}; })()`);
  const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { x: Math.max(0, r.x - 4), y: Math.max(0, r.y - 4), width: r.w + 8, height: r.h + 8, scale: 1 } });
  writeFileSync(join(shotDir, `guide_${name}.png`), Buffer.from(data, "base64"));
}
async function waitFor(expression, what, timeoutMs = 60000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await sleep(200);
  }
  await shot(`timeout_${what.replace(/\W+/g, "_")}`);
  throw new Error(`timed out waiting for: ${what}`);
}
const text = (sel) => evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const count = (sel) => evaluate(`document.querySelectorAll(${JSON.stringify(sel)}).length`);
const bodyHas = (s) => `document.body.innerText.includes(${JSON.stringify(s)})`;
const idle = `!document.querySelector('[data-testid="job-banner"]')`;
async function clickSel(selector) {
  const ok = await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el || el.disabled) return false; el.scrollIntoView({block: "center"}); el.click(); return true; })()`);
  if (!ok) throw new Error(`cannot click ${selector}: ${await evaluate(`document.querySelector(${JSON.stringify(selector)})?.outerHTML ?? "not found"`)}`);
}
function step(name, detail = {}) {
  results.steps.push({ name, ...detail });
  console.error(`[e2e] ${name} ${JSON.stringify(detail)}`);
}
const [, , , , project] = process.argv.slice(2);
const P = '[data-testid="intake-details"]';
const groupRow = (g) => `${P} tr[data-testid="intake-detail-group"][data-detail-group="${g}"]`;
const panelState = () => evaluate(`(() => { const p = document.querySelector(${JSON.stringify(P)}); if (!p) return null;
  const groups = [...p.querySelectorAll('tr[data-testid="intake-detail-group"]')].map((r) => ({ id: r.dataset.detailGroup,
    text: r.querySelectorAll("td")[2].innerText.split(String.fromCharCode(10)).join(" / "), mixed: Boolean(r.querySelector("[data-testid=detail-group-mixed]")),
    checked: r.querySelector('input[type=radio]:checked')?.value || "",
    pieces: r.nextElementSibling.querySelectorAll('tr[data-testid="intake-detail"]').length,
    piecesOpen: r.nextElementSibling.querySelector("details").open }));
  const visibleRows = [...p.querySelectorAll('tr[data-testid="intake-detail"]')].filter((r) => r.offsetParent !== null).length;
  return { summary: p.querySelector("summary").innerText.replace(/\s+/g, " ").trim(), groups, visibleRows,
    rerunPrimary: p.querySelector('[data-action="apply-details"]')?.classList.contains("primary") ?? null,
    pieceChoices: Object.fromEntries([...p.querySelectorAll('tr[data-testid="intake-detail"]')].map((r) => [r.dataset.detail, r.querySelector('input[type=radio]:checked')?.value || ""])) }; })()`);

try {
  await send("Page.navigate", { url: `${url}#/${encodeURIComponent(project)}/proposal` });
  await waitFor(`document.querySelector(${JSON.stringify(P)}) && ${idle}`, "plan page", 120000);
  if (!(await evaluate(`document.querySelector(${JSON.stringify(P)}).open`))) await clickSel(`${P} > summary`);
  await sleep(200);
  results.initial = await panelState();
  await shotEl("details_initial", P);
  step("initial", { summary: results.initial.summary, groups: results.initial.groups.length, visibleRows: results.initial.visibleRows });

  const ribbing = [...results.initial.groups].sort((a, b) => b.pieces - a.pieces)[0];  // the largest group
  // one choice for the whole ribbing group
  await clickSel(`${groupRow(ribbing.id)} input[type=radio][value="preserve"]`);
  await sleep(200);
  results.group_preserve = await panelState();
  // open its pieces and override one of them
  await clickSel(`${groupRow(ribbing.id)} + tr summary`);
  await sleep(200);
  const firstPiece = await evaluate(`document.querySelector(${JSON.stringify(groupRow(ribbing.id))}).nextElementSibling.querySelector('tr[data-testid="intake-detail"]').dataset.detail`);
  await clickSel(`${P} tr[data-testid="intake-detail"][data-detail="${firstPiece}"] input[type=radio][value="remove"]`);
  await sleep(200);
  results.one_overridden = await panelState();
  results.overridden_piece = firstPiece;
  await shotEl("details_group_mixed", P);
  step("group choice + one override", { group: results.one_overridden.groups.find((g) => g.id === ribbing.id) });

  await clickSel(`${P} [data-action="apply-details"]`);
  await waitFor(`document.querySelector('[data-testid="job-banner"]')`, "re-run started", 30000).catch(() => {});
  await waitFor(`${idle} && document.querySelector(${JSON.stringify(P)})`, "re-run done", 600000);
  if (!(await evaluate(`document.querySelector(${JSON.stringify(P)}).open`))) await clickSel(`${P} > summary`);
  await sleep(200);
  results.after_rerun = await panelState();
  await shotEl("details_after_rerun", P);
  step("after re-run", { summary: results.after_rerun.summary });
  results.console_errors = consoleErrors;
  results.ok = true;
} catch (error) {
  results.ok = false;
  results.error = String(error.stack || error);
  results.console_errors = consoleErrors;
}
console.log(JSON.stringify(results));
try { ws.close(); } catch {}
browser.kill();
await sleep(500);
try { rmSync(profile, { recursive: true, force: true }); } catch {}
process.exit(results.ok ? 0 : 1);
