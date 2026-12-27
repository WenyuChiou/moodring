"""Walk-forward tests of investor disagreement, local news and ETF stress."""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.return_model_research import RESERVED_FROM, align_sessions, read_prices
from scripts.study_investors import ETF, ROOT, delayed_fields, execution, predict
from scripts.study_news import TEST, auc, digest, logistic, prepare
from scripts.study_stress import STATE, add_state, text_digest
from src.local_media import newspapers, price_impact

SEED, DRAWS, FAMILY = 20261226, 50_000, 222
BLOCKS = (42, 84)
TARGETS = {"terminal": None, "risk": .25, "severe": .10}
EXTRAS = {"crowd": ["position", "flow", "survey"],
          "hedge": ["position", "flow", "survey", "options"],
          "local": ["surprise"], "tail": []}
FEATURES = {"local": ["press"], "tail": ["panic", "impact", "interaction"]}
PROTOCOL = "3a2f27840b093301ae6d8713abdb85aa388459cc5922c061468fa873a03090e7"


def align(calendar, values, lag, expiry, delay):
    """Delay after the initial as-of join. Age is always measured from the source date."""
    dates = pd.DatetimeIndex(values.index)
    if (not len(dates) or dates.has_duplicates or not dates.is_monotonic_increasing or dates.hasnans
            or dates[-1].date() >= RESERVED_FROM or lag < 1 or delay < 0):
        raise ValueError("invalid source timeline")
    ready = dates + pd.Timedelta(days=lag)
    obs = pd.DataFrame(dict(day=ready, period=dates, value=values.to_numpy()))
    joined = pd.merge_asof(pd.DataFrame(dict(day=calendar)), obs, on="day").shift(delay)
    joined.index = calendar
    age = (calendar.to_series()-joined.period).dt.days
    return joined[["period", "value"]].where(age.le(expiry) & joined.value.notna())


def local_history(market, folder):
    if market != "tw":
        # A revised workbook is retrospective. Never use rows inside the holdout.
        mapping = newspapers((folder/"epu.data").read_bytes(), market, RESERVED_FROM)
    else:
        mapping = {}
        for p in sorted((folder/"taiwan").glob("*.json")):
            row = json.loads(p.read_bytes())
            d = date.fromisoformat(row["period"])
            bad, good, n = row["negative"], row["positive"], row["n"]
            if (d in mapping or p.stem != str(d) or not 20 <= n <= 30 or min(bad, good, row["other"]) < 0
                    or bad+good+row["other"] != n or bad+good == 0 or (bad-good)/n != row["value"]):
                raise ValueError("invalid Taiwan counts")
            mapping[d] = row["value"]
    s = pd.Series(mapping, dtype=float)
    s.index = pd.to_datetime(s.index)
    if not np.isfinite(s).all() or not s.index.is_month_end.all():
        raise ValueError("invalid media source")
    # A missing month must age out even if an older release is still within its limit.
    return s.reindex(pd.date_range("2016-01-31", "2026-08-31", freq="ME"))


def build(frame, close, market, press, impact, delayed=False):
    out = add_state(frame, close, delayed)
    if delayed:
        delayed_fields(out, market, ["position", "flow", "options", "survey"], 1)
    lag, expiry = (2, 40) if market == "tw" else (60, 100)
    media = align(out.index, press, lag, expiry, 5*int(delayed))
    out["press"], out["month"] = media.value, media.period
    out["impact"] = align(out.index, impact, 1, 6, int(delayed)).value
    changes = np.log(close).diff()
    vol = changes.rolling(60).std(ddof=0)
    out["panic"] = -changes.rolling(5).min().clip(upper=0) / vol.where(vol > 0)
    out["interaction"] = out.panic * out.impact
    low = close.rolling(20).min().shift(-21)
    out["severe"] = (low <= .90*close.shift(-1)).astype(float).where(out.risk.notna())
    return out


def matrix(train, test, kind):
    """Scale on the training fold and expose exactly one nested baseline."""
    controls = STATE + EXTRAS[kind]
    names = controls + FEATURES.get(kind, [])
    mean, scale = train[names].mean(), train[names].std(ddof=0)
    scale = scale.mask(scale < 1e-10, 1.)

    def transform(rows):
        z = ((rows[names] - mean)/scale).clip(-4., 4.)
        if kind in ("crowd", "hedge"):
            parts = [z.change, z.position, -z.flow]
            if kind == "hedge":
                parts.append(-z.options)
            active = (rows.change > 0) & (rows.position > 0) & (rows.flow < 0)
            z["pressure"] = np.minimum.reduce(parts).clip(min=0.) * active
        return z.to_numpy(float)

    return transform(train), transform(test), len(controls)


