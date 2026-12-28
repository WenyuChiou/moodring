#!/usr/bin/env python3
"""Transactional per-market refresh orchestration for the MoodRing v1 site."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
for import_root in (ROOT, ROOT / "src"):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))

from src.publication import MARKETS, provisional_index, waiting_for_index  # noqa: E402


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return copy.deepcopy(default)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _safe_pointer_path(data_dir: Path, value: Any) -> Path:
    if not isinstance(value, str):
        raise ValueError("publication pointer path must be a string")
    root = data_dir.resolve()
    target = (data_dir / value).resolve()
    if target == root or root not in target.parents:
        raise ValueError(f"publication pointer escapes data directory: {value!r}")
    return target


def validate_paths(root: Path, state_dir: Path, output_dir: Path) -> None:
    """Reject targets that could overwrite source data or overlap each other."""

    root, state_dir, output_dir = root.resolve(), state_dir.resolve(), output_dir.resolve()
    protected_subtrees = (root / "docs", root / "data", root / "src", root / "scripts")
    for target in (state_dir, output_dir):
        if target == root or target in root.parents or any(
            target == protected or protected in target.parents for protected in protected_subtrees
        ):
            raise ValueError("state/output must not replace repository or source directories")
    if state_dir == output_dir or state_dir in output_dir.parents or output_dir in state_dir.parents:
        raise ValueError("state and output directories must be distinct and non-nested")
    for target in (state_dir, output_dir):
        if target == Path(target.anchor) or target == Path.home().resolve():
            raise ValueError("state/output target is too broad")


def seed_publication(seed_data_dir: Path, state_data_dir: Path) -> None:
    """Seed only the immutable files referenced by the checked-in pointer."""

    if (state_data_dir / "current.json").exists():
        return
    pointer_path = seed_data_dir / "current.json"
    pointer = _read_json(pointer_path)
    if not isinstance(pointer, dict):
        raise ValueError(f"missing or invalid seed pointer: {pointer_path}")
    state_data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pointer_path, state_data_dir / "current.json")
    for key in ("dashboard", "scores"):
        source = _safe_pointer_path(seed_data_dir, pointer.get(key))
        if not source.is_file():
            raise ValueError(f"seed pointer target is missing: {source}")
        relative = source.relative_to(seed_data_dir.resolve())
        destination = state_data_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def read_observations(state_data_dir: Path) -> dict[str, dict[str, Any]]:
    pointer = _read_json(state_data_dir / "current.json")
    if not isinstance(pointer, dict):
        raise ValueError("state publication pointer is missing or invalid")
    dashboard_path = _safe_pointer_path(state_data_dir, pointer.get("dashboard"))
    dashboard = _read_json(dashboard_path)
    markets = dashboard.get("markets") if isinstance(dashboard, dict) else None
    if not isinstance(markets, dict):
        raise ValueError("state dashboard has no markets object")
    observations: dict[str, dict[str, Any]] = {}
    for market in MARKETS:
        record = markets.get(market)
        if not isinstance(record, dict):
            raise ValueError(f"state dashboard is missing {market} record")
        observations[market] = record
    return observations


def _session_receipt(market: str, observation: Mapping[str, Any]) -> dict[str, Any] | None:
    """Measure a verified receipt between its session close and next open."""

    if observation.get("status") not in {"verified", "closed"}:
        return None
    observed_date = observation.get("observed_date")
    available_at = observation.get("available_at")
    if not isinstance(observed_date, str) or not isinstance(available_at, str):
        return None

    from publication import MARKET_CALENDARS, get_calendar

    calendar_name = MARKET_CALENDARS[market][0]
    calendar = get_calendar(calendar_name)
    session_day = date.fromisoformat(observed_date)
    current = calendar.schedule(start_date=session_day, end_date=session_day)
    following = calendar.schedule(
        start_date=session_day + timedelta(days=1), end_date=session_day + timedelta(days=14)
    )
    if current.empty or following.empty:
        raise ValueError(f"cannot resolve {market} close-to-next-open window for {observed_date}")
    close_at = current.iloc[0]["market_close"].to_pydatetime().astimezone(timezone.utc)
    next_open = following.iloc[0]["market_open"].to_pydatetime().astimezone(timezone.utc)
    received = _parse_time(available_at)
    return {
        "observed_date": observed_date,
        "close_at": _iso(close_at),
        "available_at": _iso(received),
        "next_open_at": _iso(next_open),
        "elapsed_seconds_after_close": round((received - close_at).total_seconds(), 3),
        "before_next_open": close_at <= received < next_open,
    }


def _coverage(
    market: str,
    receipts: Mapping[str, Any],
    now: datetime,
    started_session: str | None = None,
) -> dict[str, Any]:
    """Evaluate a fixed 10-session official-calendar rehearsal window."""

    from publication import MARKET_CALENDARS, get_calendar

    calendar = get_calendar(MARKET_CALENDARS[market][0])
    now = now.astimezone(timezone.utc)
    if started_session is None:
        recent = calendar.schedule(
            start_date=now.date() - timedelta(days=14), end_date=now.date()
        )
        completed = recent[recent["market_close"] <= now]
        if completed.empty:
            return {
                "target": {"before_next_open_sessions": 9, "measured_sessions": 10},
                "started_session": None,
                "sessions": [],
                "elapsed_sessions": 0,
                "before_next_open_sessions": 0,
                "missed_sessions": 0,
                "note": "Measurement only; this ledger does not make an automatic reliability claim.",
            }
        started_session = completed.index[-1].date().isoformat()
    anchor = date.fromisoformat(started_session)
    schedule = calendar.schedule(start_date=anchor, end_date=anchor + timedelta(days=30)).iloc[:11]
    sessions = []
    for index, next_open in zip(schedule.index[:-1], schedule["market_open"].iloc[1:], strict=True):
        session_date = index.date().isoformat()
        receipt = receipts.get(session_date)
        passed = isinstance(receipt, dict) and receipt.get("before_next_open") is True
        expired = next_open.to_pydatetime() <= now
        sessions.append(
            {
                "session_date": session_date,
                "status": "pass" if passed else ("miss" if expired else "pending"),
            }
        )
    elapsed_sessions = sum(item["status"] != "pending" for item in sessions)
    passed_sessions = sum(item["status"] == "pass" for item in sessions)
    return {
        "target": {"before_next_open_sessions": 9, "measured_sessions": 10},
        "started_session": started_session,
        "sessions": sessions,
        "elapsed_sessions": elapsed_sessions,
        "before_next_open_sessions": passed_sessions,
        "missed_sessions": elapsed_sessions - passed_sessions,
        "note": "Measurement only; this ledger does not make an automatic reliability claim.",
    }


def recent_coverage(market, receipts, now, started_session):
    """Roll past the initial rehearsal, counting actual exchange closes only."""
    from publication import MARKET_CALENDARS, PUBLICATION_ALLOWANCE, get_calendar

    now = now.astimezone(timezone.utc)
    start = now.date() - timedelta(days=45)
    if started_session:
        start = max(start, date.fromisoformat(started_session))
    calendar = get_calendar(MARKET_CALENDARS[market][0])
    schedule = calendar.schedule(start_date=start, end_date=now.date())
    closes = schedule.loc[schedule["market_close"] <= now, "market_close"].tail(10)
    missing, pending, late = [], [], []
    for session, close in closes.items():
        day = session.date().isoformat()
        receipt = receipts.get(day)
        if isinstance(receipt, dict) and type(receipt.get("before_next_open")) is bool:
            if not receipt["before_next_open"]:
                late.append(day)
        elif now < close.to_pydatetime() + PUBLICATION_ALLOWANCE:
            pending.append(day)
        else:
            missing.append(day)
    return {
        "expected_date": closes.index[-1].date().isoformat() if len(closes) else None,
        "sessions": len(closes),
        "received": len(closes) - len(missing) - len(pending),
        "missing_dates": missing,
        "pending_dates": pending,
        "late_dates": late,
    }


def update_health(
    path: Path,
    observations: Mapping[str, Mapping[str, Any]],
    attempts: Mapping[str, Mapping[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    health = _read_json(path, {})
    if not isinstance(health, dict):
        health = {}
    markets = health.get("markets")
    if not isinstance(markets, dict):
        markets = {}
    for market, attempt in attempts.items():
        previous = markets.get(market)
        entry = dict(previous) if isinstance(previous, dict) else {}
        observation = observations[market]
        receipts = entry.get("receipts")
        if not isinstance(receipts, dict):
            receipts = {}
        if observation.get("status") in {"verified", "closed"}:
            receipt = _session_receipt(market, observation)
            if receipt is not None:
                day = receipt["observed_date"]
                prior = receipts.setdefault(day, receipt)
                if not provisional_index(market, day, receipt["available_at"]):
                    entry["latest_verified"] = {
                        key: observation.get(key)
                        for key in ("status", "observed_date", "available_at", "next_due_at", "score")
                        if observation.get(key) is not None
                    }
                    if provisional_index(market, day, prior["available_at"]):
                        receipts[day] = dict(receipt, superseded=prior)
        entry["receipts"] = receipts
        eligible = {d: r for d, r in receipts.items() if not provisional_index(market, d, r["available_at"])}
        prior_coverage = entry.get("coverage")
        started_session = (
            prior_coverage.get("started_session") if isinstance(prior_coverage, dict) else None
        )
        entry["coverage"] = _coverage(market, eligible, now, started_session)
        entry["recent"] = recent_coverage(market, eligible, now, entry["coverage"]["started_session"])
        entry["last_attempt"] = dict(attempt)
        markets[market] = entry
    health.update({"schema_version": 1, "updated_at": _iso(now), "markets": markets})
    _write_json(path, health)
    return health


def merge_context(
    path: Path,
    collected: Mapping[str, Any] | None,
    observations: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    prior = _read_json(path, {})
    if not isinstance(prior, dict):
        prior = {}
    result = {
        "schema_version": 1,
        "events": dict(prior.get("events", {})) if isinstance(prior.get("events"), dict) else {},
        "behavior": dict(prior.get("behavior", {})) if isinstance(prior.get("behavior"), dict) else {},
        "sessions": dict(prior.get("sessions", {})) if isinstance(prior.get("sessions"), dict) else {},
    }
    collected = collected if isinstance(collected, Mapping) else {}
    for section in ("events", "behavior"):
        incoming = collected.get(section)
        if isinstance(incoming, Mapping):
            for market, value in incoming.items():
                if market in observations and value is not None:
                    result[section][market] = value
    for market, observation in observations.items():
        observed_date = observation.get("observed_date")
        if not isinstance(observed_date, str):
            continue
        market_sessions = result["sessions"].get(market)
        if not isinstance(market_sessions, dict):
            market_sessions = {}
        annotation = dict(market_sessions.get(observed_date, {})) if isinstance(
            market_sessions.get(observed_date), dict
        ) else {}
        event = result["events"].get(market)
        behavior = result["behavior"].get(market)
        if isinstance(event, Mapping) and event.get("session_date") == observed_date:
            annotation.setdefault("event", event)
        if isinstance(behavior, Mapping) and behavior.get("session_date") == observed_date:
            annotation.setdefault("behavior", behavior)
        if annotation:
            market_sessions[observed_date] = annotation
        result["sessions"][market] = market_sessions
    _write_json(path, result)
    return result


def _default_runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=False, text=True, capture_output=True, **kwargs)


def _attempt_document(path: Path) -> dict[str, Any]:
    try:
        value = _read_json(path)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _market_receipt(data_dir: Path, market: str, previous_attempt: Any, status: str) -> dict[str, Any]:
    """Read only the new, matching terminal receipt of this market's process."""
    latest = _attempt_document(data_dir / "update_status.json")
    attempt_id = latest.get("attempt_id")
    if (not isinstance(attempt_id, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt_id)
            or attempt_id == previous_attempt or latest.get("schema_version") != 1
            or latest.get("status") != status or latest.get("requested_markets") != [market]):
        return {}
    receipt_path = data_dir / "attempts" / f"{attempt_id}.json"
    if _attempt_document(receipt_path) != latest:
        return {}
    results = latest.get("market_results")
    result = results.get(market) if isinstance(results, dict) else None
    if not isinstance(result, dict):
        return {}
    return {"result": result, "receipt": f"data/attempts/{attempt_id}.json", "document": latest}


