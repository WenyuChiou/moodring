"""Rebuild the MTX live percentile reference from eight dated FinMind snapshots."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np

from scripts import behavior_release as release
from scripts.behavior_inputs import mini_history, sessions


def build(getbytes):
    inputs = {}

    def raw(key):
        name = key + ".json"
        data = getbytes(name)
        inputs[name] = sha256(data).hexdigest()
        return data

    def reference(days):
        values = [history[d] for d in days]
        bounds = np.quantile(values, np.arange(1, 100) / 100)
        return dict(n=len(days), start=str(days[0]), end=str(days[-1]),
                    cutoffs=np.round(bounds, 9).tolist())

    grid = sessions("tw")
    history = mini_history(raw, grid)
    days = grid.date
    old = release.load_study()["references"]["tw-mini"]
    if (len(days) != 2605 or set(history) != set(days)
            or reference(days[-old["n"]:]) != old):
        raise ValueError("unmatched MTX reference history")
    return dict(study=release.STUDY, inputs=inputs, **reference(days))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    args = parser.parse_args()
    report = build(lambda name: (args.sources / name).read_bytes())
    if report != release.mini_reference():
        raise ValueError("MTX snapshot hashes or reference changed")
    print("Verified MTX sessions", report["n"], report["start"], report["end"])


if __name__ == "__main__":
    main()
