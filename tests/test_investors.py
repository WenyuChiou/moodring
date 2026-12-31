"""Source identities, forecasting time boundaries and missing-data behavior."""
from datetime import date, datetime, timezone
import json

import numpy as np
import pandas as pd
import pytest

from scripts import collect_investors as live
from scripts import study_investors as study
from src import investor_sources as sources


def _ivv(*pairs):
    header = ("As Of", "NAV per Share", "Ex-Dividends", "Shares Outstanding")
    rows = [header, *((day, "10", "0", v) for day, v in pairs)]
    data = "".join("<ss:Row>" + "".join(f"<ss:Data>{v}</ss:Data>" for v in row)
                   + "</ss:Row>" for row in rows)
    return ('<title>iShares Core S&amp;P 500 ETF</title><ss:Worksheet ss:Name="Historical">'
            + data + '</ss:Worksheet>').encode()


@pytest.mark.parametrize("bad", [None, "--", "", "0"])
def test_ivv_does_not_bridge_a_missing_session_and_resumes(bad):
    rows = [("Apr 01, 2024", 100)]
    if bad is not None:
        rows.append(("Apr 02, 2024", bad))
    rows.extend([("Apr 03, 2024", 110), ("Apr 04, 2024", 121)])
    assert sources.creations_us(_ivv(*reversed(rows))) == {date(2024, 4, 4): pytest.approx(10)}


def test_ivv_skips_good_friday_and_weekend_even_when_issuer_lists_them():
    raw = _ivv(("Mar 28, 2024", 100), ("Mar 29, 2024", 101), ("Mar 31, 2024", 99),
               ("Apr 01, 2024", 110))
    assert sources.creations_us(raw) == {date(2024, 4, 1): pytest.approx(10)}


@pytest.mark.parametrize("day,amount", [("Apr 03", "--"), ("Apr 04", 110), ("Apr 03", 145)])
def test_ivv_invalid_latest_pair_cannot_refresh_an_older_change(day, amount):
    raw = _ivv(("Apr 01, 2024", 95), ("Apr 02, 2024", 100), (day + ", 2024", amount))
    with pytest.raises(ValueError, match="empty series"):
        live.read_one("us-flow", date(2024, 4, 4), lambda url: raw)


def test_ivv_rejects_duplicate_dates_and_wrong_funds():
    row = ("Apr 01, 2024", 100)
    with pytest.raises(ValueError, match="duplicate period"):
        sources.creations_us(_ivv(row, row))
    with pytest.raises(ValueError, match="wrong iShares fund"):
        sources.creations_us(_ivv(row).replace(b"500 ETF", b"400 ETF"))


def test_ivv_missing_pair_keeps_receipt_and_recovers_next_valid_day(monkeypatch):
    monkeypatch.setattr(live, "KEYS", ("us-flow",))
    rows = [("Apr 01, 2024", 95), ("Apr 02, 2024", 100)]
    ledger = {}

    def observe(day):
        now = datetime(2024, 4, day, 22, tzinfo=timezone.utc)
        return live.refresh(ledger, lambda url: _ivv(*rows), lambda: now)["us-flow"]

    assert observe(2)["event"] == "new"
    rows.append(("Apr 04, 2024", 110))
    interrupted = observe(4)
    assert interrupted["status"] == "failed" and interrupted["period"] == "2024-04-02"
    rows.append(("Apr 05, 2024", 121))
    assert observe(5)["event"] == "new"
    assert observe(5)["event"] == "unchanged"
    data = ledger["us-flow"]
    assert list(data) == ["2024-04-02", "2024-04-05"]
    assert data["2024-04-02"][0]["received_at"] == "2024-04-02T22:00:00+00:00"
    assert data["2024-04-05"][0]["value"] == pytest.approx(10)


