#!/usr/bin/env python3
"""Cross-check archived market closes against public primary-source data.

The script intentionally stores only redistributable TWSE and Bank of Korea
responses in the repository evidence directory.  Nikkei and STOXX responses
are cached outside the repository because their sites restrict redistribution;
the report retains their URL, retrieval time, SHA256, and derived observations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import requests
import pandas_market_calendars as mcal


NIKKEI_URL = "https://indexes.nikkei.co.jp/nkave/historical/nikkei_stock_average_daily_en.csv"
TWSE_URL = "https://www.twse.com.tw/indicesReport/MI_5MINS_HIST?response=json&date=20261130"
TWSE_LATEST_URL = "https://openapi.twse.com.tw/v1/indicesReport/MI_5MINS_HIST"
ECOS_URL = (
    "https://ecos.bok.or.kr/api/StatisticSearch/sample/json/en/1/10/"
    "802Y001/D/20261120/20261201/0001000/"
)
STOXX_URL = "https://www.stoxx.com/document/Indices/Current/HistoricalData/h_3msx5e.txt"
ROOT = Path(__file__).resolve().parents[1]
FROZEN_SOURCE_REF = "d217c301f8bd8f8b17cc8528e15383077c14e59f"
FROZEN_RECEIPT_SHA256 = "d3cd1d442303b7d7d5e07097912eba25067898ac4c12e2ca0b374e75822fc7ee"
DEFAULT_SNAPSHOT_GLOB = "data/snapshot_202611*.json"


class SourceDataError(ValueError):
    """A primary-source response is malformed or has the wrong identity."""


@dataclass(frozen=True)
class Observation:
    date: str
    close: float


@dataclass(frozen=True)
class SnapshotInput:
    """A repository path paired with immutable bytes from a pinned Git tree."""

    path: Path
    raw: bytes
    source_ref: str


def _number(value: object, *, field: str) -> float:
    if value is None or str(value).strip() in {"", "-", "--", "null"}:
        raise SourceDataError(f"missing {field}")
    try:
        result = float(str(value).replace(",", ""))
    except ValueError as exc:
        raise SourceDataError(f"invalid {field}: {value!r}") from exc
    if result < 0:
        raise SourceDataError(f"negative {field}: {result}")
    if result == 0 or not math.isfinite(result):
        raise SourceDataError(f"invalid {field}: a positive finite value is required")
    return result


def _validated(rows: Iterable[Observation]) -> list[Observation]:
    result = list(rows)
    if not result:
        raise SourceDataError("response contains no observations")
    seen: set[str] = set()
    for row in result:
        try:
            datetime.strptime(row.date, "%Y-%m-%d")
        except ValueError as exc:
            raise SourceDataError(f"invalid date: {row.date!r}") from exc
        if row.date in seen:
            raise SourceDataError(f"duplicate date: {row.date}")
        seen.add(row.date)
        _number(row.close, field=f"close on {row.date}")
    return sorted(result, key=lambda row: row.date)


def parse_nikkei_csv(raw: bytes) -> list[Observation]:
    # The numeric CSV is ASCII, while the appended copyright sentence has
    # historically used Windows-31J punctuation.
    try:
        text = raw.decode("cp932", errors="strict")
    except UnicodeDecodeError as exc:
        raise SourceDataError("invalid Nikkei CSV encoding") from exc
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != ["Date of Data", "Close", "Open", "High", "Low"]:
        raise SourceDataError(f"unexpected Nikkei columns: {reader.fieldnames!r}")
    rows = []
    for row in reader:
        date_text = (row.get("Date of Data") or "").strip()
        if not re.fullmatch(r"\d{4}/\d{2}/\d{2}", date_text):
            # Nikkei appends a copyright sentence after the CSV rows.
            if date_text.startswith("This material is a copyrightable work"):
                break
            raise SourceDataError(f"invalid Nikkei date: {date_text!r}")
        date = datetime.strptime(date_text, "%Y/%m/%d").strftime("%Y-%m-%d")
        rows.append(Observation(date, _number(row.get("Close"), field="Nikkei close")))
    return _validated(rows)


def _roc_date(value: str) -> str:
    match = re.fullmatch(r"(\d{3})/(\d{2})/(\d{2})", value)
    if not match:
        raise SourceDataError(f"invalid TWSE ROC date: {value!r}")
    year, month, day = map(int, match.groups())
    return f"{year + 1911:04d}-{month:02d}-{day:02d}"


def parse_twse_json(raw: bytes) -> list[Observation]:
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceDataError("invalid TWSE JSON") from exc
    expected_fields = ["日期", "開盤指數", "最高指數", "最低指數", "收盤指數"]
    if payload.get("stat") != "OK" or payload.get("fields") != expected_fields:
        raise SourceDataError("unexpected TWSE MI_5MINS_HIST schema or status")
    if "發行量加權股價指數歷史資料" not in payload.get("title", ""):
        raise SourceDataError("wrong TWSE index identity")
    return _validated(
        Observation(_roc_date(row[0]), _number(row[4], field="TAIEX close"))
        for row in payload.get("data", [])
    )


def parse_twse_latest_json(raw: bytes) -> list[Observation]:
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceDataError("invalid TWSE latest JSON") from exc
    if not isinstance(payload, list):
        raise SourceDataError("unexpected TWSE latest schema")
    rows = []
    for row in payload:
        date_text = str(row.get("Date", ""))
        if not re.fullmatch(r"\d{7}", date_text):
            raise SourceDataError(f"invalid TWSE latest ROC date: {date_text!r}")
        year = int(date_text[:3]) + 1911
        date = f"{year:04d}-{date_text[3:5]}-{date_text[5:7]}"
        rows.append(Observation(date, _number(row.get("ClosingIndex"), field="TAIEX close")))
    return _validated(rows)


def parse_ecos_json(raw: bytes) -> list[Observation]:
    try:
        payload = json.loads(raw)
        rows = payload["StatisticSearch"]["row"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise SourceDataError("invalid ECOS StatisticSearch JSON") from exc
    observations = []
    for row in rows:
        identity = (row.get("STAT_CODE"), row.get("ITEM_CODE1"), row.get("ITEM_NAME1"))
        if identity != ("802Y001", "0001000", "KOSPI"):
            raise SourceDataError(f"wrong ECOS series identity: {identity!r}")
        date_text = str(row.get("TIME", ""))
        if not re.fullmatch(r"\d{8}", date_text):
            raise SourceDataError(f"invalid ECOS date: {date_text!r}")
        date = datetime.strptime(date_text, "%Y%m%d").strftime("%Y-%m-%d")
        observations.append(Observation(date, _number(row.get("DATA_VALUE"), field="KOSPI close")))
    return _validated(observations)


def parse_stoxx_text(raw: bytes) -> list[Observation]:
    text = raw.decode("utf-8-sig", errors="strict")
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    if not reader.fieldnames or reader.fieldnames[:3] != ["Date", "Symbol", "Indexvalue"]:
        raise SourceDataError(f"unexpected STOXX columns: {reader.fieldnames!r}")
    rows = []
    for row in reader:
        if row.get("Symbol") != "SX5E":
            raise SourceDataError(f"wrong STOXX symbol: {row.get('Symbol')!r}")
        try:
            date = datetime.strptime(row["Date"], "%d.%m.%Y").strftime("%Y-%m-%d")
        except (KeyError, ValueError) as exc:
            raise SourceDataError(f"invalid STOXX date: {row.get('Date')!r}") from exc
        rows.append(Observation(date, _number(row.get("Indexvalue"), field="SX5E close")))
    return _validated(rows)


def fetch(url: str, timeout: float = 30.0) -> tuple[bytes, dict[str, object]]:
    request_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    response = requests.get(
        url, headers={"User-Agent": "MoodRing-official-source-audit/1.0"}, timeout=timeout
    )
    response.raise_for_status()
    raw = response.content
    retrieved_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    metadata = {
        "url": response.url,
        "http_status": response.status_code,
        "content_type": response.headers.get("Content-Type"),
        "request_at": request_at,
        "retrieved_at": retrieved_at,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }
    return raw, metadata


def compare(
    observations: list[Observation], expected_date: str, expected_close: float, tolerance: float
) -> dict[str, object]:
    by_date = {row.date: row.close for row in observations}
    actual = by_date.get(expected_date)
    matching = [row.date for row in observations if abs(row.close - expected_close) <= tolerance]
    if actual is not None and abs(actual - expected_close) <= tolerance:
        status = "exact_match"
    elif matching:
        status = "archive_value_matches_other_session"
    elif actual is None:
        status = "official_date_missing"
    else:
        status = "close_mismatch"
    return {
        "expected_archive_date": expected_date,
        "expected_archive_close": expected_close,
        "official_close_on_expected_date": actual,
        "absolute_difference": None if actual is None else round(abs(actual - expected_close), 8),
        "tolerance": tolerance,
        "archive_value_matching_official_dates": matching,
        "status": status,
        "official_sample_start": observations[0].date,
        "official_sample_end": observations[-1].date,
        "official_sample_count": len(observations),
    }


def _capture_metadata(
    path: Path, snapshot: dict[str, object], source_ref: str | None = None,
) -> dict[str, object]:
    """Keep observation date separate from an explicit or Git availability time."""
    for key in ("captured_at", "capture_time", "generated_at", "timestamp", "available_at"):
        if snapshot.get(key):
            return {
                "capture_time": snapshot[key],
                "capture_time_basis": f"snapshot field {key}",
                "archive_commit": None,
            }
    try:
        relative = path.resolve().relative_to(Path.cwd().resolve())
        command = ["git", "log", "-1", "--format=%H%x00%cI"]
        if source_ref:
            command.append(source_ref)
        command.extend(["--", str(relative)])
        completed = subprocess.run(
            command,
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        commit, commit_time = completed.stdout.strip().split("\x00", 1)
        if commit and commit_time:
            return {
                "capture_time": commit_time,
                "capture_time_basis": "archive availability proxy: latest Git commit containing this path; not source fetch time",
                "archive_commit": commit,
            }
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    return {
        "capture_time": None,
        "capture_time_basis": "not recorded; snapshot date is an observation label, not a capture time",
        "archive_commit": None,
    }


def build_archive_crosscheck(
    snapshot_paths: Iterable[Path | SnapshotInput], official_rows: dict[str, list[Observation]]
) -> dict[str, object]:
    """Deduplicate observation dates while preserving every archived capture."""
    grouped: dict[str, dict[str, object]] = {}
    tolerances = {"jp": 0.01, "tw": 0.50, "kr": 0.01, "eu": 0.01}
    for item in sorted(snapshot_paths, key=lambda value: str(value.path if isinstance(value, SnapshotInput) else value)):
        path = item.path if isinstance(item, SnapshotInput) else item
        raw = item.raw if isinstance(item, SnapshotInput) else path.read_bytes()
        source_ref = item.source_ref if isinstance(item, SnapshotInput) else None
        snapshot = json.loads(raw)
        date = snapshot.get("date")
        if not isinstance(date, str):
            raise SourceDataError(f"snapshot date is missing: {path}")
        values = _archive_values(snapshot)
        capture = {
            "path": str(path.resolve()),
            "sha256": hashlib.sha256(raw).hexdigest(),
            **_capture_metadata(path, snapshot, source_ref),
            "markets": {},
        }
        for market, rows in official_rows.items():
            capture["markets"][market] = compare(rows, date, values[market], tolerances[market])  # type: ignore[index]
        capture["markets"]["us"] = {  # type: ignore[index]
            "status": "not_independently_verified",
            "expected_archive_date": date,
            "expected_archive_close": values["us"],
        }
        group = grouped.setdefault(date, {"snapshot_date": date, "captures": []})
        group["captures"].append(capture)  # type: ignore[union-attr]

    counts: dict[str, dict[str, int]] = {market: {} for market in ("jp", "tw", "kr", "eu", "us")}
    for group in grouped.values():
        for capture in group["captures"]:  # type: ignore[union-attr]
            for market, result in capture["markets"].items():
                status = result["status"]
                counts[market][status] = counts[market].get(status, 0) + 1
    return {
        "distinct_snapshot_dates": len(grouped),
        "capture_files": sum(len(group["captures"]) for group in grouped.values()),  # type: ignore[arg-type]
        "coverage_by_market_and_status": counts,
        "snapshots_by_date": list(grouped.values()),
    }


def _git_bytes(*args: str) -> bytes:
    completed = subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True,
    )
    return completed.stdout


def _frozen_snapshot_inputs() -> list[SnapshotInput]:
    """Load the exact snapshot inventory and bytes used by the first sealed source run."""
    names = _git_bytes(
        "ls-tree", "-r", "--name-only", FROZEN_SOURCE_REF, "--", "data",
    ).decode("utf-8").splitlines()
    selected = sorted(
        name for name in names
        if re.fullmatch(r"data/snapshot_202611\d{2}\.json", name)
        or name == "data/snapshot_20261201.json"
    )
    return [
        SnapshotInput(
            Path(name),
            _git_bytes(
                "cat-file", "--filters", f"--path={name}",
                f"{FROZEN_SOURCE_REF}:{name}",
            ),
            FROZEN_SOURCE_REF,
        )
        for name in selected
    ]


def _sealed_snapshot_inputs(
    snapshot_glob: str, expected_archive: dict[str, object], receipt_digest: str,
) -> list[Path | SnapshotInput]:
    """Keep default sealed replays fixed; explicit custom globs remain experimental."""
    if snapshot_glob != DEFAULT_SNAPSHOT_GLOB:
        paths = list(Path().glob(snapshot_glob))
        latest = Path("data/snapshot_20261201.json")
        if latest.exists():
            paths.append(latest)
        return paths
    if receipt_digest == FROZEN_RECEIPT_SHA256:
        return _frozen_snapshot_inputs()
    # Test or later sealed receipts replay exactly their recorded inventory.
    names = [
        Path(capture["path"]).name
        for group in expected_archive.get("snapshots_by_date", [])  # type: ignore[union-attr]
        for capture in group.get("captures", [])
    ]
    return [Path("data") / name for name in names]


def build_current_day_comparability(archive_crosscheck: dict[str, object]) -> dict[str, object]:
    """Classify the 2026-12-01 capture against each market's later local close."""
    calendar_names = {"jp": "JPX", "tw": "XTAI", "kr": "XKRX", "eu": "XPAR", "us": "NYSE"}
    sessions = {}
    for market, calendar_name in calendar_names.items():
        schedule = mcal.get_calendar(calendar_name).schedule("2026-12-01", "2026-12-01")
        if schedule.empty:
            sessions[market] = (None, None, f"{calendar_name} calendar has no session")
        else:
            row = schedule.iloc[0]
            opened = row["market_open"].isoformat().replace("+00:00", "Z")
            closed = row["market_close"].isoformat().replace("+00:00", "Z")
            sessions[market] = (opened, closed, f"pandas_market_calendars {calendar_name} schedule")
    group = next(
        (item for item in archive_crosscheck["snapshots_by_date"] if item["snapshot_date"] == "2026-12-01"),  # type: ignore[index]
        None,
    )
    if not group:
        return {"status": "snapshot_missing"}
    capture = group["captures"][0]
    captured_at = capture["capture_time"]
    result: dict[str, object] = {
        "snapshot_date": "2026-12-01",
        "capture_time": captured_at,
        "capture_time_basis": capture["capture_time_basis"],
        "archive_commit": capture["archive_commit"],
        "markets": {},
    }
    for market, (opened_at, closed_at, schedule_basis) in sessions.items():
        comparison = capture["markets"][market]
        entry = {
            "session_open_utc": opened_at,
            "session_close_utc": closed_at,
            "session_schedule_basis": schedule_basis,
            "session_schedule_caveat": "regular schedule assumption; no special halt or delayed close was identified",
            "archive_value": comparison["expected_archive_close"],
            "official_later_close": comparison.get("official_close_on_expected_date"),
            "archive_value_matching_official_dates": comparison.get("archive_value_matching_official_dates", []),
        }
        if market == "us":
            entry["comparability"] = "primary_close_unverified"
        elif not captured_at or not opened_at or not closed_at:
            entry["comparability"] = "capture_or_session_time_unknown"
        elif captured_at < opened_at:
            previous = [date for date in entry["archive_value_matching_official_dates"] if date < "2026-12-01"]
            entry["comparability"] = (
                "prior_close_carried_before_session" if previous else "pre_open_value_origin_unverified"
            )
        elif captured_at < closed_at:
            entry["comparability"] = "intraday_vs_later_official_close_incomparable"
        else:
            entry["comparability"] = "post_close_comparison_applicable"
        result["markets"][market] = entry  # type: ignore[index]
    return result


