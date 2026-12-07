# recon.md — 偵察與假設驗證（開發者自測，非 QA 驗收）

| 假設 | 結果 |
|---|---|
| 基準 commit | 已由 Mark 改為 origin/main `f211db6`（取代 ed9cfab） |
| 路徑 A（QA PG :55432 可用） | **被推翻**：本機只有 cluster 17/main（埠 5432），原本停止、且無 clinlims 資料庫、postgres 密碼非 QA 預設。處置：啟動 cluster；建立 `clinlims`（套用 seed＋001 migration）與 `clinlims_sim`；將 postgres 角色密碼設為 QA fixture 慣例值。既有測試改以 `QA_PG_PORT=5432` 執行。 |
| 沙盒選擇 | 採 **A'**：本機 PG 的獨立資料庫 `clinlims_sim`（無 QA seed 樣本，oracle 才能精確相等）；**未使用 docker／iptables**（沿用 DB 已足夠，B 路徑留待 R3/ERR-03 視需要） |
| 既有 pytest 基線 | 129 passed（`logs/R1/baseline_pytest.txt`）；改動後 129 passed（`regression_pytest_after.txt`） |
| 真實 OE `clinlims.sample.collection_date` | **未驗證**（Java entity/liquibase 未讀）；本沙盒 schema 為 seed_clinlims.sql 子集（無該欄），採集時間存於 jsonl truth，不入 clinlims |
| 欄位對應 | 見 `tools/lab-sim/labsim/ingest/loader.py` 檔頭；started_date＝received 與 analyzed 中點（自訂） |
| `.worktrees/` 不跑 setup-workspace.sh | 依指示未跑（submodule 私有） |
| git identity | box 未設定；以環境變數 `Claude Code (sim self-test) <noreply@localhost>` 提交，未改 git config |
| 抽象紀錄 | ASTM R 欄位索引採 E1394 編號（R.3 測試、R.4 值、R.5 單位、R.6 範圍、R.7 旗標、R.9 狀態、R.13 完成時間）；O.8 採檢、O.15 收件、O.23 報告、O.26 報告型態（F/P/I）。僅為自洽假設，未對照官方標準文本 |
