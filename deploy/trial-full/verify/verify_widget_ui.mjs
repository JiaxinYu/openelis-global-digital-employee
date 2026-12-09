// oe-full：數位員工 Widget UI 驗證（頭像放大、副標移除、行內通知橫幅對比）。可對公開網址或本機 URL 執行。
//   BASE_URL=<網址>  DEMO_USER_PASSWORD=...（或 CREDS_FILE=<600 檔，內含 username=/password= 兩行>）  node verify/verify_widget_ui.mjs
// 可選環境變數：
//   PHASE=before|after   before：只量測並列出（用來取得「前」的基準值，永遠 exit 0）；預設 after：斷言
//   BASELINE_AVATAR_PX   放大前 header 頭像邊長（預設 32）→ after 要求 = 2×
//   OVERRIDE_DIST=<dir>  在瀏覽器內以該 dist 資料夾的檔案取代 /assets/*、remoteEntry.js 與 SPA 的 index.html
//                        （只影響這個瀏覽器，不動伺服器；用來在部署前驗證新 build）
//   SIMULATE_OFFLINE=1   只在這個瀏覽器把數位員工 API 改回 503，讓離線橫幅與錯誤橫幅出現
//   SHOT_DIR / SHOT_PREFIX（預設 ui_）  LOG_DIR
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
const PHASE = process.env.PHASE === "before" ? "before" : "after";
const BASELINE = Number(process.env.BASELINE_AVATAR_PX || 32);
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const PREFIX = process.env.SHOT_PREFIX || "ui_";
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或 CREDS_FILE"); process.exit(2); }

const results = [];
const rec = (id, ok, note) => { results.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true })).newPage();
page.setDefaultTimeout(60000);

if (process.env.OVERRIDE_DIST) {
  const DIST = path.resolve(process.env.OVERRIDE_DIST);
  const MIME = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml", ".map": "application/json" };
  await page.route("**/*", async (route) => {
    const req = route.request(); const u = new URL(req.url());
    if (req.method() !== "GET" || u.origin !== new URL(BASE).origin) return route.continue();
    let file = null;
    if (u.pathname.startsWith("/assets/") || u.pathname === "/remoteEntry.js" || u.pathname === "/manifest.json") file = path.join(DIST, u.pathname);
    else if (req.resourceType() === "document" && !/\.[a-z0-9]+$/i.test(u.pathname) && !u.pathname.startsWith("/rest") && !u.pathname.startsWith("/api")) file = path.join(DIST, "index.html");
    if (file && file.startsWith(DIST) && fs.existsSync(file)) {
      return route.fulfill({ status: 200, contentType: MIME[path.extname(file)] || "application/octet-stream", body: fs.readFileSync(file), headers: { "cache-control": "no-store" } });
    }
    return route.continue();
  });
  console.log(`OVERRIDE_DIST=${DIST}（瀏覽器內以該資料夾取代前端檔案）`);
}
if (process.env.SIMULATE_OFFLINE === "1") {
  await page.route("**/rest/digital-employee/**", (r) => r.fulfill({ status: 503, contentType: "application/json",
    body: JSON.stringify({ error: { code: "AGENT_UNAVAILABLE", message: "HTTP 503 (simulated)" } }) }));
}

await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.waitForTimeout(4000);

// 啟動按鈕（浮動頭像）：量測大小與未讀 badge 是否被裁掉
const launcher = await page.evaluate(() => {
  const b = document.querySelector('[data-testid="de-launcher-btn"]'); if (!b) return null;
  const r = b.getBoundingClientRect(); const a = b.querySelector("img");
  const badge = b.querySelector(".de-unread-badge");
  return { btn: Math.round(r.width), avatar: a ? Math.round(a.getBoundingClientRect().width) : null, overflow: getComputedStyle(b).overflow, hasBadge: !!badge };
});
rec("LAUNCHER", !!launcher && launcher.overflow === "visible", `launcher=${JSON.stringify(launcher)}（overflow 需為 visible，badge 才不會被裁）`);
await page.screenshot({ path: `${SHOT}/${PREFIX}00_launcher.png`, clip: { x: 1440 - 140, y: 900 - 140, width: 140, height: 140 } });

