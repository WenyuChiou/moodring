"""Only accept a completed Taiwan session, even when the feeds publish at different times."""
from collections import Counter
from datetime import date, datetime, timezone
import json

import pytest

from scripts import collect_investors as ci
from src import behavior

MONDAY = date(2026, 12, 28)  # Friday 25th was closed
CLOCK = datetime(2026, 12, 28, 13, tzinfo=timezone.utc)
REPORT = "https://openapi.taifex.com.tw/v1/DailyMarketReportOpt"
EXCEL = "https://www.taifex.com.tw/cht/3/pcRatioExcel"
DAILY = ("https://api.finmindtrade.com/api/v4/data?dataset=TaiwanOptionDaily"
         "&data_id=TXO&start_date=2026-12-28&end_date=2026-12-28")


def encode(obj):
    return json.dumps(obj).encode()


def ratios(day="20261224"):
    return {"Date": day, "PutVolume": "1", "CallVolume": "2", "PutCallVolumeRatio%": "50",
            "PutOI": "1", "CallOI": "1", "PutCallOIRatio%": "100"}


def excel(*rows):
    columns = ["日期", "賣權成交量", "買權成交量", "買賣權成交量比率%",
               "賣權未平倉量", "買權未平倉量", "買賣權未平倉量比率%"]
    head = "".join(f"<th>{name}</th>" for name in columns)
    body = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return f"<h1>臺指選擇權Put/Call比</h1><table><tr>{head}</tr>{body}</table>".encode()


TOTALS = ["2026/12/28", "1,500", "1,000", "150.00", "250", "750", "33.33"]


@pytest.fixture
def feeds():
    rows = [dict(date=str(MONDAY), option_id="TXO", contract_date="202701", strike_price=strike,
                 trading_session=session, call_put=side, volume=3 if side == "put" else 2,
                 open_interest=(1 if side == "put" else 3) if session == "position" else 0)
            for session in ("after_market", "position") for strike in range(30000, 42500, 50)
            for side in ("put", "call")]
    prior = [{"Date": "20261224", "Contract": "TXO", "TradingSession": "一般",
              "ContractMonth(Week)": "202701", "StrikePrice": "35000", "CallPut": side,
              "Volume": "2", "OpenInterest": "1"} for side in ("買權", "賣權")]
    return {behavior.PC: encode([ratios()]), DAILY: encode(dict(status=200, data=rows)),
            REPORT: encode(prior), EXCEL: excel(TOTALS)}


def test_lagging_openapi_uses_one_crosschecked_receipt_for_both_gauges(monkeypatch, feeds):
    monkeypatch.setattr(ci, "KEYS", ("tw-options", "tw-puts"))
    calls = Counter()

    def fetch(url):
        calls[url] += 1
        return feeds[url]

    ledger = {}
    health = ci.refresh(ledger, fetch, lambda: CLOCK)
    assert calls == Counter({url: 1 for url in feeds})
    for key, value in zip(ci.KEYS, [60., 35.], strict=True):
        assert health[key]["status"] == "current"
        assert health[key]["fallback"] == "TAIFEX HTML"
        row, = ledger[key][str(MONDAY)]
        assert row["value"] == value and row["received_at"] == CLOCK.isoformat()
        assert [item["url"] for item in row["receipts"]] == list(feeds)
    again = ci.refresh(ledger, fetch, lambda: CLOCK.replace(hour=14))
    for key in ci.KEYS:
        assert again[key]["event"] == "unchanged"
        assert ledger[key][str(MONDAY)][0]["received_at"] == CLOCK.isoformat()


@pytest.mark.parametrize("replacement", [
    excel(["2026/12/28", "3000", "2000", "150", "250", "750", "33.33"]),
    excel(["2026/12/28", "1500", "1000", "150", "500", "1500", "33.33"]),
    excel(["2026/12/28", "1500", "1000", "149", "250", "750", "33.33"]),
    excel(["2026/12/28", "1500", "1000", "150", "250", "750", "33"]),
    excel(TOTALS[:-1]), excel(TOTALS, TOTALS), excel(["2026/12/24", *TOTALS[1:]]),
    excel(TOTALS, ["2026/12/29", *TOTALS[1:]]),
    excel(TOTALS).replace("臺指".encode(), "電子".encode()),
    excel(TOTALS).replace("賣權成交量".encode(), "買權成交量".encode()),
], ids=["volume", "interest", "volume_ratio", "oi_ratio", "width", "duplicate", "stale",
        "future", "product", "columns"])
