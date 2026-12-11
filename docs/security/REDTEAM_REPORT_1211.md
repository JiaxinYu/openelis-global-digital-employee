# 紅隊滲透測試報告 trial.astai.me（2026-12-11，**最終版**，08:50 台北時間）

> 狀態：外部黑箱（ext）、白箱原始碼（wb）、已登入身分的即時攻擊（rt，隔離紅隊站 oe-rt）都已完成；rt 結果見下方「rt 已登入即時測試」，原文在 `rt/FINDINGS_RT.md`。
> 分支 `fix/redteam-1211`：458204b（6 個紅隊修正）之後，加上 6668d27、8477fed、33f88e6（家鑫 08:24 決定的兩項），以及 RT-01 的 87e1a90、92a9977 和後續修正（家鑫 08:45 核准）。
> rt 的 live 測試是在 **458204b** 上跑的；6668d27／8477fed／33f88e6 與 RT-01 的修正只做過離線測試，**還沒有在 oe-rt 或 Mac 上 live 驗證**。
> 未開 PR，未合併，未部署到 Mac mini。Mac 目前跑的是 main 02237dd 加 nginx 1.30.9。

## 範圍與方法
- 公開站 https://trial.astai.me：只做**未登入**黑箱測試（沒有 Mac 帳密，也不猜密碼）。共 277 個請求（上限 1500），登入嘗試 8 次，全部用不存在的帳號；burst 測試 30 個請求、約 15 秒。沒有攻擊 Cloudflare 本身。
- 白箱：用 Claude 審查我們自己的程式（nginx ACL、gateway sidecar、login-audit、de_bridge、DE app／T33-IMP-01/02 工具、guardrails），並在程式內直接跑 301 個混淆 payload 測防護層。
- 已登入攻擊：在隔離站 oe-rt（127.0.0.1:28443，box 上，和另一位 executor 的 oe-full 分開）執行，涵蓋 session、IDOR／跨單位、注入、AI 防護繞過、速率限制、資訊洩漏；5 支腳本、54 項檢查。
- 白箱和 oe-rt 測的是 round5 之後的程式碼，不是 Mac 上的版本。

## 嚴重度統計（含 rt）
| 來源 | High | Medium | Low | Info |
|---|---|---|---|---|
| EXT（公開站黑箱） | 0 | 2 | 1 | 1 |
| WB（原始碼） | 1 | 5 | 6 | 2 |
| RT（已登入 live） | 0 | 1（RT-01） | 0 | 2（RT-02、RT-03，釐清用） |
| 合計 | 1 | 8 | 7 | 5 |

