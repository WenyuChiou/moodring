"""Paired walk-forward test of investor information added to the current price features."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.return_model_research import align_sessions, read_prices, forward_labels, RESERVED_FROM
from scripts.study_heat import features, walk
from src.publication import MARKETS

ROOT = Path(__file__).resolve().parents[1]
SEED = 20261219
DRAWS = 20_000
ETF = dict(us="SPY", tw="EWT", jp="EWJ", kr="EWY", eu="EZU")
BASE = ["heat", "change", "logvol"]
FACTORS = ["position", "options", "flow", "survey"]
CANDIDATES = [*FACTORS, "joint", "divergence"]
# Calendar days from period end to eligibility, expiry and lag for balance change.
# These are conservative approximations for a historical study, not receipt times.
RULES = {
    "us": [(35, 75, 1), (1, 6, 0), (3, 10, 0), (2, 13, 0)],
    "tw": [(2, 9, 5), (1, 7, 0), (2, 9, 0), (10, 52, 0)],
    "jp": [(7, 18, 1), (3, 10, 0), (9, 20, 0), (15, 58, 0)],
    "kr": [(4, 11, 5), (3, 10, 0), (3, 10, 0), (12, 56, 0)],
    "eu": [(140, 246, 1), (1, 7, 0), (140, 246, 0), (10, 53, 0)],
}


def align_factor(calendar, frame, rule, key):
    """An expired release creates an actual gap. Never interpolate with the next one."""
    lag, maximum, steps = rule
    days = pd.to_datetime(frame.period, format="%Y-%m-%d")
    if days.duplicated().any() or not days.is_monotonic_increasing:
        raise ValueError("unordered or duplicated periods")
    values = frame.value.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("invalid investor input")
    if steps and (values <= 0).any():
        raise ValueError("invalid balance")
    series = pd.Series(values, index=days)
    if steps:
        changed = 100 * (series / series.shift(steps) - 1)
        limit = {35: 40, 140: 100, 7: 12}.get(lag, 12)
        series = changed.where(days.diff(steps).dt.days.to_numpy() <= limit)
    if key == "options":
        series = -series
    obs = pd.DataFrame({"value": series.to_numpy(), "period": days.to_numpy(),
                        "ready": (days + pd.Timedelta(days=lag)).to_numpy()})
    joined = pd.merge_asof(pd.DataFrame({"day": calendar}), obs, left_on="day", right_on="ready")
    valid = (joined.day - joined.period).dt.days.le(maximum) & joined.value.notna()
    return pd.DataFrame({key: joined.value.where(valid).to_numpy(),
                         key+"_period": joined.period.where(valid).to_numpy()}, index=calendar)


def divergence(standardized):
    """Columns are the base controls, followed by all four signed factors."""
    a = np.clip(standardized, -3, 3)
    pressure = a[:, len(BASE):].mean(axis=1)
    return (pressure - a[:, 1]) * abs(pressure)


def design(train, test, fields, candidate):
    x = train[fields].to_numpy(dtype=float)
    z = test[fields].to_numpy(dtype=float)
    scale = x.std(axis=0)
    scale[scale < 1e-10] = 1
    mean = x.mean(axis=0)

    def transform(a):
        return np.clip((a - mean) / scale, -3, 3)

    x, z = transform(x), transform(z)
    if candidate == "divergence":
        fx, fz = divergence(x), divergence(z)
        x = np.column_stack([x[:, :len(BASE)], (fx - fx.mean()) / max(fx.std(), 1e-8)])
        z = np.column_stack([z[:, :len(BASE)], (fz - fx.mean()) / max(fx.std(), 1e-8)])
    return x, z


def predict(x, z, y):
    center = x.mean(axis=0)
    x = x - center
    beta = np.linalg.solve(x.T @ x + np.eye(x.shape[1]) * len(x) / 4, x.T @ (y - y.mean()))
    return y.mean() + (z - center) @ beta


def delayed_fields(frame, market, selected, delay):
    """A later receipt cannot extend the source's original period of validity."""
    for key in selected:
        period = key + "_period"
        frame[[key, period]] = frame[[key, period]].shift(delay)
        maximum = RULES[market][FACTORS.index(key)][1]
        expired = (frame.index.to_series() - frame[period]).dt.days > maximum
        frame.loc[expired, key] = np.nan
        frame.loc[expired, period] = pd.NaT


