"""Collect investor and news observations separately from live prices and scores."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from time import monotonic, sleep
from threading import Lock

import requests

from src import behavior, option_receipts, txo_receipts
from src import investor_sources as src
from src import news_sources as news
from src import local_media as local

MARKETS = ("us", "tw", "jp", "kr", "eu")
FIELDS = ("position", "options", "flow", "survey")
ETFS = dict(us="SPY", tw="EWT", jp="EWJ", kr="EWY", eu="EZU")
ADDITIONS = {
    **{m+"-press": ("CNYes month-end headline balance" if m == "tw" else
                     "All Country log EPU "+"/".join(local.PAPERS[m])) for m in MARKETS},
    **{m+"-tone": "Google News "+local.LANG[m][3]+" 7d negative minus positive share" for m in MARKETS},
    **{m+"-impact": t+" log ETF price-impact ratio 5/60" for m, t in ETFS.items()},
}
KEYS = (*[m+"-"+f for m in MARKETS for f in FIELDS], *news.LABELS, *ADDITIONS, *behavior.LABELS)
# Days from observation period end. A failed request never refreshes the timestamp.
AGE = {"us": (58, 6, 8, 13), "tw": (8, 8, 8, 48), "jp": (16, 8, 17, 48),
       "kr": (10, 8, 8, 48), "eu": (215, 6, 215, 48)}
SOURCE = {
    **behavior.LABELS,
    **ADDITIONS,
    **news.LABELS,
    "us-position": "FINRA customer margin debt USD million",
    "us-options": "Cboe VIX close",
    "us-flow": "iShares IVV shares outstanding change pct",
    "us-survey": "AAII weekly bull minus bear pp",
    "tw-position": "TWSE margin financing TWD",
    "tw-options": "TAIFEX TXO share of puts by volume pct",
    "tw-flow": "TWSE foreign and mainland net buying ex dealers TWD",
    "tw-survey": "NCU six-month stock investment timing index",
    "jp-position": "JPX Tokyo and Nagoya customer margin purchases JPY million",
    "jp-options": "OCC US EWJ customer put volume share pct",
    "jp-flow": "MOF nonresident net equity and fund purchases JPY 100 million",
    "jp-survey": "Cabinet Office confidence households of two or more unadjusted",
    "kr-position": "Kimpremium KOFIA KOSPI margin financing KRW trillion",
    "kr-options": "OCC US EWY customer put volume share pct",
    "kr-flow": "BOK KOSPI foreign net buying KRW 100 million",
    "kr-survey": "BOK household Composite Consumer Sentiment Index",
    "eu-position": "Eurostat EA21 households and NPISH listed equity EUR million",
    "eu-options": "STOXX V2TX close",
    "eu-flow": "Eurostat EA21 household and NPISH listed equity transactions EUR million",
    "eu-survey": "Eurostat EA21 consumer confidence SA",
}
EU = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
JPX = "https://www.jpx.co.jp/english/markets/statistics-equities/margin/"
BOK = "https://ecos.bok.or.kr/api/StatisticSearch/sample/json/en/1/10/"
TAIWAN = "https://rcted.ncu.edu.tw/"
US = {
    "position": "https://www.finra.org/sites/default/files/2021-03/margin-statistics.xlsx",
    "options": "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
    "flow": ("https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/get-fund-document?"
             "appType=PRODUCT_PAGE&appSubType=ISHARES&targetSite=us-ishares&locale=en_US&portfolioId=239726"
             "&component=fundDownload&userType=individual"),
    "survey": "https://www.aaii.com/sentimentsurvey",
}


NEWS_FEEDS = frozenset(local.feed_url(m) for m in MARKETS)
FEED_GAP = 5
FEED_BACKOFF_BUDGET = 120


class _Throttled(ValueError):
    def __init__(self, header, status=429):
        super().__init__(f"HTTP {status}")
        self.header = header

    def delay(self, now):
        if self.header is None:
            return 60
        value = self.header.strip()
        if re.fullmatch("[0-9]{1,6}", value):
            return max(FEED_GAP, int(value))
        if len(value) > 128:
            return None
        try:
            deadline = parsedate_to_datetime(value)
            return max(FEED_GAP, math.ceil((deadline-now).total_seconds()))
        except (ValueError, TypeError, OverflowError, IndexError):
            return None


class FeedDeferred(Exception):
    """No request was made during an active host-wide rate limit."""


def _transient(exc):
    return (isinstance(exc, requests.RequestException)
            or (type(exc) is ValueError and str(exc) in ("HTTP 502", "HTTP 503", "HTTP 504")))


class _FeedReader:
    """Pace all regional queries to one host. Keep the shared cooldown across workers."""
    def __init__(self, fetch, clock):
        self.fetch, self.clock = fetch, clock
        self.lock = Lock()
        self.ready = 0
        self.remaining = FEED_BACKOFF_BUDGET

    def __call__(self, url):
        with self.lock:
            if self.ready is None:
                raise FeedDeferred
            for attempt in range(2):
                gap = self.ready - monotonic()
                if gap > 0:
                    sleep(gap)
                delay = FEED_GAP
                try:
                    return self.fetch(url)
                except _Throttled as error:
                    delay = error.delay(self.clock())
                    if attempt or delay is None or delay > self.remaining:
                        self.ready = None
                        raise ValueError(str(error)) from error
                    self.remaining -= delay
                except (requests.RequestException, ValueError) as error:
                    if attempt or not _transient(error):
                        raise
                finally:
                    if self.ready is not None:
                        self.ready = monotonic() + delay


def download(url):
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MoodRing historical research; https://github.com/WenyuChiou/moodring)"}
    with requests.get(url, headers=headers, timeout=(6, 25), allow_redirects=False, stream=True) as response:
        if url in NEWS_FEEDS and response.status_code in (429, 503):
            wait = response.headers.get("Retry-After")
            if response.status_code == 429 or wait is not None:
                raise _Throttled(wait, response.status_code)
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        body = bytearray()
        for part in response.iter_content(65536):
            body.extend(part)
            if len(body) > 12_000_000:
                raise ValueError("response size limit")
    return bytes(body)


def series(key, asof, get):
    if key in behavior.LABELS:
        return behavior.latest(key, asof, get)
    if key in news.LABELS:
        return news.latest(key, asof, get)
    market, kind = key.split("-")
    if kind == "press":
        return local.newspapers(get(local.EPU), market, asof)
    if kind == "impact":
        ticker = ETFS[market]
        url = behavior.chart_url(ticker)
        return local.latest_impact(get(url), ticker, asof)
    if market == "us":
        if kind == "survey":
            try:
                return src.latest_aaii(get(US[kind]))
            except (requests.RequestException, ValueError):
                return src.aaii_table(get("https://quantral.com/blog/stock-market-sentiment"))
        raw = get(US[kind])
        return {"position": src.margin_us, "options": src.implied_us, "flow": src.creations_us}[kind](raw)
    if market == "eu":
        if kind == "options":
            return src.vstoxx(get("https://www.stoxx.com/document/Indices/Current/HistoricalData/h_v2tx.txt"))
        table = "bs" if kind == "position" else "tr"
        route = ("ei_bsco_m?geo=EA21&indic=BS-CSMCI&s_adj=SA&lang=en" if kind == "survey" else
                 f"nasq_10_f_{table}?geo=EA21&finpos=ASS&sector=S14_S15&na_item=F511&unit=MIO_EUR&lang=en")
        return src.eurostat(get(EU+route), kind)
    if market == "tw":
        if kind == "survey":
            index = TAIWAN + "cci.asp"
            report = src.ncu_release(get(index), asof)
            if report is None:
                # The site can switch years before midnight UTC. Only an
                # explicitly empty annual listing allows a December lookup.
                if asof.month != 1 and (asof.month, asof.day) != (12, 31):
                    raise ValueError("missing monthly NCU release")
                year = asof.year - 1 if asof.month == 1 else asof.year
                report = src.ncu_release(get(f"{index}?cci_year={year - 1911}"), asof)
                if report is None or report[1] != date(year, 12, 31):
                    raise ValueError("missing December NCU release")
            link, period = report
            data = src.ncu(get(TAIWAN + link))
            if max(data) != period:
                raise ValueError("NCU survey and report title disagree")
            return data
        from src.market_sessions import get_calendar
        days = get_calendar("XTAI").valid_days(asof-timedelta(days=15), asof)
        stamp = days[-1]
        if kind == "options":
            try:
                raw = get(behavior.PC)
            except (requests.RequestException, ValueError):
                pass
            else:
                data = src.taifex_api(raw)
                if max(data) > stamp.date():
                    raise ValueError("future TAIFEX report")
                if stamp.date() in data:
                    return data
            return {stamp.date(): behavior.option_backup(get, stamp.date())[0]}
        path = "marginTrading/MI_MARGN" if kind == "position" else "fund/BFI82U"
        try:
            raw = get(f"https://www.twse.com.tw/rwd/zh/{path}?date={stamp:%Y%m%d}&response=json")
        except (requests.RequestException, ValueError):
            pass
        else:
            # Never replace a contradictory official report with another feed.
            if json.loads(raw)["stat"] == "OK":
                return src.twse(raw, kind, stamp.date())
        dataset = "MarginPurchaseShortSale" if kind == "position" else "InstitutionalInvestors"
        route = (f"https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockTotal{dataset}"
                 f"&start_date={days[0]:%Y-%m-%d}&end_date={stamp:%Y-%m-%d}")
        data = src.finmind(get(route), kind)
        if not data or max(data) != stamp.date():
            raise ValueError("missing expected TWSE session")
        return data
    if kind == "options":
        symbol = {"jp":"EWJ", "kr":"EWY"}[market]
        from src.market_sessions import get_calendar
        # The OCC report includes earlier dates in the requested calendar month.
        start = (asof - timedelta(days=14)).replace(day=1)
        sessions = get_calendar("NYSE").valid_days(start, asof)
        for stamp in reversed(sessions[-2:]):
            day = stamp.date()
            url = (f"https://marketdata.theocc.com/volume-query?reportDate={day:%Y%m%d}&format=csv"
                   f"&volumeQueryType=O&symbolType=U&symbol={symbol}&reportType=M&accountType=C&productKind=ALL&porc=BOTH")
            raw = get(url)
            if raw.startswith(b"Report date cannot be") or not raw.strip():
                continue
            data = src.occ(raw, symbol, day.strftime("%Y-%m"))
            if not data.keys() <= set(sessions[sessions <= stamp].date):
                raise ValueError("unexpected OCC report date")
            if data:
                return data
        raise ValueError("no usable OCC customer volume")
    if market == "jp":
        if kind == "position":
            html = get(JPX+"04.html")
            links = re.findall(rb'/english/markets/statistics-equities/margin/[a-z0-9]+-att/(\d{8})_mtcurrent\.xlsx', html)
            if not links:
                raise ValueError("no JPX weekly balance sheet")
            day = max(links)
            path = re.search(rb'/english/markets/statistics-equities/margin/[a-z0-9]+-att/'+day+rb'_mtcurrent\.xlsx', html)
            data = src.jpx_customer(get("https://www.jpx.co.jp"+path.group().decode("ascii")))
            if max(data).strftime("%Y%m%d") != day.decode("ascii"):
                raise ValueError("wrong JPX week")
            return data
        if kind == "flow":
            return src.mof(get("https://www.mof.go.jp/policy/international_policy/reference/itn_transactions_in_securities/week.csv"))
        return src.japan_confidence(get("https://www.esri.cao.go.jp/en/stat/shouhi/shouhi1.xlsx"))
    if kind == "position":
        return src.korean_loans(get("https://kimpremium.com/api/v1/series"))
    if kind == "flow":
        url = f"802Y001/D/{asof-timedelta(days=12):%Y%m%d}/{asof:%Y%m%d}/0030000/"
    else:
        url = f"511Y002/M/{asof-timedelta(days=185):%Y%m}/{asof:%Y%m}/FME/"
    return src.bok(get(BOK+url), kind)


def read_one(key, asof, fetch=download, now=None, pending=None, confirm=None, anchors=None):
    receipts = []

    def get(url):
        raw = fetch(url)
        receipts.append({"url":url, "sha256":sha256(raw).hexdigest()})
        return raw

    if key in option_receipts.SYMBOLS and now is not None:
        return option_receipts.collect(key, asof, now, pending, confirm, get, receipts)
    if key == "tw-press":
        end = asof.replace(day=1)-timedelta(days=1)
        counts = local.taiwan(get(local.taiwan_url(end)), end)
        return dict(period=end.isoformat(), **counts, receipts=receipts)
    if key.endswith("-tone"):
        market = key.split("-")[0]
        counts = local.daily_titles(get(local.feed_url(market)), market, asof)
        return dict(period=(asof-timedelta(days=1)).isoformat(), **counts, receipts=receipts)
    if key in txo_receipts.KEYS and pending:
        day = behavior._days("XTAI", asof + timedelta(days=1), 1)[-1].date()
        if pending < day.isoformat():
            pair = txo_receipts.confirmed_pair(pending, day, get)
            confirm(dict(period=pending, value=pair[txo_receipts.KEYS.index(key)],
                         receipts=list(receipts)))
            receipts.clear()
    try:
        data = series(key, asof, get)
    except behavior.UnconfirmedBook as book:
        if key not in txo_receipts.KEYS or anchors is None:
            raise
        return dict(txo_receipts.provisional(key, book, get, anchors), receipts=receipts)
    if not data:
        raise ValueError("empty series")
    d = max(data)
    if not math.isfinite(data[d]):
        raise ValueError("invalid reading")
    # A monthly survey can already be published while its reference month
    # is still open. The first receipt remains the evidence of availability.
    monthly = key in {"tw-survey", "jp-survey", "kr-survey", "eu-survey"}
    if d > asof and not (monthly and d == src.month_end(asof.year, asof.month)):
        raise ValueError("future observation")
    return dict(period=d.isoformat(), value=float(data[d]), receipts=receipts)


def retain(ledger, key, row, now):
    """Keep the original and each distinct revision. Never change a first receipt."""
    bucket = ledger.setdefault(key, {})
    if bucket and row["period"] < max(bucket):
        return "regressed"
    existing = bucket.setdefault(row["period"], [])
    if existing and "provisional" in row and "provisional" not in existing[-1]:
        return "regressed"
    if existing and all(existing[-1].get(k) == row.get(k) for k in
                        ("value", "n", "negative", "positive", "other", "provisional")):
        return "unchanged"
    existing.append({**row, "received_at": now.isoformat(), "series":SOURCE[key]})
    return "revision" if len(existing) > 1 else "new"


def refresh(ledger, fetch=download, clock=lambda: datetime.now(timezone.utc)):
    # Reuse an identical response for related measurements in this run.
    shared = {}
    unavailable = set()
    # Both workers must compare with the same already-confirmed prior session.
    anchors = {k: {p: items[-1] for p, items in ledger.get(k, {}).items() if items}
               for k in txo_receipts.KEYS}
    feeds = _FeedReader(fetch, clock)
    lock = Lock()
    reusable = {news.MONTHLY, local.EPU, behavior.PC, behavior.OPTION_MARKET, behavior.PC_EXCEL,
                *(behavior.chart_url(ticker) for ticker in ETFS.values())}

    def retrieve(url):
        if url in NEWS_FEEDS:
            return feeds(url)
        if url not in reusable and not any(f"dataset={table}&data_id=TXO&" in url for table in
                                          ("TaiwanOptionDaily", "TaiwanOptionDealerTradingVolumeDaily")):
            return fetch(url)
        with lock:
            if url in unavailable:
                raise ValueError("HTTP 403")
            if url not in shared:
                try:
                    shared[url] = fetch(url)
                except ValueError as error:
                    if str(error) == "HTTP 403" and url in (behavior.PC, behavior.OPTION_MARKET, behavior.PC_EXCEL):
                        unavailable.add(url)
                    raise
            return shared[url]

    def attempt(key):
        # Confirm the previous session even when today's alternate later fails.
        corrections = []

        def confirm(item):
            corrections.append((item, clock()))

        for i in range(2):
            try:
                now = clock()
                # EWJ and EWY options trade in the US. Before the US close the
                # UTC date would waste the first of two queries on an open day.
                scheduled = key in behavior.LABELS or key in (
                    "tw-options", "tw-position", "tw-flow", "jp-options", "kr-options",
                )
                asof = behavior.collection_day(key, now) if scheduled else now.date()
                if key in option_receipts.SYMBOLS or (key in txo_receipts.KEYS and any(anchors.values())):
                    history = ledger.get(key, {})
                    last = max(history, default=None)
                    pending = last if last and "provisional" in history[last][-1] else None
                    row = read_one(key, asof, retrieve, now, pending, confirm, anchors)
                else:
                    row = read_one(key, asof, retrieve)
                return row, None, clock(), corrections
            except Exception as error:
                # Isolate failures across markets. Only whitelisted reasons go to CI logs.
                problem = type(error).__name__
                if type(error) is ValueError and re.fullmatch("HTTP [0-9]{3}", str(error)):
                    problem = str(error)
                if i == 0 and not key.endswith("-tone") and _transient(error):
                    sleep(4)
                    continue
                return None, problem, clock(), corrections

    if set(ledger) - set(KEYS):
        raise ValueError("invalid investor ledger")
    checks = {}
    with ThreadPoolExecutor(max_workers=4) as workers:
        # Queue other hosts first so their work cannot sit behind a shared RSS cooldown.
        order = sorted(KEYS, key=lambda key: key.endswith("-tone"))
        pending = {key: workers.submit(attempt, key) for key in order}
        for key in KEYS:
            row, error, now, corrections = pending[key].result()
            event = "failed"
            for item, received in corrections:
                change = retain(ledger, key, item, received)
                if change == "revision":
                    event = change
                elif change != "unchanged" or event != "revision":
                    raise ValueError("missing provisional receipt")
            if row is not None:
                event = retain(ledger, key, row, now)
            last = max(ledger.get(key, {}), default=None)
            m, family = key.split("-")
            if key in behavior.LABELS:
                limit = behavior.LIMITS[key]
            elif key in ADDITIONS:
                limit = {"press": 40 if m == "tw" else 100, "tone": 1, "impact": 6}[family]
            else:
                limit = news.LIMITS[key] if key in news.LABELS else AGE[m][FIELDS.index(family)]
            age = max(0, (now.date() - date.fromisoformat(last)).days) if last else None
            status = "failed" if error or event == "regressed" else ("stale" if age > limit else "current")
            fallback = None
            if row and row["receipts"]:
                url = row["receipts"][-1]["url"]
                if "api.finmindtrade.com" in url and key not in ("tw-inverse", "tw-repay"):
                    fallback = "FinMind"
                if "www.twse.com.tw" in url and key in ("tw-inverse", "tw-repay"):
                    fallback = "TWSE"
                if "quantral.com" in url:
                    fallback = "Quantral"
                if "www.taifex.com.tw" in url:
                    fallback = "TAIFEX HTML"
                if "provisional" in row:
                    fallback = txo_receipts.SOURCE if key in txo_receipts.KEYS else option_receipts.SOURCE
            checks[key] = dict(status=status, period=last, age_days=age, limit=limit, fallback=fallback,
                               checked_at=now.isoformat(), event=event, error=error, series=SOURCE[key])
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger", type=Path)
    parser.add_argument("health", type=Path)
    args = parser.parse_args()
    ledger = json.loads(args.ledger.read_bytes()) if args.ledger.exists() else {}
    checks = refresh(ledger)
    for path, data in ((args.ledger,ledger), (args.health,checks)):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True, allow_nan=False, indent=2)+"\n", encoding="utf8")
        tmp.replace(path)
    lines = ["|Series|Period end|Status|Change|Source and unit|", "|---|---|---|---|---|"]
    for k, row in checks.items():
        change = (row["error"] or row["event"]) + (f' ({row["fallback"]})' if row["fallback"] else "")
        lines.append(f'|{k}|{row["period"] or "—"}|{row["status"]}|{change}|{SOURCE[k]}|')
    print("\n".join(lines))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as f:
            f.write("\n".join(lines)+"\n")
    # Persist successful observations before the separate workflow health check.


if __name__ == "__main__":
    main()
