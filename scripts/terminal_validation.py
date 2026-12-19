"""Evaluate a fixed volatility-scaled 20-session terminal return distribution."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.return_model_research import (
    BLOCK_SESSIONS, EVALUATION_FROM, MIN_TRAIN, REPETITIONS, RESERVED_FROM,
    SEED, align_sessions, forward_labels, paired_gain, read_prices, trailing_features,
)
from src.publication import MARKETS

LEVELS = (0.1, 0.5, 0.9)


def loss(outcome, quantiles):
    """MAE for the median, and central 80% interval score. Smaller is better."""
    lo, center, hi = quantiles.T
    penalty = 10 * (np.maximum(lo - outcome, 0) + np.maximum(outcome - hi, 0))
    return {
        "mae": np.abs(outcome - center),
        "interval_score": hi - lo + penalty,
        "coverage": ((outcome >= lo) & (outcome <= hi)).astype(float),
    }


def forecasts(data):
    """Freeze each quarter's fitted distribution before seeing that quarter."""
    out, folds = [], []
    test = data.loc[data.index >= EVALUATION_FROM]
    for quarter, sample in test.groupby(test.index.to_period("Q")):
        train = data.loc[data.maturity < quarter.start_time]
        if len(train) < MIN_TRAIN:
            continue
        y = train.terminal_20d.to_numpy()
        scaled = y / train.volatility_20.to_numpy()
        q = np.quantile(scaled, LEVELS)
        baseline = np.broadcast_to(np.quantile(y, LEVELS), (len(sample), 3))
        adjusted = sample.volatility_20.to_numpy()[:, None] * q
        block = pd.DataFrame(index=sample.index)
        for model, pred in (("baseline", baseline), ("scaled", adjusted)):
            for key, values in loss(sample.terminal_20d.to_numpy(), pred).items():
                block[model + "_" + key] = values
        out.append(block)
        folds.append(dict(quarter=str(quarter), n=len(sample), train=len(train),
                          last_maturity=train.maturity.max().date().isoformat()))
    if not out:
        raise ValueError("no completed evaluation quarters")
    return pd.concat(out), folds


def study(path, market):
    rows = read_prices(path)
    prices, exceptions = align_sessions(rows, market)
    # Match the archived study's calendar grid and report every excluded date.
    features = trailing_features(prices, market)
    pool = features.join(forward_labels(prices.close))
    pool = pool.dropna(subset=["moodring_fixed_0_100", "terminal_20d", "maturity", "volatility_20"])
    pool = pool[pool.volatility_20 > 0]
    scored, folds = forecasts(pool)
    result = dict(n=len(scored), folds=folds, excluded_dates=exceptions,
                  missing_sessions=int(prices.close.isna().sum()),
                  input_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    for measure in ("mae", "interval_score", "coverage"):
        base, candidate = (scored[model+"_"+measure] for model in ("baseline", "scaled"))
        summary = {"baseline": float(base.mean()), "scaled": float(candidate.mean())}
        if measure != "coverage":
            summary.update(paired_gain(base - candidate, prices.index))
        result[measure] = summary
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = dict(start=str(EVALUATION_FROM.date()), excluded_from=str(RESERVED_FROM),
                  block=BLOCK_SESSIONS, draws=REPETITIONS, seed=SEED, markets={})
    for code in MARKETS:
        result = study(args.input / f"{code}-study.csv", code)
        report["markets"][code] = result
        print(code, result["n"], result["mae"], result["interval_score"], result["coverage"])
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
