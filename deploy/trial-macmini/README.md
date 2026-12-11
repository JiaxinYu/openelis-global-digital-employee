# AST.AI 試用站（Mac mini 版，deploy/trial-macmini）

這是 Mac mini 上目前實際在跑的試用站設定（2026-12-08 從 Mac mini `~/astai-trial/` 唯讀取回後整理），
公開網址 **https://trial.astai.me**（固定；Cloudflare named tunnel「astai-trial」）。

- 完整 OpenELIS Global（官方 amd64 映像，Apple Silicon 上經 Rosetta）＋ 數位員工（arm64 原生 build，接 Azure OpenAI）
- `cloudflared` 容器跑 named tunnel，轉到容器內的 `front-proxy`（`front_proxy.mjs`）
- launchd（`pro.astai.trial.plist`）在登入後自動執行 `start.sh` 並每 60 秒監看
- **只放合成資料**；Azure 沒有 BAA，簽 BAA 之前不可放真實病歷

## 與 Mac mini 上的實際檔案差異（整理時的調整）

| 項目 | 說明 |
| :--- | :--- |
| 共用檔案改用 repo 相對路徑 | 數位員工原始碼：`../../services/digital-employee`（Mac 上叫 `./de-service`，內容與 repo 相同）；`de_bridge.py`、`nginx-full.conf` 用 `../trial-full/`；certs 腳本、`volume/*` 用 `../../scripts/certs/`、`../../volume/` |
| Google OAuth sidecar | **未收錄**。Mac 上 `google-auth` 服務在 compose 內，但 GOOGLE_CLIENT_ID／SECRET 未設定，服務端 `enabled=false`，登入頁不會出現 Google 按鈕（家鑫：先不做 OAuth）。nginx 用 `../trial-full/nginx-full.conf`（沒有 `/auth/google/` 區塊） |
| Cloudflare tunnel | `cloudflared/config.yml.example` 的 tunnel id 以 `<TUNNEL_ID>` 取代；tunnel credentials json **不在 repo** |
| 登入頁聲明移除 | `hide_login_notice.sh` 重現 Mac 上注入 `fe-dist/index.html` 的隱藏 script（見下） |

## 檔案

| 檔案 | 用途 |
| :--- | :--- |
| `compose.mac.yml` | compose 專案 `oe-full`（certs、db、webapp、fhir、frontend、proxy、digital-employee migrate/api、de-bridge、front-proxy、cloudflared） |
| `start.sh` | 啟動（冪等）。第一次從 `db/clinlims.dump` 匯入合成資料；之後寫入 `logs/current_url.txt`，進入監看迴圈（公開網址連續 5 次失敗或 cloudflared 掉線就重開 cloudflared，網址不變）。`./start.sh --once` 啟動後就結束 |
| `stop.sh` | 停止（保留資料 volume）；`--purge` 連資料一起刪，下次啟動重新匯入 dump |
| `front_proxy.mjs` | 容器內的對外入口（支援 `FULL_OE_HOST`／`FULL_FRONT_HOST`，對上游要求 identity 並在需要時解壓，SSE `/notifications/stream` 回 204） |
| `cloudflared/config.yml.example` | named tunnel 設定範本（tunnel id 佔位） |
| `pro.astai.trial.plist` | launchd 設定（`__HOME__` 換成使用者家目錄） |
| `hide_login_notice.sh` | 在 `fe-dist/index.html` 注入隱藏登入頁聲明的 script |
| `.env.example` | 環境變數範本（機密留佔位） |

## 準備（Mac mini，OrbStack）

```bash
cd deploy/trial-macmini
cp .env.example .env            # 填隨機密碼；Azure 金鑰不放 .env
mkdir -p secrets
# secrets/initial-admin-password、secrets/common.properties、secrets/llm_api_key（Azure OpenAI 金鑰）各自放本地檔案，不進 git
cp cloudflared/config.yml.example cloudflared/config.yml   # 把 <TUNNEL_ID> 換成實際 tunnel id
# 把 cloudflared tunnel 的 credentials 檔 <TUNNEL_ID>.json 放到 cloudflared/（權限 600，不進 git）
# 合成資料：從既有 oe-full DB 匯出 pg_dump 放到 db/clinlims.dump，並準備 db/roles.sql（角色）
# 前端：在 repo frontend/ build 數位員工 widget 版 dist，放到 fe-dist/
./hide_login_notice.sh
```

## 啟停

```bash
./start.sh --once     # 手動啟動
./stop.sh             # 停止，保留資料
```