def test_ratios_alone_or_wrong_report_are_not_enough(feeds, replacement):
    feeds[EXCEL] = replacement
    for key in ("tw-options", "tw-puts"):
        with pytest.raises(ValueError):
            ci.read_one(key, MONDAY, feeds.__getitem__)


@pytest.mark.parametrize("dates", [
    (), ("20261223",), ("20261225",), ("20261229",),
    ("20261224", "20261228"), ("20261228", "20261228"),
])
def test_current_conflict_or_unrecognized_report_cannot_be_overridden(feeds, dates):
    pair = json.loads(feeds[REPORT])
    feeds[REPORT] = encode([dict(pair[i], Date=day) for i, day in enumerate(dates)])
    del feeds[EXCEL]  # No HTML rescue when a current report is inconsistent.
    with pytest.raises(ValueError):
        behavior.option_backup(feeds.__getitem__, MONDAY)


@pytest.mark.parametrize("row", [ratios("20261229"), dict(ratios(), PutVolume="99")])
def test_invalid_primary_is_not_a_lag(feeds, row):
    feeds[behavior.PC] = encode([row])
    for key in ("tw-options", "tw-puts"):
        with pytest.raises(ValueError):
            ci.read_one(key, MONDAY, feeds.__getitem__)


@pytest.mark.parametrize("key", ["tw-options", "tw-puts", "tw-position", "tw-flow"])
def test_before_collection_cutoff_uses_only_last_complete_session(monkeypatch, key):
    monkeypatch.setattr(ci, "KEYS", (key,))
    seen = []

    def read(_, asof, fetch):
        seen.append(asof)
        return dict(period="2026-12-24", value=1., receipts=[])

    monkeypatch.setattr(ci, "read_one", read)
    check = ci.refresh({}, clock=lambda: CLOCK.replace(hour=3))
    assert seen == [date(2026, 12, 27)]
    assert check[key]["status"] == "current"


@pytest.mark.parametrize("key", ["tw-position", "tw-flow"])
def test_unpublished_day_keeps_prior_receipt_but_does_not_claim_current(monkeypatch, key):
    monkeypatch.setattr(ci, "KEYS", (key,))
    prior = "2026-12-24"

    def fetch(url):
        if "twse.com.tw" in url:
            return encode({"stat": "no data"})
        row = (dict(name="MarginPurchaseMoney", TodayBalance=123) if key == "tw-position" else
               dict(name="Foreign_Investor", buy=125, sell=2))
        return encode(dict(status=200, data=[dict(row, date=prior)]))

    original = ci.read_one(key, date(2026, 12, 27), fetch)
    assert original["period"] == prior and original["value"] == 123
    ledger = {}
    ci.retain(ledger, key, original, CLOCK.replace(day=24))
    saved = encode(ledger)
    checks = ci.refresh(ledger, fetch, lambda: CLOCK)
    assert checks[key]["status"] == checks[key]["event"] == "failed"
    assert checks[key]["period"] == prior and encode(ledger) == saved


@pytest.mark.parametrize("key", ["tw-position", "tw-flow"])
def test_bad_session_or_conflicting_official_counts_block_secondary(key):
    def fetch(url):
        if "twse.com.tw" in url:
            return encode({"stat": "OK", "date": "20261228",
                           "tables": [{"data": [["融資金額(仟元)", 1, 2, 3, 4, -1]]}],
                           "data": [["外資及陸資(不含外資自營商)", 100, 20, 160]]})
        row = (dict(name="MarginPurchaseMoney", TodayBalance=123) if key == "tw-position" else
               dict(name="Foreign_Investor", buy=125, sell=2))
        return encode(dict(status=200, data=[dict(row, date=str(MONDAY))]))

    with pytest.raises(ValueError):
        ci.read_one(key, MONDAY, fetch)


def test_invalid_count_separator_must_not_reconcile(feeds):
    feeds[EXCEL] = excel(TOTALS).replace(b"1,500", b"15,00")
    with pytest.raises(ValueError):
        behavior.option_backup(feeds.__getitem__, MONDAY)


def test_shifted_friday_expiry_adds_volume_but_no_closing_interest(feeds):
    data = json.loads(feeds[DAILY])
    pair = [dict(r, contract_date="202612F4", open_interest=80) for r in data["data"][-2:]]
    data["data"].extend(pair)
    feeds[DAILY] = encode(data)
    feeds[EXCEL] = excel(["2026/12/28", "1503", "1002", "150", "250", "750", "33.33"])
    assert behavior.option_backup(feeds.__getitem__, MONDAY) == (60., 35.)
    feeds[EXCEL] = excel(TOTALS)
    with pytest.raises(ValueError):
        behavior.option_backup(feeds.__getitem__, MONDAY)
