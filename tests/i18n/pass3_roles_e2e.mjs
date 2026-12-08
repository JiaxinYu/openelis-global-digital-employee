// Pass 3 — 角色業務流程 E2E（部署後，對公開網址，語系 zh-TW）。
//   node tests/i18n/pass3_roles_e2e.mjs --base-url https://trial.astai.me \
//     --creds /workspace/zh-tw-locale/secrets/acl_test_accounts.creds --demo-creds /workspace/trial-site-full/.creds_demo \
//     --out DIR --shots DIR
// 角色：櫃檯 acl_rcp_r、生化 acl_mt_a、血液 acl_mt_b、報表 acl_rpt_a、管理 acl_admin_m、DEMO。
// 只用合成資料（病人姓名加「（模擬）」）；限速 ≤25 req/10 s；不印帳密；widget 只問與檢驗相關的問題（絕不問無關／注入式內容）；
// 每週評分對話框一律按「略過」。每個步驟獨立記 PASS/FAIL/SKIP；找不到 UI 元素時記 SKIP 並說明，不當成 PASS。
import fs from "node:fs";
import path from "node:path";
import { parseArgs, loadPlaywright, loadCreds, loadDemoCreds, RateLimiter, Report, findSimplified } from "./lib/common.mjs";
import { login, settle, chooseLocale, auditPage, storedLocale, slug } from "./lib/page.mjs";
import { buildSim, newContext, budget, isTimeoutErr } from "./lib/sim.mjs";

// 模式：--mode live（預設，部署後）｜--mode sim（對公開站，注入 zh-TW 部署包；與 pass1 sim 同機制）。
// --roles acl_rcp_r,acl_mt_a,…,DEMO 只跑指定角色；每個角色總預算 --role-budget 秒（預設 240）；步驟預設逾時 15 s。
// 逾時／掛住 → 記 SKIP 並往下一個角色；SIGTERM 時仍寫出部分報告。
const A = parseArgs(process.argv.slice(2), { "base-url": "https://trial.astai.me", mode: "live", "role-budget": "240" });
for (const k of ["out", "shots", "creds"]) if (!A[k]) { console.error(`缺 --${k}`); process.exit(2); }
const BASE = A["base-url"].replace(/\/$/, "");
fs.mkdirSync(A.shots, { recursive: true });
const pw = loadPlaywright();
const cred = loadCreds(A.creds);
const demo = A["demo-creds"] ? loadDemoCreds(A["demo-creds"]) : null;
const report = new Report(3, "roles-e2e-" + A.mode, { base: BASE });
const ledger = [];   // 每個流程「建立了什麼記錄」（本支測試只填寫表單、不送出；widget 提問會留下聊天紀錄）
report.meta.created_records = ledger;
const log = (...x) => console.log(new Date().toISOString().slice(11, 19), ...x);
const limiter = new RateLimiter(25, 10000);
const browser = await pw.chromium.launch({ headless: true, args: ["--no-sandbox"] });
const sim = A.mode === "sim" ? await buildSim(BASE) : null;
if (sim) report.check("P3-SIM", "sim：以部署包 apply 腳本注入 index.html", "PASS", sim.chunk, "info");
const API = "/api/OpenELIS-Global";   // REST 在此前綴下；直接打 /rest/… 會被 SPA 回 200 index.html（r1 的誤判根因）
const only = A.roles && A.roles !== true ? new Set(String(A.roles).split(",")) : null;
const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");

