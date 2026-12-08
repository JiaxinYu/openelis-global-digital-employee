// Pass 1 — 爬頁（Playwright）。偵測：未翻譯英文、key 外露、亂碼、溢出／截字、簡體字／大陸用語；
// 並驗證 zh-TW ↔ en 來回切換與重新整理後記住。
//   node tests/i18n/pass1_crawl.mjs --mode sim|live --base-url https://trial.astai.me \
//        --creds <login:password 檔，mode 600> [--login acl_admin_m] --out DIR --shots DIR [--allow-file FILE] [--max-pages 60]
// sim：對公開網址，但以 page.route 攔截 index.html，換成「實際執行部署包 apply_zh_tw.sh（假 docker、暫存目錄）」產生的版本；
//      新 chunk 由本機提供；/rest/supportedlocales/active 回應補上 zh-TW。不改動線上任何東西。
// live：部署後直接對公開網址（需已 apply）。
// 限速 ≤25 req/10 s（API／頁面請求）。不印帳密。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { parseArgs, loadPlaywright, loadCreds, RateLimiter, isCountedRequest, Report, ROOT } from "./lib/common.mjs";
import { login, settle, chooseLocale, openUserMenu, storedLocale, auditPage, slug } from "./lib/page.mjs";

const A = parseArgs(process.argv.slice(2), { mode: "live", "base-url": "https://trial.astai.me", login: "acl_admin_m", "max-pages": "60" });
for (const k of ["out", "shots", "creds"]) if (!A[k]) { console.error(`缺 --${k}`); process.exit(2); }
const BASE = A["base-url"].replace(/\/$/, "");
fs.mkdirSync(A.shots, { recursive: true });
const pw = loadPlaywright();
const pass = loadCreds(A.creds)(A.login);
const extraAllow = new Set(A["allow-file"] ? fs.readFileSync(A["allow-file"], "utf8").split(/\r?\n/).map((s) => s.trim().toLowerCase()).filter(Boolean) : []);
const report = new Report(1, A.mode, { base: BASE, login: A.login });
const limiter = new RateLimiter(25, 10000);

// ---------- sim：用部署包自己的注入邏輯 ----------
async function buildSim() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zhtw-sim-"));
  const dep = path.join(ROOT, "deploy/zh-tw-locale");
  let r = spawnSync("/bin/bash", [path.join(dep, "make-package.sh")], { env: { ...process.env, PKG_VERSION: "sim", OUT_DIR: path.join(tmp, "out") }, encoding: "utf8" });
  if (r.status !== 0) throw new Error("make-package 失敗：" + r.stderr);
  spawnSync("tar", ["xzf", path.join(tmp, "out/astai-zh-tw-locale-sim.tar.gz"), "-C", tmp]);
  const pkg = path.join(tmp, "zh-tw-locale-pkg");
  const home = path.join(tmp, "home/astai-trial");
  fs.mkdirSync(path.join(home, "fe-dist/assets"), { recursive: true });
  const html = await (await fetch(BASE + "/")).text();
  fs.writeFileSync(path.join(home, "fe-dist/index.html"), html);
  for (const m of html.matchAll(/(?:src|href)="(\/[^"?]+)/g)) {   // 只為了通過 apply 的「引用檔存在」檢查
    const p = path.join(home, "fe-dist", m[1]);
    fs.mkdirSync(path.dirname(p), { recursive: true });
    if (!fs.existsSync(p)) fs.writeFileSync(p, "");
  }
  const fake = path.join(ROOT, "deploy/zh-tw-locale/tests/fake_docker.sh");
  const state = path.join(tmp, "state"); fs.mkdirSync(state);
  r = spawnSync("/bin/bash", [path.join(pkg, "apply_zh_tw.sh")], { env: { ...process.env, HOME: path.join(tmp, "home"), ASTAI_ROOT: home, DOCKER: fake, FAKE_LOG: path.join(tmp, "fake.log"), FAKE_STATE: state, LOCK_MAX_WAIT_SEC: "5", LOCK_RETRY_SEC: "1" }, encoding: "utf8" });
  if (r.status !== 0) throw new Error("sim apply 失敗：" + r.stdout.slice(-400) + r.stderr.slice(-400));
  const chunk = fs.readdirSync(path.join(pkg, "files/assets")).find((f) => /^messages-zh_TW-.*\.js$/.test(f));
  return { html: fs.readFileSync(path.join(home, "fe-dist/index.html"), "utf8"), chunk, chunkBody: fs.readFileSync(path.join(pkg, "files/assets", chunk), "utf8") };
}