def _source_failure(data_dir: Path, market: str, previous_attempt: Any) -> dict[str, str]:
    terminal = _market_receipt(data_dir, market, previous_attempt, "failed")
    row = terminal.get("result", {})
    if row.get("status") != "failed" or not isinstance(row.get("error"), str):
        return {}
    return {"reason": row["error"][:500], "receipt": terminal["receipt"]}


def _stoxx_issuer(observation: Mapping[str, Any]) -> bool:
    source = observation.get("source")
    return isinstance(source, dict) and source.get("provider") == "STOXX"


def _late_stoxx_close(data_dir: Path, reason: str, now: datetime) -> bool:
    """Only retry a missing successor to a verified issuer close during its publication window."""
    from src.publication import PUBLICATION_ALLOWANCE, PublicationError, calendar_session

    day = now.astimezone(timezone.utc).date().isoformat()
    if reason != f"PublicationError: eu: STOXX source omitted the last completed session {day}":
        return False
    previous = read_observations(data_dir)["eu"]
    if previous.get("status") not in {"verified", "closed"} or not _stoxx_issuer(previous):
        return False
    try:
        _, due = calendar_session("eu", previous.get("observed_date", ""))
    except (ValueError, TypeError, PublicationError):
        return False
    close = _parse_time(due) - PUBLICATION_ALLOWANCE
    return (previous.get("next_due_at") == due and close.date().isoformat() == day
            and close <= now < _parse_time(due))