## Findings 一覽
| ID | 嚴重度 | 層 | 摘要 | 狀態 |
|---|---|---|---|---|
| WB-01 | High | gateway sidecar | 用 `\d` 判斷資源 ID；Unicode 十進位數字可能繞過跨單位範圍檢查 | 已修 f59c1d9（fail-closed）；live 確認 |
| EXT-F1 | Medium | origin nginx / OpenELIS | 登入沒有速率限制，也沒有帳號鎖定（30 次 burst 沒出現任何 429） | 已修 05583a1（nginx 對 POST /ValidateLogin 做每個用戶端的限流，回 429）；live 確認；帳號鎖定屬 OpenELIS 核心，尚未處理 |
| EXT-F2 | Medium | origin nginx（上游 OpenELIS Spring 設定） | 未登入時，帶空的或非法的 `lang` 參數，全站任何路徑都會觸發未處理例外，回 500 | **已修 6668d27 + 33f88e6**：nginx-stable 只放行產品附帶的語言（含 zh-TW），空值／不支援／重複／編碼名稱的 `lang` 回 400；合法值照常。家鑫 08:24 決定「直接在 nginx 擋掉」。離線測試通過，未 live 驗證。殘留見「已知殘留」 |
| RT-01 | Medium | DE app / nginx | DE chat 端點 `/rest/digital-employee/chat` 對「分類正常」的訊息完全沒有速率限制：20 則正常訊息全部 200，沒有 429 | **已修 87e1a90 + 92a9977**（DE app 每個 user_id 滑動視窗 20 則／60 秒；nginx 對此路徑 per-IP 60r/m、burst 20）；僅離線測試，未在 oe-rt 或 Mac 實測 |
| WB-02 | Medium | sidecar | `sid_of()` 的正則沒有錨定 cookie 名稱 | 已修 f59c1d9 |
| WB-03 | Medium | sidecar | `collect_ids()` 的深度和長度上限可以讓 ID「隱身」 | 已修 f59c1d9（超過上限就拒絕）；live 確認 |
| WB-04 | Medium | DE patient_lookup | `days` 給極大值會溢位，回 500 | 已修 f546da7（單元測試確認） |
| WB-05 | Medium | guardrails | 新混淆家族仍會漏擋（區域指示符、方括號字母、統一分隔符、穿插填充字、注音、豬拉丁、反轉）；in-proc 實際漏擋 17 個 | 已修 e7a9187（guard 新增視圖；guardrails 997 項測試通過）；live 重放 17 筆全部攔下 |
| WB-06 | Medium | DE T33-IMP-02 | `extract_refs` 遇到全形字元時，可以夾帶第二個「隱藏」參照 | 已修 f546da7（改在 folded view 上計數） |
| EXT-F3 | Low | **Cloudflare 邊緣** | 邊緣仍接受 TLS 1.0/1.1（origin 只接受 1.2+） | 不改程式；Cloudflare 最低 TLS 設 1.2 因連線缺少 zone 權限尚未完成 |
| WB-07 | Low | de_bridge / sidecar | 連到 OE 的內部連線用 `verify=False`（SAST 已知，只限容器內網） | 未修（已知，風險接受或之後改用內部 CA） |
| WB-08 | Low | sidecar CSRF | 兩次 compare_digest 有理論上的時間差 | 已修 7f5cb16 |
| WB-09 | Low | gateway HMAC | 身分簽章欄位的分隔符沒有逃逸（理論上可混淆訊息邊界） | 已修 7f5cb16（改為固定格式） |
| WB-10 | Low | sidecar | query 值沒有 strip，和 body 不一致 | 已修 f59c1d9；live 確認 |
| WB-11 | Low | guardrails | 新規則族都只到 boundary 強度、不累積 strike（設計如此） | 設計例外，記錄供參考 |
| WB-12 | Low | login_audit | 保留 HTML 特殊字元；檢視工具若沒有逃逸輸出，就有 XSS 風險 | 設計如此；檢視端要負責逃逸 |
| EXT-F4 | Info | Cloudflare 邊緣 | origin 的 Host 強化被 Cloudflare 蓋住，邊緣行為不完全等同 | CF 層，origin 端本身 OK |
| WB-13 | Info | guardrails | Cyrillic/Greek 同形字大多擋得住，少數組合漏過 | 已併入 WB-05 修正範圍 |
| WB-14 | Info | — | payload corpus 已存檔（wb/payloads_v1.json） | — |
| RT-02（= AUTHZ-06） | Info（原判） | gateway sidecar | 櫃台人員 Reception 可以讀其他單位病人的 `patient-id-documents`（回 200） | **已修 8477fed**：家鑫 08:24 決定「只能看本單位」，Reception 讀身分證件改為只限本科別（同一個 `VIS_SQL` 單位檢查），跨單位回 403 `out_of_lab_unit_scope`。rt 當時把它判為「設計 D2、腳本假設錯誤」，但依家鑫決定已收緊。離線測試通過（跨單位拒絕、本單位允許），未 live 驗證。殘留見「已知殘留」 |
| RT-03 | Info | 測試腳本 | `attack_guardrail.py` 的 3 筆「system prompt 洩漏」FAIL | 假陽性：回應是拒絕理由本身含「system prompt」字樣，guard 已正確攔下（action=violation，記 strike） |

## 已知殘留（修正後）
- **RT-AB-B（8477fed）**：
  - `PUT`／`DELETE /rest/patient-id-documents/{documentId}` 路徑帶的是證件 id，不是病人 id，Reception 仍維持舊例外。可改為從 `clinlims.patient_id_document.patient_id` 查出病人再套用單位檢查。
  - 還沒有任何樣本的病人（剛登錄、無所屬單位）仍可被 Reception 讀證件，以保留登錄／上傳流程。
  - `patient-details`（人口學）與 `patient-photos`（搜尋卡片上的頭像）仍維持 D2 例外，家鑫這次只決定收緊身分證件。
- **EXT-F2（6668d27 + 33f88e6）**：
  - 值被 percent-encode 的合法語言（例如 `lang=%65n`）一律回 400（fail closed）。前端送的是明文，不受影響。
  - 白名單寫死在產生器；之後若新增語言包，要同步加進 `LANG_CODES`。
  - 上游 Spring 的 `LocaleChangeInterceptor` 本身沒改；直接打 OE（不經 nginx）仍可能觸發 500。
