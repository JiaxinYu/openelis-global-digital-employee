// oe-full：數位員工接 Azure OpenAI 後的對話驗收（經公開網址，DEMO 帳號）。
// 中英文各問數題（一般問答、查資料、排程、提醒），確認：沒有 504/5xx、沒有離線橫幅、回答正常、tool-call 有觸發。
// 用法：FULL_URL=<公開網址> DEMO_USER_PASSWORD=...（或 CREDS_FILE=.creds_demo）node verify/verify_azure.mjs；截圖前綴 azure_。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = process.env.FULL_URL.replace(/\/$/, "");
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或 CREDS_FILE"); process.exit(2); }

const out = [];
const rec = (id, ok, note) => { out.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 }, ignoreHTTPSErrors: true })).newPage();
page.setDefaultTimeout(60000);
const bad = [];
page.on("response", (r) => { if (r.status() >= 500 && r.url().includes(new URL(BASE).host)) bad.push(`HTTP ${r.status()} ${r.request().method()} ${r.url().replace(BASE, "").slice(0, 100)}`); });
const chats = [];
page.on("response", async (r) => {
  if (r.url().includes("/rest/digital-employee/chat") && r.request().method() === "POST") {
    let j = {}; try { j = await r.json(); } catch {}
    const a = j.analytics || {}; const pa = j.pending_action || {};
    chats.push({ status: r.status(), keys: Object.keys(j), template: a.template_code, data_source: a.data_source, rows: a.row_count ?? (a.rows || []).length,
      action: pa.action_type, tool: j.tool_name || j.executed_tool, provider: j.provider || (j.llm || {}).provider,
      text: String(j.content || (j.message || {}).content || j.reply || "").slice(0, 160), error: (j.error || {}).code });
  }
});

await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.waitForTimeout(4000);
await page.locator('[data-testid="de-launcher-btn"]').click();
await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
await page.locator('[data-testid="de-wide-toggle"]').click().catch(() => {});
await page.waitForTimeout(4000);
const offline = await page.locator('[data-testid="de-offline-banner"]').count();
await page.screenshot({ path: `${SHOT}/azure_00_panel_online.png` });
rec("ONLINE", offline === 0, offline ? "出現離線橫幅" : "面板開啟、沒有離線橫幅");

const ask = async (n, slug, q, check) => {
  const before = chats.length;
  await page.locator('[data-testid="de-chat-input"]').fill(q);
  await page.locator('[data-testid="de-chat-send"]').click();
  const t0 = Date.now();
  while (chats.length <= before && Date.now() - t0 < 90000) await page.waitForTimeout(500);
  await page.waitForTimeout(2500);
  const c = chats[before] || { status: "timeout" };
  c.seconds = Math.round((Date.now() - t0) / 100) / 10;
  const last = page.locator(".de-msg").last();
  await last.scrollIntoViewIfNeeded().catch(() => {});
  const shown = (await last.innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 200);
  await page.screenshot({ path: `${SHOT}/azure_${String(n).padStart(2, "0")}_${slug}.png` });
  const ok = c.status === 200 && !/HTTP 50\d|offline|離線/i.test(shown) && check(c, shown);
  rec(`Q${n}_${slug}`, ok, `「${q}」→ ${JSON.stringify({ status: c.status, s: c.seconds, template: c.template, rows: c.rows, action: c.action, error: c.error })} 畫面：${shown.slice(0, 140)}`);
  return c;
};

await ask(1, "en_general", "What does turnaround time (TAT) mean in a clinical lab? Answer in two sentences.", (c, s) => s.length > 40 && !c.template && !c.action);
await ask(2, "en_data_query", "Show me abnormal results", (c, s) => c.template === "MONITOR_ABNORMAL_RESULTS" && c.data_source === "db");
await ask(3, "en_schedule", "Schedule a weekly TAT summary report every Monday at 8am", (c) => c.action === "SCHEDULE_CREATE");
await page.locator('[data-testid="de-lang-toggle"]').click().catch(async () => page.locator(".de-lang-btn").click());
await page.waitForTimeout(1500);
await ask(4, "zh_general", "什麼是檢驗的參考區間？請用兩句話說明。", (c, s) => /[\u4e00-\u9fff]/.test(s) && s.length > 20 && !c.template && !c.action);
await ask(5, "zh_data_query", "查詢目前待確認（待驗證）的檢驗結果", (c) => !!c.template && c.data_source === "db");
await ask(6, "zh_reminder", "每天早上9點提醒我有哪些逾期未完成的檢驗", (c) => c.action === "SCHEDULE_CREATE");
// 確認最後一個提醒（HITL；CONFIRM_REMINDER=0 時不確認，避免重跑時重複建立排程），再看排程分頁
try {
  if (process.env.CONFIRM_REMINDER !== "0") {
    await page.locator('[data-testid="de-hitl-confirm-btn"]').last().click();
    await page.waitForTimeout(3000);
    await page.screenshot({ path: `${SHOT}/azure_07_reminder_confirmed.png` });
  }
  await page.locator('[data-testid="de-tab-schedules"]').click();
  await page.waitForTimeout(3000);
  const items = await page.locator('[data-testid="de-schedule-item"]').count();
  const txt = (await page.locator('[data-testid="de-schedules-tab"]').innerText()).replace(/\s+/g, " ");
  await page.screenshot({ path: `${SHOT}/azure_08_schedules_tab.png` });
  rec("REMINDER_SCHEDULED", items > 0 && /MONITOR_OVERDUE_TESTS|0 9 \* \* \*/.test(txt), `排程分頁 ${items} 筆：${txt.slice(0, 160)}`);
} catch (e) { rec("REMINDER_SCHEDULED", false, String(e).slice(0, 200)); }

rec("NO_5XX", bad.length === 0, bad.length ? bad.join(" | ") : "整個流程沒有任何 HTTP 5xx / 504");
await browser.close();
fs.writeFileSync(path.join(LOGS, "verify_azure.json"), JSON.stringify({ base: BASE, at: new Date().toISOString(), results: out, chats, bad }, null, 1));
const failed = out.filter((x) => !x.ok);
console.log(`\n== ${out.length - failed.length}/${out.length} PASS`);
process.exit(failed.length ? 1 : 0);