def _stub_feeds(monkeypatch, responses, keys=("us-tone", "tw-tone")):
    from datetime import timedelta

    started = datetime(2026, 12, 28, 22, 1, tzinfo=timezone.utc)
    elapsed, calls = [0.0], []
    monkeypatch.setattr(live, "KEYS", keys)
    monkeypatch.setattr(live, "monotonic", lambda: elapsed[0], raising=False)
    monkeypatch.setattr(live, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0]+seconds))

    def respond(url, **kwargs):
        calls.append((elapsed[0], url))
        status, wait = next(responses)
        response = live.requests.Response()
        response.status_code = status
        if wait is not None:
            response.headers["Retry-After"] = str(wait)
        response._content = b"feed"
        response._content_consumed = True
        return response

    def digest(raw, market, asof):
        assert raw == b"feed"
        return dict(n=10, negative=1, positive=2, other=7, value=-0.1)

    monkeypatch.setattr(live.requests, "get", respond)
    monkeypatch.setattr(live.local, "daily_titles", digest)
    return calls, lambda: started + timedelta(seconds=elapsed[0])


def test_feeds_serialize_without_reusing_another_market(monkeypatch):
    keys = tuple(k for k in live.KEYS if k.endswith("-tone"))
    calls, clock = _stub_feeds(monkeypatch, iter([(200, None)]*len(keys)), keys)
    ledger = {}
    checks = live.refresh(ledger, clock=clock)
    assert len(calls) == len(checks) == len(ledger) == 5
    assert all(t2-t1 >= 5 for (t1, _), (t2, _) in zip(calls, calls[1:]))
    for key in keys:
        row, = ledger[key]["2026-12-27"]
        assert row["receipts"][0]["url"] == live.local.feed_url(key.split("-")[0])
        assert row["received_at"] == checks[key]["checked_at"]


@pytest.mark.parametrize("wait,seconds", [
    ("35", 35), ("0", 5), (None, 60), ("Mon, 28 Dec 2026 22:01:45 GMT", 45),
])
def test_feed_throttle_waits_before_one_retry(monkeypatch, wait, seconds):
    calls, clock = _stub_feeds(monkeypatch, iter([(429, wait), (200, None)]), ("tw-tone",))
    ledger = {}
    result = live.refresh(ledger, clock=clock)
    assert [t for t, _ in calls] == [0, seconds]
    assert result["tw-tone"]["event"] == "new"
    row, = ledger["tw-tone"]["2026-12-27"]
    assert row["received_at"] == clock().isoformat() and len(row["receipts"]) == 1


@pytest.mark.parametrize("wait", ["300", "invalid", "-2", "2.5", pytest.param("9"*5000, id="oversize")])
def test_feed_backoff_skips_host_without_faking_freshness(monkeypatch, wait):
    calls, clock = _stub_feeds(monkeypatch, iter([(429, wait), (200, None)]))
    original = {"2026-12-26": [{"value": 3, "received_at": "2026-12-27T22:50:00+00:00"}]}
    ledger = {"us-tone": json.loads(json.dumps(original))}
    checks = live.refresh(ledger, clock=clock)
    assert len(calls) == 1
    assert all(r["status"] == "failed" for r in checks.values())
    assert ledger == {"us-tone": original}
    assert any(r["error"] == "HTTP 429" for r in checks.values())


def test_feed_repeated_throttle_does_not_consume_unrelated_jobs(monkeypatch):
    keys = ("us-tone", "eu-tone", "us-options")
    calls, clock = _stub_feeds(monkeypatch, iter([(429, 8), (429, 12)]), keys)
    before = live.read_one

    def read(key, asof, fetch):
        if key == "us-options":
            return dict(period="2026-12-28", value=16.0, receipts=[])
        return before(key, asof, fetch)

    monkeypatch.setattr(live, "read_one", read)
    ledger = {}
    checks = live.refresh(ledger, clock=clock)
    assert {k for k, r in checks.items() if r["status"] == "current"} == {"us-options"}
    assert set(ledger) == {"us-options"} and len(calls) == 2
    assert calls[0][1] == calls[1][1] and calls[1][0] >= 8


