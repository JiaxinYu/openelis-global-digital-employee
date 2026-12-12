#!/usr/bin/env bash
# 強制 OE 介面預設英文：在 fe-dist/index.html 主程式前插入 script：首次造訪把 localStorage.locale 設為 en（之後保留使用者在 Select Locale 的選擇）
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
import os, re
p = os.path.join(os.environ["TRIAL_DIR"], "fe-dist", "index.html")
s = open(p, encoding="utf-8").read()
script = '''    <!-- oe-full：OE 介面「預設」語言為英文（不看瀏覽器語言）。前端啟動時讀 localStorage.locale || navigator.language，
         所以只在「第一次造訪」（尚無 locale_default_applied 標記）時把 locale 設為 en；之後使用者用 Select Locale 選的語言要保留（重新整理不被蓋回英文）。
         數位醫檢師 Widget 沒有自己的語言設定，直接跟隨 OE 的 locale。 -->
    <script>
      (function () {
        try {
          if (!localStorage.getItem("locale_default_applied")) {
            localStorage.setItem("locale", "en");
            localStorage.setItem("locale_default_applied", "1");
          }
        } catch (e) {}
      })();
    </script>
'''
if "locale_default_applied" in s:
    pass
else:
    # upgrade the older unconditional block (forced en on every load) if present
    old = re.compile(r"    <!-- oe-full[^\n]*?OE 介面預設語言強制英文.*?</script>\n", re.S)
    if old.search(s):
        s = old.sub(lambda m: script, s, count=1)
    else:
        assert '    <script type="module"' in s
        s = s.replace('    <script type="module"', script + '    <script type="module"', 1)
    open(p, "w", encoding="utf-8").write(s)
PY
log "locale_en.sh: fe-dist/index.html sets localStorage.locale=en on first visit only"