await page.locator('[data-testid="de-launcher-btn"]').click();
await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
await page.waitForTimeout(3000);

// ---- 1) header：頭像尺寸、版面、副標 ----
const header = await page.evaluate(() => {
  const q = (s) => document.querySelector(s); const box = (e) => { if (!e) return null; const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom }; };
  const panel = box(q('[data-testid="de-panel"]')); const hd = box(q(".de-panel-header"));
  const img = q('[data-testid="de-header-avatar"]'); const title = q(".de-header-title"); const dot = q(".de-status-dot");
  const ctrls = [...document.querySelectorAll(".de-header-controls button")].map(box);
  const sub = [...document.querySelectorAll(".de-panel-header *")].filter((e) => /Clinical Assistant|臨床檢驗助理|Dev Hybrid|PHI/i.test(e.textContent) && e.children.length === 0);
  const t = box(title); const a = box(img);
  const cs = img ? getComputedStyle(img) : null;
  return { panel, hd, avatar: a, avatarLoaded: !!img && img.complete && img.naturalWidth > 0, radius: cs && cs.borderRadius, title: t, titleText: title && title.textContent.trim(), titleOverflowing: title ? title.scrollWidth > title.clientWidth : null,
    dot: box(dot), ctrls, subtitleCount: sub.length, subtitleClassCount: document.querySelectorAll(".de-header-subtitle").length };
});
console.log("header measure:", JSON.stringify({ avatar: header.avatar && [header.avatar.w, header.avatar.h], header: header.hd && [header.hd.w, header.hd.h], title: header.titleText, subtitleCount: header.subtitleCount }));
await page.screenshot({ path: `${SHOT}/${PREFIX}01_panel_${PHASE}.png` });
await page.locator('[data-testid="de-panel"]').screenshot({ path: `${SHOT}/${PREFIX}01b_panel_only_${PHASE}.png` });
await page.screenshot({ path: `${SHOT}/${PREFIX}01c_header_${PHASE}.png`, clip: { x: header.hd.x, y: header.hd.y, width: header.hd.w, height: header.hd.h } });
if (PHASE === "after") {
  const a = header.avatar;
  rec("AVATAR_2X", Math.abs(a.w - BASELINE * 2) <= 1 && Math.abs(a.h - BASELINE * 2) <= 1, `header avatar ${a.w}×${a.h}px（基準 ${BASELINE}px → 期望 ${BASELINE * 2}px）`);
  rec("AVATAR_ROUND_LOADED", header.avatarLoaded && /50%|\d+px/.test(header.radius) && Math.abs(a.w - a.h) < 1, `loaded=${header.avatarLoaded} radius=${header.radius}`);
  rec("SUBTITLE_ABSENT", header.subtitleCount === 0 && header.subtitleClassCount === 0, `subtitle 元素 ${header.subtitleClassCount}、含副標文字的葉節點 ${header.subtitleCount}`);
  const hd = header.hd, t = header.title, c = header.ctrls;
  const inside = (b) => b && b.x >= hd.x - 0.5 && b.r <= hd.r + 0.5 && b.y >= hd.y - 0.5 && b.b <= hd.b + 0.5;
  rec("HEADER_LAYOUT", inside(header.avatar) && inside(t) && c.every(inside) && !header.titleOverflowing && header.avatar.r <= t.x && t.r <= Math.min(...c.map((x) => x.x)) + 0.5,
    `header ${Math.round(hd.w)}×${Math.round(hd.h)}；頭像/標題/${c.length} 個按鈕都在標題列內且不重疊；標題未截斷=${!header.titleOverflowing}`);
  const aMid = a.y + a.h / 2, tMid = t.y + t.h / 2, hMid = hd.y + hd.h / 2;
  rec("TITLE_V_CENTER", Math.abs(tMid - hMid) <= 3 && Math.abs(aMid - hMid) <= 3, `標題中線 ${tMid.toFixed(1)}、頭像中線 ${aMid.toFixed(1)}、標題列中線 ${hMid.toFixed(1)}（容許 3px）`);
  const d = header.dot;
  rec("ONLINE_DOT", !!d && d.w > 0 && Math.abs(d.y + d.h / 2 - tMid) <= 3 && d.x >= header.avatar.r, `狀態點 ${d ? Math.round(d.w) : "-"}px，與標題同列垂直置中；位於頭像右側`);
}