@pytest.mark.parametrize("first,last", [(429, 502), (503, 429), (502, 502), (503, 200)])
def test_feed_has_one_retry_across_error_types(monkeypatch, first, last):
    calls, clock = _stub_feeds(monkeypatch, iter([(first, 7), (last, 8), (200, None)]), ("us-tone",))
    ledger = {}
    result = live.refresh(ledger, clock=clock)["us-tone"]
    assert len(calls) == 2 and calls[1][0] >= (7 if first == 429 else 5)
    assert result["status"] == ("current" if last == 200 else "failed")
    assert bool(ledger) == (last == 200)
    if last != 200:
        assert result["error"] == f"HTTP {last}"


def test_feed_holds_are_cumulative_per_refresh(monkeypatch):
    replies = iter([(429, 75), (200, None), (429, 75), (200, None)])
    calls, clock = _stub_feeds(monkeypatch, replies, ("us-tone", "tw-tone", "jp-tone"))
    ledger = {}
    result = live.refresh(ledger, clock=clock)
    assert [time for time, _ in calls] == [0, 75, 80]
    assert len(ledger) == 1
    assert {r["error"] for r in result.values()} == {None, "HTTP 429", "FeedDeferred"}


@pytest.mark.parametrize("wait", ["23", "Mon, 28 Dec 2026 22:01:23 GMT"])
def test_feed_service_retry_after_observes_requested_wait(monkeypatch, wait):
    calls, clock = _stub_feeds(monkeypatch, iter([(503, wait), (200, None)]), ("tw-tone",))
    result = live.refresh({}, clock=clock)
    assert [t for t, _ in calls] == [0, 23]
    assert result["tw-tone"]["status"] == "current"


def test_feed_service_retry_after_too_long_defers_siblings(monkeypatch):
    calls, clock = _stub_feeds(monkeypatch, iter([(503, 300), (200, None)]))
    ledger = {}
    result = live.refresh(ledger, clock=clock)
    assert len(calls) == 1 and not ledger
    assert {v["error"] for v in result.values()} == {"HTTP 503", "FeedDeferred"}
    assert all(v["status"] == "failed" for v in result.values())


def test_feed_wait_does_not_queue_ahead_of_other_series(monkeypatch):
    keys = tuple(k for k in live.KEYS if k.endswith("-tone")) + ("us-options",)
    calls, clock = _stub_feeds(monkeypatch, iter([(200, None)]*5), keys)
    sequence = []
    previous = live.read_one

    class Recorder(live.ThreadPoolExecutor):
        def submit(self, fn, key):
            sequence.append(key)
            return super().submit(fn, key)

    def read(key, asof, fetch):
        if key == "us-options":
            return dict(period="2026-12-28", value=16.0, receipts=[])
        return previous(key, asof, fetch)

    monkeypatch.setattr(live, "ThreadPoolExecutor", Recorder)
    monkeypatch.setattr(live, "read_one", read)
    checks = live.refresh({}, clock=clock)
    assert sequence == ["us-options", *keys[:-1]]
    assert list(checks) == list(keys) and len(calls) == 5
    assert all(v["status"] == "current" for v in checks.values())


def test_pressure_contrasts_momentum_and_requires_all_four_inputs():
    fields = np.array([[0, -1, 0, 2, 1, 1, 0], [0, 4, 0, -4, -1, 0, -2],
                       [0, 1, 0, 1, -1, 2, -2], [0, 0, 0, 1, np.nan, 2, 2]])
    np.testing.assert_allclose(study.divergence(fields), [2, -6.75, 0, np.nan])


