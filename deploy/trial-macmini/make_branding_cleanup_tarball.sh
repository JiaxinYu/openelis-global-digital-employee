#!/usr/bin/env bash
# 產生單一 tarball：用法 [WRITE_BACK=1] make_branding_cleanup_tarball.sh [輸出目錄=.] [版本=v2]
# 在暫存區重新計算 SHA256SUMS 與 MANIFEST.txt 後打包成 astai-branding-cleanup-<版本>.tar.gz（已存在則拒絕覆寫）。
# WRITE_BACK=1：同時把算好的 SHA256SUMS / MANIFEST.txt 寫回 repo 的 branding-cleanup-pkg/（發版時使用）。
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; PKG="$HERE/branding-cleanup-pkg"
OUT="${1:-.}"; VER="${2:-v2}"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"; TGZ="$OUT/astai-branding-cleanup-$VER.tar.gz"
[ ! -e "$TGZ" ] || { echo "已存在，拒絕覆寫：$TGZ（請改版本號）" >&2; exit 2; }
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/astai-brpkg.XXXXXX")"; trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/branding-cleanup-pkg"
cp -Rp "$PKG"/common.sh "$PKG"/snippet.html "$PKG"/apply_branding_cleanup.sh "$PKG"/rollback_branding_cleanup.sh "$PKG"/files "$PKG"/replace "$STAGE/branding-cleanup-pkg/"
cd "$STAGE/branding-cleanup-pkg"
chmod +x apply_branding_cleanup.sh rollback_branding_cleanup.sh
find common.sh snippet.html apply_branding_cleanup.sh rollback_branding_cleanup.sh files replace -type f | LC_ALL=C sort | while read -r f; do
  echo "$(sha256sum "$f" | cut -d' ' -f1)  $f"; done > SHA256SUMS
{
  echo "astai-branding-cleanup $VER — Mac mini delta 包（解壓後在該資料夾執行 ./apply_branding_cleanup.sh）"
  echo "內容（SHA256 見 SHA256SUMS）："; sed 's/^[0-9a-f]*  /  /' SHA256SUMS
  echo "套用目標：~/astai-trial/fe-dist（只改 index.html 局部 + 新增檔案 + 同名保底覆寫（replace/，目標存在才覆寫、原檔備份可 rollback）；不重啟容器；備份於 ~/astai-trial/backups/）"
  echo "指令：DRY_RUN=1 ./apply_branding_cleanup.sh | ./apply_branding_cleanup.sh | ./rollback_branding_cleanup.sh"
} > MANIFEST.txt
if [ "${WRITE_BACK:-0}" = 1 ]; then cp SHA256SUMS MANIFEST.txt "$PKG/"; fi
tar -C "$STAGE" -czf "$TGZ" --exclude='.DS_Store' branding-cleanup-pkg
echo "$TGZ"; sha256sum "$TGZ"
