# RESULTS（開發者自測結果；非 QA 驗收，最終簽核由 Mark 複驗）

限制：mock LLM（規則引擎）、合成資料、非完整 OE stack、格式合法性僅以自寫 validator 驗證；seed 42（R1）。

## Round 1（2026-12-07，attempt 1 全量重跑）
- 新增 sim 自測：**66 passed、6 xfailed（K＝已知缺口）、0 failed**；既有 pytest 129 → 129 passed（前後一致）。
- 開發迭代中的失敗與修正（T/G 類）見 `logs/R1/retries.jsonl`；R1 前的迭代輸出保留於 `logs/R1_pre_official_iterations/`。
- events.jsonl 72 筆，hash 鏈驗證通過。

| 類別 | 案例 | 結果 |
|---|---|---|
| 產生器 | SIM-GEN-01/02/04/05–10/11/12/13/14/15/16 | PASS |
| 解析／loader | SIM-INGEST-01/02/04/06/09/10/11/12/13/14 | PASS |
| agent 資料正確性（走真實 DB，data_source=db） | SIM-AGT-01/03/05/06＋逾時冒煙 | PASS |
| G1 | SIM-AGT-08（紅→修→綠；18 failed→18 passed） | PASS（fix(agent)，+15 行 templates.py） |
| 優雅降級 | SIM-AGT-09（QC/儀器錯誤/遺失檢體） | PASS；缺口 G5＝K |
| 缺口探針 | SIM-AGT-02（G2）、SIM-AGT-04（G3）、SIM-AGT-11×4（G4） | 6 KNOWN_GAP（xfail strict，原始輸出保留） |
| 日誌 | SIM-LOG-01/03 | PASS |

G1–G4：G1 已修；G2/G3/G4 目前僅有紅燈探針（未修，R2 視時間）。
