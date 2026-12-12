// oe-full: glass B look + layout matrix (4 text sizes x 5 locales) + no-backdrop-filter fallback.
//   BASE_URL=<https url>  CREDS_FILE=<file with username=/password= lines>  node verify/verify_glassB.mjs
// Optional: SHOT_DIR, SHOT_PREFIX (default ui1211_glassB_), LOG_DIR, VER (default v1), PLAYWRIGHT_MODULE, CHROME_PATH. Credentials are never printed.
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
const BASE = (process.env.BASE_URL || "").replace(/\/$/, "");
if (!BASE) { console.error("missing BASE_URL"); process.exit(2); }
const VER = process.env.VER || "v1";
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const PREFIX = process.env.SHOT_PREFIX || "ui1211_glassB_";
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("missing password"); process.exit(2); }

const results = [];
const rec = (id, ok, note) => { results.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const shot = async (page, name) => { const f = `${SHOT}/${PREFIX}${name}_${VER}.png`; await page.screenshot({ path: f }); return f; };
const SIZES = ["small", "standard", "large", "xlarge"];
const LOCALES = ["en", "fr", "es", "zh", "id"];
const chromePath = process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {};

// ---- in-page layout audit -------------------------------------------------------------------------
const audit = () => {
  const panel = document.querySelector('[data-testid="de-panel"]');
  const P = panel.getBoundingClientRect();
  const issues = [];
  const inside = (r, slack = 1) => r.left >= P.left - slack && r.right <= P.right + slack && r.top >= P.top - slack && r.bottom <= P.bottom + slack;
  const name = (e) => `${e.tagName.toLowerCase()}.${String(e.className).split(" ")[0]}${e.getAttribute("data-testid") ? `[${e.getAttribute("data-testid")}]` : ""}`;
  // 1) panel inside the viewport
  if (!(P.left >= 0 && P.top >= 0 && P.right <= innerWidth + 1 && P.bottom <= innerHeight + 1)) issues.push(`panel outside viewport ${JSON.stringify(P)}`);
  // 2) no horizontal overflow in the chrome (header / tabs / composer / context row)
  const chrome = panel.querySelectorAll(".de-panel-header, .de-panel-header *, .de-tabs-bar, .de-tabs-bar *, .de-chat-composer, .de-chat-composer *, .de-context-row, .de-context-row *");
  for (const e of chrome) {
    if (e.closest("svg")) continue;
    if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline" && getComputedStyle(e).overflowX !== "visible") issues.push(`scrollWidth>clientWidth ${name(e)} ${e.scrollWidth}>${e.clientWidth}`);
    if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === "visible" && e.clientWidth > 0 && getComputedStyle(e).display !== "inline") issues.push(`content overflows ${name(e)} ${e.scrollWidth}>${e.clientWidth}`);
    const r = e.getBoundingClientRect();
    if (r.width > 0 && !inside(r)) issues.push(`outside panel ${name(e)}`);
  }
  // 3) header: brand and controls must not overlap
  const brand = panel.querySelector(".de-header-brand").getBoundingClientRect();
  const ctl = panel.querySelector(".de-header-controls").getBoundingClientRect();
  if (brand.right > ctl.left + 0.5) issues.push(`header brand/controls overlap ${brand.right.toFixed(1)}>${ctl.left.toFixed(1)}`);
  const btns = [...panel.querySelectorAll(".de-header-controls > *")].map((e) => e.getBoundingClientRect());
  for (let i = 1; i < btns.length; i++) if (btns[i].left < btns[i - 1].right - 0.5) issues.push("header buttons overlap");
  // 4) tabs: no overlap, no mid-word break
  const tabs = [...panel.querySelectorAll(".de-tab-btn")];
  const tr = tabs.map((t) => t.getBoundingClientRect());
  for (let i = 1; i < tr.length; i++) if (tr[i].left < tr[i - 1].right - 0.5) issues.push("tabs overlap");
  const tabInfo = [];
  for (const t of tabs) {
    const span = t.querySelector("span:not(.de-tab-count)");
    const tn = span.firstChild; const txt = tn.textContent;
    let broken = [];
    const re = /\S+/g; let m;
    while ((m = re.exec(txt))) {
      const rg = document.createRange(); rg.setStart(tn, m.index); rg.setEnd(tn, m.index + m[0].length);
      const tops = new Set([...rg.getClientRects()].map((q) => Math.round(q.top)));
      if (tops.size > 1) broken.push(m[0]);
    }
    const lines = new Set([...(() => { const rg = document.createRange(); rg.selectNodeContents(tn); return rg.getClientRects(); })()].map((q) => Math.round(q.top))).size;
    tabInfo.push({ txt, lines, h: Math.round(t.getBoundingClientRect().height) });
    if (broken.length) issues.push(`tab word broken mid-word: ${broken.join(",")} (${txt})`);
    if (/[­]/.test(span.innerText) ) issues.push("soft hyphen in tab");
    if (span.getBoundingClientRect().right > t.getBoundingClientRect().right + 0.5 || span.getBoundingClientRect().left < t.getBoundingClientRect().left - 0.5) issues.push(`tab label overflows its tab: ${txt}`);
  }
  // 5) composer reachable inside the panel
  const comp = panel.querySelector(".de-chat-composer");
  if (comp) { const r = comp.getBoundingClientRect(); if (!inside(r)) issues.push("composer outside panel"); }
  return { issues, tabInfo, panel: { w: Math.round(P.width), h: Math.round(P.height) } };
};
// ---- colour helpers (composite over WHITE = worst case for a translucent dark bar) ------------------
const colorProbe = () => {
  const px = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const a = m[1].split(/[ ,/]+/).map(Number); return { r: a[0], g: a[1], b: a[2], a: a[3] === undefined ? 1 : a[3] }; };
  const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const cr = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  const white = { r: 255, g: 255, b: 255, a: 1 };
  const q = (s) => document.querySelector(s);
  const hdrBg = over(px(getComputedStyle(q(".de-panel-header")).backgroundColor), white);
  const tabBg = over(px(getComputedStyle(q(".de-tabs-bar")).backgroundColor), white);
  const fg = (s) => px(getComputedStyle(q(s)).color);
  const btnBg = over(px(getComputedStyle(q(".de-fontsize-btn")).backgroundColor), hdrBg);
  const inactive = [...document.querySelectorAll(".de-tab-btn:not(.de-tab-btn--active)")][0];
  const dot = px(getComputedStyle(q(".de-status-dot")).backgroundColor);
  return {
    hdrBackdrop: getComputedStyle(q(".de-panel-header")).backdropFilter || getComputedStyle(q(".de-panel-header")).webkitBackdropFilter,
    tabsBackdrop: getComputedStyle(q(".de-tabs-bar")).backdropFilter,
    hdrBg: getComputedStyle(q(".de-panel-header")).backgroundColor,
    title: cr(fg(".de-header-title"), hdrBg), aa: cr(fg(".de-fontsize-btn"), btnBg),
    closeBtn: cr(fg('[data-testid="de-close-btn"]'), btnBg),
    dotVsHeader: cr(dot, hdrBg),
    tabInactive: cr(px(getComputedStyle(inactive).color), tabBg),
    tabActive: cr(px(getComputedStyle(q(".de-tab-btn--active")).color), tabBg),
    font: getComputedStyle(q(".de-widget-root")).fontFamily.slice(0, 60),
    panelBg: getComputedStyle(q(".de-panel")).backgroundColor, contentBg: getComputedStyle(q(".de-tab-content")).backgroundColor,
    border: getComputedStyle(q(".de-panel")).borderTopColor, radius: getComputedStyle(q(".de-panel")).borderTopLeftRadius, shadow: getComputedStyle(q(".de-panel")).boxShadow,
  };
};

