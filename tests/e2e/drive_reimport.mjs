// Import of an open project in a headless Chromium browser: the Import step opens the usual form pre-filled from
// the project; a settings change asks before replacing a plan that is not accepted (Cancel keeps the form); a
// replacement image with "Edit artwork colors before planning" only prepares the artwork; the old kit then says it
// is from a previous image.  No npm packages: Node >= 22.
//
//   node tests/e2e/drive_reimport.mjs <app url> <browser exe> <project id> <replacement image> <screenshot dir> [rectangular project]
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, browserExe, project, newImage, shotDir, rectProject] = process.argv.slice(2);
mkdirSync(shotDir, { recursive: true });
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
await send("DOM.enable");
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}
async function waitFor(expression, what, ms = 60000) {
  const start = Date.now();
  while (Date.now() - start < ms) { try { if (await evaluate(expression)) return; } catch { /* rendering */ } await sleep(150); }
  throw new Error(`timed out waiting for: ${what}`);
}
const click = (sel) => evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); el.scrollIntoView({ block: "center" }); el.click(); return true; })()`);
const setValue = (id, value) => evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(String(value))};
  el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
const idle = `!document.querySelector('[data-testid="job-banner"]')`;
const shot = async (name) => { await sleep(300); const { data } = await send("Page.captureScreenshot", { format: "png" }); writeFileSync(join(shotDir, `${name}.png`), Buffer.from(data, "base64")); };
const state = () => evaluate(`fetch("/api/projects/${encodeURIComponent(project)}").then((r) => r.json())`);

const pickFile = async (file) => {
  const doc = await send("DOM.getDocument", { depth: -1 });
  const { nodeId } = await send("DOM.querySelector", { nodeId: doc.root.nodeId, selector: "#file-input" });
  await send("DOM.setFileInputFiles", { nodeId, files: [file] });
};
const applyButton = () => evaluate(`(() => { const b = document.querySelector('[data-testid="reimport-apply"]'); return { label: b.textContent.trim(), disabled: b.disabled }; })()`);
const openFresh = async (hash) => { await evaluate(`location.hash = ${JSON.stringify(hash)}; true`); await send("Page.reload"); await sleep(500); };
const noHorizontalScroll = () => evaluate("document.documentElement.scrollWidth <= window.innerWidth");

try {
  // New project: the larger upload area stays (no image yet, then one chosen).
  await send("Page.navigate", { url: `${url}#/` });
  await waitFor(`!!document.querySelector('[data-action="create"]')`, "new project form");
  await shot("n1_new_project");
  await pickFile(newImage);
  await waitFor(`document.getElementById("upload-preview")?.naturalWidth > 0`, "new project preview");
  results.new_project = await evaluate(`({ big_zone: !!document.querySelector(".dropzone"), compact: !!document.querySelector('[data-compact]'),
    create_enabled: !document.querySelector('[data-action="create"]').disabled, name_field: !!document.getElementById("f-name"),
    band: document.querySelector('[data-testid="import-band"]').textContent })`);
  await shot("n2_new_project_image");
  await openFresh(`#/${encodeURIComponent(project)}/review`);  // a fresh page: drops the chosen file of the new-project form
  await waitFor(`!!document.querySelector('[data-step="import"]') && !!document.querySelector('[data-step="review"]')`, "stepper");
  // The Import step opens the usual form, pre-filled from the project (no new screen); nothing changed yet.
  results.import_step_is_button = await evaluate(`document.querySelector('[data-step="import"]').tagName`);
  await click('[data-step="import"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-form"]')`, "import form");
  results.prefill = await evaluate(`({ hash: location.hash, outer: document.getElementById("f-outer").value, scale: document.getElementById("f-scale").value,
    thick: document.getElementById("f-thick").value, colors: document.getElementById("f-colors").value, material: document.getElementById("f-material").value,
    cutout: document.getElementById("f-cutout").value, height: !!document.getElementById("f-height"), name_field: !!document.getElementById("f-name"),
    current_image: !!document.querySelector(".import-current"), big_zone: !!document.querySelector(".dropzone"),
    replace: document.querySelector('[data-testid="reimport-replace"]').textContent.trim(),
    advanced_open: document.querySelector('[data-testid="import-advanced"]').open,
    form_width: Math.round(document.querySelector('[data-testid="reimport-form"]').getBoundingClientRect().width) })`);
  results.button_unchanged = await applyButton();
  await shot("i1_import_form");
  // Cancel: back to the step it was opened from, nothing applied.
  const before = await state();
  await click('[data-testid="reimport-back"]');
  await waitFor(`!document.querySelector('[data-testid="reimport-form"]')`, "back to the project");
  const after = await state();
  results.back = { hash: await evaluate("location.hash"), same_plan: JSON.stringify(after.proposal) === JSON.stringify(before.proposal),
    same_source: after.record.source.sha256 === before.record.source.sha256, kits: after.kits.length, new_job: (after.job?.id ?? null) !== (before.job?.id ?? null) };
  // Settings only: thickness.  The action follows the change (and back); the plan is not accepted, so applying asks
  // first; Cancel in the confirmation keeps the form.
  await click('[data-step="import"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-form"]')`, "import form again");
  await click('[data-testid="import-advanced"] > summary');
  await setValue("f-thick", "2");
  results.button_changed = await applyButton();
  await setValue("f-thick", "1.60");
  results.button_same_value = await applyButton();
  await setValue("f-thick", "2");
  await click('[data-testid="reimport-apply"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-confirm"]')`, "confirmation");
  results.confirm_text = await evaluate(`document.querySelector('[data-testid="reimport-confirm"]').innerText`);
  await shot("i2_confirm");
  await click('[data-testid="reimport-confirm-cancel"]');
  await waitFor(`!document.querySelector('[data-testid="reimport-confirm"]')`, "cancelled");
  results.after_cancel = { thick: await evaluate(`document.getElementById("f-thick").value`), hash: await evaluate("location.hash"),
    thickness: (await state()).import_settings.thickness_mm };
  await click('[data-testid="reimport-apply"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-confirm"]')`, "confirmation again");
  await click('[data-testid="reimport-confirm-apply"]');
  await waitFor(`!!document.querySelector('[data-testid="job-banner"]')`, "re-import job", 30000);
  await waitFor(`${idle} && location.hash.endsWith("/proposal")`, "planned again", 600000);
  const s1 = await state();
  results.after_settings = { thickness: s1.import_settings.thickness_mm, status: s1.proposal.status, kits: s1.kits.length, stale: s1.kits[0]?.stale };
  // Replacement image: shown beside the current one; "Keep current image" reverts; then artwork first (no planning).
  await click('[data-step="import"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-form"]')`, "import form after planning");
  results.prefill_after = await evaluate(`document.getElementById("f-thick").value`);
  await pickFile(newImage);
  await waitFor(`!!document.querySelector('[data-testid="reimport-keep-image"]') && document.getElementById("upload-preview")?.naturalWidth > 0`, "new image chosen");
  results.replaced = await evaluate(`({ text: document.querySelector('[data-testid="import-dropzone"]').innerText, thumbs: document.querySelectorAll(".import-thumb").length })`);
  results.button_replaced = await applyButton();
  await shot("i3_image_replaced");
  await click('[data-testid="reimport-keep-image"]');
  await waitFor(`!document.querySelector('[data-testid="reimport-keep-image"]')`, "kept the current image");
  results.reverted = { current: await evaluate(`!!document.querySelector(".import-current")`), button: await applyButton() };
  await pickFile(newImage);
  await waitFor(`!!document.querySelector('[data-testid="reimport-keep-image"]')`, "new image chosen again");
  await click('[data-testid="plan-later"]');
  results.button_plan_later = (await applyButton()).label;
  await click('[data-testid="reimport-apply"]');
  await waitFor(`!!document.querySelector('[data-testid="reimport-confirm"]')`, "confirmation for the image");
  results.confirm_image = await evaluate(`document.querySelector('[data-testid="reimport-confirm"]').innerText`);
  await shot("i4_confirm_image");
  await click('[data-testid="reimport-confirm-apply"]');
  await waitFor(`!!document.querySelector('[data-testid="job-banner"]')`, "image job", 30000);
  await waitFor(`${idle} && location.hash.endsWith("/proposal")`, "artwork prepared", 600000);
  const s2 = await state();
  results.after_image = { status: s2.proposal.status, candidates: s2.proposal.candidates.length, source: s2.record.source.original_name,
    previous_image: s2.kits[0]?.previous_image };
  // Rectangular project: width and height; a change, then Cancel leaves the project as it was.  Then a phone width.
  if (rectProject) {
    const rectState = () => evaluate(`fetch("/api/projects/${encodeURIComponent(rectProject)}").then((r) => r.json())`);
    await openFresh(`#/${encodeURIComponent(rectProject)}/proposal`);
    await waitFor(`!!document.querySelector('[data-step="import"]')`, "rectangular project");
    await click('[data-step="import"]');
    await waitFor(`!!document.getElementById("f-height")`, "width and height");
    await waitFor(`document.querySelector('[data-testid="import-band"]').dataset.measured === "225|1|180"`, "rectangular band measured");
    results.rect = await evaluate(`({ width: document.getElementById("f-outer").value, height: document.getElementById("f-height").value,
      band: document.querySelector('[data-testid="import-band"]').textContent })`);
    await shot("i5_rectangular");
    await setValue("f-height", "200");
    results.rect_button = await applyButton();
    await click('[data-testid="reimport-back"]');
    await waitFor(`!document.querySelector('[data-testid="reimport-form"]')`, "back from the rectangular form");
    results.rect_after = { hash: await evaluate("location.hash"), settings: (await rectState()).import_settings };
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await click('[data-step="import"]');
    await waitFor(`!!document.getElementById("f-height")`, "phone width form");
    results.rect_reopened = await evaluate(`document.getElementById("f-height").value`);
    results.phone_no_hscroll = await noHorizontalScroll();
    await shot("i6_phone");
    await send("Emulation.clearDeviceMetricsOverride");
  }
  // Plan the prepared artwork and review it (as the user would), then the old kit is shown on Export.
  const job = (path, body = {}) => evaluate(`(async () => {
    const r = await fetch(${JSON.stringify(`/api/projects/${encodeURIComponent(project)}/`)} + ${JSON.stringify(path)}, { method: "POST", headers: { "Content-Type": "application/json" }, body: ${JSON.stringify(JSON.stringify(body))} });
    const { job } = await r.json();
    for (;;) { const j = await (await fetch("/api/jobs/" + job.id)).json(); if (["done", "failed", "cancelled"].includes(j.status)) return j.status; await new Promise((ok) => setTimeout(ok, 300)); }
  })()`);
  results.replan = await job("artwork/replan");
  results.review = await job("review", { candidate: (await state()).proposal.selected });
  await openFresh(`#/${encodeURIComponent(project)}/kit`);  // the plan and review were made through the API: load the project state again
  await waitFor(`!!document.querySelector('[data-step="kit"]') && !document.querySelector('[data-step="kit"]').disabled`, "Export step");
  await click('[data-step="kit"]');
  await waitFor(`!!document.querySelector('[data-testid="kit-title"]')`, "kit screen");
  results.kit_title = await evaluate(`document.querySelector('[data-testid="kit-title"]').textContent`);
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
