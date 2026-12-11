# deploy/trial-full：完整 OpenELIS Global ＋ 數位員工（臨時公開試用站）

在一台 Linux 主機上用 **官方 OpenELIS Global 映像**（tag = 本 repo 基底 `develop@51fdb49a`）架一套完整的 OpenELIS，
把本 repo 的**數位員工 Widget** 嵌進真正的 OE 介面，並透過 tunnelmole 開一個臨時公開網址給人試用。
只用 labsim 產生的**合成資料**（seed 42）。

> Full OpenELIS Global (official images) + the Digital Employee widget embedded in the real OE UI,
> exposed on a temporary public URL (tunnelmole). Synthetic data only.

## 目錄內容

| 檔案 | 說明 |
| :--- | :--- |
| `compose.full.yml` | compose 專案 `oe-full`：certs、db、webapp、fhir、frontend、proxy、digital-employee-migrate/api、de-bridge |
| `de_bridge.py` | sidecar：取代官方 webapp 映像裡沒有的 Java `DigitalEmployeeBridgeController`（同一路徑 `/api/OpenELIS-Global/rest/digital-employee/**`） |
| `nginx-full.conf` | OE proxy 設定：`/` → frontend、數位員工路徑 → de-bridge、其他 `/api/` → OE webapp |
| `front_proxy.mjs` | 對外入口 127.0.0.1:18082：把 chunked 回應改成 Content-Length（tunnelmole 對 chunked 會回 502） |
| `run_tmole_full.sh` | tunnelmole 監督程序：每 30 秒經公開網址健康檢查，連續 3 次失敗就重開通道 |
| `start.sh` / `stop.sh` | 啟動（冪等）／停止並清理 |
| `common.sh` | 共用：路徑、compose 包裝、密碼讀取、紀錄 |
| `apply_demo_user.sh` + `demo_user_astai.template.sql` | 建立/更新 DEMO 帳號 `astai2026`（一般 end user） |
| `branding/` | AST.AI 品牌：`apply_branding.sh`、`branding_astai.sql`、astai logo 圖檔 |
| `locale_en.sh` | 在 `fe-dist/index.html` 插入 script，讓 OE 介面預設英文 |
| `de_runtime_config.sh` | 在 `fe-dist/index.html` 注入 Widget 執行期設定（`window.__DE_DISABLE_SSE__ = true`：公開網址只用輪詢） |
| `llm_egress_proxy.py` | `llm-egress` 服務：數位員工 → 雲端 LLM 的出站 CONNECT proxy（只放行白名單主機的 443） |
| `oe_ui_link.sql` | 讓 labsim 合成檢體在 OE UI 看得到（狀態碼、合成病人連結、序號校正） |
| `tests/test_de_bridge.py` | de-bridge 行為測試（stub OE session 與 API，不需 docker/DB）：401、CSRF（含 XOR 遮罩、fail-closed）、路徑穿越 404、SSE 連線上限與閒置釋放 |
| `verify/verify_*.mjs` | Playwright 驗收：完整流程、DEMO/品牌、預設語言、數位員工頭像、Azure 對話（`verify_azure.mjs`）、Widget 文字對比度（`verify_contrast.mjs`） |
| `.env.example` | 本地機密範本 |
| `.gitignore` | 排除本地機密、logs、截圖、fe-dist 等 |

相關的 repo 檔案（不重複複製）：
- 安裝金鑰：`scripts/certs/ensure-install-keys.sh`（官方 certgen 映像不產生 `install/encryption.key`，所以 certs 服務改用 webapp 映像跑這支）
- OE 設定：`volume/database/database.env`、`volume/analyzer/`、`volume/menu/`、`volume/modules/`、`volume/properties/common.properties`
- 合成資料：`tools/lab-sim`（`python -m labsim generate --seed 42 --profile small`，輸出可重現）
- 數位員工服務：`services/digital-employee/`

## 架構

