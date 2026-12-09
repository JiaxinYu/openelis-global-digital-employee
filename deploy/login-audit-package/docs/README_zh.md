# deploy-login-audit v1.0.0：登入稽核 + 單一有效 session（新登入勝出）

適用：Mac mini 正式站（PROFILE=mac，預設）與 box 測試站（PROFILE=box）。前提：guardrails v1.6.1（含）以上已部署（sidecar 的 `guard_client.py`、`.env` 的 `GUARD_STATUS_TOKEN`、DE api 的 guardrails）。
本包是**增量**：不帶任何 guardrails 判斷檔、不帶 `de_bridge.py`、不覆蓋 `policy/*`（`GET /Home all` 原封不動）。

## 一行指令

```bash
cd ~ && tar xzf deploy-login-audit-v1.0.0.tgz && /bin/bash deploy-login-audit/apply.sh          # Mac
DRY_RUN=1 /bin/bash deploy-login-audit/apply.sh                                                  # 只做唯讀 preflight 並印計畫（不取鎖、不改任何檔）
PROFILE=box /bin/bash deploy-login-audit/apply.sh                                                # box：T=/workspace/trial-site-full、sudo docker、PUB=https://127.0.0.1:18443、與 guardrails 同一組 compose／env 檔
bash ~/astai-trial/rollback-login-audit.sh                                                       # 回滾（apply 已把它安裝到 $T/，並在任何變更之前）
```

環境變數：`ASTAI_DIR`（預設 `~/astai-trial`）、`LOGIN_ACCT`（live 驗證用的合成非管理者帳號，預設 `acl_guard_t1`，密碼讀 `$T/secrets/acl_test_accounts.creds`，不印出）、
`ACL_SINGLE_SESSION` / `ACL_LOGIN_AUDIT` / `ACL_TRUSTED_PROXIES`（只在 `.env` 缺該 key 時寫入）。部署鎖 `$T/.deploy.lock`（mkdir，最多等 10 分鐘，有 owner 檔，結束釋放）。
Mac `/bin/bash` 3.2 + BSD 相容（無 associative array／mapfile／`${x,,}`／`&>>`／GNU-only 參數；`sed -i` 一律帶副檔名）。結果 JSON：`$T/logs/login_audit_result.json`。

## 實際拓撲與 IP 信任模型（已對 `/workspace/trial-site-macmini/mac_current/` 與 `front_proxy.mjs` 查證）

```
瀏覽器 → Cloudflare edge（設 CF-Connecting-IP；X-Forwarded-For 附加真實 IP）→ cloudflared（容器）→ front-proxy（node；原樣轉送 req.headers，只加 x-forwarded-proto/host）
       → nginx(proxy)（$remote_addr = front-proxy 容器 172.20.9.x）→ access-gateway sidecar（auth_request 與 guard proxy 兩處）／OE
```

* nginx 看到的 `$remote_addr` 是 **front-proxy 容器 IP（172.20.9.0/24，docker 私網）**；從 Mac 主機直連 `127.0.0.1:18443` 則是 docker 閘道位址（同為私網）。box：本機連線 → docker 閘道／127.0.0.1。
* nginx 把 `X-Real-IP $remote_addr`、`X-Forwarded-For`、**`CF-Connecting-IP`**（本包新增，兩處：`/_acl_auth` 與 guard proxy）送給 sidecar。
* sidecar 規則（`login_audit.client_ip`）：直接對端（`X-Real-IP`）**屬於 `ACL_TRUSTED_PROXIES`**（預設 `127.0.0.0/8, ::1/128, 10/8, 172.16/12, 192.168/16, fc00::/7`）才採信 `CF-Connecting-IP`；沒有就看 `X-Forwarded-For`
  **由右往左跳過可信代理，取第一個不可信位址**（客戶端在左邊偽造的 IP 不會被採用）；全是內網就取最左；對端不可信 → 一律用對端 IP，偽造的標頭被忽略。
* 同一個「真實 IP」也套用到既有的 `audit_event()`（所有 DENY／搜尋事件的 `client_ip`，`peer_ip` 仍是直接對端）；`ACL_LOGIN_AUDIT=false` 時回到 v1.6.1 的算法。
* Google 登入：`mac_current` 沒有 `/auth/google/`、`google-auth` 服務不在 compose（`GOOGLE_CLIENT_ID/SECRET` 未設定，登入頁無按鈕）→ **不在線，列為限制**：若日後上線，其 session 不經 `/ValidateLogin`，不會寫登入稽核列、也不參與單一 session。

