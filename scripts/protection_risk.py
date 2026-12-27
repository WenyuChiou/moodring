"""Risk estimates and realized cost of a fixed, long-only volatility budget."""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.study_investors import predict
from scripts.study_signals import BLOCKS, interval

SEED, DRAWS, FAMILY = 20261228, 100_000, 342
HORIZONS = (5, 20, 60)
INPUTS = [f"log_rv{n}" for n in HORIZONS]
CONTRASTS = {"price": ("historical", "price"), "increment": ("price", "combined"),
             "persistence": ("trailing", "combined")}


def variance_panel(close):
    """Signal t. The first evaluated return goes from t+1 to t+2."""
    if (not close.index.is_monotonic_increasing or not close.index.is_unique
            or close.index.hasnans or not np.isfinite(close).all() or (close <= 0).any()):
        raise ValueError("bad volatility price series")
    r2 = np.log(close).diff().pow(2) * 252
    past = pd.DataFrame(index=close.index)
    for n in HORIZONS:
        x = r2.rolling(n).mean()
        past[f"log_rv{n}"] = np.log(x.where(x > 0))
    past["future"] = r2.rolling(20).mean().shift(-21)
    if (past.future.dropna() <= 0).any():
        raise ValueError("nonpositive realized variance")
    return past


def variance_forecast(x, z, y):
    """Use only training residuals to correct the log transformation."""
    fitted = predict(x, np.vstack((x, z)), np.log(y))
    if not np.isfinite(fitted).all():
        raise ValueError("invalid variance regression")
    scale = np.mean(y/np.exp(fitted[:len(y)]))
    return np.exp(fitted)*scale


def forecast(panel, start):
    fields = [*INPUTS, "gap"]
    valid = panel.dropna(subset=fields+["entry", "maturity", "future", "period"])
    if (valid.index.has_duplicates or not valid.index.is_monotonic_increasing
            or (valid.period >= valid.index).any() or (valid.index >= valid.entry).any()
            or (valid.entry >= valid.maturity).any() or not np.isfinite(valid[fields+["future"]]).all().all()):
        raise ValueError("bad protection panel")
    result, folds = [], []
    eligible = valid.loc[start:]
    for q, test in eligible.groupby(eligible.index.to_period("Q")):
        train = valid.loc[valid.maturity < q.start_time]
        if len(train) < 252:
            continue
        y = train.future.to_numpy()
        x = train[fields]
        sd = x.std(ddof=0)
        standardized = ((pd.concat([x, test[fields]])-x.mean())/sd.mask(sd < 1e-10, 1.)).clip(-4, 4)
        x, z = np.split(standardized.to_numpy(), [len(train)])
        rows = test[["entry", "maturity", "period", "position_id", "future"]].copy()
        rows["historical"] = y.mean()
        rows["trailing"] = np.exp(test.log_rv20)
        rows["price"] = variance_forecast(x[:, :-1], z[:, :-1], y)[len(y):]
        predictions = variance_forecast(x, z, y)
        lo, hi = np.quantile(predictions[:len(y)], [.2, .8])
        rows["combined"] = predictions[len(y):]
        rows["band"] = np.select([rows.combined < lo, rows.combined > hi], ["low", "high"], "middle")
        if not np.isfinite(rows[["price", "combined"]]).all().all():
            raise ValueError("nonfinite variance forecast")
        result.append(rows)
        folds.append(dict(quarter=str(q), n=len(train), scored=len(test),
                          last_label=str(train.maturity.max().date()), start=str(test.index[0].date()),
                          low=float(lo), high=float(hi)))
    if not result:
        raise ValueError("no eligible variance folds")
    return pd.concat(result), folds


def qlike(rows, key):
    ratio = rows.future / rows[key]
    if not np.isfinite(ratio).all() or (ratio <= 0).any() or (rows.future <= 0).any():
        raise ValueError("invalid variance or proxy")
    return ratio - np.log(ratio) - 1


