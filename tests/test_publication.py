from __future__ import annotations

import json
import copy
import os
import subprocess
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
import pandas_market_calendars as mcal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from src import publication
from src import daily_update
from src.score_components import components


CSV = "date,us_score,tw_score,jp_score,kr_score,eu_score\n2026-11-30,50,,,,\n"


def market_record(score=50.0, *, status="verified", observed="2026-11-30"):
    close, due = publication.calendar_session("us", observed)
    available = (close + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=date.fromisoformat(observed) - timedelta(days=90), end_date=observed
    )
    rows = [
        {"session_date": stamp.date().isoformat(), "adjusted_close": 100.0 + i / 10}
        for i, stamp in enumerate(schedule.index)
    ]
    price_window = publication.build_price_window(
        "SPY", "NYSE", "America/New_York", available, rows
    )
    params = {
        "rsi_weight": 0.0,
        "vs_high_weight": 1.0,
        "momentum_weight": 0.0,
        "vs_high_floor": 100.0 - float(score) * 0.2,
        "vs_high_range": 20.0,
        "momentum_range": 20.0,
    }
    source = {
        "provider": "Yahoo Finance",  # offline fixture for the configured provider contract
        "symbols": ["SPY"],
        "calendar": "NYSE",
        "timezone": "America/New_York",
        "as_of": observed,
        "fetched_at": available,
        "price_window": price_window,
    }
    if observed >= "2026-12-28":
        source.update(market_time=close.isoformat(), market_price=rows[-1]["adjusted_close"])
    inputs = publication._price_window_inputs("us", source)
    detail = components(inputs, "SPY", params)
    record = {
        "score": detail["total"],
        "status": status,
        "observed_date": observed,
        "available_at": available,
        "next_due_at": due,
        "source": source,
        "drivers": [
            {"name": name, "value": detail["raw"][name],
             "weight": detail["normalized_weights"][name],
             "component": detail["mapped"][name]}
            for name in ("rsi", "vs_high", "momentum")
        ],
        "calibration": {
            "sha256": "a" * 64,
            "calibration_date": "2026-11-01",
            "params": params,
        },
        "trend": [{"date": observed, "score": score}],
    }
    return record


def test_atomic_pointer_and_same_date_idempotence(tmp_path):
    first = publication.publish_release(
        tmp_path, {"us": market_record()}, CSV,
        base_version=None, published_at="2026-12-01T01:00:00Z",
    )
    again = publication.publish_release(
        tmp_path, {"us": market_record()}, CSV,
        base_version=first["version"], published_at="2026-12-01T02:00:00Z",
    )
    assert again == first
    assert json.loads((tmp_path / "current.json").read_text())["version"] == first["version"]
    assert (tmp_path / first["dashboard"]).is_file()
    assert (tmp_path / first["scores"]).is_file()


def test_interrupted_pointer_recovers_complete_bundle_without_rewriting_it(tmp_path, monkeypatch):
    original = publication._atomic_json
    def interrupt(path, payload):
        if path.name == "current.json":
            raise OSError("interrupted pointer write")
        return original(path, payload)

    args = (tmp_path, {"us": market_record()}, CSV)
    with monkeypatch.context() as patch:
        patch.setattr(publication, "_atomic_json", interrupt)
        with pytest.raises(OSError, match="interrupted pointer write"):
            publication.publish_release(*args, base_version=None, published_at="2026-12-01T01:00:00Z")
    assert not (tmp_path / "current.json").exists()
    bundle, = (tmp_path / "releases").iterdir()
    dashboard_bytes = (bundle / "dashboard.json").read_bytes()
    recovered = publication.publish_release(*args, base_version=None, published_at="2026-12-01T02:00:00Z")
    assert json.loads((tmp_path / "current.json").read_bytes()) == recovered
    assert recovered["published_at"] == json.loads(dashboard_bytes)["published_at"]
    assert (tmp_path / recovered["dashboard"]).read_bytes() == dashboard_bytes
    assert (tmp_path / recovered["scores"]).read_bytes() == CSV.encode()


def test_stale_concurrent_writer_cannot_replace_pointer(tmp_path):
    seed_csv = "date,us_score,tw_score,jp_score,kr_score,eu_score\n2026-11-27,50,,,,\n"
    seed = publication.publish_release(
        tmp_path, {"us": market_record(observed="2026-11-27")}, seed_csv, base_version=None,
        published_at="2026-12-01T01:00:00Z",
    )

    def publish(score):
        csv_text = seed_csv + f"2026-11-30,{score},,,,\n"
        return publication.publish_release(
            tmp_path, {"us": market_record(score, observed="2026-11-30")}, csv_text,
            base_version=seed["version"], published_at="2026-12-01T02:00:00Z",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda score: _capture(lambda: publish(score)), (51.0, 52.0)))
    assert sum(isinstance(result, dict) for result in outcomes) == 1
    assert sum(isinstance(result, publication.ConcurrentPublicationError) for result in outcomes) == 1
    current = publication.read_pointer(tmp_path)
    assert current["version"] in {r["version"] for r in outcomes if isinstance(r, dict)}


def _capture(fn):
    try:
        return fn()
    except Exception as exc:  # test records the expected loser
        return exc


def _mock_yahoo_history(monkeypatch, history):
    def get_history(ticker, **kwargs):
        return history(ticker.ticker, **kwargs)

    monkeypatch.setattr("yfinance.Ticker.history", get_history)


@pytest.mark.parametrize(
    "result,error_text",
    [
        (TimeoutError("timed out"), "timed out"),
        (RuntimeError("HTTP 429 Too Many Requests"), "429"),
        (pd.DataFrame(), "empty or truncated"),
        (pd.DataFrame({"Close": range(20)}, index=pd.date_range("2026-01-01", periods=20)), "truncated history"),
    ],
)
def test_live_source_timeout_rate_limit_empty_and_truncated(monkeypatch, result, error_text):
    def fake_history(*args, **kwargs):
        if isinstance(result, Exception):
            raise result
        return result

    _mock_yahoo_history(monkeypatch, fake_history)
    with pytest.raises(Exception, match=error_text):
        publication.fetch_live_market(
            "us", now=datetime(2026, 12, 1, 23, tzinfo=timezone.utc), timeout=0.01
        )


