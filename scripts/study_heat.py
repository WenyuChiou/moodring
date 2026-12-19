"""Run the pre-specified price-only vs price-plus-heat comparison."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.heat_scenarios import ROOT, group_key, lookup
from scripts.return_model_research import EVALUATION_FROM, RESERVED_FROM, align_sessions, forward_labels, read_prices
from src.publication import MARKETS
from src.score_components import components
from src.utils import rsi

SEED = 20261219
DRAWS = 10_000
MIN_SIDE = 60


def features(prices, market, params):
    close = prices.close
    days = 90 if market in ("tw", "us") else 400
    roll = close.rolling(f"{days}D", closed="both", min_periods=1)
    need = 50 if market == "tw" else (60 if market == "us" else 252)
    valid = ((roll.count() >= need) & (close.index >= close.index[0] + pd.Timedelta(days=days))
             & close.isna().rolling(f"{days}D", closed="both").sum().eq(0))
    high = roll.max() if days == 90 else close.rolling(252).max()
    momentum = (close / close.shift(20) - 1) * 100
    raw = pd.DataFrame(dict(strength=rsi(close), high=close / high * 100, momentum=momentum))
    heat = {}
    for d, strength, position, change in raw.loc[valid].dropna().itertuples():
        values = dict(x_RSI14=round(strength, 1), x_vs_52w_high_pct=round(position, 1),
                      x_20d_return_pct=round(change, 2))
        heat[d] = components(values, "x", params)["total"]
    return pd.DataFrame({"heat": pd.Series(heat, dtype=float), "rising": close >= close.shift(20),
                         "change": momentum, "vol": np.log(close).diff().rolling(20).std(ddof=0) * 100})


def describe(y):
    lo, mid, hi = np.quantile(y, [.1, .5, .9])
    return dict(n=len(y), low=float(lo), median=float(mid), high=float(hi),
                up=int((y > 0).sum()), loss5=int((y <= -5).sum()))


def fit(train):
    cut = float(train.vol.median())
    groups = {}
    for (up, high), g in train.groupby([train.rising, train.vol >= cut]):
        pivot = float(g.heat.median())
        cool, warm = g.loc[g.heat < pivot], g.loc[g.heat >= pivot]
        node = {"price": describe(g.terminal_20d), "heat_cut": pivot}
        if min(len(cool), len(warm)) >= MIN_SIDE:
            node.update(cool=describe(cool.terminal_20d), warm=describe(warm.terminal_20d))
        groups[group_key(up, high)] = node
    if len(groups) != 4:
        raise ValueError("insufficient price regimes")
    return {"base": describe(train.terminal_20d), "groups": groups, "volatility_cut": cut,
            "last_maturity": str(train.maturity.max().date())}


def walk(data):
    tests = data[data.index >= EVALUATION_FROM]
    rows, folds = [], []
    for quarter, block in tests.groupby(tests.index.to_period("Q")):
        train = data[data.maturity < quarter.start_time]
        if len(train) < 252:
            raise ValueError("insufficient mature training data")
        model = fit(train)
        folds.append(dict(quarter=str(quarter), n=len(block), train=len(train), last_maturity=model["last_maturity"]))
        for r in block.itertuples():
            match = lookup(model, r.rising, r.vol, r.heat)
            group = model["groups"][match["condition"]]["price"]
            target = r.terminal_20d
            item = dict(date=str(r.Index.date()), entry=str(r.entry.date()), end=str(r.maturity.date()),
                        heat=r.heat, change=r.change, vol=r.vol, actual=target, condition=match["condition"],
                        split=match["split"], session=r.position, year=str(r.Index.year))
            for k, node in (("base", model["base"]), ("price", group), ("aug", match["sample"])):
                item[k] = node["median"]
                item[k+"_loss"] = abs(target-node["median"])
                item[k+"_brier"] = (node["loss5"]/node["n"]-float(target <= -5))**2
                item[k+"_coverage"] = float(node["low"] <= target <= node["high"])
            item.update(n=match["sample"]["n"], up=match["sample"]["up"])
            rows.append(item)
    return pd.DataFrame(rows), folds


def intervals(delta, block):
    # Circular blocks on the sequence of matched test dates. Same draws for both comparators.
    n = len(delta)
    rng = np.random.default_rng(SEED + block)
    values = np.empty((DRAWS, 2))
    for start in range(0, DRAWS, 100):
        bases = rng.integers(n, size=(100, (n + block - 1)//block, 1))
        idx = ((bases + np.arange(block)) % n).reshape(100, -1)[:, :n]
        values[start:start+100] = delta[idx].mean(axis=1)
    return {k: dict(ci95=np.quantile(col, [.025, .975]).tolist(),
                    family_ci=np.quantile(col, [.0025, .9975]).tolist())
            for k, col in zip(("price", "base"), values.T, strict=True)}


def gains(block):
    return {"n": len(block), **{k: float((block[k+"_loss"]-block.aug_loss).mean()) for k in ("price", "base")}}


def summarize(d):
    fields = ("base", "price", "aug")
    delta = d[["price_loss","base_loss"]].to_numpy() - d.aug_loss.to_numpy()[:, None]
    ci = {str(size): intervals(delta, size) for size in (21, 42, 63)}
    offsets = [gains(g) for _, g in d.groupby(d.session % 21)]
    robust = all(ci["42"][k]["family_ci"][0] > 0 and np.median([v[k] for v in offsets]) > 0
                 for k in ("price", "base"))
    regime = {"year": d.year, "direction": d.condition.str.split("_").str[0],
              "volatility": d.condition.str.split("_").str[1]}
    return {"gain": gains(d), "intervals": ci, "offsets": offsets, "research_only_pass": bool(robust),
            "diagnostics": {k:{name:gains(g) for name,g in d.groupby(labels)} for k,labels in regime.items()},
            **{measure:{k:float(d[k+"_"+measure].mean()) for k in fields}
               for measure in ("loss", "brier", "coverage")}}


def run(inputs, output, audit):
    audit.mkdir(parents=True, exist_ok=True)
    pinned = json.loads((ROOT/"reports/terminal.json").read_bytes())["markets"]
    config = (ROOT/"data/calibration_params.json").read_bytes()
    digest = hashlib.sha256(config).hexdigest()
    report = {"schema":1, "start":"2022-01-01", "reserve":str(RESERVED_FROM),
              "draws":DRAWS, "seed":SEED, "markets":{}}
    for market in MARKETS:
        path = inputs/f"{market}-study.csv"
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha != pinned[market]["input_sha256"]:
            raise ValueError(f"{market}: input fingerprint changed")
        prices, outside = align_sessions(read_prices(path), market)
        if prices.close.isna().any() or outside != pinned[market]["excluded_dates"]:
            raise ValueError(f"{market}: incomplete or changed calendar")
        data = features(prices, market, json.loads(config)[market]).join(forward_labels(prices.close))
        data["entry"] = data.index.to_series().shift(-1)
        data["position"] = np.arange(len(data))
        data = data.dropna()
        if data.maturity.max().date() >= RESERVED_FROM:
            raise ValueError("reserve touched")
        scored, folds = walk(data)
        if len(scored) != pinned[market]["n"]:
            raise ValueError(f"{market}: unmatched test dates {len(scored)}")
        scored.to_csv(audit/f"{market}-daily.csv", index=False)
        stats = summarize(scored)
        cards = []
        for row in scored.iloc[::21].itertuples():
            cards.append({k:getattr(row,k) for k in ("date","entry","end","heat","change","vol","actual","aug","price","n","up")})
        report["markets"][market] = {"calibration":digest, "input_sha256":sha, "model":fit(data),
                                     "audit":stats, "cards":cards, "folds":folds}
        print(market, stats["gain"], stats["loss"], stats["intervals"]["42"]["price"],
              stats["research_only_pass"], flush=True)
    output.write_text(json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("inputs", "output", "audit"):
        parser.add_argument(arg, type=Path)
    run(**vars(parser.parse_args()))
