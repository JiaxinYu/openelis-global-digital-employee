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

## Round 2（2026-12-08，開發者自測；非最終驗收）
- 全量 sim：**118 passed、2 xfailed（K）、0 failed**；既有 pytest 回歸 129 → 129 passed。
- 統計（`python stats.py R2`；`logs/R2/stats.md`）：69 個 ID 層級 → 58 PASS、2 PASS_WITH_KNOWN_GAP（AGT-02 經 02b、HITL-05 經 05b）、0 FAIL、9 NOT_RUN（GEN-03、ERR-03/04、TIME-01/02/03、LOG-02、E2E-01/02）。pytest 項目層級 → 118 pass／2 known-gap／0 fail（分類見 stats.md）。
- 情境 S01–S17 全 PASS（`logs/R2/scenario_matrix.csv`）；persona U3–U7 通過情境數未達 ≥3（未達標）。
- G2：critical_count／abnormal_noncritical_count 已加；severity 規則未改（AGT-02b 維持 K，待 Mark 決議）。
- G3：threshold_minutes 已加（AGT-04 綠）；分段 TAT 因 DB 缺 collected／階段時間戳不可行（K）。
- G4：詞界比對修復（紅→綠，AGT-11 不再 xfail）。
- 發現：重放 409 未寫稽核（HITL-05b，K）。
- 容器沙盒 smoke（compose 專案 oe-agent-sim）：3 情境 data_source=db 且與 oracle 一致，已 down -v 並移除 iptables 規則。
