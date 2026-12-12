> **v2（2026-12-12）— 只改驗證用合成帳號的到期日（`lib/synth.sh`），其餘檔案與已發佈的 `deploy-mfa-1211.tgz`（sha256 dfdb4fc0…82a1）逐位元組相同。**
> 原本到期日是 `now()+1 day`（在 UTC 的 psql session 取日期），OpenELIS 以自己的 session 時區（UTC+8）算剩餘天數，台北 00:00–08:00 之間會算成 0 天＝已過期，合成帳號登入 401，驗證失敗並自動回滾／還原。
> v2 改為「全世界最晚的日曆日（UTC+14）＋3 天」，在資料庫內計算、與 session 時區無關，任何時區都還有 3–5 天；合成帳號仍在驗證結束時刪除。
> **已經成功套用 v1 的站台不需要重新套用**（部署內容沒有任何改變）。`apply.sh` 與 `enable_mfa.sh` 都會建立合成帳號：之後若要執行 `enable_mfa.sh on`（開啟 MFA）或重跑 apply，請用 v2 的 `deploy-mfa-1211_v2/`（`enable_mfa.sh` 可直接從 v2 目錄執行，不需先重跑 apply），或避開台北 00:00–08:00。
