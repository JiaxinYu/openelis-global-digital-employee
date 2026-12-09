#!/usr/bin/env python3
"""Legacy-name / subtitle check for the widget bundle.   check_widget_names.py <dir> [--index]

  <dir>      a vite build / fe-dist directory (or the package's payload/frontend/files)
  default    scan EVERY .js/.css/.html/.json file under <dir> (maps excluded)           -> use for a fresh build and for the package payload
  --index    scan only what <dir>/index.html loads (entry files + the transitive chunk/CSS closure) -> use for a deployed fe-dist, which keeps
             older hashed assets on disk (add-only deployment) that nothing references any more
Fails (exit 1) when any user-visible legacy name or the removed header subtitle appears; also fails when --index finds no new name at all.
LEGACY (old assistant names; i18n KEYS such as `digitalEmployee.title` and CSS classes such as `de-panel` are identifiers, not names, and are not matched):
  "Digital Employee", "數位員工" (original names, incl. "... Assistant" / "...助理"), "Digital Lab Technologist" (interim wording of the weekly rating question),
  "OpenELIS Clinical Assistant", "OpenELIS 臨床檢驗助理" (the header subtitle the users asked to remove)
Python 3 standard library only.
"""
import json, os, re, sys

LEGACY = ["Digital Employee", "數位員工", "Digital Lab Technologist", "OpenELIS Clinical Assistant", "OpenELIS 臨床檢驗助理", "Clinical Assistant", "臨床檢驗助理"]
LEGACY_RE = re.compile("|".join(re.escape(x) for x in LEGACY), re.I)
REQUIRED = ["數位醫檢師", "Digital MT"]
EXT = (".js", ".css", ".html", ".json")
REF = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9_.\-]{3,160}\.(?:js|css)\b")


def read(p):
    try:
        return open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


# The digital-mt-rename package injects a runtime script into index.html that NAMES the old strings in order to replace them (regexes / comments).  That block is
# data for the replacer, not something a user sees, so it is excluded from the scan (and listed in the result).
INJECT = re.compile(r"<!--\s*astai-digital-mt-rename:begin.*?astai-digital-mt-rename:end\s*-->", re.S)


HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
# The zh-TW locale package injects two blocks (importmap keyed by OLD messages-zh-*.js names + a locale script).  Their file names are URL labels, not loaded widget files: they are ignored
# when following the index.html closure (otherwise a stale old chunk that is still on disk would be scanned) and when scanning index.html itself.
ZH_BLOCK = re.compile(r"<!--\s*(astai-zh-tw(?:-b)?):begin\s*-->.*?<!--\s*\1:end\s*-->", re.S)


def closure(root):
    idx = os.path.join(root, "index.html")
    if not os.path.isfile(idx):
        sys.exit(f"{idx} not found")
    by_name = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            by_name.setdefault(f, []).append(os.path.join(d, f))
    seen, todo = {idx}, [idx]
    while todo:
        cur = todo.pop(); t = read(cur)
        if cur == idx:
            t = ZH_BLOCK.sub("", t)
        for name in set(REF.findall(t)):
            for p in by_name.get(name, []):      # hashed names are unique within a build
                if p not in seen:
                    seen.add(p); todo.append(p)
    return sorted(seen)


def main(argv):
    if not argv:
        sys.exit(__doc__)
    root, index_mode = argv[0], "--index" in argv[1:]
    if index_mode:
        files = closure(root)
    else:
        files = []
        for d, _, fs in os.walk(root):
            files += [os.path.join(d, f) for f in fs if f.endswith(EXT) and not f.endswith(".map")]
    hits, found_req, excluded = [], set(), []
    for p in files:
        t = read(p)
        if p.endswith("index.html") and INJECT.search(t):
            t = INJECT.sub("", t); excluded.append("index.html: astai-digital-mt-rename injection block")
        if p.endswith("index.html") and ZH_BLOCK.search(t):
            t = ZH_BLOCK.sub("", t); excluded.append("index.html: astai-zh-tw locale blocks")
        if p.endswith(".html"):
            t = HTML_COMMENT.sub("", t)                      # HTML comments are not user-visible (the live index.html carries Chinese maintenance comments)
        for m in LEGACY_RE.finditer(t):
            hits.append({"file": os.path.relpath(p, root), "match": m.group(0), "context": t[max(0, m.start() - 30):m.end() + 30].replace("\n", " ")})
        for r in REQUIRED:
            if r in t:
                found_req.add(r)
    res = {"dir": root, "mode": "index-closure" if index_mode else "all-files", "files_scanned": len(files), "excluded": excluded, "legacy_hits": hits, "new_names_found": sorted(found_req)}
    ok = not hits and (not index_mode or set(REQUIRED) <= found_req)
    res["ok"] = ok
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
