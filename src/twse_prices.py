"""Read official TAIEX closes. A backup requires two matching TWSE reports."""
import hashlib
import json
import math
import re
from datetime import date
from urllib.parse import urlparse

import requests

URL = "https://www.twse.com.tw/indicesReport/MI_5MINS_HIST"
CHART = "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST"
SUMMARY = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
FIELDS = ["日期", "開盤指數", "最高指數", "最低指數", "收盤指數"]
SUMMARY_FIELDS = ["日期", "成交股數", "成交金額", "成交筆數", "發行量加權股價指數", "漲跌點數"]


class CoverageError(ValueError):
    """The reports disagree, or a required session is missing."""


def parse_month(payload: bytes, month: date, *, summary=False):
    body = json.loads(payload)
    suffix = "市場成交資訊" if summary else " 發行量加權股價指數歷史資料"
    fields = SUMMARY_FIELDS if summary else FIELDS
    expected = {f"{month.year - 1911}年{number}月{suffix}"
                for number in (str(month.month), f"{month.month:02d}")}
    if (not isinstance(body, dict) or body.get("stat") != "OK" or body.get("title") not in expected
            or body.get("fields") != fields or body.get("date") != month.strftime("%Y%m01")
            or not isinstance(body.get("data"), list) or not body["data"]):
        raise ValueError("unexpected TWSE TAIEX index response or month")
    prices = {}
    for row in body["data"]:
        if (not isinstance(row, list) or len(row) != len(fields) or not isinstance(row[0], str)
                or not re.fullmatch(r"[0-9]{2,3}/[0-9]{2}/[0-9]{2}", row[0])):
            raise ValueError("malformed TWSE TAIEX index row")
        roc_year, m, d = (int(value) for value in row[0].split("/"))
        session = date(roc_year + 1911, m, d)
        if (session.year, session.month) != (month.year, month.month) or session in prices:
            raise ValueError("unexpected or duplicate TWSE TAIEX session")
        raw = str(row[4])
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", raw):
            raise ValueError("malformed TWSE TAIEX close")
        value = float(raw.replace(",", ""))
        if not math.isfinite(value) or value <= 0:
            raise ValueError("invalid TWSE TAIEX close")
        prices[session] = value
    return prices


def _get(url, month, timeout):
    day = month.strftime("%Y%m01")
    params = {"response": "json", "date": day} if url == URL else {"date": day, "response": "json"}
    response = requests.get(url, params=params, timeout=timeout, allow_redirects=False)
    route = urlparse(response.url)
    source = urlparse(url)
    if (route.scheme, route.netloc, route.path) != (source.scheme, source.netloc, source.path):
        raise ValueError("TWSE TAIEX response came from an unexpected URL")
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("unexpected TWSE TAIEX HTTP status")
    raw = response.content
    return parse_month(raw, month, summary=url == SUMMARY), raw


def fetch_month(month: date, timeout: float):
    return _get(URL, month, timeout)


def _transient(error):
    if isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
        return False
    if isinstance(error, requests.HTTPError) and error.response is not None:
        code = error.response.status_code
        return code == 429 or 500 <= code < 600
    return isinstance(error, (requests.Timeout, requests.ConnectionError))


def _receipt(raw, stamp):
    return {"received_at": stamp(), "sha256": hashlib.sha256(raw).hexdigest()}


def _check_sessions(rows, expected):
    if sorted(rows) != expected:
        missing = ", ".join(day.isoformat() for day in expected if day not in rows)
        raise CoverageError("tw: TWSE calendar and price coverage differ" + (f": {missing}" if missing else ""))


def fetch_window(start, expected, timeout, stamp, *, confirm_backup):
    """Never splice providers, infer a close, or use a backup to conceal bad data."""
    months = sorted({d.replace(day=1) for d in expected})
    rows, receipts = {}, []
    for month in months:
        try:
            prices, body = fetch_month(month, timeout)
        except requests.RequestException as error:
            if not confirm_backup or not _transient(error):
                raise
            reason = "transport"
            break
        receipts.append({"month": month.isoformat(), **_receipt(body, stamp)})
        rows.update({day: price for day, price in prices.items() if start <= day <= expected[-1]})
        if confirm_backup and month == months[-1] and sorted(rows) == expected[:-1]:
            reason = "latest_missing"
            break
        _check_sessions(rows, [day for day in expected if day.replace(day=1) <= month])
    else:
        return rows, receipts, URL

    # Request the entire window again. Require both reports and every known primary close to agree.
    confirmed, receipts = {}, []
    for month in months:
        summary, body = _get(SUMMARY, month, timeout)
        confirmation = {"url": SUMMARY, **_receipt(body, stamp)}
        chart, body = _get(CHART, month, timeout)
        receipts.append({"month": month.isoformat(), **_receipt(body, stamp), "reason": reason,
                         "confirmation": confirmation})
        if chart != summary:
            raise CoverageError("tw: TWSE index and turnover reports disagree")
        confirmed.update({day: price for day, price in chart.items() if start <= day <= expected[-1]})
    _check_sessions(confirmed, expected)
    if any(confirmed[day] != price for day, price in rows.items()):
        raise CoverageError("tw: TWSE primary and backup closes disagree")
    return confirmed, receipts, CHART
