// oe-full：透過公開網址以 headless Chromium 驗證「完整 OpenELIS + 數位員工」
// 用法：PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright FULL_URL=<公開網址> node verify_full.mjs
// 帳密只從 .creds 讀取，不輸出。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
const HERE = path.dirname(fileURLToPath(import.meta.url));            // deploy/trial-full/verify
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
// Playwright：優先用 repo frontend/node_modules，可用 PLAYWRIGHT_MODULE 指定其他安裝位置
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = process.env.FULL_URL.replace(/\/$/, "");
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
fs.mkdirSync(SHOT, { recursive: true });
// 帳密：環境變數 OE_ADMIN_PASSWORD（與 OE_ADMIN_USER）優先，否則讀本地 gitignored .creds；不輸出。
const credsText = fs.existsSync(path.join(TRIAL_DIR, ".creds")) ? fs.readFileSync(path.join(TRIAL_DIR, ".creds"), "utf8") : "";
const USER = process.env.OE_ADMIN_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "admin";
const PASS = process.env.OE_ADMIN_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 OE_ADMIN_PASSWORD 或本地 .creds"); process.exit(2); }
const SIM_PATIENT_ID = process.env.SIM_PATIENT_ID || "";
const out = [];
const rec = (id, ok, note) => { out.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
page.setDefaultTimeout(60000);
const errors = [];
page.on("pageerror", (e) => errors.push("pageerror: " + String(e).slice(0, 200)));
page.on("response", (r) => { if (r.url().includes("/notifications/stream")) return; if (r.status() >= 500 || r.status() === 502) errors.push(`HTTP ${r.status()} ${r.url().replace(BASE, "").slice(0, 120)}`); });
const apiResponses = [];
page.on("response", async (r) => {
  if (r.url().includes("/rest/digital-employee/chat") && r.request().method() === "POST") {
    try { const j = await r.json(); const a = j.analytics || {}; apiResponses.push({ status: r.status(), q: JSON.parse(r.request().postData() || "{}").message, template: a.template_code, data_source: a.data_source, variant: (a.metrics || {}).variant, rows: (a.table && a.table.rows || a.rows || []).length, sim: (JSON.stringify(j).match(/SIM26-/g) || []).length, err: j.error && j.error.code }); } catch {}
  }
});
const step = async (name, fn) => { try { await fn(); } catch (e) { rec(name, false, "例外: " + String(e).slice(0, 300)); await page.screenshot({ path: `${SHOT}/ERR_${name}.png` }).catch(() => {}); } };

// 1) 登入頁 → 登入 → 首頁與選單
await step("LOGIN", async () => {
  const r0 = await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${SHOT}/01_oe_login_page.png` });
  rec("LOGIN_PAGE", r0 && r0.ok(), `HTTP ${r0 && r0.status()} title=${await page.title()}；有 #loginName/#password 欄位`);
  await page.locator("#loginName").fill(USER);
  await page.locator("#password").fill(PASS);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(4000);
  const menuBtn = page.locator('button[aria-label*="menu" i], .cds--header__menu-toggle, [data-cy="menuButton"]').first();
  await page.screenshot({ path: `${SHOT}/02_oe_home_after_login.png` });
  let menuOk = false;
  if (await menuBtn.count()) { await menuBtn.click().catch(() => {}); await page.waitForTimeout(1500); menuOk = true; }
  await page.screenshot({ path: `${SHOT}/03_oe_home_menu_open.png` });
  const navText = (await page.locator("nav, .cds--side-nav").allInnerTexts()).join(" | ").replace(/\s+/g, " ").slice(0, 300);
  rec("LOGIN_HOME", !page.url().includes("/login") && /Results/.test(navText) && /Validation/.test(navText) && /Dashboard/.test(await page.locator("main, #root").first().innerText()), `登入後 URL=${page.url().replace(BASE, "")}；選單文字：${navText}`);
  if (menuOk) { await menuBtn.click().catch(() => {}); await page.waitForTimeout(500); }
});

// 2) Widget 出現並打開
await step("WIDGET", async () => {
  const btn = page.locator('[data-testid="de-launcher-btn"]');
  await btn.waitFor({ state: "visible", timeout: 30000 });
  await page.screenshot({ path: `${SHOT}/04_oe_with_widget_launcher.png` });
  await btn.click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
  const wide = page.locator('[data-testid="de-wide-toggle"]'); if (await wide.count()) await wide.click();
  await page.waitForTimeout(2000);
  const offline = await page.locator('[data-testid="de-offline-banner"]').count();
  await page.screenshot({ path: `${SHOT}/05_widget_open_in_oe.png` });
  rec("WIDGET", offline === 0, `面板已在 OE 頁面內開啟；離線橫幅=${offline}`);
});

async function ask(msg) {
  const nb = page.locator('[data-testid="de-new-chat-btn"]');
  if ((await nb.count()) > 0) await nb.first().click();
  await page.locator('[data-testid="de-chat-input"]').fill(msg);
  await page.locator('[data-testid="de-chat-send"]').click();
}
async function askAnalytics(msg) {
  const n = apiResponses.length;
  await ask(msg);
  const t0 = Date.now();
  while (apiResponses.length <= n && Date.now() - t0 < 60000) await page.waitForTimeout(500);
  await page.waitForTimeout(2500);
  return page.locator('[data-testid="de-analytics-block"]').last();
}
// 3) 四個查詢
const queries = [["Q_ABNORMAL_EN", "show abnormal results", "06"], ["Q_OVERDUE_EN", "show overdue tests", "07"], ["Q_ABNORMAL_ZH", "查看異常結果", "08"], ["Q_STAGED_TAT_ZH", "分段 TAT", "09"]];
for (const [id, q, n] of queries) {
  await step(id, async () => {
    if (id === "Q_ABNORMAL_ZH") { const zh = page.locator('[data-testid="de-lang-toggle"]'); if (await zh.count()) { await zh.click(); await page.waitForTimeout(800); } }
    const b = await askAnalytics(q);
    const t = (await b.innerText()).replace(/\s+/g, " ");
    const api = apiResponses.at(-1) || {};
    await b.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${SHOT}/${n}_widget_${id.toLowerCase()}.png` });
    const ok = api.status === 200 && api.data_source === "db" && (t.includes("SIM26-") || /\d/.test(t)) && (id !== "Q_STAGED_TAT_ZH" || api.variant === "staged");
    rec(id, ok, `「${q}」API=${JSON.stringify(api)}；畫面：${t.slice(0, 140)}`);
  });
}
// 5) HITL 排程核准卡
await step("HITL_CARD", async () => {
  await page.locator('[data-testid="de-tab-schedules"]').click();
  await page.locator('[data-testid="de-new-schedule-btn"]').click();
  await page.locator("#de-sch-name").fill("試用：每小時逾期檢驗巡檢");
  await page.locator("#de-sch-template").selectOption("MONITOR_OVERDUE_TESTS");
  await page.locator("#de-sch-cron").fill("0 * * * *");
  await page.locator('[data-testid="de-propose-schedule-btn"]').click();
  const card = page.locator('[data-testid="de-schedules-tab"] [data-testid="de-hitl-card"]').last();
  await card.waitFor({ state: "visible", timeout: 30000 });
  await page.waitForTimeout(1000);
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOT}/10_widget_hitl_card.png` });
  rec("HITL_CARD", await card.isVisible(), `HITL 卡片：${(await card.innerText()).slice(0, 200).replace(/\n/g, " | ")}`);
  const close = page.locator('[data-testid="de-close-btn"]'); if (await close.count()) await close.click();
});
// 4) OE 本身的合成資料畫面：病人結果（SIM 病人）＋ 首頁儀表板
await step("OE_DATA", async () => {
  let ok = false, note = "";
  if (SIM_PATIENT_ID) {
    await page.goto(`${BASE}/PatientResults/${SIM_PATIENT_ID}`, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
    await page.waitForTimeout(6000);
    const body = (await page.locator("main, #root").first().innerText()).replace(/\s+/g, " ");
    await page.screenshot({ path: `${SHOT}/11_oe_patient_results_sim.png`, fullPage: false });
    ok = body.includes("SIM000001") && /ALT|Albumin|Calcium/.test(body);
    note = `Patient History（PatientResults/${SIM_PATIENT_ID}）合成病人 SIM000001 與檢驗項目可見=${ok}；${body.slice(body.indexOf("Patient History"), body.indexOf("Patient History") + 220)}`;
  }
  rec("OE_DATA", ok, note);
});
await step("OE_DASHBOARD_TILE", async () => {
  await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(4000);
  const tile = page.locator("text=Ready For Validation").first();
  const box = tile.locator("xpath=ancestor::*[.//button or .//*[contains(@class,'maximize') or contains(@class,'expand')]][1]");
  const exp = box.locator("button, svg").first();
  await exp.click().catch(async () => { await tile.click(); });
  await page.waitForTimeout(5000);
  const body = (await page.locator("main, #root").first().innerText()).replace(/\s+/g, " ");
  await page.screenshot({ path: `${SHOT}/12_oe_dashboard_ready_for_validation.png` });
  const n = (body.match(/SIM26-|SI-M26-/g) || []).length;
  rec("OE_DASHBOARD_TILE", n > 0, `首頁 Ready For Validation 展開後合成檢體（OE 顯示為 SI-M26-…）筆數=${n}`);
});
rec("ERRORS", errors.length === 0, `5xx/pageerror=${errors.length} ${errors.slice(0, 4).join(" || ")}`);
fs.writeFileSync(path.join(TRIAL_DIR, "logs", "verify_full.json"), JSON.stringify({ base: BASE, at: new Date().toISOString(), results: out, apiResponses, errors }, null, 1));
await browser.close();
