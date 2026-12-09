# 數位醫檢師 Phase 0 交付報告（v1）

> 狀態：**自測三輪結果**，不是「最終通過」。最終判定請 Mark 複驗。
> 分支 `feat/ast-rule-check-mvp`（起點 204764c）。三輪自測的程式碼 commit：`162dd0a`；其後只新增本文件（文件 commit，不含程式變更，見 §4 證據）。
> 全部使用合成資料；沒有 push、沒有開 PR、沒有改 main。檔名加 `_v1` 是為了遵守「輸出檔名須加版本號」的全域規則（任務書指定的檔名沒有版本號）。

## 1. 結論與自測三輪結果

**一句話**：P1–P4 與 H-1～H-5 全部實作完成並自測；新增 197 項 pytest（1 項既有失敗與本次修改無關）、3 項新 Playwright，三輪（seed 42／43／44）結果一致、sim 69 個 ID 與 R0 逐一相同（ERR-03 NOT_RUN）。

| 輪次 | seed | commit | pytest（通過／失敗） | sim pytest／69 ID | Playwright 既有 20＋sim 4＋新 CDSS 3 | 時間（台北） |
|---|---|---|---|---|---|---|
| R0（基準，未修改） | 42 | 204764c | 128／1 | 161 通過；68 PASS＋1 NOT_RUN | 20/20；4/4；（無） | 約 19:03–19:10 |
| R1 | 42 | 162dd0a | 325／1 | 161 通過；68 PASS＋1 NOT_RUN；與 R0 差異 0 | 20/20；4/4；3/3 | 19:19:28–19:21:51 |
| R2 | 43 | 162dd0a | 325／1 | 同上，差異 0 | 20/20；4/4；3/3 | 19:22:00–19:24:25 |
| R3 | 44 | 162dd0a | 325／1 | 同上，差異 0 | 20/20；4/4；3/3 | 19:24:29–19:26:59 |

來源：`/workspace/research/antibiotic-cdss-dev-logs/R0/R0_summary_v1.md`、`R1|R2|R3/round_summary.json`、`round_info.txt`、`pytest.txt`、`run_all.txt`。三輪都在乾淨 worktree（`git status` 空）上跑；R3 在最終程式碼 commit 上執行，之後未改程式。

- 唯一失敗＝既有 `integration/test_schedules.py::test_tc_sch_005_three_monitor_templates_anomaly_detection`（R0、R1–R3 皆同）。原因：`fixtures/seed_clinlims.sql` 以播種當下的 NOW() 減 N 小時寫入 50 筆 OE-QA- 檢驗；原本待驗證的 6 筆隨時間超過 24 小時，被算進 overdue，所以 `overdue_count` 由 3 變 9（查自本機 clinlims：sample.received_date 2026-12-03 23:10～12-07 15:00）。證明與本次修改無關：在**未修改的 204764c** 暫時 worktree 單獨跑該測試，同樣 `assert 9 == 3`（`tc_sch_005_on_unmodified_204764c_v1.txt`）。未改測試、未改 seed。
- sim 的 SIM-ERR-03：NOT_RUN，原因＝今晚不跑 `--container`（`run_all.sh --container` 把 18091 寫死，任務書指出該埠可能被他人占用）；未改 `run_all.sh`。
- 新增 pytest 197 項（`pytest --co` 計數）：規則 43、Safe Harbor 41、mock 路由／安全 35、PHI 存取 4、保存期限 6、provider／閘 21、任務／回饋／稽核 34、chat 工具 13。
  依測試名稱歸類，H-1～H-5 共約 78 項（H-1 14、H-2 41、H-3 8、H-4 8、H-5 7），大於要求的 27。

## 2. P1–P4 完成度

| 項目 | 狀態 | 備註 |
|---|---|---|
| P1 規則複核 | 完成 | `ast_rules.py`（parse_mic／derive_sir／validate_interpretation／screen_mdro／concordance／review_isolate；rule_id＋`RULE_VERSION=ast-rules@0.1.0`）、`microsynth_adapter.py`（只收 small＋seed 42／43／44，其他拒絕）、`oracle_eval.py` |
| P2 互動最小閉環＋回饋稽核 | 完成（函式層） | migration 002、`task_service.py`、`feedback_chain.py`、`tools/verify_chain.py`；無 HTTP／UI（依任務書） |
| P3 抽象層＋H-1 | 完成（介面＋mock） | `provider.py`、`provider_registry.py`、`phi_gate.py`；`LegacyProviderAdapter` 與 mock 故障注入依任務書未做 |
| P4 接進對話＋H-3 | 完成 | tool `run_clinical_rule_check`、mock 兩個新意圖、注入／拒絕規則補強、`phi_access.py` |
| H-1／H-2／H-3／H-4／H-5 | 全部完成 | 見上；H-5 只做設定契約，清除守衛與到期匯出延到 Phase 1 |
| 新 Playwright | 完成 | `sim/e2e/run_cdss_e2e.py`＋`cdss_e2e_suite.mjs`（新檔）3 項 |

