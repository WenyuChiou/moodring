import base64
import hashlib
import json
from datetime import date, datetime, timezone

from src import market_context as context


FED_URL = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261125a.htm"
CBC_URL = "https://www.cbc.gov.tw/en/cp-448-192883-c5fa1-2.html"
TWSE_URL = "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date=20261125&selectType=ALL&response=json"


def fed_html() -> bytes:
    return b"""<html><body><h3>Federal Reserve issues FOMC statement</h3>
    <p>For release at 2:00 p.m. EST</p>
    <p>The Committee decided to maintain the target range for the federal funds rate.</p>
    </body></html>"""


def cbc_html() -> bytes:
    return b"""<html><body><h2>Monetary Policy Decision of the Board Meeting (2026 Q4)</h2>
    <p>Release Date: November 25, 2026</p>
    <p>The Board decided to keep the discount rate unchanged at 2%.</p>
    </body></html>"""


def margin_html(day: date, value: int) -> bytes:
    body = {
        "stat": "OK",
        "date": day.strftime("%Y%m%d"),
        "title": f"{day.year - 1911:03d}\u5e74{day.month:02d}\u6708{day.day:02d}\u65e5 \u4fe1\u7528\u4ea4\u6613\u7d71\u8a08",
        "tables": [{"data": [["\u878d\u8cc7\u91d1\u984d(\u4edf\u5143)", "1", "2", "3", "4", f"{value:,}"]]}],
    }
    return json.dumps(body, ensure_ascii=False).encode()


def source_record(day: str, value: int, observed: str) -> dict:
    raw = margin_html(date.fromisoformat(day), value)
    return context.parse_twse_margin(raw, TWSE_URL, datetime.fromisoformat(observed), date.fromisoformat(day))


def test_fed_parser_keeps_official_words_source_hash_and_timestamp():
    observed = datetime(2026, 11, 25, 19, 1, tzinfo=timezone.utc)
    record = context.parse_fed_statement(fed_html(), FED_URL, observed)
    assert record["published_at"] == "2026-11-25T19:00:00Z"
    assert record["description"] == "The Committee decided to maintain the target range for the federal funds rate."
    assert record["source_sha256"] == hashlib.sha256(fed_html()).hexdigest()
    assert base64.b64decode(record["source_b64"]) == fed_html()
    assert "author_note" not in record


def test_fetch_registers_receipt_after_download_instead_of_request_time(monkeypatch):
    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 25, 21, 5, tzinfo=timezone.utc)

    def fetch(url, **kwargs):
        if url == FED_URL:
            return fed_html(), url
        return f'<a href="{FED_URL}">Statement</a>'.encode(), url

    monkeypatch.setattr(context, "datetime", ReceiptClock)
    monkeypatch.setattr(context, "_fetch", fetch)
    started = datetime(2026, 11, 25, 20, 59, tzinfo=timezone.utc)
    result = context._fetch_official_records(started, {"us": {"status": "verified"}})
    assert result[0]["observed_at"] == "2026-11-25T21:05:00Z"
    assert context.assign_session(result[0],"us",now=ReceiptClock.now(),last_session=date(2026,11,25)) is None


def test_cbc_date_precision_is_distinct_from_receipt_availability():
    observed = datetime(2026, 11, 25, 10, 30, tzinfo=timezone.utc)
    record = context.parse_cbc_decision(cbc_html(), CBC_URL, observed)
    assert record["published_at"] == "2026-11-25"
    assert record["published_at_precision"] == "date"
    assert record["observed_at"] == "2026-11-25T10:30:00Z"
    assert record["published_at"] != record["observed_at"]


def test_event_before_close_uses_same_session_and_late_event_waits_for_next_close():
    record = context.parse_fed_statement(
        fed_html(), FED_URL, datetime(2026, 11, 25, 19, 1, tzinfo=timezone.utc)
    )
    assert context.assign_session(
        record, "us", now=datetime(2026, 11, 25, 22, tzinfo=timezone.utc), last_session=date(2026, 11, 25)
    ) == "2026-11-25"
    late = dict(record, observed_at="2026-11-25T22:01:00Z")
    assert context.assign_session(
        late, "us", now=datetime(2026, 11, 27, 19, tzinfo=timezone.utc), last_session=date(2026, 11, 27)
    ) == "2026-11-27"
    assert context.assign_session(
        late, "us", now=datetime(2026, 11, 26, 23, tzinfo=timezone.utc), last_session=date(2026, 11, 25)
    ) is None


