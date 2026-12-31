"""Retrieve only directly reported, dated local-retail evidence.

This module deliberately does not infer retail opinion from prices, margin, or
model-written personas.  An unavailable, malformed, or too-old source yields
no row: callers must render absence rather than a substitute narrative.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import re
from typing import Any
import zipfile

import pandas as pd
import requests
from bs4 import BeautifulSoup


AAII_URL = "https://www.aaii.com/sentimentsurvey"
JPX_WEEKLY_URL = "https://www.jpx.co.jp/english/markets/statistics-equities/investor-type/index.html"
NYFED_SCE_URL = "https://www.newyorkfed.org/microeconomics/sce"
GALLUP_ORIGIN = "https://www.gallup.co.kr"
GALLUP_REPORTS = GALLUP_ORIGIN + "/gallupdb/report.asp"
GALLUP_REPORT_PATH = "/gallupdb/reportContent.asp"
AMF_EQUITY_RELEASE = "https://www.amf-france.org/en/news-publications/news/record-number-retail-investors-markets-first-half-2026"
MAX_WEEKLY_AGE_DAYS = 14
MAX_SCE_RELEASE_AGE_DAYS = 45
MAX_GALLUP_RELEASE_AGE_DAYS = 90
MAX_AMF_RELEASE_AGE_DAYS = 180
HEADERS = {"User-Agent": "MoodRing retail-evidence verifier/1.0"}


def _as_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.isoformat() == value else None
    return None


def _utc(value: datetime | None) -> datetime:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return value.astimezone(timezone.utc)


def _observed_on(observations: Mapping[str, Mapping[str, Any]], market: str) -> date | None:
    row = observations.get(market, {})
    return _as_date(row.get("observed_date")) if isinstance(row, Mapping) else None


def _number(text: str) -> float | None:
    try:
        value = float(text.replace(",", ""))
    except (AttributeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _aaii_date(text: str) -> date | None:
    for match in re.finditer(r"\b(?:Week\s+ending|As\s+of)\s+([A-Z][a-z]+\s+\d{1,2},\s+20\d{2}|\d{1,2}/\d{1,2}/20\d{2})\b", text, re.IGNORECASE):
        raw = match.group(1)
        for fmt in ("%B %d, %Y", "%m/%d/%Y"):
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                pass
    return None


def parse_aaii_survey(html: str) -> tuple[date, dict[str, float]] | None:
    """Parse AAII's three directly reported six-month outlook percentages."""
    if not isinstance(html, str) or not html:
        return None
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    anchor = re.search(r"\b(?:This\s+week'?s\s+results\s+)?(?:Week\s+ending|As\s+of)\s+", text, re.IGNORECASE)
    if anchor is None:
        return None
    # AAII also presents long-run averages and history.  Bind each percentage to
    # the current dated result block, rather than accepting a later statistic.
    section = text[anchor.start():anchor.start() + 1200]
    source_date = _aaii_date(section)
    values: dict[str, float] = {}
    for label, field in (("Bullish", "bullish_pct"), ("Neutral", "neutral_pct"), ("Bearish", "bearish_pct")):
        match = re.search(rf"\b{label}\b[^%]{{0,160}}?(\d{{1,3}}(?:\.\d+)?)\s*%", section, re.IGNORECASE)
        value = _number(match.group(1)) if match else None
        if value is None or not 0 <= value <= 100:
            return None
        values[field] = value
    if source_date is None or abs(sum(values.values()) - 100) > 0.2:
        return None
    return source_date, values


def _get(get: Callable[..., Any], url: str, timeout: float) -> Any | None:
    try:
        response = get(url, timeout=timeout, headers=HEADERS, allow_redirects=False)
    except (requests.RequestException, OSError, TypeError):
        return None
    return response if getattr(response, "status_code", None) == 200 else None


def fetch_aaii(observed_on: date, *, collected_at: datetime | None, timeout: float, http_get: Callable[..., Any]) -> dict[str, Any] | None:
    """Return AAII evidence only if its official page parses and is timely."""
    response = _get(http_get, AAII_URL, timeout)
    parsed = parse_aaii_survey(getattr(response, "text", "")) if response is not None else None
    if parsed is None:
        return None
    source_date, facts = parsed
    if source_date > observed_on or (observed_on - source_date).days > MAX_WEEKLY_AGE_DAYS:
        return None
    receipt = _utc(collected_at)
    return {
        "kind": "survey", "source": "AAII", "url": AAII_URL,
        "source_date": source_date.isoformat(), "collected_at": receipt.isoformat().replace("+00:00", "Z"),
        "population": "AAII members who voluntarily answered a weekly survey",
        "measurement": "six-month stock-market outlook opinion", "facts": facts,
    }


