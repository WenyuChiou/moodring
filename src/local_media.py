"""Market-language news features. Preserve numeric evidence, never article text."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
import json
import re
from urllib.parse import urlencode
import unicodedata
from xml.etree import ElementTree

import numpy as np
import pandas as pd

EPU = "https://www.policyuncertainty.com/media/All_Country_Data.xlsx"
PAPERS = {"us": ["US"], "jp": ["Japan"], "kr": ["Korea"],
          "eu": ["France", "Germany", "Italy", "Spain"]}
LANG = {
    "tw": ("台股", "zh-TW", "TW", "zh-Hant"),
    "jp": ("日経平均", "ja", "JP", "ja"),
    "kr": ("코스피", "ko", "KR", "ko"),
    "us": ("S&P 500 stocks", "en-US", "US", "en"),
    "eu": ("Euro Stoxx", "de", "DE", "de"),
}
# Negative and positive headline markers. Matched on presence, never number of repeats.
TERMS = {
    "tw": ("下跌|重挫|收黑|走弱|跌破|暴跌|大跌|賣超|下修|衰退|崩盤|虧損|下滑|減少|利空|新低|跳水|恐慌|跌停|疲弱|遭砍",
           "上漲|大漲|收紅|走強|突破|飆升|買超|上修|成長|獲利|增加|利多|新高|反彈|漲停|回升|看好|轉盈|勁揚|強勁"),
    "jp": ("下落|反落|続落|急落|暴落|安値|下げ|円安く|売り越|減益|減少|悪化|懸念|低迷|不安|失速",
           "上昇|反発|続伸|急伸|急騰|高値|上げ|円高く|買い越|増益|増加|改善|回復|好感|堅調"),
    "kr": ("하락|급락|폭락|약세|내려|밀려|매도|불안|공포|우려|하향|저점|붕괴|추락|하락세",
           "상승|급등|폭등|강세|올라|매수|반등|회복|호재|상향|신고가|돌파|경신"),
    "us": (r"\b(fall\w*|fell|drop\w*|slid\w*|slip\w*|tumble\w*|plung\w*|sell.off|fear\w*|crash\w*|loss\w*|sink\w*|bearish|declin\w*|down|lower)\b",
           r"\b(rise[sn]?|rising|rose|gain\w*|climb\w*|rall\w*|surge\w*|jump\w*|rebound\w*|recover\w*|bullish|highs?|up|higher)\b"),
    "eu": (r"\b(fällt|fallend\w*|verlier\w*|verlust\w*|sinkt|schwach\w*|tief\w*|minus|sorg\w*|angst|einbruch|rückgang|nachgiebig|abwärts)\b",
           r"\b(steigt|steig\w*|gewinn\w*|stark\w*|plus|erhol\w*|hoch\w*|zulegen|legt zu|freundlich\w*|aufwärts|rekord\w*)\b"),
}


def tone(market, titles, minimum=10):
    seen, counts = set(), [0, 0, 0]
    for raw in titles:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("missing headline")
        title = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", raw).casefold()).strip()
        if title in seen:
            continue
        seen.add(title)
        if market == "us":
            title = re.sub(r"\b(risks?|fears?) (rise[sn]?|rising|rose)\b", "fear", title)
        bad, good = (bool(re.search(pattern, title)) for pattern in TERMS[market])
        counts[0 if bad and not good else 1 if good and not bad else 2] += 1
    bad, good, other = counts
    if len(seen) < minimum or not bad+good:
        raise ValueError("insufficient distinct or directional headlines")
    return dict(value=(bad-good)/len(seen), n=len(seen), negative=bad, positive=good, other=other)


def taiwan_url(end):
    """Query only the last page-sized sample of a completed Taipei calendar month."""
    local = timezone(timedelta(hours=8))
    start = datetime(end.year, end.month, 1, tzinfo=local)
    stop = datetime.combine(end+timedelta(days=1), datetime.min.time(), tzinfo=local)
    if stop.day != 1:
        raise ValueError("month end required")
    return ("https://api.cnyes.com/media/api/v1/newslist/category/tw_stock?"
            f"startAt={int(start.timestamp())}&endAt={int(stop.timestamp())-1}&limit=100&page=1")


def taiwan(raw, end):
    records = json.loads(raw)["items"]["data"][:30]
    seen, sample = set(), []
    for r in records:
        day = datetime.fromtimestamp(int(r["publishAt"]), timezone(timedelta(hours=8))).date()
        if not end.replace(day=1) <= day <= end:
            raise ValueError("wrong news month")
        if r["newsId"] not in seen:
            seen.add(r["newsId"])
            sample.append(r["title"])
    return tone("tw", sample, minimum=20)


def newspapers(raw, market, asof):
    """Only completed months and all component countries, no implicit carry between rows."""
    table = pd.read_excel(BytesIO(raw), sheet_name="EPU")
    cols = PAPERS[market]
    data = table.loc[table.Month.notna(), ["Year", "Month", *cols]].copy()
    dates = pd.to_datetime(dict(year=data.Year, month=data.Month, day=1)) + pd.offsets.MonthEnd()
    if dates.isna().any() or dates.duplicated().any() or not dates.is_monotonic_increasing:
        raise ValueError("invalid EPU periods")
    data.index = dates.dt.date
    values = data.loc[(data.index < asof) & (data.index >= date(2016, 1, 1)), cols].dropna()
    values = values.astype(float)
    if values.empty or (values <= 0).any().any() or not np.isfinite(values).all().all():
        raise ValueError("invalid EPU level")
    return np.log(values).mean(axis=1).to_dict()


def feed_url(market):
    query, language, region, culture = LANG[market]
    args = dict(q=query+" when:8d", hl=language, gl=region, ceid=region+":"+culture)
    return "https://news.google.com/rss/search?"+urlencode(args)


def daily_titles(raw, market, asof):
    """Seven complete UTC dates. A sparse or unavailable feed cannot vote neutral."""
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unexpected XML declarations")
    titles, times = [], []
    for item in ElementTree.fromstring(raw).findall("channel/item"):
        stamp = parsedate_to_datetime(item.findtext("pubDate"))
        if stamp.tzinfo is None:
            raise ValueError("undated headline")
        day = stamp.astimezone(timezone.utc).date()
        if not asof-timedelta(days=7) <= day < asof:
            continue
        title = item.findtext("title", "").rsplit(" - ", 1)[0].strip()
        if not title:
            raise ValueError("missing headline")
        script = {"tw": r"[\u4e00-\u9fff]", "jp": r"[\u3040-\u30ff\u4e00-\u9fff]",
                  "kr": r"[가-힣]"}.get(market, "[a-zA-Z]")
        if re.search(script, title):
            times.append(day)
            titles.append(title)
    if not times or (asof-max(times)).days > 3:
        raise ValueError("old headline feed")
    return tone(market, titles)


def price_impact(frame):
    """ETF dollar turnover measures the US vehicle, not the local order book."""
    x = frame[["adj", "close", "volume"]]
    if (not x.index.is_unique or not x.index.is_monotonic_increasing
            or not np.isfinite(x).all().all() or (x <= 0).any().any()):
        raise ValueError("invalid quotes")
    raw = x.adj.pct_change(fill_method=None).abs() / (x.close * x.volume)
    ratio = raw.rolling(5).mean() / raw.rolling(60).mean()
    return np.log(ratio.where(np.isfinite(ratio) & ratio.gt(0)))


def latest_impact(raw, ticker, asof):
    from src.market_sessions import get_calendar

    chart = json.loads(raw)["chart"]["result"][0]
    if chart["meta"]["symbol"] != ticker or chart["meta"]["currency"] != "USD":
        raise ValueError("wrong ETF series")
    days = pd.to_datetime(chart["timestamp"], unit="s", utc=True).tz_convert("America/New_York")
    x = pd.DataFrame(chart["indicators"]["quote"][0], index=days.date)
    x["adj"] = chart["indicators"]["adjclose"][0]["adjclose"]
    complete = x.loc[x.index < asof].tail(61)
    if len(complete) != 61 or (complete.index[-1]-complete.index[0]).days > 100:
        raise ValueError("incomplete ETF history")
    sessions = get_calendar("NYSE", history_recovery=True).valid_days(complete.index[0], asof-timedelta(days=1))
    if not np.array_equal(complete.index, sessions.date):
        raise ValueError("missing ETF session or unexpected date")
    value = price_impact(complete).iloc[-1]
    if not np.isfinite(value):
        raise ValueError("undefined impact")
    return {complete.index[-1]: float(value)}
