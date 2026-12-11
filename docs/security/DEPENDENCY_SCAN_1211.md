# 相依套件弱點掃描報告（2026-12-11，分支 fix/deps-1211）

> 掃描工具：Trivy 0.77.0（sha256 已核對官方 checksums）、pip-audit 2.10.1、npm audit（npm 內建）。
> 弱點資料庫為 2026-12-11 當日資料；原始 JSON 結果存放於 repo 外 `/workspace/mfa-1211/scan-results/`（`before-*` 為修復前，`after-*` 為修復後）。
> 僅使用合成資料；本報告不含任何憑證。數字全部來自上述 JSON，未能確認者標示「未確認」。

## 1. 範圍

| 類別 | 項目 | 處理方式 |
|---|---|---|
| 我們維護 | `services/digital-employee`（requirements、Dockerfile）、`deploy/access-control/sidecar`、根目錄 `requirements.txt`（文件）、`deploy/trial-full/tunnels/package.json`、`tests/digital-employee/frontend/package.json` | 掃描並修復 |
| 上游（vendored） | `frontend/`（OpenELIS React）、`pom.xml`（Java）、`itechuw/openelis-global-2*` 映像、oe-full 使用的 nginx 映像 | 僅掃描、回報，不修 |

## 2. 修復前後總覽（我們的元件）

欄位為 Critical / High / Medium / Low（映像另含 Unknown）。

| 目標 | 修復前 C/H/M/L | 修復後 C/H/M/L | 說明 |
|---|---|---|---|
| pip-audit `services/digital-employee/requirements.txt`（解析） | 0/0/0/0 | 0/0/0/0 | 無弱點 |
| pip-audit `deploy/access-control/sidecar/requirements.txt` | 0/0/0/0 | 0/0/0/0 | 無弱點 |
| pip-audit 根目錄 `requirements.txt` | 0/1*/0/0 | 0/0/0/0 | mkdocs-material 8.1.11 → 9.7.7（PYSEC-2026-3864 / CVE-2026-73295；pip-audit 無嚴重度，Trivy 為 Medium） |
| pip-audit 映像內實際安裝套件（DE、gateway） | 0/0/0/0 | 0/0/0/0 | 41 個套件皆無已知弱點 |
| npm `deploy/trial-full/tunnels` | 0 | 0 | 無弱點 |
| npm `tests/digital-employee/frontend` | 0/0/3(moderate)/0 | 0/0/0/0 | vitest、@vitest/coverage-v8 4.1.11 → 4.1.12 |
| Trivy fs（our 四個目錄：vuln+secret+misconfig） | 僅 1 個 Low 誤設定（sidecar Dockerfile 無 HEALTHCHECK） | 同左（1 Low） | 無 secret、無 vuln |
| 映像 `openelis-global-digital-employee-digital-employee-api:latest` / `-migrate:latest` | 0/57/84/90（Unknown 18） | 0/48/56/69（Unknown 18）† | 重建為 `mfa-deps-de:1`（未覆蓋既有 tag） |
| 映像 `astai/access-gateway:1`（以 DE 映像為 BASE_IMAGE 建置） | 0/57/84/90（Unknown 18） | 0/48/56/69（Unknown 18）† | 以 `--build-arg BASE_IMAGE=mfa-deps-de:1` 驗證（`mfa-deps-gw-onde:2`） |

\* pip-audit 不提供嚴重度，閘門一律視為可擋。
† 修復後 High 48 內含 3 筆 setuptools 70.3.0（CVE-2025-47273 等）為 **Trivy 對 tar 檔舊 layer 的誤報**：實際映像 `pip freeze` 為 setuptools 84.2.1，pip-audit 對映像套件為 0 筆。扣除後實際為 0/47/55/68。

