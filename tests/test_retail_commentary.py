import json

import pytest
import requests

from src import retail_commentary as commentary


AS_OF = "2026-12-02T22:00:00Z"


@pytest.fixture
def inputs(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_NIM_MODEL", raising=False)
    evidence = {
        "tw": {
            "source": "TWSE", "kind": "proxy", "source_date": "2026-12-02",
            "collected_at": "2026-12-02T15:00:00Z",
            "url": "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date=20261202&response=json",
            "facts": {"margin_balance_twd_thousand": 434_179_602, "margin_change_5_sessions_pct": 0.01},
        },
        "us": {
            "source": "AAII", "kind": "survey", "source_date": "2026-11-25",
            "collected_at": "2026-11-26T18:00:00Z", "url": "https://www.aaii.com/sentimentsurvey",
            "facts": {"bullish_pct": 37.1, "neutral_pct": 17.5, "bearish_pct": 45.4},
        },
    }
    observations = {
        market: {"status": "verified", "observed_date": "2026-12-02", "available_at": available}
        for market, available in (("tw", "2026-12-02T13:00:00Z"), ("us", "2026-12-02T21:05:00Z"))
    }
    return evidence, observations


def test_verified_local_templates_report_different_measures(inputs, monkeypatch):
    monkeypatch.setattr(commentary.requests, "post", lambda *a, **k: pytest.fail("unexpected NVIDIA call"))
    evidence, observations = inputs
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert set(report) == {"us", "tw", "jp", "kr", "eu"}
    assert "會員" in report["us"]["text_zh"] and "六個月" in report["us"]["text_zh"]
    assert "37.1% were bullish" in report["us"]["text_en"] and "opt in" in report["us"]["text_en"]
    assert "-8.3 個百分點" in report["us"]["text_zh"]
    assert report["us"]["evidence"][0]["source_date"] == "2026-11-25"
    assert report["tw"]["text_zh"].startswith("上市股票融資餘額為新台幣 4,341.80 億元")
    assert "NT$434.18 billion" in report["tw"]["text_en"]
    assert "rose 0.01%" in report["tw"]["text_en"] and "borrowing activity" in report["tw"]["text_en"]
    assert report["tw"]["evidence"][0]["kind"] == "proxy"
    assert all(report[market]["method"] == "source_template" for market in report)
    assert all(report[market]["evidence"] == [] for market in ("jp", "kr", "eu"))


@pytest.mark.parametrize("market,changes", [
    ("us", {"url": "https://www.aaii.com.example.invalid/sentimentsurvey"}),
    ("us", {"source_date": "2026-11-01"}),
    ("us", {"source_date": "2026-11-26", "collected_at": "2026-11-26T18:00:00Z"}),
    ("us", {"facts": {"bullish_pct": 90, "neutral_pct": float("nan"), "bearish_pct": 15}}),
    ("tw", {"collected_at": "2026-12-03T00:00:00Z"}),
    ("tw", {"collected_at": "2026-12-02T07:00:00"}),
    ("tw", {"source_date": "2026-12-01"}),
    ("tw", {"url": "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date=20261201"}),
    ("tw", {"facts": {"margin_balance_twd_thousand": True}}),
])
def test_ineligible_evidence_cannot_be_presented(inputs, market, changes):
    evidence, observations = inputs
    evidence[market].update(changes)
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report[market]["evidence"] == []
    assert "No verified local retail-investor evidence" in report[market]["text_en"]


def test_closed_observation_can_carry_dated_evidence_but_stale_or_unverified_cannot(inputs):
    evidence, observations = inputs
    observation = observations["tw"]
    observation.update(status="closed", closed_date="2026-12-03", next_due_at="2026-12-04T10:00:00Z")
    report = commentary.build_commentaries(evidence, observations, now="2026-12-03T22:00:00Z")
    assert report["tw"]["evidence"][0]["source_date"] == "2026-12-02"
    report = commentary.build_commentaries(evidence, observations, now="2026-12-04T22:00:00Z")
    assert report["tw"]["evidence"] == []
    observation.update(status="unverified")
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report["tw"]["evidence"] == []


def test_invalid_optional_change_does_not_remove_verified_balance(inputs):
    evidence, observations = inputs
    evidence["tw"]["facts"]["margin_change_5_sessions_pct"] = float("inf")
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert "NT$434.18 billion" in report["tw"]["text_en"]
    assert "five trading sessions" not in report["tw"]["text_en"]


@pytest.mark.parametrize("change,zh,en", [
    (-0.44, "減少 0.44%", "fell 0.44%"),
    (-0.003, "減少不到 0.01%", "fell less than 0.01%"),
    (0, "持平", "unchanged"),
    (1.07, "增加 1.07%", "rose 1.07%"),
])
def test_margin_summary_keeps_the_direction_period_and_scope(inputs, change, zh, en):
    evidence, observations = inputs
    evidence["tw"]["facts"]["margin_change_5_sessions_pct"] = change
    brief = commentary.build_commentaries(evidence, observations, now=AS_OF)["tw"]
    assert zh in brief["text_zh"] and en in brief["text_en"]
    assert "五個交易日" in brief["text_zh"] and "five trading sessions" in brief["text_en"]
    assert "全體散戶" in brief["text_zh"] and "borrowing activity" in brief["text_en"]
    assert brief["text_zh"].count("融資餘額") == 1


def test_periodic_source_keeps_its_date_through_quote_outage_and_then_expires(inputs):
    evidence, observations = inputs
    observations["us"]["next_due_at"] = "2026-12-02T21:30:00Z"
    brief = commentary.build_commentaries(evidence, observations, now=AS_OF)["us"]
    assert brief["evidence"][0]["source_date"] == "2026-11-25"
    old = commentary.build_commentaries(evidence, observations, now="2026-12-16T12:00:00Z")["us"]
    assert old["evidence"] == []


def test_us_household_observation_reports_mean_probability_and_publication_time(inputs):
    evidence, observations = inputs
    evidence["us"] = {
        "source": "New York Fed SCE", "kind": "survey", "source_date": "2026-10-01",
        "collected_at": "2026-12-02T18:00:00Z",
        "url": "https://www.newyorkfed.org/newsevents/news/research/2026/20261109",
        "facts": {"mean_stock_prices_higher_12m_pct": 40.0, "release_date": "2026-11-09"},
    }
    brief = commentary.build_commentaries(evidence, observations, now=AS_OF)["us"]
    assert "家庭" in brief["text_zh"] and "40.0%" in brief["text_zh"]
    assert "average probability" in brief["text_en"] and "40.0% were bullish" not in brief["text_en"]
    assert brief["evidence"][0]["facts"]["release_date"] == "2026-11-09"
    evidence["us"]["facts"]["release_date"] = "2026-12-03"
    assert commentary.build_commentaries(evidence, observations, now=AS_OF)["us"]["evidence"] == []


def test_tw_previous_session_margin_keeps_its_date_and_refuses_older_values(inputs):
    evidence, observations = inputs
    observations["tw"]["observed_date"] = "2026-12-03"
    report = commentary.build_commentaries(evidence, observations, now="2026-12-03T10:00:00Z")
    assert report["tw"]["evidence"][0]["source_date"] == "2026-12-02"
    observations["tw"]["observed_date"] = "2026-12-04"
    report = commentary.build_commentaries(evidence, observations, now="2026-12-04T10:00:00Z")
    assert report["tw"]["evidence"] == []


def _add_jpx(evidence, observations):
    evidence["jp"] = {
        "kind": "behavior", "source": "JPX", "source_date": "2026-11-20",
        "collected_at": "2026-11-27T07:45:00Z",
        "url": "https://www.jpx.co.jp/english/markets/statistics-equities/investor-type/vk0khi000002x65f-att/stock_1_w_20261116_20261120.xlsx",
        "facts": {"individual_cash_net_purchases_jpy_thousand": 14_317_818.0, "period_start": "2026-11-16",
                  "period_end": "2026-11-20", "market": "TSE Prime Market"},
    }
    observations["jp"] = {"status": "verified", "observed_date": "2026-12-02", "available_at": "2026-12-02T07:00:00Z"}


@pytest.mark.parametrize("net,expected_zh,expected_en", [
    (14_317_818, "買超 143.18 億日圓", "¥14.32 billion in weekly net buying"),
    (-14_317_818, "賣超 143.18 億日圓", "¥14.32 billion in weekly net selling"),
    (0, "買進與賣出金額相同", "equal weekly cash purchases and sales"),
])
def test_jpx_reports_cash_market_behavior_locally(inputs, net, expected_zh, expected_en):
    evidence, observations = inputs
    _add_jpx(evidence, observations)
    evidence["jp"]["facts"]["individual_cash_net_purchases_jpy_thousand"] = net
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)["jp"]
    assert expected_zh in report["text_zh"] and "個人現金交易" in report["text_zh"]
    assert expected_en in report["text_en"] and "TSE Prime" in report["text_en"]
    assert report["evidence"][0]["visibility"] == "local_only"


