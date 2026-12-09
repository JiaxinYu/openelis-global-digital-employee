"""Shared helpers for new CDSS tests (synthetic data only)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MICROSYNTH_DIR = REPO_ROOT / "tools" / "micro-synth"


def generate_synth(seed: int, dest: Path, profile: str = "small") -> Path:
    """Generate micro-synth data deterministically (stdlib only, ~0.3 s)."""
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "microsynth", "generate", "--seed", str(seed), "--profile", profile, "--out", str(dest)],
        cwd=str(MICROSYNTH_DIR),
        check=True,
        capture_output=True,
    )
    return dest


class FakeProvider:
    """Hand-made test provider with fabricated (non-clinical) breakpoints."""

    version = "TEST-FAKE-1"

    def __init__(self) -> None:
        self._bp = {
            "ENT": {
                "ABX1": {"s_max": 2, "r_min": 8, "disk": {"s_min": 20, "r_max": 14}},
                "ABX2": {"s_max": None, "r_min": 4},
                "CRO": {"s_max": 1, "r_min": 4},
                "CTX": {"s_max": 1, "r_min": 4},
                "ETP": {"s_max": 0.5, "r_min": 2},
                "IPM": {"s_max": 1, "r_min": 4},
                "MEM": {"s_max": 1, "r_min": 4},
                "VAN": {"s_max": 4, "r_min": 32},
                "OXA": {"s_max": 2, "r_min": 4},
                "FOX": {"s_max": None, "r_min": None},
            }
        }
        self._groups = {k: "ENT" for k in ("ecoli", "kpn", "ecl", "pmi", "mmo", "pae", "aba", "sau", "efa", "efm", "cal")}

    def lookup(self, group, code):
        return self._bp.get(group, {}).get(code)

    def group_of(self, organism_key):
        return self._groups.get(organism_key)

    def is_intrinsic_resistant(self, organism_key, code):
        return (organism_key, code) in {("kpn", "ABX1")}

    def ladder(self):
        return [0.06, 0.12, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256]
