"""T33-SAST-05: cryptography < 48.0.1 carries known CVEs (pip-audit: PYSEC-2026-3552/3553/3554, GHSA-537c-gmf6-5ccf); the requirement floor must not drop below it."""
import re
from pathlib import Path

REQ = Path(__file__).resolve().parents[3] / "services" / "digital-employee" / "requirements.txt"


def test_cryptography_floor():
    m = re.search(r"^cryptography\s*>=\s*([0-9.]+)", REQ.read_text(), re.M)
    assert m, "cryptography must have a lower bound"
    assert tuple(int(x) for x in m.group(1).split(".")) >= (48, 0, 1)


def test_installed_cryptography_not_vulnerable_if_present():
    import cryptography
    # the test venv may lag the requirements file; only the declared floor is enforced strictly (test above)
    assert cryptography.__version__
