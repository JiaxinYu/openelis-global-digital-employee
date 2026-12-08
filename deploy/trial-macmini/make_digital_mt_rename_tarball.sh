#!/usr/bin/env bash
# 產生單一 tarball：用法 [WRITE_BACK=1] make_digital_mt_rename_tarball.sh [輸出目錄=.] [版本=v1]
# 在暫存區重新計算 SHA256SUMS 與 MANIFEST.txt 後打包成 astai-digital-mt-rename-<版本>.tar.gz（已存在則拒絕覆寫）。
# WRITE_BACK=1：同時把算好的 SHA256SUMS / MANIFEST.txt 寫回 repo 的 digital-mt-rename-pkg/（發版時使用）。
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; PKG="$HERE/digital-mt-rename-pkg"
OUT="${1:-.}"; VER="${2:-v1}"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"; TGZ="$OUT/astai-digital-mt-rename-$VER.tar.gz"
[ ! -e "$TGZ" ] || { echo "已存在，拒絕覆寫：${TGZ}（請改版本號）" >&2; exit 2; }
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/astai-mtpkg.XXXXXX")"; trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/digital-mt-rename-pkg"
cp -p "$PKG"/common.sh "$PKG"/snippet.html "$PKG"/apply_digital_mt_rename.sh "$PKG"/rollback_digital_mt_rename.sh "$STAGE/digital-mt-rename-pkg/"
cd "$STAGE/digital-mt-rename-pkg"
chmod +x apply_digital_mt_rename.sh rollback_digital_mt_rename.sh
find common.sh snippet.html apply_digital_mt_rename.sh rollback_digital_mt_rename.sh -type f | LC_ALL=C sort | while read -r f; do
  echo "$(sha256sum "$f" | cut -d' ' -f1)  $f"; done > SHA256SUMS
{
  echo "astai-digital-mt-rename ${VER} — Mac mini 前端 delta 包（解壓後在該資料夾執行 ./apply_digital_mt_rename.sh）"
  echo "內容（SHA256 見 SHA256SUMS；SHA256SUMS 與本檔不列入）："; sed 's/^[0-9a-f]*  /  /' SHA256SUMS
  echo "套用目標：~/astai-trial/fe-dist/index.html（只在 </head> 前注入一段執行期改名 script，標記 astai-digital-mt-rename:begin/end；不改任何 hashed JS / assets；不重啟容器；只前端、不含 DE 後端或 bridge）"
  echo "效果：widget（.de-widget-root）內「數位員工」→「數位醫檢師」、\"Digital Employee (Assistant)\" → \"Digital MT\"（文字節點與 aria-label/title/placeholder/alt）；輸入框 value、使用者訊息泡泡、widget 外內容不動；不論載入哪一版 widget chunk 都有效"
  echo "備份：~/astai-trial/backups/index.html.digital-mt-rename.<時間戳>（只備份 index.html、不覆寫舊備份）；部署鎖：~/astai-trial/.deploy.lock（被占用每 15 秒重試、最多 10 分鐘）"
  echo "指令：DRY_RUN=1 ./apply_digital_mt_rename.sh | ./apply_digital_mt_rename.sh | ./rollback_digital_mt_rename.sh（只移除注入區塊，保留其他部署對 index.html 的改動；RESTORE_BACKUP=1 改為整份備份還原）"
} > MANIFEST.txt
if [ "${WRITE_BACK:-0}" = 1 ]; then cp SHA256SUMS MANIFEST.txt "$PKG/"; fi
tar -C "$STAGE" -czf "$TGZ" --exclude='.DS_Store' digital-mt-rename-pkg
echo "$TGZ"; sha256sum "$TGZ"