def _sce_release_candidates(html: str, observed_on: date) -> list[tuple[date, str]]:
    """Only linked official releases for a date already reached by the observation."""
    candidates = set()
    for anchor in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        path = anchor["href"]
        match = re.fullmatch(r"/newsevents/news/research/(20\d{2})/(\1\d{4})(?:\.html)?", path)
        if not match:
            continue
        try:
            published = datetime.strptime(match.group(2), "%Y%m%d").date()
        except ValueError:
            continue
        if 0 <= (observed_on - published).days <= MAX_SCE_RELEASE_AGE_DAYS:
            candidates.add((published, "https://www.newyorkfed.org" + path))
    return sorted(candidates, reverse=True)[:3]


_SCE_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_SCE_QUESTION = re.compile(
    r"\bmean (?:perceived|reported) probability that U\.S\. stock prices will be higher "
    r"12 months from now\b(?: \(?than they are today\)?)?", re.I,
)
_SCE_VALUE = re.compile(
    r" (?:"
    # A change can give the previous level, a difference, or neither.
    r"(?:(?:rose|fell|increased|decreased|declined|dropped)(?: slightly| modestly)?|saw a large increase)"
    rf"(?: from (?:\d+(?:\.\d+)?% in {_SCE_MONTH}|its {_SCE_MONTH} (?:high|level of) \d+(?:\.\d+)?%)"
    rf"|(?: by)? \d+(?:\.\d+)? percentage points?(?: in (?P<change_month>{_SCE_MONTH}))?"
    r"| for the (?:second|third|fourth) consecutive month)?,? to"
    rf"|remained (?:unchanged|stable)(?: in (?P<stable_month>{_SCE_MONTH}))? at"
    r") (?P<value>\d{1,3}(?:\.\d+)?)%"
    rf"(?: in (?P<value_month>{_SCE_MONTH}))?"
    r"(?=$|[.,]| compared with | \(?from )", re.I,
)


# After the current figure, accept a prior reading or historical context only.
# Full matching keeps a second change or a subgroup qualifier out of the result.
_SCE_PRIOR = re.compile(
    rf",? (?:from|compared with) \d+(?:\.\d+)?%(?: in {_SCE_MONTH})?"
    rf"| \(from \d+(?:\.\d+)?% in {_SCE_MONTH} and the series['’] high of \d+(?:\.\d+)?% in {_SCE_MONTH}\)", re.I,
)
_SCE_HISTORY = re.compile(
    r", (?:"
    r"(?:(?:remaining |staying |and remained |which is )?(?:just |slightly |well )?(?:above|below|near)"
    r"|equal to|and continues to be considerably higher than)"
    r" (?:its|the) (?:trailing )?(?:\d+-month |20\d\d )?(?:trailing )?average of \d+(?:\.\d+)?%"
    r"|(?:also reaching|reaching|which represents) a new series['’] (?:high|low)"
    rf"|remaining close to the series['’] (?:high|low) reached in {_SCE_MONTH}"
    r"|(?:(?:reaching )?(?:its|the) (?:highest|lowest) (?:monthly )?(?:level|reading)"
    rf"|the first (?:increase|decrease)) (?:this year|in 20\d\d|since {_SCE_MONTH} 20\d\d)"
    r"|its (?:second|third|fourth) consecutive (?:increase|decrease) since its "
    rf"\d+(?:\.\d+)?% reading in {_SCE_MONTH} and its (?:highest|lowest) level since {_SCE_MONTH} 20\d\d"
    r"|continuing the (?:negative|positive) trend that started at the beginning of the year"
    r")", re.I,
)


def _sce_comparison(tail: str) -> bool:
    sentence = re.split(r"\.(?=\s|$)", tail, maxsplit=1)[0]
    previous = _SCE_PRIOR.match(sentence)
    if previous:
        sentence = sentence[previous.end():]
    return not sentence or _SCE_HISTORY.fullmatch(sentence) is not None


