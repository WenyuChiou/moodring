"""Build and verify a versioned MoodRing research site from an existing local score release."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import math
import os
import re
from statistics import median
import sys
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.market_sessions import get_calendar
from src.publication import (MARKET_CALENDARS, MARKETS, PublicationError, _price_window_inputs,
                             calendar_session, provisional_index, validate_scores_csv)

LOGGER = logging.getLogger(__name__)

TAIEX_SOURCE = "https://www.twse.com.tw/zh/indices/taiex/mi-5min-hist.html"
TAIEX_FORWARD_SESSIONS = 20
LOCAL_RESEARCH_SWITCH = "local-research.enabled"
LOCAL_RESEARCH_FILE = "local-research.json"
PUBLIC_SWITCH = "public.enabled"
# The local panel describes one frozen, pre-reserve study and its exact calibration.
STUDY_SHA256 = "511f9ce26e541b2b4f186d577c49dbb5fe7342648e8ae1809b5b3b9364f0806a"
MARKET_CHARTS = {
    "us": ("SPY", "Yahoo Finance", "https://finance.yahoo.com/quote/SPY/history/"),
    "jp": ("Nikkei 225", "Yahoo Finance", "https://finance.yahoo.com/quote/%5EN225/history/"),
    "kr": ("KOSPI", "Yahoo Finance", "https://finance.yahoo.com/quote/%5EKS11/history/"),
    "eu": ("EURO STOXX 50", "STOXX", "https://stoxx.com/index/sx5e/"),
}
STATIC = ("index.html", "tw.html", "landing.html", "evidence.html", "evidence-tw.html", "dashboard.js", "dashboard.css")
OBS_COLUMNS = ("market", "session_date", "score", "score_status", "original_published_close_score",
               "recomputed_close_score", "available_at", "evidence_recorded_at", "source", "source_reference",
               "publication_version", "rsi", "relative_to_high_pct", "momentum_20d_pct", "formula_reference",
               "source_close", "source_symbol", "source_auto_adjust", "rsi_weight", "relative_to_high_weight",
               "momentum_20d_weight")
SUMMARY = ("observed_date", "available_at", "score", "status", "source", "drivers", "calibration")
ALLOWED_CONTEXT = {"us": {"www.federalreserve.gov", "federalreserve.gov"},
                   "tw": {"www.cbc.gov.tw", "cbc.gov.tw", "www.twse.com.tw", "twse.com.tw", "openapi.twse.com.tw"}}
DEFINITIONS = """# MoodRing observations

UTF-8 (with BOM) CSV. Rows use each market's local trading date. Blank values are missing.
score is the archived series value or a verified close. original_published_close_score is
populated only for explicitly recovered or newly verified published closes. reconstructed
research values appear only in recomputed_close_score. A reconstructed row is unavailable
as a historical published score. available_at is the receipt time for verified live inputs;
evidence_recorded_at is the archive or reconstruction evidence time and may be much later.
Publication versions and calibration references identify the inputs for auditable closes.
RSI, relative high and 20-session momentum are the rounded inputs to the stored scoring rule.
US/TW use a 90-calendar-day price window for the high. JP/KR/EU use up to 252 closes.
Daily verification is market-specific. A market without a verified close retains its archival status.
Missing exchange sessions between verified observations have score_status=missing and blank
values when no other evidence exists. Weekends and closures do not create placeholder rows.
For a complete later window and unchanged calibration, a recovered gap has status
recomputed and only recomputed_close_score populated. The later window digest and
receipt time are retained. It never enters public_validation.forward in v1.json.
For Japan and Korea, a receipt within 25 minutes of the auction is provisional.
public_validation.excluded_forward preserves withdrawn receipts. They never count
towards performance. A later confirmed receipt can enter the same day's cohort
only with its own timestamp and before the next open.
Forward observations are frozen before the next open and settle from the next close
through the twentieth following exchange close. A missing outcome is not a zero.
Source close, symbol, vendor adjustment flag and weights are supplied for verified observations when available.
The optional behavior observations are dated historical percentiles. No underlying positions
or headlines are disclosed. Volatility is annualized from daily squared log returns.
The US price model uses the last 5, 20 and 60 returns. Starting on 2026-12-28, newly
recorded US forward entries freeze the volatility estimate and two benchmarks.
realized_volatility_pct uses the same entry, exit and 20 returns as the forward cohort.
A trailing reading for Taiwan has no corresponding forecast. Volatility has no direction.
The Taiwan trend in v1.json aligns the score ledger to official TWSE daily closes. Rows carry
score_status, original_score, recomputed_score, the underlying score_archive_status and price_status.
An archived score can come from a retrospective series. Archived and recomputed rows are distinct
from documented original closes. Missing prices are null. Dates from verified official price
months follow the exchange's published session list. Original provider responses are kept outside
this bundle. price_archive_sha256 identifies the normalized input and price_archive_months records
the raw TWSE monthly response digests.