沒有任何項目被砍。**未做／刻意延後**：
- `REJECT_UNSAFE_CONTENT` 自動建立主管安全事件 task（plan_v2 §3.2）；
- `defer` 決定（DB 允許，服務層未開放）；
- `AGENT_TOOLS_SCHEMA` 未新增此 tool（避免改變真 LLM provider 的行為），所以只有 mock provider 會呼叫它；
- PHI 閘（`phi_gate.gated_chat`／`route_task`）只是介面與單元測試，**尚未接到 orchestrator 既有的 LLM 呼叫路徑**（任務書要求不改 factory 與既有 provider）。

## 3. 規則在 seed 42 small 的敏感度／特異度與 7 類不一致抓取率

來源：`/workspace/research/antibiotic-cdss-dev-logs/oracle_eval_v1.json`（以 `truth_labels` 當 oracle，358 個 isolate；只統計 `applicable` 的菌種）。

| 類別 | TP | FN | TN | FP | 敏感度 | 特異度 |
|---|---|---|---|---|---|---|
| MRSA | 21 | 0 | 22 | 0 | 1.00 | 1.00 |
| VRE | 15 | 0 | 18 | 0 | 1.00 | 1.00 |
| CRE（疑似） | 15 | 0 | 162 | 0 | 1.00 | 1.00 |
| ESBL（疑似） | 47 | 0 | 110 | 0 | 1.00 | 1.00 |
| CRPA | 15 | 0 | 31 | 0 | 1.00 | 1.00 |
| CRAB | 15 | 0 | 15 | 0 | 1.00 | 1.00 |

7 類刻意不一致（每類 6 筆，共 42 筆；判定標準＝必須觸發「對應的」規則，不是任意示警）：`instrument_sir_mic_conflict`→AST-SR-CONTRADICT、`tech_override_differs`→AST-OVERRIDE-DIFF、`esbl_flag_unsupported`→AST-CONC-FLAG-UNSUPPORTED、`fox_screen_pos_oxa_S`→AST-FOX-OXA、`carbapenem_high_no_cre_flag`→AST-CONC-FLAG-MISSING、`intrinsic_resistance_reported_S`→AST-INTRINSIC-S、`mrsa_text_no_mic_evidence`→AST-CONC-TEXT-UNSUPPORTED：**42／42 抓到**。其餘 316 個無不一致的 isolate：0 個誤示警。seed 43、44 同樣 42／42、0 誤示警。
Proteus／Morganella：seed 42 有 3 個 isolate 的 imipenem 推導為 R，規則一律不判 CRE（0 個被誤判）。

**解讀限制（重要）**：生成器與規則共用同一份合成 breakpoint，所以 1.00 是預期結果，**不代表**真實資料上的表現；這只能證明規則實作與合成資料契約一致。

## 4. 變更清單與零差異證據

`git diff --shortstat 204764c HEAD`：32 個檔案、+31413／−1（其中 27564 行是 R0 golden JSON）。新增（主要）：
`app/clinical/{ast_rules 453, microsynth_adapter 86, oracle_eval 63, rule_check_tool 167}.py`、`app/collab/{task_service 498, feedback_chain 56}.py`、`app/audit/phi_access.py 76`、`app/privacy/safe_harbor.py 184`、`app/llm/{provider 129, provider_registry 52, phi_gate 98}.py`、`migrations/002_de_task_feedback.sql 147`、`tools/verify_chain.py 99`、新測試 8 檔＋`fixtures/{cdss_support, cdss_golden}.py`＋golden JSON、`sim/e2e/{run_cdss_e2e.py, cdss_e2e_suite.mjs}`。
修改既有檔（共 3 個，皆為加法）：`app/api/orchestrator.py`（+1 個 `elif` 分支、回傳多一個僅在工具執行時才出現的 `clinical_rule_check` 鍵）、`app/llm/mock_provider.py`（新意圖、拒絕規則、注入樣式；+90）、`app/core/config.py`（`CDSS_FIXTURE_DIR`、`AUDIT_RETENTION_YEARS`）。

