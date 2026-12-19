"""Point-in-time public context from first-party US and Taiwan sources.

The collector keeps source bytes and first-seen times below ``root``.  Nothing
in this module infers a fact from a headline or rewrites an already recorded
source observation.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

try:
    from .market_sessions import get_calendar
except ImportError:  # pragma: no cover - script use
    from market_sessions import get_calendar


FED_INDEX = "https://www.federalreserve.gov/newsevents/pressreleases/{year}-press-fomc.htm"
CBC_INDEX = "https://www.cbc.gov.tw/en/lp-448-2.html"
TWSE_MARGIN = "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN"
LEDGER_NAME = "market_context_ledger.json"
CALENDARS = {"us": "NYSE", "tw": "XTAI"}
ZONES = {"us": ZoneInfo("America/New_York"), "tw": ZoneInfo("Asia/Taipei")}
_FED_PAGE = re.compile(r"^/newsevents/pressreleases/monetary(\d{8})a\.htm$")
_CBC_PAGE = re.compile(r"^/en/cp-448-\d+-[A-Za-z0-9-]+\.html$")
_CBC_LIST = re.compile(r"^/en/lp-448-2(?:-\d+-20)?\.html$")


def _utc(value: datetime | str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError("timestamp has no UTC offset")
    return parsed.astimezone(timezone.utc)


def _stamp(value: datetime) -> str:
    return _utc(value).isoformat().replace("+00:00", "Z")


def _source_record(payload: bytes, url: str, observed_at: datetime, **fields: Any) -> dict:
    return {
        **fields,
        "url": url,
        "observed_at": _stamp(observed_at),
        "source_sha256": hashlib.sha256(payload).hexdigest(),
        "source_b64": base64.b64encode(payload).decode("ascii"),
    }


def _fetch(url: str, *, params: dict | None = None) -> tuple[bytes, str]:
    parsed = urlparse(url)
    permitted = (
        parsed.scheme == "https"
        and (
            (parsed.hostname == "www.federalreserve.gov" and (
                re.fullmatch(r"/newsevents/pressreleases/\d{4}-press-fomc\.htm", parsed.path)
                or _FED_PAGE.fullmatch(parsed.path)
            ))
            or (parsed.hostname == "www.cbc.gov.tw" and (
                _CBC_LIST.fullmatch(parsed.path) or _CBC_PAGE.fullmatch(parsed.path)
            ))
            or (parsed.hostname == "www.twse.com.tw" and parsed.path == "/rwd/zh/marginTrading/MI_MARGN")
        )
    )
    if not permitted:
        raise ValueError("URL is outside the official-source allowlist")
    response = requests.get(
        url,
        params=params,
        headers={"User-Agent": "MoodRing/1.0 official-source collector"},
        timeout=15,
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.is_redirect or response.is_permanent_redirect:
        raise ValueError("official source redirected outside its pinned endpoint")
    return response.content, response.url


def _clean_text(value: str) -> str:
    return " ".join(value.split())


def parse_fed_statement(payload: bytes, url: str, observed_at: datetime) -> dict:
    """Normalize a Federal Reserve FOMC statement page without interpretation."""
    parsed = urlparse(url)
    match = _FED_PAGE.fullmatch(parsed.path)
    if parsed.scheme != "https" or parsed.hostname != "www.federalreserve.gov" or not match:
        raise ValueError("not a canonical Federal Reserve FOMC statement URL")
    soup = BeautifulSoup(payload, "html.parser")
    title_node = soup.find(["h1", "h2", "h3"], string=re.compile(r"Federal Reserve issues FOMC statement", re.I))
    if title_node is None:
        raise ValueError("page is not an FOMC statement")
    release = soup.find(string=re.compile(r"For release at\s+\d{1,2}:\d{2}\s+[ap]\.m\.\s+(?:EST|EDT)", re.I))
    if release is None:
        raise ValueError("FOMC statement has no official release time")
    clock = re.search(r"(\d{1,2}):(\d{2})\s+([ap])\.m\.\s+(EST|EDT)", str(release), re.I)
    assert clock is not None
    day = datetime.strptime(match.group(1), "%Y%m%d").date()
    hour = int(clock.group(1)) % 12 + (12 if clock.group(3).lower() == "p" else 0)
    published = datetime.combine(day, time(hour, int(clock.group(2))), ZONES["us"])
    if _utc(published) > _utc(observed_at):
        raise ValueError("statement was observed before its publisher time")
    description = None
    for paragraph in soup.find_all("p"):
        text = _clean_text(paragraph.get_text(" ", strip=True))
        if re.search(r"\bCommittee decided to\b", text, re.I):
            description = text
            break
    result = _source_record(
        payload,
        url,
        observed_at,
        kind="event",
        market="us",
        title=_clean_text(title_node.get_text(" ", strip=True)),
        publisher="Board of Governors of the Federal Reserve System",
        published_at=_stamp(published),
        published_at_precision="minute",
    )
    if description:
        result["description"] = description
    return result


def parse_cbc_decision(payload: bytes, url: str, observed_at: datetime) -> dict:
    """Normalize an official CBC decision; CBC pages expose a date, not a time."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "www.cbc.gov.tw" or not _CBC_PAGE.fullmatch(parsed.path):
        raise ValueError("not a canonical CBC monetary-policy URL")
    soup = BeautifulSoup(payload, "html.parser")
    title_node = soup.find(["h1", "h2", "h3"], string=re.compile(r"Monetary Policy Decision.*Board", re.I))
    if title_node is None:
        raise ValueError("page is not a CBC Board monetary-policy decision")
    text = _clean_text(soup.get_text(" ", strip=True))
    match = re.search(r"(?:Release Date\s*:?\s*)?([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", text)
    if match:
        published = datetime.strptime(match.group(1), "%B %d, %Y").date()
    else:
        meta = soup.find("meta", attrs={"property": "article:published_time"})
        if meta is None or not meta.get("content"):
            raise ValueError("CBC decision has no official publication date")
        published = date.fromisoformat(str(meta["content"])[:10])
    if published > _utc(observed_at).astimezone(ZONES["tw"]).date():
        raise ValueError("decision was observed before its publication date")
    description = None
    for paragraph in soup.find_all(["p", "li"]):
        candidate = _clean_text(paragraph.get_text(" ", strip=True))
        if re.search(r"Board decided to (?:keep|raise|lower)", candidate, re.I):
            description = candidate
            break
    result = _source_record(
        payload,
        url,
        observed_at,
        kind="event",
        market="tw",
        title=_clean_text(title_node.get_text(" ", strip=True)),
        publisher="Central Bank of the Republic of China (Taiwan)",
        published_at=published.isoformat(),
        published_at_precision="date",
    )
    if description:
        result["description"] = description
    return result


