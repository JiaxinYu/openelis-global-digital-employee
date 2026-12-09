# micro-synth — 合成臨床微生物資料生成器

> **全部為合成資料，非臨床，僅供測試。** 不含任何真實病人資料；breakpoint 為自行設計、未經任何人簽核，不得用於臨床判讀。

只用 Python 標準函式庫（開發環境 Python 3.11；使用了 `X | None` 型別語法，需 ≥ 3.10）。獨立於 `tools/lab-sim/`（不 import、不修改它；既有 sim 測試依賴的預設輸出完全不受影響）。

## 用法

```bash
cd tools/micro-synth
python -m microsynth generate --seed 42 --profile small --out /tmp/ms42     # 約 0.3 秒、約 6 MB
python -m microsynth generate --seed 42 --profile mini  --out /tmp/ms42m
python -m microsynth stats --data /tmp/ms42                                 # 易讀表 + JSON
python -m microsynth stats --data /tmp/ms42 --json                          # 只印 JSON
python -m pytest tests -q          # 或 python -m pytest tools/micro-synth/tests -q（自 repo 根目錄）
```

### 參數

| 參數 | 說明 |
|---|---|
| `--seed N` | 隨機種子。以 `sha256(seed:stream)` 派生獨立子串流（plan／case:N／enc:N／inconsist／history），同 seed 逐位元組相同（`manifest.json` 含每檔 sha256，且不含時間戳） |
| `--profile small\|mini` | small：14 天、約 80 件培養／平日（週末 ×0.55），約 880 件培養、350–390 個 isolate；mini：4 天、約 220 件培養、約 100 個 isolate |
| `--prev KEY=VALUE`（可重複） | 覆寫抗藥表型盛行率，例如 `--prev mrsa=0.4 --prev crab=0.7`。鍵：`mrsa vre_efm vre_efa esbl_ecoli esbl_kpn esbl_pmi cre_kpn cre_ecoli cre_ecl crpa crab mr_cons` |
| `--inject-dirty` | 讓酵母（Candida）被配上抗細菌 AST（「髒資料」，預設 0），並在 truth 標 `dirty=true`＋`inconsistencies.type=yeast_antibacterial_ast` |

其餘比例寫在 `microsynth/params.py`（檢體分布、陽性率、菌種分布、多菌比例、病房、重複培養、時間參數、profile）。**所有數字的出處性質是「依任務規格所述公開監測報告的大致量級、合成」，未經任何醫院資料校準（未確認）。**

### 與「每天 25–40 件培養」的出入

要在真實陽性率下得到 300–500 個 isolate，small profile 的總培養量約 60–80 件／天（陽性培養約 20–30 件／天）。若嚴格取 25–40 件培養／天，isolate 只會有約 150–200 個。取捨：以 isolate 數與涵蓋下限優先。可改 `PROFILES["small"]["cultures_per_day"]`。

### 涵蓋注入（coverage injection）

自然抽樣不足時（VRE、CRE、CRPA、CRAB 常見），會「新增」符合條件的 culture（新病人、單一 isolate），不改動既有自然案例；這些 isolate 在 truth 標 `injected=true`、`injected_reason="coverage:<class>:<positive|negative>"`。因此 `blood`／`urine` 等的自然陽性率請以 `stats` 的「natural (non-injected)」表為準。

## 輸出檔（JSONL，鍵排序、LF、UTF-8）

詳細對照見 [`microsynth/mapping.md`](microsynth/mapping.md)（每次 generate 也會複製到輸出目錄）。

| 檔案 | 每列意義 | 重要欄位 |
|---|---|---|
| `patients` | 病人 | `patient_id`（`SYN-P#####`）、`mrn`（`SYN-M######`）、`gender`、`birth_date`、`age_years`、`synthetic` |
| `encounters` | 就診（每人 1 筆） | `ward_class`（ICU/WARD/ED/OPD）、`ward_code`、`is_icu`、`patient_origin`、`admission_date`、`discharge_date`、`antibiotic_exposure_30d` |
| `specimens` | 一件培養（≈ `micro_case`） | `case_id`、`specimen_type`（URINE/BLOOD/SPUTUM/WOUND/OTHER）、`specimen_subtype`、`collection_source`、`number_of_sets`、`sets_positive`、`collected_at/received_at/inoculated_at`、`signal_at`（血培報警）、`prelim_at/gram_at/id_at/ast_at/final_at/amended_at`、`growth_result`、`tat_*_min`、`stage`、`amended` |
| `culture_readings` | 分階段讀片 | `stage`（POSITIVE_SIGNAL→GROWTH_DETECTED→IDENTIFICATION→PRELIM_RELEASED→FINAL_RELEASED→AMENDED；陰性為 INCUBATING…）、`recorded_at`、`incubation_day`、`gram_morphologies` |
| `report_versions` | 報告版本 | `version_number`、`release_type`（PRELIMINARY/FINAL/AMENDED）、`stage_label`、`released_at`、`corrects_version_id` |
| `isolates` | 分離菌 | `organism_name`、`whonet_org_code`、`gram_stain`、`growth_quantity`、`significance`、`identification_*`、`phenotype_tags`、`phenotype_text`、`ast_performed` |
| `ast_runs` | 一次 AST | `technique`、`analyzer_expert_flags`（儀器 expert flag：ESBL/CRE/MRSA/VRE）、`breakpoint_version`、`started_at`、`analyzer_completed_at` |
| `ast_readings` | 每菌×每藥 | `antibiotic_code`、`method`（MIC/DISK/SCREEN）、`raw_text`（含 `<=`/`>=`）、`raw_value`、`disk_mm`、`instrument_interpretation`、`interpretation`（醫檢師最終）、`override_interpretation`、`override_reason` |
| `confirm_tests` | 確認試驗 | `test_type`（PBP2A_LATEX／ESBL_CONFIRM_DDST／CARBAPENEMASE_TEST／VAN_SCREEN_AGAR）、`result`、`detail`（KPC/NDM/OXA-48-like/IMP-VIM、vanA/vanB…） |
| `critical_communications` | 血培陽性 Gram 危急通報 | `communicated_at`、`read_back_done`、`acknowledgement_status` |
| `prior_history` | 首次培養前的舊培養 | `days_before_index`、`within_90d_of_index`（約 12% 為 91–150 天，用於測試工具是否排除）、`mdro_flags` |
| `truth_labels` | **真值（測試用，勿餵給被測工具）** | `labels`（mrsa/vre/cre/esbl_suspect/crpa/crab → positive/negative）、`applicable`、`injected`、`inconsistencies[]`、`dirty`、`is_contaminant`、`confirmed_mechanism`、`expected_/reported_expert_flags`、`prior_mdro_90d` |
| `breakpoints_synthetic.json` | 合成折點 | `version = SYNTH-CLSI-like-2026`、各藥 `s_max/r_min`、紙錠 `s_min/r_max`、內生性抗藥表 |
| `manifest.json` | 清單 | seed、profile、每檔筆數與 sha256 |

