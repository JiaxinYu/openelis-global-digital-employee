// oe-full：品牌清理驗證（① favicon 透明 ② header / 登入頁不出現 OpenELIS logo（含 Dashboard 在側欄釘選／收合／hover 各狀態；
//   整個流程對 openelis_logo 的請求必須為 0）③ 右下角 launcher 放大一倍）。
//   BASE_URL=<網址>  CREDS_FILE=<內含 username=/password= 兩行的檔案>（或 DEMO_USER / DEMO_USER_PASSWORD）  node verify/verify_branding_cleanup.mjs
// 可選環境變數：
//   OVERRIDE_DIST=<dir>     在瀏覽器內以該資料夾（= 套用後的 fe-dist 複本）取代 index.html（SPA 路徑）、/assets/*、/images/*、
//                           /manifest*.json、/remoteEntry.js、/astai-*.js（只對「資料夾內存在的檔案」生效，其餘照常走伺服器）。
//                           只影響這個瀏覽器、不動伺服器 → 部署前就能模擬部署後的樣子。
//                           取得方式：cp -R <線上 fe-dist 複本> /tmp/dist && ASTAI_ROOT=<假根> ./apply_branding_cleanup.sh（見 test_branding_cleanup_pkg.sh）
//   SHOT_DIR / SHOT_PREFIX（預設 brand_）  LOG_DIR  PLAYWRIGHT_MODULE（playwright 套件路徑）
//   SETTLE_MS（每個檢查點的輪詢視窗，預設 3000）
// 帳密只從環境變數或 CREDS_FILE 讀取，不輸出。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = (process.env.BASE_URL || process.env.FULL_URL || "").replace(/\/$/, "");
if (!BASE) { console.error("缺少 BASE_URL"); process.exit(2); }
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const PREFIX = process.env.SHOT_PREFIX || "brand_";
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
const SETTLE = Number(process.env.SETTLE_MS || 3000);
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或 CREDS_FILE"); process.exit(2); }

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

// 全程記錄對 openelis_logo 的請求（資訊用：瞬間閃現也會留下記錄）
const oeLogoRequests = [];
page.on("request", (r) => { if (/openelis_logo/i.test(r.url())) oeLogoRequests.push(new URL(r.url()).pathname); });

// ---------- 共用量測 ----------
const imgsOf = () => page.evaluate(() => {
  const sel = 'header img, #mainHeader img, .cds--header img, #header-logo img, img.logo, img[alt="fullsize logo"], img[alt*="logo" i]';
  return [...new Set(document.querySelectorAll(sel))].map((i) => {
    const r = i.getBoundingClientRect();
    return { alt: i.alt, src: i.getAttribute("src"), currentSrc: i.currentSrc, complete: i.complete, naturalWidth: i.naturalWidth, w: Math.round(r.width), h: Math.round(r.height), inHeader: !!i.closest("header, #mainHeader, .cds--header") };
  });
});
// 在 SETTLE 毫秒內每 250ms 取樣一次，只要任何一次出現 openelis_logo 就算失敗（抓得到「閃現」）
async function checkLogos(id, label, { needLoaded = true, requireImg = true } = {}) {
  const seen = new Map(); let last = [];
  const t0 = Date.now();
  do { last = await imgsOf(); for (const i of last) for (const k of [i.src, i.currentSrc]) if (k && /openelis_logo/i.test(k)) seen.set(k, true); await sleep(250); } while (Date.now() - t0 < SETTLE);
  const bad = [...seen.keys()];
  const listing = last.map((i) => `${i.inHeader ? "header" : "page"}:${i.alt || "-"} src=${i.src} cur=${(i.currentSrc || "").replace(/^https?:\/\/[^/]+/, "")} ${i.naturalWidth > 0 ? "loaded" : "NOT-LOADED"} ${i.w}×${i.h}`);
  console.log(`  [${label}] img ×${last.length}\n    ${listing.join("\n    ") || "(none)"}`);
  const loaded = last.length > 0 && last.every((i) => !needLoaded || i.complete === false || i.naturalWidth > 0);
  rec(id, bad.length === 0 && (!requireImg || last.length > 0) && loaded, `${label}：${last.length} 個 logo img；出現過 openelis_logo=${bad.length ? bad.join(",") : "否"}；全部載入=${loaded}`);
  return last;
}

