"""Evaluate the first eligible Taiwan forward cohort once, on the local ledger."""
import argparse
import json
import math
from contextlib import closing
from datetime import datetime
from pathlib import Path
import random
import sqlite3
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.asof_history import _percentile, spearman
from src.publication import _FileLock
from scripts.moodring_release import write_atomic


PROTOCOL = "tw-next-close-20-first-ten-v1"
MIN_TRAIN = 10
COHORT_SIZE = 10
REPETITIONS = 2000
SEED = 20261202


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Missing timezone on forward-ledger timestamp")
    return result


def fits(prior, score, field):
    scores = [row[field] for row in prior]
    returns = [row["return_pct"] for row in prior]
    x, y = mean(scores), mean(returns)
    variance = sum((v - x) ** 2 for v in scores)
    slope = 0.0
    if variance:
        slope = min(0.0, sum((a - x) * (b - y) for a, b in zip(scores, returns, strict=True)) / variance)
    low, high = _percentile(scores, 0.2), _percentile(scores, 0.8)
    group = "middle"
    if low < high:
        group = "low" if score <= low else "high" if score >= high else group
    return y + slope * (score - x), group


def cohort(rows):
    """Admit dates in order, never replace an earlier unpaired eligible signal."""
    signals = sorted(rows, key=lambda row: row["day"])
    selected, previous_exit = [], ""
    for row in signals:
        day = row["day"]
        if day < previous_exit:
            continue
        published_at = timestamp(row["published_at"])
        prior = [
            item for item in signals
            if item["exit_date"] is not None and item["exit_date"] < day
            and timestamp(item["settled_at"]) < published_at
        ]
        if len(prior) < MIN_TRAIN:
            continue
        if row["exit_date"] is None:
            break
        actual = row["return_pct"]
        if not math.isfinite(actual) or not day < row["entry_date"] < row["exit_date"]:
            raise ValueError("Malformed matured Taiwan outcome")
        active, active_group = fits(prior, row["active_score"], "active_score")
        equal, equal_group = fits(prior, row["equal_score"], "equal_score")
        selected.append({
            **row, "training_n": len(prior), "active": active, "equal": equal,
            "mean": mean(item["return_pct"] for item in prior),
            "active_group": active_group, "equal_group": equal_group,
        })
        previous_exit = row["exit_date"]
        if len(selected) == COHORT_SIZE:
            break
    return selected


def metrics(rows):
    returns = [row["return_pct"] for row in rows]
    result = {}
    for model in ("active", "equal", "mean"):
        result[model + "_mae_pp"] = mean(abs(y - row[model]) for row, y in zip(rows, returns, strict=True))
        if model != "mean":
            result[model + "_ic"] = spearman([row[model + "_score"] for row in rows], returns)
            low = [r["return_pct"] for r in rows if r[model + "_group"] == "low"]
            high = [r["return_pct"] for r in rows if r[model + "_group"] == "high"]
            result[model + "_spread_pp"] = mean(low) - mean(high) if low and high else None
    for model in ("equal", "mean"):
        result["active_gain_over_" + model] = result[model + "_mae_pp"] - result["active_mae_pp"]
    return result


def assess(rows):
    pooled = metrics(rows)
    middle = COHORT_SIZE // 2
    folds = [metrics(rows[:middle]), metrics(rows[middle:])]
    # Use paired moving blocks of neighboring nonoverlapping outcome windows.
    rng = random.Random(SEED)
    draws = []
    for _ in range(REPETITIONS):
        subset = []
        for _ in range(middle):
            i = rng.randrange(COHORT_SIZE - 1)
            subset.extend(rows[i:i + 2])
        draws.append(metrics(subset))
    intervals = {}
    for key in pooled:
        finite = [draw[key] for draw in draws if draw[key] is not None and math.isfinite(draw[key])]
        intervals[key] = [_percentile(finite, 0.025), _percentile(finite, 0.975)] if len(finite) >= 1900 else None
    passed = all(
        part["active_ic"] is not None and part["active_ic"] < 0
        and part["active_spread_pp"] is not None and part["active_spread_pp"] > 0
        for part in folds
    ) and all(
        intervals[key] and intervals[key][bound] * sign > 0
        for key, bound, sign in (("active_ic", 1, -1), ("active_spread_pp", 0, 1),
                                 ("active_gain_over_equal", 0, 1), ("active_gain_over_mean", 0, 1))
    )
    return {
        "protocol": PROTOCOL, "status": "evaluated", "n": len(rows), "pooled": pooled,
        "two_chronological_halves": folds, "paired_intervals_95pct": intervals,
        "supports_prediction": bool(passed), "rows": rows,
    }


def evaluate(ledger, report):
    if not ledger.is_file():
        if report.is_file():
            raise ValueError("Existing report cannot be verified without its source ledger")
        return {"status": "collecting", "eligible_disjoint": 0, "required": COHORT_SIZE}
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        study_id = db.execute("SELECT id FROM study WHERE slot=1").fetchone()[0]
        if report.is_file():
            return sealed_status(report, study_id)
        rows = [dict(row) for row in db.execute(
            "SELECT s.day, s.published_at, s.active_score, s.equal_score, "
            "s.receipt_sha256 AS score_receipt, s.params_sha256, r.receipt_sha256 AS outcome_receipt, "
            "r.entry_date, r.exit_date, r.return_pct, r.settled_at "
            "FROM observations s LEFT JOIN outcomes r ON s.day=r.day AND r.settled_at IS NOT NULL "
            "WHERE s.published_at IS NOT NULL ORDER BY s.day"
        )]
    selected = cohort(rows)
    if len(selected) < COHORT_SIZE:
        return {"status": "collecting", "eligible_disjoint": len(selected), "required": COHORT_SIZE}
    result = assess(selected)
    result["study_id"] = study_id
    report.parent.mkdir(parents=True, exist_ok=True)
    with _FileLock(report.with_name(report.name + ".lock")):
        if report.is_file():
            return sealed_status(report, study_id)
        write_atomic(report, (json.dumps(result, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    return {"status": "evaluated", "n": result["n"], "supports_prediction": result["supports_prediction"]}


def sealed_status(report, study_id):
    prior = json.loads(report.read_bytes())
    if prior.get("protocol") != PROTOCOL or prior.get("status") != "evaluated" or prior.get("study_id") != study_id:
        raise ValueError("Existing report is unrelated to this ledger and frozen cohort")
    return {"status": "already_evaluated", "n": prior["n"], "supports_prediction": prior["supports_prediction"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    arguments = parser.parse_args()
    print(json.dumps(evaluate(arguments.ledger, arguments.report), sort_keys=True))


if __name__ == "__main__":
    main()