// ---- 2) 各分頁橫幅對比 ----
const probe = (kinds) => page.evaluate((kinds) => {
  const panel = document.querySelector('[data-testid="de-panel"]');
  // 合成探針：以 Carbon 實際輸出的 InlineNotification 結構注入四種 kind（lowContrast，與 widget 用法相同）
  let host = document.getElementById("de-ui-probe");
  if (!host) { host = document.createElement("div"); host.id = "de-ui-probe"; host.style.cssText = "padding:4px"; panel.appendChild(host); }
  host.innerHTML = kinds.map((k) => `<div role="status" class="cds--inline-notification cds--inline-notification--low-contrast cds--inline-notification--${k} de-inline-notif" data-probe="${k}">
    <div class="cds--inline-notification__details"><svg class="cds--inline-notification__icon" width="20" height="20" viewBox="0 0 32 32"><circle cx="16" cy="16" r="12"/></svg>
    <div class="cds--inline-notification__text-wrapper"><div class="cds--inline-notification__title">${k} title: Manual run completed (SUCCESS).</div><div class="cds--inline-notification__subtitle">${k} subtitle text</div></div></div>
    <button type="button" class="cds--inline-notification__close-button" aria-label="close"><svg class="cds--inline-notification__close-icon" width="16" height="16" viewBox="0 0 32 32"><path d="M24 9.4L22.6 8 16 14.6 9.4 8 8 9.4 14.6 16 8 22.6 9.4 24 16 17.4 22.6 24 24 22.6 17.4 16z"/></svg></button></div>`).join("");
}, kinds);

const auditBanners = () => page.evaluate(() => {
  const parse = (s) => { const m = String(s).match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[,\s/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = ({ r, g, b }) => { const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const blend = (t, b) => ({ r: t.r * t.a + b.r * (1 - t.a), g: t.g * t.a + b.g * (1 - t.a), b: t.b * t.a + b.b * (1 - t.a), a: 1 });
  const bgOf = (el) => { const st = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) { st.push(c); if (c.a >= 1) break; } } let bg = { r: 255, g: 255, b: 255, a: 1 }; for (let i = st.length - 1; i >= 0; i--) bg = blend(st[i], bg); return bg; };
  const ratio = (fg, bg) => { const a = lum(fg), b = lum(bg); return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 100) / 100; };
  const out = [];
  const roots = document.querySelectorAll('[data-testid="de-panel"] :is(.cds--inline-notification, .de-offline-banner, .de-legacy-notice, .de-safety-callout, .de-secret-once-box, .de-inline-error, .de-inline-success, .de-msg--error)');
  for (const root of roots) {
    const rr = root.getBoundingClientRect(); if (!rr.width || !rr.height || getComputedStyle(root).display === "none") continue;
    const kind = root.dataset.probe ? `probe:${root.dataset.probe}` : "real";
    const name = (root.className && String(root.className).split(" ").filter((c) => /inline-notification--(success|error|warning|info)$|de-/.test(c)).slice(0, 2).join(" ")) || root.tagName;
    const bg = bgOf(root);
    const parts = [root, ...root.querySelectorAll("*")].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()));
    for (const e of parts) {
      const cs = getComputedStyle(e); const fg = blend(parse(cs.color), bgOf(e));
      out.push({ kind, el: name, type: "text", text: [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" ").trim().slice(0, 50), ratio: ratio(fg, bgOf(e)), min: 4.5, fg: cs.color, bg: `rgb(${bgOf(e).r | 0}, ${bgOf(e).g | 0}, ${bgOf(e).b | 0})` });
    }
    for (const svg of root.querySelectorAll("svg")) {   // 圖示（非文字，WCAG 1.4.11 ≥ 3:1）
      const f = parse(getComputedStyle(svg).fill); if (!f) continue;
      out.push({ kind, el: name, type: svg.getAttribute("class")?.includes("close") ? "close-icon" : "icon", text: "", ratio: ratio(blend(f, bg), bg), min: 3, fg: getComputedStyle(svg).fill, bg: `rgb(${bg.r | 0}, ${bg.g | 0}, ${bg.b | 0})` });
    }
  }
  return out;
});

