"""Boundaries for later reconstruction, the public prospective cohort and walk-forward forecasts."""
from datetime import datetime, timedelta
from copy import deepcopy

import numpy as np
import pandas as pd
import pytest

from scripts.public_evidence import advance_market, recover_scores
from scripts.terminal_validation import forecasts, loss
from src.publication import MARKET_CALENDARS, build_price_window, get_calendar
from tests.test_publication import market_record


def test_no_backfill_and_immutable_first_observation():
    entries = {}
    def record(day, now, success=True):
        advance_market(entries, "us", market_record(observed=day),
                       datetime.fromisoformat(now), successful=success)

    record("2026-12-18", "2026-12-18T22:05:00+00:00")
    record("2026-12-21", "2026-12-22T14:30:00+00:00")
    record("2026-12-21", "2026-12-21T21:59:59+00:00")
    record("2026-12-21", "2026-12-21T22:10:00+00:00", False)
    assert not entries
    record("2026-12-21", "2026-12-21T22:05:00+00:00")
    initial = deepcopy(entries)
    record("2026-12-21", "2026-12-21T22:10:00+00:00")
    assert initial == entries
    days = get_calendar("NYSE").valid_days("2026-12-21", "2027-02-01").strftime("%Y-%m-%d").tolist()
    for day in days[20:22]:
        record(day, day + "T22:30:00+00:00")
        if day == days[20]:
            assert "return_pct" not in entries[days[0]]
    first = entries[days[0]]
    assert (first["entry_date"], first["end_date"]) == (days[1], days[21])
    window = market_record(observed=days[21])["source"]["price_window"]
    rows = window["rows"]
    assert first["return_pct"] == pytest.approx(100*(rows[-1]["adjusted_close"]/rows[-21]["adjusted_close"]-1))
    saved = deepcopy(first)
    record(days[22], days[22]+"T22:05:00+00:00")
    assert saved == entries[days[0]]


def test_recovery_only_in_separate_column_when_bracketed_and_complete():
    market = "jp"
    left, gap, right = "2026-12-15", "2026-12-16", "2026-12-17"
    cal, zone, symbol, _ = MARKET_CALENDARS[market]
    available = "2026-12-17T08:00:00Z"
    days = get_calendar(cal).valid_days(pd.Timestamp(right) - timedelta(days=400), right)
    prices = [dict(session_date=d.date().isoformat(), adjusted_close=100.0+i) for i,d in enumerate(days)]
    window = build_price_window(symbol, cal, zone, available, prices)
    source = dict(provider="Yahoo Finance", symbols=[symbol], calendar=cal, timezone=zone,
                  as_of=right, fetched_at=available, price_window=window)
    record = dict(source_symbol=symbol, source_auto_adjust=True,
                  calibration=market_record()["calibration"], available_at=available,
                  source=source, source_close=prices[-3]["adjusted_close"])
    dates = {left:deepcopy(record), right:record}
    rows = {(market,gap):dict(score_status="missing")}
    def reconstruct():
        recover_scores(rows, {market:dates}, {market:{right:source}})
    dates[left]["calibration"]["sha256"]="b"*64
    reconstruct()
    assert rows[market,gap]=={"score_status":"missing"}
    dates[left]["calibration"]=record["calibration"]
    dates[left]["source_close"] += 1
    reconstruct()
    assert rows[market,gap]=={"score_status":"missing"}
    dates[left]["source_close"] -= 1
    reconstruct()
    row = rows[market,gap]
    assert row["score_status"]=="recomputed" and float(row["recomputed_close_score"])==50
    assert row["evidence_recorded_at"] == available
    assert not ({"score","original_published_close_score","available_at"} & set(row))
    assert gap not in dates


def test_interval_score_and_mature_training_boundary():
    scored = loss(np.array([0,3,-4]),np.array([[-2,0,2]]*3))
    assert list(scored["interval_score"])==[4,14,24]
    idx = pd.bdate_range("2020-01-01","2022-03-31")
    data = pd.DataFrame(dict(terminal_20d=1., volatility_20=0.02,
                             maturity=idx+pd.offsets.BDay(21)), index=idx)
    data.loc[(data.index<"2022-01-01") & (data.maturity>="2022-01-01"),"terminal_20d"]=500
    metrics, folds = forecasts(data)
    assert folds[0]["last_maturity"]<"2022-01-01"
    assert folds[0]["train"] == (data.maturity < "2022-01-01").sum()
    assert metrics.scaled_mae.max()==0
