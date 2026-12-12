# deploy-hide-model-1212_v1（fix/hide-model-info-1212 @__COMMIT__）

Mac mini（`~/astai-trial`，目前＝ui-1211 v3 已套用、`ACL_MFA=off`）用的更新包。操作步驟見 `RUNBOOK.md`。

- **前端**：數位醫檢師設定頁只顯示「AI 助理：已連線／離線」與角色；模型、供應商、隱私模式只有管理員看得到。
- **後端**（`de-service/app`）：使用者端 API 不再帶模型／供應商／隱私模式欄位；完整資訊移到管理員專用端點；`/docs`、`/redoc`、`/openapi.json` 關閉；詢問助理本身（模型、system prompt、工具…）一律固定拒答；模型回覆送出前再檢查一次。
- **輸出端檢查模式**：包的預設＝`enforce`（攔下改拒答）。要先觀察不攔截，用 `disclosure-mode.sh shadow`（不重建映像，不改任何 env／compose 檔）。
- **不動**：`.env`／所有 env 檔、所有既有 compose 檔（含 `compose.owasp-1211.yml`、`compose.mfa-1211.yml`）、gateway、proxy、`ACL_MFA`／`ACL_MFA_KEY`。
- **資料庫**：驗證時建立兩個合成帳號（`hm1212_t1`、`hm1212_adm`），驗完刪除；它們的稽核紀錄（append-only）會留下。
- **檔案**：`apply.sh`（`DRY_RUN=1` 只讀預檢）、`start.sh`／`wait.sh`（背景執行與等待）、`rollback-hide-model-1212.sh`（一行回滾）、`disclosure-mode.sh`（shadow／enforce 切換；apply 會把後兩支複製到 `~/astai-trial/`）、`lib/`、`payload/`。
