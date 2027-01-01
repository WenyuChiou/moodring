"""Regression checks for trading dates, contracts and signal timing."""
from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from src import behavior as source


def test_mini_uses_outrights_only_and_net_short_is_positive():
    positions = [{"Date": "20230103", "ContractCode": "小型臺指期貨", "Item": k,
                  "OpenInterest(Long)": "50", "OpenInterest(Short)": "70",
                  "OpenInterest(Net)": "-20"} for k in ("自營商", "投信", "外資及陸資")]
    futures = [{"Date": "20230103", "Contract": "MTX", "TradingSession": "一般",
                "ContractMonth(Week)": k, "OpenInterest": "100"}
               for k in ("202301", "202302", "202303", "202306", "202309", "202312", "202301W2")]
    futures[5]["OpenInterest"] = "0"
    extras = [dict(futures[0], TradingSession="盤後"),
              {**futures[0], "ContractMonth(Week)": "202301/202302"}]
    assert source.mini_positions(positions, futures+extras, official=True) == {date(2023, 1, 3): 10}
    for missing, invalid in ((positions[:-1], futures), (positions, futures[:3]), (positions, futures[1:]),
                            (positions, futures + futures[:1]), (positions * 2, futures),
                            (positions, [dict(row, OpenInterest="1") for row in futures])):
        with pytest.raises(ValueError):
            source.mini_positions(missing, invalid, official=True)


def _mini_books(day, delta=0):
    return [dict(date=day, futures_id="MTX", institutional_investors=group,
                 long_open_interest_balance_volume=10+delta, short_open_interest_balance_volume=20)
            for group in ("外資", "自營商", "投信")]


def test_mini_overlapping_windows_reconcile_once():
    from scripts.behavior_inputs import merge_mini_books
    grid = pd.to_datetime(["2018-01-02", "2018-01-03", "2018-01-04"])
    first, middle, last = [_mini_books(x.date().isoformat()) for x in grid]
    rows = merge_mini_books([(grid[:2], first+middle), (grid[1:], middle+last)], grid)
    assert len(rows) == 9
    assert {r["date"] for r in rows} == {x.date().isoformat() for x in grid}


@pytest.mark.parametrize("fault", ["truncated", "interior", "duplicate", "conflict", "foreign",
                                   "extra", "absent", "wrong_cell", "wrong_group",
                                   "equal_net", "wrong_type", "both_truncated"])
def test_mini_history_rejects_unreliable_coverage(fault):
    from scripts.behavior_inputs import merge_mini_books
    grid = pd.to_datetime(["2018-01-02", "2018-01-03", "2018-01-04", "2018-01-05"])
    a, b, c, d = [_mini_books(x.date().isoformat()) for x in grid]
    left, right = a+b+c, c+d
    if fault == "truncated":
        left = b+c
    if fault == "interior":
        left = a+c
    if fault == "duplicate":
        left += a[:1]
    if fault == "conflict":
        right = _mini_books("2018-01-04", 1)+d
    if fault == "equal_net":
        right[0] = dict(right[0], long_open_interest_balance_volume=11, short_open_interest_balance_volume=21)
    if fault == "wrong_type":
        left[0] = dict(left[0], short_open_interest_balance_volume=True)
    if fault == "both_truncated":
        with pytest.raises(ValueError):
            merge_mini_books([(grid[1:3], b+c), (grid[2:], right)], grid)
        return
    if fault == "foreign":
        right[-1] = dict(right[-1], futures_id="TX")
    if fault == "extra":
        left += d
    if fault == "absent":
        right = d
    if fault == "wrong_cell":
        left[0] = dict(left[0], long_open_interest_balance_volume=-1)
    if fault == "wrong_group":
        right[-1] = dict(right[-1], institutional_investors="未知")
    with pytest.raises(ValueError):
        merge_mini_books([(grid[:3], left), (grid[2:], right)], grid)


@pytest.mark.parametrize("days", [["2018-01-02"], ["2018-01-02", "2018-01-03", "2018-01-04"]])
def test_mini_history_rejects_wrong_denominator_dates(monkeypatch, days):
    from scripts import behavior_inputs as inputs
    grid = pd.to_datetime(["2018-01-02", "2018-01-03"])
    ranges = (("2018-01-01", "2018-01-03"),)
    monkeypatch.setattr(inputs, "BOOK_RANGES", ranges)
    monkeypatch.setattr(inputs, "FUTURE_RANGES", ranges)

    def raw(key):
        if "Daily" in key:
            rows = [dict(date=d) for d in days]
        else:
            rows = _mini_books("2018-01-02") + _mini_books("2018-01-03")
        return json.dumps(dict(status=200, data=rows))

    with pytest.raises(ValueError, match="futures dates"):
        inputs.mini_history(raw, grid)


def test_mini_rank_references_all_sessions_but_does_not_rewrite_original():
    from scripts import behavior_release as release
    day, stamp = "2024-06-05", "2024-06-05T20:09:11+00:00"
    key = "tw-mini"
    raw = dict(period=day, series=source.LABELS[key], value=21.43,
               received_at=stamp, receipts=[{"sha256": "e"*64}])
    health = {k: {"status": "failed"} for k in source.LABELS}
    health[key] = dict(status="current", event="new", period=day, checked_at=stamp)
    output = release.project({key: {day: [raw]}}, health)
    assert output["observations"][key]["percentile"] == 87
    assert output["mini_reference"] == release.MINI_REFERENCE
    assert set(output["observations"][key]) == {"percentile", "period", "checked"}
    assert release.load_study()["references"][key]["n"] == 2015
    reference = release.mini_reference()
    assert (reference["n"], reference["start"], reference["end"]) == (2605, "2016-01-04", "2026-09-10")
    with pytest.raises(ValueError):
        release.validate(dict(output, mini_reference="x"*64))
    with pytest.raises(ValueError):
        release.validate(dict(output, observations={}))
    with pytest.raises(ValueError):
        release.validate(dict(output, mini_reference=None))
    with pytest.raises(ValueError):
        release.validate(dict(output, new_field=True))
    assert release.validate({k: output[k] for k in ("study", "observations")}) == output["observations"]


def test_mini_reference_tampering_blocks_projection(tmp_path, monkeypatch):
    from scripts import behavior_release as release
    reports = tmp_path/"reports"
    reports.mkdir()
    blob = (release.ROOT/"reports/mini-reference.json").read_bytes().replace(b"\r\n", b"\n")
    path = reports/"mini-reference.json"
    path.write_bytes(blob.replace(b"\n", b"\r\n"))
    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.mini_reference()["n"] == 2605
    path.write_bytes(blob.replace(b"2605", b"2604"))
    with pytest.raises(ValueError, match="mini"):
        release.mini_reference()


def test_put_volume_and_open_interest_are_independently_reconciled():
    row = dict(Date="20230103", PutVolume=100, CallVolume=100, PutOI=25, CallOI=75,
               **{"PutCallVolumeRatio%": 100, "PutCallOIRatio%": 33.33})
    def parse(x):
        return source.put_gap(json.dumps([x]))[date(2023, 1, 3)]
    assert parse(row) == (50, 25)
    for field in ("PutVolume", "PutOI", "CallOI", "PutCallOIRatio%", "PutCallVolumeRatio%"):
        with pytest.raises(ValueError):
            parse({**row, field: 57})


