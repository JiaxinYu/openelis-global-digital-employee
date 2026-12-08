#!/usr/bin/env bash
# 安裝 etunnel client（固定 1.7.56）並套用 oe-full 的兩個修正：
#  1) 回應的 Content-Length 改成實際送出的 body 長度（etunnel 會把 gzip 解壓後重新壓縮，大小會變 → 瀏覽器 ERR_CONTENT_LENGTH_MISMATCH）
#  2) 對本地服務的請求用 redirect: 'manual'，把 OE 的 302 原樣交給瀏覽器
set -eu
cd "$(dirname "$0")/etunnel"
npm install --no-audit --no-fund @easytunnel/et-sdk@1.7.56 >/dev/null
F=node_modules/@easytunnel/et-sdk/etunnel.js
if grep -q "oe-full patch" "$F"; then echo "etunnel patch already applied"; else patch -p1 --no-backup-if-mismatch "$F" < ../etunnel-oe-full.patch && echo "etunnel patch applied"; fi
