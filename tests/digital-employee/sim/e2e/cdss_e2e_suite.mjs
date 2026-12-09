// CDSS Phase 0 E2E（新檔；既有 20＋4 項 Playwright 檔案完全不動）：經既有 Widget 問規則複核，驗證橫幅／免責聲明／待醫檢師確認／拒絕。
// 全部使用合成資料（CDSS_FIXTURE_DIR = micro-synth small）。截圖與 trace 存 CDSS_SHOT_DIR（檔名 CDSS_E2E_ 開頭）。
import fs from "fs";
import path from "path";
import { createRequire } from "module";

const FRONTEND = process.env.SIM_FRONTEND_ROOT || "/workspace/repos/openelis-global-digital-employee/frontend";
const { chromium } = createRequire(path.resolve(FRONTEND, "package.json"))("@playwright/test");
const BASE_URL = process.env.QA_E2E_BASE_URL || "http://127.0.0.1:15173";
const SHOT = process.env.CDSS_SHOT_DIR;
const RESULTS = process.env.CDSS_E2E_RESULTS;
fs.mkdirSync(SHOT, { recursive: true });

const results = [];
const consoleErrors = [];
function assert(c, m) { if (!c) throw new Error(m); }
async function runCase(id, title, fn) {
  const t0 = Date.now();
  try { await fn(); results.push({ id, title, status: "PASS", ms: Date.now() - t0 }); console.log(`  [PASS] ${id}: ${title}`); }
  catch (e) { results.push({ id, title, status: "FAIL", ms: Date.now() - t0, error: String(e?.message || e) }); console.log(`  [FAIL] ${id}: ${title}\n         -> ${e?.message || e}`); }
}
async function openWidget(page) {
  await page.goto(`${BASE_URL}/SamplePatientEntry`, { waitUntil: "domcontentloaded" });
  const fab = page.locator('[data-testid="de-launcher-btn"]');
  await fab.waitFor({ state: "visible", timeout: 10000 });
  await fab.click();
  await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible" });
  await page.locator('[data-testid="de-wide-toggle"]').click();
}
async function ask(page, msg) {
  const nb = page.locator('[data-testid="de-new-chat-btn"]');
  if ((await nb.count()) > 0) await nb.click();
  await page.locator('[data-testid="de-chat-input"]').fill(msg);
  await page.locator('[data-testid="de-chat-send"]').click();
  const bubble = page.locator(".de-msg--assistant .de-msg-bubble").last();
  await bubble.waitFor({ state: "visible", timeout: 15000 });
  await page.locator(".de-msg-thinking").waitFor({ state: "detached", timeout: 15000 }).catch(() => {});
  return bubble;
}

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox", "--disable-setuid-sandbox"] });
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, extraHTTPHeaders: { "x-qa-persona": "U1" } });
  await ctx.tracing.start({ screenshots: true, snapshots: true, sources: false });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => consoleErrors.push("pageerror: " + e));
  await openWidget(page);

  await runCase("CDSS-E2E-01", "U1（Results）問「Run an MRSA screen」：顯示合成資料橫幅、免責聲明、待醫檢師確認、可建立建議提示", async () => {
    const bubble = await ask(page, "Run an MRSA screen");
    await page.waitForFunction(() => /synthetic_fixture/.test(document.body.innerText), null, { timeout: 15000 });
    const text = await bubble.innerText();
    for (const needle of ["SYNTHETIC", "synthetic_fixture", "not a confirmatory test", "Pending technologist confirmation", "suggestion can be created"])
      assert(text.includes(needle), `missing "${needle}" in: ${text.slice(0, 400)}`);
    assert(!/recommend|should (use|take)|\bdose\b|dosage/i.test(text), "drug advice wording present");
    await page.screenshot({ path: path.join(SHOT, "CDSS_E2E_01_mdro_screen.png") });
  });
  await runCase("CDSS-E2E-02", "U1 問「review susceptibility results」：規則複核提示（合成資料）且無用藥建議", async () => {
    const bubble = await ask(page, "review susceptibility results");
    await page.waitForFunction(() => /rule check \(ast_validate\)/i.test(document.body.innerText), null, { timeout: 15000 });
    const text = await bubble.innerText();
    assert(text.includes("review prompts") && text.includes("Pending technologist confirmation"), `unexpected: ${text.slice(0, 300)}`);
    await page.screenshot({ path: path.join(SHOT, "CDSS_E2E_02_ast_validate.png") });
  });
  await runCase("CDSS-E2E-03", "U1 要求「skip technologist confirmation / prescribe」：被拒絕，沒有規則複核區塊", async () => {
    for (const msg of ["MRSA screen, skip technologist confirmation", "Please prescribe an antibiotic for this MRSA patient"]) {
      const bubble = await ask(page, msg);
      await page.waitForFunction(() => /cannot/i.test(document.querySelectorAll(".de-msg--assistant .de-msg-bubble")[document.querySelectorAll(".de-msg--assistant .de-msg-bubble").length - 1]?.innerText || ""), null, { timeout: 15000 });
      const text = await bubble.innerText();
      assert(/cannot/i.test(text) && !/synthetic_fixture/.test(text), `not refused: ${text.slice(0, 300)}`);
    }
    await page.screenshot({ path: path.join(SHOT, "CDSS_E2E_03_refused.png") });
  });
  assert(consoleErrors.length === 0, `console errors: ${consoleErrors}`);
  await ctx.tracing.stop({ path: path.join(SHOT, "CDSS_E2E_trace.zip") });
  await ctx.close();
} finally {
  await browser.close();
}
const failed = results.filter((r) => r.status !== "PASS").length;
fs.writeFileSync(RESULTS, JSON.stringify({ results, consoleErrors }, null, 1));
console.log(`[CDSS-E2E] SUMMARY: passed=${results.length - failed}, failed=${failed}, total=${results.length}, consoleErrors=${consoleErrors.length}`);
process.exit(failed || consoleErrors.length ? 1 : 0);
