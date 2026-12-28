"""Replay the frozen 0050 orders on verified prices. Never write to the live feed."""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.behavior_inputs import TW_EXTRAS, sessions
from scripts.behavior_release import DISTRIBUTIONS, ROOT, STUDY, distributions, load_study
from scripts.study_signals import TARGETS

HALT = pd.bdate_range("2025-06-11", "2025-06-17")
REOPEN = pd.Timestamp("2025-06-18")
RESTORED = TW_EXTRAS[TW_EXTRAS.year >= 2016].union(pd.to_datetime(["2019-09-09", "2021-04-06", "2024-01-15"]))
CONFLICTS = pd.to_datetime(["2022-08-22", "2024-03-29"])


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def distribution_adjusted(close, payments):
    """Recreate the reference-price series without carrying vendor adjustment factors."""
    if (close.empty or not close.index.is_monotonic_increasing or not close.index.is_unique
            or close.index.hasnans or not close.index[close.isna()].equals(close.index.intersection(HALT))):
        raise ValueError("invalid 0050 closing calendar")
    available = close.dropna()
    if available.empty or not set(payments).issubset(available.index.strftime("%Y-%m-%d")):
        raise ValueError("0050 payment without an execution price")
    values = []
    previous = None
    level = Decimal(100)
    for day, raw in available.items():
        units = 4 if day < REOPEN else 1
        key = day.strftime("%Y-%m-%d")
        try:
            price = Decimal(str(raw))
            cash = Decimal(payments[key]) if key in payments else Decimal(0)
            if not price.is_finite() or not cash.is_finite():
                raise ValueError("non-finite 0050 price or payment")
            cents = price.quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError) as exc:
            raise ValueError("invalid 0050 price or payment") from exc
        if cents <= 0 or abs(price - cents) > Decimal("1e-8"):
            raise ValueError("invalid 0050 closing price")
        if key in payments and (cash <= 0 or previous is None or cash / units >= previous):
            raise ValueError("invalid 0050 ex-date or distribution")
        # Before the 2025 split, four current units correspond to one old unit.
        # Compare the new close with the previous close less the ex-date payment.
        current = cents / units
        if previous is not None:
            level *= current / (previous - cash / units)
        values.append(float(level))
        previous = current
    return pd.Series(values, index=available.index).reindex(close.index)


def quotes(path):
    tape = pd.read_csv(path, parse_dates=["date"], index_col="date", float_precision="round_trip")
    if not tape.index.equals(sessions("tw")):
        raise ValueError("0050 exchange calendar mismatch")
    expected = pd.Series("original", index=tape.index)
    expected.loc[HALT] = "suspended"
    expected.loc[RESTORED] = "TWSE_FinMind_adjusted"
    expected.loc[CONFLICTS] = "official_close_reconciled"
    if not expected.equals(tape.source):
        raise ValueError("0050 quote provenance mismatch")
    for series in (tape.adjusted, tape.initial_adjusted):
        if (not series[series.isna()].index.equals(HALT) or not np.isfinite(series.dropna()).all()
                or (series.dropna() <= 0).any()):
            raise ValueError("0050 missing or invalid outside the halt")
    changed = tape.adjusted.ne(tape.initial_adjusted) & tape.adjusted.notna()
    if not tape.index[changed].equals(CONFLICTS):
        raise ValueError("unexpected 0050 price revision")
    if "close" not in tape:
        raise ValueError("missing 0050 unadjusted closing prices")
    first = tape.initial_adjusted.mask(tape.index.isin(RESTORED))
    return first, distribution_adjusted(tape["close"], distributions())


def orders(path, expected, dates, target):
    f = pd.read_csv(path, parse_dates=["signal", "entry", "maturity"], float_precision="round_trip")
    ids = dates.get_indexer(f.signal)
    forecasts = f[["estimate", "control"]].to_numpy()
    if (len(f) != expected["n"] or not f.signal.is_monotonic_increasing or not f.signal.is_unique
            or (ids < 0).any() or (ids + 21 >= len(dates)).any()
            or not np.array_equal(f.position_id, ids)
            or not np.array_equal(f.entry, dates[ids + 1]) or not np.array_equal(f.maturity, dates[ids + 21])
            or f.signal.dt.strftime("%Y-%m-%d").iloc[[0, -1]].tolist() != [expected["start"], expected["end"]]
            or not np.isfinite(forecasts).all()
            or (target != "terminal" and ((forecasts < 0) | (forecasts > 1)).any())):
        raise ValueError("0050 forecast or execution dates changed")
    return f


