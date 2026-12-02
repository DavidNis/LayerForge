// Inline project rename in a headless Chromium browser: pencil -> field (pre-filled, selected), Enter saves,
// Escape and X cancel, an empty name is refused in place, the new name shows everywhere and survives a reload.
// No npm packages: Node >= 22.
//
//   node tests/e2e/drive_rename.mjs <app url> <browser exe> <project id> <screenshot dir>
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, browserExe, project, shotDir] = process.argv.slice(2);
mkdirSync(shotDir, { recursive: true });
const results = { console_errors: [] };
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const profile = mkdtempSync(join(tmpdir(), "lf-e2e-"));
const browser = spawn(browserExe, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--disable-sync", "--no-default-browser-check", "--disable-extensions", "--window-size=1280,900", "about:blank"],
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
async function waitFor(expression, what, ms = 30000) {
  const start = Date.now();
  while (Date.now() - start < ms) { try { if (await evaluate(expression)) return; } catch { /* rendering */ } await sleep(100); }
  throw new Error(`timed out waiting for: ${what}`);
}
const click = (sel) => evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); el.click(); return true; })()`);
const title = () => evaluate(`document.querySelector('[data-testid="project-title"]')?.textContent ?? null`);
const key = async (k) => {
  const code = { Enter: 13, Escape: 27 }[k];
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, code: k, windowsVirtualKeyCode: code });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code: k, windowsVirtualKeyCode: code });
};
const typeName = async (value) => {  // replace the field's text as a user would (select all, type)
  await evaluate(`(() => { const f = document.getElementById("rename-input"); f.focus(); f.select(); return true; })()`);
  await send("Input.insertText", { text: value });
};
const shot = async (name) => { const { data } = await send("Page.captureScreenshot", { format: "png" }); writeFileSync(join(shotDir, `${name}.png`), Buffer.from(data, "base64")); };
const field = `document.getElementById("rename-input")`;

try {
  await send("Page.navigate", { url: `${url}#/${encodeURIComponent(project)}/review` });
  await waitFor(`!!document.querySelector('[data-testid="project-rename"]')`, "project header");
  results.title_before = await title();
  // Pencil: the field shows the current name, selected.
  await click('[data-testid="project-rename"]');
  await waitFor(`!!${field}`, "name field");
  results.field = await evaluate(`(() => { const f = ${field}; return { value: f.value, focused: document.activeElement === f,
    selected: f.selectionStart === 0 && f.selectionEnd === f.value.length }; })()`);
  await shot("r1_editing");
  // Escape cancels (nothing saved).
  await typeName("Not this one");
  await key("Escape");
  await waitFor(`!${field}`, "cancelled by Escape");
  results.after_escape = await title();
  // X cancels.
  await click('[data-testid="project-rename"]');
  await waitFor(`!!${field}`, "name field again");
  await typeName("Nor this one");
  await click('[data-testid="project-rename-cancel"]');
  await waitFor(`!${field}`, "cancelled by X");
  results.after_x = await title();
  // Empty and whitespace-only names are refused in place.
  await click('[data-testid="project-rename"]');
  await waitFor(`!!${field}`, "name field for empty");
  await typeName("   ");
  await click('[data-testid="project-rename-save"]');
  await waitFor(`!!document.querySelector('[data-testid="project-rename-error"]')`, "empty refused");
  results.empty = { error: await evaluate(`document.querySelector('[data-testid="project-rename-error"]').textContent`),
    still_editing: await evaluate(`!!${field}`) };
  await shot("r2_empty_refused");
  // Enter saves; the new name shows in the title and in the project selector.
  await typeName("  Sailboat for Mia  ");
  await key("Enter");
  await waitFor(`!${field} && document.querySelector('[data-testid="project-title"]')?.textContent === "Sailboat for Mia"`, "saved by Enter");
  results.after_enter = await title();
  results.selector = await evaluate(`document.querySelector("#project-select").selectedOptions[0].textContent`);
  results.hash = await evaluate("location.hash");
  await shot("r3_saved");
  // ✓ saves too.
  await click('[data-testid="project-rename"]');
  await waitFor(`!!${field}`, "name field for check");
  await typeName("Sailboat · Mia");
  await click('[data-testid="project-rename-save"]');
  await waitFor(`document.querySelector('[data-testid="project-title"]')?.textContent === "Sailboat · Mia"`, "saved by the check");
  // Survives a reload; the project list shows it too.
  await send("Page.reload");
  await waitFor(`document.querySelector('[data-testid="project-title"]')?.textContent === "Sailboat · Mia"`, "after reload");
  results.after_reload = await title();
  await send("Page.navigate", { url: `${url}#/` });
  await waitFor(`!!document.querySelector('[data-testid="project-link"]')`, "project list");
  results.list = await evaluate(`[...document.querySelectorAll('[data-testid="project-link"]')].map((a) => ({ text: a.textContent, href: a.getAttribute("href") }))`);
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