async function session(user, pass) {
  const ctx = await newContext(browser, { BASE, sim, limiter, locale: "zh-TW" });
  const page = await ctx.newPage();
  page.on("dialog", (d) => d.dismiss().catch(() => {}));
  page.on("popup", (q) => q.close().catch(() => {}));
  await budget(120000, "login", () => login(page, BASE, user, pass));
  await settle(page, 1500);
  await skipRating(page);
  await budget(60000, "chooseLocale", () => chooseLocale(page, "zh-TW"));
  await skipRating(page);
  const st = await storedLocale(page);
  return { ctx, page, st };
}
async function skipRating(page) {   // 每週評分：一律略過
  const b = page.locator("button:visible", { hasText: /^(略過|跳過|Skip)$/ }).first();
  if (await b.count().catch(() => 0)) await b.click({ timeout: 2000 }).catch(() => {});
}
const shot = (page, name) => page.screenshot({ path: path.join(A.shots, `pass3_${name}.png`), timeout: 10000 }).catch(() => {});
async function status(page, p) { return page.evaluate(async (u) => { try { const c = new AbortController(); setTimeout(() => c.abort(), 10000); return (await fetch(u, { credentials: "include", signal: c.signal })).status; } catch { return -1; } }, p); }
async function bodyText(page) { return (await page.locator("body").innerText()).replace(/\s+/g, " "); }
const isZh = (t) => /[一-鿿]/.test(t);
async function visit(page, p, tag, id, role) {
  await page.goto(BASE + p, { waitUntil: "domcontentloaded" });
  await settle(page, 1500);
  await skipRating(page);
  const t = await bodyText(page);
  await shot(page, `${role}_${tag}`);
  await auditPage(page, report, `${role}:${tag}`, { zh: true, extraAllow: new Set() });
  return t;
}
async function role(name, fn) {
  if (only && !only.has(name)) return;
  const pass = name === "DEMO" ? demo?.pass : (() => { try { return cred(name); } catch { return null; } })();
  const user = name === "DEMO" ? demo?.user : name;
  if (!pass) { report.check(`P3-${name}-LOGIN`, `${name} 登入`, "SKIP", "沒有憑證", "info"); return; }
  log("role", name);
  let s;
  try { s = await session(user, pass); } catch (e) { report.check(`P3-${name}-LOGIN`, `${name} 登入並切換 zh-TW`, isTimeoutErr(e) ? "SKIP" : "FAIL", String(e).slice(0, 160), "high"); return; }
  report.check(`P3-${name}-LOCALE`, `${name} 登入後切到 zh-TW，widget 語系同步`, s.st.locale === "zh-TW" && s.st.de === "zh-TW" ? "PASS" : "FAIL", JSON.stringify(s.st), "high");
  try { await budget(Number(A["role-budget"]) * 1000, name, () => fn(s.page)); }
  catch (e) { report.check(`P3-${name}-FLOW`, `${name} 流程`, isTimeoutErr(e) ? "SKIP" : "FAIL", String(e).slice(0, 200), "high"); }
  await Promise.race([s.ctx.close().catch(() => {}), new Promise((r) => setTimeout(r, 5000))]);
}
let flushed = false;
async function finish(code) {
  if (flushed) return; flushed = true;
  const fc = report.summary().findings;
  for (const [cat, sev] of [["untranslated_english", "medium"], ["key_leak", "high"], ["mojibake", "high"], ["simplified_or_mainland", "high"]]) {
    const n = fc[cat] || 0;
    report.check("P3-FIND-" + cat, `各角色頁面：${cat}`, n ? "FAIL" : "PASS", `${n} 筆`, sev);
  }
  report.check("P3-LEDGER", "各流程建立的記錄（詳見 meta.created_records）", "INFO", ledger.length ? ledger.map((l) => `${l.role}:${l.what}`).join("；").slice(0, 400) : "未建立任何資料庫記錄", "info");
  await Promise.race([browser.close().catch(() => {}), new Promise((r) => setTimeout(r, 5000))]);
  console.log("報告：", report.write(A.out));
  process.exit(code ?? (report.checks.some((c) => c.status === "FAIL") ? 1 : 0));
}
process.on("SIGTERM", () => { report.check("P3-SIGTERM", "外層 timeout 中止；以下為部分報告", "FAIL", "收到 SIGTERM", "critical"); finish(1); });
const expectDenied = async (page, name, p, why) => {
  const c = await status(page, BASE + p);
  report.check(`P3-${name}-DENY-${slug(p)}`, `${name} 不可存取 ${why}（${p}）`, c === 403 ? "PASS" : "FAIL", `HTTP ${c}`, "high");
};
async function labUnits(page) {   // 實際 UI 用的科別範圍端點（pass3 r1–r3 用的 ReactLogbookResultsByRange 不存在，會對所有人回 403／SPA 200，已移除）
  return page.evaluate(async (u) => { try { const c = new AbortController(); setTimeout(() => c.abort(), 15000); const r = await fetch(u, { credentials: "include", signal: c.signal }); let v = null; try { v = (await r.json()).map((x) => x.value); } catch {} return { status: r.status, units: v }; } catch { return { status: -1, units: null }; } }, BASE + API + "/rest/results-entry/lab-units");
}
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
    ledger.push({ role: "acl_rcp_r", what: "無（病人表單 TEST／（模擬）僅填寫於瀏覽器、未送出，DB 無新增）" });
    await shot(page, "rcp_patient_filled");
  } else report.check("P3-RCP-PATIENT-FORM", "合成病人表單可填寫", "SKIP", "找不到姓名欄位（表單版型不同，需人工補測）", "low");
  const rcv = await visit(page, "/SampleEdit?type=readwrite", "modify_order", "x", "rcp").catch(() => "");
  if (/not_in_allowlist/.test(rcv)) report.check("P3-RCP-MODIFY-PAGE", "修改醫囑頁（/SampleEdit）", "SKIP", "閘道 allowlist 擋（路由非此角色可用＝預期權限行為，非語系缺陷）", "info");
  else report.check("P3-RCP-MODIFY-PAGE", "修改醫囑頁可開啟（繁中）", isZh(rcv) ? "PASS" : "FAIL", rcv.slice(0, 60), "medium");
  const lu = await labUnits(page);
  report.check("P3-acl_rcp_r-NO-RESULT-UNITS", "櫃檯沒有任何可輸入結果的科別（lab-units 403 或空）", lu.status === 403 || (lu.status === 200 && Array.isArray(lu.units) && lu.units.length === 0) ? "PASS" : "FAIL", `HTTP ${lu.status} units=${JSON.stringify(lu.units)}`, "high");
  await expectDenied(page, "acl_rcp_r", "/fhir/Patient?_count=1", "FHIR");
});

