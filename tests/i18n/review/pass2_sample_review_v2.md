# Pass 2 抽樣 60 條 — 審閱判定（對象：`pass2_r1/pass2_sample_v1.md`，seed=20261208）

審閱者：Claude（以台灣醫檢用語、術語表 `docs/i18n/zh-TW-glossary.md` 為準；**屬機器輔助的自審，不等同台灣醫檢師的正式審閱**，正式審閱仍須由人工完成）。
判定：OK＝可接受；修正＝已在產生規則／手動表修正並重建 zh_TW.json（`pass2_r4` 重跑 15 PASS／1 WARN／0 FAIL）；接受＝有瑕疵但不處理，附理由。

| # | key | 判定 | 說明 |
|---|---|---|---|
| 1,3,8,9,10,13,15,16,17,18,19,20,21,23,24,26,27,29,31,33,37,40,43,44,45,47,48,49,50,52,56,57,58,59,60 | — | OK | 術語（檢體／儀器／組合套餐／科別／轉檢／危急）與佔位符皆正確 |
| 2 | error.panel.tests.activeNeedsTest | 修正 | 引號 “ ” → 「」（台灣慣用） |
| 4 | storage.search.boxes.placeholder | 接受 | 「按標籤」在台灣也通用（「依」較佳，不影響理解） |
| 5 | order.complete.processing.description.plain | 修正 | 引號 → 「」 |
| 6 | microbiology.isolateWorkspace.sample-item | OK | |
| 7 | configuration.sampleType.assign.explain | 修正 | 「重新分配」→「重新指派」（assign；規則：en 含 assign 時 分配→指派） |
| 11 | siteInformation.description.allowBulkReleaseClear | OK | 「發佈」可接受 |
| 12 | label.validation.bulk.signed | OK | plural 只留 other，中文無單複數，ICU 解析通過 |
| 14 | reportQueue.empty | OK | |
| 22 | description.sampleType | 接受 | 「訂購」偏生硬（台灣多用「開立」），上游原句；列為後續人工潤飾 |
| 25 | analyzerType.mappingEditor.reason.result.no_match | 接受 | 「答案」語意生硬，上游原譯；列後續潤飾 |
| 28 | eqa.provider.followups.responseText | OK | |
| 30 | errorBoundary.route.samplePatientEntry.message | **修正（真缺陷）** | 原譯「載入檢體病人輸入時出錯，請重試」與英文不符（上游 zh 為舊版英文的翻譯）。同系列 6 條（patientResultsViewer／resultsSearch／storage／analyzers／analyzerResults）一併改手動翻譯 |
| 32 | error.testCatalog.sampleResults.valueTooLong | OK | |
| 34 | label.results.critical.banner.title | OK | 「危急值」正確；破折號可接受 |
| 35 | eqa.performance.subtitle | **修正（真缺陷）** | 「透過率」應為「通過率」（OpenCC 把 pass=通過 轉成「透過」）。規則新增：未透過／品管透過／檢查透過／透過率／透過驗收／透過審核 → 通過。`label.qc.pass` 手動改「通過」。全檔「透過率」4→0 |
| 36 | instructions.test.activation.sort | OK | |
| 38 | error.testCatalog.description.inUse | OK | |
| 39 | analyzer.fieldMapping.pendingCodes.empty | OK | |
| 41 | label.testCatalog.reflexCalc.reflex.helper | 修正 | 引號 → 「」；「主列表」「反射規則」沿用產品選單用語 |
| 42 | label.testCatalog.labels.remove.body | 修正 | 引號 → 「」 |
| 46 | qa.qi.dashboard.tile.tat.tooltip | OK | |
| 51 | order.rangeNotApplied.warning.subtitle | 修正 | 「釋出」→「發出」（release；規則：en 含 release 時） |
| 53 | analyzer.setup.title | OK | |
| 54 | analyzer.activation.blocker.labUnit | 修正 | 「分配」→「指派」（有效→啟用中 未改，列後續潤飾） |
| 55 | microbiology.incoming.confirmRelease | OK | |

## 順帶處理的全檔規則（來自抽樣與 GLOSS 複核，皆有證據）
- 引號 “ ” → 「」：175 處。
- 質量→品質（外部質量評估→外部品質評估、質量保證→品質保證）：27→1（保留 LOINC `[質量/體積]`，那是 mass）。
- 只讀→唯讀（19→0）、丟失→遺失（25→0）、登入號／登記號→登錄號（accession 的台灣標準譯名）。
- 放寬：偵測器 `find_forbidden` 對「登錄號」不再報「登錄」（理由：登錄號≠login；其餘「登錄」仍禁用）。