```
瀏覽器 ─ https://<隨機>.tunnelmole.net ─ tunnelmole ─> 127.0.0.1:18082 front_proxy.mjs（chunked → Content-Length）
   ─> https://127.0.0.1:18443  OE proxy（官方映像，自簽憑證；nginx-full.conf）
        ├─ /                                          → frontend（官方映像；html 由本機 build 的 fe-dist 覆蓋，含 DigitalEmployeeWidget）
        ├─ /api/OpenELIS-Global/rest/digital-employee/ → de-bridge（sidecar）
        │      以瀏覽器的 OE session 問 /session → 目前登入者、角色、lab units → HMAC 簽章 → digital-employee-api /internal/v1
        └─ /api/                                      → OE webapp（官方映像）
compose 專案 oe-full（網段 172.20.9.0/24）；只開 loopback 埠：proxy 127.0.0.1:18443、DB 127.0.0.1:15434；LLM = mock（mock-v1）
```

為什麼用 sidecar：官方 webapp 映像不含本 repo 的 Java bridge；從原始碼建 WAR 需要 submodule 與大量 Maven 下載。
de-bridge 保留相同的安全規則：未登入 → 401、身分由 OE 伺服器端決定、丟棄瀏覽器送來的 `X-OE-Agent-*`、
非 GET 需 CSRF（解開 Spring Security 6 的 XOR 遮罩後比對）、API 離線 → 503。

## 前置需求

- Docker + docker compose（腳本用 `sudo docker`，可用 `DOCKER=docker` 覆寫）、`psql`（主機端 PostgreSQL client）、`python3` + `bcrypt`
- 官方映像 `itechuw/openelis-global-2{,-frontend,-proxy,-database,-fhir}:$OE_TAG`
- 數位員工映像：在 repo 根目錄 `docker compose -f docker-compose.digital-employee.yml build`（產生 `openelis-global-digital-employee-digital-employee-api`）
- tunnelmole：`mkdir lt && cd lt && npm install tunnelmole`（或設定 `TMOLE_BIN`）
- 前端 build 產物 `fe-dist/`（見下）

## 前端 build（fe-dist，不進 git）

```bash
cd <repo>/frontend && npm ci && npm run build
cp -r dist <repo>/deploy/trial-full/fe-dist
cd <repo>/deploy/trial-full && ./locale_en.sh      # 插入「預設英文」script
```
`fe-dist` 以 bind mount 覆蓋 frontend 容器的 `/usr/share/nginx/html`。重新 build 後要再跑一次 `locale_en.sh`。

## 啟動 / 停止

```bash
cd <repo>/deploy/trial-full
./start.sh     # 冪等。第一次：產生本地機密、載入 labsim seed 42、套 oe_ui_link.sql、設定 admin 登入密碼
               # 每次：確保 DEMO 帳號、AST.AI 品牌、預設英文；啟動數位員工、front proxy、tunnelmole 監督程序
cat logs/current_url.txt   # 目前公開網址（每次重開通道都會變）
./stop.sh      # 只停本資料夾啟動的通道與 front proxy、compose -p oe-full down -v、移除本站 iptables 規則
```
> ⚠️ `stop.sh` 會執行 `compose down -v`，**刪除本站 DB volume**（OE 內的資料都會消失；合成資料與帳號下次 `start.sh` 會重新載入／建立）。
> 只有 `start.sh` 自己啟動的 dockerd 才會被 `stop.sh` 關閉（以 `.dockerd_started_by_trial` 標記），主機原本的 dockerd 不會動。

`start.sh` 也會在 docker bridge 上加一條 `iptables-legacy DOCKER-USER` 的 ACCEPT 規則（讓容器之間互通），`stop.sh` 會移除它。

## 密碼與本地檔案（全部 gitignored）

| 用途 | 環境變數 | 本地檔案 | 說明 |
| :--- | :--- | :--- | :--- |
| OE DB admin 角色 | `ADMIN_PASSWORD`（`.env`） | `.env` | `.env` 不存在時 `start.sh` 產生隨機值 |
| 數位員工 DB 角色 / bridge 密鑰 | `OE_AGENT_RO_PASSWORD`、`OE_AGENT_APP_PASSWORD`、`BRIDGE_SHARED_SECRET`（`.env`） | `.env` | 同上 |
| OE 網頁 admin 登入 | `OE_ADMIN_PASSWORD` | `.creds`（`password=...`） | 第一次啟動寫入 DB（bcrypt `$2a$`）；都沒有時隨機產生並存到 `.creds` |
| DEMO 帳號 `astai2026` | `DEMO_USER_PASSWORD` | `.creds_demo` | `apply_demo_user.sh` 需要其中之一，否則結束並提示 |
| OE 初始 admin（docker secret） | — | `secrets/initial-admin-password` | 不存在時隨機產生 |

