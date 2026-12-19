"""Fixed historical partitions and matching as-of estimates. No fit on live data."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "reports/heat-scenarios.json"


def fingerprint(model):
    encoded = json.dumps(model, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def group_key(direction, volatile):
    return ("up" if direction else "down") + ("_high" if volatile else "_low")


def lookup(model, direction, volatility, heat):
    name = group_key(direction, volatility >= model["volatility_cut"])
    node = model["groups"][name]
    side = "warm" if heat >= node["heat_cut"] else "cool"
    sample = node.get(side, node["price"])
    return {"condition": name, "split": side if side in node else "pooled",
            "sample": sample, "price_median": node["price"]["median"],
            "base_median": model["base"]["median"]}


def live_scenario(report, record):
    """The price window has already passed the production validator."""
    if report["calibration"] != record["calibration"]["sha256"]:
        raise ValueError("heat model and price calibration differ")
    prices = record["source"]["price_window"]["rows"][-21:]
    if len(prices) != 21 or prices[-1]["session_date"] != record["observed_date"]:
        raise ValueError("invalid 20-session lookback")
    close = np.asarray([row["adjusted_close"] for row in prices], dtype=float)
    if not np.isfinite(close).all() or np.any(close <= 0):
        raise ValueError("invalid scenario input")
    vol = float(np.std(np.diff(np.log(close))) * 100)
    return {**lookup(report["model"], close[-1] >= close[0], vol, record["score"]),
            "as_of": record["observed_date"], "volatility": vol,
            "model_sha256": fingerprint(report["model"])}


def estimates(scenario):
    return {"model_sha256": scenario["model_sha256"], "history": scenario["base_median"],
            "price": scenario["price_median"], "heat": scenario["sample"]["median"]}


def load_report():
    return json.loads(MODEL.read_bytes())