forward_20d_pct is the actual TAIEX closing-price change in percent, calculated as
100 * (close at the twentieth following exchange session / observation-date close - 1).
It is a retrospective outcome, separate from as-of analogues and any forecast.
forward_20d_end is present for realized returns. A window extending past the latest close
is pending when available sessions are contiguous. Missing official closes or unverified
intervals make the outcome unavailable.
peak_20d_pct is the highest of the next twenty closing prices relative to that same
observation-date close. peak_20d_date is the first session reaching that close.
The peak is reported only after the full window matures. Realized peaks differ from
intraday highs and from returns measured after the next-session close in prospective research.
"""


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(path, default=None):
    if default is not None and not path.is_file():
        return default
    return json.loads(path.read_bytes())


def news_evidence():
    """Ship just the prespecified joint comparison, with no daily recommendations."""
    raw = (ROOT / "reports/semantic-study.json").read_bytes().replace(b"\r\n", b"\n")
    if sha(raw) != "5f9aa60a627cd6ef415aa74912eacda9f64398022fe4b075ae6648ecd4fb7a3e":
        raise ValueError("Unverified news study")
    report = json.loads(raw)
    public = {}
    for code in MARKETS:
        sample = report["markets"][code]["joint"]
        row = {k: sample[k] for k in ("n", "start", "end")}
        for outcome in ("terminal", "risk"):
            row[outcome] = {k: sample[outcome][k] for k in ("control", "model", "research_pass")}
        row["events"] = sample["risk"]["events"]
        public[code] = row
    return public


def stress_evidence():
    """Only fixed aggregate comparisons. Never publish a current alert or model inputs."""
    raw = (ROOT / "reports/stress-study.json").read_bytes().replace(b"\r\n", b"\n")
    if sha(raw) != "309cbde627608614d214d4b38add34c0b50e22fe3ad8eb0cc485ee0521a4d7ad":
        raise ValueError("Unverified stress study")
    report = json.loads(raw)
    public = {}
    for code in MARKETS:
        sample = report["markets"][code]
        public[code] = {}
        for pair in ("RX", "RS", "SD"):
            row = {k: sample[k] for k in ("n", "start", "end", "events")}
            for outcome in ("terminal", "risk"):
                result = sample["tests"][pair+"_"+outcome]
                row[outcome] = {k: result[k] for k in ("control", "model", "research_pass")}
            row["alerts"] = [{k: sample["alerts"][model][k]
                              for k in ("alerts", "hits", "false_alarms", "missed")} for model in pair]
            row["threshold"] = report["alert"]
            public[code][pair] = row
    return public


def signal_evidence():
    """Pin an aggregate-only comparison. A candidate cannot become a current signal."""
    raw = (ROOT / "reports/signals-study.json").read_bytes().replace(b"\r\n", b"\n")
    if sha(raw) != "8c2703f9510244f5b604619c831123589a296e76c67f35645f13ae4c1d292235":
        raise ValueError("Unverified signals study")
    study = json.loads(raw)
    public = {}
    for code in MARKETS:
        proposals = public[code] = {}
        for kind, results in study["markets"][code].items():
            proposals[kind] = {}
            for target, result in results.items():
                row = {k: result[k] for k in ("n", "start", "end", "active", "months", "research_pass")}
                row.update(control=result["loss"]["control"], model=result["loss"]["estimate"],
                           insufficient=not all(result["checks"][k] for k in ("coverage", "events", "exposure")))
                if target != "terminal":
                    alerts = result["alerts"]
                    row.update(events=alerts["estimate"]["events"], threshold=study["thresholds"][target],
                               nonoverlap=alerts["estimate"]["nonoverlap"])
                    row["alerts"] = [{k: alerts[model][k] for k in ("alerts", "hits", "false_alarms", "missed")}
                                     for model in ("control", "estimate")]
                proposals[kind][target] = row
    return public


def parse_time(value):
    try:
        converted = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return converted if converted.tzinfo is not None else None
    except ValueError:
        return None


def iso_day(value):
    return date.fromisoformat(value).isoformat() == value


def weight_reference(record):
    return record.get("calibration", {}).get("sha256", "")


def public_market(record):
    result = deepcopy(record)
    source = result["source"]
    source.pop("price_window", None)
    return result


def exclude_provisional(data, latest, invalid_days):
    """Remove provisional-only scores from both public series without altering the archive."""
    if not any(invalid_days.values()):
        return data
    for m, days in invalid_days.items():
        if days:
            latest[m]["trend"] = [p for p in latest[m]["trend"] if p["date"] not in days]
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in reader:
        for m, days in invalid_days.items():
            if row["date"] in days:
                row[m + "_score"] = ""
        writer.writerow(row)
    return validate_scores_csv(output.getvalue()).encode()


def snapshot_index(data, latest, source_version, *, sources=None, provisional=None):
    snapshots = {m: {} for m in MARKETS}
    # The same verified close may be carried into multiple releases. Retain its first receipt.
    dashboards = [load(path) for path in sorted((data / "releases").glob("*/dashboard.json"))]
    dashboards.append({"version": source_version, "markets": latest})
    for document in sorted(dashboards, key=lambda d: d.get("published_at") or "9999"):
        for market in MARKETS:
            row = document["markets"].get(market, {})
            when = parse_time(row.get("available_at"))
            if row.get("status") not in {"verified", "closed"} or not when:
                continue
            observed = row["observed_date"]
            if provisional_index(market, observed, row["available_at"]):
                if provisional is not None:
                    provisional[market].add(observed)
                continue
            prior = snapshots[market].get(observed)
            if prior and parse_time(prior["available_at"]) <= when:
                continue
            safe = public_market(row)
            snapshot = {key: safe[key] for key in SUMMARY if key in safe}
            window = row["source"].get("price_window", {})
            prices = window.get("rows", [])
            if prices and prices[-1]["session_date"] == observed:
                if sources is not None and row["source"].get("as_of") == observed:
                    sources[market][observed] = row["source"]
                snapshot["source_close"] = prices[-1]["adjusted_close"]
                if window.get("ticker"):
                    snapshot["source_symbol"] = window["ticker"]
                if isinstance(window.get("auto_adjust"), bool):
                    snapshot["source_auto_adjust"] = window["auto_adjust"]
                if len(prices) >= 2:
                    snapshot["daily_price_change_pct"] = round(
                        100 * (prices[-1]["adjusted_close"] / prices[-2]["adjusted_close"] - 1), 2
                    )
            snapshots[market][observed] = {**snapshot, "status": "verified", "release_version": document["version"]}
    return snapshots


def eligible_context(row, market, day, kind):
    if not isinstance(row, dict) or row.get("session_date") != day:
        return None
    url = urlparse(str(row.get("url", "")))
    if url.scheme != "https" or url.hostname not in ALLOWED_CONTEXT[market] or url.username or url.password:
        return None
    if kind == "event":
        stamp = parse_time(row.get("observed_at"))
        published = parse_time(row.get("published_at"))
        cutoff, _ = calendar_session(market, day)
        if not stamp or stamp > cutoff or (published and published > stamp):
            return None
        if published is None:
            try:
                timezone_name = "Asia/Taipei" if market == "tw" else "America/New_York"
                publisher_day = date.fromisoformat(row["published_at"])
                if row.get("published_at_precision") != "date" or publisher_day > stamp.astimezone(ZoneInfo(timezone_name)).date():
                    return None
            except (KeyError, TypeError, ValueError):
                return None
        if not row.get("title") or not row.get("publisher"):
            return None
        fields = ("title", "url", "publisher", "published_at", "observed_at", "session_date",
                  "author_note", "published_at_precision", "source_sha256")
    else:
        stamp = parse_time(row.get("available_at"))
        if market != "tw" or not stamp or stamp > datetime.now(timezone.utc):
            return None
        fields = ("label", "value", "unit", "change_5_sessions", "session_date", "source_session_date",
                  "available_at", "url", "source_sha256")
    return stamp, {key: row[key] for key in fields if key in row}


def verified_context(data, snapshots, latest):
    result = {"events": {}, "behavior": {}}
    archived = data.get("sessions", {})
    for market, dates in snapshots.items():
        latest_day = latest[market]["observed_date"]
        for day, snapshot in dates.items():
            historical = archived.get(market, {}).get(day, {})
            for plural, key in (("events", "event"), ("behavior", "behavior")):
                current = data.get(plural, {}).get(market) if day == latest_day else None
                eligible = eligible_context(current or historical.get(key), market, day, key)
                if not eligible:
                    continue
                stamp, clean = eligible
                if key == "event":
                    clean = {**clean, "score": snapshot["score"]}
                    if "daily_price_change_pct" in snapshot:
                        clean["daily_price_change_pct"] = snapshot["daily_price_change_pct"]
                if day == latest_day:
                    result[plural][market] = clean
                if stamp <= parse_time(snapshot["available_at"]):
                    snapshot[key] = clean
    return result


def csv_number(value):
    if value in (None, ""):
        return ""
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite observations")
    return str(value)


def safe_text(value):
    text = str(value or "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def observations_csv(csv_data, history_path, snapshots, *, recovery_sources=None, invalid_days=None):
    rows = {}
    if history_path and history_path.is_file():
        with history_path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                m, day = row["market"], row["session_date"]
                if m not in MARKETS or not iso_day(day):
                    raise ValueError("invalid session in research history")
                if (m, day) in rows:
                    raise ValueError(f"duplicate research history row for {m} on {day}")
                existing = csv_number(row.get("score_value", row.get("score", "")))
                rows[m, day] = dict(
                    score=existing,
                    score_status=safe_text(row.get("score_status")),
                    original_published_close_score=csv_number(row.get("original_published_close_score")),
                    recomputed_close_score=csv_number(row.get("recomputed_close_score")),
                    source_reference=safe_text(row.get("original_release_commit") or row.get("score_provenance_ref") or row.get("source_reference")),
                    evidence_recorded_at=safe_text(row.get("score_evidence_recorded_at") or row.get("first_archived_input_utc") or row.get("evidence_recorded_at")),
                )
    else:
        reader = csv.DictReader(io.StringIO(csv_data.decode("utf-8-sig")))
        for row in reader:
            for m in MARKETS:
                if row[m + "_score"]:
                    rows[m, row["date"]] = dict(score=csv_number(row[m + "_score"]), score_status="archived_series")
    for market, dates in snapshots.items():
        for day in (invalid_days or {}).get(market, ()):
            rows[market, day] = {"score_status": "missing"}
        if len(dates) > 1:
            calendar = get_calendar(MARKET_CALENDARS[market][0])
            for session in calendar.valid_days(min(dates), max(dates)):
                rows.setdefault((market, session.date().isoformat()), {"score_status": "missing"})
        for day, rec in dates.items():
            drivers = {d["name"]: d["value"] for d in rec.get("drivers", [])}
            weights = {d["name"]: d.get("weight") for d in rec.get("drivers", [])}
            rows.setdefault((market, day), {}).update(
                score=csv_number(rec["score"]), score_status="verified",
                original_published_close_score=csv_number(rec["score"]),
                available_at=rec["available_at"], source=safe_text(rec["source"]["provider"]),
                publication_version=rec["release_version"], formula_reference=weight_reference(rec),
                rsi=csv_number(drivers.get("rsi")), relative_to_high_pct=csv_number(drivers.get("vs_high")),
                momentum_20d_pct=csv_number(drivers.get("momentum")),
                source_close=csv_number(rec.get("source_close")), source_symbol=safe_text(rec.get("source_symbol")),
                source_auto_adjust=str(rec["source_auto_adjust"]).lower() if "source_auto_adjust" in rec else "",
                rsi_weight=csv_number(weights.get("rsi")), relative_to_high_weight=csv_number(weights.get("vs_high")),
                momentum_20d_weight=csv_number(weights.get("momentum")),
            )
    if recovery_sources is not None:
        from scripts.public_evidence import recover_scores
        recover_scores(rows, snapshots, recovery_sources)
    with io.StringIO(newline="") as buffer:
        writer = csv.DictWriter(buffer, fieldnames=OBS_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for (m, day), row in sorted(rows.items()):
            writer.writerow(dict(market=m, session_date=day, **row))
        return buffer.getvalue().encode("utf-8-sig")


def load_taiex_history(path):
    raw = path.read_bytes()
    archive = json.loads(raw)
    months = archive["months"]
    if archive["source_url"] != TAIEX_SOURCE or not isinstance(months, dict) or not months:
        raise ValueError("invalid TAIEX archive identity")
    if any(not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", month)
           or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
           for month, digest in months.items()):
        raise ValueError("invalid TAIEX archive month receipt")
    closes = {}
    last_day = ""
    for row in archive["rows"]:
        day, close = row["session_date"], row["close"]
        if (not iso_day(day) or day.replace("-", "")[:6] not in months or day <= last_day
                or type(close) not in (int, float) or not math.isfinite(close) or close <= 0):
            raise ValueError(f"invalid TAIEX archive close: {day}")
        closes[day] = close
        last_day = day
    if {day.replace("-", "")[:6] for day in closes} != set(months):
        raise ValueError("TAIEX archive contains an empty source month")
    return closes, months, sha(raw)


def taiex_coverage_breaks(sessions, months, archive_end, live_start):
    """Find sessions preceded by dates with no confirmed exchange coverage."""
    breaks = set()
    for first, second in zip(sessions, sessions[1:]):
        day = date.fromisoformat(first) + timedelta(days=1)
        stop = min(date.fromisoformat(second), live_start)
        while day < stop:
            if day > archive_end or day.strftime("%Y%m") not in months:
                breaks.add(second)
                break
            day += timedelta(days=1)
    return breaks


def add_taiex_forward_returns(rows, coverage_breaks=frozenset(), *, close_key="taiex_close"):
    """Annotate outcomes on the full exchange chronology before any chart filter."""
    for index, row in enumerate(rows):
        end = index + TAIEX_FORWARD_SESSIONS
        row.update(forward_20d_pct=None, forward_20d_end=None, peak_20d_pct=None, peak_20d_date=None)
        successors = rows[index + 1:end + 1]
        if row[close_key] is None or any(
            point[close_key] is None or point["date"] in coverage_breaks for point in successors
        ):
            row["forward_20d_status"] = "unavailable"
        elif end >= len(rows):
            row["forward_20d_status"] = "pending"
        else:
            row["forward_20d_status"] = "realized"
            row["forward_20d_end"] = rows[end]["date"]
            row["forward_20d_pct"] = 100 * (rows[end][close_key] / row[close_key] - 1)
            peak = max(successors, key=lambda point: point[close_key])
            row["peak_20d_pct"] = 100 * (peak[close_key] / row[close_key] - 1)
            row["peak_20d_date"] = peak["date"]


def chart_score(row):
    original, archived, recomputed = (
        float(row[col]) if row.get(col) else None
        for col in ("original_published_close_score", "score", "recomputed_close_score")
    )
    if any(value is not None and not 0 <= value <= 100 for value in (original, archived, recomputed)):
        raise ValueError("Trend score outside 0–100")
    stored_status = row.get("score_status", "")
    if original is not None:
        status, score = ("verified" if stored_status == "verified" else "original"), original
    elif stored_status == "unresolved_conflict":
        status, score = "conflict", None
    elif archived is not None:
        status, score = "archived", archived
    elif recomputed is not None:
        status, score = "recomputed", recomputed
    else:
        status, score = "missing", None
    return {"score": score, "score_status": status, "original_score": original, "recomputed_score": recomputed,
            "score_archive_status": stored_status}


def overlap_factor(market, earlier, later, overlap):
    """SPY distributions can rescale history. Require a single verified scale across all shared closes."""
    if len(overlap) < 5:
        raise ValueError("Historical market closes do not match the verified window")
    factor = 1.0
    tolerance = .005 if market == "tw" else .015
    if market == "us" and any(abs(earlier[day] - later[day]) > tolerance for day in overlap):
        factor = median(later[day] / earlier[day] for day in overlap)
    if not .95 <= factor <= 1.05 or any(abs(earlier[day] * factor - later[day]) > tolerance for day in overlap):
        raise ValueError("Historical market closes do not match the verified window")
    return factor


def bridge_closes(market, archive, live, sources):
    """Connect a rolling price window to the original archive using earlier verified windows."""
    digests = []
    provider = "Taiwan Stock Exchange" if market == "tw" else MARKET_CHARTS[market][1]
    while sources and len(live) >= 5 and len((archive.keys() & live.keys()) - {max(live)}) < 5:
        # The earliest receipt with five overlapping closes reaches furthest back.
        days = sorted(live)
        day = next((d for d in sorted(sources) if days[4] <= d < days[-1]
                    and sources[d].get("provider") == provider), None)
        if day is None:
            break
        source = sources[day]
        _price_window_inputs(market, source)
        window = source["price_window"]
        earlier = {r["session_date"]: r["adjusted_close"] for r in window["rows"]}
        if min(earlier) >= days[0] or source["as_of"] != day:
            break
        factor = overlap_factor(market, earlier, live, earlier.keys() & live.keys())
        live = {**{d: value * factor for d, value in earlier.items() if d < days[0]}, **live}
        digests.append(window["sha256"])
    return live, digests


def taiex_trend(record, observations, archive_path=None, *, sources=None):
    """Align the stored, separately labelled scores with independent official closes."""
    source = record.get("source", {})
    if record.get("status") not in {"verified", "closed"} or source.get("provider") != "Taiwan Stock Exchange":
        return None
    _price_window_inputs("tw", source)
    window = source["price_window"]
    live = {row["session_date"]: row["adjusted_close"] for row in window["rows"]}
    reader = csv.DictReader(io.StringIO(observations.decode("utf-8-sig")))
    scores = {row["session_date"]: row for row in reader if row["market"] == "tw"}
    archive_meta = {}
    coverage_breaks = set()
    closes = live
    sessions = set(live)
    if archive_path and archive_path.is_file():
        archive, months, digest = load_taiex_history(archive_path)
        try:
            live, links = bridge_closes("tw", archive, live, sources)
        except (PublicationError, ValueError, KeyError, TypeError) as exc:
            LOGGER.warning("TWSE historical connection unavailable (%s)", type(exc).__name__)
            links = []
        if any(abs(archive[day] - live[day]) >= 0.005 for day in archive.keys() & live.keys()):
            raise ValueError("TWSE archival and verified-window closes disagree")
        start = min((day for day, row in scores.items()
                     if any(row.get(col) for col in ("score", "original_published_close_score", "recomputed_close_score"))),
                    default=min(live))
        start, end = min(start, min(live)), max(live)
        closes = {**{day: price for day, price in archive.items() if start <= day <= end}, **live}
        # The exchange defines the chronology in covered months. In uncovered months,
        # keep the audited ledger's trading dates visible, with an explicit missing close.
        archive_end, live_start = max(archive), min(live)
        sessions = set(closes) | {day for day in scores if start <= day < live_start
                                  and (day > archive_end or day.replace("-", "")[:6] not in months)}
        archive_meta = {"price_archive_sha256": digest, "price_archive_months": months}
        if links:
            archive_meta["bridge_window_sha256"] = links
        coverage_breaks = taiex_coverage_breaks(sorted(sessions), months, date.fromisoformat(archive_end),
                                               date.fromisoformat(live_start))
    rows = []
    for day in sorted(sessions):
        close = closes.get(day)
        rows.append({"date": day, **chart_score(scores.get(day, {})), "taiex_close": close,
                     "price_status": "official" if close is not None else "missing"})
    add_taiex_forward_returns(rows, coverage_breaks)
    return {"rows": rows, "series_name": "TAIEX", "source_url": TAIEX_SOURCE,
            "price_window_sha256": window["sha256"], **archive_meta}


def private_chart_closes(path, market, window, live, *, sources=None, metadata=None):
    raw = path.read_bytes()
    archive = json.loads(raw)
    _, provider, url = MARKET_CHARTS[market]
    if (archive["market"], archive["symbol"], archive["provider"], archive["source_url"], archive["adjusted"]) != (
        market, window["ticker"], provider, url, window["auto_adjust"]
    ) or not parse_time(archive.get("retrieved_at")):
        raise ValueError("Unexpected market chart source")
    closes = {}
    previous = ""
    for row in archive["rows"]:
        day, close = row["session_date"], row["close"]
        if not iso_day(day) or day <= previous or type(close) not in (float, int) or not math.isfinite(close) or close <= 0:
            raise ValueError("Invalid historical market close")
        closes[day] = close
        previous = day
    live, links = bridge_closes(market, closes, live, sources)
    if links and metadata is not None:
        metadata["bridge_window_sha256"] = links
    last = max(live)
    # The archive can contain a provisional latest print. The verified window owns that date.
    overlap = (closes.keys() & live.keys()) - {last}
    factor = overlap_factor(market, closes, live, overlap)
    supplemental = {}
    for receipt in archive.get("supplemental_closes", []):
        day = receipt["date"]
        url = receipt["url"]
        if (market != "kr" or day not in closes or day >= last
                or not re.fullmatch(r"https://ecos\.bok\.or\.kr/api/StatisticSearch/sample/json/en/1/10/802Y001/D/\d{8}/\d{8}/0001000/", url)
                or not re.fullmatch(r"[0-9a-f]{64}", receipt["response_sha256"])):
            raise ValueError("Unexpected supplementary chart evidence")
        supplemental[day] = url
    merged = {**{day: price * factor for day, price in closes.items() if day < last}, **live}
    return merged, sha(raw), supplemental, factor


def market_trend(market, record, observations, history=None, *, sources=None):
    series, provider, url = MARKET_CHARTS[market]
    source = record.get("source", {})
    if record.get("status") not in {"verified", "closed"} or source.get("provider") != provider:
        return None
    _price_window_inputs(market, source)
    window = source["price_window"]
    closes = {row["session_date"]: row["adjusted_close"] for row in window["rows"]}
    private_digest, supplemental, factor = None, {}, 1.0
    metadata = {}
    if history is not None:
        closes, private_digest, supplemental, factor = private_chart_closes(
            history, market, window, closes, sources=sources, metadata=metadata)
    reader = csv.DictReader(io.StringIO(observations.decode("utf-8-sig")))
    scores = {row["session_date"]: row for row in reader if row["market"] == market}
    calendar = get_calendar(MARKET_CALENDARS[market][0])
    sessions = [stamp.date().isoformat() for stamp in calendar.valid_days(min(closes), max(closes))]
    rows = [{"date": day, **chart_score(scores.get(day, {})), "index_close": closes.get(day),
             "price_status": "official" if day in closes else "missing"} for day in sessions]
    for row in rows:
        if row["date"] in supplemental:
            row["index_close_source_url"] = supplemental[row["date"]]
    add_taiex_forward_returns(rows, close_key="index_close")
    payload = {"rows": rows, "series_name": series, "source_url": url, "price_window_sha256": window["sha256"], **metadata}
    if private_digest:
        payload["price_archive_sha256"] = private_digest
        payload["price_archive_scale"] = factor
    return payload


def retain_research_history(source, state_dir):
    """Save only the score/provenance columns needed by future scheduled releases."""
    fields = ("market", "session_date", "score_value", "score_status", "original_published_close_score",
              "recomputed_close_score", "original_release_commit", "score_provenance_ref",
              "score_evidence_recorded_at", "first_archived_input_utc")
    data = source.read_bytes()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not reader.fieldnames or not set(fields[:4]).issubset(reader.fieldnames):
        raise ValueError("research history schema does not match")
    with io.StringIO(newline="") as buffer:
        writer = csv.DictWriter(buffer, fields, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            writer.writerow({key: row.get(key) for key in fields})
        write_atomic(state_dir/"history.csv", buffer.getvalue().encode())
    write_atomic(state_dir/"history-origin.json", canonical({"source_sha256": sha(data)}))


def safe_pointer(root):
    p = load(root / "current.json")
    version = p["version"]
    expected = {"dashboard": f"releases/{version}/dashboard.json", "scores": f"releases/{version}/scores.csv"}
    if not isinstance(version, str) or not version.replace("-", "").replace("_", "").isalnum() or any(p[k] != v for k,v in expected.items()):
        raise ValueError("invalid release paths")
    return p


def verify_release(target, version):
    manifest = load(target / "manifest.json")
    anchors = {"dashboard.json", "scores.csv", "observations.csv", "v1.json", "DATA-DICTIONARY.md", "formula.md"}
    if manifest["version"] != version or set(manifest["sha256"]) != anchors:
        raise ValueError("release manifest incomplete")
    for name, digest in manifest["sha256"].items():
        if sha((target / name).read_bytes()) != digest:
            raise ValueError(f"release digest mismatch: {name}")
    dash, v1 = load(target / "dashboard.json"), load(target / "v1.json")
    if (dash["version"] != version or v1["version"] != version
            or v1["observations_csv"] != "observations.csv" or v1["bundle"] != "moodring-research.zip"):
        raise ValueError("download and dashboard versions differ")
    with ZipFile(target / "moodring-research.zip") as bundle:
        if set(bundle.namelist()) != {*anchors, "manifest.json"}:
            raise ValueError("bundle manifest incomplete")
        for name in bundle.namelist():
            if bundle.read(name) != (target/name).read_bytes():
                raise ValueError(f"bundle differs from published bytes: {name}")
    return manifest


def verify_local_charts(data, version, metadata):
    for market, digest in metadata.get("local_trend_sha256", {}).items():
        if market not in MARKET_CHARTS:
            raise ValueError("Unexpected market in the local chart manifest")
        envelope = load(data / "local-history" / f"{market}.json", {})
        if envelope.get("version") != version or sha(canonical(envelope.get("trend"))) != digest:
            raise ValueError(f"{market} local chart is absent or does not match its preview release")


def verify_site(output_dir):
    data = output_dir / "data"
    pointer = safe_pointer(data)
    if load(data / "market-health.json")["version"] != pointer["version"]:
        raise ValueError("market health and dashboard versions differ")
    release = (data / pointer["dashboard"]).parent
    manifest = verify_release(release, pointer["version"])
    metadata = load(release / "v1.json")
    overlay = load(data / LOCAL_RESEARCH_FILE, {})
    if overlay.get("version") == pointer["version"]:
        if sha(canonical(overlay.get("research"))) != metadata.get("local_research_sha256"):
            raise ValueError("local research digest differs from the preview release")
    verify_local_charts(data, pointer["version"], metadata)
    return manifest


def write_atomic(path, raw):
    with TemporaryDirectory(dir=path.parent, prefix=".promote-") as scratch:
        temp = Path(scratch) / path.name
        temp.write_bytes(raw)
        os.replace(temp, path)


def build_site(state_dir: Path, output_dir: Path, history_csv: Path | None = None):
    state_dir, output_dir = state_dir.resolve(), output_dir.resolve()
    if (output_dir == ROOT or ROOT / "docs" in (output_dir, *output_dir.parents)
            or state_dir in (output_dir, *output_dir.parents)
            or output_dir in state_dir.parents):
        raise ValueError("site output must be separate from the checked-in site and internal state")
    data = state_dir / "data"
    pointer = safe_pointer(data)
    original = load(data / pointer["dashboard"])
    if original["version"] != pointer["version"] or set(original["markets"]) != set(MARKETS):
        raise ValueError("unexpected internal dashboard version or market universe")
    csv_data = validate_scores_csv((data / pointer["scores"]).read_bytes()).encode()
    cells = {row["date"]: row for row in csv.DictReader(io.StringIO(csv_data.decode()))}
    for m, rec in original["markets"].items():
        if rec["status"] in {"verified","closed"}:
            score = cells.get(rec["observed_date"], {}).get(m+"_score","")
            if not score or float(score) != float(rec["score"]):
                raise ValueError(f"current dashboard/score mismatch for {m}")
    latest = {m: public_market(r) for m, r in original["markets"].items()}
    sources = {m: {} for m in MARKETS}
    provisional = {m: set() for m in MARKETS}
    snapshots = snapshot_index(data, original["markets"], pointer["version"], sources=sources,
                               provisional=provisional)
    invalid_days = {m: days.difference(snapshots[m]) for m, days in provisional.items()}
    for market, days in invalid_days.items():
        if latest[market]["observed_date"] in days:
            raise ValueError(f"{market}: cannot publish a provisional close")
    csv_data = exclude_provisional(csv_data, latest, invalid_days)
    context = verified_context(load(state_dir / "context.json", {}), snapshots, latest)
    if history_csv:
        retain_research_history(history_csv, state_dir)
    history_origin = load(state_dir / "history-origin.json", {})
    public = (state_dir / PUBLIC_SWITCH).is_file()
    observations = observations_csv(csv_data, state_dir / "history.csv", snapshots,
                                    recovery_sources=sources if public else None, invalid_days=invalid_days)
    formula = (ROOT / "reports/candidate/formula.md").read_bytes()
    v1 = dict(observations_csv="observations.csv", bundle="moodring-research.zip", snapshots=snapshots, **context)
    local_research = None
    if public:
        from scripts.public_evidence import FIRST_SESSION, forward_views
        from scripts.heat_scenarios import live_scenario, load_report
        from scripts.behavior_release import evidence, optional_observations
        from scripts.volatility_outlook import from_record, summary
        study = (state_dir / "score-study.json").read_bytes()
        if sha(study) != STUDY_SHA256:
            raise ValueError("Unverified price study")
        forward, excluded = forward_views(load(state_dir / "public-forward.json"))
        if set(forward) != set(MARKETS):
            raise ValueError("Incomplete public forward ledger")
        v1["public_validation"] = dict(price_study=json.loads(study), forward=forward,
                                       excluded_forward=excluded,
                                       start=FIRST_SESSION, comparison=load(ROOT / "reports/terminal.json"))
        heat = load_report()
        v1["public_validation"]["heat"] = heat
        v1["public_validation"]["news"] = news_evidence()
        v1["public_validation"]["stress"] = stress_evidence()
        v1["public_validation"]["signals"] = signal_evidence()
        v1["public_validation"]["behavior"] = evidence()
        v1["behavior_observations"] = optional_observations()
        risk = v1["public_validation"]["volatility"] = summary()
        for code, audit in risk.items():
            audit["current"] = from_record(code, original["markets"][code])
        for code, report in heat["markets"].items():
            report["current"] = live_scenario(report, original["markets"][code])
    elif (state_dir / LOCAL_RESEARCH_SWITCH).is_file():
        local_research = load(state_dir / LOCAL_RESEARCH_FILE)
    if isinstance(local_research, dict) and local_research.get("schema_version") == 1:
        local_research.pop("price_study", None)
        study_path = state_dir / "score-study.json"
        if study_path.is_file():
            try:
                study = study_path.read_bytes()
                if sha(study) == STUDY_SHA256:
                    local_research["price_study"] = json.loads(study)
                else:
                    LOGGER.warning("Omitting local study with a different digest")
            except OSError as exc:
                LOGGER.warning("Local score study unavailable (%s)", type(exc).__name__)
        v1["local_research_sha256"] = sha(canonical(local_research))
    else:
        local_research = None
    tw_trend = taiex_trend(original["markets"]["tw"], observations, state_dir / "taiex-history.json", sources=sources["tw"])
    trends = {"tw": tw_trend} if tw_trend else {}
    private_trends = {}
    for market in MARKET_CHARTS:
        record = original["markets"][market]
        if not record.get("source", {}).get("price_window"):
            continue
        try:
            if trend := market_trend(market, record, observations):
                trends[market] = trend
        except (PublicationError, ValueError, KeyError, TypeError) as exc:
            LOGGER.warning("%s chart unavailable (%s)", market, type(exc).__name__)
        archive = state_dir / "market-history" / f"{market}-prices.json"
        if not public and market in trends and archive.is_file():
            try:
                if extended := market_trend(market, record, observations, history=archive, sources=sources[market]):
                    private_trends[market] = extended
            except (PublicationError, ValueError, KeyError, TypeError, OSError) as exc:
                LOGGER.warning("%s long chart unavailable (%s)", market, type(exc).__name__)
    if trends:
        v1["trends"] = trends
    if private_trends:
        v1["local_trend_sha256"] = {market: sha(canonical(trend)) for market, trend in private_trends.items()}
    implementation_hash = sha((ROOT/"src/score_components.py").read_bytes())
    starting = {"dashboard": original["version"], "dashboard_projection": sha(canonical(latest)),
                "scores": sha(csv_data), "observations": sha(observations), "metadata": sha(canonical(v1)),
                "formula": sha(formula), "dictionary": sha(DEFINITIONS.encode()), "implementation": implementation_hash,
                "history_origin": history_origin}
    version = pointer["version"] + "-v1-" + sha(canonical(starting))[:10]
    dashboard = {**original, "version": version, "markets": latest}
    parts = {"dashboard.json": canonical(dashboard), "scores.csv": csv_data, "observations.csv": observations,
             "v1.json": canonical({**v1, "version": version}), "DATA-DICTIONARY.md": DEFINITIONS.encode(),
             "formula.md": formula}
    manifest = {"version": version, "score_release": pointer["version"],
                "score_implementation_sha256": implementation_hash,
                "history_origin": history_origin,
                "sha256": {name: sha(payload) for name, payload in parts.items()}}
    parts["manifest.json"] = canonical(manifest)
    public_data = output_dir / "data"
    public_releases = public_data / "releases"
    public_releases.mkdir(parents=True, exist_ok=True)
    release_dir = public_releases / version
    if not release_dir.exists():
        with TemporaryDirectory(dir=public_releases, prefix=".release-") as scratch:
            target = Path(scratch)/version
            target.mkdir()
            for name, payload in parts.items():
                (target/name).write_bytes(payload)
            with ZipFile(target/"moodring-research.zip", "w") as bundle:
                for name, payload in parts.items():
                    bundle.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
            verify_release(target, version)
            os.replace(target, release_dir)
    if verify_release(release_dir, version) != manifest:
        raise ValueError("immutable release collision")
    health = load(state_dir/"health.json", {})
    health = health.get("markets", health)
    messages = {"verified", "closed", "pending", "failed", "archived"}
    statuses = {}
    for m in MARKETS:
        row = health.get(m, {})
        attempt = row.get("last_attempt", row)
        status = attempt.get("status")
        if status not in messages:
            status = latest[m]["status"] if latest[m]["status"] in {"verified","closed"} else "archived"
        statuses[m] = {"status": status, "last_attempt_at": attempt.get("last_attempt_at") or attempt.get("finished_at")}
        if isinstance(row.get("recent"), dict):
            fields = ("expected_date", "sessions", "received", "missing_dates", "pending_dates", "late_dates")
            statuses[m]["recent"] = {key: row["recent"].get(key) for key in fields}
        if status == "failed":
            reason = attempt.get("source_failure", {}).get("reason", attempt.get("error", ""))
            if reason.startswith(("ReadTimeout:", "ConnectTimeout:", "Timeout:", "TimeoutExpired:")):
                statuses[m]["issue"] = "timeout"
            elif reason.startswith(("HTTPError:", "ConnectionError:", "DNSError:", "YFRateLimitError:")):
                statuses[m]["issue"] = "connection"
            else:
                statuses[m]["issue"] = "unverified"
    for name in STATIC:
        write_atomic(output_dir/name, (ROOT/"docs"/name).read_bytes())
    if local_research is not None:
        write_atomic(public_data / LOCAL_RESEARCH_FILE, canonical({"version": version, "research": local_research}))
    else:
        (public_data / LOCAL_RESEARCH_FILE).unlink(missing_ok=True)
    private_root = public_data / "local-history"
    if private_trends:
        private_root.mkdir(exist_ok=True)
    for market in MARKET_CHARTS:
        target = private_root / f"{market}.json"
        if market in private_trends:
            write_atomic(target, canonical({"version": version, "trend": private_trends[market]}))
        else:
            target.unlink(missing_ok=True)
    status = {"status": "failed" if any(r["status"]=="failed" for r in statuses.values()) else "published",
              "base_version": version, "published_version": version,
              "market_results": statuses}
    write_atomic(public_data/"update_status.json", canonical(status))
    write_atomic(public_data/"market-health.json", canonical({"version": version, "markets": statuses}))
    write_atomic(public_data/"current.json", canonical({**pointer, "version": version,
                 "dashboard": f"releases/{version}/dashboard.json", "scores": f"releases/{version}/scores.csv"}))
    return verify_site(output_dir)


def rollback_site(output_dir, version):
    output_dir = output_dir.resolve()
    if output_dir == ROOT or ROOT/"docs" in (output_dir, *output_dir.parents):
        raise ValueError("rollback requires a generated site directory")
    if not version or not version.replace("-", "").replace("_", "").isalnum():
        raise ValueError("invalid rollback version")
    data = output_dir/"data"
    previous = safe_pointer(data)
    directory = data/"releases"/version
    verify_release(directory, version)
    verify_local_charts(data, version, load(directory / "v1.json"))
    dashboard = load(directory/"dashboard.json")
    status = {"status":"published", "previous_version":previous["version"], "published_version":version,
              "market_results":{}}
    health = {"version":version, "markets":{m:{"status":"archived"} for m in MARKETS}}
    write_atomic(data/"update_status.json", canonical(status))
    write_atomic(data/"market-health.json", canonical(health))
    write_atomic(data/"current.json", canonical({"version":version, "schema_version":dashboard["schema_version"],
                 "published_at":dashboard["published_at"], "dashboard":f"releases/{version}/dashboard.json",
                 "scores":f"releases/{version}/scores.csv"}))
    return verify_site(output_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--state-dir", type=Path, required=True)
    build.add_argument("--output-dir", type=Path, required=True)
    build.add_argument("--history-csv", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("--output-dir", type=Path, required=True)
    rollback = sub.add_parser("rollback")
    rollback.add_argument("--output-dir", type=Path, required=True)
    rollback.add_argument("--version", required=True)
    args = parser.parse_args()
    if args.command == "build":
        result = build_site(args.state_dir, args.output_dir, args.history_csv)
    elif args.command == "rollback":
        result = rollback_site(args.output_dir, args.version)
    else:
        result = verify_site(args.output_dir)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
