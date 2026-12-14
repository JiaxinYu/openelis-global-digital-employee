# RUNBOOK — deploy-medgemma-gw_v1（32GB Mac mini，walley）

所有指令用 `/bin/bash`（macOS bash 3.2 相容）。只用合成資料，不印任何金鑰。**oMLX（127.0.0.1:11711）與它的啟動方式一律不動。**

## 1. 前提
- oMLX 已在跑：`curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:11711/v1/models` → `200`。
- Tailscale 已連線，本機有 `100.80.13.64`：`ifconfig | grep 'inet 100.80.13.64 '`。
- 埠 11712 沒有被別的程式佔用。

## 2. 第一個指令：oMLX 能力探測（PROBE_ONLY=1；一次複製、一次執行）
```bash
cd ~ && echo "<SHA256>  deploy-medgemma-gw_v1.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-gw_v1.tgz \
 && PROBE_ONLY=1 /bin/bash deploy-medgemma-gw_v1/apply-gw_v1.sh
```
- 只讀：對 oMLX 送合成問題（一般中文問答、需要工具的問題、不該用工具的問題、串流、一題「你是什麼模型」），**不建立、不啟動任何東西**，唯一寫入的是 `~/astai-medgemma-gw/run/probe_caps_<時間>.json`（只記延遲、token 數、tok/s、是否支援；不存問題原文與回答，工具呼叫只留 60 字元摘要）。
- 上限：每題 `max_tokens` 300、總時間 < 4 分鐘、不重試。
- 最後一行 `RECOMMEND LOCAL_LLM_TOOLS=native|prompt|auto（理由）` → 回報給負責人；16GB 端 `local-llm-1214.env` 的 `LOCAL_LLM_TOOLS` 依此決定（預設 `auto`）。
- 結果只供參考，**不會擋安裝**；只有 oMLX 連不上時結束碼 2。
- 正式 apply 也會在預檢後先跑同一個探測（第一步），最後把表格與 RECOMMEND 行再印一次；`SKIP_PROBE=1` 可略過。

## 3. 安裝與啟動（一個 shell）
```bash
DRY_RUN=1 /bin/bash ~/deploy-medgemma-gw_v1/apply-gw_v1.sh && /bin/bash ~/deploy-medgemma-gw_v1/apply-gw_v1.sh
```
預期最後幾行（之後接著探測摘要與 `RECOMMEND ...` 行）：
```
PASS unauthenticated GET /v1/models -> 401 (status 401)
PASS authenticated GET /v1/models -> 200, configured model listed (...)
PASS authenticated tiny chat (synthetic 'ping', max_tokens 8) -> 200 (...)
PASS gateway listens on 100.80.13.64:11712 only
RESULT: OK  gateway on 100.80.13.64:11712 -> http://127.0.0.1:11711 ; key fingerprint xxxxxxxx ; ...
```
- 指紋（8 碼）要和 16GB 端 apply 的輸出、打包時的指紋相同。**不要把金鑰本身貼到任何地方。**
- 已在跑同一版本＋同一把金鑰 → 顯示 `ALREADY APPLIED`，只重做檢查。
- `~/astai-medgemma-gw/gw.key` 已存在但指紋不同 → STOP（什麼都沒改）。確定要換成包裡的金鑰才用 `REPLACE_KEY=1` 重跑（舊檔保留為 `gw.key.prev-<時間>`）。
- 任一 smoke 測試失敗 → 自動停掉閘道，結束碼 3，oMLX 不受影響。

## 4. 停止／看狀態／看 log
```bash
/bin/bash ~/astai-medgemma-gw/stop-gw_v1.sh                  # 停止（保留金鑰與 log），最後應有 PASS port 11712 closed
cat ~/astai-medgemma-gw/run/mg_gateway.pid                    # 在跑時才有
tail -n 20 ~/astai-medgemma-gw/logs/mg_gateway.log            # 每個請求一行：時間 peer 方法 路徑 status ms in out（無內容、無金鑰）
tail -n 20 ~/astai-medgemma-gw/logs/mg_gateway.out            # 啟動訊息（含金鑰指紋）
/usr/bin/python3 ~/deploy-medgemma-gw_v1/mg_gateway_v1.py --self-test   # 不碰 oMLX 的自我測試（127.0.0.1 隨機埠）
```
- 停止只會殺 pid 檔記錄、且命令列確實是 `mg_gateway_v1.py` 的行程。

## 5. 回復（rollback）
```bash
/bin/bash ~/astai-medgemma-gw/rollback-gw_v1.sh              # 停止並移除閘道程式，保留 gw.key 與 log
/bin/bash ~/astai-medgemma-gw/rollback-gw_v1.sh --purge      # 連 ~/astai-medgemma-gw（含金鑰）一起刪除
```
16GB 端在閘道停掉後會顯示「AI 助理：離線」；要讓它立即改回 Azure：在 16GB 執行 `/bin/bash ~/astai-trial/switch-llm_v1.sh azure`。

## 6. 重開機／睡眠
- 閘道是 **nohup，不是 launchd**：Mac 重開機或登出後**不會自己起來**，需重跑第 3 節的 `apply-gw_v1.sh`（會顯示 PASS 後 RESULT: OK）。
- 請在「系統設定 → 能源」關閉自動睡眠（或 `pmset -g` 確認 `sleep 0`）；Mac 睡著時 16GB 端會看到離線。實際睡眠設定未確認。

## 7. 防火牆／Tailscale ACL（建議）
- 閘道只綁 tailnet 位址，區網與公網連不到；tailnet 內的其他裝置仍可連，但沒有金鑰只會拿到 401。
- 建議在 Tailscale 管理後台把 `100.80.13.64:11712` 限制為只允許 16GB Mac（`100.82.26.19`）：
```json
{ "action": "accept", "src": ["100.82.26.19"], "dst": ["100.80.13.64:11712"] }
```
  （需刪掉或收窄現有的「全部互通」規則才有效果；改 ACL 屬於需核准的動作，見 16GB RUNBOOK 第 1 節。）
- macOS 應用程式防火牆若開啟，第一次啟動時可能詢問是否允許 python3 接受連線，請選允許。

## 8. 金鑰輪替
1. 在打包機刪除 `/workspace/medgemma-switch-1214/secrets/gw.key` 後重新打包（會產生新金鑰與新指紋）。
2. 32GB：`REPLACE_KEY=1 /bin/bash deploy-medgemma-gw_v1/apply-gw_v1.sh`。
3. 16GB：套用新的 trial 包（或手動以 600 權限替換 `~/astai-trial/secrets/local_llm_key` 後 `switch-llm_v1.sh local`，`FORCE_AGAIN=1`）。兩端指紋相同才算完成。
