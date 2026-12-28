"""Late Cboe closes for two context-only ranks. Historical models stay official-only."""
from __future__ import annotations

import json
import math
import re
from datetime import time, timedelta

import numpy as np
import pandas as pd

from src import behavior
from src.market_sessions import get_calendar


SYMBOLS = {"us-term": ("VIX9D", "VIX3M"), "us-convexity": ("VVIX",)}
PROVISIONAL = "yahoo"
SOURCE = "Yahoo provisional"
NY = "America/New_York"


def secondary(symbol):
    return behavior.chart_url("%5E"+symbol).replace("range=6mo", "range=2y")


def _price(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("invalid index level")
    # Stored quote arrays are binary32. Reject fractional cents beyond rounding noise.
    if abs(value - round(value, 2)) > 0.0001:
        raise ValueError("unexpected index precision")
    return round(value, 2)


def _checked_quote(raw, symbol, days, reference, close):
    chart = json.loads(raw)["chart"]
    row, = chart["result"]
    meta = row["meta"]
    expected = dict(symbol="^"+symbol, currency="USD", instrumentType="INDEX", exchangeName="WCB",
                    exchangeTimezoneName=NY, priceHint=2, dataGranularity="1d", range="2y")
    if chart["error"] is not None or any(meta[k] != v for k, v in expected.items()):
        raise ValueError("wrong volatility index or frequency")
    reported = meta["regularMarketTime"]
    if type(reported) is not int or not 900 <= reported - close.timestamp() < 960:
        raise ValueError("missing final index quote")
    stamps = row["timestamp"]
    if not all(type(t) is int for t in stamps):
        raise ValueError("invalid index timestamps")
    index = pd.to_datetime(stamps, unit="s", utc=True).tz_convert(NY).tz_localize(None)
    if (not index.is_unique or not index.is_monotonic_increasing
            or not index[-len(days):].equals(days + pd.Timedelta(hours=9, minutes=30))):
        raise ValueError("unmatched index sessions")
    bars, = row["indicators"]["quote"]
    if any(not isinstance(bars[k], list) or len(bars[k]) != len(index) for k in ("open", "high", "low", "close")):
        raise ValueError("missing index bars")
    levels = [_price(x) for x in bars["close"][-len(days):]]
    opening, high, low = (_price(bars[k][-1]) for k in ("open", "high", "low"))
    if not low <= opening <= high or not low <= levels[-1] <= high or levels[-1] != _price(meta["regularMarketPrice"]):
        raise ValueError("inconsistent closing bar")
    # Check all 252 prior sessions and today's official leg if it has arrived.
    n = len(days) if pd.notna(reference.iloc[-1]) else len(days)-1
    if not np.array_equal(reference.iloc[:n].to_numpy(), levels[:n]):
        raise ValueError("conflicting index history")
    return levels[-1]


def _value(levels):
    first, *other = levels
    result = float(np.log(first / other[0] if other else first))
    if not math.isfinite(result):
        raise ValueError("missing official session")
    return result


def is_provisional(key, item, status):
    """Do not lose the alternate flag or attach it to official-only receipts."""
    symbols = SYMBOLS[key]
    provisional = "provisional" in item
    if provisional != (status.get("fallback") == SOURCE):
        raise ValueError("conflicting provisional status")
    expected = [behavior.CBOE.format(s) for s in symbols]
    if provisional:
        expected += [secondary(s) for s in symbols]
    if ([r["url"] for r in item["receipts"]] != expected
            or any(not re.fullmatch("[a-f0-9]{64}", r["sha256"]) for r in item["receipts"])):
        raise ValueError("invalid volatility source")
    return provisional


def collect(key, asof, now, pending, confirm, get, receipts):
    """Use an alternate only for a one-session lag after a regular close."""
    symbols = SYMBOLS[key]
    latest = behavior._days("NYSE", asof + timedelta(days=1), 1)
    day = latest[-1].date()
    raw = {s: get(behavior.CBOE.format(s)) for s in symbols}

    def official(grid):
        return [behavior.option_closes(raw[s], s, grid).iloc[-1] for s in symbols]

    if pending and pending < day.isoformat():
        # An invalid new bar cannot erase an independently verifiable prior close.
        confirm(dict(period=pending, receipts=list(receipts),
                     value=_value(official(pd.DatetimeIndex([pending])))))
    row = dict(period=day.isoformat(), receipts=receipts)
    current_levels = official(latest)
    if all(pd.notna(x) for x in current_levels):
        return dict(row, value=_value(current_levels))

    # Only the alternate path requires an intact comparison year.
    days = behavior._days("NYSE", asof + timedelta(days=1), 253)
    index = {s: behavior.option_closes(raw[s], s, days) for s in symbols}
    for symbol, data in index.items():
        expected = days[-1] if pd.notna(data.iloc[-1]) else days[-2]
        tail = raw[symbol].rstrip().splitlines()[-1].split(b",")[0]
        if tail != expected.strftime("%m/%d/%Y").encode() or data.loc[days[:-1]].isna().any():
            raise ValueError("unverified Cboe history")
    close = get_calendar("NYSE").schedule(day, day).market_close.iloc[0].tz_convert(NY)
    current = pd.Timestamp(now).tz_convert(NY)
    if close.time() != time(16) or current.date() != day or current < close + timedelta(minutes=45):
        raise ValueError("outside same-day reconciliation window")
    levels = [_checked_quote(get(secondary(s)), s, days, index[s].loc[days], close) for s in symbols]
    return dict(row, provisional=PROVISIONAL, value=_value(levels))
