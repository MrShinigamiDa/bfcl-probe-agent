import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Fresh databases and trace dir per test; never touch data/ or runs/."""
    monkeypatch.setenv("APP_DB", str(tmp_path / "app.db"))
    monkeypatch.setenv("CHECKPOINT_DB", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("FAULT_AFTER_STEP", "0")
    monkeypatch.setenv("FAULT_CHECKER", "")
    monkeypatch.setenv("BFCLP_EXTRA_DOCS", "")
    from bfcl_probe import config

    monkeypatch.setattr(config, "RUNS_DIR", tmp_path / "runs")
    yield tmp_path
