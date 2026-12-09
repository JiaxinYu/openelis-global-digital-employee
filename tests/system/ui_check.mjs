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
    // widget DOM (suite 1.3.0): open the panel, read the title in both locales, look for a header subtitle and for any legacy assistant name in the widget DOM
    let widget = null;
    if (await l.count()) {
      await l.click(); await p.waitForTimeout(800);
      const LEG = /Digital Employee|數位員工|Digital Lab Technologist|OpenELIS Clinical Assistant|OpenELIS 臨床檢驗助理|Clinical Assistant|臨床檢驗助理/i;
      const snap = () => p.evaluate(() => {
        const root = document.querySelector('.de-widget-root,[data-de-widget="true"]') || document.body;
        const t = root.querySelector('.de-header-title');
        const attrs = [...root.querySelectorAll('[aria-label],[title],[placeholder],[alt]')].flatMap(e => ['aria-label', 'title', 'placeholder', 'alt'].map(a => e.getAttribute(a) || ''));
        const sub = root.querySelector('.de-header-subtitle, .de-header-titles > :not(.de-header-title-row)');
        return { title: t ? t.textContent.trim() : null, subtitle: sub ? sub.textContent.trim().slice(0, 80) : '', text: (root.innerText || '') + '\n' + attrs.join('\n') };
      });
      const first = await snap();
      const tog = p.locator('[data-testid="de-lang-toggle"]').first();
      let second = first;
      if (await tog.count()) { await tog.click(); await p.waitForTimeout(600); second = await snap(); }
      const isZh = (x) => /[一-鿿]/.test(x || '');
      const en = [first, second].find((x) => x.title && !isZh(x.title)), zh = [first, second].find((x) => x.title && isZh(x.title));
      const legacy = [...new Set([first.text, second.text].join('\n').match(new RegExp(LEG.source, 'gi')) || [])];
      widget = { title_en: en ? en.title : null, title_zh: zh ? zh.title : null, subtitle: first.subtitle || second.subtitle, legacy };
    }
    await b.close(); out({ logos, launcher, widget });
  } catch (e) { out({ error: String(e.message || e).slice(0, 200) }); }
})();
