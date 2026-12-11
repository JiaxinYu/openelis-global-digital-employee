// oe-full：預設語言驗收（經公開網址）。瀏覽器 locale = zh-CN / zh-TW / ja-JP 開登入頁都要是英文；astai2026 登入後首頁英文；Widget 中英文查詢正常。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
import { setOeLocale } from "./lib_locale.mjs";
const HERE = path.dirname(fileURLToPath(import.meta.url));            // deploy/trial-full/verify
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
// Playwright：優先用 repo frontend/node_modules，可用 PLAYWRIGHT_MODULE 指定其他安裝位置
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = process.env.FULL_URL.replace(/\/$/, "");
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
fs.mkdirSync(SHOT, { recursive: true });
// 帳密：環境變數 DEMO_USER_PASSWORD（與 DEMO_USER）優先，否則讀本地 gitignored .creds_demo；不輸出。
const credsText = fs.existsSync(path.join(TRIAL_DIR, ".creds_demo")) ? fs.readFileSync(path.join(TRIAL_DIR, ".creds_demo"), "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或本地 .creds_demo"); process.exit(2); }
const out = [];
const rec = (id, ok, note) => { out.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const ZH_SIMPLIFIED = ["登录", "用户名", "更改密码", "密码"];
const pageText = async (page) => (await page.locator("body").innerText()).replace(/\s+/g, " ");
const chats = [];

async function openLogin(locale, shot) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, locale });
  const page = await ctx.newPage();
  page.setDefaultTimeout(60000);
  page.on("response", async (r) => {
    if (r.url().includes("/rest/digital-employee/chat") && r.request().method() === "POST") {
      try { const j = await r.json(); const a = j.analytics || {}; chats.push({ status: r.status(), q: JSON.parse(r.request().postData() || "{}").message, template: a.template_code, data_source: a.data_source }); } catch {}
    }
  });
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.waitForTimeout(3000);
  const t = await pageText(page);
  const ls = await page.evaluate(() => ({ locale: localStorage.getItem("locale"), nav: navigator.language }));
  await page.screenshot({ path: `${SHOT}/${shot}` });
  const en = /\bLogin\b/.test(t) && /Username/i.test(t);
  const zh = ZH_SIMPLIFIED.some((w) => t.includes(w));
  rec(`LOGIN_${locale}`, en && !zh && ls.locale === "en", `瀏覽器 locale=${locale}（navigator.language=${ls.nav}）→ localStorage.locale=${ls.locale}；登入頁有 Login/Username=${en}，有簡體字樣=${zh}；片段：${t.slice(t.indexOf("Login") - 20, t.indexOf("Login") + 120)}`);
  return { ctx, page };
}

for (const [loc, n] of [["zh-CN", "01"], ["zh-TW", "02"], ["ja-JP", "03"]]) {
  try { const { ctx } = await openLogin(loc, `astai_locale_${n}_login_${loc}.png`); await ctx.close(); }
  catch (e) { rec(`LOGIN_${loc}`, false, "例外: " + String(e).slice(0, 200)); }
}

// 也測「瀏覽器曾存過中文 locale」的情況
try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, locale: "zh-CN" });
  await ctx.addInitScript(() => { try { if (!sessionStorage.getItem("seeded")) { localStorage.setItem("locale", "zh"); sessionStorage.setItem("seeded", "1"); } } catch {} });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.waitForTimeout(2500);
  const t = await pageText(page);
  await page.screenshot({ path: `${SHOT}/astai_locale_04_login_prev_zh_stored.png` });
  rec("LOGIN_PREV_STORED_ZH", /\bLogin\b/.test(t) && !ZH_SIMPLIFIED.some((w) => t.includes(w)), "localStorage 事先存了 zh，重開後仍為英文=" + (/\bLogin\b/.test(t) && !ZH_SIMPLIFIED.some((w) => t.includes(w))));
  await ctx.close();
} catch (e) { rec("LOGIN_PREV_STORED_ZH", false, "例外: " + String(e).slice(0, 200)); }

// astai2026 登入（zh-CN 瀏覽器）
try {
  const { ctx, page } = await openLogin("zh-CN", "astai_locale_05_login_before_demo_login.png");
  await page.locator("#loginName").fill(USER);
  await page.locator("#password").fill(PASS);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(4000);
  const t = await pageText(page);
  await page.screenshot({ path: `${SHOT}/astai_locale_06_home_after_login.png` });
  rec("HOME_EN", /Dashboard/.test(t) && /In Progress/.test(t) && !/仪表板|进行中|儀表板/.test(t), `登入後首頁英文=${/Dashboard/.test(t) && /In Progress/.test(t)}；片段：${t.slice(0, 200)}`);

  await page.locator('[data-testid="de-launcher-btn"]').click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
  const wide = page.locator('[data-testid="de-wide-toggle"]'); if (await wide.count()) await wide.click();
  await page.waitForTimeout(1500);
  async function ask(msg) {
    const nb = page.locator('[data-testid="de-new-chat-btn"]');
    if ((await nb.count()) > 0) await nb.first().click();
    await page.locator('[data-testid="de-chat-input"]').fill(msg);
    await page.locator('[data-testid="de-chat-send"]').click();
    const n = chats.length; const t0 = Date.now();
    while (chats.length <= n && Date.now() - t0 < 60000) await page.waitForTimeout(500);
    await page.waitForTimeout(2500);
    return page.locator('[data-testid="de-analytics-block"]').last();
  }
  let b = await ask("show abnormal results");
  let bt = (await b.innerText()).replace(/\s+/g, " ");
  await b.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOT}/astai_locale_07_widget_abnormal_en.png` });
  let api = chats.at(-1) || {};
  rec("WIDGET_EN", api.status === 200 && api.data_source === "db" && bt.includes("SIM26-"), `「show abnormal results」API=${JSON.stringify(api)}`);

  const toggleCount = await page.locator('[data-testid="de-lang-toggle"]').count();   // must be 0: the widget follows the OpenELIS locale
  const toggleText = `translate-button count=${toggleCount}`;
  const how = await setOeLocale(page, "zh");
  const afterToggle = `OE locale -> zh (${how})`;
  b = await ask("查看異常結果");
  bt = (await b.innerText()).replace(/\s+/g, " ");
  await b.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOT}/astai_locale_08_widget_abnormal_zh.png` });
  api = chats.at(-1) || {};
  rec("WIDGET_ZH_TOGGLE", api.status === 200 && api.data_source === "db" && /異常/.test(bt), `Widget 語言鈕「${toggleText}」→「${afterToggle}」；「查看異常結果」API=${JSON.stringify(api)}；畫面含「異常」=${/異常/.test(bt)}`);
  await ctx.close();
} catch (e) { rec("DEMO_FLOW", false, "例外: " + String(e).slice(0, 300)); }

fs.writeFileSync(path.join(TRIAL_DIR, "logs", "verify_locale.json"), JSON.stringify({ base: BASE, at: new Date().toISOString(), results: out, chats }, null, 1));
await browser.close();
