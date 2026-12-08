# zh-TW（台灣繁體中文）術語表 v1

用途：`frontend/src/languages/zh_TW.json`、數位醫檢師 widget 字典與後端 `localization_zh.sql` 的統一用語。
`scripts/i18n/build_zh_tw.py` 會依本表的「禁用詞」自動替換並檢查；`tests/i18n/pass2_static.py` 會檢查一致性。

## 一、指定譯名（英文 → 台灣醫檢用語）

| 英文 | 譯名 | 備註 |
|---|---|---|
| sample / specimen | 檢體 | 不用「樣本」「標本」 |
| sample type | 檢體類型 | |
| test | 檢驗／檢驗項目 | 名詞用「檢驗項目」，動作用「檢驗」 |
| order | 醫囑 | 「檢驗醫囑」亦可；動詞 order = 開立 |
| accession number / lab number | 檢體編號 | 全站統一，不用「檢驗單號」 |
| patient ID / patient number | 病歷號 | |
| patient | 病人 | 不用「患者」 |
| lab unit / test section | 科別 | 不用「科室」 |
| result | 結果 | |
| validation / validate | 結果確認（審核） | 動作「確認」；整體流程「結果審核」 |
| report | 報告 | |
| interpretation | 結果判讀 | |
| microbiology | 微生物 | |
| AST / antimicrobial susceptibility testing | 抗生素感受性試驗 | 縮寫 AST 可保留 |
| culture | 培養 | |
| reference range | 參考值範圍 | |
| panel | 組合套餐 | |
| reflex test | 反射檢驗 | |
| referral | 轉檢 | |
| collection | 採檢 | |
| reception | 櫃檯／收件 | |
| analyzer | 儀器 | 不用「分析儀」「分析器」 |
| QC / quality control | 品管 | |
| non-conforming event | 不符合事件 | |
| workplan | 工作清單 | |
| worklist | 工作清單 | |
| Dashboard | 儀表板 | |
| settings | 設定 | |
| information | 資訊 | |
| default | 預設 | |
| video | 影片 | |
| user | 使用者 | |
| login / log in | 登入 | |
| logout | 登出 | |
| save | 儲存 | |
| print | 列印 | |
| search | 搜尋 | |
| delete | 刪除 | |
| cancel | 取消 | |
| submit | 送出 | |
| upload / download | 上傳／下載 | |
| file | 檔案 | |
| data / database | 資料／資料庫 | |
| software | 軟體 | |
| program | 程式 | |
| network | 網路 | |
| link | 連結 | |
| create | 建立 | |
| role | 角色 | |
| permission | 權限 | |
| password | 密碼 | |
| barcode | 條碼 | |
| label | 標籤 | |
| unit | 單位 | |
| method | 方法 | |
| pathology | 病理 | |
| immunohistochemistry | 免疫組織化學 | |
| Digital MT | 數位醫檢師 | widget 名稱（en 維持 Digital MT） |

## 二、保留英文

OpenELIS、FHIR、HL7、LOINC、SNOMED、ICD、QR、ID、Email、URL、API、PDF、CSV、LIS、AST、MIC、WHONET、ASTM、Bridge 等專有名詞／縮寫。
`{placeholder}`、ICU `plural/select` 語法、HTML 標籤、`\n` 一律與英文完全一致。

## 三、禁用詞（簡體字／大陸用語）→ 改用

| 禁用 | 改用 | | 禁用 | 改用 |
|---|---|---|---|---|
| 樣本 | 檢體 | | 標本 | 檢體 |
| 信息 | 資訊 | | 默認 | 預設 |
| 視頻 | 影片 | | 軟件 | 軟體 |
| 程序（指軟體） | 程式 | | 數據 | 資料 |
| 網絡 | 網路 | | 用戶 | 使用者 |
| 創建 | 建立 | | 設置 | 設定 |
| 打印 | 列印 | | 保存 | 儲存 |
| 登錄 | 登入 | | 鏈接 | 連結 |
| 質控 | 品管 | | 科室 | 科別 |
| 檢測 | 檢驗 | | 化驗 | 檢驗 |
| 患者 | 病人 | | 文件（指 file） | 檔案 |
| 服務器 | 伺服器 | | 界面 | 介面 |
| 激活 | 啟用 | | 緩存 | 快取 |
| 重啟/重啟 | 重新啟動 | | 搜索 | 搜尋 |
| 屏幕 | 螢幕 | | 內存 | 記憶體 |
| 字段 | 欄位 | | 郵件 | 電子郵件 |
| 批量 | 批次 | | 項目（指 item） | 項目（可）／專案（禁用於 project 以外） |
| 分析儀 | 儀器 | | 質量 | 品質 |
| 支持 | 支援 | | 授權碼 | 授權碼 |
| 導入／導出 | 匯入／匯出 | | 掃描 | 掃描 |
| 優化 | 最佳化 | | 備註 | 備註 |

補充規則（pass2 人工抽樣後新增）：

| 大陸／機翻用語 | 台灣用語 | 說明 |
|---|---|---|
| 登錄（login） | 登入 | 例外：accession number 的「登錄號」是台灣標準譯名（GenBank 登錄號），允許 |
| 透過率／未透過／品管透過 | 通過率／未通過／品管通過 | pass 的語意；「透過」只用於 via（OpenCC 會把「通過」轉成「透過」） |
| 只讀／丟失 | 唯讀／遺失 | |
| 分配（assign） | 指派 | 僅當英文原文是 assign |
| 釋出（release 報告／結果） | 發出 | 僅當英文原文是 release |
| 質量（quality） | 品質 | 例外：LOINC `[質量/體積]` 的 mass 保留 |
| “…” 引號 | 「…」 | 台灣標點慣例 |

簡體字（如「检测」「样本」「设置」）一律不得出現；`pass2_static.py` 以 OpenCC `s2t` 往返比對偵測。

## 四、自動替換規則（`scripts/i18n/zhtw_lib.py` 的 FORBIDDEN）

除上表外，產生 zh_TW.json 時還會統一：訂單→醫囑、實驗室編號→檢體編號、參考範圍→參考值範圍、工作列表→工作清單、
檢驗科別／實驗室單元→科別、病人ID→病歷號、啟用/禁用→啟用／停用、活躍→啟用中、匹配→比對（不匹配→不符）、
臨床醫生→臨床醫師、生成→產生、錄入→輸入、採集→採檢、批准→核准、許可權→權限、型別→類型、對映→對應、
訪問→存取、覆製→複製（OpenCC 產物）、配置→設定、當前→目前、模板→範本、協議→通訊協定、
英文原文為 panel（檢驗組合）時「面板」→組合套餐。
