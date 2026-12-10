"""Adapter: micro-synth JSONL (small profile, seeds 42/43/44) -> rule inputs.

Reads local files only (synthetic data). Does not import tools/micro-synth.
Yeast isolates are marked ``is_yeast`` so antibacterial rules do not run on them.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

from app.clinical.ast_rules import IsolateInput, ReadingInput, SyntheticBreakpointProvider

SUPPORTED_SEEDS = (42, 43, 44)
SUPPORTED_PROFILE = "small"   # deliberate (test_adapter_rejects_unsupported_profile): the committed mini set is too small for the rule coverage; generate small with `python -m microsynth generate --seed 42 --profile small`


class FixtureIncompatible(ValueError):
    """Fixture directory exists but is not a profile / seed this adapter can read."""


def _jsonl(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


class MicroSynthDataset:
    def __init__(self, data_dir: str | Path) -> None:
        self.dir = Path(data_dir)
        manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("profile") != SUPPORTED_PROFILE or int(manifest.get("seed", -1)) not in SUPPORTED_SEEDS:
            raise FixtureIncompatible("adapter supports only micro-synth small profile with seed 42/43/44")
        self.seed = int(manifest["seed"])
        self.provider = SyntheticBreakpointProvider(self.dir / "breakpoints_synthetic.json")
        self._isolates = list(_jsonl(self.dir / "isolates.jsonl"))
        runs: Dict[str, List[dict]] = defaultdict(list)
        for r in _jsonl(self.dir / "ast_runs.jsonl"):
            runs[r["isolate_id"]].append(r)
        readings: Dict[str, List[dict]] = defaultdict(list)
        for r in _jsonl(self.dir / "ast_readings.jsonl"):
            readings[r["isolate_id"]].append(r)
        confirms: Dict[str, List[dict]] = defaultdict(list)
        for r in _jsonl(self.dir / "confirm_tests.jsonl"):
            confirms[r["isolate_id"]].append(r)
        self._runs, self._readings, self._confirms = runs, readings, confirms
        self.truth: Dict[str, dict] = {t["isolate_id"]: t for t in _jsonl(self.dir / "truth_labels.jsonl")}

    def isolate_ids(self) -> List[str]:
        return [i["isolate_id"] for i in self._isolates]

    def build_input(self, isolate_id: str) -> IsolateInput:
        iso = next(i for i in self._isolates if i["isolate_id"] == isolate_id)
        flags: List[str] = []
        for run in self._runs.get(isolate_id, []):
            flags.extend(run.get("analyzer_expert_flags") or [])
        report_flags = list(iso.get("phenotype_tags") or [])
        if iso.get("phenotype_text"):
            report_flags.append(str(iso["phenotype_text"]))
        rds = [
            ReadingInput(
                antibiotic_code=r["antibiotic_code"],
                method=r["method"],
                raw_text=r.get("raw_text"),
                disk_mm=r.get("disk_mm"),
                instrument_sir=r.get("instrument_interpretation"),
                override_sir=r.get("override_interpretation"),
                reported_sir=r.get("interpretation"),
            )
            for r in sorted(self._readings.get(isolate_id, []), key=lambda x: x.get("entry_sequence", 0))
        ]
        return IsolateInput(
            isolate_id=isolate_id,
            organism_key=iso["organism_key"],
            organism_name=iso.get("organism_name", ""),
            is_yeast=(iso.get("gram_stain") == "YEAST") or iso.get("organism_group") == "YEAST",
            readings=rds,
            analyzer_flags=flags,
            report_flags=report_flags,
            confirm_tests=[
                {"test_type": c["test_type"], "result": c["result"]} for c in self._confirms.get(isolate_id, [])
            ],
        )

    def iter_inputs(self) -> Iterator[Tuple[IsolateInput, dict]]:
        for iid in self.isolate_ids():
            yield self.build_input(iid), self.truth[iid]