腳本不會輸出密碼；雜湊以 stdin 交給 psql，不出現在指令列。

## DEMO 帳號 astai2026

- 一般 end user：全域 Reception、Results、Validation、Reports；AllLabUnits 上同樣四個實驗室單位角色。`is_admin=N`，不給 Global Administrator。
- 密碼在伺服器端以 bcrypt 寫入，所以不受 OE 密碼規則限制；到期日 +10 年。

## 品牌 AST.AI

- 只用 OE 原生設定：`branding_astai.sql` 把 header 站名（site_information.bannerHeading，localization id 2）改成 `AST.AI`；
  logo 用 OE `site_branding`：header 用白底圓角徽章（header 是深藍 #295785，藍色 logo 直接放看不清楚），登入頁用去背藍色 logo。
- logo 檔在容器內、不在 volume，`branding/apply_branding.sh` 每次啟動都 docker cp 進去。

## 介面預設英文

OE 前端啟動時用 `localStorage.getItem("locale") || navigator.language`，OE 的「default language locale」設定只管後端。
`locale_en.sh` 在主程式前插入 `localStorage.setItem("locale", "en")`，所以不論瀏覽器語言都先顯示英文。
數位醫檢師 Widget 沒有自己的語言設定，跟隨 OE 的 `locale`（只有首次造訪會預設 en，之後保留 Select Locale 的選擇）。

## 數位員工頭像

Widget 的啟動按鈕（右下角圓形按鈕）與面板標題列都顯示頭像（圓形，`object-fit: cover`）。
預設圖檔：`frontend/src/components/digitalEmployee/assets/digital-employee-avatar.png`（兩位醫檢師卡通插圖，已裁成 256×256 方形、壓成約 47 KB 的 PNG）。可設定：

1. **執行期**（不必重 build）：在 `index.html` 或部署設定注入 `window.__DE_AVATAR_URL__ = "https://…/avatar.png"`
2. **建置期**：Vite 環境變數 `VITE_DE_AVATAR_URL`
3. 都沒設定 → 預設頭像

設定邏輯在 `frontend/src/components/digitalEmployee/avatarConfig.js`（單元測試：`__tests__/avatarConfig.test.js`）。
更換頭像後重 build 前端、覆蓋 `fe-dist/`、再跑一次 `locale_en.sh`。

## LLM：Azure OpenAI（`LLM_PROVIDER=azure_openai`）

試用站**只有合成資料**（labsim seed 42、合成病人），所以允許把對話送到雲端 LLM；即使如此，`DEPLOYMENT_PRIVACY_MODE=dev_hybrid`
仍會在送出前做 PHI 去識別（`requires_phi_redaction` 對 `azure_openai` 一律為 true）。**接真實病人資料的環境不可以照這樣設定**，請改用 `local_only` 與地端模型。

設定（`.env`，見 `.env.example`）：
```bash
LLM_PROVIDER=azure_openai
LLM_BASE_URL=https://<resource>.services.ai.azure.com/openai/v1   # AI Foundry 的 OpenAI v1 相容端點
LLM_MODEL=<deployment name>                                        # v1 端點的 model 欄位 = deployment 名稱
AZURE_OPENAI_API=responses        # 預設；或 chat
AZURE_OPENAI_AUTH_HEADER=api-key  # 預設；或 bearer
```
API key 放本地檔案 `secrets/azure_openai_key`（`chmod 600`，`secrets/` 整個 gitignored；可用 `LLM_API_KEY_SOURCE` 指定別的路徑）。
`start.sh` 會把它複製成 `secrets/llm_api_key`（0640、群組 999 = 容器內 `oeagent`），以唯讀檔案掛到容器 `/run/secrets/llm_api_key`，
程式用 `LLM_API_KEY_FILE` 讀取；key 不放環境變數（`docker inspect` 看不到）、不寫 log、錯誤訊息只帶 HTTP 狀態碼。