@pytest.mark.parametrize("failure_kind", ["rate_limit", "timeout", "dns", "http", "no_status"])
def test_yahoo_history_preserves_transport_evidence_and_restores_config(monkeypatch, failure_kind, request):
    import yfinance as yf
    from curl_cffi.requests import Response
    from curl_cffi.requests.exceptions import DNSError, HTTPError as CurlHTTPError, Timeout
    from requests.exceptions import HTTPError
    from yfinance import base
    from yfinance.exceptions import YFRateLimitError

    response = Response()
    response.status_code = 502
    response.reason = "Bad Gateway"
    error = {
        "rate_limit": YFRateLimitError(),
        "timeout": Timeout("operation timed out"),
        "dns": DNSError("could not resolve host"),
        "http": CurlHTTPError("HTTP Error 502: Bad Gateway", response=response),
        "no_status": CurlHTTPError("HTTP Error 502: Bad Gateway"),
    }[failure_kind]
    debug = yf.config.debug
    # NestedConfig resolves this field dynamically. Restore through its setter,
    # since deleting a regular attribute during pytest teardown is invalid here.
    previous = debug.hide_exceptions
    request.addfinalizer(lambda: setattr(debug, "hide_exceptions", previous))
    debug.hide_exceptions = True
    monkeypatch.setattr(base.cache.get_tz_cache(), "lookup", lambda ticker: None)

    def fail_tz_fetch(*args, **kwargs):
        assert yf.config.debug.hide_exceptions is False
        raise error

    monkeypatch.setattr(base.YfData, "cache_get", fail_tz_fetch)
    expected = {"http": HTTPError, "no_status": publication.PublicationError}.get(failure_kind, type(error))
    with pytest.raises(expected) as caught:
        publication.fetch_live_market("us", now=datetime(2026, 12, 1, 23, tzinfo=timezone.utc))
    assert yf.config.debug.hide_exceptions is True
    if failure_kind == "http":
        assert str(caught.value) == "502 Server Error: Yahoo Finance"
        assert caught.value.response is response
    elif failure_kind == "no_status":
        assert "no usable status" in str(caught.value)
        assert caught.value.__cause__ is error
    else:
        assert caught.value is error


def test_nyse_dst_close_and_next_due_are_timezone_correct():
    close, due = publication.calendar_session("us", "2026-03-09")
    assert close.isoformat() == "2026-03-09T20:00:00+00:00"  # EDT after spring transition
    assert due == "2026-03-10T22:00:00Z"  # next close 20:00Z + 2h allowance


def test_confirmed_holiday_closure_is_distinct_from_failure():
    previous = market_record(observed="2026-12-24")
    previous["next_due_at"] = "2026-12-25T00:00:00Z"
    closed = publication.closure_record(
        "us", previous, now=datetime(2026, 12, 25, 18, tzinfo=timezone.utc)
    )
    assert closed["status"] == "closed"
    assert closed["closed_date"] == "2026-12-25"
    assert closed["observed_date"] == "2026-12-24"
    assert closed["next_due_at"].startswith("2026-12-28T23:00:00")


def install_twse_month_fixture(monkeypatch, prices):
    from src import twse_prices

    def fake_month(month, timeout):
        rows = [[f"{d.year-1911}/{d.month:02}/{d.day:02}", "0", "0", "0", f"{p:,.2f}"]
                for d,p in prices.items() if d.replace(day=1)==month]
        response = {"stat": "OK", "title": f"{month.year-1911}年{month.month:02d}月 發行量加權股價指數歷史資料",
                    "date": month.strftime("%Y%m01"), "fields": twse_prices.FIELDS, "data": rows}
        raw = json.dumps(response).encode()
        return twse_prices.parse_month(raw, month), raw

    monkeypatch.setattr(twse_prices, "fetch_month", fake_month)


@pytest.fixture
def twse_reports(monkeypatch):
    """All three routes are simulated, including stale successful HTTP responses."""
    import requests
    from src import twse_prices

    last = date(2026, 12, 28)
    at = datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    days = publication.get_calendar("XTAI").valid_days(publication.window_start("tw", last), last)
    prices = {d.date(): float(31000 + 3*i + (i % 7)*15) for i, d in enumerate(days)}
    chart = "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST"
    summary = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
    rules, calls = {}, []

    def request(url, *, params, timeout, **kwargs):
        assert timeout == 15 and kwargs["allow_redirects"] is False
        assert url in (twse_prices.URL, chart, summary)
        assert params["response"] == "json"
        m = datetime.strptime(params["date"], "%Y%m%d").date()
        calls.append((url, m))
        route = {twse_prices.URL: "primary", chart: "chart", summary: "summary"}[url]
        scenario = rules.get(route)
        if m.month == 12 and scenario == "timeout":
            raise requests.ReadTimeout("exchange read timeout")
        if m.month == 12 and scenario == "proxy":
            raise requests.exceptions.ProxyError("unexpected proxy")
        if m.month == 12 and scenario == "tls":
            raise requests.exceptions.SSLError("invalid certificate")
        fields = (["日期", "成交股數", "成交金額", "成交筆數", "發行量加權股價指數", "漲跌點數"]
                  if url == summary else twse_prices.FIELDS.copy())
        suffix = "市場成交資訊" if url == summary else " 發行量加權股價指數歷史資料"
        rows = [[f"{d.year-1911}/{d.month:02}/{d.day:02}", "1", "2", "3", f"{v:,.2f}"]
                + (["0"] if url == summary else [])
                for d, v in prices.items() if d.replace(day=1) == m]
        if m.month == 12:
            if scenario == "stale":
                rows.pop()
            if scenario == "gap":
                rows.pop(2)
            if scenario == "duplicate":
                rows.append(rows[-1])
            if scenario == "schema":
                fields[4] = "開盤指數"
            if scenario == "corrupt":
                rows[-1][4] = "31,00.75"
            if scenario == "nonfinite":
                rows[-1][4] = "NaN"
            if scenario == "wrong":
                rows[2][4] = "52.00"
        if m.month == 10 and scenario == "prior_gap":
            rows.pop()
        if m.month == 10 and scenario == "old_conflict":
            rows[1][4] = "51.00"
        response = requests.Response()
        response.status_code = int(scenario) if m.month == 12 and scenario in ("301", "403", "429", "503") else 200
        response.url = url + ("/moved" if scenario == "redirect" else "")
        response._content = json.dumps({"stat": "OK", "title": f"{m.year-1911}年{m.month:02}月{suffix}",
                                        "date": params["date"], "fields": fields, "data": rows}).encode()
        return response

    monkeypatch.setattr(requests, "get", request)
    return at, prices, rules, calls, chart, summary


@pytest.mark.parametrize("outage", ["timeout", "429", "503", "stale"])
def test_twse_backup_matches_all_dates_and_preserves_the_first_receipt(twse_reports, outage):
    at, prices, rules, calls, chart, summary = twse_reports
    primary_inputs, primary = publication.fetch_twse_market(now=at, timeout=15)
    assert not any(url in (chart, summary) for url, _ in calls)
    rules["primary"] = outage
    inputs, backup = publication.fetch_twse_market(now=at + timedelta(minutes=3), timeout=15, confirm_backup=True)
    assert inputs == primary_inputs
    src = backup["source"]
    assert src["url"] == chart and src["price_window"]["auto_adjust"] is False
    assert [r["adjusted_close"] for r in src["price_window"]["rows"]] == list(prices.values())
    months = sorted({d.replace(day=1) for d in prices})
    for report in (summary, chart):
        assert [m for url, m in calls if url == report] == months
    for rec in src["provider_receipts"]:
        assert rec["confirmation"]["url"] == summary
        assert rec["sha256"] != rec["confirmation"]["sha256"]
        assert rec["reason"] == ("latest_missing" if outage == "stale" else "transport")
    assert backup["available_at"] > primary["available_at"]
    first, second = ({**r, "status": "verified", "score": 15} for r in (primary, backup))
    assert daily_update._same_candidate_observation(first, second)
    assert daily_update._same_candidate_observation(second, first)
    changed = copy.deepcopy(second)
    changed["source"]["price_window"]["rows"][1]["adjusted_close"] += 1
    assert not daily_update._same_candidate_observation(first, changed)
    changed = copy.deepcopy(second)
    changed["source"]["url"] = "https://other.example/wrong"
    assert not daily_update._same_candidate_observation(first, changed)
    with pytest.raises(publication.PublicationError):
        publication._price_window_inputs("tw", changed["source"])


