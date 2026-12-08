// 共用：參數解析、憑證讀取（只從檔案、不印）、限速、報告輸出、文字偵測器。
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, "..", "..", "..");
const require = createRequire(import.meta.url);

export function parseArgs(argv, defaults = {}) {
  const o = { ...defaults };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith("--")) continue;
    const k = a.slice(2);
    const nx = argv[i + 1];
    if (nx === undefined || nx.startsWith("--")) o[k] = true;
    else { o[k] = nx; i++; }
  }
  return o;
}

/** Playwright 載入：PW_MODULE 或 /workspace/trial-site-full/node_modules/playwright */
export function loadPlaywright() {
  const cands = [process.env.PW_MODULE, "/workspace/trial-site-full/node_modules/playwright", "playwright"].filter(Boolean);
  for (const c of cands) {
    try { return require(c); } catch { /* next */ }
  }
  throw new Error("找不到 playwright（設定 PW_MODULE，並用 PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright）");
}

/** 帳密檔：每行 login=password 或 login:password（兩種皆可；登入名不含 : =，密碼可含）。只回傳查詢函式；絕不印出內容。 */
export function loadCreds(file) {
  const st = fs.statSync(file);
  if ((st.mode & 0o077) !== 0) throw new Error("憑證檔權限過寬（需 chmod 600）：" + path.basename(file));
  const map = {};
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const t = line.trim();
    if (!t || t.startsWith("#")) continue;
    const m = t.match(/^([A-Za-z0-9_.-]+)[:=](.*)$/); // login:password 或 login=password
    if (m) map[m[1]] = m[2];
  }
  return (login) => {
    if (!(login in map)) throw new Error("憑證檔沒有帳號 " + login);
    return map[login];
  };
}
/** DEMO 憑證檔格式 username=… / password=… */
export function loadDemoCreds(file) {
  const st = fs.statSync(file);
  if ((st.mode & 0o077) !== 0) throw new Error("DEMO 憑證檔權限過寬（需 chmod 600）");
  const s = fs.readFileSync(file, "utf8");
  return { user: s.match(/^username=(.*)$/m)[1], pass: s.match(/^password=(.*)$/m)[1] };
}