零差異證據（每輪存於 `R<n>/zero_diff.txt`，下列指令輸出皆為空）：
```
git diff 314b17d --stat -- services/digital-employee/app/analytics/sql_guard.py services/digital-employee/app/hitl/manager.py services/digital-employee/app/webhook tools/lab-sim
git diff 314b17d -U0 -- services/digital-employee/app/core/auth.py        # TEMPLATE_REQUIRED_ROLES 所在檔
git diff 314b17d --name-status -- tests/digital-employee | grep -v '^A'   # 既有測試檔無 M/D/R
git diff 204764c --stat -- tools/micro-synth
git diff 204764c --stat -- tests/digital-employee/sim/run_all.sh tests/digital-employee/conftest.py
git diff 204764c --stat -- services/digital-employee/app/llm/factory.py services/digital-employee/app/llm/anthropic_provider.py services/digital-employee/app/llm/gemini_provider.py services/digital-employee/app/llm/openai_compatible.py
```
`len(allowed_templates)==6`：`test_allowed_templates_still_six_and_unchanged`（通過）。既有 prompt 路由：R0 golden（`fixtures/prompt_routing_golden_R0_v1.json`）收集既有測試／情境／quick prompts／`test_titles.json` 的 1643 句 × en／zh-TW ＝ 3286 筆路由（tool、參數、內容雜湊），`test_existing_prompt_routing_identical_to_r0_golden` 逐一比對，差異 0。golden 在改 `mock_provider.py` 之前以 R0 程式碼產生。
註：R0 時 `show AST results` 在 mock 的實際行為是預設說明（**沒有 tool 呼叫**），不是肝功能模板；任務書寫「維持肝功能路由」，我以「維持 R0 原行為」為準（測試斷言與 golden 相同、且不會觸發新工具）。

## 5. 實作與 plan_v2.md 不同之處與原因

1. **雜湊在應用層算，DB trigger 只強制鏈結**：PostgreSQL 的 jsonb 文字形式無法重現 `compute_payload_hash` 的 canonical JSON，所以 hash 由 Python 算；`feedback_chain_guard` trigger 在 advisory lock 下強制 `prev_hash` 等於鏈頭且 `seq` 遞增（偽造 prev_hash 會被拒，已測）。竄改後的偵測靠 `verify_chain`。
2. `seq` 不納入雜湊（由 DB 配發），排序靠 `prev_hash`。
3. `feedback_event` 多一欄 `subject_ref`（隨機假名）；`ai_suggestion` 用 `model_provider`／`model_name` 取代 `model_call_id`（`model_call_log` 延後）。
4. `de_task` 精簡：無 `lab_unit`／`workstation`／`escalate_after`；`required_role` 固定 `results`。系統轉換（new→ai_prechecked、assigned、closed）只寫 `audit_logs`，沒有 `task_transition` 表。
5. `de_task` 給 `oe_agent_app` INSERT／SELECT／UPDATE（狀態投影，無 DELETE）；`feedback_event`、`ai_suggestion` 只給 INSERT／SELECT＋trigger。
6. 規則不接 DB：chat 工具的資料來源是 `CDSS_FIXTURE_DIR`（micro-synth small 目錄），未設定時回傳「無法執行」而不是報錯。
   `CDSS_FIXTURE_DIR` 必須是 **small** profile（seed 42/43/44；`python -m microsynth generate --seed 42 --profile small --out <dir>`）。repo 內 commit 的 `tools/micro-synth/data/seed42-mini-v1` 是 mini，adapter 刻意不收；目錄不相容或損毀時工具回 `FIXTURE_UNAVAILABLE`（`available:false`）並寫 FAILED 的 PHI_ACCESS 稽核，不再 500（fix1 P-02）。
   聊天路徑不會建立任務：LLM 傳入的 `create_suggestion` 一律忽略（回 `task_creation: not_created_in_chat`），只有伺服器端呼叫者以 `allow_task_creation=True` 明確選擇才建立（fix1）。
7. 安全閘的偵測器對「有命中」一律視為 L3；「無命中」不降級（宣告分級仍是下限），也不代表已去識別化。
8. Safe Harbor 偵測會把合成 `SYN-` 識別碼歸入 (R)／(H)，所以含 `SYN-` id 的自由文字會被 H-4 拒絕、被 PHI 閘升為 L3（符合任務書「SYN- 不應誤判為日期或電話」，但不是「不命中」）。
9. email 規則要求網域末段為字母，避免 `ast-rules@0.1.0` 這類版本字串被當成 email（測試中發現並修正）。

## 6. 已知限制

