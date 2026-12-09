#!/usr/bin/env python3
"""Build payload/frontend (widget assets) from a vite build of frontend/:  make-frontend-delta.py <new_dist> <base_dist> <out_dir>

  new_dist   output of `vite build` from this source tree (contains the widget with the weekly rating)
  base_dist  the build(s) currently deployed, ':'-separated (its index.html names the OLD hashed files) - the old->new file-name map is derived from the two index.html files
  out_dir    receives  files/assets/*   (every non-.map asset of new_dist; add-only on the target, hashed names never collide)
                       rename_map.tsv   old<TAB>new   (only names that differ; applied to the target's index.html by exact string substitution)
Nothing else of the target's fe-dist is touched (index.html keeps its Google-login / notice / runtime-config / zh-TW locale injections; the zh-TW marker blocks of a base index.html are ignored when deriving the map).
"""
import os, re, shutil, sys

new, bases, out = sys.argv[1:4]            # bases: one or several dist dirs separated by ':' (every known build that may be live on a target)
REF = re.compile(r"assets/([A-Za-z0-9_.-]+\.(?:js|css))")
split = lambda n: re.match(r"^(.*)-[A-Za-z0-9_-]{6,12}\.(js|css)$", n)


# the zh-TW locale package injects two marker blocks into a deployed index.html (importmap keyed by messages-zh-*.js names): they are not part of the vite build's own references and must never feed the rename map
ZH_BLOCK = re.compile(r"<!-- (astai-zh-tw(?:-b)?):begin -->.*?<!-- \1:end -->", re.S)


def refs(d):
    return sorted(set(REF.findall(ZH_BLOCK.sub("", open(os.path.join(d, "index.html"), encoding="utf-8").read()))))


key = lambda n: (split(n).group(1).rstrip("-"), split(n).group(2)) if split(n) else (n, "")
nr = refs(new)
pairs = set()
for base in bases.split(":"):
    br = refs(base)
    only_new, only_base = [n for n in nr if n not in br], [b for b in br if b not in nr]      # names present in both builds are unchanged -> nothing to rename
    nmap, bmap = {key(n): n for n in only_new}, {key(b): b for b in only_base}
    if len(nmap) != len(only_new) or len(bmap) != len(only_base):
        sys.exit(f"{base}: ambiguous file-name prefixes among the CHANGED index.html references; cannot build a rename map")
    missing = [k for k in bmap if k not in nmap]
    if missing:
        sys.exit(f"{base}: index.html references files with no counterpart in the new build: {missing}")
    pairs |= {(bmap[k], nmap[k]) for k in bmap}
os.makedirs(os.path.join(out, "files", "assets"), exist_ok=False)
n = 0
for f in sorted(os.listdir(os.path.join(new, "assets"))):
    if f.endswith(".map"):
        continue
    shutil.copy2(os.path.join(new, "assets", f), os.path.join(out, "files", "assets", f)); n += 1
# add-only branding images the bundle references (Header/Login use astai-*-v1.png); present with or without the branding package, never replaces an existing different file (apply.sh skips those)
os.makedirs(os.path.join(out, "files", "images"), exist_ok=True)
for f in sorted(os.listdir(os.path.join(new, "images"))):
    if re.match(r"^astai-.*-v1\.png$", f):
        shutil.copy2(os.path.join(new, "images", f), os.path.join(out, "files", "images", f)); n += 1
if os.path.exists(os.path.join(new, "manifest-astai-v1.json")):
    shutil.copy2(os.path.join(new, "manifest-astai-v1.json"), os.path.join(out, "files", "manifest-astai-v1.json")); n += 1
with open(os.path.join(out, "rename_map.tsv"), "w", encoding="utf-8") as fh:
    for o, nn in sorted(pairs):
        fh.write(f"{o}\t{nn}\n")
print(f"frontend delta: {n} asset files, {len(pairs)} index.html renames", file=sys.stderr)