def _stoxx_retry_matches(
    data_dir: Path, previous_attempt: Any, previous_pointer: bytes, expected: str,
) -> bool:
    """Bind the retry to this immutable release, its predecessor, and the new terminal receipt."""
    current = read_observations(data_dir)["eu"]
    if current.get("status") != "verified" or current.get("observed_date") != expected or not _stoxx_issuer(current):
        return False
    terminal = _market_receipt(data_dir, "eu", previous_attempt, "published")
    if not terminal:
        return False
    receipt = terminal["document"]
    pointer = _attempt_document(data_dir / "current.json")
    version = pointer.get("version")
    base = json.loads(previous_pointer).get("version")
    return (
        isinstance(version, str) and bool(version) and pointer.get("attempt_id") == receipt["attempt_id"]
        and bool(base) and receipt.get("base_version") == receipt.get("previous_version") == base
        and receipt.get("published_version") == version
        and pointer.get("dashboard") == f"releases/{version}/dashboard.json"
        and pointer.get("scores") == f"releases/{version}/scores.csv"
        and all(current.get(key) and terminal["result"].get(key) == current[key]
                for key in ("status", "observed_date", "available_at", "next_due_at"))
    )


def _run_market(
    root: Path,
    state_dir: Path,
    market: str,
    timeout: float,
    runner: Callable[..., subprocess.CompletedProcess[str]],
    now: datetime,
    *,
    check_transient: bool = False,
    is_retry: bool = False,
    expected_session: str | None = None,
) -> dict[str, Any]:
    if waiting_for_index(market, now):
        return {"attempted_at": _iso(now), "last_attempt_at": _iso(now), "finished_at": _iso(now),
                "status": "pending", "outcome": "pending"}
    started = time.monotonic()
    data_dir = state_dir / "data"
    pointer_path = data_dir / "current.json"
    prior_pointer = pointer_path.read_bytes()
    releases_dir = data_dir / "releases"
    prior_releases = set(releases_dir.iterdir())
    prior_attempt = _attempt_document(data_dir / "update_status.json").get("attempt_id")
    command = [
        sys.executable,
        str(root / "src" / "daily_update.py"),
        "--data-dir",
        str(data_dir),
        f"--{market}",
        "--timeout",
        str(timeout),
    ]
    if market == "tw":
        from scripts.moodring_release import PUBLIC_SWITCH

        command.append("--twse")
        if (state_dir / PUBLIC_SWITCH).is_file():
            command.append("--twse-confirm-backup")
    timed_out = False
    try:
        completed = runner(command, cwd=root, timeout=max(30.0, timeout * 8))
        returncode = int(completed.returncode)
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        outcome = "succeeded" if returncode == 0 else "failed"
        error = None if returncode == 0 else (stderr.strip().splitlines()[-1] if stderr.strip() else f"exit {returncode}")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode, outcome = 124, "failed"
        stdout, stderr = exc.stdout or "", exc.stderr or ""
        error = f"TimeoutExpired: {exc.timeout}s"
    suffix = "-retry" if is_retry else ""
    log_path = state_dir / "logs" / f"{now.strftime('%Y%m%dT%H%M%SZ')}-{market}{suffix}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists():
        log_path = log_path.with_stem(f"{log_path.stem}-{uuid4().hex}")
    log_path.write_text(f"$ {' '.join(command)}\n\nSTDOUT\n{stdout}\nSTDERR\n{stderr}\n", encoding="utf-8")
    result: dict[str, Any] = {
        "attempted_at": _iso(now),
        "last_attempt_at": _iso(now),
        "finished_at": _iso(_utc_now()),
        "outcome": outcome,
        "returncode": returncode,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "log": str(log_path.relative_to(state_dir)).replace("\\", "/"),
    }
    if outcome == "succeeded" and "--twse-confirm-backup" in command:
        terminal = _market_receipt(data_dir, market, prior_attempt, "published")
        row = terminal.get("result", {})
        reason = row.get("confirmed_backup")
        if row.get("status") == "verified" and reason in ("transport", "latest_missing"):
            result["confirmed_backup"] = reason
    if outcome == "succeeded" and expected_session:
        # An exit code alone cannot authorize replacing yesterday's verified series.
        try:
            if not _stoxx_retry_matches(data_dir, prior_attempt, prior_pointer, expected_session):
                outcome, error = "failed", f"{market}: retry did not verify the STOXX close {expected_session}"
        except (OSError, ValueError) as exc:
            outcome, error = "failed", f"{market}: invalid retry publication: {exc}"
        result["outcome"] = outcome
    if error:
        result["error"] = error[:500]
    pointer_changed = outcome == "failed" and (
        not pointer_path.exists() or pointer_path.read_bytes() != prior_pointer
    )
    if pointer_changed:
        from scripts.moodring_release import write_atomic

        write_atomic(pointer_path, prior_pointer)
        result["pointer_restored"] = True
    if outcome == "failed":
        # A timeout can leave a release bundle even before the pointer moves.
        # Keep it for diagnosis outside the directory read by historical exports.
        rejected = []
        for release in sorted(set(releases_dir.iterdir()) - prior_releases):
            if release.is_dir():
                target = state_dir / "rejected-releases" / f"{release.name}-{uuid4().hex}"
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(release, target)
                rejected.append(target.relative_to(state_dir).as_posix())
        if rejected:
            result["rejected_releases"] = rejected
    if outcome == "failed":
        failure = _source_failure(data_dir, market, prior_attempt)
        if failure:
            result["source_failure"] = failure
        if not check_transient or pointer_changed:
            return result
        # A newly received but incomplete provider window can be transient.
        # Fetch the whole window again. Never splice prices or retry conflicts.
        incomplete = failure and re.fullmatch(
            rf"PublicationError: {market}: (?:provider returned NaN price rows|"
            r"missing internal exchange session\(s\): \d{4}-\d{2}-\d{2}(?:, \d{4}-\d{2}-\d{2}){0,2})",
            failure["reason"],
        )
        if market == "eu" and failure and _late_stoxx_close(data_dir, failure["reason"], now):
            result["transient_failure"] = failure
            result["expected_session"] = now.astimezone(timezone.utc).date().isoformat()
        elif incomplete or (failure and re.match(
            r"^(?:(?:ReadTimeout|ConnectTimeout|Timeout|ConnectionError|DNSError|YFRateLimitError):"
            r"|HTTPError: (?:408|429|5\d\d) (?:Client|Server) Error:)",
            failure["reason"],
        )):
            result["transient_failure"] = failure
        elif timed_out and not failure:
            # A timeout killed the attempt before the verified pointer changed.
            result["transient_failure"] = {"reason": error}
    return result


