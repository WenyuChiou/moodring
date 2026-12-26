from datetime import date
import json
import numpy as np
import pandas as pd
import pytest

from src import investor_sources, news_sources as news
from scripts import collect_investors as live


def test_official_taifex_api_matches_historical_definition_when_html_unavailable():
    row = {"Date": "20261224", "PutVolume": "133483", "CallVolume": "106583",
           "PutCallVolumeRatio%": "125.24"}
    def fetch(url):
        if "openapi.taifex.com.tw" in url:
            return json.dumps([row]).encode()
        raise ValueError("HTTP 403")

    actual = live.read_one("tw-options", date(2026, 12, 25), fetch)
    assert actual["period"] == "2026-12-24"
    assert actual["value"] == pytest.approx(100 * 133483 / 240066)
    for bad in [[row, row], [dict(row, CallVolume="0")], [dict(row, PutVolume="5")]]:
        with pytest.raises(ValueError):
            investor_sources.taifex_api(json.dumps(bad).encode())


def test_distinct_linked_leaf_events_only():
    item = '<li>Floods cause many deaths. <a class="external">Recovery</a></li>'
    html = ('<div class="current-events-main" id="2022_January_4">'
            '<div class="current-events-content"><ul><li>War<ul>'+item*2+
            '</ul></li><li>Unlinked conflict casualties</li></ul></div></div>')
    assert news.events(html.encode(), date(2022, 1, 1)) == {date(2022, 1, 4): (1, 1, 0)}
    assert news.vote("no deaths reported".split()) == 0
    assert news.vote("peace after war".split()) == 0
    assert news.vote("truce agreed".split()) == -1
    days = {date(2022, 1, i): (5, 3, 1) for i in [1, 2, 3, 4, 7]}
    assert news.weekly(days) == {date(2022, 1, 7): 40.0}
    with pytest.raises(ValueError):
        news.events(b"<html>no news</html>", date(2022, 1, 1))


def test_week_needs_calendar_continuity_and_region_needs_all_countries():
    df = pd.DataFrame(dict(DAY=[f"2022050{i}" for i in range(1, 9)], GPRD=np.arange(8)))
    assert news.daily_gpr(df.iloc[::-1]).tolist() == pytest.approx(np.log1p([3, 4]))
    assert news.daily_gpr(df.drop(index=4)).empty
    data = pd.DataFrame({"month": pd.to_datetime(["2022-01-01", "2022-02-01"]),
                         **{"GPRC_"+k: [1, 2] for k in news.COUNTRY["eu"]}})
    data.loc[0, "GPRC_DEU"] = np.nan
    result = news.regional_gpr(data, "eu")
    assert list(result.index) == [pd.Timestamp("2022-02-28")]
    assert result.iloc[0] == pytest.approx(np.log1p(2))


def test_risk_includes_recoveries_and_excludes_entry_and_incomplete_windows():
    from scripts.study_news import downside
    prices = pd.Series(100., index=pd.bdate_range("2020-01-01", periods=23))
    prices.iloc[0] = 200.
    assert downside(prices).iloc[0] == 0
    prices.iloc[3] = 95.
    assert downside(prices).iloc[0] == 1
    prices.iloc[3] = 100.
    prices.iloc[21] = 94.
    assert downside(prices).iloc[0] == 1
    assert np.isnan(downside(prices).iloc[2])
    prices.iloc[5] = np.nan
    assert np.isnan(downside(prices).iloc[0])


def test_delayed_news_never_extends_expiry_or_uses_future_revision():
    from scripts.study_news import align_news
    calendar = pd.date_range("2022-04-01", periods=10)
    releases = pd.DataFrame(dict(period=calendar[[0, 0, 4]], ready=calendar[[2, 4, 7]], value=[1, 2, 3]))
    original = align_news(calendar, releases, 4)
    assert original.iloc[:2].isna().all() and original.iloc[2:5].tolist() == [1, 1, 2]
    delayed = align_news(calendar, releases, 4, 1)
    assert delayed.iloc[:3].isna().all()
    assert delayed.iloc[3:5].tolist() == [1, 1] and delayed.iloc[5:8].isna().all()
    assert delayed.iloc[8] == 3 and pd.isna(delayed.iloc[9])
    with pytest.raises(ValueError):
        align_news(calendar, releases.iloc[::-1], 4)


def test_logistic_intercept_and_paired_gains():
    from scripts.study_news import intervals, logistic
    x = np.zeros((100, 2))
    assert logistic(x, x[:2], np.arange(100) < 27) == pytest.approx([.27, .27])
    bands = intervals(np.repeat(.025, 90), np.r_[np.arange(45), np.arange(49, 94)])
    assert bands["family_ci95"] == pytest.approx([.025, .025])


def test_score_only_uses_pre_quarter_labels_and_training_scaling():
    from scripts.study_news import evaluate, TEST
    dates = pd.bdate_range("2020-01-01", "2022-06-30")
    seq = np.arange(len(dates))
    frame = pd.DataFrame(dict(heat=seq % 99, change=seq % 21, logvol=np.sin(seq),
                              events=np.cos(seq), terminal_20d=seq % 5, risk=(seq % 4 == 0).astype(float),
                              entry=dates, maturity=dates+pd.Timedelta(days=30), position_id=seq,
                              trade_start=dates, trade_end=dates, etf_return=0.), index=dates)
    first, folds = evaluate(frame, "events")
    assert len(folds) == 1 and folds[0]["last_label"] < folds[0]["first_signal"]
    frame.loc[frame.maturity >= TEST, "terminal_20d"] = -100
    frame.loc[frame.maturity >= TEST, "risk"] = 1.
    frame.loc[frame.index > TEST, "events"] = 1e9
    second, _ = evaluate(frame, "events")
    for key in ("control", "estimate", "risk_estimate", "risk_control"):
        assert first.loc[TEST, key] == pytest.approx(second.loc[TEST, key])


def test_only_paired_research_summary_goes_to_dashboard():
    from scripts.moodring_release import news_evidence, ROOT
    observed = news_evidence()
    study = json.loads((ROOT/"reports/semantic-study.json").read_bytes())
    assert set(observed) == set(live.MARKETS)
    for m, row in observed.items():
        candidate = study["markets"][m]["joint"]
        assert row["n"] == candidate["n"] and row["events"] == candidate["risk"]["events"]
        assert set(row) == {"terminal", "risk", "n", "start", "end", "events"}
        for metric in ("terminal", "risk"):
            assert not row[metric]["research_pass"]
            assert row[metric]["model"] == candidate[metric]["model"]
            assert row[metric]["control"] == candidate[metric]["control"]
