// oe-full: launcher (mockup launcher_v1). Expanded = no floating button, closed only with the header X / Esc;
// collapsed = avatar thumbnail + unread badge + connection ring (green = connected, grey + dimmed avatar = offline).
//   BASE_URL=<https url>  CREDS_FILE=<file with username=/password= lines>  node verify/verify_launcher.mjs
// The offline colour is one grey: the header status dot must have exactly the colour of the launcher's offline ring (and the banner accent too);
// evidence shots: <GREY_PREFIX>{header_closeup,launcher_closeup,compare}_<VER>.png (GREY_PREFIX default ui1211_offline_grey_dot_ring_; close-ups are 3x enlargements of the live page).
// Optional: SHOT_DIR, SHOT_PREFIX (default ui1211_launcher_), LOG_DIR, VER (default v1), PLAYWRIGHT_MODULE, CHROME_PATH. Credentials are never printed.
// "Offline" is simulated in the browser only: every /rest/digital-employee/ request is answered 503 by a Playwright route (the stack itself is not touched).
// The unread badge needs unread notifications; when the account has none, the notifications LIST response is patched in the browser to unread_count=3 (synthetic).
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
const VER = process.env.VER || "v1";
const SHOT = process.env.SHOT_DIR || path.join(TRIAL_DIR, "screenshots");
const PREFIX = process.env.SHOT_PREFIX || "ui1211_launcher_";
const LOGS = process.env.LOG_DIR || path.join(TRIAL_DIR, "logs");
fs.mkdirSync(SHOT, { recursive: true }); fs.mkdirSync(LOGS, { recursive: true });
const credsFile = process.env.CREDS_FILE || path.join(TRIAL_DIR, ".creds_demo");
const credsText = fs.existsSync(credsFile) ? fs.readFileSync(credsFile, "utf8") : "";
const USER = process.env.DEMO_USER || (credsText.match(/^username=(.*)$/m) || [])[1] || "astai2026";
const PASS = process.env.DEMO_USER_PASSWORD || (credsText.match(/^password=(.*)$/m) || [])[1];
if (!PASS) { console.error("missing password"); process.exit(2); }
const chromePath = process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {};
const VW = 1440, VH = 900;

