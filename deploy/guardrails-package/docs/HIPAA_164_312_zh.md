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

註：本表為工程對照，非法遵認證。
