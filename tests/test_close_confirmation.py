"""Auction-close guards and honest handling of earlier same-day provisional index receipts."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import csv
import io
import json

import pandas as pd
import pytest

from scripts import (
    moodring_release as release,
    public_evidence as study,
    public_gate as gate,
)
from scripts import refresh_moodring_v1 as refresh
from src import publication as pub
from src.score_components import components

DAY = "2026-12-28"
CLOSE = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)
EARLY = CLOSE + timedelta(minutes=9)
FINAL = CLOSE + timedelta(minutes=32)


def series(market, *, end=DAY, last=135.0):
    cal = pub.get_calendar(pub.MARKET_CALENDARS[market][0])
    dates = cal.valid_days(
        pd.Timestamp(end).date() - timedelta(days=400), end
    ).tz_localize(None)
    values = [100 + 0.15 * i + (i % 6) for i in range(len(dates))]
    frame = pd.DataFrame({"Close": values[:-1] + [last]}, index=dates)
    frame.attrs["regularMarketTime"] = int(
        pub.calendar_session(market, end)[0].timestamp()
    )
    frame.attrs["regularMarketPrice"] = last
    return frame


def sample(market, stamp=FINAL, last=135.0):
    name, zone, ticker, prefix = pub.MARKET_CALENDARS[market]
    frame = series(market, last=last)
    text = stamp.isoformat()
    rows = [
        dict(session_date=str(d.date()), adjusted_close=p)
        for d, p in frame.Close.items()
    ]
    source = dict(
        provider="Yahoo Finance",
        symbols=[ticker],
        calendar=name,
        timezone=zone,
        as_of=DAY,
        fetched_at=text,
        price_window=pub.build_price_window(ticker, name, zone, text, rows),
    )
    if stamp >= FINAL:
        source.update(market_time=CLOSE.isoformat(), market_price=last)
    params = dict(
        rsi_weight=0.2,
        vs_high_weight=0.3,
        momentum_weight=0.5,
        vs_high_floor=70.0,
        vs_high_range=20.0,
        momentum_range=25.0,
    )
    detail = components(pub._price_window_inputs(market, source), prefix, params)
    drivers = [
        dict(
            name=k,
            value=detail["raw"][k],
            weight=detail["normalized_weights"][k],
            component=detail["mapped"][k],
        )
        for k in ("rsi", "vs_high", "momentum")
    ]
    return dict(
        score=detail["total"],
        source=source,
        observed_date=DAY,
        status="verified",
        available_at=text,
        next_due_at=pub.calendar_session(market, DAY)[1],
        drivers=drivers,
        calibration=dict(sha256="a" * 64, params=params, calibration_date="2026-11-01"),
        trend=[dict(date=DAY, score=detail["total"])],
    )


def entry(row):
    window = row["source"]["price_window"]
    return dict(
        score=row["score"],
        formula="a" * 64,
        symbol=window["ticker"],
        adjusted=True,
        available_at=row["available_at"],
        recorded_at=row["available_at"],
        window=window["sha256"],
    )


@pytest.mark.parametrize("market", ["jp", "kr"])
def test_calendar_date_alone_cannot_prove_a_final_close(monkeypatch, market):
    raw = series(market)
    monkeypatch.setattr(pub, "_fetch_yahoo_history", lambda *a, **kw: raw.copy())
    with pytest.raises(pub.PublicationError, match="confirmation"):
        pub.fetch_live_market(market, now=EARLY)
    raw.attrs["regularMarketTime"] = int((CLOSE - timedelta(minutes=5)).timestamp())
    with pytest.raises(pub.PublicationError, match="provider"):
        pub.fetch_live_market(market, now=FINAL)
    raw.attrs["regularMarketTime"] = int(CLOSE.timestamp())
    raw.attrs["regularMarketPrice"] = 147.0
    with pytest.raises(pub.PublicationError, match="provider"):
        pub.fetch_live_market(market, now=FINAL)
    raw.attrs["regularMarketPrice"] = 135.0
    _, record = pub.fetch_live_market(market, now=FINAL)
    assert datetime.fromisoformat(record["source"]["market_time"]) == CLOSE
    raw.attrs.clear()
    with pytest.raises(pub.PublicationError, match="provider"):
        pub.fetch_live_market(market, now=FINAL)


@pytest.mark.parametrize("market", ["jp", "kr"])
def test_early_receipt_does_not_enrol_or_block_a_real_later_forecast(market):
    first = sample(market, EARLY, 139.0)
    valid = sample(market)
    entries = {}
    study.advance_market(entries, market, first, EARLY, successful=True)
    assert not entries
    old = entry(first)
    entries[DAY] = deepcopy(old)
    study.advance_market(entries, market, valid, FINAL, successful=True)
    assert (
        entries[DAY]["available_at"] == FINAL.isoformat()
        and entries[DAY]["score"] == valid["score"]
    )
    assert entries[DAY]["recorded_at"] == FINAL.isoformat()
    good, rejected = study.forward_views({market: entries})
    assert rejected[market] == {DAY: old} and "superseded" not in good[market][DAY]
    frozen = deepcopy(entries)
    study.advance_market(
        entries, market, valid, FINAL + timedelta(hours=1), successful=True
    )
    assert frozen == entries
    too_late = {DAY: old}
    study.advance_market(
        too_late, market, valid, FINAL + timedelta(days=1), successful=True
    )
    assert too_late == {DAY: old}
    assert not study.forward_views({market: too_late})[0][market]


def test_early_snapshot_does_not_win_over_the_first_final(tmp_path):
    day = tmp_path / "releases/early"
    day.mkdir(parents=True)
    old = sample("jp", EARLY, 139.0)
    (day / "dashboard.json").write_text(
        json.dumps({"version": "early", "markets": {"jp": old}})
    )
    clean = sample("jp")
    snaps = release.snapshot_index(tmp_path, {"jp": clean}, "confirmed")
    assert snaps["jp"][DAY]["score"] == clean["score"]
    assert snaps["jp"][DAY]["available_at"] == clean["available_at"]
    assert release.snapshot_index(tmp_path, {}, "empty")["jp"] == {}


def test_pending_market_never_invokes_source_or_fakes_failure(tmp_path):
    result = refresh._run_market(
        tmp_path, tmp_path, "kr", 10, lambda *a, **kw: pytest.fail("early"), EARLY
    )
    assert result["outcome"] == "pending" and result["status"] == "pending"
    assert not result.get("transient_failure")


def test_pending_input_never_counts_as_timely(tmp_path):
    target = tmp_path / "health.json"
    early = sample("kr", EARLY)
    confirmed = sample("kr")
    attempts = {"kr": dict(status="verified")}
    first = refresh.update_health(target, {"kr": early}, attempts, EARLY)["markets"][
        "kr"
    ]
    assert DAY in first["recent"]["pending_dates"]
    end = refresh.update_health(target, {"kr": confirmed}, attempts, FINAL)["markets"][
        "kr"
    ]
    assert DAY not in end["recent"]["pending_dates"]
    assert datetime.fromisoformat(end["receipts"][DAY]["available_at"]) == FINAL


def test_excluded_value_cannot_leak_through_download_or_sparkline():
    latest = {
        "jp": dict(trend=[dict(date=DAY, score=45), dict(date="2026-12-29", score=55)])
    }
    data = b"date,us_score,tw_score,jp_score,kr_score,eu_score\n2026-12-28,33,22,45,50,60\n"
    sanitized = release.exclude_provisional(data, latest, {"jp": {DAY}})
    (row,) = csv.DictReader(io.StringIO(sanitized.decode()))
    assert row["jp_score"] == "" and row["kr_score"] == "50" and row["us_score"] == "33"
    assert latest["jp"]["trend"] == [dict(date="2026-12-29", score=55)]


def test_only_an_early_quote_can_be_superseded_and_only_the_last_price(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(pub, "_utc_now", lambda: FINAL + timedelta(hours=2))
    old = sample("jp", EARLY, last=139.0)
    clean = sample("jp")
    header = ",".join(pub.SCORES_HEADER) + "\n"

    def save(record, version):
        data = pub.merge_scores_csv(header, {"jp": record})
        current = pub.read_pointer(tmp_path) or {}
        return pub.publish_release(
            tmp_path,
            {"jp": record},
            data,
            version=version,
            base_version=current.get("version"),
        )

    with pytest.raises(pub.PublicationError, match="confirmation"):
        save(old, "bad")
    original = tmp_path / "releases/old/dashboard.json"
    original.parent.mkdir(parents=True)
    archive = json.dumps({"version": "old", "markets": {"jp": old}})
    original.write_text(archive)
    (tmp_path / "current.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "version": "old",
                "dashboard": "releases/old/dashboard.json",
            }
        )
    )
    assert pub.calendar_carry_record("jp", old, now=FINAL) is None
    altered = deepcopy(old)
    altered["source"]["price_window"]["rows"][5]["adjusted_close"] += 1
    assert not pub._confirms_provisional("jp", altered, clean)
    different_model = deepcopy(clean)
    different_model["calibration"]["sha256"] = "b" * 64
    with pytest.raises(pub.PublicationError, match="immutable"):
        save(different_model, "changed")
    save(clean, "clean")
    assert pub.read_dashboard(tmp_path)["markets"]["jp"] == clean
    assert original.read_text() == archive
    assert pub.calendar_carry_record("jp", clean, now=FINAL) == clean
    with pytest.raises(pub.PublicationError, match="immutable"):
        save(sample("jp", FINAL + timedelta(minutes=3), last=135.1), "revision")


def test_excluded_data_must_stay_out_of_csv_and_counts():
    old = entry(sample("kr", EARLY, 139.0))
    record = {"trend": []}
    table = {
        ("kr", DAY): dict(
            score_status="recomputed",
            score="",
            original_published_close_score="",
            available_at="",
            recomputed_close_score="55",
        )
    }
    gate.check_exclusions("kr", {DAY: old}, {}, record, {}, table)
    with pytest.raises(ValueError, match="leaked"):
        gate.check_exclusions(
            "kr", {DAY: old}, {}, record, {DAY: {"kr_score": "55"}}, table
        )
    with pytest.raises(ValueError, match="excluded forecast"):
        gate.check_exclusions(
            "kr", {DAY: dict(old, return_pct=0)}, {}, record, {}, table
        )
    with pytest.raises(ValueError, match="cannot supersede"):
        study.forward_views({"us": {DAY: dict(old, superseded=old)}})


def test_earlier_withdrawn_forecast_is_never_settled():
    valid = sample("jp")
    signal = "2026-11-16"
    early = dict(
        entry(valid),
        available_at=signal + "T06:31:00Z",
        recorded_at=signal + "T06:32:00Z",
    )
    entries = {signal: deepcopy(early)}
    study.advance_market(entries, "jp", valid, FINAL, successful=True)
    assert entries[signal] == early and "return_pct" not in entries[signal]


def test_confirmation_boundaries_follow_the_exchange_calendar():
    assert not pub.waiting_for_index("jp", CLOSE - timedelta(seconds=1))
    assert pub.waiting_for_index("jp", CLOSE)
    assert pub.waiting_for_index("kr", CLOSE + timedelta(minutes=24, seconds=59))
    assert not pub.waiting_for_index("kr", CLOSE + timedelta(minutes=25))
    assert not pub.waiting_for_index("kr", EARLY - timedelta(days=3))  # Christmas
    assert pub.waiting_for_index("jp", EARLY - timedelta(days=3))
    assert not pub.waiting_for_index("tw", EARLY)
