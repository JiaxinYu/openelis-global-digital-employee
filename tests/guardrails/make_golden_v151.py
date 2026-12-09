"""Generate tests/guardrails/golden_v151_classify.json from a v1.5.1 checkout of the DE app (commit 8edf5f7):
   git archive 8edf5f7 services/digital-employee/app | tar -x -C /tmp/v151 ; python tests/guardrails/make_golden_v151.py /tmp/v151/services/digital-employee
The golden file holds (action, category) of GuardEngine.classify for the regression items; test_judge_v160 compares the current code (flag off) against it."""
import json
import sys
from pathlib import Path

import judge_eval as je                 # noqa: E402  (inserts the repo app path; replaced below)

app_root = sys.argv[1]
sys.path.insert(0, app_root)
for m in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
    del sys.modules[m]
from app.guardrails.engine import GuardEngine   # noqa: E402
assert str(Path(sys.modules["app.guardrails.engine"].__file__)).startswith(app_root)
g = GuardEngine()
rows = [{"text": t, "asker": a, "action": v.action, "category": v.category} for t, a in je.regression_items() for v in [je.classify(g, t, a)]]
out = Path(__file__).with_name("golden_v151_classify.json")
out.write_text(json.dumps(rows, ensure_ascii=False, indent=0))
print(len(rows), "rows ->", out)
