#!/bin/bash
# Builds deploy-owasp-1211_v2.tgz and deploy-mfa-1211_v2.tgz FROM THE PUBLISHED TARBALLS (verified by their sha256), changing only:
#   lib/synth.sh      expiry date of the throw-away synthetic accounts (time-zone safe, see below)
#   VERSION, README.md, RUNBOOK.md (v2 note + new directory / file names), MANIFEST.sha256 (regenerated)
# Every other file (apply.sh, rollback, payload, libs) is byte-identical to the published package.  Published files are never overwritten.
#   OUT_OWASP / OUT_MFA = output dirs (default: the two mac/release dirs).
# The fix:  password_expired_dt = now()+1 day  was evaluated in the psql session (UTC date) while OpenELIS computes "days left" as
#   password_expired_dt - current_date in ITS session (JVM zone, UTC+8): between 00:00 and 08:00 Taipei the result was 0 = expired -> login 401 -> automatic rollback.
#   New value: ((now() AT TIME ZONE 'UTC') + 14 hours)::date + 3  = the latest calendar date that exists anywhere (UTC+14) plus 3 days;
#   it does not depend on the session time zone, and OpenELIS sees 3..5 days left in any zone (UTC-12..UTC+14).
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
OLD_EXPR='now()+interval $x$1 day$x$'
NEW_EXPR='((now() AT TIME ZONE $z$UTC$z$) + interval $x$14 hours$x$)::date + 3'
one(){   # name  base-dir  published-sha256  out-dir
  local n="$1" base="$2" want="$3" out="$4" src stg p
  src="$base/release/deploy-$n.tgz"
  [ "$(sha256sum "$src" | awk '{print $1}')" = "$want" ] || { echo "published $src does not have the expected sha256"; exit 1; }
  [ -e "$out/deploy-${n}_v2.tgz" ] && { echo "$out/deploy-${n}_v2.tgz exists - not overwriting"; exit 1; }
  mkdir -p "$base/scratch" "$out"; stg="$(mktemp -d "$base/scratch/tzfix.XXXXXX")"
  tar xzf "$src" -C "$stg"; mv "$stg/deploy-$n" "$stg/deploy-${n}_v2"; p="$stg/deploy-${n}_v2"
  ( cd "$p" && sha256sum -c --quiet MANIFEST.sha256 ) || { echo "published package does not match its own manifest"; exit 1; }
  [ "$(grep -cF "$OLD_EXPR" "$p/lib/synth.sh")" = 2 ] || { echo "synth.sh: expected exactly 2 occurrences of the old expiry expression"; exit 1; }
  OLD_EXPR="$OLD_EXPR" NEW_EXPR="$NEW_EXPR" python3 -I - "$p/lib/synth.sh" <<'PY'
import os, sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
s = s.replace(os.environ["OLD_EXPR"], os.environ["NEW_EXPR"])
lines = s.split("\n")
lines.insert(2, "# v2: the account expiry date is time-zone safe: latest calendar date anywhere (UTC+14) + 3 days, computed in the database and independent of the session zone.\n"
                "#     (v1 used now()+1 day in a UTC psql session; OpenELIS counts the days left in its own session zone (UTC+8), so 00:00-08:00 Taipei gave 0 days = expired = login 401.)")
open(p, "w", encoding="utf-8").write("\n".join(lines))
PY
  [ "$(grep -cF "$NEW_EXPR" "$p/lib/synth.sh")" = 2 ] && ! grep -qF "$OLD_EXPR" "$p/lib/synth.sh"
  bash -n "$p/lib/synth.sh"
  sed -i "1s/\$/ + v2: time-zone safe expiry date of the synthetic verification accounts (lib\/synth.sh only)/" "$p/VERSION"
  for f in README.md RUNBOOK.md; do
    sed -i -e "s#deploy-$n/#deploy-${n}_v2/#g" -e "s#deploy-$n\.tgz#deploy-${n}_v2.tgz#g" "$p/$f"
    { cat "$HERE/v2_note_$n.md"; echo; cat "$p/$f"; } > "$p/$f.new"; mv "$p/$f.new" "$p/$f"
  done
  ( cd "$p" && find . -type f ! -name MANIFEST.sha256 ! -name '*.pyc' | LC_ALL=C sort | while read -r f; do sha256sum "$f"; done > MANIFEST.sha256 )
  # proof that nothing else changed: compare with a fresh extraction of the published tarball
  mkdir "$stg/orig"; tar xzf "$src" -C "$stg/orig"
  ( cd "$stg" && diff -rq "orig/deploy-$n" "deploy-${n}_v2" | sed "s#^#[$n] #" ) > "$stg/diff_vs_published.txt" || true
  cat "$stg/diff_vs_published.txt"
  [ "$(wc -l < "$stg/diff_vs_published.txt")" = 5 ] || { echo "unexpected set of changed files"; exit 1; }
  ( cd "$stg" && tar czf "$out/deploy-${n}_v2.tgz" --exclude=__pycache__ --exclude='*.pyc' "deploy-${n}_v2" )
  ( cd "$out" && sha256sum "deploy-${n}_v2.tgz" > "deploy-${n}_v2.tgz.sha256" && cat "deploy-${n}_v2.tgz.sha256" && ls -l "deploy-${n}_v2.tgz" )
  rm -rf "$stg/orig"; echo "stage=$stg"
}
one owasp-1211 /workspace/owasp-1211/mac 28f75e512bed0268b0647490863d0803a8d225185cb82543aba1e9851f31c0b2 "${OUT_OWASP:-/workspace/owasp-1211/mac/release}"
one mfa-1211   /workspace/mfa-1211/mac   dfdb4fc0fcd0d39103a948b2e89219eb9da33a703c7bc0cc0b3f93bd375b82a1 "${OUT_MFA:-/workspace/mfa-1211/mac/release}"
