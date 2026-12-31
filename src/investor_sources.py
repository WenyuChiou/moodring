"""Source-specific readers for the independent investor panel.

Keys identify the population and instrument. Dates refer to the observation
period, never its publication or first-receipt time. No price fallback.
"""
from __future__ import annotations

from collections import defaultdict
import calendar
import csv
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
import json
import math
import re
import unicodedata


from bs4 import BeautifulSoup
from openpyxl import load_workbook

from src.market_sessions import get_calendar


def number(value):
    if isinstance(value, bool):
        raise ValueError("boolean in numeric field")
    amount = float(str(value).replace(",", "").strip())
    if not math.isfinite(amount):
        raise ValueError("non-finite observation")
    return amount


def put(out, day, value):
    if type(day) is not date or day in out:
        raise ValueError(f"invalid or duplicate period {day}")
    out[day] = number(value)


def month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def workbook_rows(raw, sheet=None):
    from zipfile import ZipFile
    with ZipFile(BytesIO(raw)) as archive:
        if sum(x.file_size for x in archive.infolist()) > 64_000_000:
            raise ValueError("excessive workbook size")
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        return list((book[sheet] if sheet else book.worksheets[0]).values)
    finally:
        book.close()


def margin_us(raw):
    header, *rows = workbook_rows(raw, "Customer Margin Balances")
    if header[:2] != ("Year-Month", "Debit Balances in Customers' Securities Margin Accounts"):
        raise ValueError("unexpected FINRA balances")
    out = {}
    for row in rows:
        if row[0]:
            y, m = map(int, row[0].split("-"))
            put(out, month_end(y, m), row[1])
    return out


def implied_us(raw):
    rows = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
    if rows.fieldnames != ["DATE", "OPEN", "HIGH", "LOW", "CLOSE"]:
        raise ValueError("unexpected Cboe index file")
    out = {}
    for row in rows:
        if row["DATE"]:
            v = number(row["CLOSE"])
            if v <= 0 or not number(row["LOW"]) <= v <= number(row["HIGH"]):
                raise ValueError("VIX bounds")
            put(out, datetime.strptime(row["DATE"], "%m/%d/%Y").date(), v)
    return out


def creations_us(raw):
    """IVV daily percentage change in shares. This is a creation proxy, not dollars."""
    text = raw.decode("utf-8-sig")
    if ">iShares Core S&P 500 ETF<" not in text and ">iShares Core S&amp;P 500 ETF<" not in text:
        raise ValueError("wrong iShares fund")
    tab = text.split('<ss:Worksheet ss:Name="Historical">', 1)[1].split("</ss:Worksheet>", 1)[0]
    rows = [re.findall(r"<ss:Data\b[^>]*>([^<]*)</ss:Data>", row)
            for row in re.findall(r"<ss:Row\b[^>]*>(.*?)</ss:Row>", tab, re.S)]
    if rows[0] != ["As Of", "NAV per Share", "Ex-Dividends", "Shares Outstanding"]:
        raise ValueError("unexpected IVV data columns")
    periods = set()
    shares = {}
    for row in rows[1:]:
        if not row:
            continue
        d = datetime.strptime(row[0], "%b %d, %Y").date()
        if d.year < 2015:
            continue
        if d in periods:
            raise ValueError(f"invalid or duplicate period {d}")
        periods.add(d)
        if len(row) == 4 and row[3] not in ("--", ""):
            shares[d] = number(row[3])
    if not shares:
        return {}
    # Only consecutive exchange sessions count, even if an intervening row is absent.
    days = get_calendar("NYSE").valid_days(min(periods), max(periods)).date
    out = {}
    for a, b in zip(days, days[1:]):
        if a in shares and b in shares and shares[a] > 0 and shares[b] > 0:
            if 100 * abs(shares[b] - shares[a]) < 45 * shares[a]:
                out[b] = 100 * (shares[b] / shares[a] - 1)
    # This reader feeds the latest observation. Never fall back across a broken pair.
    return out if len(days) and days[-1] in out else {}