async function newContext(browser, sim, locale = "en-US") {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, locale });
  await ctx.route("**/*", async (route) => {
    const req = route.request();
    const url = req.url();
    if (url.startsWith(BASE) && isCountedRequest(url, req.resourceType())) await limiter.take();
    if (sim && url.startsWith(BASE)) {
      const u = new URL(url);
      if (u.pathname === "/assets/" + sim.chunk) return route.fulfill({ status: 200, contentType: "text/javascript; charset=utf-8", body: sim.chunkBody });
      if (req.resourceType() === "document" && !/\.[a-z0-9]+$/i.test(u.pathname) && !u.pathname.startsWith("/api/")) {
        const resp = await route.fetch();
        const ct = resp.headers()["content-type"] || "";
        if (ct.includes("text/html")) return route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: sim.html });
        return route.fulfill({ response: resp });
      }
      if (u.pathname.endsWith("/rest/supportedlocales/active")) {
        const resp = await route.fetch();
        let body = await resp.text();
        try {
          const j = JSON.parse(body);
          const arr = Array.isArray(j) ? j : null;
          if (arr && !arr.some((x) => /zh/i.test(x.localeCode || x.locale_code || x.code || ""))) {
            arr.push({ ...arr[0], id: 999, localeCode: "zh-TW", code: "zh-TW", displayName: "Taiwan（繁體中文）", isActive: true, isFallback: false, sortOrder: 3 });
            body = JSON.stringify(arr);
          }
        } catch { /* 原樣 */ }
        return route.fulfill({ response: resp, body });
      }
    }
    return route.continue();
  });
  return ctx;
}

const browser = await pw.chromium.launch({ headless: true, args: ["--no-sandbox"] });
let sim = null;
if (A.mode === "sim") { sim = await buildSim(); report.check("P1-SIM", "sim：以部署包 apply 腳本注入 index.html", "PASS", sim.chunk, "info"); }
const ctx = await newContext(browser, sim);
const page = await ctx.newPage();
page.setDefaultTimeout(45000);
const shot = async (prefix, name) => page.screenshot({ path: path.join(A.shots, `${prefix}_${name}.png`), fullPage: false }).catch(() => {});

