#!/bin/bash
# Assembles deploy-hide-model-1212_v3 from a CLEAN checkout (git archive of the packaged commit of fix/hide-model-info-1212) + the front end build of that commit, and packs deploy-hide-model-1212_v3.tgz (+ .sha256).
#   COMMIT=<hash> (default HEAD; the DE app / bridge payload is the git archive of that commit)   FE_BUILD_DIR=<vite build output of that commit, with a .built_from file holding its commit>
#   W=<work dir for scratch/ and release/> (default /workspace/hide-model-1212/mac on the box)   OUT=<dir> (default $W/release; an existing release tarball is never overwritten)
# The package scripts (apply.sh, rollback-hide-model-1212.sh, disclosure-mode.sh, start.sh, wait.sh, lib/, RUNBOOK.md, README.md) are taken from hide-model-1212-pkg_v3/ next to this script (working tree).
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(git -C "$HERE" rev-parse --show-toplevel)"; W="${W:-/workspace/hide-model-1212/mac}"; SRC="${SRC:-$HERE/hide-model-1212-pkg_v3}"; FE="${FE_BUILD_DIR:?set FE_BUILD_DIR}"
COMMIT="$(git -C $R rev-parse --short=7 "${COMMIT:-HEAD}")"
mkdir -p $W/scratch; STG="$(mktemp -d "$W/scratch/stage.XXXXXX")"; CO="$STG/checkout"; P="$STG/deploy-hide-model-1212_v3"; mkdir -p "$CO" "$P"
git -C $R archive "$COMMIT" | tar xf - -C "$CO"
# the front end build must come from the same front end sources as the packaged commit
git -C $R diff --quiet "$(cat $FE/.built_from 2>/dev/null || echo $COMMIT)" "$COMMIT" -- frontend/src frontend/package.json || { echo "frontend sources changed since the build in $FE ($(cat $FE/.built_from 2>/dev/null))"; exit 1; }
(cd $SRC && tar cf - --exclude=payload --exclude=__pycache__ --exclude='*.pyc' .) | tar xf - -C "$P"
mkdir -p $P/payload/de-app $P/payload/migrations $P/payload/de-build $P/payload/fe
(cd $CO/services/digital-employee/app && tar cf - --exclude=__pycache__ --exclude='*.pyc' .) | tar xf - -C $P/payload/de-app
cp $CO/services/digital-employee/migrations/*.sql $P/payload/migrations/
cp $CO/services/digital-employee/{Dockerfile,requirements.txt,requirements.lock.txt,entrypoint.sh} $P/payload/de-build/
cp $CO/deploy/trial-full/de_bridge.py $P/payload/de_bridge.py
cp -R $FE/assets $P/payload/fe/assets; cp $FE/index.html $P/payload/fe/index.html
for f in remoteEntry.js remoteEntry.js.map; do [ -f $FE/$f ] && cp $FE/$f $P/payload/fe/$f; done
sed -i "s/__COMMIT__/$COMMIT/g" $P/apply.sh $P/RUNBOOK.md $P/README.md 2>/dev/null || true
echo "deploy-hide-model-1212_v3 (fix/hide-model-info-1212 @$COMMIT; model / vendor / privacy mode hidden from users in UI and API, administrator-only runtime view, fixed refusal for questions about the assistant, input-side refusal + output-side disclosure check (default enforce; disclosure-mode.sh shadow|enforce switches both); v3 = v2 + bare "Azure" no longer stopped, only Azure combinations that name the model host; default enforce)" > $P/VERSION
chmod 755 $P/apply.sh $P/start.sh $P/wait.sh $P/rollback-hide-model-1212.sh $P/disclosure-mode.sh; chmod -R u+rwX,go+rX $P
(cd $P && find . -type f ! -name MANIFEST.sha256 ! -name '*.pyc' | LC_ALL=C sort | while read -r f; do sha256sum "$f"; done > MANIFEST.sha256)
OUT="${OUT:-$W/release}"; mkdir -p "$OUT"
if [ -e "$OUT/deploy-hide-model-1212_v3.tgz" ] && [ "$OUT" = "$W/release" ]; then echo "release/deploy-hide-model-1212_v3.tgz exists - not overwriting (use OUT=scratch/<name>)"; exit 1; fi
rm -f "$OUT/deploy-hide-model-1212_v3.tgz" "$OUT/deploy-hide-model-1212_v3.tgz.sha256"
(cd $STG && tar czf "$OUT/deploy-hide-model-1212_v3.tgz" --exclude=__pycache__ --exclude="*.pyc" deploy-hide-model-1212_v3)
(cd "$OUT" && sha256sum deploy-hide-model-1212_v3.tgz > deploy-hide-model-1212_v3.tgz.sha256 && cat deploy-hide-model-1212_v3.tgz.sha256 && ls -l deploy-hide-model-1212_v3.tgz)
echo "commit=$COMMIT stage=$STG"
