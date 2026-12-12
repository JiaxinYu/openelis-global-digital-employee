# deploy-ui-1211_v3（feat/ui-1211 @__COMMIT__）

Mac mini（~/astai-trial，目前＝MFA 版 10ef989、ACL_MFA=off）用的 UI 更新包。內容與操作步驟見 `RUNBOOK.md`。

- 前端：Digital MT widget 跟隨 OpenELIS 語言（en/fr/es/zh/id）、無翻譯鈕、每次開啟＝新對話、Aa 字體 4 檔（預設「大」）、B 版深色毛玻璃 header/tabs；**啟動鈕 launcher_v1**：展開時右下角不再有浮動 X 圓鈕（關閉靠 header 的 X 或 Esc）、收合時為頭像縮圖＋紅色未讀 badge、外圈連線環（綠＝已連線、灰＋頭像去色＝離線）；**v3：離線顏色統一為灰色**——header 的離線點（原橘色）與離線橫幅的強調線改為與啟動鈕離線環相同的灰（#8e8e93），在線仍為綠。
- 後端：`de-service/app` 與 `de_bridge.py`（OpenELIS locale → LLM 回覆語言）。
- 不動：`.env`／所有 env 檔、所有 compose 檔（含 `compose.owasp-1211.yml`、`compose.mfa-1211.yml`）、gateway、proxy、DB、`ACL_MFA`／`ACL_MFA_KEY`。
- 檔案：`apply.sh`（`DRY_RUN=1` 只讀預檢）、`start.sh`／`wait.sh`（背景執行與等待）、`rollback-ui-1211.sh`（一行回滾；apply 會複製一份到 `~/astai-trial/`）、`lib/`、`payload/`。

- 與 v2 包（`deploy-ui-1211_v2.tgz`，sha256 47e25c28…7834）的差異：前端 payload（離線顏色統一為灰）、apply 多一項「離線點顏色＝離線環顏色」檢查、start.sh 會把上一次的結果檔改名為 `ui_1211_result.prev.json`。**不需要**先套 v1 或 v2（v2 只複製到 Mac、沒有執行過；可刪除或留著，解包目錄不同，互不影響）。若 Mac 已套過 v1／v2，v3 可直接再套（備份＝當時狀態，rollback 回到該狀態）。解包目錄為 `deploy-ui-1211_v3/`。
