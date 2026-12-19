import csv
import io
import json
import shutil
from datetime import date, timedelta
from zipfile import ZipFile

import pytest

from scripts import moodring_release as release
from src.market_sessions import get_calendar
from src.publication import build_price_window, window_start


@pytest.fixture
def local_state(tmp_path):
    source = release.ROOT / "docs/data"
    state = tmp_path / "state"
    data = state / "data"
    data.mkdir(parents=True)
    pointer = release.safe_pointer(source)
    shutil.copyfile(source / "current.json", data / "current.json")
    for key in ("dashboard", "scores"):
        out = data / pointer[key]
        out.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / pointer[key], out)
    return state


def test_archive_and_reconstruction_are_separate_in_public_csv(tmp_path):
    history = tmp_path / "history.csv"
    history.write_text(
        "market,session_date,score_value,score_status,recomputed_close_score,score_provenance_ref\n"
        "tw,2026-07-30,,unresolved_conflict,23.6,git:abc\n"
    )
    rows = list(csv.DictReader(io.StringIO(release.observations_csv(
        b"date,us_score,tw_score,jp_score,kr_score,eu_score\n2026-07-30,,25.6,,,\n2026-08-01,,41.0,,,\n",
        history, {},
    ).decode("utf-8-sig"))))
    assert rows[0]["score"] == rows[0]["original_published_close_score"] == ""
    assert rows[0]["recomputed_close_score"] == "23.6"
    assert len(rows) == 1  # The audited research calendar excludes the unmatched Saturday row.


def test_observations_keep_skipped_exchange_session_without_inventing_a_score(tmp_path):
    def snapshot():
        return dict(score=52.1, available_at="2026-12-08T20:00:00Z", source={"provider":"TWSE"},
                    release_version="example")

    snapshots = {"tw": {"2026-12-04": snapshot(), "2026-12-08": snapshot()}}
    data = release.observations_csv(b"", None, snapshots)
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert [r["session_date"] for r in rows] == ["2026-12-04", "2026-12-07", "2026-12-08"]
    assert rows[1]["score_status"] == "missing"
    assert rows[1]["score"] == rows[1]["source_close"] == rows[1]["available_at"] == ""
    source = tmp_path / "ambiguous.csv"
    source.write_text("market,session_date,score_value\ntw,2026-12-07,20\ntw,2026-12-07,30\n")
    with pytest.raises(ValueError, match="duplicate"):
        release.observations_csv(b"", source, snapshots)


