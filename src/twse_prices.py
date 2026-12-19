"""Validate the TWSE's TAIEX close rows without mixing reporting sources."""
import json
from datetime import date
from urllib.parse import urlparse

import requests

URL = "https://www.twse.com.tw/indicesReport/MI_5MINS_HIST"
FIELDS = ["日期", "開盤指數", "最高指數", "最低指數", "收盤指數"]


def parse_month(payload: bytes, month: date):
    body = json.loads(payload)
    expected = {f"{month.year - 1911}年{number}月 發行量加權股價指數歷史資料"
                for number in (str(month.month), f"{month.month:02d}")}
    rows = body.get("data")
    if (body.get("stat") != "OK" or body.get("title") not in expected or body.get("fields") != FIELDS
            or body.get("date") != month.strftime("%Y%m01") or not isinstance(rows, list) or not rows):
        raise ValueError("unexpected TWSE TAIEX index response or month")
    prices = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != len(FIELDS):
            raise ValueError("malformed TWSE TAIEX index row")
        roc_year, m, d = (int(value) for value in row[0].split("/"))
        session = date(roc_year + 1911, m, d)
        if (session.year, session.month) != (month.year, month.month) or session in prices:
            raise ValueError("unexpected or duplicate TWSE TAIEX session")
        prices[session] = float(str(row[4]).replace(",", ""))
    return prices


def fetch_month(month: date, timeout: float):
    response = requests.get(URL, params={"response": "json", "date": month.strftime("%Y%m01")}, timeout=timeout)
    response.raise_for_status()
    route = urlparse(response.url)
    source = urlparse(URL)
    if (route.scheme, route.netloc, route.path) != (source.scheme, source.netloc, source.path):
        raise ValueError("TWSE TAIEX response came from an unexpected URL")
    raw = response.content
    return parse_month(raw, month), raw