async function login(page) {
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.locator("#loginName").fill(USER);
  await page.locator("#password").fill(PASS);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForTimeout(5000);
}
const openPanel = async (page) => {
  const panel = page.locator('[data-testid="de-panel"]');
  if (!(await panel.isVisible())) { await page.locator('[data-testid="de-launcher-btn"]').click(); await panel.waitFor({ state: "visible" }); }
  await page.waitForTimeout(600);
};
const setSize = async (page, id) => {
  await page.locator('[data-testid="de-fontsize-btn"]').click();
  await page.locator(`[data-testid="de-fontsize-${id}"]`).click();
  await page.waitForTimeout(300);
};

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"], ...chromePath });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage(); page.setDefaultTimeout(60000);
await login(page);
await openPanel(page);

// ---- A) look: computed styles + contrast ----
await setSize(page, "standard");
const cp = await page.evaluate(colorProbe);
console.log("   probe:", JSON.stringify(cp));
rec("GLASS_BLUR", /blur\(24px\)/.test(cp.hdrBackdrop || "") && /blur\(24px\)/.test(cp.tabsBackdrop || ""), `header backdrop-filter=${cp.hdrBackdrop} tabs=${cp.tabsBackdrop}`);
rec("GLASS_COLORS", cp.hdrBg === "rgba(28, 28, 30, 0.82)" && cp.panelBg === "rgba(0, 0, 0, 0)" && cp.contentBg === "rgb(255, 255, 255)" && cp.radius === "14px", `header bg=${cp.hdrBg} panel bg=${cp.panelBg} content bg=${cp.contentBg} radius=${cp.radius} border=${cp.border}`);
rec("GLASS_FONT", /apple-system/.test(cp.font), `font-family=${cp.font}`);
for (const [k, min] of [["title", 4.5], ["aa", 4.5], ["closeBtn", 4.5], ["tabInactive", 4.5], ["tabActive", 4.5], ["dotVsHeader", 3]]) rec(`CONTRAST_${k}`, cp[k] >= min, `${k} contrast over a white page (worst case) = ${cp[k].toFixed(2)} (min ${min})`);
await shot(page, "standard_en");   // -> ui1211_glassB_standard_en_<ver>.png (welcome)
await page.locator('[data-testid="de-chat-input"]').fill("Show weekly lab volume");
await page.locator('[data-testid="de-chat-send"]').click();
await page.waitForTimeout(5000);
await shot(page, "standard_en_chat");
await page.locator('[data-testid="de-fontsize-btn"]').click();
await page.waitForTimeout(300);
const menu = await page.evaluate(() => { const m = document.querySelector('[data-testid="de-fontsize-menu"]'); const cs = getComputedStyle(m); const it = document.querySelector(".de-fontsize-item--active"); return { bg: cs.backgroundColor, color: cs.color, bf: cs.backdropFilter, activeBg: getComputedStyle(it).backgroundColor, check: !!it.querySelector(".de-fontsize-check"), items: m.querySelectorAll(".de-fontsize-item").length, inPanel: (() => { const r = m.getBoundingClientRect(), P = document.querySelector('[data-testid="de-panel"]').getBoundingClientRect(); return r.left >= P.left && r.right <= P.right; })() }; });
rec("MENU_DARK", menu.bg === "rgba(44, 44, 46, 0.93)" && menu.items === 4 && menu.check && menu.inPanel, `menu bg=${menu.bg} blur=${menu.bf} active=${menu.activeBg} check=${menu.check} items=${menu.items} inside panel=${menu.inPanel}`);
await shot(page, "menu_open_standard_en");
await page.keyboard.press("Escape"); await page.mouse.click(300, 400); await page.waitForTimeout(300);

