# RUNBOOK — deploy-ui-1211_v3（Mac mini，~/astai-trial）

版本：feat/ui-1211 @__COMMIT__。所有指令皆 `/bin/bash`（macOS bash 3.2 相容）；全程只用合成資料，不印任何機密。
包只改「前端 widget」與「DE api / de-bridge 程式」；`.env`、compose 檔（含 owasp／mfa 兩個 overlay）、gateway、proxy、DB、`ACL_MFA` 一律不動（apply 結束時會逐項以 sha256 比對確認）。

## 0. 前提（Mac 現況）
- 已部署 MFA 版 10ef989（＝main dc45190 內容），`compose.owasp-1211.yml` 與 `compose.mfa-1211.yml` 都在執行中的 compose 檔清單內；`ACL_MFA=off`。
- 容器：`oe-full-access-gateway-1`、`oe-full-digital-employee-api-1`、`oe-full-de-bridge-1`、`oe-full-frontend.openelis.org-1`、`oe-full-db.openelis.org-1` 皆在跑（名稱不同時以環境變數覆寫，見 apply.sh 標頭）。
- 前端由 `~/astai-trial/fe-dist` 提供（bind mount）。若前端容器掛的是已被改名的舊目錄（inode 過期），apply 會在更新檔案後自動重建前端容器並 reload proxy。

## 1. Mac 呼叫計畫（≤3 次）
1. **operator：CopyFromBox** `deploy-ui-1211_v3.tgz` ＋ `deploy-ui-1211_v3.tgz.sha256` → `/Users/lumi_macmini/`
2. **一個 shell**（驗 sha、解包、dry-run、背景 apply、等 240 秒）：
```bash
cd ~ && echo "<SHA256>  deploy-ui-1211_v3.tgz" | shasum -a 256 -c - && tar xzf deploy-ui-1211_v3.tgz && DRY_RUN=1 /bin/bash deploy-ui-1211_v3/apply.sh && /bin/bash deploy-ui-1211_v3/start.sh && /bin/bash deploy-ui-1211_v3/wait.sh 240
```
3. 仍在跑才需要：`/bin/bash ~/deploy-ui-1211_v3/wait.sh 600`

`<SHA256>` ＝ `deploy-ui-1211_v3.tgz.sha256` 內容（交付時已填在 DONE4.md）。`shasum -c` 失敗（FAILED）→ 整串指令在第一步停止，不會解包。
dry-run 非 OK（STOP）→ `&&` 串列在此停止，什麼都沒改。

## 2. 預期輸出
dry-run（只讀；唯一寫入的是結果檔 `~/astai-trial/logs/ui_1211_dryrun.json`）最後幾行：
```
[ui]   PASS  compose stack reproduced from the container labels (project=...)
[ui]   PASS  overlay compose.owasp-1211.yml is part of the running stack
[ui]   PASS  overlay compose.mfa-1211.yml is part of the running stack
[ui]   PASS  gateway ACL_MFA=off (kept as is)
[ui] PLAN: ...
[ui] DRY_RUN RESULT: OK - nothing was modified (dry-run temp files removed)
```
apply（start.sh → wait.sh）成功時：
```
[ui] == lock / preflight / backup / build DE image / front end: add assets, swap refs / DE tree, de_bridge.py, image / recreate DE api + de-bridge / verify / done
[ui]   PASS  built DE image has the locale -> reply language code (French (fr) arm64)
[ui]   PASS  front URL serves the new index.html ...
[ui]   PASS  env files, compose files (incl. owasp + mfa overlays), acl/, nginx stages, nginx-full.conf unchanged (sha256)
[ui]   PASS  gateway ACL_MFA unchanged (off)
[ui] RESULT: OK  (ui-1211 deployed; backup ...; rollback: /bin/bash ~/astai-trial/rollback-ui-1211.sh)
[wait] result JSON summary: status=ok rolled_back=False ... checks: N PASS / 0 FAIL ; ACL_MFA before=off after=off
```
耗時：DE 映像沿用 layer cache 約 1–3 分鐘；若 cache 已被清掉會重新下載套件（需網路，arm64 hash 未確認），可能更久，`wait.sh 600` 續等。

## 3. 完成後
- 瀏覽器強制重新整理（Cmd+Shift+R）。看到：header 深色毛玻璃、`Aa` 字體選單、無翻譯鈕；用 OpenELIS 右上 Select Locale 切語言，widget 跟著變；關閉再開＝新對話。
- 啟動鈕（launcher_v1）：收合時右下角是頭像圓形縮圖，外圈綠環＝Digital MT 後端已連線（離線＝灰環＋頭像變暗去色），右上紅色數字＝未讀通知；點一下展開。展開後右下角**沒有**浮動 X 圓鈕，視窗貼齊右下 24px，關閉用 header 右上的 X（或焦點在視窗內時按 Esc）。連線狀態每 30 秒檢查一次（離線時每 10 秒），所以後端剛中斷時綠環最多約 30 秒後才變灰。
- **離線顏色（v3）**：後端離線時，header 標題旁的狀態點是**灰色**（與收合時的灰環同色，不再是橘色），離線橫幅為淺灰底＋灰線；在線時狀態點與環都是綠色。
- 結果檔：`~/astai-trial/logs/ui_1211_result.json`（`status`＝`ok`；start.sh 啟動時會把上一次的結果檔改名為 `ui_1211_result.prev.json`）；log：`~/astai-trial/logs/ui_1211_<時間>.log`。

