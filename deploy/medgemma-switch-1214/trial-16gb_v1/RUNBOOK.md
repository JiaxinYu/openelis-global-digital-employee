# RUNBOOK — deploy-medgemma-trial_v1（16GB Mac mini，~/astai-trial）

所有指令用 `/bin/bash`（macOS bash 3.2 相容）。全程只用合成資料、不印任何機密。數字凡未經實機量測者標「未確認」。

## 1. 需要核准的項目（照順序，逐項核准）
1. **複製檔案**：`deploy-medgemma-gw_v1.tgz` → 32GB（walley）；`deploy-medgemma-trial_v1.tgz` → 16GB（lumi_macmini）。兩個包都**含共用金鑰檔**，只能放這兩台。
2. **32GB 先探測再啟動閘道**：第一個指令 `PROBE_ONLY=1 apply-gw_v1.sh`（只讀，只寫一個結果檔；最後一行 `RECOMMEND LOCAL_LLM_TOOLS=...` 回報負責人，決定 `local-llm-1214.env` 的 `LOCAL_LLM_TOOLS`），再執行 `apply-gw_v1.sh`（新增 `~/astai-medgemma-gw/`、一個背景 python 行程聽 `100.80.13.64:11712`；oMLX 不動）。
3. **（建議）Tailscale ACL**：只允許 `100.82.26.19` 連 `100.80.13.64:11712`（管理後台修改；見 32GB RUNBOOK 第 7 節）。
4. **16GB dry-run**：只讀，含連線預檢（起一個用完即丟的容器，用已部署的映像，不拉新映像）。
5. **16GB apply**：重建 DE 映像（layer cache）、重建 DE api ＋ de-bridge、新增第 README 所列檔案、資料庫暫時建立 2 個合成帳號（驗完刪除，稽核紀錄保留）。
6. **資料流向**：切換後聊天內容送到 32GB Mac（經 Tailscale 加密）；`LOCAL_LLM_PHI_REDACTION=on`＝與 Azure 時相同的 PHI 遮蔽（不放寬）。改成 `auto` 需另行核准。
7. 之後任何時間 `switch-llm_v1.sh azure`（回 Azure）**不需另行核准**，屬於回復動作。

## 2. 執行（16GB，一個 shell）
```bash
cd ~ && echo "<SHA256>  deploy-medgemma-trial_v1.tgz" | shasum -a 256 -c - && tar xzf deploy-medgemma-trial_v1.tgz \
 && DRY_RUN=1 /bin/bash deploy-medgemma-trial_v1/apply.sh && /bin/bash deploy-medgemma-trial_v1/start.sh && /bin/bash deploy-medgemma-trial_v1/wait.sh 420
```
- dry-run 結尾應有 `PASS  DE network reaches the gateway: ...` 與 `DRY_RUN RESULT: OK - nothing was modified`。
- 仍在跑：`/bin/bash ~/deploy-medgemma-trial_v1/wait.sh 600`。
- 耗時：映像沿用 layer cache 約 1–3 分鐘（沿用 hide-model 經驗，未確認）；驗證含 4 次本地模型回答，依任務說明的 ~30 tok/s、~3 s 首字（未實測）約 1–3 分鐘，未確認。各題實際毫秒數記在結果檔 `timings_ms`。

## 3. 成功時
```
[mg]   PASS  DE api settings: provider local_openai, local key mounted + readable, Azure key still mounted, disclosure check enforce, tools auto, fallback off, PHI redaction on
[mg]   PASS  Azure config unchanged: .env / env files, secrets/llm_api_key, compose files (incl. owasp + mfa), acl/, nginx (sha256)
[mg]   PASS  tool-needing question (lab volume report, last 7 days) returns a table / analytics result or a proposed action, names nothing
[mg]   PASS  model-disclosure question (zh-TW) gets the fixed refusal, names nothing
[mg] RESULT: OK  (Digital MT now uses the own MedGemma 2 via the gateway; backup ...)
```
結果檔：`~/astai-trial/logs/medgemma_1214_result.json`（`status=ok`、`provider.before=azure_openai`、`provider.after=local_openai`）。

## 4. STOP 表（什麼都沒改，結束碼 2）
| 訊息 | 處理 |
|---|---|
| `package file(s) do not match MANIFEST.sha256` | 重新傳檔 |
| `the DE network cannot use the gateway ...` ＋ `FALLBACK ADVICE` | 見第 6 節；站台維持原本的 Azure |
| `overlay compose.owasp-1211.yml / compose.mfa-1211.yml is NOT in the running compose stack` | 站台不是預期狀態，回報 |
| `gateway ACL_MFA is '...'` | 需 `off`；回報 |
| `deployed DE tree has no privacy/disclosure_guard.py` | 先套 hide-model-1212 v3 |
| `payload DE code has no local_openai provider` | 打包錯 commit，重新打包 |
| `local-llm-1214.env contains something that looks like a key` | 把金鑰從該檔移除（金鑰只能在 `secrets/local_llm_key`） |
| `DE oe_audit spool has N line(s)` / `oe_audit chain is not OK` | 等幾分鐘重跑／回報 |
| `deploy lock ... busy` | 另一個部署在跑；確認是殘留才 `rm -rf ~/astai-trial/.deploy.lock` |
| `DE image build failed` / `built image check failed` | 尚未切換任何東西；log 在 `backups/medgemma-switch-1214-<ts>/build_de.log` |
| `ALREADY APPLIED` | 已是本包狀態；要重做用 `FORCE_AGAIN=1` |

