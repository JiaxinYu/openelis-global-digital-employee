# deploy-medgemma-gw_v1（32GB Mac mini，使用者 walley）

在 32GB Mac mini 上啟動一個**有驗證的小型轉發閘道** `mg_gateway_v1.py`，讓 16GB 試營運機（數位醫檢師）經 Tailscale 使用本機的 MedGemma 2。操作步驟見 `RUNBOOK.md`，設計理由見上層 `NETWORK_DESIGN_v1.md`。

- **什麼跑在哪裡**
  - oMLX 0.8.5：照舊只聽 `127.0.0.1:11711`，**本包完全不碰**（不改設定、不改啟動腳本、不改 launchd）。
  - 閘道：`python3 ~/astai-medgemma-gw/mg_gateway_v1.py`，只聽 tailnet 位址 `100.80.13.64:11712`（拒絕 0.0.0.0／區網／公網位址），nohup 背景執行，pid 檔 `~/astai-medgemma-gw/run/mg_gateway.pid`。
- **閘道只做這些事**：`GET /v1/models`（只列設定的模型）、`POST /v1/chat/completions`（body ≤ 256 KB、`max_tokens` ≤ 1024、模型固定為 `medgemma-2-26B-A4B-it-4bit`）、`GET /health-lite`（只回 `{"ok":true,"upstream":true/false}`）。其他路徑 404／405。
- **驗證**：每個請求都要 `Authorization: Bearer <金鑰>`，以固定時間比對；錯誤一律 401，不透露原因。
- **排隊**：同時只處理 1 個對話，最多 3 個排隊、每個最多等 25 秒，超過回 429 `{"error":{"code":"busy"}}`；oMLX 80 秒沒回完回 504。
- **記錄**：每個請求一行（時間、來源 IP、路徑、狀態、毫秒、位元組數）；**不記內容、不記標頭、不記金鑰**。
- **金鑰**：只存在兩個 600 權限的檔案：這台的 `~/astai-medgemma-gw/gw.key`、16GB 的 `~/astai-trial/secrets/local_llm_key`。畫面上只會出現指紋（sha256 前 8 碼）。
- **第一個指令（一次複製、一次執行）**：`PROBE_ONLY=1 /bin/bash deploy-medgemma-gw_v1/apply-gw_v1.sh` — `probe-caps_v1.py` 只讀探測 oMLX 是否支援原生工具呼叫、JSON 文字工具協定、串流，並記錄速度；只寫 `~/astai-medgemma-gw/run/probe_caps_<時間>.json`，最後一行 `RECOMMEND LOCAL_LLM_TOOLS=<native|prompt|auto>`。正式 apply 也把它當第一步（`SKIP_PROBE=1` 略過），結果只供參考、不擋安裝。
- **檔案**：`probe-caps_v1.py`、`apply-gw_v1.sh`（`DRY_RUN=1` 只讀預檢）、`stop-gw_v1.sh`、`rollback-gw_v1.sh`、`mg_gateway_v1.py`（也可 `--self-test`）、`secret/gw.key`（打包時放入）、`MANIFEST.sha256`、`VERSION`。