def test_missing_turnover_invalidates_window_and_cannot_create_extreme_sentiment():
    ix = pd.bdate_range("2023-01-03", periods=11)
    a = dict.fromkeys(ix.date, 10)
    b = dict.fromkeys(ix.date, 30)
    del b[ix[5].date()]
    series = source.inverse_share(a, b, ix)
    assert series.iloc[4] == series.iloc[-1] == 75
    assert series.iloc[5:10].isna().all()
    margin = dict.fromkeys(b, (3, 5, 2, 30))
    result = source.financing(margin, ix)
    assert result.repay.iloc[4] == 70 and result.repay.iloc[5:10].isna().all()
    assert result.growth.iloc[-1:].isna().all()


def test_etf_relative_returns_and_invalid_quotes():
    ix = pd.bdate_range("2023-01-03", periods=22)
    q = pd.DataFrame(dict(high=12., low=8., close=11., volume=100.), index=ix)
    assert source.closing_pressure(q).iloc[-1] == .5
    q.loc[ix[-3], "high"] = 10
    assert pd.isna(source.closing_pressure(q).iloc[-1])
    x, y = pd.Series(100., index=ix), pd.Series(90., index=ix)
    x.iloc[-1] = 110.
    assert source.relative_return(x, y).iloc[-1] == pytest.approx(100*np.log(1.1))
    y.iloc[6] = np.nan
    assert source.relative_return(x, y).isna().all()



def test_taiwan_closed_day_placeholders_are_not_quotes(tmp_path):
    from scripts.behavior_inputs import sessions, taiwan_execution
    ix = sessions("tw", pd.Timestamp("2016-07-07"), pd.Timestamp("2016-07-11"))
    assert list(ix.strftime("%Y-%m-%d")) == ["2016-07-07", "2016-07-11"]
    p = tmp_path/"0050.TW.csv"
    def save(volume):
        p.write_text(f"date,close,adj,volume\n2016-07-07,20,20,50\n2016-07-08,20,20,{volume}\n2016-07-11,21,21,0\n")
    save(0)
    amounts = pd.Series(500, index=ix)
    valid = taiwan_execution(tmp_path, amounts)
    assert valid.index.equals(ix) and valid.iloc[0] == 20 and pd.isna(valid.iloc[-1])
    save(5)
    with pytest.raises(ValueError):
        taiwan_execution(tmp_path, amounts)


def test_taiwan_research_includes_verified_traded_saturdays():
    from scripts.behavior_inputs import sessions
    ix = sessions("tw")
    assert len(ix) == 2605 and sum(ix.weekday == 5) == 8
    assert pd.Timestamp("2018-12-22") in ix and pd.Timestamp("2018-12-29") not in ix


def test_unreported_source_day_stays_missing_and_delayed_observation_expires():
    from scripts.study_behavior import lagged
    grid = pd.to_datetime(["2022-03-01", "2022-03-02", "2022-03-03", "2022-03-20"])
    data = pd.DataFrame({"a": [20., np.nan, 10.]}, index=grid[:3])
    ordinary = lagged(grid, data, False)
    assert ordinary.a.iloc[1] == 20 and pd.isna(ordinary.a.iloc[2])
    late = lagged(grid, data, True)
    assert late.a.iloc[2] == 20 and pd.isna(late.a.iloc[-1])


def test_paths_have_consistent_nested_tails_and_median_in_return_space():
    from scripts.study_behavior import paths
    x = pd.DataFrame(dict(scale=[.01]*4, min_move=np.log([.8, .91, .95, 1.02]),
                          end_move=np.log([.8, .91, 1.03, 1.1])))
    z = pd.DataFrame(dict(scale=[.01, .02]))
    assert paths(x, z, "terminal")[0] == pytest.approx(-3)
    assert paths(x, z, "risk")[0] == .75
    assert paths(x, z, "severe")[0] == .25
    assert (paths(x, z, "risk") >= paths(x, z, "severe")).all()


def test_costed_windows_differ_from_continuous_holding():
    from scripts.behavior_results import execution
    ix = pd.bdate_range("2022-05-02", periods=43)
    q = pd.Series(100., index=ix)
    q.iloc[-1] = 110.
    rows = pd.DataFrame(dict(entry=ix[[1, 22]], maturity=ix[[21, 42]], position_id=[0, 21],
                             estimate=[0., 1.], control=[0., 0.]))
    result = execution(rows, q, 30, None, local=True)
    assert result["median_wealth"]["hold"] == pytest.approx(1.097)
    assert result["median_wealth"]["windows"] == pytest.approx(.997*1.097)
    assert result["median_trades"] == 1 and result["beat_windows"] == 1
    assert result["beat_hold"] == 0 and result["beat_all"] == 0


def test_later_labels_cannot_change_forecasts_or_training_cutoff():
    from scripts.study_behavior import build, walk
    import json
    from scripts.study_investors import ROOT
    ix = pd.bdate_range("2004-01-01", "2008-07-01")
    df = pd.DataFrame({"close": 100 + np.arange(len(ix))*.02 + 10*np.sin(np.arange(len(ix))*.3)}, index=ix)
    config = json.loads((ROOT/"data/calibration_params.json").read_bytes())["tw"]
    panel = build("tw", df, None, config, True)
    panel["period"] = pd.NaT
    before, folds = walk(panel, "paths", "terminal", True)
    panel.loc[panel.maturity >= "2008-01-01", ["terminal_20d", "end_move"]] += .3
    after, _ = walk(panel, "paths", "terminal", True)
    assert folds[0]["last_label"] < "2008-01-01"
    cols = ["estimate", "control", "naive"]
    pd.testing.assert_frame_equal(before.loc[:"2008-03", cols], after.loc[:"2008-03", cols])



def cot_record(day="2026-12-21"):
    return dict(cftc_contract_market_code="13874A", futonly_or_combined="FutOnly",
                contract_market_name="E-MINI S&P 500", open_interest_all=200,
                report_date_as_yyyy_mm_dd=day+"T00:00:00.000",
                nonrept_positions_long_all=80, nonrept_positions_short_all=40,
                tot_rept_positions_long_all=120, tot_rept_positions_short=160)


def test_cftc_futures_only_both_sides_reconcile_and_no_weekday_assumption():
    rows = [cot_record(), cot_record("2026-12-16")]
    assert source.cot_positions(json.dumps(rows)) == {date(2026, 12, 21): 20, date(2026, 12, 16): 20}
    for bad in (dict(tot_rept_positions_short=159), dict(futonly_or_combined="Combined"),
                dict(cftc_contract_market_code="13874+"), dict(open_interest_all=0)):
        with pytest.raises(ValueError):
            source.cot_positions(json.dumps([{**cot_record(), **bad}]))
    with pytest.raises(ValueError):
        source.us_market("small", date(2026, 12, 20), lambda _: json.dumps(rows))


def test_backlogs_and_weekly_lag_do_not_extend_lifetime():
    from scripts.behavior_inputs import disclosures
    from scripts.study_behavior import lagged
    days = pd.date_range("2016-01-05", "2026-09-08", freq="W-TUE")
    raw = json.dumps([cot_record(str(d.date())) for d in days])
    df = disclosures(raw).to_frame()
    for d in ("2019-02-12", "2023-02-21", "2025-10-21"):
        assert pd.isna(df.at[d, "small"])
    ix = pd.bdate_range("2025-09-20", "2026-01-31")
    p = lagged(ix, df, False, weekly=True)
    late = lagged(ix, df, True, weekly=True)
    assert p.loc["2025-11", "small"].isna().all()
    assert pd.isna(late.loc["2025-12-31", "small"])
    assert (late.index.to_series()-late.period).dt.days.dropna().between(7, 14).all()


