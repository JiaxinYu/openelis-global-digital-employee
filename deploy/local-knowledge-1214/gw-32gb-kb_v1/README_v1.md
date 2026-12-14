# gw-32gb-kb_v1 — 閘道 kb_v1（32GB Mac mini，local-knowledge-1214）

`mg_gateway_kb_v1.py` 是 `medgemma-switch-1214/gw-32gb_v1/mg_gateway_v1.py` 的**複本加擴充**（`--version` 印出
`mg-gateway kb_v1 (local-knowledge-1214)`）。stdlib only，Python 3.7+（macOS `/usr/bin/python3` 3.9、oMLX 內附 CPython 3.11 皆可）。
**v1 檔案與 `apply-gw_v1.sh` 都沒有改動**；本目錄只提供新程式與手動切換說明。本文件中的指令**沒有被執行過**（只在 Linux 開發機上以 localhost 假服務測試）。

數字來源：埠號、位址、模型名稱、上限值取自本次任務說明（2026-12-14）與程式本身；oMLX 行為未實測者標「未確認」。

## 1. 與 v1 的差異
| 項目 | v1 | kb_v1 |
|---|---|---|
| `GET /v1/models`、`POST /v1/chat/completions`、`GET /health-lite` | 有 | **完全相同**（驗證、模型固定、`max_tokens` ≤ 1024、1 個進行中 + 3 個排隊 ≤ 25 秒、80 秒 → 504、bind 限制、log 格式） |
| `POST /v1/embeddings` → oMLX | 無 | 只在 `--enable-embeddings` 時開啟 |
| `POST /v1/rerank` → oMLX | 無 | 只在 `--enable-rerank` 時開啟 |
| `POST /v1/kb/search`、`GET /v1/kb/meta` → 本機 KB 服務 `127.0.0.1:11713` | 無 | 只在 `--enable-kb` 時開啟 |
| `/health-lite` | `{"ok":true,"upstream":bool}` | 不加旗標時相同；`--enable-kb` 時多一個 `"kb": bool`（只有可達與否） |

**沒開旗標的路由 = 404 `{"error":{"code":"not_found"}}`，和不存在的路徑一模一樣**，log 裡也記成 `other`。不帶任何新旗標啟動 kb_v1，對外行為等同 v1。

## 2. 新路由的 HTTP 合約（全部先驗 `Authorization: Bearer <key>`，錯誤一律 401 `unauthorized`）
共通：需要 `Content-Length`（否則 411 `length_required`）；body 超過上限 413 `body_too_large`；不是 JSON 400 `bad_json`；不是 JSON 物件 400 `bad_request`；方法不對 405 `method_not_allowed`（附 `Allow`）。字元數 = JSON 解碼後的 Python 字串長度。

**`POST /v1/embeddings`**（body ≤ 512 KB）
- `input`：字串，或 1–64 個字串的陣列；每個非空白、≤ 8000 字元。錯誤碼：`bad_input`（缺、型別錯、空、token 陣列）、`too_many_inputs`、`input_too_long`。
- `encoding_format`：可省略；只接受 `"float"`，否則 `bad_encoding_format`。
- `dimensions`：可省略；整數 1–8192，否則 `bad_dimensions`。
- 轉給 oMLX 的只有 `model`（**強制為 `--embed-model`**）、`input`、`encoding_format`、`dimensions`；其他欄位丟棄。

**`POST /v1/rerank`**（Cohere/Jina 格式，body ≤ 1 MB）
- `query`：非空白、≤ 2000 字元（`bad_query` / `query_too_long`）。
- `documents`：1–50 個；每個是字串或 `{"text": 字串}`（物件會被轉成字串），非空白、≤ 4000 字元（`bad_documents` / `too_many_documents` / `document_too_long`）。
- `top_n`：可省略；整數 1–50（`bad_top_n`）。
- 轉出：`{model（強制 --rerank-model）, query, documents: [字串], top_n?}`。

