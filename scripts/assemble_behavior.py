"""Combine the seven sealed panels and their pre-reserve reference distributions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.study_behavior import COMMON, DRAWS, FAMILY, LOCAL, PROTOCOL, SEED
from scripts.study_investors import ROOT
from scripts.study_news import digest
from scripts.study_signals import BLOCKS, TARGETS
from scripts.study_stress import text_digest
from src.behavior import ETFS, LABELS


def references(inputs):
    files = {m: (m+"-etf", "pressure") for m in ETFS}
    keys = {m+"-close": path for m, path in files.items()}
    keys.update({"world-credit": ("us-etf", "credit"), "us-breadth": ("us-etf", "breadth"),
                 "us-small": ("small", "small"), "us-term": ("us", "term"),
                 "us-convexity": ("us", "convexity")})
    keys.update({"tw-"+k:("tw", k) for k in LOCAL["tw"]})
    if set(keys) != set(LABELS):
        raise ValueError("reference and collector series differ")
    result = {}
    for key, (name, col) in keys.items():
        frame = pd.read_csv(inputs/f"{name}.csv", index_col="date", parse_dates=True)
        values = frame[col].dropna()
        if (len(values) < 252 or frame.index.max() >= pd.Timestamp("2026-09-11")
                or not frame.index.is_unique or not frame.index.is_monotonic_increasing
                or not np.isfinite(values).all()):
            raise ValueError("invalid reference distribution")
        bounds = np.quantile(values, np.arange(1, 100)/100)
        result[key] = dict(n=len(values), start=str(values.index[0].date()), end=str(values.index[-1].date()),
                           cutoffs=np.round(bounds, 9).tolist())
    return result


def combine(source, inputs, output):
    report = dict(protocol=PROTOCOL, seed=SEED, family=FAMILY, draws=DRAWS,
                  blocks=BLOCKS, thresholds=TARGETS, references=references(inputs),
                  markets={}, earlier={}, inputs={}, panels={})
    prior = text_digest(ROOT/"reports/investor-study.json")
    total = 0
    for name in (*ETFS, "tw-early", "us-early"):
        market, early = name[:2], name.endswith("-early")
        item = json.loads((source/(name+".json")).read_bytes())
        kinds = {"paths"} if early else set(COMMON).union(LOCAL.get(market, ()))
        if (item["market"] != market or item["early"] is not early or item["prior"] != prior
                or any(item[k] != report[k] for k in ("protocol", "seed", "family", "draws"))
                or set(item["tests"]) != kinds or any(set(v) != set(TARGETS) for v in item["tests"].values())):
            raise ValueError("unexpected study design")
        for filename, pin in item["inputs"].items():
            if report["inputs"].setdefault(filename, pin) != pin:
                raise ValueError("inconsistent input digest")
            if not filename.startswith("trade-") and not filename.endswith("-study.csv"):
                if digest(inputs/filename) != pin:
                    raise ValueError("changed indicator inputs")
        report["panels"][name] = {k:item[k] for k in ("sessions", "availability")}
        report["earlier" if early else "markets"][market] = item["tests"]
        total += len(kinds)*len(TARGETS)
    if total+222 != FAMILY or text_digest(ROOT/"reports/behavior-protocol.md") != PROTOCOL:
        raise ValueError("unregistered comparisons")
    report.update(prior=prior, comparisons=total)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                      encoding="utf-8", newline="\n")
    print(total, text_digest(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("source", "inputs", "output"):
        parser.add_argument(name, type=Path)
    combine(**vars(parser.parse_args()))