// 讀 favicon / manifest icon 的像素：PNG 簽章 + canvas 逐像素 alpha（在瀏覽器內做，不需 PNG 解析庫）
const PIXEL_FN = async (url) => {
  const res = await fetch(url, { cache: "no-store" });
  const buf = new Uint8Array(await res.arrayBuffer());
  const sig = [137, 80, 78, 71, 13, 10, 26, 10].every((b, i) => buf[i] === b);
  let w = 0, h = 0, maxAlpha = -1, dataUrl = null;
  if (res.ok && sig) {
    const bmp = await createImageBitmap(new Blob([buf], { type: "image/png" }));
    w = bmp.width; h = bmp.height;
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const g = c.getContext("2d"); g.drawImage(bmp, 0, 0);
    const d = g.getImageData(0, 0, w, h).data; maxAlpha = 0;
    for (let i = 3; i < d.length; i += 4) if (d[i] > maxAlpha) maxAlpha = d[i];
    if (buf.length <= 1 << 20) dataUrl = Array.from(buf);   // 位元組陣列；data URL 由 Node 端用 Buffer 產生（不在頁面內 btoa）
  }
  return { status: res.status, isPng: sig, bytes: buf.length, w, h, maxAlpha, dataUrl };
};
const faviconState = async () => {
  const links = await page.evaluate(() => [...document.querySelectorAll('link[rel*="icon"]')].map((l) => ({ rel: l.getAttribute("rel"), href: l.href, raw: l.getAttribute("href") })));
  const out = [];
  for (const l of links) out.push({ ...l, px: await page.evaluate(PIXEL_FN, l.href) });
  return out;
};
const manifestState = async () => {
  const mUrl = await page.evaluate(() => { const m = document.querySelector('link[rel="manifest"]'); return m ? m.href : null; });
  if (!mUrl) return { mUrl: null, icons: [] };
  const j = await page.evaluate(async (u) => (await fetch(u, { cache: "no-store" })).json(), mUrl);
  const icons = [];
  for (const ic of j.icons || []) { const href = new URL(ic.src, mUrl).href; icons.push({ src: ic.src, href, px: await page.evaluate(PIXEL_FN, href) }); }
  return { mUrl, icons };
};
const blankOk = (x) => x.px.status === 200 && x.px.isPng && x.px.maxAlpha === 0 && !/favicon-16x16|favicon\.ico/i.test(x.href);
async function checkFavicon(id, label) {
  const f = await faviconState(); const m = await manifestState();
  for (const x of f) console.log(`  [${label}] link rel=${x.rel} href=${x.raw} → ${x.px.status} png=${x.px.isPng} ${x.px.w}×${x.px.h} maxAlpha=${x.px.maxAlpha}`);
  for (const x of m.icons) console.log(`  [${label}] manifest icon ${x.src} → ${x.px.status} png=${x.px.isPng} ${x.px.w}×${x.px.h} maxAlpha=${x.px.maxAlpha}`);
  rec(`${id}_LINKS`, f.length > 0 && f.every(blankOk), `${label}：document 內 ${f.length} 個 link[rel*="icon"] 全是透明 PNG（alpha 全 0）`);
  rec(`${id}_MANIFEST`, !!m.mUrl && m.icons.length > 0 && m.icons.every(blankOk), `${label}：manifest ${m.mUrl ? new URL(m.mUrl).pathname : "(無)"} 的 ${m.icons.length} 個 icon 全是透明 PNG`);
  return { f, m };
}

// ---------- 1) 登入頁 ----------
await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await checkLogos("LOGIN_PAGE_LOGO", "登入頁", { requireImg: true });
await page.screenshot({ path: `${SHOT}/${PREFIX}00_login_page.png` });
const favLogin = await checkFavicon("FAVICON_LOGIN", "登入頁");