const results = [];
const rec = (id, ok, note) => { results.push({ id, ok: !!ok, note }); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const file = (name) => `${SHOT}/${PREFIX}${name}_${VER}.png`;
const GREY_PREFIX = process.env.GREY_PREFIX || "ui1211_offline_grey_dot_ring_";
const greyFile = (name) => `${SHOT}/${GREY_PREFIX}${name}_${VER}.png`;
const GREY = "rgb(142, 142, 147)", GREEN = "rgb(52, 199, 89)";
const shot = async (page, name, clip) => { await page.screenshot({ path: file(name), ...(clip ? { clip } : {}) }); return file(name); };
const CORNER = { x: VW - 260, y: VH - 260, width: 260, height: 260 };
const near = (a, b, tol = 1) => Math.abs(a - b) <= tol;
const LSEL = '[data-testid="de-launcher-btn"]';

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"], ...chromePath });
const ctx = await browser.newContext({ viewport: { width: VW, height: VH }, ignoreHTTPSErrors: true });
const page = await ctx.newPage(); page.setDefaultTimeout(60000);

// timeline of the Digital MT calls (path + status only), kept in the JSON log as evidence for the connection timings
const T0 = Date.now(); const net = []; const mark = (m) => net.push({ t: Date.now() - T0, mark: m });
page.on("response", (r) => { const m = r.url().match(/\/rest\/digital-employee(\/[a-z-]+(?:\/[a-z-]+)?)/); if (m) net.push({ t: Date.now() - T0, path: m[1], status: r.status() }); });
page.on("requestfailed", (r) => { const m = r.url().match(/\/rest\/digital-employee(\/[a-z-]+(?:\/[a-z-]+)?)/); if (m) net.push({ t: Date.now() - T0, path: m[1], status: "failed" }); });

// synthetic unread count when the account has none (list endpoint only; the stream and everything else pass through)
let patchedBadge = false;
await page.route(/\/rest\/digital-employee\/notifications(\?|$)/, async (route) => {
  if (route.request().method() !== "GET") return route.fallback();
  try {
    const resp = await route.fetch();
    if (!resp.ok()) return route.fulfill({ response: resp });
    const body = await resp.json();
    if (!(Number(body.unread_count) > 0)) { body.unread_count = 3; body.highest_unread_severity = body.highest_unread_severity || "INFO"; patchedBadge = true; }
    return route.fulfill({ response: resp, json: body });
  } catch { return route.fallback(); }
});

await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.locator("#loginName").waitFor({ state: "visible", timeout: 90000 });
await page.locator("#loginName").fill(USER);
await page.locator("#password").fill(PASS);
await page.locator('button[type="submit"]').first().click();
await page.waitForURL((u) => !String(u).includes("/login"), { timeout: 60000 });
await page.evaluate(() => localStorage.setItem("locale", "en"));
await page.reload({ waitUntil: "domcontentloaded" });

const launcher = page.locator(LSEL);
const panel = page.locator('[data-testid="de-panel"]');
const probe = () => page.evaluate((sel) => {
  const b = document.querySelector(sel); if (!b) return null;
  const cs = getComputedStyle(b); const r = b.getBoundingClientRect();
  const img = b.querySelector("img.de-avatar"); const ir = img ? img.getBoundingClientRect() : null;
  const bd = b.querySelector(".de-unread-badge"); const br = bd ? bd.getBoundingClientRect() : null;
  return {
    state: b.getAttribute("data-connection"), cls: b.className.trim(), label: b.getAttribute("aria-label"), title: b.getAttribute("title"),
    expanded: b.getAttribute("aria-expanded"), tag: b.tagName,
    w: r.width, h: r.height, right: innerWidth - r.right, bottom: innerHeight - r.bottom,
    ring: cs.borderTopColor, ringW: cs.borderTopWidth, shadow: cs.boxShadow, radius: cs.borderTopLeftRadius, overflow: cs.overflow,
    avatar: img ? { loaded: img.complete && img.naturalWidth > 0, w: ir.width, h: ir.height, filter: getComputedStyle(img).filter, alt: img.getAttribute("alt"), hidden: img.getAttribute("aria-hidden") } : null,
    badge: bd ? { text: bd.textContent.trim(), bg: getComputedStyle(bd).backgroundColor, w: br.width, h: br.height, dx: br.right - r.right, dy: br.top - r.top, inView: br.left >= 0 && br.top >= 0 && br.right <= innerWidth && br.bottom <= innerHeight } : null,
    focused: document.activeElement === b,
  };
}, LSEL);
const waitState = async (state, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const p = await probe(); if (p && p.state === state) return Date.now() - t0; await page.waitForTimeout(250); } return -1; };

// ---- 1) collapsed + online ----
await launcher.waitFor({ state: "visible", timeout: 60000 });
const tOn = await waitState("online", 30000);
await page.waitForFunction((sel) => !!document.querySelector(`${sel} .de-unread-badge`), LSEL, { timeout: 30000 }).catch(() => {});
await page.waitForTimeout(600);   // let the appear animation finish
const c1 = await probe();
console.log("   collapsed/online:", JSON.stringify(c1));
rec("COLLAPSED_AVATAR", c1 && c1.tag === "BUTTON" && c1.avatar && c1.avatar.loaded && near(c1.w, 112) && near(c1.h, 112) && c1.radius === "50%" && near(c1.avatar.w, 102) && c1.avatar.hidden === "true",
  `launcher is a <button> ${c1.w}x${c1.h}px round; avatar image loaded=${c1.avatar && c1.avatar.loaded} ${c1.avatar && c1.avatar.w}px (decorative, aria-hidden)`);
rec("COLLAPSED_POSITION", near(c1.right, 24) && near(c1.bottom, 24), `right ${c1.right}px, bottom ${c1.bottom}px (want 24/24)`);
rec("ONLINE_RING", tOn >= 0 && c1.state === "online" && c1.ring === "rgb(52, 199, 89)" && c1.ringW === "5px" && /de-launcher-fab--online/.test(c1.cls) && c1.avatar.filter === "none",
  `data-connection=${c1.state} after ${tOn}ms; ring ${c1.ringW} ${c1.ring}; avatar filter=${c1.avatar.filter}`);
