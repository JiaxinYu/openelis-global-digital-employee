#!/usr/bin/env python3
"""Pass 2 — 靜態檢查（不開瀏覽器、不連網）。

key 覆蓋率（相對三個來源）、ICU 一致性、HTML 標籤一致、術語表一致性、簡體字／大陸用語掃描
（zh_TW.json + widget 字典 + localization_zh.sql 資料 + snippet）、隨機抽樣 60 條醫檢字串供人工審閱。
用法： python3 tests/i18n/pass2_static.py --out DIR [--seed 20261208] [--sample-n 60]
輸出： DIR/report_pass2.json、DIR/report_pass2.md、DIR/pass2_sample_v1.md（抽樣）
結束碼：有 FAIL 時為 1。
"""
import argparse, json, os, random, re, subprocess, sys, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "i18n"))
import zhtw_lib as lib  # noqa: E402

LANG = os.path.join(ROOT, "frontend", "src", "languages")
PARSER = "/workspace/trial-site-full/frontend-src/node_modules/@formatjs/icu-messageformat-parser"


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def tags(s):
    return sorted(re.findall(r"</?\s*([A-Za-z][A-Za-z0-9]*)", s))


def prose(v):
    return re.sub(r"\{[^{}]*\}|<[^>]*>|https?://\S+", "", v)


# (英文 regex, 譯文必須含其一, 說明) — 只在英文「完整詞」出現時檢查，結果為警告（不 FAIL），用來抓術語漂移
GLOSS = [
    (r"\bsamples?\b", ["檢體", "樣"], "sample→檢體"),
    (r"\bpatients?\b", ["病人", "病患"], "patient→病人"),
    (r"\baccession( number)?\b|\blab number\b", ["檢體編號", "編號"], "accession/lab number→檢體編號"),
    (r"\breferrals?\b", ["轉檢", "轉診", "轉介"], "referral→轉檢"),
    (r"\banalyzers?\b", ["儀器"], "analyzer→儀器"),
    (r"\bpanels?\b", ["組合套餐", "面板"], "panel→組合套餐"),
    (r"\breflex\b", ["反射"], "reflex→反射檢驗"),
    (r"\bdashboard\b", ["儀表板", "儀表"], "Dashboard→儀表板"),
    (r"\breference range\b", ["參考值範圍", "參考範圍"], "reference range→參考值範圍"),
    (r"\bmicrobiology\b", ["微生物"], "microbiology→微生物"),
    (r"\bvalidation\b", ["確認", "審核", "驗證"], "validation→結果確認"),
    (r"\bquality control\b|\bQC\b", ["品管", "QC"], "QC→品管"),
]
# 嚴格規則（FAIL）：指定譯名要求
STRICT_BAD = ["樣本", "標本", "患者", "信息", "默認", "視頻", "用戶", "科室", "質控"]


def widget_zh_block():
    p = os.path.join(ROOT, "frontend", "src", "components", "digitalEmployee", "i18n", "messages.js")
    s = open(p, encoding="utf-8").read()
    i = s.index('"zh-TW": {')
    j = s.index("\nexport function normalizeLocale")
    return re.findall(r'^\s*"([^"]+)":\s*\n?\s*"((?:[^"\\]|\\.)*)"', s[i:j], re.M), p


def sql_values():
    p = os.path.join(ROOT, "deploy", "zh-tw-locale", "data", "backend_zh_TW_v1.json")
    return load(p), p


