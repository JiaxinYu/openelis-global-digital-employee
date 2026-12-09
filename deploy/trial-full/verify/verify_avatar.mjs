// oe-full：數位員工頭像驗收（經公開網址）：啟動按鈕與面板標題列都要顯示頭像（圓形、圖檔載入成功），面板功能照常。
// 用法：FULL_URL=<公開網址> DEMO_USER_PASSWORD=... node verify/verify_avatar.mjs；截圖以 avatar_ 為前綴（存 SHOT_DIR 或 screenshots/）。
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
    try { const j = await r.json(); const a = j.analytics || {}; chats.push({ status: r.status(), template: a.template_code, data_source: a.data_source }); } catch {}
  }
});
const step = async (name, fn) => { try { await fn(); } catch (e) { rec(name, false, "例外: " + String(e).slice(0, 300)); await page.screenshot({ path: `${SHOT}/avatar_ERR_${name}.png` }).catch(() => {}); } };
const avatarInfo = (testId) => page.evaluate((id) => {
  const img = document.querySelector(`[data-testid="${id}"]`);
  if (!img) return null;
  const r = img.getBoundingClientRect(), cs = getComputedStyle(img);
  return { src: (img.currentSrc || img.src).split("?")[0].replace(location.origin, ""), nw: img.naturalWidth, nh: img.naturalHeight, w: Math.round(r.width), h: Math.round(r.height), radius: cs.borderRadius, fit: cs.objectFit, complete: img.complete };
}, testId);
const okImg = (i) => !!i && i.complete && i.nw === i.nh && i.nw >= 128 && i.w === i.h && i.w > 0 && /digital-employee-avatar/.test(i.src) && /50%|9999|28px|16px|\d+px/.test(i.radius);

await step("LOGIN", async () => {
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.locator("#loginName").fill(USER);
  await page.locator("#password").fill(PASS);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(4000);
  rec("LOGIN_HOME", !page.url().includes("/login"), `登入後 URL=${page.url().replace(BASE, "")}`);
});

await step("LAUNCHER_AVATAR", async () => {
  await page.locator('[data-testid="de-launcher-btn"]').waitFor({ state: "visible", timeout: 30000 });
  await page.locator('[data-testid="de-launcher-avatar"]').waitFor({ state: "visible", timeout: 30000 });
  await page.waitForTimeout(1000);
  const i = await avatarInfo("de-launcher-avatar");
  await page.screenshot({ path: `${SHOT}/avatar_01_launcher_on_home.png` });
  await page.locator('[data-testid="de-launcher-btn"]').screenshot({ path: `${SHOT}/avatar_02_launcher_closeup.png` });
  rec("LAUNCHER_AVATAR", okImg(i), `啟動按鈕頭像 ${JSON.stringify(i)}`);
});

await step("PANEL_HEADER_AVATAR", async () => {
  await page.locator('[data-testid="de-launcher-btn"]').click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
  await page.locator('[data-testid="de-header-avatar"]').waitFor({ state: "visible", timeout: 20000 });
  await page.waitForTimeout(1500);
  const i = await avatarInfo("de-header-avatar");
  await page.screenshot({ path: `${SHOT}/avatar_03_panel_open.png` });
  await page.locator(".de-panel-header").screenshot({ path: `${SHOT}/avatar_04_panel_header_closeup.png` });
  rec("PANEL_HEADER_AVATAR", okImg(i), `面板標題列頭像 ${JSON.stringify(i)}`);
});

await step("WIDGET_STILL_WORKS", async () => {
  await page.locator('[data-testid="de-chat-input"]').fill("show abnormal results");
  await page.locator('[data-testid="de-chat-send"]').click();
  const t0 = Date.now();
  while (chats.length < 1 && Date.now() - t0 < 60000) await page.waitForTimeout(500);
  await page.waitForTimeout(2500);
  const b = page.locator('[data-testid="de-analytics-block"]').last();
  const t = (await b.innerText()).replace(/\s+/g, " ");
  await b.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${SHOT}/avatar_05_widget_answer.png` });
  const api = chats.at(-1) || {};
  rec("WIDGET_STILL_WORKS", api.status === 200 && api.data_source === "db" && t.includes("SIM26-"), `「show abnormal results」API=${JSON.stringify(api)}；畫面：${t.slice(0, 100)}`);
});

await step("LAUNCHER_CLOSED_STATE", async () => {
  await page.locator('[data-testid="de-launcher-btn"]').click();
  await page.waitForTimeout(1000);
  const i = await avatarInfo("de-launcher-avatar");
  await page.screenshot({ path: `${SHOT}/avatar_06_panel_closed_again.png` });
  rec("LAUNCHER_AVATAR_RESTORED", okImg(i), "關閉面板後啟動按鈕回到頭像");
});

rec("NO_PAGE_ERRORS", errors.length === 0, errors.length ? errors.join(" | ") : "無 pageerror / HTTP 5xx（SSE 除外）");
await browser.close();
fs.writeFileSync(path.join(TRIAL_DIR, "logs", "verify_avatar.json"), JSON.stringify({ base: BASE, at: new Date().toISOString(), results: out, chats, errors }, null, 1));
const failed = out.filter((x) => !x.ok);
console.log(`\n== ${out.length - failed.length}/${out.length} PASS`);
process.exit(failed.length ? 1 : 0);