rec("ONLINE_LABEL", /^Open Digital MT · connected( · \d+\+? unread notifications)?$/.test(c1.label || "") && c1.title === c1.label && c1.expanded === "false", `aria-label="${c1.label}" (title identical), aria-expanded=${c1.expanded}`);
rec("BADGE", c1.badge && /^(\d{1,2}|99\+)$/.test(c1.badge.text) && c1.badge.bg === "rgb(218, 30, 40)" && c1.badge.inView && c1.badge.dx >= 0 && c1.badge.dx <= 12 && c1.badge.dy <= 0 && c1.badge.dy >= -12 && c1.overflow === "visible",
  c1.badge ? `badge "${c1.badge.text}"${patchedBadge ? " (synthetic count: list response patched in the browser)" : ""} red ${c1.badge.bg}, ${c1.badge.w}x${c1.badge.h}px at top-right (dx=${c1.badge.dx.toFixed(0)}, dy=${c1.badge.dy.toFixed(0)}), inside the viewport` : "no badge");
await shot(page, "collapsed_online");
await shot(page, "collapsed_online_closeup", CORNER);

// ---- 2) open with the keyboard; expanded = no floating button ----
await launcher.focus();
await page.keyboard.press("Enter");
await panel.waitFor({ state: "visible" });
await page.waitForTimeout(800);
const e1 = await page.evaluate(() => {
  const p = document.querySelector('[data-testid="de-panel"]'); const r = p.getBoundingClientRect();
  const x = document.querySelector('[data-testid="de-close-btn"]'); const xr = x.getBoundingClientRect();
  const hdr = document.querySelector("header.cds--header, .cds--header, header"); const hr = hdr && !p.contains(hdr) ? hdr.getBoundingClientRect() : null;
  const at = (px, py) => { const el = document.elementFromPoint(px, py); return !!el && p.contains(el); };
  return {
    fabs: document.querySelectorAll('.de-launcher-fab, .de-launcher-fab--open, [data-testid="de-launcher-btn"]').length,
    badges: document.querySelectorAll(".de-unread-badge").length,
    rootButtons: [...document.querySelectorAll(".de-widget-root > *")].map((e) => e.tagName + "." + e.className.split(" ")[0]),
    right: innerWidth - r.right, bottom: innerHeight - r.bottom, top: r.top, left: r.left, w: r.width, h: r.height,
    cornerInPanel: at(innerWidth - 80, innerHeight - 80) && at(innerWidth - 30, innerHeight - 30),
    oeHeaderBottom: hr ? hr.bottom : null,
    role: p.getAttribute("role"), panelLabel: p.getAttribute("aria-label"),
    focusInPanel: p.contains(document.activeElement), focusOn: document.activeElement && (document.activeElement.getAttribute("data-testid") || document.activeElement.tagName),
    close: { tag: x.tagName, type: x.getAttribute("type"), label: x.getAttribute("aria-label"), title: x.getAttribute("title"), tabIndex: x.tabIndex, w: xr.width, h: xr.height, disabled: x.disabled },
    dot: document.querySelector(".de-status-dot").className,
    dotBg: getComputedStyle(document.querySelector(".de-status-dot")).backgroundColor,
    dotLabel: document.querySelector(".de-status-dot").getAttribute("aria-label"),
  };
});
console.log("   expanded:", JSON.stringify(e1));
rec("OPEN_BY_KEYBOARD", e1.focusInPanel, `Enter on the focused launcher opens the panel; focus moves to ${e1.focusOn}`);
rec("EXPANDED_NO_FAB", e1.fabs === 0 && e1.badges === 0 && e1.rootButtons.length === 1, `floating buttons in DOM=${e1.fabs}, badges=${e1.badges}, widget root children=${JSON.stringify(e1.rootButtons)}`);
rec("EXPANDED_POSITION", near(e1.bottom, 24, 1.5) && near(e1.right, 24, 1.5) && e1.top >= 0 && e1.left >= 0 && e1.cornerInPanel, `panel ${e1.w.toFixed(0)}x${e1.h.toFixed(0)}px, right ${e1.right.toFixed(0)}px, bottom ${e1.bottom.toFixed(0)}px (want 24/24), top ${e1.top.toFixed(0)}px; bottom-right corner belongs to the panel=${e1.cornerInPanel}`);
rec("EXPANDED_NO_OVERLAP_OE_HEADER", e1.oeHeaderBottom === null || e1.top >= e1.oeHeaderBottom, `panel top ${e1.top.toFixed(0)}px vs OpenELIS header bottom ${e1.oeHeaderBottom === null ? "n/a" : e1.oeHeaderBottom.toFixed(0)}px`);
rec("HEADER_X_A11Y", e1.close.tag === "BUTTON" && e1.close.type === "button" && e1.close.label === "Close Digital MT" && e1.close.tabIndex === 0 && !e1.close.disabled && e1.close.w >= 24 && e1.close.h >= 24 && e1.role === "dialog" && e1.panelLabel === "Digital MT",
  `header X: <button> aria-label="${e1.close.label}" title="${e1.close.title}" tabIndex=${e1.close.tabIndex} ${e1.close.w}x${e1.close.h}px; panel role=${e1.role} aria-label="${e1.panelLabel}"`);
