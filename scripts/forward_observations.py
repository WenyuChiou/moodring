"""Capture new five-market research observations. No writes to dashboard publication."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo


import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from src.market_sessions import CLOSURES, get_calendar
from src.asof_history import equal_weights, shrink_weights
from src.publication import (
    LEGACY_EU_YAHOO_CONTRACT,
    MARKET_CALENDARS,
    _FileLock,
    _price_window_inputs,
    build_price_window,
    calendar_session,
    _validate_receipt_time,
    window_start,
)
from src.score_components import components

BASE = "d5304088f9f03516ce3d55db4ae376e0fce2619a"
PROTOCOL = ROOT / "reports/evidence/forward_protocol.md"
DEFAULT_LEDGER = Path.home() / ".moodring" / "research" / "forward-v1.sqlite3"
UTC = timezone.utc
EXPECTED_CURRENCY = dict(us="USD", tw="TWD", jp="JPY", kr="KRW", eu="EUR")
# This immutable research protocol predates the live SX5E issuer feed.  Keep
# its Yahoo/XPAR proxy contract explicit so archived observations remain
# reproducible after operational publication moved to STOXX_EUROPE.
RESEARCH_MARKET_CALENDARS = {**MARKET_CALENDARS, "eu": LEGACY_EU_YAHOO_CONTRACT}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def iso(stamp):
    return stamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def session_at(market, when):
    cal, tz, _, _ = RESEARCH_MARKET_CALENDARS[market]
    today = when.astimezone(ZoneInfo(tz)).date()
    schedule = get_calendar(cal).schedule(
        start_date=today - timedelta(days=30), end_date=today
    )
    return schedule[schedule["market_close"] <= when].index[-1].date()


def target_day(market, day):
    cal = get_calendar(RESEARCH_MARKET_CALENDARS[market][0])
    dates = cal.valid_days(day, day + timedelta(days=65))
    if not len(dates) > 20 or dates[0].date() != day:
        raise ValueError("invalid start or missing +20 exchange session")
    return dates[20].date()


def decode(raw, market, received):
    cal, tz, symbol, prefix = RESEARCH_MARKET_CALENDARS[market]
    chart = json.loads(raw)["chart"]
    if chart.get("error") is not None or len(chart.get("result") or []) != 1:
        raise ValueError("chart response is unavailable or ambiguous")
    (item,) = chart["result"]
    meta = item["meta"]
    if (
        meta.get("symbol") != symbol
        or meta.get("dataGranularity") != "1d"
        or meta.get("currency") != EXPECTED_CURRENCY[market]
    ):
        raise ValueError("chart symbol, currency or frequency mismatch")
    # The EURO STOXX 50 is pan-European. The Paris calendar is the explicit
    # research proxy; timestamps use the actual exchange zone reported by Yahoo.
    zone_name = meta["exchangeTimezoneName"]
    allowed = {tz, "Europe/Berlin"} if market == "eu" else {tz}
    if zone_name not in allowed:
        raise ValueError("unexpected provider exchange time zone: " + str(zone_name))
    last = session_at(market, received)
    left = window_start(market, last)
    (adjusted,) = item["indicators"]["adjclose"]
    stamps, prices = item["timestamp"], adjusted["adjclose"]
    if len(stamps) != len(prices):
        raise ValueError("misaligned chart timestamps and adjusted closes")
    rows = []
    for ts, price in zip(stamps, prices, strict=True):
        if isinstance(ts, bool) or not isinstance(ts, int):
            raise ValueError("invalid epoch")
        day = datetime.fromtimestamp(ts, ZoneInfo(zone_name)).date()
        if day in CLOSURES.get(cal, ()) and price is None:
            continue
        if left <= day <= last:
            rows.append(dict(session_date=day.isoformat(), adjusted_close=price))
    source = dict(
        provider="Yahoo Finance",
        symbols=[symbol],
        calendar=cal,
        timezone=tz,
        as_of=last.isoformat(),
        fetched_at=iso(received),
        price_window=build_price_window(symbol, cal, tz, iso(received), rows),
    )
    inputs = _price_window_inputs(market, source)
    close, due = calendar_session(market, last.isoformat(), calendar_name=cal)
    _validate_receipt_time(market, received, close, due)
    return last, inputs, rows, prefix


def database(path, *, read_only=False):
    if read_only:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS receipts (
        id INTEGER PRIMARY KEY, market TEXT NOT NULL, url TEXT NOT NULL, started TEXT NOT NULL,
        received TEXT NOT NULL, http_status INTEGER, sha256 TEXT NOT NULL, payload BLOB NOT NULL,
        error TEXT, batch TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS series (id INTEGER PRIMARY KEY CHECK(id=1), protocol TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS predictions (
        protocol TEXT NOT NULL, market TEXT NOT NULL, session TEXT NOT NULL, target TEXT NOT NULL,
        receipt INTEGER UNIQUE NOT NULL REFERENCES receipts(id), model_scores TEXT NOT NULL,
        params_hash TEXT NOT NULL, PRIMARY KEY(protocol,market,session));
    """)
    return db