## 4. STOP 表（apply 在「沒改任何東西」前停止；`status=stopped_nothing_changed`，結束碼 2）
| STOP 訊息 | 意思 / 處理 |
|---|---|
| `package file(s) do not match MANIFEST.sha256` | 解包不完整或被改過；重新傳檔 |
| `docker is not reachable` / `container ... is not running` | OrbStack 或容器沒起來；先 `docker ps` 檢查，起來後重跑 |
| `overlay compose.owasp-1211.yml / compose.mfa-1211.yml is NOT in the running compose stack` | Mac 不是預期的 MFA 狀態；**不要硬套**，回報 |
| `DE api / de-bridge not healthy before the change` | 先修好再套 |
| `frontend container ... has no bind mount on /usr/share/nginx/html` / `fe-dist ... missing` | 前端不是由 fe-dist 提供；回報 |
| `DE oe_audit spool has N line(s)` | DE 稽核暫存尚未清空；等幾分鐘重跑（避免重建時遺失） |
| `oe_audit chain is not OK before the change` | 稽核鏈異常；不要套，回報 |
| `less than 3 GB free` | 清磁碟 |
| `front URL ... answers 'NNN' (want 200)` | 站台本來就不正常；先修 |
| `deploy lock ... busy` | 另一個部署在跑（`~/astai-trial/.deploy.lock`）；apply 一開始就先取鎖（取得後才讀取現況），每 10 秒重試最多 10 分鐘，仍忙就 STOP。確認沒有其他部署在跑、鎖是殘留的，才可手動 `rm -rf ~/astai-trial/.deploy.lock` |
| `interrupted by a signal` | 切換前收到中斷訊號（Ctrl-C／kill）；什麼都沒改，重跑即可。切換中收到訊號則走第 5 節自動回滾 |
| `DE image build failed` | 映像建置失敗（網路／lock）；**尚未切換任何東西**，log 在 `backups/ui-1211-<ts>/build_de.log` |
| `ALREADY APPLIED` | 此前端 build 已在 fe-dist；要重做請 `FORCE_AGAIN=1` |

## 5. 失敗自動回滾
進入切換階段後任何關鍵步驟失敗（複製檔案、compose up、健康檢查、驗證不過）或收到中斷訊號（INT／TERM）→ apply 自動呼叫 `rollback-ui-1211.sh`：還原 de-service 樹、`de_bridge.py`（原地）、DE 映像標籤、fe-dist 的 `index.html`／`remoteEntry`（原地）並刪除本包新增的 assets、重建 DE api + bridge；`.env`／compose／gateway／DB 本來就沒動。
所有 compose 重建（apply 與 rollback 皆同）都使用「執行中 gateway 容器標籤記錄的那一組 compose 檔與 env 檔」，其中必含 `compose.owasp-1211.yml` 與 `compose.mfa-1211.yml`（預檢沒看到這兩個就 STOP；重建後再檢查新容器的標籤仍含兩者）。
備份完成但尚未切換就停止（映像建置失敗、切換前被中斷）時：`backups/ui-1211-latest` 會指回前一次備份（沒有就移除），避免之後誤用一份「沒有東西可回滾」的備份。
結果：log 末行 `RESULT: rolled_back (<原因>)`、結果檔 `status=rolled_back`（結束碼 3）。`status=rollback_failed`（結束碼 4）→ 手動執行第 6 節並回報。

## 6. 手動回滾（一行）
```bash
/bin/bash ~/astai-trial/rollback-ui-1211.sh
```
預設回到最新備份（`~/astai-trial/backups/ui-1211-latest`）；也可指定 `.../backups/ui-1211-<時間>`。成功時最後一行 `ROLLBACK OK`，並列出各項還原驗證（映像、index.html、de_bridge.py、env 鍵集合、gateway 容器 id 不變、DE /health、首頁 200）。
回滾後同樣請瀏覽器強制重新整理。

## 7. 注意
- 本包＝v3（v2 的全部內容＋離線顏色統一為灰）。舊包 `deploy-ui-1211.tgz`（v1，sha256 718a3e7e…）與 `deploy-ui-1211_v2.tgz`（sha256 47e25c28…）**請勿混用 sha**；不需要先套 v1／v2（v2 只複製到 Mac、沒有執行過）。若 Mac 已套過 v1 或 v2：v3 可直接套，備份的是當時狀態，`rollback-ui-1211.sh` 會回到該狀態（要回到 MFA 原狀再指定更早那次的備份目錄）。
- MFA：`ACL_MFA` 維持 `off`；包不讀取、不修改 `ACL_MFA_KEY`（只比對整份 env 檔的 sha256 前後相同，不顯示內容）。
- 語言預設英文的 script：若 fe-dist 的 index.html 內有舊的「每次載入都強制 locale=en」區塊，會改為「只在首次造訪設定」（讓 Select Locale 的選擇在重新整理後保留）；沒有該區塊則不動。
- 未能在 box 驗證：Mac arm64 實機建置、OrbStack、macOS 工具與 bash 3.2 完整實跑（僅語法檢查）、Mac 前端是否確實由 fe-dist 提供。
