# deploy-superseded-ui-1218 v1  (trial.astai.me, 16GB Mac mini)
Changes (login page after "您的帳號已在其他地方登入"):
1. Button 「重新登入 / Sign in again」: expires the stale JSESSIONID cookie (the login form could not load with it: every login-page API call was answered 401 session_superseded) and opens a clean /login.
2. Shows WHEN (Asia/Taipei, UTC+8) and from WHICH IP the other sign-in happened.  Only the holder of the replaced session cookie can read it (sha256 of the cookie is the key).
Touches: acl/sidecar/{app.py,login_audit.py} (gateway image rebuilt, ~10 s gateway restart; sessions persist in logs/acl/.login_sessions_v1.json), live nginx acl/server.inc (+1 location, reload), fe-dist/index.html (notice script v1->v2, in place).
Does NOT touch: .env, DB, other compose files, ACL_MFA, LLM settings.
Env switch: ACL_SUPERSEDED_SHOW_IP=false (in .env) hides the IP (default shows it).
Run:      cd ~ && echo "<SHA256>  deploy-superseded-ui-1218_v1.tgz" | shasum -a 256 -c - && tar xzf deploy-superseded-ui-1218_v1.tgz && DRY_RUN=1 /bin/bash deploy-superseded-ui-1218_v1/apply.sh && /bin/bash deploy-superseded-ui-1218_v1/apply.sh
Rollback: /bin/bash ~/astai-trial/rollback-superseded-ui-1218.sh      (prints ROLLBACK OK)