launchd 自動啟動：把 `pro.astai.trial.plist` 的 `__HOME__` 換成家目錄後放到 `~/Library/LaunchAgents/`，
`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/pro.astai.trial.plist`。

## 限制

- 雲端通道 credentials、Azure 金鑰、DB 密碼都只在 Mac mini 本地，不在 repo。
- `db/clinlims.dump` 不在 repo（體積大）；需要時從既有合成 DB 重新匯出。

## 受信任 proxy：CF-Connecting-IP（OWC3-03）

- 路徑：Cloudflare → `cloudflared` → `front-proxy` → origin nginx。nginx 看到的連線對端是 **front-proxy 容器**（`compose.mac.yml` 固定為 `172.20.9.50`）。
- 登入（`POST /ValidateLogin`）與聊天（`POST …/digital-employee/chat`）的每來源限流，**只在對端是受信任 proxy 時才採信 `CF-Connecting-IP`**；其他連線一律以實際對端位址計數，轉換標頭換不到新額度。
- **預設不信任任何 proxy**（不再是「所有私網」）。要信任 tunnel，產生 nginx 設定時明確設定：`NGX_TRUSTED_PROXIES=172.20.9.50`（別名 `DE_TRUSTED_PROXY_CIDRS`；逗號分隔多個；
  只接受確切位址或小範圍 CIDR，`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`0.0.0.0/0` 這類整段私網會被拒絕並 `STOP`）。
  **沒設定時**，經 tunnel 進來的所有使用者會共用 front-proxy 的位址作為限流 key（保守，但會互相影響額度）；因此 Mac 部署請務必設定上面的值。
- 位址若改動（換 subnet／換 front-proxy 位址），`compose.mac.yml` 的 `ipv4_address` 與 `NGX_TRUSTED_PROXIES` 要同步。

## 管理者延遲＋第二因子 TOTP（OWC3-04 / MFA）— Mac mini 套用步驟

預設 `ACL_MFA=off`：只更新程式不會改變行為，確認金鑰與 nginx 都就緒後再開。以下指令相容 bash 3.2（不用 `tail --pid`、不用 GNU 專屬參數）。

1. 取得程式：`git fetch origin && git checkout fix/mfa-1211`（或把該分支的 `deploy/access-control`、`deploy/trial-full/nginx-stable`、`services/digital-employee/app` 同步到 Mac）。
2. 環境變數：把 `deploy/access-control/mfa_env_snippet.txt` 的內容（`ACL_ADMIN_DELAY*`、`ACL_MFA*`，皆為佔位）貼進 Mac 的 compose `.env`／acl env 檔，**不要提交真實值**。
3. 產生金鑰（只印 `set`）：`bash deploy/trial-full/gen_mfa_key.sh <Mac 的 env 檔>`；備份該 env 檔（遺失金鑰＝所有已註冊的 TOTP 秘密無法解密，需 `reset_mfa.sh` 重設）。
4. sidecar 映像：sidecar 需要 `cryptography` 與 `segno`。Mac 有網路時 `docker compose ... build access-gateway` 會自動 `pip install`；離線則用已含這兩個套件的 `ACL_BASE_IMAGE`。建置後驗證：`docker exec <access-gateway> python -c 'import cryptography, segno; print("ok")'`。
5. nginx：重新產生設定（`deploy/trial-full/nginx-stable`，沿用 `NGX_TRUSTED_PROXIES=172.20.9.50`），確認有 `location ^~ /api/OpenELIS-Global/gw-mfa`，`docker exec <proxy> nginx -t && docker exec <proxy> nginx -s reload`。
6. 前端：`bash deploy/access-control/scripts/install_mfa_redirect.sh install <fe-dist 路徑>`（可用 `remove` 還原；會留下 `index.html.mfa.bak`）。
7. 重建並啟動 gateway：`docker compose <既有 -f 清單> up -d --no-deps --force-recreate access-gateway`；compose 檔需用本分支的 `compose.acl.yml`／`compose.loginaudit.yml`（已傳遞新變數）。
8. 開啟：env 設 `ACL_MFA=on` 後再 `--force-recreate access-gateway`。管理者第一次登入會看到註冊畫面；DEMO 帳號不受影響。
9. 遺失手機：`bash deploy/access-control/scripts/reset_mfa.sh <login>`。回復：`ACL_MFA=off` 並重建 gateway 即可停用（狀態檔留在 /audit，之後再開仍有效）。
