# RUNBOOK — deploy-medgemma-gw_v2（32GB Mac mini，walley）

所有腳本用 `/bin/bash` 執行（從 zsh 貼上下列指令即可）。只用合成資料，不印任何金鑰。**oMLX（127.0.0.1:11711）與它的啟動方式一律不動。**

## 0. v2 改了什麼
- python3 自動選擇（見 README）：不再需要手動設 `PY3`；這台沒有 Xcode CLT 時會用 oMLX 自帶的 cpython-3.11，並在輸出第一個 PASS 行寫明用哪一個，例如 `PASS python3 3.11: oMLX bundled cpython ... via .../work/py3-omlx_v2.sh (PYTHONHOME=...)`。
- 兩者皆不可用時只會看到一行 `FAIL python3: ...`（說明：安裝 CLT 用 `xcode-select --install`，或以 `PY3=` 指定 python3 ≥ 3.8）與 `RESULT: STOP - nothing was changed`，結束碼 2。
- 閘道程式、金鑰、埠、綁定位址都與 v1 相同；閘道已在跑時只重做檢查。

## 1. 前提
- oMLX 已在跑：`curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:11711/v1/models` → `200`。
- Tailscale 已連線，本機有 `100.80.13.64`。

## 2. 執行（一行；閘道已在跑也可以重跑）
先把 `<SHA256>` 換成打包時印出的值：
```bash
cd ~ && echo "<SHA256>  deploy-medgemma-gw_v2.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-gw_v2.tgz && DRY_RUN=1 /bin/bash deploy-medgemma-gw_v2/apply-gw_v2.sh && /bin/bash deploy-medgemma-gw_v2/apply-gw_v2.sh
```
- 閘道已在跑（同一把金鑰）：應看到 `ALREADY APPLIED: gateway pid ... - re-checking only`，接著 smoke 測試 PASS。
- 第一次啟動：最後應有 `RESULT: OK  gateway on 100.80.13.64:11712 -> http://127.0.0.1:11711 ; key fingerprint xxxxxxxx ; ...`，指紋要與 16GB 端相同。
- 只想探測 oMLX 能力（只讀）：
```bash
PROBE_ONLY=1 /bin/bash ~/deploy-medgemma-gw_v2/apply-gw_v2.sh
```
- 想指定 python（例如沿用 v1 的包裝腳本）：
```bash
PY3="$HOME/astai-pkg/py3-omlx_v1.sh" /bin/bash ~/deploy-medgemma-gw_v2/apply-gw_v2.sh
```

## 3. 停止／回復
```bash
/bin/bash ~/astai-medgemma-gw/stop-gw_v1.sh
```
```bash
/bin/bash ~/astai-medgemma-gw/rollback-gw_v1.sh
```
- 停止只殺 pid 檔記錄、且命令列確實是 `mg_gateway_v1.py` 的行程；回復會停止並移除閘道程式（保留金鑰與 log；加 `--purge` 連金鑰一起刪）。
- 16GB 端要立即改回 Azure：在 16GB 執行 `/bin/bash ~/astai-trial/switch-llm_v2.sh azure`。

## 4. 重開機／睡眠
閘道是 nohup，不是 launchd：重開機或登出後需再跑第 2 節的 `apply-gw_v2.sh`（python 會自動選）。請關閉自動睡眠（實際設定未確認）。

## 5. 其他
Tailscale ACL 建議、金鑰輪替：同 v1 RUNBOOK 第 7、8 節（指令中的 `apply-gw_v1.sh` 改用 `apply-gw_v2.sh`，`switch-llm_v1.sh` 改用 `switch-llm_v2.sh`）。