def parse_twse_margin(payload: bytes, url: str, observed_at: datetime, requested: date) -> dict:
    """Normalize the TWSE aggregate margin-financing amount (NT$ thousand)."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "www.twse.com.tw" or parsed.path != "/rwd/zh/marginTrading/MI_MARGN":
        raise ValueError("not the canonical TWSE aggregate margin endpoint")
    body = json.loads(payload)
    if not isinstance(body, dict) or body.get("stat") != "OK":
        raise ValueError("TWSE margin response is not OK")
    roc = f"{requested.year - 1911:03d}年{requested.month:02d}月{requested.day:02d}日"
    titles = " ".join(str(table.get("title", "")) for table in body.get("tables", []))
    if body.get("date") != requested.strftime("%Y%m%d") and roc not in titles:
        raise ValueError("TWSE response does not identify the requested session")
    value = None
    for table in body.get("tables", []):
        rows = table.get("data", [])
        for row in rows:
            if row and _clean_text(str(row[0])) == "融資金額(仟元)" and len(row) >= 6:
                value = int(str(row[5]).replace(",", ""))
                break
        # TWSE currently returns this legacy report through a Big5-backed
        # service that can replace Chinese labels in some HTTP paths.  Its
        # dated aggregate table remains structurally defined as three rows:
        # margin units, short units, then margin amount (NT$ thousand).
        if value is None and body.get("date") == requested.strftime("%Y%m%d") and len(rows) == 3:
            if all(isinstance(row, list) and len(row) == 6 for row in rows):
                value = int(str(rows[2][5]).replace(",", ""))
    if value is None:
        raise ValueError("TWSE response has no aggregate margin-financing amount")
    return _source_record(
        payload,
        url,
        observed_at,
        kind="tw_margin",
        market="tw",
        source_session_date=requested.isoformat(),
        label="TWSE listed-market margin financing balance",
        value=value,
        unit="NT$ thousand",
    )


def _session_schedule(market: str, start: date, end: date):
    return get_calendar(CALENDARS[market]).schedule(start_date=start, end_date=end)


def assign_session(record: dict, market: str, *, now: datetime, last_session: date) -> str | None:
    """Return an on-time publication session, never a stale first-sighting date."""
    available = _utc(record["observed_at"])
    threshold = available
    precision = record.get("published_at_precision")
    if precision != "date" and record.get("published_at"):
        threshold = max(threshold, _utc(record["published_at"]))
        publisher_day = _utc(record["published_at"]).astimezone(ZONES[market]).date()
    else:
        publisher_day = date.fromisoformat(record["published_at"])
    # An official announcement can describe its local publication session or,
    # when it arrives after that close, the next actual exchange session.  A
    # later first sighting is historical evidence, not a new market event.
    horizon = date.fromordinal(publisher_day.toordinal() + 14)
    permitted = _session_schedule(market, publisher_day, horizon).iloc[:2]
    if permitted.empty:
        return None
    schedule = permitted.loc[[stamp.date() <= last_session for stamp in permitted.index]]
    for stamp, row in schedule.iterrows():
        close = row["market_close"].to_pydatetime().astimezone(timezone.utc)
        session_day = stamp.date()
        if precision == "date" and date.fromisoformat(record["published_at"]) > session_day:
            continue
        if threshold <= close <= _utc(now):
            return session_day.isoformat()
    return None


def compute_tw_margin_behavior(records: list[dict], session_date: str, *, cutoff: datetime) -> dict | None:
    """Compute latest versus exactly five XTAI sessions earlier from a ledger."""
    target = date.fromisoformat(session_date)
    eligible = {
        date.fromisoformat(row["source_session_date"]): row
        for row in records
        if row.get("kind") == "tw_margin"
        and _utc(row["observed_at"]) <= _utc(cutoff)
        and date.fromisoformat(row["source_session_date"]) <= target
    }
    if not eligible:
        return None
    latest = max(eligible)
    schedule = _session_schedule("tw", date.fromordinal(latest.toordinal() - 20), latest)
    sessions = [stamp.date() for stamp in schedule.index]
    if latest not in sessions:
        return None
    index = sessions.index(latest)
    prior_day = sessions[index - 5] if index >= 5 else None
    if prior_day is None or prior_day not in eligible:
        return None
    current, prior = eligible[latest], eligible[prior_day]
    change = (current["value"] - prior["value"]) / prior["value"] * 100
    return {
        "label": current["label"],
        "value": current["value"],
        "unit": current["unit"],
        "change_5_sessions": round(change, 2),
        "session_date": session_date,
        "source_session_date": latest.isoformat(),
        "available_at": _stamp(max(_utc(current["observed_at"]), _utc(prior["observed_at"]))),
        "url": current["url"],
        "source_sha256": current["source_sha256"],
    }


def _event_links(payload: bytes, base: str, pattern: re.Pattern[str]) -> list[str]:
    soup = BeautifulSoup(payload, "html.parser")
    links = []
    for anchor in soup.find_all("a", href=True):
        absolute = urljoin(base, anchor["href"])
        parsed = urlparse(absolute)
        if (parsed.scheme, parsed.hostname) == ("https", "www.federalreserve.gov") and pattern.fullmatch(parsed.path):
            links.append(absolute)
    return list(dict.fromkeys(links))


def _cbc_decision_links(payload: bytes, base: str) -> list[str]:
    soup = BeautifulSoup(payload, "html.parser")
    links = []
    for anchor in soup.find_all("a", href=True):
        if not re.search(r"Monetary Policy Decision.*Board", anchor.get_text(" ", strip=True), re.I):
            continue
        absolute = urljoin(base, anchor["href"])
        parsed = urlparse(absolute)
        if (parsed.scheme, parsed.hostname) == ("https", "www.cbc.gov.tw") and _CBC_PAGE.fullmatch(parsed.path):
            links.append(absolute)
    return list(dict.fromkeys(links))


def _fetch_official_records(now: datetime, observations: dict) -> list[dict]:
    records: list[dict] = []
    if observations.get("us", {}).get("status") in {"verified", "closed"}:
        try:
            raw, index_url = _fetch(FED_INDEX.format(year=now.astimezone(ZONES["us"]).year))
            links = _event_links(raw, index_url, _FED_PAGE)
            if links:
                payload, final_url = _fetch(links[0])
                records.append(parse_fed_statement(payload, final_url, datetime.now(timezone.utc)))
        except (requests.RequestException, ValueError, TypeError, json.JSONDecodeError):
            pass
    if observations.get("tw", {}).get("status") in {"verified", "closed"}:
        try:
            links = []
            # CBC mixes all press releases in this list.  Scan a bounded six
            # pages by official anchor title, then retrieve only the decision.
            for page in range(1, 7):
                listing = CBC_INDEX if page == 1 else urljoin(CBC_INDEX, f"lp-448-2-{page}-20.html")
                raw, index_url = _fetch(listing)
                links = _cbc_decision_links(raw, index_url)
                if links:
                    break
            if links:
                payload, final_url = _fetch(links[0])
                records.append(parse_cbc_decision(payload, final_url, datetime.now(timezone.utc)))
        except (requests.RequestException, ValueError, TypeError, json.JSONDecodeError):
            pass
        try:
            observed = date.fromisoformat(observations["tw"]["observed_date"])
            sessions = _session_schedule("tw", observed.fromordinal(observed.toordinal() - 20), observed)
            for stamp in list(sessions.index)[-6:]:
                day = stamp.date()
                payload, final_url = _fetch(
                    TWSE_MARGIN,
                    params={"date": day.strftime("%Y%m%d"), "selectType": "ALL", "response": "json"},
                )
                records.append(parse_twse_margin(payload, final_url, datetime.now(timezone.utc), day))
        except (requests.RequestException, ValueError, TypeError, KeyError, json.JSONDecodeError):
            pass
    return records


def _load_ledger(path: Path) -> list[dict]:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        return body["records"] if body.get("schema") == 1 and isinstance(body.get("records"), list) else []
    except (FileNotFoundError, OSError, ValueError, TypeError):
        return []


def _save_ledger(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump({"schema": 1, "records": records}, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _merge_records(prior: list[dict], incoming: list[dict]) -> list[dict]:
    result = list(prior)
    identities = {(row.get("kind"), row.get("market"), row.get("url"), row.get("source_session_date")) for row in prior}
    for row in incoming:
        identity = (row.get("kind"), row.get("market"), row.get("url"), row.get("source_session_date"))
        if identity not in identities:
            result.append(row)
            identities.add(identity)
    return result


def collect_context(root: Path, observations: dict, now: datetime | None = None) -> dict:
    """Fetch, ledger, and select point-in-time context for completed sessions."""
    started = _utc(now or datetime.now(timezone.utc))
    ledger_path = Path(root) / LEDGER_NAME
    ledger = _load_ledger(ledger_path)
    ledger = _merge_records(ledger, _fetch_official_records(started, observations))
    _save_ledger(ledger_path, ledger)
    now = _utc(now or datetime.now(timezone.utc))
    output: dict[str, Any] = {"events": {"us": None, "tw": None}, "behavior": {"tw": None}}
    for market in ("us", "tw"):
        observation = observations.get(market, {})
        if observation.get("status") not in {"verified", "closed"}:
            continue
        try:
            last_session = date.fromisoformat(observation["observed_date"])
        except (KeyError, TypeError, ValueError):
            continue
        candidates = []
        for row in ledger:
            if row.get("kind") != "event" or row.get("market") != market:
                continue
            try:
                assigned = assign_session(row, market, now=now, last_session=last_session)
            except (KeyError, TypeError, ValueError):
                continue
            if assigned:
                candidates.append((assigned, row["observed_at"], row))
        if candidates:
            assigned, _, chosen = max(candidates, key=lambda item: (item[0], item[1]))
            public = {key: value for key, value in chosen.items() if key not in {"source_b64", "kind", "market"}}
            public["session_date"] = assigned
            output["events"][market] = public
        if market == "tw":
            schedule = _session_schedule("tw", last_session, last_session)
            if not schedule.empty:
                # Margin balance is a standalone post-close observation.  Its
                # receipt time remains public so a caller can apply its own
                # snapshot cutoff; applying the session close here would make
                # every normal evening TWSE publication ineligible forever.
                output["behavior"]["tw"] = compute_tw_margin_behavior(
                    ledger, last_session.isoformat(), cutoff=now
                )
    return output