def test_taiex_uses_official_session_dates_and_preserves_a_missing_score(tmp_path):
    end = date(2026, 12, 2)
    calendar = get_calendar("XTAI")
    days = [d.date().isoformat() for d in calendar.valid_days(window_start("tw", end), end)]
    closes = [{"session_date": day, "adjusted_close": 41000.25 + i % 5} for i, day in enumerate(days)]
    received = "2026-12-02T11:00:00Z"
    source = {"provider": "Taiwan Stock Exchange", "symbols": ["TAIEX"], "calendar": "XTAI",
              "timezone": "Asia/Taipei", "as_of": end.isoformat(), "fetched_at": received,
              "price_window": build_price_window("TAIEX", "XTAI", "Asia/Taipei", received, closes, auto_adjust=False)}
    csv_text = ("market,session_date,score,score_status,original_published_close_score,recomputed_close_score\n"
                f"tw,{days[0]},41.8,pinned_observed,,\n"
                f"tw,{days[1]},,unresolved_absent,,43.7\n"
                f"us,{days[2]},70,verified,70,\n"
                f"tw,{days[-1]},40.0,verified,42.1,55.0\n"
                "tw,2026-10-23,50,pinned_observed,,\n")
    overlay = release.taiex_trend({"source": source, "status": "verified"}, csv_text.encode())
    assert [r["date"] for r in overlay["rows"]] == days
    assert [r["taiex_close"] for r in overlay["rows"]] == [r["adjusted_close"] for r in closes]
    assert [(r["score"], r["score_status"]) for r in overlay["rows"][:3]] == [
        (41.8, "archived"), (43.7, "recomputed"), (None, "missing")
    ]
    assert overlay["rows"][-1]["score"] == 42.1
    assert overlay["rows"][-1]["score_status"] == "verified"
    assert overlay["rows"][0]["forward_20d_end"] == days[20]
    assert overlay["rows"][0]["forward_20d_pct"] == pytest.approx(
        100 * (closes[20]["adjusted_close"] / closes[0]["adjusted_close"] - 1)
    )
    assert overlay["rows"][-20]["forward_20d_status"] == "pending"
    assert overlay["rows"][-21]["forward_20d_status"] == "realized"
    assert release.taiex_trend({"source": source, "status": "unverified"}, csv_text.encode()) is None
    assert release.taiex_trend({"source": {**source, "provider": "Yahoo Finance"}, "status": "verified"},
                               csv_text.encode()) is None

    archive = tmp_path / "taiex-history.json"
    source_rows = [
        {"session_date": "2026-04-13", "close": 36100.30},
        {"session_date": "2026-04-14", "close": 36302.20},
        {"session_date": "2026-07-30", "close": 35012.34},
        {"session_date": days[0], "close": closes[0]["adjusted_close"]},
        {"session_date": "2026-12-03", "close": 41100.25},
    ]
    package = dict(source_url=release.TAIEX_SOURCE, rows=source_rows,
                   months={month: "a" * 64 for month in ("202604", "202607", "202609", "202612")})
    archive.write_bytes(release.canonical(package))
    history = (csv_text
               + "tw,2026-04-13,,unresolved_absent,,92.3\n"
               + "tw,2026-04-14,85.8,unresolved_conflict,,\n"
               + "tw,2026-06-10,,unresolved_absent,,\n"
               + "tw,2026-07-25,50,pinned_observed,,\n"
               + "tw,2026-07-30,,unresolved_conflict,23.6,23.6\n"
               + "tw,2026-12-03,55,pinned_observed,,\n")
    aligned = release.taiex_trend({"source": source, "status": "verified"}, history.encode(), archive)
    by_date = {row["date"]: row for row in aligned["rows"]}
    assert list(by_date)[:4] == ["2026-04-13", "2026-04-14", "2026-06-10", "2026-07-30"]
    assert by_date["2026-04-13"]["score_status"] == "recomputed"
    assert by_date["2026-04-13"]["original_score"] is None
    assert by_date["2026-04-14"]["score_status"] == "conflict" and by_date["2026-04-14"]["score"] is None
    assert by_date["2026-06-10"]["price_status"] == "missing" and by_date["2026-06-10"]["taiex_close"] is None
    assert by_date["2026-07-30"]["score_status"] == "original"
    assert by_date["2026-07-30"]["original_score"] == by_date["2026-07-30"]["recomputed_score"] == 23.6
    # August has no source coverage or score rows between July 30 and the live window.
    assert by_date["2026-07-30"]["forward_20d_status"] == "unavailable"
    assert by_date["2026-07-30"]["forward_20d_pct"] is None
    assert by_date[days[0]]["forward_20d_status"] == "realized"
    assert not {"2026-07-25", "2026-10-23", "2026-12-03"}.intersection(by_date)
    assert aligned["price_archive_sha256"] == release.sha(archive.read_bytes())

    source_rows[3]["close"] += 1
    archive.write_bytes(release.canonical(package))
    with pytest.raises(ValueError, match="closes disagree"):
        release.taiex_trend({"source": source, "status": "verified"}, history.encode(), archive)


def test_taiex_forward_return_preserves_price_gaps_and_matures_on_the_twentieth_session():
    start = date(2024, 1, 2)
    sessions = [(start + timedelta(days=day)).isoformat() for day in range(40)
                if (start + timedelta(days=day)).weekday() < 5][:24]
    rows = [{"date": day, "taiex_close": 100 + i} for i, day in enumerate(sessions)]
    release.add_taiex_forward_returns(rows[:20])
    assert rows[0]["forward_20d_status"] == "pending"
    assert rows[0]["forward_20d_pct"] is None
    release.add_taiex_forward_returns(rows[:21])
    assert rows[0]["forward_20d_end"] == sessions[20]
    assert rows[0]["forward_20d_pct"] == pytest.approx(20)
    assert rows[1]["forward_20d_status"] == "pending"
    rows[21]["taiex_close"] = 999
    release.add_taiex_forward_returns(rows)
    assert rows[0]["forward_20d_pct"] == pytest.approx(20)
    rows[2]["taiex_close"] = None
    release.add_taiex_forward_returns(rows)
    assert rows[0]["forward_20d_status"] == "unavailable"
    assert rows[0]["forward_20d_pct"] is rows[0]["forward_20d_end"] is None


