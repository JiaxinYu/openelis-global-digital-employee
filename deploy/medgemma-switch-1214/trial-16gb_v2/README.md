# deploy-medgemma-trial_v2（16GB Mac mini 試營運機，lumi_macmini，~/astai-trial）

把數位醫檢師的語言模型從 Azure OpenAI 切到**我們自己 32GB Mac mini 上的 MedGemma 2**（經 Tailscale ＋有金鑰的閘道 `http://100.80.13.64:11712/v1`）。Azure 設定原封不動，隨時一行指令切回。操作步驟見 `RUNBOOK.md`。

## v2 修正了 v1 實機執行（2026-12-14）的三個問題
1. **稽核畫面洩漏名稱**：管理者的稽核檢視含 azure／gemma／local_openai。v2 payload 的 DE 程式在**所有**稽核檢視（使用者與管理者）的輸出端把供應商／模型／主機／tailnet IP／閘道埠換成中性字 `assistant`；資料庫裡的稽核列與 oe_audit 雜湊鏈完全不變。管理者要看實際執行環境，仍用原本的管理者專用 runtime 頁。
2. **容器內健康檢查誤判**：v1 在容器內讀根路徑 `/health` 的 `assistant_ready`，但該端點設計上**從來沒有**這個欄位（只有 status／service／version／database_ok），任何映像都得到 `200 None` → 假失敗 → 自動回滾。v2 由共用小工具 `lib/de_health_v2.sh` 判斷容器內存活＝`200 ok`；模型是否就緒（`assistant_ready true`）**只**經站台網址驗證（`lib/mg_verify_v2.py`）。
3. **預設值與殘留檔**：`LOCAL_LLM_TOOLS` 預設改為 `native`（環境變數可覆寫；已存在的 `local-llm-1214.env` 仍以其值為準並印 NOTE）。可直接套在 v1 失敗回滾後的現況上：舊的 `switch-llm_v1.sh`／`rollback-medgemma-1214_v1.sh` 會先備份到新的備份目錄再刪除（任何回滾都會放回），舊映像標籤保留不動。

- **前提**：32GB 端閘道已在跑（`apply-gw_v2.sh` 或 v1 的 `RESULT: OK`）；本機 `ACL_MFA=off`；站台在 Azure。
- **新增／改寫檔案**（`~/astai-trial`）：`secrets/local_llm_key`（600）、`local-llm-1214.env`（不存在才建立；**不可放金鑰**）、`compose.local-llm-1214.yml`、`switch-llm_v2.sh`、`rollback-medgemma-1214_v2.sh`、`medgemma-1214-de_health_v2.sh`（前兩者共用的小工具）。
- **不動**：`.env` 與所有 env 檔、`secrets/llm_api_key`、所有既有 compose 檔、gateway、proxy、前端、`ACL_MFA`（前後 sha256 比對）。
- **檔案**：`apply.sh`、`start.sh`、`wait.sh`、`switch-llm_v2.sh`、`rollback-medgemma-1214_v2.sh`、`lib/de_health_v2.sh`、`lib/mg_verify_v2.py`、`lib/result_v2.py`、`lib/mg_conn_v1.py`、`lib/synth_v1.sh`（後兩者與 v1 相同）、`payload/`、`secret/local_llm_key`、`MANIFEST.sha256`、`VERSION`。
