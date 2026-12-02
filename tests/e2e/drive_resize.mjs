// Drives the Artwork editor's region resize (Move tool handles) in a headless Chromium browser through the
// DevTools protocol: real pointer drags on the handles, typed percentages, Cancel / Esc, Apply, Undo / Redo, Save,
// free proportions and the fill choice for a region surrounded by several colors.  The preview drawn on the
// overlay is compared pixel by pixel with the server's result.  No npm packages: Node >= 22.
//
//   node tests/e2e/drive_resize.mjs <app url> <browser exe> <image> <screenshot dir>
//
// The image is the sailboat fixture (512 px target at scale 1): the sun is at row 90, column 420 (sky around it);
// the hull is at row 352, column 230 (sea, sky and the mast around it).  Prints one JSON line.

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
// Screen point of an artwork pixel centre, through the image's on-screen rectangle (any zoom/pan).
async function artPoint([row, col], scroll = true) {
  if (scroll) {
    await evaluate(`document.querySelector("#art-viewport").scrollIntoView({block: "center"})`);
    await sleep(150);
  }
  const r = await evaluate(`(() => { const i = document.querySelector("#art-image"); const b = i.getBoundingClientRect(); return {x: b.left, y: b.top, w: b.width, h: b.height, nw: i.naturalWidth, nh: i.naturalHeight}; })()`);
  return { x: r.x + ((col + 0.5) / r.nw) * r.w, y: r.y + ((row + 0.5) / r.nh) * r.h };
}
async function viewportRect() {
  return evaluate(`(() => { const b = (document.querySelector("#edit-viewport") || document.querySelector("#art-viewport")).getBoundingClientRect(); return {x: b.left, y: b.top, w: b.width, h: b.height}; })()`);
}
const MODIFIERS = { shift: 8, ctrl: 2 };
async function mouse(type, p, buttons = 1, button = "left", modifiers = 0) {
  await send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: type === "mouseMoved" && !buttons ? "none" : button, buttons, modifiers, clickCount: type === "mouseMoved" ? 0 : 1 });
}
async function artClick(px, modifiers = 0) {
  const p = await artPoint(px);
  await mouse("mouseMoved", p, 0, "left", modifiers);
  await mouse("mousePressed", p, 1, "left", modifiers);
  await mouse("mouseReleased", p, 0, "left", modifiers);
}
// Drag between two screen points with a button (left with Space held, or middle).
async function screenDrag(a, b, button = "left") {
  const mask = button === "middle" ? 4 : 1;
  await mouse("mouseMoved", a, 0);
  await mouse("mousePressed", a, mask, button);
  for (let i = 1; i <= 5; i++) await mouse("mouseMoved", { x: a.x + ((b.x - a.x) * i) / 5, y: a.y + ((b.y - a.y) * i) / 5 }, mask, button);
  await mouse("mouseReleased", b, 0, button);
}
async function key(type, code, keyName, vk) {
  await send("Input.dispatchKeyEvent", { type, code, key: keyName, windowsVirtualKeyCode: vk });
}
const stageTransform = () => evaluate(`document.querySelector("#art-stage").style.transform`);
const zoomLabel = () => text('[data-testid="art-zoom-label"]');
const selectionCount = () => evaluate(`document.querySelector('[data-testid="art-selection-count"]')?.innerText ?? ""`);
async function artDrag(from, to) {
  const a = await artPoint(from);
  const b = await artPoint(to);
  await mouse("mouseMoved", a, 0);
  await mouse("mousePressed", a);
  for (let i = 1; i <= 5; i++) await mouse("mouseMoved", { x: a.x + ((b.x - a.x) * i) / 5, y: a.y + ((b.y - a.y) * i) / 5 });
  await mouse("mouseReleased", b, 0);
}
function step(name, detail = {}) {
  results.steps.push({ name, ...detail });
  console.error(`[e2e] ${name} ${JSON.stringify(detail)}`);
}
const SUN = [90, 420];
const HULL = [352, 230];
const overlayBox = () => evaluate(`document.querySelector("#art-overlay").dataset.regionBox.split(",").map(Number)`);
const scaleSize = () => evaluate(`document.querySelector("#art-overlay").dataset.scaleSize`);
const unsavedCount = () => evaluate(`(document.querySelector('[data-testid="art-unsaved"]')?.innerText || "").match(/^(\\d+) unsaved/)?.[1] ?? "0"`);
const artState = () => evaluate(`fetch("/api/projects/" + location.hash.split("/")[1]).then((r) => r.json()).then((s) => s.artwork)`);
// The artwork pixels of the image shown (#art-image), as packed RGB numbers per [row, col].
const imagePixels = () => evaluate(`(() => { const i = document.querySelector("#art-image"); const c = document.createElement("canvas");
  c.width = i.naturalWidth; c.height = i.naturalHeight; const x = c.getContext("2d"); x.drawImage(i, 0, 0);
  const d = x.getImageData(0, 0, c.width, c.height).data; const out = new Array(c.width * c.height);
  for (let k = 0; k < out.length; k++) out[k] = (d[4 * k] << 16) | (d[4 * k + 1] << 8) | d[4 * k + 2];
  return { w: c.width, h: c.height, px: out }; })()`);
