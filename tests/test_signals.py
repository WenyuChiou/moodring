"""Regression coverage for monthly news, five local feeds and paired risk tests."""
from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from scripts import collect_investors as live
from scripts import study_signals as study
from src import local_media as media


def test_risk_is_not_a_rise():
    values = media.tone("us", ["Risk rises", "Stocks rise", "Risk premium", "Stocks fall on risk"], minimum=4)
    assert (values["positive"], values["negative"], values["other"]) == (1, 2, 1)


@pytest.mark.parametrize("market,down,up", [
    ("tw", "台股下跌", "台股上漲"), ("jp", "日経急落", "日経上昇"), ("kr", "코스피 급락", "코스피 급등"),
    ("us", "stocks plunge", "stocks climb"), ("eu", "Börse fällt", "Börse steigt")])
def test_titles_deduplicate_and_preserve_mixed(market, down, up):
    r = media.tone(market, [down, down.upper(), up, down+" "+up], minimum=3)
    assert r == dict(value=0., n=3, negative=1, positive=1, other=1)
    with pytest.raises(ValueError):
        media.tone(market, [down]*30)


def test_rss_complete_utc_days_only():
    def item(i, d):
        day = pd.Timestamp(2026, 12, d).strftime("%a, %d %b %Y")
        return f"<item><title>台股下跌{i} - Outlet</title><pubDate>{day} 10:30:00 GMT</pubDate></item>"
    rows = [item(i, 25) for i in range(12)] + [item(40, 26), item(41, 18), item(0, 25)]
    raw = ("<rss><channel>"+"".join(rows)+"</channel></rss>").encode()
    obs = live.read_one("tw-tone", date(2026, 12, 26), lambda _: raw)
    assert obs["n"] == obs["negative"] == 12 and obs["period"] == "2026-12-25"
    assert "Outlet" not in str(obs)
    with pytest.raises(ValueError, match="missing headline"):
        media.daily_titles(raw.replace("台股下跌1 - Outlet".encode(), b""), "tw", date(2026, 12, 26))
    with pytest.raises(ValueError):
        media.daily_titles(raw, "tw", date(2027, 1, 5))
    with pytest.raises(ValueError):
        media.daily_titles(b'<!DOCTYPE bad>', "tw", date(2026, 12, 26))


def test_taiwan_uses_local_period_and_rejects_wrong_month():
    end = date(2024, 2, 29)
    stamp = int(pd.Timestamp("2024-02-29 23:59:59", tz="Asia/Taipei").timestamp())
    rows = [dict(title=f"{i} 台股大漲", publishAt=stamp, newsId=i) for i in range(30)]
    assert f"endAt={stamp}" in media.taiwan_url(end)
    assert media.taiwan(json.dumps(dict(items=dict(data=rows))), end)["value"] == -1
    row = live.read_one("tw-press", date(2024, 3, 5), lambda _: json.dumps(dict(items=dict(data=rows))).encode())
    assert [row[k] for k in ("n", "negative", "positive", "other")] == [30, 0, 30, 0]
    rows[5]["publishAt"] += 1
    with pytest.raises(ValueError):
        media.taiwan(json.dumps(dict(items=dict(data=rows))), end)


def test_aggregate_revisions_even_at_unchanged_balance():
    now = pd.Timestamp("2026-12-26T08:00Z")
    row = dict(period="2026-12-25", value=0., n=20, negative=2, positive=2, other=16)
    ledger = {}
    assert live.retain(ledger, "jp-tone", row, now) == "new"
    assert live.retain(ledger, "jp-tone", row, now) == "unchanged"
    assert live.retain(ledger, "jp-tone", dict(row, n=22, other=18), now) == "revision"
    assert ledger["jp-tone"]["2026-12-25"][0]["n"] == 20


def test_receipt_is_timestamped_in_worker(monkeypatch):
    from threading import current_thread, main_thread

    captured = pd.Timestamp("2026-12-24T23:59:00Z")
    monkeypatch.setattr(live, "KEYS", ("us-position",))
    monkeypatch.setattr(live, "read_one", lambda *args: dict(period="2026-11-30", value=1, receipts=[]))
    ledger = {}
    live.refresh(ledger, clock=lambda: captured if current_thread() is not main_thread()
                 else captured + pd.Timedelta(minutes=3))
    assert ledger["us-position"]["2026-11-30"][0]["received_at"] == captured.isoformat()


def test_known_date_and_expiry_no_missing_month_carry():
    cal = pd.date_range("2024-02-01", periods=65)
    months = pd.Series([.4, np.nan], index=pd.to_datetime(["2024-01-31", "2024-02-29"]))
    main = study.align(cal, months, 2, 40, 0)
    assert pd.isna(main.iloc[0].value) and main.iloc[1].value == .4
    assert pd.isna(main.loc["2024-03-02", "value"])
    assert pd.isna(study.align(cal, months, 2, 3, 2).value).all()
    with pytest.raises(ValueError):
        study.align(cal, pd.Series([1], index=[pd.Timestamp("2026-09-11")]), 1, 10, 0)


def test_impact_prior_us_session_and_complete_quotes():
    dates = pd.bdate_range("2023-01-01", periods=80)
    prices = pd.DataFrame(dict(adj=np.arange(1., 81), close=100., volume=10.), index=dates)
    v = media.price_impact(prices)
    assert v.first_valid_index() == dates[60]
    obs = study.align(dates, v, 1, 6, 0)
    assert obs.iloc[-1].value == v.iloc[-2]
    prices.iloc[-2, 2] = 0
    with pytest.raises(ValueError):
        media.price_impact(prices)