rec("HEADER_DOT_SAME_SOURCE_ONLINE", /de-status-dot--online/.test(e1.dot), `header dot class=${e1.dot} while the ring was online`);
rec("HEADER_DOT_ONLINE_GREEN", e1.dotBg === GREEN && e1.dotBg === c1.ring && e1.dotLabel === "Online", `connected: header dot ${e1.dotBg} = launcher ring ${c1.ring}; aria-label="${e1.dotLabel}"`);
await page.locator('[data-testid="de-chat-input"]').fill("Show weekly lab volume");
await page.locator('[data-testid="de-chat-send"]').click();
await page.waitForTimeout(5000);
await shot(page, "expanded");

// short viewport: the panel shrinks, still 24px from the bottom, never above the top edge
await page.setViewportSize({ width: VW, height: 600 }); await page.waitForTimeout(400);
const e2 = await page.evaluate(() => { const r = document.querySelector('[data-testid="de-panel"]').getBoundingClientRect(); return { top: r.top, bottom: innerHeight - r.bottom }; });
rec("EXPANDED_SHORT_VIEWPORT", e2.top >= 0 && near(e2.bottom, 24, 1.5), `viewport 600px high: panel top ${e2.top.toFixed(0)}px, bottom gap ${e2.bottom.toFixed(0)}px`);
await page.setViewportSize({ width: VW, height: VH }); await page.waitForTimeout(400);

// ---- 3) close: header X with the keyboard, Esc, Aa menu first ----
await page.locator('[data-testid="de-close-btn"]').focus();
await page.keyboard.press("Enter");
await panel.waitFor({ state: "hidden" });
await launcher.waitFor({ state: "visible" });
const c2 = await probe();
rec("CLOSE_BY_HEADER_X_KEYBOARD", c2 && c2.focused && c2.avatar && c2.avatar.loaded && !!c2.badge, `Enter on the header X closes the panel; avatar launcher is back (badge=${c2.badge ? c2.badge.text : "none"}), focus returned to the launcher=${c2.focused}`);
await launcher.click(); await panel.waitFor({ state: "visible" });
rec("REOPEN_NEW_CHAT", (await panel.locator(".de-msg--user").count()) === 0, "re-opened by click: welcome screen (new chat), no old user bubbles");
await page.locator('[data-testid="de-fontsize-btn"]').click();
await page.locator('[data-testid="de-fontsize-menu"]').waitFor({ state: "visible" });
await page.keyboard.press("Escape"); await page.waitForTimeout(300);
const menuGone = (await page.locator('[data-testid="de-fontsize-menu"]').count()) === 0; const stillOpen = await panel.isVisible();
rec("ESC_CLOSES_MENU_FIRST", menuGone && stillOpen, `Esc with the Aa menu open: menu closed=${menuGone}, panel still open=${stillOpen}`);
await page.locator('[data-testid="de-chat-input"]').focus();
await page.keyboard.press("Escape");
await panel.waitFor({ state: "hidden" });
const c3 = await probe();
rec("ESC_CLOSES_PANEL", c3 && c3.focused, `Esc inside the panel closes it; focus returned to the launcher=${c3 && c3.focused}`);
await launcher.click(); await panel.waitFor({ state: "visible" });
await page.mouse.click(300, 400);   // focus outside the widget
await page.keyboard.press("Escape"); await page.waitForTimeout(300);
rec("ESC_OUTSIDE_IGNORED", await panel.isVisible(), "Esc while the focus is on the page (outside the widget) leaves the panel open");
await page.locator('[data-testid="de-close-btn"]').click(); await panel.waitFor({ state: "hidden" });

