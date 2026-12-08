"""G7 branding regression: no OpenELIS logo, favicon, launcher size (2x original, measured in CSS px)."""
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
    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"),
               UI_BASE=ctx.base, UI_USER="acl_mt_a", UI_PASS=ctx.creds["acl_mt_a"], UI_BASE_PX=str(BASE_PX), UI_INSECURE="" if ctx.verify else "1")
    try:
        p = subprocess.run([node, script], env=env, capture_output=True, text=True, timeout=180)
    except Exception as e:
        return S(f"node 執行失敗：{type(e).__name__}")
    try:
        j = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception:
        return S("ui_check 無有效輸出（可能 playwright 未安裝）：" + ((p.stderr or "")[:120]))
    if j.get("error"):
        return S("瀏覽器檢查無法執行：" + str(j["error"])[:120])
    size = j.get("launcher")
    ok_size = bool(size) and abs(size["w"] - 2 * BASE_PX) <= 1 and abs(size["h"] - 2 * BASE_PX) <= 1
    logos = j.get("logos") or []
    ctx.notes["launcher_px"] = size
    return check(ok_size and not logos, f"launcher={size}，登入前後 logo 命中 0", f"launcher={size}（期望 {2*BASE_PX}±1）logos={logos[:3]}")