def aaii(raw):
    rows = workbook_rows(raw, "SENTIMENT")
    if [str(x).strip().lower() for x in rows[3][1:4]] != ["bullish", "neutral", "bearish"]:
        raise ValueError("unexpected AAII survey columns")
    out = {}
    for row in rows[4:]:
        if not isinstance(row[0], datetime) or row[0].year < 2015 or None in row[1:4]:
            continue
        bull, neutral, bear = map(number, row[1:4])
        if min(bull, neutral, bear) < 0 or abs(bull + neutral + bear - 1) > .003:
            raise ValueError("AAII percentages do not sum to one")
        put(out, row[0].date(), 100 * (bull - bear))
    return out


def latest_aaii(raw):
    """Bind the three responses to this week's gauge, excluding historical averages."""
    page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    stamp, = page.select(".ssv2-gauge-week")
    period = datetime.strptime(stamp.get_text(strip=True), "Week ending %B %d, %Y").date()
    values = []
    for choice in ("bull", "neut", "bear"):
        item, = page.select(".ssv2-snum." + choice)
        text = item.get_text(strip=True)
        if not re.fullmatch(r"\d+(\.\d+)?%", text):
            raise ValueError("invalid survey response")
        values.append(number(text[:-1]))
    if abs(sum(values) - 100) > .2 or max(values) > 100:
        raise ValueError("invalid survey proportions")
    return {period: values[0] - values[2]}


def aaii_table(raw):
    """Use only the dated AAII table in Quantral's survey comparison."""
    page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    caption = page.get_text(" ", strip=True)
    updated, = set(re.findall(r"Updated\s+([A-Z][a-z]+ \d{1,2}, \d{4})", caption))
    issued = datetime.strptime(updated, "%B %d, %Y").date()
    heading = ["Week ending", "Bullish", "Neutral", "Bearish"]
    for table in page.find_all("table"):
        rows = [[c.get_text(strip=True) for c in r.find_all(["td", "th"])] for r in table.find_all("tr")]
        if not rows or rows[0] != heading:
            continue
        title = table.find_previous(["h2", "h3"])
        if not title or "AAII" not in title.get_text() or len(rows) < 4:
            raise ValueError("missing AAII comparison")
        out = {}
        for label, *percentages in rows[1:]:
            if len(percentages) != 3 or not all(re.fullmatch(r"\d+(?:\.\d+)?%", p) for p in percentages):
                raise ValueError("invalid survey response")
            day = datetime.strptime(f"{label} {issued.year}", "%B %d %Y").date()
            if day > issued:
                day = day.replace(year=issued.year - 1)
            bull, neutral, bear = [number(p[:-1]) for p in percentages]
            if max(bull, neutral, bear) > 100 or abs(bull + neutral + bear - 100) > .2:
                raise ValueError("invalid survey proportions")
            put(out, day, bull - bear)
        latest = list(out)[-3:]
        if ((issued - max(out)).days > 7 or latest[-1] != max(out)
                or any((b-a).days != 7 for a,b in zip(latest, latest[1:]))):
            raise ValueError("AAII release date mismatch")
        return out
    raise ValueError("no AAII history table")


def finmind(raw, kind):
    doc = json.loads(raw)
    if doc.get("status") != 200:
        raise ValueError("no Taiwan market data")
    name = {"position": "MarginPurchaseMoney", "flow": "Foreign_Investor"}[kind]
    out = {}
    for row in doc["data"]:
        if row["name"] != name:
            continue
        if kind == "position":
            value = number(row["TodayBalance"])
            if value <= 0:
                raise ValueError("invalid margin balance")
        else:
            buy, sell = number(row["buy"]), number(row["sell"])
            if min(buy, sell) < 0:
                raise ValueError("invalid foreign turnover")
            value = buy - sell
        put(out, date.fromisoformat(row["date"]), value)
    return out


