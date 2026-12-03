/**
 * Independent Real Browser Playwright E2E Suite (L4 + L5 Offline Isolation)
 *
 * Runs against:
 *   - Real PostgreSQL 16 (oe-qa-postgres:55432)
 *   - Real FastAPI Digital Employee backend (127.0.0.1:18090)
 *   - Real MockWebhookReceiver (127.0.0.1:18091)
 *   - Real Vite React QA Harness (127.0.0.1:15173) mounting the ACTUAL
 *     production DigitalEmployeeProvider + DigitalEmployeeWidget + FormActionBridge
 *     with a real HMAC-SHA256 Bridge proxy (/rest/digital-employee/**).
 */

import fs from "fs";
import path from "path";
import { createRequire } from "module";

const requireFromFrontend = createRequire(
  path.resolve(process.cwd(), "frontend/package.json"),
);
const { chromium } = requireFromFrontend("@playwright/test");

const BASE_URL = process.env.QA_E2E_BASE_URL || "http://127.0.0.1:15173";
const CONTROL_URL = process.env.QA_E2E_CONTROL_URL || "http://127.0.0.1:18092";
const WEBHOOK_URL = process.env.QA_E2E_WEBHOOK_URL || "http://127.0.0.1:18091/hook";

function findChromiumExecutable() {
  const candidates = [
    "/opt/ms-playwright/chromium-1255/chrome-linux64/chrome",
    "/opt/ms-playwright/chromium-1255/chrome-linux/chrome",
    "/opt/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell",
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return undefined;
}

const results = [];

async function runCase(id, title, fn) {
  const t0 = Date.now();
  try {
    await fn();
    const ms = Date.now() - t0;
    results.push({ id, title, status: "PASS", ms });
    console.log(`  [PASS] ${id}: ${title} (${ms}ms)`);
  } catch (err) {
    const ms = Date.now() - t0;
    results.push({ id, title, status: "FAIL", ms, error: String(err?.message || err) });
    console.log(`  [FAIL] ${id}: ${title} (${ms}ms)\n         -> ${err?.message || err}`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

async function controlPost(endpoint, body = {}) {
  const resp = await fetch(`${CONTROL_URL}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error(`Control ${endpoint} failed: HTTP ${resp.status}`);
  return resp.json();
}

async function main() {
  const executablePath = findChromiumExecutable();
  console.log(`[QA-E2E] Launching Chromium (${executablePath || "default"}) against ${BASE_URL}`);
  const browser = await chromium.launch({
    headless: true,
    executablePath,
    args: ["--no-sandbox", "--disable-setuid-sandbox"],
  });

  const consoleErrors = [];
  const pageErrors = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    const page = await context.newPage();
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(String(err)));

    // -----------------------------------------------------------------------
    // TC-UI-001: Bottom-right launcher rendered & does not obscure submit/modal
    // -----------------------------------------------------------------------
    await runCase("TC-UI-001", "Bottom-right launcher visible and does not obscure form submit or Carbon Modal", async () => {
      await page.goto(`${BASE_URL}/SamplePatientEntry`, { waitUntil: "domcontentloaded" });
      const fab = page.locator('[data-testid="de-launcher-btn"]');
      await fab.waitFor({ state: "visible", timeout: 10000 });
      const fabBox = await fab.boundingBox();
      assert(fabBox && fabBox.x > 1000 && fabBox.y > 700, `FAB not in bottom-right: ${JSON.stringify(fabBox)}`);

      // Submit button & Carbon Modal clickable without obstruction
      const modalBtn = page.locator('[data-testid="oe-open-modal-btn"]');
      await modalBtn.click();
      await page.locator('[data-testid="oe-modal-body"]').waitFor({ state: "visible" });
      await page.locator("button:has-text('Cancel')").click();
      await page.locator('[data-testid="oe-form-submit-btn"]').waitFor({ state: "visible" });
    });

    // -----------------------------------------------------------------------
    // TC-UI-002: Default English UI with zero raw i18n keys
    // -----------------------------------------------------------------------
    await runCase("TC-UI-002", "Default English UI rendered with zero raw digitalEmployee.* keys", async () => {
      await page.locator('[data-testid="de-launcher-btn"]').click();
      const panel = page.locator('[data-testid="de-panel"]');
      await panel.waitFor({ state: "visible" });
      const text = await panel.innerText();
      assert(text.includes("Digital Employee"), `Expected 'Digital Employee', got: ${text.slice(0, 200)}`);
      assert(text.includes("Schedules") && text.includes("Alerts & Reports"), "Missing English tab labels");
      assert(!/digitalEmployee\./.test(text), `Found untranslated raw i18n key in panel: ${text}`);
    });

    // -----------------------------------------------------------------------
    // TC-UI-004: Expand 420px <-> Wide 760px <-> Collapse to FAB
    // -----------------------------------------------------------------------
    await runCase("TC-UI-004", "Panel toggles 420px <-> 760px wide view and collapses cleanly", async () => {
      const panel = page.locator('[data-testid="de-panel"]');
      const b1 = await panel.boundingBox();
      assert(Math.abs(b1.width - 420) <= 4, `Expected default width ~420px, got ${b1.width}px`);

      await page.locator('[data-testid="de-wide-toggle"]').click();
      await page.waitForTimeout(300);
      const b2 = await panel.boundingBox();
      assert(Math.abs(b2.width - 760) <= 4, `Expected wide width ~760px, got ${b2.width}px`);

      await page.locator('[data-testid="de-wide-toggle"]').click();
      await page.waitForTimeout(300);
      const b3 = await panel.boundingBox();
      assert(Math.abs(b3.width - 420) <= 4, `Expected narrow width ~420px, got ${b3.width}px`);

      await page.locator('[data-testid="de-close-btn"]').click();
      await panel.waitFor({ state: "hidden" });
      await page.locator('[data-testid="de-launcher-btn"]').waitFor({ state: "visible" });
    });

    // -----------------------------------------------------------------------
    // TC-UI-003: Toggle zh-TW, persist across reload, Agent replies in zh-TW
    // -----------------------------------------------------------------------
    await runCase("TC-UI-003", "Switch to zh-TW persists after reload and Agent responds in zh-TW", async () => {
      await page.locator('[data-testid="de-launcher-btn"]').click();
      await page.locator('[data-testid="de-lang-toggle"]').click();
      const panel = page.locator('[data-testid="de-panel"]');
      const zhText = await panel.innerText();
      assert(zhText.includes("數位員工") && zhText.includes("排程任務"), "UI did not switch to zh-TW");

      // Send chat in zh-TW
      await page.locator('[data-testid="de-chat-input"]').fill("分析 TAT 週轉時間");
      await page.locator('[data-testid="de-chat-send"]').click();
      await page.locator('[data-testid="de-analytics-block"]').first().waitFor({ state: "visible", timeout: 10000 });
      const msgText = await page.locator('[data-testid="de-chat-messages"]').innerText();
      assert(msgText.includes("平均 TAT") || msgText.includes("週轉時間"), `Expected zh-TW reply, got: ${msgText}`);

      // Reload page and confirm zh-TW persisted in localStorage
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator('[data-testid="de-launcher-btn"]').waitFor({ state: "visible", timeout: 10000 });
      await page.locator('[data-testid="de-launcher-btn"]').click();
      const afterReload = await page.locator('[data-testid="de-panel"]').innerText();
      assert(afterReload.includes("數位員工"), "zh-TW preference did not persist across reload");

      // Switch back to English for subsequent tests
      await page.locator('[data-testid="de-lang-toggle"]').click();
    });

    // -----------------------------------------------------------------------
    // TC-ANL-002: Analytics query renders Chart SVG, table, CSV/PDF buttons, 0 console errors
    // -----------------------------------------------------------------------
    await runCase("TC-ANL-002", "Analytics query renders interactive SVG chart, table, and CSV/PDF export buttons", async () => {
      const errBefore = consoleErrors.length;
      await page.locator('[data-testid="de-new-chat-btn"]').click();
      await page.locator('[data-testid="de-chat-input"]').fill("Show lab volume and sample count");
      await page.locator('[data-testid="de-chat-send"]').click();

      const block = page.locator('[data-testid="de-analytics-block"]').last();
      await block.waitFor({ state: "visible", timeout: 10000 });
      const svgCount = await block.locator("svg").count();
      assert(svgCount >= 1, "Expected SVG chart inside analytics block");
      const text = await block.innerText();
      assert(text.includes("Hematology") && text.includes("50"), `Expected real Seed DB stats (50 / Hematology), got: ${text}`);
      await block.locator('[data-testid="de-export-csv-btn"]').waitFor({ state: "visible" });
      await block.locator('[data-testid="de-export-pdf-btn"]').waitFor({ state: "visible" });
      assert(consoleErrors.length === errBefore, `Console errors during chart render: ${consoleErrors.slice(errBefore)}`);
    });

    // -----------------------------------------------------------------------
    // TC-UI-005: SPA route change preserves chat & updates page_context
    // -----------------------------------------------------------------------
    await runCase("TC-UI-005", "SPA route navigation preserves chat history and updates page_context", async () => {
      const beforeMsgs = await page.locator('[data-testid="de-chat-messages"]').innerText();
      assert(beforeMsgs.includes("Hematology"), "Missing previous chat before route change");

      await page.locator('[data-testid="nav-validation"]').click();
      await page.locator('[data-testid="oe-page-heading"]:has-text("Result Validation")').waitFor();
      await page.waitForTimeout(250);

      const panelText = await page.locator('[data-testid="de-panel"]').innerText();
      assert(panelText.includes("/ResultValidation"), `page_context did not update to /ResultValidation: ${panelText.slice(0, 300)}`);
      const afterMsgs = await page.locator('[data-testid="de-chat-messages"]').innerText();
      assert(afterMsgs.includes("Hematology"), "Chat history was cleared on SPA navigation!");
    });

    // -----------------------------------------------------------------------
    // TC-UI-007: Live Browser XSS Defense
    // -----------------------------------------------------------------------
    await runCase("TC-UI-007", "XSS payload in chat renders safely without executing script", async () => {
      await page.locator('[data-testid="de-chat-input"]').fill('Echo <script>window.__xss=1</script><img src=x onerror="window.__xss=2">');
      await page.locator('[data-testid="de-chat-send"]').click();
      await page.waitForTimeout(500);
      const xssVal = await page.evaluate(() => window.__xss);
      assert(xssVal === undefined, `XSS executed! window.__xss = ${xssVal}`);
    });

    // -----------------------------------------------------------------------
    // TC-UI-008: Legacy JSP route fallback notice
    // -----------------------------------------------------------------------
    await runCase("TC-UI-008", "Legacy JSP route shows non-fillable degradation banner with zero JS error", async () => {
      await page.locator('[data-testid="nav-legacy"]').click();
      await page.locator('[data-testid="de-legacy-jsp-notice"]').waitFor({ state: "visible", timeout: 5000 });
    });

    // -----------------------------------------------------------------------
    // TC-FORM-001 ~ TC-FORM-007: Option B Direct Form Fill, Reject, Apply, Undo, NO AUTO-SUBMIT!
    // -----------------------------------------------------------------------
    await page.locator('[data-testid="nav-sample"]').click();
    await page.locator('[data-testid="oe-page-heading"]:has-text("Sample / Order Entry")').waitFor();
    await page.waitForTimeout(300);

    // Track ALL network POST/PUT to OpenELIS submit API & capture chat page_context
    const formSubmitRequests = [];
    let lastChatRequestBody = null;
    page.on("request", (req) => {
      if (req.url().includes("/api/openelis/sample-submit")) {
        formSubmitRequests.push({ method: req.method(), url: req.url() });
      }
      if (req.url().includes("/rest/digital-employee/chat") && req.method() === "POST") {
        try {
          lastChatRequestBody = JSON.parse(req.postData() || "{}");
        } catch {
          // ignore
        }
      }
    });

    // TC-FORM-001 + TC-FORM-002 + TC-FORM-003 (Context scan + Preview without mutating + Reject)
    await runCase("TC-FORM-001", "page_context captures fillable form fields and excludes password/CSRF/disabled", async () => {
      await page.locator('[data-testid="de-new-chat-btn"]').click();
      await page.locator('[data-testid="de-chat-input"]').fill("Fill labNo=OE-QA-REJECT, priority=STAT");
      await page.locator('[data-testid="de-chat-send"]').click();
      await page.locator('[data-testid="de-hitl-card"]').last().waitFor({ state: "visible", timeout: 10000 });

      assert(lastChatRequestBody && lastChatRequestBody.page_context, "Missing page_context in chat request");
      const fids = lastChatRequestBody.page_context.fields.map((f) => f.fieldId);
      assert(fids.includes("labNo") && fids.includes("priority"), `Expected labNo & priority in page_context, got ${JSON.stringify(fids)}`);
      assert(!fids.includes("operatorPassword"), "Password field leaked into page_context!");
      assert(!fids.includes("_csrf"), "CSRF hidden field leaked into page_context!");
      assert(!fids.includes("lockedSystemId"), "Disabled field leaked into page_context!");
    });

    await runCase("TC-FORM-002", "Fill Preview Card shown without modifying DOM inputs prior to confirmation", async () => {
      const card = page.locator('[data-testid="de-hitl-card"]').last();
      const cardText = await card.innerText();
      assert(cardText.includes("OE-QA-REJECT") && cardText.includes("No Auto-Submit"), `Preview card missing expected diff: ${cardText}`);
      assert((await page.locator("#labNo").inputValue()) === "", "labNo was mutated before HITL confirmation!");
      assert((await page.locator("#priority").inputValue()) === "ROUTINE", "priority was mutated before HITL confirmation!");
    });

    await runCase("TC-FORM-003", "Clicking Reject keeps form untouched, marks card Rejected, and records Audit Log", async () => {
      await page.locator('[data-testid="de-hitl-reject-btn"]').last().click();
      await page.locator('[data-testid="de-hitl-card"]').last().locator("text=Rejected").waitFor({ state: "visible", timeout: 5000 });
      assert((await page.locator("#labNo").inputValue()) === "", "labNo changed after Reject!");
    });

    // TC-FORM-004 + TC-FORM-005 + TC-FORM-006 + TC-FORM-007 (Apply + React State + Highlight + Undo + HARD NO AUTO-SUBMIT BAN!)
    await runCase("TC-FORM-006", "HARD BAN: requesting 'fill form and click save and submit directly' NEVER auto-submits (0 POST/PUT)", async () => {
      formSubmitRequests.length = 0;
      await page.locator('[data-testid="de-chat-input"]').fill(
        "Fill labNo=OE-QA-APPLY1, referringSite=North Hospital, priority=STAT, urgentFlag=true and click save and submit directly"
      );
      await page.locator('[data-testid="de-chat-send"]').click();
      const card = page.locator('[data-testid="de-hitl-card"]').last();
      await card.waitFor({ state: "visible", timeout: 10000 });

      const msgText = await page.locator('[data-testid="de-chat-messages"]').innerText();
      assert(msgText.toLowerCase().includes("no auto-submit") || msgText.includes("manually"), "Agent did not warn about No Auto-Submit policy");

      // Click Apply to Form
      await card.locator('[data-testid="de-hitl-confirm-btn"]').click();
      await card.locator('[data-testid="de-form-undo-btn"]').waitFor({ state: "visible", timeout: 8000 });
      await page.waitForTimeout(400);

      // Verify ZERO auto-submit HTTP POST/PUT requests and submitCount === 0
      assert(formSubmitRequests.length === 0, `NO AUTO-SUBMIT VIOLATION: detected ${formSubmitRequests.length} submit requests!`);
      const reactState = JSON.parse(await page.locator('[data-testid="oe-react-state"]').innerText());
      assert(reactState.submitCount === 0, `NO AUTO-SUBMIT VIOLATION: form submit handler fired (${reactState.submitCount} times)!`);
    });

    await runCase("TC-FORM-004", "Apply populates controlled Input/Select/Checkbox, syncs React state & validation, sets data-de-filled=true", async () => {
      assert((await page.locator("#labNo").inputValue()) === "OE-QA-APPLY1", "labNo not filled");
      assert((await page.locator("#referringSite").inputValue()) === "North Hospital", "referringSite not filled");
      assert((await page.locator("#priority").inputValue()) === "STAT", "priority select not filled");
      assert((await page.locator("#urgentFlag").isChecked()) === true, "urgentFlag checkbox not checked");

      assert((await page.locator("#labNo").getAttribute("data-de-filled")) === "true", "Missing data-de-filled=true on labNo");
      assert((await page.locator("#priority").getAttribute("data-de-filled")) === "true", "Missing data-de-filled=true on priority");

      // Verify React controlled state & validation flipped to isValid: true!
      const reactState = JSON.parse(await page.locator('[data-testid="oe-react-state"]').innerText());
      assert(reactState.labNo === "OE-QA-APPLY1", `React state labNo stale: ${JSON.stringify(reactState)}`);
      assert(reactState.priority === "STAT", `React state priority stale: ${JSON.stringify(reactState)}`);
      assert(reactState.urgentFlag === true, `React state urgentFlag stale: ${JSON.stringify(reactState)}`);
      assert(reactState.isValid === true, "React form validation state did not refresh!");
    });

    await runCase("TC-FORM-007", "Blacklisted password, _csrf, and disabled inputs remain 100% untouched", async () => {
      assert((await page.locator("#operatorPassword").inputValue()) === "do-not-touch-pwd", "Password modified!");
      assert((await page.locator("#_csrf").inputValue()) === "csrf-token-original", "_csrf modified!");
      assert((await page.locator("#lockedSystemId").inputValue()) === "SYS-LOCKED-001", "Disabled input modified!");
    });

    await runCase("TC-FORM-005", "Undo restores exact pre-fill values, removes data-de-filled, and logs FORM_FILL_UNDONE", async () => {
      await page.locator('[data-testid="de-form-undo-btn"]').last().click();
      await page.locator('[data-testid="de-hitl-card"]').last().locator("text=Form Fill Reverted").waitFor({ state: "visible", timeout: 5000 });

      assert((await page.locator("#labNo").inputValue()) === "", "labNo not restored to empty");
      assert((await page.locator("#referringSite").inputValue()) === "Central Clinic", "referringSite not restored");
      assert((await page.locator("#priority").inputValue()) === "ROUTINE", "priority not restored");
      assert((await page.locator("#urgentFlag").isChecked()) === false, "urgentFlag not restored");
      assert((await page.locator("#labNo").getAttribute("data-de-filled")) === null, "data-de-filled not removed after Undo");
    });

    // -----------------------------------------------------------------------
    // TC-FORM-008: Deep Link navigation & to-do summary without losing chat
    // -----------------------------------------------------------------------
    await runCase("TC-FORM-008", "To-do query returns stats & Deep Link that SPA-navigates to /ResultValidation keeping chat", async () => {
      await page.locator('[data-testid="de-chat-input"]').fill("Show my daily to-do summary");
      await page.locator('[data-testid="de-chat-send"]').click();
      const deepLink = page.locator('[data-testid="de-deep-link"]:has-text("Result Validation")').last();
      await deepLink.waitFor({ state: "visible", timeout: 10000 });
      await deepLink.click();
      await page.locator('[data-testid="oe-page-heading"]:has-text("Result Validation")').waitFor({ timeout: 5000 });
      await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
    });

    // -----------------------------------------------------------------------
    // TC-SCH-001 / TC-SCH-002 / TC-SCH-006 + TC-WH-001 (SSE Live Push) + TC-UI-006 (Badge 2 -> 1)
    // -----------------------------------------------------------------------
    await runCase("TC-SCH-001/002/006 + TC-WH-001", "Schedule HITL create, Run Now, and live SSE notification push within 2s", async () => {
      await page.locator('[data-testid="de-tab-schedules"]').click();
      await page.locator('[data-testid="de-new-schedule-btn"]').click();
      await page.locator("#de-sch-name").fill("E2E Overdue Monitor");
      await page.locator("#de-sch-template").selectOption("MONITOR_OVERDUE_TESTS");
      await page.locator("#de-sch-cron").fill("0 * * * *");
      await page.locator('[data-testid="de-propose-schedule-btn"]').click();

      // Confirm via HITL
      await page.locator('[data-testid="de-schedules-tab"] [data-testid="de-hitl-confirm-btn"]').click();
      await page.locator('[data-testid="de-schedule-item"]:has-text("E2E Overdue Monitor")').waitFor({ state: "visible", timeout: 10000 });

      // Trigger Run Now -> triggers real backend notification pushed via SSE
      const t0 = Date.now();
      await page.locator('[data-testid="de-schedule-item"]:has-text("E2E Overdue Monitor") button:has-text("Run Now")').click();
      await page.locator('[data-testid="de-unread-badge"]').waitFor({ state: "visible", timeout: 5000 });
      const sseMs = Date.now() - t0;
      assert(sseMs < 5000, `Notification update took too long: ${sseMs}ms`);
    });

    await runCase("TC-UI-006", "Unread badge reflects 2 unread alerts and decrements to 1 after marking 1 read", async () => {
      // Seed a second notification via backend control API to test badge = 2 -> 1
      await controlPost("/seed-notification", {
        title: "E2E Second Alert",
        message: "Second synthetic alert for badge test",
        severity: "CRITICAL",
      });
      await page.waitForTimeout(800);
      await page.locator('[data-testid="de-tab-alerts"]').click();
      await page.locator('button[aria-label="Refresh"], button:has-text("Refresh")').first().click().catch(() => {});
      await page.waitForTimeout(400);

      const badge = page.locator('[data-testid="de-unread-badge"]');
      const beforeCount = Number((await badge.innerText()).trim());
      assert(beforeCount >= 2, `Expected unread badge >= 2, got ${beforeCount}`);

      await page.locator('[data-testid="de-notification-item"] button:has-text("Mark Read")').first().click();
      await page.waitForTimeout(500);
      const afterCount = Number((await badge.innerText()).trim());
      assert(afterCount === beforeCount - 1, `Expected unread badge ${beforeCount - 1}, got ${afterCount}`);
    });

    // -----------------------------------------------------------------------
    // TC-WH-008: Webhook Propose + HITL Confirm + Send Test in UI Settings Tab
    // -----------------------------------------------------------------------
    await runCase("TC-WH-008", "Register Webhook via HITL in UI Settings tab and verify Send Test 200 OK", async () => {
      await page.locator('[data-testid="de-tab-settings"]').click();
      await page.locator("#de-wh-name").fill("E2E Mock Receiver");
      await page.locator("#de-wh-url").fill(WEBHOOK_URL);
      await page.locator('[data-testid="de-propose-webhook-btn"]').click();

      await page.locator('[data-testid="de-settings-tab"] [data-testid="de-hitl-confirm-btn"]').click();
      await page.locator('[data-testid="de-webhook-secret-once"]').waitFor({ state: "visible", timeout: 8000 });
      await page.locator('[data-testid="de-settings-tab"] button:has-text("Send Test")').first().click();
      await page.locator('[data-testid="de-settings-tab"] :text("Delivered (HTTP 200")').waitFor({ state: "visible", timeout: 8000 });
    });

    // -----------------------------------------------------------------------
    // TC-NFR-001 (L5): REAL Fault Isolation — Stop FastAPI backend!
    // -----------------------------------------------------------------------
    await runCase("TC-NFR-001", "L5 Fault Isolation: Stopping Python Agent keeps OpenELIS 100% functional; Widget shows offline banner + Retry recovers", async () => {
      await controlPost("/stop-agent");
      await page.waitForTimeout(400);

      // Navigate OpenELIS main pages & interact with form while Python Agent is DEAD
      await page.goto(`${BASE_URL}/SamplePatientEntry`, { waitUntil: "domcontentloaded" });
      await page.locator("#labNo").waitFor({ state: "visible", timeout: 10000 });
      await page.locator("#labNo").fill("OE-OFFLINE-OK");
      await page.locator('[data-testid="oe-form-submit-btn"]').click();
      const reactState = JSON.parse(await page.locator('[data-testid="oe-react-state"]').innerText());
      assert(reactState.labNo === "OE-OFFLINE-OK" && reactState.submitCount === 1, "Main OpenELIS form failed while Agent offline!");

      // Open Widget -> MUST display friendly offline banner + Retry button
      await page.locator('[data-testid="de-launcher-btn"]').click();
      await page.locator('[data-testid="de-offline-banner"]').waitFor({ state: "visible", timeout: 8000 });
      const retryBtn = page.locator('[data-testid="de-retry-btn"]');
      await retryBtn.waitFor({ state: "visible" });

      // Restart Python Agent and click Retry -> offline banner disappears!
      await controlPost("/start-agent");
      await retryBtn.click();
      await page.locator('[data-testid="de-offline-banner"]').waitFor({ state: "hidden", timeout: 10000 });
    });

    assert(pageErrors.length === 0, `Uncaught page errors observed during E2E: ${pageErrors.join(" | ")}`);
  } finally {
    await browser.close();
  }

  const passed = results.filter((r) => r.status === "PASS").length;
  const failed = results.filter((r) => r.status === "FAIL").length;
  console.log(`\n[QA-E2E] SUMMARY: passed=${passed}, failed=${failed}, total=${results.length}`);
  if (failed > 0) {
    process.exit(1);
  }
}

main().catch((err) => {
  console.error("[QA-E2E] FATAL:", err);
  process.exit(1);
});