// ---- 4) offline: every Digital MT request answers 503 (browser-side route) ----
const offlineRoute = (route) => route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "AGENT_UNAVAILABLE", message: "simulated outage (verify_launcher)" } }) });
await page.route(/\/rest\/digital-employee\//, offlineRoute);
mark("OFFLINE_ROUTE_ON");
const tOff = await waitState("offline", 45000);
await page.waitForTimeout(500);
const o1 = await probe();
console.log("   collapsed/offline:", JSON.stringify(o1));
rec("OFFLINE_DETECTED_WHILE_COLLAPSED", tOff >= 0 && tOff <= 35000, `collapsed and idle: ring turned offline ${tOff}ms after the backend started answering 503 (heartbeat every 30s while connected)`);
rec("OFFLINE_RING", o1.state === "offline" && o1.ring === GREY && /de-launcher-fab--offline/.test(o1.cls) && !/--online/.test(o1.cls), `ring ${o1.ringW} ${o1.ring}`);
rec("OFFLINE_AVATAR_DIMMED", /grayscale\(0\.85\)/.test(o1.avatar.filter) && /brightness\(0\.82\)/.test(o1.avatar.filter), `avatar filter=${o1.avatar.filter}`);
rec("OFFLINE_LABEL", /^Open Digital MT · offline( · \d+\+? unread notifications)?$/.test(o1.label || ""), `aria-label="${o1.label}" (not colour only)`);
rec("OFFLINE_BADGE_KEPT", !!o1.badge && o1.badge.text === c1.badge.text && o1.badge.bg === "rgb(218, 30, 40)", `badge keeps the last known count "${o1.badge ? o1.badge.text : ""}" and stays red`);
await shot(page, "collapsed_offline");
await shot(page, "collapsed_offline_closeup", CORNER);
await launcher.click(); await panel.waitFor({ state: "visible" }); await page.waitForTimeout(500);
const dotOff = await page.evaluate(() => {
  const px = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); const a = m[1].split(/[ ,/]+/).map(Number); return { r: a[0], g: a[1], b: a[2], a: a[3] === undefined ? 1 : a[3] }; };
  const over = (f, b) => ({ r: f.r * f.a + b.r * (1 - f.a), g: f.g * f.a + b.g * (1 - f.a), b: f.b * f.a + b.b * (1 - f.a), a: 1 });
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const cr = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  const d = document.querySelector(".de-status-dot"); const cs = getComputedStyle(d); const r = d.getBoundingClientRect();
  const hdrEl = document.querySelector(".de-panel-header"); const hr = hdrEl.getBoundingClientRect();
  const hdr = over(px(getComputedStyle(hdrEl).backgroundColor), { r: 255, g: 255, b: 255, a: 1 });   // white page behind the glass = worst case
  const rimM = cs.boxShadow.match(/rgba?\([^)]+\)/); const rim = rimM ? over(px(rimM[0]), hdr) : null;
  const bn = document.querySelector('[data-testid="de-offline-banner"]'); const bs = bn ? getComputedStyle(bn) : null;
  return {
    dot: d.className, bg: cs.backgroundColor, shadow: cs.boxShadow, role: d.getAttribute("role"), label: d.getAttribute("aria-label"), title: d.getAttribute("title"), w: r.width, h: r.height,
    dotVsHeader: cr(px(cs.backgroundColor), hdr), rimVsHeader: rim ? cr(rim, hdr) : 0,
    banner: !!bn, bannerBorder: bs ? bs.borderBottomColor : null, bannerBg: bs ? bs.backgroundColor : null, bannerText: bs ? cr(px(bs.color), px(bs.backgroundColor)) : 0,
    hdrRect: { x: hr.left, y: hr.top, w: hr.width, h: hr.height }, dotRect: { x: r.left, y: r.top },
  };
});
console.log("   expanded/offline:", JSON.stringify(dotOff));
rec("HEADER_DOT_SAME_SOURCE_OFFLINE", /de-status-dot--offline/.test(dotOff.dot) && dotOff.banner, `expanded while offline: header dot class=${dotOff.dot}, offline banner=${dotOff.banner}`);
rec("HEADER_DOT_OFFLINE_GREY", dotOff.bg === GREY && !/de-status-dot--online/.test(dotOff.dot), `offline header dot background=${dotOff.bg} (grey ${GREY}; no longer orange rgb(255, 159, 10))`);
rec("HEADER_DOT_COLOUR_EQUALS_OFFLINE_RING", dotOff.bg === o1.ring && o1.ring === GREY, `header offline dot ${dotOff.bg} === launcher offline ring ${o1.ring}`);
rec("HEADER_DOT_OFFLINE_A11Y", dotOff.role === "img" && dotOff.label === "Offline" && dotOff.title === "Offline" && Math.max(dotOff.dotVsHeader, dotOff.rimVsHeader) >= 3,
  `role=${dotOff.role} aria-label="${dotOff.label}" (not colour only); over a white page (worst case): grey vs header ${dotOff.dotVsHeader.toFixed(2)}:1, light rim vs header ${dotOff.rimVsHeader.toFixed(2)}:1 (need >= 3 on one of them)`);
