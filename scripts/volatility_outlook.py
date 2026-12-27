"""Pinned annualized 20-session risk experiment, separate from the heat score."""
from __future__ import annotations

from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = "c23ba86d6a09d0449e6812479eaca35d93852f189005fb972e488b232c13412f"
STUDY = "b7f1ba96ead9553349c19c9b8d40da2b62af62dd96b136639ee3384d2364b669"
FIRST_US_SESSION = "2026-12-28"


def _load(name, digest):
    data = (ROOT/"reports"/name).read_bytes().replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != digest:
        raise ValueError("unverified risk model or study")
    return json.loads(data)


def model():
    fitted = _load("volatility-model.json", MODEL)
    if (fitted["study"] != STUDY or fitted["symbol"] != "SPY"
            or fitted["inputs"] != ["log_rv5", "log_rv20", "log_rv60"]):
        raise ValueError("risk model mismatch")
    return fitted


def _squares(values):
    if (len(values) < 21 or any(type(x) not in (int, float) or not math.isfinite(x)
                                or x <= 0 for x in values)):
        raise ValueError("invalid risk closes")
    return np.square(np.diff(np.log(values))) * 252


def realized(values):
    """Twenty daily log returns. The input starts at entry, never at the signal close."""
    if len(values) != 21:
        raise ValueError("expected entry and 20 following closes")
    return round(100*math.sqrt(_squares(values).mean()), 6)


def reading(market, day, closes):
    if market not in ("us", "tw"):
        raise ValueError("unregistered volatility market")
    data = dict(as_of=day, trailing_pct=realized(closes[-21:]))
    if market == "tw":
        return dict(**data, status="history_only")
    squares = _squares(closes[-61:])
    fit = model()
    data.update(model_sha256=MODEL, historical_pct=round(100*math.sqrt(fit["historical"]), 6))
    if len(squares) < 60:
        return dict(**data, status="short")
    rv = np.array([squares[-n:].mean() for n in (5, 20, 60)])
    if min(rv) <= 0:
        return dict(**data, status="flat")
    normalized = (np.log(rv)-fit["mean"])/fit["scale"]
    prediction = 100*math.exp((fit["intercept"]+normalized.clip(-4, 4) @ fit["beta"])/2)
    return dict(**data, status="estimated", forecast_pct=round(prediction, 6),
                clipped=bool(np.any(np.abs(normalized) > 4)))


def from_record(market, record):
    window = record["source"]["price_window"]
    rows = window["rows"]
    if (not rows or rows[-1]["session_date"] != record["observed_date"]
            or (market == "us" and (window["ticker"] != "SPY" or window["auto_adjust"] is not True))):
        raise ValueError("risk observation identity mismatch")
    return reading(market, record["observed_date"], [r["adjusted_close"] for r in rows])


def summary():
    report = _load("protection-study.json", STUDY)
    stats = {}
    for market in ("tw", "us"):
        panels = report["panels"]
        current = panels[market]["variance"]["price"]
        previous = panels[market+"-early"]["variance"]["price"]
        replicated = current["research_pass"] and previous["research_pass"]
        if replicated != (market == "us"):
            raise ValueError("risk evidence inconsistent with publication")
        stats[market] = dict(n=current["n"], earlier_n=previous["n"], replicated=replicated,
                             mae={k: current["vol_mae_pp"][k] for k in ("historical", "trailing", "price")})
    return stats


def check_entry(market, day, row):
    """Earlier immutable return records never acquire a retrospective volatility call."""
    expected = market == "us" and day >= FIRST_US_SESSION
    if (("volatility" in row) != expected
            or ("realized_volatility_pct" in row) != (expected and "return_pct" in row)):
        raise ValueError("invalid prospective volatility enrollment")
    if not expected:
        return
    v = row["volatility"]
    keys = {"as_of", "trailing_pct", "historical_pct", "model_sha256", "status"}
    if v.get("status") == "estimated":
        keys.update(("forecast_pct", "clipped"))
        if not isinstance(v.get("clipped"), bool) or not v.get("forecast_pct"):
            raise ValueError("invalid volatility projection")
    numbers = [v.get("trailing_pct"), v.get("forecast_pct", 0), row.get("realized_volatility_pct", 0)]
    if (set(v) != keys or v["as_of"] != day or v["model_sha256"] != MODEL
            or v["status"] not in ("estimated", "flat", "short")
            or v["historical_pct"] != round(100*math.sqrt(model()["historical"]), 6)
            or any(type(x) not in (float, int) or not math.isfinite(x) or x < 0 for x in numbers)):
        raise ValueError("bad volatility record")
