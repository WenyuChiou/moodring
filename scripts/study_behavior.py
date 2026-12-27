"""Paired out-of-time evaluation of positioning and conditional loss distributions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.behavior_results import DRAWS, FAMILY, SEED, assess
from scripts.behavior_inputs import END, START, daily, prices, sessions
from scripts.return_model_research import RESERVED_FROM, forward_labels
from scripts.study_heat import features
from scripts.study_investors import ETF, ROOT, add_execution_dates, predict
from scripts.study_news import TEST, digest, downside, logistic
from scripts.study_signals import TARGETS
from scripts.study_stress import STATE, price_state, text_digest

PROTOCOL = "1c22f7e032ae88fdd296777a8c4dd9dad4e6e51003887d0aadf1cac8ecbe51f5"
COMMON = ("close", "credit", "tension", "paths")
LOCAL = {"tw": ("mini", "puts", "inverse", "repay"),
         "us": ("term", "convexity", "breadth", "small")}
EXTRA = {"puts": ["put_volume"], "repay": ["growth"], "tension": ["pressure", "credit"],
         "term": ["vix"], "convexity": ["vix"]}


def lagged(index, observations, delayed, *, weekly=False):
    """Choose the scheduled source period before looking at reported values."""
    days = observations.index
    if (not len(days) or not days.is_unique or not days.is_monotonic_increasing
            or days.hasnans or days[-1] > END or np.isinf(observations.to_numpy(float)).any()):
        raise ValueError("invalid behavior timeline")
    ready = days + pd.Timedelta(days=7 if weekly else 1)
    values = observations.copy()
    values["period"] = days
    values["signal"] = ready
    rows = pd.merge_asof(pd.DataFrame({"signal": index}), values, on="signal").set_index("signal")
    if delayed:
        rows = rows.shift(5 if weekly else 1)
    age = (index.to_series()-rows.period).dt.days
    return rows.where(age.between(7 if weekly else 1, 14 if weekly else 7))


def attach_readings(f, market, folder, delayed):
    etf = daily(folder/f"{market}-etf.csv", sessions("us"))
    f = f.join(lagged(f.index, etf, delayed).drop(columns="period"))
    if market in LOCAL:
        local = daily(folder/f"{market}.csv", f.index)
        f = f.join(lagged(f.index, local, delayed).drop(columns="period"))
    if market == "us":
        weekly = pd.read_csv(folder/"small.csv", index_col="date", parse_dates=True)
        f = f.join(lagged(f.index, weekly, delayed, weekly=True))
    else:
        f["period"] = pd.NaT
    return f


def build(market, prices, etf, calibration, early):
    close = prices.close
    allowed = (pd.Timestamp("2003-01-01"), START-pd.Timedelta(days=1)) if early else (START, END)
    if (close.index[0] < allowed[0] or close.index[-1] > allowed[-1] or close.index.has_duplicates
            or not close.index.is_monotonic_increasing or close.index.hasnans
            or not np.isfinite(close).all() or close.min() <= 0):
        raise ValueError("invalid or reserved prices")
    f = features(prices, market, calibration).join(forward_labels(close))
    f["risk"] = downside(close)
    low = close.rolling(20).min().shift(-21)
    f["severe"] = (low <= .90*close.shift(-1)).astype(float).where(f.risk.notna())
    f["entry"] = f.index.to_series().shift(-1)
    f["position_id"] = np.arange(len(f))
    f["logvol"] = np.log(f.vol.where(f.vol > 0))
    f["min_move"] = np.log(low/close.shift(-1))
    f["end_move"] = np.log(close.shift(-21)/close.shift(-1))
    change = np.log(close).diff()
    variance = (change.rolling(20).var(ddof=0)+change.rolling(60).var(ddof=0))/2
    f["scale"] = np.sqrt(variance).clip(lower=.0025)
    f = price_state(f, close)
    if not early:
        add_execution_dates(f, etf)
    return f


def matrix(train, test, kind):
    controls = STATE + EXTRA.get(kind, [])
    names = controls.copy()
    if kind not in ("tension", "paths"):
        names.append("pressure" if kind == "close" else kind)
    center = train[names].mean()
    sd = train[names].std(ddof=0)
    def transform(rows):
        z = ((rows[names]-center)/sd.mask(sd < 1e-10, 1.)).clip(-4, 4)
        if kind == "tension":
            active = (rows.change > 0) & (rows.pressure < 0) & (rows.credit < 0)
            z["tension"] = np.minimum.reduce([z.change, -z.pressure, -z.credit]).clip(min=0) * active
        return z.to_numpy(float)
    return transform(train), transform(test), len(controls)


def paths(train, test, target):
    """One set of simulated paths supports both nested thresholds."""
    column = "end_move" if target == "terminal" else "min_move"
    pool = np.sort((train[column]/train.scale).to_numpy())
    scales = test.scale.to_numpy()
    if (not len(pool) or not np.isfinite(pool).all() or not np.isfinite(scales).all()
            or min(scales) <= 0 or train.scale.min() <= 0):
        raise ValueError("invalid standardized path")
    if target == "terminal":
        middle = pool[(len(pool)-1)//2:len(pool)//2+1]
        return np.expm1(scales[:, None]*middle).mean(axis=1)*100
    threshold = np.log(.95 if target == "risk" else .90)
    return np.searchsorted(pool, threshold/scales, side="right")/len(pool)


def walk(panel, kind, target, early=False, *, first_test=None):
    label = "terminal_20d" if target == "terminal" else target
    fields = STATE + EXTRA.get(kind, [])
    if kind == "paths":
        fields += ["scale", "min_move", "end_move"]
    elif kind != "tension":
        fields.append("pressure" if kind == "close" else kind)
    rows = panel.dropna(subset=fields+[label, "entry", "maturity"])
    limit = START if early else pd.Timestamp(RESERVED_FROM)
    if (rows.index.has_duplicates or not rows.index.is_monotonic_increasing
            or (rows.maturity >= limit).any() or (rows.entry <= rows.index).any()
            or (rows.maturity <= rows.entry).any() or not np.isfinite(rows[fields+[label]]).all().all()):
        raise ValueError("bad aligned features or labels")
    results, folds = [], []
    start = first_test if first_test is not None else (pd.Timestamp("2008-01-01") if early else TEST)
    eligible = rows.loc[start:]
    for q, test in eligible.groupby(eligible.index.to_period("Q")):
        train = rows[rows.maturity < q.start_time]
        y = train[label].to_numpy(float)
        binary = target != "terminal"
        if len(y) < 252 or (binary and min(y.sum(), len(y)-y.sum()) < 12):
            continue
        x, z, k = matrix(train, test, kind)
        fit = logistic if binary else predict
        keys = ["entry", "maturity", "position_id", "period", "falling", "high_vol", label]
        if not early:
            keys += ["trade_start", "trade_end", "etf_return"]
        result = test[keys].rename(columns={label: "actual"}).copy()
        result["control"] = fit(x[:, :k], z[:, :k], y)
        result["estimate"] = paths(train, test, target) if kind == "paths" else fit(x, z, y)
        result["naive"] = y.mean() if binary else np.median(y)
        result["active"] = z[:, -1] > 0 if kind == "tension" else True
        if not np.isfinite(result[["estimate", "control", "naive"]]).all().all():
            raise ValueError("nonfinite forecasts")
        folds.append(dict(quarter=str(q), n=len(train), scored=len(test),
                          last_label=str(train.maturity.max().date()), start=str(test.index[0].date())))
        results.append(result)
    return (pd.concat(results) if results else pd.DataFrame()), folds


def experiment(market, inputs, trades, folder, output, audit, *, early=False):
    if early and market not in ("tw", "us"):
        raise ValueError("unregistered earlier market")
    protocol = ROOT/"reports/behavior-protocol.md"
    prior = ROOT/"reports/investor-study.json"
    ref = json.loads(prior.read_bytes())["markets"][market]
    config = ROOT/"data/calibration_params.json"
    baseline = json.loads((ROOT/"reports/heat-scenarios.json").read_bytes())["markets"][market]
    if text_digest(protocol) != PROTOCOL or digest(config) != baseline["calibration"]:
        raise ValueError("protocol or calibration drift")
    files = [folder/f"early-{market}.csv"] if early else [inputs/f"{market}-study.csv",
                                                        folder/f"{market}-etf.csv"]
    data = prices(market, inputs, folder, early)
    etf = trades/f"trade-{ETF[market]}.csv"
    funds = {}
    if not early:
        if digest(etf) != ref["etf_sha256"]:
            raise ValueError("ETF history drift")
        files.append(etf)
        funds[ETF[market]] = daily(etf, sessions("us")).close
        if market in LOCAL:
            files.append(folder/f"{market}.csv")
        if market == "tw":
            files.append(folder/"0050.csv")
            funds["0050"] = daily(folder/"0050.csv", data.index).close
        if market == "us":
            files.append(folder/"small.csv")
    f = build(market, data, etf, json.loads(config.read_bytes())[market], early)
    panels = []
    for delay in (False, True):
        frame = f.copy() if early else attach_readings(f, market, folder, delay)
        if delay:
            frame["scale"] = frame.scale.shift()
        if early:
            frame["period"] = pd.NaT
        panels.append(frame)
    results = {}
    audit.mkdir(exist_ok=True, parents=True)
    for kind in (("paths",) if early else (*LOCAL.get(market, ()), *COMMON)):
        results[kind] = {}
        for target in TARGETS:
            forecasts = []
            for tag, panel in zip(("main", "delay"), panels, strict=True):
                sample, folds = walk(panel, kind, target, early)
                stem = f"{market}-{'early' if early else 'modern'}-{kind}-{target}-{tag}"
                sample.to_csv(audit/(stem+".csv"), index_label="signal")
                (audit/(stem+".json")).write_text(json.dumps(folds, indent=2), encoding="utf-8")
                forecasts.append(sample)
            row = results[kind][target] = assess(*forecasts, kind, target, funds)
            print(market, kind, target, row["n"], row.get("gain"), row["research_pass"], flush=True)
    report = dict(market=market, early=early, protocol=PROTOCOL, seed=SEED, family=FAMILY,
                  draws=DRAWS, prior=text_digest(prior), inputs={path.name:digest(path) for path in files},
                  availability={k:int(s.notna().sum()) for k, s in panels[0].items()
                                if k not in f and k != "period"},
                  sessions=len(data), tests=results)
    output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("market", choices=ETF)
    for name in ("inputs", "trades", "folder", "output", "audit"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--early", action="store_true")
    experiment(**vars(parser.parse_args()))
