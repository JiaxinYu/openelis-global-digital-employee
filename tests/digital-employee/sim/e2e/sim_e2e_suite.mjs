// 開發者自測（sim E2E，非 QA 驗收）：SIM-E2E-01/02 — 以 labsim 合成資料，經既有 Digital Employee Widget（既有 harness 的 React 頁面）端到端跑 2 個人物誌情境。
// 既有 e2e_suite.mjs（20 項）完全不動；本檔另跑。截圖與 trace 存到 SIM_SHOT_DIR，檔名以 E2E_ 開頭。
import fs from "fs";
import path from "path";
import { createRequire } from "module";

const FRONTEND = process.env.SIM_FRONTEND_ROOT || "/workspace/repos/openelis-global-digital-employee/frontend";
const { chromium } = createRequire(path.resolve(FRONTEND, "package.json"))("@playwright/test");
const BASE_URL = process.env.QA_E2E_BASE_URL || "http://127.0.0.1:15173";
const SHOT = process.env.SIM_SHOT_DIR;
const EXPECT = JSON.parse(process.env.SIM_EXPECT || "{}");
const RESULTS = process.env.SIM_E2E_RESULTS;
fs.mkdirSync(SHOT, { recursive: true });

const results = [];
function assert(c, m) { if (!c) throw new Error(m); }
async function runCase(id, title, fn) {
  const t0 = Date.now();
  try { await fn(); results.push({ id, title, status: "PASS", ms: Date.now() - t0 }); console.log(`  [PASS] ${id}: ${title}`); }
  catch (e) { results.push({ id, title, status: "FAIL", ms: Date.now() - t0, error: String(e?.message || e) }); console.log(`  [FAIL] ${id}: ${title}\n         -> ${e?.message || e}`); }
}
async function openWidget(page) {
  await page.goto(`${BASE_URL}/SamplePatientEntry`, { waitUntil: "domcontentloaded" });
  const fab = page.locator('[data-testid="de-launcher-btn"]');
  await fab.waitFor({ state: "visible", timeout: 10000 });
  await fab.click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
  await page.locator('[data-testid="de-wide-toggle"]').click();   // 寬版（760px）方便截圖
}
async function ask(page, msg) {
  const nb = page.locator('[data-testid="de-new-chat-btn"]');
  if ((await nb.count()) > 0) await nb.click();   // 新對話按鈕只在已有訊息時才出現
  await page.locator('[data-testid="de-chat-input"]').fill(msg);
  await page.locator('[data-testid="de-chat-send"]').click();
  const block = page.locator('[data-testid="de-analytics-block"]').last();
  await block.waitFor({ state: "visible", timeout: 15000 });
  return block;
}

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox", "--disable-setuid-sandbox"] });
const consoleErrors = [];
try {
  // ---------------- SIM-E2E-01：U1 檢驗技師（Results）看擬真資料 ----------------
  {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, extraHTTPHeaders: { "x-qa-persona": "U1" } });
    await ctx.tracing.start({ screenshots: true, snapshots: true, sources: false });
    const page = await ctx.newPage();
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push("U1: " + m.text()); });
    page.on("pageerror", (e) => consoleErrors.push("U1 pageerror: " + e));
    await openWidget(page);
    await runCase("SIM-E2E-01a", "U1 問「show abnormal results」：表格＋圖表可見，內容為 labsim 異常結果（含 oracle 前 3 筆）", async () => {
      const before = consoleErrors.length;
      const block = await ask(page, "show abnormal results");
      assert((await block.locator("svg").count()) >= 1, "no SVG chart");
      const text = await block.innerText();
      assert(text.includes("SIM26-"), `no SIM26- accession in table: ${text.slice(0, 300)}`);
      const miss = EXPECT.abnormal_top.filter((a) => !text.includes(a));
      assert(miss.length === 0, `oracle abnormal accessions missing from UI: ${miss}`);
      assert(!/DEMO DATA|示範資料/.test(await page.locator('[data-testid="de-panel"]').innerText()), "demo-data banner shown");
      assert(consoleErrors.length === before, `console errors: ${consoleErrors.slice(before)}`);
      await page.screenshot({ path: path.join(SHOT, "E2E_01_abnormal_results.png") });
      await block.scrollIntoViewIfNeeded();
      await block.screenshot({ path: path.join(SHOT, "E2E_01_abnormal_results_table.png") });
    });
    await runCase("SIM-E2E-01b", "U1 問「overdue tests」：表格可見，內容為 labsim 逾時檢驗（含 oracle 前 3 筆）", async () => {
      const before = consoleErrors.length;
      const block = await ask(page, "overdue tests");
      const text = await block.innerText();
      const miss = EXPECT.overdue_top.filter((a) => !text.includes(a));
      assert(text.includes("SIM26-") && miss.length === 0, `overdue accessions missing: ${miss}; ${text.slice(0, 200)}`);
      assert(consoleErrors.length === before, `console errors: ${consoleErrors.slice(before)}`);
      await page.screenshot({ path: path.join(SHOT, "E2E_01_overdue_tests.png") });
      await block.scrollIntoViewIfNeeded();
      await block.screenshot({ path: path.join(SHOT, "E2E_01_overdue_tests_table.png") });
    });
    await ctx.tracing.stop({ path: path.join(SHOT, "E2E_01_trace.zip") });
    await ctx.close();
  }
  // ---------------- SIM-E2E-02：U2 主管 HITL 排程（Reject 與 Confirm） ----------------
  {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, extraHTTPHeaders: { "x-qa-persona": "U2" } });
    await ctx.tracing.start({ screenshots: true, snapshots: true, sources: false });
    const page = await ctx.newPage();
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push("U2: " + m.text()); });
    page.on("pageerror", (e) => consoleErrors.push("U2 pageerror: " + e));
    await openWidget(page);
    await page.locator('[data-testid="de-tab-schedules"]').click();
    const propose = async (name) => {
      await page.locator('[data-testid="de-new-schedule-btn"]').click();
      await page.locator("#de-sch-name").fill(name);
      await page.locator("#de-sch-template").selectOption("MONITOR_OVERDUE_TESTS");
      await page.locator("#de-sch-cron").fill("0 * * * *");
      await page.locator('[data-testid="de-propose-schedule-btn"]').click();
      await page.locator('[data-testid="de-schedules-tab"] [data-testid="de-hitl-card"]').last().waitFor({ state: "visible", timeout: 10000 });
    };
    await runCase("SIM-E2E-02a", "U2 提案排程 → HITL 卡片 → Reject：排程未建立、卡片標示已拒絕", async () => {
      await propose("SIM E2E Reject Me");
      await page.screenshot({ path: path.join(SHOT, "E2E_02_hitl_card_proposed.png") });
      await page.locator('[data-testid="de-schedules-tab"] [data-testid="de-hitl-reject-btn"]').click();
      await page.locator('[data-testid="de-hitl-card"].de-hitl-card--rejected').first().waitFor({ state: "visible", timeout: 10000 });
      assert((await page.locator('[data-testid="de-schedule-item"]:has-text("SIM E2E Reject Me")').count()) === 0, "rejected schedule must not exist");
      await page.screenshot({ path: path.join(SHOT, "E2E_02_after_reject.png") });
    });
    await runCase("SIM-E2E-02b", "U2 再提案 → Confirm：排程出現；Run Now → 通知未讀紅點", async () => {
      await propose("SIM E2E Overdue Monitor");
      await page.locator('[data-testid="de-schedules-tab"] [data-testid="de-hitl-card"]:not(.de-hitl-card--rejected) [data-testid="de-hitl-confirm-btn"]').click();
      const item = page.locator('[data-testid="de-schedule-item"]:has-text("SIM E2E Overdue Monitor")');
      await item.waitFor({ state: "visible", timeout: 10000 });
      await page.screenshot({ path: path.join(SHOT, "E2E_02_after_confirm.png") });
      await item.locator('button:has-text("Run Now")').click();
      await page.locator('[data-testid="de-unread-badge"]').waitFor({ state: "visible", timeout: 8000 });
      await page.screenshot({ path: path.join(SHOT, "E2E_02_notification_badge.png") });
    });
    await ctx.tracing.stop({ path: path.join(SHOT, "E2E_02_trace.zip") });
    await ctx.close();
  }
} finally {
  await browser.close();
}
const failed = results.filter((r) => r.status !== "PASS").length;
fs.writeFileSync(RESULTS, JSON.stringify({ results, consoleErrors }, null, 1));
console.log(`[SIM-E2E] SUMMARY: passed=${results.length - failed}, failed=${failed}, total=${results.length}, consoleErrors=${consoleErrors.length}`);
process.exit(failed || consoleErrors.length ? 1 : 0);