/** 限速：滑動視窗 maxReq / windowMs（預設 25 / 10 s）。掛在 context.route 上對所有請求節流。 */
export class RateLimiter {
  constructor(maxReq = 25, windowMs = 10000) { this.max = maxReq; this.win = windowMs; this.ts = []; }
  async take() {
    for (;;) {
      const now = Date.now();
      this.ts = this.ts.filter((t) => now - t < this.win);
      if (this.ts.length < this.max) { this.ts.push(now); return; }
      await new Promise((r) => setTimeout(r, this.win - (now - this.ts[0]) + 20));
    }
  }
}
/** 只對「API／頁面文件」請求計數；靜態資源（/assets、圖片、字型）由 CDN 提供，不算入。 */
export function isCountedRequest(url, resourceType) {
  if (/\/(assets|images|static)\//.test(url)) return false;
  if (["image", "font", "stylesheet", "media"].includes(resourceType)) return false;
  return true;
}

// ---------- 報告 ----------
export class Report {
  constructor(passNo, mode, meta = {}) {
    this.passNo = passNo; this.mode = mode; this.meta = meta;
    this.checks = []; this.findings = []; this.started = new Date().toISOString();
  }
  check(id, title, status, detail = "", severity = "medium") {
    this.checks.push({ id, title, status, severity, detail: String(detail).slice(0, 600) });
    console.log(`${status.padEnd(5)} ${id} — ${title}${detail ? "  [" + String(detail).slice(0, 160) + "]" : ""}`);
  }
  finding(f) {
    const key = [f.page, f.category, f.text].join("|");
    if (this._seen?.has(key)) return;
    (this._seen ??= new Set()).add(key);
    this.findings.push(f);
  }
  summary() {
    const s = {};
    for (const c of this.checks) s[c.status] = (s[c.status] || 0) + 1;
    const f = {};
    for (const x of this.findings) f[x.category] = (f[x.category] || 0) + 1;
    return { checks: s, findings: f };
  }
  write(outDir) {
    fs.mkdirSync(outDir, { recursive: true });
    const jp = path.join(outDir, `report_pass${this.passNo}.json`);
    if (fs.existsSync(jp)) throw new Error(`已存在 ${jp}（不覆寫）；請改 --out`);
    const rep = { pass_no: this.passNo, mode: this.mode, meta: this.meta, started: this.started, finished: new Date().toISOString(), summary: this.summary(), checks: this.checks, findings: this.findings };
    fs.writeFileSync(jp, JSON.stringify(rep, null, 1));
    const L = [`# Pass ${this.passNo}（${this.mode}）報告`, "", `- 開始：${rep.started}　結束：${rep.finished}`, `- 摘要：${JSON.stringify(rep.summary)}`, "", "| ID | 項目 | 狀態 | 說明 |", "|---|---|---|---|"];
    for (const c of this.checks) L.push(`| ${c.id} | ${c.title} | ${c.status} | ${String(c.detail).replace(/\|/g, "\\|").replace(/\n/g, " ")} |`);
    if (this.findings.length) {
      L.push("", "## 發現（findings）", "", "| 類別 | 頁面 | 文字 | 位置 |", "|---|---|---|---|");
      for (const f of this.findings.slice(0, 400)) L.push(`| ${f.category} | ${f.page} | ${String(f.text).replace(/\|/g, "\\|").slice(0, 100)} | ${String(f.where || "").replace(/\|/g, "\\|").slice(0, 60)} |`);
      if (this.findings.length > 400) L.push(`\n（另有 ${this.findings.length - 400} 筆，見 JSON）`);
    }
    fs.writeFileSync(path.join(outDir, `report_pass${this.passNo}.md`), L.join("\n") + "\n");
    return jp;
  }
}

// ---------- 偵測器（純函式，可單元測試）----------
const SIMP = (() => {
  try { return new Set(JSON.parse(fs.readFileSync(path.join(ROOT, "tests/i18n/data/simplified_chars_v1.json"), "utf8")).chars); } catch { return new Set(); }
})();
export const FORBIDDEN_TERMS = ["樣本", "標本", "信息", "默認", "視頻", "軟件", "數據", "網絡", "用戶", "創建", "設置", "打印", "保存", "登錄", "鏈接", "質控", "科室", "檢測", "化驗", "患者", "服務器", "界面"];

// 允許（不算「未翻譯」）：品牌、縮寫、專有名詞、單位
export const ALLOW_WORDS = new Set(("OpenELIS AST.AI Digital MT Global FHIR HL7 LOINC SNOMED ICD QR ID Email URL API PDF CSV XML JSON LIS ASTM MIC WHONET CLSI EUCAST HIV HCV HBV PCR RNA DNA WBC RBC HGB HCT PLT MCV MCH MCHC ALT AST ALP GGT CRP ESR INR APTT PT TSH BUN CK LDH pH pCO2 pO2 Na K Cl Ca Mg UTC STAT QC TAT EQA NCE CAPA OCL CDC AMR DST ELISA VITEK MALDI TOF SMS WhatsApp Excel CSRF SSO LDAP UUID GPS UI OK OE Bridge Wi-Fi Chrome Firefox Safari").split(/\s+/));
const UNIT_RX = /^(?:[a-zA-Zµμ%^0-9]+\/[a-zA-Zµμ0-9^]+|mmol|umol|µmol|mg|g|kg|ml|mL|dL|L|fL|pg|ng|IU|U|mmHg|bpm|s|min|h|m|cm|mm)$/;

export function tokenizeEnglish(text) {
  // 取出英文「詞」，排除 placeholder / URL / email / 數字日期
  const t = text.replace(/https?:\/\/\S+|[\w.+-]+@[\w.-]+/g, " ").replace(/\{[^}]*\}/g, " ");
  return t.match(/[A-Za-z][A-Za-z'’.-]*/g) || [];
}
function isAllowedWord(w) {
  if (ALLOW_WORDS.has(w)) return true;
  if (/^[A-Z0-9][A-Z0-9_.-]{0,7}$/.test(w)) return true;       // 縮寫／檢驗代碼（全大寫）
  if (/^[A-Za-z]{1,2}$/.test(w)) return true;                    // 單位或符號
  if (UNIT_RX.test(w)) return true;
  return false;
}
/**
 * 未翻譯英文：連續 ≥2 個非允許英文詞，或單一非允許英文詞（≥4 字母、全小寫或首字大寫）。
 * 回傳可疑片段陣列。extraAllow 是額外允許字詞（Set，不分大小寫）。
 */
export function findUntranslated(text, extraAllow = new Set()) {
  const out = [];
  const t = text.replace(/https?:\/\/\S+|[\w.+-]+@[\w.-]+/g, " ").replace(/\{[^}]*\}/g, " ");
  const runs = t.match(/(?:[A-Za-z][A-Za-z'’.-]*[ ]+)*[A-Za-z][A-Za-z'’.-]*/g) || [];
  for (const run of runs) {
    if (extraAllow.has(run.trim().toLowerCase())) continue;   // 整句允許（如測試帳號顯示名 Admin M）
    const words = run.split(/\s+/).filter((w) => !isAllowedWord(w) && !extraAllow.has(w.toLowerCase()));
    if (words.length >= 2 || (words.length === 1 && /^[A-Za-z][a-z]{3,}$/.test(words[0]))) out.push(run.trim());
  }
  return out;
}
/** message id 外露，如 label.mgmt.quality.qcPass */
export function findKeyLeaks(text) {
  const out = [];
  for (const m of text.matchAll(/\b[a-z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+){2,}\b/g)) {
    const s = m[0];
    if (/\.(com|org|net|me|io|html?|js|json|csv|pdf|png|jpg|txt|xml|gov|edu)\b/i.test(s)) continue;
    if (/^\d/.test(s)) continue;
    if (/^v\d+(\.\d+)+$/.test(s)) continue;   // 放寬（誤報）：版本號 v2.1.0 不是 message id（key 一定含字母段，不會全數字）
    out.push(s);
  }
  return out;
}
export function findMojibake(text) {
  const out = [];
  if (/�/.test(text)) out.push("U+FFFD");
  const m = text.match(/Ã[\u0080-¿]|â€[\u0080-¿™œ]|Â[\u0080-¿]|ï¿½|ã€|ã[\u0080-¿]/);
  if (m) out.push(m[0]);
  return out;
}
export function findSimplified(text) {
  const out = new Set();
  for (const ch of text) if (SIMP.has(ch)) out.add(ch);
  const terms = FORBIDDEN_TERMS.filter((t) => text.replaceAll("登錄號", "").includes(t));   // 放寬：「登錄號」是 accession 的台灣標準譯名
  return { chars: [...out], terms };
}
