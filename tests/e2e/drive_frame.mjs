// Display frame (D-V3-059) in a headless Chromium browser: turn the frame on in the Print kit tab, edit settings
// (the size follows), preview the 3D assembly (cut-away, slide the layers out), and build a kit with the frame.
// No npm packages: Node >= 22.
//
//   node tests/e2e/drive_frame.mjs <app url> <browser exe> <project> <screenshot dir>
//
// The project (reviewed, no kit) is prepared by tests/test_display_frame.py.  Prints one JSON line.
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, browserExe, project, shotDir] = process.argv.slice(2);
const results = { console_errors: [] };
mkdirSync(shotDir, { recursive: true });
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const profile = mkdtempSync(join(tmpdir(), "lf-e2e-"));
const browser = spawn(browserExe, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--disable-sync", "--no-default-browser-check", "--disable-extensions", "--window-size=1280,1000", "--enable-unsafe-swiftshader",
  "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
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
async function waitFor(expression, what, ms = 120000) {
  const start = Date.now();
  while (Date.now() - start < ms) { try { if (await evaluate(expression)) return; } catch { /* rendering */ } await sleep(100); }
  throw new Error(`timed out waiting for: ${what}`);
}
async function shot(name, selector) {
  const params = { format: "png" };
  if (selector) {
    const box = await evaluate(`(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return { x: r.x + scrollX, y: r.y + scrollY, width: r.width, height: r.height }; })()`);
    params.clip = { ...box, scale: 1 };
    params.captureBeyondViewport = true;
  }
  const { data } = await send("Page.captureScreenshot", params);
  writeFileSync(join(shotDir, `${name}.png`), Buffer.from(data, "base64"));
}
const setField = (key, value) => evaluate(`(() => { const el = document.querySelector('[data-frame="${key}"]');
  if (el.type === "checkbox") el.checked = ${JSON.stringify(Boolean(value))}; else el.value = ${JSON.stringify(String(value))};
  el.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
const planText = () => evaluate(`document.querySelector('[data-testid="frame-plan"]')?.innerText || ""`);

try {
  await send("Page.navigate", { url: `${url}#/${encodeURIComponent(project)}/kit` });
  await waitFor(`!!document.querySelector('[data-testid="frame-on"]')`, "frame option in the kit form");
  await evaluate(`document.querySelector('[data-testid="frame-on"]').click(); true`);
  await waitFor(`/fits/.test(document.querySelector('[data-testid="frame-plan"]')?.innerText || "")`, "frame plan");
  results.plan_default = await planText();
  // This project's sizes, as the page shows them (no project size is assumed here).
  const planData = (attr) => evaluate(`JSON.parse(document.querySelector('[data-testid="frame-plan"]').dataset.${attr})`);
  results.frame_default = await planData("frameMm");
  results.window_default = await planData("windowMm");
  results.bezel_default = await planData("bezelMm");
  results.border_placeholder = await evaluate(`document.querySelector('[data-frame="border_mm"]').placeholder`);
  // The default view: the frame and name checkboxes and the preview button; every technical setting is in the
  // folded Advanced settings (a closed <details> renders nothing of its body).
  results.default_view = await evaluate(`(() => { const box = document.querySelector('[data-testid="frame-option"]');
    const adv = box.querySelector('[data-testid="frame-advanced"]');
    const visible = [...box.querySelectorAll("input, select")].filter((el) => el.checkVisibility() && !el.closest('[data-testid="frame-result-preview"]'));
    return { advanced_open: adv.open, overrides: box.querySelector('[data-testid="frame-overrides"]').textContent,
      visible: visible.map((el) => el.id || el.dataset.frame || el.type), name_input: !!box.querySelector('[data-testid="frame-text"]'),
      preview_label: box.querySelector('[data-testid="frame-preview"]').textContent.trim(),
      preview_enabled: !box.querySelector('[data-testid="frame-preview"]').disabled }; })()`);
  await shot("f1_frame_on", '[data-testid="frame-option"]');
  // The size follows the settings: a border 2 mm wider than the automatic one makes the frame 4 mm wider.
  await setField("border_mm", results.bezel_default[0] + 2);
  await waitFor(`JSON.parse(document.querySelector('[data-testid="frame-plan"]')?.dataset.frameMm || "[0]")[0] > ${results.frame_default[0] + 3.9}`, "plan after border change");
  results.plan_border = await planText();
  results.frame_border = await planData("frameMm");
  results.bezel_border = await planData("bezelMm");
  results.overrides_after_border = await evaluate(`document.querySelector('[data-testid="frame-overrides"]').textContent`);
  await setField("depth_mm", 6);
  await waitFor(`/cavity/.test(document.querySelector('[data-testid="frame-fails"]')?.innerText || "")`, "depth too small reported");
  results.depth_fail = await evaluate(`document.querySelector('[data-testid="frame-fails"]').innerText`);
  // A failure caused by an advanced setting is shown with Advanced settings still folded.
  results.fail_visible_folded = await evaluate(`!document.querySelector('[data-testid="frame-advanced"]').open && document.querySelector('[data-testid="frame-fails"]').getClientRects().length > 0`);
  results.preview_disabled_when_failing = await evaluate(`document.querySelector('[data-testid="frame-preview"]').disabled`);
  await setField("depth_mm", "");
  await setField("border_mm", "");
  await setField("top_cap", true);
  await evaluate(`document.querySelector('[data-testid="frame-name-on"]').click(); true`);
  await waitFor(`!!document.querySelector('[data-testid="frame-text"]')`, "name field shown");
  await setField("text", "Oscar");
  await waitFor(`/fits/.test(document.querySelector('[data-testid="frame-plan"]')?.innerText || "") && !document.querySelector('[data-testid="frame-fails"]')`, "plan with cap and text");
  await waitFor(`!document.querySelector('[data-testid="frame-preview"]').disabled`, "preview enabled");
  // Preview in 3D (a job: the frame CAD and the layers' STL).
  await evaluate(`document.querySelector('[data-testid="frame-preview"]').click(); true`);
  await waitFor(`!!document.querySelector('[data-testid="job-banner"]')`, "preview job", 30000);
  await waitFor(`!document.querySelector('[data-testid="job-banner"]') && !!document.querySelector('[data-testid="frame-result-preview"] canvas.fv-canvas')`, "preview done", 600000);
  await waitFor(`(document.querySelector('[data-fv-status="preview"]')?.textContent ?? "x") === ""`, "3D files loaded", 60000);
  results.preview_text = await evaluate(`document.querySelector('[data-testid="frame-result-preview"] p').innerText`);
  results.webgl = await evaluate(`!!document.querySelector('canvas.fv-canvas').getContext("webgl")`);
  await evaluate(`document.querySelector('[data-testid="frame-result-preview"] canvas').scrollIntoView({ block: "center" }); true`);
  await sleep(300);
  await shot("f2_assembly", '[data-testid="frame-result-preview"] .frame-viewer');
  await evaluate(`(() => { const el = document.querySelector('[data-fv="section"][data-viewer="preview"]'); el.click(); return true; })()`);
  await sleep(200);
  await shot("f3_cut_away", '[data-testid="frame-result-preview"] .frame-viewer');
  await evaluate(`(() => { const el = document.querySelector('[data-fv="lift"][data-viewer="preview"]'); el.value = "55"; el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await sleep(200);
  await shot("f4_slide_out", '[data-testid="frame-result-preview"] .frame-viewer');
  // Turn the view (drag) and zoom (wheel) without errors.
  await evaluate(`(() => { const c = document.querySelector('[data-testid="frame-result-preview"] canvas'); const r = c.getBoundingClientRect();
    const opt = (x) => ({ bubbles: true, clientX: r.x + x, clientY: r.y + 100, pointerId: 1 });
    c.dispatchEvent(new PointerEvent("pointerdown", opt(100))); c.dispatchEvent(new PointerEvent("pointermove", opt(220))); c.dispatchEvent(new PointerEvent("pointerup", opt(220)));
    c.dispatchEvent(new WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: -200 })); return true; })()`);
  await sleep(200);
  await shot("f5_turned", '[data-testid="frame-result-preview"] .frame-viewer');
  // Build the kit with the frame.
  await evaluate(`document.querySelector('[data-action="build-kit"]').click(); true`);
  await waitFor(`!!document.querySelector('[data-testid="job-banner"]')`, "kit job", 30000);
  await waitFor(`!document.querySelector('[data-testid="job-banner"]') && !!document.querySelector('[data-testid="kit-section-frame"]')`, "kit with frame", 900000);
  results.kit_frame_summary = await evaluate(`document.querySelector('[data-testid="kit-section-frame"] summary').innerText`);
  // The frame's files are listed with the layers (Layers & files), not repeated in the Display frame section.
  results.kit_frame_files = await evaluate(`[...document.querySelectorAll('[data-testid="kit-frame-file"]')].map((r) => r.textContent.replace(/\s+/g, " ").trim())`);
  results.kit_frame_section_links = await evaluate(`document.querySelectorAll('[data-testid="kit-section-frame"] a[download]').length`);
  await evaluate(`document.querySelector('[data-testid="kit-section-frame"] summary').click(); true`);
  await waitFor(`(document.querySelector('[data-testid="kit-section-frame"] [data-fv-status]')?.textContent ?? "x") === ""`, "kit 3D files loaded", 60000);
  await evaluate(`document.querySelector('[data-testid="kit-section-frame"]').scrollIntoView(); true`);
  await sleep(300);
  await shot("f6_kit_frame", '[data-testid="kit-section-frame"]');
  results.ok = true;
} catch (err) {
  results.ok = false;
  results.error = String(err?.stack || err);
  try { await shot("zz_failure"); } catch { /* gone */ }
} finally {
  try { browser.kill(); } catch { /* gone */ }
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* locked */ }
  console.log(JSON.stringify(results));
  process.exit(0);
}
