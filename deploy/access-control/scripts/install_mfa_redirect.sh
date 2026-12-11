#!/usr/bin/env bash
# Install / remove the front-end redirect block (password accepted -> second-factor page) in a built front end's index.html.  Idempotent; one block before </head>.
#   usage: install_mfa_redirect.sh install|remove <fe-dist-dir>        (bash 3.2 / BSD awk compatible; a backup index.html.mfa.bak is kept on install)
set -eu
MODE="${1:?usage: install_mfa_redirect.sh install|remove <fe-dist-dir>}"; DIR="${2:?fe-dist dir}"
HERE="$(cd "$(dirname "$0")" && pwd)"; BLOCK="$HERE/../frontend/mfa-redirect.block.html"; IDX="$DIR/index.html"
[ -f "$IDX" ] || { echo "no $IDX" >&2; exit 2; }
B='<!-- astai-mfa-redirect:begin -->'; E='<!-- astai-mfa-redirect:end -->'
has() { grep -qF "$B" "$IDX"; }
strip() { awk -v b="$B" -v e="$E" 'index($0,b){skip=1} !skip{print} index($0,e){skip=0}' "$IDX" > "$IDX.mfa.new" && cat "$IDX.mfa.new" > "$IDX"; rm -f "$IDX.mfa.new"; }
case "$MODE" in
  install)
    has && strip                                                         # replace an older copy
    [ -f "$IDX.mfa.bak" ] || cp -p "$IDX" "$IDX.mfa.bak"
    awk -v blk="$BLOCK" '!done && index($0,"</head>"){while((getline l < blk)>0)print l; done=1} {print}' "$IDX" > "$IDX.mfa.new" && cat "$IDX.mfa.new" > "$IDX"; rm -f "$IDX.mfa.new"
    has || { echo "install failed: no </head> in $IDX" >&2; exit 1; }
    echo "mfa redirect block installed";;
  remove) has && strip; echo "mfa redirect block removed";;
  *) echo "usage: install|remove" >&2; exit 2;;
esac
