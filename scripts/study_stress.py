"""Fixed five-market news shock and downside study. See reports/stress-protocol.md."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.return_model_research import RESERVED_FROM, align_sessions, read_prices
from scripts.study_investors import BASE, ETF, ROOT, execution, predict
from scripts.study_news import TEST, NEWS, auc, digest, logistic, prepare

SEED, DRAWS, FAMILY = 20261226, 50_000, 162
BLOCKS = (42, 84)
CONTRASTS = ("RX", "PR", "RS", "SD", "DX", "PX")
TARGETS = ("terminal", "risk")
STATE = [*BASE, "burst", "down_share", "from_high", "falling", "high_vol"]
FIELDS = {
    "P": BASE,
    "R": STATE,
    "S": [*STATE, "surprise"],
    "D": [*STATE, "surprise", "divergence"],
    "X": [*STATE, "surprise", "divergence", "shock_vol", "shock_down"],
}
ALERT = .25


def surprise(readings):
    """One signed vote per channel. Skip the whole observation if any is absent."""
    past = readings[NEWS].shift(1)
    center = past.rolling(63, min_periods=42).mean()
    sd = past.rolling(252, min_periods=168).std(ddof=0)
    standardized = (readings[NEWS] - center) / sd.where(sd > 1e-10)
    standardized["sentiment"] *= -1
    return standardized.clip(-3, 3).mean(axis=1, skipna=False)


def divergence(shock, move):
    """Positive for adverse news with price strength, negative for the reverse."""
    size = np.sign(shock) * np.minimum(shock.abs(), move.abs())
    return size.where(shock * move > 0, 0.).where(shock.notna() & move.notna())


def price_state(panel, close):
    if not close.index.equals(panel.index) or close.isna().any() or (close <= 0).any():
        raise ValueError("invalid or mismatched sessions")
    out = panel.copy()
    change = np.log(close).diff()
    sd5 = change.rolling(5).std(ddof=0)
    sd60 = change.rolling(60).std(ddof=0)
    out["burst"] = np.log(sd5.where(sd5 > 0) / sd60.where(sd60 > 0))
    total = change.pow(2).rolling(20).sum()
    downside = change.clip(upper=0).pow(2).rolling(20).sum()
    share = downside / total.where(total > 0)
    # Independent rolling accumulators can disagree by an ulp on all-down windows.
    if (share.dropna().abs() > 1+1e-12).any() or (share < -1e-12).any():
        raise ValueError("downside share outside its mathematical bounds")
    out["down_share"] = share.clip(0., 1.)
    out["from_high"] = np.log(close.rolling(63).max() / close)
    out["falling"] = (out.change < 0).astype(float).where(out.change.notna())
    cutoff = out.vol.shift(1).rolling(252).median()
    out["high_vol"] = (out.vol > cutoff).astype(float).where(cutoff.notna() & out.vol.notna())
    return out


def add_state(panel, close, delayed=False):
    out = price_state(panel, close)
    inputs = out[[k+"_late" for k in NEWS]].set_axis(NEWS, axis=1) if delayed else out[NEWS]
    shock = out["surprise"] = surprise(inputs)
    move = (out.change / (out.vol.where(out.vol > 0)*np.sqrt(20))).clip(-3, 3)
    out["divergence"] = divergence(shock, move)
    out["shock_vol"] = shock * out.high_vol
    out["shock_down"] = shock * out.falling
    return out


def walk(panel):
    """Fit each nested model once per quarter on identical dates and matured labels."""
    rows = panel.dropna(subset=[*FIELDS["X"], "terminal_20d", "risk", "maturity"])
    if (rows.empty or rows.maturity.max().date() >= RESERVED_FROM or rows.index.has_duplicates
            or not rows.index.is_monotonic_increasing or (rows.maturity <= rows.index).any()
            or not np.isfinite(rows[[*FIELDS["X"], "terminal_20d", "risk"]]).all().all()):
        raise ValueError("invalid study sample")
    results, folds = [], []
    eligible = rows.loc[TEST:]
    for q, test in eligible.groupby(eligible.index.to_period("Q")):
        train = rows[rows.maturity < q.start_time]
        if len(train) < 252 or min(train.risk.sum(), (1-train.risk).sum()) < 12:
            continue
        folds.append(dict(quarter=str(q), n=len(train), last_label=str(train.maturity.max().date()),
                          first_signal=str(test.index[0].date()), scored=len(test)))
        x = train[FIELDS["X"]].to_numpy(float)
        mu, sd = x.mean(0), x.std(0)
        sd[sd < 1e-10] = 1
        x = ((x-mu)/sd).clip(-4, 4)
        z = ((test[FIELDS["X"]].to_numpy(float)-mu)/sd).clip(-4, 4)
        output = test[["position_id", "entry", "maturity", "terminal_20d", "risk", "severe",
                       "trade_start", "trade_end", "etf_return", "surprise", "divergence",
                       "falling", "high_vol"]].copy()
        ret, events = train.terminal_20d.to_numpy(), train.risk.to_numpy()
        output["terminal_naive"] = np.median(ret)
        output["risk_naive"] = events.mean()
        for model, columns in FIELDS.items():
            k = len(columns)
            if FIELDS["X"][:k] != columns:
                raise ValueError("model is not nested")
            output["terminal_"+model] = predict(x[:, :k], z[:, :k], ret)
            output["risk_"+model] = logistic(x[:, :k], z[:, :k], events)
        results.append(output)
    if not results:
        raise ValueError("no eligible walk-forward predictions")
    return pd.concat(results), folds


def losses(sample, target):
    names = [*FIELDS, "naive"]
    predictions = sample[[target+"_"+k for k in names]].set_axis(names, axis=1)
    error = predictions.sub(sample.risk if target == "risk" else sample.terminal_20d, axis=0)
    return error.pow(2) if target == "risk" else error.abs()


def deltas(sample):
    out = {}
    for target in TARGETS:
        cost = losses(sample, target)
        for pair in CONTRASTS:
            out[pair+"_"+target] = cost[pair[0]]-cost[pair[1]]
    return pd.DataFrame(out)


def bootstrap(panels, block, draws=DRAWS):
    """Resample the same calendar blocks for every market, retaining missing sessions."""
    indexes = [v.index for v in panels.values()]
    first, last = min(i[0] for i in indexes), max(i[-1] for i in indexes)
    calendar = pd.bdate_range(first, last)
    for dates in indexes:
        calendar = calendar.union(dates)
    n, count = len(calendar), len(panels)
    if n < block or not all(x.columns.equals(next(iter(panels.values())).columns)
                            and np.isfinite(x).all().all() for x in panels.values()):
        raise ValueError("incomplete contrasts or insufficient calendar")
    a = np.stack([v.reindex(calendar).to_numpy() for v in panels.values()], axis=1)
    mask = np.isfinite(a[:, :, :1])
    combined = np.concatenate((mask, np.nan_to_num(a)), axis=2)
    prefix = np.concatenate((np.zeros_like(combined[:1]), np.tile(combined, (2, 1, 1)).cumsum(0)))
    rng = np.random.default_rng(SEED)
    blocks = (n + block-1)//block
    samples = np.empty((draws, count+1, a.shape[2]))
    for start in range(0, draws, 512):
        take = min(512, draws-start)
        left = rng.integers(n, size=(take, blocks))
        right = left+block
        right[:, -1] -= blocks*block-n
        totals = (prefix[right]-prefix[left]).sum(1)
        if np.any(totals[:, :, :1] <= 0):
            raise ValueError("bootstrap has an unobserved market")
        means = totals[:, :, 1:] / totals[:, :, :1]
        samples[start:start+take, :count] = means
        samples[start:start+take, count] = means.mean(1)
    return np.quantile(samples, [.025, .975, .025/FAMILY, 1-.025/FAMILY], axis=0)


def bands(panels):
    columns = next(iter(panels.values())).columns
    estimates = {n: bootstrap(panels, n) for n in BLOCKS}
    return {m: {key: {str(n): dict(ci95=q[:2, i, j].tolist(), family=q[2:, i, j].tolist())
                      for n, q in estimates.items()} for j, key in enumerate(columns)}
            for i, m in enumerate([*panels, "equal"])}


def alerts(sample, name):
    prob = sample["risk_"+name]
    actual = sample.risk.astype(bool)
    severe = sample.severe.astype(bool)
    flag = prob >= ALERT
    hits = int((flag & actual).sum())
    return dict(alerts=int(flag.sum()), hits=hits, false_alarms=int((flag & ~actual).sum()),
                missed=int((~flag & actual).sum()), missed_severe=int((~flag & severe).sum()),
                precision=hits/int(flag.sum()) if flag.any() else None,
                recall=hits/int(actual.sum()) if actual.any() else None,
                mean_forecast=float(prob.mean()), auc=auc(prob.to_numpy(), actual.to_numpy()))


def etf_results(sample, pair, target):
    results = {}
    for bp in (10, 30):
        frame = sample[["position_id", "trade_start", "trade_end", "etf_return"]].copy()
        for col, name in zip(("control", "estimate"), pair, strict=True):
            prediction = sample[target+"_"+name]
            # The common ETF evaluator invests iff input > round-trip cost. A
            # binary gate of 1 or 0 implements risk < .25 at both fixed costs.
            frame[col] = (prediction < ALERT).astype(float) if target == "risk" else prediction
        results[str(bp)] = execution(frame, bp/100)
    return results


def summarize(sample, late, bands_by_key):
    main, delayed = deltas(sample), deltas(late)
    common = main.index.intersection(delayed.index)
    if not len(common):
        raise ValueError("delay has no paired observations")
    costs = {target: losses(sample, target).mean().to_dict() for target in TARGETS}
    result = {}
    for key, series in main.items():
        pair, target = key.split("_")
        control, model = pair
        values = costs[target]
        split = len(series)//2
        regimes = {}
        for flags, group in series.groupby([sample.falling, sample.high_vol]):
            label = ("down" if flags[0] else "up")+"_"+("high" if flags[1] else "low")
            regimes[label] = dict(n=len(group), gain=float(group.mean()))
        result[key] = dict(gain=float(series.mean()), control=values[control], model=values[model],
                           naive=values["naive"], intervals=bands_by_key[key],
                           halves=[float(series.iloc[:split].mean()), float(series.iloc[split:].mean())],
                           annual={str(y): float(s.mean()) for y, s in series.groupby(series.index.year)},
                           regimes=regimes, positive_offsets=int((series.groupby(sample.position_id % 21)
                                                                 .mean() > 0).sum()),
                           common_gain=float(series.loc[common].mean()),
                           delayed_gain=float(delayed.loc[common, key].mean()),
                           etf=etf_results(sample, pair, target))
    return dict(n=len(sample), common_n=len(common), start=str(sample.index[0].date()),
                end=str(sample.index[-1].date()), events=int(sample.risk.sum()),
                severe=int(sample.severe.sum()), alerts={k: alerts(sample, k) for k in FIELDS},
                tests=result)


def screen(row, coverage, offsets, *, joint_wins=0):
    checks = dict(intervals=all(interval["family"][0] > 0 for interval in row["intervals"].values()),
                  simple=row["model"] < row["naive"], both_halves=min(row["halves"]) > 0,
                  coverage=coverage, offsets=offsets,
                  delay=min(row["common_gain"], row["delayed_gain"]) > 0)
    if "leave_one_out" in row:
        checks.update(leave_one_out=min(row["leave_one_out"].values()) > 0,
                      breadth=joint_wins >= 3)
    row.update(checks=checks, research_pass=all(checks.values()))


def aggregate(markets, intervals):
    """Each market has the same weight, irrespective of local market holidays."""
    summary = {}
    for key, bands_for_key in intervals.items():
        parts = {m: study["tests"][key] for m, study in markets.items()}
        offset_wins = 0
        full = True
        for m, item in parts.items():
            coverage = markets[m]["n"] >= 756 and markets[m]["common_n"] >= 252
            offsets = item["positive_offsets"] >= 11
            screen(item, coverage, offsets)
            offset_wins += int(offsets)
            full &= coverage
        combined = {name: float(np.mean([v[name] for v in parts.values()]))
                    for name in ("gain", "control", "model", "naive", "common_gain", "delayed_gain")}
        omitted = {k: float(np.mean([v["gain"] for m, v in parts.items() if m != k])) for k in parts}
        combined.update(intervals=bands_for_key, leave_one_out=omitted, offset_wins=offset_wins,
                        halves=np.mean([v["halves"] for v in parts.values()], 0).tolist(),
                        positive_markets=sum(v["gain"] > 0 for v in parts.values()))
        # The same markets must improve on average and on most start offsets.
        joint_wins = sum(v["gain"] > 0 and v["positive_offsets"] >= 11 for v in parts.values())
        screen(combined, full, offset_wins >= 3, joint_wins=joint_wins)
        summary[key] = combined
    return summary


def text_digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def run(inputs, factors, trades, news, output, audit):
    audit.mkdir(exist_ok=True, parents=True)
    controls = ROOT/"reports/semantic-study.json"
    prior = json.loads(controls.read_bytes())
    if text_digest(controls) != "5f9aa60a627cd6ef415aa74912eacda9f64398022fe4b075ae6648ecd4fb7a3e":
        raise ValueError("news study drift")
    for k in ("events", "sentiment", "global", *ETF):
        if digest(news/(k+".csv")) != prior["inputs"][k+".csv"]:
            raise ValueError(f"news input drift {k}")
    panels, late, eligible = {}, {}, {}
    for m in ETF:
        frame = prepare(inputs, factors, trades, news, m)
        close = align_sessions(read_prices(inputs/f"{m}-study.csv"), m)[0].close.loc[frame.index]
        low = close.rolling(20).min().shift(-21)
        frame["severe"] = (low <= .90*close.shift(-1)).astype(float).where(frame.risk.notna())
        eligible[m] = len(frame.loc[TEST:].dropna(subset=[*BASE, "terminal_20d", "risk"]))
        for tag, destination in (("main", panels), ("late", late)):
            panel = add_state(frame, close, delayed=tag == "late")
            result, folds = walk(panel)
            result.to_csv(audit/f"{m}-{tag}.csv", index_label="signal")
            (audit/f"{m}-{tag}-folds.json").write_text(json.dumps(folds, indent=2), encoding="utf-8")
            destination[m] = result
        print(m, eligible[m], len(panels[m]), len(late[m]), flush=True)
    intervals = bands({m: deltas(v) for m, v in panels.items()})
    markets = {m: dict(eligible=eligible[m], **summarize(row, late[m], intervals[m]))
               for m, row in panels.items()}
    equal = aggregate(markets, intervals["equal"])
    report = dict(seed=SEED, draws=DRAWS, blocks=BLOCKS, family=FAMILY, alert=ALERT,
                  starts=str(TEST.date()), exclusive=str(RESERVED_FROM), models=FIELDS,
                  protocol=text_digest(ROOT/"reports/stress-protocol.md"), prior=text_digest(controls),
                  markets=markets, equal=equal)
    output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    for key, v in equal.items():
        print(key, round(v["gain"], 6), round(v["delayed_gain"], 6),
              v["positive_markets"], v["research_pass"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("inputs", "factors", "trades", "news", "output", "audit"):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