實測結果（2026-12-08，gpt-6-luna）：
- 認證：`api-key: <key>` 與 `Authorization: Bearer <key>` 對 `/openai/v1` 都可用（預設 `api-key`）。沒有 Azure 登入，所以沒用 Entra（DefaultAzureCredential）。
- API：`/responses` 與 `/chat/completions` 都可用。**gpt-6-luna 在 `/chat/completions` 帶 function tools 時會 HTTP 400**
  （「Function tools with reasoning_effort are not supported … use /v1/responses or set reasoning_effort to 'none'」），
  所以預設走 `/responses`（tools 轉成 Responses 的扁平格式，`store=false`、不送 temperature；試用站設 `LLM_REASONING_EFFORT=low`，程式預設 `default` = 不送 reasoning，非 reasoning 部署也能用）；
  `AZURE_OPENAI_API=chat` 時會自動帶 `reasoning_effort: "none"`。
- tool-call：意圖 → 工具正常（查異常結果 → `run_analytics_template(MONITOR_ABNORMAL_RESULTS)`、待驗證 → `REPORT_PENDING_VALIDATION`、
  排程/提醒 → `propose_schedule`（HITL 確認後建立排程））。模型偶爾給 `timezone: "local"`，provider 會把非 IANA 時區拿掉，改用 `DEFAULT_TIMEZONE`。

網路：box 的 docker bridge 容器**沒有對外 DNS / 路由**（host 用 fake-IP DNS + 透明代理，FORWARD 不通），所以多了 `llm-egress` 服務：
`network_mode: host`、聽 `172.20.9.1:3128`、只接受 `CONNECT <白名單主機>:443`（`LLM_EGRESS_ALLOW_HOSTS`，預設 `*.services.ai.azure.com`、`*.openai.azure.com`，建議填精確主機名；同時連線上限 32）。
digital-employee-api 只對 LLM 呼叫設 `LLM_HTTPS_PROXY=http://172.20.9.1:3128`；TLS 由容器內 httpx 端對端驗證（certifi CA；
若環境有 TLS 攔截，用 `LLM_CA_BUNDLE` 指定 CA bundle，**不提供關閉驗證的選項**），proxy 看不到內容。

## 504 / 「Digital Employee service is offline」（2026-12-08 事故）

- **根因**：Widget 會開 SSE 通知串流 `/notifications/stream`。tunnelmole 不支援長連線，約 60 秒後對瀏覽器回 504，但本機這端
  （front_proxy → OE proxy → de-bridge → API）的連線**永遠不會被關閉**；Widget 每次重連又開一條。de-bridge 的 httpx 用預設連線池
  （上限 100、pool timeout 120 秒），累積到 100 條後**所有**數位員工請求都卡在等連線：chat 卡超過 tunnel 逾時 → 瀏覽器看到 `HTTP 504`，
  之後的請求 → de-bridge 回 503 → Widget 顯示「service is offline」。當時 API 本身健康（`/health` 200），LLM 也還是 mock。
- **修法**（多層）：
  1. `front_proxy.mjs`（公開入口）預設 `FULL_FRONT_SSE=off`：`/notifications/stream` 直接回 204（EventSource 收到 204 不再自動重連）。
  2. Widget：`window.__DE_DISABLE_SSE__`（`de_runtime_config.sh` 注入）或 `VITE_DE_DISABLE_SSE` → 只用 30 秒輪詢；就算沒關，SSE 連續失敗 3 次且從未連上就停止重連。
  3. `de_bridge.py`：SSE 不走共用連線池（每條自己的 client），`SSE_MAX_STREAMS=20` 上限（超過回 503 → 前端輪詢）、`SSE_READ_TIMEOUT=60`
     （API 每 20 秒 heartbeat，沒資料就斷）、`SSE_MAX_SECONDS=300`；一般請求的池子加大到 200、pool timeout 5 秒（池滿時快速 503，不會拖成 504）。
  4. 聊天本來就是一般 POST（`stream: false`），經公開網址正常。
