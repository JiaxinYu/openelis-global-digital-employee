// 離線測試：digital-mt-rename-pkg/snippet.html 的執行期改名 script（真實 Chromium，不連任何網路）。
// 從「真實的 widget chunk」抽出所有 digitalEmployee.* i18n 字串（含 en / zh-TW 全部），放進 .de-widget-root 內的
// 文字節點、aria-label / title / placeholder / alt，再驗證注入 script 處理後 widget 內不再出現「數位員工」「Digital Employee」。
//   CHUNK_FILES=<chunk1.js>,<chunk2.js>  [PLAYWRIGHT_MODULE=<playwright 套件路徑>]  node verify/test_digital_mt_rename_snippet.mjs
// 三種注入時機都測：① 頁面載入時 DOM 已存在 ② widget 之後才由 JS 動態加入 ③ 加入後文字／屬性再被改寫（React 重新渲染）。
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { createRequire } from "module";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../../..");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(REPO, "frontend/node_modules/playwright"));
const files = (process.env.CHUNK_FILES || "").split(",").filter(Boolean);
if (!files.length) { console.error("缺少 CHUNK_FILES"); process.exit(2); }
const snippet = fs.readFileSync(path.join(REPO, "deploy/trial-macmini/digital-mt-rename-pkg/snippet.html"), "utf8");
const OLD = /Digital Employee|數位員工/;
let fails = 0;
const rec = (ok, msg) => { if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${msg}`); };

function extract(file) {
  const src = fs.readFileSync(file, "utf8");
  const out = [];
  for (const m of src.matchAll(/"(digitalEmployee\.[A-Za-z0-9_.]+)":(`(?:[^`\\]|\\.)*`|"(?:[^"\\]|\\.)*")/g)) {
    const raw = m[2]; out.push([m[1], raw.slice(1, -1).replace(/\\n/g, "\n").replace(/\\`/g, "`").replace(/\\"/g, '"')]);
  }
  // 非 i18n 表的硬編碼訊息（digitalEmployeeClient 離線錯誤）
  for (const m of src.matchAll(/(?:message|localizedMessage):`([^`]*(?:Digital Employee|數位員工)[^`]*)`/g)) out.push(["client." + out.length, m[1]]);
  return out;
}

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
for (const file of files) {
  const pairs = extract(file);
  const oldPairs = pairs.filter(([, v]) => OLD.test(v));
  console.log(`\n== ${path.basename(file)}：抽出 ${pairs.length} 個字串，含舊名稱 ${oldPairs.length} 個`);
  console.log(oldPairs.map(([k, v]) => `   ${k} = ${v}`).join("\n"));
  rec(oldPairs.length >= 8, "chunk 內確實含舊名稱字串（測試前提成立）");

  const page = await browser.newPage();
  const html = (body) => `<!doctype html><html><head><meta charset="utf-8"><title>OpenELIS</title>${snippet}</head><body><div id="app"><h1 id="outside" title="數位員工">數位員工 / Digital Employee（widget 外）</h1>${body}</div></body></html>`;
  // 在瀏覽器內用 DOM API 以 pairs 建 widget（與真實 widget 結構相同：root > panel > header / launcher / msg / notification）
  const BUILD = (pairs) => {
    const root = document.createElement("div"); root.className = "de-widget-root"; root.setAttribute("data-de-widget", "true");
    const panel = document.createElement("section"); panel.className = "de-panel"; panel.setAttribute("aria-label", pairs[0][1]); root.appendChild(panel);
    for (const [k, v] of pairs) {
      const d = document.createElement("div"); d.className = "de-row"; d.dataset.k = k;
      const s = document.createElement("span"); s.className = "de-header-title"; s.textContent = v; d.appendChild(s);
      const b = document.createElement("button"); b.setAttribute("aria-label", v); b.setAttribute("title", v); b.textContent = "x"; d.appendChild(b);
      const i = document.createElement("input"); i.setAttribute("placeholder", v); d.appendChild(i);
      const im = document.createElement("img"); im.setAttribute("alt", v); d.appendChild(im);
      const n = document.createElement("div"); n.className = "cds--inline-notification__subtitle"; n.textContent = v; d.appendChild(n);
      panel.appendChild(d);
    }
    // 不可被改的：輸入框 value、textarea、使用者訊息泡泡
    const inp = document.createElement("input"); inp.id = "typed"; inp.value = "數位員工 Digital Employee"; panel.appendChild(inp);
    const ta = document.createElement("textarea"); ta.id = "ta"; ta.value = "數位員工"; ta.textContent = "數位員工"; panel.appendChild(ta);
    const um = document.createElement("div"); um.className = "de-msg de-msg--user"; um.innerHTML = '<div class="de-msg-bubble"><div class="de-msg-user-text" id="um">我問：數位員工 / Digital Employee Assistant？</div></div>'; panel.appendChild(um);
    return root;
  };
  const CHECK = () => {
    const root = document.querySelector(".de-widget-root");
    const bad = [];
    const w = document.createTreeWalker(root, 4); let n;
    while ((n = w.nextNode())) { if (n.parentElement.closest(".de-msg--user,textarea")) continue; if (/Digital Employee|數位員工/.test(n.nodeValue)) bad.push("text:" + n.nodeValue.slice(0, 50)); }
    root.querySelectorAll("[aria-label],[title],[placeholder],[alt]").forEach((e) => { for (const a of ["aria-label", "title", "placeholder", "alt"]) { const v = e.getAttribute(a); if (v && /Digital Employee|數位員工/.test(v)) bad.push(a + ":" + v.slice(0, 50)); } });
    const allText = root.textContent.replace(document.getElementById("um").textContent, "");
    return {
      bad, assistantLeak: /Digital MT Assistant/.test(allText) || /Digital MT Assistant/.test([...root.querySelectorAll("[aria-label]")].map((e) => e.getAttribute("aria-label")).join("|")),
      typed: document.getElementById("typed").value, ta: document.getElementById("ta").value, um: document.getElementById("um").textContent,
      outsideText: document.getElementById("outside").textContent, outsideTitle: document.getElementById("outside").getAttribute("title"),
      title: document.querySelector(".de-panel").getAttribute("aria-label"),
      sample: [...root.querySelectorAll(".de-row")].map((r) => r.querySelector(".de-header-title").textContent).filter((t) => /Digital MT|數位醫檢師/.test(t)).slice(0, 4),
    };
  };
  const expectAll = (tag, r) => {
    rec(r.bad.length === 0, `${tag}：widget 內無舊名稱${r.bad.length ? " → " + r.bad.slice(0, 5).join(" | ") : ""}`);
    rec(!r.assistantLeak, `${tag}：沒有出現 "Digital MT Assistant"`);
    rec(r.typed === "數位員工 Digital Employee" && r.ta === "數位員工", `${tag}：輸入框／textarea value 未被改`);
    rec(r.um === "我問：數位員工 / Digital Employee Assistant？", `${tag}：使用者訊息泡泡未被改`);
    rec(r.outsideText.includes("數位員工 / Digital Employee") && r.outsideTitle === "數位員工", `${tag}：widget 外內容未被改`);
  };

  // ① DOM 已存在（script 在 head，widget 在 body；observer 之後才看到 root）
  await page.setContent(html(""));
  await page.evaluate(([b, pairs]) => { document.getElementById("app").appendChild(new Function("pairs", "return (" + b + ")(pairs)")(pairs)); }, [BUILD.toString(), pairs]);
  await page.waitForTimeout(300);
  let r = await page.evaluate(CHECK); expectAll("① widget 動態掛載", r);
  console.log("   樣本：", JSON.stringify(r.sample));
  rec(r.title === "Digital MT" || r.title === "數位醫檢師" || !OLD.test(r.title), `① panel aria-label = ${r.title}`);

  // ③ 加入後被改寫（模擬 React 重新渲染 / 切換語系寫回舊字串）
  await page.evaluate(([pairs]) => {
    const root = document.querySelector(".de-widget-root");
    root.querySelector(".de-header-title").firstChild.nodeValue = "數位員工";
    root.querySelector("button").setAttribute("aria-label", "Open Digital Employee Assistant");
    root.querySelector(".de-panel").setAttribute("aria-label", "Digital Employee");
    const late = document.createElement("div"); late.className = "cds--inline-notification";
    late.innerHTML = '<div class="cds--inline-notification__subtitle">數位員工服務目前離線 / Digital Employee service is offline</div><button title="關閉數位員工通知">x</button>';
    root.appendChild(late);
  }, [pairs]);
  await page.waitForTimeout(300);
  r = await page.evaluate(CHECK); expectAll("③ 重新渲染／後續通知", r);
  const late = await page.evaluate(() => ({ t: document.querySelector(".cds--inline-notification:last-child .cds--inline-notification__subtitle").textContent, a: document.querySelector(".de-panel").getAttribute("aria-label"), b: document.querySelector(".de-widget-root button").getAttribute("aria-label"), c: document.querySelector(".cds--inline-notification:last-child button").getAttribute("title") }));
  rec(late.t === "數位醫檢師服務目前離線 / Digital MT service is offline" && late.a === "Digital MT" && late.b === "Open Digital MT" && late.c === "關閉數位醫檢師通知", `③ 精準替換結果 ${JSON.stringify(late)}`);

  // ② body 直屬 de- portal
  await page.evaluate(() => { const p = document.createElement("div"); p.className = "de-portal-layer"; p.innerHTML = '<span id="po">數位員工 Digital Employee Assistant</span>'; document.body.appendChild(p); });
  await page.waitForTimeout(300);
  rec((await page.evaluate(() => document.getElementById("po").textContent)) === "數位醫檢師 Digital MT", "② body 直屬 de- portal 內也被替換");

  // 載入時 DOM 已存在（無 JS 動態掛載）：用整頁靜態 HTML
  await page.setContent(html('<div class="de-widget-root" data-de-widget="true"><button aria-label="開啟數位員工助理" id="st">數位員工</button></div>'));
  await page.waitForTimeout(300);
  const st = await page.evaluate(() => [document.getElementById("st").textContent, document.getElementById("st").getAttribute("aria-label")]);
  rec(st[0] === "數位醫檢師" && st[1] === "開啟數位醫檢師助理", `靜態 HTML 初始 DOM：${st.join(" / ")}`);
  await page.close();
}
await browser.close();
console.log(fails ? `\n失敗 ${fails} 項` : "\n全部通過");
process.exit(fails ? 1 : 0);
