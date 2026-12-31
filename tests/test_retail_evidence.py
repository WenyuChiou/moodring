from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from src import retail_evidence
from src.retail_commentary import build_commentaries


AAII_HTML = """
<main>AAII Sentiment Survey Week ending December 2, 2026. The six-month outlook:
Bullish 37.5% Neutral 26.0% Bearish 36.5%</main>
"""
SCE_HTML = """<p>The Federal Reserve Bank of New York today released the October 2026
Survey of Consumer Expectations. The mean perceived probability that U.S. stock prices
will be higher 12 months from&nbsp; now decreased by 0.2 percentage point to 40.0%.</p>"""
GALLUP_HTML = """<html><meta charset="euc-kr"><body>
한국갤럽 데일리 오피니언 국내 주식/ETF
2026년 11월 27일(금) 공개
정당 지지도 37%
국내 주식 투자자 489명에게 올해 손익 여부를 물은 결과, 69%가 '손해 봤다/손실권'이라고 답했다.
'이익 봤다/수익권' 20%, '이익도 손해도 안 봤다' 11%
</body></html>"""
AMF_HTML = """<main><h1>Retail investors on the markets</h1>
<time>23 September 2026</time>
<h2>The increase in the number of equity investors</h2>
<p>In each of the first two quarters of 2026, nearly 1.2 million retail investors bought or sold
shares listed in the European Union from investment service providers established in France or the European
Union. This figure, up 14% compared to the second half of 2025.</p>
</main>"""


def test_parse_aaii_keeps_real_survey_fields_and_date():
    parsed = retail_evidence.parse_aaii_survey(AAII_HTML)
    assert parsed is not None
    source_date, facts = parsed
    assert source_date.isoformat() == "2026-12-02"
    assert facts == {"bullish_pct": 37.5, "neutral_pct": 26.0, "bearish_pct": 36.5}


def test_aaii_block_or_invalid_percentages_fail_closed():
    assert retail_evidence.parse_aaii_survey("<html>request blocked</html>") is None
    assert retail_evidence.parse_aaii_survey("As of December 2, 2026 Bullish 80% Neutral 80% Bearish 80%") is None


def test_collect_omits_blocked_aaii_and_unsupported_markets():
    def blocked(*_args, **_kwargs):
        return SimpleNamespace(status_code=403, text="blocked")

    result = retail_evidence.collect_retail_evidence(
        {"us": {"observed_date": "2026-12-03"}, "kr": {"observed_date": "2026-12-03"}},
        now=datetime(2026, 12, 3, tzinfo=timezone.utc), http_get=blocked,
    )
    assert result == {}


def test_collect_aaii_preserves_provenance_and_rejects_stale_source():
    def response(*_args, **_kwargs):
        return SimpleNamespace(status_code=200, text=AAII_HTML)

    result = retail_evidence.collect_retail_evidence(
        {"us": {"observed_date": "2026-12-03"}}, now=datetime(2026, 12, 3, 10, tzinfo=timezone.utc), http_get=response,
    )
    row = result["us"]
    assert row["kind"] == "survey" and row["source"] == "AAII"
    assert row["url"] == retail_evidence.AAII_URL and row["source_date"] == "2026-12-02"
    assert row["population"].startswith("AAII members")
    assert row["measurement"] == "six-month stock-market outlook opinion"
    assert "us" not in retail_evidence.collect_retail_evidence(
        {"us": {"observed_date": "2026-12-20"}}, now=datetime(2026, 12, 20, tzinfo=timezone.utc), http_get=response,
    )