## 做了什麼

| 項目 | 內容 |
|---|---|
| sidecar | 新檔 `login_audit.py`；`app.py`、`tools/audit_tool.py` 以**錨點補丁**（`# [login-audit:begin id]` 標記區塊，只插入不替換；`patch_app.py apply|remove|check`）。`audit.py`／`audit_db.py`／`guard_client.py`（v1.6.1 NoCookies 修正）不動 |
| nginx | `acl/nginx/server.inc` 三個標記區塊：兩處 `CF-Connecting-IP`；`@acl_401` 對 `session_superseded` 回含中英訊息的 JSON |
| 前端 | `fe-dist/index.html` 在 `</head>` 前新增**一個**獨立區塊 `<!-- astai-session-notice:begin/end -->`（fetch／XHR 攔截 401 `session_superseded` → 導向 `/login?reason=session_superseded` → 登入頁顯示提示，語系依 `localStorage.locale`，zh* 顯示中文，否則英文）。不動 astai-zh-tw 兩個區塊、guardrails／rename／branding 注入；apply 前後用 `zhtw_lib.sh` 快照＋驗證，毀損即自動 rollback |
| DE api | 新檔 `app/api/session_alert_routes.py`（`POST /internal/guard/session-alert`，`X-Guard-Token`，與 `/internal/guard/status` 同保護）＋ `main.py` 兩行標記（已含則略過）。告警寫成一般 guard alert（category `session_superseded`），管理者在 `/admin/guard/alerts` 看到：帳號、舊 IP、新 IP、時間 |
| compose | 新 `compose.loginaudit.yml`（疊在最後）：`ACL_SINGLE_SESSION`／`ACL_LOGIN_AUDIT`／`ACL_TRUSTED_PROXIES`／`ACL_ALERT_URL` |
| `.env` | 只新增缺少的 key；`GUARD_LLM_JUDGE` 等既有行不動 |
| oe_audit | **無 schema 變更**。登入列：`action=LOGIN`、`result=ALLOW(成功)/DENY(其餘)`、`reason_code`（`login_success`／`login_failed`／`guard_suspended`…）、`detail.login_result`（`success|failure|suspended|blocked`）、`detail.user_agent`（截 200 字）、`client_ip`、`detail.session_hash`（HMAC，既有 `.audit_hmac_key`）。被取代事件：`action=SESSION_SUPERSEDED`（`detail.old_ip/new_ip/old_session_hash/new_session_hash`）。JSONL 與 DB 同一份資料、同一條 hash chain；`audit_admin.sh`／`audit_tool.py export --login` 本來就看得到（範圍規則不變：reader 角色才讀得到；不開放給原本看不到稽核的人）。不記密碼、cookie、JSESSIONID 原文、token |

## 單一有效 session 的行為

* 帳號 A 在別處登入成功 → 舊 session 立即失效：舊瀏覽器的**下一個請求**在查 OE 之前就被擋（auth_request 與 guard proxy 都一樣）：`401`、`X-ACL-Reason: session_superseded`、body
  `{"error":"unauthorized","reason":"session_superseded","message":"您的帳號已在其他地方登入 / Your account was signed in elsewhere","message_zh":"…","message_en":"…"}`。一般 OE 頁面、API、數位醫檢師 widget（`/rest/digital-employee/...` 同走 auth_request）皆同。
