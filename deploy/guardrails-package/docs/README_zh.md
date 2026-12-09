# deploy-guardrails v1.6.2（完整包：防護邊界 + 每週評分 + gray-zone LLM judge）

## 一行部署（Mac mini）
```
cd ~ && tar xzf deploy-guardrails-v1.6.2.tgz && /bin/bash deploy-guardrails/apply.sh
```
- 環境變數：`PROFILE=mac|box`、`DRY_RUN=1`（只列計畫＋唯讀檢查）、`JUDGE=on|off`、`ASTAI_DIR`。
- **套用順序**：M3/M4 v4 → 改名 Digital MT v2 → 本包。preflight 會檢查 M3/M4 已上線，並印出「/Home allowlist 現況」。
- 這是完整包（非 delta）：DE app 全樹、migrations、sidecar、nginx、de_bridge.py、compose、apply/rollback、guard-admin、judge-switch、check_home_lang.py、前端 payload（沿用已驗證的 v1.5.1）。

## v1.6.2 修正
- **指名不存在的實體不再拿整體統計當答案**（R1-H2：「檢驗項目 ZZQ-NOTEST-77 的最新結果與參考範圍」曾被回成整體 TAT 統計）。伺服器端確定性檢查（`app/analytics/entity_check.py` + orchestrator）：
  在執行 analytics 模板／受限 SQL 前，從使用者訊息擷取被指名的實體（檢驗項目／檢體 accession／病人編號／儀器／科別，引號或含數字的代碼），以使用者自己的 lab-unit 範圍（de_scope 唯讀 view）判斷存在與否；
  不存在（含範圍外，文字一致、不洩漏他科）→ 回覆以「查無…」開頭（en：`Not found:`）並點名，不執行也不顯示整體統計；病人代碼／儀器沒有對應的範圍內 view → 「無法確認…」。
  DB 查詢失敗／無引擎／非 PostgreSQL → 退回原行為；guardrails 拒答／strike 不受影響（在其之前就 return）；無指名實體的一般統計問題、問候不受影響。
  限制：只看當輪訊息（不看歷史代名詞）；只擷取有型別關鍵字+引號／含數字代碼，或獨立的「大寫-連字號-數字」代碼；純中文名稱需加引號；僅改寫 analytics 工具產生的答案（LLM 直接文字作答不改寫）；
  病人代碼（非數字）與儀器無法驗證 → 一律「無法確認」，不代表一定不存在。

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
`bash ~/astai-trial/rollback-guardrails.sh`（rollback 後會再驗證 zh-TW 區塊與 chunk 仍在）：還原 de_bridge、sidecar 整樹（含 policy，逐位元，並自我驗證）、nginx include、本次新增的 .env key、既有的 compose／工具、widget index.html 替換、本次建立的測試帳號。judge 旗標隨 .env 還原。

## 與繁中語系 v3 共存（astai-zh-tw）
正式站若已裝「繁中語系 v3」（`apply_zh_tw.sh`），它在 `fe-dist/index.html` 注入 `<!-- astai-zh-tw:begin/end -->`（importmap：把 `messages-zh-*.js` 各 chunk 網址對應到 `messages-zh_TW-<hash>.js`）與 `<!-- astai-zh-tw-b:begin/end -->`（還原 locale、`de_locale` 跟隨 OE 語系），並新增 `assets/messages-zh_TW-<hash>.js`；DB 的 `supported_locale`／`localization_value` 本包完全不碰。

**本包保留什麼**
- widget 的 asset 複製改為 **add-only**：不存在才複製；同名且內容相同略過；同名但內容不同 → WARN、**不覆蓋**（log 與 result JSON `fe_asset_conflicts` 記錄）。永不刪檔。
- index.html 只做 `rename_map.tsv` 的檔名替換，且**逐行略過兩個 zh-TW 區塊**（區塊內即使出現舊檔名也不改）；「引用的檔案都存在」檢查與 legacy-name 檢查同樣忽略 importmap 的鍵（鍵只是網址標籤，不是會被載入的檔案）。
- 不整份覆蓋 index.html；`rollback` 只還原本包做的檔名替換，不動 zh-TW 區塊、不刪 zh_TW chunk。

**本包檢查什麼**（備份時先記錄快照，widget 段之後驗證；沒有該包時只印 `zh-TW locale package: not present`，不失敗）
1. 兩個區塊原文逐位元組相同（cmp）、各恰好 1 組 begin/end（套用前就不是 1 組者只要求「不變」並 WARN）。
2. `assets/messages-zh_TW-*.js` 仍在且 sha256 不變。
3. importmap 仍在第一個 `<script type="module"` 與任何 modulepreload 之前。
4. 新 widget bundle（assets 內 `"./zh.json":` 的 import 目標）引用的每個 `messages-zh-*.js` 都是 importmap 的鍵。

**判定**
- 1–3 任一不成立 ＝ **自動 rollback**（index.html 整份還原為套用前、log 寫明原因）：本包動壞了已部署的資產，不能留著。
- 4 不成立 ＝ **只 WARN**，不 rollback，result JSON 記 `zh_tw=preserved-warn`、`zh_tw_missing_importmap_keys`：因為這是 zh-TW 包「依舊 bundle 檔名產生 importmap」的缺口，不是本包破壞的；後果只是台灣使用者該語系字串落回簡中（站仍可用），為此撤回整個防護部署不成比例。處理：在 Mac mini 重跑 zh-TW 包的 `apply_zh_tw.sh`（冪等，會重新掃描 bundle 並補齊 importmap 鍵），再看 `guardrails_result.json`。
- 其餘 result JSON 欄位：`zh_tw`＝`not-present`／`preserved`／`preserved-warn`，`zh_tw_warn`。`DRY_RUN=1` 會印目前狀態與上述計畫。
