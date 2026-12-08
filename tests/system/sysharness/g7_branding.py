"""G7 branding regression: no OpenELIS logo, favicon, launcher size (2x original, measured in CSS px); assistant name = 數位醫檢師 / Digital MT; no header subtitle;
no legacy assistant name in the served bundle or in the widget DOM (suite 1.3.0)."""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import json
import zlib

from .core import API, F, P, S, case, check

LOGO_RX = re.compile(r"openelis|open-elis|logo[-_]?oe|oe[-_]?logo|openelisglobal", re.I)
BASE_PX = 56          # original launcher size (CSS px); required = 2x
PAGES_ANON = ["/", "/login", f"{API}/"]


def _png_alpha_stats(data: bytes):
    """(width,height,fully_transparent) for non-interlaced 8-bit RGBA PNG; None if not decodable."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, w = 8, b"", None
    while pos < len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, bd, ct, _, _, il = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat += body
        pos += 12 + ln
    if w is None or bd != 8 or il != 0:
        return (w, h, None)
    if ct != 6:
        return (w, h, False)
    raw = zlib.decompress(idat)
    stride = w * 4 + 1
    prev = bytearray(w * 4)
    for y in range(h):
        f = raw[y * stride]
        line = bytearray(raw[y * stride + 1:(y + 1) * stride])
        for i in range(len(line)):
            a = line[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
            if f == 1: line[i] = (line[i] + a) & 255
            elif f == 2: line[i] = (line[i] + b) & 255
            elif f == 3: line[i] = (line[i] + ((a + b) >> 1)) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        if any(line[3::4]):
            return (w, h, False)
        prev = line
    return (w, h, True)


def _scan_html(html: str):
    hits = []
    for m in re.finditer(r"<img\b[^>]*>", html, re.I):
        if LOGO_RX.search(m.group(0)):
            hits.append(m.group(0)[:120])
    for m in re.finditer(r"<svg\b.*?</svg>", html, re.I | re.S):
        if LOGO_RX.search(m.group(0)[:600]):
            hits.append("svg:" + m.group(0)[:80])
    return hits


@case("G7-001", "G7", "登入前頁面 DOM（img/src/svg/alt）無 OpenELIS logo", "無符合項", "medium")
def pre_login(ctx):
    a = ctx.anon()
    hits = []
    for p in PAGES_ANON:
        r = a.get(p)
        if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
            hits += _scan_html(r.text)
    return check(not hits, "靜態 HTML 無 OpenELIS logo（動態渲染由 G7-006 的瀏覽器檢查補強）", f"{len(hits)} 處", hits[:3])


@case("G7-002", "G7", "登入後頁面 DOM 無 OpenELIS logo", "無符合項", "medium")
def post_login(ctx):
    if not ctx.has("acl_mt_a"):
        return S("缺 acl_mt_a 憑證")
    s = ctx.site("acl_mt_a")
    hits = []
    for p in ("/", "/Dashboard", "/home"):
        r = s.get(p)
        if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
            hits += _scan_html(r.text)
    return check(not hits, "靜態 HTML 無 OpenELIS logo", f"{len(hits)} 處", hits[:3])


@case("G7-003", "G7", "favicon：<link rel=icon> 指向的圖示不存在或為全透明；/favicon.ico 不是 OpenELIS 圖示", "透明或無", "medium")
def favicon(ctx):
    a = ctx.anon()
    html = a.get("/").text
    links = re.findall(r"<link[^>]+rel=[\"'](?:shortcut )?icon[\"'][^>]*>", html, re.I)
    hrefs = [m for l in links for m in re.findall(r"href=[\"']([^\"']+)", l)]
    cands = hrefs + ["/favicon.ico"]
    seen, notes, bad = set(), [], []
    for h in cands:
        if h in seen:
            continue
        seen.add(h)
        if h.startswith("data:"):
            notes.append("data-uri"); continue
        r = a.get(h)
        if r.status_code != 200 or not r.content:
            notes.append(f"{h}:{r.status_code}"); continue
        st = _png_alpha_stats(r.content) if r.content[:4] == b"\x89PNG" else None
        if st and st[2]:
            notes.append(f"{h}:透明{st[0]}x{st[1]}")
        elif r.content[:4] == b"\x00\x00\x01\x00":
            ent = int.from_bytes(r.content[4:6], "little")
            notes.append(f"{h}:ico({ent} 圖,{len(r.content)}B)")
            if len(r.content) > 400:
                bad.append(h)
        else:
            bad.append(h)
    return check(not bad, f"favicon 檢查：{notes}", f"非透明／可能為原圖示：{bad}（{notes}）")


@case("G7-004", "G7", "靜態資源清單中無 OpenELIS logo 檔名（manifest／頁面引用）", "無", "low")
def asset_refs(ctx):
    a = ctx.anon()
    html = a.get("/").text
    refs = re.findall(r"(?:src|href)=[\"']([^\"']+\.(?:png|svg|jpg|jpeg|ico|gif))", html, re.I)
    bad = [x for x in refs if LOGO_RX.search(x)]
    return check(not bad, f"頁面引用 {len(refs)} 個圖檔，無 OpenELIS logo 命名", f"{bad[:3]}")


@case("G7-005", "G7", "launcher 靜態存在：頁面載入數位員工 widget 資源", "HTML 或 JS 參照 digital-employee", "low")
def launcher_static(ctx):
    r = ctx.anon().get("/")
    return check(bool(re.search(r"digital-?employee|de-launcher|widget", r.text, re.I)), "找到 widget 參照", "首頁未參照 widget（可能 SPA 動態載入；請看 G7-006）")


@case("G7-006", "G7", "瀏覽器量測：登入前後無 OpenELIS logo；favicon；launcher 尺寸 = 原始 56×56 的 2 倍 (112×112 ±1 CSS px)", "112×112 ±1", "medium")
def browser_ui(ctx):
    node = shutil.which("node")
    script = os.path.join(os.path.dirname(__file__), "..", "ui_check.mjs")
    if not node or not os.path.exists(script):
        return S("需要 node 與 playwright（PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright）；不可用，靜態檢查見 G7-001~005")
    if not ctx.has("acl_mt_a"):
        return S("缺 acl_mt_a 憑證")
    j, why = _browser_json(ctx)
    if j is None:
        return S(why)
    size = j.get("launcher")
    ok_size = bool(size) and abs(size["w"] - 2 * BASE_PX) <= 1 and abs(size["h"] - 2 * BASE_PX) <= 1
    logos = j.get("logos") or []
    ctx.notes["launcher_px"] = size
    return check(ok_size and not logos, f"launcher={size}，登入前後 logo 命中 0", f"launcher={size}（期望 {2*BASE_PX}±1）logos={logos[:3]}")


def _browser_json(ctx):
    """Run ui_check.mjs once per harness run; (json, None) or (None, skip reason)."""
    if "ui_json" in ctx.notes:
        return ctx.notes["ui_json"]
    node = shutil.which("node")
    script = os.path.join(os.path.dirname(__file__), "..", "ui_check.mjs")
    if not node or not os.path.exists(script):
        ctx.notes["ui_json"] = (None, "需要 node 與 playwright；不可用，靜態檢查見 G7-007/008")
        return ctx.notes["ui_json"]
    if not ctx.has("acl_mt_a"):
        ctx.notes["ui_json"] = (None, "缺 acl_mt_a 憑證")
        return ctx.notes["ui_json"]
    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"),
               UI_BASE=ctx.base, UI_USER="acl_mt_a", UI_PASS=ctx.creds["acl_mt_a"], UI_BASE_PX=str(BASE_PX), UI_INSECURE="" if ctx.verify else "1")
    try:
        p = subprocess.run([node, script], env=env, capture_output=True, text=True, timeout=180)
        j = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        ctx.notes["ui_json"] = (None, f"ui_check 無有效輸出（node/playwright 不可用？）：{type(e).__name__}")
        return ctx.notes["ui_json"]
    ctx.notes["ui_json"] = (None, "瀏覽器檢查無法執行：" + str(j["error"])[:120]) if j.get("error") else (j, None)
    return ctx.notes["ui_json"]


# ------------------------------------------------------------------ assistant name / subtitle / legacy names (suite 1.3.0)
LEGACY_RX = re.compile(r"Digital Employee|數位員工|Digital Lab Technologist|OpenELIS Clinical Assistant|OpenELIS 臨床檢驗助理|Clinical Assistant|臨床檢驗助理", re.I)
_INJECT = re.compile(r"<!--\s*astai-digital-mt-rename:begin.*?astai-digital-mt-rename:end\s*-->", re.S)   # the digital-mt-rename injection NAMES old strings to replace them: not a user-visible string
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_REF = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9_.\-]{3,160}\.(?:js|css)\b")


def _served_bundle(ctx, limit=160):
    """index.html + the transitive closure of the JS/CSS it loads, fetched over HTTP (cached).  Returns {path: text}."""
    if "bundle" in ctx.notes:
        return ctx.notes["bundle"]
    a = ctx.anon()
    html = a.get("/").text
    files = {"/": _COMMENT.sub("", _INJECT.sub("", html))}
    todo = [m for m in re.findall(r"(?:src|href)=[\"'](/assets/[^\"'?]+\.(?:js|css))", html)]
    seen = set(todo)
    while todo and len(files) < limit:
        path = todo.pop()
        r = a.get(path)
        if r.status_code != 200:
            continue
        files[path] = r.text
        for name in set(_REF.findall(r.text)):
            q = "/assets/" + name
            if q not in seen and name != path.rsplit("/", 1)[-1]:
                seen.add(q); todo.append(q)
    ctx.notes["bundle"] = files
    return files


@case("G7-007", "G7", "站台實際送出的 bundle（index.html＋載入的 JS/CSS 閉包）無舊助理名稱、無 widget 標題下 subtitle 字串", "0 命中", "medium")
def no_legacy_in_bundle(ctx):
    files = _served_bundle(ctx)
    if len(files) <= 1:
        return S("首頁沒有引用 /assets/ 的 JS/CSS（mock 或非 SPA）；不適用")
    hits = []
    for path, text in files.items():
        for m in LEGACY_RX.finditer(text):
            hits.append(f"{path}: {m.group(0)}")
    return check(not hits, f"掃描 {len(files)} 個檔案（index.html 的改名注入區塊與 HTML 註解不計），舊名稱與 subtitle 字串 0 命中", f"{len(hits)} 處", hits[:5])


@case("G7-008", "G7", "bundle 內含新名稱「數位醫檢師」與 \"Digital MT\"（widget 標題）", "兩者皆有", "medium")
def new_name_in_bundle(ctx):
    files = _served_bundle(ctx)
    if len(files) <= 1:
        return S("首頁沒有引用 /assets/ 的 JS/CSS；不適用")
    blob = "\n".join(files.values())
    miss = [n for n in ("數位醫檢師", "Digital MT") if n not in blob]
    return check(not miss, "bundle 含「數位醫檢師」與 Digital MT", f"缺少：{miss}")


@case("G7-009", "G7", "瀏覽器 DOM：開啟 widget — 標題為「數位醫檢師」／「Digital MT」、標題下無 subtitle、widget DOM（文字與 aria-label／title／placeholder）無舊名稱", "標題正確、無 subtitle、0 舊名", "medium")
def widget_dom(ctx):
    j, why = _browser_json(ctx)
    if j is None:
        return S(why)
    w = j.get("widget")
    if not w:
        return S("ui_check 未回報 widget 區塊（舊版 ui_check 或 launcher 未出現）")
    errs = []
    if w.get("title_en") != "Digital MT":
        errs.append(f"英文標題={w.get('title_en')!r}")
    if w.get("title_zh") != "數位醫檢師":
        errs.append(f"中文標題={w.get('title_zh')!r}")
    if w.get("subtitle"):
        errs.append(f"標題下有 subtitle：{w.get('subtitle')!r}")
    if w.get("legacy"):
        errs.append(f"DOM 舊名稱：{w.get('legacy')[:3]}")
    return check(not errs, f"英文={w.get('title_en')}／中文={w.get('title_zh')}，無 subtitle，DOM 舊名稱 0 命中", "；".join(errs))