def test_lag_expiry_and_missing_balance_do_not_leak():
    days = pd.date_range("2024-01-01", periods=50)
    values = pd.DataFrame(dict(period=["2024-01-01", "2024-01-04", "2024-02-12"], value=[50, 55, 90]))
    z = study.align_factor(days, values, (2, 6, 1), "position")
    assert z.position.first_valid_index() == days[5]
    assert z.position.last_valid_index() == days[9]
    assert z.position.iloc[6] == pytest.approx(10)
    assert z.position_period.iloc[6] == days[3]
    with pytest.raises(ValueError, match="unordered"):
        study.align_factor(days, values.iloc[::-1], (0, 1, 0), "survey")
    values.loc[1, "value"] = 0
    with pytest.raises(ValueError, match="balance"):
        study.align_factor(days, values, (2, 6, 1), "position")


def test_feature_scaling_and_maturity_are_strictly_prior():
    days = pd.bdate_range("2020-01-01", "2022-06-30")
    x = pd.DataFrame(index=days)
    x["entry"] = days + pd.offsets.BDay(1)
    x["maturity"] = days + pd.offsets.BDay(21)
    x["position_id"] = np.arange(len(days))
    for i, field in enumerate(study.BASE + ["survey", "terminal_20d"]):
        x[field] = np.cos(x.position_id / (1+i))
    x["survey_period"] = days
    x["grouping"] = x["etf_return"] = 0
    x["trade_start"], x["trade_end"] = x.entry, x.maturity
    a, folds, _ = study.evaluate(x, "survey")
    for fold in folds:
        assert pd.Timestamp(fold["last_maturity"]) < pd.Period(fold["quarter"]).start_time
    x.loc[x.maturity >= "2022-01-01", "terminal_20d"] += 50
    x.loc["2022-03-01":, "survey"] = 1e8
    b, _, _ = study.evaluate(x, "survey")
    pd.testing.assert_frame_equal(a.loc[:"2022-02", ["estimate", "control"]],
                                  b.loc[:"2022-02", ["estimate", "control"]])
    assert not np.allclose(a.loc["2022-04":].estimate, b.loc["2022-04":].estimate)


def test_five_session_delay_must_still_meet_original_age_limit():
    days = pd.bdate_range("2025-01-06", periods=9)
    frame = pd.DataFrame(index=days)
    frame["options"] = -23
    frame["options_period"] = days - pd.Timedelta(days=1)
    frame["survey"] = 21
    frame["survey_period"] = days - pd.Timedelta(days=6)
    study.delayed_fields(frame, "us", ["survey", "options"], 5)
    assert frame.options.isna().all() and frame.options_period.isna().all()
    assert frame.survey.notna().sum() == 4
    assert frame.survey_period.iloc[5] == days[0] - pd.Timedelta(days=6)


def test_early_monthly_release_has_distinct_period_and_receipt(monkeypatch):
    asof = date(2026, 12, 16)
    monkeypatch.setattr(live, "series", lambda *args: {date(2026, 12, 31): 22.5})
    assert live.read_one("kr-survey", asof)["period"] == "2026-12-31"
    with pytest.raises(ValueError, match="future"):
        live.read_one("us-survey", asof)
    with pytest.raises(ValueError, match="future"):
        live.read_one("eu-survey", date(2026, 11, 30))
    monkeypatch.undo()
    with pytest.raises(ValueError, match="future NCU"):
        live.read_one("tw-survey", asof, lambda _: _ncu_link("1151222", "115年12"))


def _ncu_link(stamp, month):
    return (f'<a href="cci/cci_{stamp}.pdf" target="_blank">'
            f'{month}月份消費者信心指數調查報告</a>').encode()


_NCU_EMPTY = ('<form><select name="cci_year"></select>'
              '<table><thead><tr><th>消費者信心指數調查報告</th></tr></thead>'
              '<tbody> </tbody></table></form>').encode()


@pytest.mark.parametrize("now", [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 26)])
def test_ncu_empty_new_year_index_reads_previous_december(monkeypatch, now):
    index = live.TAIWAN + "cci.asp"
    pages = {index: _NCU_EMPTY, index + "?cci_year=115": _ncu_link("1151228", "115年12"),
             live.TAIWAN + "cci/cci_1151228.pdf": b"December"}
    monkeypatch.setattr(sources, "ncu", lambda body: {date(2026, 12, 31): 25.0} if body == b"December" else {})
    row = live.read_one("tw-survey", now, pages.__getitem__)
    assert row["period"] == "2026-12-31" and row["value"] == 25
    assert [item["url"] for item in row["receipts"]] == list(pages)