def test_term_requires_matching_sessions_and_valid_ranges():
    ix = pd.bdate_range("2025-09-02", periods=2)
    def get(url):
        rows = "DATE,OPEN,HIGH,LOW,CLOSE\n09/02/2025,15,19,10,12\n"
        if "VIX9D" in url:
            rows += "09/03/2025,12,15,8,12\n"
        return rows.encode()
    term = source.us_option_series("term", ix, get)
    assert term.iloc[0] == 0 and pd.isna(term.iloc[1])
    with pytest.raises(ValueError):
        source.option_closes(get("").replace(b"10,12", b"10,50"), "VIX", ix)
    with pytest.raises(ValueError):
        source.option_closes(get(""), "VVIX", ix)



def test_only_documented_empty_japan_holiday_can_be_excluded(tmp_path, monkeypatch):
    from scripts import behavior_inputs as inp
    import json
    reports = tmp_path/"reports"
    reports.mkdir()
    (reports/"investor-study.json").write_text(json.dumps({"markets": {"jp": {"price_sha256": "pin"}}}))
    monkeypatch.setattr(inp, "ROOT", tmp_path)
    monkeypatch.setattr(inp, "digest", lambda _: "pin")
    grid = pd.to_datetime(["2018-07-13", "2018-07-17"])
    monkeypatch.setattr(inp, "sessions", lambda market: grid)
    rows = [(date(2018, 7, 13), 22597.35, 20), (date(2018, 7, 16), 22597.35, None),
            (date(2018, 7, 17), 22697.36, 25)]
    monkeypatch.setattr(inp, "read_prices", lambda _: rows)
    assert inp.prices("jp", tmp_path, tmp_path).index.equals(grid)
    rows[1] = (date(2018, 7, 16), 22597.35, 4)
    with pytest.raises(ValueError):
        inp.prices("jp", tmp_path, tmp_path)
    rows[1] = (date(2018, 7, 16), 22000, None)
    with pytest.raises(ValueError):
        inp.prices("jp", tmp_path, tmp_path)


def test_mini_settlement_does_not_dilute_residual_with_retired_contracts():
    positions = [{"Date": "20260819", "ContractCode": "小型臺指期貨", "Item": k,
                  "OpenInterest(Long)": "50", "OpenInterest(Short)": "70",
                  "OpenInterest(Net)": "-20"} for k in ("自營商", "投信", "外資及陸資")]
    futures = [{"Date": "20260819", "Contract": "MTX", "TradingSession": "一般",
                "ContractMonth(Week)": k, "OpenInterest": "100"}
               for k in ("202608", "202608W4", "202609", "202610", "202612", "202703", "202706")]
    assert source.mini_positions(positions, futures, official=True)[date(2026, 8, 19)] == 10


def test_expiring_option_turnover_counts_but_positions_leave_the_book():
    rows = []
    for contract in ("202612W4", "202701"):
        for session in ("position", "after_market"):
            for side in ("put", "call"):
                rows.append(dict(date="2026-12-23", option_id="TXO", contract_date=contract,
                                 strike_price=36000, trading_session=session, call_put=side,
                                 volume=3 if side=="put" and contract=="202612W4" else 1,
                                 open_interest=0 if session=="after_market" else
                                 (50 if side=="put" and contract=="202612W4" else 10)))
    volume, gap = source.option_book(rows, date(2026, 12, 23))
    assert volume == pytest.approx(200/3)
    assert gap == pytest.approx(200/3-50)
    with pytest.raises(ValueError):
        source.option_book(rows[:-1], date(2026, 12, 23))
    with pytest.raises(ValueError):
        source.option_book(rows + rows[:1], date(2026, 12, 23))



def test_backup_rejects_missing_complete_option_pairs_and_conflicting_quotes():
    day = date(2026, 12, 24)
    rows, official = [], []
    for session in ("position", "after_market"):
        for strike in range(30000, 45100, 50):
            for side in ("put", "call"):
                volume = 5 if side == "call" and strike == 30000 else 2
                regular = session == "position"
                rows.append(dict(date=day.isoformat(), option_id="TXO", contract_date="202701",
                                 strike_price=strike, trading_session=session, call_put=side,
                                 volume=volume, open_interest=1 if regular else 0))
                official.append({"Date": "20261224", "Contract": "TXO", "ContractMonth(Week)": "202701",
                                 "TradingSession": "一般" if regular else "盤後", "StrikePrice": str(strike),
                                 "CallPut": "買權" if side == "call" else "賣權", "Volume": str(volume),
                                 "OpenInterest": "1" if regular else "-"})
    def read(book, report):
        def get(url):
            if url.endswith("/DailyMarketReportOpt"):
                return json.dumps(report).encode()
            return json.dumps(dict(status=200, data=book)).encode()
        return source.option_backup(get, day)

    assert read(rows, official[::-1]) == source.option_book(rows, day)
    for book, report in ((rows[2:], official), (rows, official[2:]),
                         (rows, [dict(official[0], Volume="22"), *official[1:]]),
                         (rows, [dict(official[0], Date="20261223"), *official[1:]]),
                         (rows, [dict(official[0], OpenInterest="5"), *official[1:]])):
        with pytest.raises(ValueError):
            read(book, report)


def test_legacy_option_volume_has_same_dated_book_backup(monkeypatch):
    from scripts import collect_investors
    day = date(2026, 12, 24)
    def unavailable(url):
        raise ValueError("HTTP 403")
    def backup(get, expected):
        assert expected == day
        return 55., 10.
    monkeypatch.setattr(source, "option_backup", backup)
    assert collect_investors.series("tw-options", day, unavailable) == {day: 55.}


def test_manual_collection_uses_completed_day():
    from datetime import datetime, timezone
    early = datetime(2026, 12, 24, 14, tzinfo=timezone.utc)
    assert source.collection_day("tw-puts", early) == early.date()
    assert source.collection_day("tw-close", early) == date(2026, 12, 23)
    assert source.collection_day("us-term", early.replace(hour=22)) == early.date()


def test_contract_listing_rule_changes_after_june_2018_settlement():
    positions = {k: (1, 3) for k in ("投信", "自營商", "外資")}
    amounts = dict.fromkeys(["201806", "201807", "201809", "201812", "201903"], 100)
    assert source._residual(positions, amounts, date(2018, 6, 20)) == 1.5
    with pytest.raises(ValueError):
        source._residual(positions, amounts, date(2018, 7, 2))


