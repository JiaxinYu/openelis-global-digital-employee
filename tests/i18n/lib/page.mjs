// 頁面層工具：登入、語系切換、文字／溢出蒐集。
import { findUntranslated, findKeyLeaks, findMojibake, findSimplified } from "./common.mjs";

export async function login(page, base, user, pass) {
  await page.goto(`${base}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
  await page.locator("#loginName").fill(user);
  await page.locator("#password").fill(pass);
  await page.locator('button[type="submit"]').first().click();
  await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 60000 }).catch(() => {});
}

export async function settle(page, ms = 1500) {
  await page.waitForLoadState("networkidle", { timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(ms);
}

/** 頁首語系選單（#selector）：選 code（zh-TW / en），等待 1.2s reload 後穩定。 */
export async function chooseLocale(page, code) {
  await openUserMenu(page);
  const sel = page.locator("#selector");
  await sel.waitFor({ state: "visible", timeout: 15000 });
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 15000 }).catch(() => {}),
    sel.selectOption(code),
  ]);
  await page.waitForTimeout(3000);
  await settle(page, 2000);
}
export async function openUserMenu(page) {
  const sel = page.locator("#selector");
  if (await sel.isVisible().catch(() => false)) return;
  await page.locator("#user-Icon").click().catch(() => {});
  await page.waitForTimeout(500);
}
export async function storedLocale(page) {
  return page.evaluate(() => ({ locale: localStorage.getItem("locale"), de: localStorage.getItem("de_locale") }));
}

/** 可見文字（含 placeholder/aria-label/title）。回傳 [{text, tag, where, data}] */
export async function collectTexts(page) {
  return page.evaluate(() => {
    const out = [];
    const skip = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "CODE", "PRE", "SVG"]);
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return false;
      const cs = getComputedStyle(el);
      return cs.visibility !== "hidden" && cs.display !== "none";
    };
    const isData = (el) => !!el.closest("td, option, .cds--list-box__menu-item, .cds--data-table td");
    const where = (el) => (el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (el.className && typeof el.className === "string" ? "." + el.className.split(/\s+/)[0] : "")).slice(0, 60);
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = walker.nextNode())) {
      const t = n.nodeValue.replace(/\s+/g, " ").trim();
      if (!t) continue;
      const el = n.parentElement;
      if (!el || skip.has(el.tagName.toUpperCase()) || el.closest("svg,script,style,pre,code")) continue;
      if (!visible(el)) continue;
      out.push({ text: t, tag: el.tagName.toLowerCase(), where: where(el), data: isData(el) });
    }
    for (const el of document.querySelectorAll("[placeholder],[aria-label],[title]")) {
      if (!visible(el)) continue;
      for (const a of ["placeholder", "aria-label", "title"]) {
        const v = el.getAttribute(a);
        if (v && v.trim()) out.push({ text: v.trim(), tag: el.tagName.toLowerCase(), where: where(el) + "[" + a + "]", data: false });
      }
    }
    return out;
  });
}

/** 溢出／截字：scrollWidth > clientWidth+2 且非刻意 ellipsis；限按鈕／標籤／表頭／標題／選單項。 */
export async function collectOverflow(page) {
  return page.evaluate(() => {
    const out = [];
    const sel = "button, label, th, .cds--tag, .cds--btn, option, h1, h2, h3, h4, .cds--side-nav__link, .cds--tabs__nav-link, .cds--accordion__title";
    for (const el of document.querySelectorAll(sel)) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const cs = getComputedStyle(el);
      if (cs.textOverflow === "ellipsis") continue;
      if (el.scrollWidth > el.clientWidth + 2 && (cs.overflowX === "hidden" || cs.overflowX === "clip" || cs.overflowX === "visible")) {
        const text = (el.innerText || el.getAttribute("aria-label") || "").trim().slice(0, 80);
        if (text) out.push({ text, tag: el.tagName.toLowerCase(), sw: el.scrollWidth, cw: el.clientWidth, cls: (typeof el.className === "string" ? el.className : "").split(/\s+/)[0] });
      }
    }
    return out;
  });
}

/** 對一頁跑全部偵測，寫進 report。zh=true 時才檢查未翻譯／簡體。 */
export async function auditPage(page, report, pageName, { zh, extraAllow }) {
  const texts = await collectTexts(page);
  for (const t of texts) {
    for (const k of findKeyLeaks(t.text)) report.finding({ page: pageName, category: "key_leak", text: k, where: t.where });
    const mj = findMojibake(t.text);
    if (mj.length) report.finding({ page: pageName, category: "mojibake", text: t.text.slice(0, 80), where: t.where });
    if (!zh) continue;
    const s = findSimplified(t.text);
    if (s.chars.length || s.terms.length) report.finding({ page: pageName, category: "simplified_or_mainland", text: t.text.slice(0, 80) + " ⟨" + [...s.chars, ...s.terms].join("") + "⟩", where: t.where });
    for (const u of findUntranslated(t.text, extraAllow)) {
      report.finding({ page: pageName, category: t.data ? "data_english" : "untranslated_english", text: u.slice(0, 80), where: t.where });
    }
  }
  for (const o of await collectOverflow(page)) {
    report.finding({ page: pageName, category: "overflow_or_truncated", text: `${o.text}（scrollWidth ${o.sw} > clientWidth ${o.cw}）`, where: o.tag + "." + o.cls });
  }
  return texts.length;
}

export const slug = (s) => s.replace(/https?:\/\/[^/]+/, "").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "home";
