#!/usr/bin/env python3
"""Generate frontend/src/languages/zh_TW.json (Taiwan Traditional Chinese).

Sources of keys: this repo's en.json  ∪  the live-build en.json (trial-site-full)
  ∪ any extra key found in zh.json.
Value precedence per key:
  1. scripts/i18n/zh_TW_manual_v1.json   (hand translations, glossary-checked)
  2. zh.json (Simplified) -> OpenCC s2twp -> glossary replacements
  3. en value (technical strings that need no translation)
Rerunnable:  python3 scripts/i18n/build_zh_tw.py [--live-en PATH] [--check]
Writes zh_TW.json and prints stats (also stored in scripts/i18n/zh_TW_build_stats_v1.json).
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import zhtw_lib as lib  # noqa: E402

LANG = os.path.join(ROOT, "frontend", "src", "languages")
DEFAULT_LIVE_EN = "/workspace/trial-site-full/frontend-src/src/languages/en.json"
PROSE = re.compile(r"[A-Za-z]{3,}")


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def prose(v):
    return re.sub(r"\{[^{}]*\}|<[^>]*>|https?://\S+", "", v)


def needs_translation(v):
    return bool(PROSE.search(prose(v)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-en", default=DEFAULT_LIVE_EN)
    ap.add_argument("--manual", default=os.path.join(HERE, "zh_TW_manual_v1.json"))
    ap.add_argument("--out", default=os.path.join(LANG, "zh_TW.json"))
    ap.add_argument("--check", action="store_true", help="do not write, just report")
    a = ap.parse_args()

    from opencc import OpenCC
    cc = OpenCC("s2twp")

    en = load(os.path.join(LANG, "en.json"))
    live = load(a.live_en) if os.path.exists(a.live_en) else {}
    zh = load(os.path.join(LANG, "zh.json"))
    manual = load(a.manual) if os.path.exists(a.manual) else {}

    keys = list(en)
    seen = set(keys)
    for src in (live, zh):
        for k in src:
            if k not in seen:
                keys.append(k); seen.add(k)

    out, stat = {}, {"manual": 0, "opencc": 0, "english_kept": 0}
    for k in keys:
        base = en.get(k, live.get(k))
        if k in manual:
            out[k] = lib.apply_forbidden(manual[k], base); stat["manual"] += 1
        elif k in zh and (base is None or zh[k] != base):
            out[k] = lib.apply_forbidden(cc.convert(zh[k]), base); stat["opencc"] += 1
        else:
            out[k] = base if base is not None else zh.get(k, "")
            stat["english_kept"] += 1

    if not a.check:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
            f.write("\n")
    stat.update(total=len(out), en_keys=len(en), live_en_keys=len(live), zh_keys=len(zh))
    # english_kept entries that still look like prose = still untranslated
    stat["english_kept_prose"] = sum(
        1 for k in keys if k not in manual and out[k] == en.get(k, live.get(k)) and needs_translation(out[k]))
    print(json.dumps(stat, ensure_ascii=False, indent=2))
    if not a.check:
        with open(os.path.join(HERE, "zh_TW_build_stats_v1.json"), "w", encoding="utf-8") as f:
            json.dump(stat, f, ensure_ascii=False, indent=2); f.write("\n")


if __name__ == "__main__":
    main()