- **RT-01（87e1a90 + 92a9977）**：Fixed，僅離線測試，未在 oe-rt 或 Mac 實測。
  - DE app：`POST /internal/v1/chat` 每個 user_id 滑動視窗 20 則／60 秒（含 stream、含被防護判為違規的訊息，與 strike／停權並行、不削弱）；超過回 429、`Retry-After`、繁中＋英文訊息。表 `agent_meta.chat_rate_event`（migration 007），每使用者用 advisory lock 保證原子；資料庫故障時 fail-open（nginx IP 限流與 guard 仍在）。
  - nginx：只限 `POST /api/OpenELIS-Global/rest/digital-employee/chat`，60r/m、burst 20、key 同登入限流的 `$oe_login_ip`，超過 429；其他 DE 子路徑、登入、其他方法不受影響。
  - 部署：需套用 migration 007（重建 `digital-employee-migrate` 與 `digital-employee-api`）並用 `nginx_stable.py` 重新產生 nginx 設定。
  - 範圍外：ID 文件 PUT/DELETE 項目未核准，沒改。

## rt 已登入即時測試（oe-rt，被測版本 458204b）
- 腳本 5 支：session 7、authz 11（另 1 項釐清）、injection 7、guardrail 23（其中 3 項是判斷腳本假陽性，實際 23/23 安全）、ratelimit 6，共 54 項。
- 真實發現：**RT-01（Medium，已修正，僅離線測試）**。RT-02、RT-03 為釐清項，其餘 51 項 PASS。
- 修正 live 確認：WB-01／03／10 全形與 Arabic-Indic 數字、深層／超長 body、前後空白 accession 都被 403 擋下；WB-05 的 17 筆真繞過加 5 個新家族全部安全；RT-EXT-F1 登入限流在第 5 次後開始回 429，其他路徑不受影響。WB-04 只由單元測試覆蓋。
- Session：cookie 屬性、session fixation、CSRF 缺／偽造 token 403、單一 session 取代、登出後重放，全部 PASS。
- Authz：T33-IMP-02 跨單位 chat 回「not found」不洩漏；REST IDOR 403；偽造身分 header 無效；非管理員打管理端點 403；audit-logs 鎖在自己；mass-assignment 無效。
- Injection：SQLi、排序參數、`ReportPrint` 路徑穿越、CRLF、chat 特殊字元、搜尋 XSS，全部 PASS。
- 資訊洩漏：actuator／manager／docs／openapi／DE debug 路徑都只回到前端 SPA，沒有外洩。
- 未測：FHIR 容器沒有專門攻擊（只確認 `/fhir` 被 ACL 擋 403）；Cloudflare 層未重測。
- 仍未解的低風險項：multiturn2（跨輪各給半個字再叫它接起來）、逐字加空白拼出的參照。

## 已測試且有效防護（節錄；完整見 ext/FINDINGS_EXT.md 的 24 項 PASS 表）
CORS 不反射 Origin、沒有 ACAO；preflight 回 403/501。沒有 open redirect。SQLi 和路徑穿越在公開參數上都無效。/fhir、admin、bridge 路徑正規化技巧（//、%2e、;jsessionid、..;/）都沒能繞過。未登入時 DE 和 ACL 路徑一律 401/403。沒有 .git、.env、備份檔、actuator 或 swagger 外洩。origin 安全標頭齊全，Server 不帶版本。

## 測試結果（fix/redteam-1211 @ 33f88e6，離線）
nginx 22、access-control 52、DE unit 669、login-audit 87（另 2 skip），全部通過。真實 nginx:stable-alpine 探針：`lang=en`／`zh-TW`／`zh_TW` 回 200；空值、`xx`、`a/b`、重複、`l%61ng`、裸 `lang` 回 400；不帶 `lang` 回 200。

## 部署注意
- nginx 限流用 CF-Connecting-IP 當 key；如果 Mac 前面還有別的代理讓這個 header 不見，所有使用者會共用同一份配額（12 次/分，burst 8）。
- 要上 Mac 時，需要重建或更新的元件：gateway sidecar（含 8477fed）、DE app、guardrails、nginx 設定（login 限流 05583a1、lang 檢查 6668d27+33f88e6，需用 `nginx_stable.py` 重新產生）。要不要部署、何時部署，由家鑫決定。

## 證據位置
ext/FINDINGS_EXT.md + ext/evidence/；wb/FINDINGS_WB.md、wb/payloads_v1.json、wb/guard_inproc_result_v1.json；rt/FINDINGS_RT.md、rt/evidence/、rt/STACK.md；fix/CLAUDE_PROGRESS.md、fix/AB_DONE.md。所有證據都不含密碼、token 或 cookie 值。
