# deploy-medgemma-gw_v2（32GB Mac mini，使用者 walley）

與 v1 相同的有驗證閘道 `mg_gateway_v1.py`（程式未改），只改 `apply-gw_v2.sh` 選 python 的方式。操作步驟見 `RUNBOOK.md`，設計理由見上層 `NETWORK_DESIGN_v1.md`。

- **v2 修正**：這台沒有 Xcode Command Line Tools，`/usr/bin/python3` 只是 stub（一執行就跳安裝視窗），v1 預檢因此在 python3、tailnet 位址檢查、金鑰格式檢查三處失敗。v2 由 `py3-select_v2.sh` 自動選：
  1. 有設 `PY3` 就用它（例如 v1 時的 `PY3=~/astai-pkg/py3-omlx_v1.sh`）；
  2. 否則只有在 `xcode-select -p` 成功（CLT 已裝）時才用 `/usr/bin/python3`，且需 ≥ 3.8；**不會**執行 stub；
  3. 否則用 oMLX 自帶的 cpython-3.11（`~/astai-lisdisc-eval/omlx-app/oMLX.app/Contents/Resources/Python/cpython-3.11/bin/python3`），在本包目錄產生 `work/py3-omlx_v2.sh`（設 `PYTHONHOME`＝cpython-3.11 目錄）；
  4. 都沒有 → 立即 STOP，一行訊息說明兩條路（安裝 CLT，或設定 `PY3`）。
- 選到的 python 用於所有檢查、探測、smoke test，**也用來啟動閘道本身**。金鑰格式檢查去掉結尾換行後比對 64 個十六進位字元，只印 ok／指紋，不印金鑰。
- 閘道已在跑（v1 啟動、同一把金鑰、同一支程式）時，`apply-gw_v2.sh` 只做檢查（`ALREADY APPLIED`），不重啟。
- **檔案**：`apply-gw_v2.sh`、`py3-select_v2.sh`、`mg_gateway_v1.py`、`probe-caps_v1.py`、`stop-gw_v1.sh`、`rollback-gw_v1.sh`（後四者與 v1 相同）、`secret/gw.key`、`MANIFEST.sha256`、`VERSION`。
