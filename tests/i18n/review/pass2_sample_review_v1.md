# Pass 2 自我檢查：60 條抽樣審閱記錄（seed=20261208，作者自審，不算正式一遍）

判定：以台灣醫檢用語為準。審閱後修正（已寫入 `scripts/i18n/zhtw_lib.py` 規則並重新產生 zh_TW.json）：

| 問題 | 例 | 修正 |
|---|---|---|
| code 譯成「程式碼」 | storage.search.boxes.placeholder | 程式碼→代碼 |
| Slide 譯成「幻燈片」 | barcode.label.slide | 幻燈片→玻片 |
| Referral 譯成「轉診」 | reporting.design.type.REFERRALS | 轉診→轉檢（術語表） |
| Critical 譯成「緊急」 | microbiology.nce.critical、label.results.critical.banner.title | 緊急(值)→危急(值) |
| QC passed 譯成「已透過」 | eqa.inhouse.prep.homogeneity | 已透過→已通過 |
| test 譯成「檢驗專案」 | error.testCatalog.description.inUse | 檢驗專案→檢驗項目 |
| 「計劃」 | eqa.performance.subtitle | 計劃→計畫 |

其餘 50+ 條判定為可接受（術語與佔位符皆正確）。仍存在的已知品質缺口：部分上游簡體翻譯本身語意生硬（例如「EQA醫囑」對 EQA Sample Information），OpenCC 無法修復，需人工逐頁校閱（pass1 截圖）。