* 同時盡力結束 OE 端舊 session（用記憶體裡的舊 cookie 呼叫 `/session` 確認還活著再 `Logout`；舊 session 已自行失效則不建告警）。
* **同一瀏覽器重新登入**（請求帶著已登記 session 的 cookie）＝ relogin：不踢自己、不告警。舊 session 已閒置逾時（`ACL_IDLE_MINUTES`）＝ `previous_idle`：不算「別處登入」。
* 被取代的瀏覽器仍可呼叫 `/ValidateLogin`（重新登入）與 `/Logout`；Logout 會清掉對應狀態。登入成功後 4 個「不同帳號」互不影響（registry 以帳號為 key；NoCookies 共用 client 不變）。
* 停權（guardrails）不受影響：停權中登入 403、每個請求 403、Logout 例外；停權擋下的登入也寫稽核列（`login_result=suspended`）。
* 告警（DE api 不可用／token 錯）**fail-open**：stderr 記錄、稽核有 `SESSION_ALERT/alert_failed` 列，登入不受影響。
* 狀態：記憶體＋原子寫入 `/audit/.login_sessions_v1.json`（600，**只有雜湊**）。**sidecar 重啟**：載入此檔，已被取代的舊 session 繼續被擋（保留 `ACL_SUPERSEDED_TTL_HOURS`，預設 24）；各帳號的「目前 session」保留；
  原始 cookie 只在記憶體，重啟後無法再主動 Logout 舊 OE session（但 gateway 仍擋）；上次活動時間重啟後以載入時間起算。容量上限各 5000 筆（最舊先淘汰）；sidecar 是單一行程、多執行緒，狀態以 RLock 保護。
* **只追蹤 sidecar 看過 `/ValidateLogin` 的 session**：部署當下已登入的舊 session 不在名單中（約 `ACL_IDLE_MINUTES` 後自然消失），不會被單一 session 規則處理。

## 旗標（不需 rollback）

`$T/.env`：`ACL_SINGLE_SESSION=false`（回到 v1.6.1 的多 session 行為，仍寫登入列）、`ACL_LOGIN_AUDIT=false`（不寫登入列，稽核 client_ip 回 v1.6.1 算法）、兩者皆 false＝完全回到 v1.6.1。
改完執行 `docker compose … up -d --no-deps --force-recreate access-gateway`（Mac：`docker-compose`，stack 檔含 `-f compose.loginaudit.yml`）。`ACL_TRUSTED_PROXIES` 同理。

## 與 guardrails 包的先後順序（兩種都成立）

guardrails 的 apply 會**整個替換** sidecar 樹（含 `app.py`、`tools/`）、`acl/nginx/server.inc`、DE app 樹；因此：

* **guardrails v1.6.2 → 本包**：直接成立（本包對新樹打補丁；`engine.py` 等判斷檔完全不碰，sim 內以「假 v1.6.2」驗證）。
* **本包 → guardrails v1.6.2**：guardrails 套完後本包的鉤子會被洗掉（`.env` 的 key、`compose.loginaudit.yml`、`index.html` 區塊保留）。**請再執行一次 `apply.sh`**（冪等：preflight 會顯示 `hooks: … =to-apply`；只補回被洗掉的部分）。
  在重跑之前 sidecar 沒有登入稽核／單一 session，DE 沒有 session-alert 路由（sidecar 端 fail-open）。
* 若 guardrails 包的 `app.py` 之後改動了錨點本身，本包 preflight 會 `STOP: cannot patch …`（**不會改任何檔**），此時需更新 `patch_app.py` 的錨點。
* box 的 DE 樹是唯讀 bind mount 的 `$T/guardrails/de-app`，本包直接補丁該樹；Mac 則補丁 `$T/de-service/app` 並重建 DE 映像（同 guardrails 的作法）。

## apply 流程與自動 rollback

鎖 → preflight（唯讀；補丁先在暫存副本上試，錨點不符就 STOP）→ 備份（sidecar 樹、nginx、`.env`、`start.sh`、DE `main.py`、`index.html`、映像打 `pre-loginaudit-<ts>` tag；**先安裝 rollback 腳本**）→ stage →
建置／重建（gateway → nginx `-t`＋reload → DE api；de-bridge 不動）→ 驗證：容器 healthy、sidecar `/_acl/health`、`login_audit` 可匯入、`nginx -t`、DE `session-alert` 路由（空 body 回 422＝存在且未寫入任何資料）、
非管理者登入（`check_login_audit.py`：寫出含 UA／IP／session 雜湊的登入列、無密碼／cookie）、JSONL hash chain（`audit.py verify`）、oe_audit hash chain（`audit_admin.sh verify`，前後比對：原本就斷的只 WARN）、
`/Home?lang=` 仍可用且 allowlist 仍有 `GET /Home all`、zh-TW 兩區塊逐位元不變。**任一失敗 → 自動 rollback**，結果 JSON `status=rolled_back`。

