"""fix1 P-02 (incompatible fixture -> structured FIXTURE_UNAVAILABLE + FAILED PHI_ACCESS audit) and the create_suggestion / HINT consistency."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.clinical import rule_check_tool as T
from app.clinical.microsynth_adapter import FixtureIncompatible, MicroSynthDataset
from app.core.auth import AgentUserContext

REPO = Path(__file__).resolve().parents[3]
MINI = REPO / "tools" / "micro-synth" / "data" / "seed42-mini-v1"


class FakeDb:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def flush(self):
        pass

    def commit(self):
        pass


CTX = AgentUserContext(user_id="2001", login_name="tech_a", roles=["Results"])


def _settings(path):
    return SimpleNamespace(cdss_fixture_dir=str(path))


def _copy_with_manifest(tmp_path, small_fixture=None, **patch):
    d = tmp_path / "fx"
    shutil.copytree(small_fixture or MINI, d)
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    m.update(patch)
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return d


@pytest.fixture(scope="module")
def small_fixture(tmp_path_factory):
    from fixtures.cdss_support import generate_synth
    return generate_synth(42, tmp_path_factory.mktemp("small42"), profile="small")


def test_committed_mini_fixture_is_unavailable_not_a_500():
    """P-02: the repo's committed mini set is NOT adapter-compatible (adapter stays small-only by design) -> structured error + FAILED audit."""
    T._load.cache_clear()
    db = FakeDb()
    out = T.run_clinical_rule_check(db, _settings(MINI), CTX, {"mode": "mdro_screen"}, locale="en")
    assert out["available"] is False and out["error_code"] == "FIXTURE_UNAVAILABLE" and "--profile small" in out["summary_text"]
    assert [(r.action_type, r.outcome) for r in db.rows] == [("PHI_ACCESS", "FAILED")]


def test_small_fixture_runs(small_fixture):
    T._load.cache_clear()
    db = FakeDb()
    out = T.run_clinical_rule_check(db, _settings(small_fixture), CTX, {"mode": "mdro_screen"}, locale="en")
    assert out["available"] is True and [r.outcome for r in db.rows] == ["SUCCESS"]


@pytest.mark.parametrize("patch", [{"profile": "large"}, {"seed": 7}])
def test_incompatible_fixture_returns_structured_unavailable_and_failed_audit(tmp_path, small_fixture, patch):
    d = _copy_with_manifest(tmp_path, small_fixture, **patch)
    with pytest.raises(FixtureIncompatible):
        MicroSynthDataset(d)
    T._load.cache_clear()
    db = FakeDb()
    out = T.run_clinical_rule_check(db, _settings(d), CTX, {"mode": "ast_validate"}, locale="en")
    assert out["available"] is False and out["error_code"] == "FIXTURE_UNAVAILABLE"
    assert str(d) not in json.dumps(out)
    assert len(db.rows) == 1
    row = db.rows[0]
    assert row.action_type == "PHI_ACCESS" and row.outcome == "FAILED" and row.error_code == "FIXTURE_UNAVAILABLE"
    assert "SYN-" not in json.dumps(row.input_summary)


def test_broken_fixture_file_is_unavailable_not_an_exception(tmp_path, small_fixture):
    d = _copy_with_manifest(tmp_path, small_fixture)
    (d / "isolates.jsonl").write_text("{not json\n", encoding="utf-8")
    T._load.cache_clear()
    db = FakeDb()
    out = T.run_clinical_rule_check(db, _settings(d), CTX, {"mode": "ast_validate"}, locale="zh-TW")
    assert out["available"] is False and db.rows[0].outcome == "FAILED"


def test_chat_never_creates_a_task_even_if_the_llm_asks_for_it(small_fixture):
    T._load.cache_clear()
    db = FakeDb()
    iso = json.loads(open(small_fixture / "isolates.jsonl", encoding="utf-8").readline())["isolate_id"]
    out = T.run_clinical_rule_check(db, _settings(small_fixture), CTX, {"mode": "ast_validate", "isolate_ref": iso, "create_suggestion": True}, locale="en")
    assert "task" not in out and out["task_creation"] == "not_created_in_chat"
    assert "never creates tasks" in out["hint"]