def walk(panel, kind, target):
    columns = STATE + EXTRAS[kind] + FEATURES.get(kind, [])
    label = "terminal_20d" if target == "terminal" else target
    rows = panel.dropna(subset=[*columns, label, "entry", "maturity"])
    if (rows.empty or not rows.index.is_monotonic_increasing or rows.index.has_duplicates
            or rows.maturity.max().date() >= RESERVED_FROM or (rows.entry <= rows.index).any()
            or (rows.maturity <= rows.entry).any() or not np.isfinite(rows[columns+[label]]).all().all()):
        raise ValueError("invalid study sample")
    results, folds = [], []
    eligible = rows.loc[TEST:]
    for q, test in eligible.groupby(eligible.index.to_period("Q")):
        train = rows[rows.maturity < q.start_time]
        y = train[label].to_numpy(float)
        binary = target != "terminal"
        if len(y) < 252 or (binary and min(y.sum(), len(y)-y.sum()) < 12):
            continue
        x, z, k = matrix(train, test, kind)
        fit = logistic if binary else predict
        result = test[["entry", "maturity", "position_id", "trade_start", "trade_end", "etf_return",
                       "month", "falling", "high_vol", label]].rename(columns={label: "actual"}).copy()
        result["control"] = fit(x[:, :k], z[:, :k], y)
        result["estimate"] = fit(x, z, y)
        result["naive"] = y.mean() if binary else np.median(y)
        result["factor"] = z[:, -1]
        folds.append(dict(quarter=str(q), n=len(y), scored=len(test),
                          last_label=str(train.maturity.max().date()), start=str(test.index[0].date())))
        results.append(result)
    return (pd.concat(results) if results else pd.DataFrame()), folds


def interval(gain, length, draws=DRAWS, *, seed=SEED, family=FAMILY):
    """Paired circular blocks preserve local closures and gaps in the test dates."""
    if len(gain) < 252:
        return None
    calendar = pd.bdate_range(gain.index[0], gain.index[-1]).union(gain.index)
    n = len(calendar)
    a = gain.reindex(calendar)
    pairs = np.column_stack([a.notna(), a.fillna(0)])
    prefix = np.vstack([np.zeros(2), np.tile(pairs, (2, 1)).cumsum(0)])
    rng = np.random.default_rng(seed)
    blocks = (n+length-1)//length
    left = rng.integers(n, size=(draws, blocks))
    right = left+length
    right[:, -1] -= blocks*length-n
    sums = (prefix[right]-prefix[left]).sum(1)
    if (sums[:, 0] == 0).any():
        return None
    bounds = np.quantile(sums[:, 1]/sums[:, 0], [.025, .975, .025/family, 1-.025/family])
    return dict(ci95=bounds[:2].tolist(), adjusted=bounds[2:].tolist())


def errors(frame, target):
    delta = frame[["control", "estimate", "naive"]].sub(frame.actual, axis=0)
    losses = delta.abs() if target == "terminal" else delta.pow(2)
    return losses, losses.control - losses.estimate


def risk_diagnostics(frame, name, cutoff):
    actual, signal = frame.actual.astype(bool), frame[name] >= cutoff
    last, nonoverlap = None, 0
    for row in frame.loc[actual].itertuples():
        if last is None or row.entry > last:
            last, nonoverlap = row.maturity, nonoverlap+1
    return dict(events=int(actual.sum()), alerts=int(signal.sum()), hits=int((signal & actual).sum()),
                false_alarms=int((signal & ~actual).sum()), missed=int((~signal & actual).sum()),
                nonoverlap=nonoverlap, auc=auc(frame[name].to_numpy(), frame.actual.to_numpy()),
                mean_probability=float(frame[name].mean()))