def twse(raw, family, expected):
    doc = json.loads(raw)
    if doc.get("stat") != "OK" or doc["date"] != expected.strftime("%Y%m%d"):
        raise ValueError("TWSE date or status")
    if family == "position":
        table = doc["tables"][0]
        row, = [r for r in table["data"] if r[0] == "融資金額(仟元)"]
        value = number(row[5])
        if value <= 0:
            raise ValueError("invalid TWSE margin")
        return {expected: value * 1000}
    if family != "flow":
        raise ValueError("unknown TWSE series")
    row, = [r for r in doc["data"] if r[0] == "外資及陸資(不含外資自營商)"]
    buy, sell, net = map(number, row[1:])
    if net != buy - sell or min(buy, sell) < 0:
        raise ValueError("TWSE flow reconciliation")
    return {expected: net}


def taifex_api(raw):
    """TAIFEX TXO contracts. The quoted put/call ratio checks both volumes."""
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing TAIFEX data")
    out = {}
    for row in rows:
        if not re.fullmatch(r"[0-9]{8}", row["Date"]):
            raise ValueError("invalid TAIFEX date")
        day = datetime.strptime(row["Date"], "%Y%m%d").date()
        puts, calls = number(row["PutVolume"]), number(row["CallVolume"])
        ratio = number(row["PutCallVolumeRatio%"])
        if (not puts.is_integer() or not calls.is_integer() or calls <= 0 or puts < 0
                or abs(100 * puts / calls - ratio) > .011):
            raise ValueError("TAIFEX put/call mismatch")
        put(out, day, 100 * puts / (puts + calls))
    return out


def taifex(raw):
    page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    out = {}
    for tr in page.select("tr"):
        cells = [td.get_text(strip=True) for td in tr.find_all("td", recursive=False)]
        if len(cells) != 7 or not re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", cells[0]):
            continue
        day = datetime.strptime(cells[0], "%Y/%m/%d").date()
        puts, calls, ratio = map(number, cells[1:4])
        if calls <= 0 or puts < 0 or abs(100 * puts / calls - ratio) > .011:
            raise ValueError("TAIFEX put/call mismatch")
        put(out, day, 100 * puts / (puts + calls))
    return out


def occ(raw, symbol, month):
    """Standard US ETF contracts, customer accounts only. Units are contracts."""
    rows = csv.reader(StringIO(raw.decode("utf-8-sig")))
    if next(rows) != "quantity,underlying,symbol,actype,porc,exchange,actdate".split(","):
        raise ValueError("unexpected OCC format or date outside its archive")
    sums = defaultdict(lambda: {"P": 0, "C": 0})
    for r in rows:
        if not r:
            continue
        qty, underlying, root, acct, side, venue, when = r[:7]
        d = datetime.strptime(when, "%m/%d/%Y").date()
        if (d.strftime("%Y-%m") != month or underlying != symbol or acct != "C"
                or side not in ("C", "P") or not qty.isdigit() or not venue):
            raise ValueError("OCC identity, contract or month mismatch")
        if root == symbol:
            sums[d][side] += int(qty)
    return {d: 100 * v["P"] / (v["P"] + v["C"]) for d, v in sums.items() if v["P"] + v["C"] >= 20}


def mof(raw):
    text = unicodedata.normalize("NFKC", raw.decode("cp932")).replace("\r", "")
    if "Portfolio Investment Liabilities" not in text or "Equity and investment fund shares" not in text:
        raise ValueError("unexpected Japan MOF file")
    out = {}
    for row in csv.reader(StringIO(text)):
        if len(row) < 15:
            continue
        match = re.fullmatch(r"(\d{4})\.(\d+)\.(\d+)[~〜](?:\d{4}\.)?(\d+)\.(\d+)", re.sub(r"\s+", "", row[0]))
        if not match:
            continue
        y, m, day, em, ed = map(int, match.groups())
        if y < 2015:
            continue
        end = date(y + (em < m), em, ed)
        if (end - date(y, m, day)).days != 6:
            raise ValueError("MOF reporting week")
        purchase, sale, net = map(number, row[12:15])
        if abs(purchase - sale - net) > 1.01:
            raise ValueError("MOF acquisition minus disposal")
        put(out, end, net)
    return out


