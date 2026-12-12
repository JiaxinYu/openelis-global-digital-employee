# pkg-tzfix_v1 — deploy-owasp-1211 / deploy-mfa-1211 的 v2 包（合成帳號到期日時區修正）

已發佈的 `deploy-owasp-1211.tgz`、`deploy-mfa-1211.tgz` 在驗證階段會建立拋棄式合成帳號（`lib/synth.sh`），
到期日原本是 `now()+interval '1 day'`，在 **UTC 的 psql session** 裡取日期；OpenELIS 則用
`password_expired_dt - current_date`（`LoginUserDAOImpl.getPasswordExpiredDayNo`）在**自己的 session 時區（UTC+8）**算剩餘天數，
`<= 0` 視為過期。台北 00:00–08:00 之間 UTC 日期比台北少一天，剩餘天數＝0 → 合成帳號登入 401 → 驗證失敗、自動回滾。

`build_tzfix_pkgs_v1.sh` 由**已發佈的 tarball**（先驗 sha256）產生 `deploy-owasp-1211_v2.tgz`、`deploy-mfa-1211_v2.tgz`：

- 只改 `lib/synth.sh` 的到期日運算式：`((now() AT TIME ZONE 'UTC') + interval '14 hours')::date + 3`
  ＝全世界最晚的日曆日（UTC+14）＋3 天；在資料庫內計算、與 session 時區無關，任何時區的 OpenELIS 都會算出 3–5 天。
- 另外只有 `VERSION`、`README.md`、`RUNBOOK.md`（v2 說明與新目錄名）、`MANIFEST.sha256`（重算）不同；腳本會以 `diff -rq` 確認恰好這 5 個檔案不同，其餘逐位元組相同。
- 合成帳號的清理邏輯（`synth_cleanup`：驗證結束即刪除，刪不掉則停用並換成不可用密碼）沒有改。
- 不覆寫任何已發佈檔案。

已成功套用 v1 的站台**不需要重新套用**；v2 只用於之後重跑（含 `deploy-mfa-1211_v2/enable_mfa.sh on`）。
模擬證明（DB 時鐘以 libfaketime 移到台北 00:00–08:00 窗口）：`/workspace/ui-1211/mac/SIM_REPORT_v3.md`（box 上，不在 repo）。
