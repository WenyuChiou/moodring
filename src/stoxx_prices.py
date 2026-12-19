"""Read the issuer's public EURO STOXX 50 EUR price history and verify it against EOD."""

import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import io
import json
import math
from pathlib import Path
import re

from bs4 import BeautifulSoup
import requests


CHART_URL = "https://stoxx.com/index/sx5e/"
EOD_URL = "https://www.stoxx.com/document/Indices/Current/HistoricalData/h_3msx5e.txt"
SYMBOL = "SX5E"
ISIN = "EU0009658145"
_MILLISECONDS_PER_DAY = 86_400_000


def parse_chart(raw):
    page = BeautifulSoup(raw, "html.parser")
    for selector, expected in (("#overview-symbol", SYMBOL), ("#overview-isin", ISIN),
                               ("#dropdownMenuButton", "EUR (Price Return)")):
        elements = page.select(selector)
        if len(elements) != 1 or elements[0].get_text(strip=True) != expected:
            raise ValueError(f"STOXX chart index identity failed at {selector}")
    scripts = [element.get_text().strip() for element in page.find_all("script")]
    copies = []
    for index, script in enumerate(scripts):
        marker = re.search(r"\bwindow\.chart_data\s*=\s*", script)
        if marker is None:
            continue
        if not copies and (index == 0 or not re.fullmatch(
            rf"window\.index_isin\s*=\s*['\"]{ISIN}['\"]\s*;", scripts[index - 1]
        )):
            raise ValueError("STOXX chart data is not bound to the SX5E ISIN")
        points, _ = json.JSONDecoder().raw_decode(script[marker.end():])
        copies.append(points)
    if len(copies) != 2 or copies[0] != copies[1] or not isinstance(copies[0], list) or not copies[0]:
        raise ValueError("STOXX chart series copies are empty or inconsistent")
    rows = {}
    previous = -1
    for row in copies[0]:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("Invalid STOXX chart row")
        stamp, close = row
        if (type(stamp) is not int or stamp <= previous or stamp % _MILLISECONDS_PER_DAY
                or type(close) not in (int, float) or not math.isfinite(close) or close <= 0):
            raise ValueError("Invalid or duplicate daily STOXX chart observation")
        session = date(1970, 1, 1) + timedelta(days=stamp // _MILLISECONDS_PER_DAY)
        rows[session] = float(close)
        previous = stamp
    return rows


def parse_eod(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";")
    if (reader.fieldnames or [])[:3] != ["Date", "Symbol", "Indexvalue"]:
        raise ValueError("Invalid STOXX end-of-day report headers")
    closes = {}
    for row in reader:
        session = datetime.strptime(row["Date"], "%d.%m.%Y").date()
        close = Decimal(row["Indexvalue"])
        if row["Symbol"] != SYMBOL or session in closes or not close.is_finite() or close <= 0:
            raise ValueError("Invalid or duplicate SX5E end-of-day observation")
        closes[session] = close
    return closes


def saved_history(base_source, seed):
    if base_source is not None:
        window = base_source["price_window"]
        if base_source["provider"] != "STOXX" or window["ticker"] != SYMBOL or window["auto_adjust"] is not False:
            raise ValueError("Previous STOXX history is not the verified EUR price series")
        records = window["rows"]
        receipt = base_source["provider_receipts"][0]
    else:
        package = json.loads(Path(seed).read_bytes())
        records = package["rows"]
        encoded = json.dumps(records, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if package["rows_sha256"] != hashlib.sha256(encoded).hexdigest():
            raise ValueError("STOXX history seed checksum mismatch")
        receipt = package["chart_receipt"]
    if receipt.get("url") != CHART_URL or not re.fullmatch(r"[0-9a-f]{64}", receipt.get("sha256", "")):
        raise ValueError("STOXX history lacks issuer-chart provenance")
    days = [date.fromisoformat(row["session_date"]) for row in records]
    prices = [row["adjusted_close"] for row in records]
    if (not days or days != sorted(set(days))
            or any(type(price) not in (int, float) or not math.isfinite(price) or price <= 0 for price in prices)):
        raise ValueError("Invalid or duplicate closes in official STOXX history")
    return dict(zip(days, prices, strict=True)), receipt


def fetch_daily(timeout, *, base_source=None, seed=None):
    """Extend a verified chart series with same-issuer end-of-day closes."""
    def request(url):
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        if response.url != url:
            raise ValueError("STOXX source redirected away from the approved URL")
        content = response.content
        receipt = {"url": url, "received_at": datetime.now(timezone.utc).isoformat(),
                   "sha256": hashlib.sha256(content).hexdigest()}
        return content, receipt

    if base_source is not None or seed is not None:
        history, chart_receipt = saved_history(base_source, seed)
    else:
        chart_body, chart_receipt = request(CHART_URL)
        history = parse_chart(chart_body)
    eod_body, eod_receipt = request(EOD_URL)
    eod = parse_eod(eod_body)
    if len(eod) < 40:
        raise ValueError("STOXX end-of-day report is truncated")
    last_confirmed = max(eod)
    overlap = history.keys() & eod.keys()
    if not overlap:
        raise ValueError("STOXX history and the end-of-day report do not overlap")
    for session in sorted(overlap):
        previous = Decimal(str(history[session])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if previous != eod[session]:
            raise ValueError(f"STOXX history and end-of-day close disagree on {session}")
    prices = {**{day: float(close) for day, close in eod.items()},
              **{day: price for day, price in history.items() if day <= last_confirmed}}
    return prices, [chart_receipt, eod_receipt]
