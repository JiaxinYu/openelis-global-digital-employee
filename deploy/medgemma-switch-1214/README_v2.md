# medgemma-switch-1214 — 部署端（v2）

v1 已於 2026-12-14 在兩台實機執行，發現四個問題；v2 全部以新檔案／新目錄修正，v1 檔案一律不動。

| 問題（實機） | 原因 | v2 修正 |
|---|---|---|
| 管理者 `GET /audit-logs` 回 56705 bytes，含 azure／gemma／local_openai | CHAT 稽核列記錄 `llm_provider`／`llm_model`，只對一般使用者隱藏 | DE 程式在**所有**稽核檢視的讀取端換成中性字 `assistant`（管理者保留欄位名稱）；工具名、錯誤碼、摘要中的廠商／模型／主機／IP／埠字樣逐字替換；資料庫原始列與 oe_audit 雜湊鏈不變（`app/audit/service.py`、`app/privacy/disclosure_guard.py`） |
| apply：`FAIL DE /health assistant_ready`；回滾：`FAIL ... (200 None)` | 容器內 `http://127.0.0.1:8000/health` 是公開根端點，設計上沒有 `assistant_ready`，任何映像都是 `200 None` | 共用小工具 `lib/de_health_v2.sh`：容器內只判斷 `200 ok`；模型就緒只經站台網址檢查；switch `local` 另在容器內以掛載金鑰測閘道 `GET /models` |
| 預設值與殘留檔 | v1 預設 `LOCAL_LLM_TOOLS=auto`；v1 回滾後可能留有金鑰檔／設定檔／overlay／v1 腳本／舊映像標籤 | 預設 `native`（環境變數可覆寫，既有設定檔優先並印 NOTE）；每種殘留組合都可直接套用；v1 腳本備份後移除，回滾時放回；備份目錄每次唯一 |
| 32GB 預檢：python3、CIDR、金鑰格式檢查失敗 | 無 Xcode CLT，`/usr/bin/python3` 是 stub | `py3-select_v2.sh`：PY3 → 有 CLT 的系統 python → oMLX 自帶 cpython（產生設定 `PYTHONHOME` 的包裝腳本）→ 一行 STOP；閘道本身也用選到的 python 啟動 |

| 路徑 | 用途 |
|---|---|
| `trial-16gb_v2/` | 16GB 試營運機：`apply.sh`、`start.sh`、`wait.sh`、`switch-llm_v2.sh`、`rollback-medgemma-1214_v2.sh`、`lib/`（見該目錄 README／RUNBOOK） |
| `gw-32gb_v2/` | 32GB：`apply-gw_v2.sh`＋`py3-select_v2.sh`；閘道程式與探測程式沿用 v1 檔名（內容未改） |
| `make_medgemma_switch_tarballs_v2.sh` | 產生 `deploy-medgemma-gw_v2.tgz`、`deploy-medgemma-trial_v2.tgz` 到 `/workspace/medgemma-switch-1214/dist/`（repo 外；沿用同一把共用金鑰；不覆寫既有檔；payload 缺 `local_openai` 或稽核淨化程式會拒絕打包） |
| `../../tests/medgemma-switch-1214/*_v2.py` | 忠實模擬（容器內 `/health` 與真實程式相同）、v1 問題重現、v2 全流程、殘留組合、32GB python 選擇、打包與 zsh／bash 3.2 靜態檢查 |

打包（由負責人執行）：
```bash
COMMIT=<含本次修正的 commit> bash deploy/medgemma-switch-1214/make_medgemma_switch_tarballs_v2.sh
```

執行順序：32GB 先（`trial` 包不需要重啟閘道；閘道已在跑時 `apply-gw_v2.sh` 只做檢查），再 16GB。兩台的一行指令見各自 `RUNBOOK.md` 第 2 節；回滾見 16GB RUNBOOK 第 7 節、32GB RUNBOOK 第 3 節；結果檔欄位見 16GB RUNBOOK 第 4 節。
