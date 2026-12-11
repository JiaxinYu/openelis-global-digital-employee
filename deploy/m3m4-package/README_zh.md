# M3 + M4 部署包（Mac mini，一次執行）

內容：**M3** DE 範圍化存取（DB 層 lab-unit 視圖、`SET LOCAL ROLE`、nonce 防重放、gateway 身分簽章、SQL guard 加強、自由 SQL 預設關閉）
＋ **M4** 獨立稽核資料庫 `oe_audit`（hash chain、只可新增、6 年保存、匯出／驗證工具）。全部以合成資料驗證；本包不會變更 LLM 設定，也不會送出任何真實資料。

## 一、使用（Mac mini）

```bash
cd ~ && tar -xzf deploy-m3m4-<版本>.tgz      # 解開成 ~/deploy-m3m4/
bash ~/deploy-m3m4/deploy_all.sh              # 唯一需要的指令
```

結果：終端機最後印出 `~/astai-trial/logs/deploy_m3m4_result.json`（不含任何密碼；所有 step 皆 ok 才算成功）。
失敗時**自動回滾**，JSON 的 `rolled_back` / `steps` 會註明；也可手動回滾：

```bash
bash ~/astai-trial/rollback-m3m4.sh                # 還原檔案／映像／nginx／.env，保留 oe_audit 資料
bash ~/astai-trial/rollback-m3m4.sh --purge        # 另外刪除 oe_audit 資料庫與角色（稽核證據會消失，會要求輸入 YES）
bash ~/astai-trial/rollback-m3m4.sh --restore-db   # 另外以部署前 pg_dump 還原 clinlims（會要求輸入 YES）
```

`deploy_all.sh` 可重複執行（idempotent）：已存在的金鑰不會被覆寫、SQL 以 IF NOT EXISTS／CREATE OR REPLACE、JSONL 匯入以 `legacy_hash` 去重。

## 二、deploy_all.sh 做的事

1. **前置檢查**（docker、容器、磁碟空間）。
2. **備份** `~/astai-trial/backups/pre-m3m4-<時間>/`（目錄 700、檔案 600）：compose*.yml、nginx-full.conf、.env、start.sh、de_bridge.py、de-service.tgz、acl/、clinlims 與 oe_audit 的 pg_dump；映像加上 tag `pre-m3m4-<時間>`。
3. **金鑰**：缺少的 `OE_AUDIT_*_PASSWORD`、`ACL_GATEWAY_HMAC_KEY`、`ACL_ALLOW_DEMO`、`ACL_DEMO_LOGINS` 以 `openssl rand` 新增（只印出名稱，不印值）。
4. **SQL**：`oe_audit` 資料庫與角色、`de_scope` 受限視圖、`oe_de_scoped` 角色、nonce 表。
5. **檔案**：sidecar、de_bridge.py、nginx 身分標頭覆寫（`de_identity.inc`）、de-service 重建、`start.sh` 更新。
6. **健康檢查**：容器 healthy、公開 `/login` 200、Basic 探測 403、DE health、oe_audit 寫入＋hash chain 驗證、DE／gateway／clinlims 角色對 `audit.events` 的 UPDATE／DELETE 必須失敗、`oe_agent_ro` 無任何 clinlims 資料表權限。
7. **A/B 驗證**（`verify_mac.py`，LLM 呼叫 ≤2 次，合成問題）。
8. 寫出結果 JSON、產生 `rollback-m3m4.sh`。

## 三、M3 架構摘要