def test_behavior_summary_preserves_paired_costs_and_alerts():
    from scripts.behavior_release import evidence, load_study
    full = load_study()
    shown = evidence()
    assert set(shown) == {"tw", "us", "jp", "kr", "eu"}
    assert sum(len(v) for v in shown.values()) == 28
    for market, proposals in shown.items():
        for kind, targets in proposals.items():
            assert set(targets) == {"terminal", "risk", "severe"}
            for target, row in targets.items():
                original = full["markets"][market][kind][target]
                assert row["model"] == original["loss"]["estimate"]
                assert row["control"] == original["loss"]["control"]
                assert row["naive"] == original["loss"]["naive"]
                assert not row["research_pass"] and not row["trade_pass"]
                if target != "terminal":
                    for a in row["alerts"]:
                        assert a["hits"] + a["missed"] == row["events"]
                        assert a["hits"] + a["false_alarms"] == a["alerts"]
                assert set(row["etf"]) == ({"0050", "EWT"} if market == "tw" else {source.ETFS[market]})
                for ticker, rates in row["etf"].items():
                    assert set(rates) == ({"10", "30", "60"} if ticker == "0050" else {"10", "30"})
                    for rate, data in rates.items():
                        actual = original["etf"][ticker][rate]
                        assert data["model"] == pytest.approx(actual["mean_net_pp"]["model"], abs=5.1e-7)
                        assert data["hold"] == actual["beat_hold"]
                        assert data["all"] == actual["beat_all"]
                        assert 0 <= data["all"] <= data["hold"] <= data["phases"] == 21


def test_0050_repairs_only_execution_and_keeps_first_release():
    from scripts.behavior_release import evidence, load_study

    report = load_study()
    seen = 0
    for market, proposals in evidence().items():
        for kind, targets in proposals.items():
            for target, row in targets.items():
                if market != "tw":
                    assert "replay" not in row
                    continue
                seen += 1
                replay = row["replay"]
                assert set(replay) == {"blocked", "deferred", "rates"}
                assert replay["blocked"] == replay["deferred"] == 5
                assert replay["rates"].keys() == row["etf"]["0050"].keys()
                for bp, pair in replay["rates"].items():
                    assert row["etf"]["0050"][bp]["missing"] == 12
                    assert set(pair) == {"skip", "resume"}
                    for run in pair.values():
                        assert set(run) == {"hold", "all", "control", "model", "windows"}
                        assert 0 <= run["all"] <= run["hold"] <= 21
                        assert run["all"] < 11
                        assert all(np.isfinite(run[k]) for k in ("control", "model", "windows"))
                assert row["n"] == report["markets"][market][kind][target]["n"]
    assert seen == 24
    mini = evidence()["tw"]["mini"]["terminal"]
    assert mini["etf"]["0050"]["30"]["model"] == 1.788001
    assert mini["replay"]["rates"]["30"]["skip"]["model"] == 1.779653
    assert mini["replay"]["rates"]["30"]["resume"]["model"] == 1.783128