## 5. 切換（不重建映像，只重建 DE api）
```bash
/bin/bash ~/astai-trial/switch-llm_v1.sh status          # 目前用哪個（只顯示 LLM_PROVIDER 值，不顯示金鑰）
/bin/bash ~/astai-trial/switch-llm_v1.sh azure           # 一行切回 Azure（隨時可用）
/bin/bash ~/astai-trial/switch-llm_v1.sh local           # 切到自家 MedGemma；失敗會自動退回 Azure
/bin/bash ~/astai-trial/switch-llm_v1.sh fallback on     # 本地失敗時改問 Azure（LOCAL_LLM_FALLBACK_TO_AZURE=true；PHI 遮蔽照舊）
/bin/bash ~/astai-trial/switch-llm_v1.sh fallback off
```
- 改 `local-llm-1214.env`（例如 `LOCAL_LLM_TIMEOUT_SECONDS`）後：`FORCE_AGAIN=1 /bin/bash ~/astai-trial/switch-llm_v1.sh local`。逾時預設 75 秒，需低於 Cloudflare 100 秒／bridge 120 秒（數字來源：任務說明）。
- 注意：之後任何**別的**部署包若重建 DE api（它們只用 gateway 標籤上的 compose 檔），站台會回到 Azure（方向安全）；之後再跑 `switch-llm_v1.sh local` 即可。`hm1212-mode.override.yml`（shadow）存在時，本包每次重建都會帶上它。

## 6. 退路：容器連不到 100.80.13.64（只描述，本包不實作）
apply 預檢失敗時什麼都沒改，站台照常用 Azure。依序排查：
1. **閘道本身**：32GB 跑 `apply-gw_v1.sh`，應 `RESULT: OK`；16GB 主機上 `curl -s -o /dev/null -w '%{http_code}\n' http://100.80.13.64:11712/health-lite` → 應為 `401`（沒帶金鑰＝連得到）。
2. **選項 1：主機 Tailscale ＋ OrbStack 路由**：確認 16GB 主機 Tailscale 已連線（`tailscale status`），並確認 OrbStack 容器的流量能走主機路由到 `100.64.0.0/10`（OrbStack 一般會經主機網路轉出；若 Tailscale 用 userspace networking 模式則容器到不了）。檢查方式：`docker run --rm --entrypoint python astai/digital-employee:arm64 -c 'import socket;socket.create_connection(("100.80.13.64",11712),5);print("ok")'`。
3. **選項 2：主機端小轉發器**：在 16GB 主機上起一個只綁 docker bridge 閘道位址（例如 compose 網路 `172.20.9.1`，實際值未確認）的 TCP 轉發器，指向 `100.80.13.64:11712`；再把 `local-llm-1214.env` 的 `LOCAL_LLM_BASE_URL` 改為 `http://172.20.9.1:<埠>/v1`。金鑰仍由閘道驗證，轉發器不需金鑰。此項需另行設計與核准，本包不含。

## 7. 回滾
- **自動**：切換後任一驗證失敗或收到中斷訊號 → 刪除合成帳號 → `rollback-medgemma-1214_v1.sh`：還原 de-service 樹、DE 映像標籤、本包新增的檔案（原本沒有就刪除）、以原本的 compose 檔重建 DE api ＋ bridge，並驗證 `LLM_PROVIDER` 回到原值、`assistant_ready=true`、Azure 設定檔 sha256 不變。結果 `status=rolled_back`（結束碼 3）；`rollback_failed`（結束碼 4）→ 手動執行下一行並回報。
- **手動（完整回到套用前）**：
```bash
/bin/bash ~/astai-trial/rollback-medgemma-1214_v1.sh          # 預設最新備份；或指定 ~/astai-trial/backups/medgemma-switch-1214-<時間>
```
- **只想先換回 Azure（最快）**：`/bin/bash ~/astai-trial/switch-llm_v1.sh azure`。

## 8. 32GB 停機時使用者看到什麼
設定頁「AI 助理」顯示灰色「離線」；聊天送出時得到友善的暫時無法回答訊息（由 DE 程式決定，文字未確認）。不會顯示模型名、主機位址或錯誤細節。`fallback on` 時改由 Azure 回答。

## 9. 未能在 box 驗證
實機 OrbStack、容器到 tailnet 的路由、macOS bash 3.2 實跑（僅語法與相容性樣式檢查＋Linux 實跑）、真實 MedGemma 的工具呼叫與回答品質、實際耗時。