// ---- B) layout matrix ----
const matrix = {};
for (const loc of LOCALES) {
  await setOeLocale(page, loc);
  await openPanel(page);
  for (const sz of SIZES) {
    await setSize(page, sz);
    await page.locator('[data-testid="de-tab-chat"]').click();
    const a = await page.evaluate(audit);
    matrix[`${loc}/${sz}`] = a;
    rec(`LAYOUT_${loc}_${sz}`, a.issues.length === 0, a.issues.length ? a.issues.join(" | ") : `no overflow/overlap; tabs ${a.tabInfo.map((t) => `${t.lines}L`).join("/")}`);
    for (const tab of ["schedules", "alerts", "settings"]) {
      await page.locator(`[data-testid="de-tab-${tab}"]`).click(); await page.waitForTimeout(250);
      const b = await page.evaluate(audit);
      if (b.issues.length) rec(`LAYOUT_${loc}_${sz}_${tab}`, false, b.issues.join(" | "));
    }
    await page.locator('[data-testid="de-tab-chat"]').click();
    if (sz === "xlarge" && loc === "fr") await shot(page, "xlarge_fr");
    if (sz === "xlarge" && loc === "en") await shot(page, "xlarge_en");
  }
  await shot(page, `matrix_${loc}_xlarge`);
}
// one chat-with-chart pass at xlarge in fr (widest labels) for the content area
await setOeLocale(page, "fr"); await openPanel(page); await setSize(page, "xlarge");
await page.locator('[data-testid="de-chat-input"]').fill("Show weekly lab volume");
await page.locator('[data-testid="de-chat-send"]').click(); await page.waitForTimeout(5000);
const a2 = await page.evaluate(audit);
rec("LAYOUT_fr_xlarge_with_chart", a2.issues.length === 0, a2.issues.join(" | ") || "ok");
await shot(page, "xlarge_fr_chat");
await setOeLocale(page, "en");
await setSize(page, "large");   // restore the default

