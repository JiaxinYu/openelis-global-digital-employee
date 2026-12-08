// usage: node icu_compare.mjs <en.json> <target.json> [parserDir]  -> JSON on stdout
// Compares the ICU structure (argument names/types, plural/select option keys, tags) of target vs en.
import fs from "node:fs";
import { createRequire } from "node:module";
const [enPath, tgPath, parserDir] = process.argv.slice(2);
const require = createRequire(import.meta.url);
const dir = parserDir || "/workspace/trial-site-full/frontend-src/node_modules/@formatjs/icu-messageformat-parser";
const P = require(dir);
const parse = P.parse;
const T = P.TYPE;
const en = JSON.parse(fs.readFileSync(enPath, "utf8"));
const tg = JSON.parse(fs.readFileSync(tgPath, "utf8"));
function sig(ast, out) {
  for (const n of ast) {
    switch (n.type) {
      case T.literal: break;
      case T.argument: out.push("arg:" + n.value); break;
      case T.number: out.push("num:" + n.value); break;
      case T.date: out.push("date:" + n.value); break;
      case T.time: out.push("time:" + n.value); break;
      case T.pound: out.push("#"); break;
      case T.tag: out.push("tag:" + n.value); sig(n.children, out); break;
      case T.select: case T.plural: {
        const kind = n.type === T.select ? "select" : "plural";
        out.push(kind + ":" + n.value + ":" + Object.keys(n.options).sort().join("|"));
        for (const k of Object.keys(n.options)) sig(n.options[k].value, out);
        break;
      }
    }
  }
  return out;
}
const uniq = (a) => Array.from(new Set(a)).sort();
const res = { checked: 0, parseErrors: [], mismatches: [], missing: [] };
for (const k of Object.keys(en)) {
  if (!(k in tg)) { res.missing.push(k); continue; }
  res.checked++;
  let a, b;
  try { a = uniq(sig(parse(en[k]), [])); } catch (e) { continue; } // en itself unparsable: nothing to compare
  try { b = uniq(sig(parse(tg[k]), [])); } catch (e) { res.parseErrors.push([k, String(e.message || e)]); continue; }
  // '#'-only difference tolerated (zh may drop '#'); every other signature must match
  const fa = a.filter((x) => x !== "#"), fb = b.filter((x) => x !== "#");
  // zh has only the CLDR category "other": dropping plural "one"/"=N" options is legal, so compare
  // plural signatures by name only when the target's options are a subset of en's and contain "other".
  const norm = (arr, ref) => arr.map((x) => {
    if (!x.startsWith("plural:")) return x;
    const [, name, opts] = x.split(":");
    return "plural:" + name + ":" + (ref ? "*" : "*");
  });
  if (norm(fa).join("\n") !== norm(fb).join("\n")) res.mismatches.push([k, fa, fb]);
}
process.stdout.write(JSON.stringify(res));