def korean_loans(raw):
    doc = json.loads(raw)
    dates, loans = doc["d"], doc["finKospi"]
    out = {}
    for d, loan in zip(dates, loans, strict=True):
        if d >= "20150101" and loan is not None and number(loan) > 0:
            put(out, datetime.strptime(d, "%Y%m%d").date(), loan)
    return out


def bok(raw, family):
    section = json.loads(raw)["StatisticSearch"]
    rows = section["row"]
    if len(rows) != int(section["list_total_count"]):
        raise ValueError("ECOS result truncated")
    out = {}
    for r in rows:
        key = (r["STAT_CODE"], r["ITEM_CODE1"])
        if family == "survey" and key == ("511Y002", "FME") and r["ITEM_CODE2"] == "99988":
            d = datetime.strptime(r["TIME"], "%Y%m")
            day = month_end(d.year, d.month)
        elif family == "flow" and key == ("802Y001", "0030000") and r["UNIT_NAME"] == "Hund.M Won":
            day = datetime.strptime(r["TIME"], "%Y%m%d").date()
        else:
            raise ValueError("wrong Bank of Korea population")
        put(out, day, r["DATA_VALUE"])
    return out


def vstoxx(raw):
    out = {}
    for row in csv.DictReader(StringIO(raw.decode("utf-8-sig")), delimiter=";"):
        if row["Symbol"] != "V2TX" or number(row["Indexvalue"]) <= 0:
            raise ValueError("wrong STOXX contract")
        put(out, datetime.strptime(row["Date"], "%d.%m.%Y").date(), row["Indexvalue"])
    return out


def eurostat(raw, family):
    obj = json.loads(raw)
    survey = family == "survey"
    dims = obj["dimension"]
    labels = {"survey": "Consumers confidence", "position": "Financial balance sheets",
              "flow": "Financial transactions"}
    keys = {"geo": "EA21", **({"indic": "BS-CSMCI", "s_adj": "SA"} if survey else
            {"na_item": "F511", "sector": "S14_S15", "finpos": "ASS", "unit": "MIO_EUR"})}
    if (not obj["label"].startswith(labels[family]) or obj["id"][-1] != "time"
            or any(n != 1 for n in obj["size"][:-1])
            or any(list(dims[k]["category"]["index"]) != [v] for k, v in keys.items())):
        raise ValueError("unexpected Eurostat population")
    out = {}
    for key, idx in dims["time"]["category"]["index"].items():
        value = obj["value"].get(str(idx))
        if value is None:
            continue
        y, m = key.split("-")
        day = month_end(int(y), int(m) if survey else 3 * int(m[1:]))
        put(out, day, value)
    return out

def jpx_customer(raw):
    rows = workbook_rows(raw)
    if ("Tokyo&Nagoya" not in str(rows[5][4]) or "Purchases" not in str(rows[6][6])
            or "Customer Account" not in str(rows[9][2]) or "Customer Account" not in str(rows[11][2])
            or not all("Val" in str(rows[i][3]) for i in (10, 12, 14))):
        raise ValueError("JPX customer account labels")
    value = number(rows[10][6]) + number(rows[12][6])
    if abs(value + number(rows[8][6]) - number(rows[14][6])) > 2 or value <= 0:
        raise ValueError("JPX balance reconciliation")
    return {rows[0][1].date(): value}