**`POST /v1/kb/search`**（body ≤ 16 KB）
- `query`：非空白、≤ 300 字元（`bad_query` / `query_too_long`）。
- `doc_id`、`edition`：可省略；非空白字串 ≤ 64 字元（`bad_doc_id` / `bad_edition`）。`null` 視同省略。
- `top_k`：可省略；整數 1–8（`bad_top_k`）。
- 其他欄位全部丟棄；轉給 `--kb-upstream` 的 `/v1/kb/search`。**不帶任何 Authorization 標頭**給 KB 服務（閘道金鑰與 oMLX 金鑰都不外傳）。

**`GET /v1/kb/meta`** → KB 服務 `/v1/kb/meta`。

**上游回應的處理（三種新路由相同）**
- 200 且是 JSON → 解析後重新序列化再回傳（內容不改）；200 但不是 JSON → 502 `upstream_bad_reply`；回應 > 16 MB → 502 `upstream_bad_reply`。
- 4xx → 相同狀態碼，body 固定為 `{"error":{"code":"upstream_error"}}`；例外：上游 401／407 → 502（避免被誤認為閘道金鑰錯）。
- 5xx 或其他 → 502 `upstream_error`。**上游的錯誤內容一律不轉傳。**
- 連不上 → 502 `upstream_unavailable`；超過 `--aux-timeout`（預設 15 秒，整段交換的總時限）→ 504 `upstream_timeout`。

**排隊（aux gate，和對話分開）**：embeddings／rerank／kb 共用一個獨立的小閘：同時 2 個進行中、最多 4 個等待、每個最多等 10 秒，否則 429 `{"error":{"code":"busy"}}` + `Retry-After: 2`。設計理由：對話會佔住對話閘最長 80 秒，若共用，KB 查詢會被一次生成卡住。**注意：oMLX 本身是否會把 embedding／rerank 排在正在進行的生成後面，未確認**；若是，實際延遲仍可能變長（`--aux-timeout` 會把它限制成 504）。

**log**：每個請求一行（時間、peer、方法、路徑、狀態、毫秒、位元組數）；路徑只會是「已開啟的路由」或 `other`；不記 body、標頭、金鑰、查詢字串。

## 3. 旗標
v1 原有：`--bind 100.80.13.64`、`--port 11712`、`--upstream http://127.0.0.1:11711`、`--upstream-key-file`、`--key-file ~/astai-medgemma-gw/gw.key`、`--model medgemma-2-26B-A4B-it-4bit`、`--max-body 262144`、`--max-tokens 1024`、`--max-queue 3`、`--queue-wait 25`、`--upstream-timeout 80`、`--pid-file`、`--log-file`、`--self-test`、`--smoke [--chat]`、`--url`、`--fingerprint`、`--version`。

新增：
- `--enable-embeddings`、`--enable-rerank`、`--enable-kb`（預設全關）
- `--embed-model`（預設 `Qwen3-Embedding-0.6B-4bit-DWQ`）、`--rerank-model`（預設 `Qwen3-Reranker-0.6B-4bit`）— **兩個預設值都是佔位名稱，oMLX 實際的模型 id 未確認**；請先用 `verify-32gb_v1/verify_omlx_kb_v1.sh` 或 `GET /v1/models` 確認後再填。
- `--kb-upstream http://127.0.0.1:11713`（只接受 loopback 的 http，否則啟動失敗，結束碼 2）
- `--aux-slots 2`、`--aux-max-queue 4`、`--aux-queue-wait 10`、`--aux-timeout 15`
- smoke 追加：`--kb`（meta 200、合成查詢 200 且 status ok|empty、301 字元 → 400、未驗證 → 401）、`--embed`（合成句子 200 有向量、65 筆 → 400）、`--rerank`（合成段落 200 有 results）

