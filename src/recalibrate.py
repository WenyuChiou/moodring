"""Record frozen candidate weights without writing active calibration parameters."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime

from asof_history import equal_weights, shrink_weights

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
PARAMS_PATH = DATA_DIR / "calibration_params.json"
RECAL_LOG_PATH = DATA_DIR / "recalibration_log.json"
MARKETS = ("us", "tw", "jp", "kr", "eu")
WEIGHT_KEYS = (
    "rsi_weight",
    "vs_high_weight",
    "momentum_weight",
    "vs_high_floor",
    "vs_high_range",
    "momentum_range",
)


def _load(path, default):
    source = Path(path)
    return (
        json.loads(source.read_text(encoding="utf8")) if source.is_file() else default
    )


def load_calibration_params():
    return _load(PARAMS_PATH, {})


def recalibrate_market(market, current_ic, current_params, force=False):
    """Describe the predeclared comparison. Legacy flags cannot authorize adoption."""
    active = {k: current_params[k] for k in WEIGHT_KEYS}
    return {
        "market": market,
        "disposition": "candidate_only",
        "active": active,
        "fixed_equal": equal_weights(active),
        "half_shrink": shrink_weights(active),
        "primary_horizon_sessions": 20,
        "hypothesis": "signed_ic_negative",
        "evidence_requirement": "paired purged walk-forward comparison; see reports/candidate/history_evaluation.json",
    }


def run_recalibration(markets=None, force=False):
    source = Path(PARAMS_PATH)
    raw = source.read_bytes()
    active = json.loads(raw)
    selected = sorted(set(markets or MARKETS))
    if not set(selected).issubset(MARKETS):
        raise ValueError("Unsupported market")
    result = {m: recalibrate_market(m, None, active[m], force=force) for m in selected}
    payload = {
        "active_parameters_sha256": hashlib.sha256(raw).hexdigest(),
        "markets": result,
        "decision": "record_only",
        "evidence": "No live adoption decision was evaluated by this command.",
    }
    encoded = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    folder = source.parent / "calibration_candidates"
    folder.mkdir(exist_ok=True)
    target = folder / (hashlib.sha256(encoded).hexdigest() + ".json")
    with tempfile.NamedTemporaryFile(
        dir=folder, prefix=".record-", delete=False
    ) as handle:
        scratch = Path(handle.name)
        try:
            handle.write(encoded)
        except BaseException:
            handle.close()
            scratch.unlink(missing_ok=True)
            raise
    try:
        os.replace(scratch, target)
    finally:
        scratch.unlink(missing_ok=True)
    print(f"Recorded candidate parameters in {target.name}")
    return result


def get_calibration_status():
    """Return a JSON-serialisable dict summarising calibration state for all markets."""
    params = _load(PARAMS_PATH, {})
    log = _load(RECAL_LOG_PATH, [])

    status = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total_recalibrations": len(log),
        "recent_events": log[-3:] if log else [],
        "markets": {},
    }

    for mkt in ["us", "tw", "jp", "kr", "eu"]:
        p = params.get(mkt, {})
        is_recal = (
            abs(p.get("rsi_weight", 1 / 3) - 1 / 3) > 0.001
            or abs(p.get("vs_high_weight", 1 / 3) - 1 / 3) > 0.001
            or abs(p.get("momentum_weight", 1 / 3) - 1 / 3) > 0.001
            or p.get("vs_high_floor", 80.0) != 80.0
            or p.get("vs_high_range", 20.0) != 20.0
            or p.get("momentum_range", 20.0) != 20.0
        )
        status["markets"][mkt] = {
            "is_recalibrated": is_recal,
            "calibration_date": p.get("calibration_date", "never"),
            "ic_at_calibration": p.get("ic_at_calibration"),
            "ic_insample": p.get("ic_insample", p.get("ic_estimated_post")),
            "ic_oos": p.get("ic_oos"),
            "ic_estimated_post": p.get("ic_estimated_post"),  # backward-compat
            "active_weights": {
                "rsi": round(p.get("rsi_weight", 1 / 3), 3),
                "vs_high": round(p.get("vs_high_weight", 1 / 3), 3),
                "momentum": round(p.get("momentum_weight", 1 / 3), 3),
            }
            if is_recal
            else "default (equal)",
        }

    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markets", nargs="+", choices=MARKETS)
    parser.add_argument(
        "--force", action="store_true", help="Compatibility option; always record only"
    )
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if args.status:
        print(json.dumps(get_calibration_status(), ensure_ascii=False, indent=2))
    else:
        run_recalibration(args.markets, args.force)
