// oe-full：數位醫檢師改名驗證（中文「數位醫檢師」、英文「Digital MT」；widget 內不得再出現「數位員工」「Digital Employee」）。
//   BASE_URL=<網址>  CREDS_FILE=<內含 username=/password= 兩行的檔案>（或 DEMO_USER / DEMO_USER_PASSWORD）  node verify/verify_digital_mt_rename.mjs
// 流程：登入 → 打開 widget → 中文介面（對話框 header、歡迎詞、launcher aria-label/title）截圖 → 切換英文 → 英文截圖 →
//       逐一檢查 Schedules / Alerts / Settings 分頁 → （選擇性）送一則含舊名稱的使用者訊息，確認使用者泡泡不被改。
// 可選環境變數：
//   OVERRIDE_DIST=<dir>   在瀏覽器內以該資料夾（= 套用改名包後的 fe-dist 複本）取代前端靜態檔（同 verify_branding_cleanup.mjs；
//                         只影響這個瀏覽器、不動伺服器 → 部署前就能模擬部署後的樣子）。
//   SHOT_DIR / SHOT_PREFIX（預設 rename_）  PLAYWRIGHT_MODULE（playwright 套件路徑）  SETTLE_MS（每個檢查點等待，預設 2500）
//   CHAT_PROBE=1          另外送出一則測試訊息（會呼叫後端／LLM 一次；預設不送，避免產生資料）
// 帳密只從環境變數或 CREDS_FILE 讀取，不輸出。截圖檔名 = SHOT_PREFIX + 描述。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
import { setOeLocale } from "./lib_locale.mjs";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = (process.env.BASE_URL || process.env.FULL_URL || "").replace(/\/$/, "");
if (!BASE) { console.error("缺少 BASE_URL"); process.exit(2); }
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const PREFIX = process.env.SHOT_PREFIX || "rename_";
const SETTLE = Number(process.env.SETTLE_MS || 2500);
fs.mkdirSync(SHOT, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或 CREDS_FILE"); process.exit(2); }

const OLD = /Digital Employee|數位員工/;
const VW = 1440, VH = 900;
const results = [];
const rec = (id, ok, note) => { results.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const context = await browser.newContext({ viewport: { width: VW, height: VH }, ignoreHTTPSErrors: true });
const page = await context.newPage();
page.setDefaultTimeout(60000);

if (process.env.OVERRIDE_DIST) {
  const DIST = path.resolve(process.env.OVERRIDE_DIST);
  const MIME = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml" };
  await page.route("**/*", async (route) => {
    const req = route.request(); const u = new URL(req.url());
    if (req.method() !== "GET" || u.origin !== new URL(BASE).origin) return route.continue();
    let file = null;
    const p = decodeURIComponent(u.pathname);
    if (p.startsWith("/assets/") || p.startsWith("/images/") || /^\/(remoteEntry\.js|manifest[^/]*\.json|astai-[^/]+\.js)$/.test(p)) file = path.join(DIST, p);
    else if (req.resourceType() === "document" && !/\.[a-z0-9]+$/i.test(p) && !p.startsWith("/rest") && !p.startsWith("/api")) file = path.join(DIST, "index.html");
    if (file && file.startsWith(DIST + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) {
      return route.fulfill({ status: 200, contentType: MIME[path.extname(file)] || "application/octet-stream", body: fs.readFileSync(file), headers: { "cache-control": "no-store" } });
    }
    return route.continue();
  });
  console.log(`OVERRIDE_DIST=${DIST}（瀏覽器內以該資料夾取代前端檔案）`);
}

// widget 內「使用者看得到的字串」：文字節點 + aria-label/title/placeholder/alt（排除使用者自己送出的訊息泡泡與輸入框 value）
const WIDGET_STRINGS = () => {
  const root = document.querySelector(".de-widget-root");
  if (!root) return null;
  const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); let n;
  while ((n = w.nextNode())) { if (n.parentElement.closest(".de-msg--user, textarea, script, style")) continue; const t = n.nodeValue.trim(); if (t) out.push({ kind: "text", v: t }); }
  root.querySelectorAll("[aria-label],[title],[placeholder],[alt]").forEach((e) => {
    if (e.closest(".de-msg--user")) return;
    for (const a of ["aria-label", "title", "placeholder", "alt"]) { const v = e.getAttribute(a); if (v) out.push({ kind: a, v }); }
  });
  return out;
};
const widgetBad = async () => (await page.evaluate(WIDGET_STRINGS) || []).filter((s) => OLD.test(s.v));
async function checkNoOld(id, label) {
  const t0 = Date.now(); let bad = [];
  do { bad = await widgetBad(); if (!bad.length) break; await sleep(250); } while (Date.now() - t0 < SETTLE);
  rec(id, bad.length === 0, `${label}：widget 內舊名稱 ${bad.length} 處${bad.length ? " → " + bad.slice(0, 4).map((b) => `${b.kind}:${b.v.slice(0, 40)}`).join(" | ") : ""}`);
}
const launcher = () => page.locator('[data-testid="de-launcher-btn"]');
const panel = () => page.locator('[data-testid="de-panel"]');
async function waitText(id, label, fn, expected) {
  const t0 = Date.now(); let v = null;
  do { v = await fn(); if (v === expected) break; await sleep(250); } while (Date.now() - t0 < SETTLE * 2);
  rec(id, v === expected, `${label}：期望「${expected}」，實際「${v}」`);
}
const title = () => page.evaluate(() => document.querySelector(".de-header-title")?.textContent?.trim() ?? null);
const panelAria = () => panel().getAttribute("aria-label");
const launcherAria = () => launcher().getAttribute("aria-label");

// ---------- 登入 ----------
await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.waitForTimeout(2000);

// 注入 script 是否存在（只在已部署／OVERRIDE_DIST 時為 true；僅資訊）
const injected = await page.evaluate(() => !!document.getElementById("astai-digital-mt-rename-js"));
console.log(`index.html 含 astai-digital-mt-rename 注入 script：${injected}`);

// ---------- 中文 ----------
await page.evaluate(() => localStorage.setItem("locale", "zh-TW"));   // the widget follows the OpenELIS locale (zh-TW is only effective when the zh-TW locale pack is installed)
await page.reload({ waitUntil: "domcontentloaded" });
await launcher().waitFor({ state: "visible", timeout: 90000 });
await sleep(1500);
await waitText("ZH_LAUNCHER_ARIA", "中文 launcher aria-label（收合狀態）", launcherAria, "開啟數位醫檢師助理");
rec("ZH_LAUNCHER_TITLE", await launcher().evaluate((e) => !/Digital Employee|數位員工/.test(e.getAttribute("title") || "")), "中文 launcher title（若有）不含舊名稱");
await page.screenshot({ path: `${SHOT}/${PREFIX}zh_00_launcher.png`, clip: { x: VW - 220, y: VH - 220, width: 220, height: 220 } });
await launcher().click();
await panel().waitFor({ state: "visible" });
await waitText("ZH_HEADER_TITLE", "中文對話框 header 標題", title, "數位醫檢師");
await waitText("ZH_PANEL_ARIA", "中文 panel aria-label", panelAria, "數位醫檢師");
await waitText("ZH_LAUNCHER_ARIA_OPEN", "中文 launcher aria-label（展開狀態）", launcherAria, "收合數位醫檢師助理");
const zhWelcome = await panel().innerText();
const welcomeShown = /今天需要/.test(zhWelcome);
rec("ZH_WELCOME", !welcomeShown || /今天需要數位醫檢師協助什麼？/.test(zhWelcome), welcomeShown ? "中文歡迎詞為「今天需要數位醫檢師協助什麼？」" : "未顯示歡迎詞（對話分頁已有訊息？），略過歡迎詞檢查");
await checkNoOld("ZH_NO_OLD_CHAT", "中文 對話分頁");
await page.screenshot({ path: `${SHOT}/${PREFIX}zh_01_panel_header_welcome.png` });
await panel().screenshot({ path: `${SHOT}/${PREFIX}zh_02_panel_only.png` });

// ---------- 英文 ----------
await setOeLocale(page, "en");
await sleep(600);
await waitText("EN_HEADER_TITLE", "英文對話框 header 標題", title, "Digital MT");
await waitText("EN_PANEL_ARIA", "英文 panel aria-label", panelAria, "Digital MT");
await waitText("EN_LAUNCHER_ARIA_OPEN", "英文 launcher aria-label（展開狀態）", launcherAria, "Close Digital MT");
await checkNoOld("EN_NO_OLD_CHAT", "英文 對話分頁");
await page.screenshot({ path: `${SHOT}/${PREFIX}en_01_panel_header_welcome.png` });
await panel().screenshot({ path: `${SHOT}/${PREFIX}en_02_panel_only.png` });
rec("EN_LOCALE_STORED", (await page.evaluate(() => localStorage.getItem("locale"))) === "en" && (await page.evaluate(() => localStorage.getItem("de_locale"))) === null, "localStorage locale = en, no widget-owned de_locale");

// ---------- 其他分頁（英文、再中文各一次）----------
for (const [loc, label] of [["en", "英文"], ["zh-TW", "中文"]]) {
  if (loc === "zh-TW") { await setOeLocale(page, "zh-TW"); await sleep(600); }
  for (const tab of ["schedules", "alerts", "settings"]) {
    await page.locator(`[data-testid="de-tab-${tab}"]`).click();
    await sleep(1200);
    await checkNoOld(`${loc.toUpperCase().replace("-", "")}_NO_OLD_${tab.toUpperCase()}`, `${label} ${tab} 分頁`);
    await page.screenshot({ path: `${SHOT}/${PREFIX}${loc === "en" ? "en" : "zh"}_03_tab_${tab}.png` });
  }
  await page.locator('[data-testid="de-tab-chat"]').click(); await sleep(500);
}
// 離線 banner / 通知（若有）
const banner = await page.locator('[data-testid="de-offline-banner"]').count();
console.log(`離線 banner 出現：${banner > 0}（${banner > 0 ? "已包含在上面的 no-old 檢查" : "服務在線，未觸發"}）`);

// ---------- 選擇性：使用者訊息泡泡不被改 ----------
if (process.env.CHAT_PROBE === "1") {
  const typed = "請問數位員工 / Digital Employee 是什麼？";
  await page.locator('[data-testid="de-chat-input"]').fill(typed);
  rec("CHAT_INPUT_VALUE_UNTOUCHED", (await page.locator('[data-testid="de-chat-input"]').inputValue()) === typed, "輸入框 value 未被改");
  await page.locator('[data-testid="de-chat-send"]').click();
  await page.locator(".de-msg--user .de-msg-user-text").first().waitFor({ timeout: 15000 });
  await sleep(SETTLE);
  rec("CHAT_USER_BUBBLE_UNTOUCHED", (await page.locator(".de-msg--user .de-msg-user-text").last().innerText()).trim() === typed, "使用者訊息泡泡保持原文");
  await checkNoOld("CHAT_ASSISTANT_NO_OLD", "送出後（排除使用者泡泡）");
  await page.screenshot({ path: `${SHOT}/${PREFIX}zh_04_chat_probe.png` });
}

// ---------- widget 外的頁面不應被動到（資訊）----------
const outside = await page.evaluate(() => { const r = document.querySelector(".de-widget-root"); return [...document.querySelectorAll("body *")].filter((e) => !r.contains(e) && !e.children.length && /Digital MT|數位醫檢師/.test(e.textContent || "")).length; });
console.log(`widget 外含新名稱的葉節點：${outside}（資訊；改名只作用在 widget 內）`);

await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n合計 ${results.length} 項，失敗 ${failed.length} 項；截圖：${SHOT}/${PREFIX}*.png`);
process.exit(failed.length ? 1 : 0);