def test_jpx_selector_uses_latest_week_that_was_available_by_observation():
    html = '''<a href="/english/markets/statistics-equities/investor-type/abc1-att/stock_1_w_20261116_20261120.xlsx">x</a>
    <a href="/english/markets/statistics-equities/investor-type/abc1-att/stock_1_w_20261123_20261127.xlsx">x</a>
    <a href="@other.example/stock_1_w_20261130_20261201.xlsx">Ignore</a>'''
    selected = retail_evidence._jpx_workbook_url(html, datetime(2026, 12, 1, tzinfo=timezone.utc).date())
    assert selected is not None
    url, start, end = selected
    assert url.endswith("stock_1_w_20261123_20261127.xlsx")
    assert start.isoformat() == "2026-11-23" and end.isoformat() == "2026-11-27"


def test_jpx_request_refuses_redirect_before_following_it():
    urls = []

    def redirect(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        urls.append(url)
        return SimpleNamespace(status_code=302, headers={"Location": "https://example.invalid"})

    assert retail_evidence.fetch_jpx(
        datetime(2026, 12, 1, tzinfo=timezone.utc).date(), collected_at=None, timeout=1, http_get=redirect,
    ) is None
    assert urls == [retail_evidence.JPX_WEEKLY_URL]


@pytest.mark.parametrize(("unit_header", "measure", "heading", "balance", "expected"), [
    ("Shares／Value 1,000 Shares／1,000 yen", "金額 Value", "Cash", 25, 25),
    ("Shares／Value 1,000 Shares／USD million", "金額 Value", "Cash", 25, None),
    ("Shares／Value 1,000 Shares／1,000 yen", "Value (USD million)", "Cash", 25, None),
    ("Shares／Value 1,000 Shares／1,000 yen", "Value", "Margin", 25, None),
    ("Shares／Value 1,000 Shares／1,000 yen", "Value", "Cash", 26, None),
])
def test_jpx_workbook_requires_cash_value_in_yen_and_reconciles_balance(unit_header, measure, heading, balance, expected):
    workbook = Workbook()
    sheet = workbook.active
    for cell, value in {
        "L4": "個人 Individuals", "L5": heading, "C7": unit_header,
        "L7": "売 Sales", "M7": "買 Purchases", "N7": "差引 Balance",
        "B8": "東証プライム\nTSE Prime Market", "C8": "株数 Shares", "C9": measure,
        "L9": 100, "M9": 125, "N9": balance,
    }.items():
        sheet[cell] = value
    raw = BytesIO()
    workbook.save(raw)
    assert retail_evidence._jpx_individual_cash_net(raw.getvalue()) == expected


@pytest.mark.parametrize("leader", [
    "The", "Results from the", "The bank released the",
])
@pytest.mark.parametrize("ending", [
    "remained unchanged at 42.3%.",
    "remained stable in October at 42.3%, compared with 41.0% in September.",
    "rose from 41.0% in September to 42.3% in October.",
    "decreased by 0.7 percentage point to 42.3%, from 43.0% in September.",
    "fell from its September level of 43.0% to 42.3%.",
])
def test_sce_parse_current_probability_only(leader, ending):
    text = (f"<p>{leader} October 2026 Survey of Consumer Expectations.</p>"
            "<li>The mean reported probability that U.S. stock prices will be higher "
            f"12 months from now (than they are today) {ending}</li>")
    period, value = retail_evidence.parse_nyfed_sce_release(text)
    assert period.isoformat() == "2026-10-01" and value == 42.3


@pytest.mark.parametrize("ending", [
    "increased. The probability of job loss fell to 10.2%.",
    "declined from 39.4%. Credit expectations deteriorated to 12.1%.",
    "rose while the trailing average fell to 11.2%.",
    "declined to 101.0%.",
    "decreased to 39.0% in September.",
    "remained stable in September at 39.0%.",
    "rose from 41.0% in September to 42.3% to 43.0%.",
    "rose to 42.0%-43.0%.",
    "declined to 38.9% among older respondents.",
    "declined to 38.9%, among older respondents.",
    "rose to 42.3%, or 37.5%.",
    "rose to 43.0% from 39.5% in Europe.",
    "increased from 39.5% in Canada to 43.0%.",
    "rose to 42.3%, then fell to 39.0% in October.",
    "rose to 42.3%, but only among respondents aged 50 or older.",
    "rose to 42.3%, from 41.0% in September, then fell to 39.0%.",
    "rose to 42.3%, up from 41.0% in September for households with low income.",
    "rose to 42.3%; it then dropped to 35.0%.",
    "rose to 42.3%, a figure limited to older households.",
    "rose to 42.3% from 40.1% in May, with a revised estimate of 39.0%.",
    "rose to 42.3% to 43.0%.",
    "</p><p>rose to 43.0%.",
    "rose to 39.0% in October 2025.",
    "rose to 42.0%. The mean perceived probability that U.S. stock prices "
    "will be higher 12 months from now fell to 39.0%.",
    "rose to 42.0%. The September 2026 Survey of Consumer Expectations.",
])
def test_sce_rejects_unrelated_or_conflicting_percentages(ending):
    article = SCE_HTML.split("decreased by")[0] + ending + "</p>"
    assert retail_evidence.parse_nyfed_sce_release(article) is None


@pytest.mark.parametrize("published,reference,accepted", [
    ("November 9, 2026", "October 2026", True),
    ("November 19, 2026", "October 2026", False),
    ("not a date", "October 2026", False),
    ("November 9, 2026", "November 2026", False),
    ("November 9, 2026", "December 2026", False),
])
def test_sce_release_and_survey_dates_must_agree(published, reference, accepted):
    article = f'<div class="ts-contact-info">{published}</div>' + SCE_HTML.replace("October 2026", reference)

    def response(url, **_kwargs):
        index = '<a href="/newsevents/news/research/2026/20261109">Release</a>'
        return SimpleNamespace(status_code=200, text=index if url == retail_evidence.NYFED_SCE_URL else article)

    stamp = datetime(2026, 11, 10, tzinfo=timezone.utc)
    row = retail_evidence.fetch_nyfed_sce(stamp.date(), collected_at=stamp, timeout=1, http_get=response)
    assert (row is not None) is accepted
    if row:
        assert row["facts"]["release_date"] == "2026-11-09"
        assert row["source_date"] == "2026-10-01"
        assert row["collected_at"] == "2026-11-10T00:00:00Z"


@pytest.mark.parametrize("qualifier", ["Among younger respondents, the", "For low-income households, the"])
def test_sce_refuses_subgroup_qualifier_before_the_question(qualifier):
    text = SCE_HTML.replace("The mean", qualifier + " mean")
    assert retail_evidence.parse_nyfed_sce_release(text) is None


@pytest.mark.parametrize("qualifier", [
    "The following figures cover respondents aged 60 and older.",
    "These results refer to homeowners only.",
])
def test_sce_does_not_drop_a_subgroup_sentence(qualifier):
    html = ("<p>The October 2026 Survey of Consumer Expectations.</p>"
            f"<li>{qualifier} The mean perceived probability that U.S. stock prices "
            "will be higher 12 months from now remained stable at 52%.</li>")
    assert retail_evidence.parse_nyfed_sce_release(html) is None


def test_sce_refuses_a_value_from_a_different_list_item():
    intro, question = SCE_HTML.split("The mean")
    question = "The mean" + question.split("decreased")[0]
    raw = f"{intro}</p><ul><li>{question}</li><li>increased to 43.0%.</li></ul>"
    assert retail_evidence.parse_nyfed_sce_release(raw) is None


def test_sce_fallback_is_explicitly_household_not_retail():
    def response(url, **_kwargs):
        if url == retail_evidence.NYFED_SCE_URL:
            return SimpleNamespace(status_code=200, text='<a href="/newsevents/news/research/2026/20261109">SCE</a>')
        if url.endswith("20261109"):
            return SimpleNamespace(status_code=200, text=SCE_HTML)
        return SimpleNamespace(status_code=404, text="not found")

    row = retail_evidence.fetch_nyfed_sce(
        datetime(2026, 12, 3, tzinfo=timezone.utc).date(),
        collected_at=datetime(2026, 12, 3, tzinfo=timezone.utc), timeout=1, http_get=response,
    )
    assert row is not None
    assert row["source"] == "New York Fed SCE"
    assert row["source_date"] == "2026-10-01"
    assert row["facts"]["mean_stock_prices_higher_12m_pct"] == 40.0
    assert "not retail-investor" in row["measurement"]


@pytest.mark.parametrize(("observed", "now_day", "uses_previous"), [
    ("2026-12-04", 4, True),
    ("2026-12-18", 18, False),
])
def test_collect_reuses_verified_aaii_until_source_week_expires(observed, now_day, uses_previous):
    captured = "2026-12-03T10:15:00Z"
    prior = {
        "source": "AAII", "kind": "survey", "url": retail_evidence.AAII_URL,
        "source_date": "2026-12-02", "collected_at": captured,
        "facts": {"bullish_pct": 37.5, "neutral_pct": 26., "bearish_pct": 36.5},
    }
    requests = []

    def blocked(url, **_kwargs):
        requests.append(url)
        return SimpleNamespace(status_code=503)

    rows = retail_evidence.collect_retail_evidence(
        {"us": {"status": "verified", "observed_date": observed}},
        now=datetime(2026, 12, now_day, 11, tzinfo=timezone.utc), previous={"us": prior}, http_get=blocked,
    )
    if uses_previous:
        assert rows["us"]["collected_at"] == captured and rows["us"]["facts"] == prior["facts"]
        assert requests == [retail_evidence.AAII_URL]
    else:
        assert rows == {}
        assert requests == [retail_evidence.AAII_URL, retail_evidence.NYFED_SCE_URL]


def test_gallup_uses_legacy_encoded_primary_report_and_investor_subsample():
    listing = """<span class="t02"><a onclick="fn_viewContents('1670'); return false;">
    국내 주가지수 전망, 올해 손익</a></span>"""

    def response(url, **_kwargs):
        html = listing if url == retail_evidence.GALLUP_REPORTS else GALLUP_HTML
        return SimpleNamespace(status_code=200, content=html.encode("euc-kr"), text="wrongly decoded")

    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    observations = {"kr": {"status": "verified", "observed_date": "2026-12-02"}}
    rows = retail_evidence.collect_retail_evidence(observations, now=now, http_get=response)
    assert rows["kr"]["facts"] == {"investor_sample": 489, "loss_pct": 69, "gain_pct": 20, "even_pct": 11}
    assert rows["kr"]["source_date"] == "2026-11-27"
    card = build_commentaries(rows, observations, now=now)["kr"]
    assert "489" in card["text_zh"] and "69%" in card["text_zh"] and "37%" not in card["text_zh"]
    assert card["evidence"][0]["visibility"] == "local_only"
    assert retail_evidence.parse_gallup_retail_report(GALLUP_HTML.replace("69%", "88%")) is None


def test_amf_keeps_quarter_and_french_scope_and_refuses_non_equities():
    def response(_url, **_kwargs):
        return SimpleNamespace(status_code=200, text=AMF_HTML)

    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    observations = {"eu": {"status": "verified", "observed_date": "2026-12-02"}}
    rows = retail_evidence.collect_retail_evidence(observations, now=now, http_get=response)
    assert rows["eu"]["source_date"] == "2026-09-23"
    assert rows["eu"]["facts"] == {"period_year": 2026, "quarterly_equity_investors_approx": 1_200_000, "half_year_change_pct": 14}
    card = build_commentaries(rows, observations, now=now)["eu"]
    assert "120 萬" in card["text_zh"] and "法國監管" in card["text_zh"]
    assert "©Autorité des marchés financiers" in card["text_en"]
    assert retail_evidence.parse_amf_equity_release(AMF_HTML.replace("shares listed", "ETFs listed")) is None