def test_chart_shows_highest_actual_close_only_after_full_window():
    start = date(2025, 1, 1)
    rows = [{"date": (start + timedelta(days=offset)).isoformat(), "index_close": close}
            for offset, close in enumerate([100, 108, 108, *([102] * 17), 97])]
    release.add_taiex_forward_returns(rows[:-1], close_key="index_close")
    assert rows[0]["peak_20d_pct"] is None
    release.add_taiex_forward_returns(rows, close_key="index_close")
    assert rows[0]["forward_20d_pct"] == pytest.approx(-3)
    assert rows[0]["peak_20d_pct"] == pytest.approx(8)
    assert rows[0]["peak_20d_date"] == rows[1]["date"]
    release.add_taiex_forward_returns(rows, {rows[5]["date"]}, close_key="index_close")
    assert rows[0]["forward_20d_status"] == "unavailable" and rows[0]["peak_20d_pct"] is None


def test_private_close_archive_requires_overlap_and_keeps_live_cutoff(tmp_path):
    start = date(2025, 1, 1)
    days = [(start + timedelta(days=offset)).isoformat() for offset in range(8)]
    history = tmp_path / "us-prices.json"
    archive = {"market": "us", "symbol": "SPY", "provider": "Yahoo Finance", "adjusted": True,
               "retrieved_at": "2025-01-08T22:00:00Z", "source_url": release.MARKET_CHARTS["us"][2],
               "rows": [{"session_date": day, "close": 100 + index} for index, day in enumerate(days)]}
    history.write_bytes(release.canonical(archive))
    live = {day: 100 + index for index, day in enumerate(days) if 1 <= index <= 6}
    live[days[6]] = 206  # The current receipt supersedes the provisional archive close.
    window = {"ticker": "SPY", "auto_adjust": True}
    closes, digest, supplemental, factor = release.private_chart_closes(history, "us", window, live)
    assert min(closes) == days[0] and max(closes) == days[6] and closes[days[6]] == 206
    assert digest == release.sha(history.read_bytes())
    assert supplemental == {} and factor == 1
    adjusted = {day: close * .997 for day, close in live.items()}
    closes, _, _, factor = release.private_chart_closes(history, "us", window, adjusted)
    assert factor == pytest.approx(.997) and closes[days[0]] == pytest.approx(99.7)
    live[days[5]] = 911
    with pytest.raises(ValueError, match="do not match"):
        release.private_chart_closes(history, "us", window, live)


@pytest.mark.parametrize("market", ["tw", "us", "jp", "kr", "eu"])
def test_long_chart_connects_verified_windows_after_static_archive_rolls_off(market):
    from src.publication import MARKET_CALENDARS

    calendar, zone, symbol, _ = MARKET_CALENDARS[market]
    if market == "tw":
        symbol = "TAIEX"
    provider = "Taiwan Stock Exchange" if market == "tw" else release.MARKET_CHARTS[market][1]
    end = date(2026, 12, 2)
    days = [d.date().isoformat() for d in get_calendar(calendar).valid_days(window_start(market, end), end)]
    received = "2026-12-02T22:00:00Z"
    rows = [{"session_date": day, "adjusted_close": 100 + i % 20} for i, day in enumerate(days)]
    window = build_price_window(symbol, calendar, zone, received, rows, auto_adjust=market not in ("tw", "eu"))
    source = dict(provider=provider, symbols=[symbol], calendar=calendar, timezone=zone,
                  fetched_at=received, as_of=days[-1], price_window=window)
    history = {row["session_date"]: row["adjusted_close"] for row in rows[:10]}
    factor = .99 if market == "us" else 1
    live = {row["session_date"]: row["adjusted_close"] * factor for row in rows[-8:]}
    live["2026-12-03"] = 123
    joined, receipts = release.bridge_closes(market, history, live, {days[-1]: source})
    assert receipts == [window["sha256"]]
    assert joined[days[21]] == pytest.approx(rows[21]["adjusted_close"] * factor)
    assert all(joined[day] == value for day, value in live.items())
    assert release.bridge_closes(market, history, live, {}) == (live, [])
    wrong = dict(live)
    wrong[days[-2]] += 10
    with pytest.raises(ValueError, match="do not match"):
        release.bridge_closes(market, history, wrong, {days[-1]: source})
    with pytest.raises(release.PublicationError, match="SHA256"):
        release.bridge_closes(market, history, live, {days[-1]: {**source, "price_window": {**window, "sha256": "0"*64}}})


