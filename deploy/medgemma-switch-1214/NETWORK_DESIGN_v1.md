# NETWORK_DESIGN_v1 — 16GB 試營運機 → 32GB MedGemma 2 的連線設計（medgemma-switch-1214）

數字來源：埠號、位址、模型、逾時、速度皆取自本次任務說明（2026-12-14）；未實測者標「未確認」。

## 1. 選定設計
```
16GB Mac（100.82.26.19）                     tailnet（WireGuard 加密）               32GB Mac（100.80.13.64）
 DE api 容器 ──HTTP + Bearer 金鑰──────────────────────────────────────────▶ mg_gateway_v1.py :11712（只綁 100.80.13.64）
 (LLM_PROVIDER=local_openai)                                                     └─▶ oMLX 127.0.0.1:11711（不變）
```
- **oMLX 留在 localhost**，前面放一個 stdlib-only 的驗證閘道，**只綁 tailnet 位址**（程式拒絕 0.0.0.0、`::`、區網與公網位址）。
- 兩層保護：Tailscale（WireGuard 加密＋裝置身分）＋閘道 Bearer 金鑰（固定時間比對，錯一律 401）。
- 閘道同時是**流量閥**：一次 1 個對話、最多 3 個排隊（各等 ≤ 25 秒，否則 429 busy）、body ≤ 256 KB、`max_tokens` ≤ 1024、模型固定、上游 80 秒逾時 → 504。DE 端另有自己的 75 秒逾時與佇列（`LOCAL_LLM_*`），兩者都低於 Cloudflare 100 秒／bridge 120 秒。
- 只開放 `GET /v1/models`、`POST /v1/chat/completions`、`GET /health-lite`。log 每請求一行，不含內容、標頭、金鑰。

## 2. 為什麼不直接讓 oMLX 綁 tailnet
- oMLX 0.8.5 是否支援 API 金鑰、能否強制驗證：未確認；直接綁出來等於 tailnet 內任何裝置都能無驗證使用模型、列出所有已載入模型與記憶體資訊。
- 需要改 oMLX 的啟動參數／設定（任務要求不得改動）；無頭（headless）執行下改錯不易發現。
- 無法加上排隊上限、body 上限、`max_tokens` 上限與不含內容的 log。

## 3. 為什麼暫不用 `tailscale serve`
- 需要啟用 HTTPS 憑證與 MagicDNS 名稱，多一組設定與憑證續期；容器內還要信任該憑證／解析 MagicDNS。
- 仍不提供應用層金鑰、排隊與上限，閘道一樣要寫。
- 多一個由 tailscaled 對外提供服務的面。之後若要 TLS，可在閘道前加 `tailscale serve --tcp` 或改 https，**不影響**現有設計。

## 4. 金鑰處理
- 在打包機用 `openssl rand -hex 32` **只產生一次**，存 `/workspace/medgemma-switch-1214/secrets/gw.key`（600，目錄 700，不在 repo 內）。
- 打包時複製成兩個 600 檔：32GB `~/astai-medgemma-gw/gw.key`、16GB `~/astai-trial/secrets/local_llm_key`（容器內唯讀掛載 `/run/secrets/local_llm_key`）。不進 env、不進命令列、不進 log；`local-llm-1214.env` 若出現疑似金鑰，apply／switch 會拒絕。
- 對外只用**指紋**＝金鑰 sha256 的前 8 個十六進位字元；比對兩端指紋即可確認一致。
- tarball 本身含金鑰：權限 600，只複製到這兩台。

## 5. 輪替
1. 刪除打包機上的 `secrets/gw.key`，重新打包 → 新金鑰、新指紋。
2. 32GB：`REPLACE_KEY=1 apply-gw_v1.sh`（舊鑰保留為 `gw.key.prev-<時間>`，確認完成後可刪）。此刻起 16GB 會拿到 401 → 助理顯示離線（或 `fallback on` 時改用 Azure）。
3. 16GB：套用新 trial 包（`FORCE_AGAIN=1`）。兩端指紋一致、驗證全過即完成。建議每 90 天或人員異動時輪替（週期為建議值）。