def test_historical_first_sighting_is_not_misdated_as_a_new_event():
    stale = context.parse_fed_statement(
        fed_html(), FED_URL, datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
    )
    assert context.assign_session(
        stale, "us", now=datetime(2026, 12, 1, 23, tzinfo=timezone.utc), last_session=date(2026, 12, 1)
    ) is None


def test_official_link_and_fetch_boundaries_reject_same_path_on_other_host(monkeypatch):
    hostile = b'<a href="https://example.com/newsevents/pressreleases/monetary20261125a.htm">statement</a>'
    assert context._event_links(hostile, context.FED_INDEX.format(year=2026), context._FED_PAGE) == []
    called = False

    def request(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(context.requests, "get", request)
    try:
        context._fetch("https://example.com/newsevents/pressreleases/monetary20261125a.htm")
    except ValueError:
        pass
    else:
        raise AssertionError("non-official host was accepted")
    assert called is False


def test_margin_change_uses_exactly_five_exchange_session_steps():
    days = [stamp.date().isoformat() for stamp in context._session_schedule(
        "tw", date(2026, 11, 18), date(2026, 11, 25)
    ).index]
    assert len(days) == 6
    records = [source_record(day, 1000 + index * 20, "2026-11-25T10:30:00+00:00") for index, day in enumerate(days)]
    result = context.compute_tw_margin_behavior(
        records, days[-1], cutoff=datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
    )
    assert result["source_session_date"] == days[-1]
    assert result["value"] == 1100
    assert result["change_5_sessions"] == 10.0
    assert result["unit"] == "NT$ thousand"
    assert context.compute_tw_margin_behavior(
        records[1:], days[-1], cutoff=datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
    ) is None


def test_collect_is_nonblocking_deduplicates_and_excludes_unverified(tmp_path, monkeypatch):
    event = context.parse_fed_statement(
        fed_html(), FED_URL, datetime(2026, 11, 25, 19, 1, tzinfo=timezone.utc)
    )
    calls = iter([[event], []])
    monkeypatch.setattr(context, "_fetch_official_records", lambda now, observations: next(calls))
    observations = {
        "us": {"status": "verified", "observed_date": "2026-11-25", "score": 55},
        "tw": {"status": "unverified", "observed_date": "2026-11-25", "score": 44},
    }
    first = context.collect_context(tmp_path, observations, now=datetime(2026, 11, 25, 22, tzinfo=timezone.utc))
    second = context.collect_context(tmp_path, observations, now=datetime(2026, 11, 25, 22, tzinfo=timezone.utc))
    assert first == second
    assert first["events"]["us"]["session_date"] == "2026-11-25"
    assert first["events"]["tw"] is None
    ledger = json.loads((tmp_path / context.LEDGER_NAME).read_text(encoding="utf-8"))
    assert len(ledger["records"]) == 1


def test_collect_exposes_post_close_margin_at_real_receipt_time(tmp_path, monkeypatch):
    days = [stamp.date().isoformat() for stamp in context._session_schedule(
        "tw", date(2026, 11, 18), date(2026, 11, 25)
    ).index]
    records = [source_record(day, 1000 + index * 20, "2026-11-25T10:30:00+00:00") for index, day in enumerate(days)]
    monkeypatch.setattr(context, "_fetch_official_records", lambda now, observations: records)
    result = context.collect_context(
        tmp_path,
        {"tw": {"status": "verified", "observed_date": days[-1], "score": 40}},
        now=datetime(2026, 11, 25, 11, tzinfo=timezone.utc),
    )
    assert result["behavior"]["tw"]["available_at"] == "2026-11-25T10:30:00Z"
    assert result["behavior"]["tw"]["session_date"] == days[-1]
    assert result["behavior"]["tw"]["change_5_sessions"] == 10.0


def test_source_failure_keeps_eligible_private_ledger_fact(tmp_path, monkeypatch):
    event = context.parse_cbc_decision(
        cbc_html(), CBC_URL, datetime(2026, 11, 25, 10, 30, tzinfo=timezone.utc)
    )
    monkeypatch.setattr(context, "_fetch_official_records", lambda now, observations: [event])
    observations = {"tw": {"status": "closed", "observed_date": "2026-11-26", "score": 40}}
    first = context.collect_context(tmp_path, observations, now=datetime(2026, 11, 26, 12, tzinfo=timezone.utc))
    monkeypatch.setattr(context, "_fetch_official_records", lambda now, observations: [])
    second = context.collect_context(tmp_path, observations, now=datetime(2026, 11, 26, 12, tzinfo=timezone.utc))
    assert first == second
    assert second["events"]["tw"]["published_at_precision"] == "date"
