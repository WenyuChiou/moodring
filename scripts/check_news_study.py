"""Supplementary diagnostics. Never used to select, fit or publish trading signals."""
import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from scripts.study_news import (DRAWS, ETF, ROOT, SEED, TEST, align_news, digest,
                                evaluate, loss, prepare)
from src.news_sources import LIMITS, daily_gpr, regional_gpr, sentiment


def concordance(x, y):
    # Exclude each sampled block boundary from the variation calculation by
    # taking month-to-month changes before resampling the paired changes.
    def rho(a, b):
        a, b = rankdata(a, axis=-1), rankdata(b, axis=-1)
        a -= a.mean(-1, keepdims=True)
        b -= b.mean(-1, keepdims=True)
        return (a*b).sum(-1) / np.sqrt((a*a).sum(-1)*(b*b).sum(-1))

    a, b = np.diff(x), np.diff(y)
    n = len(a)
    starts = np.random.default_rng(SEED).integers(n, size=(DRAWS, (n+5)//6))
    idx = (starts[:, :, None]+np.arange(6)).reshape(DRAWS, -1)[:, :n] % n
    boot = np.concatenate([rho(a[j], b[j]) for j in np.array_split(idx, 20)])
    return dict(changes=n, levels=rho(x, y), differences=rho(a, b),
                change_interval_two_tests=np.quantile(boot, [.0125, .9875]).tolist())


def run(inputs, factors, trades, news, raw, audit, output):
    checked = {}
    def read(k):
        checked[k] = digest(raw/k)
        if json.loads((raw/(k+".meta")).read_bytes())["sha256"] != checked[k]:
            raise ValueError("revision file changed")
        return (raw/k).read_bytes()

    world = daily_gpr(pd.read_excel(BytesIO(read("gpr2"))))
    regional = pd.read_excel(BytesIO(read("gpr0")))
    sf = sentiment(read("fr_fixed"))
    counts = pd.read_csv(news/"counts.csv", parse_dates=["day"], index_col="day").resample("MS").sum()
    index = pd.date_range("2016-01-01", "2026-08-01", freq="MS")
    stress = ((counts.adverse-counts.relief)/counts["items"]).loc[index]
    measures = {name: concordance(stress.to_numpy(), s.resample("MS").mean().loc[index].to_numpy())
                for name, s in [("global_gpr", world), ("us_sentiment", sf)]}
    prior = json.loads((ROOT/"reports/semantic-study.json").read_bytes())
    out = dict(raw_sha256=checked, concordance=measures, revised={})
    for m in ETF:
        df = prepare(inputs, factors, trades, news, m)
        for k, key, revised in (("global", "global", world), ("regional", m, regional_gpr(regional, m))):
            obs = pd.read_csv(news/(key+".csv"), parse_dates=["period", "ready"])
            obs["value"] = obs.period.map(revised)
            df[k] = align_news(df.index, obs, LIMITS["world-geopolitics" if k=="global" else m+"-geopolitics"])
        original = pd.read_csv(audit/f"{m}-joint-main.csv", index_col="signal", parse_dates=["signal"])
        newer, _ = evaluate(df, "joint")
        if not original.index.equals(newer.index) or not np.allclose(original.control, newer.control):
            raise ValueError("revision changed dates or price benchmark")
        gains = {}
        for k, risk in (("terminal", False), ("risk", True)):
            y = loss(newer, risk)
            gains[k] = float(np.mean(y[:, 0]-y[:, 1]))
            v = prior["markets"][m]["joint"][k]
            # A separate direct calculation from saved paths verifies sign and units.
            truth = original.risk if risk else original.terminal_20d
            for col, name in (("estimate", "model"), ("control", "control"), ("naive", "naive")):
                err = original[("risk_" if risk else "")+col]-truth
                if not np.isclose(np.mean(err**2 if risk else abs(err)), v[name], atol=1e-10, rtol=0):
                    raise ValueError("loss mismatch")
        if original.index[0] < TEST:
            raise ValueError("early evaluation")
        out["revised"][m] = gains
    output.write_text(json.dumps(out, allow_nan=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("inputs", "factors", "trades", "news", "raw", "audit", "output"):
        parser.add_argument(key, type=Path)
    run(**vars(parser.parse_args()))
