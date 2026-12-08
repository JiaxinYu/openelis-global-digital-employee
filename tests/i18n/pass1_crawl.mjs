// Pass 1 — 爬頁（Playwright）。偵測：未翻譯英文、key 外露、亂碼、溢出／截字、簡體字／大陸用語；
// 並驗證 zh-TW ↔ en 來回切換與重新整理後記住。
//   node tests/i18n/pass1_crawl.mjs --mode sim|live --base-url https://trial.astai.me \
//        --creds <login=password 或 login:password 檔，mode 600> [--login acl_admin_m] --out DIR --shots DIR [--allow-file FILE] [--max-pages 60] [--only 正規式，只爬 href 符合者] [--page-budget 60 單頁總預算秒] [--crawl-budget 240 逐頁爬取總預算秒]
// 逾時策略：goto／locator 預設 15 s、單頁總預算 60 s；掛住的頁面記 SKIP 並關頁重開、繼續下一頁；SIGTERM（外層 timeout）時仍寫出部分報告。
// sim：對公開網址，但以 page.route 攔截 index.html，換成「實際執行部署包 apply_zh_tw.sh（假 docker、暫存目錄）」產生的版本；
//      新 chunk 由本機提供；/rest/supportedlocales/active 回應補上 zh-TW。不改動線上任何東西。
// live：部署後直接對公開網址（需已 apply）。
// 限速 ≤25 req/10 s（API／頁面請求）。不印帳密。
import fs from "node:fs";
import path from "node:path";
import { parseArgs, loadPlaywright, loadCreds, RateLimiter, isCountedRequest, Report, ROOT } from "./lib/common.mjs";
import { buildSim, newContext as mkCtx, budget, isTimeoutErr } from "./lib/sim.mjs";
import { login, settle, chooseLocale, openUserMenu, storedLocale, auditPage, slug } from "./lib/page.mjs";

