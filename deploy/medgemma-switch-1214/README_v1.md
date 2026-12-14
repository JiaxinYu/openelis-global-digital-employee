# medgemma-switch-1214 — 部署端（v1）

數位醫檢師改用自家 32GB Mac mini 上的 MedGemma 2（Azure 保留為預設與一行回復）。

| 路徑 | 用途 |
|---|---|
| `gw-32gb_v1/` | 32GB Mac：**第一個指令 `PROBE_ONLY=1 apply-gw_v1.sh`**（`probe-caps_v1.py` 只讀探測工具呼叫／串流，印出 `RECOMMEND LOCAL_LLM_TOOLS=...`）；有驗證的閘道 `mg_gateway_v1.py`（綁 100.80.13.64:11712 → oMLX 127.0.0.1:11711）＋ apply／stop／rollback |
| `trial-16gb_v1/` | 16GB 試營運機：apply（含連線預檢、備份、重建、驗證、自動回滾）、`switch-llm_v1.sh`、rollback、start／wait |
| `make_medgemma_switch_tarballs_v1.sh` | 在打包機產生兩個 tarball 到 `/workspace/medgemma-switch-1214/dist/`（repo 外）；共用金鑰只產生一次於 `/workspace/medgemma-switch-1214/secrets/gw.key` |
| `NETWORK_DESIGN_v1.md` | 網路／金鑰設計、輪替、ACL、失敗模式、殘餘風險 |
| `../../tests/medgemma-switch-1214/` | pytest：閘道、32GB 腳本、16GB 腳本（docker shim）、打包、bash 3.2 靜態檢查；`run_tests_v1.sh` |

打包：`COMMIT=<含 local_openai 的 commit> bash deploy/medgemma-switch-1214/make_medgemma_switch_tarballs_v1.sh`（payload 沒有 `local_openai` 會拒絕打包；既有 tarball 不覆寫）。