def parse_nyfed_sce_release(html: str, *, published: date | None = None) -> tuple[date, float] | None:
    """Bind the national probability to a single survey month and stock question."""
    if not isinstance(html, str):
        return None
    doc = BeautifulSoup(html, "html.parser")
    text = " ".join(doc.get_text(" ", strip=True).split())
    months = re.findall(r"\bthe ([a-z]+ 20\d{2}) Survey of Consumer Expectations\b", text, re.I)
    if len(months) != 1 or len(_SCE_QUESTION.findall(text)) != 1:
        return None
    try:
        reference = datetime.strptime(months[0], "%B %Y").date()
        if published is not None:
            printed = doc.select(".ts-contact-info")
            if printed:
                if len(printed) != 1:
                    return None
                label = " ".join(printed[0].stripped_strings)
                if datetime.strptime(label, "%B %d, %Y").date() != published:
                    return None
            expected = (published.replace(day=1) - timedelta(days=1)).replace(day=1)
            if reference != expected:
                return None
    except ValueError:
        return None
    # Read only within a single paragraph or list item, including inline emphasis.
    blocks = ("p", "li", "div")
    entries = doc.find_all(blocks) or [doc]
    match = None
    for item in entries:
        if item.find(blocks):
            continue
        line = " ".join(item.get_text(" ", strip=True).split())
        question = _SCE_QUESTION.search(line)
        if question:
            # The question normally starts the bullet. If it shares a paragraph
            # with the announcement, do not discard a preceding population limit.
            if not re.fullmatch(
                r"(?:(?:(?:The Federal Reserve Bank of New York|The New York Fed) (?:today )?released |Results from )?"
                rf"the {re.escape(months[0])} Survey of Consumer Expectations\. )?The ",
                line[:question.start()], re.I,
            ):
                return None
            match = _SCE_VALUE.match(line, question.end())
            break
    if not match or not _sce_comparison(match.string[match.end():]):
        return None
    for field in ("change_month", "stable_month", "value_month"):
        if match[field] and match[field].casefold() != reference.strftime("%B").casefold():
            return None
    value = _number(match["value"])
    return (reference, value) if value is not None and 0 <= value <= 100 else None


def fetch_nyfed_sce(observed_on: date, *, collected_at: datetime | None, timeout: float, http_get: Callable[..., Any]) -> dict[str, Any] | None:
    """Fallback household-expectations evidence when AAII is unavailable.

    It is intentionally labelled household evidence, never retail-investor
    evidence. Discovery uses the official SCE page's current release links.
    """
    index = _get(http_get, NYFED_SCE_URL, timeout)
    if index is None:
        return None
    for release_date, url in _sce_release_candidates(index.text, observed_on):
        response = _get(http_get, url, timeout)
        parsed = parse_nyfed_sce_release(getattr(response, "text", ""), published=release_date)
        if parsed is None:
            continue
        reference_month, probability = parsed
        receipt = _utc(collected_at)
        return {
            "kind": "survey", "source": "New York Fed SCE", "url": url,
            "source_date": reference_month.isoformat(), "collected_at": receipt.isoformat().replace("+00:00", "Z"),
            "population": "U.S. household heads in the Survey of Consumer Expectations panel",
            "measurement": "mean subjective probability that U.S. stock prices rise over 12 months; household opinion, not retail-investor coverage",
            "facts": {"mean_stock_prices_higher_12m_pct": probability, "release_date": release_date.isoformat()},
        }
    return None


def _jpx_workbook_url(html: str, observed_on: date) -> tuple[str, date, date] | None:
    attachment = re.compile(
        r"/(?:english/)?markets/statistics-equities/investor-type/[a-z0-9]+-att/stock_1_w_(20\d{6})_(20\d{6})\.xlsx"
    )
    choices: list[tuple[date, date, str]] = []
    for anchor in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        path = anchor["href"]
        match = attachment.fullmatch(path)
        if not match:
            continue
        start_raw, end_raw = match.groups()
        try:
            start, end = datetime.strptime(start_raw, "%Y%m%d").date(), datetime.strptime(end_raw, "%Y%m%d").date()
        except ValueError:
            continue
        if start <= end <= observed_on and (observed_on - end).days <= MAX_WEEKLY_AGE_DAYS:
            choices.append((end, start, path))
    if not choices:
        return None
    end, start, path = max(choices)
    return "https://www.jpx.co.jp" + path, start, end


