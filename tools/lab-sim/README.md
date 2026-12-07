# labsim — 合成實驗室資料產生器（self-test 工具）

只產生**合成（SIM）資料**；數值為教科書級範圍，**不得用於任何臨床判讀**。格式合法性僅以自寫 validator 驗證，
**不宣稱與 OpenELIS Analyzer Bridge 相容**。不連外網、不連醫院。

## 指令（皆本機）
```bash
cd tools/lab-sim
python -m labsim generate --seed 42 --profile small --out out        # → out/42/（manifest、samples.jsonl、ground_truth.jsonl…）
export LABSIM_ALLOW_LOAD=1
python -m labsim load --data out/42 --dsn postgresql+psycopg://postgres:postgres@127.0.0.1:5432/clinlims_sim --rebase-now
```
loader 安全閘：DSN host ∈ {127.0.0.1, localhost, db.openelis.org}、DB ∈ {clinlims, clinlims_sim}、`LABSIM_ALLOW_LOAD=1`，
否則 exit 2 且**不建立連線**。寫入列 accession 一律 `SIM26-` 前綴；重載會先刪除 `SIM26-%`（冪等）。

## 設計摘要
- `rng.py`：`sha256(seed:stream)` 派生子 seed，各 stream 互相獨立。
- `timing.py`：collected→received→analyzed→reported 各段 lognormal；尖峰時段、週末、夜班、批次收件、停機窗、離群 2%。
- 協定：ASTM E1381/E1394（框號、checksum、ETB 分框）、HL7 v2.5.1 ORU^R01（MLLP）、CSV 三變體（BOM／Big5／分號＋小數逗號）、微生物 P1→P2→P3→F（偶有 C 更正）。
- `errors.py`：12 種錯誤碼注入並寫入 `ground_truth.jsonl`（每碼 ≥5 次；small profile）。
- `ingest/`：獨立於 writer 的解析器與微生物狀態機；`oracle.py`：獨立預期值（不重用 agent SQL）。
- 時區：實驗室本地 Asia/Taipei（+08:00）。

## 資料映射（沙盒 schema＝tests/digital-employee/fixtures/seed_clinlims.sql）
見 `ingest/loader.py` 檔頭。微生物：analysis.completed＝最早 prelim、released＝F；階段文字存 result.value（result_type='T'）。

## 一鍵重跑（實測可行；Round 3 使用）
```bash
# 前置：本機 PostgreSQL 在 127.0.0.1:${QA_PG_PORT:-5432}，已有資料庫 clinlims 與 clinlims_sim（見 tests/digital-employee/sim/recon.md）
tests/digital-employee/sim/run_all.sh --seed 42 --round R3 --container                    # 產生→載入→既有 129→sim pytest→情境→容器 smoke→統計
tests/digital-employee/sim/run_all.sh --seed 43 --round R3_seed43 --container --skip-regression
(cd tests/digital-employee/sim && ../.venv/bin/python aggregate.py R1 R2 R3 R3_seed43)    # results.json / timing_report.json / regression_diff.txt
```
**重要**：兩個 seed 都要帶 `--container`——SIM-ERR-03 只由容器步驟取得證據，不帶則 ERR-03 為 NOT_RUN（統計 65/1/3 而非 66/1/2）。
`--container` 需 `sudo docker compose`（專案 oe-agent-sim，只用本機既有映像、不 pull；必要時加只限該 bridge 的 iptables-legacy DOCKER-USER 規則，結束 `down -v` 並移除）。
單獨 pytest：`cd tests/digital-employee && QA_PG_PORT=5432 LABSIM_ALLOW_LOAD=1 LLM_PROVIDER=mock SIM_SEED=42 SIM_ROUND=R3 .venv/bin/python -m pytest sim -v`。
