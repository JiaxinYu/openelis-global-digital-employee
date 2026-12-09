# HIPAA 45 CFR 164.312 技術防護對照（v1）

| 條文 | 本系統對應 |
|---|---|
| (a)(1) 存取控制 | 科別授權（nginx auth_request → access-gateway）、DE 受限 view／SET LOCAL role、角色白名單 |
| (a)(2)(i) 唯一使用者識別 | 每人獨立帳號；DEMO 為共用示範帳號且受限 |
| (a)(2)(ii) 緊急存取程序（break-glass） | 緊急存取：由 OE 管理員以管理員帳號臨時授予科別／角色，事後於 oe_audit 可追溯；管理員解除停權與重設計數皆被稽核。流程：申請 → 管理員授予 → 限時 → 事後覆核。 |
| (a)(2)(iii) 自動登出 | 閒置 15 分鐘（ACL_IDLE_MINUTES） |
| (b) 稽核控制 | oe_audit 雜湊鏈、DE audit_log、guard_event 雜湊鏈（只存雜湊與遮蔽摘錄） |
| (c) 完整性 | 稽核鏈驗證、guard_strike 不可竄改觸發器 |
| (d) 人員／實體驗證 | OE 登入 + session；Basic 認證封鎖 |
| (e) 傳輸安全 | HTTPS（公開網址）、內部網路隔離 |

### 每週評分（v1.1.0）的個資處理
- 意見文字在**儲存前**去識別化（既有 `PHIRedactor`＋評分專用規則：姓名、病歷號、National ID、SIM 編號、電話、email、各種日期格式、≥6 位數字串）並截斷至 500 字；測試 `tests/guardrails/test_rating.py::test_phi_patterns_never_stored` 逐表（評分、開啟紀錄、guard_event、audit_logs）證明樣式不落地。限制：未標示的自由姓名無法用樣式辨識，表單已提示勿輸入病人資料；彙總只顯示統計與已去識別化意見。
- 意見經 guardrails 注入偵測：偵測到只拒存（400），不計違規、不停權；事件只存雜湊與類別，不存文字。
- 評分／略過／管理員重設／時間覆寫皆寫入 guard_event 雜湊鏈（並鏡射 oe_audit）；管理 API 僅限 OE 管理員，DEMO 不可用。

註：本表為工程對照，非法遵認證。