**已修（fixed）**：High 10 筆（libc6 CVE-2026-136270、openssl/libssl3t64 CVE-2026-107494 與 CVE-2026-124709、libzstd1 CVE-2026-124851、setuptools CVE-2025-47273）、Medium 29 筆中的可修部分、Low 22 筆中的可修部分（以 `apt-get upgrade` 取得 Debian 安全更新）。修復後帶 fix 的 High/Critical 為 0（誤報除外）。

## 3. 上游 / 僅回報

| 目標 | C/H/M/L（Unknown） | 其中有 fix 的 C/H | 備註 |
|---|---|---|---|
| `pom.xml`（Trivy fs，offline） | 2/2/3/0 | 2/2 | 見 §4 |
| `frontend/`（npm audit） | 0/0/0/0 | — | 無弱點 |
| `itechuw/openelis-global-2`（webapp） | 2/7/145/12（6） | 2/7 | 上游映像 |
| `itechuw/openelis-global-2-fhir` | 20/103/312/39 | 20/100 | 上游映像 |
| `itechuw/openelis-global-2-database` | 4/123/262/200（36） | 1/44 | 上游映像（postgres 基底） |
| `itechuw/openelis-global-2-proxy` | 0/2/0/0 | 0/2 | 上游映像 |
| `itechuw/openelis-global-2-frontend` | 0/0/0/0 | — | 靜態資源 |
| `nginx:stable-alpine`（1.30.9，oe-full proxy 使用） | 0/3/1/0 | 0/3 | busybox 1.37.0-r31 → r32（CVE-2026-140044），官方映像更新後重新 pull 即可 |

## 4. 仍存在的 Critical / High 與原因、計畫

| 套件 | CVE | 目標 | 為何未修 | 計畫 |
|---|---|---|---|---|
| spring-webmvc 6.2.19 | CVE-2026-47884、CVE-2026-47890（Critical） | pom.xml / 上游 webapp 映像 | 修補版 7.0.9 為跨主版本升級（Spring 6→7），屬上游 OpenELIS 範圍且會破壞 Jakarta/MVC 相容性 | 追蹤上游 OpenELIS 升級；不在本分支處理 |
| jasperreports 6.15.0 | CVE-2025-10492（7.0.4）、CVE-2026-6009（7.0.7）（High） | pom.xml | 主版本 7 升級，報表模板相容性風險，上游範圍 | 交由上游；報表輸入僅限已登入實驗室人員（可達性：未確認） |
| bsdutils/util-linux/login/mount/libblkid1/libmount1/libuuid1/libsmartcols1/liblastlog2-2（各 4 筆 CVE，如 CVE-2026-76642、CVE-2026-78408、CVE-2026-78409） | — | DE、gateway 映像（Debian 13.8） | Debian 尚無修補版（Trivy 狀態 affected） | 每月重建映像；待 Debian 釋出修補後由 CI/重建自動帶入 |
| libsqlite3-0 | CVE-2026-119373、-119374、-119379 | 同上 | 無修補版 | 同上 |
| ncurses（libncursesw6、libtinfo6、ncurses-base、ncurses-bin）、libacl1、libsystemd0/libudev1、perl-base | CVE-2025-69720、CVE-2026-54369、CVE-2026-16742、CVE-2026-9538 | 同上 | 無修補版（1 筆為 fix_deferred）；多為互動式工具／本服務未呼叫 | 同上；若需要可改用 distroless/更精簡基底（未評估） |
| 上游映像 fhir/database/webapp/proxy 的 Critical/High | 見 JSON `before-img-itechuw_*` | 上游映像 | 不是我們維護的映像 | 隨上游版本更新；報告留存 |
| nginx busybox | CVE-2026-140044 | nginx 映像 | 需重新拉取官方更新映像，會影響執行中的 oe-full 容器，本工作不重啟 | 運維人員排程更新 nginx 後重新掃描 |

## 5. 本次所做修改

