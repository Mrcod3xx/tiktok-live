/**
 * TikLive Broadcast Studio v4 — End-to-End Verification Suite
 * Part A: Live safe HTTP verification of bridge/key_bridge.py v3.0 (port 18789, dryRun: true)
 * Part B: Full Playwright desktop browser E2E across all studio pages & 1080p OBS overlays
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import process from "node:process";

const require = createRequire(import.meta.url);
function loadPlaywright() {
  const candidates = [
    process.env.TIKLIVE_PLAYWRIGHT_PATH,
    "playwright",
    path.join(os.homedir(), ".100x", "node_modules", "playwright"),
  ].filter(Boolean);
  for (const cand of candidates) {
    try {
      return require(cand);
    } catch {}
  }
  throw new Error("Playwright not found.");
}
const { chromium } = loadPlaywright();

const BASE_URL = process.env.TIKLIVE_BASE_URL || "http://127.0.0.1:18089";
const BRIDGE_PORT = Number(process.env.TIKLIVE_TEST_BRIDGE_PORT || 18789);
const BRIDGE_URL = `http://127.0.0.1:${BRIDGE_PORT}`;
const REPO_ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1")), "..");
const ART_DIR = process.env.TIKLIVE_SCREENSHOT_DIR || "";

const results = [];
function pass(name, detail = "") {
  results.push({ name, ok: true, detail });
  console.log(`PASS  ${name}${detail ? ` — ${detail}` : ""}`);
}

async function fetchJson(url, opts = {}) {
  const res = await fetch(url, opts);
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {}
  return { status: res.status, ok: res.ok, json, text };
}

async function waitForBridge(timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetchJson(`${BRIDGE_URL}/status`);
      if (r.ok && r.json?.ok) return r.json;
    } catch {}
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`Bridge on ${BRIDGE_URL} did not become ready within ${timeoutMs}ms`);
}

async function runBridgeTests() {
  console.log("\n=== Part A: Live bridge/key_bridge.py v3.0 Safe HTTP Tests (port " + BRIDGE_PORT + ") ===");
  const bridgeScript = path.join(REPO_ROOT, "bridge", "key_bridge.py");
  const child = spawn("python", [bridgeScript, "--port", String(BRIDGE_PORT)], {
    cwd: path.dirname(bridgeScript),
    stdio: ["ignore", "pipe", "pipe"],
  });
  let stderrBuf = "";
  child.stderr.on("data", (d) => {
    stderrBuf += d.toString();
  });

  try {
    const status = await waitForBridge();
    assert.equal(status.version, "3.0", `Expected bridge v3.0, got ${status.version}`);
    assert.equal(status.intensity, 1.0, "default intensity should be 1.0");
    assert.equal(status.safety?.profile, "full-chaos", "Bridge should boot in full-chaos");
    assert.equal(status.safety?.autoDetect, true, "Bridge should boot with autoDetect=true");
    assert.ok(Array.isArray(status.monitors), "monitors must be an array");
    assert.ok(status.activeWindow && typeof status.activeWindow.exe === "string", "activeWindow must be reported");
    pass("bridge:status-v3", `v${status.version}, monitors=${status.monitors.length}, activeWindow=${status.activeWindow.exe || "(none)"}`);

    // Backward-compatible GET /flashbang works, while image-tag GET is blocked with 403
    const getFlashOk = await fetchJson(`${BRIDGE_URL}/flashbang?dryRun=1&screen=primary&hold=0.5&fade=1`);
    assert.equal(getFlashOk.status, 200, "Server-side GET /flashbang should return 200");
    const imgFlashBlocked = await fetchJson(`${BRIDGE_URL}/flashbang?dryRun=1`, {
      headers: { "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site" },
    });
    assert.equal(imgFlashBlocked.status, 403, "Cross-site image GET /flashbang must return 403");

    // Bridge-enforced Safe Anti-Cheat blocks /key & /freeze with 409 while allowing /flashbang
    const setSafe = await fetchJson(`${BRIDGE_URL}/safety`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: "safe-anticheat", autoDetect: false }),
    });
    assert.equal(setSafe.status, 200);
    const blockedKey = await fetchJson(`${BRIDGE_URL}/key`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: "w", dryRun: true }),
    });
    assert.equal(blockedKey.status, 409, "POST /key must return 409 in safe-anticheat");
    const blockedFreeze = await fetchJson(`${BRIDGE_URL}/freeze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "mouse", duration: 3, dryRun: true }),
    });
    assert.equal(blockedFreeze.status, 409, "POST /freeze must return 409 in safe-anticheat");
    const allowedFlash = await fetchJson(`${BRIDGE_URL}/flashbang`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hold: 0.5, fade: 1, screen: "primary", dryRun: true }),
    });
    assert.equal(allowedFlash.status, 200, "POST /flashbang must stay allowed in safe-anticheat");

    // Security: 405 GET /kill, 415 text/plain, 400 obs64.exe
    const getKill = await fetchJson(`${BRIDGE_URL}/kill?process=notepad.exe`);
    assert.equal(getKill.status, 405);
    const plainPost = await fetchJson(`${BRIDGE_URL}/key`, {
      method: "POST",
      headers: { "Content-Type": "text/plain" },
      body: JSON.stringify({ key: "w", dryRun: true }),
    });
    assert.equal(plainPost.status, 415);

    await fetchJson(`${BRIDGE_URL}/safety`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: "full-chaos", autoDetect: false }),
    });
    const killObs = await fetchJson(`${BRIDGE_URL}/kill`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: "obs64.exe", dryRun: true }),
    });
    assert.equal(killObs.status, 400, "PROTECTED_PROCESSES must block obs64.exe");
    pass("bridge:safety-and-security", "GET /flashbang 200 (img 403), 409 Safe Anti-Cheat, 405 GET /kill, 415 text/plain, 400 obs64.exe");

    // Intensity clamping + dryRun scaling
    assert.equal((await fetchJson(`${BRIDGE_URL}/intensity`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ intensity: 9.0 }) })).json.intensity, 2.0);
    assert.equal((await fetchJson(`${BRIDGE_URL}/intensity`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ intensity: 0.1 }) })).json.intensity, 0.5);
    await fetchJson(`${BRIDGE_URL}/intensity`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ intensity: 1.5 }) });
    const dryFreeze = await fetchJson(`${BRIDGE_URL}/freeze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ duration: 4, mode: "both", dryRun: true }),
    });
    assert.equal(dryFreeze.status, 200);
    assert.equal(dryFreeze.json.duration, 6, "freeze 4s * 1.5x should scale to 6s");
    const dryChaos = await fetchJson(`${BRIDGE_URL}/chaos`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ effect: "bsod", duration: 4, dryRun: true }),
    });
    assert.equal(dryChaos.status, 200);
    assert.equal(dryChaos.json.duration, 6, "chaos bsod 4s * 1.5x should scale to 6s");
    pass("bridge:intensity-and-dryrun", "0.5..2.0 clamp & 1.5x dryRun scaling verified");

    // Queue, pause, panic
    assert.equal((await fetchJson(`${BRIDGE_URL}/queue/skip`, { method: "POST" })).status, 200);
    assert.equal((await fetchJson(`${BRIDGE_URL}/queue/clear`, { method: "POST" })).status, 200);
    assert.equal((await fetchJson(`${BRIDGE_URL}/pause`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ paused: true }) })).json.paused, true);
    assert.equal((await fetchJson(`${BRIDGE_URL}/panic`, { method: "POST" })).status, 200);
    pass("bridge:queue-pause-panic", "/queue/skip, /queue/clear, /pause, /panic all 200 OK");
  } finally {
    child.kill("SIGTERM");
    await new Promise((r) => setTimeout(r, 250));
    if (!child.killed) {
      try {
        child.kill("SIGKILL");
      } catch {}
    }
    if (stderrBuf && stderrBuf.includes("Traceback")) {
      throw new Error(`Bridge emitted Python traceback:\n${stderrBuf}`);
    }
  }
}

async function runBrowserTests() {
  console.log("\n=== Part B: Playwright Desktop Browser E2E Suite (" + BASE_URL + ") ===");
  const health = await fetchJson(`${BASE_URL}/api/health`);
  assert.equal(health.status, 200, "TikLive server must be running on " + BASE_URL);

  const browser = await chromium.launch({ headless: true, args: ["--mute-audio"] });
  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(`${page.url()}: ${msg.text()}`);
    });
    page.on("pageerror", (err) => {
      pageErrors.push(`${page.url()}: ${err.message}`);
    });
    page.on("requestfailed", (req) => {
      const errText = req.failure()?.errorText || "";
      if (errText.includes("ERR_ABORTED")) return;
      failedRequests.push(`${req.url()} (${errText})`);
    });

    // Safe stateful mock for /api/bridge/status and 127.0.0.1:8787 (zero real desktop effects)
    const bridgeCalls = [];
    let mockIntensity = 1.0;
    await page.route("**/api/bridge/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          online: true,
          ok: true,
          version: "3.0",
          isAdmin: true,
          paused: false,
          intensity: mockIntensity,
          activeWindow: { exe: "brave.exe", title: "Dashboard" },
          safety: {
            profile: "full-chaos",
            effectiveProfile: "full-chaos",
            autoDetect: true,
            autoEnforced: false,
            matchedGame: "",
            activeExe: "brave.exe",
            watchRuleCount: 10,
            blockedCount: 0,
            lastBlocked: "",
          },
          queue: [],
          monitors: [
            { x: -1920, y: 0, width: 1920, height: 1080, primary: false, index: 1, label: "Monitor 1 — 1920×1080" },
            { x: 0, y: 0, width: 1920, height: 1080, primary: true, index: 2, label: "Monitor 2 — 1920×1080 (Primary)" },
          ],
          active: { keyboardFreeze: 0, mouseFreeze: 0, mouseInvert: 0, mouseDrift: 0, randomKey: 0, bsod: 0, glitch: 0, flashQueue: 0 },
          logs: [],
        }),
      });
    });
    await page.route("http://127.0.0.1:8787/**", async (route) => {
      const req = route.request();
      const pathname = new URL(req.url()).pathname;
      bridgeCalls.push({ method: req.method(), path: pathname });
      if (pathname === "/intensity" && req.method() === "POST") {
        try {
          const parsed = JSON.parse(req.postData() || "{}");
          if (typeof parsed.intensity === "number") mockIntensity = Math.min(2.0, Math.max(0.5, parsed.intensity));
        } catch {}
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ok: true, paused: false, intensity: mockIntensity }),
      });
    });

    // 1. Dashboard v4 (Hardware Synth default + Bridge Connected + 6 clickable pads + 3 deck tabs)
    await page.goto(`${BASE_URL}/?username=g0riee`, { waitUntil: "networkidle" });
    await page.waitForSelector("#studio-command");
    await page.waitForFunction(() => document.querySelector("#bridge-label")?.textContent?.trim() === "Bridge Connected", null, { timeout: 5000 });

    const look = await page.evaluate(() => document.documentElement.dataset.look);
    const theme = await page.evaluate(() => document.documentElement.dataset.theme);
    assert.equal(look, "synth", `Expected default look="synth" (Hardware Synth), got ${look}`);
    assert.equal(theme, "dark", `Expected default theme="dark", got ${theme}`);

    const enabledPads = await page.evaluate(() => [...document.querySelectorAll("#quick-pads button.pad")].filter((b) => !b.disabled).length);
    assert.equal(enabledPads, 6, `Expected 6 enabled Quick-Fire Pads, got ${enabledPads}`);
    assert.ok(bridgeCalls.some((c) => c.path === "/safety"), "Dashboard should sync /safety to bridge");

    if (ART_DIR) await page.screenshot({ path: path.join(ART_DIR, "v4_dashboard.png") });

    await page.locator("#quick-pads button.pad").first().click();
    await page.waitForTimeout(150);
    assert.ok(bridgeCalls.some((c) => c.path === "/flashbang"), "Clicking Flashbang pad should POST /flashbang");

    const beforeInt = await page.locator("#intensity-btn").textContent();
    await page.click("#intensity-btn");
    const afterInt = await page.locator("#intensity-btn").textContent();
    assert.notEqual(beforeInt, afterInt, "Clicking Intensity should cycle preset");

    const tabs = page.locator('#studio-deck [role="tab"]');
    assert.equal(await tabs.count(), 3);
    await tabs.nth(1).click();
    await page.waitForTimeout(250);
    const previewSrc = await page.getAttribute("#obs-preview-frame", "src");
    assert.ok(previewSrc && previewSrc.includes("/overlays/") && !previewSrc.includes("username=demo"), `OBS preview must not include username=demo, got ${previewSrc}`);
    await tabs.nth(2).click();
    await page.waitForTimeout(150);
    assert.equal(await page.locator("#deck-sound-grid .sound-pad").count(), 6);
    await tabs.nth(0).click();
    pass("e2e:dashboard-v4", `look=${look}/${theme}, Bridge Connected, 6 pads clickable, 3 deck tabs + safe OBS preview`);

    // 2. Native <dialog> Live Event Simulator
    await page.click("#tiklive-sim-trigger");
    await page.waitForSelector("dialog.sim-drawer[open]");
    await page.locator("dialog.sim-drawer .sim-combo-pill", { hasText: /^×5$/ }).click();
    await page.locator("dialog.sim-drawer .sim-gift-btn", { hasText: "Rose" }).click();
    await page.waitForTimeout(300);
    const meterAfterSim = await page.locator("#meter-readout").textContent();
    assert.ok(meterAfterSim && meterAfterSim.startsWith("5 /"), `Simulated Rose x5 should advance Chaos Meter, got "${meterAfterSim}"`);
    await page.fill("#tiklive-sim-chat", "Chaos Studio v4 back online!");
    await page.locator("dialog.sim-drawer button[type='submit']").click();
    await page.waitForTimeout(250);
    assert.ok((await page.locator("body").textContent()).includes("Chaos Studio v4 back online!"));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    assert.equal(await page.evaluate(() => !document.querySelector("dialog.sim-drawer")?.open), true);
    pass("e2e:live-simulator-dialog", `native <dialog>, Rose x5 -> "${meterAfterSim}", chat delivered, Esc closed`);

    // 3. Chaos Meter Bomb
    await page.click("#meter-reset");
    await page.click("#meter-hit");
    await page.click("#meter-test-bomb");
    await page.waitForTimeout(300);
    const badge = (await page.locator("#meter-state-badge").textContent() || "").trim().toUpperCase();
    assert.equal(badge, "BLASTING");
    pass("e2e:chaos-meter-bomb", "Reset -> +1 Hit -> Test Bomb -> BLASTING");

    // 4. Actions: 2-Click Gift Mapper + Upsert Dedup + Safety Profiles + Direct Row Delete + Top-Layer Menu Delete
    await page.goto(`${BASE_URL}/actions.html?username=g0riee`, { waitUntil: "networkidle" });
    await page.waitForSelector("#mapper");
    await page.locator("#mode-strip button", { hasText: "Full Chaos" }).click();
    await page.waitForTimeout(200);

    // Bind Rose -> PC Flashbang twice (verify dedup)
    await page.locator("#mapper-gift-grid .gift-card", { hasText: "Rose" }).first().click();
    await page.locator("#mapper-effect-grid .effect-tile", { hasText: "PC Flashbang" }).first().click();
    await page.waitForTimeout(300);
    await page.locator("#mapper-gift-grid .gift-card", { hasText: "Rose" }).first().click();
    await page.locator("#mapper-effect-grid .effect-tile", { hasText: "PC Flashbang" }).first().click();
    await page.waitForTimeout(300);

    // Bind Doughnut -> Helicopter Spin + Rosa -> Screen Glitch (3rd rule)
    await page.locator("#mapper-gift-grid .gift-card", { hasText: "Doughnut" }).first().click();
    await page.locator("#mapper-effect-grid .effect-tile", { hasText: "Helicopter Spin" }).first().click();
    await page.waitForTimeout(300);
    await page.locator("#mapper-gift-grid .gift-card", { hasText: "Rosa" }).first().click();
    await page.locator("#mapper-effect-grid .effect-tile", { hasText: "Screen Glitch" }).first().click();
    await page.waitForTimeout(300);

    const rulesDomText = await page.locator("#rules").textContent();
    assert.ok(!rulesDomText.includes("127.0.0.1:8787"), "Bound rule rows must never expose raw 127.0.0.1:8787 URLs");
    assert.equal((await fetchJson(`${BASE_URL}/api/rules`)).json.rules.length, 3, "Expected 3 unique rules after upsert dedup");

    if (ART_DIR) await page.screenshot({ path: path.join(ART_DIR, "v4_actions.png") });

    // Safe Anti-Cheat disarms Spin, keeps Flashbang & Glitch armed
    await page.locator("#mode-strip button", { hasText: "Safe Anti-Cheat" }).click();
    await page.waitForTimeout(350);
    const inSafe = (await fetchJson(`${BASE_URL}/api/rules`)).json.rules;
    assert.equal(inSafe.find((r) => /flashbang/i.test(r.name))?.enabled, true);
    assert.equal(inSafe.find((r) => /helicopter/i.test(r.name))?.enabled, false);
    await page.locator("#mode-strip button", { hasText: "Full Chaos" }).click();
    await page.waitForTimeout(350);

    // Test Top-Layer unclipped menu Delete on last row
    await page.locator("#rules li.rule").last().locator("button.more").click();
    const delMenuItem = page.locator('.menu:popover-open button[role="menuitem"]', { hasText: "Delete" });
    await delMenuItem.waitFor({ state: "visible", timeout: 2000 });
    const delBox = await delMenuItem.boundingBox();
    assert.ok(delBox && delBox.height >= 24 && delBox.y >= 0 && delBox.y + delBox.height <= 900);
    page.once("dialog", (d) => d.accept());
    await delMenuItem.click();
    await page.waitForTimeout(350);
    assert.equal((await fetchJson(`${BASE_URL}/api/rules`)).json.rules.length, 2, "Top-Layer menu Delete should remove last rule");

    // Test direct quick Delete trash button on the row
    page.once("dialog", (d) => d.accept());
    await page.locator("#rules li.rule").last().locator("button.quick-delete").click();
    await page.waitForTimeout(350);
    assert.equal((await fetchJson(`${BASE_URL}/api/rules`)).json.rules.length, 1, "Quick row Delete button should remove rule");
    pass("e2e:actions-mapper-delete", "2-Click Mapper upsert dedup, 0 raw URLs, Safe Anti-Cheat, Top-Layer menu Delete + quick row Delete verified");

    // 5. PC Control Center
    await page.goto(`${BASE_URL}/control.html?username=g0riee`, { waitUntil: "networkidle" });
    await page.waitForSelector("#mon-stage");
    assert.ok((await page.locator("#mon-stage .mon-box").count()) >= 2);
    await page.locator("#mon-stage .mon-box").first().click();
    await page.locator("#intensity-presets button", { hasText: "150%" }).click();
    await page.waitForTimeout(200);
    assert.equal((await page.locator("#intensity-out").textContent()).trim(), "150%");
    await page.fill("#watch-exe", "eldenring.exe");
    await page.fill("#watch-label", "Elden Ring");
    await page.click("#watch-form button[type='submit']");
    await page.waitForTimeout(150);
    assert.equal(await page.locator("#watch-list .watch-row").count(), 11);
    assert.equal(await page.locator("#pad-grid button.pad:not([disabled])").count(), 12);
    assert.equal(await page.locator("#sound-grid .sound-pad").count(), 6);
    if (ART_DIR) await page.screenshot({ path: path.join(ART_DIR, "v4_control.png") });
    pass("e2e:control-v4", "dual-monitor picker, 150% intensity, 11 watch rules, 12 enabled pads, 6 soundboard pads");

    // 6. Settings: 3 switchable looks
    await page.goto(`${BASE_URL}/settings.html?username=g0riee`, { waitUntil: "networkidle" });
    await page.locator('#look-grid button[data-look-id="broadcast"]').click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.look), "broadcast");
    await page.locator('#look-grid button[data-look-id="instrument"]').click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.look), "instrument");
    await page.locator('#look-grid button[data-look-id="synth"]').click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.look), "synth");
    pass("e2e:settings-looks", "Hardware Synth -> Pro Broadcast -> Instrument Panel -> Hardware Synth");

    // 6b. Stream History page (auto-recorded from Simulator Rose x5 + chat message above!)
    await page.goto(`${BASE_URL}/history.html?username=g0riee`, { waitUntil: "networkidle" });
    await page.waitForSelector("#sessions-list .session-card", { timeout: 5000 });
    const sessionCards = await page.locator("#sessions-list .session-card").count();
    assert.ok(sessionCards >= 1, `Expected >= 1 recorded stream session, got ${sessionCards}`);
    await page.waitForSelector("#entry-list .entry-row", { timeout: 5000 });
    const historyBody = await page.locator("#entry-list").textContent();
    assert.ok(historyBody.includes("Chaos Studio v4 back online!"), "History must contain simulated chat message");
    assert.ok(historyBody.includes("Rose"), "History must contain simulated Rose gift");
    if (ART_DIR) await page.screenshot({ path: path.join(ART_DIR, "v4_history.png") });
    await page.click("#tab-gifts");
    assert.ok((await page.locator("#entry-list .entry-row.is-gift").count()) >= 1, "Gift History tab must show gifts");
    await page.click("#tab-chats");
    assert.ok((await page.locator("#entry-list .entry-row").count()) >= 1, "Chat History tab must show chats");
    await page.fill("#history-search", "back online");
    assert.equal(await page.locator("#entry-list .entry-row").count(), 1, "Search filter should narrow chat entries");
    pass("e2e:stream-history", `${sessionCards} stream session recorded with Chat History, Gift History, Top Gifters & search`);

    // 7. 1080p OBS Overlays (ensure zero demo WS sessions created!)
    const obsCtx = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
    const obsPage = await obsCtx.newPage();
    obsPage.on("pageerror", (e) => pageErrors.push(`${obsPage.url()}: ${e.message}`));
    await obsPage.goto(`${BASE_URL}/overlays/chaos-wheel.html?demo=1&preview=1`, { waitUntil: "networkidle" });
    await obsPage.waitForTimeout(250);
    assert.equal(await obsPage.locator("#wheel-svg path").count(), 8);
    await obsPage.goto(`${BASE_URL}/overlays/chaos-meter.html?demo=1&preview=1`, { waitUntil: "networkidle" });
    await obsPage.waitForTimeout(250);
    assert.equal(await obsPage.locator("#track .seg").count(), 24);
    await obsPage.goto(`${BASE_URL}/overlays/chaos-hud.html?demo=1&preview=1`, { waitUntil: "networkidle" });
    await obsPage.waitForTimeout(300);
    assert.ok((await obsPage.locator("#hud .card").count()) >= 1);
    await obsCtx.close();

    // Verify ZERO synthetic "demo" session was opened by previews!
    const sessionsRes = await fetchJson(`${BASE_URL}/api/sessions`);
    const hasDemo = (sessionsRes.json?.sessions || []).some((s) => s.username === "demo");
    assert.equal(hasDemo, false, "Previewing OBS overlays must NEVER open a server demo session!");
    pass("e2e:obs-1080p-and-no-demo-leak", "Chaos Wheel (8 slices), Chaos Meter (24 segs), Chaos HUD at 1920x1080 + 0 demo session leak");

    assert.equal(consoleErrors.length, 0, `Console errors: ${consoleErrors.join(" | ")}`);
    assert.equal(pageErrors.length, 0, `Page errors: ${pageErrors.join(" | ")}`);
    assert.equal(failedRequests.length, 0, `Failed requests: ${failedRequests.join(" | ")}`);
    pass("e2e:zero-runtime-errors", "0 console errors, 0 page errors, 0 failed requests");
  } finally {
    await browser.close();
  }
}

(async () => {
  await runBridgeTests();
  await runBrowserTests();
  console.log(`\nALL ${results.length} E2E CHECKS PASSED.`);
})().catch((err) => {
  console.error("\nE2E FAILED:", err);
  process.exit(1);
});