def calibration():
    raw = subprocess.check_output(
        ["git", "show", BASE + ":data/calibration_params.json"], cwd=ROOT
    )
    return json.loads(raw), sha(raw)


def bind_protocol(db, protocol, *, write=False):
    # Older ledgers predate the series marker. Their admitted rows retain the frozen hash.
    known = {row[0] for row in db.execute("SELECT DISTINCT protocol FROM predictions")}
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='series'"
    ).fetchone():
        known.update(row[0] for row in db.execute("SELECT protocol FROM series"))
    if known and known != {protocol}:
        raise ValueError("ledger belongs to another protocol; use a separate ledger")
    if not known and db.execute("SELECT 1 FROM receipts LIMIT 1").fetchone():
        raise ValueError("cannot attribute existing receipts to a protocol")
    if write:
        db.execute("INSERT OR IGNORE INTO series VALUES (1,?)", (protocol,))


def scores_for(inputs, prefix, params):
    families = dict(
        active=params, equal=equal_weights(params), half_shrink=shrink_weights(params)
    )
    return {k: components(inputs, prefix, p)["total"] for k, p in families.items()}


INVALID_INPUT = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    OverflowError,
    RuntimeError,
)


def prediction_entry(market, started, received, raw, params):
    if received < started:
        raise ValueError("clock regressed")
    day, inputs, _, prefix = decode(raw, market, received)
    if session_at(market, started) != day:
        raise ValueError(
            "request crossed the market close; reacquire in the completed session"
        )
    return (
        day.isoformat(),
        target_day(market, day).isoformat(),
        json.dumps(scores_for(inputs, prefix, params), sort_keys=True),
    )


def save(
    db,
    protocol,
    market,
    batch,
    url,
    started,
    received,
    status,
    raw,
    reason,
    params,
    params_hash,
):
    """Atomically save even a rejected receipt. First admissible score stays immutable."""
    entry = None
    if url != request_url(market, started):
        raise ValueError("source URL does not match the requested market and window")
    if status != 200 and reason is None:
        reason = f"HTTP {status}"
    if reason is None:
        try:
            entry = prediction_entry(market, started, received, raw, params)
        except INVALID_INPUT as exc:
            reason = f"{type(exc).__name__}: {exc}"
    with db:
        bind_protocol(db, protocol, write=True)
        cur = db.execute(
            "INSERT INTO receipts(market,url,started,received,http_status,sha256,payload,error,batch) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                market,
                url,
                iso(started),
                iso(received),
                status,
                sha(raw),
                raw,
                reason,
                batch,
            ),
        )
        if entry is not None:
            day, target, scores = entry
            db.execute(
                """INSERT INTO predictions VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(protocol,market,session) DO NOTHING""",
                (protocol, market, day, target, cur.lastrowid, scores, params_hash),
            )
    return reason


def request_url(market, started):
    _, tz, symbol, _ = RESEARCH_MARKET_CALENDARS[market]
    day = session_at(market, started)
    local_zone = ZoneInfo(tz)
    midnight = lambda day: int(datetime.combine(day, time.min, local_zone).timestamp())
    endpoint = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(
        symbol, safe=""
    )
    options = dict(
        period1=midnight(window_start(market, day)),
        period2=midnight(day + timedelta(days=1)),
        interval="1d",
        includeAdjustedClose="true",
    )
    return requests.Request("GET", endpoint, params=options).prepare().url


def acquire(db, protocol, market, batch, params, params_hash):
    started = datetime.now(UTC)
    url = request_url(market, started)
    status, raw, reason = None, b"", None
    try:
        r = requests.get(
            url,
            timeout=(5, 18),
            headers={"User-Agent": "MoodRing-Research/1.0"},
            allow_redirects=False,
        )
        status, raw = r.status_code, r.content
        if status != 200:
            reason = "HTTP " + str(status)
    except requests.RequestException as exc:
        reason = type(exc).__name__
    return save(
        db,
        protocol,
        market,
        batch,
        url,
        started,
        datetime.now(UTC),
        status,
        raw,
        reason,
        params,
        params_hash,
    )


