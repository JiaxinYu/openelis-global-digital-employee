# deploy-login-audit v1.0.3：登入稽核 + 單一有效 session（新登入勝出）

適用：Mac mini 正式站（PROFILE=mac，預設）與 box 測試站（PROFILE=box）。前提：guardrails v1.6.1（含）以上已部署（sidecar 的 `guard_client.py`、`.env` 的 `GUARD_STATUS_TOKEN`、DE api 的 guardrails）。
本包是**增量**：不帶任何 guardrails 判斷檔、不帶 `de_bridge.py`、不覆蓋 `policy/*`（`GET /Home all` 原封不動）。

## 一行指令

```bash
cd ~ && tar xzf deploy-login-audit-v1.0.3.tgz && /bin/bash deploy-login-audit/apply.sh          # Mac
DRY_RUN=1 /bin/bash deploy-login-audit/apply.sh                                                  # 只做唯讀 preflight 並印計畫（不取鎖、不改任何檔）
PROFILE=box /bin/bash deploy-login-audit/apply.sh                                                # box：T=/workspace/trial-site-full、sudo docker、PUB=https://127.0.0.1:18443、與 guardrails 同一組 compose／env 檔
MODE=check /bin/bash deploy-login-audit/apply.sh                                                 # 唯讀檢查鉤子是否在位（rc 0＝在位；1＝要重跑 apply；不取鎖、不寫檔、不重啟）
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

## 與 guardrails 包的先後順序（建議：guardrails v1.6.2 → 本包；之後任何 guardrails 動作都要重新確認）

**建議部署順序**：① guardrails v1.6.2（`deploy-guardrails-v1.6.2.tgz`）→ ② 本包 `apply.sh` → ③ 確認 `MODE=check`（rc 0）。
**之後每一次 guardrails 的 apply 或 rollback，都要馬上跑 `MODE=check /bin/bash deploy-login-audit/apply.sh`；回報 `NOT in place`（rc 1）就重跑 `apply.sh`**（冪等，只補回被洗掉的部分）。

以下行為都用**真的** guardrails v1.6.1／v1.6.2 tgz（含它自己的 `rollback-guardrails.sh`）在 sim 第 11 節實測，不是推論：

* **v1.6.1 已部署 → guardrails v1.6.2 → 本包（11a）**：全部驗證通過；zh-TW 兩區塊、`GET /Home all`、judge 旗標（`GUARD_LLM_JUDGE=1`、`compose.guardrails.yml`）保留；`analytics/entity_check.py` 在 DE 樹裡；
  DE `main.py` 去掉本包 marker 後與 v1.6.2 payload **逐位元相同**（即同時有 v1.6.2 內容與本包 marker），sidecar `app.py`／`audit_tool.py`／`server.inc` 同理；DE 樹其餘檔案與 v1.6.2 payload 逐位元相同，只多一個 `session_alert_routes.py`。
* **本包 → guardrails v1.6.2（11b）**：guardrails apply 不會拒絕，但它整個替換 sidecar 樹（`app.py`、`tools/`）、`acl/nginx/server.inc`、DE app 樹，**本包的 4 個鉤子與 `session_alert_routes.py` 全被蓋掉**，
  登入稽核／單一 session 靜默失效（sidecar 端 fail-open，網站照常）。留下的只有：`login_audit.py`（沒人 import，無作用）、`compose.loginaudit.yml`＋`start.sh` 項目、`.env` 的三個 key、`index.html` 區塊。
  `MODE=check` 會回報 rc 1 並列出哪些鉤子不在位；重跑 `apply.sh` 後，sidecar／nginx／DE 樹與「v1.6.2 → 本包」的結果**逐位元相同**（兩種順序收斂到同一狀態）。
* **本包已套 → guardrails rollback（11c）**：
  * 情境 1（v1.6.1 → v1.6.2 → 本包 → `rollback-guardrails.sh`）：guardrails 把 sidecar／nginx／DE 樹還原成它備份的 v1.6.1 樹，本包的鉤子與檔案隨之消失，狀態＝乾淨的 v1.6.1（一致，沒有混搭）；
    殘留的只有無作用的 `compose.loginaudit.yml`、`.env` key、`index.html` 區塊。此時再執行 `rollback-login-audit.sh` **是安全的**：v1.0.1 起它只移除自己加的東西，**不會把備份裡的 v1.6.2 舊檔蓋回去**（實測：樹仍是 v1.6.1、`entity_check.py` 不會復活、映像不會被我們的 pre-loginaudit tag 蓋掉）。
  * 情境 2（v1.6.1 → 本包 → v1.6.2 → `rollback-guardrails.sh`）：回到「v1.6.1＋本包」，鉤子仍在位（`MODE=check` rc 0），之後本包 rollback 回到原本的 v1.6.1。
* **本包 rollback（11d）**：`rollback-login-audit.sh` 後整個 target 樹（排除 backups／logs／鎖／rollback 腳本自身）與套本包前（guardrails v1.6.2 剛套完）的狀態逐檔 cksum 相同；`MODE=check` 之後回報 rc 1。
* 若 guardrails 包的 `app.py` 之後改動了錨點本身，本包 preflight 會 `STOP: cannot patch …`（**不會改任何檔**），此時需更新 `patch_app.py` 的錨點。
* box 的 DE 樹是唯讀 bind mount 的 `$T/guardrails/de-app`，本包直接補丁該樹（11e 以真 v1.6.2 的 box 版面實測）；Mac 則補丁 `$T/de-service/app` 並重建 DE 映像（同 guardrails 的作法）。

### `MODE=check`（或 `CHECK_ONLY=1`）

唯讀：不取鎖、不備份、不寫結果檔、不重啟、不改任何檔（sim 以整棵樹 cksum 前後比對證明）。逐項回報：5 個鉤子（sidecar-app／audit-tool／nginx-server／de-main／**dockerfile**）、`login_audit.py` 與 `session_alert_routes.py`（是否與本包相同）、
`index.html` 區塊、兩個旗標、overlay 與 `start.sh`、以及（容器在跑時）gateway 內 `login_audit` 是否可匯入。結尾 `CHECK RESULT: in place`（rc 0）或 `NOT in place: …`（rc 1，附重跑指令）；目錄不存在等無法檢查回 rc 2。
注意：check 只看檔案與容器內模組；guardrails apply 之後若尚未重建容器，要以 apply 重建，check 的 `runtime-gateway` 項目會提示。

## apply 流程與自動 rollback

鎖 → preflight（唯讀；補丁先在暫存副本上試，錨點不符就 STOP）→ 備份（sidecar 樹、nginx、`.env`、`start.sh`、DE `main.py`、`index.html`、映像打 `pre-loginaudit-<ts>` tag；**先安裝 rollback 腳本**）→ stage →
建置／重建（gateway → nginx `-t`＋reload → DE api；de-bridge 不動）→ 驗證：容器 healthy、sidecar `/_acl/health`、`login_audit` 可匯入、`nginx -t`、容器內 overlay env（`ACL_SINGLE_SESSION`／`ACL_LOGIN_AUDIT` 與 `.env` 一致、`ACL_TRUSTED_PROXIES`／`ACL_ALERT_URL` 有值）、sidecar（uid 10001、唯讀 rootfs）對 `/audit` 的寫入探測（不可寫＝WARN＋chown 提示，結果 JSON `state_persist`）、`session_alert_routes.py` 在 DE 容器內可見（box：bind mount `$T/guardrails/de-app`）、DE `session-alert` 路由（空 body 回 422＝存在且未寫入任何資料）、
非管理者登入（`check_login_audit.py`：寫出含 UA／IP／session 雜湊的登入列、無密碼／cookie）、JSONL hash chain（`audit.py verify`）、oe_audit hash chain（v1.0.2 起直接 `$D exec <db> psql -X -t -A -U admin -d oe_audit -c "select ok, checked, broken_at, message from audit.verify_chain()"`，第一欄 `t`＝ok、`f`＝broken、其餘／連不上＝`unverifiable`（不當成 broken）；前 ok 後非 ok → rollback；前 broken 或 unverifiable → 只 WARN）、
`/Home?lang=` 仍可用且 allowlist 仍有 `GET /Home all`、zh-TW 兩區塊逐位元不變。**任一失敗 → 自動 rollback**，結果 JSON `status=rolled_back`。

rollback（`rollback-login-audit.sh`，v1.0.1 起為**外科式**）：只移除本包加的東西——5 個 marker 鉤子（含 Dockerfile 的 `COPY login_audit.py` 行）（`patch_app.py remove`，已被洗掉就是 no-op；本次之前就存在的鉤子，依備份的 `pre.hooks` 保留）、`login_audit.py`、`session_alert_routes.py`（除非原本就有）、
`compose.loginaudit.yml`／`check_login_audit.py`、`start.sh` 的 overlay 項目、只移除本包新增的 `.env` key；**不會把備份裡的舊檔複製回去**，所以中間若有 guardrails apply／rollback，也不會造成版本混搭。
事後與備份比對：相同＝逐位元還原（印出）；不同＝訊息說明是別的包改過（自動 rollback 則視為錯誤）。`index.html`：自動 rollback（持鎖）整份還原，手動只移除本包區塊。
映像：只有「目前執行中的映像仍是本次 apply 產生的那個」（`post-images.txt`）才還原 `pre-loginaudit` tag，否則保留現有映像（避免把舊映像蓋回被別的包換掉的堆疊）；之後重建 gateway／DE api、nginx reload；自我驗證並印結果。
已寫入的 LOGIN／SESSION_SUPERSEDED 稽核列**不刪**（append-only 鏈）。

## 驗證（離線）

* `bash tests/login-audit/pkg_login_audit_sim.sh <tgz>`：fake docker／curl／假 OE 邊緣；涵蓋 apply、DRY_RUN、冪等、rollback 逐位元、各種驗證失敗自動 rollback、zh-TW 保留、allowlist 保留、judge 旗標保留、與假 v1.6.2 的兩種順序、box profile、鎖、bash 3.2 語法檢查；**第 11 節用真的 guardrails v1.6.1／v1.6.2 tgz**（`GR161_TGZ`／`GR162_TGZ` 可指定路徑）跑 11a–11e：兩種順序、guardrails rollback 前後、`MODE=check`、box 版面。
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

## v1.0.3 變更

### A. e2e 腳本修正（產品行為不變）

1. 「Logout is still reachable while suspended」：真實 OE 的 `POST /Logout` 回 302（Location …/LoginPage），不是 200；改為接受 200／302／303，且不得為 401／403。
2. 清理順序：先用仍有效的 admin 會話清測試告警，再登出所有瀏覽器（admin 只登出一次）。以前 admin 先被登出，`alerts/clear` 得 401，測試告警殘留；現在清除失敗會印出殘留告警 id（不含秘密）。
3. 回歸測試（`tests/login-audit/test_e2e_script.py`）：假 OE 的 Logout 回 302；假 DE 的 `alerts/clear` 要求 admin 仍有有效會話；兩個獨立測試，修前失敗、修後通過。

### B. sidecar 狀態檔競態（`login_audit.py` `_persist()`）

* 症狀（box 日誌）：`login-audit: state file not written: FileNotFoundError`。原因：tmp 檔名只含 pid，`ThreadingHTTPServer` 多執行緒同時寫狀態時共用同一 tmp，一個 `os.replace` 後另一個找不到檔案。
* 修法：persist 專用 lock 序列化（快照在 lock 內取，最後寫入者必為最新狀態）；tmp 名含 pid、執行緒 id、uuid；失敗時清掉 tmp、**保持 dirty 旗標**，之後任何已驗證請求（`touch`，最多每 5 秒一次）會重試，狀態不會被吞掉。
* 測試：12 執行緒×8 次並行 persist（把 `os.replace` 放慢以放大視窗）、失敗後 dirty 與重試；修前皆失敗。patch_app 的 round-trip／bit-exact remove 測試不受影響（本修正不在 hook 錨點內）。

### C. DE 樹 hot-fix `de-store-purpose` 與 spool 毒藥列處理（既有 guardrails v1.6.1／v1.6.2 錯誤）

* 問題：`guardrails/store.py:94` 的 `_event()` 把 guard 事件鏡像到 oe_audit 時用 `purpose="SECURITY"`，但 `audit.events` 的 CHECK 只允許 `REGISTRATION RESULT_ENTRY VALIDATION REPORTING QA UNSPECIFIED BREAK_GLASS`（`deploy/access-control/sql/m4_10_schema.sql`）→ 寫入失敗 → DE 把事件放進 spool（`OE_AUDIT_SPOOL_FILE`）；`_flush_spool()` 每次寫入前重送**整個** spool，一個壞列使整批失敗 → 第一個 strike 之後所有 DE 稽核事件都進不了 oe_audit。
* hook（`patch_app.py` kind `de-store-purpose`，作用於 `<DE_TREE>/guardrails/store.py`）：以**精確整行錨點**把 `purpose="SECURITY"` 改為 `purpose="QA"`，該行尾加註解 marker `# [login-audit:store-purpose]`；冪等；`remove` 逐位元還原原行；錨點不存在且檔內已無 `purpose="SECURITY"`＝上游已修 → 略過並印 INFO（視為在位，rollback 也不會「改回去」）；`purpose="SECURITY"` 還在但行形狀不同 → WARN、不動檔案、apply 仍成功（此 hot-fix 與登入稽核互相獨立，不因它回滾）。
* apply 驗證步驟印出「DE guardrails/store.py: purpose fixed」（主機檔案狀態＋DE 容器內實際看到的檔案）；結果 JSON 新增 `store_purpose`、`spool_fix`。
* spool 毒藥列：apply 在 DE api 容器健康後，以容器內 python（`fix_spool_purpose.py`，經 stdin 傳入）把 spool 檔中 purpose 不在允許清單的列改為 `QA`；其他欄位、列順序、無法解析的行、檔案模式 0600、inode 都不變（就地改寫）；下次 DE 寫入時 `_flush_spool()` 即可重送成功。非致命（失敗只 WARN）。注意：apply 會 recreate DE api 容器；spool 預設在容器 `/tmp`（compose.m3m4.yml：`/tmp/oe_de_audit_spool.jsonl`；該路徑是否掛 volume：**未確認**），若沒有 volume，recreate 本身就會清掉舊 spool（那些已失敗的事件也隨之遺失，非本包造成）；若 spool 在 volume／倖存則由本步修復。
* `MODE=check`：回報 `hook  de-store-purpose`；若 DE 容器在跑，也唯讀回報 spool 是否仍有毒藥列（有 → rc=1，重跑 apply 會修）。**套用 guardrails 後 store.py 被整檔換回（`purpose="SECURITY"` 回來）→ `MODE=check` 會報 NOT in place；請重跑本包 apply。**
* rollback：外科式還原該行（bit-exact；注意這會把 guardrails 錯誤帶回來）；已修好的 spool 列不會改回去。
* 與 guardrails v1.6.1／v1.6.2 tgz 相容：sim 以真 tgz 的 `store.py` 驗證（套用、反向還原逐位元一致、v1.6.2 覆蓋後 check 發現、重跑後恢復）。