def _jpx_individual_cash_net(workbook: bytes) -> int | None:
    try:
        frame = pd.read_excel(BytesIO(workbook), header=None, engine="openpyxl")
    except (ImportError, OSError, ValueError, TypeError, zipfile.BadZipFile):
        return None
    if frame.shape[0] < 8 or frame.shape[1] < 14:
        return None
    headers = {(3, 11): "Individuals", (4, 11): "Cash", (6, 11): "Sales", (6, 12): "Purchases", (6, 13): "Balance"}
    if any(str(frame.iat[row, column]).split()[-1:] != [label] for (row, column), label in headers.items()):
        return None
    if not re.search(r"\b1,000\s+yen\b", str(frame.iat[6, 2]), re.IGNORECASE):
        return None
    market = ""
    for index in range(7, len(frame)):
        candidate_market = frame.iat[index, 1]
        if isinstance(candidate_market, str) and candidate_market.strip():
            market = candidate_market
        unit = " ".join(str(frame.iat[index, 2]).split())
        if market.strip().endswith("TSE Prime Market") and unit in {"金額 Value", "Value"}:
            amounts = [_number(str(value)) for value in frame.iloc[index, 11:14]]
            if any(amount is None or not amount.is_integer() for amount in amounts):
                return None
            sales, purchases, balance = map(int, amounts)
            return balance if min(sales, purchases) >= 0 and balance == purchases - sales else None
    return None


def fetch_jpx(observed_on: date, *, collected_at: datetime | None, timeout: float, http_get: Callable[..., Any]) -> dict[str, Any] | None:
    """Return official JPX individual cash-flow behavior, never an opinion proxy."""
    index = _get(http_get, JPX_WEEKLY_URL, timeout)
    selected = _jpx_workbook_url(getattr(index, "text", ""), observed_on) if index is not None else None
    if selected is None:
        return None
    url, start, end = selected
    workbook = _get(http_get, url, timeout)
    content = getattr(workbook, "content", b"") if workbook is not None else b""
    final_url = getattr(workbook, "url", url) if workbook is not None else ""
    # The selected link is an official JPX attachment; reject redirect and
    # unexpectedly large/non-xlsx responses before handing bytes to pandas.
    if final_url != url or not isinstance(content, bytes) or len(content) > 2_000_000 or not content.startswith(b"PK"):
        return None
    net = _jpx_individual_cash_net(content)
    if net is None:
        return None
    receipt = _utc(collected_at)
    return {
        "kind": "behavior", "source": "JPX", "url": url,
        "source_date": end.isoformat(), "collected_at": receipt.isoformat().replace("+00:00", "Z"),
        "population": "individual investors trading TSE Prime cash equities",
        "measurement": "weekly net purchases, cash market; JPY thousand", "facts": {
            "individual_cash_net_purchases_jpy_thousand": net,
            "period_start": start.isoformat(), "period_end": end.isoformat(), "market": "TSE Prime Market",
        },
    }


def _response_html(response: Any) -> bytes | str:
    # Some publishers declare a legacy encoding in the HTML rather than in HTTP.
    return getattr(response, "content", None) or getattr(response, "text", "")


def _gallup_reports(html: bytes | str) -> list[str]:
    choices = []
    for link in BeautifulSoup(html, "html.parser").select("span.t02 a[onclick]"):
        title = link.get_text(" ", strip=True)
        match = re.fullmatch(r"fn_viewContents\('([1-9]\d{0,6})'\);\s*return false;", link["onclick"])
        if match and "주가지수 전망" in title and "손익" in title:
            choices.append(f"{GALLUP_ORIGIN}{GALLUP_REPORT_PATH}?seqNo={match.group(1)}")
    return choices[:3]


def parse_gallup_retail_report(html: bytes | str) -> tuple[date, dict[str, int]] | None:
    text = " ".join(BeautifulSoup(html, "html.parser").get_text(" ", strip=True).split())
    if "한국갤럽 데일리 오피니언" not in text or "국내 주식/ETF" not in text:
        return None
    published = re.search(r"(20\d{2})년\s*(\d{1,2})월\s*(\d{1,2})일\([^)]*\)\s*공개", text)
    investor_row = re.search(
        r"국내 주식 투자자\s*([\d,]+)명에게 올해 손익 여부를 물은 결과,\s*"
        r"(\d{1,3})%가 '손해 봤다/손실권'이라고 답했다\.\s*"
        r"'이익 봤다/수익권'\s*(\d{1,3})%,\s*'이익도 손해도 안 봤다'\s*(\d{1,3})%",
        text,
    )
    if not published or not investor_row:
        return None
    try:
        reported = date(*map(int, published.groups()))
    except ValueError:
        return None
    sample = int(investor_row[1].replace(",", ""))
    loss, gain, even = map(int, investor_row.groups()[1:])
    if not 0 < sample < 100_000 or not 99 <= loss + gain + even <= 101 or max(loss, gain, even) > 100:
        return None
    return reported, {"investor_sample": sample, "loss_pct": loss, "gain_pct": gain, "even_pct": even}