- 另外修了 orchestrator 的對話歷史：原本取「最舊的 20 則」再取最後 10 則，長對話時**最新的使用者訊息不會送到 LLM**（mock 不看歷史所以沒發現）；改成取最新 10 則。

## Widget 文字可讀性

OE 全域主題會把部分 Carbon 元件文字設成白色、輸入框底色設成深灰，在 Widget 淺色底上看不清楚。現在 Widget 內所有淺底文字都是深色
（離線橫幅與 Retry Connection 黑字、錯誤泡泡黑字紅框、tabs 黑字、停用中的 Send 深灰字、灰字 #6f6f6f/#525252 → #393939/#262626、
藍字 → #0043ce），`verify/verify_contrast.mjs` 逐一量測面板內所有可見文字，全部 ≥ 4.5:1（WCAG AA）。

## 驗收

```bash
PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright FULL_URL="$(cat logs/current_url.txt)" SIM_PATIENT_ID=2 node verify/verify_full.mjs
PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright FULL_URL="$(cat logs/current_url.txt)" node verify/verify_astai.mjs
PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright FULL_URL="$(cat logs/current_url.txt)" node verify/verify_locale.mjs
PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright FULL_URL="$(cat logs/current_url.txt)" node verify/verify_avatar.mjs   # 截圖前綴 avatar_
FULL_URL="$(cat logs/current_url.txt)" node verify/verify_azure.mjs      # 中英文各 3 題（一般問答/查資料/排程/提醒），截圖前綴 azure_
FULL_URL="$(cat logs/current_url.txt)" node verify/verify_contrast.mjs   # Widget 文字對比度 ≥ 4.5:1，截圖前綴 contrast_
```
`verify_azure.mjs` 會確認一個「每日 9 點逾期檢驗提醒」排程（HITL），重跑會多一筆，可在 Schedules 分頁停用。
帳密從 `OE_ADMIN_PASSWORD` / `DEMO_USER_PASSWORD` 或本地 `.creds` / `.creds_demo` 讀；截圖存 `screenshots/`，結果存 `logs/`（皆 gitignored）。
Playwright 預設用 repo `frontend/node_modules/playwright`，可用 `PLAYWRIGHT_MODULE` 指定。

## 已知限制

- **公開網址會變**：tunnelmole 免帳號，每次（重新）啟動都會拿到新的隨機網址；tunnelmole 偶爾「程序還在但公開網址 404」，監督程序會自動重開。要固定網址需要有帳號的通道服務或自有網域。
- **公開網址不用 SSE**：tunnelmole 不支援長連線，公開網址上通知改為 30 秒輪詢（front_proxy 對串流回 204、Widget 關閉 SSE），新通知最多延遲 30 秒。本機 127.0.0.1:18443 仍可用 SSE。
- LLM：預設 mock；設 `LLM_PROVIDER=azure_openai` 時對話會送到 Azure（只因為是合成資料才允許）。每題約 4–6 秒（含 tunnel）；Azure 端的配額/節流會以「語言模型服務回應錯誤（HTTP 429）」顯示。
- `llm-egress` 只放行 Azure OpenAI 網域；數位員工的 webhook 等其他對外連線在這個試用站一樣出不去。
- 合成資料的顯示：部分檢體編號在 OE UI 顯示為 `SI-M26-…`，檢體種類顯示為 OE 既有的種類名稱（例如 Urines）。
- 預設英文：登入後右上角使用者選單的 OE「Select Locale」手動切換只在當次瀏覽有效，重新整理會回到英文。
- 埠號固定：compose 內是 `127.0.0.1:18443`（OE proxy）與 `127.0.0.1:15434`（DB），front proxy 預設 18082；`common.sh` 的 `DB_PORT`／`OE_HTTPS_PORT`／`FRONT_PORT` 只影響腳本，改埠需同步修改 `compose.full.yml`。
- 公開網址上有 admin 與可寫入的 DEMO 角色（Reception/Results/Validation），沒有速率限制，只靠隨機／指定密碼；僅限合成資料與短期展示。
- `de_bridge.py` 的 session 快取：登入／登出後最多 10 秒才生效；非 GET 請求在 OE session 沒有 CSRF token 時一律拒絕（fail-closed）。
- 只適合臨時試用／展示，不是正式部署：自簽憑證、公開通道、單一主機。