def test_advertised_private_chart_cannot_be_missing_or_from_a_different_version(tmp_path):
    trend = {"rows": [{"date": "2026-12-02", "index_close": 104}]}
    metadata = {"local_trend_sha256": {"us": release.sha(release.canonical(trend))}}
    with pytest.raises(ValueError, match="local chart is absent"):
        release.verify_local_charts(tmp_path, "current", metadata)
    directory = tmp_path / "local-history"
    directory.mkdir()
    asset = directory / "us.json"
    asset.write_bytes(release.canonical({"version": "old", "trend": trend}))
    with pytest.raises(ValueError, match="local chart is absent"):
        release.verify_local_charts(tmp_path, "current", metadata)
    asset.write_bytes(release.canonical({"version": "current", "trend": trend}))
    release.verify_local_charts(tmp_path, "current", metadata)


def test_verified_session_can_link_only_eligible_event():
    ref = {"observed_date": "2026-11-27", "available_at": "2026-11-27T18:10:00Z", "score": 44.8}
    snapshots = {"us": {"2026-11-27": ref}, "tw": {}}
    latest = {"us": ref, "tw": {"observed_date": "2026-11-27"}}
    fact = {"publisher": "Federal Reserve", "title": "Policy announcement",
            "url": "https://www.federalreserve.gov/statement.htm",
            "published_at": "2026-11-27T17:00:00Z", "session_date": "2026-11-27"}
    late = {**fact, "observed_at": "2026-11-27T18:01:00Z"}
    assert release.verified_context({"events": {"us": late}}, snapshots, latest)["events"] == {}

    on_time = {**fact, "observed_at": "2026-11-27T17:30:00Z", "private_response": "not public"}
    result = release.verified_context({"events": {"us": on_time}}, snapshots, latest)
    assert result["events"]["us"]["title"] == "Policy announcement"
    assert ref["event"]["observed_at"] == "2026-11-27T17:30:00Z"
    assert "private_response" not in result["events"]["us"]


def test_prediction_panel_requires_pinned_study_even_with_a_cached_overlay(tmp_path, local_state, monkeypatch):
    out = tmp_path / "site"
    (local_state / release.LOCAL_RESEARCH_SWITCH).touch()
    (local_state / release.LOCAL_RESEARCH_FILE).write_bytes(release.canonical(
        {"schema_version": 1, "price_study": {"tw": {"n": 99}}}))
    saved = local_state / "score-study.json"
    expected = {"tw": {"n": 1116}}
    verified = release.canonical(expected)
    monkeypatch.setattr(release, "STUDY_SHA256", release.sha(verified))
    overlay = out / "data" / release.LOCAL_RESEARCH_FILE
    for content in (None, b"{}", verified):
        if content is not None:
            saved.write_bytes(content)
        release.build_site(local_state, out)
        research = release.load(overlay)["research"]
        if content == verified:
            assert research["price_study"] == expected
        else:
            assert "price_study" not in research


def test_retail_overlay_requires_local_opt_in_and_stays_out_of_bundle(tmp_path, local_state):
    out = tmp_path / "site"
    research = {"schema_version": 1, "retail": {"jp": {"text_en": "Local-use source values"}}}
    local_file = local_state / release.LOCAL_RESEARCH_FILE
    local_file.write_bytes(release.canonical(research))
    first = release.build_site(local_state, out)
    preview_overlay = out / "data" / release.LOCAL_RESEARCH_FILE
    assert not preview_overlay.exists()
    opt_in = local_state / release.LOCAL_RESEARCH_SWITCH
    opt_in.touch()
    second = release.build_site(local_state, out)
    assert first["version"] != second["version"]
    assert first["sha256"]["scores.csv"] == second["sha256"]["scores.csv"]
    assert release.load(preview_overlay) == {"version": second["version"], "research": research}
    pointer = release.safe_pointer(out / "data")
    with ZipFile((out / "data" / pointer["dashboard"]).with_name("moodring-research.zip")) as bundle:
        assert release.LOCAL_RESEARCH_FILE not in bundle.namelist()
        assert b"Local-use source values" not in bundle.read("v1.json")
    preview_overlay.write_bytes(release.canonical({"version": second["version"], "research": {}}))
    with pytest.raises(ValueError, match="local research digest"):
        release.verify_site(out)
    opt_in.unlink()
    assert release.build_site(local_state, out) == first
    assert not preview_overlay.exists()


