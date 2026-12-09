#!/usr/bin/env bash
# 在 Mac mini 的 ~/astai-trial 執行：把 widget UI 的 delta 套進 fe-dist（bind mount，不需重啟任何容器）。
#   ./apply_widget_ui.sh            套用
#   DRY_RUN=1 ./apply_widget_ui.sh  只顯示會做什麼
# 環境變數：TARGET（預設 ~/astai-trial/fe-dist）、BACKUP_ROOT（預設 $TARGET 的上層/backups）
# 做法：
#   1) 驗證包內檔案 sha256；2) 時間戳備份整個 fe-dist 到 backups/；
#   3) 把新檔（assets/*.js、*.css，必要時 remoteEntry/manifest）複製進 fe-dist（舊檔不刪、已存在且相同則略過）；
#   4) 只在現有 index.html 內依 rename_map.tsv 把舊的 hashed 檔名換成新檔名（Google 登入等其他注入原封不動）；
#   5) 檢查 index.html 引用的每個本機檔案都存在、Google 注入行數沒變。
# 冪等：已套用過則顯示 already applied 並不再備份。不讀、不印任何機密。
set -eu
PKG="$(cd "$(dirname "$0")" && pwd)"
TARGET="${TARGET:-$HOME/astai-trial/fe-dist}"
TARGET="${TARGET%/}"
BACKUP_ROOT="${BACKUP_ROOT:-$(dirname "$TARGET")/backups}"
INDEX="$TARGET/index.html"
MAP="$PKG/rename_map.tsv"
DRY="${DRY_RUN:-0}"

[ -f "$INDEX" ] || { echo "找不到 $INDEX" >&2; exit 2; }
[ -f "$MAP" ] && [ -d "$PKG/files" ] || { echo "包內缺 rename_map.tsv 或 files/" >&2; exit 2; }
if command -v sha256sum >/dev/null 2>&1; then SHA() { sha256sum "$1" | cut -d' ' -f1; }; else SHA() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi

echo "== 驗證包內檔案 sha256"
bad=0
while read -r sum rel; do
  [ "$(SHA "$PKG/$rel")" = "$sum" ] || { echo "  sha256 不符：$rel" >&2; bad=1; }
done < "$PKG/SHA256SUMS"
[ "$bad" = 0 ] || exit 3
echo "   OK（$(wc -l < "$PKG/SHA256SUMS" | tr -d ' ') 個檔案）"

# 需要做的事
need_copy=0
while IFS= read -r -d '' f; do
  rel="${f#"$PKG/files/"}"
  if [ ! -f "$TARGET/$rel" ] || ! cmp -s "$f" "$TARGET/$rel"; then need_copy=$((need_copy+1)); fi
done < <(find "$PKG/files" -type f -print0)
need_sub=0
while IFS="$(printf '\t')" read -r old new; do
  [ -n "$old" ] || continue
  grep -qF "/assets/$old" "$INDEX" && need_sub=$((need_sub+1)) || true
done < "$MAP"
echo "== 待複製 $need_copy 個檔案；index.html 待替換 $need_sub 個舊檔名"
if [ "$need_copy" = 0 ] && [ "$need_sub" = 0 ]; then echo "already applied（無需變更，未備份）"; exit 0; fi
[ "$DRY" = 1 ] && { echo "DRY_RUN=1：未做任何變更"; exit 0; }

TS="$(date +%Y%m%d-%H%M%S)"
BK="$BACKUP_ROOT/fe-dist.widget-ui.$TS"
mkdir -p "$BACKUP_ROOT"
cp -Rp "$TARGET" "$BK"
echo "$BK" > "$BACKUP_ROOT/.last_widget_ui_backup"
echo "== 已備份 → $BK"

: > "$BK/.added_by_widget_ui"
while IFS= read -r -d '' f; do
  rel="${f#"$PKG/files/"}"
  if [ ! -f "$TARGET/$rel" ]; then echo "$rel" >> "$BK/.added_by_widget_ui"; fi
  if [ ! -f "$TARGET/$rel" ] || ! cmp -s "$f" "$TARGET/$rel"; then
    mkdir -p "$(dirname "$TARGET/$rel")"; cp -p "$f" "$TARGET/$rel"
  fi
done < <(find "$PKG/files" -type f -print0)

g_before=$(grep -c 'astai-google-login' "$INDEX" || true)
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
cp "$INDEX" "$TMP"
while IFS="$(printf '\t')" read -r old new; do
  [ -n "$old" ] || continue
  o_esc=$(printf '%s' "$old" | sed 's/[.[\*^$/#]/\\&/g')
  sed "s#/assets/$o_esc#/assets/$new#g" "$TMP" > "$TMP.n" && mv "$TMP.n" "$TMP"
done < "$MAP"
cat "$TMP" > "$INDEX"   # 保留 index.html 的 inode / 權限（bind mount 友善）
g_after=$(grep -c 'astai-google-login' "$INDEX" || true)

echo "== 檢查 index.html 引用的本機檔案"
missing=0
for ref in $(grep -oE '(src|href)="/[^"]+"' "$INDEX" | sed -E 's/^(src|href)="//; s/"$//' | sort -u); do
  p="${ref%%\?*}"
  case "$p" in //*) continue;; esac
  [ -e "$TARGET$p" ] || { echo "  缺檔：$p" >&2; missing=$((missing+1)); }
done
echo "   缺檔 $missing 個；Google 登入注入行 $g_before → $g_after"
if [ "$missing" != 0 ] || [ "$g_before" != "$g_after" ]; then
  echo "檢查失敗；請執行 ./rollback_widget_ui.sh 還原（備份：$BK）" >&2; exit 4
fi
echo "完成。請強制重新整理瀏覽器（Cmd+Shift+R）；若有 Cloudflare 快取，index.html 與 assets 為新檔名不受影響。"