## 6. Tailscale ACL 建議
```json
{ "action": "accept", "src": ["100.82.26.19"], "dst": ["100.80.13.64:11712"] }
```
並移除／收窄「全部互通」規則，讓其他 tailnet 裝置連不到 11712。即使 ACL 未改，沒有金鑰也只得到 401。

## 7. 失敗模式
| 狀況 | 影響 | 處理 |
|---|---|---|
| 32GB 睡眠 | 連線逾時；DE 判定未就緒 | 關閉自動睡眠（能源設定；目前設定未確認） |
| 32GB 重開機／登出 | 閘道是 nohup、**不是 launchd**，不會自動起來 | 重跑 `apply-gw_v1.sh`（之後如需常駐，另案改 launchd，需核准） |
| oMLX 當掉／模型未載入 | `/health-lite` upstream=false，對話 502 | 重啟 oMLX（依既有方式；本包不管） |
| 同時多人使用 | 第 2–4 位排隊，第 5 位或等 >25 秒者 429 busy | DE 端顯示稍後再試；必要時 `fallback on` |
| 回答過長／太慢 | 75 秒 DE 逾時、80 秒閘道 504 | 調 `LOCAL_LLM_MAX_TOKENS`／`TIMEOUT` |
| 容器到不了 tailnet | apply 預檢 STOP，什麼都沒改 | 16GB RUNBOOK 第 6 節兩個選項 |
| Tailscale 斷線 | 同睡眠 | `tailscale status` 檢查兩端 |

## 8. 32GB 停機時使用者看到什麼
設定頁「AI 助理」灰色「離線」；聊天得到友善的暫時無法回答訊息（文字由 DE 程式決定，未確認）。**不顯示**模型名、主機位址、埠號或錯誤細節（hide-model 防護層照常生效）。`fallback on` 時由 Azure 接手，PHI 遮蔽照舊。

## 9. 殘餘風險
- tailnet 內被入侵且偷到金鑰的裝置可使用模型（受 ACL 與排隊限制）。
- 閘道明文 HTTP 僅在 WireGuard 隧道內；若有人改成綁區網位址會失去加密（程式已拒絕非 tailnet 位址）。
- 單機、單並行：32GB 故障即全面離線（除非 fallback on）。
- nohup 行程在重開機後不會自動恢復；需人工。
- 本地模型的工具呼叫能力與 PHI 處理品質未確認；遮蔽預設維持 on。

## 10. 能力探測（32GB 的第一步）
oMLX 的原生工具呼叫與串流支援事前無法驗證，所以 32GB 端的第一個指令是 `PROBE_ONLY=1 apply-gw_v1.sh`（`probe-caps_v1.py`，只讀、合成問題、`max_tokens` 300、< 4 分鐘、不重試）。它的 `RECOMMEND LOCAL_LLM_TOOLS=native|prompt|auto` 決定 16GB 端的 `LOCAL_LLM_TOOLS`：原生工具呼叫正確且反例不誤用 → `native`；只有 JSON 文字協定可用 → `prompt`；其他 → `auto`（預設）。探測結果不擋安裝。

## 11. 未來工具（Future tools；僅設計備註，本包不實作）
- DE 的 provider、prompt 模式的工具協定與輸出端防護都從 `app/llm/base.py` 的 `AGENT_TOOLS_SCHEMA` 取工具名稱（`local_openai.py` 的 `TOOL_NAMES`、`prompt_policy.py`、`disclosure_guard.py`）。因此之後若要加「網頁／文獻搜尋」工具，只需在 schema 多一筆定義＋一個受管控的 handler，閘道與本部署包不用改。
- handler 的必要護欄：對外連線只走 allow-list（例如指定的文獻資料庫網域，經既有 egress 管控）；查詢字串送出前做 PHI 檢查與遮蔽，**查詢中不得含病人資料**；結果當作不可信內容（間接 prompt injection 防護沿用既有 guardrails）；每次呼叫寫稽核；需要時走 HITL（人工確認）再送出；結果引用要附來源。
- 新工具名稱屬內部資訊，會自動被 `disclosure_guard` 視為不可對使用者揭露的名稱。