@pytest.mark.parametrize("stamp, label, period", [
    ("1150302", "115年02", date(2026, 2, 28)),
    ("1150327", "115年3", date(2026, 3, 31)),
    ("1160104", "115年12", date(2026, 12, 31)),
])
def test_ncu_release_date_differs_from_reference_month(monkeypatch, stamp, label, period):
    issued = date(int(stamp[:3]) + 1911, int(stamp[3:5]), int(stamp[5:]))
    page = _ncu_link(stamp, label) + _ncu_link("1150127", "115年01")
    docs = {live.TAIWAN + "cci.asp": page, live.TAIWAN + f"cci/cci_{stamp}.pdf": b"report"}
    monkeypatch.setattr(sources, "ncu", lambda _: {period: 42.})
    row = live.read_one("tw-survey", issued, docs.__getitem__)
    assert row["period"] == period.isoformat() and row["value"] == 42.
    assert len(row["receipts"]) == 2


@pytest.mark.parametrize("page", [
    _ncu_link("1150327", "115年02"),  # The last PDF row is March.
    _ncu_link("1150327", "115年04"),
    _ncu_link("1150327", "114年12"),
    _ncu_link("1150327", "錯誤"),
    _ncu_link("1150327", "115年03") + _ncu_link("1150327", "115年02"),
    _ncu_link("1150327", "115年03") + _ncu_link("bad", "115年04"),
])
def test_ncu_conflict_does_not_select_a_different_issue(monkeypatch, page):
    monkeypatch.setattr(sources, "ncu", lambda _: {date(2026, 3, 31): 42.})
    with pytest.raises(ValueError):
        live.read_one("tw-survey", date(2026, 3, 31), lambda _: page)


@pytest.mark.parametrize("day, listing, archive", [
    (date(2027, 1, 1), b"<html></html>", None),
    (date(2027, 1, 1), _NCU_EMPTY.replace(b"<tbody> ", b"<tbody><tr></tr>"), None),
    (date(2027, 2, 1), _NCU_EMPTY, None),
    (date(2027, 1, 1), _NCU_EMPTY, _NCU_EMPTY),
    (date(2027, 1, 1), _NCU_EMPTY, _ncu_link("1151127", "115年11")),
])
def test_ncu_archive_is_only_for_verified_year_rollover(monkeypatch, day, listing, archive):
    pages = {live.TAIWAN + "cci.asp": listing}
    if archive is not None:
        pages[live.TAIWAN + "cci.asp?cci_year=115"] = archive
    with pytest.raises(ValueError):
        live.read_one("tw-survey", day, pages.__getitem__)


def test_ncu_mixed_link_quoting_cannot_hide_a_newer_issue(monkeypatch):
    older = _ncu_link("1150302", "115年02")
    newer = _ncu_link("1150327", "115年03").replace(b'"', b"")
    files = {live.TAIWAN + "cci.asp": older + newer,
             live.TAIWAN + "cci/cci_1150302.pdf": b"February",
             live.TAIWAN + "cci/cci_1150327.pdf": b"March"}
    periods = {b"February": date(2026, 2, 28), b"March": date(2026, 3, 31)}
    monkeypatch.setattr(sources, "ncu", lambda body: {periods[body]: 42.})
    row = live.read_one("tw-survey", date(2026, 3, 27), files.__getitem__)
    assert row["period"] == "2026-03-31"
    assert row["receipts"][-1]["url"].endswith("cci_1150327.pdf")
    with pytest.raises(ValueError, match="future NCU"):
        live.read_one("tw-survey", date(2026, 3, 26), files.__getitem__)


