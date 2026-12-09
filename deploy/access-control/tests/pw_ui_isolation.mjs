// UI isolation check (Playwright).  usage: node pw_ui_isolation.mjs <login> <ownPrefix> <otherPrefix> <otherAccession> <otherPatientId> <out.json> [--reception]
// A technician logs in, (1) types the OTHER unit's synthetic last name into the patient-search form on /PatientManagement,
// (2) opens URLs that name the other unit's accession / patient directly.  Records visible rows, rendered text leaks and API statuses.
import { chromium } from "/workspace/repos/openelis-global-digital-employee/frontend/node_modules/playwright/index.mjs";
import fs from "fs";
const BASE = (process.env.OE_BASE || "https://127.0.0.1:18443").replace(/\/$/, "");
const [login, own, other, otherAcc, otherPid, out] = process.argv.slice(2);
const creds = Object.fromEntries(fs.readFileSync("/workspace/trial-site-macmini/isolation/m1m2/test_accounts.creds", "utf8").split("\n").filter(l => l.includes("=")).map(l => [l.split("=")[0], l.slice(l.indexOf("=") + 1)]));
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const page = await (await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1440, height: 900 } })).newPage(); page.setDefaultTimeout(30000);
const calls = []; page.on("response", (r) => { const u = r.url(); if (u.includes("/api/") && !u.includes("notifications") && !u.includes("digital-employee")) calls.push(`${r.request().method()} ${u.replace(BASE, "").slice(0, 140)} ${r.status()}`); });
const res = { login, searches: {}, direct: {} };
await page.goto(BASE + "/login"); await page.locator("#loginName").fill(login); await page.locator("#password").fill(creds[login]);
await page.locator('button[type="submit"]').first().click(); await page.waitForURL((u) => !String(u).includes("/login")); await page.waitForTimeout(3000);
async function search(prefix, accession) {
  calls.length = 0;
  await page.goto(BASE + (process.env.SEARCH_PATH || "/PatientManagement")); await page.waitForTimeout(2500);
  if (await page.locator("#unifiedResultsSearch").count()) {            // technician UI: unified results search box (accession / patient)
    await page.locator("#unifiedResultsSearch").fill(accession); await page.keyboard.press("Enter"); await page.waitForTimeout(3500);
    const text = await page.locator("body").innerText();
    return { ui: "unifiedResultsSearch", term: accession, rows: await page.locator("tbody tr").count(), text_has_term: text.includes(accession), calls: calls.filter(c => /LogbookResults|accession|patient-search/i.test(c)).slice(0, 6) };
  }
  await page.locator('input[name="lastName"], #lastName').first().fill(prefix);
  await page.locator('[data-cy="searchPatientButton"]').click(); await page.waitForTimeout(3500);
  const rows = await page.locator('[data-cy^="patient-result-row-"]').count();
  const text = (await page.locator("body").innerText());
  return { ui: "patientSearchForm", term: prefix, rows, text_has_term: text.includes(prefix), calls: calls.filter(c => c.includes("patient-search")) };
}
try { res.searches.own = await search(own, process.env.OWN_ACC || ""); } catch (e) { res.searches.own = { error: String(e).slice(0, 120) }; }
try { res.searches.other = await search(other, otherAcc); } catch (e) { res.searches.other = { error: String(e).slice(0, 120) }; }
for (const [k, path] of Object.entries({ patient_results: `/PatientResults/${otherPid}`, accession_validation: `/AccessionValidation?accessionNumber=${otherAcc}`, accession_results: `/AccessionResults?accessionNumber=${otherAcc}`, sample_edit: `/SampleEdit?accessionNumber=${otherAcc}` })) {
  calls.length = 0;
  try { await page.goto(BASE + path, { waitUntil: "domcontentloaded" }); await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {}); await page.waitForTimeout(2000);
    const text = await page.locator("body").innerText();
    res.direct[k] = { leaks_other_accession: text.includes(otherAcc.replace("ACL26-", "ACL26-")) && /SYN-[AB]-0/.test(text) && text.includes(other), text_has_other_prefix: text.includes(other), api: calls.filter(c => /accession|patient|result|Validation|SampleEdit/i.test(c)).slice(0, 8) };
  } catch (e) { res.direct[k] = { error: String(e).slice(0, 100) }; }
}
fs.writeFileSync(out, JSON.stringify(res, null, 1)); await browser.close(); console.log(JSON.stringify(res.searches), Object.keys(res.direct).length);