def _swap_directories(replacements: list[tuple[Path, Path]]) -> None:
    token = f"{os.getpid()}-{time.time_ns()}"
    backups: list[tuple[Path, Path | None]] = []
    installed: list[Path] = []
    try:
        for source, target in replacements:
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = target.with_name(f".{target.name}.{token}.backup") if target.exists() else None
            if backup is not None:
                os.replace(target, backup)
            backups.append((target, backup))
            os.replace(source, target)
            installed.append(target)
    except Exception:
        for target in reversed(installed):
            if target.exists():
                shutil.rmtree(target)
        for target, backup in reversed(backups):
            if backup is not None and backup.exists():
                os.replace(backup, target)
        raise
    for _, backup in backups:
        if backup is not None:
            shutil.rmtree(backup)


def _merge_public_releases(archive: Path, site_releases: Path) -> None:
    """Merge prior sanitized releases, refusing mutable version collisions."""

    if archive.exists():
        for source in archive.rglob("*"):
            relative = source.relative_to(archive)
            destination = site_releases / relative
            if source.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            elif destination.exists():
                if destination.read_bytes() != source.read_bytes():
                    raise ValueError(f"public release collision changed bytes: {relative}")
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)


def _archive_public_releases(state_dir: Path, site_dir: Path) -> None:
    releases = site_dir / "data" / "releases"
    if not releases.is_dir():
        raise ValueError("validated site has no immutable data/releases directory")
    destination = state_dir / "public-releases"
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(releases, destination)