def test_ncu_keeps_first_receipt_and_flags_disagreement(monkeypatch):
    monkeypatch.setattr(live, "KEYS", ("tw-survey",))
    stamp = datetime(2026, 3, 2, 22, 47, tzinfo=timezone.utc)
    ledger = {}
    link = _ncu_link("1150302", "115年02")
    response = {date(2026, 2, 28): 42.}
    monkeypatch.setattr(sources, "ncu", lambda _: response)

    def refresh(now):
        return live.refresh(ledger, lambda _: link, lambda: now)["tw-survey"]

    assert refresh(stamp)["event"] == "new"
    assert refresh(stamp.replace(day=3))["event"] == "unchanged"
    response[date(2026, 3, 31)] = 25.
    assert refresh(stamp.replace(day=4))["status"] == "failed"
    history = ledger["tw-survey"]["2026-02-28"]
    assert len(history) == 1 and history[0]["received_at"] == stamp.isoformat()
    assert list(ledger["tw-survey"]) == ["2026-02-28"]


def test_etf_net_uses_cash_and_no_overlapping_holdings():
    days = pd.bdate_range("2024-03-01", periods=4)
    sample = pd.DataFrame(dict(position_id=[0, 21, 42, 63], estimate=[2, 2, .2, 3],
                               control=[0, 0, 0, 0], etf_return=[1, 9, -1, np.nan],
                               trade_start=days, trade_end=days + pd.offsets.BDay(2)), index=days)
    r = study.execution(sample, .3)
    assert r["median_trades"] == 1 and r["median_windows"] == 2
    assert r["mean_net_pp"] == pytest.approx({"model": .35, "invested": -.3, "control": 0})


def test_bootstrap_preserves_sparse_calendar_and_sign(monkeypatch):
    monkeypatch.setattr(study, "DRAWS", 700)
    z = study.comparison(np.full(70, -.5), np.arange(0, 140, 2))
    np.testing.assert_allclose(z["adjusted"], [-.5, -.5])


def test_live_failure_cannot_move_receipt_or_make_old_value_current(monkeypatch):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    record = dict(period="2026-12-18", value=1, receipts=[])
    ledger = {}
    def fake(key, *_):
        if key == "tw-position":
            raise ValueError("invalid response")
        if key == "eu-flow":
            return {**record, "period": "2025-06-30"}
        if key == "jp-options":
            return {**record, "period": "2026-12-17"}
        return record

    for key in ("tw-position", "jp-options", "us-options"):
        assert live.retain(ledger, key, record, now) == "new"
    monkeypatch.setattr(live, "read_one", fake)
    checks = live.refresh(ledger, clock=lambda: now)
    assert len(checks) == 57 and checks["tw-position"]["status"] == "failed"
    assert checks["jp-options"]["event"] == "regressed" and checks["jp-options"]["status"] == "failed"
    assert checks["us-options"]["event"] == "unchanged"
    assert checks["eu-flow"]["status"] == "stale"
    assert live.retain(ledger, "tw-position", dict(record, value=2), now) == "revision"
    assert [item["value"] for item in ledger["tw-position"]["2026-12-18"]] == [1, 2]
    assert list(ledger["jp-options"]) == ["2026-12-18"]


def test_occ_standard_contracts_customer_only():
    raw = (b"quantity,underlying,symbol,actype,porc,exchange,actdate\n"
           b"30,EWY,EWY,C,P,X,12/18/2026\n10,EWY,EWY,C,C,X,12/18/2026\n"
           b"999,EWY,EWY1,C,C,X,12/18/2026\n9,EWY,EWY,C,P,X,12/17/2026\n")
    assert sources.occ(raw, "EWY", "2026-12") == {date(2026, 12, 18): 75}
    with pytest.raises(ValueError, match="identity"):
        sources.occ(raw, "EWJ", "2026-12")
    with pytest.raises(ValueError, match="archive"):
        sources.occ(b"Report date cannot be prior to 2 years", "EWY", "2022-12")