// 執行期改 favicon 的保險：模擬 BrandingUtils.applyFavicon / 管理頁「移除 favicon」會做的事
await page.evaluate(() => {
  document.querySelectorAll('link[rel*="icon"]').forEach((l) => l.remove());
  const l = document.createElement("link"); l.rel = "icon"; l.href = "../images/favicon-16x16.png"; document.head.appendChild(l);
  const a = document.createElement("link"); a.rel = "apple-touch-icon"; a.href = "/images/favicon-16x16.png"; document.head.appendChild(a);
});
await sleep(500);
const favRuntime = await faviconState();
rec("FAVICON_RUNTIME_RESET", favRuntime.length >= 2 && favRuntime.every(blankOk), `模擬執行期把 favicon 設回 OpenELIS 後：${favRuntime.map((x) => x.raw).join(", ")} 皆為透明檔`);
await page.evaluate(() => { // 自訂（非 OpenELIS）favicon 不應被動到
  const l = document.createElement("link"); l.rel = "icon"; l.id = "probe-custom"; l.href = "/images/branding/custom-favicon.png"; document.head.appendChild(l);
});
await sleep(300);
rec("FAVICON_CUSTOM_UNTOUCHED", (await page.evaluate(() => document.getElementById("probe-custom").getAttribute("href"))) === "/images/branding/custom-favicon.png", "非 OpenELIS 的自訂 favicon 連結不被改寫");
await page.evaluate(() => document.getElementById("probe-custom").remove());

// ---------- 登入 ----------
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.waitForTimeout(2000);