@pytest.mark.parametrize("route,scenario", [
    ("summary", "wrong"), ("summary", "schema"), ("summary", "duplicate"),
    ("summary", "stale"), ("chart", "gap"), ("chart", "nonfinite"),
    ("chart", "corrupt"), ("chart", "redirect"), ("chart", "timeout"),
])
def test_twse_backup_requires_two_trustworthy_reports(twse_reports, route, scenario):
    import requests
    at, _, rules, *_ = twse_reports
    rules.update(primary="timeout")
    rules[route] = scenario
    with pytest.raises((publication.PublicationError, ValueError, requests.RequestException)):
        publication.fetch_twse_market(now=at, timeout=15, confirm_backup=True)


@pytest.mark.parametrize("failure", [
    "gap", "prior_gap", "schema", "duplicate", "tls", "proxy", "301", "403", "corrupt", "nonfinite",
])
def test_twse_backup_does_not_hide_malformed_primary_data(twse_reports, failure):
    import requests
    at, _, rules, calls, chart, summary = twse_reports
    rules["primary"] = failure
    with pytest.raises((publication.PublicationError, ValueError, requests.RequestException)):
        publication.fetch_twse_market(now=at, timeout=15, confirm_backup=True)
    assert not any(url in (chart, summary) for url, _ in calls)


def test_twse_backup_refuses_conflict_with_previous_primary_month(twse_reports):
    at, _, rules, *_ = twse_reports
    rules.update(primary="timeout", chart="old_conflict", summary="old_conflict")
    with pytest.raises(publication.PublicationError, match="disagree"):
        publication.fetch_twse_market(now=at, timeout=15, confirm_backup=True)


@pytest.mark.parametrize("damage", ["removed", "date", "digest", "route", "clock", "reason"])
def test_twse_backup_validates_confirmation_provenance(twse_reports, damage):
    at, _, rules, *_ = twse_reports
    rules["primary"] = "timeout"
    _, receipt = publication.fetch_twse_market(now=at, timeout=15, confirm_backup=True)
    src = receipt["source"]
    rec = src["provider_receipts"][-1]
    if damage == "removed":
        rec.pop("confirmation")
    elif damage == "date":
        rec["month"] = "2024-12-01"
    elif damage == "digest":
        rec["confirmation"]["sha256"] = rec["sha256"]
    elif damage == "route":
        rec["confirmation"]["url"] = src["url"]
    elif damage == "reason":
        rec["reason"] = "unverified"
    else:
        rec["confirmation"]["received_at"] = "2026-12-29T17:00:00Z"
    with pytest.raises(publication.PublicationError, match="TWSE"):
        publication._price_window_inputs("tw", src)


@pytest.mark.parametrize("enable", [True, False])
def test_twse_backup_only_when_explicit_and_preserve_real_receipt(tmp_path, monkeypatch, twse_reports, enable):
    from types import SimpleNamespace
    import publication as live

    at, _, rules, calls, chart, summary = twse_reports
    monkeypatch.setattr(live, "_utc_now", lambda: at)
    data_dir = tmp_path / "data"
    us_seed = market_record(observed="2026-11-27")
    seed = live.publish_release(data_dir, {"us": us_seed}, CSV.replace("2026-11-30", "2026-11-27"),
                                published_at="2026-11-28T00:00:00Z")
    params = tmp_path / "params.json"
    params.write_text(json.dumps({"tw": us_seed["calibration"]["params"]}))
    args = SimpleNamespace(us=False, tw=True, jp=False, kr=False, eu=False, input=None, twse=True,
                           twse_confirm_backup=enable, data_dir=data_dir, timeout=15, calibration=params)
    rules["primary"] = "timeout"
    if not enable:
        with pytest.raises(live.PublicationError, match="source validation failed for: tw"):
            daily_update._run_transactional_update(args)
        assert not any(url in (chart, summary) for url, _ in calls)
        assert live.read_pointer(data_dir)["version"] == seed["version"]
        return
    daily_update._run_transactional_update(args)
    status = json.loads((data_dir / "update_status.json").read_bytes())
    assert status["market_results"]["tw"]["confirmed_backup"] == "transport"
    saved = live.read_dashboard(data_dir)["markets"]["tw"]
    assert saved["source"]["url"] == chart
    assert status["market_results"]["tw"]["backup_receipts"] == saved["source"]["provider_receipts"]
    for key in ("url", "provider_receipts", "both"):
        stripped = copy.deepcopy(saved)
        if key in ("provider_receipts", "both"):
            stripped["source"].pop("provider_receipts")
        if key in ("url", "both"):
            stripped["source"].pop("url")
        with pytest.raises(live.PublicationError, match="TWSE provenance"):
            live._validate_market("tw", stripped, allow_unverified=False, unchanged_unverified=False)
        with pytest.raises(live.PublicationError, match="TWSE provenance"):
            live._validate_market("tw", dict(stripped, status="closed", closed_date="2026-12-29"),
                                  allow_unverified=False)
    rules.clear()
    at += timedelta(minutes=12)
    daily_update._run_transactional_update(args)
    assert live.read_dashboard(data_dir)["markets"]["tw"] == saved
    status = json.loads((data_dir / "update_status.json").read_bytes())
    assert status["market_results"]["tw"]["unchanged"] and "confirmed_backup" not in status["market_results"]["tw"]
    rules.update(primary="timeout", summary="wrong")
    prior = live.read_pointer(data_dir)
    with pytest.raises(live.PublicationError, match="source validation failed for: tw"):
        daily_update._run_transactional_update(args)
    assert live.read_pointer(data_dir) == prior


def test_official_twse_window_skips_confirmed_closure_and_refuses_missing_session(monkeypatch):
    from src.market_sessions import get_calendar

    last = date(2026, 12, 2)
    needed = get_calendar("XTAI").valid_days(publication.window_start("tw", last), last)
    prices = {d.date(): float(10000 + 3 * i + 16 * (i % 3)) for i, d in enumerate(needed)}
    install_twse_month_fixture(monkeypatch, prices)
    at = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    values, receipt = publication.fetch_twse_market(now=at)
    source = receipt["source"]
    assert source["provider"] == "Taiwan Stock Exchange"
    assert source["symbols"] == ["TAIEX"]
    assert receipt["observed_date"] == last.isoformat()
    assert "2026-10-23" not in [r["session_date"] for r in source["price_window"]["rows"]]
    assert publication._price_window_inputs("tw", source) == values
    for latest_receipt in source["provider_receipts"]:
        assert len(latest_receipt["sha256"]) == 64
    prices.pop(last)
    with pytest.raises(publication.PublicationError, match="coverage differ: 2026-12-02"):
        publication.fetch_twse_market(now=at)