def test_bok_rejects_truncation_wrong_units_and_wrong_instrument():
    row = dict(STAT_CODE="802Y001", ITEM_CODE1="0030000", UNIT_NAME="Hund.M Won",
               TIME="20261218", DATA_VALUE="-813")
    def raw(total=1, **overrides):
        return json.dumps(dict(StatisticSearch=dict(list_total_count=total, row=[{**row, **overrides}])))
    assert sources.bok(raw(), "flow") == {date(2026, 12, 18): -813}
    for bad in [raw(11), raw(UNIT_NAME="Won"), raw(ITEM_CODE1="123")]:
        with pytest.raises(ValueError):
            sources.bok(bad, "flow")


def test_tw_identity_and_accounting():
    now = date(2026, 12, 18)
    item = dict(date="20261218", stat="OK", data=[["外資及陸資(不含外資自營商)", "3,100", "100", "3,000"]])
    assert sources.twse(json.dumps(item), "flow", now) == {now: 3000}
    item["data"][0][3] = "2900"
    with pytest.raises(ValueError, match="reconciliation"):
        sources.twse(json.dumps(item), "flow", now)
    with pytest.raises(ValueError, match="date"):
        sources.twse(json.dumps(item), "flow", date(2026, 12, 17))


def test_live_gauge_ignores_average_and_rejects_future():
    raw = (b'<span class="ssv2-gauge-week">Week ending December 16, 2026</span>'
           b'<div class="ssv2-snum bull">39.2%</div><div>Avg 37.5%</div>'
           b'<div class="ssv2-snum neut">20.6%</div><div class="ssv2-snum bear">40.2%</div>')
    assert sources.latest_aaii(raw) == {date(2026, 12, 16): -1}
    with pytest.raises(ValueError, match="future"):
        live.read_one("us-survey", date(2026, 12, 15), lambda _: raw)
    with pytest.raises(ValueError, match="proportions"):
        sources.latest_aaii(raw.replace(b"20.6%", b"0%"))


def test_fallback_keeps_unit_and_source_on_failed_close():
    def fetch(url):
        if "www.twse.com.tw" in url:
            raise live.requests.ConnectionError("unavailable")
        assert "TaiwanStockTotalMarginPurchaseShortSale" in url
        return json.dumps(dict(status=200, data=[dict(date="2026-12-18", TodayBalance=123000,
                                                     name="MarginPurchaseMoney")])).encode()

    item = live.read_one("tw-position", date(2026, 12, 19), fetch)
    assert item["value"] == 123000 and "finmindtrade" in item["receipts"][0]["url"]


def test_blocked_primary_uses_only_a_dated_identifiable_aaii_table():
    header = "<p>Updated January 7, 2027</p><h2>AAII comparison</h2><table>"
    fields = [("Week ending", "Bullish", "Neutral", "Bearish"),
              ("December 23", "39%", "20%", "41%"), ("December 30", "37%", "20%", "43%"),
              ("January 6", "35%", "20%", "45%")]
    table = (header + "".join("<tr><td>" + "</td><td>".join(row) + "</td></tr>" for row in fields)
             + "</table>").encode()
    item = live.read_one("us-survey", date(2027, 1, 7),
                         lambda url: table if "quantral.com" in url else b"<title>Interrupted</title>")
    assert item["value"] == -10 and item["period"] == "2027-01-06"
    assert len(item["receipts"]) == 2
    with pytest.raises(ValueError, match="date"):
        sources.aaii_table(table.replace(b"January 6", b"January 5"))


