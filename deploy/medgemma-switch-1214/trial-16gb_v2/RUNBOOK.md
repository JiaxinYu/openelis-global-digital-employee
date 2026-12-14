# RUNBOOK — deploy-medgemma-trial_v2（16GB Mac mini，~/astai-trial）

所有腳本都用 `/bin/bash` 執行（macOS bash 3.2 相容；從 zsh 登入殼層貼上下列指令即可，指令區塊內沒有 zsh 會誤解的寫法）。全程只用合成資料、不印任何機密。數字凡未經實機量測者標「未確認」。

## 0. v2 改了什麼（相對 v1）
- 容器內健康檢查改為根路徑 `/health` 回 `200 ok`（只代表 DE api 活著、資料庫通）；`assistant_ready` 只經站台網址檢查（結果中的 `model readiness through the site ...`）。v1 的 `FAIL DE /health assistant_ready (200 None)` 與回滾腳本的 `FAIL DE /health / assistant_ready (200 None)` 都是這個誤判，不是模型問題。
- 稽核檢視（使用者與管理者）不再出現 azure／openai／gemma／omlx／mlx／local_openai／模型 ID／100.80.13.64／11711／11712；資料庫原始稽核列不變。
- `LOCAL_LLM_TOOLS` 預設 `native`；已存在的 `local-llm-1214.env` 以檔內值為準，apply 會印 `NOTE: effective LOCAL_LLM_TOOLS=...`。
- 可直接套在目前狀態上（v1 失敗並回滾後：Azure、`backups/medgemma-switch-1214-20261214-092926`、可能殘留的金鑰檔／設定檔／overlay／v1 腳本／舊映像標籤）。v1 腳本會備份到新備份目錄後刪除，避免誤用有問題的 v1 回滾腳本。

## 1. 需要核准的項目
與 v1 相同（複製檔案、資料流向到 32GB、16GB apply）。之後任何時間 `switch-llm_v2.sh azure` 屬於回復動作，不需另行核准。

## 2. 執行（16GB，一個 shell，一行）
先把下行的 `<SHA256>` 換成打包時印出的值：
```bash
cd ~ && echo "<SHA256>  deploy-medgemma-trial_v2.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-trial_v2.tgz && DRY_RUN=1 /bin/bash deploy-medgemma-trial_v2/apply.sh && /bin/bash deploy-medgemma-trial_v2/start.sh && /bin/bash deploy-medgemma-trial_v2/wait.sh 420
```
- dry-run 應看到：`PASS  DE api root /health inside the container answers 200 ok`、`PASS  payload DE code sanitizes every audit view`、`PASS  DE network reaches the gateway: ...`、`DRY_RUN RESULT: OK - nothing was modified`。
- 有殘留檔時會看到 `NOTE: files of an earlier run present: ...`，以及 `NOTE: effective LOCAL_LLM_TOOLS=...`（若不是 `native`，會註明「NOT the v2 package default」；要用 native 就改該行或刪掉該檔後重跑）。
- 仍在跑：`/bin/bash ~/deploy-medgemma-trial_v2/wait.sh 600`。
- 耗時：映像沿用 layer cache 約 1–3 分鐘、驗證約 1–3 分鐘（皆未確認）；模型就緒最多等 `MG_READY_WAIT`（預設 120 秒）。

## 3. 成功時
```
[mg]   PASS  DE api root /health 200 ok inside the container (liveness; model readiness is checked through the site below) (200 ok)
[mg]   PASS  DE api container reaches the gateway with the mounted key (GET /models 200; key not shown)
[mg]   PASS  model readiness through the site (DE health via the bridge): assistant_ready true, names nothing (...)
[mg]   PASS  administrator: own audit view names no model / host / provider (...)
[mg] RESULT: OK  (Digital MT now uses the own MedGemma 2 via the gateway; tools native; backup ...)
```