## Mark 審查重點（tech lead review）

1. **機密**：確認 `deploy/trial-full/` 沒有 `.env`、`.creds*`、`secrets/`、logs、截圖、fe-dist、DB dump；腳本中的密碼都來自環境變數或 gitignored 本地檔。
2. **de-bridge 安全規則**：未登入 401、丟棄瀏覽器的 `X-OE-Agent-*`、CSRF（XOR 遮罩）比對、API 離線 503（`de_bridge.py`）。
3. **labsim loader 雙 schema**：`tools/lab-sim/labsim/ingest/loader.py` 依 `clinlims.localization` 有沒有 `english` 欄決定寫法；OE 3.4 寫 `localization_value`，id 用 `localization_value_seq`（沒有 sequence 才用 MAX+1）。
4. **只動合成資料**：`oe_ui_link.sql` 只處理 `SIM26-` 開頭的檢體與新建的 SIM 病人。
5. **停止範圍**：`stop.sh` 只處理本資料夾啟動的程序與 compose 專案 `oe-full`。

## 公開通道：tunnelmole 失效 → 備援 etunnel（2026-12-08）

- **事故**：15:16 起 tunnelmole 公開網址從外部只回 404。tunnelmole client 連 `wss://service.tunnelmole.com:8083`，
  從 box 對 8083 的 TLS 握手在送出 ClientHello 後被關閉（ECONNRESET；openssl、node 皆同），443 的 HTTPS 正常。
  box 對外只允許 HTTPS 443（Pingora egress proxy），研判是 egress 開始擋非 443 埠（或 tunnelmole 服務端 8083 故障）。
  `run_tmole_full.sh` 的 `url=` 取自 log 中最後一個網址，所以一直顯示同一個舊網址。
- **其他備援**：cloudflared quick tunnel 的 edge 連線走 7844（TLS EOF）；localhost.run / pinggy（SSH over 443）被 Pingora 回 400；
  localtunnel 的資料通道走高位埠（500）。**etunnel**（`@easytunnel/et-sdk` 1.7.56，outbound `wss://t.etun.uk/tunnel`，443，免帳號）可用。
- **etunnel 的兩個修正**（`tunnels/etunnel-oe-full.patch`；`tunnels/apply_etunnel_patch.sh` 安裝固定版本並套用）：
  1. etunnel client 用 fetch 取本地回應，會把 gzip 解壓後重新壓縮，但保留原本的 Content-Length → 瀏覽器
     `ERR_CONTENT_LENGTH_MISMATCH`、頁面空白。修正：送出前把 Content-Length 改成實際 body 長度。
  2. etunnel 的 fetch 會自動跟隨 302，而且忽略 Host 標頭 → OE 未登入的 302 指向 `https://127.0.0.1:18082/...`，跟隨失敗變 502。
     修正：etunnel 用 `redirect: 'manual'`；`front_proxy.mjs` 讀 `logs/current_url.txt` 的公開主機名
     （可用 `FULL_PUBLIC_HOST` 覆寫、`FULL_PUBLIC_HOST=off` 停用），設為上游的 Host / X-Forwarded-Host，並改寫 Location 裡的 127.0.0.1/localhost。
- **監督程序**：`tunnels/run_etunnel_full.sh`：每 30 秒檢查公開 `/login`，連續 3 次失敗就重啟 etunnel；網址改變時重啟 front_proxy。
  `start.sh` 預設啟動它（`TUNNEL_PROVIDER=tunnelmole` 可改回 tunnelmole），`stop.sh` 會停掉它。
- **SSE**：front_proxy 仍對 `/notifications/stream` 回 204，`fe-dist/index.html` 仍注入 `window.__DE_DISABLE_SSE__ = true`（Widget 用 30 秒輪詢）。
- **限制**：etunnel 是第三方服務，試用站流量（只有合成資料）會經過它；匿名 tunnel **3 小時到期**，之後重連會換新網址（以 `logs/current_url.txt` 為準）；
  免費方案頻寬約 1 Mbps，首次載入 OE 前端主 JS（gzip 約 1.4 MB）約 11 秒。

