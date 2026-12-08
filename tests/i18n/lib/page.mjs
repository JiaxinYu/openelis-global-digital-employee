// 頁面層工具：登入、語系切換、文字／溢出蒐集。
import fs from "node:fs";
import path from "node:path";
import { ROOT, findUntranslated, findKeyLeaks, findMojibake, findSimplified } from "./common.mjs";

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
  await page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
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
  await page.waitForSelector("body", { timeout: 10000 }).catch(() => {});
  return page.evaluate(() => {
    const out = [];
    if (!document.body) return out;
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
      if (el.clientWidth <= 1 || el.closest('.cds--visually-hidden, .cds--assistive-text')) continue;   // 視覺隱藏（1px clip）是設計，不是截字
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
export function loadKnown(file) {
  const m = new Map();
  try { for (const l of fs.readFileSync(file, "utf8").split(/\r?\n/)) { const t = l.trim(); if (!t || t.startsWith("#")) continue; const i = t.indexOf(" | "); if (i > 0) m.set(t.slice(0, i).trim().toLowerCase(), t.slice(i + 3).trim()); } } catch { /* 無檔＝無已知限制 */ }
  return m;
}
export const KNOWN = loadKnown(path.join(ROOT, "tests/i18n/data/known_limitations_v1.txt"));
export async function auditPage(page, report, pageName, { zh, extraAllow }) {
  const texts = await collectTexts(page);
  // 舊版 JSP 殼（後端以 message_*.properties 渲染；後端沒有 zh_TW）：頁首有 #menu_home／#menu_sample.no-link
  const legacy = zh && (await page.locator("#menu_home, a#menu_sample.no-link").count().catch(() => 0)) > 0;
  for (const t of texts) {
    for (const k of findKeyLeaks(t.text)) report.finding({ page: pageName, category: KNOWN.has(k.toLowerCase()) ? "known_limitation" : (legacy && /^a#menu_/.test(t.where) ? "backend_legacy_jsp" : "key_leak"), text: k, where: t.where + (KNOWN.has(k.toLowerCase()) ? " ← " + KNOWN.get(k.toLowerCase()).slice(0, 40) : "") });
    const mj = findMojibake(t.text);
    if (mj.length) report.finding({ page: pageName, category: "mojibake", text: t.text.slice(0, 80), where: t.where });
    if (!zh) continue;
    const s = findSimplified(t.text);
    if (s.chars.length || s.terms.length) report.finding({ page: pageName, category: "simplified_or_mainland", text: t.text.slice(0, 80) + " ⟨" + [...s.chars, ...s.terms].join("") + "⟩", where: t.where });
    for (const u of findUntranslated(t.text, extraAllow)) {
      const why = KNOWN.get(u.trim().toLowerCase());
      if (why) report.finding({ page: pageName, category: "known_limitation", text: u.slice(0, 80), where: t.where + " ← " + why.slice(0, 40) });
      else if (legacy) report.finding({ page: pageName, category: "backend_legacy_jsp", text: u.slice(0, 80), where: t.where });
      else report.finding({ page: pageName, category: t.data ? "data_english" : "untranslated_english", text: u.slice(0, 80), where: t.where });
    }
  }
  for (const o of await collectOverflow(page)) {
    // en 頁只是版面基準（英文本來就可能溢出），不算 zh-TW 缺陷
    report.finding({ page: pageName, category: zh ? "overflow_or_truncated" : "overflow_en_baseline", text: `${o.text}（scrollWidth ${o.sw} > clientWidth ${o.cw}）`, where: o.tag + "." + o.cls });
  }
  return texts.length;
}

export const slug = (s) => s.replace(/https?:\/\/[^/]+/, "").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "home";