@pytest.mark.parametrize("day,hour,dates", [
    (28, 21, ["20261224"]),
    (28, 22, ["20261228", "20261224"]),
    (29, 1, ["20261228", "20261224"]),
])
def test_occ_refresh_reserves_both_attempts_for_completed_sessions(monkeypatch, day, hour, dates):
    now = datetime(2026, 12, day, hour, 59, tzinfo=timezone.utc)
    symbols = {"jp-options": "EWJ", "kr-options": "EWY"}
    monkeypatch.setattr(live, "KEYS", tuple(symbols))

    def fetch(url):
        if "reportDate=20261224" not in url:
            return b"Report date cannot be greater than 12/24/2026"
        symbol = url.split("&symbol=")[1].split("&")[0]
        return ("quantity,underlying,symbol,actype,porc,exchange,actdate\n"
                f"30,{symbol},{symbol},C,P,X,12/24/2026\n10,{symbol},{symbol},C,C,X,12/24/2026\n").encode()

    ledger = {}
    checks = live.refresh(ledger, fetch, lambda: now)
    for key, symbol in symbols.items():
        assert checks[key]["status"] == "current"
        item, = ledger[key]["2026-12-24"]
        assert item["value"] == 75 and item["received_at"] == now.isoformat()
        assert all(f"&symbol={symbol}&" in r["url"] for r in item["receipts"])
        assert [r["url"].split("reportDate=")[1][:8] for r in item["receipts"]] == dates


def test_occ_rejects_unfinished_session_even_in_monthly_response(monkeypatch):
    now = datetime(2026, 12, 29, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(live, "KEYS", ("kr-options",))
    response = (b"quantity,underlying,symbol,actype,porc,exchange,actdate\n"
                b"30,EWY,EWY,C,P,X,12/29/2026\n10,EWY,EWY,C,C,X,12/29/2026\n")
    ledger = {}
    checks = live.refresh(ledger, lambda _: response, lambda: now)
    assert checks["kr-options"]["status"] == "failed" and not ledger


@pytest.mark.parametrize("day,delayed", [(25, False), (28, True)])
def test_occ_rejects_holiday_or_dates_beyond_requested_report(day, delayed):
    def fetch(url):
        if delayed and "reportDate=20261228" in url:
            return b"Report date cannot be greater than 12/24/2026"
        return ("quantity,underlying,symbol,actype,porc,exchange,actdate\n"
                f"30,EWJ,EWJ,C,P,X,12/{day}/2026\n").encode()

    with pytest.raises(ValueError, match="OCC report date"):
        live.read_one("jp-options", date(2026, 12, 28), fetch)


def test_occ_query_uses_last_nyse_session_on_weekend():
    def fetch(url):
        assert "reportDate=20261218" in url
        return (b"quantity,underlying,symbol,actype,porc,exchange,actdate\n"
                b"30,EWJ,EWJ,C,P,X,12/18/2026\n10,EWJ,EWJ,C,C,X,12/18/2026\n")
    item = live.read_one("jp-options", date(2026, 12, 19), fetch)
    assert item["value"] == 75


def test_research_report_is_complete_and_does_not_reuse_unmatured_returns():
    report = json.loads((study.ROOT / "reports/investor-study.json").read_bytes())
    assert report["exclusive"] == "2026-09-11" and report["family"] == 30
    assert set(report["markets"]) == set(live.MARKETS)
    for market, item in report["markets"].items():
        assert set(item["tests"]) == set(study.CANDIDATES)
        assert set(item["inputs"]) == set(study.FACTORS)
        assert report["timing"][market] == list(map(list, study.RULES[market]))
        for test in item["tests"].values():
            if test["n"] == 0:
                assert not test["research_pass"]
                continue
            assert test["n"] == sum(f["test"] for f in test["folds"])
            assert (test["lagged_n"] == 0) == (test["lagged_gain_pp"] is None)
            if market == "us" and "options" in test["periods"]:
                assert test["lagged_n"] == 0 and not test["research_pass"]
            for f in test["folds"]:
                assert pd.Timestamp(f["last_maturity"]) < pd.Period(f["quarter"]).start_time
            assert test["errors"]["control"] - test["errors"]["estimate"] == pytest.approx(test["mean_gain_pp"])
            if test["research_pass"]:
                assert test["n"] >= 756 and test["adjusted"][0] > 0