// The overlay's color at the screen centre of each artwork pixel of a box (alpha 255 only: the drawn preview).
const overlaySamples = (box) => evaluate(`(() => { const cv = document.querySelector("#art-overlay"); const i = document.querySelector("#art-image");
  const r = i.getBoundingClientRect(), c = cv.getBoundingClientRect(), dpr = cv.width / c.width;
  const d = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height).data; const out = {};
  const vp = document.querySelector("#art-viewport").getBoundingClientRect();
  const [r0, c0, r1, c1] = ${JSON.stringify(box)};
  for (let y = r0; y < r1; y++) for (let x = c0; x < c1; x++) {
    const sx = Math.floor((r.left - c.left + ((x + 0.5) / i.naturalWidth) * r.width) * dpr), sy = Math.floor((r.top - c.top + ((y + 0.5) / i.naturalHeight) * r.height) * dpr);
    const px = sx / dpr + c.left, py = sy / dpr + c.top;
    if (px < vp.left + 2 || py < vp.top + 2 || px > vp.right - 2 || py > vp.bottom - 2 || sx < 0 || sy < 0 || sx >= cv.width || sy >= cv.height) continue;
    const k = 4 * (sy * cv.width + sx);
    out[y + "," + x] = d[k + 3] === 255 ? (d[k] << 16) | (d[k + 1] << 8) | d[k + 2] : null;
  }
  return out; })()`);
async function cornerDrag(box, corner, by) {  // drag a corner handle of the box by [rows, cols] artwork pixels
  const at = [corner[0] ? box[2] - 0.5 : box[0] - 0.5, corner[1] ? box[3] - 0.5 : box[1] - 0.5];
  const a = await artPoint(at);
  const b = await artPoint([at[0] + by[0], at[1] + by[1]], false);
  await mouse("mouseMoved", a, 0);
  await mouse("mousePressed", a);
  for (let i = 1; i <= 6; i++) await mouse("mouseMoved", { x: a.x + ((b.x - a.x) * i) / 6, y: a.y + ((b.y - a.y) * i) / 6 });
  await mouse("mouseReleased", b, 0);
}
const setField = (id, value) => evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(String(value))};
  el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);

