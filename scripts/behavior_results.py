"""Paired inference, risk calibration and costed, non-overlapping ETF windows."""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.study_signals import BLOCKS, TARGETS, errors, interval, risk_diagnostics

SEED, DRAWS, FAMILY = 20261227, 100_000, 312


def execution(sample, prices, bp, cutoff, *, local=False):
    """Compare identical entry offsets to three benchmarks and charge every round trip."""
    start, end = ("entry", "maturity") if local else ("trade_start", "trade_end")
    costs = bp/100
    rows = sample.copy()
    rows["opened"] = rows[start].map(prices)
    rows["closed"] = rows[end].map(prices)
    rows["pnl"] = 100 * (rows.closed/rows.opened - 1)
    if not local and not np.allclose(rows.pnl, rows.etf_return, equal_nan=True):
        raise ValueError("ETF execution drift")
    if (rows.pnl.dropna() <= costs-100).any() or not np.isfinite(rows.pnl.dropna()).all():
        raise ValueError("invalid ETF window")
    tradable = rows.dropna(subset=["pnl"])
    phases = []
    for _, group in tradable.groupby(tradable.position_id % 21):
        accepted, last = [], None
        for day, a, b in group[[start, end]].itertuples():
            if a < b and (last is None or a >= last):
                accepted.append(day)
                last = b
        if not accepted:
            continue
        g = group.loc[accepted]
        forecasts = g[["estimate", "control"]].to_numpy()
        taken = forecasts > costs if cutoff is None else forecasts < cutoff
        invested = np.column_stack([taken, np.ones(len(g), dtype=bool)])
        net = (g.pnl.to_numpy()-costs)[:, None] * invested
        means = net.mean(axis=0)
        compounds = np.prod(1 + net/100, axis=0)
        holding = g.closed.iloc[-1]/g.opened.iloc[0] - costs/100
        wins = means[0] > max(means[1:])
        phases.append((len(g), *taken.sum(axis=0), *means, *compounds, holding,
                       wins, compounds[0] > holding, wins and compounds[0] > max(holding, *compounds[1:])))
    if not phases:
        return None
    x = np.asarray(phases, dtype=float)
    keys = ("model", "control", "windows")
    return dict(phases=len(x), unavailable=int(len(rows)-len(tradable)),
                overlap_skipped=int(len(tradable)-x[:, 0].sum()),
                median_windows=float(np.median(x[:, 0])),
                median_trades=float(np.median(x[:, 1])), control_trades=float(np.median(x[:, 2])),
                mean_net_pp=dict(zip(keys, x[:, 3:6].mean(0).tolist(), strict=True)),
                median_wealth=dict(zip((*keys, "hold"), np.median(x[:, 6:10], axis=0).tolist(), strict=True)),
                beat_windows=int(x[:, 10].sum()), beat_hold=int(x[:, 11].sum()), beat_all=int(x[:, 12].sum()))


def reliability(sample, name, cutoff):
    readings = risk_diagnostics(sample, name, cutoff)
    bins = pd.cut(sample[name], [0, .05, .1, .25, .5, 1], include_lowest=True, right=True)
    parts = []
    for key, g in sample.groupby(bins, observed=True):
        parts.append(dict(upper=float(key.right), n=len(g), actual=float(g.actual.mean()),
                          probability=float(g[name].mean())))
    if sum(g["n"] for g in parts) != len(sample):
        raise ValueError("unbinned probability")
    readings.update(event_rate=float(sample.actual.mean()), reliability=parts)
    return readings


def assess(sample, late, kind, target, funds, *, seed=SEED, family=FAMILY):
    if sample.empty:
        return dict(n=0, research_pass=False, trade_pass=False, reason="no_eligible_fold")
    losses, gains = errors(sample, target)
    intersect = sample.index.intersection(late.index)
    lag = {}
    if len(intersect):
        if not sample.actual.loc[intersect].equals(late.actual.loc[intersect]):
            raise ValueError("delay altered labels")
        lag = dict(original=float(gains.loc[intersect].mean()),
                   lagged=float(errors(late.loc[intersect], target)[1].mean()))
    bands = {str(b): interval(gains, b, DRAWS, seed=seed, family=family) for b in BLOCKS}
    mid = len(gains)//2
    halves = [float(x.mean()) if len(x) else None for x in (gains.iloc[:mid], gains.iloc[mid:])]
    offsets = int((gains.groupby(sample.position_id % 21).mean() > 0).sum())
    alerts = {}
    cutoff = TARGETS[target]
    if cutoff is not None:
        alerts = {name: reliability(sample, name, cutoff) for name in ("control", "estimate")}
    evidence = int(sample.period.nunique()) if kind == "small" else int(sample.active.sum())
    checks = dict(coverage=len(gains) >= 756 and len(intersect) >= 252,
                  intervals=all(x is not None and x["adjusted"][0] > 0 for x in bands.values()),
                  halves=all(x is not None and x > 0 for x in halves), offsets=offsets >= 11,
                  naive=bool(losses.estimate.mean() < losses.naive.mean()),
                  delay=bool(lag) and min(lag.values()) > 0,
                  exposure=evidence >= {"tension": 20, "small": 52}.get(kind, 1),
                  events=not alerts or alerts["estimate"]["nonoverlap"] >= 12)
    simulations = {}
    for ticker, prices in funds.items():
        local = ticker == "0050"
        simulations[ticker] = {str(bp): execution(sample, prices, bp, cutoff, local=local)
                               for bp in ((10, 30, 60) if local else (10, 30))}
    economics = bool(simulations) and all(
        r is not None and r["phases"] == 21 and r["beat_all"] >= 11
        for v in simulations.values() for r in v.values())
    return dict(n=len(sample), start=str(sample.index[0].date()), end=str(sample.index[-1].date()),
                common_n=len(intersect), delayed=lag, loss=losses.mean().to_dict(), gain=float(gains.mean()),
                annual={str(year): float(x.mean()) for year, x in gains.groupby(gains.index.year)},
                regime={f"{int(d)}{int(v)}": float(x.mean())
                        for (d, v), x in gains.groupby([sample.falling, sample.high_vol])},
                halves=halves, offsets=offsets, active=evidence, alerts=alerts, intervals=bands,
                etf=simulations, economic_screen=economics, checks=checks,
                research_pass=all(checks.values()), trade_pass=all(checks.values()) and economics)
