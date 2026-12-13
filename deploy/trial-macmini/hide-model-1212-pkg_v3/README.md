# deploy-hide-model-1212_v3（fix/hide-model-info-1212 @__COMMIT__）

Mac mini（`~/astai-trial`，目前＝ui-1211 v3 已套用、`ACL_MFA=off`）用的更新包。操作步驟見 `RUNBOOK.md`。

- **前端**：數位醫檢師設定頁只顯示「AI 助理：已連線／離線」與角色；模型、供應商、隱私模式只有管理員看得到。
- **後端**（`de-service/app`）：使用者端 API 不再帶模型／供應商／隱私模式欄位；完整資訊移到管理員專用端點；`/docs`、`/redoc`、`/openapi.json` 關閉；詢問助理本身（模型、system prompt、工具…）一律固定拒答；模型回覆送出前再檢查一次。
- **檢查模式**：包的預設＝`enforce`（輸入端固定拒答＋輸出端攔下）。**家鑫決定直接 enforce，不做 shadow 觀察期**；`disclosure-mode.sh shadow`（輸入端與輸出端一起切成只記錄；不重建映像，不改任何 env／compose 檔）保留作診斷／緊急放寬用。
- **不動**：`.env`／所有 env 檔、所有既有 compose 檔（含 `compose.owasp-1211.yml`、`compose.mfa-1211.yml`）、gateway、proxy、`ACL_MFA`／`ACL_MFA_KEY`。
- **資料庫**：驗證時建立兩個合成帳號（`hm1212_t1_<隨機>`、`hm1212_adm_<隨機>`，每次執行不同），驗完刪除；任何狀態的 `hm1212_*` 帳號殘留（含只被停用的）都會讓驗證失敗並回滾；它們的稽核紀錄（append-only）會留下。
- **檔案**：`apply.sh`（`DRY_RUN=1` 只讀預檢）、`start.sh`／`wait.sh`（背景執行與等待）、`rollback-hide-model-1212.sh`（一行回滾）、`disclosure-mode.sh`（shadow／enforce 切換；apply 會把後兩支複製到 `~/astai-trial/`）、`lib/`、`payload/`。

## v2（獨立審查後的修正；v1 沒有部署過）
- 資料庫來的結果資料（統計表、規則檢查、病人查詢、表單、連結）不再用供應商／模型詞庫檢查，只檢查 canary、system prompt 片段、設定值與內部工具名；「Azure Branch」「GPT2」這類資料不會讓整則回覆被擋。模型自己寫的文字裡出現「Azure」仍一律擋。
- 帶查詢結果的回覆被攔下時，顯示「這則回覆含有無法顯示的內容…請直接在 OpenELIS 查看結果」，不再顯示成拒答。
- 輸入端規則收窄（eGFR model、analyzer model、冰箱溫度紀錄、CAP checklist 的 knowledge cutoff 等檢驗問題不再被拒）；輸入端也可 shadow。
- 使用者自己的稽核視圖裡，`DISCLOSURE_*` 紀錄只剩動作、時間與結果。
- `off` 或 `shadow` 模式啟動時在 DE log 寫 WARNING。
- 包腳本：dry-run 也檢查稽核 spool 與 verify_chain；合成帳號名稱加隨機後綴、殘留（含停用）即失敗；套用前若是 shadow，回滾後回到 shadow；`disclosure-mode.sh shadow` 同時切輸入端與輸出端；apply 印出實際的 chat 速率限制值。

## v3（2026-12-13 家鑫的決定；v1、v2 沒有部署過）
- **Azure**：模型回覆文字中的「Azure」只在洩漏模型／供應商的組合才擋（Azure OpenAI、Azure AI…、同句有模型／GPT／AI 字眼、hosted on／部署在 Azure 等）；染色劑 Azure B、單位 Azure Branch、azure blue、Azure 診所照常顯示。詳見 RUNBOOK 第 8 節。
- **直接 enforce**：不做 shadow 觀察期；shadow 開關保留作診斷／緊急放寬用（RUNBOOK 第 7 節）。
- **已知行為**：回覆文字中的「名稱＋版本號」（例如凝固儀 Mistral-7）會被攔，決定不修；現象、原因、影響、緩解見 RUNBOOK 第 9 節。
- apply 多一項驗證：在容器內確認 Azure B／Azure Branch 句不擋、Azure OpenAI 句擋（驗證項目由 64 增為 65）。