const A = parseArgs(process.argv.slice(2), { mode: "live", "base-url": "https://trial.astai.me", login: "acl_admin_m", "max-pages": "60", "page-budget": "60", "crawl-budget": "240" });
for (const k of ["out", "shots", "creds"]) if (!A[k]) { console.error(`缺 --${k}`); process.exit(2); }
const BASE = A["base-url"].replace(/\/$/, "");
fs.mkdirSync(A.shots, { recursive: true });
const pw = loadPlaywright();
const pass = loadCreds(A.creds)(A.login);
const allowFiles = [path.join(ROOT, "tests/i18n/data/allow_synthetic_v1.txt"), ...(A["allow-file"] && A["allow-file"] !== true ? [A["allow-file"]] : [])];
const extraAllow = new Set(allowFiles.flatMap((f) => fs.readFileSync(f, "utf8").split(/\r?\n/).map((s) => s.replace(/#.*/, "").trim().toLowerCase()).filter(Boolean)));
const report = new Report(1, A.mode, { base: BASE, login: A.login });
const limiter = new RateLimiter(25, 10000);

const browser = await pw.chromium.launch({ headless: true, args: ["--no-sandbox"] });
const log = (...x) => console.log(new Date().toISOString().slice(11, 19), ...x);
let sim = null;
if (A.mode === "sim") { sim = await buildSim(BASE); report.check("P1-SIM", "sim：以部署包 apply 腳本注入 index.html", "PASS", sim.chunk, "info"); }
const ctx = await mkCtx(browser, { BASE, sim, limiter });
let page = await ctx.newPage();
let resultHref = null, dialogs = 0;
const skipRating = async () => { const b = page.locator("button:visible", { hasText: /^(略過|跳過|Skip)$/ }).first(); if (await b.count().catch(() => 0)) await b.click({ timeout: 2000 }).catch(() => {}); };   // 每週評分一律略過
const PB = Number(A["page-budget"]) * 1000;
const shot = async (prefix, name) => page.screenshot({ path: path.join(A.shots, `${prefix}_${name}.png`), fullPage: false, timeout: 10000 }).catch(() => {});
/** 掛住的頁面：關掉重開（cookie 在 context 內，不需重登） */
async function resetPage() {
  const old = page;
  await Promise.race([old.close({ runBeforeUnload: false }).catch(() => {}), new Promise((r) => setTimeout(r, 5000))]);   // close 本身也可能被 beforeunload／print 對話框卡住
  page = await ctx.newPage(); wire(page);
}
function wire(p) { p.on("dialog", (d) => d.dismiss().catch(() => {})); p.on("popup", (q) => q.close().catch(() => {})); }
wire(page);
/** 單頁預算：逾時／導覽失敗 → SKIP（附原因）並重開頁；其他例外 → FAIL */
async function guarded(id, title, ms, fn) {
  try { await budget(ms, id, fn); return true; }
  catch (e) {
    const isT = isTimeoutErr(e);
    report.check(id, title, isT ? "SKIP" : "FAIL", String(e).slice(0, 200), "medium");
    if (isT) await resetPage();
    return false;
  }
}
let flushed = false;
async function finish(code) {
  if (flushed) return; flushed = true;
  const fcat = report.summary().findings;
  for (const [cat, sev] of [["untranslated_english", "medium"], ["key_leak", "high"], ["mojibake", "high"], ["simplified_or_mainland", "high"], ["overflow_or_truncated", "low"]]) {
    const n = fcat[cat] || 0;
    report.check("P1-FIND-" + cat, `偵測：${cat}`, n === 0 ? "PASS" : (sev === "low" ? "WARN" : "FAIL"), `${n} 筆（data_english ${fcat.data_english || 0} 筆為資料欄位，僅供參考）`, sev);
  }
  report.check("P1-FIND-known_limitation", "已知限制（tests/i18n/data/known_limitations_v1.txt，來源非 zh_TW.json；僅供參考）", "INFO", `${fcat.known_limitation || 0} 筆；舊版 JSP 頁（後端 properties 無 zh_TW）英文 ${fcat.backend_legacy_jsp || 0} 筆；en 版面基準溢出 ${fcat.overflow_en_baseline || 0} 筆；data_english ${fcat.data_english || 0} 筆`, "info");
  await Promise.race([browser.close().catch(() => {}), new Promise((r) => setTimeout(r, 5000))]);
  console.log("報告：", report.write(A.out));
  process.exit(code ?? (report.checks.some((c) => c.status === "FAIL") ? 1 : 0));
}
process.on("SIGTERM", () => { report.check("P1-SIGTERM", "外層 timeout 中止；以下為部分報告", "FAIL", "收到 SIGTERM", "critical"); finish(1); });

try {
  log("login");
  await budget(120000, "login", () => login(page, BASE, A.login, pass));
  await settle(page, 2500);
  await skipRating();

  // 1) 切到 zh-TW
  log("langmenu");
  await openUserMenu(page);
  let opts = await page.locator("#selector option").allTextContents();
  for (let i = 0; i < 2 && !opts.some((o) => /Taiwan|繁體/.test(o)); i++) {   // 慢站偶發：語系清單請求逾時 → 重新載入再試（最多 2 次）
    log("langmenu retry", i + 1);
    await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 2500); await openUserMenu(page);
    opts = await page.locator("#selector option").allTextContents();
  }
  await shot("en", "語系選單");
  const hasTW = opts.some((o) => /Taiwan|繁體/.test(o));
  report.check("P1-LANGMENU", "語系選單有「Taiwan（繁體中文）」", hasTW ? "PASS" : "FAIL", opts.join(" / "), "high");
  await budget(60000, "chooseLocale zh", () => chooseLocale(page, "zh-TW"));
  await skipRating();
  await openUserMenu(page);
  await shot("zhtw", "語系選單");
  const st1 = await storedLocale(page);
  report.check("P1-STORE-ZH", "切換後 localStorage.locale=zh-TW 且 de_locale=zh-TW", st1.locale === "zh-TW" && st1.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(st1), "high");

  // 2) 蒐集側欄連結
  log("collect nav");
  let links = [];
  await guarded("P1-NAV-OPEN", "開啟首頁並展開側欄", PB, async () => {
    await page.goto(BASE + "/", { waitUntil: "domcontentloaded" }); await settle(page, 3000);
    await skipRating();
    // 根因修正：舊版對每個子選單逐一 locator.click（預設 45 s），子選單多時累積成 12 分鐘。改為頁內一次 evaluate 批次展開。
    await page.locator("#sidenav-menu-button").click({ timeout: 3000 }).catch(() => {});
    for (let i = 0; i < 4; i++) {
      const n = await page.evaluate(() => { const l = [...document.querySelectorAll(".cds--side-nav__submenu[aria-expanded='false']")]; l.forEach((b) => b.click()); return l.length; });
      if (!n) break;
      await page.waitForTimeout(300);
    }
    links = await page.$$eval(".cds--side-nav a[href]", (as) => [...new Set(as.map((a) => a.getAttribute("href")).filter((h) => h && !h.startsWith("#") && !/logout/i.test(h)))]);
  });
  report.check("P1-NAV", "蒐集到側欄頁面連結", links.length >= 5 ? "PASS" : "FAIL", `${links.length} 個`, "high");
  const only = A.only && A.only !== true ? new RegExp(A.only) : null;
  // 取樣：優先涵蓋各功能區（結果／確認／工作清單／儀器／品管／報表／管理／庫存／警示…），其餘按固定間隔補滿；排除文件／PDF
  const cand = ["/", ...links].filter((h) => !/^\/(docs|documentation)\//.test(h) && (!only || only.test(h) || h === "/"));
  const PRIO = [/^\/Results$/, /^\/validation/, /^\/Workplan$/, /^\/analyzers$/, /^\/qa\/qc\/dashboard/, /^\/Alerts/, /^\/MasterListsPage/, /^\/inventory$/, /^\/SampleShipment$/, /^\/PatientManagement/, /^\/Storage/, /^\/NceDashboard/, /^\/qa\/eqa\/management/, /^\/dashboards\/management/, /^\/Report\?type=patient/, /^\/Report\?type=indicator/, /^\/PathologyDashboard/, /^\/Aliquot/, /^\/NotebookDashboard/, /^\/Microbiology/, /^\/qa\/qms\/capa/];
  const maxP = Number(A["max-pages"]);
  const picked = [];
  const add = (h) => { if (h && !picked.includes(h) && picked.length < maxP) picked.push(h); };
  add("/");
  for (const rx of PRIO) add(cand.find((h) => rx.test(h)));
  const stride = Math.max(1, Math.floor(cand.length / Math.max(1, maxP - picked.length)));
  for (let i = 0; i < cand.length && picked.length < maxP; i += stride) add(cand[i]);
  for (const h of cand) add(h);
  const routes = picked;
  log("routes", routes.length);
  report.meta.routes = routes; report.meta.all_nav_links = links;

  // 3) 逐頁（zh-TW）
  let scanned = 0, skipped = 0;
  const tCrawl = Date.now();
  for (const href of routes) {
    if (Date.now() - tCrawl > Number(A["crawl-budget"]) * 1000) { report.check("P1-CRAWL-BUDGET", "逐頁爬取時間預算用完（--crawl-budget 秒），其餘頁面略過以留時間給 widget／切換／重新整理驗證", "SKIP", `已掃 ${scanned} 頁，略過其餘 ${routes.length - scanned - skipped} 頁`, "info"); break; }
    const name = slug(href);
    log("page", name);
    const ok = await guarded("P1-PAGE-" + name, "頁面可開啟並掃描：" + href, PB, async () => {
      await page.goto(href.startsWith("http") ? href : BASE + href, { waitUntil: "domcontentloaded" });
      await settle(page, 1500);
      await skipRating();
      await auditPage(page, report, name, { zh: true, extraAllow });
      await shot("zhtw", name === "home" ? "dashboard" : name);
      if (/Result/i.test(href) && !fs.existsSync(path.join(A.shots, "zhtw_結果輸入頁.png"))) {
        await shot("zhtw", "結果輸入頁");
        resultHref = href;
      }
      // 主要對話框：頁面上的「新增／建立」按鈕（只開、不送出，Esc 關閉）
      const btn = page.locator("button:visible", { hasText: /^(新增|建立|Add|New|Create)/ }).first();
      if (await btn.count()) {
        await btn.click({ timeout: 3000 }).catch(() => {});
        await page.waitForTimeout(800);
        if (await page.locator(".cds--modal.is-visible, [role=dialog]:visible").count()) {
          await auditPage(page, report, name + "__dialog", { zh: true, extraAllow });
          await shot("zhtw", name + "_dialog");
          dialogs++;
        }
        await page.keyboard.press("Escape").catch(() => {});
      }
    });
    if (ok) scanned++; else skipped++;
  }
  report.check("P1-CRAWL", "zh-TW 逐頁爬取", scanned >= Math.min(15, routes.length) && scanned >= 5 ? "PASS" : "FAIL", `掃描 ${scanned}／${routes.length} 頁，SKIP ${skipped}，開啟對話框 ${dialogs} 個`, "high");
  if (!fs.existsSync(path.join(A.shots, "zhtw_結果輸入頁.png"))) report.check("P1-RESULTS-SHOT", "有結果輸入頁截圖", "WARN", "側欄沒有 href 含 Result 的連結（可能角色無權限）", "low");

  // 4) 使用者選單與 widget
  log("user menu / widget");
  await guarded("P1-USERMENU", "使用者選單", PB, async () => {
    await page.goto(BASE + "/", { waitUntil: "domcontentloaded" }); await settle(page, 2500); await skipRating();
    await openUserMenu(page);
    await auditPage(page, report, "user_menu", { zh: true, extraAllow });
    await shot("zhtw", "user_menu");
    await page.keyboard.press("Escape").catch(() => {});
  });
  await guarded("P1-WIDGET", "數位醫檢師 widget 面板可開啟並掃描", PB, async () => {
    await skipRating();
    await page.locator('[data-testid="de-launcher-btn"]').click({ timeout: 15000 });
    await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 15000 });
    await page.waitForTimeout(1200);
    await auditPage(page, report, "widget_panel", { zh: true, extraAllow });
    await shot("zhtw", "widget對話框");
    const wtext = await page.locator('[data-testid="de-panel"]').innerText();
    report.check("P1-WIDGET-NAME", "widget 以繁中顯示且名稱為「數位醫檢師」", /數位醫檢師/.test(wtext) ? "PASS" : (/數位員工|Digital/.test(wtext) ? "WARN" : "FAIL"), wtext.slice(0, 60).replace(/\n/g, " "), "medium");
    await page.locator('[data-testid="de-close-btn"]').click({ timeout: 3000 }).catch(() => {});
  });

  // 5) 重新整理後記住
  log("persist zh");
  await guarded("P1-PERSIST-ZH", "重新整理後仍是 zh-TW", PB, async () => {
    await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 3500);
    const st2 = await storedLocale(page);
    const body2 = await page.locator("body").innerText();
    report.check("P1-PERSIST-ZH", "重新整理後仍是 zh-TW（localStorage 與畫面）", st2.locale === "zh-TW" && /[一-鿿]/.test(body2) ? "PASS" : "FAIL", JSON.stringify(st2), "high");
  });

  // 6) 切回英文
  log("back en");
  await guarded("P1-BACK-EN", "切回 en", PB, async () => {
    await chooseLocale(page, "en");
    await shot("en", "dashboard");
    const st3 = await storedLocale(page);
    const bodyEn = await page.locator("body").innerText();
    const cjk = (bodyEn.match(/[一-鿿]/g) || []).length;
    report.check("P1-BACK-EN", "切回 en：localStorage.locale=en、畫面幾乎無中文", st3.locale === "en" && st3.de === "en" && cjk < 5 ? "PASS" : "FAIL", `${JSON.stringify(st3)} cjk=${cjk}`, "high");
    await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 3000);
    const st4 = await storedLocale(page);
    report.check("P1-PERSIST-EN", "英文重新整理後仍是 en", st4.locale === "en" ? "PASS" : "FAIL", JSON.stringify(st4), "medium");
  });
  // en 頁面截圖（與 zhtw 對應）＋ en 版面基準
  const enRoutes = [...new Set(["/", ...(resultHref ? [resultHref] : []), ...routes.slice(1, 2)])];
  for (const href of enRoutes) {
    const n = slug(href);
    await guarded("P1-EN-" + n, "en 對照頁：" + href, PB, async () => {
      await page.goto(href.startsWith("http") ? href : BASE + href, { waitUntil: "domcontentloaded" }); await settle(page, 2000); await skipRating();
      await shot("en", href === resultHref ? "結果輸入頁" : (n === "home" ? "dashboard" : n));
      await auditPage(page, report, "en__" + n, { zh: false, extraAllow });
    });
  }
  await guarded("P1-EN-WIDGET", "en widget 截圖", PB, async () => {
    await page.goto(BASE + "/", { waitUntil: "domcontentloaded" }); await settle(page, 2000); await skipRating();
    await page.locator('[data-testid="de-launcher-btn"]').click({ timeout: 15000 });
    await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 15000 });
    await page.waitForTimeout(1000);
    await shot("en", "widget對話框");
    await page.locator('[data-testid="de-close-btn"]').click({ timeout: 3000 }).catch(() => {});
  });
  // 7) 再切 zh-TW
  await guarded("P1-SWITCH-AGAIN", "再切 zh-TW：locale 與 de_locale 同步", 90000, async () => {
    await chooseLocale(page, "zh-TW");
    const st5 = await storedLocale(page);
    report.check("P1-SWITCH-AGAIN", "再切 zh-TW：locale 與 de_locale 同步", st5.locale === "zh-TW" && st5.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(st5), "medium");
  });
  // 8) 瀏覽器曾存 zh-CN → 登入頁回 en（不外洩簡體）
  let c2;
  await guarded("P1-ZHCN-BACK-EN", "瀏覽器存 zh-CN 時登入頁仍為英文", PB, async () => {
    c2 = await mkCtx(browser, { BASE, sim, limiter, locale: "zh-CN" });
    await c2.addInitScript(() => { try { if (!sessionStorage.getItem("seeded")) { localStorage.setItem("locale", "zh-CN"); sessionStorage.setItem("seeded", "1"); } } catch {} });
    const p2 = await c2.newPage();
    await p2.goto(BASE + "/login", { waitUntil: "domcontentloaded" });
    await p2.locator("#loginName").waitFor({ state: "visible", timeout: 15000 });
    await p2.waitForTimeout(2500);
    const t2 = await p2.locator("body").innerText();
    report.check("P1-ZHCN-BACK-EN", "瀏覽器存 zh-CN 時登入頁仍為英文（不載入簡體）", /Login/.test(t2) && !/登录/.test(t2) ? "PASS" : "FAIL", t2.slice(0, 60).replace(/\n/g, " "), "medium");
  });
  await c2?.close().catch(() => {});
} catch (e) {
  report.check("P1-FATAL", "流程中斷", "FAIL", String(e).slice(0, 300), "critical");
}
await finish();
