"""R0 golden: routing (tool + arguments + content hash) of the UNMODIFIED mock provider for every
prompt-like string literal found in the existing tests, the widget quick prompts, scenario YAMLs and
sim/test_titles.json. Generated once at the baseline (commit 204764c code); the compatibility test
replays the stored prompt list and asserts byte-identical routing."""
from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TD = HERE.parent
GOLDEN_PATH = HERE / "prompt_routing_golden_R0_v1.json"
NEW_TEST_PREFIXES = ("test_cdss_", "test_collab_", "test_provider_", "cdss_", "run_cdss_")


def _is_new(p: Path) -> bool:
    return p.name.startswith(NEW_TEST_PREFIXES) or "cdss" in p.parts


def collect_prompts() -> list:
    out = set()
    for p in sorted(TD.rglob("*.py")):
        if _is_new(p) or ".venv" in p.parts or "__pycache__" in p.parts or "logs" in p.parts:
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                s = n.value.strip()
                if 4 <= len(s) <= 160 and "\n" not in s:
                    out.add(s)
    for p in sorted(list(TD.glob("e2e/*.mjs")) + list(TD.glob("sim/e2e/*.mjs"))):
        for m in re.finditer(r"""(?:"([^"\n]{4,160})"|'([^'\n]{4,160})')""", p.read_text(encoding="utf-8")):
            out.add((m.group(1) or m.group(2)).strip())
    for p in sorted((TD / "sim" / "scenarios").glob("*.yaml")):
        for m in re.finditer(r"prompt:\s*(.+)", p.read_text(encoding="utf-8")):
            out.add(m.group(1).strip().strip("'\""))
    titles = json.loads((TD / "sim" / "test_titles.json").read_text(encoding="utf-8"))
    out.update(v for v in titles.values() if isinstance(v, str))
    repo = TD.parents[1]
    msgs = (repo / "frontend/src/components/digitalEmployee/i18n/messages.js").read_text(encoding="utf-8")
    for m in re.finditer(r'"digitalEmployee\.chat\.prompt\.[A-Za-z]+":\s*"([^"]+)"', msgs):
        out.add(m.group(1))
    return sorted(out)


def route(prompt: str, locale: str) -> dict:
    from app.llm.mock_provider import MockLLMProvider

    prov = MockLLMProvider()
    allowed = ["REPORT_LAB_VOLUME", "REPORT_TAT_SUMMARY", "REPORT_PENDING_VALIDATION",
               "MONITOR_OVERDUE_TESTS", "MONITOR_ABNORMAL_RESULTS", "MONITOR_OPEN_NONCONFORMITIES"]
    try:
        r = asyncio.run(prov.generate(messages=[{"role": "user", "content": prompt}], locale=locale,
                                      page_context=None, allowed_templates=allowed))
    except Exception as exc:  # pragma: no cover
        return {"error": type(exc).__name__}
    return {
        "tools": [{"name": t.name, "args": t.arguments} for t in r.tool_calls],
        "content_sha256": hashlib.sha256(r.content.encode("utf-8")).hexdigest(),
        "refused_auto_submit": r.refused_auto_submit,
        "links": r.links,
    }


def build(prompts=None) -> dict:
    prompts = prompts if prompts is not None else collect_prompts()
    return {"note": "R0 baseline routing of unmodified MockLLMProvider (204764c). Do not regenerate after P4.",
            "prompts": prompts,
            "routes": {f"{loc}|{p}": route(p, loc) for p in prompts for loc in ("en", "zh-TW")}}


if __name__ == "__main__":
    sys.path.insert(0, str(TD.parents[1] / "services" / "digital-employee"))
    if GOLDEN_PATH.exists():
        raise SystemExit(f"{GOLDEN_PATH.name} already exists; refusing to overwrite")
    g = build()
    GOLDEN_PATH.write_text(json.dumps(g, ensure_ascii=False, sort_keys=True, indent=0), encoding="utf-8")
    print(len(g["prompts"]), "prompts;", len(g["routes"]), "routes")