const tabs = [["Chat", null], ["Schedules", "Schedules"], ["Alerts", "Alerts"], ["Settings", "Settings"]];
const all = [];
for (const [label, hasText] of tabs) {
  if (hasText) {
    const t = page.locator(".de-tab-btn", { hasText }).first();
    if (!(await t.count())) { rec(`TAB_${label}`, false, "找不到分頁"); continue; }
    await t.click(); await page.waitForTimeout(2500);
  }
  await probe(["success", "error", "warning", "info"]);
  const rows = (await auditBanners()).map((x) => ({ tab: label, ...x }));
  all.push(...rows);
  await page.screenshot({ path: `${SHOT}/${PREFIX}02_banners_${label}_${PHASE}.png` });
  await page.evaluate(() => document.getElementById("de-ui-probe")?.remove());
  // 只留真實橫幅再截一張（Schedules 的成功／失敗橫幅、離線橫幅）
  await page.screenshot({ path: `${SHOT}/${PREFIX}03_${label}_${PHASE}.png` });
}
// 真實的 Schedules 成功橫幅（若環境中有排程可手動執行）：盡力觸發，沒有就略過（探針已涵蓋同結構）
try {
  await page.locator(".de-tab-btn", { hasText: "Schedules" }).first().click(); await page.waitForTimeout(1500);
  const runBtn = page.locator('[data-testid^="de-schedule-run"], button:has-text("Run now"), button:has-text("Run Now")').first();
  if (await runBtn.count()) {
    await runBtn.click(); await page.waitForTimeout(6000);
    const rows = (await auditBanners()).filter((x) => x.kind === "real").map((x) => ({ tab: "Schedules(real run)", ...x }));
    all.push(...rows); await page.screenshot({ path: `${SHOT}/${PREFIX}04_schedules_real_run_${PHASE}.png` });
    console.log(`真實排程手動執行後量到 ${rows.length} 筆橫幅量測`);
  } else console.log("（環境中沒有可手動執行的排程，略過真實成功橫幅；以探針驗證）");
} catch (e) { console.log("真實排程執行略過：", String(e).slice(0, 120)); }

await browser.close();
const fails = all.filter((x) => x.ratio < x.min);
const worst = all.length ? Math.min(...all.map((x) => x.ratio / x.min)) : 0;
rec("BANNERS_COVERED", ["Chat", "Schedules", "Alerts", "Settings"].every((t) => all.some((x) => x.tab === t && x.kind.startsWith("probe:"))) && ["success", "error", "warning", "info"].every((k) => all.some((x) => x.kind === `probe:${k}`)),
  `量測 ${all.length} 筆（4 分頁 × 4 種 kind 探針 + 真實橫幅）`);
if (PHASE === "after") rec("BANNER_CONTRAST", fails.length === 0, `文字 ≥ 4.5:1、圖示 ≥ 3:1；低於門檻 ${fails.length} 筆`);
const seen = new Set();
for (const f of fails.filter((x) => { const k = [x.kind, x.type, x.fg, x.bg].join("|"); if (seen.has(k)) return false; seen.add(k); return true; }))
  console.log(`  ${PHASE === "before" ? "(before)" : "LOW"} ${f.ratio}\t${f.tab}\t${f.kind}\t${f.type}\t"${f.text}"\tfg=${f.fg} bg=${f.bg}`);
const minText = Math.min(...all.filter((x) => x.type === "text").map((x) => x.ratio));
console.log(`最低文字對比 ${minText}`);
fs.writeFileSync(path.join(LOGS, `${PREFIX}widget_ui_${PHASE}.json`), JSON.stringify({ base: BASE, phase: PHASE, at: new Date().toISOString(), header, launcher, minText, fails, results, all }, null, 1));
const failed = results.filter((r) => !r.ok);
console.log(`${PHASE === "before" ? "基準量測完成" : failed.length ? "有失敗項目" : "全部通過"}（${results.length - failed.length}/${results.length}）`);
process.exit(PHASE === "before" ? 0 : failed.length ? 1 : 0);