rec("OFFLINE_BANNER_GREY_ACCENT", dotOff.bannerBorder === o1.ring && dotOff.bannerText >= 4.5, `offline banner: accent ${dotOff.bannerBorder} = ring grey, background ${dotOff.bannerBg}, text contrast ${dotOff.bannerText.toFixed(1)}:1`);
await shot(page, "expanded_offline");
// raw clips for the grey dot / grey ring evidence (enlarged 3x below)
const HCLIP = { x: Math.max(0, Math.round(dotOff.hdrRect.x)), y: Math.max(0, Math.round(dotOff.hdrRect.y)), width: Math.min(360, Math.round(dotOff.hdrRect.w)), height: Math.round(Math.min(dotOff.hdrRect.h, 110)) };
const rawHeader = await page.screenshot({ clip: HCLIP });
await page.locator('[data-testid="de-close-btn"]').click(); await panel.waitFor({ state: "hidden" });
await page.mouse.move(300, 300); await page.waitForTimeout(700);   // no hover / appear animation on the launcher
const o2 = await probe();
rec("OFFLINE_RING_AFTER_CLOSE", o2 && o2.state === "offline" && o2.ring === dotOff.bg, `collapsed again while still offline: ring ${o2 && o2.ring} (same grey as the header dot just measured)`);
const rawRing = await page.screenshot({ clip: { x: VW - 180, y: VH - 180, width: 180, height: 180 } });
{
  // 3x enlargements + a side-by-side page; images are embedded as data: URLs (file:// is blocked from a setContent page)
  const g = await ctx.newPage(); const d64 = (b) => `data:image/png;base64,${b.toString("base64")}`;
  const sw = (c, t) => `<span style="display:inline-flex;align-items:center;gap:8px;margin-right:22px"><i style="display:inline-block;width:18px;height:18px;border-radius:50%;background:${c};border:1px solid #fff"></i>${t}</span>`;
  const one = async (name, buf, w, h, caption) => {
    await g.setViewportSize({ width: w * 3 + 48, height: h * 3 + 96 });
    await g.setContent(`<html><body style="margin:0;background:#1c1c1e;color:#f5f5f7;font:15px system-ui,sans-serif"><div style="padding:16px 24px 10px;font-weight:600">${caption}</div><img src="${d64(buf)}" style="width:${w * 3}px;height:${h * 3}px;display:block;margin:0 24px;border-radius:6px"></body></html>`);
    await g.waitForTimeout(300); await g.screenshot({ path: greyFile(name) });
  };
  await one("header_closeup", rawHeader, HCLIP.width, HCLIP.height, `Expanded + offline: header status dot ${dotOff.bg} (3x)`);
  await one("launcher_closeup", rawRing, 180, 180, `Collapsed + offline: launcher ring ${o2 ? o2.ring : ""} (3x)`);
  const W = HCLIP.width * 3 + 180 * 3 + 3 * 24, H = Math.max(HCLIP.height * 3, 540) + 150;
  await g.setViewportSize({ width: W, height: H });
  await g.setContent(`<html><body style="margin:0;background:#1c1c1e;color:#f5f5f7;font:15px system-ui,sans-serif"><div style="display:flex;gap:24px;padding:24px 24px 12px;align-items:flex-start">
<div><div style="margin:0 0 10px;font-weight:600">Expanded + offline: header dot (3x)</div><img src="${d64(rawHeader)}" style="width:${HCLIP.width * 3}px;height:${HCLIP.height * 3}px;display:block;border-radius:6px"></div>
<div><div style="margin:0 0 10px;font-weight:600">Collapsed + offline: launcher ring (3x)</div><img src="${d64(rawRing)}" style="width:540px;height:540px;display:block;border-radius:6px"></div></div>
<div style="padding:0 24px">${sw(dotOff.bg, `header dot, measured ${dotOff.bg}`)}${sw(o2 ? o2.ring : "#000", `launcher ring, measured ${o2 ? o2.ring : ""}`)}${sw(GREEN, "connected (unchanged)")}</div>
<div style="padding:10px 24px;color:#a1a1a6">Same connection state, same grey. box test stack, synthetic data. Offline = Digital MT API answered 503 in the browser (Playwright route).</div></body></html>`);
  await g.waitForTimeout(300); await g.screenshot({ path: greyFile("compare") });
  await g.close();
}

