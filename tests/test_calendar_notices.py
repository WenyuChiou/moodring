from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from scripts import forward_observations
from src import publication, validation_gate
from src.asof_history import _post_close_session
from src.market_sessions import get_calendar


@pytest.mark.parametrize("market,exchange,closed", [
    ("tw", "XTAI", "2026-07-10"), ("tw", "XTAI", "2026-10-23"),
    ("kr", "XKRX", "2026-06-03"), ("kr", "XKRX", "2026-07-17"),
])
def test_announced_closure_changes_calendar_and_public_entry(market, exchange, closed):
    assert not get_calendar(exchange, legacy=True).valid_days(closed, closed).empty
    assert get_calendar(exchange).valid_days(closed, closed).empty
    assert get_calendar(exchange).schedule(closed, closed).empty
    assert not validation_gate._is_market_open(closed, market)
    assert not _post_close_session(market, closed, closed + "T08:00:00Z")
    with pytest.raises(ValueError):
        forward_observations.target_day(market, date.fromisoformat(closed))


@pytest.mark.parametrize("tz", ["UTC", "Asia/Seoul", None])
def test_krx_first_open_2027_only_changes_the_announced_open(tz):
    calendar = get_calendar("XKRX")
    legacy = get_calendar("XKRX", legacy=True)
    start, end = "2026-12-30", "2027-01-05"
    expected = legacy.schedule(start, end, tz=tz)
    day = pd.Timestamp("2027-01-04")
    assert expected.index.strftime("%Y-%m-%d").tolist() == [start, "2027-01-04", end]
    assert expected.at[day, "market_close"] == pd.Timestamp("2027-01-04T06:30Z").tz_convert(tz)
    unchanged = expected.copy()
    expected.at[day, "market_open"] = pd.Timestamp("2027-01-04T01:00Z").tz_convert(tz)
    for mode in (True, False):
        actual = calendar.schedule(start, end, tz=tz, force_special_times=mode)
        pd.testing.assert_frame_equal(actual, expected)
    regular = legacy.schedule(start, end, tz=tz, force_special_times=None)
    pd.testing.assert_frame_equal(calendar.schedule(start, end, tz=tz, force_special_times=None), regular)
    pd.testing.assert_frame_equal(legacy.schedule(start, end, tz=tz), unchanged)
    close_only = calendar.schedule(start, end, tz=tz, market_times=["market_close"])
    pd.testing.assert_frame_equal(close_only, unchanged[["market_close"]])


@pytest.mark.parametrize("at, on_time", [
    ("2027-01-04T00:00:00Z", True),
    ("2027-01-04T00:59:59Z", True),
    ("2027-01-04T01:00:00Z", False),
])
def test_krx_year_end_receipt_uses_the_actual_next_open(at, on_time):
    from scripts.refresh_moodring_v1 import _session_receipt

    receipt = _session_receipt("kr", {
        "status": "verified", "observed_date": "2026-12-30", "available_at": at,
    })
    assert receipt["next_open_at"] == "2027-01-04T01:00:00Z"
    assert receipt["before_next_open"] is on_time
    japan = get_calendar("JPX").schedule("2027-01-04", "2027-01-04")
    assert japan.iloc[0].market_open == pd.Timestamp("2027-01-04T00:00Z")


def test_twse_actual_months_and_exchange_dates_agree():
    from scripts.check_official_sources import parse_twse_json
    root = Path(__file__).resolve().parents[1] / "reports/evidence/hosted/twse"
    month_paths = [*sorted(root.glob("2026-*.json")), root.parents[1] / "official/tw_response.json"]
    months = []
    for month in month_paths:
        rows = parse_twse_json(month.read_bytes())
        months.append(rows[0].date[:7])
        begin = pd.Timestamp(months[-1] + "-01")
        end = begin + pd.offsets.MonthEnd()
        calendar = get_calendar("XTAI")
        assert [d.date().isoformat() for d in calendar.valid_days(begin, end)] == [r.date for r in rows]
    assert months == [f"2026-{month:02d}" for month in range(5, 12)]


@pytest.mark.parametrize("market,holiday,other_market,other_close", [
    ("jp", "2026-11-23", "tw", "05:30"),
    ("us", "2026-11-26", "tw", "05:30"),
    ("tw", "2026-12-25", "jp", "06:30"),
    ("kr", "2026-12-31", "us", "21:00"),
    ("eu", "2026-12-25", "jp", "06:30"),
])
def test_holiday_is_local_to_its_market(market, holiday, other_market, other_close):
    with pytest.raises(publication.PublicationError, match="not a .* trading session"):
        publication.calendar_session(market, holiday)
    close, _ = publication.calendar_session(other_market, holiday)
    assert close.strftime("%H:%M") == other_close


def test_half_days_count_and_closures_shift_exact_labels():
    # Thanksgiving is closed; the next day has a real NYSE close at 13:00 ET.
    _, next_due = publication.calendar_session("us", "2026-11-25")
    assert next_due == "2026-11-27T20:00:00Z"
    early_close, _ = publication.calendar_session("us", "2026-11-27")
    assert early_close.isoformat() == "2026-11-27T18:00:00+00:00"
    assert forward_observations.session_at("us", early_close) == date(2026, 11, 27)
    # Known Taiwan typhoon closure shifts the 20th trading close by one day.
    start = date(2026, 6, 15)
    original_dates = get_calendar("XTAI", legacy=True).valid_days(start, "2026-07-20")
    assert original_dates[20].date() == date(2026, 7, 14)
    assert forward_observations.target_day("tw", start) == date(2026, 7, 15)


def test_null_confirmation_only_on_announced_closure(monkeypatch):
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    day = now.date()
    dates = get_calendar("XTAI", legacy=True).valid_days(publication.window_start("tw", day), day).tz_localize(None)
    frame = pd.DataFrame({"Close": [200 + i % 13 for i in range(len(dates))]}, index=dates, dtype=float)
    frame.loc["2026-10-23", "Close"] = float("nan")
    monkeypatch.setattr("yfinance.Ticker.history", lambda *args, **kwargs: frame)
    _, receipt = publication.fetch_live_market("tw", now=now)
    assert receipt["source"]["empty_announced_closure_rows"] == 1
    assert receipt["source"]["provisional_rows_excluded"] == 0
    publication._price_window_inputs("tw", receipt["source"])
    frame.loc["2026-10-22", "Close"] = float("nan")
    with pytest.raises(publication.PublicationError, match="NaN"):
        publication.fetch_live_market("tw", now=now)
    frame.loc["2026-10-22":"2026-10-23", "Close"] = 215
    with pytest.raises(publication.PublicationError, match="unexpected price dates"):
        publication.fetch_live_market("tw", now=now)
