#!/usr/bin/env bash
# 強制 OE 介面預設英文：在 fe-dist/index.html 主程式前插入 script，把 localStorage.locale 設為 en
# （OE 前端啟動時用 localStorage.locale || navigator.language；OE 設定「default language locale」前端不會拿來當初始語言）。
# 冪等；start.sh 會呼叫。fe-dist 是前端 build 產物（gitignored），見 README「前端 build」。
set -eu
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR"
if [ ! -f fe-dist/index.html ]; then
  echo "找不到 $TRIAL_DIR/fe-dist/index.html：請先 build 前端（見 README）" >&2
  exit 2
fi
python3 - <<'PY'
import os
p = os.path.join(os.environ["TRIAL_DIR"], "fe-dist", "index.html")
s = open(p, encoding="utf-8").read()
script = '''    <!-- oe-full：OE 介面預設語言強制英文（不看瀏覽器語言）。前端啟動時讀 localStorage.locale || navigator.language，
         所以在主程式載入前把 locale 設為 en。數位員工 Widget 用自己的 de_locale，不受影響。 -->
    <script>
      (function () {
        try { localStorage.setItem("locale", "en"); } catch (e) {}
      })();
    </script>
'''
if 'localStorage.setItem("locale", "en")' not in s:
    assert '    <script type="module"' in s
    s = s.replace('    <script type="module"', script + '    <script type="module"', 1)
    open(p, "w", encoding="utf-8").write(s)
PY
log "locale_en.sh: fe-dist/index.html forces localStorage.locale=en before app loads"
