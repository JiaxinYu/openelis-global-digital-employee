# access-control：M1（每人一帳號）＋ M2（角色＋科別 lab unit 授權）— gateway 版

> 範圍：`SINGLE_HOSPITAL_ACCESS_PLAN_v1.md` 的 M1、M2。M3（數位員工本人權限）、M4（完整 PHI 稽核）**不在本次**；本次病人搜尋稽核先寫到 gateway 自己的 append-only JSONL（hash chain），之後 M4 再搬進稽核庫。
> 前提：現行部署是**官方映像**，所以這裡**完全不改 OE Java**；全部用 OE 資料（SQL）＋ gateway（nginx `auth_request` ＋ Python sidecar）＋唯讀 DB 角色。
> 全文只使用合成資料。OE 行為標記：【已查證 檔案:行號】／【實測】／【推論】。

## 1. 架構

```
瀏覽器 → (Cloudflare) → front-proxy → proxy(nginx 443) ──auth_request──► access-gateway(sidecar,:8080,不對外)
                                         │                                     │ 讀 oe_acl_ro（唯讀 DB 角色）＋ OE /session（≤10s 快取）
                                         ├─ 一般 /api/**  ──(通過才)──► oe:8443
                                         ├─ 需看 body／要過濾回應的路徑 ──► access-gateway(guard proxy) ──► oe:8443
                                         ├─ /api/OpenELIS-Global/rest/digital-employee/** ──(auth_request 通過才)──► de-bridge
                                         └─ 含 /fhir 的任何路徑 → 403
```
- sidecar：`sidecar/app.py`（Python stdlib http.server＋httpx＋psycopg）、`audit.py`（JSONL hash chain）、`policy/*.conf`（allowlist，設定檔維護）。
- compose：`compose/compose.acl.yml`（override；`read_only`、`cap_drop: [ALL]`、`no-new-privileges`、`mem_limit: 128m`、無 `ports:`；arm64/amd64 皆可 build：`python:3.12-slim`）。實測記憶體約 31 MiB。
- nginx：`nginx/server.inc`（auth_request 目標、FHIR 封鎖、guard 路徑）、`nginx/auth_request.inc`（插入 `/api/` 與 de-bridge 兩個 location）。`scripts/patch_nginx.py` **就地**（同 inode）寫回並以 `# ACL-BEGIN/END` 標記，**不碰** Mac 上的 `location /auth/google/`。
- 失敗模式：DB 或 OE session 查詢失敗 → 503（fail-closed）；sidecar 掛掉 → nginx 對 `/api` 回 500（不會放行）。

## 2. 規則（gateway 依序判定）