`truth.labels` 中「不適用」的菌種（例如 E. coli 對 MRSA）寫 `negative`，請以 `applicable` 判斷是否納入該類統計。

### 判讀不一致案例（每類 small 6 件、mini 2 件）

`instrument_sir_mic_conflict`（儀器 S/I/R 與 MIC 推導 S↔R 矛盾）、`tech_override_differs`（醫檢師覆寫與儀器不同）、`esbl_flag_unsupported`（儀器標 ESBL 但頭孢菌素 MIC 不支持）、`fox_screen_pos_oxa_S`（cefoxitin screen 陽性但 oxacillin 報 S；真值 MRSA）、`carbapenem_high_no_cre_flag`（碳青黴烯 MIC 高但未標 CRE；真值 CRE）、`intrinsic_resistance_reported_S`（內生性抗藥誤報 S）、`mrsa_text_no_mic_evidence`（MRSA 文字標記無 MIC 證據；真值非 MRSA）、`yeast_antibacterial_ast`（僅 `--inject-dirty`）。一個 isolate 最多一種不一致；細節在 `truth.inconsistencies[].detail`。

## 已 commit 的資料

`data/seed42-mini-v1/`（mini，約 1.6 MB）。small seed 42 約 6.2 MB（> 5 MB 門檻），依規定改 commit mini；small 隨時可用 `generate --seed 42 --profile small` 重現（逐位元組相同）。seed 43、44 不 commit。

## 資料字典補充

- 時間一律 ISO8601 `+08:00`，由 lognormal（採檢→收件中位約 65 分、收件→接種中位約 25 分）與固定窗（血培報警 12–24h → Gram 初報；非血培 18–24h 初報；ID／AST 初報 24–48h；終報 48–72h；陰性血培 120h）產生；更正版本約 1.5%。
- MIC 在 2 倍稀釋階 `0.06 … 256`，並依各藥「儀器報告範圍」截斷成 `<=low`／`>=high`。Disk 以約 5% 比率取代 MIC（有紙錠折點的藥）。
- 內生性抗藥：K. pneumoniae 對 ampicillin 恆 R；E. cloacae 對 ampicillin／amoxicillin-clavulanate／cefazolin 恆 R；Proteus／Morganella 對 imipenem MIC 自然偏高（可達 R 折點）但真值為非 CRE（`intrinsic_confounds=IPM_elevated_intrinsic`）；P. aeruginosa 不測 ertapenem 與第三代頭孢。
- colistin 只有 I/R（`s_max=null`），僅以 broth microdilution 報告，已在 reading 加註簡化說明。
- 酵母（Candida）預設完全沒有 AST。

## 限制

1. **合成、非臨床**：MIC 分布、表型共抗藥性、確認試驗陽性率、危急通報時間都是假設值，沒有對任何真實資料校準。
2. **breakpoint 未經簽核**：數值「接近 CLSI 形狀但獨立設計」，部分藥物刻意偏移；不可當臨床折點，也不等於 OE 內 `micro_breakpoint_rule` 的任何版本。
3. WHONET 菌種／抗生素代碼依常見用法填寫，未對照 OE `micro_whonet_*` 種子資料（未確認）。
4. 未涵蓋：結核／黴菌 AST、厭氧菌、血清型、QC 菌株、AmpC／ESBL 共存的細部機制、跨院共用病人、儀器錯誤碼、人類回饋（接受／修改／駁回）。
5. 病人只有單次就診；歷史培養只有 `prior_history`（菌種與 MDRO 標記，無 MIC）。
6. 部分菌（S. maltophilia、Streptococcus、Micrococcus、Corynebacterium）沒有 AST panel。
7. 不能直接匯入 OE：沒有 `micro_*` DDL 的沙盒需另外載入（見 `docs/digital-employee/micro_data_gap_v1.md`）。
