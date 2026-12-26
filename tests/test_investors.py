"""Source identities, forecasting time boundaries and missing-data behavior."""
from datetime import date, datetime, timezone
import json

import numpy as np
import pandas as pd
import pytest

from scripts import collect_investors as live
from scripts import study_investors as study
from src import investor_sources as sources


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
        live.read_one("tw-survey", asof, lambda _: b'href="cci/cci_1151222.pdf"')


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
    assert len(checks) == 43 and checks["tw-position"]["status"] == "failed"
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
