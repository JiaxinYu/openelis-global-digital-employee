// 離線驗證 branding-cleanup-pkg/snippet.html 的注入 script/style（不連任何網站；用 Playwright route 提供假頁面）。
//   PLAYWRIGHT_MODULE=<playwright 套件路徑> SASS_MODULE=<sass 套件路徑> node test_branding_snippet.mjs
// 驗證：favicon 改透明（含執行期被改回）、header/登入頁 OpenELIS logo 被換成 astai（含 branding 403 → React onError 鏈）、
//       成功載入的 branding logo 不動、launcher 放大（舊 scss + 注入 / 新 scss 兩種都量）。
import fs from "fs"; import path from "path"; import { fileURLToPath } from "url"; import { createRequire } from "module"; import { execFileSync } from "child_process";
const HERE = path.dirname(fileURLToPath(import.meta.url)); const REPO = path.resolve(HERE, "../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO, "frontend/node_modules/playwright"));
const sass = require(process.env.SASS_MODULE || path.join(REPO, "frontend/node_modules/sass"));
const PKG = path.join(HERE, "branding-cleanup-pkg"); const PUB = process.env.ONLINE_DIR ? path.join(process.env.ONLINE_DIR, "pubdist") : "/workspace/branding-cleanup/pubdist";
const SCSS = "frontend/src/components/digitalEmployee/digitalEmployee.scss";
const compile = (src) => { const t = fs.mkdtempSync("/tmp/astai-scss-"); const f = path.join(t, "x.scss"); fs.writeFileSync(f, src); const css = sass.compile(f, { loadPaths: [path.join(REPO, "frontend/src"), path.join(REPO, "frontend/node_modules")], quietDeps: true, silenceDeprecations: ["import", "legacy-js-api", "global-builtin", "mixed-decls"] }).css; fs.rmSync(t, { recursive: true }); return css; };
const oldCss = compile(execFileSync("git", ["-C", REPO, "show", `HEAD:${SCSS}`]).toString());
const newCss = compile(fs.readFileSync(path.join(REPO, SCSS), "utf8"));
const snippet = fs.readFileSync(path.join(PKG, "snippet.html"), "utf8");
const png = (p) => fs.readFileSync(p);
const FILES = { "/images/astai-favicon-blank-v1.png": path.join(PKG, "files/images/astai-favicon-blank-v1.png"), "/images/astai-apple-touch-blank-v1.png": path.join(PKG, "files/images/astai-apple-touch-blank-v1.png"),
  "/images/astai-header-logo-v1.png": path.join(PKG, "files/images/astai-header-logo-v1.png"), "/images/astai-login-logo-v1.png": path.join(PKG, "files/images/astai-login-logo-v1.png"),
  "/images/openelis_logo.png": path.join(PUB, "images/openelis_logo.png"), "/images/openelis_logo_full.png": path.join(PUB, "images/openelis_logo_full.png"), "/images/favicon-16x16.png": path.join(PUB, "images/favicon-16x16.png") };
const widget = `<div class="de-widget-root"><section class="de-panel" data-testid="de-panel" style="display:none"></section>
  <button class="de-launcher-fab" data-testid="de-launcher-btn"><span class="de-avatar"></span><span class="de-unread-badge">3</span></button></div>`;
const page_ = (css, inject) => `<!doctype html><html><head><link rel="icon" href="${inject ? "/images/astai-favicon-blank-v1.png" : "/images/favicon-16x16.png"}"><link rel="apple-touch-icon" href="/images/favicon-16x16.png">
  <style>*{box-sizing:border-box}body{margin:0;line-height:1}button{font:inherit;padding:0}${css}</style>${inject ? snippet : ""}</head><body><header id="mainHeader"><span id="header-logo"><picture><img class="logo" alt="logo" src="/api/rest/site-branding/logo/header?v=2"></picture></span></header>
  <div class="login" id="loginbox"></div>
  <div id="ok"><img class="logo" alt="logo" src="/api/rest/site-branding/logo/header?v=1" id="okimg"></div>${widget}
  <script>/* 像 React 一樣用 JS 建立登入頁 logo（先 setAttribute 再插入 DOM） */{const i=document.createElement("img");i.setAttribute("alt","fullsize logo");i.setAttribute("src","images/openelis_logo_full.png");i.width=300;i.height=56;document.getElementById("loginbox").appendChild(i);}
  document.querySelector("#header-logo img").onerror=function(e){e.target.onerror=null;e.target.src="/images/openelis_logo.png"}</script></body></html>`;
const results = []; const rec = (id, ok, note) => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${note}`); };
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
async function run(name, css, inject) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const oeReq = [];
  await page.route("http://h.test/**", (route) => {
    const u = new URL(route.request().url()); const p = u.pathname;
    if (p === "/") return route.fulfill({ contentType: "text/html", body: page_(css, inject) });
    if (p.endsWith("logo/header")) return u.searchParams.get("v") === "1" ? route.fulfill({ contentType: "image/png", body: png(FILES["/images/astai-header-logo-v1.png"]) }) : route.fulfill({ status: 403, contentType: "application/json", body: '{"error":"forbidden"}' });
    if (FILES[p]) { if (/openelis_logo/.test(p)) oeReq.push(p); return route.fulfill({ contentType: "image/png", body: png(FILES[p]) }); }
    return route.fulfill({ status: 404, body: "" });
  });
  await page.goto("http://h.test/"); await page.waitForTimeout(1500);
  return { page, oeReq };
}
// A) 注入版（舊 scss = 線上現況）
{
  const { page, oeReq } = await run("inject", oldCss, true);
  const s = await page.evaluate(() => ({ hdr: document.querySelector("#header-logo img").getAttribute("src"), hw: document.querySelector("#header-logo img").naturalWidth,
    login: document.querySelector('img[alt="fullsize logo"]').getAttribute("src"), lw: document.querySelector('img[alt="fullsize logo"]').naturalWidth, ok: document.getElementById("okimg").getAttribute("src") }));
  rec("INJECT_HEADER_403_CHAIN", s.hdr === "/images/astai-header-logo-v1.png" && s.hw > 0, `branding v=2 被 403 → React onError 設成 OpenELIS → 最終 ${s.hdr}（naturalWidth=${s.hw}）`);
  rec("INJECT_LOGIN_LOGO", s.login === "/images/astai-login-logo-v1.png" && s.lw > 0, `登入頁中央 logo → ${s.login}`);
  rec("INJECT_BRANDING_OK_UNTOUCHED", /site-branding\/logo\/header\?v=1$/.test(s.ok), `成功載入的 branding logo 不動：${s.ok}`);
  // 動態新增的節點 / 屬性被改回
  await page.evaluate(() => { const i = document.createElement("img"); i.className = "logo"; i.alt = "logo"; i.src = "/images/openelis_logo.png"; document.getElementById("header-logo").appendChild(i); document.querySelector('img[alt="fullsize logo"]').src = "images/openelis_logo_full.png"; });
  await page.waitForTimeout(500);
  const d = await page.evaluate(() => ({ n: [...document.querySelectorAll("#header-logo img")].map((i) => i.getAttribute("src")), l: document.querySelector('img[alt="fullsize logo"]').getAttribute("src") }));
  rec("INJECT_DYNAMIC", d.n.every((x) => x === "/images/astai-header-logo-v1.png") && d.l === "/images/astai-login-logo-v1.png", `動態新增/改回 OpenELIS 圖也被換：${d.n.join(",")} | ${d.l}`);
  // favicon
  await page.evaluate(() => { document.querySelectorAll('link[rel*="icon"]').forEach((l) => l.remove()); const a = document.createElement("link"); a.rel = "icon"; a.href = "../images/favicon-16x16.png"; document.head.appendChild(a); const b = document.createElement("link"); b.rel = "apple-touch-icon"; b.href = "/images/favicon-16x16.png"; document.head.appendChild(b); const c = document.createElement("link"); c.rel = "icon"; c.href = "/images/branding/custom.png"; document.head.appendChild(c); });
  await page.waitForTimeout(300);
  const f = await page.evaluate(() => [...document.querySelectorAll('link[rel*="icon"]')].map((l) => l.rel + "=" + l.getAttribute("href")));
  rec("INJECT_FAVICON", f[0] === "icon=/images/astai-favicon-blank-v1.png" && f[1] === "apple-touch-icon=/images/astai-apple-touch-blank-v1.png" && f[2] === "icon=/images/branding/custom.png", `執行期重設後：${f.join(" ; ")}（自訂 favicon 不動）`);
  const m = await page.evaluate(() => { const b = document.querySelector('[data-testid="de-launcher-btn"]'); document.querySelector('[data-testid="de-panel"]').style.display = "flex"; const p = document.querySelector('[data-testid="de-panel"]').getBoundingClientRect(); const r = b.getBoundingClientRect(); const g = b.querySelector(".de-unread-badge").getBoundingClientRect();
    return { w: r.width, h: r.height, right: innerWidth - r.right, bottom: innerHeight - r.bottom, gap: r.top - p.bottom, bw: g.width, bh: g.height, br: g.right - r.right, bt: g.top - r.top }; });
  rec("INJECT_LAUNCHER", m.w === 112 && m.h === 112 && m.right === 24 && m.bottom === 24 && m.gap === 12 && m.bw >= 28 && m.br === 8 && m.bt === -8, `舊 scss + 注入：${JSON.stringify(m)}`);
  // 原型層攔截：各種寫入方式都不應對 openelis_logo 發出請求
  await page.evaluate(() => { const mk = (set) => { const i = document.createElement("img"); i.className = "logo"; set(i); document.body.appendChild(i); return i; };
    window.__probe = [mk((i) => { i.src = "/images/openelis_logo.png"; }), mk((i) => i.setAttribute("src", "images/openelis_logo.png?v=3")), mk((i) => i.setAttribute("SRC", "https://h.test/images/openelis_logo.png")), mk((i) => { i.src = "images/openelis_logo_full.png"; }), (() => { const i = new Image(); i.src = "/images/openelis_logo.png"; return i; })()]; });
  await page.waitForTimeout(800);
  const pr = await page.evaluate(() => window.__probe.map((i) => i.getAttribute("src")));
  rec("INJECT_PROTO_INTERCEPT", pr.join("|") === ["/images/astai-header-logo-v1.png", "/images/astai-header-logo-v1.png", "/images/astai-header-logo-v1.png", "/images/astai-login-logo-v1.png", "/images/astai-header-logo-v1.png"].join("|"), `img.src / setAttribute(含大小寫、絕對網址、query)/new Image → ${pr.join(" , ")}`);
  await page.evaluate(() => { const o = document.createElement("img"); o.setAttribute("src", "/images/other.png"); window.__other = o.getAttribute("src"); });
  rec("INJECT_OTHER_IMG_UNTOUCHED", (await page.evaluate(() => window.__other)) === "/images/other.png", "非 openelis_logo 的 img src 不被改寫");
  rec("INJECT_ZERO_OE_REQUESTS", oeReq.length === 0, `（注入版，含 403→onError 鏈與探針）對 openelis_logo 的請求 ${oeReq.length} 次（需 0）`);
}
// B) 對照：未注入 + 舊 scss 應是 56（證明測試有鑑別力）
{ const { page } = await run("base", oldCss, false); const w = await page.evaluate(() => document.querySelector('[data-testid="de-launcher-btn"]').getBoundingClientRect().width);
  const hdr = await page.evaluate(() => document.querySelector("#header-logo img").getAttribute("src"));
  rec("BASELINE_DISCRIMINATES", w === 56 && hdr === "/images/openelis_logo.png", `未注入：launcher=${w}px、header logo=${hdr}（確認問題可重現）`); }
// C) 新 scss（之後重新 build 的樣子）
{ const { page } = await run("newscss", newCss, false);
  const m = await page.evaluate(() => { const b = document.querySelector('[data-testid="de-launcher-btn"]'); document.querySelector('[data-testid="de-panel"]').style.display = "flex"; const p = document.querySelector('[data-testid="de-panel"]').getBoundingClientRect(); const r = b.getBoundingClientRect(); const g = b.querySelector(".de-unread-badge").getBoundingClientRect(); return { w: r.width, gap: r.top - p.bottom, bw: g.width, br: g.right - r.right, bt: g.top - r.top }; });
  // the real widget never renders launcher and panel together any more (panel sits 24px from the bottom); only size and badge offsets are measured here
  rec("NEW_SCSS_LAUNCHER", m.w === 112 && m.bw >= 28 && m.br === 7 && m.bt === -7, `新 scss 單獨：${JSON.stringify(m)}`);
  await page.setViewportSize({ width: 1440, height: 600 }); const p2 = await page.evaluate(() => { const p = document.querySelector('[data-testid="de-panel"]').getBoundingClientRect(); return { top: p.top, bottom: p.bottom }; });
  rec("NEW_SCSS_SHORT_VIEWPORT", p2.top >= 0 && p2.bottom <= 600 - 24 + 0.5, `視窗高 600：面板 ${p2.top}–${p2.bottom}`); }
await browser.close();
console.log(results.every(Boolean) ? `全部通過（${results.length}）` : "有失敗項目"); process.exit(results.every(Boolean) ? 0 : 1);
