"""Fixed paired return and downside tests. See reports/semantic-protocol.md."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit
from scipy.stats import rankdata

from scripts.return_model_research import RESERVED_FROM, align_sessions, forward_labels, read_prices
from scripts.study_heat import features
from scripts.study_investors import (BASE, ETF, FACTORS, ROOT, RULES, add_execution_dates,
                                     align_factor, execution, predict)
from src.news_sources import LIMITS

TEST = pd.Timestamp("2022-04-01")
SEED, DRAWS, BLOCK, FAMILY = 20261225, 20_000, 42, 60
NEWS = ["events", "sentiment", "global", "regional"]
CANDIDATES = [*NEWS, "joint", "investors"]
SOURCES = ["world-events", "us-news", "world-geopolitics", "us-geopolitics"]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def downside(close):
    """Any eligible close at least 5% below the entry, missing if path incomplete."""
    low = close.rolling(20, min_periods=20).min().shift(-21)
    entry = close.shift(-1)
    return (low <= entry*.95).astype(float).where(low.notna() & entry.notna() & close.notna())


def align_news(calendar, df, maximum, delay=0):
    if (not df.ready.is_monotonic_increasing or df.ready.duplicated().any()
            or df.isna().any().any() or (df.ready <= df.period).any()
            or df.ready.max().date() >= RESERVED_FROM or not np.isfinite(df.value).all()):
        raise ValueError("invalid news history")
    # A regressing release cannot stand in for the previously known period.
    obs = pd.merge_asof(pd.DataFrame({"signal": calendar}), df, left_on="signal", right_on="ready")
    obs.index = calendar
    obs = obs.shift(delay)
    age = (calendar.to_series() - obs.period).dt.days
    return obs.value.where(age.le(maximum) & obs.period.eq(obs.period.cummax()))


def logistic(x, z, y):
    """Penalized binomial likelihood with an unpenalized intercept."""
    a = np.column_stack((np.ones(len(x)), x))
    penalty = np.diag([0.] + [.1*len(x)]*x.shape[1])
    beta = np.zeros(a.shape[1])
    beta[0] = np.log(y.mean()/(1-y.mean()))
    for _ in range(50):
        p = expit(a @ beta)
        h = a.T @ ((p*(1-p))[:, None]*a) + penalty
        step = np.linalg.solve(h, a.T @ (p-y) + penalty @ beta)
        beta -= step
        if np.max(np.abs(step)) < 1e-9:
            return expit(beta[0]+z @ beta[1:])
    raise ValueError("logistic fit did not converge")


def evaluate(frame, candidate, delayed=False):
    control = BASE + (FACTORS if candidate == "investors" else [])
    extra = NEWS if candidate in ("joint", "investors") else [candidate]
    fields = control + [name+("_late" if delayed else "") for name in extra]
    rows = frame.dropna(subset=[*fields, "terminal_20d", "risk", "maturity"])
    predictions, folds = [], []
    for q, test in rows.loc[TEST:].groupby(rows.loc[TEST:].index.to_period("Q")):
        train = rows[rows.maturity < q.start_time]
        if len(train) < 252 or min(train.risk.sum(), (1-train.risk).sum()) < 12:
            continue
        folds.append(dict(quarter=str(q), n=len(train), last_label=str(train.maturity.max().date()),
                          first_signal=str(test.index.min().date()), scored=len(test)))
        x = train[fields].to_numpy(float)
        sd, mu = x.std(0), x.mean(0)
        sd[sd < 1e-10] = 1
        x = ((x-mu)/sd).clip(-4, 4)
        z = ((test[fields].to_numpy(float)-mu)/sd).clip(-4, 4)
        result = test[["position_id", "entry", "maturity", "terminal_20d", "risk",
                       "trade_start", "trade_end", "etf_return"]].copy()
        returns = train.terminal_20d.to_numpy()
        events = train.risk.to_numpy()
        result["naive"] = np.median(returns)
        result["risk_naive"] = events.mean()
        for name, k in (("control", len(control)), ("estimate", len(fields))):
            result[name] = predict(x[:, :k], z[:, :k], returns)
            result["risk_"+name] = logistic(x[:, :k], z[:, :k], events)
        predictions.append(result)
    return (pd.concat(predictions) if predictions else pd.DataFrame()), folds


def intervals(delta, positions):
    """Circular calendar blocks with exact length, paired across both models."""
    idx = np.asarray(positions, dtype=int)
    length = idx[-1]-idx[0]+1
    values = np.zeros(length)
    values[idx-idx[0]] = delta
    present = np.zeros(length)
    present[idx-idx[0]] = 1
    n = (length+BLOCK-1)//BLOCK
    starts = np.random.default_rng(SEED).integers(length, size=(DRAWS, n))
    ends = starts + BLOCK
    ends[:, -1] -= n*BLOCK-length

    def block_sums(a):
        c = np.concatenate(([0.], np.cumsum(np.tile(a, 2))))
        return (c[ends]-c[starts]).sum(axis=1)

    totals = block_sums(present)
    if (totals == 0).any():
        raise ValueError("bootstrap empty calendar")
    boot = block_sums(values)/totals
    alpha = .025/FAMILY
    lo, hi, low, high = np.quantile(boot, [.025, .975, alpha, 1-alpha])
    return dict(ci95=[lo, hi], family_ci95=[low, high])


def auc(scores, actual):
    n = actual.sum()
    if n == 0 or n == len(scores):
        return None
    return float((rankdata(scores)[actual == 1].sum()-n*(n+1)/2)/(n*(len(scores)-n)))


def loss(rows, risk):
    if risk:
        return (rows[["risk_control", "risk_estimate", "risk_naive"]].to_numpy()
                - rows.risk.to_numpy()[:, None])**2
    return np.abs(rows[["control", "estimate", "naive"]].to_numpy()
                  - rows.terminal_20d.to_numpy()[:, None])


def summarize(rows, late, risk):
    losses = loss(rows, risk)
    delta = pd.Series(losses[:, 0]-losses[:, 1], index=rows.index)
    ci = intervals(delta.to_numpy(), rows.position_id)
    half = [float(v.mean()) for v in np.array_split(delta.to_numpy(), 2)]
    by_year = {str(k): float(v) for k, v in delta.groupby(rows.index.year).mean().items()}
    positive = int((delta.groupby(rows.position_id % 21).mean() > 0).sum())
    common = rows.index.intersection(late.index)
    extra = None
    if len(common):
        delayed = loss(late.loc[common], risk)
        extra = float(np.mean(delayed[:, 0]-delayed[:, 1]))
    control, model, naive = losses.mean(axis=0)
    checks = dict(family=bool(ci["family_ci95"][0] > 0), simple=bool(model < naive),
                  halves=min(half) > 0, phases=positive >= 11,
                  delay=len(common) >= 252 and extra > 0,
                  coverage=len(rows) >= 756 and len(by_year) >= 3)
    result = dict(control=control, model=model, naive=naive, gain=delta.mean(),
                  **ci, halves=half, annual=by_year, positive_phases=positive,
                  delayed_n=len(common), delayed_gain=extra,
                  matched_original_gain=float(delta.loc[common].mean()) if len(common) else None,
                  checks=checks, research_pass=all(checks.values()))
    if risk:
        result.update(events=int(rows.risk.sum()), rate=rows.risk.mean(),
                      mean_forecast=rows.risk_estimate.mean(),
                      auc=auc(rows.risk_estimate, rows.risk), control_auc=auc(rows.risk_control, rows.risk))
    else:
        result["etf"] = {str(bp): execution(rows, bp/100) for bp in (10, 30)}
    return result


def prepare(inputs, factors, trades, news, market):
    prior = json.loads((ROOT/"reports/investor-study.json").read_bytes())["markets"][market]
    config = ROOT/"data/calibration_params.json"
    price = inputs/f"{market}-study.csv"
    etf = trades/f"trade-{ETF[market]}.csv"
    reference = json.loads((ROOT/"reports/heat-scenarios.json").read_bytes())["markets"][market]
    if (digest(price) != prior["price_sha256"] or digest(config) != reference["calibration"]
            or digest(etf) != prior["etf_sha256"]):
        raise ValueError("price or configuration drift")
    prices, _ = align_sessions(read_prices(price), market)
    frame = features(prices, market, json.loads(config.read_bytes())[market]).join(forward_labels(prices.close))
    if prices.close.isna().any() or frame.maturity.max().date() >= RESERVED_FROM:
        raise ValueError("incomplete or reserved prices")
    frame["risk"] = downside(prices.close)
    frame["entry"] = frame.index.to_series().shift(-1)
    frame["position_id"] = np.arange(len(frame))
    frame["logvol"] = np.log(frame.vol.where(frame.vol > 0))
    add_execution_dates(frame, etf)
    for k, rule in zip(FACTORS, RULES[market], strict=True):
        path = factors/f"{market}-{k}.csv"
        if digest(path) != prior["inputs"][k]["sha256"]:
            raise ValueError("investor factor drift")
        frame = frame.join(align_factor(frame.index, pd.read_csv(path), rule, k))
    for k, source in zip(NEWS, SOURCES, strict=True):
        path = news/((market if k == "regional" else k)+".csv")
        obs = pd.read_csv(path, parse_dates=["period", "ready"])
        frame[k] = align_news(frame.index, obs, LIMITS[source])
        frame[k+"_late"] = align_news(frame.index, obs, LIMITS[source], 1 if k == "events" else 5)
    return frame.loc["2016-01-01":]


def run(inputs, factors, trades, news, output, audit):
    audit.mkdir(exist_ok=True, parents=True)
    counts = pd.read_csv(news/"counts.csv")
    result = dict(seed=SEED, draws=DRAWS, block=BLOCK, family=FAMILY, exclusive=str(RESERVED_FROM),
                  test_start=str(TEST.date()), event_days=len(counts),
                  event_counts=counts[["items", "adverse", "relief"]].sum().to_dict(),
                  protocol=digest(ROOT/"reports/semantic-protocol.md"),
                  controls=digest(ROOT/"reports/investor-study.json"),
                  inputs={p.name: digest(p) for p in sorted(news.iterdir()) if p.is_file()}, markets={})
    for m in ETF:
        frame = prepare(inputs, factors, trades, news, m)
        eligible = frame.loc[TEST:].dropna(subset=BASE+["risk", "terminal_20d"])
        tests = {}
        for candidate in CANDIDATES:
            sample, folds = evaluate(frame, candidate)
            delayed, late_folds = evaluate(frame, candidate, True)
            test = dict(n=len(sample), eligible=len(eligible))
            tests[candidate] = test
            if len(sample) < BLOCK:
                test.update(status="insufficient")
                print(m, candidate, "insufficient", len(sample), flush=True)
                continue
            test.update(start=str(sample.index[0].date()), end=str(sample.index[-1].date()),
                        quarters=len(folds), terminal=summarize(sample, delayed, False),
                        risk=summarize(sample, delayed, True))
            for tag, df in (("main", sample), ("late", delayed)):
                df.to_csv(audit/f"{m}-{candidate}-{tag}.csv", index_label="signal")
            (audit/f"{m}-{candidate}-folds.json").write_text(
                json.dumps(dict(main=folds, late=late_folds), indent=2), encoding="utf-8")
            print(m, candidate, len(sample), *(f"{test[k]['gain']:+.6f} {test[k]['research_pass']}"
                                                for k in ("terminal", "risk")), flush=True)
        result["markets"][m] = tests
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("inputs", "factors", "trades", "news", "output", "audit"):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