try {
  // 1. Import without planning (artwork only), then the Move tool on the sun.
  await send("Page.navigate", { url });
  await waitFor(`document.querySelector("#dropzone")`, "import view");
  const doc = await send("DOM.getDocument", { depth: -1 });
  const { nodeId } = await send("DOM.querySelector", { nodeId: doc.root.nodeId, selector: "#file-input" });
  await send("DOM.setFileInputFiles", { nodeId, files: [resolve(imagePath)] });
  await waitFor(`document.querySelector("#upload-preview")`, "upload preview");
  await evaluate(`(() => { const el = document.querySelector("#f-scale"); el.value = "1"; el.dispatchEvent(new Event("change", {bubbles: true})); })()`);
  await clickSel('[data-testid="plan-later"]');
  await clickSel('[data-action="create"]');
  await waitFor(`${bodyHas("Artwork prepared")} && ${idle} && document.querySelector('[data-testid="artwork-panel"]')`, "artwork prepared", 120000);
  await waitFor(`document.querySelector("#art-image")?.naturalWidth > 0`, "artwork image");
  await clickSel('[data-testid="art-mode-move"]');
  await artClick(SUN);
  await waitFor(`document.querySelector('[data-testid="art-scale"]') && document.querySelector("#art-overlay").dataset.regionBox`, "sun selected");
  const box0 = await overlayBox();
  results.selected = { box: box0, scale_row: await text('[data-testid="art-scale"]'), pct: await evaluate(`document.getElementById("art-scale-pct").value`) };
  await shot("r0_selected_handles");
  step("sun selected with handles", results.selected);

  // 2. Drag the bottom-right handle outward: a pending resize, previewed; the artwork is not changed.
  const before = await imagePixels();
  await cornerDrag(box0, [1, 1], [10, 10]);
  await waitFor(`document.querySelector('[data-testid="art-scale-card"]')`, "resize card");
  const pending = { size: await scaleSize(), box: await overlayBox(), card: await text('[data-testid="art-scale-card"]'),
                    unsaved: await unsavedCount(), apply_enabled: await evaluate(`!document.querySelector('[data-testid="art-scale-apply"]').disabled`) };
  results.drag = pending;
  await shot("r1_resize_preview");
  step("handle drag previews", pending);

  // 3. Cancel: nothing changed, the handles are back on the region's own box.
  await clickSel('[data-testid="art-scale-cancel"]');
  await waitFor(`!document.querySelector('[data-testid="art-scale-card"]')`, "cancelled");
  results.cancel = { box: await overlayBox(), unsaved: await unsavedCount(), same: JSON.stringify((await imagePixels()).px) === JSON.stringify(before.px) };

  // 4. Esc during a handle drag cancels it as well.
  const a = await artPoint([box0[2] - 0.5, box0[3] - 0.5]);
  const b = await artPoint([box0[2] + 8, box0[3] + 8], false);
  await mouse("mouseMoved", a, 0);
  await mouse("mousePressed", a);
  await mouse("mouseMoved", b);
  await key("keyDown", "Escape", "Escape", 27);
  await key("keyUp", "Escape", "Escape", 27);
  await mouse("mouseReleased", b, 0);
  await sleep(300);
  results.esc = { card: await count('[data-testid="art-scale-card"]'), size: await scaleSize(), unsaved: await unsavedCount() };

  // 5. 150 % typed: the preview shows exactly the pixels Apply makes (compared pixel by pixel).
  await setField("art-scale-pct", 150);
  await waitFor(`document.querySelector('[data-testid="art-scale-card"]')`, "typed resize");
  await sleep(200);
  const box150 = await overlayBox();
  // Zoom in (wheel toward the sun) so every artwork pixel is several screen pixels: the overlay is then sampled
  // exactly at artwork pixel centres (at about 1.3 screen px per pixel, edge pixels alias).
  const centre = await artPoint([Math.round((box150[0] + box150[2]) / 2), Math.round((box150[1] + box150[3]) / 2)]);
  for (let i = 0; i < 3; i++) {
    await send("Input.dispatchMouseEvent", { type: "mouseWheel", x: centre.x, y: centre.y, deltaX: 0, deltaY: -120 });
    await sleep(150);
  }
  await sleep(300);
  const union = [Math.min(box0[0], box150[0]), Math.min(box0[1], box150[1]), Math.max(box0[2], box150[2]), Math.max(box0[3], box150[3])];
  // the preview without the box outline and handles: sampled at pixel centres away from the box edges
  const samples = await overlaySamples(union);
  results.typed = { size: await scaleSize(), box: box150, card: await text('[data-testid="art-scale-card"]') };
  await shot("r2_typed_150_zoomed");
  await clickSel('[data-testid="art-zoom-fit"]');
  await sleep(300);
  await shot("r2_typed_150");
  await clickSel('[data-testid="art-scale-apply"]');
  await waitFor(`document.querySelector('[data-testid="art-unsaved"]')?.innerText.startsWith("1 unsaved")`, "resize applied");
  await waitFor(`document.querySelector("#art-image").src.includes("/artwork/session/current.png") && document.querySelector("#art-image").complete`, "result shown");
  await sleep(300);
  const after = await imagePixels();
  let compared = 0, mismatched = 0, unchangedOutside = 0;
  const mismatches = [];
  const edge = (y, x) => [box150[0], box150[2] - 1].includes(y) || [box150[1], box150[3] - 1].includes(x)
    || [box150[0] - 1, box150[2]].includes(y) || [box150[1] - 1, box150[3]].includes(x);
  for (let y = union[0]; y < union[2]; y++) {
    for (let x = union[1]; x < union[3]; x++) {
      if (edge(y, x) || Math.min(...[[box150[0], box150[1]], [box150[0], box150[3]], [box150[2], box150[1]], [box150[2], box150[3]]]
        .map(([cy, cx]) => Math.max(Math.abs(cy - y), Math.abs(cx - x)))) < 6) continue;  // under the outline / handles
      const k = y * after.w + x;
      if (!(y + "," + x in samples)) continue;  // not visible at this zoom
      const want = samples[y + "," + x] ?? before.px[k];
      compared++;
      if (after.px[k] !== want) { mismatched++; if (mismatches.length < 12) mismatches.push([y, x, want.toString(16), after.px[k].toString(16), samples[y + "," + x] === null ? "none" : "drawn"]); }
      if (samples[y + "," + x] === null && after.px[k] === before.px[k]) unchangedOutside++;
    }
  }
  const outsideSame = after.px.every((v, k) => { const y = Math.floor(k / after.w), x = k % after.w;
    return (y >= union[0] && y < union[2] && x >= union[1] && x < union[3]) || v === before.px[k]; });
  const colorsBefore = new Set(before.px), newColors = [...new Set(after.px)].filter((c) => !colorsBefore.has(c));
  results.applied = { compared, mismatched, mismatches, display_ratio: await evaluate(`(() => { const i = document.querySelector("#art-image"); return i.getBoundingClientRect().width / i.naturalWidth; })()`), outside_unchanged: outsideSame, new_colors: newColors.length,
                      last: await text('[data-testid="art-last"]'), history: await text('[data-testid="art-history"]'),
                      reselected_box: await overlayBox(), unsaved: await unsavedCount() };
  await shot("r3_applied");
  step("applied 150 %", results.applied);

  // 6. Undo / Redo (the session's history), then Save: one saved edit that replays exactly.
  await clickSel('[data-testid="art-session-undo"]');
  await waitFor(`!(document.querySelector('[data-testid="art-unsaved"]')?.innerText || "").includes("unsaved change")`, "undone");
  await waitFor(`document.querySelector("#art-image").complete`, "undone image");
  await sleep(300);
  results.undo = { same_as_before: JSON.stringify((await imagePixels()).px) === JSON.stringify(before.px) };
  await clickSel('[data-testid="art-session-redo"]');
  await waitFor(`document.querySelector('[data-testid="art-unsaved"]')?.innerText.startsWith("1 unsaved")`, "redone");
  await waitFor(`document.querySelector("#art-image").complete`, "redone image");
  await sleep(300);
  results.redo = { same_as_applied: JSON.stringify((await imagePixels()).px) === JSON.stringify(after.px) };
  await clickSel('[data-testid="art-save"]');
  await waitFor(`document.querySelector('[data-testid="art-unsaved"]')?.innerText === "All changes saved"`, "saved");
  const saved = await artState();
  results.saved = { edits: saved.edits.length, op: saved.edits.at(-1)?.op };

  // 7. Free proportions and a region surrounded by several colors: the fill must be chosen first.
  await artClick(HULL);
  await waitFor(`document.querySelector('[data-testid="art-scale"]') && document.querySelector("#art-overlay").dataset.moveRegion === "${HULL.join(",")}"`, "hull selected");
  await clickSel('[data-testid="art-scale-lock"]');
  await waitFor(`document.getElementById("art-scale-w")`, "free proportions");
  await setField("art-scale-w", 80);
  await waitFor(`document.querySelector('[data-testid="art-scale-card"]')`, "free resize card");
  await setField("art-scale-h", 60);
  await sleep(200);
  const hullBox = await evaluate(`document.querySelector("#art-overlay").dataset.regionBox`);
  results.free = { size: await scaleSize(), box: hullBox, card: await text('[data-testid="art-scale-card"]'),
                   needs_fill: await count('[data-testid="art-scale-fill-needed"]'),
                   apply_enabled: await evaluate(`!document.querySelector('[data-testid="art-scale-apply"]').disabled`) };
  await shot("r4_choose_fill");
  await clickSel('[data-testid="art-scale-fill"]');
  await waitFor(`!document.querySelector('[data-testid="art-scale-fill-needed"]')`, "fill chosen");
  results.free.apply_after_fill = await evaluate(`!document.querySelector('[data-testid="art-scale-apply"]').disabled`);
  await shot("r5_fill_chosen");
  await clickSel('[data-testid="art-scale-cancel"]');
  await waitFor(`!document.querySelector('[data-testid="art-scale-card"]')`, "free resize cancelled");
  results.free.unsaved_after_cancel = await unsavedCount();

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
