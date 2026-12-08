#!/usr/bin/env python3
"""掃描 fe-dist（前端 build 產物 / 部署目錄）中的 OpenELIS logo 殘留。

用法（建議加 -I，避免從目前目錄載入同名模組）：
  python3 -I scan_openelis_logo.py <fe-dist 目錄> [--ref <astai 參考圖資料夾>]... [--strict] [--pixels]

輸出：
  1) 檔名含 openelis_logo 的所有檔案，以及內容是否等於 astai 圖（sha256；--pixels 且有 PIL 時另比對像素）
  2) 所有文字檔（js/css/html/json/webmanifest/svg/map/txt/xml）中對 openelis_logo 的引用（檔案、行號、前後文）
     - 位於注入區塊 astai-branding-cleanup:begin…end 內的引用視為「預期」（攔截規則本身必須寫出這個檔名）
  3) 摘要

astai 參考圖：預設取本腳本旁 branding-cleanup-pkg/{files,replace}/images/ 內的 png（可用 --ref 追加/取代資料夾）。
結束碼：0 = 沒有內容不是 astai 的 openelis_logo* 檔案（且 --strict 時沒有非預期的文字引用）；1 = 有殘留；2 = 用法/路徑錯誤。
只讀取，不修改任何檔案。
"""
import argparse
import hashlib
import os
import re
import sys

TEXT_EXT = {".js", ".mjs", ".css", ".html", ".htm", ".json", ".webmanifest", ".svg", ".map", ".txt", ".xml"}
NAME_RE = re.compile(r"openelis_logo", re.I)
BEGIN, END = "astai-branding-cleanup:begin", "astai-branding-cleanup:end"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pixels(path):
    try:
        from PIL import Image  # 可選
    except Exception:
        return None
    try:
        im = Image.open(path).convert("RGBA")
        return im.size, hashlib.sha256(im.tobytes()).hexdigest()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dist")
    ap.add_argument("--ref", action="append", default=[], help="astai 參考圖資料夾（可重複）")
    ap.add_argument("--strict", action="store_true", help="非預期的文字引用也算失敗")
    ap.add_argument("--pixels", action="store_true", help="sha256 不同時再用 PIL 比對 RGBA 像素")
    a = ap.parse_args()
    dist = os.path.abspath(a.dist)
    if not os.path.isdir(dist):
        print(f"不是資料夾：{dist}", file=sys.stderr)
        return 2
    here = os.path.dirname(os.path.abspath(__file__))
    refs = a.ref or [os.path.join(here, "branding-cleanup-pkg", "files", "images"), os.path.join(here, "branding-cleanup-pkg", "replace", "images")]
    ref_hash, ref_px = {}, {}
    for d in refs:
        if not os.path.isdir(d):
            continue
        for n in sorted(os.listdir(d)):
            p = os.path.join(d, n)
            if n.lower().endswith(".png") and os.path.isfile(p) and not NAME_RE.search(n) and not n.startswith("favicon-"):
                ref_hash[sha256(p)] = n
                if a.pixels and pixels(p):
                    ref_px[pixels(p)[1]] = n
    if not ref_hash:
        print("找不到 astai 參考圖（請用 --ref 指定資料夾）", file=sys.stderr)
        return 2

    named, refs_found = [], []
    for root, _dirs, files in os.walk(dist):
        for n in sorted(files):
            p = os.path.join(root, n)
            rel = os.path.relpath(p, dist)
            if NAME_RE.search(n):
                named.append(rel)
            if os.path.splitext(n)[1].lower() in TEXT_EXT:
                try:
                    text = open(p, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                if not NAME_RE.search(text):
                    continue
                spans = [(m.start(), m.end()) for m in re.finditer(re.escape(BEGIN) + r".*?" + re.escape(END), text, re.S)]
                for m in NAME_RE.finditer(text):
                    ln = text.count("\n", 0, m.start()) + 1
                    expected = any(s <= m.start() < e for s, e in spans)
                    ctx = text[max(0, m.start() - 40): m.end() + 30].replace("\n", " ")
                    refs_found.append((rel, ln, expected, ctx))

    print(f"掃描目錄：{dist}")
    print(f"astai 參考圖：{len(ref_hash)} 張（{', '.join(sorted(set(ref_hash.values())))}）\n")
    print(f"== 1) 檔名含 openelis_logo 的檔案（{len(named)} 個）")
    bad = 0
    for rel in sorted(named):
        p = os.path.join(dist, rel)
        h = sha256(p)
        if h in ref_hash:
            verdict = f"OK  內容 = astai（{ref_hash[h]}）"
        else:
            px = pixels(p) if a.pixels else None
            if px and px[1] in ref_px:
                verdict = f"OK  像素 = astai（{ref_px[px[1]]}；檔案位元組不同）"
            else:
                verdict = "BAD 內容不是 astai 圖（可能是 OpenELIS 原圖）"
                bad += 1
        print(f"  {verdict}  {rel}  sha256={h[:16]}… {os.path.getsize(p)}B")
    if not named:
        print("  （無）")
    exp = [r for r in refs_found if r[2]]
    unexp = [r for r in refs_found if not r[2]]
    print(f"\n== 2) 文字檔中對 openelis_logo 的引用（{len(refs_found)} 處：預期 {len(exp)}、非預期 {len(unexp)}）")
    for rel, ln, expected, ctx in sorted(refs_found, key=lambda r: (r[2], r[0], r[1])):
        print(f"  {'預期  ' if expected else '非預期'} {rel}:{ln}  …{ctx}…")
    if not refs_found:
        print("  （無）")
    print("\n== 3) 摘要")
    print(f"  檔名含 openelis_logo 的檔案：{len(named)}（內容非 astai：{bad}）")
    print(f"  文字檔引用：{len(refs_found)}（注入區塊內預期 {len(exp)}；其餘 {len(unexp)}）")
    fail = bad > 0 or (a.strict and len(unexp) > 0)
    print("  結果：" + ("FAIL（有 OpenELIS logo 殘留）" if fail else "PASS"))
    if unexp and not a.strict:
        print("  註：非預期引用只是「字串仍存在」（例如舊 bundle 的 fallback 路徑）；因同名檔已換成 astai 圖，實際不會顯示 OpenELIS logo。加 --strict 可視為失敗。")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