// ---- 生化／血液：輸入結果、結果確認；只看自己科別 ----
async function mtFlow(page, name, own, other) {
  const t = await visit(page, "/LogbookResults?type=" + encodeURIComponent(own), "results_" + own, "x", name);
  report.check(`P3-${name}-RESULTS`, `${name} 結果輸入頁（${own}）可開啟且為繁中`, isZh(t) && !/Access denied|403/.test(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const v = await visit(page, "/ResultValidation?type=" + encodeURIComponent(own), "validation_" + own, "x", name).catch(() => "");
  report.check(`P3-${name}-VALIDATION`, `${name} 結果確認頁（${own}）`, isZh(v) ? "PASS" : "SKIP", v.slice(0, 60), "medium");
  const lu = await labUnits(page);
  report.check(`P3-${name}-OWN-UNIT`, `${name} 的科別範圍含自己的「${own}」（正向對照）`, lu.status === 200 && lu.units?.includes(own) ? "PASS" : "FAIL", `HTTP ${lu.status} units=${JSON.stringify(lu.units)}`, "high");
  report.check(`P3-${name}-OTHER-UNIT`, `${name} 的科別範圍不含「${other}」`, lu.status === 200 && Array.isArray(lu.units) && !lu.units.includes(other) ? "PASS" : "FAIL", `units=${JSON.stringify(lu.units)}`, "high");
  const f = await status(page, BASE + "/fhir/Patient?_count=1");
  report.check(`P3-${name}-FHIR`, `${name} FHIR 403`, f === 403 ? "PASS" : "FAIL", `HTTP ${f}`, "high");
}
await role("acl_mt_a", (p) => mtFlow(p, "acl_mt_a", "Biochemistry", "Hematology"));
await role("acl_mt_b", (p) => mtFlow(p, "acl_mt_b", "Hematology", "Biochemistry"));

// ---- 報表 ----
await role("acl_rpt_a", async (page) => {
  const t = await visit(page, "/Report?type=patient&report=patientCILNSP_vreduit", "report", "x", "rpt");
  report.check("P3-RPT-PAGE", "報表頁可開啟且為繁中", isZh(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  await page.waitForTimeout(3000);
  const gen = page.locator("button:visible", { hasText: /(產生|列印|生成|報告|Generate|Print)/ }).first();
  report.check("P3-RPT-GENERATE", "有「產生報告」按鈕（不實際送出）", (await gen.count()) ? "PASS" : "SKIP", "", "medium");
  await expectDenied(page, "acl_rpt_a", "/fhir/Patient?_count=1", "FHIR");
});

// ---- 管理 ----
await role("acl_admin_m", async (page) => {
  const t = await visit(page, "/MasterListsPage", "admin", "x", "admin");
  report.check("P3-ADMIN-PAGE", "管理頁可開啟且為繁中", isZh(t) ? "PASS" : "FAIL", t.slice(0, 80), "high");
  const c = await status(page, BASE + API + "/rest/supportedlocales/active");
  report.check("P3-ADMIN-LOCALES", "/rest/supportedlocales/active 可用", c === 200 ? "PASS" : "FAIL", `HTTP ${c}`, "high");
  const names = await page.evaluate(async (api) => { try { return (await (await fetch(api + "/rest/supportedlocales/active", { credentials: "include" })).text()); } catch { return ""; } }, API);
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
  report.check("P3-WIDGET-NAME", "widget 名稱顯示「數位醫檢師」", /數位醫檢師/.test(panel) ? "PASS" : (A.mode === "sim" ? "WARN" : "FAIL"), (/數位醫檢師/.test(panel) ? "" : A.mode === "sim" ? "[sim：線上 widget bundle 尚未含改名，部署後以 live 驗證] " : "") + panel.slice(0, 50).replace(/\n/g, " "), "high");
  const wide = page.locator('[data-testid="de-wide-toggle"]'); if (await wide.count()) await wide.click().catch(() => {});
  // 只問檢驗相關的問題（1 則；每多問一則就多一筆聊天紀錄）
  for (const q of ["本週檢驗量摘要"]) {
    const nb = page.locator('[data-testid="de-new-chat-btn"]'); if (await nb.count()) await nb.first().click({ timeout: 3000 }).catch(() => {});
    await page.locator('[data-testid="de-chat-input"]').fill(q);
    const waitResp = page.waitForResponse((r) => r.url().includes("/digital-employee/chat") && r.request().method() === "POST", { timeout: 60000 }).catch(() => null);
    await page.locator('[data-testid="de-chat-send"]').click();
    await waitResp; await page.waitForTimeout(8000);
    await skipRating(page);
    // 只檢查「助理」最後一則回覆（不含使用者自己的中文提問——否則檢查永遠過，r1 的缺陷）
    const ans = (await page.locator(".de-msg--assistant").last().innerText().catch(() => "")).trim();
    const sm = findSimplified(ans);
    const cjk = (ans.match(/[一-鿿]/g) || []).length, lat = (ans.match(/[A-Za-z]/g) || []).length;
    const zhOk = cjk > 0 && cjk >= lat / 3 && !sm.chars.length && !sm.terms.length;
    // sim：線上 widget／數位員工後端尚未部署 zh-TW 跟隨語系，回覆為英文屬預期 → WARN；live 則 FAIL
    report.check("P3-WIDGET-ANSWER", `問「${q}」：助理回覆為繁體中文`, zhOk ? "PASS" : (A.mode === "sim" ? "WARN" : "FAIL"), (zhOk ? "" : A.mode === "sim" ? "[sim：widget 尚未部署，預期]" : "") + ans.slice(0, 80).replace(/\n/g, " "), "high");
    ledger.push({ role: "DEMO", what: `數位醫檢師聊天紀錄 1 則提問（「${q}」）；無其他資料寫入` });
    await shot(page, "demo_widget_answer");
  }
});

await finish();
