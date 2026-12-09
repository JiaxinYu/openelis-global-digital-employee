# deploy-guardrails-judge（guardrails v1.6.0，gray-zone LLM 判斷層；delta 套件，套在 v1.5.1 之上）

## 一行部署（Mac mini）
```
mkdir -p ~/astai-trial/judge && tar xzf deploy-guardrails-judge-v1.6.0.tgz -C ~/astai-trial/judge && /bin/bash ~/astai-trial/judge/deploy-guardrails-judge/apply.sh
```
- 只需這一個 tarball，不需其他檔案或網路下載。預設 **judge 關閉**（`GUARD_LLM_JUDGE=0`），行為與 v1.5.1 完全相同。
- 環境變數：`PROFILE=mac|box`（預設 mac）、`DRY_RUN=1`（只檢查與列出計畫）、`JUDGE=on|off`（套用時一併設定旗標）、`ASTAI_DIR`。
- 套用前會比對將被替換的檔案 sha256 是否等於 v1.5.1 套件（`BASE_v1.5.1.sha256`）；不符就中止、不改任何檔。已是 v1.6.0 → 冪等（不重建）。
- 備份：`~/astai-trial/backups/pre-judge-<時間>/`。只重建／重啟 digital-employee-api（Mac：重建 DE image；box：bind mount 不 build）。
- 健康檢查失敗 → 自動執行 `rollback-judge.sh`。

## 日常操作
- 開／關 judge（只改旗標並重啟 DE 容器，不動程式）：`/bin/bash ~/astai-trial/judge-switch.sh on|off|status`
- 回到 v1.5.1：`/bin/bash ~/astai-trial/rollback-judge.sh`（還原檔案與旗標、重啟 DE、逐檔驗證 sha256 = v1.5.1）
- 狀態：`guard-admin.sh status` 會顯示 `judge: {enabled, active, model}`；admin API `GET /internal/v1/admin/guard/judge` 與機器端點 `/internal/guard/status` 另含累計計數器。

## judge 何時真的會呼叫
`GUARD_LLM_JUDGE=1` **且** DE 容器 `LLM_PROVIDER=azure_openai`（使用既有 LLM_BASE_URL／LLM_MODEL／金鑰檔／proxy／CA）。其他 provider（mock、openai_compatible）不呼叫。
judge 只能回 `refuse` 或 `allow`，**永遠不會造成 strike／violation／停權**；逾時、HTTP 錯誤、解析失敗、斷路器開啟 → 一律使用規則層原本的結果。
可選設定（compose 已帶預設）：`GUARD_LLM_JUDGE_TIMEOUT_SECONDS`(4.0，上限 10)、`GUARD_LLM_JUDGE_MODEL`(空=LLM_MODEL)、`GUARD_LLM_JUDGE_MAX_CONCURRENCY`(8)。

## 套件內容
見 `MANIFEST`（R＝替換 v1.5.1 的檔案、A＝新增檔案）與 `MANIFEST.sha256`（整包完整性）。
