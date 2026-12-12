"""Front end merge for deploy-ui-1211 (python3 -I, stdlib only; works on the Mac's python3 and on the box).

  fe_merge.py refs   <index.html>                      print the local files an index.html references (one per line)
  fe_merge.py merge  <live index.html> <new index.html>  replace ONLY the hashed /assets refs of the live file by the new build's refs (in place, same inode);
                                                       every other injection (astai branding, google login, ...) is left untouched
  fe_merge.py locale <live index.html>                 upgrade the OLD unconditional "force locale=en on every load" block to "first visit only".
                                                       Prints  upgraded | already | absent .  An index.html without that block is NOT touched.
  fe_merge.py check  <fe dir>                          every local src/href of <fe dir>/index.html exists (exit 1 + list otherwise)
"""
import os, re, sys

REF = re.compile(r'<(?:script type="module"[^>]*src|link rel="(?:modulepreload|stylesheet)"[^>]*href)="/assets/[^"]+"[^>]*>(?:</script>)?')
LOCAL = re.compile(r'(?:src|href)="(/[^"#?]+)')

NEW_BLOCK = '''    <!-- oe-full: OE UI default language is English (browser language ignored). The front end reads localStorage.locale || navigator.language,
         so locale is set to en only on the FIRST visit (no locale_default_applied marker yet); a language chosen later with Select Locale is kept
         (a reload no longer resets it).  The Digital MT widget has no language setting of its own: it follows the OpenELIS locale. -->
    <script>
      (function () {
        try {
          if (!localStorage.getItem("locale_default_applied")) {
            localStorage.setItem("locale", "en");
            localStorage.setItem("locale_default_applied", "1");
          }
        } catch (e) {}
      })();
    </script>
'''


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write_inplace(p, s):
    with open(p, "r+", encoding="utf-8") as f:   # same inode (single-file / directory bind mounts keep working)
        f.seek(0); f.write(s); f.truncate()


def main(a):
    cmd = a[1]
    if cmd == "refs":
        for r in sorted(set(LOCAL.findall(read(a[2])))):
            print(r)
    elif cmd == "merge":
        live, new = read(a[2]), read(a[3])
        new_refs = REF.findall(new)
        if not new_refs:
            print("no asset refs in the new index.html"); return 2
        first = REF.search(live)
        if not first:
            print("no asset refs in the live index.html"); return 2
        head, tail = live[:first.start()], live[first.end():]
        tail = REF.sub("", tail)
        write_inplace(a[2], head + "\n    ".join(new_refs) + tail)
        print("index.html: %d asset refs replaced" % len(new_refs))
    elif cmd == "locale":
        s = read(a[2])
        if "locale_default_applied" in s:
            print("already"); return 0
        m = None
        for cand in re.finditer(r"(?:    <!--(?:(?!-->).)*?-->\n)?    <script>(?:(?!</script>).)*?</script>\n", s, re.S):
            if 'localStorage.setItem("locale", "en")' in cand.group(0):
                m = cand; break
        if not m:
            print("absent"); return 0
        write_inplace(a[2], s[:m.start()] + NEW_BLOCK + s[m.end():])
        print("upgraded")
    elif cmd == "check":
        d = a[2]; miss = [p for p in LOCAL.findall(read(os.path.join(d, "index.html"))) if not os.path.exists(os.path.join(d, p.lstrip("/")))]
        for p in miss:
            print("missing: " + p)
        return 1 if miss else 0
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