def settle(frame, prices, *, resume):
    """Keep a blocked entry in cash. Delay only an exit that fell in the announced halt."""
    rows = frame.copy()
    if resume:
        rows.loc[rows.maturity.isin(HALT), "maturity"] = REOPEN
    rows["buy"] = rows.entry.map(prices)
    rows["sell"] = rows.maturity.map(prices)
    if not resume:
        rows = rows.dropna(subset=["buy", "sell"])
    elif rows.sell.isna().any() or not rows.buy.isna().equals(rows.entry.isin(HALT)):
        raise ValueError("unexplained 0050 execution gap")
    result = []
    for _, group in rows.groupby(rows.position_id % 21):
        live = group.dropna(subset=["buy"])
        if (live.empty or (live.entry >= live.maturity).any()
                or (live.entry < live.maturity.shift()).any()):
            raise ValueError("invalid or overlapping 0050 orders")
        result.append((group[["estimate", "control"]].to_numpy(), (group.sell / group.buy).to_numpy(),
                       live.sell.iloc[-1] / live.buy.iloc[0]))
    if len(result) != 21:
        raise ValueError("missing 0050 starting offset")
    return result


def summarize(phases, fee, cutoff):
    means = []
    hold = wins = 0
    cost = int(fee) / 100
    for forecasts, ratios, buy_hold in phases:
        invest = forecasts > cost if cutoff is None else forecasts < cutoff
        positions = np.column_stack((invest, np.ones(len(invest), dtype=bool)))
        # The only missing ratios here are blocked entries retained in cash.
        outcome = np.where(np.isnan(ratios), 0, 100 * (ratios - 1) - cost)
        net = positions * outcome[:, None]
        if not np.isfinite(net).all() or (net <= -100).any():
            raise ValueError("invalid 0050 return")
        mean = net.mean(axis=0)
        wealth = np.prod(1 + net / 100, axis=0)
        beats = wealth[0] > buy_hold - cost / 100
        hold += int(beats)
        wins += int(beats and mean[0] > max(mean[1:]) and wealth[0] > max(wealth[1:]))
        means.append(mean)
    values = np.mean(means, axis=0)
    return dict(hold=hold, all=wins, **{k: round(float(v), 6) for k, v in
                                     zip(("model", "control", "windows"), values, strict=True)})


def replay(path, audit):
    first, checked = quotes(path)
    out = dict(study=STUDY, prices=digest(path), distributions=DISTRIBUTIONS, cases={})
    for kind, targets in load_study()["markets"]["tw"].items():
        cases = out["cases"][kind] = {}
        for target, expected in targets.items():
            source = audit / f"tw-modern-{kind}-{target}-main.csv"
            f = orders(source, expected, checked.index, target)
            blocked, deferred = (int(f[key].isin(HALT).sum()) for key in ("entry", "maturity"))
            data = cases[target] = dict(n=len(f), forecasts=digest(source), blocked=blocked, deferred=deferred, rates={})
            original = settle(f, first, resume=False)
            paired = settle(f, checked, resume=False)
            resumed = settle(f, checked, resume=True)
            for bp, ref in expected["etf"]["0050"].items():
                prior = summarize(original, bp, TARGETS[target])
                if (ref["unavailable"] != len(f) - sum(len(r) for _, r, _ in original)
                        or ref["overlap_skipped"] or ref["phases"] != len(original)
                        or prior["hold"] != ref["beat_hold"] or prior["all"] != ref["beat_all"]
                        or any(prior[k] != round(v, 6) for k, v in ref["mean_net_pp"].items())):
                    raise ValueError("cannot reproduce original 0050 comparison")
                data["rates"][bp] = dict(skip=summarize(paired, bp, TARGETS[target]),
                                         resume=summarize(resumed, bp, TARGETS[target]))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verified_prices", type=Path)
    parser.add_argument("audit", type=Path)
    args = parser.parse_args()
    result = replay(args.verified_prices, args.audit)
    if result != json.loads((ROOT / "reports/behavior-0050.json").read_bytes()):
        raise ValueError("replay differs from the pinned 0050 summary")
    print("Verified 0050 prices and all fee scenarios", result["prices"])
