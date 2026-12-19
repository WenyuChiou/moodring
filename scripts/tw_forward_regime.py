"""Assess fixed, prospective Taiwan cohorts by trailing TAIEX price trend."""

import argparse
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path
import random
import sqlite3
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.moodring_release import write_atomic  # noqa: E402
from scripts.tw_forward_evaluate import COHORT_SIZE as PILOT_WINDOWS, MIN_TRAIN, fits, metrics, timestamp  # noqa: E402
from src.asof_history import _percentile  # noqa: E402
from src.market_sessions import get_calendar  # noqa: E402
from src.publication import _FileLock  # noqa: E402
from src.twse_prices import URL as TWSE_URL  # noqa: E402


PROTOCOL = "tw-forward-trailing-20-regimes-v1"
REGIMES = ("up_or_flat", "down")
REQUIRED = 85
HORIZON = 20
BLOCK = 5
REPETITIONS = 4000
SEED = 20261203
INTERVAL_TAIL = 0.05 / len(REGIMES) / 2
CONTRAST_BASELINES = ("equal", "mean")
CONTRAST_DIRECTION = "down_minus_up_or_flat"
CONTRAST_SEED = 20261204
CONTRAST_TAIL = 0.05 / len(CONTRAST_BASELINES) / 2


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode("utf-8")


def close_prices(row):
    source_json = row["source_json"]
    if digest(source_json) != row["score_receipt"]:
        raise ValueError("Stored TAIEX score receipt SHA256 differs")
    source = json.loads(source_json)
    window = source["price_window"]
    if (source["provider"] != "Taiwan Stock Exchange" or source["url"] != TWSE_URL
            or source["as_of"] != row["day"] or window["ticker"] != "TAIEX"
            or window["calendar"] != "XTAI" or window["auto_adjust"] is not False
            or timestamp(source["fetched_at"]) != timestamp(row["source_available_at"])):
        raise ValueError("Invalid official TAIEX signal evidence")
    trailing = window["rows"][-(HORIZON + 1):]
    if len(trailing) != HORIZON + 1 or trailing[-1]["session_date"] != row["day"]:
        raise ValueError("TAIEX regime evidence must finish at the signal session")
    return trailing


def load_forward(ledger):
    """Only the original local research registry may supply scores and outcomes."""
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        study_id = db.execute("SELECT id FROM study WHERE slot=1").fetchone()[0]
        rows = [dict(row) for row in db.execute("""
            SELECT o.day, o.source_available_at, o.published_at, o.active_score, o.equal_score,
                   o.params_sha256, o.implementation_json, o.receipt_sha256 AS score_receipt,
                   s.source_json, r.entry_date, r.exit_date, r.entry_close, r.exit_close,
                   r.return_pct, r.settled_at, r.receipt_sha256 AS outcome_receipt
            FROM observations o LEFT JOIN receipts s ON s.sha256=o.receipt_sha256
            LEFT JOIN outcomes r ON r.day=o.day AND r.settled_at IS NOT NULL
            WHERE o.published_at IS NOT NULL ORDER BY o.day
        """)]
    if not rows:
        return study_id, None, []

    first_day, last_day = date.fromisoformat(rows[0]["day"]), date.fromisoformat(rows[-1]["day"])
    schedule = get_calendar("XTAI").schedule(first_day - timedelta(days=60), last_day + timedelta(days=60))
    dates = [stamp.date().isoformat() for stamp in schedule.index]
    closes = [stamp.to_pydatetime() for stamp in schedule["market_close"]]
    positions = {day: index for index, day in enumerate(dates)}
    for row in rows:
        index = positions.get(row["day"], -1)
        prices = close_prices(row)
        if index < HORIZON or [p["session_date"] for p in prices] != dates[index - HORIZON:index + 1]:
            raise ValueError("TAIEX regime evidence lacks consecutive official sessions")
        before, after = (prices[i]["adjusted_close"] for i in (0, -1))
        if any(not math.isfinite(price) or price <= 0 for price in (before, after)):
            raise ValueError("Invalid official TAIEX regime close")
        row["regime"] = "up_or_flat" if after >= before else "down"
        row["published"] = timestamp(row["published_at"])
        if not closes[index] <= timestamp(row["source_available_at"]) <= row["published"] < closes[index + 1]:
            raise ValueError("TAIEX signal was not captured within its as-of window")
        if row["exit_date"] is not None:
            row["settled"] = timestamp(row["settled_at"])
            exit_index = index + 1 + HORIZON
            if (row["entry_date"] != dates[index + 1] or row["exit_date"] != dates[exit_index]
                    or row["settled"] < closes[exit_index]
                    or any(not math.isfinite(p) or p <= 0 for p in (row["entry_close"], row["exit_close"]))
                    or not math.isclose(row["return_pct"], (row["exit_close"] / row["entry_close"] - 1) * 100,
                                        rel_tol=1e-12, abs_tol=1e-12)):
                raise ValueError("TAIEX outcome does not match its next-close-to-20-session label")
        row["model"] = (
            row["params_sha256"], json.loads(row["implementation_json"])["src/score_components.py"],
        )
    return study_id, rows[0]["model"], rows


