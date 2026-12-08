# Pass 2 `P2-GLOSS`（術語表漂移）WARN 逐條處理（pass2_r1 的 117 條）

這項檢查是「英文含 sample／patient／analyzer… 而譯文沒有指定譯名」的**啟發式警告**，不是錯誤。逐類判定：

| 類別 | 數量 | 判定 | 說明 |
|---|---|---|---|
| sample→檢體 | 27 | 接受 24／修正 3 | 多為譯文語意已含（「轉運箱」「採檢」）或英文 `{sample}` 為佔位符。修正：`sidenav.label.order.qa`（誤為「質量保證複核」→「檢體核對」）、`eqa.order.form.title`（「EQA醫囑」→「EQA 檢體資訊」）、`eqa.sample.patient.readonly.title`、`shipment.reception.scanSampleButton`（「掃描」→「簽收檢體」）、`shipment.error.partialReception`、`database.clean.warning`（原譯漏掉「所有病人資料、檢體資料與結果」，屬安全相關，已補回） |
| patient→病人 | 13 | 接受 | 「Patient ID」依術語表譯「病歷號」；「Patient Date of Birth」→「出生日期」語意完整 |
| accession／lab number | 16 | 接受 | `{accession}` 為佔位符；GenBank accession 依台灣慣例為「登錄號」（已統一，原有「登入號」「登記號」） |
| referral→轉檢 | 2 | 接受 | 「轉出」「轉送外部參考實驗室」語意正確 |
| analyzer→儀器 | 46 | 接受 43／修正 3 | 多數為「Analyzer Bridge」產品名（保留英文）或欄位簡稱「類型」「名稱」（有欄位上下文）。修正：`analyzer.delete.unknown`（「未知錯誤」→「未知儀器」）、`analyzer.setup.verify.unresolved`（**譯文中殘留英文句子**，已改手動全譯） |
| panel→組合套餐 | 9 | 接受 8／修正 2 | 「組合」「套餐」簡稱可接受；`env.sample.testsAndPanels`（「麵板」誤轉）、`activityReportByPanel` 已修 |
| Dashboard→儀表板 | 3 | 接受 | 譯文語意取代（「檢體轉運管理」等） |
| validation→結果確認 | 1 | 接受 | 狀態說明句，語意為「儀器的目前狀態」 |
| QC→品管 | 1 | 接受 | 「無可用資料」語意完整 |

重跑 `pass2_r4`：P2-GLOSS 仍為 WARN（啟發式，接受的項目仍會命中），其餘 15 項 PASS、0 FAIL。