// ---------- 2) 登入後首頁 ----------
await checkLogos("HEADER_AFTER_LOGIN", "登入後首頁 header", { requireImg: true });
await page.screenshot({ path: `${SHOT}/${PREFIX}01_header_after_login.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
await page.screenshot({ path: `${SHOT}/${PREFIX}01b_home_after_login.png` });
await checkFavicon("FAVICON_HOME", "登入後首頁");

// 點頁面空白處
const blank = await page.evaluate(({ VW, VH }) => {
  for (let y = VH - 40; y > 140; y -= 40) for (let x = VW - 200; x > 400; x -= 60) {
    const e = document.elementFromPoint(x, y);
    if (e && !e.closest('a,button,input,select,textarea,[role="button"],[tabindex],.de-widget-root,header,nav,label')) return { x, y };
  }
  return null;
}, { VW, VH });
if (blank) await page.mouse.click(blank.x, blank.y);
rec("BLANK_CLICK_TARGET", !!blank, blank ? `在空白處 (${blank.x},${blank.y}) 點擊` : "找不到不含互動元素的空白點");
await checkLogos("HEADER_AFTER_BLANK_CLICK", "點擊空白處後 header", { requireImg: true });

// 側邊選單實際點擊換頁：以穩定的 id 定位「上層選單按鈕 → 子連結」，先展開上層（aria-expanded）再點可見的子連結。
// （舊版用文字比對 /order/ 會先命中含「Order」子項的 Generic Sample 選單、點到被收合的元素而 timeout）
const navVisited = [];
async function ensureNavOpen() {
  const nav = page.locator(".cds--side-nav").first();
  if ((await nav.boundingBox())?.width > 100) return;
  const btn = page.locator("#sidenav-menu-button");
  if (await btn.count()) { await btn.click(); await sleep(600); }
}
async function clickNav(menuId, linkId) {
  await ensureNavOpen();
  if (menuId) {
    const menu = page.locator(`#${menuId}`);
    if ((await menu.getAttribute("aria-expanded")) !== "true") { await menu.click(); await sleep(400); }
  }
  const link = page.locator(`#${linkId}`);
  await link.scrollIntoViewIfNeeded();
  await link.waitFor({ state: "visible", timeout: 10000 });
  return link;
}
for (const [kw, menuId, linkId] of [
  ["Patient", "menu_patient", "menu_patient_add_or_edit_nav"],
  ["Order", "menu_sample", "menu_sample_add_nav"],
  ["Results", "menu_results", "menu_results_unified_nav"],
  ["Workplan", "menu_workplan", "menu_workplan_test_nav"],
]) {
  try {
    const link = await clickNav(menuId, linkId);
    const label = ((await link.innerText()) || (await link.getAttribute("href")) || linkId).trim().replace(/\s+/g, " ").slice(0, 40);
    const before = page.url();
    await link.click(); await page.waitForTimeout(1500);
    const where = new URL(page.url()).pathname + new URL(page.url()).search.slice(0, 40);
    navVisited.push({ kw, label, where, changed: page.url() !== before });
    await checkLogos(`HEADER_NAV_${kw.toUpperCase()}`, `點選單「${kw} → ${label}」換頁後（${where}）header`, { requireImg: true });
    await page.screenshot({ path: `${SHOT}/${PREFIX}02_header_nav_${kw.toLowerCase()}.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
  } catch (e) { rec(`HEADER_NAV_${kw.toUpperCase()}`, false, `操作失敗：${String(e).split("\n")[0].slice(0, 160)}`); }
}
rec("NAV_COVERAGE", navVisited.filter((v) => v.changed).length >= 3, `實際點選單換頁 ${navVisited.filter((v) => v.changed).length} 次：${navVisited.map((v) => `${v.kw}→${v.where}`).join("；")}（需 ≥ 3）`);
await checkFavicon("FAVICON_AFTER_NAV", "換頁後");

// ---------- Dashboard（/Dashboard）各側欄狀態：釘選展開 / hover logo / 收合 ----------
const pinned = () => page.evaluate(() => localStorage.getItem("sideNavPinned") !== "false");
const navW = async () => (await page.locator(".cds--side-nav").first().boundingBox())?.width || 0;
async function setPinned(want) {
  for (let k = 0; k < 3 && (await pinned()) !== want; k++) {
    await ensureNavOpen();
    await page.locator("#sidenav-pin-toggle").click(); await sleep(800);
  }
}
try {
  await setPinned(true); await ensureNavOpen();
  await (await clickNav(null, "menu_home_nav")).click();    // 點側欄 Home → /Dashboard（使用者的重現路徑）
  await page.waitForURL(/\/Dashboard/, { timeout: 30000 }); await page.waitForTimeout(2000);
  const w1 = await navW();
  rec("DASH_PINNED_STATE", new URL(page.url()).pathname === "/Dashboard" && (await pinned()) && w1 >= 200, `在 ${new URL(page.url()).pathname}；sideNavPinned=true；側欄寬 ${Math.round(w1)}px（展開且釘選）`);
  await checkLogos("DASH_PINNED_HEADER", "Dashboard｜側欄展開且釘選 header", { requireImg: true });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_pinned_header.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_pinned_full.png`, fullPage: true });
  // hover logo
  await page.locator("#header-logo img").first().hover(); await sleep(600);
  await checkLogos("DASH_PINNED_HOVER_LOGO", "Dashboard｜釘選＋hover logo header", { requireImg: true });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_pinned_hover_header.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
  // 點空白處
  await page.mouse.move(VW - 300, VH - 300); await page.mouse.click(VW - 300, VH - 300); await sleep(500);
  await checkLogos("DASH_PINNED_AFTER_CLICK", "Dashboard｜釘選＋點空白處 header", { requireImg: true });
  // 取消釘選 → 收合（關閉選單）
  await setPinned(false);
  const btn = page.locator("#sidenav-menu-button");
  if ((await navW()) > 100 && (await btn.count())) { await btn.click(); await sleep(800); }
  const w2 = await navW();
  rec("DASH_COLLAPSED_STATE", !(await pinned()) && w2 <= 100, `sideNavPinned=false；側欄寬 ${Math.round(w2)}px（收合）`);
  await checkLogos("DASH_COLLAPSED_HEADER", "Dashboard｜側欄收合 header", { requireImg: true });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_collapsed_header.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_collapsed_full.png`, fullPage: true });
  await page.locator("#header-logo img").first().hover(); await sleep(600);
  await checkLogos("DASH_COLLAPSED_HOVER_LOGO", "Dashboard｜收合＋hover logo header", { requireImg: true });
  // 收合時再展開（未釘選的抽屜）
  await btn.click(); await sleep(800);
  await checkLogos("DASH_UNPINNED_DRAWER_OPEN", "Dashboard｜未釘選、抽屜展開 header", { requireImg: true });
  await page.screenshot({ path: `${SHOT}/${PREFIX}dashboard_unpinned_open_full.png` });
  // 換頁（收合狀態下）再回 Dashboard
  await page.goto(`${BASE}/PatientManagement`, { waitUntil: "domcontentloaded" }); await page.waitForTimeout(2500);
  await checkLogos("HEADER_COLLAPSED_OTHER_PAGE", "收合狀態換頁（/PatientManagement）header", { requireImg: true });
  await page.goto(`${BASE}/Dashboard`, { waitUntil: "domcontentloaded" }); await page.waitForTimeout(2500);
  await checkLogos("HEADER_COLLAPSED_DASH_RELOAD", "收合狀態直接載入 /Dashboard header", { requireImg: true });
  await setPinned(true);   // 還原成預設（釘選）
  await page.waitForTimeout(500);
  await checkLogos("DASH_REPINNED_HEADER", "Dashboard｜重新釘選後 header", { requireImg: true });
} catch (e) { rec("DASH_STATES", false, `Dashboard 狀態檢查失敗：${String(e).split("\n")[0].slice(0, 200)}`); }

// 點擊左上角 logo
const hl = page.locator("#header-logo img, img.logo").first();
if (await hl.count()) { await hl.click(); await page.waitForTimeout(1500); }
rec("LOGO_CLICK_TARGET", (await hl.count()) > 0, "點擊左上角 logo");
await checkLogos("HEADER_AFTER_LOGO_CLICK", "點擊左上角 logo 後 header", { requireImg: true });
await page.screenshot({ path: `${SHOT}/${PREFIX}03_header_after_logo_click.png`, clip: { x: 0, y: 0, width: VW, height: 90 } });
// 重新整理後（原回報：登入後／重新整理後變成 OpenELIS 圖示）
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(2000);
await checkLogos("HEADER_AFTER_RELOAD", "重新整理後 header", { requireImg: true });
rec("OE_LOGO_REQUESTS_ZERO", oeLogoRequests.length === 0, `整個流程（含登入頁、Dashboard 各狀態、換頁、重新整理）對 openelis_logo 的請求 ${oeLogoRequests.length} 次（需 0）${oeLogoRequests.length ? "：" + [...new Set(oeLogoRequests)].join(",") : ""}`);

// ---------- 3) favicon 截圖（模擬分頁列，把 favicon 放大畫出）----------
const favFinal = await faviconState();
const dataUrlOf = (px) => (Array.isArray(px.dataUrl) ? "data:image/png;base64," + Buffer.from(px.dataUrl).toString("base64") : null);
const shotPage = await context.newPage();
await shotPage.setViewportSize({ width: 720, height: 240 });
const checker = (sz) => `background:repeating-conic-gradient(#bbb 0 25%,#fff 0 50%) 0 0/${sz}px ${sz}px`;
const tile = (x, px) => dataUrlOf(px)
  ? `<img class="fav" src="${dataUrlOf(px)}" width="${px.w >= 64 ? 64 : 16}" height="${px.w >= 64 ? 64 : 16}" style="display:block">`
  : `<span style="color:#c00;font-size:11px">無資料（status=${px.status} png=${px.isPng}）</span>`;
await shotPage.setContent(`<body style="margin:0;font:14px sans-serif;background:#dee1e6">
  <div style="display:flex;gap:6px;padding:8px">
    <div style="display:flex;align-items:center;gap:8px;background:#fff;border-radius:8px 8px 0 0;padding:8px 12px;width:240px">
      <span style="display:inline-block;width:18px;height:18px;outline:1px dashed #888;${checker(6)}">${favFinal[0] ? tile(favFinal[0], { ...favFinal[0].px, w: 16 }) : ""}</span><span>分頁標題（模擬；虛線框 = favicon 16×16，透明 → 只看到棋盤格）</span></div></div>
  <div style="background:#fff;padding:16px;height:150px">favicon 放大 4×（棋盤格 = 透明；${favFinal.length} 個 link）：
    ${favFinal.map((x) => `<span style="display:inline-block;margin:6px;vertical-align:top;font-size:11px">${x.rel}<br><span style="display:inline-block;width:64px;height:64px;${checker(16)}">${tile(x, { ...x.px, w: 64 })}</span><br>maxAlpha=${x.px.maxAlpha}</span>`).join("")}</div></body>`);
await shotPage.waitForTimeout(300);
const decoded = await shotPage.evaluate(() => [...document.querySelectorAll("img.fav")].map((i) => ({ ok: i.complete && i.naturalWidth > 0, w: i.naturalWidth, h: i.naturalHeight })));
rec("FAVICON_MOCK_ALL_DECODED", decoded.length > 0 && decoded.every((d) => d.ok), `無破圖：${decoded.filter((d) => !d.ok).length} 張解碼失敗`);
await shotPage.screenshot({ path: `${SHOT}/${PREFIX}04_favicon_tab_mock.png` });
await shotPage.close();
fs.writeFileSync(path.join(LOGS, `${PREFIX}favicon_check.json`), JSON.stringify(favFinal.map(({ px, ...r }) => ({ ...r, px: { ...px, dataUrl: undefined } })), null, 1));

// ---------- 4) launcher ----------
await page.bringToFront();
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(3000);
const btnSel = '[data-testid="de-launcher-btn"]';
await page.locator(btnSel).waitFor({ state: "visible" });
const rectOf = (sel) => page.evaluate((s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom }; }, sel);
const L = await rectOf(btnSel);
const near = (a, b, tol = 1) => Math.abs(a - b) <= tol;
rec("LAUNCHER_SIZE", near(L.w, 112) && near(L.h, 112), `launcher ${L.w}×${L.h}px（期望 112×112 ±1）`);
rec("LAUNCHER_POSITION", near(VW - L.r, 24) && near(VH - L.b, 24), `距右 ${VW - L.r}px、距下 ${VH - L.b}px（期望 24/24）`);
await page.screenshot({ path: `${SHOT}/${PREFIX}05_launcher_bottom_right.png`, clip: { x: VW - 320, y: VH - 320, width: 320, height: 320 } });
// 徽章：沒有未讀就注入一個與 widget 結構相同的探針（量完移除）
const badge = await page.evaluate(() => {
  const b = document.querySelector('[data-testid="de-launcher-btn"]'); let el = b.querySelector(".de-unread-badge"); let probe = false;
  if (!el) { el = document.createElement("span"); el.className = "de-unread-badge"; el.textContent = "3"; b.appendChild(el); probe = true; }
  const r = el.getBoundingClientRect(); const br = b.getBoundingClientRect();
  const cx = br.x + br.width / 2, cy = br.y + br.height / 2, R = br.width / 2;
  const nx = Math.max(r.left, Math.min(cx, r.right)), ny = Math.max(r.top, Math.min(cy, r.bottom));
  const out = { probe, x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom, nearest: Math.hypot(nx - cx, ny - cy), R, btnTop: br.y, btnRight: br.right };
  out.probeEl = probe;
  return out;
});
await page.screenshot({ path: `${SHOT}/${PREFIX}05b_launcher_with_badge.png`, clip: { x: VW - 320, y: VH - 320, width: 320, height: 320 } });
rec("BADGE_POSITION", Math.abs(badge.r - badge.btnRight) <= 12 && Math.abs(badge.y - badge.btnTop) <= 12 && badge.x >= 0 && badge.y >= 0 && badge.r <= VW && badge.b <= VH && badge.w >= 28 - 1,
  `${badge.probe ? "（探針）" : ""}徽章 ${badge.w}×${badge.h} 在按鈕右上角外緣（距按鈕右緣 ${(badge.r - badge.btnRight).toFixed(0)}px、上緣 ${(badge.y - badge.btnTop).toFixed(0)}px），未超出視窗`);
rec("BADGE_NOT_COVER_AVATAR", badge.nearest >= badge.R * 0.75, `徽章最近點離圓心 ${badge.nearest.toFixed(1)}px ≥ 0.75×半徑(${(badge.R * 0.75).toFixed(1)}px)，只壓到圓邊，不擋頭像主體`);
if (badge.probe) await page.evaluate(() => document.querySelectorAll(".de-unread-badge").forEach((e) => { if (!e.dataset.testid) e.remove(); }));

// 打開面板
await page.locator(btnSel).click();
await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
await page.waitForTimeout(1500);
const L2 = await rectOf(btnSel); const P = await rectOf('[data-testid="de-panel"]');
const overlap = !(P.r <= L2.x || P.x >= L2.r || P.b <= L2.y || P.y >= L2.b);
rec("PANEL_NO_OVERLAP", !overlap && P.b <= L2.y + 0.5, `面板 y=${P.y.toFixed(0)}–${P.b.toFixed(0)}、launcher y=${L2.y.toFixed(0)}–${L2.b.toFixed(0)}；間距 ${(L2.y - P.b).toFixed(0)}px（期望 ≥ 0，預設 12）`);
rec("PANEL_IN_VIEWPORT", P.y >= 0 && P.x >= 0 && P.r <= VW && P.b <= VH, `面板 (${P.x.toFixed(0)},${P.y.toFixed(0)})–(${P.r.toFixed(0)},${P.b.toFixed(0)}) 在 ${VW}×${VH} 視窗內`);
rec("LAUNCHER_OPEN_SIZE", near(L2.w, 112) && near(L2.h, 112), `開啟面板後 launcher 仍 ${L2.w}×${L2.h}px`);
const closeIcon = await page.evaluate((s) => { const b = document.querySelector(s); const v = b.querySelector("svg"); if (!v) return null; const r = v.getBoundingClientRect(); const br = b.getBoundingClientRect(); return { w: r.width, h: r.height, cx: r.x + r.width / 2 - (br.x + br.width / 2), cy: r.y + r.height / 2 - (br.y + br.height / 2), open: b.classList.contains("de-launcher-fab--open") }; }, btnSel);
rec("LAUNCHER_CLOSE_X", !!closeIcon && closeIcon.open && closeIcon.w >= 40 && Math.abs(closeIcon.cx) <= 1.5 && Math.abs(closeIcon.cy) <= 1.5, `開啟時顯示關閉 X：${closeIcon ? `${closeIcon.w}×${closeIcon.h}px，置中偏移 (${closeIcon.cx.toFixed(1)},${closeIcon.cy.toFixed(1)})` : "找不到 svg"}`);
await page.screenshot({ path: `${SHOT}/${PREFIX}06_panel_open_bottom_right.png`, clip: { x: VW - 520, y: VH - 800, width: 520, height: 800 } });
// 較矮的視窗：面板 max-height 要跟著縮，不會被推出畫面上緣
await page.setViewportSize({ width: VW, height: 600 }); await page.waitForTimeout(500);
const P2 = await rectOf('[data-testid="de-panel"]'); const L3 = await rectOf(btnSel);
rec("PANEL_SHORT_VIEWPORT", P2.y >= 0 && P2.b <= L3.y + 0.5, `視窗高 600：面板 y=${P2.y.toFixed(0)}–${P2.b.toFixed(0)}，launcher 頂 ${L3.y.toFixed(0)}（不重疊且不超出上緣）`);
await page.screenshot({ path: `${SHOT}/${PREFIX}07_panel_open_short_viewport.png` });

await browser.close();
const failed = results.filter((r) => !r.ok);
fs.writeFileSync(path.join(LOGS, `${PREFIX}branding_cleanup.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), override: !!process.env.OVERRIDE_DIST, navVisited, oeLogoRequests, results }, null, 1));
console.log(failed.length ? `有失敗項目（${results.length - failed.length}/${results.length}）` : `全部通過（${results.length}/${results.length}）`);
process.exit(failed.length ? 1 : 0);
