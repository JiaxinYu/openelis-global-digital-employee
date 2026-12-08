#!/usr/bin/env bash
# 登入頁「Notice: Access to this service is for authorized personnel only…」聲明移除（2026-12-08 依家鑫要求）。
# Mac mini 上的做法：
#   1) 把 fe-dist 各語言 chunk 裡的 login.notice.message 清空（`login.notice.message":``）
#   2) 在 fe-dist/index.html 注入下面這段隱藏 script 當保險（Cloudflare 邊緣快取了舊版 Layout chunk，裡面還有預設英文字串）
# 本腳本只做第 2) 步：只比對聲明本身的文字再隱藏，不影響其他元素。冪等（已注入就不再加）。
set -eu
D="$(cd "$(dirname "$0")" && pwd)"
INDEX="${1:-$D/fe-dist/index.html}"
[ -f "$INDEX" ] || { echo "找不到 $INDEX（請先把前端 build 產物放到 fe-dist/）" >&2; exit 2; }
BLOCK_FILE="$(mktemp)"; trap 'rm -f "$BLOCK_FILE"' EXIT
cat > "$BLOCK_FILE" <<'BLOCK'
    <!-- astai-hide-login-notice：隱藏登入頁 logo 下方的 "Notice: Access to this service…" 聲明（語言檔已清空；
         這段是保險：Cloudflare 邊緣快取了舊版 Layout chunk，裡面還有預設英文字串）。只比對聲明本身的文字，不影響其他元素。 -->
    <script>
      (function () {
        var re = /^\s*(Notice|Aviso|Avis|Pemberitahuan|Atenți|Lưu ý|注意)[:：]?\s*.{0,10}(Access to this service|El acceso a este servicio|L.accès à ce service|Akses ke layanan|Accesul la acest serviciu|Dịch vụ này|此服务)/i;
        function sweep() {
          var els = document.querySelectorAll(".oe-loginPageCenter div, .loginPageContent div");
          for (var i = 0; i < els.length; i++) {
            var el = els[i];
            if (el.children.length === 0 && el.textContent.length > 40 && re.test(el.textContent)) el.style.display = "none";
          }
        }
        new MutationObserver(sweep).observe(document.documentElement, { childList: true, subtree: true });
        document.addEventListener("DOMContentLoaded", sweep);
      })();
    </script>
BLOCK
python3 - "$INDEX" "$BLOCK_FILE" <<'PY'
import sys
idx, blk = sys.argv[1], sys.argv[2]
s = open(idx, encoding="utf-8").read()
b = open(blk, encoding="utf-8").read()
if "astai-hide-login-notice" in s:
    print("hide-login-notice script already present")
else:
    anchor = '    <script type="module"'
    assert anchor in s, "anchor not found"
    s = s.replace(anchor, b + anchor, 1)
    open(idx, "w", encoding="utf-8").write(s)
    print("hide-login-notice script injected")
PY