## 4. 讀結果檔 `~/astai-trial/logs/medgemma_1214_result.json`
| 欄位 | 意義 |
|---|---|
| `status` | `ok`／`dry_run_ok`／`dry_run_stop`／`already_applied`／`stopped_nothing_changed`（結束碼 2）／`rolled_back`（3）／`rollback_failed`（4） |
| `stop_reasons` | STOP 原因（什麼都沒改） |
| `checks_failed` | 失敗的檢查名稱；`ok` 時為空 |
| `provider.before` / `provider.after` | 例如 `azure_openai` → `local_openai`（回滾後回到 `azure_openai`） |
| `tools` | `effective`（實際用的 LOCAL_LLM_TOOLS）、`source`（`package-default`／`env`／`knob-file`）、`package_default`（`native`） |
| `health.before` / `health.after` | 容器內根路徑 `/health`：`200 ok`＝正常（不是模型就緒） |
| `leftovers` | 開始時發現的舊檔名（只列名稱） |
| `backup` | 本次備份目錄（每次執行一個，以時間命名） |
| `timings_ms` | 四題合成問題的毫秒數 |

`wait.sh` 會印出摘要：`status=...`、`tools effective=...`、`root /health ... before=... after=...`。

## 5. STOP 表（什麼都沒改，結束碼 2）
v1 的 STOP 表照舊，另加：
| 訊息 | 處理 |
|---|---|
| `DE api root /health inside the container answers '...' before the change` | 站台本身不正常（例如資料庫），先排除再跑 |
| `payload DE code has no audit-view sanitizer` | 打包錯 commit，重新打包 |
| `LOCAL_LLM_TOOLS='...' is not one of auto / native / prompt` | 修正環境變數或 `local-llm-1214.env` |

## 6. 切換（不重建映像，只重建 DE api）
```bash
/bin/bash ~/astai-trial/switch-llm_v2.sh status
```
```bash
/bin/bash ~/astai-trial/switch-llm_v2.sh azure
```
```bash
/bin/bash ~/astai-trial/switch-llm_v2.sh local
```
- `status`：顯示 `LLM_PROVIDER`、工具模式、容器內 `/health`、（local 時）容器到閘道 `GET /models` 的 HTTP 狀態；不顯示金鑰。
- `local`：除了 `200 ok`，還會在 DE api 容器內用掛載的金鑰向閘道 `GET /models`，等到 `200` 才算成功；否則自動切回 Azure（結束碼 1）。
- `fallback on`／`fallback off` 用法同 v1。改了 `local-llm-1214.env` 之後：`FORCE_AGAIN=1 /bin/bash ~/astai-trial/switch-llm_v2.sh local`。

## 7. 回滾
- **自動**：切換後任一驗證失敗或收到中斷訊號 → 刪除合成帳號 → `rollback-medgemma-1214_v2.sh`：還原 de-service 樹、DE 映像標籤、本包動過的檔案（含 v1 腳本：原本有就放回）、重建 DE api ＋ bridge，驗證 `LLM_PROVIDER` 回原值、容器內 `/health` 為 `200 ok`、Azure 設定 sha256 不變。`status=rolled_back`（結束碼 3）。
- **手動（完整回到套用前；預設最新備份，也可指定 v1 的備份目錄）**：
```bash
/bin/bash ~/astai-trial/rollback-medgemma-1214_v2.sh
```
- **只想先換回 Azure（最快）**：`/bin/bash ~/astai-trial/switch-llm_v2.sh azure`。
- 舊的 `rollback-medgemma-1214_v1.sh` 請勿再用（它的健康檢查一定報 `200 None` 失敗）；v2 apply 成功後它已不在 `~/astai-trial`，副本在備份目錄 `files/`。

## 8. 未能在 box 驗證
實機 OrbStack、容器到 tailnet 的路由、macOS bash 3.2／zsh 實跑（只做語法、相容性與 zsh 樣式的靜態檢查＋Linux 實跑）、真實 MedGemma 的工具呼叫品質、實際耗時。
