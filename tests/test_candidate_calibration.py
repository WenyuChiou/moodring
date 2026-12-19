import json
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import recalibrate
from score_components import components


@pytest.mark.parametrize("value", [-0.1, float("inf"), float("nan")])
def test_invalid_weight_cannot_publish(value):
    with pytest.raises(ValueError):
        components({}, "SPY", {"rsi_weight": value})


def test_force_records_only_and_repeats_identically(monkeypatch, tmp_path):
    active = tmp_path / "calibration_params.json"
    original = (ROOT / "data" / active.name).read_bytes()
    active.write_bytes(original)
    monkeypatch.setattr(recalibrate, "PARAMS_PATH", active)
    first = recalibrate.run_recalibration(["us"], force=True)
    second = recalibrate.run_recalibration(["us"])
    assert first == second
    assert active.read_bytes() == original
    saved = list((tmp_path / "calibration_candidates").glob("*.json"))
    assert len(saved) == 1
    record = json.loads(saved[0].read_text())
    assert (
        record["markets"]["us"]["active"]["rsi_weight"]
        == json.loads(original)["us"]["rsi_weight"]
    )
    assert (
        record["markets"]["us"]["half_shrink"]["rsi_weight"]
        != record["markets"]["us"]["active"]["rsi_weight"]
    )
    assert record["decision"] == "record_only"
