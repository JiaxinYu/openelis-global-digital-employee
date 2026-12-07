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

## Round 3（2026-12-08，開發者自測；非最終驗收）
命令：`tests/digital-employee/sim/run_all.sh --seed 42 --round R3 --container`、`... --seed 43 --round R3_seed43 --container --skip-regression`、`python aggregate.py R1 R2 R3 R3_seed43`。
- **seed 42（R3）與 seed 43（R3_seed43）各完整驗證一次**：sim pytest 皆 **141 passed、1 xfailed（HITL-05b＝K）、0 failed**；既有 pytest 129 → 皆 129 passed；情境 S01–S31（34 項含 AUD）全 PASS；容器 smoke（3 情境＋ERR-03）皆 PASS。
- 69 個測試 ID 層級：**66 PASS、1 PASS_WITH_KNOWN_GAP（HITL-05）、0 FAIL、2 NOT_RUN（E2E-01/02）**；兩個 seed 相同。依類別見 `logs/R3/stats.md`。
- 補齊 R2 的 NOT_RUN：GEN-03、ERR-03（容器內停止 agent）、ERR-04、TIME-01/02/03、LOG-02 皆 PASS；E2E-01/02 維持 NOT_RUN（既有 Playwright harness 20/20 PASS 但不含擬真資料／截圖，且不得新增 Playwright 測試）。
- persona 覆蓋：每個 persona（U1–U7）≥4 個通過情境（U1:5、U2:6、U3–U7:4）。
- G2 severity 已修（+2 行；既有 129 全綠；02b 轉綠）。G3 分段 TAT 維持 KNOWN_ISSUE（schema 證據 `logs/R3/g3_schema_evidence.txt`；注意：真實 OE schema 其實有 collection/received/started/completed/released 欄位，限制在沙盒 schema／loader／模板）。HITL-05b（重放 409 未稽核）維持 KNOWN_ISSUE，待家鑫/Mark 決議。
- 開發期失敗（T 類）：TIME-02 科別假設被推翻（曾暫降 ≥2；C2 已修產生器快照時點後恢復 ≥3）、GEN-09 在 seed 43 的固定容差過緊（改二項 3σ）、run_all 容器腳本兩個小錯；原始輸出在 `logs/R3_dev_iterations/`。
- `regression_diff.txt`（R1→R2→R3→R3s43）、`results.json`、`timing_report.json` 已入庫。

## C2（Phase 3 修正）自測結果

自測結果（非驗收）。三輪：`C2_R1`（seed 42，含既有 pytest 129、既有 Playwright 20、新 sim E2E、容器）、`C2_R1_seed43`（含 --e2e、--container）、`C2_R1_seed44`（--container，未帶 --e2e）。

| 輪次 | sim pytest | 69-ID 層級 |
|---|---|---|
| C2_R1 | 161 PASS | 69 PASS |
| C2_R1_seed43 | 161 PASS | 69 PASS |
| C2_R1_seed44 | 161 PASS | 67 PASS、2 NOT_RUN（E2E-01/02，未帶 --e2e） |

- ERR-03 與 E2E 之 ID 來自 `id_overrides.json`（容器探測／sim E2E），seed 43、44 也必須帶 `--container`。
- 開發期失敗（T 類）見 `logs/C2_R1/retries.jsonl`；原始輸出在 `logs/C2_dev_iterations/`，前後對照證據在 `logs/C2_evidence/`。
- 重跑：`tests/digital-employee/sim/run_all.sh --seed 42 --round C2_R1 --container --e2e`
