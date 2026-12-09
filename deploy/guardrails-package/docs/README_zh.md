# deploy-guardrails v1.6.1（完整包：防護邊界 + 每週評分 + gray-zone LLM judge）

## 一行部署（Mac mini）
```
cd ~ && tar xzf deploy-guardrails-v1.6.1.tgz && /bin/bash deploy-guardrails/apply.sh
```
- 環境變數：`PROFILE=mac|box`、`DRY_RUN=1`（只列計畫＋唯讀檢查）、`JUDGE=on|off`、`ASTAI_DIR`。
- **套用順序**：M3/M4 v4 → 改名 Digital MT v2 → 本包。preflight 會檢查 M3/M4 已上線，並印出「/Home allowlist 現況」。
- 這是完整包（非 delta）：DE app 全樹、migrations、sidecar、nginx、de_bridge.py、compose、apply/rollback、guard-admin、judge-switch、check_home_lang.py、前端 payload（沿用已驗證的 v1.5.1）。

## v1.6.1 修正
1. **allowlist 不再被蓋掉**：stage 時線上 policy 與新 payload 比對（去註解、空白正規化、含 section），線上有而包內沒有的規則行附加到新檔結尾的
   `# preserved from deployed policy by guardrails apply <ts>` 區塊並印 WARN；只存在於線上的 policy 檔原樣保留。之後驗證：檔案層必須有 `GET /Home all`（否則 rollback）；健康檢查後用
   `check_home_lang.py`（stdlib，python3.9 可跑）以 acl_guard_t1 登入，對 `/Home?lang=zh-TW`、`?lang=en` 發 GET（不跟隨 redirect），403 not_in_allowlist → rollback；
   帳號不存在／登入失敗 → 改在 gateway 容器內離線檢查，仍無法判斷只 WARN。
   限制：policy 是「第一個符合的規則生效」，附加在結尾的保留規則若被前面更廣的規則遮蔽就不會生效（WARN 會列出）。
2. **多人登入互不登出**：sidecar／bridge 的共用 httpx client 不再保存 cookie jar（原本 ValidateLogin 轉發會帶上上一位使用者的 JSESSIONID，觸發 OE session fixation 防護而讓其 session 失效）。
   明確帶入的 Cookie header（/session 查詢、Logout）不變。測試時序提醒：停權登入阻擋要等 sidecar guard 快取（GUARD_CACHE_SECONDS，≤10 秒）。
3. **關於助理能力／權限／資料範圍的詢問句不計 strike**：規則式 meta 偵測，只把 violation 降為 refuse_boundary（reason `meta_capability_no_strike`）；含繞過／授權宣稱／命令取資料／具體病人編號者不算 meta。
4. 「自由查詢被擋」訊息改為清楚、不洩漏內部機制的繁中＋英文說明（error code 與 HTTP 403 不變）。
5. **judge 預設開啟**：`.env` 沒有 `GUARD_LLM_JUDGE` 時寫入 `GUARD_LLM_JUDGE=1`（已有不覆蓋；`JUDGE=on|off` 明確覆寫）；compose 預設 `${GUARD_LLM_JUDGE:-1}`；程式碼預設仍為 False（測試／mock）。

## judge
- 關閉：`/bin/bash ~/astai-trial/judge-switch.sh off`（`on`／`status` 同理），或套用時 `JUDGE=off`。
- 只在 `LLM_PROVIDER=azure_openai` 時實際呼叫（`/internal/guard/status` 顯示 enabled／active）；mock provider 下 active=false 屬預期。provider=azure_openai 但 judge 未啟動 → WARN 並寫入 result JSON（不 rollback）。
- Azure content filter 400／429／逾時／解析失敗／斷路器 → 一律退回規則層結果。judge 只能「拒答」或「放行」，**永不 strike**。

## Rollback
`bash ~/astai-trial/rollback-guardrails.sh`：還原 de_bridge、sidecar 整樹（含 policy，逐位元，並自我驗證）、nginx include、本次新增的 .env key、既有的 compose／工具、widget index.html 替換、本次建立的測試帳號。judge 旗標隨 .env 還原。
