"""Price-only controls, strict session receipts and frozen 20-session estimates."""
import copy
from datetime import datetime, timedelta
from hashlib import sha256

import numpy as np
import pandas as pd
import pytest

from scripts.heat_scenarios import ROOT, load_report, lookup
from scripts.public_evidence import advance_market
from scripts.public_gate import check_forward
from scripts.study_heat import fit, walk, features
from src import publication
from tests.test_publication import market_record


def test_runner_calibration_and_frozen_study_contract():
    report = load_report()
    assert set(report["markets"]) == set(publication.MARKETS)
    digest = sha256((ROOT / "data/calibration_params.json").read_bytes()).hexdigest()
    for code, result in report["markets"].items():
        assert result["calibration"] == digest
        assert len(result["audit"]["offsets"]) == 21
        assert result["model"]["last_maturity"] < report["reserve"]
        assert sum(x["n"] for x in result["folds"]) == result["audit"]["gain"]["n"]
        for fold in result["folds"]:
            assert pd.Timestamp(fold["last_maturity"]) < pd.Period(fold["quarter"], freq="Q").start_time
        for item in result["cards"]:
            assert item["date"] < item["entry"] < item["end"] < report["reserve"]
            assert item["n"] >= 60 and 0 <= item["up"] <= item["n"]


def test_future_price_mutation_does_not_change_features():
    dates = pd.bdate_range("2019-01-01", periods=450)
    prices = pd.DataFrame({"close":100 + np.arange(450)*.01 + np.sin(np.arange(450))}, index=dates)
    before = features(prices, "jp", {})
    prices.iloc[402:] *= 2
    after = features(prices, "jp", {})
    pd.testing.assert_frame_equal(before.iloc[:402], after.iloc[:402])
    prices.iloc[400] = np.nan
    assert pd.isna(features(prices, "jp", {}).loc[dates[405], "heat"])


def test_maturity_embargo_ties_and_price_only_fallback():
    idx = pd.bdate_range("2019-01-01","2022-03-31")
    i = np.arange(len(idx))
    # Pair both directions at each volatility level, even for an odd training size.
    data = pd.DataFrame(dict(heat=50.0, change=1., rising=i%2==0, vol=1+(i//2)/len(idx), position=i, terminal_20d=1.,
                             entry=idx+pd.offsets.BDay(1), maturity=idx+pd.offsets.BDay(21)), index=idx)
    data.loc[data.maturity >= "2022-01-01","terminal_20d"] = 999
    train = data[data.maturity < "2022-01-01"]
    with pytest.raises(ValueError, match="insufficient price regimes"):
        fit(train.assign(rising=True))
    model = fit(train)
    assert set(model["groups"]) == {"up_low","down_low","up_high","down_high"}
    assert lookup(model, True, 2., 0.)["split"] == "pooled"
    scored, folds = walk(data)
    assert folds[0]["last_maturity"] < "2022-01-01"
    assert (scored.aug == scored.price).all() and (scored.aug == 1.).all()


def test_forward_model_predictions_are_immutable_and_deadlines_rechecked():
    report = copy.deepcopy(load_report()["markets"]["us"])
    day = "2026-12-21"
    rec = market_record(observed=day)
    rec["calibration"]["sha256"] = report["calibration"]
    entries = {}
    now = datetime.fromisoformat("2026-12-21T22:05:00+00:00")
    advance_market(entries,"us",rec,now,successful=True,report=report)
    first = copy.deepcopy(entries[day])
    report["model"]["base"]["median"] += 99
    advance_market(entries,"us",rec,now+timedelta(minutes=5),successful=True,report=report)
    assert first == entries[day]
    def validate():
        check_forward("us",entries,{day:rec},day,first["estimates"]["model_sha256"])
    validate()
    entries[day]["recorded_at"] = "2026-12-22T14:30:00Z"
    with pytest.raises(ValueError, match="deadline"):
        validate()
    entries[day] = dict(first, entry_date=day, end_date=day, return_pct=0)
    with pytest.raises(ValueError, match="settlement"):
        validate()


@pytest.mark.parametrize("market", ["jp", "kr"])
@pytest.mark.parametrize("how", ["absent", "nan"])
def test_real_previous_session_only(monkeypatch, market, how):
    now = datetime.fromisoformat("2026-12-16T08:31:00Z")
    name, zone, symbol, _ = publication.MARKET_CALENDARS[market]
    cal = publication.get_calendar(name)
    days = cal.valid_days("2025-10-01", "2026-12-16").tz_localize(None)
    prices = pd.DataFrame({"Close": 100.+np.arange(len(days))}, index=days)
    start, last = days[-1]-timedelta(days=400), days[-1]
    old = prices.loc[days[-2]-timedelta(days=400):days[-2]]
    stamp = "2026-12-15T08:30:00Z"
    rows = [{"session_date":str(d.date()), "adjusted_close":price} for d,price in old.Close.items()]
    source = dict(provider="Yahoo Finance", calendar=name, timezone=zone, symbols=[symbol],
                  as_of="2026-12-15", fetched_at=stamp,
                  price_window=publication.build_price_window(symbol,name,zone,stamp,rows))
    prev = dict(status="verified", source=source, observed_date="2026-12-15", available_at=stamp)
    raw = prices.loc[start:last].copy()
    raw.attrs.update(regularMarketTime=int(publication.calendar_session(market, "2026-12-16")[0].timestamp()),
                     regularMarketPrice=float(raw.Close.iloc[-1]))
    monkeypatch.setattr(publication, "_fetch_yahoo_history", lambda *a, **kw: raw.copy())
    def fetch():
        return publication.fetch_live_market(market, now=now, previous=prev)
    expected, original = fetch()
    if how == "absent":
        raw = raw.drop(days[-2])
    else:
        raw.loc[days[-2],"Close"] = np.nan
    values, receipt = fetch()
    assert expected == values
    assert receipt["source"]["price_window"] == original["source"]["price_window"]
    assert receipt["source"]["reused_prior_close"]["session_date"] == "2026-12-15"
    raw.iloc[5,0] += 0.01
    with pytest.raises(publication.PublicationError, match="disagrees"):
        fetch()
    raw = prices.loc[start:days[-2]].copy()
    with pytest.raises(publication.PublicationError, match="missing internal"):
        fetch()