def japan_confidence(raw):
    rows = workbook_rows(raw)
    if (str(rows[5][4]).strip() != "Consumer Confidence Index"
            or "Households of two or more" not in str(rows[2][0])):
        raise ValueError("wrong household series")
    out = {}
    for row in rows[6:]:
        key = str(row[0])
        if re.fullmatch(r"20\d{2}00\d{4}", key) and key >= "2015000000":
            if key[-4:-2] != key[-2:]:
                raise ValueError("not monthly")
            put(out, month_end(int(key[:4]), int(key[-2:])), row[4])
    return out


def ncu_release(raw, asof):
    """Return the latest report link and reference month, or None for a blank yearly table."""
    page = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    reports = {}
    for anchor in page.find_all("a"):
        link = anchor.get("href", "")
        label = "".join(anchor.stripped_strings)
        if "消費者信心指數調查報告" not in label and not re.fullmatch(r"cci/cci_[0-9].*", link):
            continue
        stamp = re.fullmatch(r"cci/cci_([0-9]{3})([0-9]{2})([0-9]{2})\.pdf", link)
        if not stamp:
            raise ValueError("unexpected NCU report link")
        published = date(1911 + int(stamp[1]), int(stamp[2]), int(stamp[3]))
        if published > asof:
            raise ValueError("future NCU publication")
        if published in reports:
            raise ValueError("duplicate NCU report")
        reports[published] = link, label

    if not reports:
        header = page.find("th", string=re.compile("消費者信心指數調查報告"))
        table = header.find_parent("table") if header else None
        if (page.select_one('select[name="cci_year"]') and table and table.tbody
                and not table.tbody.find() and not table.tbody.get_text(strip=True)):
            return None
        raise ValueError("missing monthly NCU release")

    # A February report can be issued in March. Validate the reference
    # month separately against the latest populated national table row.
    published = max(reports)
    link, label = reports[published]
    title = re.fullmatch(r"([0-9]{3})年([0-9]{1,2})月份消費者信心指數調查報告", label)
    if not title:
        raise ValueError("ambiguous NCU report title")
    period = month_end(1911 + int(title[1]), int(title[2]))
    if period not in (month_end(published.year, published.month), published.replace(day=1) - timedelta(days=1)):
        raise ValueError("NCU reference month outside release window")
    return link, period


def ncu(raw):
    """Read the national stock timing column, aligned by coordinates across layouts."""
    import pymupdf

    digits = str.maketrans("Ｏ〇○一二三四五六七八九", "000123456789")
    months = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()
    out = {}
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        if len(doc) > 200:
            raise ValueError("unexpected NCU publication length")
        for page in doc:
            words = page.get_text("words")
            labels = [w[4] for w in words]
            if "分類得點數" not in labels or "總得點數" not in labels:
                continue
            years = [v[:-1].translate(digits) for v in labels if v.endswith("年")
                     and re.fullmatch(r"1[0-9]{2}", v[:-1].translate(digits))]
            if len(years) != 1 or int(years[0]) < 105:
                continue
            year = int(years[0]) + 1911
            centers = [(w[0] + w[2])/2 for w in words if "資股票" in w[4]]
            if len(centers) != 1:
                raise ValueError("ambiguous NCU stock timing heading")
            for w in words:
                if not w[4].endswith("月份") or w[4][:-2] not in months:
                    continue
                month = months.index(w[4][:-2]) + 1
                # The current year's blank future rows still have printed month names.
                if not any(abs(v[1] - w[1]) < 7 and re.fullmatch(r"\d+(?:\.\d+)?", v[4])
                           for v in words):
                    continue
                values = [number(v[4]) for v in words if abs(v[1] - w[1]) < 7
                          and abs((v[0]+v[2])/2 - centers[0]) < 25
                          and re.fullmatch(r"\d+(?:\.\d+)?", v[4])]
                if len(values) != 1 or not 0 <= values[0] <= 200:
                    raise ValueError(f"NCU table alignment {year}-{month}")
                put(out, month_end(year, month), values[0])
    if not out:
        raise ValueError("no national stock timing data")
    return out