def cohorts(rows):
    """Take the earliest eligible windows, with one clock across both regimes."""
    selected, previous_exit = {name: [] for name in REGIMES}, ""
    for row in rows:
        group = selected[row["regime"]]
        if len(group) == REQUIRED or row["day"] < previous_exit:
            continue
        prior = [p for p in rows if p["exit_date"] and p["exit_date"] < row["day"] and p["settled"] < row["published"]]
        if len(prior) < MIN_TRAIN:
            continue
        if row["exit_date"] is None:
            break
        group.append((row, prior))
        previous_exit = row["exit_date"]
    return selected


def fitted_predictions(selected):
    rows = []
    for row, prior in selected:
        active, active_group = fits(prior, row["active_score"], "active_score")
        equal, equal_group = fits(prior, row["equal_score"], "equal_score")
        rows.append({**row, "active": active, "equal": equal, "mean": mean(p["return_pct"] for p in prior),
                     "active_group": active_group, "equal_group": equal_group})
    return rows


def moving_block_samples(rows, seed):
    rng = random.Random(seed)
    for _ in range(REPETITIONS):
        sample = []
        while len(sample) < len(rows):
            start = rng.randrange(len(rows) - BLOCK + 1)
            sample.extend(rows[start:start + BLOCK])
        yield sample[:len(rows)]


def assess(selected):
    return bootstrap_metrics(fitted_predictions(selected))


def bootstrap_metrics(rows):
    if len(rows) != REQUIRED:
        raise ValueError("Only the fixed-size prospective cohort may be assessed")
    point = metrics(rows)
    midpoint = len(rows) // 2
    halves = [metrics(rows[:midpoint]), metrics(rows[midpoint:])]
    draws = {name: [] for name in point}
    for sample in moving_block_samples(rows, SEED):
        for name, value in metrics(sample).items():
            if value is not None and math.isfinite(value):
                draws[name].append(value)
    intervals = {
        name: [_percentile(values, INTERVAL_TAIL), _percentile(values, 1 - INTERVAL_TAIL)]
        if len(values) >= math.ceil(0.95 * REPETITIONS) else None
        for name, values in draws.items()
    }
    correct_signs = all(half["active_ic"] is not None and half["active_ic"] < 0
                        and half["active_spread_pp"] is not None and half["active_spread_pp"] > 0 for half in halves)
    comparisons = (("active_ic", 1, -1), ("active_spread_pp", 0, 1),
                   ("active_gain_over_equal", 0, 1), ("active_gain_over_mean", 0, 1))
    support = correct_signs and all(intervals[key] and sign * intervals[key][bound] > 0
                                   for key, bound, sign in comparisons)
    return {
        "metrics": point,
        "intervals_97_5pct": intervals,
        "two_halves_consistent": correct_signs,
        "tail_counts": {group: sum(row["active_group"] == group for row in rows) for group in ("low", "high")},
        "supports_prediction": bool(support),
    }


def gain_deltas(sample):
    groups = {name: [] for name in REGIMES}
    for regime, gains in sample:
        groups[regime].append(gains)
    if not all(groups.values()):
        return None
    return tuple(
        mean(gains[index] for gains in groups["down"]) - mean(gains[index] for gains in groups["up_or_flat"])
        for index in range(len(CONTRAST_BASELINES))
    )