def fetch_gallup_retail(observed_on: date, *, collected_at: datetime | None, timeout: float, http_get: Callable[..., Any]) -> dict[str, Any] | None:
    for url in _gallup_reports(_response_html(_get(http_get, GALLUP_REPORTS, timeout))):
        parsed = parse_gallup_retail_report(_response_html(_get(http_get, url, timeout)))
        if parsed is None:
            continue
        reported, facts = parsed
        if 0 <= (observed_on - reported).days <= MAX_GALLUP_RELEASE_AGE_DAYS:
            return {
                "kind": "survey", "source": "Gallup Korea", "url": url, "source_date": reported.isoformat(),
                "collected_at": _utc(collected_at).isoformat().replace("+00:00", "Z"),
                "population": "Korean respondents who traded or held domestic shares or ETFs this year",
                "measurement": "self-reported year-to-date gains, losses or break-even", "facts": facts,
            }
    return None


def parse_amf_equity_release(html: bytes | str) -> tuple[date, dict[str, int]] | None:
    page = BeautifulSoup(html, "html.parser")
    heading = page.select_one("main h1")
    main = page.select_one("main")
    if not heading or not main or "retail investors on the markets" not in heading.get_text(" ", strip=True).lower():
        return None
    text = " ".join(main.get_text(" ", strip=True).split())
    published = re.search(r"\b(\d{1,2} [A-Z][a-z]+ 20\d{2})\b.*?The increase in the number of equity investors", text)
    count = re.search(
        r"In each of the first two quarters of (20\d{2}), nearly (\d+(?:\.\d+)?) million retail investors "
        r"bought or sold shares listed in the European Union from investment service providers established in France or "
        r"the European Union\. This figure, up (\d{1,3})% compared to the second half of (20\d{2})",
        text,
    )
    if not published or not count:
        return None
    try:
        reported = datetime.strptime(published[1], "%d %B %Y").date()
    except ValueError:
        return None
    year, previous_year = int(count[1]), int(count[4])
    investors, change = round(float(count[2]) * 1_000_000), int(count[3])
    if reported.year != year or reported.month <= 6 or previous_year != year - 1 or not 0 < investors < 100_000_000:
        return None
    return reported, {"period_year": year, "quarterly_equity_investors_approx": investors, "half_year_change_pct": change}


def fetch_amf_equities(observed_on: date, *, collected_at: datetime | None, timeout: float, http_get: Callable[..., Any]) -> dict[str, Any] | None:
    parsed = parse_amf_equity_release(_response_html(_get(http_get, AMF_EQUITY_RELEASE, timeout)))
    if parsed is None:
        return None
    reported, facts = parsed
    if not 0 <= (observed_on - reported).days <= MAX_AMF_RELEASE_AGE_DAYS:
        return None
    return {
        "kind": "behavior", "source": "France AMF", "url": AMF_EQUITY_RELEASE, "source_date": reported.isoformat(),
        "collected_at": _utc(collected_at).isoformat().replace("+00:00", "Z"),
        "population": "retail equity investors represented by France AMF transaction reporting",
        "measurement": "approximate retail investors trading EU-listed shares in each first-half quarter",
        "facts": facts,
    }


def collect_retail_evidence(
    observations: Mapping[str, Mapping[str, Any]], *, now: datetime | None = None,
    previous: Mapping[str, Mapping[str, Any]] | None = None, timeout: float = 15.0,
    http_get: Callable[..., Any] = requests.get,
) -> dict[str, dict[str, Any]]:
    """Collect validated direct evidence keyed by market; unsupported rows are omitted."""
    from src.retail_commentary import verify_evidence

    collected_at = _utc(now) if now is not None else None
    result = {}
    for market, fetch in (
        ("us", fetch_aaii), ("jp", fetch_jpx), ("kr", fetch_gallup_retail), ("eu", fetch_amf_equities),
    ):
        observed = _observed_on(observations, market)
        if observed is None:
            continue
        row = fetch(observed, collected_at=collected_at, timeout=timeout, http_get=http_get)
        prior = verify_evidence(market, (previous or {}).get(market), observations[market], _utc(now))
        if market == "us" and row is None and (not prior or prior["source"] != "AAII"):
            row = fetch_nyfed_sce(observed, collected_at=collected_at, timeout=timeout, http_get=http_get)
        if prior and (row is None or prior["source"] == row["source"] and prior["source_date"] > row["source_date"]):
            row = prior
        if row:
            result[market] = row
    return result
