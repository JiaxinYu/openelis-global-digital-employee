// oe-full：數位員工 Widget 文字對比度稽核（WCAG AA 4.5:1，經公開網址）。
// 會開啟面板、送出一則訊息（離線時會出現錯誤泡泡），逐一檢查面板內所有可見文字（含停用中的 Send）的前景/背景對比。
// 用法：FULL_URL=<公開網址> DEMO_USER_PASSWORD=... node verify/verify_contrast.mjs；SHOT_PREFIX 預設 contrast_。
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
const PREFIX = process.env.SHOT_PREFIX || "contrast_";
fs.mkdirSync(SHOT, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("缺少密碼：請設定 DEMO_USER_PASSWORD 或 CREDS_FILE"); process.exit(2); }

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true })).newPage();
page.setDefaultTimeout(60000);
// SIMULATE_OFFLINE=1：只在這個瀏覽器裡把數位員工 API 全部改回 503（不影響伺服器），用來檢查離線橫幅、Retry、錯誤泡泡、停用的 Send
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
await page.locator('[data-testid="de-launcher-btn"]').click();
await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
await page.waitForTimeout(3000);

const audit = () => page.evaluate(() => {
  const parse = (s) => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[,\s/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = ({ r, g, b }) => { const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const blend = (top, bot) => ({ r: top.r * top.a + bot.r * (1 - top.a), g: top.g * top.a + bot.g * (1 - top.a), b: top.b * top.a + bot.b * (1 - top.a), a: 1 });
  const bgOf = (el) => { const stack = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) { stack.push(c); if (c.a >= 1) break; } } let bg = { r: 255, g: 255, b: 255, a: 1 }; for (let i = stack.length - 1; i >= 0; i--) bg = blend(stack[i], bg); return bg; };
  const opac = (el) => { let o = 1; for (let e = el; e; e = e.parentElement) o *= Number(getComputedStyle(e).opacity); return o; };
  const out = [];
  const root = document.querySelector('[data-testid="de-panel"]');
  const els = [...root.querySelectorAll("*")].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || (e.tagName === "INPUT" || e.tagName === "TEXTAREA") && e.placeholder);
  for (const e of els) {
    const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    if (!r.width || !r.height || cs.visibility === "hidden" || cs.display === "none") continue;
    if (e.closest(".de-panel-header")) continue; // 深色標題列（白字/黑底）另計
    const bg = bgOf(e); let fg = parse(cs.color); fg = blend({ ...fg, a: fg.a * opac(e) }, bg);
    const L1 = lum(fg), L2 = lum(bg); const ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const text = ([...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" ").trim() || e.placeholder || "").slice(0, 40);
    out.push({ text, cls: (e.className && e.className.baseVal === undefined ? String(e.className) : "").split(" ").slice(0, 2).join(" "), ratio: Math.round(ratio * 100) / 100, fg: cs.color, bg: `rgb(${bg.r|0}, ${bg.g|0}, ${bg.b|0})`, disabled: !!e.closest("button:disabled") });
  }
  return out;
});

const results = {};
results.panel = await audit();
await page.screenshot({ path: `${SHOT}/${PREFIX}01_panel.png` });
await page.locator('[data-testid="de-chat-input"]').fill("contrast check");
await page.waitForTimeout(800); // 等 Carbon 按鈕顏色 transition 結束
results.typed = await audit();
await page.locator('[data-testid="de-chat-send"]').click();
await page.waitForTimeout(Number(process.env.WAIT_MS || 20000));
results.after_send = await audit();
await page.screenshot({ path: `${SHOT}/${PREFIX}02_after_send.png` });
for (const tab of ["Schedules", "Alerts", "Settings"]) {
  const t = page.locator(".de-tab-btn", { hasText: tab }).first();
  if (await t.count()) { await t.click(); await page.waitForTimeout(2500); results["tab_" + tab] = await audit(); await page.screenshot({ path: `${SHOT}/${PREFIX}03_tab_${tab}.png` }); }
}
await browser.close();
const all = Object.entries(results).flatMap(([k, v]) => v.map((x) => ({ state: k, ...x })));
const seen = new Set(); const fails = all.filter((x) => x.ratio < 4.5).filter((x) => { const key = x.text + x.cls + x.fg + x.bg; if (seen.has(key)) return false; seen.add(key); return true; });
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(LOGS, { recursive: true });
fs.writeFileSync(path.join(LOGS, `${PREFIX}audit.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), checked: all.length, fails, results }, null, 1));
console.log(`checked ${all.length} text nodes; min ratio ${Math.min(...all.map((x) => x.ratio))}; below 4.5: ${fails.length}`);
for (const f of fails) console.log(`  ${f.ratio}\t${f.state}\t${f.disabled ? "[disabled] " : ""}${f.cls}\t"${f.text}"\tfg=${f.fg} bg=${f.bg}`);
process.exit(fails.length ? 1 : 0);
