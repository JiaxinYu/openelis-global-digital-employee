# AST.AI 試用站：台灣繁體中文（zh-TW）語系部署包 v2

只有合成資料的公開試用站（https://trial.astai.me）。本包**不重 build 前端、不改任何既有 assets 檔案、不重啟任何容器**。

## 用法（Mac mini）

```bash
cd ~ && tar xzf astai-zh-tw-locale-v2.tar.gz && cd zh-tw-locale-pkg
DRY_RUN=1 /bin/bash ./apply_zh_tw.sh     # 先看計畫與掃描結果（不取鎖、不改任何東西；會用 psql 唯讀查 DB）
/bin/bash ./apply_zh_tw.sh               # 套用
/bin/bash ./rollback_zh_tw.sh            # 還原（冪等；只移除本包的東西）
```

請用 `/bin/bash` 執行（macOS bash 3.2 + BSD 工具；腳本不需要 zsh）。可用環境變數：`ASTAI_ROOT`（預設 `~/astai-trial`）、`TARGET`、`BACKUP_ROOT`、`DEPLOY_LOCK`、`LOCK_RETRY_SEC`（15）、`LOCK_MAX_WAIT_SEC`（600）、`DB_CONTAINER`（`oe-full-db.openelis.org-1`）。

結束碼：`0` 成功或已套用；`2` 前置條件不符；`3` sha256 不符；`4` 事後檢查失敗（請 rollback）；`5` 取不到部署鎖（逾 600 秒，未做任何變更）。

## 包內做的事

1. **取部署鎖** `~/astai-trial/.deploy.lock`（mkdir 原子建立；被占用每 15 秒重試、最多 600 秒；只移除自己建立的鎖）。
2. 驗 `SHA256SUMS`；前置檢查（`fe-dist/index.html` 存在、有 `<meta charset`、有第一個 `<script type="module"`、DB 容器可 psql）。
3. 掃描 `fe-dist/assets/*.js` 內 `"./zh.json":…import(`./messages-zh-XXXX.js`)` 的所有 zh chunk 名稱（另保底加入 `messages-zh-BdqYCq7cn.js`、`messages-zh-BdqYCq7c.js`）。
4. 備份到 `~/astai-trial/backups/zh-tw-locale.<時間戳>/`（index.html 複本、`supported_locale` 與 `localization_value(locale='zh')` 現況匯出），並寫 `.last_zh_tw_backup`。
5. 複製新 chunk `assets/messages-zh_TW-<hash>.js`（新檔名；不覆寫任何既有檔，Cloudflare 對 `/assets/*` 是 immutable 快取）。
6. 局部修改 `index.html`（`cat` 寫回保留 inode），只插入兩個有標記的區塊：
   - `<!-- astai-zh-tw:begin/end -->`（`<meta charset>` 之後）：把原本的 `localStorage.locale` 存到 `window.__astaiPrevLocale`；`<script type="importmap">` 把所有 zh chunk 網址對應到新 chunk。
   - `<!-- astai-zh-tw-b:begin/end -->`（第一個 `<script type="module"` 之前）：若先前值是 zh-TW／en／fr 就還原（使用者選過 Taiwan，重新整理會記住；瀏覽器存的 zh-CN 等仍回 en）；`de_locale`（數位醫檢師 widget）跟隨 OE 語系；包一層 `Storage.prototype.setItem`，OE 切換語系時同步 `de_locale` 並在約 1.2 秒後 `location.reload()` 一次。
   - **既有的「強制英文」script 完全不動**，其他注入（google 登入、hide-login-notice、`__DE_DISABLE_SSE__`、branding-cleanup）數量事後會比對。
7. DB（單一 transaction）：`clinlims.supported_locale` 加 `zh-TW`「Taiwan（繁體中文）」（active、非 fallback、sort_order 3、id=max+1；已有 zh-TW/zh_TW 就略過）；`clinlims.localization_value` 對 `locale='en'` 的值做「英文→台灣繁中」對照，新增 `locale='zh'` 的列（檢驗項目、檢體類型、科別、組合套餐、常用字典值等；該 localization_id 已有 zh 就略過；id 取 `localization_value_seq`，事先校正 sequence）。
8. 事後檢查（注入區塊各 1 個、importmap 鍵與檔案、importmap 在 module script 與 modulepreload 之前、既有注入數量不變、index.html 引用的本機檔都存在、DB 有 zh-TW），印摘要。

新插入的 DB id 與新 chunk 檔名累積記在 `~/astai-trial/backups/.zh_tw_ledger`，rollback 依它**精準刪除**（不會動到別人的列）。rollback 只從「目前」的 index.html 移除兩個標記區塊，不會整份覆蓋，因此不會蓋掉其他部署包之後的修改。

## 需放行路徑（存取閘道 ACL sidecar，本包**不修改**）

- `/rest/supportedlocales/**`：已在 `rest_allowlist.conf` 允許（`GET supportedlocales/** all`），語系選單可用。
- `/assets/*` 靜態檔不經閘道。
- **`/api/OpenELIS-Global/Home?lang=...`**（切換語系時前端呼叫的後端端點）**不在 `[nonrest]` allowlist**：`app.py` 對「非管理員且有科別（或 DEMO）」帳號回 `403 not_in_allowlist`，管理員放行。
  後果：非管理員選 Taiwan 後，**前端介面**變繁中，但**後端語系不會切換**，DB 內的檢驗名稱／檢體類型等維持英文。
  若要讓所有角色都顯示後端繁中，需在 `[nonrest]` 增加一行（例如 `GET /Home all`；由維護 allowlist 的人決定），本包不改。

## 已知限制

- 後端 `message_*.properties` 只有 en/es/fr；新增 zh 需要重 build WAR，本包不做（後端產生的訊息、部分報表欄位仍為英文）。
- OE 可能快取測試名稱／檢體類型；**部署不重啟 OE**，若 DB 譯文沒有立即顯示，請在方便時重啟 OE 容器（`oe-full` 的 OE app 容器）。`SupportedLocaleServiceImpl` 沒有快取（程式碼已確認），語系選單立即生效。
- importmap 需要 Chrome 89+／Safari 16.4+／Firefox 108+。
- 數位醫檢師 widget 的名稱由另一個部署包（改名 Digital MT）負責；本包只讓它的語系跟隨 OE。
- 之後若有人重 build 前端，zh chunk 檔名會變：重跑 `apply_zh_tw.sh` 會重新掃描並更新 importmap（冪等，會判定為「區塊內容不同」而重寫區塊 A）。
