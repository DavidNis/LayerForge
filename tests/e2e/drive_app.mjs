// Drives the real LayerForge app UI in a headless Chromium browser (Edge or Chrome)
// through the DevTools protocol: real clicks, a real file upload and real pointer
// drags on the edit canvas.  No npm packages: Node >= 22 (built-in WebSocket).
//
//   node tests/e2e/drive_app.mjs <app url> <browser exe> <image> <screenshot dir>
//
// Prints one JSON line with the observed results; exits 1 on the first failed step.

import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [url, browserExe, imagePath, shotDir] = process.argv.slice(2);
const results = { steps: [] };
mkdirSync(shotDir, { recursive: true });

// ------------------------------------------------------------------ browser + CDP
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
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && waiting.has(msg.id)) {
    const { ok, fail } = waiting.get(msg.id);
    waiting.delete(msg.id);
    msg.error ? fail(new Error(JSON.stringify(msg.error))) : ok(msg.result);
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

// ---------------------------------------------------------------------- helpers
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`evaluate failed: ${expression}: ${r.exceptionDetails.exception?.description}`);
  return r.result.value;
}
async function waitFor(expression, what, timeoutMs = 60000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await sleep(250);
  }
  await shot(`timeout_${what.replace(/\W+/g, "_")}`);
  throw new Error(`timed out waiting for: ${what}`);
}
const text = (sel) => evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const bodyHas = (s) => `document.body.innerText.includes(${JSON.stringify(s)})`;
const idle = `!document.querySelector('[data-testid="job-banner"]')`;
async function clickSel(selector) {
  const ok = await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el || el.disabled) return false; el.scrollIntoView({block: "center"}); el.click(); return true; })()`);
  if (!ok) throw new Error(`cannot click ${selector}`);
}
async function clickText(tag, label) {
  const ok = await evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(tag)})].find((e) => e.innerText.trim().startsWith(${JSON.stringify(label)}) && !e.disabled); if (!el) return false; el.scrollIntoView({block: "center"}); el.click(); return true; })()`);
  if (!ok) throw new Error(`no enabled ${tag} "${label}"`);
}
async function setValue(selector, value) {
  await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); el.value = ${JSON.stringify(String(value))}; el.dispatchEvent(new Event("change", {bubbles: true})); })()`);
}
async function canvasPoint(mm) {
  await evaluate(`document.querySelector("#overlay").scrollIntoView({block: "center"})`);
  await sleep(150);
  const r = await evaluate(`(() => { const b = document.querySelector("#edit-image").getBoundingClientRect(); return {x: b.left, y: b.top, w: b.width, h: b.height}; })()`);
  return { x: r.x + (mm[0] / 225) * r.w, y: r.y + (1 - mm[1] / 225) * r.h };
}
async function mouse(type, p, buttons = 1) {
  await send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: "left", buttons, clickCount: type === "mouseMoved" ? 0 : 1 });
}
async function canvasClick(mm) {
  const p = await canvasPoint(mm);
  await mouse("mouseMoved", p, 0);
  await mouse("mousePressed", p);
  await mouse("mouseReleased", p, 0);
}
async function canvasDrag(from, to) {
  const a = await canvasPoint(from);
  const b = await canvasPoint(to);
  await mouse("mouseMoved", a, 0);
  await mouse("mousePressed", a);
  for (let i = 1; i <= 5; i++) await mouse("mouseMoved", { x: a.x + ((b.x - a.x) * i) / 5, y: a.y + ((b.y - a.y) * i) / 5 });
  await mouse("mouseReleased", b, 0);
}
async function shot(name) {
  await evaluate("window.scrollTo(0, 0)");  // the sticky header would otherwise be drawn mid-page
  await sleep(100);
  const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  writeFileSync(join(shotDir, `${name}.png`), Buffer.from(data, "base64"));
}
function step(name, detail = {}) {
  results.steps.push({ name, ...detail });
  console.error(`[e2e] ${name} ${JSON.stringify(detail)}`);
}
const physicalText = () => text('[data-testid="status-physical"]');

// ------------------------------------------------------------------------- flow
try {
  await send("Page.navigate", { url });
  await waitFor(`document.querySelector("#dropzone")`, "import view");
  step("import view shown");

  // 1. import + L1 proposal
  const doc = await send("DOM.getDocument", { depth: -1 });
  const { nodeId } = await send("DOM.querySelector", { nodeId: doc.root.nodeId, selector: "#file-input" });
  await send("DOM.setFileInputFiles", { nodeId, files: [resolve(imagePath)] });
  await waitFor(`document.querySelector("#upload-preview")`, "upload preview");
  await setValue("#f-scale", "1");
  await setValue("#f-name", "sailboat e2e");
  await shot("01_import");
  await clickSel('[data-action="create"]');
  await waitFor(`document.querySelector('[data-testid="job-banner"]')`, "proposal job banner", 15000);
  step("proposal job running", { banner: (await text('[data-testid="job-banner"]')).split("\n")[0] });
  await waitFor(`${bodyHas("Ready for review")} && ${idle}`, "proposal ready", 300000);
  results.physical_after_proposal = await physicalText();
  await shot("02_proposal");
  step("proposal ready", { hash: await evaluate("location.hash") });

  // 2. start the review with the selected candidate (cutout widening switched off: this drive checks the
  //    editor on the sheets as planned; the widening has its own tests)
  if (!(await evaluate(`document.querySelector('[data-testid="widen-choice"]')?.checked === true`))) throw new Error("cutout widening should be on by default");
  await evaluate(`document.querySelector('[data-testid="widen-choice"]').click()`);
  await waitFor(`document.querySelector('[data-testid="widen-choice"]')?.checked === false`, "widening switched off");
  await clickText("button", "Review this candidate");
  await waitFor(`document.querySelectorAll('[data-testid="layer-row"]').length > 1 && ${idle}`, "review editor", 180000);
  const layers = await evaluate(`[...document.querySelectorAll('[data-testid="layer-row"]')].map((e) => e.querySelector(".name").innerText)`);
  results.layers_front_to_back = layers;
  await shot("03_review");
  if (!(await evaluate(`/Off/.test(document.querySelector('[data-testid="widening-panel"] summary')?.innerText || "")`))) throw new Error("widening panel should say off");
  step("review started", { layers });

  // 3a. Review Layers has no sheet-geometry tools.  Projects can still hold geometry edits (made by the
  // earlier UI, or by scripts through the unchanged edit API): make them through the API here, then reload.
  results.review_tools = await evaluate(`document.querySelectorAll(${JSON.stringify('#tab-body [data-tool], #tab-body .toolbar, #tab-body [data-action="apply-pending"]')}).length`);
  const reviewProject = await evaluate(`decodeURIComponent(location.hash.split("/")[1])`);  // the project id (the title shows its display name)
  const frontSheet = await evaluate(`document.querySelector('[data-testid="layer-row"]').dataset.sheet`);
  const apiEdit = (op) => evaluate(`(async () => {
    const r = await fetch("/api/projects/" + encodeURIComponent(${JSON.stringify(reviewProject)}) + "/edit", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: ${JSON.stringify(op)} }) });
    const body = await r.json();
    if (!r.ok) return { status: "refused", error: body.error?.message };
    let job = body.job;
    while (job.status !== "done" && job.status !== "failed") { await new Promise((ok) => setTimeout(ok, 300)); job = await (await fetch("/api/jobs/" + job.id)).json(); }
    return job;
  })()`);
  const invalid = await apiEdit({ op: "fill_hole", sheet: frontSheet, at_mm: [60, 40] });
  results.error_banner = typeof invalid.error === "string" ? invalid.error : JSON.stringify(invalid.error || "");
  step("invalid edit reported", { error: results.error_banner.split("\n")[0] });

  // 3b. a 0.6 mm slot in the front sheet (a visible change -> DRAFT_INVALID), shown after a reload
  const slot = await apiEdit({ op: "subtract", sheet: frontSheet, shape: { type: "bar", from_mm: [40, 40], to_mm: [100, 40], width_mm: 0.6 }, precision: "vector" });
  results.slot_job = slot.status;
  // Readiness of the reloaded page, not the old one: the marker only exists on the page before the reload.
  await evaluate("window.__beforeReload = true");
  await send("Page.reload");
  await waitFor(`!window.__beforeReload && document.querySelectorAll('[data-testid="layer-row"]').length > 1 && ${bodyHas("Edit #1")} && ${idle}`, "slot shown after reload", 120000);
  results.after_slot = {
    validation: await text('[data-testid="validation-panel"] h3'),
    change: await text('[data-testid="change-panel"] h3'),
    geometry_card: await text('[data-testid="status-geometry"]'),
  };
  await clickSel('[data-action="view"][data-view="changes_previous"]');
  await shot("05_visible_change_invalid");
  step("slot cut", results.after_slot);

  // 3c. accept the intended visible change -> valid again
  await clickText("button", "Accept front view as artwork");
  await waitFor(`document.querySelector('[data-testid="pending-edit"]')`, "pending accept");
  await clickSel('[data-action="apply-pending"]');
  await waitFor(`${bodyHas("Edit #2")} && ${idle}`, "accept applied", 180000);
  results.after_accept = await text('[data-testid="validation-panel"] h3');
  step("artwork accepted", { validation: results.after_accept });

  // 3d. optional rim on the back sheet only (Layer settings), undo it, then apply it to all layers
  const rimRows = `[...document.querySelectorAll('[data-testid="layer-row"]')].filter((r) => r.innerText.includes("rim 6")).length`;
  await evaluate(`(() => { const rows = document.querySelectorAll('[data-testid="layer-row"]'); rows[rows.length - 1].click(); })()`);
  await waitFor(`document.querySelector("#p-rim")`, "sheet panel");
  await clickSel('[data-testid="layer-settings"] > summary');
  results.rim_all_default = await evaluate(`document.querySelector("#p-rim-all").checked`);
  await evaluate(`(() => { const box = document.querySelector("#p-rim-all"); box.checked = false; box.dispatchEvent(new Event("change", { bubbles: true })); })()`);
  await evaluate(`document.querySelector("#p-rim").checked = true`);
  await setValue("#p-rim-w", "6");
  await setValue("#p-rim-h", "2.4");
  await clickSel('[data-action="rim"]');
  await waitFor(`${bodyHas("Edit #3")} && ${idle}`, "rim applied", 180000);
  results.rim_layer = (await evaluate(`[...document.querySelectorAll('[data-testid="layer-row"]')].pop().innerText`));
  results.rim_single_rows = await evaluate(rimRows);
  await clickSel('[data-action="undo"]');
  await waitFor(`${bodyHas("undo: 3 → 2 edits")} && ${idle}`, "undo", 180000);
  results.after_undo_layer = (await evaluate(`[...document.querySelectorAll('[data-testid="layer-row"]')].pop().innerText`));
  step("rim undone", { before: results.rim_layer.replace(/\n/g, " "), after: results.after_undo_layer.replace(/\n/g, " ") });
  await evaluate(`(() => { const rows = document.querySelectorAll('[data-testid="layer-row"]'); rows[rows.length - 1].click(); })()`);
  await evaluate(`(() => { const box = document.querySelector("#p-rim-all"); box.checked = true; box.dispatchEvent(new Event("change", { bubbles: true })); })()`);
  await evaluate(`document.querySelector("#p-rim").checked = true`);
  await setValue("#p-rim-w", "6");
  await setValue("#p-rim-h", "2.4");
  await clickSel('[data-action="rim"]');
  await waitFor(`${bodyHas("Edit #3")} && ${idle}`, "rim re-applied to all layers", 180000);
  results.layer_rows = await evaluate(`document.querySelectorAll('[data-testid="layer-row"]').length`);
  results.rim_all_rows = await evaluate(rimRows);
  step("rim on all layers", { rows: results.layer_rows, with_rim: results.rim_all_rows });

  // 3e. save/reload: verify replay, then reload the page from scratch
  await clickSel('[data-testid="history-panel"] > summary');  // Verify lives in the edit history
  await clickSel('[data-action="verify"]');
  await waitFor(`${bodyHas("reproduces the saved geometry exactly")} && ${idle}`, "verify replay", 180000);
  await evaluate("window.__beforeReload = true");
  await send("Page.reload");
  await waitFor(`!window.__beforeReload && document.querySelectorAll('[data-testid="layer-row"]').length > 1`, "editor after reload", 60000);
  results.history_after_reload = await evaluate(`document.querySelectorAll(".history li").length`);
  results.rim_after_reload = (await evaluate(rimRows)) === results.layer_rows;
  await shot("06_review_after_reload");
  step("reloaded", { history: results.history_after_reload, rim: results.rim_after_reload });

  // 4. printability estimate of the layers: in Review layers -> Issues (no separate Printability page any more)
  results.printability_tab = await evaluate(`Boolean(document.querySelector('[data-tab="printability"]'))`);
  await clickSel('[data-action="tab"][data-tab="review"]');
  await waitFor(`!!document.querySelector('[data-testid="run-printability"]') && ${idle}`, "printability line in Issues");
  results.printability_before = await text('[data-testid="printability-line"]');
  await clickSel('[data-testid="run-printability"]');
  await waitFor(`/Risks reported|No risks found|Unsupported/.test(document.querySelector('[data-testid="printability-line"]')?.innerText || "") && ${idle}`, "printability", 300000);
  results.printability = await text('[data-testid="printability-line"]');
  results.issue_summary = await text('[data-testid="insp-summary"]');
  results.fdm_card = await text('[data-testid="status-fdm"]');
  // An old link to the Printability page opens Review layers.
  const here = await evaluate("location.hash");
  await evaluate(`location.hash = location.hash.replace(/[/][^/]*$/, "/printability"); true`);
  await waitFor(`location.hash.endsWith("/review")`, "old printability link -> review");
  results.old_printability_link = await evaluate("location.hash");
  await evaluate(`location.hash = ${JSON.stringify("")} + ${JSON.stringify(here)}; true`);
  await shot("07_printability");
  step("printability", { status: results.printability.split("\n")[0] });

  // 5. print kit
  await clickSel('[data-action="tab"][data-tab="kit"]');
  // One printer choice: none is preselected; choosing a Bambu printer turns its project on and sets the bed.
  results.printer_default = await evaluate(`document.querySelector("#kit-printer")?.value ?? null`);
  results.bambu_option_before_printer = await evaluate(`Boolean(document.querySelector("#kit-bambu"))`);
  await evaluate(`(() => { const s = document.querySelector("#kit-printer"); s.value = "Bambu Lab P1S 0.4 nozzle"; s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
  await waitFor(`!!document.querySelector("#kit-bambu")`, "Bambu option after choosing the printer");
  results.bambu_option_default = await evaluate(`document.querySelector("#kit-bambu").checked`);
  results.bed_from_printer = await evaluate(`[...document.querySelectorAll('[data-testid="kit-advanced"] input[disabled]')].map((i) => i.value)`);
  await clickSel('[data-action="build-kit"]');
  await waitFor(`document.querySelector('[data-testid="kit-card"]') && ${idle}`, "kit", 600000);
  // Completed-kit state: headline, one filled primary action, one row of checks, sections collapsed.
  const sectionsOpen = `[...document.querySelectorAll('section.kit-card [data-testid^="kit-section-"]')].map((d) => d.open)`;
  results.kit_ui = {
    title: await text('[data-testid="kit-title"]'),
    primary_buttons: await evaluate(`[...document.querySelectorAll('#tab-body .primary')].filter((e) => e.checkVisibility()).map((e) => e.innerText.trim())`),
    actions: await evaluate(`[...document.querySelectorAll('[data-testid="kit-actions"] > *')].map((e) => e.innerText.trim())`),
    download_class: await evaluate(`document.querySelector('[data-testid="kit-download"]').className`),
    guide_href: await evaluate(`document.querySelector('[data-testid="kit-guide"]').getAttribute("href")`),
    sections: await evaluate(`[...document.querySelectorAll('section.kit-card [data-testid^="kit-section-"] > summary h3')].map((h) => h.innerText)`),
    sections_open_initially: await evaluate(sectionsOpen),
    checks: await text('[data-testid="kit-checks"]'),
    warnings: await evaluate(`document.querySelector('[data-testid="kit-warnings"]')?.innerText || ""`),
    build_visible: await evaluate(`document.querySelector('[data-testid="kit-build"]').checkVisibility()`),
    new_section: await evaluate(`(() => { const d = document.querySelector('[data-testid="kit-new"]'), c = document.querySelector("section.kit-card");
      return { summary: d.querySelector("summary h3").innerText, open: d.open, below: c.getBoundingClientRect().bottom <= d.getBoundingClientRect().top }; })()`),
    technical_visible_before: await evaluate(`document.querySelector('[data-testid="kit-verify"]').checkVisibility()`),
    // One download control (split button) and the guide: no other kit download links on the card.
    download_links: await evaluate(`[...document.querySelectorAll('section.kit-card .kit-hero a[download]')].map((a) => a.dataset.testid)`),
    guide_links: await evaluate(`[...document.querySelectorAll('section.kit-card a')].filter((a) => a.href.includes("PRINT_AND_STACK_GUIDE")).length`),
    main: await evaluate(`(() => { const a = document.querySelector('section.kit-card [data-testid="kit-download"]'); return { text: a.innerText.trim(), format: a.dataset.format, href: a.getAttribute("href") }; })()`),
    menu_closed: await evaluate(`!document.querySelector('[data-testid="kit-download-options"]')`),
  };
  await shot("08_kit");
  // The format menu: every format, each served; picking one downloads it and makes it the main action.
  await clickSel('section.kit-card [data-testid="kit-download-menu"]');
  results.kit_ui.options = await evaluate(`[...document.querySelectorAll('[data-testid="kit-download-options"] a')].map((a) => ({ format: a.dataset.format, text: a.innerText.replace(/\s+/g, " ").trim(), href: a.getAttribute("href") }))`);
  await shot("08g_kit_download_menu");
  // 3MF-first kit (Bambu printer): the 3MF downloads at once; STL + STEP and the complete kit need the layer
  // STEP files, which are not made yet and not made by opening the menu.
  results.kit_ui.prepare = results.kit_ui.options.filter((o) => o.href === "#").map((o) => o.format);
  results.kit_ui.served = {};
  for (const o of results.kit_ui.options.filter((x) => x.href !== "#")) {
    results.kit_ui.served[o.format] = await evaluate(`fetch(${JSON.stringify(o.href)}).then((r) => r.status + " " + r.headers.get("content-type") + " " + (r.headers.get("content-disposition") || ""))`);
  }
  const kitUrls = `fetch("/api/projects/" + encodeURIComponent(decodeURIComponent(location.hash.split("/")[1]))).then((r) => r.json()).then((s) => s.kits[0])`;
  results.kit_ui.before_step = await evaluate(`${kitUrls}.then(async (k) => ({ step: k.step.status, cad: (await fetch(k.cad_zip_url)).status, kit: (await fetch(k.zip_url)).status }))`);
  results.kit_ui.cad_chip_before = await text('section.kit-card [data-testid="kit-cad"]');
  await evaluate(`document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); true`);
  results.kit_ui.closed_by_escape = await evaluate(`!document.querySelector('[data-testid="kit-download-options"]')`);
  results.kit_ui.step_after_menu = await evaluate(`${kitUrls}.then((k) => k.step.status)`);  // opening the menu made nothing
  // Picking the complete kit makes the layer STEP files (a job), then its download starts.
  await send("Browser.setDownloadBehavior", { behavior: "deny" }, null);  // (no file is saved by the test)
  await clickSel('section.kit-card [data-testid="kit-download-menu"]');
  await clickSel('[data-testid="download-option-kit"]');
  await waitFor(`!!document.querySelector('[data-testid="job-banner"]')`, "STEP job", 30000);
  results.kit_ui.step_job = await text('[data-testid="job-banner"] strong');
  await waitFor(`!document.querySelector('[data-testid="job-banner"]') && ${idle}`, "STEP made", 600000);
  results.kit_ui.after_pick = await evaluate(`(() => { const a = document.querySelector('section.kit-card [data-testid="kit-download"]'); return { text: a.innerText.trim(), format: a.dataset.format, direct: a.getAttribute("href") !== "#" }; })()`);
  results.kit_ui.after_step = await evaluate(`${kitUrls}.then(async (k) => ({ step: k.step.status, cad: (await fetch(k.cad_zip_url)).status + " " + (await fetch(k.cad_zip_url)).headers.get("content-disposition"), kit: (await fetch(k.zip_url)).status + " " + (await fetch(k.zip_url)).headers.get("content-type") }))`);
  results.kit_ui.cad_chip_after = await text('section.kit-card [data-testid="kit-cad"]');
  await clickSel('[data-action="tab"][data-tab="kit"]');
  results.kit_ui.pick_remembered = await evaluate(`document.querySelector('section.kit-card [data-testid="kit-download"]').dataset.format`);
  results.kit_ui.zip_status = results.kit_ui.after_step.kit;
  results.kit_ui.guide_status = await evaluate(`fetch(document.querySelector('[data-testid="kit-guide"]').href).then((r) => r.text()).then((t) => t.slice(0, 40))`);
  // The printability chip opens Checks & reports.
  await clickSel('section.kit-card [data-testid="kit-fdm"]');
  results.kit_ui.checks_opened_by_chip = await evaluate(`document.querySelector('section.kit-card [data-testid="kit-section-checks"]').open`);
  await clickSel('[data-action="verify-kit"]');
  await waitFor(bodyHas("All files match checksums.sha256"), "kit checksums");
  for (const key of ["files", "views"]) await clickSel(`section.kit-card [data-testid="kit-section-${key}"] > summary`);
  results.kit_ui.sections_open_after = await evaluate(sectionsOpen);
  results.kit = {
    cad: await text('[data-testid="kit-cad"]'),
    fdm: await text('[data-testid="kit-fdm"]'),
    physical: await text('[data-testid="kit-physical"]'),
    zip: await evaluate(`${kitUrls}.then((k) => k.zip_url)`),
    geometry_card: await text('[data-testid="status-geometry"]'),
    bambu: await text('[data-testid="bambu-result"]'),
    bambu_href: (results.kit_ui.options.find((o) => o.format === "3mf") || {}).href || null,
    file_links: await evaluate(`document.querySelectorAll('[data-testid="kit-files"] a[download]').length`),
    findings: await evaluate(`document.querySelectorAll('section.kit-card [data-testid="findings"] tbody tr').length`),
  };
  results.physical_at_end = await physicalText();
  await shot("08b_kit_expanded");
  // The expanded state survives a re-render (kept per kit section).
  await clickSel('[data-action="reload"], [data-action="tab"][data-tab="kit"]');
  results.kit_ui.sections_open_after_render = await evaluate(sectionsOpen);
  for (const key of ["files", "views", "checks"]) await clickSel(`section.kit-card [data-testid="kit-section-${key}"] > summary`);

  // Narrow (phone) width: no horizontal page scroll, actions stacked full width.
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await sleep(300);
  results.kit_mobile = {
    overflow: await evaluate(`document.documentElement.scrollWidth - window.innerWidth`),
    download_width: await evaluate(`Math.round(document.querySelector('section.kit-card [data-testid="kit-download-split"]').getBoundingClientRect().width)`),
    actions_width: await evaluate(`Math.round(document.querySelector('[data-testid="kit-actions"]').getBoundingClientRect().width)`),
  };
  await shot("08c_kit_mobile");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  step("kit built", { cad: results.kit.cad, fdm: results.kit.fdm, title: results.kit_ui.title });

  // A second kit (from the folded "Build a new print kit" below the kit): the first becomes a compact row under
  // "Earlier kits"; delete it there (cancel first, then confirm).
  const firstKit = await evaluate(`document.querySelector('section.kit-card').dataset.kit`);
  await clickSel('[data-testid="kit-new"] > summary');
  await shot("08i_kit_new_form_open");
  results.kit_delete_form_opened = await evaluate(`document.querySelector('[data-testid="kit-build"] [data-action="build-kit"]').checkVisibility() && document.querySelector('[data-testid="kit-new"]').open`);
  results.printer_remembered = await evaluate(`document.querySelector("#kit-printer").value`);
  await clickSel('[data-testid="kit-new"] [data-action="build-kit"]');
  await waitFor(`document.querySelector('section.kit-card')?.dataset.kit !== ${JSON.stringify(firstKit)} && ${idle}`, "second kit", 600000);
  const secondKit = await evaluate(`document.querySelector('section.kit-card').dataset.kit`);
  const older = `.kit-older[data-kit="${firstKit}"]`;
  results.kit_delete = {
    first: firstKit, second: secondKit,
    form_closed_after_build: await evaluate(`!document.querySelector('[data-testid="kit-build"]').checkVisibility()`),
    earlier_before: await evaluate(`[...document.querySelectorAll('.kit-older')].map((d) => d.dataset.kit)`),
    row: await evaluate(`(() => { const r = document.querySelector(${JSON.stringify(older)}); return { text: r.querySelector(".kit-row").innerText.replace(/\\s+/g, " "),
      zip: !!r.querySelector('.kit-row [data-testid="kit-download-split"]'), body: !!r.querySelector(".kit-row-body"), height: Math.round(r.getBoundingClientRect().height) }; })()`),
  };
  await shot("08f_kit_earlier_rows");
  await clickSel(`${older} [data-testid="kit-row-details"]`);
  results.kit_delete.details_opened = await evaluate(`!!document.querySelector(${JSON.stringify(older)} + " .kit-row-body [data-testid=kit-section-files]")`);
  await clickSel(`${older} [data-testid="kit-delete"]`);
  results.kit_delete.confirm_text = await text(`${older} [data-testid="kit-confirm-delete"]`);
  await shot("08d_kit_delete_confirm");
  await clickSel(`${older} [data-testid="kit-delete-cancel"]`);
  results.kit_delete.after_cancel = await evaluate(`Boolean(document.querySelector(${JSON.stringify(older)})) && !document.querySelector('[data-testid="kit-confirm-delete"]')`);
  await clickSel(`${older} [data-testid="kit-delete"]`);
  await clickSel(`${older} [data-testid="kit-delete-confirm"]`);
  await waitFor(`document.querySelector('[data-testid="kit-notice"]')`, "delete notice");
  results.kit_delete.notice = await text('[data-testid="kit-notice"]');
  results.kit_delete.cards_after = await evaluate(`[...document.querySelectorAll('[data-testid="kit-card"]')].map((d) => d.dataset.kit)`);
  await shot("08e_kit_after_delete");
  step("kit deleted", { notice: results.kit_delete.notice.split("\n")[0] });

  // Delete the whole project from its screen (cancel first, then confirm): back to the project list.
  const projectName = await evaluate(`decodeURIComponent(location.hash.split("/")[1])`);
  results.state_before_delete = await evaluate(`fetch("/api/projects/" + encodeURIComponent(${JSON.stringify(projectName)})).then((r) => r.json())`);
  await clickSel('[data-testid="project-delete"]');
  results.project_delete = { name: projectName, confirm_text: await text('[data-testid="project-confirm-delete"]') };
  await shot("09a_project_delete_confirm");
  await clickSel('[data-testid="project-delete-cancel"]');
  results.project_delete.after_cancel = await evaluate(`!document.querySelector('[data-testid="project-confirm-delete"]') && document.querySelector('[data-testid="project-title"]').textContent === ${JSON.stringify(projectName)}`);
  await clickSel('[data-testid="project-delete"]');
  await clickSel('[data-testid="project-delete-confirm"]');
  await waitFor(`document.querySelector('[data-testid="project-notice"]')`, "project delete notice");
  results.project_delete.notice = await text('[data-testid="project-notice"]');
  results.project_delete.hash = await evaluate("location.hash");
  results.project_delete.import_ready = await evaluate(`Boolean(document.querySelector("#dropzone")) && Boolean(document.querySelector('[data-action="create"]'))`);
  results.project_delete.listed_after = await evaluate(`[...document.querySelectorAll('[data-testid="project-row"]')].map((r) => r.dataset.project)`);
  results.project_delete.in_select_after = await evaluate(`[...document.querySelectorAll("#project-select option")].map((o) => o.value).filter(Boolean)`);
  await shot("09b_project_deleted");
  step("project deleted", { notice: results.project_delete.notice.split("\n")[0] });

  // Delete another project (a failed proposal, created by the test) from the project list.
  const other = await evaluate(`document.querySelector('[data-testid="project-row"]')?.dataset.project ?? null`);
  if (other) {
    const row = `[data-testid="project-row"][data-project="${other}"]`;
    await clickSel(`${row} [data-testid="project-delete"]`);
    results.project_list_delete = { name: other, confirm_text: await text('[data-testid="project-confirm-delete"]') };
    await shot("09c_project_list_delete_confirm");
    await clickSel('[data-testid="project-delete-confirm"]');
    await waitFor(`!document.querySelector(${JSON.stringify(row)}) && document.querySelector('[data-testid="project-notice"]')`, "list delete");
    results.project_list_delete.notice = await text('[data-testid="project-notice"]');
    results.project_list_delete.listed_after = await evaluate(`[...document.querySelectorAll('[data-testid="project-row"]')].map((r) => r.dataset.project)`);
    step("project deleted from the list", { name: other });
  }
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