@pytest.mark.parametrize(("last_open", "reopened"), [
    ("2027-02-01", "2027-02-11"),
    ("2027-04-02", "2027-04-07"),
    ("2027-12-23", "2027-12-27"),
])
def test_twse_2027_official_closures_preserve_contiguous_windows(monkeypatch, last_open, reopened):
    from src.market_sessions import get_calendar

    # From the exchange's published holiday tables, independent of the runtime XTAI schedule.
    closed = {
        "2026-12-25", "2027-01-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05",
        "2027-02-08", "2027-02-09", "2027-02-10", "2027-03-01", "2027-04-05", "2027-04-06",
        "2027-04-30", "2027-06-09", "2027-09-15", "2027-09-28", "2027-10-11", "2027-10-25",
        "2027-12-24", "2027-12-31",
    }
    last = date.fromisoformat(reopened)
    start = publication.window_start("tw", last)
    prices = {
        day.date(): float(10000 + 3 * i + 16 * (i % 3))
        for i, day in enumerate(pd.date_range(start, last, freq="B"))
        if day.date().isoformat() not in closed
    }
    install_twse_month_fixture(monkeypatch, prices)
    at = datetime.fromisoformat(reopened + "T12:00:00+00:00")
    values, receipt = publication.fetch_twse_market(now=at)
    assert receipt["observed_date"] == reopened
    assert publication.calendar_session("tw", last_open)[1] == reopened + "T07:30:00Z"
    assert [row["session_date"] for row in receipt["source"]["price_window"]["rows"]] == [
        day.isoformat() for day in prices
    ]
    assert publication._price_window_inputs("tw", receipt["source"]) == values
    assert [day.date() for day in get_calendar("XTAI", history_recovery=True).valid_days(start, last)] == list(prices)
    assert get_calendar("XTAI", legacy=True).valid_days(start, last).equals(
        mcal.get_calendar("XTAI").valid_days(start, last)
    )


def test_partial_failure_is_visible_and_last_good_pointer_survives(tmp_path):
    pointer = publication.publish_release(
        tmp_path, {"us": market_record()}, CSV, base_version=None,
        published_at="2026-12-01T01:00:00Z",
    )
    attempt = publication.new_attempt(tmp_path, ["us", "tw"])
    attempt.update(
        status="failed",
        finished_at="2026-12-01T02:00:00Z",
        error="source validation failed for: tw",
        market_results={
            "us": {"status": "verified", "observed_date": "2026-12-01"},
            "tw": {"status": "failed", "error": "HTTP 429"},
        },
    )
    publication.write_attempt_status(tmp_path, attempt)
    visible = json.loads((tmp_path / "update_status.json").read_text())
    assert visible["market_results"]["us"]["status"] == "verified"
    assert visible["market_results"]["tw"]["status"] == "failed"
    assert publication.read_pointer(tmp_path) == pointer


def test_closure_requires_unchanged_prior_verified_score(tmp_path):
    previous = market_record(observed="2026-11-27")
    scores = CSV.replace("2026-11-30", "2026-11-27")
    first = publication.publish_release(tmp_path, {"us": previous}, scores)
    closed = publication.closure_record("us", previous, now=datetime(2026, 11, 28, 22, tzinfo=timezone.utc))
    assert closed["available_at"] == previous["available_at"]
    with pytest.raises(publication.PublicationError, match="carry the last verified"):
        publication.publish_release(tmp_path, {"us": {**closed, "score": 80.0}}, scores,
                                    base_version=first["version"])
    accepted = publication.publish_release(tmp_path, {"us": closed}, scores, base_version=first["version"])
    assert publication.read_dashboard(tmp_path, accepted)["markets"]["us"] == closed


def test_failure_opening_prior_dashboard_finishes_attempt(tmp_path, monkeypatch):
    import publication as live
    from types import SimpleNamespace

    first = live.publish_release(tmp_path, {"us": market_record()}, CSV)
    def read_error(*args):
        raise OSError("prior snapshot temporarily unavailable")
    monkeypatch.setattr(live, "read_dashboard", read_error)
    args = SimpleNamespace(us=True, tw=False, jp=False, kr=False, eu=False, data_dir=tmp_path)
    with pytest.raises(OSError, match="temporarily unavailable"):
        daily_update._run_transactional_update(args)
    assert live.read_pointer(tmp_path) == first
    assert json.loads((tmp_path / "update_status.json").read_bytes())["status"] == "failed"


def test_unverified_archive_allows_first_verified_close_on_same_date(tmp_path):
    archived = market_record(status="unverified")
    first = publication.publish_release(tmp_path, {"us": archived}, CSV, allow_unverified=True)
    second = publication.publish_release(tmp_path, {"us": market_record()}, CSV, base_version=first["version"])
    assert first["version"] != second["version"]
    assert publication.read_dashboard(tmp_path, first)["markets"]["us"]["status"] == "unverified"


def test_live_update_reopens_after_weekend_without_fabricating_new_close(tmp_path, monkeypatch):
    # The CLI imports the normal entrypoint's top-level publication module.
    import publication as live
    from types import SimpleNamespace

    friday = market_record(observed="2026-11-27")
    seed = live.publish_release(tmp_path, {"us": friday}, CSV.replace("2026-11-30", "2026-11-27"))
    calibration_path = tmp_path / "params.json"
    calibration_path.write_text(json.dumps({"us": friday["calibration"]["params"]}))
    args = SimpleNamespace(us=True, tw=False, jp=False, kr=False, eu=False, input=None,
                           data_dir=tmp_path, timeout=1, calibration=calibration_path)
    fetched = []
    monday = market_record()

    def provider(market, **kwargs):
        fetched.append(market)
        receipt = {key: monday[key] for key in ("source", "observed_date", "available_at", "next_due_at")}
        return live._price_window_inputs("us", receipt["source"]), receipt

    monkeypatch.setattr(live, "fetch_live_market", provider)
    for stamp, state in (("2026-11-28T18:00:00+00:00", "closed"),
                         ("2026-11-30T15:00:00+00:00", "verified")):
        monkeypatch.setattr(live, "_utc_now", lambda: datetime.fromisoformat(stamp))
        daily_update._run_transactional_update(args)
        saved = live.read_dashboard(tmp_path)["markets"]["us"]
        assert saved["status"] == state
        assert saved["observed_date"] == "2026-11-27"
        assert saved["available_at"] == friday["available_at"]
        assert fetched == []
    assert live.read_pointer(tmp_path)["version"] == seed["version"]
    monkeypatch.setattr(live, "_utc_now", lambda: datetime.fromisoformat("2026-11-30T22:30:00+00:00"))
    daily_update._run_transactional_update(args)
    assert fetched == ["us"]
    assert live.read_dashboard(tmp_path)["markets"]["us"]["observed_date"] == "2026-11-30"


def test_scores_contract_rejects_duplicate_and_out_of_range_rows():
    duplicate = CSV + "2026-11-30,101,,,,\n"
    with pytest.raises(publication.PublicationError):
        publication.validate_scores_csv(duplicate)


