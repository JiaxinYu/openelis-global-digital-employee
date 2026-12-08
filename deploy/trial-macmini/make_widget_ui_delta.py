#!/usr/bin/env python3
"""在 box 上產生 widget UI 的 delta 部署包（只含「新增或內容變了」的 assets/*.js、*.css）。

用法：python3 -I make_widget_ui_delta.py OLD_DIST NEW_DIST OUT_TGZ
  OLD_DIST：套用前線上版的 build（同一份原始碼 HEAD 重建、或 box 的 fe-dist；兩者內容一致）
  NEW_DIST：新 build（widget_ui_build/dist）
輸出 tgz 內容：apply_widget_ui.sh、rollback_widget_ui.sh、rename_map.tsv（舊檔名<TAB>新檔名）、
files/assets/*（新檔）、SHA256SUMS、MANIFEST.txt。
.map 不放進包（體積大、線上不需要）；remoteEntry.js／manifest.json 內容未變時不收，變了才收。
"""
import hashlib, os, re, shutil, sys, tarfile, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HASHED = re.compile(r"^(?P<stem>.+)-(?P<h>[A-Za-z0-9_-]{8})\.(?P<ext>js|css)$")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def listing(d):
    a = os.path.join(d, "assets")
    return sorted(n for n in os.listdir(a) if n.endswith((".js", ".css")))


def main(old, new, out):
    old_n, new_n = set(listing(old)), set(listing(new))
    added = sorted(new_n - old_n)
    removed = sorted(old_n - new_n)
    changed_same_name = [n for n in sorted(old_n & new_n)
                         if sha(os.path.join(old, "assets", n)) != sha(os.path.join(new, "assets", n))]
    if changed_same_name:
        print("警告：同名但內容不同（會一併放進包）：", changed_same_name)
        added = sorted(set(added) | set(changed_same_name))

    # 對應表：以「去掉 hash 的 stem + 副檔名」配對舊→新，必須一對一
    def key(n):
        m = HASHED.match(n)
        return (m["stem"], m["ext"]) if m else (n, "")
    rm_by = {}
    for n in removed:
        rm_by.setdefault(key(n), []).append(n)
    ad_by = {}
    for n in added:
        if n not in old_n:
            ad_by.setdefault(key(n), []).append(n)
    pairs, problems = [], []
    for k, olds in rm_by.items():
        news = ad_by.get(k, [])
        if len(olds) == 1 and len(news) == 1:
            pairs.append((olds[0], news[0]))
        else:
            problems.append((k, olds, news))
    if problems:
        print("無法一對一配對：", problems)
        sys.exit(1)

    extra = []
    for n in ("remoteEntry.js", "manifest.json", "service-worker.js"):
        po, pn = os.path.join(old, n), os.path.join(new, n)
        if os.path.exists(pn) and (not os.path.exists(po) or sha(po) != sha(pn)):
            extra.append(n)

    stage = tempfile.mkdtemp(prefix="widget-ui-delta-")
    root = os.path.join(stage, "widget-ui-delta")
    os.makedirs(os.path.join(root, "files", "assets"))
    for n in added:
        shutil.copy2(os.path.join(new, "assets", n), os.path.join(root, "files", "assets", n))
    for n in extra:
        shutil.copy2(os.path.join(new, n), os.path.join(root, "files", n))
    for s in ("apply_widget_ui.sh", "rollback_widget_ui.sh"):
        shutil.copy2(os.path.join(HERE, s), os.path.join(root, s))
        os.chmod(os.path.join(root, s), 0o755)
    with open(os.path.join(root, "rename_map.tsv"), "w") as f:
        for o, n in sorted(pairs):
            f.write(f"{o}\t{n}\n")
    files = []
    for dp, _, fs in os.walk(os.path.join(root, "files")):
        for n in fs:
            files.append(os.path.relpath(os.path.join(dp, n), root))
    files.sort()
    with open(os.path.join(root, "SHA256SUMS"), "w") as f:
        for r in files:
            f.write(f"{sha(os.path.join(root, r))}  {r}\n")
    with open(os.path.join(root, "MANIFEST.txt"), "w") as f:
        f.write(f"new files: {len(files)}\nrename pairs: {len(pairs)}\nextra (non-assets): {extra}\n")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with tarfile.open(out, "w:gz") as t:
        t.add(root, arcname="widget-ui-delta")
    shutil.rmtree(stage)
    print(f"files={len(files)} pairs={len(pairs)} extra={extra} -> {out}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
