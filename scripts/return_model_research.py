"""Compare fixed return models on historical market data, before the reserved segment."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from src.market_sessions import get_calendar
from src.publication import MARKET_CALENDARS, _atomic_json
from src.score_components import DEFAULT_PARAMS, components
from src.utils import rsi


RESERVED_FROM = date(2026, 9, 11)
EVALUATION_FROM = pd.Timestamp("2022-01-01")
HORIZON = 20
MIN_TRAIN = 252
MIN_EVALUATION = 120
MIN_FOLDS = 4
RIDGE_PENALTY = 0.05
BLOCK_SESSIONS = 42
REPETITIONS = 2000
SEED = 20261203
FIELDS = ("session_date", "close", "volume")
RAW_PRICE_FEATURES = ("return_5", "return_20", "return_60", "volatility_20")
PRICE_FEATURES = ("moodring_fixed_0_100", *RAW_PRICE_FEATURES)
VOLUME_FEATURES = (*PRICE_FEATURES, "log_relative_volume")
TARGETS = ("terminal_20d", "max_close_20d")


def read_prices(path):
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"expected CSV header {','.join(FIELDS)}")
        for row in reader:
            raw_day = row["session_date"]
            observed = date.fromisoformat(raw_day)
            # Only the boundary date is inspected. Its prices and all later rows are ignored.
            if observed >= RESERVED_FROM:
                break
            if None in row or any(value is None for value in row.values()) or observed.isoformat() != raw_day:
                raise ValueError(f"malformed research input on {raw_day}")
            if rows and observed <= rows[-1][0]:
                raise ValueError(f"duplicate or out-of-order date on {raw_day}")
            close = float(row["close"])
            volume = float(row["volume"]) if row["volume"].strip() else 0.0
            if not math.isfinite(close) or close <= 0:
                raise ValueError(f"close must be finite and positive on {raw_day}")
            if not math.isfinite(volume) or volume < 0:
                raise ValueError(f"volume must be finite and nonnegative on {raw_day}")
            rows.append((observed, close, volume or None))
    return rows


def align_sessions(rows, market):
    if not rows:
        return pd.DataFrame(columns=["close", "volume"], index=pd.DatetimeIndex([])), []
    calendar = get_calendar(MARKET_CALENDARS[market][0], history_recovery=True)
    valid = calendar.valid_days(rows[0][0], rows[-1][0]).tz_localize(None)
    observed = pd.DataFrame(rows, columns=FIELDS)
    observed["session_date"] = pd.to_datetime(observed["session_date"])
    observed = observed.set_index("session_date").astype(float)
    off_calendar = observed.index.difference(valid).strftime("%Y-%m-%d").tolist()
    return observed.reindex(valid), off_calendar


def trailing_features(prices, market):
    close, volume = prices["close"], prices["volume"]
    if market in {"us", "tw"}:
        high = close.rolling("90D", closed="both", min_periods=50 if market == "tw" else 60).max()
        complete = close.isna().rolling("90D", closed="both").sum().eq(0)
        complete &= close.index >= close.index[0] + pd.Timedelta(days=90)
        high = high.where(complete)
    else:
        high = close.rolling(252, min_periods=252).max()
    relative = (close / high * 100).round(1)
    momentum = ((close / close.shift(20) - 1) * 100).round(2)
    known = close.rolling(61).count().eq(61)
    raw = pd.DataFrame({
        "score_RSI14": rsi(close).round(1),
        "score_vs_52w_high_pct": relative,
        "score_20d_return_pct": momentum,
    })
    available = raw.loc[known].dropna()
    score = pd.Series(
        (components(row._asdict(), "score", DEFAULT_PARAMS)["total"] for row in available.itertuples(index=False)),
        index=available.index,
        dtype=float,
    )
    return pd.DataFrame({
        "moodring_fixed_0_100": score,
        "return_5": (close / close.shift(5) - 1).where(known),
        "return_20": (close / close.shift(20) - 1).where(known),
        "return_60": (close / close.shift(60) - 1).where(known),
        "volatility_20": np.log(close).diff().rolling(20).std(ddof=0).where(known),
        "log_relative_volume": np.log(volume / volume.shift().rolling(20).median()),
    }, index=prices.index)


def forward_labels(close):
    """The signal is at t, entry is t+1, eligible outcome closes are t+2 through t+21."""
    entry = close.shift(-1)
    following = pd.concat([close.shift(-offset) for offset in range(2, HORIZON + 2)], axis=1)
    eligible = close.notna() & entry.notna() & following.notna().all(axis=1)
    return pd.DataFrame({
        TARGETS[0]: ((following.iloc[:, -1] / entry - 1) * 100).where(eligible),
        TARGETS[1]: ((following.max(axis=1) / entry - 1) * 100).where(eligible),
        "maturity": close.index.to_series().shift(-(HORIZON + 1)).where(eligible),
    })


def ridge_predict(training_x, training_y, evaluation_x):
    center = training_x.mean(axis=0)
    scale = training_x.std(axis=0)
    scale = np.where(scale > 0, scale, 1)
    x = (training_x - center) / scale
    target_means = training_y.mean(axis=0)
    penalty = len(x) * RIDGE_PENALTY * np.eye(x.shape[1])
    coefs = np.linalg.solve(x.T @ x + penalty, x.T @ (training_y - target_means))
    return (evaluation_x - center) / scale @ coefs + target_means


def walk_forward(data, use_volume=False):
    features = VOLUME_FEATURES if use_volume else PRICE_FEATURES
    data = data.dropna(subset=[*features, *TARGETS, "maturity"])
    evaluation = data.loc[data.index >= EVALUATION_FROM]
    blocks = []
    folds = []
    for quarter, test in evaluation.groupby(evaluation.index.to_period("Q")):
        cutoff = quarter.start_time
        training = data.loc[data["maturity"] < cutoff]
        if len(training) < MIN_TRAIN:
            continue
        labels = training.loc[:, TARGETS].to_numpy()
        predictions = {
            "median": np.broadcast_to(np.median(labels, axis=0), (len(test), len(TARGETS))),
            "ridge_raw_price": ridge_predict(training.loc[:, RAW_PRICE_FEATURES].to_numpy(), labels,
                                             test.loc[:, RAW_PRICE_FEATURES].to_numpy()),
            "ridge_price": ridge_predict(training.loc[:, PRICE_FEATURES].to_numpy(), labels,
                                         test.loc[:, PRICE_FEATURES].to_numpy()),
        }
        if use_volume:
            predictions["ridge_price_volume"] = ridge_predict(
                training.loc[:, features].to_numpy(), labels, test.loc[:, features].to_numpy(),
            )
        recorded = {target: test[target] for target in TARGETS}
        for model, forecasts in predictions.items():
            for position, target in enumerate(TARGETS):
                recorded[f"{target}_{model}"] = forecasts[:, position]
        blocks.append(pd.DataFrame(recorded, index=test.index))
        folds.append({"quarter": str(quarter), "fit_cutoff": cutoff.strftime("%Y-%m-%d"),
                      "train_rows": len(training), "test_rows": len(test),
                      "last_training_maturity": training["maturity"].max().strftime("%Y-%m-%d")})
    return pd.concat(blocks) if blocks else pd.DataFrame(), folds


def paired_gain(gains, sessions):
    """Resample local trading-session blocks, leaving gaps in the date grid intact."""
    span = sessions[(sessions >= gains.index[0]) & (sessions <= gains.index[-1])]
    values = gains.reindex(span).to_numpy()
    if len(span) < 2 * BLOCK_SESSIONS:
        return {"gain_pp": float(gains.mean()), "ci95_pp": None}
    rng = np.random.default_rng(SEED)
    block_count = math.ceil(len(span) / BLOCK_SESSIONS)
    starts = rng.integers(0, len(span) - BLOCK_SESSIONS + 1, (REPETITIONS, block_count))
    sample_indices = (starts[..., None] + np.arange(BLOCK_SESSIONS)).reshape(REPETITIONS, -1)
    draws = values[sample_indices[:, :len(span)]]
    finite = np.isfinite(draws).sum(axis=1)
    supported = finite >= len(gains) // 2
    if supported.sum() < int(0.95 * REPETITIONS):
        interval = None
    else:
        means = np.nansum(draws[supported], axis=1) / finite[supported]
        interval = np.quantile(means, [0.025, 0.975]).tolist()
    return {"gain_pp": float(gains.mean()), "ci95_pp": interval}


def score_predictions(evaluation, folds, sessions, target, use_volume):
    count = len(evaluation)
    result = {"n": count, "quarters": len(folds), "status": "insufficient_history"}
    if count < MIN_EVALUATION or len(folds) < MIN_FOLDS:
        return result
    names = ("median", "ridge_raw_price", "ridge_price")
    if use_volume:
        names += ("ridge_price_volume",)
    observed = evaluation[target]
    errors = {name: abs(observed - evaluation[f"{target}_{name}"]) for name in names}
    result.update({
        "status": "retrospective_walkforward",
        "first_signal": evaluation.index[0].strftime("%Y-%m-%d"),
        "last_signal": evaluation.index[-1].strftime("%Y-%m-%d"),
        "mae_pp": {name: float(errors[name].mean()) for name in names},
        "ridge_price_vs_raw_price": paired_gain(errors["ridge_raw_price"] - errors["ridge_price"], sessions),
        "ridge_price_vs_median": paired_gain(errors["median"] - errors["ridge_price"], sessions),
    })
    for name in names:
        prediction = evaluation[f"{target}_{name}"]
        rank = observed.rank().corr(prediction.rank()) if observed.nunique() > 1 and prediction.nunique() > 1 else None
        result.setdefault("spearman", {})[name] = float(rank) if rank is not None and np.isfinite(rank) else None
    if use_volume:
        result["ridge_price_volume_vs_median"] = paired_gain(errors["median"] - errors["ridge_price_volume"], sessions)
        result["ridge_price_volume_vs_price"] = paired_gain(errors["ridge_price"] - errors["ridge_price_volume"], sessions)
    return result


def study(rows, market, source=None):
    rows = [row for row in rows if row[0] < RESERVED_FROM]
    prices, off_calendar = align_sessions(rows, market)
    if prices.empty:
        data = pd.DataFrame(columns=[*VOLUME_FEATURES, *TARGETS, "maturity"], index=prices.index)
    else:
        data = trailing_features(prices, market).join(forward_labels(prices["close"]))
    price_results, price_folds = walk_forward(data)
    volume_results, volume_folds = walk_forward(data, use_volume=True)
    targets = {
        target: {
            "all_price_dates": score_predictions(price_results, price_folds, prices.index, target, False),
            "common_volume_dates": score_predictions(volume_results, volume_folds, prices.index, target, True),
        }
        for target in TARGETS
    }
    fingerprint = json.dumps([(day.isoformat(), close, volume) for day, close, volume in rows], separators=(",", ":"))
    return {
        "schema_version": 1,
        "market": market,
        "source": source,
        "study_status": targets[TARGETS[0]]["all_price_dates"]["status"],
        "forecast_enabled": False,
        "reserved_from": RESERVED_FROM.isoformat(),
        "input_rows_sha256_before_reserve": hashlib.sha256(fingerprint.encode()).hexdigest(),
        "counts": {"input_dates": len(rows), "expected_sessions": len(prices),
                   "missing_close_sessions": int(prices["close"].isna().sum()),
                   "available_volume_sessions": int(prices["volume"].notna().sum()),
                   "off_calendar_input_dates": off_calendar},
        "targets": targets,
        "folds": {"all_price_dates": price_folds, "common_volume_dates": volume_folds},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", choices=MARKET_CALENDARS, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", help="Price and volume provenance for this research file")
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("--input and --output must differ")
    result = study(read_prices(args.input), args.market, args.source)
    _atomic_json(args.output, result)
    print(json.dumps({"market": args.market, "study_status": result["study_status"],
                      "targets": result["targets"]}, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
