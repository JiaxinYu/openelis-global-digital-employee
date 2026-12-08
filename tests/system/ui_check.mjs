// Optional browser check used by G7-006. Prints one JSON line. Never prints credentials.
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const out = (o) => console.log(JSON.stringify(o));
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { out({ error: 'playwright not installed' }); process.exit(0); }
const base = process.env.UI_BASE, user = process.env.UI_USER, pass = process.env.UI_PASS;
const RX = /openelis|open-elis|logo[-_]?oe|oe[-_]?logo/i;
const scan = () => [...document.querySelectorAll('img,svg,image')].map(e => (e.getAttribute('src') || e.getAttribute('href') || '') + '|' + (e.getAttribute('alt') || '') + '|' + (e.outerHTML || '').slice(0, 200)).filter(s => /openelis|open-elis|logo[-_]?oe|oe[-_]?logo/i.test(s));
(async () => {
  try {
    const b = await chromium.launch(); const ctx = await b.newContext({ ignoreHTTPSErrors: !!process.env.UI_INSECURE, viewport: { width: 1366, height: 800 } });
    const p = await ctx.newPage(); const logos = [];
    await p.goto(base + '/', { waitUntil: 'networkidle', timeout: 60000 });
    logos.push(...await p.evaluate(scan));
    await p.fill('input[name="loginName"], #loginName, input[type="text"]', user);
    await p.fill('input[type="password"]', pass);
    await p.keyboard.press('Enter');
    await p.waitForLoadState('networkidle', { timeout: 60000 }).catch(() => {});
    await p.waitForTimeout(2500);
    logos.push(...await p.evaluate(scan));
    const l = p.locator('[data-testid="de-launcher-btn"], .de-launcher-fab').first();
    let launcher = null;
    if (await l.count()) { const bb = await l.boundingBox(); if (bb) launcher = { w: Math.round(bb.width * 10) / 10, h: Math.round(bb.height * 10) / 10 }; }
    await b.close(); out({ logos, launcher });
  } catch (e) { out({ error: String(e.message || e).slice(0, 200) }); }
})();