def evaluate(data, candidate, delay=0, *, market=None):
    selected = [candidate] if candidate in FACTORS else FACTORS
    fields = BASE + selected
    keep = [*fields, *(k+"_period" for k in selected), "entry", "maturity", "terminal_20d",
            "position_id", "grouping", "trade_start", "trade_end", "etf_return"]
    frame = data[keep].copy()
    if delay:
        delayed_fields(frame, market, selected, delay)
    eligible = frame.dropna(subset=fields + ["entry", "maturity", "terminal_20d"])
    test = eligible.loc["2022":].dropna(subset=["grouping"])
    blocks, folds = [], []
    for q, sample in test.groupby(test.index.to_period("Q")):
        train = eligible[eligible.maturity < q.start_time]
        if len(train) < 252 or min(train[k+"_period"].nunique() for k in selected) < 12:
            continue
        x, z = design(train, sample, fields, candidate)
        y = train.terminal_20d.to_numpy()
        step = sample.copy()
        step["control"] = predict(x[:, :len(BASE)], z[:, :len(BASE)], y)
        step["estimate"] = predict(x, z, y)
        step["highvol"] = sample.logvol >= train.logvol.median()
        blocks.append(step)
        folds.append(dict(quarter=str(q), train=len(train), test=len(step),
                          last_maturity=str(train.maturity.max().date())))
    return (pd.concat(blocks) if blocks else pd.DataFrame()), folds, len(test)


def comparison(delta, positions):
    """Calendar-indexed circular blocks retain gaps between eligible signals."""
    slots = positions - min(positions)
    a = np.zeros(max(slots) + 1)
    count = np.zeros_like(a)
    a[slots] = delta
    count[slots] = 1
    n = len(a)
    rng = np.random.default_rng(SEED)
    def windows(v):
        c = np.cumsum(np.r_[0., np.resize(v, n + 42)])
        return c[42:42+n] - c[:n]
    totals, sizes = windows(a), windows(count)
    repeats, rem = divmod(n, 42)
    idx = rng.integers(n, size=(DRAWS, repeats + 1))
    top = totals[idx[:, :repeats]].sum(1)
    bottom = sizes[idx[:, :repeats]].sum(1)
    if rem:
        extra = (idx[:, -1, None] + np.arange(rem)) % n
        top += a[extra].sum(1)
        bottom += count[extra].sum(1)
    values = top[bottom > 0] / bottom[bottom > 0]
    alpha = .025 / (len(MARKETS) * len(CANDIDATES))
    return dict(ci95=np.quantile(values, [.025, .975]).tolist(),
                adjusted=np.quantile(values, [alpha, 1-alpha]).tolist(),
                valid_draws=len(values))


def add_execution_dates(data, etf_path):
    etf = pd.read_csv(etf_path, parse_dates=["date"], index_col="date").close
    if (etf.index.has_duplicates or not etf.index.is_monotonic_increasing or
            not np.isfinite(etf).all() or min(etf) <= 0 or etf.index[-1].date() >= RESERVED_FROM):
        raise ValueError("invalid ETF execution data")
    from src.market_sessions import get_calendar
    sessions = get_calendar("NYSE", history_recovery=True).valid_days(etf.index[0], etf.index[-1]).tz_localize(None)
    for key, col in [("trade_start", "entry"), ("trade_end", "maturity")]:
        loc = sessions.searchsorted(data[col])
        data[key] = pd.Series(sessions.append(pd.DatetimeIndex([pd.NaT]))[loc], index=data.index)
    data["etf_return"] = 100 * (data.trade_end.map(etf) / data.trade_start.map(etf) - 1)


def execution(sample, cost):
    parts = []
    for _, group in sample.dropna(subset=["etf_return"]).groupby(lambda day: int(sample.at[day, "position_id"]) % 21):
        # A skipped interval does not tie up capital for later signals.
        accepted = []
        last_exit = None
        for row in group.itertuples():
            if row.trade_start < row.trade_end and (last_exit is None or row.trade_start >= last_exit):
                accepted.append(row.Index)
                last_exit = row.trade_end
        group = group.loc[accepted]
        if group.empty:
            continue
        realized = group.etf_return.to_numpy() - cost
        use = group.estimate.to_numpy() > cost
        baseline = group.control.to_numpy() > cost
        parts.append((len(group), use.sum(), (realized*use).mean(), (realized*baseline).mean(), realized.mean()))
    if not parts:
        return None
    v = np.asarray(parts)
    return dict(phases=len(v), median_windows=float(np.median(v[:, 0])), median_trades=float(np.median(v[:, 1])),
                mean_net_pp=dict(zip(("model", "control", "invested"), v[:, 2:].mean(0).tolist())),
                beat_both=int(np.sum(v[:, 2] > v[:, 3:].max(1))))


def gain(sample):
    return ((sample.control - sample.terminal_20d).abs() -
            (sample.estimate - sample.terminal_20d).abs())