def summarize(db, protocol):
    bind_protocol(db, protocol)
    stored_markets = {
        row[0]
        for row in db.execute(
            "SELECT market FROM receipts UNION SELECT market FROM predictions"
        )
    }
    if not stored_markets.issubset(MARKET_CALENDARS):
        raise ValueError("unknown ledger market: integrity mismatch")
    params, params_hash = calibration()
    result = dict(
        protocol_sha256=protocol,
        parameter_blob_sha256=params_hash,
        parameter_commit=BASE,
        horizons_sessions=[20],
        models=["active", "equal", "half_shrink"],
        markets={},
    )
    for market in MARKET_CALENDARS:
        records = db.execute(
            """SELECT p.session,p.target,r.received,r.sha256,p.model_scores,
                              r.payload,p.params_hash,r.url,r.started,r.http_status,r.error,r.market,p.receipt
                              FROM predictions p LEFT JOIN receipts r ON p.receipt=r.id
                              WHERE p.protocol=? AND p.market=? ORDER BY p.session""",
            (protocol, market),
        ).fetchall()
        bank, points, recorded = {}, [], {}
        for (
            day,
            target,
            received,
            digest,
            scores,
            body,
            pinned,
            url,
            started,
            http_status,
            error,
            receipt_market,
            receipt_id,
        ) in records:
            if (
                receipt_market != market
                or body is None
                or sha(body) != digest
                or pinned != params_hash
                or http_status != 200
                or error is not None
            ):
                raise ValueError("stored receipt/parameter integrity mismatch")
            observed, inputs, prices, prefix = decode(
                body, market, datetime.fromisoformat(received)
            )
            request_time, receipt_time = (
                datetime.fromisoformat(started),
                datetime.fromisoformat(received),
            )
            if (
                request_time > receipt_time
                or session_at(market, request_time) != observed
                or observed.isoformat() != day
                or target_day(market, observed).isoformat() != target
                or json.loads(scores) != scores_for(inputs, prefix, params[market])
            ):
                raise ValueError("stored prediction does not reproduce")
            recorded[day] = receipt_id
            bank[day] = {row["session_date"]: row["adjusted_close"] for row in prices}
            points.append(
                dict(
                    session=day,
                    target=target,
                    request_at=started,
                    received_at=received,
                    source=url,
                    raw_sha256=digest,
                    scores=json.loads(scores),
                )
            )
        for point in points:
            endpoint = bank.get(point["target"])
            if endpoint is not None:
                point["return_20_pct"] = 100 * (
                    endpoint[point["target"]] / endpoint[point["session"]] - 1
                )
        attempts = []
        first_eligible = {}
        for (
            receipt_id,
            url,
            started,
            received,
            status,
            digest,
            reason,
            body,
        ) in db.execute(
            "SELECT id,url,started,received,http_status,sha256,error,payload FROM receipts WHERE market=? ORDER BY id",
            (market,),
        ):
            if sha(body) != digest:
                raise ValueError("stored attempt payload digest mismatch")
            start_time = datetime.fromisoformat(started)
            if url != request_url(market, start_time):
                raise ValueError("stored source URL integrity mismatch")
            if status == 200:
                try:
                    session, _, _ = prediction_entry(
                        market,
                        start_time,
                        datetime.fromisoformat(received),
                        body,
                        params[market],
                    )
                except INVALID_INPUT as exc:
                    if reason != f"{type(exc).__name__}: {exc}":
                        raise ValueError(
                            "stored rejection cannot be reproduced"
                        ) from exc
                else:
                    if reason is not None:
                        raise ValueError("eligible source was marked as rejected")
                    first_eligible.setdefault(session, receipt_id)
            elif not reason:
                raise ValueError("missing failed request reason")
            attempts.append(
                dict(
                    url=url,
                    request_at=started,
                    received_at=received,
                    status=status,
                    raw_sha256=digest,
                    error=reason,
                )
            )
        if first_eligible != recorded:
            raise ValueError(
                "first eligible receipts and predictions disagree: integrity mismatch"
            )
        result["markets"][market] = dict(
            predictions=points,
            admitted=len(points),
            mature=sum("return_20_pct" in p for p in points),
            attempts=attempts,
        )
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["collect", "report"])
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    if args.action == "report" and not args.ledger.is_file():
        ap.error("ledger does not exist")
    protocol = sha(PROTOCOL.read_bytes().replace(b"\r\n", b"\n"))
    db = database(args.ledger, read_only=args.action == "report")
    try:
        failed = []
        if args.action == "collect":
            # Serialize acquisition, not only inserts, so a later HTTP response
            # cannot win a race against an earlier already-started collection.
            with _FileLock(args.ledger.with_suffix(".lock")):
                with db:
                    bind_protocol(db, protocol, write=True)
                params, pinned = calibration()
                batch = iso(datetime.now(UTC))
                for market in MARKET_CALENDARS:
                    reason = acquire(
                        db, protocol, market, batch, params[market], pinned
                    )
                    if reason:
                        failed.append(market)
                    print(
                        market, reason or "admitted or previously recorded", flush=True
                    )
        report = summarize(db, protocol)
        if args.output:
            from src.publication import _atomic_json

            _atomic_json(args.output, report)
        print(
            json.dumps(
                {m: [v["admitted"], v["mature"]] for m, v in report["markets"].items()}
            )
        )
        return 2 if failed else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
