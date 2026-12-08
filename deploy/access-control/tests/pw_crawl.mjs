// Baseline / regression crawl: login -> home -> pages -> DE widget; records every /api response (method, normalised path, status).
// usage: PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright OE_BASE=https://127.0.0.1:18443 node pw_crawl.mjs <login> <out.json> [--widget]
import { chromium } from "/workspace/repos/openelis-global-digital-employee/frontend/node_modules/playwright/index.mjs";
import fs from "fs";
const BASE = (process.env.OE_BASE || "https://127.0.0.1:18443").replace(/\/$/, "");
const [login, out] = process.argv.slice(2);
const creds = Object.fromEntries(fs.readFileSync(process.env.ACL_CREDS || "/workspace/trial-site-macmini/isolation/m1m2/test_accounts.creds", "utf8").split("\n").filter(l => l.includes("=")).map(l => [l.split("=")[0], l.slice(l.indexOf("=") + 1)]));
const PAGES = ["/", "/SamplePatientEntry", "/PatientManagement", "/Dashboard", "/SampleEdit", "/AccessionValidation", "/Results?type=&doRange=false",
  "/ResultValidation?type=Biochemistry&test=", "/WorkplanByTest?type=", "/Report?type=patient&report=patientCILNSP_vreduit", "/RoutineReport?type=indicator&report=statisticsReport",
  "/PatientResults/1", "/dashboards/management", "/admin", "/MasterListsPage", "/AuditTrailReport", "/FreezerMonitoring", "/ReportPrintQueue"];
const norm = (u) => u.replace(BASE, "").replace(/[?#].*$/, "").replace(/\/\d+/g, "/{n}");
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1440, height: 900 } });
const page = await ctx.newPage(); page.setDefaultTimeout(45000);
let cur = "login"; const rec = {};
page.on("response", (r) => { const u = r.url(); if (!u.includes("/api/") || u.includes("notifications/stream")) return;
  (rec[cur] ||= new Set()).add(`${r.request().method()} ${norm(u)} ${r.status()}`); });
const res = { login, pages: {}, widget: null };
await page.goto(BASE + "/login"); await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(login); await page.locator("#password").fill(creds[login]);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 }).catch(() => {});
await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {}); await page.waitForTimeout(3000);
res.after_login_url = page.url().replace(BASE, "");
for (const p of PAGES) {
  cur = p;
  try { const r = await page.goto(BASE + p, { waitUntil: "domcontentloaded" }); await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {}); await page.waitForTimeout(1500);
    res.pages[p] = { main: r && r.status(), url: page.url().replace(BASE, ""), text: (await page.locator("body").innerText()).replace(/\s+/g, " ").slice(0, 120), forbidden: /forbidden|403/i.test(await page.locator("body").innerText()) };
  } catch (e) { res.pages[p] = { error: String(e).slice(0, 100) }; }
}
if (process.argv.includes("--widget")) {
  cur = "widget"; await page.goto(BASE + "/"); await page.waitForTimeout(3000);
  const w = { launcher: false, panel: false, answered: false };
  try { const btn = page.locator('[data-testid="de-launcher-btn"]'); await btn.waitFor({ state: "visible", timeout: 30000 }); w.launcher = true; await btn.click();
    await page.locator('[data-testid="de-panel"]').waitFor({ state: "visible", timeout: 20000 }); w.panel = true; w.offline = await page.locator('[data-testid="de-offline-banner"]').count();
    const chat = page.waitForResponse((r) => r.url().includes("/rest/digital-employee/chat") && r.request().method() === "POST", { timeout: 60000 });
    await page.locator('[data-testid="de-chat-input"]').fill("show overdue tests"); await page.locator('[data-testid="de-chat-send"]').click();
    const cr = await chat; w.chat_status = cr.status(); await page.waitForTimeout(3000); w.answered = cr.status() === 200 && (await page.locator('[data-testid="de-analytics-block"]').count()) > 0;
  } catch (e) { w.error = String(e).slice(0, 150); }
  res.widget = w;
}
res.api = Object.fromEntries(Object.entries(rec).map(([k, v]) => [k, [...v].sort()]));
fs.writeFileSync(out, JSON.stringify(res, null, 1)); await browser.close();
console.log(`${login}: pages=${Object.keys(res.pages).length} widget=${JSON.stringify(res.widget)}`);