// ---- B2) offline look: the header dot turns grey (same grey as the launcher's offline ring), never orange.
// Offline is simulated in this browser only: every Digital MT call answers 503; "Retry" in the banner re-checks at once.
{
  const offlineRoute = (route) => route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "AGENT_UNAVAILABLE", message: "simulated outage (verify_glassB)" } }) });
  await page.route(/\/rest\/digital-employee\//, offlineRoute);
  await page.locator('[data-testid="de-close-btn"]').click();
  await page.locator('[data-testid="de-launcher-btn"][data-connection="offline"]').waitFor({ state: "visible", timeout: 60000 });
  await page.mouse.move(300, 300); await page.waitForTimeout(600);
  const ring = await page.evaluate(() => getComputedStyle(document.querySelector('[data-testid="de-launcher-btn"]')).borderTopColor);
  await openPanel(page);
  const off = await page.evaluate(() => {
    const px = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); const a = m[1].split(/[ ,/]+/).map(Number); return { r: a[0], g: a[1], b: a[2], a: a[3] === undefined ? 1 : a[3] }; };
    const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
    const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
    const cr = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
    const d = document.querySelector(".de-status-dot"); const cs = getComputedStyle(d);
    const hdr = over(px(getComputedStyle(document.querySelector(".de-panel-header")).backgroundColor), { r: 255, g: 255, b: 255, a: 1 });
    const rimM = cs.boxShadow.match(/rgba?\([^)]+\)/);
    return { cls: d.className, bg: cs.backgroundColor, label: d.getAttribute("aria-label"), dotVsHeader: cr(px(cs.backgroundColor), hdr), rimVsHeader: rimM ? cr(over(px(rimM[0]), hdr), hdr) : 0 };
  });
  rec("OFFLINE_DOT_GREY", /de-status-dot--offline/.test(off.cls) && off.bg === "rgb(142, 142, 147)" && off.bg === ring, `offline header dot ${off.bg} === launcher offline ring ${ring} (grey, not orange); aria-label="${off.label}"`);
  rec("OFFLINE_DOT_VISIBLE", Math.max(off.dotVsHeader, off.rimVsHeader) >= 3, `over a white page (worst case): grey vs header ${off.dotVsHeader.toFixed(2)}:1, light rim vs header ${off.rimVsHeader.toFixed(2)}:1 (min 3 on one of them)`);
  await shot(page, "offline_grey_dot_large_en");
  await page.unroute(/\/rest\/digital-employee\//, offlineRoute);
  await page.locator('[data-testid="de-retry-btn"]').click();
  await page.locator(".de-status-dot--online").waitFor({ state: "visible", timeout: 30000 });
  const on = await page.evaluate(() => getComputedStyle(document.querySelector(".de-status-dot")).backgroundColor);
  rec("ONLINE_DOT_GREEN_AGAIN", on === "rgb(52, 199, 89)", `after Retry with the backend answering again: header dot ${on}`);
}
fs.writeFileSync(path.join(LOGS, `verify_glassB_${VER}.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), probe: cp, results, matrix }, null, 1));
await browser.close();

// ---- C) fallback: the @supports rule that adds the blur is neutralised (same effect as a browser without backdrop-filter) ----
{
  const b2 = await chromium.launch({ headless: true, args: ["--no-sandbox"], ...chromePath });
  const c2 = await b2.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
  let rewritten = 0;
  await c2.route(/\.css(\?.*)?$/, async (route) => {
    const resp = await route.fetch(); let body = await resp.text();
    const re = /@supports\s*\(\s*\(\s*-?(?:webkit-)?backdrop-filter\s*:\s*blur\(1px\)\s*\)\s*or\s*\(\s*-?(?:webkit-)?backdrop-filter\s*:\s*blur\(1px\)\s*\)\s*\)/g;
    body = body.replace(re, () => { rewritten++; return "@supports (x-no-such-feature: 1)"; });
    await route.fulfill({ response: resp, body });
  });
  const p2 = await c2.newPage(); p2.setDefaultTimeout(60000);
  await login(p2); await openPanel(p2); await setSize(p2, "standard");
  const fb = await p2.evaluate(colorProbe);
  rec("FALLBACK_OPAQUE", rewritten > 0 && (fb.hdrBackdrop === "none" || !fb.hdrBackdrop) && fb.hdrBg === "rgb(44, 44, 46)", `css rewritten=${rewritten}; header backdrop-filter=${fb.hdrBackdrop} bg=${fb.hdrBg}`);
  for (const [k, min] of [["title", 4.5], ["aa", 4.5], ["closeBtn", 4.5], ["tabInactive", 4.5], ["tabActive", 4.5], ["dotVsHeader", 3]]) rec(`FALLBACK_CONTRAST_${k}`, fb[k] >= min, `${k} = ${fb[k].toFixed(2)} (min ${min})`);
  const fa = await p2.evaluate(audit);
  rec("FALLBACK_LAYOUT", fa.issues.length === 0, fa.issues.join(" | ") || "ok");
  await p2.locator('[data-testid="de-fontsize-btn"]').click(); await p2.waitForTimeout(300);
  await shot(p2, "fallback_no_backdrop_filter_menu");
  await p2.mouse.click(300, 400);
  await shot(p2, "fallback_no_backdrop_filter");
  await b2.close();
}
const bad = results.filter((r) => !r.ok);
fs.writeFileSync(path.join(LOGS, `verify_glassB_${VER}.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), probe: cp, results, matrix }, null, 1));
console.log(`\n${results.length - bad.length}/${results.length} PASS`);
process.exit(bad.length ? 1 : 0);