## v1.0.2 變更（box 真實套用 v1.0.0 失敗後的修正）

1. **sidecar Dockerfile 只 COPY 指定檔**（`COPY app.py audit.py audit_db.py guard_client.py ./`），`login_audit.py` 沒進映像 → 容器啟動 `ModuleNotFoundError: No module named 'login_audit'`。
   現在 apply 以 marker 在該 COPY 行之後補一行 `COPY login_audit.py ./`（`patch_app.py` kind=`dockerfile`；冪等；錨點不符就 STOP；Dockerfile 已有 `COPY … login_audit.py`／`COPY . `／`COPY *.py` 視為已在位，不動）。
   `MODE=check` 回報 `hook  dockerfile`；rollback 只移除 marker 區塊。repo 的 `deploy/access-control/sidecar/Dockerfile` 已同步。
   **guardrails 包（v1.6.1／v1.6.2 都帶 `payload/sidecar/Dockerfile`）apply 時會整棵覆蓋 sidecar 樹，Dockerfile 的這一行會被洗掉**；套完 guardrails 後 `MODE=check` 會列出 `dockerfile`（連同其他 4 個鉤子）NOT in place → 重跑 apply。
2. **「oe_audit hash chain before: broken」誤報**：`audit_admin.sh verify` 在 box 連不到 DB（沒有 reviewer DSN）被當成 broken。改為直接問 DB（見上）；連不到＝`unverifiable`，只有 `verify_chain()` 回 `f` 才是 broken。
3. **健康檢查失敗**：先把不健康容器 `docker logs --tail 60`（濾掉含 password／passwd／token／secret／dsn／`postgres://`／api key／authorization／cookie／bearer 的行）存到 `$BK/health-<container>.log`（chmod 600）並印出最後 8 行，再 rollback；等待上限 60×3 s ＝ 約 180 秒（`HEALTH_MAX` 可覆寫）。
4. **其他「真 docker 才會出事」的檢查**：容器內 overlay env 是否真的進去；sidecar 對 `/audit` 狀態檔的寫入（uid 10001、唯讀 rootfs，只有 `/audit` bind mount 可寫）；DE 容器內可見 `app/api/session_alert_routes.py`；
   nginx 補丁後做**離線語法平衡檢查**（`patch_app.py lint nginx-server`：引號、大括號、分號；**不是 nginx 本身**，此環境沒有 nginx／docker 可跑 `nginx -t`；真正的 `nginx -t` 仍由 apply 在 proxy 容器內執行，**未於本環境驗證**）。
5. sim 的 fake docker build 改為**依 Dockerfile 的 COPY 行決定映像內容**，並檢查 `app.py` 所有本地 import 都在映像內（不在＝容器 unhealthy、`docker logs` 出現 ModuleNotFoundError）；
   第 12 節含回歸測試：把 apply 的 Dockerfile 補丁拿掉（v1.0.1 行為）時 sim 必須偵測到失敗並自動 rollback。
