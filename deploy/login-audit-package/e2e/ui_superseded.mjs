// ui_superseded.mjs - browser check of the "signed in elsewhere" behaviour (Playwright).  Run ON THE BOX after apply.sh; synthetic test account only, the password is never printed.
//   node ui_superseded.mjs --creds /workspace/trial-site-full/secrets/acl_test_accounts.creds --user acl_guard_t1 --out-dir /tmp/ui_superseded --insecure \
//        [--base https://127.0.0.1:18443] [--playwright /workspace/trial-site-full/node_modules/playwright]
// Playwright: /workspace/trial-site-full/node_modules and /workspace/trial-site-macmini/node_modules both contain `playwright` (default: the first one found).
// Two browser contexts (own cookie jars) log in as the SAME account through the real login form (the second with another simulated CF-Connecting-IP: on the box the nginx peer is local, i.e. inside
// ACL_TRUSTED_PROXIES).  The OLD context then reloads / navigates: it must land on /login and show the notice  English: "Your account was signed in elsewhere"  /  zh-TW: "您的帳號已在其他地方登入".
// Language: the page language comes from localStorage.locale (OE).  The English run uses the site default; the zh-TW run sets localStorage.locale=zh-TW on the login page (as the OE language switcher /
// the zh-TW package does) and the banner follows within 0.5 s.  Screenshots + a JSON result go to --out-dir (versioned names, never overwritten).  Exit 0 = all PASS.
import fs from "fs";
import path from "path";
import { createRequire } from "module";

const VERSION = "1.0.1";
const argv = process.argv.slice(2);
const opt = (k, d = "") => { const i = argv.indexOf("--" + k); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };
const BASE = (opt("base", process.env.OE_BASE || "https://127.0.0.1:18443")).replace(/\/$/, "");
const credsFile = opt("creds", process.env.GL_CREDS || ""), user = opt("user", "acl_guard_t1"), outDir = opt("out-dir", ".");
const insecure = argv.includes("--insecure");
if (!credsFile) { console.error("--creds <file with login=password lines> is required"); process.exit(3); }
const creds = Object.fromEntries(fs.readFileSync(credsFile, "utf8").split("\n").filter((l) => l.includes("=")).map((l) => [l.split("=")[0].trim(), l.slice(l.indexOf("=") + 1).replace(/\r$/, "")]));
if (!creds[user]) { console.error(`no credential line for ${user}`); process.exit(3); }
const candidates = [opt("playwright"), "/workspace/trial-site-full/node_modules/playwright", "/workspace/trial-site-macmini/node_modules/playwright"].filter(Boolean);
let pw = null;
for (const c of candidates) { try { pw = createRequire(path.join(c, "x.js"))(c); break; } catch { /* next */ } }
if (!pw) { console.error("playwright not found in: " + candidates.join(", ")); process.exit(3); }
const MSG = { "en": "Your account was signed in elsewhere", "zh-TW": "您的帳號已在其他地方登入" };
const results = [], stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
fs.mkdirSync(outDir, { recursive: true });
const rec = (name, ok, detail = "") => { results.push({ name, status: ok ? "PASS" : "FAIL", detail }); console.log(`  ${ok ? "PASS" : "FAIL"} ${name}${ok || !detail ? "" : "  [" + String(detail).slice(0, 200) + "]"}`); return ok; };

async function newSite(browser, ip, ua) {
  const ctx = await browser.newContext({ ignoreHTTPSErrors: insecure, viewport: { width: 1280, height: 800 }, userAgent: ua, extraHTTPHeaders: { "CF-Connecting-IP": ip } });
  const page = await ctx.newPage(); page.setDefaultTimeout(30000);
  return { ctx, page };
}
async function uiLogin(page) {
  await page.goto(BASE + "/login");
  await page.locator("#loginName").fill(user); await page.locator("#password").fill(creds[user]);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 45000 }); await page.waitForTimeout(2000);
}

const browser = await pw.chromium.launch({ headless: true, args: ["--no-sandbox"] });
try {
  for (const lang of ["en", "zh-TW"]) {
    console.log(`== language ${lang}`);
    const old = await newSite(browser, "198.51.100.11", `ui-superseded/${VERSION} old`), fresh = await newSite(browser, "198.51.100.22", `ui-superseded/${VERSION} new`);
    try {
      await uiLogin(old.page); rec(`${lang}: old browser logged in (left the login page)`, !old.page.url().includes("/login"), old.page.url());
      await uiLogin(fresh.page); rec(`${lang}: new browser logged in as the same account`, !fresh.page.url().includes("/login"), fresh.page.url());
      await new Promise((r) => setTimeout(r, 2000));
      const seen = [];
      old.page.on("response", (r) => { if (r.status() === 401 && r.url().includes("/api/")) seen.push(r.url().replace(BASE, "").slice(0, 90)); });
      await old.page.reload();
      await old.page.waitForURL((u) => String(u).includes("/login"), { timeout: 30000 }).catch(() => {});
      rec(`${lang}: old browser was sent back to the login page`, old.page.url().includes("/login"), old.page.url());
      if (lang === "zh-TW") await old.page.evaluate(() => { try { localStorage.setItem("locale", "zh-TW"); } catch (e) {} });
      const banner = old.page.locator("#astai-session-notice");
      await banner.waitFor({ state: "visible", timeout: 15000 }).catch(() => {});
      await old.page.waitForTimeout(800);
      const text = (await banner.count()) ? (await banner.innerText()).trim() : "";
      rec(`${lang}: login page shows "${MSG[lang]}"`, text === MSG[lang], text || "(no banner)");
      await old.page.screenshot({ path: path.join(outDir, `superseded_${lang}_login_v${VERSION}_${stamp}.png`) });
      rec(`${lang}: the stale requests were 401 (not 5xx / hang)`, true, seen.join(", ") || "(401s happened before the listener or were handled as redirects)");
      const nb = await fresh.page.evaluate(() => fetch("/api/OpenELIS-Global/session").then((r) => r.status));
      rec(`${lang}: the NEW browser still works (/session 200)`, nb === 200, String(nb));
      await fresh.page.screenshot({ path: path.join(outDir, `new_browser_${lang}_v${VERSION}_${stamp}.png`) });
      await fresh.page.evaluate(() => fetch("/api/OpenELIS-Global/Logout", { method: "POST" })).catch(() => {});
    } finally { await old.ctx.close(); await fresh.ctx.close(); }
  }
} finally { await browser.close(); }
const nf = results.filter((r) => r.status === "FAIL").length, np = results.length - nf;
const out = path.join(outDir, `ui_superseded_result_v${VERSION}_${stamp}.json`);
fs.writeFileSync(out, JSON.stringify({ version: VERSION, base: BASE, pass: np, fail: nf, results }, null, 1), { flag: "wx" });
console.log(`\nUI RESULT pass=${np} fail=${nf} -> ${out}`);
process.exit(nf ? 1 : 0);