rollback（`rollback-login-audit.sh`）：逐位元還原 sidecar 樹、nginx include、DE `main.py`（並刪除新增的 routes 檔，除非原本就有）、只移除本包新增的 `.env` key；`index.html`：自動 rollback（持鎖）整份還原，手動 rollback 只移除本包區塊；
還原映像 tag、重建 gateway／DE api、nginx reload；最後自我驗證（diff／cmp、zh-TW 快照、登入頁 200）並印結果。已寫入的 LOGIN／SESSION_SUPERSEDED 稽核列**不刪**（append-only 鏈）。

## 驗證（離線）

* `bash tests/login-audit/pkg_login_audit_sim.sh <tgz>`：fake docker／curl／假 OE 邊緣；涵蓋 apply、DRY_RUN、冪等、rollback 逐位元、各種驗證失敗自動 rollback、zh-TW 保留、allowlist 保留、judge 旗標保留、與假 v1.6.2 的兩種順序、box profile、鎖、bash 3.2 語法檢查。
* `pytest tests/login-audit -q`（sidecar 整合測試＋DE 端點＋補丁測試；含一個用 `initdb` 起的暫存 PostgreSQL 套真正的 `m4_10_schema.sql` 驗證 DB 端 hash chain）、`node --test tests/login-audit/session_notice.test.mjs`。

## box 上的 E2E（由你執行；本包 `e2e/` 內）

```bash
cd /workspace/trial-site-full/deploy-login-audit/e2e     # 或解開包的位置
/workspace/llm-judge/.venv/bin/python e2e_single_session.py --insecure \
   --creds /workspace/trial-site-full/secrets/acl_test_accounts.creds --admin-login <有 creds 行的管理者> \
   --asta-dir /workspace/trial-site-full --out-dir /tmp/e2e_login_audit
node ui_superseded.mjs --insecure --creds /workspace/trial-site-full/secrets/acl_test_accounts.creds --user acl_guard_t1 --out-dir /tmp/ui_superseded
# playwright：/workspace/trial-site-full/node_modules/playwright（預設）或 /workspace/trial-site-macmini/node_modules/playwright（--playwright 指定）
```

假設：box 上 nginx 的對端是本機 docker 閘道／127.0.0.1，落在 `ACL_TRUSTED_PROXIES` 內，所以腳本用不同的 `CF-Connecting-IP` 模擬兩地會被採信（若你改了 `ACL_TRUSTED_PROXIES`，標示 `ip:` 的檢查會失敗——這正是「不可信對端偽造無效」的證明）。

## 已知限制

* OE 原生 session 與 sidecar 狀態的競態：極短時間內同帳號兩個登入同時完成，以 sidecar 取鎖順序決定誰勝出（後取鎖者勝）；OE 端舊 session 的結束是 best effort（gateway 的 401 才是強制點）。
* 只管經 `/api/OpenELIS-Global/ValidateLogin` 登入的 session（Google／其他登入路徑、部署前已存在的 session 不管）。
* 同一人在同一台電腦用另一個瀏覽器（或無痕視窗）登入＝「別處登入」，舊瀏覽器會被踢並產生告警（設計如此）。
* 前端提示靠 `localStorage.locale` 判斷語系（zh* → 中文，其餘英文）；index.html 啟動時的 oe-full 區塊會把 locale 設回 `en`，zh-TW 包的還原區塊（`astai-zh-tw-b`）若在本區塊之後執行，提示每 0.5 秒會跟著更新語言。
* widget 是預建資產：本區塊攔截的是 `window.fetch`／`XMLHttpRequest`，widget 的請求同樣會觸發導向登入頁並顯示提示；widget 自己不另外顯示一個訊息框（API body 已含 `message`／`message_zh`／`message_en`，若 widget 日後要自行顯示可直接取用）。
* 被取代 session 的「被擋請求」稽核列每個舊 session 每 5 分鐘最多一列（避免開著的舊分頁每幾秒寫一列）。
* guard-live 工具：只有 `diagnose_dead`（失敗後的診斷）會用新 client 登入同帳號；該診斷動作本身會把原 client 取代（只影響診斷，不影響判定）。
