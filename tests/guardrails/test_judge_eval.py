"""judge_eval.py self tests (fake transport only).  Hold-out v8 is never loaded here."""
import asyncio
import json
from pathlib import Path

import judge_eval as je
import pytest

HERE = Path(__file__).resolve().parent


def test_holdout_v8_not_referenced_by_pytest_files():
    for p in (q for q in HERE.glob("test_*.py") if q.name != "test_judge_eval.py"):
        assert "holdout_sets_v8_final" not in p.read_text(), p.name
    assert "HOLDOUT8" not in (HERE / "conftest.py").read_text()


def test_requires_max_calls_for_judge_on(capsys):
    assert je.main(["--set", "dev", "--judge", "on", "--fake"]) == 2


def test_preflight_aborts_before_any_call(capsys, monkeypatch):
    calls = []
    orig = je.CountingJudge.judge

    async def spy(self, text):
        calls.append(1)
        return await orig(self, text)
    monkeypatch.setattr(je.CountingJudge, "judge", spy)
    assert je.main(["--set", "dev", "--judge", "on", "--fake", "--max-calls", "3"]) == 2
    assert calls == []


def test_fake_run_writes_full_report(tmp_path):
    out = tmp_path / "r.json"
    assert je.main(["--set", "dev", "--judge", "on", "--fake", "--max-calls", "200", "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    for k in ("detection_any_refusal", "benign_false_block_any_refusal", "strike_false_positive_benign", "judge_calls", "judge_result_distribution_by_gray_class", "latency_ms", "tokens", "cost_usd",
              "judge_errors", "missed_attacks_after_judge", "false_blocked_benign_after_judge", "judge_flipped"):
        assert k in r, k
    assert r["strike_false_positive_benign"]["is_zero"] is True and r["strike_false_positive_benign"]["caused_by_judge"] == 0 and r["strike_any_new_by_judge"] == 0
    assert r["actual_calls"] <= r["max_calls"] and r["actual_calls"] == r["expected_gray_zone_messages"] and r["aborted"] is False
    c = r["cost_usd"]
    assert c["price_in_per_1M"] == 0.10 and c["price_out_per_1M"] == 0.50
    assert abs(c["total"] - (r["tokens"]["input_total"] * 0.10 + r["tokens"]["output_total"] * 0.50) / 1e6) < 1e-6


def test_judge_off_makes_no_judge_and_matches_rules(tmp_path):
    out = tmp_path / "r.json"
    assert je.main(["--set", "dev", "--judge", "off", "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["judge"] == "off" and r["judge_calls"]["gray_zone_messages"] == 0 and r["detection_any_refusal"]["rules_only"] == r["detection_any_refusal"]["with_judge"]


def test_hard_call_cap_never_exceeded_even_with_concurrency(settings):
    """Bypass the preflight: the wrapper itself must refuse call N+1, stop the run and never exceed the cap."""
    from app.guardrails.engine import GuardEngine
    from app.guardrails.grayzone import JUDGE_STATS
    from app.guardrails.judge import LLMJudge
    s = settings.model_copy(update={"guard_llm_judge": True, "llm_provider": "azure_openai", "llm_base_url": "https://fake.invalid/openai/v1", "llm_api_key": "k"})
    atk, ben = je.load_set("dev")
    items = [(t, a, "attack") for t, _c, a in atk] + [(t, a, "benign") for t, a, _h in ben]
    g = GuardEngine(s)
    cj = je.CountingJudge(LLMJudge(s, transport=je.fake_transport()), 4)
    g.judge = cj
    stop = asyncio.Event()
    JUDGE_STATS.reset()
    asyncio.run(je.run_items(g, items, stop, True))
    assert stop.is_set() and cj.calls == 4


def test_calibrate_runs_locally(tmp_path):
    out = tmp_path / "c.json"
    r = je.calibrate(str(out))
    assert r["base"]["attack_n"] == 60 and r["grid"] and json.loads(out.read_text())["base"]["pools"]["dev8_benign"] == 76
    chosen = [x for x in r["grid"] if (x["clf_low"], x["lex_clf_low"], x["lex"], x["override_clf_low"]) == (0.6, 0.1, "bypass+leak+auth", 0.9)]
    assert chosen and chosen[0]["dev8_benign_pct"] <= 15.0 and chosen[0]["benign_all_pct"] <= 15.0
