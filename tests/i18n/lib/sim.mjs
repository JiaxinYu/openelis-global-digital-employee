// sim 模式與逾時工具（pass1／pass3 共用）。
// sim：對公開網址，但以 page.route 攔截 index.html，換成「實際執行部署包 apply_zh_tw.sh（假 docker、暫存目錄）」產生的版本；
//      新 chunk 由本機提供；/rest/supportedlocales/active 回應補上 zh-TW。不改動線上任何東西。
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { ROOT, isCountedRequest } from "./common.mjs";

export async function buildSim(BASE) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zhtw-sim-"));
  const dep = path.join(ROOT, "deploy/zh-tw-locale");
  let r = spawnSync("/bin/bash", [path.join(dep, "make-package.sh")], { env: { ...process.env, PKG_VERSION: "sim", OUT_DIR: path.join(tmp, "out") }, encoding: "utf8" });
  if (r.status !== 0) throw new Error("make-package 失敗：" + r.stderr);
  spawnSync("tar", ["xzf", path.join(tmp, "out/astai-zh-tw-locale-sim.tar.gz"), "-C", tmp]);
  const pkg = path.join(tmp, "zh-tw-locale-pkg");
  const home = path.join(tmp, "home/astai-trial");
  fs.mkdirSync(path.join(home, "fe-dist/assets"), { recursive: true });
  const html = await (await fetch(BASE + "/", { signal: AbortSignal.timeout(20000) })).text();
  fs.writeFileSync(path.join(home, "fe-dist/index.html"), html);
  for (const m of html.matchAll(/(?:src|href)="(\/[^"?]+)/g)) {   // 只為了通過 apply 的「引用檔存在」檢查
    const p = path.join(home, "fe-dist", m[1]);
    fs.mkdirSync(path.dirname(p), { recursive: true });
    if (!fs.existsSync(p)) fs.writeFileSync(p, "");
  }
  const fake = path.join(dep, "tests/fake_docker.sh");
  const state = path.join(tmp, "state"); fs.mkdirSync(state);
  r = spawnSync("/bin/bash", [path.join(pkg, "apply_zh_tw.sh")], { env: { ...process.env, HOME: path.join(tmp, "home"), ASTAI_ROOT: home, DOCKER: fake, FAKE_LOG: path.join(tmp, "fake.log"), FAKE_STATE: state, LOCK_MAX_WAIT_SEC: "5", LOCK_RETRY_SEC: "1" }, encoding: "utf8" });
  if (r.status !== 0) throw new Error("sim apply 失敗：" + r.stdout.slice(-400) + r.stderr.slice(-400));
  const chunk = fs.readdirSync(path.join(pkg, "files/assets")).find((f) => /^messages-zh_TW-.*\.js$/.test(f));
  return { html: fs.readFileSync(path.join(home, "fe-dist/index.html"), "utf8"), chunk, chunkBody: fs.readFileSync(path.join(pkg, "files/assets", chunk), "utf8") };
}

/** 建立 context：限速＋（sim 時）攔截。所有 route 內的網路動作都有逾時，失敗就 continue，不會卡住。 */
export async function newContext(browser, { BASE, sim, limiter, locale = "en-US", timeout = 15000 }) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, locale });
  ctx.setDefaultTimeout(timeout);
  ctx.setDefaultNavigationTimeout(timeout);
  await ctx.route("**/*", async (route) => {
    const req = route.request();
    const url = req.url();
    try {
      if (url.startsWith(BASE) && isCountedRequest(url, req.resourceType())) await limiter.take();
      if (sim && url.startsWith(BASE)) {
        const u = new URL(url);
        if (u.pathname === "/assets/" + sim.chunk) return await route.fulfill({ status: 200, contentType: "text/javascript; charset=utf-8", body: sim.chunkBody });
        // 只換「文件請求且回 HTML」的 SPA 路由；不可對 XHR／fetch 換掉（否則 REST 會拿到 HTML）
        if (req.resourceType() === "document" && !/\.[a-z0-9]+$/i.test(u.pathname) && !u.pathname.startsWith("/api/")) {
          const resp = await route.fetch({ timeout });
          const ct = resp.headers()["content-type"] || "";
          if (ct.includes("text/html") && resp.status() === 200) return await route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: sim.html });
          return await route.fulfill({ response: resp });
        }
        if (u.pathname.endsWith("/rest/supportedlocales/active")) {
          const resp = await route.fetch({ timeout: 45000 });   // 線上站偶爾很慢；逾時就不會注入 zh-TW，pass1 會重試
          let body = await resp.text();
          try {
            const j = JSON.parse(body);
            const arr = Array.isArray(j) ? j : null;
            if (arr && !arr.some((x) => /zh/i.test(x.localeCode || x.locale_code || x.code || ""))) {
              arr.push({ ...arr[0], id: 999, localeCode: "zh-TW", code: "zh-TW", displayName: "Taiwan（繁體中文）", isActive: true, isFallback: false, sortOrder: 3 });
              body = JSON.stringify(arr);
            }
          } catch { /* 原樣 */ }
          return await route.fulfill({ response: resp, body });
        }
      }
      return await route.continue();
    } catch (e) {
      // 逾時／頁面已關閉：盡力放行，絕不讓 handler 卡住
      await route.continue().catch(() => {});
    }
  });
  return ctx;
}

/** 預算：fn 在 ms 內沒完成就 reject（fn 本身可能仍在背景跑，呼叫端應關頁重開）。 */
export async function budget(ms, label, fn) {
  let t;
  try {
    return await Promise.race([fn(), new Promise((_, rej) => { t = setTimeout(() => rej(new Error(`BUDGET ${ms}ms exceeded: ${label}`)), ms); })]);
  } finally { clearTimeout(t); }
}
export const isTimeoutErr = (e) => /BUDGET|Timeout|timed out|has been closed|net::ERR/i.test(String(e));
