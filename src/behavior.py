"""Behavioral inputs shared by historical research and the daily collector."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from io import StringIO
import json
import re

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup

from src.investor_sources import number
from src.market_sessions import get_calendar


def _count(value):
    n = number(value)
    if n < 0 or not n.is_integer():
        raise ValueError("invalid contract count or turnover")
    return int(n)


def _session(day):
    return datetime.strptime(str(day), "%Y%m%d").date()


def _pair(out, day, value):
    if day in out or not np.isfinite(value).all():
        raise ValueError("duplicate or invalid observation")
    out[day] = value


def _put_counts(row):
    pv, cv, poi, coi = map(_count, (row[0], row[1], row[3], row[4]))
    for p, c, ratio in ((pv, cv, row[2]), (poi, coi, row[5])):
        if not c or abs(100 * p / c - number(ratio)) > .011:
            raise ValueError("inconsistent TXO put/call ratio")
    return pv, cv, poi, coi


def _book_shares(pv, cv, poi, coi):
    volume = 100 * pv / (pv + cv)
    return volume, volume - 100 * poi / (poi + coi)


def _put_shares(row):
    return _book_shares(*_put_counts(row))


def put_gap(raw, *, html=False):
    """Return put share of contracts traded and its gap to put share outstanding."""
    out = {}
    if html:
        page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
        for tr in page.select("tr"):
            cells = [td.get_text(strip=True) for td in tr.find_all("td", recursive=False)]
            if len(cells) == 7 and re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", cells[0]):
                day = datetime.strptime(cells[0], "%Y/%m/%d").date()
                _pair(out, day, _put_shares(cells[1:]))
    else:
        fields = ("PutVolume", "CallVolume", "PutCallVolumeRatio%", "PutOI",
                  "CallOI", "PutCallOIRatio%")
        for row in json.loads(raw):
            _pair(out, _session(row["Date"]), _put_shares([row[k] for k in fields]))
    if not out:
        raise ValueError("no TXO observations")
    return out


def _scheduled_expiry(code):
    # Weekly Wednesday / Friday and monthly third Wednesday. The contract
    # remains in the daily file through the first open day on/after this date.
    if not re.fullmatch(r"\d{4}(?:0[1-9]|1[012])(?:[WF][1-5])?", code):
        raise ValueError("invalid expiration")
    first = date(int(code[:4]), int(code[4:6]), 1)
    week = int(code[-1]) if len(code) > 6 else 3
    weekday = 4 if "F" in code else 2
    nominal = first + timedelta(days=(weekday-first.weekday()) % 7 + 7*(week-1))
    if nominal.month != first.month:
        raise ValueError("invalid expiry week")
    return nominal


def _residual(books, contracts, day):
    if set(books) != {"自營商", "投信", "外資"}:
        raise ValueError("incomplete institutional categories")
    # Institutional open interest is measured after settlement. Exclude the
    # just-expired contract even when the daily trading file still counts it.
    live = {k: v for k, v in contracts.items() if _scheduled_expiry(k) > day}
    # TAIFEX notice 1884 added the third serial month on July 2, 2018.
    # Count listed contracts before removing the settled one's open interest.
    expected = 6 if day >= date(2018, 7, 2) else 5
    if sum(len(k) == 6 for k in contracts) != expected:
        raise ValueError("incomplete MTX expirations")
    total = sum(live.values())
    longs, shorts = map(sum, zip(*books.values(), strict=True))
    if total <= 0 or max(longs, shorts) > total:
        raise ValueError("inconsistent MTX open interest")
    return 100 * (shorts - longs) / total


def mini_positions(positions, futures, *, official):
    """Non-institutional residual, never the identity of an account holder."""
    groups, amounts = {}, {}
    for row in positions:
        if official:
            if row["ContractCode"] != "小型臺指期貨":
                continue
            day = _session(row["Date"])
            key = row["Item"].replace("外資及陸資", "外資")
            long, short = _count(row["OpenInterest(Long)"]), _count(row["OpenInterest(Short)"])
            if long - short != number(row["OpenInterest(Net)"]):
                raise ValueError("inconsistent institutional balance")
        else:
            if row["futures_id"] != "MTX":
                raise ValueError("wrong institutional contract")
            day = date.fromisoformat(row["date"])
            key = row["institutional_investors"]
            long, short = (_count(row[side + "_open_interest_balance_volume"])
                           for side in ("long", "short"))
        _pair(groups.setdefault(day, {}), key, (long, short))
    for row in futures:
        if official:
            if row["Contract"] != "MTX" or row["TradingSession"] != "一般":
                continue
            day = _session(row["Date"])
            code, value = row["ContractMonth(Week)"], row["OpenInterest"]
        else:
            if row["futures_id"] != "MTX":
                raise ValueError("wrong futures contract")
            if row["trading_session"] != "position":
                continue
            day = date.fromisoformat(row["date"])
            code, value = row["contract_date"], row["open_interest"]
        if "/" not in code:
            _pair(amounts.setdefault(day, {}), code, _count(value))
    if not groups or set(groups) - set(amounts):
        raise ValueError("missing MTX dates")
    return {d: _residual(v, amounts[d], d) for d, v in groups.items()}


def finmind_rows(raw):
    doc = json.loads(raw)
    if doc.get("status") != 200 or not isinstance(doc.get("data"), list) or not doc["data"]:
        raise ValueError("no FinMind observations")
    return doc["data"]


def trading_value(raw, symbol):
    out = {}
    for row in finmind_rows(raw):
        if row["stock_id"] != symbol or _count(row["Trading_Volume"]) == 0:
            raise ValueError("invalid ETF transaction")
        amount = _count(row["Trading_money"])
        if amount == 0:
            raise ValueError("no ETF turnover")
        _pair(out, date.fromisoformat(row["date"]), amount)
    return out


def margin_activity(raw):
    out = {}
    for r in finmind_rows(raw):
        if r["name"] == "MarginPurchaseMoney":
            vals = tuple(_count(r[k]) for k in ("buy", "sell", "Return", "TodayBalance"))
            if not sum(vals[:3]) or not vals[-1]:
                raise ValueError("empty financing activity")
            _pair(out, date.fromisoformat(r["date"]), vals)
    if not out:
        raise ValueError("missing margin data")
    return out


def _table(data, columns, index):
    frame = pd.DataFrame.from_dict(data, orient="index", columns=columns)
    frame.index = pd.to_datetime(frame.index)
    return frame.reindex(index).astype(float)


def financing(data, index):
    df = _table(data, ["buy", "sell", "cash", "balance"], index)
    repay = (df.sell + df.cash).rolling(5).sum()
    total = repay + df.buy.rolling(5).sum()
    growth = 100 * (df.balance / df.balance.shift(5) - 1)
    return pd.DataFrame({"repay": 100 * repay / total, "growth": growth.where(
        df.balance.rolling(6).count().eq(6))})


def inverse_share(positive, inverse, index):
    def values(data):
        series = pd.Series(data, dtype=float)
        series.index = pd.to_datetime(series.index)
        return series.reindex(index).rolling(5).sum()
    long, short = values(positive), values(inverse)
    return 100 * short / (long + short)


def closing_pressure(quotes):
    q = quotes[["high", "low", "close", "volume"]]
    valid = q.gt(0).all(axis=1) & q.high.gt(q.low) & q.close.between(q.low, q.high)
    if not q.index.is_unique or not q.index.is_monotonic_increasing:
        raise ValueError("invalid quote dates")
    turnover = (q.close * q.volume).where(valid & np.isfinite(q).all(axis=1))
    location = (2 * q.close - q.high - q.low) / (q.high - q.low).where(valid)
    return (location * turnover).rolling(5).sum() / turnover.rolling(5).sum()


def relative_return(left, right):
    if not left.index.equals(right.index) or not left.index.is_unique or not left.index.is_monotonic_increasing:
        raise ValueError("mismatched adjusted quotes")
    pair = pd.concat([left, right], axis=1)
    ok = (pair.gt(0) & np.isfinite(pair)).all(axis=1).rolling(21).sum().eq(21)
    log_ratio = np.log(left.where(left > 0)) - np.log(right.where(right > 0))
    return (100 * log_ratio.diff(20)).where(ok)

TAIFEX = "https://openapi.taifex.com.tw/v1/"
MTX = TAIFEX + "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate"
MARKET = TAIFEX + "DailyMarketReportFut"
PC = TAIFEX + "PutCallRatio"
OPTION_MARKET = TAIFEX + "DailyMarketReportOpt"
PC_EXCEL = "https://www.taifex.com.tw/cht/3/pcRatioExcel"
ETFS = dict(tw="EWT", us="SPY", jp="EWJ", kr="EWY", eu="EZU")


def _days(name, asof, count):
    start = asof - timedelta(days=3 * count + 14)
    days = get_calendar(name, history_recovery=True).valid_days(start, asof - timedelta(days=1))
    if len(days) < count:
        raise ValueError("missing calendar")
    return days[-count:].tz_localize(None)


def chart_url(symbol):
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=6mo&interval=1d"


def quotes(raw, ticker, index):
    row, = json.loads(raw)["chart"]["result"]
    meta = row["meta"]
    if (meta["symbol"] != ticker or meta["currency"] != "USD"
            or meta["exchangeTimezoneName"] != "America/New_York"):
        raise ValueError("wrong US ETF")
    t = pd.to_datetime(row["timestamp"], unit="s", utc=True).tz_convert("America/New_York")
    dates = t.tz_localize(None).normalize()
    if not dates.is_unique or not dates.is_monotonic_increasing or dates.hasnans:
        raise ValueError("invalid ETF dates")
    data = pd.DataFrame(row["indicators"]["quote"][0], index=dates)
    data["adj"] = row["indicators"]["adjclose"][0]["adjclose"]
    return data.reindex(index).astype(float)


def _last(index, value):
    if not np.isfinite(value):
        raise ValueError("missing required market sessions")
    return {index[-1].date(): float(value)}


def _finmind(get, dataset, index, symbol=None):
    url = f"https://api.finmindtrade.com/api/v4/data?dataset={dataset}"
    if symbol:
        url += f"&data_id={symbol}"
    return get(url + f"&start_date={index[0]:%Y-%m-%d}&end_date={index[-1]:%Y-%m-%d}")


def _twse_values(get, symbol, index):
    out = {}
    for month in sorted({d.date().replace(day=1) for d in index}):
        base = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
        doc = json.loads(get(f"{base}?date={month:%Y%m01}&stockNo={symbol}&response=json"))
        if (doc["stat"] != "OK" or doc["date"] != f"{month:%Y%m01}" or symbol not in doc["title"].split()
                or doc["fields"][:3] != ["日期", "成交股數", "成交金額"]):
            raise ValueError("unverified ETF month")
        for row in doc["data"]:
            year, m, d = map(int, row[0].split("/"))
            day = date(year+1911, m, d)
            if day.replace(day=1) != month or not _count(row[1]) or not _count(row[2]):
                raise ValueError("invalid TWSE ETF day")
            _pair(out, day, _count(row[2]))
    return out


def _twse_margin(get, index):
    out = {}
    for d in index:
        base = "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN"
        doc = json.loads(get(f"{base}?date={d:%Y%m%d}&response=json"))
        if doc["stat"] != "OK" or doc["date"] != f"{d:%Y%m%d}":
            raise ValueError("missing TWSE session")
        table = doc["tables"][0]
        if table["fields"][1:4] != ["買進", "賣出", "現金(券)償還"]:
            raise ValueError("unexpected TWSE fields")
        row, = [r for r in table["data"] if r[0] == "融資金額(仟元)"]
        amounts = tuple(1000*_count(row[k]) for k in (1, 2, 3, 5))
        if not sum(amounts[:3]) or not amounts[3]:
            raise ValueError("empty TWSE financing")
        _pair(out, d.date(), amounts)
    return out


def _option_counts(rows, day):
    """Aggregate both sessions' flow, excluding expiries only from closing OI."""
    sides = {"put": 0, "call": 0}
    volume, interest = sides.copy(), sides.copy()
    pairs = {}
    sessions = set()
    for row in rows:
        side = row["call_put"]
        session = row["trading_session"]
        spec = row["contract_date"]
        strike = number(row["strike_price"])
        if (row["option_id"] != "TXO" or row["date"] != day.isoformat() or strike <= 0
                or side not in sides or session not in ("position", "after_market")):
            raise ValueError("invalid TXO contract")
        sessions.add(session)
        key = (spec, strike, session)
        pair = pairs.setdefault(key, set())
        if side in pair:
            raise ValueError("duplicate TXO side")
        pair.add(side)
        volume[side] += _count(row["volume"])
        oi = _count(row["open_interest"])
        if session == "after_market" and oi:
            raise ValueError("ambiguous night session open interest")
        if session == "position" and _scheduled_expiry(spec) > day:
            interest[side] += oi
    if (sessions != {"position", "after_market"} or any(len(pair) != 2 for pair in pairs.values())
            or min(*volume.values(), *interest.values()) <= 0):
        raise ValueError("incomplete TXO book")
    return volume["put"], volume["call"], interest["put"], interest["call"]


