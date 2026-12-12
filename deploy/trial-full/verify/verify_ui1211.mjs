// oe-full: widget follows the OpenELIS locale / no translate button / opens on a new chat / text-size control.
//   BASE_URL=<https url of the stack>  CREDS_FILE=<file with username=/password= lines>  node verify/verify_ui1211.mjs
// Optional: SHOT_DIR, SHOT_PREFIX (default ui1211_), LOG_DIR, VER (default v1), PLAYWRIGHT_MODULE.  Credentials are only read from env / CREDS_FILE and never printed.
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
const PREFIX = process.env.SHOT_PREFIX || "ui1211_";
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("missing password (DEMO_USER_PASSWORD or CREDS_FILE)"); process.exit(2); }

const results = [];
const rec = (id, ok, note) => { results.push({ id, ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const shot = async (page, name) => { const f = `${SHOT}/${PREFIX}${name}_${VER}.png`; await page.screenshot({ path: f }); return f; };

// expected strings (from frontend/src/components/digitalEmployee/i18n)
const LOCALES = [
  { code: "en", tab: "Schedules", welcome: "How can I assist your lab today?", fb: false },
  { code: "fr", tab: "Planifications", welcome: "Comment puis-je aider votre laboratoire aujourd'hui ?", fb: false },
  { code: "es", tab: "Programaciones", welcome: "¿Cómo puedo ayudar hoy a su laboratorio?", fb: false },
  { code: "zh", tab: "计划任务", welcome: "今天需要数字医检师协助什么？", fb: false },
  { code: "id", tab: "Schedules", welcome: "How can I assist your lab today?", fb: true },   // untranslated -> English fallback
];

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"], ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}) });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
page.setDefaultTimeout(60000);
const chatReqs = [];
page.on("request", (r) => {
  if (/\/rest\/digital-employee\/chat/.test(r.url()) && r.method() === "POST") {
    let body = {}; try { body = JSON.parse(r.postData() || "{}"); } catch {}
    const h = r.headers();
    chatReqs.push({ bodyLocale: body.locale, xOeLocale: h["x-oe-locale"], acceptLanguage: h["accept-language"] });
  }
});

await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.waitForTimeout(5000);

const launcher = page.locator('[data-testid="de-launcher-btn"]');
const panel = page.locator('[data-testid="de-panel"]');
const openPanel = async () => { if (!(await panel.isVisible())) { await launcher.click(); await panel.waitFor({ state: "visible" }); } await page.waitForTimeout(800); };
const text = async () => (await panel.innerText()).replace(/\s+/g, " ");
const ask = async (msg) => {
  const n = chatReqs.length;
  await page.locator('[data-testid="de-chat-input"]').fill(msg);
  await page.locator('[data-testid="de-chat-send"]').click();
  const t0 = Date.now();
  while (chatReqs.length <= n && Date.now() - t0 < 30000) await page.waitForTimeout(300);
  await page.waitForTimeout(3500);
};

// ---- 1) locale follows OpenELIS (live, no reload) ----
await openPanel();
await page.evaluate(() => { window.__noReloadMarker = 42; });
for (const L of LOCALES) {
  const how = await setOeLocale(page, L.code);
  if (how === "storage") await page.evaluate(() => { window.__noReloadMarker = 42; });
  await openPanel();
  await page.locator('[data-testid="de-tab-chat"]').click();
  const t = await text();
  const live = how === "select" ? (await page.evaluate(() => window.__noReloadMarker)) === 42 : null;
  rec(`LOCALE_${L.code}_UI`, t.includes(L.tab) && t.includes(L.welcome), `OE locale=${L.code} (via ${how}${live === null ? "" : `, no reload=${live}`}) widget shows tab「${L.tab}」${t.includes(L.tab)} / welcome ${t.includes(L.welcome)}${L.fb ? " (English fallback)" : ""}`);
  if (live !== null) rec(`LOCALE_${L.code}_NO_RELOAD`, live, "page was not reloaded when the locale was switched");
  rec(`LOCALE_${L.code}_NO_TRANSLATE_BTN`, (await page.locator('[data-testid="de-lang-toggle"]').count()) === 0 && !/繁體中文/.test(await panel.innerHTML()), "no translate button in header");
  await shot(page, `locale_${L.code}_welcome`);
  // chat payload carries the OpenELIS locale
  await ask("Show weekly lab volume");
  const last = chatReqs.at(-1) || {};
  rec(`LOCALE_${L.code}_API`, last.bodyLocale === L.code && String(last.xOeLocale).startsWith(L.code), `chat payload locale=${last.bodyLocale} X-OE-Locale=${last.xOeLocale}`);
  await shot(page, `locale_${L.code}_chat`);
  const reply = (await page.locator(".de-msg--assistant").last().innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 160);
  console.log(`   [${L.code}] assistant reply (mock LLM on the box): ${reply}`);
}

// ---- 2) after a reload the locale chosen in the dropdown is kept (default-en script only on first visit) ----
await setOeLocale(page, "fr");
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(5000);
rec("LOCALE_KEPT_AFTER_RELOAD", (await page.evaluate(() => localStorage.getItem("locale"))) === "fr", `localStorage.locale after reload = ${await page.evaluate(() => localStorage.getItem("locale"))}`);
await openPanel();
rec("LOCALE_KEPT_WIDGET", (await text()).includes("Planifications"), "widget still French after reload");

// ---- 3) opens on a new chat ----
await setOeLocale(page, "en");
await openPanel();
await ask("Check overdue tests");
const hasOld = (await panel.locator(".de-msg--user").count()) > 0;
await shot(page, "newchat_01_old_conversation");
await page.locator('[data-testid="de-close-btn"]').click();
await panel.waitFor({ state: "hidden" });
await openPanel();
rec("NEWCHAT_REOPEN", hasOld && (await panel.locator(".de-msg--user").count()) === 0 && (await text()).includes("How can I assist your lab today?"), `old conversation existed=${hasOld}; after close/reopen welcome shown, user bubbles=${await panel.locator(".de-msg--user").count()}`);
await shot(page, "newchat_02_after_reopen");
await ask("Check overdue tests");
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(5000);
await openPanel();
rec("NEWCHAT_AFTER_RELOAD", (await panel.locator(".de-msg--user").count()) === 0 && (await text()).includes("How can I assist your lab today?"), "after page reload the widget opens on the welcome screen");
await shot(page, "newchat_03_after_reload");

// ---- 4) text size ----
const root = page.locator(".de-widget-root");
await page.locator('[data-testid="de-launcher-btn"]').isVisible();
await ask("Show weekly lab volume");   // gives a chart, a card and Carbon buttons to measure
const measure = () => page.evaluate(() => {
  const px = (sel, pick) => { const e = document.querySelector(sel); return e ? parseFloat(getComputedStyle(e).fontSize) : null; };
  return {
    scale: getComputedStyle(document.querySelector(".de-widget-root")).getPropertyValue("--de-fs").trim(),
    tab: px(".de-widget-root .de-tab-btn"), title: px(".de-widget-root .de-header-title"), input: px(".de-widget-root .de-chat-input"),
    send: px('.de-widget-root [data-testid="de-chat-send"]'), chartLabel: px(".de-widget-root .de-svg-axis-text"),
    bubble: px(".de-widget-root .de-msg-bubble"), ctx: px(".de-widget-root .de-context-pill"),
  };
});
const sizes = {};
for (const id of ["small", "standard", "large", "xlarge"]) {
  await page.locator('[data-testid="de-fontsize-btn"]').click();
  await page.locator(`[data-testid="de-fontsize-${id}"]`).click();
  await page.waitForTimeout(400);
  sizes[id] = await measure();
  await shot(page, `fontsize_${id}`);
}
console.log("   sizes:", JSON.stringify(sizes));
const ratio = (k, a, b) => sizes[a][k] && sizes[b][k] ? sizes[a][k] / sizes[b][k] : NaN;
const near = (x, y) => Math.abs(x - y) < 0.06;
for (const k of ["tab", "input", "send", "chartLabel", "bubble", "ctx"]) {
  const okk = near(ratio(k, "small", "standard"), 0.9) && near(ratio(k, "large", "standard"), 1.125) && near(ratio(k, "xlarge", "standard"), 1.25);
  rec(`FONTSIZE_SCALE_${k}`, okk, `${k}: small/std=${ratio(k, "small", "standard").toFixed(3)} large/std=${ratio(k, "large", "standard").toFixed(3)} xlarge/std=${ratio(k, "xlarge", "standard").toFixed(3)}`);
}
// persistence + default
await page.locator('[data-testid="de-fontsize-btn"]').click(); await page.locator('[data-testid="de-fontsize-xlarge"]').click();
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(5000); await openPanel();
rec("FONTSIZE_PERSIST", (await root.getAttribute("data-de-font-size")) === "xlarge", `after reload data-de-font-size=${await root.getAttribute("data-de-font-size")}`);
await shot(page, "fontsize_persist_after_reload");
await page.evaluate(() => localStorage.removeItem("de_font_size"));
await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(5000); await openPanel();
const def = await measure();
rec("FONTSIZE_DEFAULT_LARGE", (await root.getAttribute("data-de-font-size")) === "large" && near(Number(def.scale), 1.125), `default level=${await root.getAttribute("data-de-font-size")} scale=${def.scale} (one step larger than the old size = standard 1.0)`);
await page.locator('[data-testid="de-fontsize-btn"]').click();
await shot(page, "fontsize_menu_open_default");

fs.writeFileSync(path.join(LOGS, `verify_ui1211_${VER}.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), results, sizes, chatReqs }, null, 1));
await browser.close();
const bad = results.filter((r) => !r.ok);
console.log(`\n${results.length - bad.length}/${results.length} PASS`);
process.exit(bad.length ? 1 : 0);