@pytest.mark.parametrize("prior_status, prior_day", [
    ("unverified", "2026-11-27"),
    ("verified", "2026-11-25"),
])
def test_weekend_can_recover_last_completed_session(tmp_path, monkeypatch, prior_status, prior_day):
    import publication as live
    from types import SimpleNamespace

    now = datetime(2026, 11, 28, 18, tzinfo=timezone.utc)
    previous = market_record(status=prior_status, observed=prior_day)
    seed = live.publish_release(tmp_path, {"us": previous}, CSV.replace("2026-11-30", prior_day),
                                allow_unverified=prior_status == "unverified")
    last_close = market_record(observed="2026-11-27")
    prices = last_close["source"]["price_window"]["rows"]
    frame = pd.DataFrame({"Close": [r["adjusted_close"] for r in prices]},
                         index=pd.to_datetime([r["session_date"] for r in prices]))
    downloaded = []

    def provider(*args, **kwargs):
        downloaded.append(args[0])
        return frame if len(downloaded) > 1 else frame.iloc[:-1]

    _mock_yahoo_history(monkeypatch, provider)
    monkeypatch.setattr(live, "_utc_now", lambda: now)
    calibration_path = tmp_path / "params.json"
    calibration_path.write_text(json.dumps({"us": last_close["calibration"]["params"]}))
    args = SimpleNamespace(us=True, tw=False, jp=False, kr=False, eu=False, input=None,
                           data_dir=tmp_path, timeout=1, calibration=calibration_path)

    with pytest.raises(live.PublicationError, match="source validation failed for: us"):
        daily_update._run_transactional_update(args)
    assert live.read_pointer(tmp_path) == seed
    failure = json.loads((tmp_path / "update_status.json").read_bytes())
    assert "2026-11-27" in failure["market_results"]["us"]["error"]

    daily_update._run_transactional_update(args)
    saved = live.read_dashboard(tmp_path)["markets"]["us"]
    assert downloaded == ["SPY", "SPY"]
    assert saved["status"] == "verified"
    assert saved["observed_date"] == "2026-11-27"
    assert saved["available_at"] == "2026-11-28T18:00:00Z"

    daily_update._run_transactional_update(args)
    closed = live.read_dashboard(tmp_path)["markets"]["us"]
    assert downloaded == ["SPY", "SPY"]
    assert closed["status"] == "closed"
    assert closed["closed_date"] == "2026-11-28"
    assert closed["observed_date"] == saved["observed_date"]
    assert closed["available_at"] == saved["available_at"]
    pointer = live.read_pointer(tmp_path)
    assert "2026-11-28," not in (tmp_path / pointer["scores"]).read_text()


def test_live_us_cli_path_uses_archived_calibration_and_preserves_unverified(tmp_path, monkeypatch):
    data_dir = tmp_path / "docs" / "data"
    us_seed = market_record(45.0, observed="2026-11-27")
    us_seed["backtest"] = {"baseline": "frozen", "folds": ["2025", "2026"]}
    us_seed["analytics"] = {"analogues": [{"date": "2020-01-01"}], "query_score": 45.0}
    us_seed["old_headline"] = "stale prior headline"
    tw_seed = market_record(31.0, status="unverified", observed="2026-11-27")
    tw_seed["source"].update(symbols=["^TWII"], calendar="XTAI", timezone="Asia/Taipei")
    seed_csv = "date,us_score,tw_score,jp_score,kr_score,eu_score\n2026-11-27,45,,,,\n"
    publication.publish_release(
        data_dir, {"us": us_seed, "tw": tw_seed}, seed_csv,
        base_version=None, allow_unverified=True,
        published_at="2026-11-28T00:00:00Z",
    )

    params = {
        "us": {
            "rsi_weight": 0.2, "vs_high_weight": 0.6, "momentum_weight": 0.2,
            "vs_high_floor": 85.0, "vs_high_range": 15.0, "momentum_range": 30.0,
            "calibration_date": "2026-03-25",
        }
    }
    calibration = tmp_path / "calibration.json"
    calibration.write_text(json.dumps(params), encoding="utf-8")

    import publication as live
    now = datetime(2026, 12, 1, 23, tzinfo=timezone.utc)
    monkeypatch.setattr(publication, "_utc_now", lambda: now)
    monkeypatch.setattr(live, "_utc_now", lambda: now)
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=(now - timedelta(days=90)).date(), end_date=now.date()
    )
    completed = schedule[schedule["market_close"] <= pd.Timestamp(now)]
    values = [100.0 + (i % 17) for i in range(len(completed))]
    raw = pd.DataFrame({"Close": values}, index=completed.index)

    def fake_history(*args, **kwargs):
        return raw.copy()

    _mock_yahoo_history(monkeypatch, fake_history)
    args = type("Args", (), {
        "us": True, "tw": False, "jp": False, "kr": False, "eu": False,
        "input": None, "data_dir": str(data_dir), "timeout": 0.01,
        "calibration": str(calibration),
    })()
    daily_update._run_transactional_update(args)

    first_pointer = publication.read_pointer(data_dir)
    dashboard = publication.read_dashboard(data_dir)
    first_receipt = dashboard["markets"]["us"]["available_at"]
    receipt_data, _ = publication.fetch_live_market("us", now=now, timeout=0.01)
    expected = components(receipt_data, "SPY", params["us"])["total"]
    assert dashboard["markets"]["us"]["score"] == expected
    assert dashboard["markets"]["us"]["calibration"]["params"]["vs_high_weight"] == 0.6
    assert dashboard["markets"]["us"]["backtest"] == us_seed["backtest"]
    window = dashboard["markets"]["us"]["source"]["price_window"]
    assert window["ticker"] == "SPY"
    assert window["auto_adjust"] is True
    assert len(window["rows"]) >= 60
    matched = dashboard["markets"]["us"].get("analytics")
    audited = json.loads((Path(daily_update.__file__).resolve().parents[1] / "reports/evidence/hosted/analogue_study.json").read_bytes())
    if now >= datetime.fromisoformat(audited["archive_as_of"]):
        assert matched["query_score"] == expected
        assert matched["study_kind"] == "hosted_and_official_closes_v1"
        assert matched["n"] == len(matched["analogues"])
    else:
        assert matched is None
    assert "old_headline" not in dashboard["markets"]["us"]
    assert dashboard["markets"]["tw"] == tw_seed

    altered = copy.deepcopy(dashboard["markets"])
    altered["us"]["source"]["price_window"]["rows"][-1]["adjusted_close"] += 1
    scores_text = (data_dir / first_pointer["scores"]).read_text(encoding="utf-8")
    with pytest.raises(publication.PublicationError, match="SHA256 mismatch"):
        publication.publish_release(
            data_dir, altered, scores_text, base_version=first_pointer["version"]
        )

    daily_update._run_transactional_update(args)
    assert publication.read_pointer(data_dir) == first_pointer
    assert publication.read_dashboard(data_dir)["markets"]["us"]["available_at"] == first_receipt


def test_replay_rejects_forged_driver_and_csv_mismatch(tmp_path):
    forged = market_record()
    forged["drivers"][0]["component"] = 99.0
    with pytest.raises(publication.PublicationError, match="driver component"):
        publication.publish_release(tmp_path, {"us": forged}, CSV, base_version=None)

    valid = market_record()
    wrong_csv = CSV.replace("50,", "49,")
    with pytest.raises(publication.PublicationError, match="scores.csv does not match"):
        publication.publish_release(tmp_path, {"us": valid}, wrong_csv, base_version=None)