def option_book(rows, day):
    return _book_shares(*_option_counts(rows, day))


def _official_option_counts(raw, day, *, asof=None):
    # The exchange's "Excel" export is an HTML table. Check the product and
    # all columns, not just the two ratios (which lose scale and precision).
    page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    headers = ["日期", "賣權成交量", "買權成交量", "買賣權成交量比率%",
               "賣權未平倉量", "買權未平倉量", "買賣權未平倉量比率%"]
    if [h.get_text(strip=True) for h in page.select("h1")] != ["臺指選擇權Put/Call比"]:
        raise ValueError("unexpected TAIFEX product")
    header, = [tr for tr in page.select("tr") if tr.find("th", recursive=False)]
    if [h.get_text(strip=True) for h in header.find_all("th", recursive=False)] != headers:
        raise ValueError("unexpected TAIFEX columns")
    out = {}
    for tr in header.find_parent("table").select("tr"):
        if tr is header:
            continue
        cells = [td.get_text(strip=True) for td in tr.find_all("td", recursive=False)]
        if len(cells) != 7 or not re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", cells[0]):
            raise ValueError("unexpected TAIFEX row")
        if any(not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", cells[i]) for i in (1, 2, 4, 5)):
            raise ValueError("invalid TAIFEX count")
        _pair(out, datetime.strptime(cells[0], "%Y/%m/%d").date(), _put_counts(cells[1:]))
    # Only an older provisional receipt may select a specific historical row.
    if day not in out or max(out) > (asof or day):
        raise ValueError("wrong TAIFEX put/call session")
    return out[day]


class UnconfirmedBook(ValueError):
    """Both exchange checks were offline. The book is not a verified observation."""

    def __init__(self, day, rows):
        super().__init__("TXO confirmation unavailable")
        self.day = day
        self.rows = rows


def option_backup(get, day):
    raw = _finmind(get, "TaiwanOptionDaily", pd.DatetimeIndex([day]), "TXO")
    rows = finmind_rows(raw)
    if len(rows) < 1000:
        raise ValueError("truncated TXO snapshot")
    counts = _option_counts(rows, day)
    # A missing strike can remove *both* sides and still pass the pair test.
    # Cross-check each quote with the separate exchange contract report.
    actual = {(r["contract_date"], number(r["strike_price"]), r["trading_session"], r["call_put"]):
              (_count(r["volume"]), _count(r["open_interest"])) for r in rows}
    exchange = {}
    dates = set()
    try:
        report = get(OPTION_MARKET)
    except ValueError as exc:
        if str(exc) != "HTTP 403":
            raise
        try:
            export = get(PC_EXCEL)
        except ValueError as error:
            if str(error) != "HTTP 403":
                raise
            raise UnconfirmedBook(day, rows) from error
        if counts != _official_option_counts(export, day):
            raise ValueError("TXO exchange and backup totals differ")
        return _book_shares(*counts)
    for r in json.loads(report):
        if r["Contract"] != "TXO":
            continue
        session = {"一般": "position", "盤後": "after_market"}.get(r["TradingSession"])
        side = {"買權": "call", "賣權": "put"}.get(r["CallPut"])
        if not session or not side or not re.fullmatch(r"[0-9]{8}", r["Date"]):
            raise ValueError("unexpected exchange TXO contract or date")
        dates.add(_session(r["Date"]))
        key = (r["ContractMonth(Week)"], number(r["StrikePrice"]), session, side)
        oi = r["OpenInterest"]
        if session == "after_market" and oi == "-":
            oi = 0
        _pair(exchange, key, (_count(r["Volume"]), _count(oi)))
    if dates == {day}:
        if actual != exchange:
            raise ValueError("TXO exchange and backup contract inventories differ")
    elif dates == {_days("XTAI", day, 1)[-1].date()}:
        # Both OpenAPI reports can lag by one exchange session. A current
        # export is authoritative for the four totals used by these gauges.
        if counts != _official_option_counts(get(PC_EXCEL), day):
            raise ValueError("TXO exchange and backup totals differ")
    else:
        raise ValueError("unexpected exchange TXO report dates")
    return _book_shares(*counts)


def _taiwan_read(kind, expected, index, get, backup):
    if kind == "mini":
        if backup:
            def rows(dataset):
                return finmind_rows(_finmind(get, dataset, index[-1:], "MTX"))
            positions = rows("TaiwanFuturesInstitutionalInvestors")
            contracts = rows("TaiwanFuturesDaily")
        else:
            positions = json.loads(get(MTX))
            contracts = json.loads(get(MARKET))
        return mini_positions(positions, contracts, official=not backup).get(expected)
    if kind == "puts":
        if backup:
            return option_backup(get, expected)[1]
        pairs = put_gap(get(PC))
        if max(pairs) > expected:
            raise ValueError("future TAIFEX report")
        return pairs.get(expected, (None, None))[1]
    if kind == "inverse":
        def values(t):
            if backup:
                return _twse_values(get, t, index[-5:])
            return trading_value(_finmind(get, "TaiwanStockPrice", index, t), t)
        return inverse_share(values("00631L"), values("00632R"), index).iloc[-1]
    if kind == "repay":
        if backup:
            amounts = _twse_margin(get, index[-5:])
        else:
            amounts = margin_activity(_finmind(get, "TaiwanStockTotalMarginPurchaseShortSale", index))
        return financing(amounts, index).repay.iloc[-1]
    raise ValueError("unknown Taiwan indicator")


def taiwan(kind, asof, get):
    # A secondary source must describe the same scheduled dates. Inconsistent
    # counts or conflicting identifiers remain errors, never a fallback trigger.
    index = _days("XTAI", asof + timedelta(days=1), 6)
    try:
        value = _taiwan_read(kind, index[-1].date(), index, get, False)
    except (requests.RequestException, json.JSONDecodeError):
        value = None
    except ValueError as exc:
        if not str(exc).startswith("HTTP ") and str(exc) != "no FinMind observations":
            raise
        value = None
    if value is None or not np.isfinite(value):
        value = _taiwan_read(kind, index[-1].date(), index, get, True)
    if value is None:
        raise ValueError("missing expected Taiwan session")
    return _last(index, value)


def etf_indicator(key, asof, get):
    market, kind = key.split("-")
    index = _days("NYSE", asof + timedelta(days=1), 5 if kind == "close" else 21)
    def fetch(symbol):
        return quotes(get(chart_url(symbol)), symbol, index)
    if kind == "close":
        values = closing_pressure(fetch(ETFS[market]))
    elif key in ("world-credit", "us-breadth"):
        a, b = ("HYG", "IEF") if key == "world-credit" else ("RSP", "SPY")
        values = relative_return(fetch(a).adj, fetch(b).adj)
    else:
        raise ValueError("unknown US ETF indicator")
    return _last(index, values.iloc[-1])


COT = ("https://publicreporting.cftc.gov/resource/gpe5-46if.json?"
       "cftc_contract_market_code=13874A&$order=report_date_as_yyyy_mm_dd%20DESC&$limit=10")
CBOE = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/{}_History.csv"


def cot_positions(raw):
    """CFTC TFF, futures only. A reporting threshold is not a retail identifier."""
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty CFTC disclosure")
    out = {}
    for row in rows:
        if (row["cftc_contract_market_code"] != "13874A" or row["futonly_or_combined"] != "FutOnly"
                or row["contract_market_name"] != "E-MINI S&P 500"):
            raise ValueError("wrong CFTC contract or report")
        stamp = datetime.fromisoformat(row["report_date_as_yyyy_mm_dd"])
        if stamp != datetime.combine(stamp.date(), datetime.min.time()):
            raise ValueError("invalid CFTC date")
        oi = _count(row["open_interest_all"])
        long = _count(row["nonrept_positions_long_all"])
        short = _count(row["nonrept_positions_short_all"])
        if (oi <= 0 or long + _count(row["tot_rept_positions_long_all"]) != oi
                or short + _count(row["tot_rept_positions_short"]) != oi):
            raise ValueError("CFTC open interest mismatch")
        _pair(out, stamp.date(), 100 * (long - short) / oi)
    return out


def option_closes(raw, name, index):
    """Keep each exchange date distinct, including gaps on the required grid."""
    if name not in ("VIX", "VIX3M", "VIX9D", "VVIX"):
        raise ValueError("unknown Cboe index")
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
    fields = ["DATE", "VVIX"] if name == "VVIX" else ["DATE", "OPEN", "HIGH", "LOW", "CLOSE"]
    if reader.fieldnames != fields:
        raise ValueError("Cboe header changed")
    wanted = {d.date() for d in index}
    values = {}
    for row in reader:
        if not row["DATE"]:
            continue
        day = datetime.strptime(row["DATE"], "%m/%d/%Y").date()
        if day not in wanted:
            continue
        value = number(row[fields[-1]])
        if value <= 0 or (name != "VVIX" and not number(row["LOW"]) <= value <= number(row["HIGH"])):
            raise ValueError("invalid volatility reading")
        _pair(values, day, value)
    return pd.Series([values.get(d.date(), np.nan) for d in index], index=index)


def us_option_series(kind, index, get):
    def vol(symbol):
        return option_closes(get(CBOE.format(symbol)), symbol, index)
    if kind == "term":
        return np.log(vol("VIX9D") / vol("VIX3M"))
    if kind == "convexity":
        return np.log(vol("VVIX"))
    if kind == "vix":
        return np.log(vol("VIX"))
    raise ValueError("unknown US volatility reading")


def us_market(kind, asof, get):
    if kind == "small":
        values = cot_positions(get(COT))
        if max(values) > asof:
            raise ValueError("future CFTC period")
        return values
    index = _days("NYSE", asof + timedelta(days=1), 1)
    return _last(index, us_option_series(kind, index, get).iloc[-1])



LABELS = {
    "tw-mini": "TAIFEX MTX residual net long share of open interest pct",
    "tw-puts": "TAIFEX TXO put volume share less put OI share pp",
    "tw-inverse": "5-session 00632R share of 00631L and 00632R turnover pct",
    "tw-repay": "5-session Taiwan financing sales and cash repayments share pct",
    "us-term": "Cboe log VIX9D over VIX3M",
    "us-convexity": "Cboe log VVIX",
    "us-breadth": "20-session RSP less SPY log return pp",
    "us-small": "CFTC E-mini S&P 500 non-reportable net long share pct",
    "world-credit": "20-session HYG less IEF log return pp",
    **{m+"-close": ticker+" 5-session turnover weighted close location" for m, ticker in ETFS.items()},
}
LIMITS = {k: (10 if k == "us-small" else 7) for k in LABELS}


def collection_day(key, now):
    """Manual runs before final data should request the last completed day."""
    if key == "us-small":
        return now.date()
    cutoff = 10 if key.startswith("tw-") and key != "tw-close" else 22
    return now.date() - timedelta(days=int(now.hour < cutoff))


def latest(key, asof, get):
    if key not in LABELS:
        raise ValueError("unregistered behavioral source")
    market, kind = key.split("-")
    if kind in ("close", "breadth", "credit"):
        return etf_indicator(key, asof, get)
    if market == "tw":
        return taiwan(kind, asof, get)
    return us_market(kind, asof, get)
