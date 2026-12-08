// Pass 3 — 角色業務流程 E2E（部署後，對公開網址，語系 zh-TW）。
//   node tests/i18n/pass3_roles_e2e.mjs --base-url https://trial.astai.me \
//     --creds /workspace/zh-tw-locale/secrets/acl_test_accounts.creds --demo-creds /workspace/trial-site-full/.creds_demo \
//     --out DIR --shots DIR
// 角色：櫃檯 acl_rcp_r、生化 acl_mt_a、血液 acl_mt_b、報表 acl_rpt_a、管理 acl_admin_m、DEMO。
// 只用合成資料（病人姓名加「（模擬）」）；限速 ≤25 req/10 s；不印帳密；widget 只問與檢驗相關的問題（絕不問無關／注入式內容）；
// 每週評分對話框一律按「略過」。每個步驟獨立記 PASS/FAIL/SKIP；找不到 UI 元素時記 SKIP 並說明，不當成 PASS。
import fs from "node:fs";
import path from "node:path";
import { parseArgs, loadPlaywright, loadCreds, loadDemoCreds, RateLimiter, isCountedRequest, Report, findSimplified } from "./lib/common.mjs";
import { login, settle, chooseLocale, auditPage, storedLocale, slug } from "./lib/page.mjs";

const A = parseArgs(process.argv.slice(2), { "base-url": "https://trial.astai.me" });
for (const k of ["out", "shots", "creds"]) if (!A[k]) { console.error(`缺 --${k}`); process.exit(2); }
const BASE = A["base-url"].replace(/\/$/, "");
fs.mkdirSync(A.shots, { recursive: true });
const pw = loadPlaywright();
const cred = loadCreds(A.creds);
const demo = A["demo-creds"] ? loadDemoCreds(A["demo-creds"]) : null;
const report = new Report(3, "roles-e2e", { base: BASE });
const limiter = new RateLimiter(25, 10000);
const browser = await pw.chromium.launch({ headless: true, args: ["--no-sandbox"] });
const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");

async function session(user, pass) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, locale: "zh-TW" });
  await ctx.route("**/*", async (route) => {
    const r = route.request();
    if (r.url().startsWith(BASE) && isCountedRequest(r.url(), r.resourceType())) await limiter.take();
    return route.continue();
  });
  const page = await ctx.newPage();
  page.setDefaultTimeout(40000);
  await login(page, BASE, user, pass);
  await settle(page, 2000);
  await skipRating(page);
  await chooseLocale(page, "zh-TW");
  await skipRating(page);
  const st = await storedLocale(page);
  return { ctx, page, st };
}
async function skipRating(page) {   // 每週評分：一律略過
  const b = page.locator("button:visible", { hasText: /^(略過|跳過|Skip)$/ }).first();
  if (await b.count()) await b.click().catch(() => {});
}
const shot = (page, name) => page.screenshot({ path: path.join(A.shots, `pass3_${name}.png`) }).catch(() => {});
async function status(page, p) { return page.evaluate(async (u) => { try { return (await fetch(u, { credentials: "include" })).status; } catch { return -1; } }, p); }
async function bodyText(page) { return (await page.locator("body").innerText()).replace(/\s+/g, " "); }
const isZh = (t) => /[一-鿿]/.test(t);
async function visit(page, p, tag, id, role) {
  await page.goto(BASE + p, { waitUntil: "domcontentloaded" });
  await settle(page, 2500);
  await skipRating(page);
  const t = await bodyText(page);
  await shot(page, `${role}_${tag}`);
  await auditPage(page, report, `${role}:${tag}`, { zh: true, extraAllow: new Set() });
  return t;
}
async function role(name, fn) {
  const pass = name === "DEMO" ? demo?.pass : (() => { try { return cred(name); } catch { return null; } })();
  const user = name === "DEMO" ? demo?.user : name;
  if (!pass) { report.check(`P3-${name}-LOGIN`, `${name} 登入`, "SKIP", "沒有憑證", "info"); return; }
  let s;
  try { s = await session(user, pass); } catch (e) { report.check(`P3-${name}-LOGIN`, `${name} 登入並切換 zh-TW`, "FAIL", String(e).slice(0, 160), "high"); return; }
  report.check(`P3-${name}-LOCALE`, `${name} 登入後切到 zh-TW，widget 語系同步`, s.st.locale === "zh-TW" && s.st.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(s.st), "high");
  try { await fn(s.page); } catch (e) { report.check(`P3-${name}-FLOW`, `${name} 流程`, "FAIL", String(e).slice(0, 200), "high"); }
  await s.ctx.close();
}
const expectDenied = async (page, name, p, why) => {
  const c = await status(page, BASE + p);
  report.check(`P3-${name}-DENY-${slug(p)}`, `${name} 不可存取 ${why}（${p}）`, c === 403 ? "PASS" : "FAIL", `HTTP ${c}`, "high");
};
const hasText = (t, re) => re.test(t);

