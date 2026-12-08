// node tests/snippet_b.test.mjs <snippet_b.html> <snippet_a.html>
// 用最小的假瀏覽器環境執行注入的 script，驗證：還原 locale、de_locale 跟隨、切換時 1.2 秒後 reload 一次。
import fs from "node:fs";
import vm from "node:vm";
const [bPath, aPath] = process.argv.slice(2);
const scripts = (f) =>
  [...fs.readFileSync(f, "utf8").matchAll(/<script(?![^>]*importmap)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
const importmap = fs.readFileSync(aPath, "utf8").match(/<script type="importmap">([\s\S]*?)<\/script>/);
let failed = 0;
const t = (name, cond) => {
  if (!cond) {
    failed++;
    console.log("  FAIL(js) " + name);
  } else console.log("  PASS(js) " + name);
};

function makeEnv(initial) {
  const store = { ...initial };
  class Storage {
    getItem(k) {
      return k in store ? store[k] : null;
    }
    setItem(k, v) {
      store[k] = String(v);
    }
  }
  const ls = new Storage();
  const timers = [];
  const reloads = [];
  const win = { localStorage: ls };
  win.window = win;
  const ctx = vm.createContext({
    window: win,
    Storage,
    setTimeout: (fn, ms) => {
      timers.push([fn, ms]);
    },
    location: { reload: () => reloads.push(1) },
    console,
  });
  return { store, ls, timers, reloads, ctx };
}
// 模擬頁面順序：A 腳本 → 既有「強制英文」腳本（用 Storage 原型方法寫入）→ B 腳本
function load(initial) {
  const e = makeEnv(initial);
  for (const s of scripts(aPath)) vm.runInContext(s, e.ctx);
  vm.runInContext('(function(){ try { window.localStorage.setItem("locale", "en"); } catch (x) {} })();', e.ctx);
  for (const s of scripts(bPath)) vm.runInContext(s, e.ctx);
  return e;
}
t(
  "importmap 區塊是合法 JSON（範本以空 imports 代入）",
  !importmap ||
    (() => {
      try {
        JSON.parse(importmap[1].replace("@@IMPORTMAP@@", '{"imports":{}}'));
        return true;
      } catch (x) {
        return false;
      }
    })(),
);
t(
  "snippet 不含會被其他包計數的既有字串",
  !/localStorage\.setItem\("locale"|astai-google-login|astai-hide-login-notice|__DE_DISABLE_SSE__|astai-branding-cleanup/.test(
    fs.readFileSync(bPath, "utf8") + fs.readFileSync(aPath, "utf8"),
  ),
);

let e = load({ locale: "zh-TW" });
t("先前 zh-TW → 還原 zh-TW", e.store.locale === "zh-TW");
t("先前 zh-TW → de_locale=zh-TW", e.store.de_locale === "zh-TW");
t("初始化不觸發 reload", e.timers.length === 0);

e = load({ locale: "zh_tw" });
t("先前 zh_tw（大小寫/底線）→ 正規化為 zh-TW", e.store.locale === "zh-TW");

e = load({ locale: "zh-CN" });
t("先前 zh-CN → 不還原，維持 en", e.store.locale === "en");
t("先前 zh-CN → de_locale=en", e.store.de_locale === "en");

e = load({ locale: "fr" });
t("先前 fr → 還原 fr，de_locale=en", e.store.locale === "fr" && e.store.de_locale === "en");

e = load({});
t("沒有先前值 → en", e.store.locale === "en" && e.store.de_locale === "en");

e = load({ locale: "en" });
e.ls.setItem("locale", "zh-TW");
t("OE 切到 zh-TW → de_locale=zh-TW", e.store.de_locale === "zh-TW");
t("OE 切到 zh-TW → 排 1.2 秒後 reload 一次", e.timers.length === 1 && e.timers[0][1] === 1200);
e.ls.setItem("locale", "zh-TW");
t("同值再寫入 → 不再排 reload", e.timers.length === 1);
e.ls.setItem("other", "x");
t("寫其他 key 不影響", e.store.de_locale === "zh-TW" && e.timers.length === 1);
e.timers[0][0]();
t("timer 觸發 → location.reload 呼叫 1 次", e.reloads.length === 1);

e = load({ locale: "zh-TW" });
e.ls.setItem("locale", "en");
t("OE 切回 en → de_locale=en 並排 reload", e.store.de_locale === "en" && e.timers.length === 1);
process.exit(failed ? 1 : 0);