def refresh(
    root: Path,
    state_dir: Path,
    output_dir: Path,
    *,
    seed_data_dir: Path | None = None,
    history_csv: Path | None = None,
    markets: Sequence[str] | None = None,
    timeout: float = 20.0,
    now: datetime | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = _default_runner,
    context_collector: Callable[..., Mapping[str, Any]] | None = None,
    site_builder: Callable[..., Any] | None = None,
    retry_transient: bool = False,
) -> dict[str, Any]:
    """Refresh independently, then atomically install valid state and site output."""

    root, state_dir, output_dir = root.resolve(), state_dir.resolve(), output_dir.resolve()
    validate_paths(root, state_dir, output_dir)
    requested = tuple(markets) if markets is not None else ("us", "tw")
    if not requested or any(market not in MARKETS for market in requested):
        raise ValueError(f"select at least one supported market: {', '.join(MARKETS)}")
    requested = tuple(market for market in MARKETS if market in requested)
    clock_override = now.astimezone(timezone.utc) if now is not None else None
    seed_data_dir = (seed_data_dir or root / "docs" / "data").resolve()
    state_dir.parent.mkdir(parents=True, exist_ok=True)
    output_dir.parent.mkdir(parents=True, exist_ok=True)

    from publication import _FileLock, _lock_path

    with _FileLock(_lock_path(state_dir, "v1-refresh"), timeout=0.1), tempfile.TemporaryDirectory(
        prefix="moodring-refresh-", dir=state_dir.parent
    ) as scratch:
        scratch_path = Path(scratch)
        candidate_state = scratch_path / "state"
        staged_site = scratch_path / "site"
        if state_dir.exists():
            shutil.copytree(state_dir, candidate_state)
        else:
            candidate_state.mkdir()
        seed_publication(seed_data_dir, candidate_state / "data")

        started = time.monotonic()
        attempts = {
            market: _run_market(
                root, candidate_state, market, timeout, runner, clock_override or _utc_now(),
                check_transient=retry_transient,
            )
            for market in requested
        }
        for market, first_attempt in attempts.items():
            if first_attempt.get("transient_failure"):
                # Count time spent on other markets. A tardy STOXX file can take
                # several minutes. Limit the extra wait to the first 12 minutes
                # of the refresh, leaving room for validation in the 25-minute job.
                if clock_override is None:
                    elapsed = max(0, (_utc_now() - _parse_time(first_attempt["finished_at"])).total_seconds())
                    wait = 60 - elapsed
                    if first_attempt.get("expected_session"):
                        remaining = 12 * 60 - (time.monotonic() - started)
                        wait = max(wait, min(10 * 60 - elapsed, remaining))
                    if wait > 0:
                        time.sleep(wait)
                retry = _run_market(root, candidate_state, market, timeout, runner, clock_override or _utc_now(),
                                    is_retry=True, expected_session=first_attempt.get("expected_session"))
                retry["first_attempt"] = first_attempt
                attempts[market] = retry
        observations = read_observations(candidate_state / "data")
        selected = {market: observations[market] for market in requested}
        for market, observation in selected.items():
            attempt = attempts[market]
            if attempt["outcome"] == "pending":
                continue
            due = observation.get("next_due_at")
            if attempt["outcome"] == "succeeded" and due and _parse_time(due) <= _parse_time(attempt["attempted_at"]):
                attempt["outcome"] = "failed"
                attempt["error"] = f"{market}: saved observation {observation['observed_date']} expired at {due}"
            attempts[market]["status"] = (
                observation["status"]
                if attempts[market]["outcome"] == "succeeded"
                and observation.get("status") in {"verified", "closed"}
                else "failed"
            )
        context_error = None
        try:
            if context_collector is None:
                from src.market_context import collect_context

                context_collector = collect_context
            collected = context_collector(candidate_state, selected, now=clock_override)
        except Exception as exc:
            collected = None
            context_error = f"{type(exc).__name__}: {exc}"
        merge_context(candidate_state / "context.json", collected, selected)
        health = update_health(candidate_state / "health.json", selected, attempts, clock_override or _utc_now())
        if context_error:
            health["context_attempt"] = {"outcome": "failed", "error": context_error[:500]}
            _write_json(candidate_state / "health.json", health)

        from scripts.moodring_release import LOCAL_RESEARCH_FILE, LOCAL_RESEARCH_SWITCH, PUBLIC_SWITCH

        if (candidate_state / PUBLIC_SWITCH).is_file():
            from scripts.public_evidence import update_forward
            if clock_override is not None:
                raise ValueError("Public observations require the actual collection time")
            update_forward(candidate_state, selected, attempts)
        elif (candidate_state / LOCAL_RESEARCH_SWITCH).is_file():
            from scripts.moodring_local_research import collect_local_research

            ledger = state_dir.parent / "forward-tw" / "ledger.sqlite3"
            overlay = collect_local_research(candidate_state, observations, ledger, historical_replay=clock_override is not None)
            _write_json(candidate_state / LOCAL_RESEARCH_FILE, overlay)

        if site_builder is None:
            from scripts.moodring_release import build_site

            site_builder = build_site
        site_builder(candidate_state, staged_site, history_csv=history_csv)
        if not staged_site.is_dir() or not any(staged_site.iterdir()):
            raise ValueError("site builder produced no validated artifact")
        if not (candidate_state / PUBLIC_SWITCH).is_file():
            _merge_public_releases(candidate_state / "public-releases", staged_site / "data" / "releases")
            _archive_public_releases(candidate_state, staged_site)
        _swap_directories([(candidate_state, state_dir), (staged_site, output_dir)])

    return {
        "status": "completed",
        "attempts": attempts,
        "recent": {market: health["markets"][market]["recent"] for market in requested},
        "context": "failed" if context_error else "succeeded",
        "state_dir": str(state_dir),
        "output_dir": str(output_dir),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh MoodRing v1 state and build a validated site artifact")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed-data-dir", type=Path)
    parser.add_argument("--history-csv", type=Path)
    parser.add_argument("--market", choices=MARKETS, action="append",
                        help="repeat to select specific markets (defaults to US and TW)")
    parser.add_argument("--fail-on-market-error", action="store_true",
                        help="exit 2 if an attempted market failed after installing the validated site")
    parser.add_argument("--retry-transient", action="store_true",
                        help="retry each confirmed transient failure once, after checking the other markets")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()
    try:
        result = refresh(
            args.root,
            args.state_dir,
            args.output_dir,
            seed_data_dir=args.seed_data_dir,
            history_csv=args.history_csv,
            markets=args.market,
            timeout=args.timeout,
            retry_transient=args.retry_transient,
        )
    except Exception as exc:
        print(f"[REFRESH FAILED] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    failures = [market for market, attempt in result["attempts"].items() if attempt["status"] == "failed"]
    if args.fail_on_market_error and failures:
        print(f"[MARKET REFRESH INCOMPLETE] {', '.join(failures)}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
