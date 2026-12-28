"""Transactional publication for the candidate MoodRing dashboard.

``current.json`` is the sole read pointer.  Release directories are immutable;
an update is visible only after both artifacts have been validated and the
pointer has been atomically replaced.  Attempt state is deliberately separate
so a failed refresh is visible without making old data look fresh.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from numbers import Real
from pathlib import Path
from threading import Lock
from typing import Any
from zoneinfo import ZoneInfo

if __package__:
    from . import twse_prices
    from .market_sessions import CLOSURES, get_calendar
else:
    import twse_prices
    from market_sessions import CLOSURES, get_calendar


SCHEMA_VERSION = 1
PUBLICATION_ALLOWANCE = timedelta(hours=2)
_YAHOO_HISTORY_LOCK = Lock()
DELAYED_INDEXES = frozenset({"jp", "kr"})
# A dated daily candle can still be a delayed intraday tick after the auction.
INDEX_CONFIRMATION = timedelta(minutes=25)
# SPY's first prospective session had different daily closes even 28 minutes after the bell.
SPY_CONFIRMATION_FROM = "2026-12-28"
MARKETS = ("us", "tw", "jp", "kr", "eu")
SCORES_HEADER = ("date", "us_score", "tw_score", "jp_score", "kr_score", "eu_score")
MARKET_CALENDARS = {
    "us": ("NYSE", "America/New_York", "SPY", "SPY"),
    "tw": ("XTAI", "Asia/Taipei", "^TWII", "TAIEX"),
    "jp": ("JPX", "Asia/Tokyo", "^N225", "NIKKEI"),
    "kr": ("XKRX", "Asia/Seoul", "^KS11", "KOSPI"),
    "eu": ("STOXX_EUROPE", "Europe/Paris", "SX5E", "STOXX50"),
}
# Archived forward research used this explicit Yahoo proxy.  It remains valid
# only when verifying that historical provider contract; live EU publication is
# the official SX5E/STOXX_EUROPE contract above.
LEGACY_EU_YAHOO_CONTRACT = ("XPAR", "Europe/Paris", "^STOXX50E", "STOXX50")


def _market_contract(name: str, source: Mapping[str, Any] | None = None) -> tuple[str, str, str, str]:
    if name == "eu" and source and source.get("provider") == "Yahoo Finance":
        return LEGACY_EU_YAHOO_CONTRACT
    return MARKET_CALENDARS[name]


class PublicationError(RuntimeError):
    """A release was rejected before changing the read pointer."""


class ConcurrentPublicationError(PublicationError):
    """The pointer changed after this attempt chose its base version."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _rfc3339(value: datetime | str | None = None) -> str:
    if value is None:
        value = _utc_now()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        raise PublicationError("timestamps must include a UTC offset")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_time(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise PublicationError(f"{label} must be an RFC3339 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PublicationError(f"{label} is not RFC3339: {value!r}") from exc
    if parsed.tzinfo is None:
        raise PublicationError(f"{label} must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def build_price_window(
    ticker: str,
    calendar: str,
    timezone_name: str,
    receipt_time: str,
    rows: list[dict[str, Any]],
    *,
    auto_adjust: bool = True,
) -> dict[str, Any]:
    """Build the canonical, content-addressed adjusted-close evidence object."""
    payload = {
        "ticker": ticker,
        "auto_adjust": auto_adjust,
        "calendar": calendar,
        "timezone": timezone_name,
        "receipt_time": receipt_time,
        "rows": rows,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {**payload, "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest()}


def window_start(market: str, observed: date) -> date:
    return observed - timedelta(days=90 if market in {"us", "tw"} else 400)


def _price_number(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _validate_twse_receipts(source: Mapping[str, Any], dates: list[date]) -> None:
    """Preserve the full confirmation chain when reading a published TWSE backup."""
    receipts = source.get("provider_receipts")
    months = sorted({day.replace(day=1).isoformat() for day in dates})
    if not isinstance(receipts, list) or len(receipts) != len(months):
        raise PublicationError("TWSE monthly receipts are incomplete")
    backup = source.get("url") == twse_prices.CHART
    if not backup and source.get("url") != twse_prices.URL:
        raise PublicationError("TWSE route is not recognized")
    prior = None
    reason = None
    for month, item in zip(months, receipts):
        if not isinstance(item, dict) or item.get("month") != month:
            raise PublicationError("TWSE monthly receipt date mismatch")
        reports = [item]
        if backup:
            other = item.get("confirmation")
            if (not isinstance(other, dict) or other.get("url") != twse_prices.SUMMARY
                    or other.get("sha256") == item.get("sha256")
                    or item.get("reason") not in ("latest_missing", "transport")
                    or (reason and item["reason"] != reason)):
                raise PublicationError("TWSE confirmation is missing or inconsistent")
            reason = item["reason"]
            reports.insert(0, other)
        elif "confirmation" in item or "reason" in item:
            raise PublicationError("TWSE primary receipt cannot represent a backup")
        for report in reports:
            digest = report.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise PublicationError("TWSE receipt digest is invalid")
            stamp = _parse_time(report.get("received_at"), "TWSE receipt")
            if prior and stamp < prior:
                raise PublicationError("TWSE receipts out of order")
            prior = stamp
    if receipts[-1]["received_at"] != source["fetched_at"]:
        raise PublicationError("TWSE final receipt mismatch")
    if backup:
        close, _ = calendar_session("tw", dates[-1].isoformat())
        if _parse_time(receipts[-1]["confirmation"]["received_at"], "TWSE receipt") < close:
            raise PublicationError("TWSE confirmation predates the close")


def _price_window_inputs(name: str, source: Mapping[str, Any]) -> dict[str, float]:
    """Verify evidence bytes and independently reconstruct the three raw inputs."""
    import pandas as pd
    try:
        from .utils import rsi
    except ImportError:
        from utils import rsi

    window = source.get("price_window")
    if not isinstance(window, dict):
        raise PublicationError(f"{name}.source.price_window is required for verified data")
    required = {"ticker", "auto_adjust", "calendar", "timezone", "receipt_time", "rows", "sha256"}
    if set(window) != required:
        raise PublicationError(f"{name}.source.price_window has an invalid schema")
    unsigned = {key: window[key] for key in required - {"sha256"}}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if digest != window["sha256"]:
        raise PublicationError(f"{name}.source.price_window SHA256 mismatch")
    calendar_name, zone, ticker, _ = _market_contract(name, source)
    official_taiwan = name == "tw" and source.get("provider") == "Taiwan Stock Exchange"
    official_stoxx = name == "eu" and source.get("provider") == "STOXX"
    official_index = official_taiwan or official_stoxx
    if official_taiwan:
        ticker = "TAIEX"
    elif not official_stoxx and source.get("provider") != "Yahoo Finance":
        raise PublicationError(f"{name}.source provider does not match the market contract")
    if source.get("symbols") != [ticker] or source.get("calendar") != calendar_name or source.get("timezone") != zone:
        raise PublicationError(f"{name}.source identity does not match the market contract")
    if window["ticker"] != source["symbols"][0] or window["calendar"] != source["calendar"]:
        raise PublicationError(f"{name}.source.price_window identity mismatch")
    if window["timezone"] != source["timezone"] or window["receipt_time"] != source["fetched_at"]:
        raise PublicationError(f"{name}.source.price_window receipt mismatch")
    if window["auto_adjust"] is not (not official_index):
        raise PublicationError(f"{name}.source.price_window must use the close convention of its source")
    rows = window["rows"]
    if not isinstance(rows, list):
        raise PublicationError(f"{name}.source.price_window.rows must be a list")
    dates: list[date] = []
    closes: list[float] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"session_date", "adjusted_close"}:
            raise PublicationError(f"{name}.source.price_window row is malformed")
        dates.append(date.fromisoformat(str(row["session_date"])))
        if not _price_number(row["adjusted_close"]):
            raise PublicationError(f"{name}.source.price_window close is invalid")
        closes.append(float(row["adjusted_close"]))
    if dates != sorted(set(dates)):
        raise PublicationError(f"{name}.source.price_window dates are duplicate or out of order")
    if not dates or dates[-1].isoformat() != source.get("as_of"):
        raise PublicationError(f"{name}.source.price_window does not end at source.as_of")
    schedule = get_calendar(str(window["calendar"])).schedule(
        start_date=window_start(name, dates[-1]), end_date=dates[-1]
    )
    expected_dates = [stamp.date() for stamp in schedule.index]
    if dates != expected_dates:
        raise PublicationError(f"{name}.source.price_window has missing or non-session rows")
    # Historical chart inputs can be bare windows. Check any attached provenance
    # and require it for official verified records at the publication boundary.
    if official_taiwan and ("url" in source or "provider_receipts" in source):
        _validate_twse_receipts(source, dates)
    min_periods = 50 if name == "tw" else 60
    required_rows = min_periods if name in {"us", "tw"} else 61
    if len(rows) < required_rows:
        raise PublicationError(f"{name}.source.price_window is truncated")
    series = pd.Series(closes, index=pd.DatetimeIndex(dates), dtype=float)
    prefix = MARKET_CALENDARS[name][3]
    return {
        f"{prefix}_RSI14": round(float(rsi(series).iloc[-1]), 1),
        f"{prefix}_vs_52w_high_pct": round(
            float(series.iloc[-1] / series.rolling(252, min_periods=min_periods).max().iloc[-1] * 100), 1
        ),
        f"{prefix}_20d_return_pct": round(float((series.iloc[-1] / series.iloc[-21] - 1) * 100), 2),
    }


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


class _FileLock:
    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.path = path
        self.timeout = timeout
        self.handle: Any | None = None

    def __enter__(self) -> "_FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0, os.SEEK_END)
        if self.handle.tell() == 0:
            self.handle.write(b"\0")
            self.handle.flush()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    self.handle.close()
                    self.handle = None
                    raise ConcurrentPublicationError("publication lock timed out")
                time.sleep(0.025)

    def __exit__(self, *_: object) -> None:
        if self.handle is None:
            return
        self.handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()
        self.handle = None


def _lock_path(data_dir: Path, name: str) -> Path:
    """Keep persistent kernel-lock files outside publication artifacts."""
    identity = hashlib.sha256(str(data_dir.resolve()).encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / "moodring-publication-locks" / f"{identity}-{name}.lock"


def read_pointer(data_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    path = Path(data_dir) / "current.json"
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as handle:
        result = json.load(handle)
    if result.get("schema_version") != SCHEMA_VERSION or not result.get("version"):
        raise PublicationError("current.json is not a supported pointer")
    return result


def read_dashboard(data_dir: str | os.PathLike[str], pointer: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    pointer = pointer or read_pointer(data_dir)
    if pointer is None:
        return None
    path = Path(data_dir) / str(pointer["dashboard"])
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _scores_text(value: str | bytes | os.PathLike[str]) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, os.PathLike):
        return Path(value).read_text(encoding="utf-8")
    if "\n" not in value and Path(value).is_file():
        return Path(value).read_text(encoding="utf-8")
    return value


def validate_scores_csv(value: str | bytes | os.PathLike[str]) -> str:
    text = _scores_text(value).lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != SCORES_HEADER:
        raise PublicationError(f"scores.csv header must be {','.join(SCORES_HEADER)}")
    previous: date | None = None
    seen: set[date] = set()
    rows = list(reader)
    for line, row in enumerate(rows, start=2):
        try:
            day = date.fromisoformat(row["date"])
        except (TypeError, ValueError) as exc:
            raise PublicationError(f"scores.csv line {line} has an invalid date") from exc
        if day in seen or (previous is not None and day <= previous):
            raise PublicationError("scores.csv dates must be unique and strictly ascending")
        seen.add(day)
        previous = day
        for market in MARKETS:
            raw = (row[f"{market}_score"] or "").strip()
            if raw:
                try:
                    score = float(raw)
                except ValueError as exc:
                    raise PublicationError(f"scores.csv line {line} has a non-numeric score") from exc
                if not math.isfinite(score) or not 0 <= score <= 100:
                    raise PublicationError(f"scores.csv line {line} score is outside 0..100")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=SCORES_HEADER, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _validate_market(
    name: str,
    record: Mapping[str, Any],
    allow_unverified: bool,
    *,
    unchanged_unverified: bool = False,
) -> dict[str, Any]:
    if name not in MARKETS:
        raise PublicationError(f"unsupported market: {name}")
    result = dict(record)
    status = result.get("status")
    if status not in {"verified", "unverified", "closed"}:
        raise PublicationError(f"{name}.status is invalid")
    if status == "unverified" and not (allow_unverified or unchanged_unverified):
        raise PublicationError(f"{name} is unverified")
    try:
        score = float(result["score"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PublicationError(f"{name}.score must be numeric") from exc
    if not math.isfinite(score) or not 0 <= score <= 100:
        raise PublicationError(f"{name}.score is outside 0..100")
    result["score"] = score
    try:
        observed = date.fromisoformat(str(result["observed_date"]))
    except (KeyError, ValueError) as exc:
        raise PublicationError(f"{name}.observed_date is invalid") from exc
    available = _parse_time(result.get("available_at"), f"{name}.available_at")
    next_due = _parse_time(result.get("next_due_at"), f"{name}.next_due_at")
    if next_due <= available and status == "verified":
        raise PublicationError(f"{name}.next_due_at must follow available_at")
    source = result.get("source")
    if not isinstance(source, dict) or not source.get("provider") or not source.get("symbols"):
        raise PublicationError(f"{name}.source requires provider and symbols")
    for key in ("calendar", "timezone"):
        if not source.get(key):
            raise PublicationError(f"{name}.source.{key} is required")
    if (status in {"verified", "closed"} and name == "tw" and source["provider"] == "Taiwan Stock Exchange"
            and not (source.get("url") and source.get("provider_receipts"))):
        raise PublicationError("TWSE provenance is required for publication")
    if status == "verified":
        if source.get("as_of") != observed.isoformat():
            raise PublicationError(f"{name}.source.as_of must equal observed_date")
        if source.get("fetched_at") != result.get("available_at"):
            raise PublicationError(f"{name}.source.fetched_at must equal available_at")
        session_close, expected_due = calendar_session(
            name, observed.isoformat(), calendar_name=_market_contract(name, source)[0]
        )
        _validate_receipt_time(name, available, session_close, expected_due)
        if result.get("next_due_at") != expected_due:
            raise PublicationError(f"{name}.next_due_at does not match the exchange calendar")
        if available > _utc_now() + timedelta(minutes=5):
            raise PublicationError(f"{name}.available_at is in the future")
        if not isinstance(result.get("drivers"), list) or not result["drivers"]:
            raise PublicationError(f"{name}.drivers cannot be empty")
        calibration = result.get("calibration")
        if not isinstance(calibration, dict) or set(calibration) != {"sha256", "calibration_date", "params"}:
            raise PublicationError(f"{name}.calibration snapshot is required")
        if (not isinstance(calibration["sha256"], str)
                or len(calibration["sha256"]) != 64
                or any(ch not in "0123456789abcdef" for ch in calibration["sha256"])):
            raise PublicationError(f"{name}.calibration.sha256 is invalid")
        params = calibration["params"]
        if not isinstance(params, dict):
            raise PublicationError(f"{name}.calibration.params is invalid")
        for driver in result["drivers"]:
            if not isinstance(driver, dict) or set(driver) != {"name", "value", "weight", "component"}:
                raise PublicationError(f"{name} has a malformed driver")
            for key in ("value", "weight", "component"):
                if not math.isfinite(float(driver[key])):
                    raise PublicationError(f"{name} driver {key} is not finite")
        component_total = sum(
            float(driver["component"]) * float(driver["weight"])
            for driver in result["drivers"]
        )
        weight_total = sum(float(driver["weight"]) for driver in result["drivers"])
        if abs(round(component_total, 1) - score) > 1e-9:
            raise PublicationError(f"{name}.score does not equal its driver components")
        if abs(weight_total - 1.0) > 1e-9:
            raise PublicationError(f"{name} driver weights do not sum to one")
        weight_keys = {"rsi": "rsi_weight", "vs_high": "vs_high_weight", "momentum": "momentum_weight"}
        param_total = sum(float(params[key]) for key in weight_keys.values())
        for driver in result["drivers"]:
            key = weight_keys.get(driver["name"])
            if key and abs(float(driver["weight"]) - float(params[key]) / param_total) > 1e-9:
                raise PublicationError(f"{name} driver weight disagrees with calibration")
        inputs = _price_window_inputs(name, source)
        try:
            from .score_components import components as decompose
        except ImportError:
            from score_components import components as decompose
        prefix = MARKET_CALENDARS[name][3]
        reconstructed = decompose(inputs, prefix, params)
        by_name = {driver["name"]: driver for driver in result["drivers"]}
        if set(by_name) != {"rsi", "vs_high", "momentum"}:
            raise PublicationError(f"{name}.drivers must contain the three score inputs")
        for driver_name in by_name:
            driver = by_name[driver_name]
            if abs(float(driver["value"]) - float(reconstructed["raw"][driver_name])) > 1e-9:
                raise PublicationError(f"{name} driver raw value disagrees with price evidence")
            if abs(float(driver["component"]) - float(reconstructed["mapped"][driver_name])) > 1e-9:
                raise PublicationError(f"{name} driver component disagrees with price evidence")
        if abs(float(result["score"]) - float(reconstructed["total"])) > 1e-9:
            raise PublicationError(f"{name}.score disagrees with price evidence")
    if status == "closed":
        try:
            closed_day = date.fromisoformat(str(result["closed_date"]))
        except (KeyError, ValueError) as exc:
            raise PublicationError(f"{name}.closed_date is required") from exc
        if closed_day < observed:
            raise PublicationError(f"{name}.closed_date predates its observation")
        if name == "tw" and source["provider"] == "Taiwan Stock Exchange":
            _price_window_inputs(name, source)
    trend = result.get("trend")
    if not isinstance(trend, list):
        raise PublicationError(f"{name}.trend must be a list")
    for point in trend:
        if set(point) != {"date", "score"}:
            raise PublicationError(f"{name}.trend point is malformed")
        date.fromisoformat(str(point["date"]))
        if not 0 <= float(point["score"]) <= 100:
            raise PublicationError(f"{name}.trend score is outside 0..100")
    if status == "verified" and (
        not trend
        or trend[-1]["date"] != observed.isoformat()
        or abs(float(trend[-1]["score"]) - score) > 1e-9
    ):
        raise PublicationError(f"{name}.trend latest point does not match the record")
    return result


def publish_release(
    data_dir: str | os.PathLike[str],
    markets: Mapping[str, Mapping[str, Any]],
    scores_csv: str | bytes | os.PathLike[str],
    *,
    version: str | None = None,
    published_at: datetime | str | None = None,
    base_version: str | None = None,
    allow_unverified: bool = False,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    """Validate and atomically publish one immutable release."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    initial_pointer = read_pointer(root)
    initial_dashboard = read_dashboard(root, initial_pointer) if initial_pointer else None
    prior_markets = (initial_dashboard or {}).get("markets", {})
    normalized_markets = {}
    for name, record in sorted(markets.items()):
        unchanged_unverified = (
            record.get("status") == "unverified"
            and name in prior_markets
            and dict(record) == prior_markets[name]
        )
        normalized_markets[name] = _validate_market(
            name, record, allow_unverified,
            unchanged_unverified=unchanged_unverified,
        )
    if not normalized_markets:
        raise PublicationError("a release must contain at least one market")
    normalized_csv = validate_scores_csv(scores_csv)
    score_rows = {row["date"]: row for row in csv.DictReader(io.StringIO(normalized_csv))}
    for name, record in normalized_markets.items():
        prior = prior_markets.get(name)
        if record["status"] == "closed" and record != prior:
            checked = _parse_time(record.get("closed_checked_at"), f"{name}.closed_checked_at")
            if checked > _utc_now() + timedelta(minutes=5):
                raise PublicationError(f"{name} closure check is in the future")
            expected = closure_record(name, prior or {}, now=checked)
            if expected != record:
                raise PublicationError(f"{name} closure must carry the last verified observation")
        if record["status"] not in {"verified", "closed"}:
            continue
        cell = score_rows.get(record["observed_date"], {}).get(f"{name}_score", "")
        if not cell or abs(float(cell) - float(record["score"])) > 1e-9:
            raise PublicationError(f"scores.csv does not match {name} dashboard score")
        if (record["status"] == "verified" and confirmation_delay(name, record["observed_date"])
                and (not prior or _verified_observation(prior) != record)):
            validate_index_quote(name, record)
        if prior and record["status"] == "verified":
            if record["observed_date"] < prior["observed_date"]:
                raise PublicationError(f"{name}.observed_date regresses the current release")
            same_verified = _verified_observation(prior) if prior["status"] == "closed" else prior
            if (record["observed_date"] == prior["observed_date"]
                    and prior["status"] != "unverified" and dict(record) != same_verified
                    and not _confirms_provisional(name, same_verified, record)):
                raise PublicationError(f"{name} same-date revision conflicts with the immutable record")
    published = _rfc3339(published_at)
    canonical = json.dumps(normalized_markets, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    digest = hashlib.sha256((canonical + "\n" + normalized_csv).encode()).hexdigest()[:12]
    version = version or f"{max(r['observed_date'] for r in normalized_markets.values()).replace('-', '')}-{digest}"
    if not version.replace("-", "").replace("_", "").isalnum():
        raise PublicationError("version may contain only letters, digits, '-' and '_'")
    dashboard = {
        "schema_version": SCHEMA_VERSION,
        "version": version,
        "published_at": published,
        "markets": normalized_markets,
    }
    pointer = {
        "schema_version": SCHEMA_VERSION,
        "version": version,
        "published_at": published,
        "dashboard": f"releases/{version}/dashboard.json",
        "scores": f"releases/{version}/scores.csv",
    }
    if attempt_id:
        pointer["attempt_id"] = attempt_id

    with _FileLock(_lock_path(root, "publication")):
        current = read_pointer(root)
        current_version = current.get("version") if current else None
        if base_version != current_version:
            raise ConcurrentPublicationError(
                f"base version {base_version!r} does not match current {current_version!r}"
            )
        final_dir = root / "releases" / version
        if final_dir.exists():
            existing_pointer = current if current_version == version else None
            existing_dashboard = json.loads((final_dir / "dashboard.json").read_text(encoding="utf-8"))
            existing_csv = (final_dir / "scores.csv").read_text(encoding="utf-8")
            if (existing_dashboard.get("version") != version
                    or existing_dashboard.get("markets") != normalized_markets
                    or existing_csv != normalized_csv):
                raise PublicationError(f"immutable release content conflict: {version}")
            if existing_pointer:
                return dict(existing_pointer)
            # A crash can leave the complete immutable bundle on disk before
            # its pointer becomes visible. CAS above established the same base.
            pointer["published_at"] = existing_dashboard["published_at"]
            _atomic_json(root / "current.json", pointer)
            return pointer
        releases = root / "releases"
        releases.mkdir(exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{version}.", dir=releases))
        try:
            _atomic_json(staging / "dashboard.json", dashboard)
            (staging / "scores.csv").write_text(normalized_csv, encoding="utf-8", newline="")
            os.replace(staging, final_dir)
            _atomic_json(root / "current.json", pointer)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return pointer


def write_attempt_status(data_dir: str | os.PathLike[str], payload: Mapping[str, Any]) -> None:
    required = {"attempt_id", "started_at", "status", "requested_markets", "market_results", "previous_version", "base_version"}
    missing = required - set(payload)
    if missing:
        raise PublicationError(f"attempt status missing: {', '.join(sorted(missing))}")
    root = Path(data_dir)
    document = {"schema_version": SCHEMA_VERSION, **dict(payload)}
    _atomic_json(root / "attempts" / f"{payload['attempt_id']}.json", document)
    with _FileLock(_lock_path(root, "attempt")):
        latest_path = root / "update_status.json"
        latest = None
        if latest_path.exists():
            latest = json.loads(latest_path.read_text(encoding="utf-8"))
        should_replace = (
            latest is None
            or latest.get("attempt_id") == payload["attempt_id"]
            or str(payload["started_at"]) >= str(latest.get("started_at", ""))
        )
        if should_replace:
            _atomic_json(latest_path, document)


def next_due_at(
    market: str, observed_date: str, allowance: timedelta = PUBLICATION_ALLOWANCE,
    *, calendar_name: str | None = None,
) -> str:
    """Return the next scheduled close plus provider publication allowance."""

    calendar_name = calendar_name or MARKET_CALENDARS[market][0]
    calendar = get_calendar(calendar_name)
    start = date.fromisoformat(observed_date) + timedelta(days=1)
    schedule = calendar.schedule(start_date=start, end_date=start + timedelta(days=14))
    if schedule.empty:
        raise PublicationError(f"no future {calendar_name} session found")
    close = schedule.iloc[0]["market_close"].to_pydatetime()
    return _rfc3339(close + allowance)


def calendar_session(
    market: str, observed_date: str, *, calendar_name: str | None = None,
) -> tuple[datetime, str]:
    """Validate that a date is a session and return close and next due time."""

    calendar_name = calendar_name or MARKET_CALENDARS[market][0]
    calendar = get_calendar(calendar_name)
    day = date.fromisoformat(observed_date)
    schedule = calendar.schedule(start_date=day, end_date=day)
    if schedule.empty:
        raise PublicationError(f"{observed_date} is not a {calendar_name} trading session")
    close = schedule.iloc[0]["market_close"].to_pydatetime().astimezone(timezone.utc)
    return close, next_due_at(market, observed_date, calendar_name=calendar_name)


@lru_cache(maxsize=16)
def _index_closes(market: str, year: int) -> dict[str, datetime]:
    calendar = get_calendar(MARKET_CALENDARS[market][0])
    sessions = calendar.schedule(start_date=date(year, 1, 1), end_date=date(year, 12, 31))
    return {day.date().isoformat(): stamp.to_pydatetime().astimezone(timezone.utc)
            for day, stamp in sessions["market_close"].items()}


def confirmation_delay(market: str, day: str) -> timedelta | None:
    """Apply the SPY policy from the first prospective volatility session only."""
    if market in DELAYED_INDEXES:
        return INDEX_CONFIRMATION
    if market == "us" and day >= SPY_CONFIRMATION_FROM:
        return timedelta(minutes=45)
    return None


def provisional_index(market: str, day: str, available_at: str) -> bool:
    """Identify receipts from before the closing quote could be confirmed."""
    delay = confirmation_delay(market, day)
    if delay is None:
        return False
    close = _index_closes(market, date.fromisoformat(day).year).get(day)
    if close is None:
        raise PublicationError(f"{market}: no trading session for {day}")
    return _parse_time(available_at, "available_at") < close + delay


def waiting_for_index(market: str, now: datetime) -> bool:
    day = now.astimezone(ZoneInfo(MARKET_CALENDARS[market][1])).date()
    delay = confirmation_delay(market, day.isoformat())
    if delay is None:
        return False
    close = _index_closes(market, day.year).get(day.isoformat())
    return close is not None and close <= now < close + delay


def validate_index_quote(market: str, record: Mapping[str, Any], *, published_close=None) -> None:
    """Require the provider's last trade to confirm the same session and daily bar."""
    if confirmation_delay(market, record["observed_date"]) is None:
        return
    source = record["source"]
    day, received = record["observed_date"], record["available_at"]
    if provisional_index(market, day, received):
        raise PublicationError(f"{market}: waiting for index close confirmation")
    close = _index_closes(market, date.fromisoformat(day).year)[day]
    traded = _parse_time(source.get("market_time"), "provider market_time")
    quote = source.get("market_price")
    price = (source["price_window"]["rows"][-1]["adjusted_close"]
             if published_close is None else published_close)
    if (source.get("provider") != "Yahoo Finance"
            or not close <= traded <= _parse_time(received, "available_at")
            or traded.astimezone(ZoneInfo(MARKET_CALENDARS[market][1])).date().isoformat() != day
            or not _price_number(quote)
            or not math.isclose(quote, price, rel_tol=0, abs_tol=0.005)):
        raise PublicationError(f"{market}: provider time or price does not confirm the closing bar")


def _confirms_provisional(market, previous, current):
    # publish_release has already verified the new quote, window, components and calibration.
    if not provisional_index(market, previous["observed_date"], previous["available_at"]):
        return False
    old, new = previous["source"], current["source"]
    return (previous["calibration"] == current["calibration"]
            and all(old[key] == new[key] for key in ("provider", "symbols", "calendar", "timezone"))
            and old["price_window"]["auto_adjust"] == new["price_window"]["auto_adjust"]
            and old["price_window"]["rows"][:-1] == new["price_window"]["rows"][:-1]
            and previous["trend"][:-1] == current["trend"][:-1])


def _verified_observation(record: Mapping[str, Any]) -> dict[str, Any]:
    restored = dict(record, status="verified")
    restored.pop("closed_date", None)
    restored.pop("closed_checked_at", None)
    return restored


def _validate_receipt_time(market: str, received: datetime, session_close: datetime, next_due: str) -> None:
    if received < session_close:
        raise PublicationError(f"{market}.available_at predates the session close")
    # The allowance delays the warning on the page. The observation itself
    # becomes historical the instant the next scheduled session closes.
    next_close = _parse_time(next_due, "next_due_at") - PUBLICATION_ALLOWANCE
    if received >= next_close:
        raise PublicationError(f"{market}: the next exchange session had already closed at receipt")


def calendar_carry_record(
    market: str,
    previous: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Carry a verified close while it is current, or let the caller fetch it."""

    now = (now or _utc_now()).astimezone(timezone.utc)
    calendar_name, zone, _, _ = MARKET_CALENDARS[market]
    local_day = now.astimezone(ZoneInfo(zone)).date()
    calendar = get_calendar(calendar_name)
    today_schedule = calendar.schedule(start_date=local_day, end_date=local_day)
    scheduled = not today_schedule.empty
    if previous.get("status") not in {"verified", "closed"}:
        return None
    if provisional_index(market, previous["observed_date"], previous["available_at"]):
        return None
    if scheduled and now >= today_schedule.iloc[0]["market_close"]:
        if (previous["observed_date"] == local_day.isoformat()
                and confirmation_delay(market, previous["observed_date"])
                and (market == "us" or previous.get("source", {}).get("market_time"))):
            validate_index_quote(market, previous)
            return _verified_observation(previous)
        return None
    recent = calendar.schedule(start_date=local_day - timedelta(days=30), end_date=local_day)
    completed = recent[recent["market_close"] <= now]
    if completed.empty:
        raise PublicationError(f"{market}: no completed session precedes the closure")
    last_completed = completed.index[-1].date().isoformat()
    if previous.get("observed_date") != last_completed:
        return None
    if market == "us":
        validate_index_quote(market, previous)
    if scheduled:
        return _verified_observation(previous)
    if previous.get("status") == "closed" and previous.get("closed_date") == local_day.isoformat():
        return dict(previous)
    schedule = calendar.schedule(start_date=local_day, end_date=local_day + timedelta(days=14))
    if schedule.empty:
        raise PublicationError(f"{market}: no next session found after closure")
    next_close = schedule.iloc[0]["market_close"].to_pydatetime() + PUBLICATION_ALLOWANCE
    record = dict(previous)
    record.update(
        status="closed",
        closed_date=local_day.isoformat(),
        closed_checked_at=_rfc3339(now),
        next_due_at=_rfc3339(next_close),
    )
    return record


def closure_record(market, previous, *, now=None):
    record = calendar_carry_record(market, previous, now=now)
    return record if record and record["status"] == "closed" else None


def _fetch_yahoo_history(symbol: str, *, start: str, end: str, timeout: float):
    import yfinance as yf
    from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError
    from requests.exceptions import HTTPError
    from yfinance.exceptions import YFTickerMissingError

    # download() turns source exceptions into an empty frame. Use the underlying
    # single-ticker history and restore its exception setting after this fetch.
    with _YAHOO_HISTORY_LOCK:
        debug = yf.config.debug
        hide_exceptions = debug.hide_exceptions
        debug.hide_exceptions = False
        try:
            ticker = yf.Ticker(symbol)
            raw = ticker.history(
                start=start, end=end, interval="1d", actions=False, auto_adjust=True,
                timeout=timeout,
            )
            # end is exclusive. Retain compatibility with pre-rollout SPY history.
            guarded = symbol in {"^N225", "^KS11"} or (symbol == "SPY" and end > SPY_CONFIRMATION_FROM)
            if raw is not None and not raw.empty and guarded:
                # In pinned yfinance 1.2.2 the public history_metadata property may fetch
                # a *different* intraday response. Read only this daily response or fail.
                meta = getattr(getattr(ticker, "_price_history", None), "_history_metadata", None)
                if not isinstance(meta, dict) or meta.get("symbol") != symbol:
                    raise PublicationError(f"{symbol}: missing or mismatched provider metadata")
                if symbol == "SPY" and (meta.get("currency") != "USD"
                                        or meta.get("exchangeTimezoneName") != MARKET_CALENDARS["us"][1]
                                        or meta.get("dataGranularity") != "1d"):
                    raise PublicationError(f"{symbol}: inconsistent provider contract")
                for key in ("regularMarketTime", "regularMarketPrice"):
                    raw.attrs[key] = meta.get(key)
            return raw
        except CurlHTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            if isinstance(status, int) and 400 <= status < 600:
                kind = "Client" if status < 500 else "Server"
                raise HTTPError(f"{status} {kind} Error: Yahoo Finance", response=exc.response) from exc
            raise PublicationError(f"{symbol}: Yahoo Finance HTTP response had no usable status") from exc
        except YFTickerMissingError as exc:
            raise PublicationError(f"{symbol}: provider returned empty or truncated prices: {exc}") from exc
        finally:
            debug.hide_exceptions = hide_exceptions


def _restore_previous_close(market, close, expected, previous, fetched_at):
    """Recover just the immediately preceding index close from its original receipt.

    Only an otherwise complete new window, with *all* common prices equal, qualifies.
    In particular this cannot substitute the newest close or a changed adjustment.
    """
    import pandas as pd

    if (market not in {"jp", "kr"} or not previous or len(expected) < 252
            or previous.get("status") not in {"verified", "closed"}):
        return close, None
    days = [stamp.date() for stamp in close.index]
    prior_day = expected[-2]
    valid_days = [d for d, value in zip(days, close) if not pd.isna(value)]
    if (valid_days != expected[:-2] + expected[-1:] or
            days not in (expected, valid_days) or previous.get("observed_date") != prior_day.isoformat()
            or provisional_index(market, previous["observed_date"], previous["available_at"])):
        return close, None
    source = previous["source"]
    _price_window_inputs(market, source)
    window = source["price_window"]
    available = _parse_time(previous["available_at"], "prior receipt")
    if (source["as_of"] != prior_day.isoformat() or
            _parse_time(window["receipt_time"], "prior window") != available or available >= fetched_at):
        raise PublicationError(f"{market}: inconsistent prior receipt")
    known = {row["session_date"]: row["adjusted_close"] for row in window["rows"]}
    for day, price in zip(days, close):
        if day < prior_day and known.get(day.isoformat()) != price:
            raise PublicationError(f"{market}: prior window disagrees on {day}")
    values = dict(zip(days, close))
    values[prior_day] = known[prior_day.isoformat()]
    restored = pd.Series([values[d] for d in expected], index=pd.DatetimeIndex(expected))
    return restored, {"session_date": prior_day.isoformat(), "available_at": previous["available_at"],
                      "window_sha256": window["sha256"], "matched_sessions": len(expected)-2}


def fetch_live_market(market: str, *, now: datetime | None = None, timeout: float = 20.0,
                      previous=None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch timestamped canonical prices and build a validated market record.

    The caller supplies the score formula callback through ``daily_update``;
    this function returns its inputs plus a provider/session receipt.
    """
    if market == "eu":
        return fetch_stoxx_market(now=now, timeout=timeout)

    import pandas as pd
    try:
        from .utils import rsi
    except ImportError:  # direct `python src/daily_update.py` execution
        from utils import rsi

    requested_now = now
    now = (now or _utc_now()).astimezone(timezone.utc)
    calendar_name, zone, symbol, prefix = MARKET_CALENDARS[market]
    local_day = now.astimezone(ZoneInfo(zone)).date()
    calendar = get_calendar(calendar_name)
    recent = calendar.schedule(start_date=local_day - timedelta(days=32), end_date=local_day)
    completed_recent = recent[recent["market_close"] <= pd.Timestamp(now)]
    if completed_recent.empty:
        raise PublicationError(f"{market}: no completed exchange session is available")
    last_completed = completed_recent.index[-1].date()
    if waiting_for_index(market, now):
        raise PublicationError(f"{market}: waiting for index close confirmation")
    start = window_start(market, last_completed)
    min_periods = 50 if market == "tw" else 60
    raw = _fetch_yahoo_history(
        symbol,
        start=start.isoformat(),
        end=(local_day + timedelta(days=1)).isoformat(),
        timeout=timeout,
    )
    fetched_at = now if requested_now is not None else _utc_now()
    if raw is None or raw.empty:
        raise PublicationError(f"{market}: provider returned empty or truncated prices")
    if isinstance(raw.columns, pd.MultiIndex):
        keys = [col for col in raw.columns if col in {("Close", symbol), (symbol, "Close")}]
    else:
        keys = [col for col in raw.columns if col == "Close"]
    if len(keys) != 1:
        raise PublicationError(f"{market}: expected one Close column for {symbol}")
    close = raw[keys[0]]
    index = close.index
    if isinstance(index, pd.DatetimeIndex) and index.tz is not None:
        index = index.tz_convert(zone).tz_localize(None)
    if not index.is_monotonic_increasing or index.has_duplicates:
        raise PublicationError(f"{market}: provider dates are duplicate or out of order")
    completed = calendar.schedule(start_date=start, end_date=last_completed)
    dates = pd.Index([stamp.date() for stamp in index])
    # Some vendors include empty placeholders on announced closure dates.
    # A numeric price on such a date is contradictory and fails the window check.
    closed_placeholder = dates.isin(CLOSURES.get(calendar_name, ())) & close.isna().to_numpy()
    provisional = dates > last_completed
    retained = ~provisional & ~closed_placeholder
    if not retained.any():
        raise PublicationError(f"{market}: no price for the last completed session")
    close = close.iloc[retained]
    index = index[retained]
    close.index = index
    close, reused = _restore_previous_close(
        market, close, [stamp.date() for stamp in completed.index], previous, fetched_at)
    index = close.index
    if close.isna().any():
        raise PublicationError(f"{market}: provider returned NaN price rows")
    required_rows = min_periods if market in {"us", "tw"} else 61
    if len(close) < required_rows:
        raise PublicationError(
            f"{market}: truncated history ({len(close)} rows; need at least {required_rows})"
        )
    expected = {stamp.date() for stamp in completed.index}
    actual = {stamp.date() for stamp in index}
    missing_sessions = sorted(expected - actual)
    if missing_sessions:
        raise PublicationError(
            f"{market}: missing internal exchange session(s): "
            + ", ".join(day.isoformat() for day in missing_sessions[:3])
        )
    if actual != expected:
        raise PublicationError(f"{market}: unexpected price dates outside the exchange window")
    if not all(_price_number(value) for value in close):
        raise PublicationError(f"{market}: expected finite positive numeric prices")
    observed = index[-1].date().isoformat()
    if date.fromisoformat(observed) != last_completed:
        raise PublicationError(f"{market}: provider omitted the last completed session {last_completed}")
    session_close, due = calendar_session(market, observed)
    _validate_receipt_time(market, fetched_at, session_close, due)
    values = {
        f"{prefix}_RSI14": round(float(rsi(close).iloc[-1]), 1),
        f"{prefix}_vs_52w_high_pct": round(float(close.iloc[-1] / close.rolling(252, min_periods=min_periods).max().iloc[-1] * 100), 1),
        f"{prefix}_20d_return_pct": round(float((close.iloc[-1] / close.iloc[-21] - 1) * 100), 2),
    }
    receipt_time = _rfc3339(fetched_at)
    price_rows = [
        {"session_date": stamp.date().isoformat(), "adjusted_close": float(value)}
        for stamp, value in zip(index, close, strict=True)
    ]
    price_window = build_price_window(
        symbol, calendar_name, zone, receipt_time, price_rows, auto_adjust=True
    )
    receipt = {
        "observed_date": observed,
        "available_at": receipt_time,
        "next_due_at": due,
        "source": {
            "provider": "Yahoo Finance",
            "symbols": [symbol],
            "calendar": calendar_name,
            "timezone": zone,
            "as_of": observed,
            "fetched_at": receipt_time,
            "provisional_rows_excluded": int(provisional.sum()),
            "empty_announced_closure_rows": int(closed_placeholder.sum()),
            **({"reused_prior_close": reused} if reused else {}),
            "instrument_role": "proxy" if market == "eu" else "benchmark",
            "price_window": price_window,
        },
    }
    if confirmation_delay(market, observed):
        timestamp = raw.attrs.get("regularMarketTime")
        if not _price_number(timestamp) or timestamp > fetched_at.timestamp():
            raise PublicationError(f"{market}: missing or invalid provider time")
        receipt["source"].update(
            market_time=_rfc3339(datetime.fromtimestamp(timestamp, timezone.utc)),
            market_price=raw.attrs.get("regularMarketPrice"),
        )
        validate_index_quote(market, receipt)
    return values, receipt


def fetch_stoxx_market(
    *, now: datetime | None = None, timeout: float = 20.0,
    base_source: Mapping[str, Any] | None = None, seed: str | os.PathLike[str] | None = None,
):
    """Fetch SX5E from STOXX's public chart, reconciled to its EOD report."""
    import pandas as pd
    from requests.exceptions import ConnectionError, HTTPError, Timeout
    try:
        from . import stoxx_prices
    except ImportError:  # direct daily_update.py invocation
        import stoxx_prices

    cutoff = (now or _utc_now()).astimezone(timezone.utc)
    calendar_name, zone, symbol, _ = MARKET_CALENDARS["eu"]
    local_day = cutoff.astimezone(ZoneInfo(zone)).date()
    calendar = get_calendar(calendar_name)
    recent = calendar.schedule(local_day - timedelta(days=32), local_day)
    completed = recent.loc[recent["market_close"] <= pd.Timestamp(cutoff)]
    if completed.empty:
        raise PublicationError("eu: no completed STOXX Europe session")
    observed = completed.index[-1].date()
    start = window_start("eu", observed)
    expected = [stamp.date() for stamp in calendar.schedule(start, observed).index]
    if base_source is not None:
        _price_window_inputs("eu", base_source)
    try:
        raw_prices, provider_receipts = stoxx_prices.fetch_daily(
            timeout, base_source=base_source, seed=seed
        )
    except (ConnectionError, HTTPError, Timeout):
        raise
    except Exception as exc:
        raise PublicationError(f"eu: STOXX source fetch or reconciliation failed: {exc}") from exc
    if not isinstance(raw_prices, Mapping):
        raise PublicationError("eu: STOXX source returned an invalid price mapping")
    if not isinstance(provider_receipts, list) or len(provider_receipts) != 2:
        raise PublicationError("eu: STOXX source did not return chart and EOD receipts")
    receipts = []
    for receipt in provider_receipts:
        if not isinstance(receipt, Mapping) or set(receipt) != {"url", "sha256", "received_at"}:
            raise PublicationError("eu: STOXX provider receipt is malformed")
        received_at = _parse_time(str(receipt["received_at"]), "STOXX receipt")
        if not isinstance(receipt["url"], str) or len(str(receipt["sha256"])) != 64:
            raise PublicationError("eu: STOXX provider receipt identity is malformed")
        receipts.append({"url": receipt["url"], "sha256": receipt["sha256"],
                         "received_at": _rfc3339(received_at)})
    if [item["url"] for item in receipts] != [stoxx_prices.CHART_URL, stoxx_prices.EOD_URL]:
        raise PublicationError("eu: STOXX receipts do not match the approved chart and EOD sources")
    fetched_at = _parse_time(receipts[-1]["received_at"], "STOXX EOD receipt")
    if receipts[0]["received_at"] > receipts[-1]["received_at"]:
        raise PublicationError("eu: STOXX receipts are out of order")
    if observed not in raw_prices:
        raise PublicationError(f"eu: STOXX source omitted the last completed session {observed}")
    rows = {day: float(value) for day, value in raw_prices.items() if start <= day <= observed}
    if sorted(rows) != expected:
        missing = ", ".join(day.isoformat() for day in expected if day not in rows)
        unexpected = sorted(set(rows) - set(expected))
        detail = f": {missing}" if missing else (f": unexpected {unexpected[0].isoformat()}" if unexpected else "")
        raise PublicationError("eu: STOXX calendar and price coverage differ" + detail)
    if not all(_price_number(value) for value in rows.values()):
        raise PublicationError("eu: STOXX source returned non-finite or non-positive prices")
    session_close, due = calendar_session("eu", observed.isoformat())
    _validate_receipt_time("eu", fetched_at, session_close, due)
    prices = [{"session_date": day.isoformat(), "adjusted_close": rows[day]} for day in expected]
    receipt_time = _rfc3339(fetched_at)
    source = {
        "provider": "STOXX", "symbols": [symbol], "calendar": calendar_name, "timezone": zone,
        "as_of": observed.isoformat(), "fetched_at": receipt_time,
        "url": stoxx_prices.CHART_URL, "instrument_role": "benchmark",
        "price_convention": "published EUR price-index close", "provider_receipts": receipts,
        "price_window": build_price_window(symbol, calendar_name, zone, receipt_time, prices, auto_adjust=False),
    }
    return _price_window_inputs("eu", source), {
        "observed_date": observed.isoformat(), "available_at": receipt_time,
        "next_due_at": due, "source": source,
    }


def fetch_twse_market(*, now: datetime | None = None, timeout: float = 20.0, confirm_backup: bool = False):
    """Obtain the TAIEX index. Only public refreshes opt into a two-report backup."""

    cutoff = (now or _utc_now()).astimezone(timezone.utc)
    calendar_name, zone, _, _ = MARKET_CALENDARS["tw"]
    local_day = cutoff.astimezone(ZoneInfo(zone)).date()
    calendar = get_calendar(calendar_name)
    recent = calendar.schedule(local_day - timedelta(days=32), local_day)
    completed = recent.loc[recent["market_close"] <= cutoff]
    if completed.empty:
        raise PublicationError("tw: no completed TWSE session")
    observed = completed.index[-1].date()
    start = window_start("tw", observed)
    expected = [stamp.date() for stamp in calendar.valid_days(start, observed)]

    def received_at():
        return _rfc3339(cutoff if now is not None else _utc_now())

    try:
        rows, receipts, url = twse_prices.fetch_window(
            start, expected, timeout, received_at, confirm_backup=confirm_backup
        )
    except twse_prices.CoverageError as exc:
        raise PublicationError(str(exc)) from exc
    as_of = observed.isoformat()
    receipt_time = receipts[-1]["received_at"]
    session_close, due = calendar_session("tw", as_of)
    _validate_receipt_time("tw", _parse_time(receipt_time, "TWSE receipt"), session_close, due)
    prices = [{"session_date": day.isoformat(), "adjusted_close": rows[day]} for day in expected]
    source = {
        "provider": "Taiwan Stock Exchange", "symbols": ["TAIEX"], "calendar": calendar_name,
        "timezone": zone, "as_of": as_of, "fetched_at": receipt_time, "url": url,
        "instrument_role": "benchmark", "price_convention": "published price index close",
        "provider_receipts": receipts,
        "price_window": build_price_window("TAIEX", calendar_name, zone, receipt_time, prices, auto_adjust=False),
    }
    return _price_window_inputs("tw", source), {
        "observed_date": as_of, "available_at": receipt_time, "next_due_at": due, "source": source,
    }


def merge_scores_csv(existing: str, market_records: Mapping[str, Mapping[str, Any]]) -> str:
    """Return a complete as-of history with verified observations merged."""
    normalized = validate_scores_csv(existing)
    reader = csv.DictReader(io.StringIO(normalized))
    rows = {row["date"]: row for row in reader}
    for market, record in market_records.items():
        if record.get("status") != "verified":
            continue
        day = str(record["observed_date"])
        row = rows.setdefault(day, {name: "" for name in SCORES_HEADER})
        row["date"] = day
        field = f"{market}_score"
        if not row[field] or float(row[field]) != float(record["score"]):
            row[field] = str(record["score"])
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=SCORES_HEADER, lineterminator="\n")
    writer.writeheader()
    for day in sorted(rows):
        writer.writerow(rows[day])
    return validate_scores_csv(output.getvalue())


def new_attempt(data_dir: str | os.PathLike[str], requested: list[str]) -> dict[str, Any]:
    pointer = read_pointer(data_dir)
    base = pointer.get("version") if pointer else None
    return {
        "attempt_id": uuid.uuid4().hex,
        "started_at": _rfc3339(),
        "status": "running",
        "requested_markets": requested,
        "market_results": {},
        "previous_version": base,
        "base_version": base,
    }
