import numpy as np
import pandas as pd
import pytest

from scripts import study_stress as study


def test_divergence_requires_both_inputs_and_respects_polarity():
    x = pd.Series([1.2, -.3, -.4, 0., np.nan, 2., 1.])
    y = pd.Series([.4, -1., .3, .5, 0., np.nan, -2.])
    np.testing.assert_allclose(study.divergence(x, y), [.4, -.3, 0, 0, np.nan, np.nan, 0])


def test_surprise_is_causal_and_missing_input_never_counts_as_neutral():
    series = pd.DataFrame({k: np.sin(np.arange(330)/11.) for k in study.NEWS})
    series.loc[290] = [99, -99, 99, 99]
    original = study.surprise(series)
    assert original.iloc[290] == 3.
    series.loc[291:] = 5.
    pd.testing.assert_series_equal(study.surprise(series).iloc[:291], original.iloc[:291])
    series.loc[290, "global"] = np.nan
    assert np.isnan(study.surprise(series).iloc[290])
    series["regional"] = 1.
    assert study.surprise(series).isna().all()


def test_state_only_depends_on_history_and_delay_changes_news_only():
    dates = pd.bdate_range("2018-01-01", periods=560)
    n = np.arange(len(dates))
    close = pd.Series(100 + np.cos(n / 13.) + np.sin(n / 7.), index=dates)
    panel = pd.DataFrame({"vol": np.log(close).diff().rolling(20).std(ddof=0)*100,
                          "change": close.pct_change(20)*100})
    for i, k in enumerate(study.NEWS):
        panel[k] = np.sin(n/(11+i))
        panel[k+"_late"] = panel[k].shift(4)
    observed = study.add_state(panel, close)
    cutoff = dates[400]
    shortened = study.add_state(panel.loc[:cutoff], close.loc[:cutoff])
    pd.testing.assert_frame_equal(observed.loc[:cutoff], shortened)
    delayed = study.add_state(panel, close, True)
    assert delayed.loc[cutoff, "surprise"] != observed.loc[cutoff, "surprise"]
    assert delayed["down_share"].equals(observed["down_share"])
    assert observed.dropna().down_share.between(0, 1).all()
    assert not np.isfinite(observed.high_vol.iloc[:252]).any()
    with pytest.raises(ValueError):
        study.add_state(panel, close.iloc[:-1])


def test_matured_training_and_identical_dates_across_forecasts():
    dates = pd.bdate_range("2019-01-01", "2022-06-30")
    n = np.arange(len(dates))
    frame = pd.DataFrame({k: np.sin(n/(2+i)) for i, k in enumerate(study.FIELDS["X"])}, index=dates)
    frame["terminal_20d"], frame["risk"] = n % 3, (n % 4 == 0).astype(float)
    frame["entry"], frame["maturity"] = dates+pd.Timedelta(days=1), dates+pd.Timedelta(days=31)
    frame["position_id"], frame["severe"], frame["etf_return"] = n, 0., 1.
    frame["trade_start"], frame["trade_end"] = frame.entry, frame.maturity
    frame.loc["2022-05-02", "shock_vol"] = np.nan
    out, folds = study.walk(frame)
    assert len(folds) == 1 and folds[0]["last_label"] < "2022-04-01"
    assert pd.Timestamp("2022-05-02") not in out.index
    assert not study.deltas(out).isna().any().any()
    frame.loc[frame.maturity >= study.TEST, ["terminal_20d", "risk"]] = [-50., 1.]
    shifted, _ = study.walk(frame)
    for k in [*study.FIELDS, "naive"]:
        for target in study.TARGETS:
            assert shifted[target+"_"+k].equals(out[target+"_"+k])
    frame.loc[dates[-1], "maturity"] = pd.Timestamp(study.RESERVED_FROM)
    with pytest.raises(ValueError):
        study.walk(frame)


