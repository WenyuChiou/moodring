"""Alignment, execution and future-isolation invariants for option protection."""
import numpy as np
import pandas as pd
import pytest

from scripts import protection_risk as risk
from scripts.study_protection import protection


def test_variance_starts_after_entry_and_uses_all_twenty_daily_returns():
    ix = pd.bdate_range("2019-01-02", periods=90)
    lr = np.full(90, .002)
    lr[61:63] = [.15, -.04]
    lr[81] = .025
    lr[82] = -.25
    panel = risk.variance_panel(pd.Series(100*np.exp(np.cumsum(lr)), index=ix))
    assert np.exp(panel.iloc[60].log_rv20) == pytest.approx(252*.002**2)
    assert panel.iloc[60].future == pytest.approx((.04**2+18*.002**2+.025**2)*252/20)
    assert panel.future.isna().sum() == 21
    with pytest.raises(ValueError):
        risk.variance_panel(pd.Series([100, 0, 99]))


def test_gap_uses_scheduled_period_and_known_volatility_only():
    ix = pd.bdate_range("2022-01-03", periods=12)
    frame = pd.DataFrame({k: np.log(np.linspace(.01, .12, 12)) for k in risk.INPUTS}, index=ix)
    source = pd.DataFrame({"vix": np.arange(10., 22.)}, index=ix)
    source.iloc[5] = np.nan
    main = protection(frame, source)
    late = protection(frame, source, external_delay=True)
    price = protection(frame, source, price_delay=True)
    assert main.period.iloc[6] == ix[5] and np.isnan(main.gap.iloc[6])
    assert np.isnan(late.gap.iloc[7]) and late.period.iloc[7] == ix[5]
    assert main.gap.iloc[7] == pytest.approx(np.log(.16/np.sqrt(.08)))
    assert price.gap.iloc[7] == pytest.approx(np.log(.16/np.sqrt(.07)))
    assert late.gap.iloc[6] == pytest.approx(np.log(.14/np.sqrt(.07)))
    with pytest.raises(ValueError):
        protection(frame, source.fillna(0))


def test_variance_scaling_only_uses_mature_training_labels():
    ix = pd.bdate_range("2018-01-02", "2020-12-31")
    y = np.arange(len(ix))
    values = pd.Series(100*np.exp(.001*y + .06*np.sin(.027*y)), index=ix)
    v = risk.variance_panel(values)
    v["maturity"] = ix.to_series().shift(-21)
    v["entry"] = ix.to_series().shift(-1)
    v["position_id"] = y
    f = protection(v, pd.DataFrame({"vix": 20 + np.cos(.15*y)}, index=ix))
    start = pd.Timestamp("2020-01-01")
    result, folds = risk.forecast(f, start)
    assert folds[0]["last_label"] < str(start.date())
    f.loc[f.maturity >= start, "future"] *= 100
    f.loc["2020-02":, "gap"] += 100
    changed, _ = risk.forecast(f, start)
    cols = ["historical", "trailing", "price", "combined", "band"]
    pd.testing.assert_frame_equal(result.loc[:"2020-01", cols], changed.loc[:"2020-01", cols])
    constant = np.ones((4, 2))
    forecasts = risk.variance_forecast(constant, np.zeros((1, 2)), np.array([.1, .1, .5, .3]))
    assert np.allclose(forecasts, .25)


def test_qlike_positive_and_scale_invariant():
    z = pd.DataFrame(dict(future=[.09, .16], price=[.04, .16]))
    q = risk.qlike(z, "price")
    assert q.iloc[0] > 0 and q.iloc[1] == 0
    np.testing.assert_allclose(risk.qlike(z*100, "price"), q)
    z.iloc[0, 1] = 0
    with pytest.raises(ValueError):
        risk.qlike(z, "price")


def test_budget_matches_exposure_without_filling_missing_or_using_leverage():
    ix = pd.bdate_range("2020-01-01", periods=64)
    prices = pd.Series(100., index=ix)
    prices.iloc[[21, 42, 63]] = [110., 90., np.nan]
    panel = pd.DataFrame(dict(position_id=[0, 21, 42], entry=ix[[1, 22, 43]], maturity=ix[[21, 42, 63]],
                              price=[.04]*3, combined=[.01, .24**2, .36]))
    info = risk.budget(panel, prices, 30)
    assert (info["offsets"], info["missing"], info["windows"], info["wins"]) == (1, 1, 2, 1)
    assert info["exposure"]["combined"] == info["exposure"]["matched"] == .75
    assert info["mean_net_pp"]["combined"] == pytest.approx((9.7-10.3/2)/2)
    assert info["downside_pp"]["combined"] == pytest.approx(10.3/2/np.sqrt(2))
    panel.at[1, "entry"] = ix[20]
    with pytest.raises(ValueError, match="overlapping"):
        risk.budget(panel, prices, 30)