def score(sample, late, kind, target):
    if sample.empty:
        return dict(n=0, research_pass=False, reason="no_eligible_fold")
    cost, gain = errors(sample, target)
    common = sample.index.intersection(late.index)
    delayed = {}
    if len(common):
        delayed = dict(original=float(gain.loc[common].mean()),
                       lagged=float(errors(late.loc[common], target)[1].mean()))
    bounds = {str(k): interval(gain, k) for k in BLOCKS}
    half = len(gain)//2
    halves = [float(x.mean()) if len(x) else None for x in (gain.iloc[:half], gain.iloc[half:])]
    offsets = int((gain.groupby(sample.position_id % 21).mean() > 0).sum())
    active = int((sample.factor > 0).sum()) if kind in ("crowd", "hedge") else None
    months = int(sample.month.nunique()) if kind == "local" else None
    etf = sample.copy()
    alerts = {}
    if target != "terminal":
        for model in ("control", "estimate"):
            alerts[model] = risk_diagnostics(sample, model, TARGETS[target])
            etf[model] = (sample[model] < TARGETS[target]).astype(float)
    checks = dict(coverage=len(sample) >= 756 and len(common) >= 252,
                  intervals=all(v is not None and v["adjusted"][0] > 0 for v in bounds.values()),
                  halves=all(h is not None and h > 0 for h in halves),
                  naive=bool(cost.estimate.mean() < cost.naive.mean()), offsets=offsets >= 11,
                  delay=bool(delayed) and min(delayed.values()) > 0,
                  exposure=(active is None or active >= 20) and (months is None or months >= 24),
                  events=not alerts or alerts["estimate"]["nonoverlap"] >= 12)
    return dict(n=len(gain), start=str(gain.index[0].date()), end=str(gain.index[-1].date()),
                common_n=len(common), delayed=delayed, loss=cost.mean().to_dict(), gain=float(gain.mean()),
                annual={str(y): float(v.mean()) for y, v in gain.groupby(gain.index.year)},
                regime={f"{int(d)}{int(v)}": float(g.mean())
                        for (d, v), g in gain.groupby([sample.falling, sample.high_vol])},
                halves=halves, offsets=offsets, active=active, months=months, alerts=alerts,
                etf={str(bp): execution(etf, bp/100) for bp in (10, 30)}, intervals=bounds,
                checks=checks, research_pass=all(checks.values()))


def verified_impact(folder, trades, ticker):
    quotes = pd.read_csv(folder/f"{ticker}.csv", parse_dates=["date"], index_col="date")
    pinned = pd.read_csv(trades/f"trade-{ticker}.csv", parse_dates=["date"], index_col="date")
    if (not quotes.index.equals(pinned.index) or quotes.index[-1].date() >= RESERVED_FROM
            or not np.allclose(quotes.adj.pct_change().iloc[1:], pinned.close.pct_change().iloc[1:],
                               rtol=0., atol=2e-5)):
        raise ValueError("ETF dates or adjusted returns changed")
    return price_impact(quotes)


def run(inputs, factors, trades, news, folder, output, audit):
    audit.mkdir(exist_ok=True, parents=True)
    protocol = ROOT/"reports/signals-protocol.md"
    past = ROOT/"reports/semantic-study.json"
    if text_digest(protocol) != PROTOCOL or text_digest(past) != (
            "5f9aa60a627cd6ef415aa74912eacda9f64398022fe4b075ae6648ecd4fb7a3e"):
        raise ValueError("protocol or previous study drift")
    frozen = json.loads(past.read_bytes())["inputs"]
    for k in ("events", "sentiment", "global", *ETF):
        if digest(news/(k+".csv")) != frozen[k+".csv"]:
            raise ValueError("news history drift")
    paths = [folder/"epu.data", *sorted((folder/"taiwan").glob("*.json")),
             *(folder/f"{ticker}.csv" for ticker in ETF.values())]
    manifest = {p.relative_to(folder).as_posix(): digest(p) for p in paths}
    markets = {}
    for m, ticker in ETF.items():
        frame = prepare(inputs, factors, trades, news, m)
        close = align_sessions(read_prices(inputs/f"{m}-study.csv"), m)[0].close.loc[frame.index]
        press = local_history(m, folder)
        impact = verified_impact(folder, trades, ticker)
        panels = [build(frame, close, m, press, impact, delay) for delay in (False, True)]
        results = markets[m] = {}
        for kind in EXTRAS:
            tests = results[kind] = {}
            for target in TARGETS:
                forecasts = []
                for tag, panel in zip(("main", "delay"), panels, strict=True):
                    sample, folds = walk(panel, kind, target)
                    stem = f"{m}-{kind}-{target}-{tag}"
                    sample.to_csv(audit/(stem+".csv"), index_label="signal")
                    (audit/(stem+".json")).write_text(json.dumps(folds, indent=2), encoding="utf-8")
                    forecasts.append(sample)
                tests[target] = score(*forecasts, kind, target)
            print(m, kind, [(k, v["n"], v["research_pass"]) for k, v in tests.items()], flush=True)
    report = dict(seed=SEED, draws=DRAWS, blocks=BLOCKS, family=FAMILY, thresholds=TARGETS,
                  starts=str(TEST.date()), exclusive=str(RESERVED_FROM), protocol=PROTOCOL,
                  inputs=manifest, prior=text_digest(past), markets=markets)
    output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("inputs", "factors", "trades", "news", "folder", "output", "audit"):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