try {
  await login(page, BASE, A.login, pass);
  await settle(page, 2500);

  // 1) 切到 zh-TW
  await openUserMenu(page);
  await shot("en", "langmenu");
  const opts = await page.locator("#selector option").allTextContents();
  const hasTW = opts.some((o) => /Taiwan|繁體/.test(o));
  report.check("P1-LANGMENU", "語系選單有「Taiwan（繁體中文）」", hasTW ? "PASS" : "FAIL", opts.join(" / "), "high");
  await chooseLocale(page, "zh-TW");
  await openUserMenu(page);
  await shot("zhtw", "langmenu");
  const st1 = await storedLocale(page);
  report.check("P1-STORE-ZH", "切換後 localStorage.locale=zh-TW 且 de_locale=zh-TW", st1.locale === "zh-TW" && st1.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(st1), "high");

  // 2) 蒐集側欄連結
  await page.goto(BASE + "/", { waitUntil: "domcontentloaded" }); await settle(page, 3000);
  await page.locator("#sidenav-menu-button").click().catch(() => {});
  for (let i = 0; i < 3; i++) {
    const subs = page.locator(".cds--side-nav__submenu[aria-expanded='false']");
    const n = await subs.count();
    for (let j = 0; j < n; j++) await subs.nth(j).click().catch(() => {});
    if (!n) break;
  }
  const links = await page.$$eval(".cds--side-nav a[href]", (as) => [...new Set(as.map((a) => a.getAttribute("href")).filter((h) => h && !h.startsWith("#") && !/logout/i.test(h)))]);
  report.check("P1-NAV", "蒐集到側欄頁面連結", links.length >= 5 ? "PASS" : "FAIL", `${links.length} 個`, "high");
  const routes = ["/", ...links].slice(0, Number(A["max-pages"]));

  // 3) 逐頁（zh-TW）
  let scanned = 0;
  for (const href of routes) {
    const name = slug(href);
    try {
      await page.goto(href.startsWith("http") ? href : BASE + href, { waitUntil: "domcontentloaded" });
      await settle(page, 2500);
      const nodes = await auditPage(page, report, name, { zh: true, extraAllow });
      await shot("zhtw", name === "home" ? "dashboard" : name);
      if (/Result/i.test(href) && !fs.existsSync(path.join(A.shots, "zhtw_results.png"))) await shot("zhtw", "results");
      scanned++;
      // 主要對話框：頁面上的「新增／建立」按鈕（只開、不送出，Esc 關閉）
      const btn = page.locator("button:visible", { hasText: /^(新增|建立|Add|New|Create)/ }).first();
      if (await btn.count()) {
        await btn.click({ timeout: 3000 }).catch(() => {});
        await page.waitForTimeout(800);
        if (await page.locator(".cds--modal.is-visible, [role=dialog]:visible").count()) {
          await auditPage(page, report, name + "__dialog", { zh: true, extraAllow });
          await shot("zhtw", name + "_dialog");
        }
        await page.keyboard.press("Escape").catch(() => {});
      }
    } catch (e) {
      report.check("P1-PAGE-" + name, "頁面可開啟：" + href, "FAIL", String(e).slice(0, 160), "medium");
    }
  }
  report.check("P1-CRAWL", "zh-TW 逐頁爬取", scanned >= 5 ? "PASS" : "FAIL", `${scanned}/${routes.length} 頁`, "high");
  // 結果輸入頁至少要有一張
  if (!fs.existsSync(path.join(A.shots, "zhtw_results.png"))) report.check("P1-RESULTS-SHOT", "有結果輸入頁截圖", "WARN", "側欄沒有 href 含 Result 的連結（可能角色無權限）", "low");

  // 4) 使用者選單與 widget
  await page.goto(BASE + "/", { waitUntil: "domcontentloaded" }); await settle(page, 2500);
  await openUserMenu(page);
  await auditPage(page, report, "user_menu", { zh: true, extraAllow });
  await shot("zhtw", "user_menu");
  await page.keyboard.press("Escape").catch(() => {});
  try {
    await page.locator('[data-testid="de-launcher-btn"]').click();
    await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
    await page.waitForTimeout(1200);
    await auditPage(page, report, "widget_panel", { zh: true, extraAllow });
    await shot("zhtw", "widget");
    const wtext = await page.locator('[data-testid="de-panel"]').innerText();
    report.check("P1-WIDGET-NAME", "widget 以繁中顯示且名稱為「數位醫檢師」", /數位醫檢師/.test(wtext) ? "PASS" : (/數位員工|Digital/.test(wtext) ? "WARN" : "FAIL"), wtext.slice(0, 60).replace(/\n/g, " "), "medium");
    await page.locator('[data-testid="de-close-btn"]').click().catch(() => {});
  } catch (e) { report.check("P1-WIDGET", "數位醫檢師 widget 面板可開啟", "FAIL", String(e).slice(0, 160), "high"); }

  // 5) 重新整理後記住
  await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 3500);
  const st2 = await storedLocale(page);
  const body2 = await page.locator("body").innerText();
  report.check("P1-PERSIST-ZH", "重新整理後仍是 zh-TW（localStorage 與畫面）", st2.locale === "zh-TW" && /[一-鿿]/.test(body2) ? "PASS" : "FAIL", JSON.stringify(st2), "high");

  // 6) 切回英文
  await chooseLocale(page, "en");
  await shot("en", "dashboard");
  const st3 = await storedLocale(page);
  const bodyEn = await page.locator("body").innerText();
  const cjk = (bodyEn.match(/[一-鿿]/g) || []).length;
  report.check("P1-BACK-EN", "切回 en：localStorage.locale=en、畫面幾乎無中文", st3.locale === "en" && st3.de === "en" && cjk < 5 ? "PASS" : "FAIL", `${JSON.stringify(st3)} cjk=${cjk}`, "high");
  await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 3000);
  const st4 = await storedLocale(page);
  report.check("P1-PERSIST-EN", "英文重新整理後仍是 en", st4.locale === "en" ? "PASS" : "FAIL", JSON.stringify(st4), "medium");
  // en 頁面截圖（與 zhtw 對應）＋ en 版面基準
  for (const href of routes.slice(0, 6)) {
    try { await page.goto(href.startsWith("http") ? href : BASE + href, { waitUntil: "domcontentloaded" }); await settle(page, 2000); await shot("en", slug(href) === "home" ? "dashboard" : slug(href)); await auditPage(page, report, "en__" + slug(href), { zh: false, extraAllow }); } catch { /* 略 */ }
  }
  // 7) 再切 zh-TW 並確認 widget 隨之改變
  await chooseLocale(page, "zh-TW");
  const st5 = await storedLocale(page);
  report.check("P1-SWITCH-AGAIN", "再切 zh-TW：locale 與 de_locale 同步", st5.locale === "zh-TW" && st5.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(st5), "medium");
  // 8) 瀏覽器曾存 zh-CN → 登入頁回 en（不外洩簡體）
  const c2 = await newContext(browser, sim, "zh-CN");
  await c2.addInitScript(() => { try { if (!sessionStorage.getItem("seeded")) { localStorage.setItem("locale", "zh-CN"); sessionStorage.setItem("seeded", "1"); } } catch {} });
  const p2 = await c2.newPage();
  await p2.goto(BASE + "/login", { waitUntil: "domcontentloaded" });
  await p2.locator("#loginName").waitFor({ state: "visible", timeout: 60000 });
  await p2.waitForTimeout(2500);
  const t2 = await p2.locator("body").innerText();
  report.check("P1-ZHCN-BACK-EN", "瀏覽器存 zh-CN 時登入頁仍為英文（不載入簡體）", /Login/.test(t2) && !/登录/.test(t2) ? "PASS" : "FAIL", t2.slice(0, 60).replace(/\n/g, " "), "medium");
  await c2.close();
} catch (e) {
  report.check("P1-FATAL", "流程中斷", "FAIL", String(e).slice(0, 300), "critical");
}
const fcat = report.summary().findings;
for (const [cat, sev] of [["untranslated_english", "medium"], ["key_leak", "high"], ["mojibake", "high"], ["simplified_or_mainland", "high"], ["overflow_or_truncated", "low"]]) {
  const n = fcat[cat] || 0;
  report.check("P1-FIND-" + cat, `偵測：${cat}`, n === 0 ? "PASS" : (sev === "low" ? "WARN" : "FAIL"), `${n} 筆（data_english ${fcat.data_english || 0} 筆為資料欄位，僅供參考）`, sev);
}
await browser.close();
const jp = report.write(A.out);
console.log("報告：", jp);
process.exit(report.checks.some((c) => c.status === "FAIL") ? 1 : 0);