def test_chasing_requires_joint_selling_growth_and_hedging():
    x = pd.DataFrame({k: [-1., 0., 1.] for k in study.STATE+study.EXTRAS["hedge"]})
    test = x.iloc[[2]*4].reset_index(drop=True)
    test["flow"], test["options"] = [-1., 1., -1., -1.], [-1., -1., 1., -1.]
    test.loc[3, "position"] = 0
    before, after, k = study.matrix(x, test, "hedge")
    assert (after[:, k] > 0).tolist() == [True, False, False, False]
    assert np.allclose(before[:, :k].mean(0), 0)
    assert (study.matrix(x, test, "crowd")[1][:, -1] > 0).tolist() == [True, False, True, False]


def test_short_or_overlapping_windows_are_not_independent():
    dates = pd.bdate_range("2022-01-01", periods=6)
    assert study.interval(pd.Series(1., index=dates), 42) is None
    frame = pd.DataFrame(dict(entry=dates, maturity=dates+pd.Timedelta(days=30),
                              estimate=[.1, .1, .2, .2, .4, .4], actual=[1, 1, 1, 0, 1, 0]))
    d = study.risk_diagnostics(frame, "estimate", .1)
    assert [d[k] for k in ("alerts", "hits", "false_alarms", "missed", "nonoverlap")] == [6, 4, 2, 0, 1]


def test_release_is_aggregate_only_and_pinned(tmp_path, monkeypatch):
    from scripts import moodring_release as release
    public = release.signal_evidence()
    assert set(public) == set(live.MARKETS)
    for proposals in public.values():
        assert set(proposals) == set(study.EXTRAS)
        for by_target in proposals.values():
            assert set(by_target) == set(study.TARGETS)
            for target, row in by_target.items():
                assert "inputs" not in row and "etf" not in row and "factor" not in row
                assert not row["research_pass"]
                if target != "terminal":
                    assert row["threshold"] == study.TARGETS[target]
                    for a in row["alerts"]:
                        assert a["hits"]+a["missed"] == row["events"]
                        assert a["hits"]+a["false_alarms"] == a["alerts"]
    monkeypatch.setattr(release, "ROOT", tmp_path)
    (tmp_path/"reports").mkdir()
    (tmp_path/"reports/signals-study.json").write_text("{}")
    with pytest.raises(ValueError, match="Unverified"):
        release.signal_evidence()


def test_walk_uses_only_matured_outcomes_and_detects_holdout():
    dates = pd.bdate_range("2020-01-02", periods=710)
    idx = np.arange(len(dates))
    panel = pd.DataFrame({k: np.sin(idx) for k in study.STATE+study.FEATURES["tail"]}, index=dates)
    panel["position_id"] = idx
    panel["month"] = panel["trade_start"] = panel["trade_end"] = dates
    panel["entry"] = dates + pd.Timedelta(days=1)
    panel["maturity"] = dates + pd.Timedelta(days=31)
    panel["etf_return"] = panel["terminal_20d"] = np.cos(idx)
    a, folds = study.walk(panel, "tail", "terminal")
    assert all(pd.Timestamp(f["last_label"]) < pd.Period(f["quarter"]).start_time for f in folds)
    panel.loc[panel.maturity >= study.TEST, "terminal_20d"] = 500.
    b, _ = study.walk(panel, "tail", "terminal")
    assert np.allclose(a.loc[:"2022-06-30", "estimate"], b.loc[:"2022-06-30", "estimate"])
    panel.loc[dates[-1], "maturity"] = pd.Timestamp(study.RESERVED_FROM)
    with pytest.raises(ValueError):
        study.walk(panel, "tail", "terminal")


def test_epu_is_not_replaced_by_a_single_country(monkeypatch):
    workbook = pd.DataFrame({"Year": [2022]*3, "Month": [1, 2, 3], "France": [2., 4., 6.],
                             "Germany": [2., np.nan, 6.], "Italy": [2., 4., 6.], "Spain": [2., 4., 6.]})
    monkeypatch.setattr(pd, "read_excel", lambda *a, **kw: workbook)
    series = media.newspapers(b"", "eu", date(2022, 3, 31))
    assert series == {date(2022, 1, 31): np.log(2.)}


def test_latest_impact_rejects_missing_session_even_with_enough_rows():
    from src.market_sessions import get_calendar
    days = get_calendar("NYSE", history_recovery=True).valid_days("2025-01-01", "2025-05-30")

    def payload(dates):
        prices = list(range(10, len(dates)+10))
        series = dict(meta=dict(symbol="EWT", currency="USD"),
                      timestamp=[int((d+pd.Timedelta(hours=16)).timestamp()) for d in dates],
                      indicators=dict(quote=[dict(close=prices, volume=[10]*len(dates))],
                                      adjclose=[dict(adjclose=prices)]))
        return json.dumps(dict(chart=dict(result=[series])))

    assert list(media.latest_impact(payload(days), "EWT", date(2025, 5, 31))) == [date(2025, 5, 30)]
    for idx in (-1, -15):
        with pytest.raises(ValueError, match="missing ETF"):
            media.latest_impact(payload(days.delete(idx)), "EWT", date(2025, 5, 31))