| 層 | 做法 |
|---|---|
| 身分 | sidecar 以 `HMAC(ACL_GATEWAY_HMAC_KEY, ts.nonce.uid.login)` 簽身分；nginx 以 `auth_request_set` 覆寫／清除 client 送來的 `X-ACL-*`、`X-OE-Agent-*`；de-bridge 驗簽並要求等於 OE `/session` 身分、拒絕重複 nonce |
| bridge → DE | 既有 `BRIDGE_SHARED_SECRET` HMAC＋每請求 uuid nonce；DE 端 nonce 去重（記憶體，TTL ≥ 2×skew；多 worker 可改 `BRIDGE_NONCE_BACKEND=db`）；重放回 409 並寫稽核 |
| DB | DE 只經 `de_scope.*` 視圖查詢；每個交易 `SET LOCAL ROLE oe_de_scoped` ＋ `set_config('app.user_id', …, true)`；沒有／無效／停用的使用者 → 0 筆（fail-closed）；`oe_agent_ro` 不再有任何 clinlims 資料表權限 |
| 自由 SQL | 預設關閉（`DE_ALLOW_FREE_SQL=false`）；即使開啟，guard 擋 `*_to_xml*`、`cursor_to_xml`、`xmlagg`、`pg_read_file`、`pg_ls_dir`、`lo_*`、`dblink`、`COPY … PROGRAM`、`set_config` 等（含大小寫、引號、註解、`pg_catalog.` 前綴、`U&` 脫逸） |
| DEMO | `astai2026` 於 `ACL_ALLOW_DEMO=true` 時只限單一單位（`ACL_DEMO_UNIT`，OWC1-01；不再是全院，`de_scope.all_scope_logins` 一律清空）；設為 `false` 即拒絕（403 `DEMO_DISABLED`） |

**殘餘風險（誠實聲明）**：若 DE 行程本身被攻陷，它可自行設定 `app.user_id`，DB 層無法分辨；緩解＝限制自由 SQL、guard 阻擋 `set_config`、稽核全程留痕。LLM 工具清單仍會列出 `run_guarded_sql`，但由 orchestrator／端點拒絕（`FREE_SQL_DISABLED`）。

## 四、M4 稽核資料庫（ePHI）

- 獨立資料庫 `oe_audit`，擁有者 `oe_audit_owner`（非 clinlims、非 Postgres admin）；`PUBLIC` 無 CONNECT；不開對外埠。
- 角色：`oe_audit_gw`（gateway）、`oe_audit_de`（DE）僅可 `EXECUTE audit.append_events/append_event`（無任何資料表權限）；`oe_audit_reader` 僅可查詢／驗證（讀取本身也會被稽核）。
- 欄位依計畫 §3.3；**D3：儲存真實 `patient_id`** → 視為 ePHI：最小權限、密碼為 `openssl rand` 且存於 600 檔、備份檔 600（建議再加密後存放）、匯出檔 600。
- hash chain：`hash = sha256(prev_hash || canon(row))`，在 DB 內以 advisory lock 計算，`seq` 連續；觸發器拒絕 UPDATE／DELETE／TRUNCATE（連 owner 也不行）。唯一例外是 owner 專用、需確認字串、只刪「超過保存年限的連續前綴」的 `purge_expired`。
- 保存期限：`audit.retention`（CHECK ≥ 6 年）；`audit_admin.sh retention` 預設 dry-run；清除後以 anchor 繼續可驗證。
- 四種寫入來源：① gateway sidecar（DB 為主，JSONL 為本機備援；JSONL 只含假名化 hash）② DE（每次 template／tool 呼叫與其回傳的 patient_id、認證／重放／RBAC 拒絕）③ 報表（`/ReportPrint` 由 gateway 代理，事件 `REPORT_PRINT`）④ OE 頁面讀取（經 gateway 的病人／檢體端點，`PHI_READ`）。
  **無法做到的部分**：不經 gateway 直接連 clinlims 的 SQL 讀取無法由應用層稽核；替代方案＝限制 DB 直連帳號、開啟 PostgreSQL `log_connections`／`pgaudit`（未納入本包）。
- 工具（`~/astai-trial/acl/scripts/audit_admin.sh`）：`verify`（以 Python 獨立重算整條鏈，可偵測修改／刪除／重排／尾端截斷）、`export`（JSONL／CSV；`--from/--to/--login/--patient-id`）、`retention`、`backup`。
- 既有 JSONL（`~/astai-trial/logs/acl/acl_audit_v1.jsonl`）會被匯入 DB（保留原 hash 於 `legacy_hash`，重複執行不會重複）；JSONL 鏈若被竄改則拒絕匯入。

## 五、驗證

- Mac：`python3 ~/deploy-m3m4/verify_mac.py …`（deploy_all 已自動執行）。
- 公開網址（由 box 執行，僅 DEMO＋未登入）：`verify_public_m3m4.py`。
- 單元測試：`tests/digital-employee/unit/test_m3_*.py`、`deploy/access-control/tests/test_m3m4_unit.py`。