def test_jpx_requires_matching_report_period_and_market(inputs):
    evidence, observations = inputs
    _add_jpx(evidence, observations)
    evidence["jp"]["facts"]["period_start"] = "2026-11-17"
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report["jp"]["evidence"] == []
    evidence["jp"]["facts"].update(period_start="2026-11-16", market="TSE Standard Market")
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report["jp"]["evidence"] == []


class Reply:
    def __init__(self, content, status=200):
        self.payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, *, chunk_size):
        yield self.payload


def _configure_nim(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-placeholder")
    monkeypatch.setenv("NVIDIA_NIM_MODEL", "fixture-model")


def test_nim_reorders_only_checked_facts_and_never_sends_aaii_or_private_fields(inputs, monkeypatch):
    _configure_nim(monkeypatch)
    evidence, observations = inputs
    _add_jpx(evidence, observations)
    evidence["tw"]["private_note"] = "private-file"
    evidence["tw"]["facts"]["local_record_id"] = "internal-id"

    def api_call(url, **settings):
        assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
        assert settings["allow_redirects"] is False and settings["timeout"] == (3, 7)
        assert settings["headers"] == {"Authorization": "Bearer test-placeholder"}
        body = settings["json"]
        assert body["model"] == "fixture-model"
        assert json.loads(body["messages"][1]["content"]) == {
            "tw": {
                "facts": {"margin_balance_twd_thousand": 434_179_602, "margin_change_5_sessions_pct": 0.01},
                "focus_options": ["balance", "change"],
            },
        }
        return Reply('{"tw":"change"}')

    monkeypatch.setattr(commentary.requests, "post", api_call)
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report["tw"]["method"] == "nvidia_nim"
    assert report["tw"]["text_en"].startswith("Margin lending rose 0.01% over five trading sessions.")
    assert "NT$434.18 billion" in report["tw"]["text_en"]
    assert report["us"]["method"] == "source_template"
    assert report["jp"]["method"] == "source_template"


@pytest.mark.parametrize("response", [
    Reply('{"tw":"change","us":"outlook"}'),
    Reply('{"tw":"sell now"}'),
    Reply("broken-json"),
    Reply("[" * 1_500 + "]" * 1_500),
    Reply("x" * commentary.MAX_NIM_RESPONSE_BYTES),
    Reply('{"tw":"change"}', status=429),
    Reply('{"tw":"change"}', status=307),
    requests.Timeout(),
])
def test_nim_failures_fall_back_without_replacing_facts(inputs, monkeypatch, response):
    _configure_nim(monkeypatch)
    evidence, observations = inputs

    def api_call(*args, **kwargs):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(commentary.requests, "post", api_call)
    report = commentary.build_commentaries(evidence, observations, now=AS_OF)
    assert report["tw"]["method"] == "source_template"
    assert report["tw"]["text_en"].startswith("TWSE reported")
    assert report["tw"]["evidence"][0]["source"] == "TWSE"