def evaluate(rows, delayed, contrast):
    base, added = CONTRASTS[contrast]
    loss = {k: qlike(rows, k) for k in ("historical", "trailing", "price", "combined")}
    mae = {k: float((100*(np.sqrt(rows.future)-np.sqrt(rows[k])).abs()).mean()) for k in loss}
    gain = loss[base]-loss[added]
    common = rows.index.intersection(delayed.index)
    if not rows.future.loc[common].equals(delayed.future.loc[common]) or not len(common):
        raise ValueError("delay lacks matching outcomes")
    late = qlike(delayed, base)-qlike(delayed, added)
    lag = dict(original=float(gain.loc[common].mean()), lagged=float(late.loc[common].mean()))
    bands = {str(n): interval(gain, n, DRAWS, seed=SEED, family=FAMILY) for n in BLOCKS}
    offsets = int((gain.groupby(rows.position_id % 21).mean() > 0).sum())
    mid = len(gain)//2
    halves = [float(a.mean()) for a in (gain.iloc[:mid], gain.iloc[mid:])]
    checks = dict(coverage=len(gain) >= 756 and len(common) >= 252,
                  intervals=all(a is not None and a["adjusted"][0] > 0 for a in bands.values()),
                  halves=min(halves) > 0, offsets=offsets >= 11, delay=min(lag.values()) > 0,
                  naive=bool(loss[added].mean() < loss["historical"].mean()), mae=mae[added] < mae[base])
    return dict(comparators=[base, added], n=len(gain), common_n=len(common),
                start=str(rows.index[0].date()), end=str(rows.index[-1].date()),
                qlike={k: float(v.mean()) for k, v in loss.items()}, vol_mae_pp=mae,
                annual={str(yr): float(g.mean()) for yr, g in gain.groupby(gain.index.year)},
                halves=halves, offsets=offsets, gain=float(gain.mean()), intervals=bands,
                delayed=lag, checks=checks, research_pass=all(checks.values()))


def calibration(rows):
    groups = {}
    for band, g in rows.groupby("band"):
        groups[band] = dict(n=len(g), forecast_pct=float(100*np.sqrt(g.combined.mean())),
                            realized_pct=float(100*np.sqrt(g.future.mean())))
    return groups


def budget(rows, prices, bp):
    """No interpolation across missing execution endpoints. All entries start at the next close."""
    perf, skipped = [], 0
    pnl = 100*(rows.maturity.map(prices)/rows.entry.map(prices)-1)
    if not np.isfinite(pnl.dropna()).all() or (pnl.dropna()-bp/100 <= -100).any():
        raise ValueError("invalid budget execution prices")
    for _, group in rows.groupby(rows.position_id % 21):
        g = group.loc[pnl.loc[group.index].notna()]
        skipped += len(group)-len(g)
        if g.empty:
            continue
        if (g.entry < g.maturity.shift()).any() or (g.entry >= g.maturity).any():
            raise ValueError("overlapping local trades")
        w = np.minimum(1., .12/np.sqrt(g[["price", "combined"]].to_numpy()))
        if not np.isfinite(w).all() or (w <= 0).any():
            raise ValueError("invalid exposure")
        weights = np.column_stack([w, np.ones(len(g)), np.full(len(g), w[:, 1].mean())])
        net = (pnl.loc[g.index].to_numpy()[:, None]-bp/100)*weights
        mean = net.mean(axis=0)
        downside = np.sqrt(np.square(np.minimum(0, net)).mean(axis=0))
        passed = downside[1] < min(downside[0], downside[3]) and mean[1] >= max(mean[0], mean[3])
        perf.append([len(g), *weights.mean(axis=0), *mean, *downside, passed])
    if not perf:
        raise ValueError("no budget windows")
    matrix = np.asarray(perf, float)
    out = dict(offsets=len(matrix), missing=skipped, windows=int(matrix[:, 0].sum()),
               wins=int(matrix[:, -1].sum()))
    for k, start in [("exposure", 1), ("mean_net_pp", 5), ("downside_pp", 9)]:
        out[k] = dict(zip(("price", "combined", "full", "matched"),
                          matrix[:, start:start+4].mean(0).tolist(), strict=True))
    return out