def bootstrap_contrast(rows):
    """Compare paired MAE gains between regimes within the pooled chronological sequence."""
    chronological = sorted(rows, key=lambda row: row["day"])
    if len(chronological) != len(REGIMES) * REQUIRED or any(
        sum(row["regime"] == name for row in chronological) != REQUIRED for name in REGIMES
    ):
        raise ValueError("A regime contrast requires both fixed-size forward cohorts")
    paired = []
    for row in chronological:
        actual = row["return_pct"]
        active_error = abs(actual - row["active"])
        paired.append((row["regime"], tuple(abs(actual - row[name]) - active_error for name in CONTRAST_BASELINES)))
    point = gain_deltas(paired)
    draws = [delta for sample in moving_block_samples(paired, CONTRAST_SEED) if (delta := gain_deltas(sample)) is not None]
    results = {}
    for index, name in enumerate(CONTRAST_BASELINES):
        finite = [delta[index] for delta in draws if math.isfinite(delta[index])]
        interval = ([_percentile(finite, CONTRAST_TAIL), _percentile(finite, 1 - CONTRAST_TAIL)]
                    if len(finite) >= math.ceil(0.95 * REPETITIONS) else None)
        results[name] = {
            "delta_gain_pp": point[index], "interval_97_5pct": interval,
            "supports_difference": bool(interval and (interval[0] > 0 or interval[1] < 0)),
        }
    return {"status": "evaluated", "direction": CONTRAST_DIRECTION,
            "required_per_regime": REQUIRED, "baseline_results": results}


def seal(report, study_id, model, selected):
    ready = {name: rows for name, rows in selected.items() if len(rows) == REQUIRED}
    if not ready and not report.exists():
        return {}, None
    report.parent.mkdir(parents=True, exist_ok=True)
    with _FileLock(report.with_name(report.name + ".lock")):
        record = {"protocol": PROTOCOL, "study_id": study_id, "model": list(model) if model else None, "regimes": {}}
        if report.is_file():
            saved = json.loads(report.read_bytes())
            if any(saved.get(key) != record[key] for key in ("protocol", "study_id", "model")):
                raise ValueError("Existing regime result is unrelated to the pinned forward ledger and model")
            record = saved
        results = record["regimes"]
        if set(results) - set(ready):
            raise ValueError("Previously sealed regime is absent from the forward ledger")
        if "contrast" in record and set(results) != set(REGIMES):
            raise ValueError("A sealed contrast requires both sealed forward cohorts")
        changed = False
        row_hashes = {}

        def fingerprint_row(row):
            day = row["day"]
            if day not in row_hashes:
                keys = ("day", "score_receipt", "outcome_receipt", "published_at", "settled_at", "entry_date",
                        "exit_date", "active_score", "equal_score", "return_pct")
                row_hashes[day] = hashlib.sha256(json_bytes([row[key] for key in keys])).hexdigest()
            return row_hashes[day]

        for name, rows in ready.items():
            # Bind the exact score, outcome, maturity and training evidence for each fixed prefix.
            identity = [[fingerprint_row(row), [fingerprint_row(p) for p in prior]] for row, prior in rows]
            fingerprint = hashlib.sha256(json_bytes(identity)).hexdigest()
            if name in results:
                if results[name]["cohort_sha256"] != fingerprint:
                    raise ValueError("Previously sealed Taiwan regime cohort changed")
            else:
                results[name] = {"cohort_sha256": fingerprint, "result": assess(rows)}
                changed = True
        if set(results) == set(REGIMES) and "contrast" not in record:
            record["contrast"] = bootstrap_contrast([row for name in REGIMES for row in fitted_predictions(ready[name])])
            changed = True
        if changed:
            write_atomic(report, json_bytes(record))
        return {name: value["result"] for name, value in results.items()}, record.get("contrast")


def evaluate(ledger, report):
    if ledger.resolve() == report.resolve():
        raise ValueError("Prospective ledger and private report must be separate")
    ledger_exists = ledger.is_file()
    if not ledger_exists and report.exists():
        raise ValueError("Existing regime report cannot be verified without its forward ledger")
    study_id, model, rows = load_forward(ledger) if ledger_exists else (None, None, [])
    compatible = [row for row in rows if row["model"] == model]
    selected = cohorts(compatible)
    sealed, contrast = seal(report, study_id, model, selected)
    return {
        "schema_version": 1, "protocol": PROTOCOL, "pilot_windows": PILOT_WINDOWS, "forecast_enabled": False,
        "status": {0: "evidence_insufficient", 1: "partially_evaluated", 2: "evaluated"}[len(sealed)],
        "excluded_model_variants": len(rows) - len(compatible),
        "contrast": contrast if contrast is not None else {"status": "evidence_insufficient",
                    "direction": CONTRAST_DIRECTION, "required_per_regime": REQUIRED},
        "regimes": {name: {
            "status": "evaluated" if name in sealed else "evidence_insufficient",
            "eligible_disjoint": len(selected[name]), "required": REQUIRED,
            **sealed.get(name, {}),
        } for name in REGIMES},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True, help="local forward SQLite registry")
    parser.add_argument("--report", type=Path, required=True, help="private file for fixed cohort results")
    args = parser.parse_args()
    print(json_bytes(evaluate(args.ledger, args.report)).decode("utf-8"), end="")


if __name__ == "__main__":
    main()
