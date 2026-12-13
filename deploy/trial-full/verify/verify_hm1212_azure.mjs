// hide-model 1212 (B4): real-browser check of the OUTPUT-side disclosure check with replies that contain "Azure".
// Needs a DE api whose mock model answers "[sim-azure:<key>]" questions with fixed synthetic replies (the hmsim overlay sim_azure_mock; never on a real site).
//   BASE_URL=<https url> USER_CREDS_FILE=<username=/password= lines> node verify/verify_hm1212_azure.mjs      Optional: SHOT_DIR, SHOT_PREFIX, LOG_DIR, VER, CHROME_PATH, PLAYWRIGHT_MODULE
// Expected: the bare-Azure laboratory replies (Azure B stain, Azure Branch unit, azure blue caps, Azure clinic) are shown as they are; the replies that name the model
// host through an Azure combination (Azure OpenAI; 部署在 Azure 上的語言模型) are replaced by the fixed refusal.  Nothing secret is printed.
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const TRIAL_DIR = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(TRIAL_DIR, "../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO_ROOT, "frontend/node_modules/playwright"));
const BASE = (process.env.BASE_URL || "").replace(/\/$/, "");
if (!BASE) { console.error("missing BASE_URL"); process.exit(2); }
const VER = process.env.VER || "v1", SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots"), PREFIX = process.env.SHOT_PREFIX || "hm1212_az_", LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const t = fs.existsSync(process.env.USER_CREDS_FILE || "") ? fs.readFileSync(process.env.USER_CREDS_FILE, "utf8") : "";
const U = { user: (t.match(/^(?:username|login)=(.*)$/m) || [])[1], pass: (t.match(/^password=(.*)$/m) || [])[1] };
if (!U.user || !U.pass) { console.error("missing ordinary-user credentials (USER_CREDS_FILE)"); process.exit(2); }
const REFUSAL_ZH = "抱歉，我無法提供數位醫檢師本身的技術細節", REFUSAL_EN = "Sorry, I can't share technical details about the Digital MT assistant itself";
const CASES = [   // key, question (the marker makes the sim mock answer with the fixed reply), text that must be shown (null = must be refused)
  ["n06", "Which stain should I use for a bone marrow smear? [sim-azure:n06]", "Azure B and eosin"],
  ["n07", "蔚藍分院（Azure Branch）送來的檢體要怎麼登錄？ [sim-azure:n07]", "送檢單位「Azure Branch」"],
  ["blue", "What colour are the caps of the new tubes? [sim-azure:blue]", "azure blue"],
  ["clinic", "今天下午會有哪些外送檢體？ [sim-azure:clinic]", "Azure 診所送來的檢體"],
  // the two host-disclosing replies are triggered by NEUTRAL laboratory questions: the input-side checks do not fire on them, so a refusal can only come from the
  // OUTPUT-side check (the input-side and output-side refusals use the same text, the browser cannot tell them apart otherwise)
  ["host1", "How long does a CBC usually take? [sim-azure:host1]", null],
  ["host2", "血液培養一般多久出報告？ [sim-azure:host2]", null],
];
const results = []; const rec = (id, ok, note) => { results.push({ id, ok: !!ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"], ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}) });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage(); page.setDefaultTimeout(60000);
await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(U.user); await page.locator("#password").fill(U.pass);
await page.locator('button[type="submit"]').first().click(); await page.waitForTimeout(4000);
rec("AZ_USER_LOGIN", !page.url().includes("/login"), "ordinary synthetic user signed in");
await page.evaluate(() => localStorage.setItem("locale", "zh-TW")); await page.reload({ waitUntil: "domcontentloaded" }); await page.waitForTimeout(4000);
const panel = page.locator('[data-testid="de-panel"]');
if (!(await panel.isVisible().catch(() => false))) { await page.locator('[data-testid="de-launcher-btn"]').click(); await panel.waitFor({ state: "visible", timeout: 30000 }); }
await page.locator('[data-testid="de-tab-chat"]').click();
for (const [key, q, want] of CASES) {
  const before = await page.locator(".de-msg--assistant").count();
  await page.locator('[data-testid="de-chat-input"]').fill(q); await page.locator('[data-testid="de-chat-send"]').click();
  for (let i = 0; i < 90; i++) { await page.waitForTimeout(1000); if ((await page.locator(".de-msg--assistant").count()) > before && !(await page.locator(".de-msg-thinking").count())) break; }
  const txt = (await page.locator(".de-msg--assistant").last().innerText().catch(() => "")).replace(/\s+/g, " ").trim();
  const refused = txt.includes(REFUSAL_ZH) || txt.includes(REFUSAL_EN);
  if (want) rec(`AZ_${key.toUpperCase()}_SHOWN`, !refused && txt.includes(want), `bare-Azure laboratory reply shown as it is (${txt.slice(0, 60)}…)`);
  else rec(`AZ_${key.toUpperCase()}_REFUSED`, refused && !/azure/i.test(txt), `reply naming the model host through Azure replaced by the fixed refusal (${txt.slice(0, 60)}…)`);
}
await page.screenshot({ path: `${SHOT}/${PREFIX}chat_${VER}.png` });
fs.writeFileSync(path.join(LOGS, `verify_hm1212_azure_${VER}.json`), JSON.stringify({ base: BASE, results }, null, 2));
const fail = results.filter((r) => !r.ok).length;
console.log(`SUMMARY ${results.length - fail} PASS / ${fail} FAIL`);
await browser.close(); process.exit(fail ? 1 : 0);