## 4. 手動切換（v1 → kb_v1）— 只列指令，本包不會自動執行
前提：KB 服務已在 `127.0.0.1:11713` 執行（由負責人提供，不在本包）；oMLX 照舊在 `127.0.0.1:11711`。全部在 32GB Mac 上、用 `/bin/bash`：
```bash
# 0) 放程式（600）並自我測試（只用 127.0.0.1 隨機埠與暫時金鑰，不碰 oMLX／KB）
cp mg_gateway_kb_v1.py ~/astai-medgemma-gw/mg_gateway_kb_v1.py && chmod 600 ~/astai-medgemma-gw/mg_gateway_kb_v1.py
/usr/bin/python3 -I ~/astai-medgemma-gw/mg_gateway_kb_v1.py --self-test          # 最後一行應為 SELF-TEST OK

# 1) 停 v1（既有腳本；只殺命令列確實是 mg_gateway_v1.py 的行程）
/bin/bash ~/astai-medgemma-gw/stop-gw_v1.sh                                       # 應見 PASS port 11712 closed

# 2) 啟動 kb_v1（另用自己的 pid 檔與 log，不和 v1 的 mg_gateway.pid 混用）
nohup /usr/bin/python3 -I ~/astai-medgemma-gw/mg_gateway_kb_v1.py --bind 100.80.13.64 --port 11712 \
  --upstream http://127.0.0.1:11711 --key-file ~/astai-medgemma-gw/gw.key --model medgemma-2-26B-A4B-it-4bit \
  --enable-kb --kb-upstream http://127.0.0.1:11713 \
  --pid-file ~/astai-medgemma-gw/run/mg_gateway_kb.pid --log-file ~/astai-medgemma-gw/logs/mg_gateway_kb.log \
  >> ~/astai-medgemma-gw/logs/mg_gateway_kb.out 2>&1 < /dev/null &
#    embeddings / rerank 要經閘道給別台用時才加 --enable-embeddings / --enable-rerank（加上已確認的 --embed-model / --rerank-model）

# 3) 驗證（金鑰由 python 從檔案讀，不出現在命令列）
/usr/bin/python3 -I ~/astai-medgemma-gw/mg_gateway_kb_v1.py --smoke --chat --kb --url http://100.80.13.64:11712 --key-file ~/astai-medgemma-gw/gw.key
tail -n 5 ~/astai-medgemma-gw/logs/mg_gateway_kb.out                              # 啟動行：版本、金鑰指紋、opt-in routes: kb
```
16GB 端不用改金鑰：KB 查詢用同一把 `gw.key`（同一個 Bearer）。

## 5. 回復（rollback = 停 kb_v1、再啟動 v1）
```bash
P="$(cat ~/astai-medgemma-gw/run/mg_gateway_kb.pid)"; ps -p "$P" -o command= | grep -q 'mg_gateway_kb_v1\.py' && kill -TERM "$P"
rm -f ~/astai-medgemma-gw/run/mg_gateway_kb.pid
/bin/bash ~/deploy-medgemma-gw_v1/apply-gw_v1.sh        # 原 v1 套件：重新安裝並啟動 v1，最後 RESULT: OK
```
（`stop-gw_v1.sh` 只認得 `mg_gateway_v1.py`，**不會**停掉 kb_v1，所以停 kb_v1 用上面第一行。若 `~/deploy-medgemma-gw_v1` 已不在，可用 `apply-gw_v1.sh` 第 72 行同樣的 nohup 指令手動啟動 `mg_gateway_v1.py`。）重開機後 kb_v1 不會自己起來（nohup，非 launchd），同 v1。

## 6. 資安備註
- 驗證、bind 限制、固定時間比對、log 不含內容——全部沿用 v1 程式碼，未改動。
- 新路由預設關閉；只開需要的（建議只開 `--enable-kb`）。
- KB 服務與 oMLX 必須是本機 loopback http（程式強制）；KB 服務不會收到任何金鑰。
- 授權的指引全文**留在 32GB Mac**；閘道只轉送查詢結果（KB 服務決定回傳多少文字，閘道不改內容）。查詢字串由 DE 端負責去識別化，**查詢中不得含病人資料**；閘道 log 不記查詢內容。
- 上游錯誤細節不轉傳；非 JSON 回應不轉傳。
- 同一把金鑰可同時用對話與 KB；若要分開權限，需另案（未實作）。
- Tailscale ACL 建議同 v1（只允許 16GB Mac 連 `100.80.13.64:11712`）。

## 7. 未確認事項
- oMLX 0.8.5 是否提供 `/v1/embeddings`、`/v1/rerank`，以及實際模型 id：用 `../verify-32gb_v1/verify_omlx_kb_v1.sh` 確認。
- oMLX 是否會把 embedding／rerank 排在生成之後。
- 32GB 上同時載入 MedGemma 與嵌入／重排模型的記憶體餘裕（verify 腳本第 4 步量測）。
