// node --test tests/login-audit/session_notice.test.mjs   (no dependencies: the inline script is run in a vm sandbox with hand-made window/document/fetch/XHR fakes)
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const html = fs.readFileSync(path.join(here, "../../deploy/login-audit-package/payload/frontend/session-notice.block.html"), "utf8");
const code = html.match(/<script>([\s\S]*)<\/script>/)[1];
const BODY = JSON.stringify({ error: "unauthorized", reason: "session_superseded", message: "您的帳號已在其他地方登入 / Your account was signed in elsewhere" });

function env({ pathname = "/", search = "", locale = null, lang = "", responses = [], store = {}, supResp = { superseded: false } } = {}) {
  const assigned = [], replaced = [], fetches = [], elements = {}, timers = [], listeners = {};
  function mkEl(tag = "div") {
    const el = {
      tagName: tag.toUpperCase(), style: {}, id: "", type: "", disabled: false, textContent: "", offsetHeight: 64,
      children: [], listeners: {},
      setAttribute() {},
      addEventListener(ev, fn) { this.listeners[ev] = fn; },
      click() { if (this.listeners.click) this.listeners.click(); },
      appendChild(c) { this.children.push(c); c.parentNode = this; if (c.id) elements[c.id] = c; },
      removeChild(c) {
        this.children = this.children.filter((x) => x !== c);
        if (c.id) delete elements[c.id];
        for (const ch of (c.children || [])) if (ch.id) delete elements[ch.id];
      },
      get firstChild() { return this.children[0] || null; },
    };
    return el;
  }
  const body = mkEl("body");
  const session = { ...store };
  const ls = locale ? { getItem: (k) => (k === "locale" ? locale : null) } : { getItem: () => null };
  const w = {
    location: {
      pathname, search,
      assign: (u) => { assigned.push(u); const [p, q] = u.split("?"); w.location.pathname = p; w.location.search = q ? "?" + q : ""; },
      replace: (u) => { replaced.push(u); const [p, q] = u.split("?"); w.location.pathname = p; w.location.search = q ? "?" + q : ""; },
    },
    localStorage: ls,
    sessionStorage: { getItem: (k) => (k in session ? session[k] : null), setItem: (k, v) => { session[k] = String(v); }, removeItem: (k) => { delete session[k]; } },
    navigator: { language: "en-US" },
    document: {
      readyState: "complete", body,
      documentElement: { getAttribute: () => lang },
      getElementById: (id) => elements[id] || null,
      createElement: (tag) => mkEl(tag),
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
    },
    setInterval: (fn) => { timers.push(fn); return timers.length; },
  };
  let n = 0;
  w.fetch = async (url, opts = {}) => {
    fetches.push({ url: String(url || ""), opts });
    if (String(url).includes("/gw-session/superseded")) {
      const payload = typeof supResp === "function" ? await supResp() : supResp;
      return { ok: true, status: 200, json: async () => payload, clone() { return { text: async () => JSON.stringify(payload) }; } };
    }
    if (String(url).includes("/gw-session/relogin")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, cleared: true }), clone() { return { text: async () => '{"ok":true,"cleared":true}' }; } };
    }
    const r = responses[n++] || { status: 200, body: "{}" };
    return { ok: r.status >= 200 && r.status < 300, status: r.status, clone() { return { text: async () => r.body }; } };
  };
  class XHR { constructor() { this.l = {}; } addEventListener(e, f) { this.l[e] = f; } send() { const r = responses[n++] || { status: 200, body: "{}" }; this.status = r.status; this.responseText = r.body; this.responseType = ""; setTimeout(() => this.l.load && this.l.load(), 0); } }
  w.XMLHttpRequest = XHR;
  w.window = w;
  vm.runInNewContext(code, Object.assign(w, { setTimeout, String, RegExp, Date, Intl, JSON, Promise }));
  return { w, assigned, replaced, fetches, elements, session, tick: () => timers.forEach((f) => f()), body };
}
const settle = (ms = 20) => new Promise((r) => setTimeout(r, ms));

test("block is one begin/end pair, ASCII-safe markers, no module/modulepreload words (zh-TW importmap order checks grep for them)", () => {
  assert.equal((html.match(/astai-session-notice:begin/g) || []).length, 1);
  assert.equal((html.match(/astai-session-notice:end/g) || []).length, 1);
  assert.ok(!/modulepreload|type="module"|importmap|astai-zh-tw/.test(html));
});

test("fetch 401 session_superseded on an OE page -> fetches info then redirects to /login?reason=session_superseded", async () => {
  const e = env({ pathname: "/Dashboard", responses: [{ status: 401, body: BODY }], supResp: { superseded: true, at: 1797553151, ip: "203.0.113.9" } });
  const res = await e.w.fetch("/api/OpenELIS-Global/rest/menu");
  assert.equal(res.status, 401);                       // the caller still receives the response untouched
  await settle();
  assert.deepEqual(e.assigned, ["/login?reason=session_superseded"]);
  assert.ok(e.session.astai_session_notice);
  assert.deepEqual(JSON.parse(e.session.astai_session_notice_info), { at: 1797553151, ip: "203.0.113.9" });
});

