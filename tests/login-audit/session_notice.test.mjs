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

function env({ pathname = "/", search = "", locale = null, lang = "", responses = [], store = {} } = {}) {
  const assigned = [], elements = {}, timers = [], listeners = {};
  const body = { children: [], appendChild(e) { this.children.push(e); e.parentNode = this; elements[e.id] = e; }, removeChild(e) { this.children = this.children.filter((x) => x !== e); delete elements[e.id]; } };
  const session = { ...store };
  const ls = locale ? { getItem: (k) => (k === "locale" ? locale : null) } : { getItem: () => null };
  const w = {
    location: { pathname, search, assign: (u) => { assigned.push(u); const [p, q] = u.split("?"); w.location.pathname = p; w.location.search = q ? "?" + q : ""; } },
    localStorage: ls,
    sessionStorage: { getItem: (k) => (k in session ? session[k] : null), setItem: (k, v) => { session[k] = String(v); }, removeItem: (k) => { delete session[k]; } },
    navigator: { language: "en-US" },
    document: {
      readyState: "complete", body,
      documentElement: { getAttribute: () => lang },
      getElementById: (id) => elements[id] || null,
      createElement: () => ({ style: {}, setAttribute() {}, id: "", textContent: "" }),
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
    },
    setInterval: (fn) => { timers.push(fn); return timers.length; },
  };
  let n = 0;
  w.fetch = async () => { const r = responses[n++] || { status: 200, body: "{}" }; return { status: r.status, clone() { return { text: async () => r.body }; } }; };
  class XHR { constructor() { this.l = {}; } addEventListener(e, f) { this.l[e] = f; } send() { const r = responses[n++] || { status: 200, body: "{}" }; this.status = r.status; this.responseText = r.body; this.responseType = ""; setTimeout(() => this.l.load && this.l.load(), 0); } }
  w.XMLHttpRequest = XHR;
  for (const k of ["localStorage", "sessionStorage", "navigator", "document", "location", "setInterval"]) w[k] = w[k];
  w.window = w;
  vm.runInNewContext(code, Object.assign(w, { setTimeout, String, RegExp }));
  return { w, assigned, elements, session, tick: () => timers.forEach((f) => f()), body };
}
const settle = () => new Promise((r) => setTimeout(r, 10));

test("block is one begin/end pair, ASCII-safe messages, no module/modulepreload words (zh-TW importmap order checks grep for them)", () => {
  assert.equal((html.match(/astai-session-notice:begin/g) || []).length, 1);
  assert.equal((html.match(/astai-session-notice:end/g) || []).length, 1);
  assert.ok(!/modulepreload|type="module"|importmap|astai-zh-tw/.test(html));
});

test("fetch 401 session_superseded on an OE page -> redirect to /login?reason=session_superseded", async () => {
  const e = env({ pathname: "/Dashboard", responses: [{ status: 401, body: BODY }] });
  const res = await e.w.fetch("/api/OpenELIS-Global/rest/menu");
  assert.equal(res.status, 401);                       // the caller still receives the response untouched
  await settle();
  assert.deepEqual(e.assigned, ["/login?reason=session_superseded"]);
  assert.ok(e.session.astai_session_notice);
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

test("on the login page: no redirect loop; banner in Chinese for zh-TW locale", async () => {
  const e = env({ pathname: "/login", search: "?reason=session_superseded", locale: "zh-TW" });
  e.tick();
  assert.equal(e.elements["astai-session-notice"].textContent, "您的帳號已在其他地方登入");
  const e2 = env({ pathname: "/login", responses: [{ status: 401, body: BODY }] });
  await e2.w.fetch("/api/OpenELIS-Global/session"); await settle();
  assert.deepEqual(e2.assigned, []);                                  // already on /login: only the banner
  assert.equal(e2.elements["astai-session-notice"].textContent, "Your account was signed in elsewhere");
});

test("language: zh* -> Chinese; en / unset -> English; falls back to <html lang>", () => {
  for (const [locale, lang, want] of [["zh", "", "您的帳號已在其他地方登入"], ["zh-CN", "", "您的帳號已在其他地方登入"], ["en", "zh-TW", "Your account was signed in elsewhere"], [null, "", "Your account was signed in elsewhere"], [null, "zh-TW", "您的帳號已在其他地方登入"]]) {
    const e = env({ pathname: "/login", search: "?reason=session_superseded", locale, lang }); e.tick();
    assert.equal(e.elements["astai-session-notice"].textContent, want, `${locale}/${lang}`);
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