| 項目 | 修改 | 驗證 |
|---|---|---|
| `requirements.txt`（文件） | mkdocs-material 8.1.11 → 9.7.7 | `pip check` 通過；`mkdocs build` 成功 |
| `tests/digital-employee/frontend` | vitest、@vitest/coverage-v8 → 4.1.12 | `npm audit` 0 筆 |
| `services/digital-employee/Dockerfile` | `apt-get upgrade`（Debian 安全更新）；`pip install --upgrade setuptools>=78.1.1`；改以 `requirements.lock.txt` 搭配 `--require-hashes` 安裝 | 以 `mfa-deps-de:1` 建置成功；pip-audit 0 筆 |
| 新增 `services/digital-employee/requirements.lock.txt`、`deploy/access-control/sidecar/requirements.lock.txt` | `uv pip compile --generate-hashes --universal --python-version 3.12` | DE 已用於映像；sidecar 已用於 CI 稽核與測試建置驗證 |
| `.github/workflows/dependency-scan.yml`、`.security/dependency-allowlist.yaml`、`scripts/ci/dependency_gate.py`、`tests/security/` | 新增 CI（見 §7） | actionlint 通過；本機以實際掃描結果演練閘門 |

### 5.1 Lockfile 狀態

- DE：已產生含 hash 的鎖定檔，Dockerfile 以 `--require-hashes` 安裝；映像建置成功且五組測試通過（見 §6）。pip 本身與 setuptools 是在鎖定前以 `pip install --upgrade` 取得（無法以 hash 鎖定 pip 自身，已知限制）。
- Sidecar：已產生鎖定檔並供 CI 稽核；**Dockerfile 刻意未改為 `--require-hashes`**。原因：`tests/login-audit/test_dockerfile_hook.py::test_repo_dockerfile_equals_patched_base_minus_markers` 要求 sidecar Dockerfile 與已部署機器的 v1.6.1 基準檔（加 `login_audit.py` 一行）逐字相同，且現場以 `patch_app.py` 打補丁。修改會破壞現場補丁流程。實際部署時 sidecar 以 DE 映像為 BASE_IMAGE（pip 步驟被略過），因此自動繼承 DE 映像的修復。若要改，需同步更新 fixture 與 patch 工具（建議另案）。
- 鎖定檔需在 requirements.txt 變更時重新產生（指令寫在 Dockerfile 註解）。

## 6. 測試結果（修復後，venv-deps，從 worktree 根目錄執行）

| 套件 | 結果 |
|---|---|
| DE unit | 893 passed |
| guardrails | 1422 passed, 4 skipped |
| login-audit | 104 passed, 2 skipped（曾因 sidecar Dockerfile 變更失敗 1 筆，已還原該變更後通過） |
| access-control | 58 passed |
| nginx | 36 passed, 1 skipped |
| tests/security（新增閘門測試） | 4 passed |

（數量高於 TEST_COMMANDS.md 所列，因 worktree 內測試已增加；以實際執行為準。）

## 7. CI：`dependency-scan.yml`

- 觸發：`pull_request`、`workflow_dispatch`；`permissions: contents: read`。
- Action 以 commit SHA 釘選（checkout v7.0.1、setup-python v7.1.0、setup-node v7.2.0）；Trivy 以官方 release 下載並核對固定 sha256。
- 步驟：pip-audit（兩個鎖定檔以 `--require-hashes`、兩個範圍式 requirements 解析）→ Trivy fs（四個我們的目錄，vuln；secret/misconfig 與整個 repo 僅回報）→ npm audit（tunnels、DE 測試前端；`frontend/` 僅回報）→ `dependency_gate.py`。
- 失敗條件：High/Critical **且有修補版**且不在白名單；沒有修補版者只回報；找不到報告檔也會失敗（避免靜默通過）。
- 白名單 `.security/dependency-allowlist.yaml`：每筆須有 id、tool、package、reason、expires；過期即失敗。目前為空。
- 限制：CI 不建置映像，故映像層（Debian 套件）不在 PR 閘門內；以每月重建＋手動 Trivy image 掃描補足。pip-audit 無嚴重度欄位，故任何有修補版的 Python 弱點都會擋。
