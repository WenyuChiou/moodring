"""Build bilingual market commentary from dated public observations."""

import json
import math
import os
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import requests
from src.market_sessions import get_calendar
from src.retail_evidence import (
    AMF_EQUITY_RELEASE,
    GALLUP_REPORT_PATH,
    MAX_AMF_RELEASE_AGE_DAYS,
    MAX_GALLUP_RELEASE_AGE_DAYS,
)


MARKETS = ("us", "tw", "jp", "kr", "eu")
NIM_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
MAX_NIM_RESPONSE_BYTES = 16_384
NO_EVIDENCE = (
    "目前沒有可核對的本地散戶資料。",
    "No verified local retail-investor evidence is available for this observation.",
)


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed if value == parsed.isoformat() else None
    except (TypeError, ValueError):
        return None


def _time(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    return None


def _number(value, low, high):
    if type(value) in {float, int} and low <= value <= high and math.isfinite(value):
        return value
    return None


def _observation_day(observation, cutoff, *, allow_overdue=False):
    if not isinstance(observation, Mapping) or observation.get("status") not in {"verified", "closed"}:
        return None
    if "available_at" in observation:
        received = _time(observation["available_at"])
        if received is None or received > cutoff:
            return None
    if "next_due_at" in observation:
        due = _time(observation["next_due_at"])
        if due is None or (cutoff > due and not allow_overdue):
            return None
    return _date(observation.get("observed_date"))


def _checked_source(market, row, reported, observed, collected, facts):
    url = row.get("url")
    if not isinstance(url, str) or not url.isascii() or not url.isprintable() or " " in url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.fragment:
        return None
    if market == "us" and (row.get("kind"), row.get("source")) == ("survey", "AAII"):
        if parts.netloc != "www.aaii.com" or parts.path not in {"/sentimentsurvey", "/sentiment-survey"} or parts.query:
            return None
        # AAII's survey week ends on Wednesday night and publishes afterward.
        local_collection_day = collected.astimezone(ZoneInfo("America/New_York")).date()
        if (observed - reported).days <= 14 and reported < local_collection_day:
            return url
    if market == "us" and (row.get("kind"), row.get("source")) == ("survey", "New York Fed SCE"):
        release = _date(facts.get("release_date"))
        if release is None or release < reported or reported.day != 1:
            return None
        path = f"/newsevents/news/research/{release:%Y}/{release:%Y%m%d}"
        local_collection_day = collected.astimezone(ZoneInfo("America/New_York")).date()
        if (parts.netloc == "www.newyorkfed.org" and parts.path in {path, path + ".html"} and not parts.query
                and 0 <= (observed - release).days <= 45 and release <= local_collection_day):
            return url
    if market == "tw" and (row.get("kind"), row.get("source")) == ("proxy", "TWSE"):
        paths = {"/rwd/zh/marginTrading/MI_MARGN", "/exchangeReport/MI_MARGN"}
        if parts.netloc != "www.twse.com.tw" or parts.path not in paths:
            return None
        query = parse_qs(parts.query, keep_blank_values=True)
        if query.get("date") != [reported.strftime("%Y%m%d")]:
            return None
        if reported != observed:
            if (observed - reported).days > 14:
                return None
            sessions = get_calendar("XTAI").valid_days(reported, observed - timedelta(days=1))
            if len(sessions) != 1 or sessions[0].date() != reported:
                return None
        local_collection_day = collected.astimezone(ZoneInfo("Asia/Taipei")).date()
        if local_collection_day >= reported:
            return f"https://www.twse.com.tw{parts.path}?date={reported:%Y%m%d}&selectType=ALL&response=json"
    if market == "jp" and (row.get("kind"), row.get("source")) == ("behavior", "JPX"):
        if parts.netloc != "www.jpx.co.jp" or parts.query:
            return None
        if facts["period_end"] != reported.isoformat():
            return None
        period_start = facts["period_start"].replace("-", "")
        path = rf"/(?:english/)?markets/statistics-equities/investor-type/[a-z0-9]+-att/stock_1_w_{period_start}_{reported:%Y%m%d}\.(?:pdf|xlsx?)"
        local_collection_day = collected.astimezone(ZoneInfo("Asia/Tokyo")).date()
        if re.fullmatch(path, parts.path) and (observed - reported).days <= 14 and reported < local_collection_day:
            return url
    if market == "kr" and (row.get("kind"), row.get("source")) == ("survey", "Gallup Korea"):
        local_collection_day = collected.astimezone(ZoneInfo("Asia/Seoul")).date()
        if (parts.netloc == "www.gallup.co.kr" and parts.path == GALLUP_REPORT_PATH
                and re.fullmatch(r"seqNo=[1-9]\d{0,6}", parts.query)
                and (observed - reported).days <= MAX_GALLUP_RELEASE_AGE_DAYS and reported <= local_collection_day):
            return url
    if market == "eu" and (row.get("kind"), row.get("source")) == ("behavior", "France AMF"):
        local_collection_day = collected.astimezone(ZoneInfo("Europe/Paris")).date()
        if (url == AMF_EQUITY_RELEASE and facts["period_year"] == reported.year and reported.month > 6
                and (observed - reported).days <= MAX_AMF_RELEASE_AGE_DAYS and reported <= local_collection_day):
            return url
    return None


def _checked_facts(market, source, values):
    if not isinstance(values, Mapping):
        return None
    if market == "us" and source == "New York Fed SCE":
        probability = _number(values.get("mean_stock_prices_higher_12m_pct"), 0, 100)
        release = _date(values.get("release_date"))
        if probability is not None and release:
            return {"mean_stock_prices_higher_12m_pct": probability, "release_date": release.isoformat()}
    if market == "us" and source == "AAII":
        facts = {key: _number(values.get(key), 0, 100) for key in ("bullish_pct", "neutral_pct", "bearish_pct")}
        if None not in facts.values() and abs(sum(facts.values()) - 100) <= 0.15:
            return facts
    if market == "tw":
        balance = _number(values.get("margin_balance_twd_thousand"), 0, 100_000_000_000)
        if balance is None:
            return None
        facts = {"margin_balance_twd_thousand": balance}
        change = _number(values.get("margin_change_5_sessions_pct"), -100, 100_000)
        if change is not None:
            facts["margin_change_5_sessions_pct"] = change
        return facts
    if market == "jp":
        field = "individual_cash_net_purchases_jpy_thousand"
        net = _number(values.get(field), -100_000_000_000, 100_000_000_000)
        start, end = _date(values.get("period_start")), _date(values.get("period_end"))
        if net is not None and net == int(net) and start and end and 0 <= (end - start).days <= 6 and values.get("market") == "TSE Prime Market":
            return {field: int(net), "period_start": start.isoformat(), "period_end": end.isoformat(), "market": "TSE Prime Market"}
    if market == "kr" and source == "Gallup Korea":
        sample = values.get("investor_sample")
        shares = {key: values.get(key) for key in ("loss_pct", "gain_pct", "even_pct")}
        if (type(sample) is int and 0 < sample < 100_000
                and all(type(share) is int and 0 <= share <= 100 for share in shares.values())
                and 99 <= sum(shares.values()) <= 101):
            return {"investor_sample": sample, **shares}
    if market == "eu" and source == "France AMF":
        year = values.get("period_year")
        investors = values.get("quarterly_equity_investors_approx")
        change = values.get("half_year_change_pct")
        if (type(year) is int and 2020 <= year < 2100 and type(investors) is int and 0 < investors < 100_000_000
                and type(change) is int and 0 <= change <= 999):
            return {"period_year": year, "quarterly_equity_investors_approx": investors, "half_year_change_pct": change}
    return None


def verify_evidence(market, row, observation, cutoff):
    observed = _observation_day(observation, cutoff, allow_overdue=market != "tw")
    if not observed or not isinstance(row, Mapping):
        return None
    reported = _date(row.get("source_date"))
    collected = _time(row.get("collected_at"))
    if not reported or reported > observed or not collected or collected > cutoff:
        return None
    facts = _checked_facts(market, row.get("source"), row.get("facts"))
    if not facts:
        return None
    # Periodic survey and flow releases have their own expiry, even during a price outage.
    comparison_day = observed
    zones = {"us": "America/New_York", "jp": "Asia/Tokyo", "kr": "Asia/Seoul", "eu": "Europe/Paris"}
    if market in zones:
        comparison_day = max(observed, cutoff.astimezone(ZoneInfo(zones[market])).date())
    url = _checked_source(market, row, reported, comparison_day, collected, facts)
    if not url:
        return None
    return {
        "source": row["source"], "kind": row["kind"], "url": url,
        "source_date": reported.isoformat(), "collected_at": collected.isoformat().replace("+00:00", "Z"),
        "facts": facts, "visibility": "attributed_reuse" if market == "tw" else "local_only",
    }


def _wording(market, evidence):
    facts = evidence["facts"]
    if market == "us" and evidence["source"] == "New York Fed SCE":
        probability = facts["mean_stock_prices_higher_12m_pct"]
        sentences = {
            "outlook": (
                f"受訪美國家庭估計，未來 12 個月美股上漲的機率平均為 {probability:.1f}%。",
                f"U.S. households in the New York Fed survey put the average probability of stocks rising over the next 12 months at {probability:.1f}%.",
            ),
        }
        return sentences, ("受訪者也包括沒有投資的人。", "The survey includes non-investors.")
    if market == "us":
        bull, bear, neutral = (facts[key] for key in ("bullish_pct", "bearish_pct", "neutral_pct"))
        spread = bull - bear
        sentences = {
            "outlook": (
                f"展望未來六個月，AAII 受訪會員有 {bull:.1f}% 看多、{bear:.1f}% 看空、{neutral:.1f}% 中立。多空差為 {spread:+.1f} 個百分點。",
                f"Looking six months ahead, {bull:.1f}% were bullish, {bear:.1f}% bearish and {neutral:.1f}% neutral. The bull–bear spread was {spread:+.1f} percentage points.",
            ),
        }
        limit = ("會員自願填答，代表性有限。", "AAII members opt in, so the survey may not represent all investors.")
        return sentences, limit

    if market == "jp":
        net = facts["individual_cash_net_purchases_jpy_thousand"]
        action_zh, action_en = ("買超", "net buying") if net > 0 else ("賣超", "net selling")
        weekly_flow = (
            f"當週東證 Prime 市場的個人現金交易{action_zh} {abs(net) / 100_000:,.2f} 億日圓。",
            f"Individuals accounted for ¥{abs(net) / 1_000_000:,.2f} billion in weekly {action_en} on the TSE Prime cash market.",
        )
        if net == 0:
            weekly_flow = (
                "當週東證 Prime 市場的個人現金交易買進與賣出金額相同。",
                "JPX reported equal weekly cash purchases and sales by individuals in the TSE Prime Market.",
            )
        limit = ("交易金額無法直接反映看多或看空。", "Trades alone do not tell us what investors expect.")
        return {"weekly_flow": weekly_flow}, limit
    if market == "kr":
        sample, loss, gain, even = (facts[key] for key in ("investor_sample", "loss_pct", "gain_pct", "even_pct"))
        year = evidence["source_date"][:4]
        sentences = {"survey": (
            f"韓國蓋洛普訪問了 {sample:,} 名投資韓股或本國 ETF 的人。從 {year} 年初到受訪時，{loss}% 虧損、{gain}% 獲利、{even}% 持平。",
            f"Gallup Korea surveyed {sample:,} domestic stock or ETF investors about their {year} results to date. {loss}% lost money, {gain}% made money and {even}% broke even.",
        )}
        return sentences, ("損益由受訪者自述。", "Results were self-reported.")
    if market == "eu":
        year = facts["period_year"]
        count, change = facts["quarterly_equity_investors_approx"], facts["half_year_change_pct"]
        sentences = {"equity_activity": (
            f"{year} 年上半年，每季約 {count / 10_000:g} 萬名散戶交易歐盟上市股票，較前半年增加 {change}%。",
            f"About {count / 1_000_000:g} million retail investors traded EU-listed shares per quarter in the first half of {year}, up {change}% from the previous half-year.",
        )}
        attribution = "©Autorité des marchés financiers – droits réservés"
        limit = (f"僅涵蓋向法國監管機構申報的交易。 {attribution}",
                 f"Only trades reported to the French regulator are included. {attribution}")
        return sentences, limit

    balance = facts["margin_balance_twd_thousand"]
    sentences = {
        "balance": (
            f"上市股票融資餘額為新台幣 {balance / 100_000:,.2f} 億元。",
            f"TWSE reported NT${balance / 1_000_000:,.2f} billion in outstanding margin loans.",
        ),
    }
    change = facts.get("margin_change_5_sessions_pct")
    if change is not None:
        if not change:
            zh, en = "持平", "was unchanged"
        else:
            size = f"{abs(change):.2f}%"
            small = size == "0.00%"
            zh = ("增加" if change > 0 else "減少") + ("不到 0.01%" if small else f" {size}")
            en = ("rose" if change > 0 else "fell") + (" less than 0.01%" if small else f" {size}")
        sentences["change"] = (
            f"近五個交易日，融資金額{zh}。",
            f"Margin lending {en} over five trading sessions.",
        )
    limit = ("融資無法代表全體散戶的看法。", "This measures borrowing activity. It cannot tell us how all investors feel.")
    return sentences, limit


def _nim_focus(evidence, wording):
    # TWSE's Government Open Data listing is compatible with reusing the stated figures.
    # Keep AAII and JPX evidence local while redistribution permissions are unverified.
    brief = {
        market: {"facts": row["facts"], "focus_options": list(wording[market][0])}
        for market, row in evidence.items()
        if market == "tw" and len(wording[market][0]) > 1
    }
    key = os.environ.get("NVIDIA_API_KEY", "").strip()
    model = os.environ.get("NVIDIA_NIM_MODEL", "").strip()
    if not brief or not key or not model:
        return {}
    messages = [
        {
            "role": "system",
            "content": (
                "Choose which public market statistic leads each brief. Prefer five-session change when it adds "
                "information; use balance for small changes. Use one provided focus option per market. "
                'Return a single JSON object such as {"tw":"balance"}. Return only market keys in the input.'
            ),
        },
        {"role": "user", "content": json.dumps(brief, allow_nan=False)},
    ]
    try:
        with requests.post(
            NIM_ENDPOINT, headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": messages, "max_tokens": 120, "temperature": 0, "stream": False},
            timeout=(3, 7), allow_redirects=False, stream=True,
        ) as response:
            if response.status_code != 200:
                return {}
            body = bytearray()
            for chunk in response.iter_content(chunk_size=4096):
                body.extend(chunk)
                if len(body) > MAX_NIM_RESPONSE_BYTES:
                    return {}
        content = json.loads(body)["choices"][0]["message"]["content"]
        chosen = json.loads(content)
    except (requests.RequestException, UnicodeError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        return {}
    if not isinstance(chosen, dict) or chosen.keys() != brief.keys():
        return {}
    if any(chosen[market] not in spec["focus_options"] for market, spec in brief.items()):
        return {}
    return chosen


def build_commentaries(evidence, observations, *, now=None):
    """Build dated commentary, optionally letting NIM order checked facts.

    Evidence is keyed by market and includes the public source, kind, URL, source
    date, first receipt time and numeric facts. Callers verify the original records.
    """
    cutoff = datetime.now(timezone.utc) if now is None else _time(now)
    if cutoff is None:
        raise ValueError("now must be a timezone-aware timestamp")
    checked = {}
    for market in MARKETS:
        row = verify_evidence(market, evidence.get(market), observations.get(market), cutoff)
        if row:
            checked[market] = row
    wording = {market: _wording(market, row) for market, row in checked.items()}
    focus = _nim_focus(checked, wording)
    output = {}
    for market in MARKETS:
        if market not in checked:
            output[market] = {"text_zh": NO_EVIDENCE[0], "text_en": NO_EVIDENCE[1], "method": "source_template", "evidence": []}
            continue
        sentences, limit = wording[market]
        lead = focus.get(market, next(iter(sentences)))
        ordered = [sentences[lead], *(sentence for label, sentence in sentences.items() if label != lead), limit]
        output[market] = {
            "text_zh": "".join(chinese for chinese, _ in ordered),
            "text_en": " ".join(english for _, english in ordered),
            "method": "nvidia_nim" if market in focus else "source_template",
            "evidence": [checked[market]],
        }
    return output