def score(sample, delayed):
    delta = gain(sample)
    n = len(sample)
    phases = delta.groupby(sample.position_id % 21).mean()
    yearly = delta.groupby(sample.index.year).mean()
    interval = comparison(delta.to_numpy(), sample.position_id.to_numpy(dtype=int))
    paired = sample.index.intersection(delayed.index)
    lag_gain = float(gain(delayed.loc[paired]).mean()) if len(paired) else None
    grouping = float(((sample.grouping-sample.terminal_20d).abs() -
                      (sample.estimate-sample.terminal_20d).abs()).mean())
    halves = [float(delta.iloc[:n//2].mean()), float(delta.iloc[n//2:].mean())]
    success = (n >= 756 and len(yearly) >= 3 and interval["adjusted"][0] > 0
               and min(halves) > 0 and sum(phases > 0) >= 11 and grouping > 0
               and lag_gain is not None and lag_gain > 0)
    outcomes = sample.terminal_20d
    return dict(n=n, start=str(sample.index[0].date()), end=str(sample.index[-1].date()),
                periods={k:int(sample[k+"_period"].nunique()) for k in FACTORS if k in sample},
                mean_gain_pp=float(delta.mean()), **interval, halves=halves,
                improvement_vs_grouping=grouping, positive_phases=int((phases > 0).sum()),
                tested_phases=len(phases), lagged_n=len(paired), lagged_gain_pp=lag_gain,
                year={str(k):float(v) for k,v in yearly.items()},
                regimes={k:float(delta[mask].mean()) if mask.any() else None for k, mask in
                         [("rising",sample.change >= 0),("falling",sample.change < 0),
                          ("highvol",sample.highvol),("lowvol",~sample.highvol)]},
                errors={k:float((sample[k]-outcomes).abs().mean()) for k in ("control","estimate","grouping")},
                hit={k:float(((sample[k]>0)==(outcomes>0)).mean()) for k in ("control","estimate")},
                execution={str(bps):execution(sample,bps/100) for bps in (10,30)},
                research_pass=bool(success))


def run(inputs, factors, trades, output, audit):
    audit.mkdir(exist_ok=True, parents=True)
    study = json.loads((ROOT / "reports/heat-scenarios.json").read_bytes())
    config = json.loads((ROOT / "data/calibration_params.json").read_bytes())
    result = dict(seed=SEED, draws=DRAWS, block=42, family=30, exclusive=str(RESERVED_FROM),
                  timing=RULES, factors=FACTORS, markets={})
    digest = lambda path: sha256(path.read_bytes()).hexdigest()
    for market in MARKETS:
        control = study["markets"][market]
        source = inputs/f"{market}-study.csv"
        etf = trades/f"trade-{ETF[market]}.csv"
        if digest(source) != control["input_sha256"] or digest(ROOT/"data/calibration_params.json") != control["calibration"]:
            raise ValueError(f"input drift in {market}")
        prices, _ = align_sessions(read_prices(source), market)
        if prices.close.isna().any():
            raise ValueError("incomplete calendar")
        data = features(prices, market, config[market]).join(forward_labels(prices.close))
        data["entry"] = data.index.to_series().shift(-1)
        data["position"] = np.arange(len(data))
        reference, _ = walk(data.dropna())
        if (len(reference) != control["audit"]["gain"]["n"] or
                not np.isclose(reference.aug_loss.mean(), control["audit"]["loss"]["aug"], atol=1e-9, rtol=0)
                or data.maturity.max().date() >= RESERVED_FROM):
            raise ValueError("price-only replay no longer reconciles")
        data["grouping"] = pd.Series(reference.aug.to_numpy(), index=pd.to_datetime(reference.date))
        data["position_id"] = data.pop("position")
        data["logvol"] = np.log(data.vol.where(data.vol > 0))
        add_execution_dates(data, etf)
        metadata = {}
        for key, rule in zip(FACTORS, RULES[market], strict=True):
            path = factors/f"{market}-{key}.csv"
            series = pd.read_csv(path)
            if (series.period >= str(RESERVED_FROM)).any():
                raise ValueError("post-reserve investor history")
            data = data.join(align_factor(data.index, series, rule, key))
            metadata[key] = dict(n=len(series), sha256=digest(path),
                                 start=str(series.period.min()), end=str(series.period.max()))
        tests = {}
        for candidate in CANDIDATES:
            sample, folds, eligible = evaluate(data, candidate)
            delayed, _, _ = evaluate(data, candidate, 5, market=market)
            summary = dict(n=0, status="insufficient", research_pass=False)
            if len(sample) >= 42:
                sample.to_csv(audit/f"{market}-{candidate}.csv", index_label="signal")
                summary = {**score(sample, delayed), "status":"exploratory"}
            summary.update(folds=folds, observable_evaluation_dates=eligible)
            tests[candidate] = summary
            print(market, candidate, summary["n"], round(summary.get("mean_gain_pp",0),4),
                  summary["research_pass"], flush=True)
        result["markets"][market] = dict(etf=ETF[market], etf_sha256=digest(etf),
                                          price_sha256=digest(source), inputs=metadata, tests=tests)
    output.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("inputs", "factors", "trades", "output", "audit"):
        parser.add_argument(arg, type=Path)
    run(**vars(parser.parse_args()))