test("the digital-employee widget request (same fetch) triggers the same redirect; several 401s redirect once", async () => {
  const e = env({ pathname: "/Dashboard", responses: [{ status: 401, body: BODY }, { status: 401, body: BODY }, { status: 401, body: BODY }] });
  await Promise.all([1, 2, 3].map(() => e.w.fetch("/api/OpenELIS-Global/rest/digital-employee/context")));
  await settle();
  assert.equal(e.assigned.length, 1);
});

test("XMLHttpRequest 401 session_superseded redirects too", async () => {
  const e = env({ pathname: "/Dashboard", responses: [{ status: 401, body: BODY }] });
  const x = new e.w.XMLHttpRequest(); x.send();
  await settle();
  assert.deepEqual(e.assigned, ["/login?reason=session_superseded"]);
});

test("other 401 (idle timeout), 403 and 200 are ignored", async () => {
  const e = env({ pathname: "/Dashboard", responses: [{ status: 401, body: '{"reason":"session_idle_timeout"}' }, { status: 403, body: BODY }, { status: 200, body: BODY }] });
  for (let i = 0; i < 3; i++) await e.w.fetch("/x");
  await settle();
  assert.deepEqual(e.assigned, []);
});

test("on the login page: no redirect loop; banner shows message, time + IP, and sign-in-again button", async () => {
  const e = env({ pathname: "/login", search: "?reason=session_superseded", locale: "zh-TW", supResp: { superseded: true, at: 1797553151, ip: "203.0.113.9" } });
  e.tick();
  await settle();
  assert.equal(e.elements["astai-session-notice-msg"].textContent, "您的帳號已在其他地方登入");
  assert.match(e.elements["astai-session-notice-detail"].textContent, /登入時間：.*\(UTC\+8\).*來源 IP：203\.0\.113\.9/);
  assert.equal(e.elements["astai-session-notice-btn"].textContent, "重新登入");

  const e2 = env({ pathname: "/login", responses: [{ status: 401, body: BODY }] });
  await e2.w.fetch("/api/OpenELIS-Global/session"); await settle();
  assert.deepEqual(e2.assigned, []);                                  // already on /login: only the banner
  assert.equal(e2.elements["astai-session-notice-msg"].textContent, "Your account was signed in elsewhere");
  assert.equal(e2.elements["astai-session-notice-btn"].textContent, "Sign in again");
});

test("clicking relogin button calls POST /gw-session/relogin with X-Astai-Relogin: 1, clears sessionStorage, and replaces /login", async () => {
  const e = env({ pathname: "/login", search: "?reason=session_superseded", locale: "zh-TW", store: { astai_session_notice: "1" }, supResp: { superseded: true, at: 1797553151, ip: "203.0.113.9" } });
  e.tick();
  await settle();
  e.elements["astai-session-notice-btn"].click();
  await settle();
  const reloginCall = e.fetches.find((f) => f.url.includes("/gw-session/relogin"));
  assert.ok(reloginCall);
  assert.equal(reloginCall.opts.method, "POST");
  assert.equal(reloginCall.opts.headers["X-Astai-Relogin"], "1");
  assert.deepEqual(e.replaced, ["/login"]);
  assert.equal(e.session.astai_session_notice, undefined);
  assert.equal(e.session.astai_session_notice_info, undefined);
});

test("repeated ticks while /superseded is pending or returns false never loop or refetch", async () => {
  let supCalls = 0;
  const e = env({
    pathname: "/login", search: "?reason=session_superseded", locale: "zh-TW",
    supResp: async () => { supCalls++; await settle(30); return { superseded: false }; },
  });
  for (let i = 0; i < 10; i++) e.tick();
  await settle(60);
  for (let i = 0; i < 10; i++) e.tick();
  await settle(20);
  assert.equal(supCalls, 1);
  assert.equal(e.elements["astai-session-notice-detail"].style.display, "none");
});

test("language: zh* -> Chinese; en / unset -> English; falls back to <html lang>", () => {
  for (const [locale, lang, want] of [["zh", "", "您的帳號已在其他地方登入"], ["zh-CN", "", "您的帳號已在其他地方登入"], ["en", "zh-TW", "Your account was signed in elsewhere"], [null, "", "Your account was signed in elsewhere"], [null, "zh-TW", "您的帳號已在其他地方登入"]]) {
    const e = env({ pathname: "/login", search: "?reason=session_superseded", locale, lang }); e.tick();
    assert.equal(e.elements["astai-session-notice-msg"].textContent, want, `${locale}/${lang}`);
  }
});

test("banner appears after an SPA route change to /login (flag in sessionStorage) and disappears once the user is logged in", () => {
  const e = env({ pathname: "/Dashboard", store: { astai_session_notice: "1" } });
  e.tick(); assert.equal(Object.keys(e.elements).length, 0);
  e.w.location.pathname = "/login"; e.tick(); assert.ok(e.elements["astai-session-notice"]);
  e.w.location.pathname = "/Dashboard"; e.tick();
  assert.equal(Object.keys(e.elements).length, 0); assert.equal(e.session.astai_session_notice, undefined);
  e.w.location.pathname = "/login"; e.tick(); assert.equal(Object.keys(e.elements).length, 0);   // not shown again after a normal login
});

test("normal login page (no flag) shows nothing", () => {
  const e = env({ pathname: "/login" }); e.tick(); assert.equal(Object.keys(e.elements).length, 0);
});