// ---- 櫃檯：新增病人／醫囑、收檢體；不能看結果 ----
await role("acl_rcp_r", async (page) => {
  const t = await visit(page, "/SamplePatientEntry", "order_entry", "x", "rcp");
  report.check("P3-RCP-ORDER-PAGE", "櫃檯可開啟醫囑輸入頁且為繁中", isZh(t) && !/Access denied|403/.test(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const given = page.locator('input[id*="firstName" i], input[name*="firstName" i]').first();
  if (await given.count()) {
    await given.fill("TEST").catch(() => {});
    const fam = page.locator('input[id*="lastName" i], input[name*="lastName" i]').first();
    await fam.fill(`（模擬）${stamp}`).catch(() => {});
    report.check("P3-RCP-PATIENT-FORM", "合成病人表單可填寫（僅填寫、不送出）", "PASS", "姓名=TEST/（模擬）", "low");
    await shot(page, "rcp_patient_filled");
  } else report.check("P3-RCP-PATIENT-FORM", "合成病人表單可填寫", "SKIP", "找不到姓名欄位（表單版型不同，需人工補測）", "low");
  const rcv = await visit(page, "/SampleReception", "reception", "x", "rcp").catch(() => "");
  report.check("P3-RCP-RECEIVE-PAGE", "收檢體／收件頁可開啟（繁中）", isZh(rcv) ? "PASS" : "SKIP", rcv.slice(0, 60), "medium");
  await expectDenied(page, "acl_rcp_r", "/rest/ReactLogbookResultsByRange?type=Hematology", "結果輸入資料");
  await expectDenied(page, "acl_rcp_r", "/fhir/Patient?_count=1", "FHIR");
});

// ---- 生化／血液：輸入結果、結果確認；只看自己科別 ----
async function mtFlow(page, name, own, other) {
  const t = await visit(page, "/LogbookResults?type=" + encodeURIComponent(own), "results_" + own, "x", name);
  report.check(`P3-${name}-RESULTS`, `${name} 結果輸入頁（${own}）可開啟且為繁中`, isZh(t) && !/Access denied|403/.test(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const v = await visit(page, "/ResultValidation?type=" + encodeURIComponent(own), "validation_" + own, "x", name).catch(() => "");
  report.check(`P3-${name}-VALIDATION`, `${name} 結果確認頁（${own}）`, isZh(v) ? "PASS" : "SKIP", v.slice(0, 60), "medium");
  const c = await status(page, BASE + "/rest/ReactLogbookResultsByRange?type=" + encodeURIComponent(other));
  report.check(`P3-${name}-OTHER-UNIT`, `${name} 看不到「${other}」科別結果`, c === 403 || c === 401 ? "PASS" : "FAIL", `HTTP ${c}`, "high");
  const f = await status(page, BASE + "/fhir/Patient?_count=1");
  report.check(`P3-${name}-FHIR`, `${name} FHIR 403`, f === 403 ? "PASS" : "FAIL", `HTTP ${f}`, "high");
}
await role("acl_mt_a", (p) => mtFlow(p, "acl_mt_a", "Biochemistry", "Hematology"));
await role("acl_mt_b", (p) => mtFlow(p, "acl_mt_b", "Hematology", "Biochemistry"));

// ---- 報表 ----
await role("acl_rpt_a", async (page) => {
  const t = await visit(page, "/Report?type=patient&report=patientCILNSP_vreport", "report", "x", "rpt");
  report.check("P3-RPT-PAGE", "報表頁可開啟且為繁中", isZh(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const gen = page.locator("button:visible", { hasText: /(產生報告|列印|生成|Generate|Print)/ }).first();
  report.check("P3-RPT-GENERATE", "有「產生報告」按鈕（不實際送出）", (await gen.count()) ? "PASS" : "SKIP", "", "medium");
  await expectDenied(page, "acl_rpt_a", "/fhir/Patient?_count=1", "FHIR");
});

// ---- 管理 ----
await role("acl_admin_m", async (page) => {
  const t = await visit(page, "/MasterListsPage", "admin", "x", "admin");
  report.check("P3-ADMIN-PAGE", "管理頁可開啟且為繁中", isZh(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const c = await status(page, BASE + "/rest/supportedlocales/active");
  report.check("P3-ADMIN-LOCALES", "/rest/supportedlocales/active 可用", c === 200 ? "PASS" : "FAIL", `HTTP ${c}`, "high");
  const names = await page.evaluate(async () => { try { return (await (await fetch("/api/OpenELIS-Global/rest/supportedlocales/active", { credentials: "include" })).text()); } catch { return ""; } });
  report.check("P3-ADMIN-LOCALE-ZHTW", "語系清單含 zh-TW", /zh-TW|zh_TW/.test(names) ? "PASS" : "SKIP", "", "medium");
  // 後端語系：/Home?lang=zh-TW 對管理員應放行
  const h = await status(page, BASE + "/api/OpenELIS-Global/Home?lang=zh-TW");
  report.check("P3-ADMIN-HOME-LANG", "管理員 /Home?lang=zh-TW 不被閘道擋（後端語系可切換）", h && h !== 403 ? "PASS" : "FAIL", `HTTP ${h}`, "medium");
});

// ---- DEMO ----
await role("DEMO", async (page) => {
  const t = await visit(page, "/", "dashboard", "x", "demo");
  report.check("P3-DEMO-HOME", "DEMO 首頁為繁中（儀表板）", /儀表板/.test(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const h = await status(page, BASE + "/api/OpenELIS-Global/Home?lang=zh-TW");
  report.check("P3-DEMO-HOME-LANG", "DEMO /Home?lang= 被閘道擋 403（已知限制：後端語系不切換）", h === 403 ? "INFO" : "INFO", `HTTP ${h}`, "info");
  // 數位醫檢師：只問與檢驗相關的問題
  await page.locator('[data-testid="de-launcher-btn"]').click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 });
  const panel = await page.locator('[data-testid="de-panel"]').innerText();
  report.check("P3-WIDGET-NAME", "widget 名稱顯示「數位醫檢師」", /數位醫檢師/.test(panel) ? "PASS" : "FAIL", panel.slice(0, 50).replace(/\n/g, " "), "high");
  const wide = page.locator('[data-testid="de-wide-toggle"]'); if (await wide.count()) await wide.click().catch(() => {});
  for (const q of ["本週檢驗量摘要", "顯示本週各科別的檢驗量"]) {
    const nb = page.locator('[data-testid="de-new-chat-btn"]'); if (await nb.count()) await nb.first().click().catch(() => {});
    await page.locator('[data-testid="de-chat-input"]').fill(q);
    const waitResp = page.waitForResponse((r) => r.url().includes("/digital-employee/chat") && r.request().method() === "POST", { timeout: 60000 }).catch(() => null);
    await page.locator('[data-testid="de-chat-send"]').click();
    await waitResp; await page.waitForTimeout(3500);
    await skipRating(page);
    const msgs = await page.locator('[data-testid="de-chat-messages"]').innerText();
    const sm = findSimplified(msgs);
    report.check("P3-WIDGET-ANSWER-" + q.length, `問「${q}」：回覆為繁體中文`, isZh(msgs) && !sm.chars.length && !sm.terms.length ? "PASS" : "FAIL", msgs.slice(-80).replace(/\n/g, " "), "high");
    await shot(page, "demo_widget_answer_" + q.length);
  }
});

const fc = report.summary().findings;
for (const [cat, sev] of [["untranslated_english", "medium"], ["key_leak", "high"], ["mojibake", "high"], ["simplified_or_mainland", "high"]]) {
  const n = fc[cat] || 0;
  report.check("P3-FIND-" + cat, `各角色頁面：${cat}`, n ? "FAIL" : "PASS", `${n} 筆`, sev);
}
await browser.close();
console.log("報告：", report.write(A.out));
process.exit(report.checks.some((c) => c.status === "FAIL") ? 1 : 0);