def test_calendar_blocks_keep_common_shocks_and_equal_weight_gapped_markets():
    dates = pd.bdate_range("2020-01-01", periods=125)
    x = pd.DataFrame({"gain": np.sin(np.arange(125))}, index=dates)
    z = study.bootstrap({"a": x, "b": -x}, 42, draws=200)
    np.testing.assert_allclose(z[:, -1], 0, atol=1e-12)
    a, b = x*0 + 1., x.drop(index=dates[::4])*0 - 3.
    z = study.bootstrap({"a": a, "b": b}, 42, draws=200)
    np.testing.assert_allclose(z[:, -1], -1.)
    b.iloc[1] = np.nan
    with pytest.raises(ValueError):
        study.bootstrap({"a": a, "b": b}, 42, draws=200)


def test_alarms_and_etf_filter_use_opposite_sides_of_the_same_threshold():
    dates = pd.bdate_range("2022-05-02", periods=4)
    df = pd.DataFrame(dict(risk_X=[.24, .25, .60, .10], risk_R=[.50]*4,
                           risk=[1., 1., 0., 0.], severe=[1., 0., 0., 0.],
                           etf_return=[2., -7., -3., 4.], position_id=np.arange(4),
                           trade_start=dates, trade_end=dates+pd.Timedelta(days=30)), index=dates)
    q = study.alerts(df, "X")
    assert (q["hits"], q["false_alarms"], q["missed_severe"], q["precision"]) == (1, 1, 1, .5)
    trial = study.etf_results(df, "RX", "risk")
    assert trial["10"]["mean_net_pp"]["model"] == pytest.approx((2+4-.2)/4)
    assert trial["30"]["mean_net_pp"]["control"] == 0


def test_published_counts_and_matches_are_fixed_aggregates():
    import json
    from scripts.moodring_release import stress_evidence
    report = json.loads((study.ROOT/"reports/stress-study.json").read_bytes())
    assert report["protocol"] == study.text_digest(study.ROOT/"reports/stress-protocol.md")
    assert report["family"] == 90 + 2*len(study.CONTRASTS)*(len(study.ETF)+1)
    aggregate = stress_evidence()
    assert set(aggregate) == set(study.ETF)
    for market, items in aggregate.items():
        source = report["markets"][market]
        assert set(items) == {"RX", "RS", "SD"}
        for pair, result in items.items():
            assert result["threshold"] == study.ALERT
            assert result["n"] == source["n"] and result["events"] == source["events"]
            for target in study.TARGETS:
                reference = source["tests"][pair+"_"+target]
                assert set(result[target]) == {"control", "model", "research_pass"}
                assert all(v == reference[k] for k, v in result[target].items())
            for model, counts in zip(pair, result["alerts"], strict=True):
                assert set(counts) == {"hits", "false_alarms", "missed", "alerts"}
                assert all(n == source["alerts"][model][k] for k, n in counts.items())
                assert counts["hits"]+counts["false_alarms"] == counts["alerts"]
                assert counts["hits"]+counts["missed"] == result["events"]


def test_published_study_fails_closed_on_changed_bytes(tmp_path, monkeypatch):
    from scripts import moodring_release as release
    (tmp_path/"reports").mkdir()
    (tmp_path/"reports/stress-study.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="Unverified stress study"):
        release.stress_evidence()


def test_cross_market_support_needs_same_winners_for_gain_and_offsets():
    bands = {"42": {"family": [.005, .03]}, "84": {"family": [.001, .04]}}
    markets = {}
    for k, name in enumerate(study.ETF):
        gain = .02 if k < 3 else -.001
        row = dict(intervals=bands, control=1., model=1.-gain, naive=1.2, gain=gain,
                   halves=[gain, gain], common_gain=gain, delayed_gain=gain,
                   positive_offsets=15 if k >= 2 else 6)
        markets[name] = dict(n=900, common_n=800, tests={"RX_terminal": row})
    result = study.aggregate(markets, {"RX_terminal": bands})["RX_terminal"]
    assert result["positive_markets"] == result["offset_wins"] == 3
    assert not result["research_pass"] and not result["checks"]["breadth"]
    for market in ("us", "tw"):
        markets[market]["tests"]["RX_terminal"]["positive_offsets"] = 17
    assert study.aggregate(markets, {"RX_terminal": bands})["RX_terminal"]["research_pass"]
