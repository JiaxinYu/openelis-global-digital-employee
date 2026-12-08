// oe-full：astai2026 DEMO 帳號 + AST.AI 品牌 驗收（經公開網址）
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
// 帳密：環境變數 DEMO_USER_PASSWORD（與 DEMO_USER）優先，否則讀本地 gitignored .creds_demo；不輸出。
const credsText = fs.existsSync(path.join(TRIAL_DIR, ".creds_demo")) ? fs.readFileSync(path.join(TRIAL_DIR, ".creds_demo"), "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或本地 .creds_demo"); process.exit(2); }
const out = [];
const rec = (id, ok, note) => { out.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
page.setDefaultTimeout(60000);
const errors = [];
page.on("pageerror", (e) => errors.push("pageerror: " + String(e).slice(0, 200)));
page.on("response", (r) => { if (r.url().includes("/notifications/stream")) return; if (r.status() >= 500) errors.push(`HTTP ${r.status()} ${r.url().replace(BASE, "").slice(0, 120)}`); });
const chats = [];
page.on("response", async (r) => {
  if (r.url().includes("/rest/digital-employee/chat") && r.request().method() === "POST") {
    try { const j = await r.json(); const a = j.analytics || {}; chats.push({ status: r.status(), q: JSON.parse(r.request().postData() || "{}").message, template: a.template_code, data_source: a.data_source }); } catch {}
  }
});
const step = async (name, fn) => { try { await fn(); } catch (e) { rec(name, false, "例外: " + String(e).slice(0, 300)); await page.screenshot({ path: `${SHOT}/astai_ERR_${name}.png` }).catch(() => {}); } };
const headerInfo = async () => page.evaluate(() => {
  const img = document.querySelector("#header-logo img");
  const h5 = document.querySelector(".banner h5");
  const r = img && img.getBoundingClientRect();
  return { src: img ? img.getAttribute("src") : null, nw: img ? img.naturalWidth : 0, nh: img ? img.naturalHeight : 0,
           w: r ? Math.round(r.width) : 0, h: r ? Math.round(r.height) : 0, banner: h5 ? h5.textContent.trim() : null, title: document.title };
});

await step("LOGIN_PAGE", async () => {
  const r0 = await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.waitForTimeout(3000);
  const hi = await headerInfo();
  const loginLogo = await page.evaluate(() => { const i = document.querySelector('img[alt="fullsize logo"]'); return i ? { src: i.getAttribute("src"), nw: i.naturalWidth, nh: i.naturalHeight } : null; });
  await page.screenshot({ path: `${SHOT}/astai_01_login_page.png` });
  rec("LOGIN_PAGE_BRAND", r0 && r0.ok() && hi.banner === "AST.AI" && /site-branding\/logo\/header/.test(hi.src || ""),
      `HTTP ${r0 && r0.status()}；header 站名=${hi.banner}；header logo=${(hi.src || "").split("?")[0]}（顯示 ${hi.w}x${hi.h}，原圖 ${hi.nw}x${hi.nh}）；登入頁中央 logo=${loginLogo ? loginLogo.src.split("?")[0] : null}；分頁標題=${hi.title}`);
});

await step("LOGIN", async () => {
  await page.locator("#loginName").fill(USER);
  await page.locator("#password").fill(PASS);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(4000);
  const url = page.url().replace(BASE, "");
  const body = (await page.locator("body").innerText()).replace(/\s+/g, " ");
  const forced = /ChangePasswordLogin/i.test(url) || /password (has )?expired|change your password/i.test(body.slice(0, 400)) && !/Dashboard/.test(body);
  const hi = await headerInfo();
  const navText = (await page.locator("nav, .cds--side-nav").allInnerTexts()).join(" | ").replace(/\s+/g, " ").slice(0, 300);
  await page.screenshot({ path: `${SHOT}/astai_02_home_after_login.png` });
  rec("DEMO_LOGIN_HOME", !url.includes("/login") && !forced && hi.banner === "AST.AI",
      `登入後 URL=${url}；強制改密碼=${forced}；header 站名=${hi.banner}；header logo=${(hi.src || "").split("?")[0]}（顯示 ${hi.w}x${hi.h}）；選單：${navText}`);
  const sess = await page.evaluate(async () => (await fetch("/api/OpenELIS-Global/session", { credentials: "include" })).json());
  rec("DEMO_SESSION", sess.loginName === USER, `session loginName=${sess.loginName} userId=${sess.userId} 姓名=${sess.firstName} ${sess.lastName} roles=${JSON.stringify(sess.roles)} labUnits=${JSON.stringify(sess.userLabRolesMap)}`);
});

await step("WIDGET", async () => {
  await page.locator('[data-testid="de-launcher-btn"]').click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
  const wide = page.locator('[data-testid="de-wide-toggle"]'); if (await wide.count()) await wide.click();
  await page.waitForTimeout(2000);
  const ctxJson = await page.evaluate(async () => (await fetch("/api/OpenELIS-Global/rest/digital-employee/context", { credentials: "include" })).json());
  rec("WIDGET_IDENTITY", ctxJson.login_name === USER, `數位員工 context：login_name=${ctxJson.login_name} user_id=${ctxJson.user_id} roles=${JSON.stringify(ctxJson.roles)} allowed_templates=${JSON.stringify(ctxJson.allowed_templates)}`);
});
async function askAnalytics(msg) {
  const nb = page.locator('[data-testid="de-new-chat-btn"]');
  if ((await nb.count()) > 0) await nb.first().click();
  await page.locator('[data-testid="de-chat-input"]').fill(msg);
  await page.locator('[data-testid="de-chat-send"]').click();
  const n = chats.length; const t0 = Date.now();
  while (chats.length <= n && Date.now() - t0 < 60000) await page.waitForTimeout(500);
  await page.waitForTimeout(2500);
  return page.locator('[data-testid="de-analytics-block"]').last();
}
for (const [id, q, n] of [["WIDGET_ABNORMAL_EN", "show abnormal results", "03"], ["WIDGET_ABNORMAL_ZH", "查看異常結果", "04"]]) {
  await step(id, async () => {
    if (id.endsWith("ZH")) { const zh = page.locator('[data-testid="de-lang-toggle"]'); if (await zh.count()) { await zh.click(); await page.waitForTimeout(800); } }
    const b = await askAnalytics(q);
    const t = (await b.innerText()).replace(/\s+/g, " ");
    const api = chats.at(-1) || {};
    await b.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${SHOT}/astai_${n}_widget_${id.toLowerCase()}.png` });
    rec(id, api.status === 200 && api.data_source === "db" && t.includes("SIM26-"), `「${q}」API=${JSON.stringify(api)}；畫面：${t.slice(0, 120)}`);
  });
}
const close = page.locator('[data-testid="de-close-btn"]'); if (await close.count()) await close.click();

// 日常操作畫面：驗證、結果輸入、檢體登錄
for (const [id, path, n, label] of [["OE_VALIDATION", "/validation", "05", "Validation"], ["OE_RESULTS", "/Results", "06", "Results"], ["OE_ORDER", "/GenericSample/Order", "07", "Generic Sample Order"]]) {
  await step(id, async () => {
    const r = await page.goto(`${BASE}${path}`, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
    await page.waitForTimeout(5000);
    const body = (await page.locator("main, #root").first().innerText()).replace(/\s+/g, " ");
    await page.screenshot({ path: `${SHOT}/astai_${n}_${id.toLowerCase()}.png` });
    const denied = /access denied|not authorized|無權限|403|forbidden/i.test(body) || page.url().includes("/login");
    rec(id, r && r.ok() && !denied, `${label} (${path}) HTTP ${r && r.status()}，被拒=${denied}；頁面文字：${body.slice(0, 220)}`);
  });
}
rec("ERRORS", errors.length === 0, `5xx/pageerror=${errors.length} ${errors.slice(0, 4).join(" || ")}`);
fs.writeFileSync(path.join(TRIAL_DIR, "logs", "verify_astai.json"), JSON.stringify({ base: BASE, at: new Date().toISOString(), results: out, chats, errors }, null, 1));
await browser.close();