def test_corrupt_0050_summary_blocks_publication_but_keeps_rank_source(tmp_path, monkeypatch):
    from scripts import behavior_release as release

    reports = tmp_path / "reports"
    reports.mkdir()
    for name in ("behavior-study.json", "behavior-0050.json", "0050-distributions.json"):
        raw = (release.ROOT / "reports" / name).read_bytes()
        (reports / name).write_bytes(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    original = release.evidence()
    monkeypatch.setattr(release, "ROOT", tmp_path)
    assert release.evidence() == original
    (reports / "behavior-0050.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="0050"):
        release.evidence()
    assert release.load_study()["references"]


def test_replay_rejects_misplaced_or_mislabeled_0050_results(monkeypatch):
    from hashlib import sha256
    from scripts import behavior_release as release

    raw = (release.ROOT / "reports/behavior-0050.json").read_bytes()
    for error in ("study", "n", "lost rate", "impossible wins", "unexpected field"):
        report = json.loads(raw)
        case = report["cases"]["mini"]["terminal"]
        if error == "study":
            report["study"] = "wrong"
        elif error == "n":
            case["n"] -= 1
        elif error == "lost rate":
            del case["rates"]["60"]
        elif error == "impossible wins":
            case["rates"]["10"]["skip"].update(hold=2, all=3)
        else:
            case["rates"]["30"]["resume"]["notes"] = "private"
        data = json.dumps(report).encode()
        with monkeypatch.context() as patch:
            patch.setattr(release, "REPLAY", sha256(data).hexdigest())
            original = release.Path.read_bytes
            patch.setattr(release.Path, "read_bytes", lambda p: data if p.name == "behavior-0050.json" else original(p))
            with pytest.raises(ValueError, match="0050"):
                release.evidence()


def test_0050_uses_verified_cash_events_and_unadjusted_quotes():
    from scripts.replay_0050 import distribution_adjusted, distributions

    payments = distributions()
    assert len(payments) == 21 and "2022-08-02" not in payments
    assert payments["2022-07-18"] == "1.8"
    days = pd.to_datetime(["2022-07-15", "2022-07-18", "2022-08-01", "2022-08-02"])
    raw = pd.Series([115.50, 114.20, 117.65, 115.55], index=days)
    adjusted = distribution_adjusted(raw, {"2022-07-18": "1.8"})
    assert adjusted.iloc[1] / adjusted.iloc[0] == pytest.approx(114.20 / (115.50 - 1.80))
    assert adjusted.iloc[3] / adjusted.iloc[2] == pytest.approx(115.55 / 117.65)
    # The archived adjusted feed had implied an extra TWD 0.23 payment here.
    assert abs(adjusted.iloc[3] / adjusted.iloc[2] - 25.988922119140625 / 26.409511566162109) > .0019


def test_0050_distribution_scale_around_split_preserves_closed_sessions():
    from scripts.replay_0050 import HALT, REOPEN, distribution_adjusted

    grid = pd.DatetimeIndex(["2025-06-10", *HALT, REOPEN, "2025-07-21"])
    raw = pd.Series([200., *([np.nan] * 5), 50., 49.64], index=grid)
    adjusted = distribution_adjusted(raw, {"2025-07-21": "0.36"})
    assert adjusted[adjusted.isna()].index.equals(HALT)
    assert adjusted.dropna().nunique() == 1
    assert distribution_adjusted(raw.iloc[:-1], {}).equals(adjusted.iloc[:-1])


@pytest.mark.parametrize("error", ["halt", "missing", "too_big", "early", "off_grid", "nonfinite", "half_tick"])
def test_0050_rejects_invalid_distribution_or_missing_unadjusted_close(error):
    from scripts.replay_0050 import HALT, REOPEN, distribution_adjusted

    dates = pd.DatetimeIndex(["2025-06-10", *HALT, REOPEN, "2025-07-21"])
    raw = pd.Series([200., *([np.nan] * 5), 50., 49.64], index=dates)
    events = {"2025-07-21": "0.36"}
    if error == "halt":
        events["2025-06-11"] = "0.50"
    if error == "missing":
        raw.iloc[-2] = np.nan
    if error == "too_big":
        events["2025-07-21"] = "50"
    if error == "early":
        events["2025-06-10"] = "1"
    if error == "off_grid":
        events["2025-07-20"] = "0.30"
    if error == "nonfinite":
        events["2025-07-21"] = "NaN"
    if error == "half_tick":
        raw.iloc[-1] = 49.635
    with pytest.raises(ValueError, match="0050"):
        distribution_adjusted(raw, events)


def test_0050_cash_record_tampering_blocks_release(tmp_path, monkeypatch):
    from scripts import behavior_release as release

    reports = tmp_path / "reports"
    reports.mkdir()
    for name in ("behavior-study.json", "behavior-0050.json"):
        (reports / name).write_bytes((release.ROOT / "reports" / name).read_bytes())
    (reports / "0050-distributions.json").write_bytes(b"{}")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="0050"):
        release.evidence()
    assert release.load_study()["references"]


def test_0050_halt_retains_cash_and_defers_only_the_exit():
    from scripts.replay_0050 import HALT, REOPEN, settle, summarize

    # Each offset has one ordinary window, a blocked entry and a delayed exit.
    start, end = pd.to_datetime(["2024-01-02", "2024-01-30"])
    prices = pd.Series([100., 100., 100., np.nan, 110., 100.],
                       index=[start, end, pd.Timestamp("2025-05-15"), HALT[0], REOPEN, pd.Timestamp("2025-07-10")])
    f = pd.DataFrame([
        (i, a, b, .31, .30)
        for a, b in ((start, end), (prices.index[2], HALT[0]), (HALT[0], prices.index[-1]))
        for i in range(21)
    ], columns=["position_id", "entry", "maturity", "estimate", "control"])
    direct = summarize(settle(f, prices, resume=False), "30", None)
    actual = summarize(settle(f, prices, resume=True), "30", None)
    assert direct["model"] == -.30
    assert actual["model"] == actual["windows"] == round((-.30 + 9.70 + 0) / 3, 6)
    assert actual["control"] == 0  # Strictly above the round-trip cost.
    assert actual["hold"] == actual["all"] == 0
    with pytest.raises(ValueError, match="unexplained"):
        settle(f, prices.drop(REOPEN), resume=True)
    with pytest.raises(ValueError, match="overlapping"):
        settle(pd.concat([f, f.iloc[[0]]]), prices, resume=True)


def test_0050_calendar_keeps_halt_gaps_and_rejects_other_missing_quotes(tmp_path, monkeypatch):
    from scripts import replay_0050 as replay

    grid = pd.date_range("2016-01-01", "2026-09-10")
    monkeypatch.setattr(replay, "sessions", lambda _: grid)
    path = tmp_path / "daily.csv"
    tape = pd.DataFrame(dict(adjusted=100., initial_adjusted=100., source="original"), index=grid)
    tape.loc[replay.HALT] = [np.nan, np.nan, "suspended"]
    tape.loc[replay.RESTORED, "source"] = "TWSE_FinMind_adjusted"
    tape.loc[replay.CONFLICTS, ["adjusted", "source"]] = [101., "official_close_reconciled"]
    tape["close"] = tape.adjusted
    tape.to_csv(path, index_label="date")
    prior, corrected = replay.quotes(path)
    assert prior.isna().sum() == 16
    assert corrected[corrected.isna()].index.equals(replay.HALT)
    for day, value in ((replay.HALT[0], 100), (replay.REOPEN, np.nan), (grid[0], -1)):
        altered = tape.copy()
        altered.loc[day, "adjusted"] = value
        altered.to_csv(path, index_label="date")
        with pytest.raises(ValueError, match="0050"):
            replay.quotes(path)


def test_0050_forecasts_keep_exact_t_plus_one_and_twenty_days(tmp_path):
    from scripts.replay_0050 import orders

    days = pd.bdate_range("2024-01-02", periods=25)
    ref = dict(n=1, start="2024-01-02", end="2024-01-02")
    data = dict(signal=days[0], entry=days[1], maturity=days[21], position_id=0, estimate=.25, control=.10)
    path = tmp_path / "forecast.csv"
    pd.DataFrame([data]).to_csv(path, index=False)
    assert len(orders(path, ref, days, "risk")) == 1
    for k, v in (("entry", days[0]), ("position_id", 1), ("maturity", days[20]), ("estimate", 1.01)):
        pd.DataFrame([{**data, k: v}]).to_csv(path, index=False)
        with pytest.raises(ValueError, match="dates"):
            orders(path, ref, days, "risk")


def test_changed_report_cannot_reach_dashboard(tmp_path, monkeypatch):
    from scripts import behavior_release as release
    monkeypatch.setattr(release, "ROOT", tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "behavior-study.json").write_text("{}")
    with pytest.raises(ValueError, match="unverified"):
        release.evidence()


def test_live_rank_excludes_failed_and_private_data():
    from scripts import behavior_release as release
    key = "tw-mini"
    day, stamp = "2024-06-05", "2024-06-05T20:09:11+00:00"
    private = dict(period=day, series=source.LABELS[key], value=9.9, received_at=stamp,
                   receipts=[{"url": "private", "sha256": "f"*64}])
    ledger = {key: {day: [private]}}
    health = {k: {"status": "failed"} for k in source.LABELS}
    assert release.project(ledger, health)["observations"] == {}
    health[key] = dict(status="current", event="unchanged", period=day, checked_at=stamp)
    output = release.project(ledger, health)
    public = output["observations"][key]
    assert set(public) == {"percentile", "period", "checked"}
    assert 0 <= public["percentile"] <= 99 and "private" not in json.dumps(output)
    private["received_at"] = "2024-06-05T20:09:12+00:00"
    with pytest.raises(ValueError, match="invalid behavioral"):
        release.project(ledger, health)
    ledger[key]["2024-06-06"] = [private]
    with pytest.raises(ValueError, match="regression"):
        release.project(ledger, health)


def test_expired_rank_isolated_and_malformed_payload_never_published(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from scripts import behavior_release as release
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def test_row(hours=0, days=0):
        stamp = now - timedelta(hours=hours)
        return dict(period=(stamp.date()-timedelta(days=days)).isoformat(),
                    checked=stamp.isoformat(), percentile=0)

    path = tmp_path / "observations.json"
    monkeypatch.setenv("MOODRING_OBSERVATIONS", str(path))

    def check(items, study=release.STUDY):
        path.write_text(json.dumps(dict(study=study, observations=items)), encoding="utf-8")
        return release.optional_observations()

    valid = {"tw-mini": test_row(), "us-small": test_row(days=9)}
    assert check({**valid, "kr-close": test_row(hours=37), "us-breadth": test_row(hours=25, days=7)}) == valid
    assert check(valid, "old") == {}
    assert check({"foreign": test_row()}) == {}
    for item in [test_row(-1), test_row(days=8), test_row(days=-1), None, {}, dict(test_row(), raw=11),
                 dict(test_row(), percentile=True), dict(test_row(), percentile=-1),
                 dict(test_row(), percentile=100), dict(test_row(), checked="2020-01-01")]:
        assert check({**valid, "tw-repay": item}) == {}
    for broken in (b"not json", b" " * 8193, b"\xff"):
        path.write_bytes(broken)
        assert release.optional_observations() == {}


def _lagged_quotes(monkeypatch, key="us-term", day=date(2025, 7, 9)):
    from scripts import collect_investors as live
    monkeypatch.setattr(live, "KEYS", (key,))
    ix = source._days("NYSE", day + pd.Timedelta(days=1), 253)
    bars = ix.tz_localize("America/New_York") + pd.Timedelta(hours=9, minutes=30)
    stamp = (ix[-1] + pd.Timedelta(hours=16, minutes=15)).tz_localize("America/New_York")
    clock = stamp.tz_convert("UTC").replace(hour=22, minute=50).to_pydatetime()
    quotes, files = {}, {}
    for sym, price in (("VIX9D", 15), ("VIX3M", 18), ("VVIX", 80)):
        header = "DATE,VVIX\n" if sym == "VVIX" else "DATE,OPEN,HIGH,LOW,CLOSE\n"
        tail = str(price) if sym == "VVIX" else f"{price},22,12,{price}"
        files[sym] = header + "".join(f"{t:%m/%d/%Y},{tail}\n" for t in ix[:-1])
        meta = dict(symbol="^"+sym, currency="USD", instrumentType="INDEX", dataGranularity="1d",
                    exchangeName="WCB", exchangeTimezoneName="America/New_York", priceHint=2,
                    range="2y", regularMarketPrice=price, regularMarketTime=int(stamp.timestamp()))
        quotes[sym] = dict(meta=meta, timestamp=[int(t.timestamp()) for t in bars],
                           indicators=dict(quote=[dict(low=[price-1]*253, high=[price+1]*253,
                                                       open=[price]*253, close=[price]*253)]))

    def fetch(url):
        for sym in files:
            if url == source.CBOE.format(sym):
                return files[sym].encode()
            if url == source.chart_url("%5E"+sym).replace("range=6mo", "range=2y"):
                return json.dumps(dict(chart=dict(result=[quotes[sym]], error=None))).encode()
        raise AssertionError(url)

    def run(ledger, now=clock, wrap=lambda f: f):
        return live.refresh(ledger, wrap(fetch), now if callable(now) else lambda: now)[key]
    return run, files, quotes, clock


@pytest.mark.parametrize("key,expected", [("us-term", 15/18), ("us-convexity", 80)])
def test_verified_lag_is_only_provisional_until_identical_official_receipt(monkeypatch, key, expected):
    from scripts import behavior_release as release
    run, files, _, now = _lagged_quotes(monkeypatch, key)
    ledger, day = {}, "2025-07-09"
    check = run(ledger)
    assert (check["status"], check["event"], check["fallback"]) == ("current", "new", "Yahoo provisional")
    first, = ledger[key][day]
    assert first["value"] == pytest.approx(np.log(expected))
    assert len(first["receipts"]) == (4 if key == "us-term" else 2)
    assert first["provisional"] == "yahoo" and first["received_at"] == now.isoformat()
    assert run(ledger)["event"] == "unchanged"
    health = {k: {"status": "failed"} for k in source.LABELS}
    health[key] = check
    rank = release.project(ledger, health)["observations"][key]
    assert set(rank) == {"period", "checked", "percentile", "provisional"}
    assert rank["provisional"] == "yahoo"
    delayed = files.copy()
    for sym in files:
        files[sym] += files[sym].splitlines()[-1].replace("07/08", "07/09") + "\n"
    updated = now + pd.Timedelta(minutes=5)
    health[key] = run(ledger, updated)
    assert health[key]["event"] == "revision" and health[key]["fallback"] is None
    assert len(ledger[key][day]) == 2 and ledger[key][day][0] == first
    assert ledger[key][day][-1]["received_at"] == updated.isoformat()
    assert "provisional" not in release.project(ledger, health)["observations"][key]
    assert run(ledger, updated)["event"] == "unchanged"
    files.update(delayed)
    assert run(ledger, updated)["status"] == "failed"
    assert len(ledger[key][day]) == 2 and "provisional" not in ledger[key][day][-1]


def test_lag_confirms_yesterday_before_appending_new_session(monkeypatch):
    key, day = "us-convexity", "2025-07-09"
    run, files, _, now = _lagged_quotes(monkeypatch, key)
    ledger = {}
    assert run(ledger)["event"] == "new"
    files["VVIX"] += "07/09/2025,81\n07/10/2025,82\n"
    later = now + pd.Timedelta(days=1)
    assert run(ledger, later)["event"] == "new"
    older, correction = ledger[key][day]
    assert older["received_at"] == now.isoformat() and correction["received_at"] == later.isoformat()
    assert "provisional" in older and "provisional" not in correction
    assert correction["value"] == pytest.approx(np.log(81))
    assert ledger[key]["2025-07-10"][0]["value"] == pytest.approx(np.log(82))
    assert run(ledger, later)["event"] == "unchanged"


@pytest.mark.parametrize("fault", ["exchange", "timestamp", "wrong-day", "prior", "conflict", "both-stale",
                                   "malformed", "future", "range", "nan", "late", "gap", "cent", "preclose"])
def test_lag_rejects_wrong_source_or_unverified_sessions(monkeypatch, fault):
    run, files, quotes, now = _lagged_quotes(monkeypatch)
    row = quotes["VIX9D"]
    data = row["indicators"]["quote"][0]
    if fault == "exchange":
        row["meta"]["exchangeName"] = "CXI"
    elif fault == "timestamp":
        row["timestamp"][-1] -= 60
    elif fault == "wrong-day":
        row["meta"]["regularMarketTime"] -= 86400
    elif fault == "prior":
        data["close"][0] += 0.01
    elif fault == "conflict":
        files["VIX9D"] += "07/09/2025,15,20,13,16\n"
    elif fault == "both-stale":
        files["VIX3M"] = files["VIX3M"].rsplit("\n", 2)[0]+"\n"
    elif fault == "malformed":
        files["VIX9D"] += "07/09/2025,15,20,13,\n"
    elif fault == "future":
        files["VIX9D"] += "07/10/2025,15,20,13,15\n"
    elif fault == "range":
        data["high"][-1] = 14
    elif fault == "nan":
        data["close"][-1] = None
    elif fault == "late":
        now += pd.Timedelta(days=2)
    elif fault == "gap":
        files["VIX9D"] = files["VIX9D"].replace(files["VIX9D"].splitlines()[101]+"\n", "")
    elif fault == "cent":
        row["meta"]["regularMarketPrice"] = data["close"][-1] = 15.003
    else:
        row["meta"]["regularMarketTime"] -= 920
    ledger = {}
    assert run(ledger, now)["status"] == "failed" and not ledger


def test_lag_public_marker_is_restricted_to_two_series():
    from scripts import behavior_release as release
    row = dict(checked="2025-07-09T22:50:00+00:00", percentile=6, period="2025-07-09", provisional="yahoo")
    for key, item in [("us-term", row), ("us-convexity", row)]:
        assert release.validate(dict(study=release.STUDY, observations={key: item})) == {key: item}
    for key, item in [("us-breadth", row), ("us-term", dict(row, provisional=True)),
                      ("us-term", dict(row, provisional=None)), ("us-term", dict(row, url="private"))]:
        with pytest.raises(ValueError):
            release.validate(dict(study=release.STUDY, observations={key: item}))


def test_lag_keeps_official_correction_even_when_new_quote_is_missing(monkeypatch):
    from scripts import behavior_release as release
    key = "us-convexity"
    run, files, quotes, now = _lagged_quotes(monkeypatch, key)
    ledger = {}
    assert run(ledger)["event"] == "new"
    files["VVIX"] += "07/09/2025,81\n"
    quotes["VVIX"]["meta"]["symbol"] = "^WRONG"
    later = now + pd.Timedelta(days=1)
    check = run(ledger, later)
    assert check["status"] == "failed" and check["event"] == "revision" and check["error"]
    health = {k: {"status": "failed"} for k in source.LABELS}
    health[key] = check
    assert release.project(ledger, health)["observations"] == {}
    first, official = ledger[key]["2025-07-09"]
    assert first["provisional"] == "yahoo" and first["received_at"] == now.isoformat()
    assert official["received_at"] == later.isoformat() and official["value"] == pytest.approx(np.log(81))
    assert "provisional" not in official and len(official["receipts"]) == 1
    assert run(ledger, later)["event"] == "failed"
    assert len(ledger[key]["2025-07-09"]) == 2 and "2025-07-10" not in ledger[key]


def test_lag_receipt_must_agree_with_public_marker(monkeypatch):
    from scripts import behavior_release as release
    key = "us-term"
    run, _, _, _ = _lagged_quotes(monkeypatch, key)
    ledger = {}
    health = {k: {"status": "failed"} for k in source.LABELS}
    health[key] = run(ledger)
    item = ledger[key]["2025-07-09"][0]
    item["receipts"][0]["sha256"] = "unverified"
    with pytest.raises(ValueError):
        release.project(ledger, health)
    item["receipts"][0]["sha256"] = "1"*64
    health[key]["fallback"] = None
    with pytest.raises(ValueError):
        release.project(ledger, health)
    health[key]["fallback"] = "Yahoo provisional"
    item["receipts"].pop()
    with pytest.raises(ValueError):
        release.project(ledger, health)


def test_lag_checks_do_not_block_official_close_on_older_bad_bar(monkeypatch):
    run, files, quotes, _ = _lagged_quotes(monkeypatch)
    files["VIX9D"] = files["VIX9D"].replace("15,22,12,15", "15,10,12,15", 1)
    files["VIX9D"] += "07/09/2025,15,22,12,16\n"
    files["VIX3M"] += "07/09/2025,18,22,12,19\n"
    quotes.clear()
    ledger = {}
    result = run(ledger)
    assert result["event"] == "new" and result["fallback"] is None
    assert ledger["us-term"]["2025-07-09"][0]["value"] == pytest.approx(np.log(16/19))


def test_lag_refuses_early_close_and_retains_official(monkeypatch):
    key = "us-convexity"
    run, files, _, _ = _lagged_quotes(monkeypatch, key, date(2025, 7, 3))
    ledger = {}
    assert run(ledger)["status"] == "failed" and not ledger
    files["VVIX"] += "07/03/2025,80\n"
    assert run(ledger)["status"] == "current"
    assert "provisional" not in ledger[key]["2025-07-03"][0]


def test_lag_correction_survives_malformed_new_day(monkeypatch):
    key = "us-convexity"
    run, files, _, now = _lagged_quotes(monkeypatch, key)
    ledger = {}
    assert run(ledger)["event"] == "new"
    files["VVIX"] += "07/09/2025,79\n07/10/2025,invalid\n"
    check = run(ledger, now + pd.Timedelta(days=1))
    assert check["status"] == "failed" and check["event"] == "revision"
    assert ledger[key]["2025-07-09"][-1]["value"] == pytest.approx(np.log(79))
    assert "2025-07-10" not in ledger[key]


@pytest.mark.parametrize("revision,still_late", [(False, False), (True, False), (False, True), (True, True)])
def test_lag_preserves_first_confirmation_across_transient_retry(monkeypatch, revision, still_late):
    from scripts import collect_investors as live
    key = "us-convexity"
    initial, _, _, _ = _lagged_quotes(monkeypatch, key)
    ledger = {}
    assert initial(ledger)["event"] == "new"
    run, files, _, now = _lagged_quotes(monkeypatch, key, date(2025, 7, 10))
    times = [now]
    delays = []

    def wait(seconds):
        delays.append(seconds)
        times[0] = now + pd.Timedelta(seconds=seconds)

    monkeypatch.setattr(live, "sleep", wait)

    def intercept(fetch):
        def get(url):
            if url == source.CBOE.format("VVIX"):
                return fetch(url)
            if revision:
                files["VVIX"] = files["VVIX"].replace("07/09/2025,80", "07/09/2025,81")
            if not still_late:
                files["VVIX"] += "07/10/2025,82\n"
            raise ValueError("HTTP 502")
        return get

    check = run(ledger, lambda: times[0], intercept)
    assert delays == [4]
    old = ledger[key]["2025-07-09"]
    assert old[1]["received_at"] == now.isoformat() and old[1]["value"] == pytest.approx(np.log(80))
    assert old[0]["provisional"] == "yahoo" and "provisional" not in old[1]
    assert len(old) == 2 + int(revision)
    if revision:
        assert old[2]["received_at"] == times[0].isoformat() and old[2]["value"] == pytest.approx(np.log(81))
    if still_late:
        assert check["event"] == "revision" and check["status"] == "failed"
        assert "2025-07-10" not in ledger[key]
    else:
        assert check["event"] == "new" and check["status"] == "current"
        assert ledger[key]["2025-07-10"][0]["value"] == pytest.approx(np.log(82))


def _maintenance(monkeypatch):
    """Two complete sessions, with matched but independently reported trading volumes."""
    from scripts import collect_investors as c
    from collections import Counter
    from urllib.parse import parse_qs, urlsplit

    keys = ("tw-options", "tw-puts")
    monkeypatch.setattr(c, "KEYS", keys)
    prev, day = "2026-12-23", "2026-12-24"
    clock = pd.Timestamp(day + "T22:47:00Z").to_pydatetime()
    ledger, books, sales, pages, calls = {}, {}, [], {}, Counter()
    for key, value in zip(keys, (75., 25.)):
        row = dict(period=prev, value=value, receipts=[dict(url=source.PC, sha256="1"*64)])
        c.retain(ledger, key, row, clock - pd.Timedelta(days=1))
    for dt in (prev, day):
        books[dt] = []
        for night in (False, True):
            for n in range(40):
                sales.append(dict(date=dt, option_id="TXO", dealer_code=f"F{n:06}",
                                  is_after_hour=night, volume=60))
            for strike in range(300):
                for side, qty in (("put", 3), ("call", 1)):
                    books[dt].append(dict(date=dt, option_id="TXO", contract_date="202701",
                        strike_price=30000+50*strike, call_put=side, volume=qty,
                        open_interest=0 if night else 10, trading_session="after_market" if night else "position"))

    def get(url):
        calls[url] += 1
        if url in pages:
            return pages[url]
        if url in (source.PC, source.OPTION_MARKET, source.PC_EXCEL):
            raise ValueError("HTTP 403")
        q = parse_qs(urlsplit(url).query)
        assert q["data_id"] == ["TXO"]
        if q["dataset"] == ["TaiwanOptionDealerTradingVolumeDaily"]:
            assert q["start_date"] == [prev] and q["end_date"] == [day]
            rows = sales
        else:
            assert q["dataset"] == ["TaiwanOptionDaily"] and q["start_date"] == q["end_date"]
            rows = books[q["start_date"][0]]
        return json.dumps(dict(status=200, data=rows)).encode()

    def run(t=clock):
        return c.refresh(ledger, get, lambda: t)
    return run, clock, ledger, books, sales, pages, calls


def _pc_row(day, puts=3):
    return {"Date": day, "PutVolume": puts, "CallVolume": 1, "PutCallVolumeRatio%": puts*100,
            "PutOI": 2, "CallOI": 2, "PutCallOIRatio%": 100}


def test_txo_maintenance_preserves_private_receipt_and_waits_for_confirmation(monkeypatch):
    from scripts import behavior_release as release
    run, now, ledger, _, _, pages, calls = _maintenance(monkeypatch)
    d = "2026-12-24"
    health = {k: {"status": "failed"} for k in source.LABELS}
    checks = run()
    assert all((r["status"], r["event"], r["fallback"]) ==
               ("current", "new", "FinMind provisional") for r in checks.values())
    assert len(calls) == 6 and set(calls.values()) == {1}
    for k in checks:
        item, = ledger[k][d]
        assert item["provisional"] == "finmind" and item["received_at"] == now.isoformat()
        assert len(item["receipts"]) == 3 and all("sha256" in r for r in item["receipts"])
    assert ledger["tw-options"][d][0]["value"] == 75 and ledger["tw-puts"][d][0]["value"] == 25
    assert not release.project(ledger, {**health, **checks})["observations"]
    assert all(x["event"] == "unchanged" for x in run().values())
    pages[source.PC] = json.dumps([_pc_row("20261224")]).encode()
    later = now + pd.Timedelta(days=2)
    corrected = run(later)
    assert all(row["event"] == "revision" and row["fallback"] is None for row in corrected.values())
    for k in checks:
        first, second = ledger[k][d]
        assert first["received_at"] == now.isoformat() and first["provisional"] == "finmind"
        assert second["received_at"] == later.isoformat() and "provisional" not in second
    assert "tw-puts" in release.project(ledger, {**health, **corrected})["observations"]
    pages.clear()
    assert all(r["status"] == "failed" for r in run(later).values())
    assert all(len(ledger[k][d]) == 2 for k in checks)


@pytest.mark.parametrize("defect", [
    "strike", "prior", "missing", "dealer", "duplicate", "dealer day", "night", "broker hours",
    "interest", "moved", "substitute", "official", "wrong day", "expired", "truncated", "wrong type",
])
def test_txo_maintenance_rejects_incomplete_or_conflicting_inputs(monkeypatch, defect):
    run, _, ledger, books, sales, pages, _ = _maintenance(monkeypatch)
    prior, day = books.values()
    if defect == "strike":
        # Omit both sides from both sessions, keep the reported volume unchanged.
        for i in (600, 0):
            day[i+2]["volume"] *= 2
            day[i+3]["volume"] *= 2
            del day[i:i+2]
    elif defect == "prior":
        prior[0]["open_interest"] += 1
    elif defect == "missing":
        ledger["tw-options"].clear()
    elif defect == "dealer":
        sales[-1]["volume"] += 2
    elif defect == "duplicate":
        sales.append({**sales[-1], "volume": 0})
    elif defect == "dealer day":
        sales[-1]["date"] = "2026-12-25"
    elif defect == "night":
        sales[-1]["is_after_hour"] = "false"
    elif defect == "broker hours":
        sales[-1]["volume"] -= 2
        sales[-50]["volume"] += 2
    elif defect == "interest":
        day[1]["open_interest"] += 3
    elif defect == "moved":
        day[0]["strike_price"] += 1
        day[1]["strike_price"] += 1
    elif defect == "substitute":
        sales[-1]["dealer_code"] = "F999999"
    elif defect == "official":
        pages[source.PC_EXCEL] = b"wrong product"
    elif defect == "wrong day":
        day[0]["date"] = "2026-12-23"
    elif defect == "expired":
        for row in day:
            row["contract_date"] = "202611"
    elif defect == "truncated":
        del day[400:]
    elif defect == "wrong type":
        day[0]["volume"] = "3"
    old = json.dumps(ledger)
    assert all(r["status"] == "failed" for r in run().values())
    assert json.dumps(ledger) == old


def test_txo_maintenance_prior_confirmation_before_new_day(monkeypatch):
    run, now, ledger, _, _, pages, _ = _maintenance(monkeypatch)
    assert all(r["status"] == "current" for r in run().values())
    earlier = json.dumps(ledger)
    monday = now + pd.Timedelta(days=4)
    pages[source.PC] = json.dumps([_pc_row("20261228")]).encode()
    assert all(r["status"] == "failed" for r in run(monday).values())
    assert json.dumps(ledger) == earlier
    pages[source.PC] = json.dumps([_pc_row("20261228"), _pc_row("20261224", 1)]).encode()
    assert all(r["event"] == "new" for r in run(monday).values())
    for key, target in (("tw-options", 50.), ("tw-puts", 0.)):
        first, verified = ledger[key]["2026-12-24"]
        assert first["provisional"] == "finmind" and first["received_at"] == now.isoformat()
        assert verified["received_at"] == monday.isoformat() and verified["value"] == target
        assert "provisional" not in verified and len(verified["receipts"]) == 1
        assert len(ledger[key]["2026-12-28"]) == 1


def _pc_page(*days):
    cols = ["日期", "賣權成交量", "買權成交量", "買賣權成交量比率%",
            "賣權未平倉量", "買權未平倉量", "買賣權未平倉量比率%"]
    head = "".join(f"<th>{col}</th>" for col in cols)
    rows = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in
                   [day, 1800, 600, 300, 3000, 3000, 100]) + "</tr>" for day in days)
    return f"<h1>臺指選擇權Put/Call比</h1><table><tr>{head}</tr>{rows}</table>".encode()