## 部署備註：RT-01 聊天速率限制

- 數位員工 `POST /internal/v1/chat`：每個 user_id 滑動視窗限流，預設 **20 則／60 秒**，超過回 429＋`Retry-After`。環境變數 `DE_CHAT_RATE_PER_MIN`（未設或無效＝20，`0`＝停用）、`DE_CHAT_RATE_WINDOW_S`（預設 60）。計數存 DE 資料庫 `agent_meta.chat_rate_event`，多個 worker 共用；資料庫故障時 fail-open。
- 需要套用 migration `007_chat_rate_limit.sql`：重建並重跑 `digital-employee-migrate`，再重建 `digital-employee-api`。
- nginx 另有 `POST …/rest/digital-employee/chat` 的 per-IP 限流（60r/m、burst 20）：用 `nginx-stable/nginx_stable.py` 重新產生 nginx 設定後再套用。
- `.env.example`（trial-full、trial-macmini）已加入註解範例 `#DE_CHAT_RATE_PER_MIN=20`；`compose.full.yml`／`compose.mac.yml` 已把 `DE_CHAT_RATE_PER_MIN`、`DE_CHAT_RATE_WINDOW_S` 傳入 digital-employee-api 容器（預設 20／60），在 `.env` 設值後重建該容器即生效。

## 受信任 proxy：CF-Connecting-IP（OWC3-03）

- `nginx-stable/nginx_stable.py` 產生的登入／聊天限流只在「連線對端」是**明確列出**的 proxy 時才採信 `CF-Connecting-IP`：環境變數 `NGX_TRUSTED_PROXIES`（別名 `DE_TRUSTED_PROXY_CIDRS`，逗號分隔位址／CIDR）。
- **預設為空＝不信任任何對端**（以前預設為全部私網，已取消）；整段私網（`10/8`、`172.16/12`、`192.168/16`、`127/8`、`0.0.0.0/0`）會被拒絕並 `STOP`。
- 經 cloudflared tunnel 的部署（Mac 正式環境：cloudflared → front-proxy → nginx）把 **front-proxy 容器的確切位址**列入，例如 `NGX_TRUSTED_PROXIES=172.20.9.50`（見 `../trial-macmini/compose.mac.yml` 與其 README）。
  box 若沒有 tunnel（直接連線）就不要設定：標頭不會被採信。要查 nginx 看到的對端位址：`docker network inspect <network>` 找 front-proxy／tunnel 容器的 IPv4，或看 nginx access log 的 remote address。
- 套用：`NGX_TRUSTED_PROXIES=<位址> bash nginx-stable/apply_nginx_stable_box.sh`（變數傳入產生器；之後 `nginx -T | grep -A3 oe_trusted_proxy` 確認只有列出的位址）。
- live 驗證：對 `POST /api/OpenELIS-Global/ValidateLogin` 連續換 `CF-Connecting-IP`（不同假值）送 25 次錯誤請求，應在約 20 次內出現 429（由同一來源計數）。

## `/session`（含 CSRF token）no-store 的 live 驗證（OWC2-07）

nginx 層（`nginx_stable.py` 的 `location = /api/OpenELIS-Global/session`，不改 OpenELIS 本體）對 `/session` 回 `Cache-Control: no-store`＋`Pragma: no-cache`。部署後以任一合成帳號驗證（cookie jar 存檔、不印出 cookie／token）：

```bash
curl -sk -c /tmp/jar_v1.txt -o /dev/null -X POST https://127.0.0.1:18443/api/OpenELIS-Global/ValidateLogin ...   # 合成帳號登入（略；密碼由環境讀取，不放命令列）
curl -sk -b /tmp/jar_v1.txt -D - -o /dev/null https://127.0.0.1:18443/api/OpenELIS-Global/session | grep -i -E '^(HTTP|cache-control|pragma)'
# 期望：HTTP/... 200、Cache-Control: no-store、Pragma: no-cache（且不再有 private）
```
單元測試：`pytest tests/nginx -k session`。
