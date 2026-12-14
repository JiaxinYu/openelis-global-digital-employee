# deploy-medgemma-trial_v1（16GB Mac mini 試營運機，lumi_macmini，~/astai-trial）

把數位醫檢師的語言模型從 Azure OpenAI 切到**我們自己 32GB Mac mini 上的 MedGemma 2**（經 Tailscale ＋有金鑰的閘道 `http://100.80.13.64:11712/v1`）。Azure 設定原封不動，隨時一行指令切回。操作步驟見 `RUNBOOK.md`。

- **前提**：32GB 端 `deploy-medgemma-gw_v1` 已套用（`RESULT: OK`）；本機已套用 hide-model-1212 v3（`ACL_MFA=off`）。
- **改什麼**：`de-service/app` 換成本包 payload（新增 `local_openai` provider，hide-model 防護層保留）；DE 映像以 layer cache 重建並沿用原標籤；重建 DE api ＋ de-bridge。
- **新增檔案**（`~/astai-trial`）：`secrets/local_llm_key`（600）、`local-llm-1214.env`（非機密設定，**不可放金鑰**）、`compose.local-llm-1214.yml`（overlay：`LLM_PROVIDER=local_openai`＋設定檔＋金鑰掛載）、`switch-llm_v1.sh`、`rollback-medgemma-1214_v1.sh`。
- **不動**：`.env` 與所有 env 檔、`secrets/llm_api_key`、所有既有 compose 檔（含 owasp／mfa overlay）、gateway、proxy、前端、`ACL_MFA`。apply 前後以 sha256 比對。
- **驗證**：預檢時用已部署的 DE 映像起一個用完即丟的容器測試連線（不拉新映像）；切換後用兩個合成帳號（`mg1214_*`，用完刪除）經真實網址驗證：健康狀態、中文問題、需要工具的問題、詢問模型時固定拒答、所有回覆／歷史／稽核文字不含 gemma、omlx、100.80.13.64、local_openai、azure。任一項失敗 → 自動回滾（結束碼 3）。
- **切換**：`switch-llm_v1.sh azure|local|status|fallback on|off`（不重建映像，只重建 DE api 容器，約 1 分鐘，時間未確認）。
- **檔案**：`apply.sh`（`DRY_RUN=1` 只讀預檢）、`start.sh`／`wait.sh`（背景執行）、`switch-llm_v1.sh`、`rollback-medgemma-1214_v1.sh`、`lib/`、`payload/`、`secret/local_llm_key`、`MANIFEST.sha256`、`VERSION`。
