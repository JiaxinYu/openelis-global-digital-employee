"""Deterministic writers: JSONL (sorted keys, LF), JSON, manifest with sha256 per file."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import SCHEMA_VERSION, __version__
from . import breakpoints as B
from .build import build

HERE = Path(__file__).resolve().parent
JSONL_FILES = ["patients", "encounters", "specimens", "culture_readings", "report_versions", "isolates", "ast_runs",
               "ast_readings", "confirm_tests", "critical_communications", "prior_history", "truth_labels"]
REQUIRED_ORDER = {"patients": "patient_id", "encounters": "encounter_id", "specimens": "case_id",
                  "culture_readings": "reading_id", "report_versions": "report_version_id", "isolates": "isolate_id",
                  "ast_runs": "ast_run_id", "ast_readings": "reading_id", "confirm_tests": "confirm_id",
                  "critical_communications": "communication_id", "prior_history": "history_id",
                  "truth_labels": "isolate_id"}


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def generate(seed, profile, out_dir, overrides=None, inject_dirty=False):
    ctx = build(seed, profile, overrides, inject_dirty)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in JSONL_FILES:
        rows = [{k: v for k, v in row.items() if not k.startswith("_")} for row in ctx.rows[name]]
        p = out / f"{name}.jsonl"
        with open(p, "wb") as f:
            for row in rows:
                f.write((_dumps(row) + "\n").encode("utf-8"))
        files[p.name] = {"records": len(rows), "sha256": sha256_file(p)}
    p = out / "breakpoints_synthetic.json"
    p.write_bytes((json.dumps(B.as_json(), ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"))
    files[p.name] = {"records": None, "sha256": sha256_file(p)}
    mp = out / "mapping.md"
    mp.write_bytes((HERE / "mapping.md").read_bytes())
    files[mp.name] = {"records": None, "sha256": sha256_file(mp)}
    manifest = {
        "_disclaimer": "SYNTHETIC, NON-CLINICAL TEST DATA. 合成、非臨床、僅供測試。",
        "generator": "microsynth", "generator_version": __version__, "schema_version": SCHEMA_VERSION,
        "seed": seed, "profile": profile, "inject_dirty": bool(inject_dirty),
        "prevalence": ctx.prof["prevalence"], "start_date": ctx.prof["start_date"], "days": ctx.prof["days"],
        "breakpoint_version": B.VERSION, "files": files,
    }
    mf = out / "manifest.json"
    mf.write_bytes((json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"))
    return manifest


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_dir(d):
    d = Path(d)
    data = {n: read_jsonl(d / f"{n}.jsonl") for n in JSONL_FILES}
    data["breakpoints"] = json.loads((d / "breakpoints_synthetic.json").read_text(encoding="utf-8"))
    data["manifest"] = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    return data