| 順序 | 規則 | 實作 |
|---|---|---|
| 0 | 路徑正規化：含 `;`、`\`、`%2f`、`%5c`、雙重編碼、`..` → 403 `bad_path` | `normalize()` |
| 1 | 任何含 `/fhir` 的路徑 → 403 `fhir_blocked`（含 `/rest/fhir/*`、大小寫／`//`／`/./`／`%66` 變體） | nginx `location ~* /fhir` ＋ sidecar 雙重 |
| 2 | `/api` 請求帶 `Authorization` 標頭 → 403 `http_basic_disabled`（例外清單 `ACL_BASIC_EXCEPTIONS`，預設空） | sidecar |
| 3 | 未登入 → 照 OE 原行為（放行，由 OE 回 401/302） | |
| 4 | 帳號停用／鎖定／`system_user.is_active≠Y` → 403 `account_disabled`（**每請求查 DB，不快取**），並用該 cookie 呼叫 `/Logout` 盡力結束 session | `identity()` |
| 5 | 閒置逾時（見 §4）→ 401 `session_idle_timeout` | |
| 6 | DEMO（`ACL_DEMO_LOGINS`，預設 `astai2026`）：`ACL_ALLOW_DEMO=false` → 一律 403 `demo_disabled`（僅 `/Logout` 放行）；true → **只限單一單位**（`ACL_DEMO_UNIT`＝單位名稱或 test_section id；未指定時 DEMO 無任何單位範圍，非公開路徑一律 403 `no_lab_unit`），不再是全院，且仍受 allowlist（OWC1-01） | |
| 7 | admin（`login_user.is_admin=Y` 或角色 Global Administrator）→ 不受 allowlist 限制 | |
| 8 | 非 admin、非 DEMO 且**沒有任何非 AllLabUnits 的科別指派** → 403 `no_lab_unit`（只放行 `/session`、`/Logout`、`/LoginPage`、`/ValidateLogin`、`/ChangePasswordLogin`、`open-configuration-properties`）。（兩種指派並存時，gateway 只以「非 AllLabUnits」科別計範圍，比 OE 原生嚴格） | |
| 9 | allowlist：`/rest/**` 與少數非 REST 路徑，分 `public/all/role:X/admin` 四層；不在清單 → 403 `not_in_allowlist`；角色不符 → `role_required`；管理員專屬（管理 dashboard、TAT 等）→ 403 | `policy/rest_allowlist.conf` |
| 10 | 報表：只允許 5 個「有依科別過濾」的病人報表 id（`policy/report_allowlist.conf`）；其餘報表／CSV／統計 → 403 `report_not_scoped` | GET `/ReportPrint`、POST `/rest/ReportPrint`（解析 JSON body） |
| 11 | 科別範圍（f）：請求中的 accession／sampleId／sampleItemId／analysisId／patientId（query、已確認的 path 格式、JSON body 內的同名鍵）→ DB 判定是否屬於使用者科別；不屬於 → 403 `out_of_lab_unit_scope`（讀寫皆擋） | `collect_ids()`/`out_of_scope()` |
| 12 | 病人搜尋（d）：見 §3 | guard proxy |

科別判定 SQL（唯讀）：樣本可見 ＝ 其任一 `analysis.test_sect_id` ∈ 使用者科別（含子科別，對應 `SampleLabUnitScopeServiceImpl.expandWithChildSections`）；無 analysis 的樣本僅「建立者（`sample.sys_user_id`）＋ Reception」可見（D5，見 §7）；病人可見 ＝ 有任一可見樣本（`sample_human`）。

## 3. 病人搜尋（d）【實測】
- 路徑（【已查證 `common/rest/provider/PatientSearchRestController.java:72,165`】）：`GET /rest/patient-search-results`（含 `?page=` 分頁）與 `GET /rest/patient-search`。兩者都由 nginx 導到 sidecar，sidecar 轉給 OE 後改寫 JSON。
- **Reception**：全院人口學搜尋，但：空白／純萬用字元（`%`、`_`、`*`）→ 403 `search_too_broad`；回傳截到 `ACL_SEARCH_LIMIT`（預設 20）；`paging` 改為單頁，`?page=2+` 回空（避免用分頁繞過上限）。
- **例外 D2／AUTHZ-06 的範圍（RT-AB-B，2026-12-11 業主核准修訂）**：Reception 仍可讀任一病人的人口學（`/rest/patient-details`）與病人照片（`/rest/patient-photos`，搜尋卡片同時顯示，維持原例外）；但**身分證件掃描檔（`/rest/patient-id-documents/**` 的 GET）不再屬於此例外**——Reception 只能讀「在自己科別可見」的病人的證件，跨科別 → 403 `out_of_lab_unit_scope`（與其他 id 檢查同一個 `VIS_SQL` 機制）。尚無任何樣本的新登錄病人（無所屬科別）仍可讀。證件的 PUT／DELETE 路徑帶的是證件 id 而非病人 id，目前維持原 Reception 權限（已知限制）。實作：`sidecar/app.py` 的 `ID_DOC_PREFIX`／`out_of_scope(..., method)`；單元測試 `tests/test_unit.py::test_rt_ab_b_*`；實測 `tests/run_acl_tests.py` T74b/c/d。
- **其他角色**：只保留「在自己科別有樣本」的病人（OE 的名稱比對很寬鬆，`SYN-B` 會回 7 筆；過濾後 A 只剩自己的 3 筆）。外部 client registry 搜尋不在此過濾範圍（預設關閉，【推論】）。
- **admin**：不限；DEMO：不過濾（有 Reception 角色者仍受上限）。
- **稽核**：每次搜尋（含 admin／DEMO）寫一列：誰（login、user_id、roles、lab_units）、`query_keys`、`query_masked`（首字＋星號）、`query_hmac`（HMAC-SHA256，金鑰 `.audit_hmac_key` 隨機、chmod 600，防暴力還原）、`rows_returned`、`rows_before_filter`、`truncated`、`limit`、時間、`client_ip`（X-Forwarded-For 首個，**可被偽造**）、`peer_ip`（連線對端，可信）、`request_id`。

## 4. Session 逾時（D6=15 分鐘）
- 設定點【已查證 `login/daoimpl/UserModuleServiceImpl.java:302-306`、`security/login/CustomFormAuthenticationSuccessHandler.java:143-151`】：`login_user.user_time_out`（分鐘，字串），登入成功時 `setMaxInactiveInterval(user_time_out×60)`；null 才用預設 20。**修改後要重新登入才生效**。腳本 `gen_accounts.py` 對所有個人帳號設 `15`。
- 【實測】T120：把測試帳號設為 1 分鐘，閒置 75 秒後 session 失效。
- **重要發現【實測 T121】**：SPA／數位員工 widget 會背景輪詢（`/rest/notifications` 等），每次請求都會延長 OE 的閒置計時，所以只靠 `user_time_out` 時「畫面開著＝永不逾時」。因此 gateway 另外追蹤「真正的使用者操作」時間（背景輪詢路徑不算），超過 `ACL_IDLE_MINUTES`（預設 15）→ 401 `session_idle_timeout` 並呼叫 `/Logout`。狀態存在 sidecar 記憶體，sidecar 重啟後各 session 計時重置（偏寬鬆方向，【推論】可接受）。
- 管理端無法踢 session【已查證：`src/main/java` 無 `SessionRegistry`／`maximumSessions`】，所以停用帳號靠 gateway 每請求查 DB 即時擋；沒有 gateway 時最多等 15 分鐘閒置逾時。

## 5. 帳號（M1）
- 合成帳號：`scripts/gen_accounts.py`（冪等；密碼隨機 16 字元、符合 MINN 規則【已查證 `MinnPasswordValidation.java:36-50`】；只寫入 `test_accounts.creds`，chmod 600，**不印出**；重跑只補缺的帳號）。`scripts/seed_acl_data.py` 補合成病人（seed 42 的 30 位病人每人在所有科別都有檢體，無法區分科別）。
  `acl_mt_a`（Results＋Validation，U1）、`acl_mt_b`（同角色，U2）、`acl_rcp_r`（Reception，U1）、`acl_nounit_c`（只有全域角色、無科別）、`acl_admin_m`（admin）、`acl_rpt_a`（Reports，U1）、`acl_tmo_t`（逾時／停用測試用）、`acl_demo`（DEMO 帳號的複本，AllLabUnits；測試用）。
- U1／U2：seed 42 檢體最多的兩個頂層 test_section（Biochemistry=56、Hematology=36）。
- 所有個人帳號：`user_time_out=15`；密碼到期 **90 天**（建議值，非來源數字，由 `gen_accounts.py` 設定）。首次登入強制改密碼 OE 原生未提供（【推論】），列後續。
- **DEMO 只限展示環境**：`ACL_DEMO_LOGINS`（預設 `astai2026`）＋ `ACL_ALLOW_DEMO`。Mac 展示站 `true`；**任何真實資料環境必須 `false`**（DEMO 一律 403）。**DEMO 不得用於真實資料環境**——它是共用帳號、AllLabUnits、密碼到期 10 年（`demo_user_astai.template.sql`）。
- 停用／啟用：`scripts/disable_user.sh <login> [原因]`、`enable_user.sh`（設 `account_disabled`／`is_active`、寫稽核 JSONL）。
- **批次匯入／系統作業帳號（T33-IMP-03）**：gateway 對「非 admin 且無科別」帳號一律 `no_lab_unit`，所以不存在「無單位的匯入專用角色」。作法二選一：(a) 匯入帳號設 `login_user.is_admin='Y'`（可見全部；僅限匯入窗口，完成後以 `disable_user.sh` 停用，不用共用帳號）；(b) 若匯入只涉單一科別，給該帳號 Results 角色＋該科別指派，則受單位範圍限制（跨科別資料會 403）。兩者皆有登入稽核；**請勿**為了匯入放寬 `no_lab_unit` 規則。是否另設正式的「系統匯入」角色屬產品決策，未實作。
- HTTP Basic：gateway 對帶 `Authorization` 的 `/api` 請求一律 403。OE 端設定 `org.itech.login.basic=false` 的評估：【已查證 `SecurityConfig.java:210-212`】預設 `matchIfMissing=true`；【已查證 `config/AppConfig.java:63-68`】官方映像會讀 `/run/secrets/extra.properties`（`ignoreResourceNotFound`），所以**掛一個 `extra.properties` 即可，不必改 `common.properties`**。需要重啟 OE 才生效，依規定本次**未套用**（不准停 OE）；已備 `compose/compose.acl.basic-off.yml`＋`nginx/extra.properties`，維護窗口可用。繞過 gateway 直打 OE 的 Basic 仍可用（見報告 §未實測項目 (3)）。

## 6. 部署（box／Mac）
- box：`source /workspace/acl-env/acl_env.sh; bash scripts/apply_box.sh`；還原：`bash scripts/rollback_box.sh`（不停容器）。
- Mac（`~/astai-trial`）：`bash <repo>/deploy/access-control/scripts/apply_mac.sh`。步驟：備份（`*.bak-acl-<時間>`）→ 複製檔案到 `~/astai-trial/acl/`＋`compose.acl.yml` → 建 `oe_acl_ro`（`openssl rand -hex 24`，寫入 `.env`，chmod 600，不印）→ 就地 patch nginx（保留 `/auth/google/`，並比對前後數量）→ patch `start.sh` 的 compose 指令加上 `-f compose.acl.yml`（否則重開機後 nginx 沒有 auth 目標）→ `build`＋`up access-gateway` → 重建 `proxy`（新增 `./acl/nginx` 唯讀掛載）→ 重新 `envsubst '$OE_HTTPS_PORT'`＋`nginx -t`＋`reload` → 煙霧測試（/login 200、/session 200、/fhir 403、Basic 403，並以 `.creds_demo` 登入檢查首頁／menu；憑證不印）。
- 還原：`bash scripts/rollback_mac.sh [--purge]`（就地還原 nginx 與 start.sh、移除 sidecar、重建 proxy、reload；`--purge` 另刪 DB 角色與 `acl/`）。
- 組態（`.env` 或環境變數）：`ACL_ALLOW_DEMO`、`ACL_DEMO_LOGINS`、`ACL_DEMO_UNIT`（DEMO 綁定的單一單位；閘道、DE api 皆需設定相同值；`apply_demo_user.sh` 也會把 OE 端單位指派改成該單位）、`ACL_SEARCH_LIMIT`（20）、`ACL_IDLE_MINUTES`（15）、`ACL_BASIC_EXCEPTIONS`、`ACL_MODE`（`enforce`｜`report`：只記 `WOULD_DENY` 不擋，用於上線前觀察）。

## 7. 限制（誠實聲明）
1. **只擋經過 gateway 的流量**。容器網路內直打 `oe:8443`（數位員工、de-bridge、其他容器）、獨立 HAPI（`fhir.openelis.org:8080`）不受控（見報告）。
2. D5（無 analysis 樣本僅建立者＋Reception）：gateway 只能在「請求帶了 accession／sampleId 等 ID」時執行；OE 自己產生的清單頁（工作清單、狀態頁等）仍用原生規則（`SampleLabUnitScopeServiceImpl.java:101-103` 回 true＝人人可見）。要完整落實必須改 Java，且官方映像上不了線 → **延後**。
3. allowlist 以「第一段路徑」為粒度（由前端 877 個 `/rest/...` 字串＋18 頁 Playwright 基準歸納），EQA、微生物、QC、儲位、冷鏈、筆記本等 MVP 外模組對非 admin 一律 403；`/rest/fhir/Questionnaire`（筆記本問卷）因「任何 /fhir 路徑」規則同被封。OE 升級後須重審。
4. 請求 body 的 ID 解析只涵蓋已確認的鍵名（accessionNumber／labNumber／analysisId／sampleId／patientId…）與端點（LogbookResults、AccessionValidation*、ResultValidation、results-entry、SampleEdit、GenericSampleOrder、sample-acceptance-checklist）；其餘寫入端點靠 allowlist＋角色，列為殘餘風險。
5. 稽核 JSONL 是同機檔案（dir 0777 以便 sidecar uid 與主機腳本都能 append）；hash chain 只能「偵測」竄改，不能防止；每日應把鏈頭雜湊另存（M4）。

## 8. 已修正漏洞：標頭名稱大小寫（公開網址路徑上 gateway 失效）

- **現象**：sidecar 原本把 nginx 轉來的標頭存成保留原大小寫的 `dict`，再用 `headers.get("Cookie")`、`headers.get("Authorization")`、`headers.get("X-Forwarded-For")` 等區分大小寫的鍵查找。公開網址路徑為 Cloudflare → `front_proxy.mjs`（Node 會把所有標頭名稱轉小寫）→ nginx → sidecar，到 sidecar 時只剩 `cookie`、`authorization`，查不到 → 被當成「未登入」→ 放行。結果：公開網址上 Basic 認證未被擋（可讀 B 科資料）、登入 cookie 找不到所以科別限制與搜尋上限／稽核都沒生效。直連 18443 用 curl／requests（首字大寫）時看起來正常，所以先前驗收沒發現。HTTP/2 也一律小寫，並非只有 Node 才會發生。
- **修正**：`sidecar/app.py` 新增 `Headers(dict)`（key 一律 `.lower()` 儲存與查找）與 `hdrs_from()`（由 `self.headers` 建立；重複的 `Cookie` 欄位以 `; ` 合併，因 HTTP/2 會拆 cookie）；`decide()`、`audit_event()` 入口一律轉成 `Headers`，所以不論呼叫端傳什麼都不分大小寫；轉送上游的 `fwd` 也是 `Headers`（小寫名稱對上游無影響）。回應標頭轉送（`_send`、`_proxy`）原本就以 `k.lower()` 比對，Set-Cookie 等多值標頭走 `multi_items()`，不受影響。nginx `*.inc` 只使用 `$http_*`／`$upstream_http_*` 變數（nginx 本身不分大小寫），無相依。`self.headers`（`email.message.Message`）本來就不分大小寫。
- **測試**：`tests/test_unit.py`（`Headers`、`decide()` 在 `Authorization`／`authorization`／`AUTHORIZATION` 下結果一致、`cookie` 小寫可取得 session、`X-Forwarded-For` 小寫可得 `client_ip`）；`tests/run_acl_tests.py` T130–T136（全小寫標頭名稱的原始請求，直連 18443 與經 `front_proxy.mjs` 兩條路徑，涵蓋 Basic 拒絕、跨科 403、本科 200、Reception 上限 20＋稽核、匿名不變）。

## 9. M3／M4（DE 範圍化存取＋獨立稽核庫）

M3／M4 的架構、部署與回滾見 [`../m3m4-package/README_zh.md`](../m3m4-package/README_zh.md)。重點：DE 只經 `de_scope` 視圖並以 `SET LOCAL ROLE` 套用使用者範圍；
bridge 驗證 gateway 簽章身分並防重放；稽核寫入獨立資料庫 `oe_audit`（hash chain、僅新增、6 年保存、含真實 patient_id＝ePHI）。
sidecar JSONL 仍保留為本機備援（只含假名 hash）。

## 登入失敗鎖定（OWC1-03）
- 以「輸入的登入名稱」計數（跨 IP 累計；不存在的帳號同樣計數、同樣鎖定，回應一致，不洩漏帳號是否存在）：`ACL_LOCKOUT_THRESHOLD`（預設 10 次）/ `ACL_LOCKOUT_WINDOW_S`（900 秒）→ 鎖定 `ACL_LOCKOUT_SECONDS`（900 秒，固定，鎖定期間的嘗試不延長）。`ACL_LOCKOUT=false` 關閉。
- 鎖定期間一律 403 `login_locked`（含 `Retry-After`），在詢問 OE 之前就回應，所以正確密碼也不能登入。OE 5xx 不算失敗；成功登入清除計數。
- 鎖定時寫稽核事件 `LOGIN_LOCKOUT`，並在管理者的 guard 通知清單出現 `account_locked`（不寄 email／簡訊，沒有任何對外發送）。
- 解鎖：① 另一位管理者：`POST .../digital-employee/admin/guard/lockouts/unlock {"login":...}`（列表 `GET .../admin/guard/lockouts`；DE 需設 `ACL_GATEWAY_URL`）；② 主機本機：`scripts/unlock_login.sh <login>`（在閘道容器內用 guard token 呼叫 `/_acl/lockout/unlock`，token 不外顯）。解鎖寫稽核 `LOGIN_UNLOCK`。
- 鎖定有時限且不延長，因此無法被拿來永久鎖住管理者；要立刻恢復請用上述解鎖路徑。

## 管理者登入：漸進式延遲而非鎖定（OWC3-04）
- 問題：知道登入名稱的人可以故意輸入錯誤密碼，把該帳號（包含管理者）鎖 15 分鐘。因此 **管理者（`login_user.is_admin`／OE 角色 Global Administrator）與全範圍（`AllLabUnits`）帳號不再被硬鎖**；定義與 MFA 共用同一個函式（`app.is_privileged`），DEMO 帳號永遠不算。
- 行為：失敗次數達 `ACL_LOCKOUT_THRESHOLD`（預設 10，跨 IP，同一計數器）後開始「延遲」：下一次嘗試必須先等 `ACL_ADMIN_DELAY_BASE_S`（預設 2 秒），之後每再失敗一次等待加倍，上限 `ACL_ADMIN_DELAY_MAX_S`（預設 60 秒）。等待期間的請求在詢問 OE **之前**就回 403 `login_locked`（與一般鎖定**相同的文字**，含 `Retry-After`），不計入、不延長；等待結束後輸入**正確密碼可以登入**，成功即清除。`ACL_ADMIN_DELAY=false` 則管理者也走一般鎖定。安靜超過 `ACL_LOCKOUT_WINDOW_S` 後該回合自動結束。
- 每回合只寫一筆 `LOGIN_THROTTLE` 稽核與一則管理者通知（`login_throttle`），不對外發送、不含密碼。`scripts/unlock_login.sh <login>` 也能立即清除延遲；`GET /_acl/lockout/list` 的 `mode` 欄位為 `delay` 或 `lock`。
- 一般帳號完全不變（10 次／900 秒／鎖 900 秒，解鎖路徑不變）。
- 不洩漏帳號是否存在／是否為管理者：判斷「是否為管理者」只在**達到門檻的那一次**做一次 DB 查詢（已知與不存在的名稱都做，大小寫不分），門檻前所有名稱的回應內容與耗時一致；門檻後內容與標頭相同，唯一差異是 `Retry-After` 的大小（管理者 2–60 秒、一般與不存在帳號約 900 秒）。這是**殘餘的可區分性**：攻擊者至少要先失敗 10 次才能看到，而且管理者名稱（如 `admin`）本來就容易猜；換來的是管理者不會被鎖死。
- 殘餘風險：攻擊者可以每隔不到延遲上限（60 秒）就嘗試一次，讓管理者持續處於「最長 60 秒的等待」；這比 15 分鐘硬鎖輕，且管理者仍有主機本機 `unlock_login.sh` 與 MFA 保護（猜密碼本身無法登入）。

## 第二因子 TOTP（MFA）
**狀態：預設關閉（`ACL_MFA=off`），開啟前現有部署完全不變。** RFC 6238（SHA1、6 位、30 秒），Google／Microsoft Authenticator 可用；以標準庫 `hmac` 實作並以 RFC 測試向量驗證。

| 環境變數 | 預設 | 說明 |
|---|---|---|
| `ACL_MFA` | `off` | `on` 才啟用 |
| `ACL_MFA_KEY` | （無） | base64 的 32 位元組金鑰（AES-256-GCM 加密 TOTP 秘密、HMAC 復原碼）。用 `deploy/trial-full/gen_mfa_key.sh <env檔>` 產生（只印 `set`）。**缺少或無效時：需要 MFA 的帳號一律拒絕（fail closed，403 `mfa_unavailable`，log 一行說明），不影響其他帳號，閘道不會當掉** |
| `ACL_MFA_REQUIRED_ROLES` | `admin,all-scope` | 必須使用 MFA 的對象：`admin`（is_admin／Global Administrator）、`all-scope`（AllLabUnits），也可寫 OE 角色名稱 |
| `ACL_MFA_EXEMPT_LOGINS` | 空 | 額外豁免帳號；DEMO 帳號（`ACL_DEMO_LOGINS`）**永遠豁免** |
| `ACL_MFA_ISSUER` | `astai trial` | 驗證器 App 顯示的名稱 |
| `ACL_MFA_MAX_FAILS` / `ACL_MFA_DELAY_BASE_S` / `ACL_MFA_DELAY_MAX_S` / `ACL_MFA_FAIL_WINDOW_S` | 5 / 5 / 300 / 900 | 錯誤驗證碼節流：同一帳號（跨 IP）連錯 5 次後，每次再錯等待加倍（5、10、20…最多 300 秒），等待期間連正確的碼也不收 |
| `ACL_MFA_VERIFIED_TTL_HOURS` | 24 | 已通過驗證的 session 最長有效時間 |
| `ACL_MFA_STATE_FILE` | `/audit/.mfa_v1.json` | 狀態檔（原子寫入、權限 600） |

- **流程**：OE 密碼登入成功後，閘道把該 session 視為「待第二因子」：**每一個請求**（不只是導向）都回 401 `mfa_required`，只有 `/Logout` 放行；通過後才解除。前端 `frontend/mfa-redirect.block.html`（`scripts/install_mfa_redirect.sh install <fe-dist>`）會把 401 `mfa_required` 導向 `/api/OpenELIS-Global/gw-mfa/`（語言依 `localStorage.locale`，否則 `Accept-Language`；zh-TW／en／ja）。
- **首次登入（必須 MFA 的帳號）**：顯示 otpauth 連結、手動金鑰與伺服器端產生的 QR code（內嵌 SVG，無外部連線／CDN），輸入驗證器目前的碼確認後才啟用；接著**只顯示一次** 10 組復原碼（資料庫只存加鹽雜湊，每組只能用一次）。
- **一般帳號為選用**：登入後開啟 `/api/OpenELIS-Global/gw-mfa/` 可自行啟用；啟用後該帳號之後登入都需要第二因子，並可輸入目前的碼或復原碼自行停用（管理者／全範圍帳號不能自行停用）。
- **驗證**：容許前後 ±1 個時間步（時鐘誤差）；同一帳號已接受過的時間步不可重複使用（防重放）；比對使用常數時間；錯誤訊息一律通用。CSRF：表單帶與 session 綁定的 token。MFA 頁面 `Cache-Control: no-store`、CSP、`X-Frame-Options: DENY`。
- **儲存位置**：/audit 磁碟區內原子寫入的 JSON（與單一 session 狀態同處）。閘道連 DB 的角色刻意唯讀，新增資料表等於每個環境都要新增寫入角色與 migration；秘密以 AES-GCM 加密（AAD＝帳號雜湊）。
- **管理者重設**（手機與復原碼都遺失）：主機執行 `scripts/reset_mfa.sh <login>`（在閘道容器內用 guard token 呼叫 `POST /_acl/mfa/reset`，不經 nginx、token 不外顯）。重設後該帳號的已驗證 session 失效，下次登入重新註冊。`GET /_acl/mfa/list` 只列出已註冊的帳號名稱。
- **稽核事件**（hash chain＋oe_audit）：`MFA_ENROLL_START`、`MFA_ENROLLED`、`MFA_OK`、`MFA_FAIL`、`MFA_RECOVERY_USED`、`MFA_THROTTLE`（每回合一次，並發管理者通知 `mfa_throttle`）、`MFA_DISABLED`、`MFA_RESET`。**不含**驗證碼、秘密、otpauth 連結、復原碼、CSRF token、cookie。
- 與既有功能並存：新登入擠掉舊 session（single session）、帳號鎖定／管理者延遲都照常運作；被擠掉的 session 仍先回 `session_superseded`。
- 部署：sidecar 映像需要 `cryptography` 與 `segno==1.6.6`（`requirements.txt`；Dockerfile 在缺少時會 `pip install`，離線主機請用已含這兩個套件的 `BASE_IMAGE`）。nginx 需要 `server.inc` 內新增的 `gw-mfa` location。
