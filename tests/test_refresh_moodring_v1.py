from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import refresh_moodring_v1 as refresh
from scripts.moodring_release import snapshot_index
from src.publication import write_attempt_status


NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
MARKETS = ("us", "tw", "jp", "kr", "eu")


def _record(market: str, *, status: str = "unverified", score: float = 40.0) -> dict:
    return {
        "status": status,
        "score": score,
        "source": {},
        "observed_date": "2026-12-01",
        "available_at": {
            "us": "2026-12-01T22:00:00Z", "tw": "2026-12-01T06:00:00Z", "jp": "2026-12-01T07:00:00Z",
            "kr": "2026-12-01T07:00:00Z", "eu": "2026-12-01T17:00:00Z",
        }[market],
    }


def _publication(data_dir: Path, records: dict[str, dict], version: str = "seed") -> None:
    release = data_dir / "releases" / version
    release.mkdir(parents=True)
    (release / "dashboard.json").write_text(
        json.dumps({"version": version, "markets": records}), encoding="utf-8"
    )
    scores_header = ",".join(["date", *(f"{market}_score" for market in MARKETS)])
    (release / "scores.csv").write_text(scores_header + "\n", encoding="utf-8")
    (data_dir / "current.json").write_text(
        json.dumps(
            {
                "version": version,
                "dashboard": f"releases/{version}/dashboard.json",
                "scores": f"releases/{version}/scores.csv",
            }
        ),
        encoding="utf-8",
    )


def _builder(state_dir: Path, output_dir: Path, history_csv=None) -> None:
    observations = refresh.read_observations(state_dir / "data")
    output_dir.mkdir(parents=True)
    release_dir = output_dir / "data" / "releases" / "public-v1"
    release_dir.mkdir(parents=True)
    (release_dir / "dashboard.json").write_text("{}\n", encoding="utf-8")
    (output_dir / "index.html").write_text(
        f"US {observations['us']['score']} TW {observations['tw']['score']}", encoding="utf-8"
    )


@pytest.mark.parametrize("public", [False, True])
def test_twse_backup_is_limited_to_public_refresh(tmp_path, public):
    from scripts.moodring_release import PUBLIC_SWITCH, LOCAL_RESEARCH_SWITCH

    _publication(tmp_path / "data", {"tw": _record("tw")})
    (tmp_path / (PUBLIC_SWITCH if public else LOCAL_RESEARCH_SWITCH)).touch()
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        if len(commands) == 1:
            write_attempt_status(tmp_path / "data", {
                "attempt_id": "a" * 32, "status": "published", "requested_markets": ["tw"],
                "started_at": "2026-12-02T12:00:00Z", "base_version": "seed", "previous_version": "seed",
                "market_results": {"tw": {"status": "verified", "confirmed_backup": "transport"}},
            })
        return subprocess.CompletedProcess(command, 0, "fixture")

    result = refresh._run_market(tmp_path, tmp_path, "tw", 15, runner, NOW)
    refresh._run_market(tmp_path, tmp_path, "us", 15, runner, NOW)
    assert "--twse" in commands[0] and ("--twse-confirm-backup" in commands[0]) is public
    assert "--twse-confirm-backup" not in commands[1]
    assert result.get("confirmed_backup") == ("transport" if public else None)
    repeated = refresh._run_market(tmp_path, tmp_path, "tw", 15, runner, NOW)
    assert "confirmed_backup" not in repeated


def _source_failure(data_dir, reason, *, market="tw", attempt_id="a" * 32):
    write_attempt_status(data_dir, {
        "attempt_id": attempt_id,
        "started_at": "2026-12-02T12:00:00Z",
        "status": "failed",
        "base_version": "seed",
        "previous_version": "seed",
        "requested_markets": [market],
        "market_results": {market: {"status": "failed", "error": reason}},
    })