def test_same_release_stays_immutable_while_status_can_change(tmp_path, local_state):
    out = tmp_path / "site"
    initial = release.build_site(local_state, out)
    (local_state/"health.json").write_text('{"markets":{"tw":{"status":"failed","private":"source debug"}}}')
    next_build = release.build_site(local_state, out)
    assert initial == next_build
    pointer = release.safe_pointer(out/"data")
    folder = (out/"data"/pointer["dashboard"]).parent
    zip_bytes = (folder/"moodring-research.zip").read_bytes()
    assert release.verify_site(out) == initial
    status = json.loads((out/"data/market-health.json").read_bytes())
    assert status["version"] == initial["version"]
    assert status["markets"]["tw"]["status"] == "failed"
    assert "private" not in str(status)
    assert (folder/"moodring-research.zip").read_bytes() == zip_bytes
    (folder/"observations.csv").write_text("corrupt")
    with pytest.raises(ValueError, match="digest mismatch"):
        release.verify_site(out)


def test_verified_cross_market_closes_enter_daily_downloads(tmp_path, local_state):
    data = local_state / "data"
    pointer = release.safe_pointer(data)
    dashboard_path = data / pointer["dashboard"]
    dashboard = release.load(dashboard_path)
    day, received = "2026-12-02", "2026-12-02T22:00:00Z"
    for market, calendar, zone, symbol in (
        ("jp", "JPX", "Asia/Tokyo", "^N225"),
        ("kr", "XKRX", "Asia/Seoul", "^KS11"),
        ("eu", "XPAR", "Europe/Paris", "^STOXX50E"),
    ):
        row = dashboard["markets"][market]
        prices = [{"session_date": day, "adjusted_close": 105.25}]
        row.update(status="verified", observed_date=day, available_at=received, score=55.0)
        row["source"].update(symbols=[symbol], price_window=build_price_window(symbol, calendar, zone, received, prices))
    dashboard_path.write_bytes(release.canonical(dashboard))
    (data / pointer["scores"]).write_text(f"date,us_score,tw_score,jp_score,kr_score,eu_score\n{day},,,55,55,55\n",
                                         encoding="utf-8")
    site = tmp_path / "site"
    release.build_site(local_state, site)
    public_pointer = release.safe_pointer(site / "data")
    bundle = (site / "data" / public_pointer["dashboard"]).parent
    snapshots = release.load(bundle / "v1.json")["snapshots"]
    status = release.load(site / "data/market-health.json")["markets"]
    with (bundle / "observations.csv").open(encoding="utf-8-sig", newline="") as file:
        latest = {row["market"]: row for row in csv.DictReader(file)}
    for market in ("jp", "kr", "eu"):
        snapshot = snapshots[market][day]
        assert status[market]["status"] == "verified"
        assert "price_window" not in snapshot["source"]
        assert snapshot["source_close"] == 105.25
        assert latest[market]["session_date"] == day
        assert latest[market]["source_close"] == "105.25"
        assert latest[market]["source_auto_adjust"] == "true"
        assert float(latest[market]["rsi_weight"]) > 0


def test_research_history_survives_new_refresh_and_rollback(tmp_path, local_state):
    out = tmp_path / "site"
    baseline = release.build_site(local_state, out)
    source = tmp_path / "history.csv"
    source.write_text(
        "market,session_date,score_value,score_status,recomputed_close_score,price_value\n"
        "tw,2009-01-01,,unresolved_absent,23.6,27275.11\n"
    )
    with_history = release.build_site(local_state, out, source)
    assert with_history["version"] != baseline["version"]
    assert release.build_site(local_state, out) == with_history
    assert "price_value" not in (local_state/"history.csv").read_text()
    with pytest.raises(ValueError, match="invalid rollback version"):
        release.rollback_site(out, "../")
    assert release.rollback_site(out, baseline["version"]) == baseline
    assert (out/"data/releases"/with_history["version"]/"moodring-research.zip").is_file()