- 只用合成資料；沒接 OE 真實 AST 表；breakpoint 是合成的（`SYNTH-CLSI-like-2026`），不得用於臨床；ESBL／CRE 規則**未經感控簽核**；沒接真模型。
- 規則輸出只含複核提示；證據欄位會出現抗生素代碼與篩檢名稱（例如 OXA、cefoxitin screen）作為資料依據，不含建議、劑量或療程。
- H-3 的 `patient_pseudo_id` 對應表只在記憶體（重啟即失效），完整 `phi_access_log` 表與其他 tool 接線是 Phase 1。
- `feedback_event` 的自由文字與 diff 只經正則偵測：姓名、地名、親屬／雇主、稀有特徵偵測不到。
- 測試會在本機 `clinlims` 持續累積 append-only 資料列（`feedback_event` 等無法刪除，只能整表重建）。
- **HIPAA：今晚只做 H-1～H-5，未達成真實 ePHI 所需的全部控制（見 `hipaa_gap_v1.md` §7.3 的 17 道閘）。現有 `DEPLOYMENT_PRIVACY_MODE` 預設仍是 `dev_hybrid`，允許雲端 provider（`core/config.py`，未改）；BAA 閘只存在於新的 `phi_gate`，尚未接到既有 LLM 路徑——這是 Phase 1 的首要項目。試用站（公開 tunnel）不得放 PHI。**

## 7. 環境動作紀錄

| 動作 | 狀態 |
|---|---|
| PostgreSQL 17 `main` 原為 down，由我以 `pg_ctlcluster 17 main start` 啟動 | **已於 2026-12-08 19:28（台北）以 `pg_ctlcluster 17 main stop` 停止，`pg_lsclusters` 顯示 down（與起始狀態相同）**。注意：複驗時需要先啟動（見 §8） |
| `clinlims` 套用 migration 002（新增 3 張表、2 個函式、trigger、權限）；測試寫入資料列 | **未還原**（冪等；移除方式見 §8 最後一行）。`clinlims_sim` 由既有 `run_all.sh` 載入 labsim 資料（既有行為） |
| 埠 | 既有 e2e harness 使用 18090（agent）、18091（webhook mock，既有行為）、18092、15173，執行時皆空閒、結束後釋放；`--container` 未跑；18091 沒有被他人程序干擾 |
| 容器 | docker daemon 不可達，未碰任何容器；`oe-full-*`、trial-site、tunnelmole 未動 |
| 暫時物件 | 兩個 `--detach` worktree（R0 基準、TC-SCH-005 對照）已移除；harness 暫時 `.venv`／`frontend/node_modules` 符號連結已移除；`:8000` 的 uvicorn 不是我啟動的，未動 |
| 資料 | 合成資料在 `/workspace/research/antibiotic-cdss-dev-logs/data/seed{42,43,44}`（未 commit） |

## 8. 給 Mark 複驗的指令清單

```bash
cd /workspace/research/antibiotic-cdss-dev && git log --oneline 204764c..HEAD && git status --short
sudo pg_ctlcluster 17 main start        # 若為 down
export VENV=/workspace/repos/openelis-global-digital-employee/tests/digital-employee/.venv
cd tests/digital-employee && QA_PG_PORT=5432 LABSIM_ALLOW_LOAD=1 LLM_PROVIDER=mock $VENV/bin/python -m pytest -q
cd ../.. && VENV=$VENV tests/digital-employee/sim/run_all.sh --seed 43 --round RM1 --e2e
ln -s $VENV tests/digital-employee/.venv && (cd tests/digital-employee && QA_PG_PORT=5432 LABSIM_ALLOW_LOAD=1 PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright $VENV/bin/python sim/e2e/run_cdss_e2e.py --seed 43 --round RM1 --shots /tmp/cdss_shots_v1); rm tests/digital-employee/.venv
# 規則與 oracle
cd services/digital-employee && $VENV/bin/python -c "import sys,json;sys.path.insert(0,'.');from app.clinical.microsynth_adapter import MicroSynthDataset as D;from app.clinical.oracle_eval import evaluate;print(json.dumps(evaluate(D('/workspace/research/antibiotic-cdss-dev-logs/data/seed42')),indent=1))"
# 鏈驗證（唯讀；URL 以環境變數傳入，不印出）
cd ../.. && VERIFY_DATABASE_URL="<clinlims 的連線字串；沿用測試 fixtures 的本機設定，請勿貼進文件或日誌>" $VENV/bin/python -I tools/verify_chain.py   # 預期 OK、退出碼 0（verify_chain 的 OK／BROKEN 也由 test_verify_chain_ok／test_verify_chain_detects_tampering_and_restores 覆蓋）
# 零差異（輸出應為空）
git diff 314b17d --stat -- services/digital-employee/app/analytics/sql_guard.py services/digital-employee/app/hitl/manager.py services/digital-employee/app/webhook tools/lab-sim
git diff 314b17d --name-status -- tests/digital-employee | grep -v '^A'; git diff 204764c --stat -- tools/micro-synth
# 還原本機環境（若要）
sudo pg_ctlcluster 17 main stop
# 移除 migration 002 資料表（可選，需 superuser）：DROP TABLE agent_meta.feedback_event, agent_meta.ai_suggestion, agent_meta.de_task;
```
