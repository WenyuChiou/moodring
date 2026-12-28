"""Separate later reconstructions from scores actually archived before the next open."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path

import pandas as pd

from src.market_sessions import get_calendar
from src.publication import (MARKETS, MARKET_CALENDARS, _atomic_json, _price_window_inputs,
                             provisional_index, validate_index_quote, window_start)
from scripts.volatility_outlook import FIRST_US_SESSION, from_record as volatility_reading, realized
from src.score_components import components
from src.utils import rsi

# The public cohort starts after the cutover weekend. No retrospective enrollment.
FIRST_SESSION = "2026-12-21"
HORIZON = 20


def _sessions(market, start, end):
    calendar = get_calendar(MARKET_CALENDARS[market][0])
    return [day.date().isoformat() for day in calendar.valid_days(start, end)]


def recover_scores(rows, snapshots, sources):
    """Rebuild only internal gaps bracketed by the same calibration and instrument.

    The earliest complete later window must contain the entire high lookback.
    The original score, availability, daily receipts and prospective ledger stay empty.
    """
    for market, dates in snapshots.items():
        if len(dates) < 2:
            continue
        days = sorted(dates)
        for left, right in zip(days, days[1:]):
            gaps = [d for m, d in rows if m == market and left < d < right
                    and rows[m, d].get("score_status") == "missing"]
            if not gaps:
                continue
            first, last = dates[left], dates[right]
            calibration = first.get("calibration", {})
            source = sources.get(market, {}).get(right)
            if (not source or not calibration.get("sha256") or calibration != last.get("calibration")
                    or not first.get("source_symbol") or first["source_symbol"] != last.get("source_symbol")
                    or first.get("source_auto_adjust") != last.get("source_auto_adjust")
                    or first["source"]["provider"] != last["source"]["provider"]):
                continue
            _price_window_inputs(market, source)
            window = source["price_window"]
            prices = {r["session_date"]: r["adjusted_close"] for r in window["rows"]}
            if left not in prices or not math.isclose(prices[left], first["source_close"], abs_tol=0.005):
                continue
            for day in gaps:
                saved = rows[market, day]
                if any(saved.get(k) not in ("", None) for k in
                       ("score", "original_published_close_score", "recomputed_close_score")):
                    continue
                end = date.fromisoformat(day)
                required = _sessions(market, window_start(market, end), end)
                if market not in ("tw", "us"):
                    required = required[-252:]
                    if len(required) < 252:
                        continue
                if (len(required) < (50 if market == "tw" else 60) or required[-1] != day
                        or not all(d in prices for d in required)):
                    continue
                closes = pd.Series([prices[d] for d in required], dtype=float)
                strength = float(rsi(closes).iloc[-1])
                if not math.isfinite(strength):
                    continue
                raw = dict(close_RSI14=round(strength, 1),
                           close_vs_52w_high_pct=round(float(closes.iloc[-1] / closes.max() * 100), 1),
                           close_20d_return_pct=round(float((closes.iloc[-1] / closes.iloc[-21] - 1) * 100), 2))
                result = components(raw, "close", calibration["params"])
                saved.update(score_status="recomputed", recomputed_close_score=str(result["total"]),
                             source_reference="later-window:" + window["sha256"],
                             formula_reference=calibration["sha256"], evidence_recorded_at=last["available_at"],
                             source_symbol=first["source_symbol"], source=source["provider"],
                             source_close=str(prices[day]), source_auto_adjust=str(window["auto_adjust"]).lower(),
                             rsi=str(raw["close_RSI14"]), relative_to_high_pct=str(raw["close_vs_52w_high_pct"]),
                             momentum_20d_pct=str(raw["close_20d_return_pct"]))
                for k, weight in result["normalized_weights"].items():
                    saved[{"vs_high":"relative_to_high_weight", "rsi":"rsi_weight",
                           "momentum":"momentum_20d_weight"}[k]] = str(weight)


def _timestamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("receipt requires timezone")
    return stamp


def forward_views(ledger):
    """Keep the exact original receipts auditable without scoring withdrawn forecasts."""
    active, excluded = {}, {}
    for market, entries in ledger.items():
        active[market], excluded[market] = {}, {}
        for day, entry in entries.items():
            if provisional_index(market, day, entry["available_at"]):
                if "superseded" in entry or "return_pct" in entry:
                    raise ValueError("provisional forecast cannot supersede or settle")
                excluded[market][day] = entry
                continue
            row = dict(entry)
            old = row.pop("superseded", None)
            if old is not None:
                if "superseded" in old or "return_pct" in old:
                    raise ValueError("invalid excluded forecast")
                if not provisional_index(market, day, old["available_at"]):
                    raise ValueError("cannot supersede a confirmed forecast")
                excluded[market][day] = old
            active[market][day] = row
    return active, excluded


def advance_market(entries, market, record, now, *, successful, report=None):
    """Freeze t before the next open. Settle t+1 to t+21 from a single complete price vintage."""
    if not successful or record.get("status") not in {"verified", "closed"}:
        return
    day = record["observed_date"]
    available = _timestamp(record["available_at"])
    if day < FIRST_SESSION or available > now or provisional_index(market, day, record["available_at"]):
        return
    source = record["source"]
    _price_window_inputs(market, source)
    if source["as_of"] != day:
        raise ValueError("source date does not match observation")
    # Validate before the first state mutation, including settlements of older entries.
    validate_index_quote(market, record)
    window = source["price_window"]
    prices = {r["session_date"]: r["adjusted_close"] for r in window["rows"]}
    sessions = list(prices)
    for signal, entry in entries.items():
        if ("return_pct" in entry or signal not in prices
                or provisional_index(market, signal, entry["available_at"])):
            continue
        if (entry["symbol"], entry["adjusted"]) != (window["ticker"], window["auto_adjust"]):
            continue
        start = sessions.index(signal) + 1
        if start + HORIZON >= len(sessions):
            continue
        buy, end = sessions[start], sessions[start + HORIZON]
        if "volatility" in entry:
            entry["realized_volatility_pct"] = realized([prices[d] for d in sessions[start:start+HORIZON+1]])
        entry.update(entry_date=buy, end_date=end, return_pct=100 * (prices[end] / prices[buy] - 1),
                     settled_at=now.isoformat(), outcome_window=window["sha256"])
    previous = entries.get(day)
    if previous and not provisional_index(market, day, previous["available_at"]):
        return
    cal = get_calendar(MARKET_CALENDARS[market][0])
    end = date.fromisoformat(day) + timedelta(days=14)
    sessions = cal.schedule(start_date=day, end_date=end)
    if (len(sessions) < 2 or sessions.index[0].date().isoformat() != day
            or not sessions.iloc[0].market_close <= available <= now < sessions.iloc[1].market_open):
        return
    entry = dict(score=record["score"], formula=record["calibration"]["sha256"],
                        available_at=record["available_at"], recorded_at=now.isoformat(),
                        symbol=window["ticker"], adjusted=window["auto_adjust"], window=window["sha256"])
    if report is not None:
        from scripts.heat_scenarios import estimates, live_scenario
        entry["estimates"] = estimates(live_scenario(report, record))
    if market == "us" and day >= FIRST_US_SESSION:
        entry["volatility"] = volatility_reading(market, record)
    if previous:
        if ("return_pct" in previous or "superseded" in previous
                or _timestamp(previous["recorded_at"]) > available
                or any(previous[k] != entry[k] for k in ("symbol", "adjusted", "formula"))):
            raise ValueError("conflicting provisional forecast")
        entry["superseded"] = previous
    entries[day] = entry


def update_forward(state: Path, observations, attempts):
    path = state / "public-forward.json"
    ledger = json.loads(path.read_bytes())
    if set(ledger) != set(MARKETS):
        raise ValueError("incomplete forward market universe")
    now = datetime.now(timezone.utc)
    from scripts.heat_scenarios import load_report
    reports = load_report()["markets"]
    for market, record in observations.items():
        advance_market(ledger[market], market, record, now, report=reports[market],
                       successful=attempts.get(market, {}).get("status") in {"verified", "closed"})
    _atomic_json(path, ledger)