def test_txo_maintenance_export_can_validate_an_older_pending_day(monkeypatch):
    run, now, ledger, _, _, pages, _ = _maintenance(monkeypatch)
    assert all(r["status"] == "current" for r in run().values())
    pages[source.PC] = json.dumps([_pc_row("20261228")]).encode()
    monday = now + pd.Timedelta(days=4)
    for rows in [("2026/12/28",), ("2026/12/24", "2026/12/29")]:
        pages[source.PC_EXCEL] = _pc_page(*rows)
        assert all(r["status"] == "failed" for r in run(monday).values())
    pages[source.PC_EXCEL] = _pc_page("2026/12/24", "2026/12/28")
    assert all(r["event"] == "new" for r in run(monday).values())
    for key in ledger:
        old, confirmed = ledger[key]["2026-12-24"]
        assert old["provisional"] == "finmind" and "provisional" not in confirmed
        assert confirmed["receipts"][-1]["url"] == source.PC_EXCEL
        assert len(ledger[key]["2026-12-28"][0]["receipts"]) == 1


def test_txo_maintenance_official_totals_still_have_priority(monkeypatch):
    run, _, ledger, _, _, pages, _ = _maintenance(monkeypatch)
    pages[source.PC_EXCEL] = _pc_page("2026/12/24").replace(b"1800", b"3600").replace(b">600<", b">1200<")
    assert all(r["status"] == "failed" for r in run().values())
    pages[source.PC_EXCEL] = _pc_page("2026/12/24")
    assert all(r["fallback"] == "TAIFEX HTML" for r in run().values())
    for key in ledger:
        assert "provisional" not in ledger[key]["2026-12-24"][0]


def test_txo_offset_may_reduce_interest_even_without_trading(monkeypatch):
    # TAIFEX clearing FAQ 41. Designated offsets can close both legs without a print.
    run, _, ledger, books, _, _, _ = _maintenance(monkeypatch)
    current = books["2026-12-24"]
    for offset in (0, 600):
        current[offset+2]["volume"] += current[offset]["volume"]
        current[offset]["volume"] = 0
    current[0]["open_interest"] = 0
    assert all(r["fallback"] == "FinMind provisional" for r in run().values())
    value = ledger["tw-puts"]["2026-12-24"][0]["value"]
    assert value == pytest.approx(75 - 100 * 2990 / 5990)
