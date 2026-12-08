#!/bin/bash
# 產生 out/astai-zh-tw-locale-v1.tar.gz（內含 zh-tw-locale-pkg/）。在 repo 內執行（box / CI 皆可，不需網路）。
# 已存在同名檔案時不覆寫（版本號規則）：請改 PKG_VERSION 或先自行移走舊檔。
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
VER="${PKG_VERSION:-v1}"
OUT="${OUT_DIR:-$HERE/out}"
STAGE="$OUT/stage-$VER/zh-tw-locale-pkg"
TAR="$OUT/astai-zh-tw-locale-$VER.tar.gz"
if command -v sha256sum >/dev/null 2>&1; then SHA() { sha256sum "$1" | cut -d' ' -f1; }; else SHA() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi
[ ! -e "$TAR" ] || { echo "已存在 $TAR（不覆寫）。請改 PKG_VERSION 或移走舊檔。" >&2; exit 2; }
rm -rf "$OUT/stage-$VER"
mkdir -p "$STAGE/files/assets" "$STAGE/sql"
JSON="$REPO/frontend/src/languages/zh_TW.json"
[ -f "$JSON" ] || { echo "缺 $JSON（先執行 scripts/i18n/build_zh_tw.py）" >&2; exit 2; }

# 1) chunk：export default {...}（index.js 用 mod.default ?? mod）；檔名含內容 hash 前 10 碼
python3 - "$JSON" "$STAGE/files/assets" <<'PY'
import hashlib, json, sys, os
src, outdir = sys.argv[1], sys.argv[2]
obj = json.load(open(src, encoding="utf-8"))
body = "export default " + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + ";\n"
h = hashlib.sha256(body.encode("utf-8")).hexdigest()[:10]
name = "messages-zh_TW-%s.js" % h
open(os.path.join(outdir, name), "w", encoding="utf-8").write(body)
print(name)
PY
# 2) SQL
cp "$HERE/supported_locale.sql" "$STAGE/sql/supported_locale.sql"
python3 "$HERE/gen_sql.py" "$HERE/data/backend_zh_TW_v1.json" "$STAGE/sql/localization_zh.sql"
# 3) snippets / scripts / README
cp "$HERE/templates/snippet_a.html" "$STAGE/snippet_a.html"
cp "$HERE/templates/snippet_b.html" "$STAGE/snippet_b.html"
cp "$HERE/apply_zh_tw.sh" "$HERE/rollback_zh_tw.sh" "$HERE/common.sh" "$STAGE/"
cp "$HERE/README_zh.md" "$STAGE/README_zh.md"
chmod +x "$STAGE/apply_zh_tw.sh" "$STAGE/rollback_zh_tw.sh"
# 4) SHA256SUMS（不含自己與 MANIFEST）
( cd "$STAGE" && find . -type f ! -name SHA256SUMS ! -name MANIFEST.txt | sed 's#^\./##' | sort | while IFS= read -r f; do echo "$(SHA "$f")  $f"; done > SHA256SUMS )
# 5) MANIFEST
{
  echo "astai-zh-tw-locale $VER"
  echo "git: $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)（$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)）"
  echo "zh_TW.json sha256: $(SHA "$JSON")"
  echo "keys: $(python3 -c "import json,sys;print(len(json.load(open(sys.argv[1],encoding='utf-8'))))" "$JSON")"
  echo "--- 檔案 ---"
  cat "$STAGE/SHA256SUMS"
} > "$STAGE/MANIFEST.txt"
( cd "$OUT/stage-$VER" && tar czf "$TAR" zh-tw-locale-pkg )
echo "已產生 $TAR"
echo "tar sha256: $(SHA "$TAR")"