def _archive_values(snapshot: dict[str, object]) -> dict[str, float]:
    try:
        return {
            "jp": float(snapshot["jp_market"]["NIKKEI_close"]),  # type: ignore[index]
            "tw": float(snapshot["tw_market"]["TAIEX_close"]),  # type: ignore[index]
            "kr": float(snapshot["kr_market"]["KOSPI_close"]),  # type: ignore[index]
            "eu": float(snapshot["eu_market"]["STOXX50_close"]),  # type: ignore[index]
            "us": float(snapshot["us_market"]["SPY_close"]),  # type: ignore[index]
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise SourceDataError("snapshot is missing a required market close") from exc


def run(
    snapshot_path: Path,
    output_dir: Path,
    cache_dir: Path,
    timeout: float,
    *,
    offline: bool = False,
    snapshot_glob: str = DEFAULT_SNAPSHOT_GLOB,
) -> dict[str, object]:
    if offline:
        raise SourceDataError("offline replay must use replay_sealed(); live generator is write-only")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise SourceDataError(f"refusing live refresh of non-empty output directory: {output_dir}")
    if cache_dir.exists() and any(cache_dir.iterdir()):
        raise SourceDataError(f"refusing live refresh of non-empty restricted cache: {cache_dir}")
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    expected_date = snapshot.get("date")
    if not isinstance(expected_date, str):
        raise SourceDataError("snapshot date is missing")
    values = _archive_values(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    sources: dict[str, tuple[str, str, Callable[[bytes], list[Observation]], float, bool]] = {
        "jp": (NIKKEI_URL, "Nikkei Inc. Nikkei 225 daily CSV", parse_nikkei_csv, 0.01, False),
        "tw": (TWSE_URL, "Taiwan Stock Exchange MI_5MINS_HIST TAIEX", parse_twse_json, 0.50, True),
        "kr": (ECOS_URL, "Bank of Korea ECOS KOSPI series 802Y001/0001000 (KRX compiled)", parse_ecos_json, 0.01, True),
        "eu": (STOXX_URL, "STOXX Ltd. EURO STOXX 50 price index SX5E", parse_stoxx_text, 0.01, False),
    }
    results: dict[str, object] = {}
    official_rows: dict[str, list[Observation]] = {}
    previous_report = None
    for market, (url, identity, parser, tolerance, redistributable) in sources.items():
        target_dir = output_dir if redistributable else cache_dir
        suffix = ".json" if market in {"tw", "kr"} else ".txt"
        raw_path = target_dir / f"{market}_response{suffix}"
        if offline:
            if not raw_path.exists():
                raise SourceDataError(f"offline replay missing {market} raw response: {raw_path}")
            raw = raw_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            prior = None
            if previous_report:
                prior = previous_report.get("markets", {}).get(market, {}).get("retrieval")
            if prior and prior.get("sha256") != digest:
                raise SourceDataError(
                    f"offline replay hash mismatch for {market}: expected {prior.get('sha256')}, got {digest}"
                )
            retrieval = dict(prior) if prior else {
                "url": url,
                "http_status": None,
                "content_type": None,
                "request_at": None,
                "retrieved_at": None,
                "sha256": digest,
                "bytes": len(raw),
            }
            retrieval["mode"] = "offline_replay"
        else:
            try:
                raw, retrieval = fetch(url, timeout)
            except requests.RequestException as exc:
                raise SourceDataError(f"{market} retrieval failed: {exc}") from exc
            retrieval["mode"] = "live_get"
            raw_path.write_bytes(raw)
        observations = parser(raw)
        supplemental = None
        if market == "tw":
            latest_path = output_dir / "tw_latest_response.json"
            if offline:
                if not latest_path.exists():
                    raise SourceDataError(f"offline replay missing TWSE latest response: {latest_path}")
                latest_raw = latest_path.read_bytes()
                latest_digest = hashlib.sha256(latest_raw).hexdigest()
                prior_latest = None
                if previous_report:
                    prior_latest = previous_report.get("markets", {}).get("tw", {}).get("supplemental_retrieval")
                if prior_latest and prior_latest.get("sha256") != latest_digest:
                    raise SourceDataError(
                        "offline replay hash mismatch for TWSE latest response: "
                        f"expected {prior_latest.get('sha256')}, got {latest_digest}"
                    )
                latest_retrieval = dict(prior_latest) if prior_latest else {
                    "url": TWSE_LATEST_URL,
                    "http_status": None,
                    "content_type": None,
                    "request_at": None,
                    "retrieved_at": None,
                    "sha256": latest_digest,
                    "bytes": len(latest_raw),
                    "mode": "offline_replay",
                }
            else:
                try:
                    latest_raw, latest_retrieval = fetch(TWSE_LATEST_URL, timeout)
                except requests.RequestException as exc:
                    raise SourceDataError(f"TWSE latest retrieval failed: {exc}") from exc
                latest_retrieval["mode"] = "live_get"
                latest_path.write_bytes(latest_raw)
            latest_rows = parse_twse_latest_json(latest_raw)
            observations = _validated([*observations, *[row for row in latest_rows if row.date not in {item.date for item in observations}]])
            supplemental = latest_retrieval
        official_rows[market] = observations
        storage = {
            "policy": "repo evidence copy" if redistributable else "local research cache; restricted redistribution",
            "raw_path": raw_path.name if redistributable else str(raw_path.resolve()),
            "committed": redistributable,
        }
        results[market] = {
            "source_identity": identity,
            "retrieval": retrieval,
            "storage": storage,
            "comparison": compare(observations, expected_date, values[market], tolerance),
        }
        if supplemental:
            results[market]["supplemental_retrieval"] = supplemental  # type: ignore[index]

    results["us"] = {
        "source_identity": "SPY market close listed on NYSE Arca",
        "status": "not_independently_verified",
        "reason": (
            "No automatable public primary-listing official-close history was identified. "
            "State Street publishes fund NAV, which is not the NYSE Arca market close; "
            "Cboe explicitly forbids automated extraction of its delayed quote table."
        ),
        "archive_date": expected_date,
        "archive_close": values["us"],
        "measurement_note": (
            "The archive SPY_close is an unadjusted exchange price field. It is neither "
            "SPY NAV nor the S&P 500 benchmark level; adjusted close may differ around distributions."
        ),
    }

    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "snapshot": str(snapshot_path.resolve()),
        "snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
        "purpose": "independent primary-source close/date cross-check; not evidence of past publication timing",
        "markets": results,
    }
    archive_paths = list(Path().glob(snapshot_glob))
    latest_path = Path("data/snapshot_20261201.json")
    if latest_path.exists():
        archive_paths.append(latest_path)
    archive_crosscheck = build_archive_crosscheck(archive_paths, official_rows)
    archive_crosscheck.update({
        "schema_version": 1,
        "generated_at": report["generated_at"],
        "source_result_file": "official_source_results.json",
        "interpretation": (
            "snapshot_date is an observation label; capture_time is separately sourced and may be null"
        ),
    })
    archive_crosscheck["current_day_comparability"] = build_current_day_comparability(archive_crosscheck)
    (output_dir / "official_source_results.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (output_dir / "archive_crosscheck.json").write_text(
        json.dumps(archive_crosscheck, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sealed_files = {
        "official_source_results.json": output_dir / "official_source_results.json",
        "archive_crosscheck.json": output_dir / "archive_crosscheck.json",
        "tw_response.json": output_dir / "tw_response.json",
        "tw_latest_response.json": output_dir / "tw_latest_response.json",
        "kr_response.json": output_dir / "kr_response.json",
        "restricted/jp_response.txt": cache_dir / "jp_response.txt",
        "restricted/eu_response.txt": cache_dir / "eu_response.txt",
    }
    receipt = {
        "schema_version": 1,
        "sealed_at": report["generated_at"],
        "files": {
            name: {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
            for name, path in sealed_files.items()
        },
    }
    receipt_path = output_dir / "sealed_receipt.json"
    receipt_path.write_text(
        json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    report["sealed_receipt_sha256"] = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    return report


def _normalized_archive(payload: dict[str, object]) -> dict[str, object]:
    normalized = json.loads(json.dumps(payload))
    normalized.pop("generated_at", None)
    normalized.pop("source_result_file", None)
    for group in normalized.get("snapshots_by_date", []):
        for capture in group.get("captures", []):
            capture["path"] = Path(capture["path"]).name
    return normalized


def replay_sealed(
    snapshot_path: Path,
    output_dir: Path,
    cache_dir: Path,
    snapshot_glob: str,
    expected_receipt_sha256: str,
) -> dict[str, object]:
    """Read-only replay: verify pins and compare recomputed semantics in memory."""
    report_path = output_dir / "official_source_results.json"
    archive_path = output_dir / "archive_crosscheck.json"
    receipt_path = output_dir / "sealed_receipt.json"
    for required in (report_path, archive_path, receipt_path):
        if not required.is_file():
            raise SourceDataError(f"offline replay missing sealed pin: {required}")
    receipt_digest = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    if not expected_receipt_sha256 or receipt_digest != expected_receipt_sha256:
        raise SourceDataError(
            f"offline replay receipt mismatch: expected {expected_receipt_sha256 or '<missing>'}, got {receipt_digest}"
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    expected_archive = json.loads(archive_path.read_text(encoding="utf-8"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    paths = {
        "official_source_results.json": report_path,
        "archive_crosscheck.json": archive_path,
        "tw_response.json": output_dir / "tw_response.json",
        "tw_latest_response.json": output_dir / "tw_latest_response.json",
        "kr_response.json": output_dir / "kr_response.json",
        "restricted/jp_response.txt": cache_dir / "jp_response.txt",
        "restricted/eu_response.txt": cache_dir / "eu_response.txt",
    }
    before = {}
    for name, pin in receipt.get("files", {}).items():
        path = paths.get(name)
        if path is None or not path.is_file():
            raise SourceDataError(f"offline replay missing pinned file: {name}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != pin.get("sha256") or path.stat().st_size != pin.get("bytes"):
            raise SourceDataError(f"offline replay pin mismatch: {name}")
        before[name] = digest
    if set(before) != set(paths):
        raise SourceDataError("offline replay receipt does not pin every required evidence file")

    rows = {
        "jp": parse_nikkei_csv(paths["restricted/jp_response.txt"].read_bytes()),
        "tw": parse_twse_json(paths["tw_response.json"].read_bytes()),
        "kr": parse_ecos_json(paths["kr_response.json"].read_bytes()),
        "eu": parse_stoxx_text(paths["restricted/eu_response.txt"].read_bytes()),
    }
    latest_tw = parse_twse_latest_json(paths["tw_latest_response.json"].read_bytes())
    tw_dates = {row.date for row in rows["tw"]}
    rows["tw"] = _validated([*rows["tw"], *[row for row in latest_tw if row.date not in tw_dates]])
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    values = _archive_values(snapshot)
    date = snapshot["date"]
    tolerances = {"jp": 0.01, "tw": 0.50, "kr": 0.01, "eu": 0.01}
    for market in rows:
        actual = compare(rows[market], date, values[market], tolerances[market])
        if actual != report["markets"][market]["comparison"]:
            raise SourceDataError(f"offline replay comparison mismatch: {market}")

    archive_paths = _sealed_snapshot_inputs(snapshot_glob, expected_archive, receipt_digest)
    actual_archive = build_archive_crosscheck(archive_paths, rows)
    actual_archive.update({
        "schema_version": 1,
        "interpretation": expected_archive.get("interpretation"),
    })
    actual_archive["current_day_comparability"] = build_current_day_comparability(actual_archive)
    if _normalized_archive(actual_archive) != _normalized_archive(expected_archive):
        raise SourceDataError("offline replay archive comparison mismatch")
    after = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}
    if before != after:
        raise SourceDataError("offline replay mutated sealed evidence")
    return {
        "status": "verified_read_only_replay",
        "sealed_at": receipt.get("sealed_at"),
        "receipt_sha256": receipt_digest,
        "verified_files": before,
        "distinct_snapshot_dates": actual_archive["distinct_snapshot_dates"],
        "capture_files": actual_archive["capture_files"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("data/snapshot_20261130.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("reports/evidence/official"))
    default_cache = Path.home() / ".moodring" / "research" / "official-20261201"
    parser.add_argument("--cache-dir", type=Path, default=default_cache)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--offline", action="store_true", help="replay retained raw bytes without network")
    parser.add_argument("--receipt-sha256", help="required external pin for a read-only offline replay")
    parser.add_argument(
        "--snapshot-glob", default=DEFAULT_SNAPSHOT_GLOB,
        help="custom workspace glob for new experiments; default sealed replays use their frozen inventory",
    )
    args = parser.parse_args(argv)
    try:
        if args.offline:
            report = replay_sealed(
                args.snapshot,
                args.output_dir,
                args.cache_dir,
                args.snapshot_glob,
                args.receipt_sha256 or "",
            )
        else:
            report = run(
                args.snapshot,
                args.output_dir,
                args.cache_dir,
                args.timeout,
                snapshot_glob=args.snapshot_glob,
            )
    except (OSError, SourceDataError, json.JSONDecodeError) as exc:
        print(f"official-source check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
