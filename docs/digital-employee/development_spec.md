# OpenELIS Global 數位員工系統 — 開發規格書（Development Specification）

- **文件版本**：`v1.0-draft`
- **目標系統**：[OpenELIS Global 2](https://openelis-global.org/)（`DIGI-UW/OpenELIS-Global-2`，Java 21 / Spring Boot + React IBM Carbon + PostgreSQL `clinlims`）
- **架構方案**：方案一 — 獨立 Python FastAPI Agent 微服務 ＋ OpenELIS React 輕量嵌入右下角常駐 Widget ＋ OpenELIS Spring Boot 薄層 Auth/RBAC Bridge
- **語系支援**：預設 **English (`en`)**，支援即時切換 **繁體中文 (`zh-TW`)**
- **開發與測試治理**：強制拆分 **Dev Agent（開發實作）** 與 **QA / Test Agent（獨立測試驗收）** 雙 Agent 執行

---

## 1. 專案目標與設計原則

### 1.1 專案目標
在 OpenELIS Global 臨床與公衛實驗室資訊系統（LIS/LIMS）右下角嵌入常駐型「數位員工（Digital Employee）」，讓實驗室人員與管理者隨時透過自然語言或快速操作介面，完成以下四大類任務：
1. **排程報表（Scheduled Reporting）**：定時自動彙整檢驗統計摘要（檢體量、TAT 週轉時間、待驗證案件數等）。
2. **排程巡檢與主動警示（Scheduled Monitoring & Alerts）**：定時偵測逾期未完成檢驗、異常/危急值結果、未處理不合格事件（NCE），於右下角主動提醒並支援 **Webhook** 外部通知。
3. **即時資料分析（Ad-hoc Analytics）**：以自然語言查詢 OpenELIS 資料，產出統計表格、互動圖表，並支援匯出 CSV 與 PDF 報表。
4. **操作協助與表單直接填寫（Guided Assistance & Direct Form Fill — Option B）**：提供系統操作導引、頁面快速跳轉、待辦整理，並在使用者明確確認（HITL）後**直接協助填寫目前畫面上的表單欄位**（最終送出／儲存一律保留給人工執行）。

### 1.2 核心設計原則
- **臨床主系統零干擾（Fault Isolation）**：數位員工服務獨立運行於 Python 容器；當 Agent 服務重啟或異常時，OpenELIS 主檢驗流程 100% 正常運作，前端 Widget 僅優雅降級為離線狀態提示。
- **低侵入性整合（Minimal Core Footprint）**：OpenELIS 核心專案僅做最小必要改動（React 全域外殼掛載 Widget、Spring Boot 薄層認證代理與少量唯讀檢視支援），大幅降低未來同步上游官方版本的合併衝突。
- **醫療資料隱私優先（Clinical Privacy & Local-First）**：
  - 所有資料查詢與動作嚴格受限於登入使用者的 **OpenELIS RBAC 角色權限**。
  - 開發前期支援可切換式 LLM Provider（Mock / OpenAI-compatible / Gemini / Claude），未來地端落地無縫切換至 **Ollama / vLLM** 私有模型，並提供 `local_only` 防呆模式與 **PHI/PII 去識別化過濾器**。
- **可控自動化（Human-in-the-Loop & Auditability）**：預設唯讀；所有表單填寫執行、排程建立/異動、Webhook 設定、或透過代理進行的系統異動，皆必須經由使用者於對話框內點擊確認並完整留存不可篡改的 **Audit Log**。

---

## 2. 系統架構設計

### 2.1 整體系統架構圖

```mermaid
flowchart LR
    subgraph Browser["使用者瀏覽器 (OpenELIS React Carbon UI)"]
        OEUI["OpenELIS 既有機制與表單頁面"]
        Widget["右下角常駐 Digital Employee Widget"]
        FormBridge["FormActionBridge (React 受控表單安全寫入)"]
        Widget <--> FormBridge
        FormBridge <--> OEUI
    end

    subgraph OpenELIS["OpenELIS Global Backend (Java Spring Boot)"]
        Auth["Spring Security Session & RBAC"]
        BridgeCtrl["DigitalEmployeeBridgeController (/rest/digital-employee/**)"]
        Auth --> BridgeCtrl
    end

    subgraph AgentSvc["Digital Employee Service (Python FastAPI)"]
        Verify["Context Signature Verifier"]
        Orchestrator["Agent Orchestrator & Tool Router"]
        HITL["HITL Confirmation Manager"]
        Analytics["Analytics Engine & Guarded SQL"]
        Scheduler["APScheduler Task Runner"]
        Webhook["Webhook Dispatcher (HMAC + SSRF Guard)"]
        Audit["Append-Only Audit Logger"]
        LLMAdapter["Pluggable LLM Provider Adapter"]
        Verify --> Orchestrator
        Orchestrator --> HITL
        Orchestrator --> Analytics
        Orchestrator --> Scheduler
        Orchestrator --> LLMAdapter
        Scheduler --> Analytics
        Scheduler --> Webhook
        Orchestrator --> Audit
        HITL --> Audit
        Scheduler --> Audit
    end

    subgraph Storage["PostgreSQL Database"]
        Clinlims["clinlims schema (專屬唯讀 Role: oe_agent_ro)"]
        AgentDB["agent_meta schema (排程/對話/通知/稽核/Webhook)"]
    end

    subgraph External["LLM 與外部通知目標"]
        MockLLM["Mock / Rule Engine (Dev & Test)"]
        CloudLLM["Cloud LLM API (OpenAI / Gemini / Claude)"]
        LocalLLM["Local LLM (Ollama / vLLM)"]
        WebhookTarget["External Webhook Endpoint (HTTPS)"]
    end

    Widget <-->|"HTTPS 同源 Cookie + SSE"| BridgeCtrl
    BridgeCtrl <-->|"內網 HTTP + HMAC-SHA256 Context Header"| Verify
    Analytics -->|"Read-Only SQL"| Clinlims
    AgentSvc <-->|"Read/Write"| AgentDB
    LLMAdapter --> MockLLM
    LLMAdapter --> CloudLLM
    LLMAdapter --> LocalLLM
    Webhook -->|"HTTPS POST + HMAC Signature"| WebhookTarget
```

### 2.2 跨服務認證與 RBAC 傳遞流程

為避免瀏覽器直連 Python 服務導致的跨域（CORS）、Session 偽造或權限繞過風險，所有前端請求一律經由 OpenELIS Spring Boot 既有同源路徑 `/rest/digital-employee/**` 代理轉發。

```mermaid
sequenceDiagram
    participant U as 使用者瀏覽器 (Widget)
    participant OE as OpenELIS Spring Boot Bridge
    participant AG as Python FastAPI Agent
    participant DB as PostgreSQL (clinlims / agent_meta)

    U->>OE: POST /rest/digital-employee/chat (附帶 JSESSIONID Cookie & CSRF Token)
    OE->>OE: 驗證 Spring Security Session 是否有效
    alt 未登入或 Session 過期
        OE-->>U: 401 Unauthorized
    else 驗證通過
        OE->>OE: 解析 UserId, LoginName, Roles, LabUnits, Locale
        OE->>OE: 組合 Base64 JSON Context 並以共享密鑰計算 HMAC-SHA256 簽章 (含 timestamp, nonce)
        OE->>AG: POST /internal/v1/chat (Headers: X-OE-Agent-Context, X-OE-Agent-Timestamp, X-OE-Agent-Signature)
        AG->>AG: 驗證簽章有效且時間差 <= 30 秒
        AG->>AG: 依據 User Roles 載入可用 Tool 白名單與資料範圍
        AG->>DB: 以 oe_agent_ro 執行授權唯讀查詢 / 寫入 agent_meta.audit_logs
        AG-->>OE: 回傳結構化回應 (文字 / 圖表 / HITL 預覽卡片 / SSE 串流)
        OE-->>U: 透傳回應至右下角 Widget
    end
```

---

## 3. 功能需求規格（Functional Requirements）

### FR-001：右下角常駐數位員工 Widget（React + IBM Carbon）
- **FR-001.1 掛載位置與外觀**：
  - 掛載於 OpenELIS React 主外殼（`frontend/src/App.jsx` 登入後的 Layout 層），固定顯示於視窗右下角（`position: fixed; right: 24px; bottom: 24px`），不影響原有頁面捲動、表單按鈕或 Carbon Modal 操作。
  - 收合狀態顯示浮動啟動按鈕（Launcher FAB），附帶**未讀警示紅點數字**與排程異常警示色標（Warning/Critical）。
  - 展開狀態為抽屜式面板（預設寬度 `420px`、高度 `640px`，支援「展開寬版 `760px`」與「收合」切換），完全遵循 IBM Carbon Design System 元件與視覺風格。
- **FR-001.2 功能分頁**：
  - **Chat（對話與分析）**：自然語言對話流、快速指令範本（Quick Prompts）、圖表/表格 inline 渲染、CSV/PDF 下載按鈕、HITL 確認卡片、表單預填預覽卡片。
  - **Schedules（排程任務）**：檢視/搜尋既有排程、啟用/停用切換、立即試跑（Run Now）、查看執行歷史與錯誤訊息。
  - **Alerts & Reports（主動通知與報表中心）**：顯示排程巡檢告警與產出報表清單、一鍵標記已讀、下載歷史報表。
  - **Settings & Audit（設定與稽核）**：Webhook 管理入口（依權限顯示）、個人操作稽核紀錄查詢（管理員可檢視全域紀錄）。
- **FR-001.3 多語系切換（i18n）**：
  - 預設語系為 **English (`en`)**。
  - Widget 標頭內建語系切換器（`EN / 繁體中文`），切換後即時更新 Widget 所有標籤、提示詞範本、系統訊息與 Agent 回覆語系，並記憶於使用者偏好設定。
  - 嚴格遵守 OpenELIS 前端 `react-intl` 規範：所有新增翻譯鍵集中於 `digitalEmployee.*` 命名空間，避免與 OpenELIS 核心鍵重複或衝突，同時提供完整的 `en` 與 `zh-TW` 字典。
- **FR-001.4 頁面上下文與跨頁持久化**：
  - 透過 React Router 監聽目前路徑，將「目前頁面名稱、可協助的表單欄位 metadata」提供給 Agent；路由切換時對話紀錄保留不中斷。
  - 若使用者導航至 OpenELIS 尚未改寫為 React 的舊版 JSP 頁面，Widget 提示目前頁面不支援自動填表，但仍可進行資料查詢與分析。
- **FR-001.5 測試錨點契約（UI Testability Contract）**：
  - 所有互動元件皆須提供穩定的 `data-testid` 屬性（如 `de-launcher-btn`, `de-panel`, `de-lang-toggle`, `de-chat-input`, `de-chat-send`, `de-hitl-confirm-btn`, `de-hitl-reject-btn`, `de-form-undo-btn`, `de-unread-badge`），供獨立 QA / Test Agent 執行 E2E 測試。

---

### FR-002：排程任務系統（定期報表與異常巡檢）
- **FR-002.1 支援的排程任務類型（內建 6 大標準模板）**：

| 模板代碼 | 類別 | 預設功能說明 | 預設建議頻率 | 所需最小 RBAC 權限 |
| :--- | :--- | :--- | :--- | :--- |
| `REPORT_LAB_VOLUME` | 排程報表 | 統計指定期間檢體接收量、檢驗項目分布與科別佔比 | 每日 / 每週 | `Reports` 或 `Results` |
| `REPORT_TAT_SUMMARY` | 排程報表 | 計算各檢驗項目平均/P90 週轉時間（TAT）與超標清單 | 每日 / 每週 | `Reports`、`Results` 或 `Validation`（技師僅限本單位彙總數字，不含逐病人列與他單位） |
| `REPORT_PENDING_VALIDATION` | 排程報表 | 彙整已輸入結果但尚未驗證的檢驗數量與最久等待時間 | 每 4 小時 / 每日 | `Validation` 或 `Reports` |
| `MONITOR_OVERDUE_TESTS` | 巡檢警示 | 偵測超過設定閾值（預設 24h）未完成的檢驗單並觸發警示 | 每小時 | `Results` 或 `Validation` |
| `MONITOR_ABNORMAL_RESULTS` | 巡檢警示 | 偵測超出參考區間或標記為異常/危急值的最新結果並警示 | 每 30 分鐘 | `Results` 或 `Validation` |
| `MONITOR_OPEN_NONCONFORMITIES` | 巡檢警示 | 偵測未結案超過閾值天數的不合格事件（NCE）並提醒 | 每日 | `NonConformity` 或 `Admin` |

- **FR-002.2 排程生命週期與規則**：
  - 使用者可透過自然語言（如 `"Schedule a weekly TAT report every Monday at 08:00"`）或排程表單建立任務。
  - 建立、修改、刪除、啟用/停用排程皆屬 **Tier 2 寫入動作**，必須先產生確認卡片，經使用者點擊確認（HITL）後才寫入 `agent_meta.schedules` 並註冊至 APScheduler。
  - 支援標準 5 欄 Cron 表達式（含時區設定，預設跟隨系統時區或 UTC）與嚴格防呆檢查（最小執行間隔不得低於 5 分鐘，防止系統過載）。
  - 支援 **Run Now（立即執行）** 與執行歷史查詢（記錄開始時間、結束時間、狀態 `SUCCESS / FAILED / SKIPPED_AUTH`、產出檔案 ID、告警筆數、錯誤堆疊摘要）。
  - **權限撤銷保護**：排程每次觸發前須向 OpenELIS Bridge 驗證建立者帳號是否仍有效且仍具備該模板所需 RBAC 權限；若失效則自動將排程設為 `PAUSED_AUTH_REVOKED` 並寫入 Audit Log。

---

### FR-003：系統內通知與 Webhook 外部通知
- **FR-003.1 系統內主動通知**：
  - 排程執行完畢或巡檢觸發警示時，於 `agent_meta.notifications` 建立通知紀錄。
  - 前端透過 SSE（`/rest/digital-employee/notifications/stream`）即時接收新通知（連線中斷時自動降級為 30 秒輪詢並自動重連），更新右下角紅點與 Toast 提醒。
  - 通知包含嚴重等級（`INFO`, `WARNING`, `CRITICAL`）、摘要指標與對應報表下載連結。
- **FR-003.2 Webhook 外部通知規格**：
  - 支援每個排程任務綁定一或多個已註冊的 Webhook 目標（設定需具對應權限並經 HITL 確認）。
  - **標準 JSON Payload（預設 PHI-Safe，不含病患明文姓名、身分證號等個資）**：
    ```json
    {
      "event_id": "evt_01J9X...",
      "event_type": "schedule.alert",
      "timestamp": "2026-12-02T08:00:05Z",
      "severity": "WARNING",
      "schedule_id": "sch_01J9W...",
      "schedule_name": "Hourly Overdue Test Check",
      "template_code": "MONITOR_OVERDUE_TESTS",
      "summary": "Detected 12 overdue tests exceeding 24h threshold.",
      "metrics": {
        "overdue_count": 12,
        "max_delay_hours": 41.5,
        "threshold_hours": 24
      },
      "source": "openelis-digital-employee"
    }
    ```
  - **Webhook 簽章驗證**：
    - 每個 Webhook 設定獨立的 `secret`（儲存時加密，介面僅於建立時顯示一次）。
    - 發送時附帶 Header：`X-OE-Webhook-Timestamp` 與 `X-OE-Webhook-Signature: sha256=<HMAC_SHA256(secret, timestamp + "." + raw_body)>`。
  - **SSRF 安全防護（強制）**：
    - 僅允許 `https://` 協議（僅當環境變數 `WEBHOOK_ALLOW_HTTP_ALLOWLIST` 明確指定開發/測試 host 時放行該精準白名單）。
    - 發送前即時解析目標 DNS 並檢驗所有解析出的 IP，嚴格阻擋：`127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `::1`, `fc00::/7`, `fe80::/10`。
    - 禁止自動跟隨 HTTP 3xx 重導向（`follow_redirects=False`），防止 Redirect-based SSRF。
  - **可靠性與測試**：
    - 單次請求逾時 10 秒；遇到網路逾時或 HTTP 5xx / 429 時採指數退避重試（最多 3 次：5s → 30s → 120s），仍失敗則寫入 `agent_meta.webhook_deliveries` 標記為 `DEAD_LETTER`。
    - 提供「發送測試事件（`POST /webhooks/{id}/test`）」按鈕，即時回傳狀態碼與延遲毫秒數。

---

### FR-004：即時資料分析與報表匯出
- **FR-004.1 兩層式安全分析引擎**：
  1. **第一層：語意分析工具（Semantic Tools，優先使用）**：針對常見實驗室分析（檢體量趨勢、TAT 分布、陽性率/異常率、各檢驗科工作負荷、待驗證積壓量、NCE 分類統計）提供預編譯參數化 SQL 工具，確保口徑一致與零 SQL 注入風險。
  2. **第二層：受限唯讀探索查詢（Guarded Read-Only SQL）**：當使用者提出彈性維度篩選或跨欄位統計時，由 LLM 生成查詢並經由 **SQL Guard 校驗器**（以 `sqlglot` 解析 AST）嚴格審查：
     - 僅允許單一 `SELECT` 語句（禁止多語句 `;`、禁止任何 `INSERT/UPDATE/DELETE/DROP/ALTER/TRUNCATE/CREATE/GRANT/COPY` 或系統危險函式如 `pg_read_file`, `pg_sleep`, `dblink`）。
     - 僅允許存取白名單內的 `clinlims` 統計視圖／資料表（且依使用者 RBAC 決定是否允許存取病患或結果細項）。
     - 自動強制注入上限 `LIMIT 1000`（若查詢未指定或超過上限），並以 PostgreSQL 唯讀帳號 `oe_agent_ro` 搭配 `SET LOCAL statement_timeout = '10000ms'` 與 `READ ONLY` Transaction 執行。
- **FR-004.2 視覺化與匯出**：
  - 後端回傳標準化分析結果物件（`summary_text`, `kpi_cards`, `chart_spec` 支援 `bar / line / pie / area`, `table_columns`, `table_rows`, `export_token`）。
  - 前端 Widget 以圖表元件渲染，並提供一鍵下載：
    - **CSV**：UTF-8 with BOM（確保中文字於 Excel 正常顯示），並防範 CSV Formula Injection（自動對 `=`, `+`, `-`, `@` 開頭的儲存格加前綴轉義）。
    - **PDF**：含報表標題、查詢條件、產生時間、產出者、KPI 摘要與資料表格。

---

### FR-005：操作協助與直接表單操控（方案 B — Direct Form Fill）
- **FR-005.1 導航與操作引導**：
  - 提供 OpenELIS 核心流程問答（如檢體登記、批次入件、結果輸入、結果驗證、NCE 登錄、報表匯出）與一鍵 Deep Link 跳轉至對應 React 路由。
  - 支援彙整目前登入使用者的待辦摘要（例如「今天有哪些待我驗證的樣本？」）。
- **FR-005.2 直接操控頁面表單（FormActionBridge — Option B）**：
  - **目標頁面支援範圍（Phase 1 優先涵蓋）**：
    - 樣本／檢驗單登記表單（Sample / Order Entry）
    - 病患基本資料查詢與表單（Patient Entry / Search）
    - 檢驗結果篩選與輸入表單（Result Entry / Validation Filter）
    - 不合格事件登錄表單（Non-Conformity Event Entry）
  - **安全互動四步驟（強制 HITL + 禁止自動送出）**：
    1. **上下文辨識**：Widget 透過 `FormActionBridge` 掃描目前頁面註冊（或符合 Carbon Form 規範）的可填寫欄位清單（`fieldId`, `label`, `type`, `options`, `currentValue`, `disabled`）。
    2. **填寫預覽卡片（Fill Preview Card）**：Agent 解析使用者指令後，回傳結構化 `form_fill_plan`，對話框內顯示表格列出每個目標欄位的 `欄位名稱 | 目前值 → 建議新值`（若某欄位不存在、為唯讀或不在白名單內，則明確標示略過原因）。
    3. **人工確認與安全寫入**：使用者點擊 **`Apply to Form（確認填入）`** 後，`FormActionBridge` 才將值寫入頁面：
       - 優先呼叫該頁面向 Bridge 註冊的 React `setFieldValue` callback；
       - 若該表單為一般 Carbon Input / Select / TextArea / Checkbox，則使用安全 DOM 原生 setter 搭配派發 `input` / `change` 事件以確保 React 受控元件狀態與表單驗證同步更新。
       - 每個成功填入的欄位周圍顯示短暫高亮外框（`data-de-filled="true"`）與標記，同時在 Widget 顯示 **`Undo（還原此次填寫）`** 按鈕，可一鍵恢復填寫前的快照值。
    4. **硬性安全禁令（No Auto-Submit）**：
       - `FormActionBridge` 與 Agent Tool 層**嚴格禁止**觸發任何 `submit` 事件或點擊「Save / Submit / Validate / Delete / Approve」按鈕。所有最終送出動作必須由使用者檢視完欄位後親手點擊。
       - **欄位安全黑名單**：禁止操作任何 `type="password"`、CSRF Token、Hidden Input、或系統權限/帳號管理頁面的敏感權限欄位。

---

### FR-006：可切換式 LLM Provider 抽象層與地端部署策略
- **FR-006.1 統一介面與 Provider 清單**：
  - 透過環境變數 `LLM_PROVIDER` 與 `LLM_MODEL` 無縫切換，不需修改業務程式碼：
    - `mock`（預設開發／測試用）：內建規則與決定性 Tool-Call 劇本，支援完整模擬排程、分析、圖表、Webhook 與表單填寫預覽，保證 CI 與 QA 測試 100% 可重現、零 API 費用。
    - `openai_compatible`：對接標準 `/v1/chat/completions` 介面，可同時用於 **OpenAI API**（開發期）以及地端私有部署的 **Ollama**（如 `http://ollama:11434/v1`）與 **vLLM**（如 `http://vllm:8000/v1`）。
    - `gemini` / `anthropic`：開發前期可選的雲端 Adapter。
- **FR-006.2 地端落地防線與 PHI 去識別化**：
  - **`DEPLOYMENT_PRIVACY_MODE` 設定**：
    - `dev_hybrid`（開發前期）：允許 `mock` 或雲端 API，但當目標為外部雲端 LLM 時**強制啟用 PHI Redaction Middleware**（在送出 Prompt 前自動將病患姓名、National ID / ST Number、電話、Email、精確生日替換為匿名代號如 `[REDACTED_PATIENT_1]`，不讓真實病患個資流出外網）。
    - `local_only`（正式地端部署）：啟動時強制校驗 `LLM_PROVIDER` 必須為 `mock` 或指向內網/本機私有網段的 `openai_compatible`（Ollama / vLLM）；若設定為外部雲端 URL 則直接拒絕啟動（Fail-Closed）。

---

### FR-007：權限控管（RBAC）、人工確認（HITL）與稽核日誌（Audit Log）
- **FR-007.1 動作安全分級矩陣**：

| 安全等級 | 操作類型範例 | RBAC 驗證 | HITL 人工確認 | Audit Log 記錄 |
| :--- | :--- | :---: | :---: | :---: |
| **Tier 0（唯讀）** | 檢驗資料查詢、圖表分析、報表匯出、流程問答、待辦清單 | 強制（依角色篩選可用工具與資料表） | 不需 | 強制記錄 |
| **Tier 1（頁面填表）** | Option B 表單欄位自動填入（不自動送出） | 強制（須具該頁面存取權） | **強制（Apply to Form）** | 強制記錄（含欄位變更摘要） |
| **Tier 2（任務與通知設定）** | 建立/修改/停用/刪除排程任務、設定/刪除 Webhook | 強制（須具對應模板或管理者權限） | **強制（Confirm Action）** | 強制記錄 |
| **Tier 3（業務資料異動代理）** | 透過 OpenELIS REST API 執行非表單系統異動（預留擴充） | 強制（二次校驗 OpenELIS 權限） | **強制（二次確認＋摘要核對）** | 強制記錄（含異動前後狀態） |

- **FR-007.2 HITL Confirmation Token 安全規範**：
  - 後端產生 `pending_action` 時寫入 `agent_meta.pending_actions`，綁定 `action_id`、`owner_user_id`、`action_type`、`payload_hash`、`expires_at`（預設 5 分鐘）、`status = PENDING`。
  - 呼叫確認 API（`POST /actions/{action_id}/confirm`）時必須滿足：
    1. 當前已驗證的 `user_id` 必須完全等於 `owner_user_id`（防止跨使用者核准）。
    2. `status == PENDING` 且尚未過期（防止重複執行／重放攻擊）。
    3. 以資料庫原子更新（`UPDATE ... WHERE status = 'PENDING'`）切換為 `CONFIRMED` 後才執行動作。
- **FR-007.3 不可篡改稽核日誌（Append-Only Audit Log）**：
  - 資料庫層級僅賦予 Agent 服務對 `agent_meta.audit_logs` 的 `INSERT` 與 `SELECT` 權限（**禁止 `UPDATE` 與 `DELETE`**）。
  - API 層不提供任何修改或刪除 Audit Log 的端點。
  - 一般使用者僅能查詢自己產生的稽核紀錄；具備 OpenELIS `Global Administrator` 角色者可查詢並匯出全域稽核紀錄。

---

## 4. 資料模型與資料庫設計

### 4.1 資料庫權限隔離策略
於現有 OpenELIS PostgreSQL 實例中建立獨立權限與 Schema（不異動既有 `clinlims` 核心業務表結構）：
1. **唯讀帳號 `oe_agent_ro`**：僅擁有 `clinlims` schema 的 `USAGE` 與白名單檢驗/分析資料表及唯讀 View 的 `SELECT` 權限，無法執行任何寫入。
2. **專屬 Schema `agent_meta`**（由帳號 `oe_agent_app` 管理，並針對 `audit_logs` 限制不可 `UPDATE`/`DELETE`）：

### 4.2 `agent_meta` 核心資料表

| 資料表名稱 | 主要用途 | 核心欄位 |
| :--- | :--- | :--- |
| `conversations` | 對話工作階段 | `id (UUID)`, `user_id`, `locale`, `title`, `created_at`, `updated_at` |
| `messages` | 對話訊息紀錄 | `id`, `conversation_id`, `role (user/assistant/tool)`, `content`, `structured_payload (JSONB)`, `created_at` |
| `pending_actions` | HITL 待確認動作 | `id`, `conversation_id`, `owner_user_id`, `tier`, `action_type`, `summary`, `payload (JSONB)`, `payload_hash`, `status (PENDING/CONFIRMED/REJECTED/EXPIRED/EXECUTED/FAILED)`, `expires_at`, `decided_at` |
| `schedules` | 排程任務定義 | `id`, `owner_user_id`, `owner_roles (JSONB)`, `name`, `template_code`, `cron_expr`, `timezone`, `params (JSONB)`, `webhook_ids (JSONB)`, `status (ACTIVE/PAUSED/PAUSED_AUTH_REVOKED/DELETED)`, `next_run_at`, `created_at`, `updated_at` |
| `schedule_runs` | 排程執行歷史 | `id`, `schedule_id`, `triggered_by (CRON/MANUAL)`, `status`, `severity`, `summary`, `metrics (JSONB)`, `artifact_path`, `error_message`, `started_at`, `finished_at` |
| `webhooks` | Webhook 目標設定 | `id`, `owner_user_id`, `name`, `target_url`, `secret_encrypted`, `enabled`, `created_at`, `updated_at` |
| `webhook_deliveries` | Webhook 派送紀錄 | `id`, `webhook_id`, `schedule_run_id`, `event_id`, `attempt_count`, `http_status`, `status (DELIVERED/RETRYING/DEAD_LETTER/BLOCKED_SSRF)`, `last_error`, `created_at`, `delivered_at` |
| `notifications` | 系統內主動通知 | `id`, `recipient_user_id`, `schedule_run_id`, `severity`, `title`, `message`, `artifact_id`, `is_read`, `created_at`, `read_at` |
| `audit_logs` | 不可篡改稽核日誌 | `id`, `timestamp`, `user_id`, `login_name`, `user_roles (JSONB)`, `action_type`, `tier`, `tool_name`, `input_summary (JSONB)`, `confirmation_action_id`, `outcome (SUCCESS/DENIED/FAILED)`, `error_code`, `duration_ms`, `client_ip` |

---

## 5. REST API 契約規範

所有前端請求一律呼叫 OpenELIS 同源端點前綴 `/rest/digital-employee`，由 Spring Boot Bridge 驗證 Session、附加簽章 Context Header 後轉發至 Python Agent Service `/internal/v1`。

### 5.1 端點總覽

| Method | 外部路徑（OpenELIS Bridge） | 說明 | 安全等級 |
| :--- | :--- | :--- | :---: |
| `GET` | `/rest/digital-employee/health` | 檢查 Agent 服務狀態、LLM Provider 類型與隱私模式 | Tier 0 |
| `GET` | `/rest/digital-employee/context` | 取得目前登入使用者對 Agent 可用的角色能力清單與語系設定 | Tier 0 |
| `POST` | `/rest/digital-employee/chat` | 傳送對話訊息（支援 `stream: true` 回傳 SSE、附帶 `page_context` 與 `locale`） | Tier 0（若產生操作提案則回傳 Pending Action） |
| `GET` | `/rest/digital-employee/conversations` | 取得目前使用者的對話紀錄清單與訊息 | Tier 0 |
| `POST` | `/rest/digital-employee/actions/{action_id}/confirm` | 使用者人工確認執行指定 Pending Action（HITL） | Tier 1 / 2 / 3 |
| `POST` | `/rest/digital-employee/actions/{action_id}/reject` | 使用者拒絕指定 Pending Action 並寫入稽核日誌 | Tier 1 / 2 / 3 |
| `POST` | `/rest/digital-employee/form-actions/{action_id}/report` | 前端回報表單直接填寫結果（`APPLIED` / `UNDONE` / `PARTIAL`）寫入稽核日誌 | Tier 1 |
| `GET` | `/rest/digital-employee/schedules` | 列出使用者有權檢視的排程任務 | Tier 0 |
| `POST` | `/rest/digital-employee/schedules/propose` | 提案建立/修改排程（回傳 Pending Action 供 HITL 確認） | Tier 2 |
| `POST` | `/rest/digital-employee/schedules/{id}/run` | 立即試跑指定排程任務 | Tier 0 |
| `GET` | `/rest/digital-employee/schedules/{id}/runs` | 查詢指定排程的執行歷史紀錄 | Tier 0 |
| `GET` | `/rest/digital-employee/webhooks` | 列出已設定的 Webhook（不回傳明文 secret） | Tier 0 |
| `POST` | `/rest/digital-employee/webhooks/propose` | 提案新增/更新/刪除 Webhook（回傳 Pending Action） | Tier 2 |
| `POST` | `/rest/digital-employee/webhooks/{id}/test` | 發送測試事件至指定 Webhook 並回傳驗證結果 | Tier 2 |
| `GET` | `/rest/digital-employee/notifications` | 查詢系統內主動通知與未讀數量 | Tier 0 |
| `GET` | `/rest/digital-employee/notifications/stream` | SSE 即時通知推播串流 | Tier 0 |
| `POST` | `/rest/digital-employee/notifications/{id}/read` | 標記通知為已讀 | Tier 0 |
| `GET` | `/rest/digital-employee/exports/{export_token}?format=csv\|pdf` | 下載分析結果或排程產出的 CSV / PDF 報表 | Tier 0 |
| `GET` | `/rest/digital-employee/audit-logs` | 查詢稽核日誌（依 RBAC 過濾範圍） | Tier 0 |

### 5.2 統一錯誤回應格式
```json
{
  "error": {
    "code": "RBAC_FORBIDDEN",
    "message": "User role does not have permission to execute template MONITOR_OPEN_NONCONFORMITIES.",
    "localized_message": "目前角色權限不足，無法執行此巡檢模板。",
    "request_id": "req_01J9Z..."
  }
}
```
標準錯誤碼：`UNAUTHORIZED`, `INVALID_BRIDGE_SIGNATURE`, `RBAC_FORBIDDEN`, `HITL_REQUIRED`, `ACTION_EXPIRED`, `ACTION_OWNER_MISMATCH`, `ACTION_ALREADY_DECIDED`, `SQL_GUARD_BLOCKED`, `WEBHOOK_SSRF_BLOCKED`, `LLM_UNAVAILABLE`, `VALIDATION_ERROR`。

---

## 6. 非功能性需求與部署規格（NFRs）

| 編號 | 面向 | 規格指標 |
| :--- | :--- | :--- |
| **NFR-001** | 效能 | Mock LLM 對話回應時間 P95 `< 500ms`；唯讀資料分析查詢強制 `statement_timeout <= 10s`；排程執行於獨立 Worker 執行緒／進程，不阻塞 API 請求。 |
| **NFR-002** | 故障隔離 | 停止 Python Agent 容器時，OpenELIS 主介面載入與檢驗流程無 500 錯誤、無頁面崩潰，Widget 顯示清楚離線狀態並提供重試按鈕。 |
| **NFR-003** | 資安合規 | 全面防範 SQL Injection、Prompt Injection（系統指令與資料隔離＋Tool 白名單二次檢查）、SSRF、CSRF（沿用 OpenELIS Token）、XSS（對話內容禁止 `dangerouslySetInnerHTML`，僅安全渲染 Markdown）、CSV Formula Injection。 |
| **NFR-004** | 容器化部署 | 提供與 OpenELIS Light Mode 相容的 `docker-compose.digital-employee.yml` 擴充檔（含 `digital-employee-api`、可選 `ollama` profile、環境變數範本 `.env.example`）。 |
| **NFR-005** | 可觀測性 | 結構化 JSON Logs（含 `request_id`、`user_id`、`duration_ms`，不含明文 PHI 與 Secret），提供 `/health` 與 `/metrics` 端點。 |

---

## 7. 雙 Agent 開發與測試分離協作規範（Dual-Agent Governance）

本專案嚴格禁止「由同一個 Agent 自己開發又自己寫測試並自我驗收」。實作階段將由主協調者（Orchestrator）調度兩個**完全獨立的子 Agent** 協作：

```mermaid
flowchart TD
    Spec["已定案的開發規格書 + 測試規格書"] --> Orch["Orchestrator (任務協調與品質閘門)"]
    Orch -->|"僅派發開發規格與實作任務"| Dev["Dev Agent (獨立開發 Agent)"]
    Dev -->|"提交程式碼、Migration、Docker 設定與編譯自檢報告"| Gate1["Build & Static Check Gate"]
    Gate1 -->|"通過"| Orch
    Orch -->|"僅派發測試規格與系統端點/原始碼路徑"| QA["QA / Test Agent (獨立測試 Agent)"]
    QA -->|"獨立撰寫並執行 L1~L5 自動化測試"| Report["產出測試驗證報告 + Defect List"]
    Report --> Gate2{"驗收門檻是否全部通過?"}
    Gate2 -->|"否 (含 Blocker/Critical/High 缺陷)"| Orch
    Orch -->|"將 Defect List 退回修復"| Dev
    Gate2 -->|"是 (零阻斷缺陷且覆蓋率達標)"| SignOff["QA Agent 簽核通過，交付使用者審閱"]
```

### 7.1 嚴格職責切分矩陣

| 角色 | 允許執行動作 | 嚴格禁止事項 |
| :--- | :--- | :--- |
| **Dev Agent（開發實作）** | • 修改 OpenELIS React Widget 與 Spring Boot Bridge<br>• 實作 Python FastAPI Agent、SQL Guard、Scheduler、Webhook、LLM Adapter、DB Migration<br>• 執行編譯（Maven / Vite / Python）、Lint 與服務啟動冒煙檢查<br>• 依據 QA 退回的 Defect List 修復缺陷 | • **不得**撰寫或修改 QA 驗收測試套件<br>• **不得**自行宣告最終測試通過<br>• **不得**為了規避驗證而弱化安全規則（如關閉 SSRF 或 HITL） |
| **QA / Test Agent（獨立測試）** | • 嚴格依據《測試規格書》獨立撰寫與維護測試程式碼（Unit / Integration / Security / Playwright E2E）<br>• 在獨立測試資料庫與隔離環境執行全量測試<br>• 驗證安全攻擊情境（RBAC 越權、SQLi、SSRF、HITL 繞過、自動送出禁令）<br>• 產出客觀《測試驗證報告》與結構化《Defect List》 | • **不得**直接修改正式業務程式碼來讓測試通過<br>• **不得**與 Dev Agent 共用實作推理上下文<br>• **不得**跳過或刪除失敗的測試案例 |

### 7.2 預計實作檔案佈局（供定案確認）
- **OpenELIS 核心最小改動範圍**：
  - `frontend/src/App.jsx`（掛載 `<DigitalEmployeeProvider>` 與 `<DigitalEmployeeWidget />`）
  - `frontend/src/components/digitalEmployee/**`（Widget UI、FormActionBridge、ChartRenderer、i18n `en` / `zh-TW`）
  - `src/main/java/org/openelisglobal/digitalemployee/**`（薄層 `DigitalEmployeeBridgeController` + `ContextSignerService` + 權限讀取）
- **獨立數位員工服務目錄**（`services/digital-employee/`）：
  - `app/api/`、`app/core/`（Auth Verifier、Config、Privacy Guard）、`app/llm/`（Mock / OpenAI-compatible / Gemini / Anthropic）、`app/analytics/`（Semantic Tools + SQL Guard + CSV/PDF Exporter）、`app/scheduler/`、`app/webhook/`、`app/audit/`、`migrations/`、`Dockerfile`
- **獨立 QA 測試套件目錄**（由 QA / Test Agent 專屬維護）：
  - `tests/digital-employee/`（`unit/`、`integration/`、`security/`、`e2e/`、`fixtures/`）