// ---- 5) recovery ----
await page.unroute(/\/rest\/digital-employee\//, offlineRoute);
mark("OFFLINE_ROUTE_OFF");
const tBack = await waitState("online", 45000);
await page.waitForTimeout(600);   // colour / filter transitions (0.2s) must be over before measuring
const r1 = await probe();
rec("ONLINE_AGAIN", tBack >= 0 && tBack <= 15000 && r1.ring === "rgb(52, 199, 89)" && r1.avatar.filter === "none", `back to the green ring ${tBack}ms after the backend answered again (re-checked every 10s while offline); avatar filter=${r1.avatar.filter}`);

// ---- 6) severity outline does not replace the ring (class forced in the page, styles measured) ----
await page.evaluate((sel) => document.querySelector(sel).classList.add("de-launcher-fab--critical"), LSEL);
await page.waitForTimeout(600);
const sev = await page.evaluate((sel) => { const b = document.querySelector(sel); const cs = getComputedStyle(b); return { ring: cs.borderTopColor, shadow: cs.boxShadow }; }, LSEL);
await shot(page, "collapsed_online_critical_closeup", CORNER);
await page.evaluate((sel) => document.querySelector(sel).classList.remove("de-launcher-fab--critical"), LSEL);
rec("SEVERITY_OUTLINE_OUTSIDE_RING", sev.ring === "rgb(52, 199, 89)" && /rgb\(255, 255, 255\) 0px 0px 0px 3px/.test(sev.shadow) && /rgb\(218, 30, 40\) 0px 0px 0px 6px/.test(sev.shadow), `critical: ring stays ${sev.ring}; outline = white 3px gap + red to 6px (${sev.shadow.slice(0, 90)}...)`);

// ---- 7) three-up comparison image ----
const cmp = await ctx.newPage();
await cmp.setViewportSize({ width: 3 * 720 + 4 * 24, height: 450 + 120 });
const u = (n) => `data:image/png;base64,${fs.readFileSync(file(n)).toString("base64")}`;   // file:// is blocked from a setContent page
await cmp.setContent(`<html><body style="margin:0;background:#1c1c1e;color:#f5f5f7;font:15px system-ui,sans-serif"><div style="display:flex;gap:24px;padding:24px">
${[["expanded", "1 Expanded: no floating button, close with the header X"], ["collapsed_online", "2 Collapsed, connected: green ring + unread badge"], ["collapsed_offline", "3 Collapsed, offline: grey ring + dimmed avatar"]].map(([n, t]) => `<div><div style="margin:0 0 10px;font-weight:600">${t}</div><img src="${u(n)}" style="width:720px;height:450px;border-radius:8px;display:block"></div>`).join("")}
</div><div style="padding:0 24px;color:#a1a1a6">box test stack, synthetic data. Offline = Digital MT API answered 503 in the browser (Playwright route).</div></body></html>`);
await cmp.waitForTimeout(500);
await cmp.screenshot({ path: file("compare") });
await cmp.close();

await browser.close();
const bad = results.filter((r) => !r.ok);
if (bad.length) console.log("   net:", JSON.stringify(net.slice(-40)));
fs.writeFileSync(path.join(LOGS, `verify_launcher_${VER}.json`), JSON.stringify({ base: BASE, at: new Date().toISOString(), patchedBadge, net, timings: { onlineMs: tOn, offlineMs: tOff, backOnlineMs: tBack }, collapsedOnline: c1, expanded: e1, collapsedOffline: o1, expandedOffline: dotOff, results }, null, 1));
console.log(`\n${results.length - bad.length}/${results.length} PASS`);
process.exit(bad.length ? 1 : 0);