def test_attempt_latest_pointer_cannot_be_overwritten_by_older_completion(tmp_path):
    older = {
        "attempt_id": "old", "started_at": "2026-12-01T01:00:00Z", "status": "running",
        "requested_markets": ["us"], "market_results": {},
        "previous_version": None, "base_version": None,
    }
    newer = {**older, "attempt_id": "new", "started_at": "2026-12-01T02:00:00Z"}
    publication.write_attempt_status(tmp_path, older)
    publication.write_attempt_status(tmp_path, newer)
    publication.write_attempt_status(tmp_path, {**older, "status": "failed"})
    latest = json.loads((tmp_path / "update_status.json").read_text())
    assert latest["attempt_id"] == "new"
    assert (tmp_path / "attempts" / "old.json").is_file()


def _nyse_completed_raw(now):
    calendar = mcal.get_calendar("NYSE")
    schedule = calendar.schedule(start_date=(now - timedelta(days=120)).date(), end_date=now.date())
    available = schedule[schedule["market_close"] <= pd.Timestamp(now)]
    last = available.index[-1].date()
    completed = calendar.schedule(start_date=last - timedelta(days=90), end_date=last)
    return pd.DataFrame({"Close": [100.0 + i / 10 for i in range(len(completed))]}, index=completed.index)


def test_missing_internal_session_is_rejected(monkeypatch):
    now = datetime(2026, 12, 1, 19, tzinfo=timezone.utc)
    raw = _nyse_completed_raw(now).drop(_nyse_completed_raw(now).index[10])
    _mock_yahoo_history(monkeypatch, lambda *args, **kwargs: raw)
    with pytest.raises(publication.PublicationError, match="missing internal exchange session"):
        publication.fetch_live_market("us", now=now)


def _stoxx_fixture(monkeypatch, *, missing=()):
    from src import stoxx_prices
    from src.market_sessions import get_calendar

    now = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)
    calendar = get_calendar("STOXX_EUROPE")
    observed = date(2026, 12, 2)
    expected = [stamp.date() for stamp in calendar.schedule(publication.window_start("eu", observed), observed).index]
    prices = {day: 5000.0 + offset for offset, day in enumerate(expected)}
    for day in missing:
        prices.pop(day)
    receipts = [
        {"url": stoxx_prices.CHART_URL, "sha256": "a" * 64, "received_at": "2026-12-02T17:30:00Z"},
        {"url": stoxx_prices.EOD_URL, "sha256": "b" * 64, "received_at": "2026-12-02T17:31:00Z"},
    ]
    monkeypatch.setattr(stoxx_prices, "fetch_daily", lambda *args, **kwargs: (prices, receipts))
    return now, expected


def test_stoxx_europe_calendar_uses_issuer_holidays_and_official_price_contract(monkeypatch):
    """SX5E uses STOXX Europe sessions, not the XPAR or Yahoo proxy calendar."""
    now, expected = _stoxx_fixture(monkeypatch)
    assert date(2026, 5, 1) in expected
    assert date(2025, 12, 24) in expected
    assert date(2025, 12, 31) in expected
    assert date(2026, 1, 1) not in expected
    assert date(2026, 4, 3) not in expected  # Good Friday
    values, receipt = publication.fetch_stoxx_market(now=now)
    source = receipt["source"]
    assert receipt["observed_date"] == "2026-12-02"
    assert source["provider"] == "STOXX"
    assert source["symbols"] == ["SX5E"]
    assert source["calendar"] == "STOXX_EUROPE"
    assert source["price_window"]["auto_adjust"] is False
    assert [row["session_date"] for row in source["price_window"]["rows"]] == [day.isoformat() for day in expected]
    assert publication._price_window_inputs("eu", source) == values


def test_stoxx_provider_gap_on_stoxx_europe_session_is_rejected(monkeypatch):
    """A missing official May 1 close is a source failure, never a guessed closure."""
    now, _ = _stoxx_fixture(monkeypatch, missing=(date(2026, 5, 1),))
    with pytest.raises(publication.PublicationError, match="coverage differ: 2026-05-01"):
        publication.fetch_stoxx_market(now=now)


@pytest.mark.parametrize("status", [None, 404, 502])
def test_stoxx_provider_preserves_transport_errors(monkeypatch, status):
    import requests

    def fetch(url, **kwargs):
        if status is None:
            raise requests.exceptions.ReadTimeout("timed out")
        response = requests.Response()
        response.url = url
        response.status_code = status
        return response

    monkeypatch.setattr(requests, "get", fetch)
    expected = requests.exceptions.ReadTimeout if status is None else requests.exceptions.HTTPError
    with pytest.raises(expected) as caught:
        publication.fetch_stoxx_market(now=datetime(2026, 12, 2, 18, tzinfo=timezone.utc))
    if status is not None:
        assert caught.value.response.status_code == status


def test_stoxx_reuse_rejects_a_changed_close_older_than_eod_overlap(monkeypatch):
    now, _ = _stoxx_fixture(monkeypatch)
    _, observation = publication.fetch_stoxx_market(now=now)
    prior = observation["source"]
    prior["price_window"]["rows"][0]["adjusted_close"] += 7.0
    with pytest.raises(publication.PublicationError, match="price_window SHA256 mismatch"):
        publication.fetch_stoxx_market(now=now, base_source=prior)


def test_archived_euro_yahoo_proxy_keeps_its_xpar_contract():
    """The live STOXX migration must not rewrite sealed Yahoo research evidence."""
    observed = date(2026, 12, 2)
    calendar = mcal.get_calendar("XPAR")
    rows = [
        {"session_date": stamp.date().isoformat(), "adjusted_close": 4000.0 + offset}
        for offset, stamp in enumerate(calendar.schedule(publication.window_start("eu", observed), observed).index)
    ]
    source = {
        "provider": "Yahoo Finance", "symbols": ["^STOXX50E"], "calendar": "XPAR",
        "timezone": "Europe/Paris", "as_of": observed.isoformat(), "fetched_at": "2026-12-02T17:00:00Z",
    }
    source["price_window"] = publication.build_price_window(
        "^STOXX50E", "XPAR", "Europe/Paris", source["fetched_at"], rows
    )
    assert set(publication._price_window_inputs("eu", source)) == {
        "STOXX50_RSI14", "STOXX50_vs_52w_high_pct", "STOXX50_20d_return_pct"
    }
    _, due = publication.calendar_session("eu", observed.isoformat(), calendar_name="XPAR")
    assert due == publication.next_due_at("eu", observed.isoformat(), calendar_name="XPAR")


def test_price_column_selected_by_market_and_not_position(monkeypatch):
    now = datetime(2026, 12, 1, 23, tzinfo=timezone.utc)
    original = _nyse_completed_raw(now)
    other = original.iloc[::-1].to_numpy().ravel()
    frame = pd.DataFrame({("Close", "QQQ"): other, ("Close", "SPY"): original["Close"]},
                         index=original.index)
    _mock_yahoo_history(monkeypatch, lambda *args, **kwargs: frame)
    _, receipt = publication.fetch_live_market("us", now=now)
    evidence = receipt["source"]["price_window"]["rows"]
    assert [r["adjusted_close"] for r in evidence] == original["Close"].tolist()
    frame = frame.drop(columns=[("Close", "SPY")])
    with pytest.raises(publication.PublicationError, match="one Close column for SPY"):
        publication.fetch_live_market("us", now=now)


