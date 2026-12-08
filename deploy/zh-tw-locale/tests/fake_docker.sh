#!/bin/bash
# 假 docker：只認 `docker exec -i <container> psql ...`；把 stdin 記到 $FAKE_LOG，依 $FAKE_STATE 回應。
# FAKE_STATE/applied 存在 = DB 已有 zh-TW 與譯文。
[ "$1" = exec ] || { echo "fake docker: unsupported $*" >&2; exit 1; }
IN="$(cat)"
{ echo "---- psql input $(date +%s)"; printf '%s\n' "$IN"; } >> "$FAKE_LOG"
case "$IN" in
  *"PLAN_SL"*)
    if [ -f "$FAKE_STATE/applied" ]; then echo "PLAN_SL:0"; echo "PLAN_LV:0"; else echo "PLAN_SL:1"; echo "PLAN_LV:3"; fi;;
  *"INSERT INTO clinlims.supported_locale"*)
    if [ -f "$FAKE_STATE/applied" ]; then :; else
      touch "$FAKE_STATE/applied"; echo "SL:9"; echo "LV:7001"; echo "LV:7002"; echo "LV:7003"; fi;;
  *"DELETE FROM"*) rm -f "$FAKE_STATE/applied";;
  *"count(*) from clinlims.supported_locale"*) if [ -f "$FAKE_STATE/applied" ]; then echo 1; else echo 0; fi;;
  *"select 1"*) echo 1;;
esac
exit 0
