"""Bounded, auditable news measurements. Missing and neutral are distinct."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from io import BytesIO
from math import isfinite
import re

from bs4 import BeautifulSoup
import numpy as np
import pandas as pd

SF = "https://www.frbsf.org/wp-content/uploads/news_sentiment_data.xlsx"
GPR = "https://www.matteoiacoviello.com/gpr_files/"
MONTHLY = GPR + "data_gpr_export.xls"
DAILY = GPR + "data_gpr_daily_recent.xls"
COUNTRY = {"us": ["USA"], "tw": ["TWN"], "jp": ["JPN"], "kr": ["KOR"],
           "eu": ["DEU", "FRA", "ITA", "ESP", "NLD"]}
LABELS = {
    "world-events": "Wikipedia Current events, English net stress per 100 items, 7 days",
    "us-news": "FRBSF US news sentiment, index",
    "world-geopolitics": "Global GPR, log1p of 7-day mean",
    **{m+"-geopolitics": "GPR "+"/".join(c)+", log1p of monthly mean" for m, c in COUNTRY.items()}
}
LIMITS = {"world-events": 4, "us-news": 21, "world-geopolitics": 17,
          **{m+"-geopolitics": 100 for m in COUNTRY}}

ADVERSE = re.compile(
    r"attack(?:s|ed|ing)?|bomb(?:s|ed|ing|ings)?|invasi(?:on|ons)|invade[sd]?|"
    r"war|wars|conflicts?|missiles?|airstrikes?|sanctions?|casualties|"
    r"kill(?:s|ed|ing)?|deaths?|dead|earthquakes?|flood(?:s|ing)?|outbreaks?|"
    r"crisis|recession|defaults?|bankrupt(?:cy)?|collapse[sd]?|shortages?|layoffs?|"
    r"plunge[sd]?|shutdowns?|contraction|disasters?"
)
RELIEF = re.compile(
    r"ceasefires?|truce|peace|reopen(?:s|ed|ing)?|disarmament|deescalation|"
    r"recovery|recovers?|recovered|rescues?|rescued|rebound(?:s|ed)?|"
    r"growth|expansion|surplus|reunification|reconciliation|breakthroughs?|"
    r"stabilize[sd]?|restored|reconstruction"
)
NEGATORS = {"no", "not", "without", "avoids", "avoided", "denies", "denied", "never"}


def vote(tokens):
    """At most one vote per event. Suppress locally negated terms."""
    adverse = relief = False
    for i, word in enumerate(tokens):
        if NEGATORS.intersection(tokens[max(0, i-2):i]):
            continue
        adverse |= ADVERSE.fullmatch(word) is not None
        relief |= RELIEF.fullmatch(word) is not None
    return int(adverse) - int(relief)


def wiki_url(day):
    return ("https://en.wikipedia.org/wiki/Portal:Current_events/"
            f"{calendar.month_name[day.month]}_{day.year}")


def events(raw, month):
    soup = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    prefix = f"{month.year}_{calendar.month_name[month.month]}_"
    out = {}
    for section in soup.select("div.current-events-main[id]"):
        name = section["id"]
        if not name.startswith(prefix):
            continue
        day = month.replace(day=int(name.removeprefix(prefix)))
        if day in out:
            raise ValueError("duplicate event day")
        items = set()
        for item in section.select(".current-events-content li"):
            if item.find("li") or not item.select_one("a.external"):
                continue
            for citation in item.select("sup, a.external"):
                citation.decompose()
            tokens = tuple(re.findall("[a-z]+|[0-9]+", item.get_text().lower()))
            if len(tokens) >= 4:
                items.add(tokens)
        if items:
            votes = [vote(tokens) for tokens in items]
            out[day] = (len(items), votes.count(1), votes.count(-1))
    if not out:
        raise ValueError("no linked daily events in expected month")
    return out


def weekly(days):
    """End on a day with coverage. A missing day never contributes neutral votes."""
    result = {}
    for day in days:
        window = [days[d] for i in range(7) if (d := day-timedelta(days=i)) in days]
        total = sum(n for n, _, _ in window)
        if len(window) >= 5 and total >= 20:
            result[day] = 100 * sum(a-r for _, a, r in window) / total
    return result


def checked(values, days):
    values = pd.to_numeric(values, errors="raise")
    series = pd.Series(values.to_numpy(dtype=float), index=pd.DatetimeIndex(days))
    if series.index.has_duplicates or series.index.hasnans or not np.isfinite(series.dropna()).all():
        raise ValueError("invalid news observations")
    return series.sort_index()


def sentiment(raw):
    df = pd.read_excel(BytesIO(raw), sheet_name="Data")
    return checked(df["News Sentiment"], pd.to_datetime(df.date)).dropna()


def daily_gpr(df):
    day = pd.to_datetime(df.DAY.astype(str), format="%Y%m%d", errors="coerce")
    good = day.notna()
    if (df.GPRD.notna() & ~good).any():
        raise ValueError("invalid GPR date")
    s = checked(df.GPRD[good], day[good])
    if (s < 0).any():
        raise ValueError("negative GPR")
    return np.log1p(s.asfreq("D").rolling(7, min_periods=7).mean()).dropna()


def regional_gpr(df, market):
    fields = ["GPRC_"+code for code in COUNTRY[market]]
    day = pd.to_datetime(df.month)
    if (day.isna() & df[fields].notna().any(axis=1)).any() or (df[fields] < 0).any().any():
        raise ValueError("invalid regional GPR")
    valid = day.notna()
    avg = df.loc[valid, fields].mean(axis=1, skipna=False)
    return np.log1p(checked(avg, day[valid] + pd.offsets.MonthEnd(0))).dropna()


def latest(key, asof, get):
    if key == "world-events":
        end = asof - timedelta(days=2)
        start = end - timedelta(days=8)
        days = events(get(wiki_url(end)), end)
        if start.month != end.month:
            days.update(events(get(wiki_url(start)), start))
        return weekly({d: v for d, v in days.items() if d <= end})
    if key == "us-news":
        s = sentiment(get(SF))
    elif key == "world-geopolitics":
        s = daily_gpr(pd.read_excel(BytesIO(get(DAILY))))
    else:
        s = regional_gpr(pd.read_excel(BytesIO(get(MONTHLY))), key.split("-")[0])
    return {day.date(): float(v) for day, v in s.items() if day.date() < asof and isfinite(v)}