def test_frozen_risk_only_for_us_and_never_on_truncated_or_flat_window():
    from scripts.volatility_outlook import MODEL, model, reading, realized, summary
    prices = (100 + np.arange(61)*.9 + 2*np.sin(.4*np.arange(61))).tolist()
    day = "2026-12-24"
    fitted = model()
    assert summary()["us"]["replicated"] and not summary()["tw"]["replicated"]
    v = reading("us", day, prices)
    assert v["status"] == "estimated" and v["model_sha256"] == MODEL
    raw = np.log(np.array(prices[1:])/prices[:-1])
    x = [np.log(252*np.mean(raw[-k:]**2)) for k in (5, 20, 60)]
    z = np.clip((np.array(x)-fitted["mean"])/fitted["scale"], -4, 4)
    expected = np.exp(fitted["intercept"] + z @ fitted["beta"])
    assert v["forecast_pct"] == pytest.approx(100*np.sqrt(expected), abs=5.1e-7)
    assert reading("us", day, prices[1:])["status"] == "short"
    assert reading("us", day, [10.]*61)["status"] == "flat"
    assert reading("tw", day, prices[-21:]) == dict(
        as_of=day, status="history_only", trailing_pct=realized(prices[-21:]))
    with pytest.raises(ValueError):
        reading("us", day, prices[:-1]+[None])
    with pytest.raises(ValueError):
        realized(prices[1:])
    with pytest.raises(ValueError):
        reading("kr", day, prices)


def test_risk_first_receipt_and_exact_settlement_dates():
    from datetime import datetime
    from copy import deepcopy
    from scripts.public_evidence import advance_market, get_calendar
    from scripts.volatility_outlook import check_entry
    from tests.test_publication import market_record
    entries = {}
    before = market_record(observed="2026-12-24")
    advance_market(entries, "us", before, datetime.fromisoformat("2026-12-27T22:00+00:00"), successful=True)
    assert "volatility" not in entries["2026-12-24"]
    check_entry("us", "2026-12-24", entries["2026-12-24"])
    days = list(get_calendar("NYSE").valid_days("2026-12-28", "2027-02-05").strftime("%Y-%m-%d"))

    def collect(day, success=True):
        rec = market_record(observed=day)
        advance_market(entries, "us", rec, datetime.fromisoformat(day+"T22:30:00+00:00"), successful=success)
        return rec

    collect(days[0], False)
    assert days[0] not in entries
    collect(days[0])
    first = entries[days[0]]
    frozen = deepcopy(first["volatility"])
    assert frozen["as_of"] == days[0] and frozen["status"] == "estimated"
    check_entry("us", days[0], first)
    collect(days[20])
    assert "realized_volatility_pct" not in first
    rec = collect(days[21])
    prices = np.array([r["adjusted_close"] for r in rec["source"]["price_window"]["rows"][-21:]])
    expected = 100*np.sqrt(252*np.mean(np.diff(np.log(prices))**2))
    assert first["realized_volatility_pct"] == pytest.approx(expected, abs=5.1e-7)
    assert first["volatility"] == frozen
    check_entry("us", days[0], first)
    saved = deepcopy(first)
    collect(days[22])
    assert first == saved
    for key, value in (("model_sha256", "unknown"), ("as_of", days[1]), ("forecast_pct", -1)):
        bad = dict(first, volatility=dict(frozen, **{key: value}))
        with pytest.raises(ValueError):
            check_entry("us", days[0], bad)
    with pytest.raises(ValueError, match="enrollment"):
        check_entry("tw", days[0], first)
    with pytest.raises(ValueError, match="enrollment"):
        check_entry("us", days[0], {})


def test_only_mature_training_rows_before_the_reserve_can_enter_model():
    from scripts.study_protection import freeze_price
    ix = pd.bdate_range("2016-01-01", "2020-01-01")
    px = pd.Series(150 + .2*np.arange(len(ix)) + 2*np.sin(np.arange(len(ix))*.3), index=ix)
    v = risk.variance_panel(px)
    v["maturity"] = ix.to_series().shift(-21)
    v["period"] = ix.to_series().shift()
    v["gap"] = 0.
    frozen = freeze_price(v)
    assert frozen["last_label"] == "2020-01-01"
    v.iloc[-22, v.columns.get_loc("maturity")] = pd.Timestamp("2026-09-11")
    with pytest.raises(ValueError, match="training set"):
        freeze_price(v)