def test_verified_provider_label_is_bound_to_the_market_contract():
    record = market_record()
    record["source"]["provider"] = "unrelated"
    with pytest.raises(publication.PublicationError, match="source provider"):
        publication._validate_market("us", record, False)


def test_boolean_price_rejected_before_numeric_coercion(monkeypatch):
    now = datetime(2026, 12, 1, 23, tzinfo=timezone.utc)
    raw = _nyse_completed_raw(now).astype(object)
    raw.iloc[-1, 0] = True
    _mock_yahoo_history(monkeypatch, lambda *args, **kwargs: raw)
    with pytest.raises(publication.PublicationError, match="numeric prices"):
        publication.fetch_live_market("us", now=now)
    record = market_record()
    window = record["source"]["price_window"]
    window["rows"][-1]["adjusted_close"] = True
    record["source"]["price_window"] = publication.build_price_window(
        "SPY", "NYSE", "America/New_York", window["receipt_time"], window["rows"])
    with pytest.raises(publication.PublicationError, match="close is invalid"):
        publication._validate_market("us", record, False)


def test_receipt_must_precede_next_close_even_within_publication_allowance(monkeypatch):
    started = datetime(2026, 12, 1, 20, 59, tzinfo=timezone.utc)
    received = datetime(2026, 12, 1, 21, 1, tzinfo=timezone.utc)
    record = market_record()
    late = received.isoformat().replace("+00:00", "Z")
    source = record["source"]
    source["price_window"] = publication.build_price_window(
        "SPY", "NYSE", "America/New_York", late, source["price_window"]["rows"])
    record["available_at"] = source["fetched_at"] = late
    monkeypatch.setattr(publication, "_utc_now", lambda: received)
    with pytest.raises(publication.PublicationError, match="already closed"):
        publication._validate_market("us", record, False)
    times = iter([started, received])
    monkeypatch.setattr(publication, "_utc_now", lambda: next(times))
    raw = _nyse_completed_raw(started)
    _mock_yahoo_history(monkeypatch, lambda *args, **kwargs: raw)
    with pytest.raises(publication.PublicationError, match="already closed"):
        publication.fetch_live_market("us")


def test_truncated_leading_japanese_price_window_rejected_live_and_replay(monkeypatch):
    now = datetime(2026, 11, 30, 15, tzinfo=timezone.utc)
    calendar = mcal.get_calendar("JPX")
    dates = calendar.valid_days(start_date=date(2026, 11, 30) - timedelta(days=400),
                                end_date="2026-11-30").tz_localize(None)
    raw = pd.DataFrame({"Close": [100.0 + (i % 17) for i in range(len(dates))]}, index=dates)
    from types import SimpleNamespace
    meta = dict(symbol="^N225", regularMarketTime=int(publication.calendar_session("jp", "2026-11-30")[0].timestamp()),
                regularMarketPrice=float(raw.Close.iloc[-1]))

    def history(ticker, **kwargs):
        ticker._price_history = SimpleNamespace(_history_metadata=meta)
        return raw

    monkeypatch.setattr("yfinance.Ticker.history", history)
    _, receipt = publication.fetch_live_market("jp", now=now)
    source = copy.deepcopy(receipt["source"])
    window = source["price_window"]
    source["price_window"] = publication.build_price_window(
        window["ticker"], window["calendar"], window["timezone"], window["receipt_time"], window["rows"][-61:])
    with pytest.raises(publication.PublicationError, match="missing or non-session"):
        publication._price_window_inputs("jp", source)
    raw = raw.iloc[-61:]
    with pytest.raises(publication.PublicationError, match="missing internal exchange session"):
        publication.fetch_live_market("jp", now=now)


@pytest.mark.parametrize("symbol,calendar,zone", [
    ("^TWII", "NYSE", "America/New_York"),
    ("SPY", "XTAI", "America/New_York"),
    ("SPY", "NYSE", "Asia/Taipei"),
])
def test_replay_requires_canonical_market_identity(symbol, calendar, zone):
    record = market_record()
    source = record["source"]
    window = source["price_window"]
    source.update(symbols=[symbol], calendar=calendar, timezone=zone)
    source["price_window"] = publication.build_price_window(
        symbol, calendar, zone, window["receipt_time"], window["rows"])
    with pytest.raises(publication.PublicationError, match="market contract"):
        publication._validate_market("us", record, False)


def test_preclose_provisional_row_is_explicitly_excluded(monkeypatch):
    now = datetime(2026, 12, 1, 19, tzinfo=timezone.utc)  # before the 21:00Z NYSE close
    raw = _nyse_completed_raw(now)
    raw.loc[pd.Timestamp("2026-12-01"), "Close"] = 999.0
    _mock_yahoo_history(monkeypatch, lambda *args, **kwargs: raw)
    _, receipt = publication.fetch_live_market("us", now=now)
    assert receipt["observed_date"] == "2026-11-30"
    assert receipt["source"]["provisional_rows_excluded"] == 1


def test_kernel_lock_is_released_when_owner_process_terminates(tmp_path):
    lock_path = tmp_path / "kernel.lock"
    code = (
        "import time; from pathlib import Path; "
        "from src.publication import _FileLock; "
        f"p=Path({str(lock_path)!r}); "
        "lock=_FileLock(p); lock.__enter__(); print('locked', flush=True); time.sleep(60)"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True
    )
    try:
        assert process.stdout.readline().strip() == "locked"
    finally:
        process.terminate()
        process.wait(timeout=10)
    with publication._FileLock(lock_path, timeout=1):
        assert lock_path.is_file()


def test_verified_replay_on_non_session_is_rejected(tmp_path):
    record = market_record()
    record["observed_date"] = "2026-11-29"  # Sunday
    record["source"]["as_of"] = "2026-11-29"
    record["trend"][-1]["date"] = "2026-11-29"
    with pytest.raises(publication.PublicationError, match="not a NYSE trading session"):
        publication.publish_release(tmp_path, {"us": record}, CSV, base_version=None)


@pytest.mark.parametrize("day,hour", [
    ("2026-12-28", 21),       # winter
    ("2027-03-15", 20),       # daylight saving
    ("2027-11-26", 18),       # day after Thanksgiving
])
def test_spy_confirmation_uses_actual_auction(day, hour):
    close = datetime.fromisoformat(day + f"T{hour}:00:00+00:00")
    last_early = close + timedelta(minutes=45, microseconds=-1)
    assert not publication.waiting_for_index("us", close - timedelta(seconds=1))
    assert publication.waiting_for_index("us", close)
    assert publication.waiting_for_index("us", last_early)
    assert publication.provisional_index("us", day, last_early.isoformat())
    assert not publication.waiting_for_index("us", close + timedelta(minutes=45))
    assert not publication.provisional_index("us", day, (close + timedelta(minutes=45)).isoformat())