def test_partial_source_failure_keeps_prior_market_and_builds(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    seed = root / "docs" / "data"
    seed.mkdir(parents=True)
    _publication(seed, {market: _record(market) for market in MARKETS})
    (root / "src").mkdir()
    (root / "src" / "daily_update.py").write_text("# test entrypoint\n", encoding="utf-8")

    commands: list[list[str]] = []

    def runner(command, **kwargs):
        commands.append(command)
        data_dir = Path(command[command.index("--data-dir") + 1])
        if "--us" in command:
            current = refresh.read_observations(data_dir)
            current["us"] = _record("us", status="verified", score=55.0)
            _publication(data_dir, current, "us-success")
            return subprocess.CompletedProcess(command, 0, "published\n", "")
        if "--jp" in command:
            current = refresh.read_observations(data_dir)
            current["jp"] = _record("jp", status="closed")
            _publication(data_dir, current, "jp-closed")
            return subprocess.CompletedProcess(command, 0, "carried\n", "")
        return subprocess.CompletedProcess(command, 1, "", "provider unavailable\n")

    context = {
        "events": {"us": {"title": "Fed event", "session_date": "2026-12-01"}, "tw": None},
        "behavior": {"tw": {"metric": "turnover", "session_date": "2026-12-01"}},
    }
    state, site = tmp_path / "state", tmp_path / "site"
    result = refresh.refresh(
        root,
        state,
        site,
        seed_data_dir=seed,
        markets=MARKETS,
        runner=runner,
        context_collector=lambda *_args, **_kwargs: context,
        site_builder=_builder,
        now=NOW,
    )

    assert {market: attempt["status"] for market, attempt in result["attempts"].items()} == {
        "us": "verified", "tw": "failed", "jp": "closed", "kr": "failed", "eu": "failed",
    }
    requested_flags = {f"--{market}" for market in MARKETS}
    assert [requested_flags.intersection(command) for command in commands] == [{f"--{market}"} for market in MARKETS]
    assert ["--twse" in command for command in commands] == [False, True, False, False, False]
    observations = refresh.read_observations(state / "data")
    assert observations["us"]["score"] == 55.0
    assert observations["tw"]["score"] == 40.0
    health = json.loads((state / "health.json").read_text(encoding="utf-8"))
    assert health["markets"]["us"]["latest_verified"]["observed_date"] == "2026-12-01"
    assert health["markets"]["tw"]["last_attempt"]["outcome"] == "failed"
    assert "latest_verified" not in health["markets"]["tw"]
    assert health["markets"]["jp"]["last_attempt"]["status"] == "closed"
    assert health["markets"]["jp"]["latest_verified"]["status"] == "closed"
    receipt = health["markets"]["us"]["receipts"]["2026-12-01"]
    assert receipt["before_next_open"] is True
    assert health["markets"]["us"]["coverage"]["target"] == {
        "before_next_open_sessions": 9,
        "measured_sessions": 10,
    }
    saved_context = json.loads((state / "context.json").read_text(encoding="utf-8"))
    assert saved_context["sessions"]["us"]["2026-12-01"]["event"]["title"] == "Fed event"
    assert (site / "index.html").read_text(encoding="utf-8") == "US 55.0 TW 40.0"
    assert (state / "public-releases" / "public-v1" / "dashboard.json").is_file()
    assert json.loads((seed / "releases" / "seed" / "dashboard.json").read_text())["markets"]["us"]["score"] == 40.0


def test_local_overlay_failure_leaves_scores_and_regime_lane_available(tmp_path, monkeypatch):
    from src import retail_evidence
    from scripts.moodring_release import LOCAL_RESEARCH_FILE, LOCAL_RESEARCH_SWITCH

    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    _publication(state / "data", {market: _record(market) for market in MARKETS})
    (state / LOCAL_RESEARCH_SWITCH).touch()

    def unavailable(*args, **kwargs):
        raise RuntimeError("do not expose provider diagnostics")

    monkeypatch.setattr(retail_evidence, "collect_retail_evidence", unavailable)
    result = refresh.refresh(
        root, state, site, markets=("tw",), runner=lambda args, **kwargs: subprocess.CompletedProcess(args, 1),
        context_collector=lambda *_args, **_kwargs: {}, site_builder=_builder,
    )

    assert result["status"] == "completed"
    assert refresh.read_observations(state / "data")["tw"]["score"] == 40.0
    research = json.loads((state / LOCAL_RESEARCH_FILE).read_text(encoding="utf-8"))
    assert research["retail"] == {}
    assert research["taiwan_regimes"]["status"] == "evidence_insufficient"
    assert research["taiwan_regimes"]["current_regime"] is None


def test_explicit_historical_refresh_cannot_read_live_research(tmp_path, monkeypatch):
    from src import retail_evidence
    from scripts import tw_forward_regime
    from scripts.moodring_release import LOCAL_RESEARCH_FILE, LOCAL_RESEARCH_SWITCH

    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    _publication(state / "data", {market: _record(market) for market in MARKETS})
    (state / LOCAL_RESEARCH_SWITCH).touch()

    def future(*args, **kwargs):
        pytest.fail("historical refresh tried to read a current source or sealed study")

    monkeypatch.setattr(retail_evidence, "collect_retail_evidence", future)
    monkeypatch.setattr(tw_forward_regime, "evaluate", future)
    refresh.refresh(
        root, state, site, markets=("tw",), runner=lambda args, **kwargs: subprocess.CompletedProcess(args, 1),
        context_collector=lambda *_args, **_kwargs: {}, site_builder=_builder, now=NOW,
    )
    research = json.loads((state / LOCAL_RESEARCH_FILE).read_text(encoding="utf-8"))
    assert research == {"schema_version": 1, "retail": {}, "taiwan_regimes": None}


def test_targeted_markets_preserve_skipped_health_and_run_once(tmp_path: Path) -> None:
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    seeded = {market: _record(market) for market in MARKETS}
    seeded["eu"] = _record("eu", status="verified", score=63.0)
    _publication(state / "data", seeded)
    previous_us = {"last_attempt": {"status": "failed", "attempted_at": "2026-12-01T22:00:00Z"}, "receipts": {}}
    (state / "health.json").write_text(json.dumps({"schema_version": 1, "markets": {"us": previous_us}}), encoding="utf-8")
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        if "--eu" in command:
            raise subprocess.TimeoutExpired(command, 30)
        data_dir = Path(command[command.index("--data-dir") + 1])
        observations = refresh.read_observations(data_dir)
        observations["kr"] = _record("kr", status="verified", score=57.0)
        _publication(data_dir, observations, "kr-current")
        return subprocess.CompletedProcess(command, 0, "published", "")

    def collect_context(_state, observations, **kwargs):
        assert set(observations) == {"kr", "eu"}
        return {"events": {"us": {"title": "Skipped", "session_date": "2026-12-01"}}}

    result = refresh.refresh(
        root, state, site, markets=("eu", "kr", "kr"), runner=runner,
        context_collector=collect_context, site_builder=_builder, now=NOW,
    )
    assert list(result["attempts"]) == ["kr", "eu"]
    assert result["attempts"]["kr"]["status"] == "verified"
    assert (result["attempts"]["eu"]["status"], result["attempts"]["eu"]["returncode"]) == ("failed", 124)
    assert len(commands) == 2
    actual = refresh.read_observations(state / "data")
    assert actual["kr"]["score"] == 57.0
    assert {m: actual[m] for m in seeded if m != "kr"} == {m: seeded[m] for m in seeded if m != "kr"}
    health = json.loads((state / "health.json").read_text(encoding="utf-8"))["markets"]
    assert set(health) == {"us", "kr", "eu"}
    assert health["us"] == previous_us
    assert health["eu"]["latest_verified"]["score"] == 63.0
    assert health["eu"]["last_attempt"]["status"] == "failed"
    assert json.loads((state / "context.json").read_text(encoding="utf-8"))["events"] == {}


@pytest.mark.parametrize("reason", [
    "ReadTimeout: HTTPSConnectionPool(host='www.twse.com.tw', port=443): Read timed out.",
    "DNSError: Could not resolve host",
    "HTTPError: 429 Client Error: Too Many Requests for url: https://www.twse.com.tw/",
    "HTTPError: 502 Server Error: Bad Gateway for url: https://www.twse.com.tw/",
    "PublicationError: tw: missing internal exchange session(s): 2026-12-16",
    "PublicationError: tw: provider returned NaN price rows",
])
def test_retries_only_the_confirmed_transient_market_and_keeps_both_logs(tmp_path, reason):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    initial = {market: _record(market, status="verified") for market in MARKETS}
    _publication(state / "data", initial)
    calls = []

    def runner(command, **kwargs):
        market = "tw" if "--tw" in command else "us"
        calls.append(market)
        data_dir = Path(command[command.index("--data-dir") + 1])
        if market == "us":
            return subprocess.CompletedProcess(command, 0)
        if calls.count("tw") == 1:
            _source_failure(data_dir, reason)
            return subprocess.CompletedProcess(command, 1, "", "[UPDATE FAILED] source validation failed for: tw")
        revised = refresh.read_observations(data_dir)
        revised["tw"] = _record("tw", status="verified", score=51)
        _publication(data_dir, revised, "tw-recovered")
        return subprocess.CompletedProcess(command, 0, "published")

    result = refresh.refresh(root, state, site, markets=("tw", "us"), runner=runner,
                             context_collector=lambda *_args, **_kwargs: {}, site_builder=_builder,
                             now=NOW, retry_transient=True)

    assert calls == ["us", "tw", "tw"]
    assert refresh.read_observations(state / "data")["tw"]["score"] == 51
    assert refresh.read_observations(state / "data")["us"] == initial["us"]
    retry = result["attempts"]["tw"]
    initial_attempt = retry["first_attempt"]
    receipt = initial_attempt["transient_failure"]
    assert retry["status"] == "verified" and initial_attempt["returncode"] == 1
    assert (state / receipt["receipt"]).is_file() and receipt["reason"] == reason
    assert retry["log"] != initial_attempt["log"]
    assert "source validation" in (state / initial_attempt["log"]).read_text(encoding="utf-8")
    assert "published" in (state / retry["log"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("scenario", ["stale", "wrong_market", "validation", "timeout_after_validation", "advanced_pointer"])
def test_does_not_retry_unrelated_or_invalid_data_failure(tmp_path, scenario):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    original = {market: _record(market, status="verified") for market in MARKETS}
    _publication(state / "data", original)
    timeout = "ReadTimeout: transient source timeout"
    if scenario == "stale":
        _source_failure(state / "data", timeout)
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        data_dir = Path(command[command.index("--data-dir") + 1])
        if scenario == "wrong_market":
            _source_failure(data_dir, timeout, market="jp")
        if scenario in {"validation", "timeout_after_validation"}:
            _source_failure(data_dir, "PublicationError: price window is truncated")
        if scenario == "advanced_pointer":
            _source_failure(data_dir, timeout)
            advanced = {**original, "tw": _record("tw", status="verified", score=51)}
            _publication(data_dir, advanced, "new-pointer")
        if scenario == "timeout_after_validation":
            raise subprocess.TimeoutExpired(command, 30)
        return subprocess.CompletedProcess(command, 1, "", "ReadTimeout: unverified stderr alone")

    result = refresh.refresh(root, state, site, markets=("tw",), runner=runner,
                             context_collector=lambda *_args, **_kwargs: {}, site_builder=_builder,
                             now=NOW, retry_transient=True)

    assert len(calls) == 1
    assert result["attempts"]["tw"]["status"] == "failed"
    assert "first_attempt" not in result["attempts"]["tw"]
    assert refresh.read_observations(state / "data") == original
    assert (site / "index.html").read_text(encoding="utf-8") == "US 40.0 TW 40.0"
    if scenario == "advanced_pointer":
        assert result["attempts"]["tw"]["pointer_restored"] is True
        rejected, = result["attempts"]["tw"]["rejected_releases"]
        assert (state / rejected / "dashboard.json").is_file()
        assert not (state / "data" / "releases" / "new-pointer").exists()


@pytest.mark.parametrize("retry_published", [None, "bundle", "pointer"])
def test_subprocess_timeout_is_retried_once_and_retains_previous_close_if_retry_also_times_out(
    tmp_path, retry_published
):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    original = {market: _record(market, status="verified") for market in MARKETS}
    _publication(state / "data", original)
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        if len(calls) == 2 and retry_published:
            data_dir = Path(command[command.index("--data-dir") + 1])
            pointer = data_dir / "current.json"
            previous = pointer.read_bytes()
            later = {**_record("tw", status="verified", score=51), "observed_date": "2026-12-02",
                     "available_at": "2026-12-02T06:00:00Z"}
            advanced = {**original, "tw": later}
            _publication(data_dir, advanced, "retry-pointer")
            if retry_published == "bundle":
                pointer.write_bytes(previous)
        raise subprocess.TimeoutExpired(command, 30)

    result = refresh.refresh(root, state, site, markets=("tw",), runner=runner,
                             context_collector=lambda *_args, **_kwargs: {}, site_builder=_builder,
                             now=NOW, retry_transient=True)

    assert len(calls) == 2
    latest = result["attempts"]["tw"]
    assert latest["status"] == "failed" and latest["returncode"] == 124
    assert latest["first_attempt"]["returncode"] == 124
    assert refresh.read_observations(state / "data") == original
    assert (site / "index.html").read_text(encoding="utf-8") == "US 40.0 TW 40.0"
    assert latest.get("pointer_restored", False) == (retry_published == "pointer")
    if retry_published:
        rejected, = latest["rejected_releases"]
        assert (state / rejected / "dashboard.json").is_file()
    snapshots = snapshot_index(state / "data", original, "seed")
    assert set(snapshots["tw"]) == {"2026-12-01"}
    assert snapshots["tw"]["2026-12-01"]["score"] == 40.0


@pytest.mark.parametrize(("attempt_status", "strict", "exit_code"), [
    ("failed", False, 0), ("failed", True, 2), ("closed", True, 0),
])
def test_cli_exposes_requested_market_failure_after_artifact_install(monkeypatch, capsys, attempt_status, strict, exit_code):
    command = ["refresh_moodring_v1.py", "--state-dir", "state", "--output-dir", "site", "--market", "eu"]
    monkeypatch.setattr(sys, "argv", [*command, "--fail-on-market-error", "--retry-transient"] if strict else command)

    def fake_refresh(*args, **kwargs):
        assert kwargs["markets"] == ["eu"]
        assert kwargs["retry_transient"] is strict
        return {"status": "completed", "attempts": {"eu": {"status": attempt_status}}}

    monkeypatch.setattr(refresh, "refresh", fake_refresh)
    assert refresh.main() == exit_code
    captured = capsys.readouterr()
    assert json.loads(captured.out)["attempts"]["eu"]["status"] == attempt_status
    assert ("[MARKET REFRESH INCOMPLETE] eu" in captured.err) == (exit_code == 2)


def test_build_failure_preserves_existing_state_and_output(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    seed = root / "docs" / "data"
    seed.mkdir(parents=True)
    _publication(seed, {market: _record(market) for market in MARKETS})
    (root / "src").mkdir()
    (root / "src" / "daily_update.py").write_text("# test entrypoint\n", encoding="utf-8")
    state, site = tmp_path / "state", tmp_path / "site"
    shutil.copytree(seed, state / "data")
    (state / "sentinel.txt").write_text("old-state", encoding="utf-8")
    site.mkdir()
    (site / "index.html").write_text("old-site", encoding="utf-8")

    def failed_runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, "", "offline")

    def failed_builder(*_args, **_kwargs):
        raise ValueError("invalid site")

    with pytest.raises(ValueError, match="invalid site"):
        refresh.refresh(
            root,
            state,
            site,
            seed_data_dir=seed,
            runner=failed_runner,
            context_collector=lambda *_args, **_kwargs: {},
            site_builder=failed_builder,
            now=NOW,
        )
    assert (state / "sentinel.txt").read_text(encoding="utf-8") == "old-state"
    assert not (state / "health.json").exists()
    assert (site / "index.html").read_text(encoding="utf-8") == "old-site"


def test_context_none_preserves_exact_date_and_receipt_is_first_write(tmp_path: Path) -> None:
    context_path = tmp_path / "context.json"
    prior = {
        "events": {"us": {"title": "original", "session_date": "2026-12-01"}},
        "behavior": {},
        "sessions": {"us": {"2026-12-01": {"event": {"title": "original"}}}},
    }
    context_path.write_text(json.dumps(prior), encoding="utf-8")
    observations = {"us": _record("us", status="verified"), "tw": _record("tw")}
    merged = refresh.merge_context(
        context_path,
        {"events": {"us": None}, "behavior": {"tw": None}},
        observations,
    )
    assert merged["events"]["us"]["title"] == "original"
    assert merged["sessions"]["us"]["2026-12-01"]["event"]["title"] == "original"

    health_path = tmp_path / "health.json"
    attempts = {market: {"outcome": "succeeded"} for market in observations}
    refresh.update_health(health_path, observations, attempts, NOW)
    first = json.loads(health_path.read_text())["markets"]["us"]["receipts"]["2026-12-01"]
    observations["us"]["available_at"] = "2026-12-01T22:30:00Z"
    refresh.update_health(health_path, observations, attempts, NOW)
    second = json.loads(health_path.read_text())["markets"]["us"]["receipts"]["2026-12-01"]
    assert second == first


def test_coverage_counts_elapsed_calendar_sessions_without_receipts_as_misses() -> None:
    receipts = {
        "2026-12-01": {"observed_date": "2026-12-01", "before_next_open": True},
    }
    result = refresh._coverage(
        "us",
        receipts,
        datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc),
        "2026-12-01",
    )
    assert result["elapsed_sessions"] == 10
    assert result["before_next_open_sessions"] == 1
    assert result["missed_sessions"] == 9
    assert len(result["sessions"]) == 10


def test_tenth_session_keeps_receipt_window_open_until_the_next_open():
    first = "2026-12-01"
    initial = refresh._coverage("us", {}, datetime(2026,12,1,22,tzinfo=timezone.utc), first)
    days = [row["session_date"] for row in initial["sessions"]]
    receipts = {d: {"before_next_open": True} for d in days[:9]}
    after_tenth_close = refresh._coverage("us", receipts, datetime(2026,12,14,22,tzinfo=timezone.utc), first)
    assert after_tenth_close["sessions"][-1] == {"session_date": "2026-12-14", "status": "pending"}
    assert after_tenth_close["elapsed_sessions"] == 9
    after_next_open = refresh._coverage("us", receipts, datetime(2026,12,15,15,tzinfo=timezone.utc), first)
    assert after_next_open["elapsed_sessions"] == 10
    assert after_next_open["missed_sessions"] == 1


def test_recent_coverage_outlives_fixed_gate_and_respects_each_exchange():
    now = datetime(2026, 12, 15, 13, tzinfo=timezone.utc)
    receipts = {"2026-12-01": {"before_next_open": True}, "2026-12-02": {"before_next_open": False}}
    us = refresh.recent_coverage("us", receipts, now, "2026-12-01")
    tw = refresh.recent_coverage("tw", receipts, now, "2026-12-01")
    assert us["expected_date"] == "2026-12-14"
    assert tw["expected_date"] == "2026-12-15"
    assert tw["sessions"] == 10 and tw["received"] == 1
    assert tw["late_dates"] == ["2026-12-02"]
    assert tw["missing_dates"][-1] == "2026-12-15"
    assert "2026-12-13" not in tw["missing_dates"]
    during_grace = refresh.recent_coverage("tw", {}, now.replace(hour=6), "2026-12-15")
    assert during_grace["pending_dates"] == ["2026-12-15"] and not during_grace["missing_dates"]


def test_successful_child_cannot_hide_expired_observation(tmp_path):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    rows = {m: _record(m, status="verified") for m in MARKETS}
    rows["tw"]["next_due_at"] = "2026-12-02T07:30:00Z"
    _publication(state / "data", rows)
    result = refresh.refresh(root, state, site, markets=("tw",), now=NOW,
                             runner=lambda args, **kw: subprocess.CompletedProcess(args, 0),
                             context_collector=lambda *a, **kw: {}, site_builder=_builder)
    assert result["attempts"]["tw"]["status"] == "failed"
    assert "2026-12-01" in result["attempts"]["tw"]["error"]


def test_final_source_error_survives_retry_and_uses_backoff(tmp_path, monkeypatch):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    _publication(state / "data", {m: _record(m) for m in MARKETS})
    errors = iter([("a", "ReadTimeout: initial"), ("b", "ValueError: wrong source date")])
    sleeps = []
    monkeypatch.setattr(refresh.time, "sleep", sleeps.append)
    monkeypatch.setattr(refresh, "_utc_now", lambda: NOW)

    def runner(command, **kwargs):
        identifier, reason = next(errors)
        _source_failure(Path(command[command.index("--data-dir") + 1]), reason, attempt_id=identifier * 32)
        return subprocess.CompletedProcess(command, 1, "", "source validation failed")

    result = refresh.refresh(root, state, site, markets=("tw",), runner=runner, retry_transient=True,
                             context_collector=lambda *a, **kw: {}, site_builder=_builder)
    final = result["attempts"]["tw"]
    assert sleeps == [60]
    assert final["source_failure"]["reason"] == "ValueError: wrong source date"
    assert final["first_attempt"]["source_failure"]["reason"] == "ReadTimeout: initial"
    assert final["status"] == "failed" and "transient_failure" not in final


_EU_MISSING = "PublicationError: eu: STOXX source omitted the last completed session 2026-12-28"


def _stoxx_previous():
    rows = {m: _record(m, status="verified") for m in MARKETS}
    rows["eu"].update(observed_date="2026-12-24", available_at="2026-12-24T18:41:00Z",
                      next_due_at="2026-12-28T19:00:00Z", source={"provider": "STOXX"})
    return rows


@pytest.mark.parametrize("second", [
    "ready", "missing", "conflict", "unchanged", "wrong_day", "wrong_source", "lost_pointer",
    "no_success_receipt", "other_attempt", "other_publication", "other_base", "other_timestamp", "no_archive",
])
def test_stoxx_late_close_refetches_once_and_requires_the_expected_session(tmp_path, monkeypatch, second):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    original = _stoxx_previous()
    _publication(state / "data", original)
    start = datetime(2026, 12, 28, 18, 26, tzinfo=timezone.utc)
    pauses = []
    calls = []
    monkeypatch.setattr(refresh, "_utc_now", lambda: start + timedelta(seconds=sum(pauses)))
    monkeypatch.setattr(refresh.time, "sleep", pauses.append)

    def runner(command, **kwargs):
        data = Path(command[command.index("--data-dir") + 1])
        if "--us" in command:
            calls.append("us")
            return subprocess.CompletedProcess(command, 0)
        assert "--eu" in command
        calls.append("eu")
        if calls.count("eu") == 1 or second in ("missing", "conflict"):
            reason = _EU_MISSING
            if calls.count("eu") == 2 and second == "conflict":
                reason = "PublicationError: eu: STOXX source fetch or reconciliation failed: prices disagree"
            _source_failure(data, reason, market="eu", attempt_id=str(len(calls)) * 32)
            return subprocess.CompletedProcess(command, 1, "", "source validation failed for: eu")
        if second == "lost_pointer":
            (data / "current.json").rename(data / "interrupted.json")
        if second not in ("unchanged", "lost_pointer"):
            rows = refresh.read_observations(data)
            rows["eu"].update(observed_date="2026-12-28", available_at="2026-12-28T18:36:00Z",
                              next_due_at="2026-12-29T19:00:00Z", score=67.8)
            if second == "wrong_day":
                rows["eu"]["observed_date"] = "2026-12-23"
            if second == "wrong_source":
                rows["eu"]["source"]["provider"] = "Yahoo Finance"
            _publication(data, rows, "eod")
            attempt = "c" * 32
            pointer = json.loads((data / "current.json").read_bytes())
            pointer.update(attempt_id="b" * 32 if second == "other_attempt" else attempt, schema_version=1)
            (data / "current.json").write_text(json.dumps(pointer), encoding="utf-8")
            if second != "no_success_receipt":
                result = {k: rows["eu"][k] for k in ("status", "observed_date", "available_at", "next_due_at")}
                if second == "other_timestamp":
                    result["available_at"] = "2026-12-28T18:28:00Z"
                write_attempt_status(data, {
                    "attempt_id": attempt, "status": "published", "requested_markets": ["eu"],
                    "started_at": "2026-12-28T18:36:00Z", "previous_version": "seed",
                    "base_version": "outdated" if second == "other_base" else "seed",
                    "published_version": "different" if second == "other_publication" else "eod",
                    "market_results": {"eu": result},
                })
                if second == "no_archive":
                    (data / "attempts" / f"{attempt}.json").write_text("{}", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    result = refresh.refresh(root, state, site, markets=("eu", "us"), runner=runner, retry_transient=True,
                             context_collector=lambda *a, **kw: {}, site_builder=_builder)
    assert calls == ["us", "eu", "eu"] and pauses == [600]
    final = result["attempts"]["eu"]
    initial = final["first_attempt"]
    assert initial["transient_failure"]["reason"] == _EU_MISSING
    assert (state / initial["source_failure"]["receipt"]).is_file()
    assert initial["log"] != final["log"] and "transient_failure" not in final
    assert result["attempts"]["us"]["status"] == "verified"
    saved = refresh.read_observations(state / "data")
    health = json.loads((state / "health.json").read_bytes())["markets"]["eu"]
    if second == "ready":
        assert final["status"] == "verified" and saved["eu"]["score"] == 67.8
        assert health["receipts"]["2026-12-28"]["available_at"] == "2026-12-28T18:36:00Z"
    else:
        assert final["status"] == "failed" and saved == original
        assert "2026-12-28" not in health["receipts"]
        if second == "lost_pointer":
            assert final["pointer_restored"] and "invalid retry publication" in final["error"]
        if second not in ("lost_pointer", "missing", "conflict", "unchanged"):
            assert final["pointer_restored"] and len(final["rejected_releases"]) == 1
        if second == "conflict":
            assert "disagree" in final["source_failure"]["reason"]


@pytest.mark.parametrize("case", [
    "stale", "unverified", "previous_gap", "prior_series", "before_close", "wrong_day",
    "conflict", "other_market", "opt_out", "no_receipt", "pointer_changed",
    "expired", "bad_due", "no_date",
])
def test_stoxx_missing_close_retry_is_narrowly_scoped(tmp_path, case):
    rows = _stoxx_previous()
    if case == "bad_due":
        rows["eu"]["next_due_at"] = "2026-12-28T19:10:00Z"
    if case == "no_date":
        del rows["eu"]["observed_date"]
    if case == "unverified":
        rows["eu"]["status"] = "unverified"
    if case == "previous_gap":
        rows["eu"].update(observed_date="2026-12-23", next_due_at="2026-12-24T19:00:00Z")
    if case == "prior_series":
        rows["eu"]["source"]["provider"] = "Yahoo Finance"
    data = tmp_path / "data"
    _publication(data, rows)
    if case == "stale":
        _source_failure(data, _EU_MISSING, market="eu")
    now = datetime(2026, 12, 28, 16 if case == "before_close" else 18, 26, tzinfo=timezone.utc)
    if case == "expired":
        now = now.replace(hour=19)

    def runner(command, **kwargs):
        reason = _EU_MISSING
        if case == "wrong_day":
            reason = reason.replace("2026-12-28", "2026-12-24")
        if case == "conflict":
            reason = "PublicationError: eu: STOXX source fetch or reconciliation failed: " + reason
        if case not in ("no_receipt", "stale"):
            _source_failure(data, reason, market="eu")
        if case == "pointer_changed":
            _publication(data, rows, "partial")
        return subprocess.CompletedProcess(command, 1, "", _EU_MISSING)

    result = refresh._run_market(tmp_path, tmp_path, "us" if case == "other_market" else "eu", 24,
                                 runner, now, check_transient=case != "opt_out")
    assert result["outcome"] == "failed" and "transient_failure" not in result
    assert json.loads((data / "current.json").read_bytes())["version"] == "seed"


@pytest.mark.parametrize("spent, wait", [(0, 600), (350, 370), (710, 60), (800, 60)])
def test_stoxx_retry_limits_extra_time_when_another_market_is_slow(tmp_path, monkeypatch, spent, wait):
    root, state, site = tmp_path / "repo", tmp_path / "state", tmp_path / "site"
    root.mkdir()
    _publication(state / "data", _stoxx_previous())
    now = datetime(2026, 12, 28, 18, 26, tzinfo=timezone.utc)
    calls, sleeps = [], []
    monkeypatch.setattr(refresh, "_utc_now", lambda: now)
    monkeypatch.setattr(refresh.time, "monotonic", lambda: spent if calls else 0)
    monkeypatch.setattr(refresh.time, "sleep", sleeps.append)

    def runner(command, **kwargs):
        calls.append(command)
        if "--us" in command:
            return subprocess.CompletedProcess(command, 0)
        data = Path(command[command.index("--data-dir") + 1])
        _source_failure(data, _EU_MISSING, market="eu", attempt_id=str(len(calls)) * 32)
        return subprocess.CompletedProcess(command, 1)

    result = refresh.refresh(root, state, site, markets=("us", "eu"), runner=runner, retry_transient=True,
                             context_collector=lambda *a, **kw: {}, site_builder=_builder)
    assert len(calls) == 3 and sleeps == [wait]
    assert result["attempts"]["eu"]["status"] == "failed"


def test_path_validation_rejects_source_and_overlapping_targets(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(ValueError, match="repository or source"):
        refresh.validate_paths(root, root / "data", tmp_path / "site")
    with pytest.raises(ValueError, match="non-nested"):
        refresh.validate_paths(root, tmp_path / "state", tmp_path / "state" / "site")


def test_workflow_is_scheduled_and_publication_is_double_gated() -> None:
    workflow = (refresh.ROOT / ".github" / "workflows" / "daily-update.yml").read_text(encoding="utf-8")
    assert "17 */2 * * *" in workflow
    assert "vars.MOODRING_PUBLIC_ENABLED == 'true'" in workflow
    assert "environment:\n      name: github-pages" in workflow
    assert "actions/upload-pages-artifact" in workflow
    assert "actions/deploy-pages" in workflow
    assert "state.tar.gpg" in workflow
    assert ".moodring-state/" not in workflow.split("path: |", 1)[1].split("include-hidden-files", 1)[0]


def test_refresh_and_publish_use_the_same_pinned_market_dependencies():
    workflow = (refresh.ROOT / ".github/workflows/daily-update.yml").read_text(encoding="utf-8")
    requirements = (refresh.ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    for job in workflow.split("\n  publish:\n"):
        assert "python -m pip install -r requirements.txt" in job
    for package in ("yfinance", "pandas", "numpy", "pandas_market_calendars", "exchange_calendars"):
        assert any(line.startswith(package + "==") for line in requirements), package