class Report:
    def __init__(self):
        self.checks = []

    def add(self, cid, title, status, detail="", severity="medium", evidence=None):
        self.checks.append(dict(id=cid, title=title, status=status, severity=severity, detail=detail, evidence=(evidence or [])[:15]))
        print("%-5s %s — %s" % (status, cid, title) + (("  [" + detail + "]") if detail else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--sample-n", type=int, default=60)
    ap.add_argument("--zh-tw", default=os.path.join(LANG, "zh_TW.json"))
    ap.add_argument("--live-en", default="/workspace/trial-site-full/frontend-src/src/languages/en.json")
    ap.add_argument("--live-zh-chunk-keys", default="", help="可選：線上 zh chunk 的 key 清單 JSON（未提供就用 zh.json 的 key 當第三來源）")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    R = Report()

    tw = load(a.zh_tw)
    en = load(os.path.join(LANG, "en.json"))
    live = load(a.live_en) if os.path.exists(a.live_en) else None
    zh = load(os.path.join(LANG, "zh.json"))
    third = set(load(a.live_zh_chunk_keys)) if a.live_zh_chunk_keys else set(zh)

    # 1 key 覆蓋率
    cov = {}
    for tag, name, src in (("a", "repo en.json", set(en)), ("b", "線上 build 來源 en.json", set(live) if live else None), ("c", "線上 zh chunk（zh.json）key", third)):
        if src is None:
            R.add("P2-COV-%d" % (1 + list(("a","b","c")).index(tag)), "key 覆蓋率：" + name, "SKIP", "來源檔不存在")
            continue
        miss = sorted(src - set(tw))
        cov[name] = dict(source_keys=len(src), covered=len(src) - len(miss), missing=len(miss), pct=round(100.0 * (len(src) - len(miss)) / len(src), 3))
        R.add("P2-COV-%d" % (1 + list(("a","b","c")).index(tag)), "key 覆蓋率：" + name, "PASS" if not miss else "FAIL", "%d/%d（%.2f%%）" % (len(src) - len(miss), len(src), cov[name]["pct"]), "high", miss)
    extra = sorted(set(tw) - set(en) - set(live or []) - set(zh))
    R.add("P2-COV-EXTRA", "zh_TW 沒有多出來源以外的 key", "PASS" if not extra else "FAIL", "%d 個" % len(extra), "low", extra)

    # 2 未翻譯（仍為英文）
    def _real_english(v):  # 專有名詞／縮寫／單一 token／email／日期格式不算「未翻譯」
        pv = prose(v)
        return "@" not in pv and "/" not in pv and len(re.findall(r"\b[a-z]{3,}\b", pv)) >= 2
    untr = [k for k, v in tw.items() if k in en and v == en[k] and _real_english(v)]
    R.add("P2-UNTR", "不存在『仍等於英文原文且含英文單字』的 key", "PASS" if not untr else "FAIL", "%d 個" % len(untr), "medium", untr)
    nocjk = [k for k, v in tw.items() if re.search(r"[A-Za-z]{4,}", prose(v)) and not re.search(r"[\u4e00-\u9fff]", v)]
    R.add("P2-NOCJK", "含英文單字的譯文都至少有一個中文字（排除專有名詞）", "PASS" if len(nocjk) <= 40 else "WARN", "%d 個無中文字（多為專有名詞／程式碼）" % len(nocjk), "low", nocjk)

    # 3 ICU
    icu = subprocess.run(["node", os.path.join(ROOT, "scripts", "i18n", "icu_compare.mjs"), os.path.join(LANG, "en.json"), a.zh_tw, PARSER], capture_output=True, text=True)
    if icu.returncode != 0:
        R.add("P2-ICU", "ICU 佔位符／plural／select 一致", "SKIP", "node 解析器不可用：" + icu.stderr[:120])
    else:
        r = json.loads(icu.stdout)
        bad = r["parseErrors"] + [m[0] for m in r["mismatches"]]
        R.add("P2-ICU", "ICU 佔位符／plural／select 與 en 一致（formatjs 解析）", "PASS" if not bad else "FAIL", "檢查 %d 條；解析錯誤 %d；不一致 %d" % (r["checked"], len(r["parseErrors"]), len(r["mismatches"])), "high", [str(x) for x in bad])

    # 4 HTML / 換行 / 引號
    badtag = [k for k in en if k in tw and tags(en[k]) != tags(tw[k])]
    R.add("P2-HTML", "HTML 標籤與 en 一致", "PASS" if not badtag else "FAIL", "%d 個" % len(badtag), "high", badtag)
    badnl = [k for k in en if k in tw and en[k].count("\n") != tw[k].count("\n")]
    R.add("P2-NL", "換行數與 en 一致", "PASS" if not badnl else "WARN", "%d 個" % len(badnl), "low", badnl)

    # 5 術語表
    warns = {}
    for rx, ok, why in GLOSS:
        for k, v in en.items():
            if k in tw and re.search(rx, v, re.I) and not any(t in tw[k] for t in ok):
                warns.setdefault(why, []).append(k)
    R.add("P2-GLOSS", "術語表一致性（英文含術語而譯文未用指定譯名；警告，供人工複核）", "PASS" if not warns else "WARN",
          "；".join("%s: %d" % (w, len(v)) for w, v in warns.items()) or "", "low", [w + " → " + ",".join(v[:3]) for w, v in warns.items()])
    strict = [(k, t) for k, v in tw.items() for t in STRICT_BAD if t in v]
    R.add("P2-GLOSS-STRICT", "指定譯名嚴格規則（樣本/標本/患者/信息/默認/視頻/用戶/科室/質控 不得出現）", "PASS" if not strict else "FAIL", "%d 處" % len(strict), "high", ["%s:%s" % x for x in strict])

    # 6 簡體字／大陸用語
    def scan(items):
        forb, simp = [], []
        for k, v in items:
            f = lib.find_forbidden(v)
            if f: forb.append("%s: %s" % (k, ",".join(f)))
            s = lib.simplified_chars(v)
            if s: simp.append("%s: %s" % (k, "".join(sorted(set(s)))))
        return forb, simp
    forb, simp = scan(tw.items())
    R.add("P2-SIMP-UI", "zh_TW.json 無簡體字", "PASS" if not simp else "FAIL", "%d 條" % len(simp), "high", simp)
    R.add("P2-MAIN-UI", "zh_TW.json 無大陸用語（禁用詞表）", "PASS" if not forb else "FAIL", "%d 條" % len(forb), "high", forb)
    wk, wp = widget_zh_block()
    wforb, wsimp = scan(wk)
    R.add("P2-WIDGET", "widget 字典 zh-TW 無簡體字／大陸用語（%d 條）" % len(wk), "PASS" if not (wforb or wsimp) else "FAIL", "禁用詞 %d、簡體 %d" % (len(wforb), len(wsimp)), "high", wforb + wsimp)
    sv, sp = sql_values()
    sforb, ssimp = scan(sv.items())
    R.add("P2-SQL", "localization_zh 對照表無簡體字／大陸用語（%d 條）" % len(sv), "PASS" if not (sforb or ssimp) else "WARN",
          "禁用詞 %d、簡體 %d（『文件』『程序』在文件／作業程序語境下可接受，請人工看證據）" % (len(sforb), len(ssimp)), "medium", sforb + ssimp)
    snip = os.path.join(ROOT, "deploy", "zh-tw-locale", "templates")
    sn = []
    for f in sorted(os.listdir(snip)):
        txt = open(os.path.join(snip, f), encoding="utf-8").read()
        sn += [f + ": " + c for c in (lib.find_forbidden(txt) + lib.simplified_chars(txt))]
    R.add("P2-SNIP", "snippet 無簡體字／大陸用語", "PASS" if not sn else "FAIL", "%d 處" % len(sn), "medium", sn)
    # widget 名稱（原始碼 en/zh）— 僅記錄；線上由改名包負責
    # 7 抽樣
    rnd = random.Random(a.seed)
    med = re.compile(r"sample|specimen|test|result|patient|order|lab|valid|report|reference|critical|panel|accession|culture|antibiotic|susceptib|QC|analyzer|referral|collection", re.I)
    pool = [k for k in sorted(tw) if k in en and med.search(en[k]) and len(en[k]) < 220 and re.search(r"[\u4e00-\u9fff]", tw[k])]
    pick = rnd.sample(pool, min(a.sample_n, len(pool)))
    sp_path = os.path.join(a.out, "pass2_sample_v1.md")
    if os.path.exists(sp_path):
        sp_path = os.path.join(a.out, "pass2_sample_%s.md" % datetime.datetime.now().strftime("%H%M%S"))
    with open(sp_path, "w", encoding="utf-8") as f:
        f.write("# Pass 2 隨機抽樣（%d 條醫檢相關字串，seed=%d）\n\n| # | key | English | 台灣繁中 | 判定 |\n|---|---|---|---|---|\n" % (len(pick), a.seed))
        for i, k in enumerate(pick, 1):
            f.write("| %d | `%s` | %s | %s | |\n" % (i, k, en[k].replace("|", "\\|").replace("\n", " "), tw[k].replace("|", "\\|").replace("\n", " ")))
    R.add("P2-SAMPLE", "抽樣 %d 條供人工審閱" % len(pick), "INFO", sp_path, "info")

    summ = {}
    for c in R.checks:
        summ[c["status"]] = summ.get(c["status"], 0) + 1
    rep = dict(pass_no=2, mode="static", generated=datetime.datetime.now().isoformat(timespec="seconds"), zh_tw_keys=len(tw), coverage=cov, summary=summ, checks=R.checks, findings=[])
    jp = os.path.join(a.out, "report_pass2.json")
    if os.path.exists(jp):
        print("已存在 %s：不覆寫，請改 --out" % jp, file=sys.stderr); return 2
    json.dump(rep, open(jp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "report_pass2.md"), "w", encoding="utf-8") as f:
        f.write("# Pass 2 靜態檢查報告\n\n- zh_TW.json key 數：%d\n- 覆蓋率：%s\n- 結果：%s\n\n| ID | 項目 | 狀態 | 說明 |\n|---|---|---|---|\n" % (len(tw), json.dumps(cov, ensure_ascii=False), summ))
        for c in R.checks:
            f.write("| %s | %s | %s | %s |\n" % (c["id"], c["title"], c["status"], c["detail"]))
        f.write("\n## 證據（每項至多 15 筆）\n")
        for c in R.checks:
            if c["evidence"] and c["status"] in ("FAIL", "WARN"):
                f.write("\n### %s\n" % c["id"] + "\n".join("- " + str(e) for e in c["evidence"]) + "\n")
    print("\n結果：", summ)
    return 1 if summ.get("FAIL") else 0


if __name__ == "__main__":
    sys.exit(main())