def test_spy_preserves_earlier_sessions_and_rejects_early_daily_bar(monkeypatch):
    previous = market_record(observed="2026-12-24")
    assert not publication.provisional_index("us", "2026-12-24", "2026-12-24T18:24:00Z")
    publication.validate_index_quote("us", previous)
    monkeypatch.setattr(publication, "_fetch_yahoo_history", lambda *a, **kw: pytest.fail("early fetch"))
    with pytest.raises(publication.PublicationError, match="confirmation"):
        publication.fetch_live_market("us", now=datetime.fromisoformat("2026-12-28T21:28:45+00:00"))


@pytest.mark.parametrize("fault", [
    None, "before", "future", "mismatch", "no_time", "no_price", "wrong_ticker", "unknown",
    "currency", "exchangeTimezoneName", "dataGranularity",
])
def test_spy_checks_only_the_metadata_from_this_daily_response(fault, monkeypatch):
    from types import SimpleNamespace
    import yfinance as yf

    day = "2026-12-28"
    now = datetime.fromisoformat("2026-12-28T22:20:00+00:00")
    close, _ = publication.calendar_session("us", day)
    sample = market_record(observed=day)
    rows = sample["source"]["price_window"]["rows"]
    last = rows[-1]["adjusted_close"]
    frame = pd.DataFrame({"Close": [r["adjusted_close"] for r in rows]},
                         index=pd.to_datetime([r["session_date"] for r in rows]))
    meta = {"symbol": "SPY", "regularMarketTime": int(close.timestamp()), "regularMarketPrice": last,
            "currency": "USD", "exchangeTimezoneName": "America/New_York", "dataGranularity": "1d"}
    if fault in ("currency", "exchangeTimezoneName", "dataGranularity"):
        meta[fault] = "unexpected"
    if fault == "before":
        meta["regularMarketTime"] -= 1
    if fault == "future":
        meta["regularMarketTime"] = int(now.timestamp()) + 1
    if fault == "mismatch":
        meta["regularMarketPrice"] += .06
    if fault == "no_time":
        del meta["regularMarketTime"]
    if fault == "no_price":
        del meta["regularMarketPrice"]
    if fault == "wrong_ticker":
        meta["symbol"] = "QQQ"

    def history(ticker, **kwargs):
        assert ticker.ticker == "SPY" and kwargs["auto_adjust"] and kwargs["interval"] == "1d"
        ticker._price_history = SimpleNamespace(_history_metadata=None if fault == "unknown" else meta)
        return frame.copy()

    monkeypatch.setattr(yf.Ticker, "history", history)
    monkeypatch.setattr(yf.Ticker, "history_metadata", property(lambda _: pytest.fail("second response")))
    if fault is not None:
        with pytest.raises(publication.PublicationError, match="provider"):
            publication.fetch_live_market("us", now=now)
        return
    _, rec = publication.fetch_live_market("us", now=now)
    assert rec["source"]["market_price"] == last
    assert datetime.fromisoformat(rec["source"]["market_time"].replace("Z", "+00:00")) == close
    publication.validate_index_quote("us", rec, published_close=last)
    with pytest.raises(publication.PublicationError, match="provider"):
        publication.validate_index_quote("us", rec, published_close=last + .01)


def test_spy_early_record_is_retained_once_with_the_real_replacement_time():
    from scripts.public_evidence import advance_market, forward_views
    from scripts.volatility_outlook import check_entry

    day = "2026-12-28"
    record = market_record(observed=day)
    first = copy.deepcopy(record)
    first["available_at"] = "2026-12-28T21:28:45Z"
    src = first["source"]
    src["fetched_at"] = first["available_at"]
    src.pop("market_time", None)
    src.pop("market_price", None)
    rows = src["price_window"]["rows"]
    rows[-1]["adjusted_close"] += .06
    src["price_window"] = publication.build_price_window("SPY", "NYSE", "America/New_York", src["fetched_at"], rows)
    assert publication.calendar_carry_record("us", first, now=datetime.fromisoformat("2026-12-29T06:40:00+00:00")) is None
    entries = {}
    stamp = datetime.fromisoformat("2026-12-28T21:29:13+00:00")
    advance_market(entries, "us", first, stamp, successful=True)
    assert not entries
    original = dict(score=first["score"], formula=first["calibration"]["sha256"],
                    available_at=first["available_at"], recorded_at=stamp.isoformat(),
                    symbol="SPY", adjusted=True, window=src["price_window"]["sha256"])
    from scripts.volatility_outlook import from_record
    original["volatility"] = from_record("us", first)
    entries[day] = copy.deepcopy(original)
    assert publication._confirms_provisional("us", first, record)
    changed = copy.deepcopy(record)
    changed["source"]["price_window"]["rows"][0]["adjusted_close"] += .01
    assert not publication._confirms_provisional("us", first, changed)
    late = copy.deepcopy(entries)
    advance_market(late, "us", record, datetime.fromisoformat("2026-12-29T14:30:00+00:00"), successful=True)
    assert late == entries
    assert not forward_views({"us": late})[0]["us"]
    actual = datetime.fromisoformat("2026-12-29T01:00:00+00:00")
    advance_market(entries, "us", record, actual, successful=True)
    active, excluded = forward_views({"us": entries})
    assert excluded["us"][day] == original == entries[day]["superseded"]
    assert active["us"][day]["recorded_at"] == actual.isoformat()
    assert active["us"][day]["available_at"] == record["available_at"]
    assert active["us"][day]["window"] != original["window"]
    check_entry("us", day, active["us"][day])
    saved = copy.deepcopy(entries)
    advance_market(entries, "us", record, actual + timedelta(minutes=1), successful=True)
    assert entries == saved
    assert publication.calendar_carry_record("us", record, now=actual) == record


def test_unconfirmed_spy_cannot_supersede_or_be_settled():
    from scripts.public_evidence import forward_views

    day = "2026-12-28"
    early = {"available_at": day + "T21:28:45Z"}
    final = {"available_at": day + "T22:00:00Z"}
    for bad in (dict(early, superseded=early), dict(early, return_pct=0),
                dict(final, superseded=dict(early, return_pct=0)),
                dict(final, superseded=dict(early, superseded=early))):
        with pytest.raises(ValueError, match="cannot supersede|invalid excluded"):
            forward_views({"us": {day: bad}})


def test_spy_invalid_quote_cannot_settle_older_risk_or_return():
    from scripts.public_evidence import advance_market

    old = market_record(observed="2026-12-28")
    entries = {}
    advance_market(entries, "us", old, datetime.fromisoformat("2026-12-28T22:45:00+00:00"), successful=True)
    original = copy.deepcopy(entries)
    later = market_record(observed="2027-01-28")
    later["source"]["market_price"] = 999.0
    with pytest.raises(publication.PublicationError, match="provider"):
        advance_market(entries, "us", later, datetime.fromisoformat("2027-01-28T22:30:00+00:00"), successful=True)
    assert original == entries


def test_spy_same_day_recheck_keeps_confirmed_quote_and_fails_on_corruption():
    day = "2026-12-28"
    good = market_record(observed=day)
    now = datetime.fromisoformat("2026-12-28T23:15:00+00:00")
    assert publication.calendar_carry_record("us", good, now=now) == good
    for at in (now, now + timedelta(hours=12)):
        bad = copy.deepcopy(good)
        bad["source"]["market_price"] = 999.0
        with pytest.raises(publication.PublicationError, match="provider"):
            publication.calendar_carry_record("us", bad, now=at)
