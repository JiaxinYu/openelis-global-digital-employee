#!/usr/bin/env bash
# 在 fe-dist/index.html 主程式前注入數位員工 Widget 的執行期設定（冪等；start.sh 會呼叫，重 build fe-dist 後要再跑）：
#   window.__DE_DISABLE_SSE__ = true   公開網址（tunnelmole）不支援 SSE 長連線 → Widget 只用 30 秒輪詢取通知
# 設 DE_DISABLE_SSE=0 可改回「先試 SSE」（只建議本機直連 https://127.0.0.1:18443 時）。
set -eu
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$TRIAL_DIR"
if [ ! -f fe-dist/index.html ]; then
  echo "找不到 $TRIAL_DIR/fe-dist/index.html：請先 build 前端（見 README）" >&2
  exit 2
fi
DE_DISABLE_SSE="${DE_DISABLE_SSE:-1}" python3 - <<'PY'
import os, re
p = os.path.join(os.environ["TRIAL_DIR"], "fe-dist", "index.html")
s = open(p, encoding="utf-8").read()
val = "true" if os.environ.get("DE_DISABLE_SSE", "1") not in ("0", "false", "no", "off") else "false"
block = ('    <!-- oe-full:de-runtime-config（de_runtime_config.sh 產生）：公開網址不支援 SSE → Widget 只用輪詢 -->\n'
         f'    <script>window.__DE_DISABLE_SSE__ = {val};</script>\n')
s = re.sub(r'    <!-- oe-full:de-runtime-config.*?</script>\n', '', s, flags=re.S)
assert '    <script type="module"' in s
s = s.replace('    <script type="module"', block + '    <script type="module"', 1)
open(p, "w", encoding="utf-8").write(s)
print(f"window.__DE_DISABLE_SSE__ = {val}")
PY
log "de_runtime_config.sh: fe-dist/index.html Digital Employee runtime config injected"
