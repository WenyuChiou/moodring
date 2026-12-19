"""Optional, local-only retail evidence and prospective research overlay."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone

from scripts.moodring_release import load, parse_time


LOGGER = logging.getLogger(__name__)


def _taiwan_margin(context):
    row = context.get("behavior", {}).get("tw", {})
    if row.get("unit") != "NT$ thousand" or not row.get("source_sha256"):
        return None
    return {
        "kind": "proxy",
        "source": "TWSE",
        "url": row.get("url"),
        "source_date": row.get("source_session_date"),
        "collected_at": row.get("available_at"),
        "facts": {
            "margin_balance_twd_thousand": row.get("value"),
            "margin_change_5_sessions_pct": row.get("change_5_sessions"),
        },
    }


def _regime_for_observation(observation, now):
    from src.twse_prices import URL as TWSE_URL

    day = observation.get("observed_date")
    closes_due = parse_time(observation.get("next_due_at"))
    received = parse_time(observation.get("available_at"))
    if (observation.get("status") not in {"verified", "closed"} or not closes_due or not received
            or not received <= now <= closes_due):
        return None
    source = observation.get("source", {})
    window = source.get("price_window", {})
    prices = window.get("rows", [])[-21:]
    if (source.get("url") != TWSE_URL or source.get("as_of") != day or window.get("ticker") != "TAIEX"
            or window.get("auto_adjust") is not False or len(prices) != 21 or prices[-1]["session_date"] != day):
        return None
    first, last = (prices[index]["adjusted_close"] for index in (0, -1))
    if not all(math.isfinite(value) and value > 0 for value in (first, last)):
        return None
    return "up_or_flat" if last >= first else "down"


def _previous_retail_evidence(state_dir):
    try:
        prior = load(state_dir / "local-research.json", {})
        briefs = prior.get("retail", {})
        return {market: brief["evidence"][0] for market, brief in briefs.items()
                if isinstance(brief, dict) and isinstance(brief.get("evidence"), list)
                and brief["evidence"] and isinstance(brief["evidence"][0], dict)}
    except (ValueError, OSError, AttributeError):
        return {}


def collect_local_research(state_dir, observations, ledger, *, historical_replay=False):
    """Use independently optional lanes, so their outages do not replace valid scores."""
    result = {"schema_version": 1, "retail": {}, "taiwan_regimes": None}
    if historical_replay:
        # A past clock cannot confer provenance on current-source bytes or sealed cohorts.
        return result
    try:
        from src.retail_commentary import build_commentaries
        from src.retail_evidence import collect_retail_evidence

        evidence = collect_retail_evidence(observations, previous=_previous_retail_evidence(state_dir))
        context = load(state_dir / "context.json", {})
        margin = _taiwan_margin(context)
        if margin:
            evidence["tw"] = margin
        briefs = build_commentaries(evidence, observations, now=datetime.now(timezone.utc))
        result["retail"] = {
            market: {**brief, "observation_date": observations[market].get("observed_date")}
            for market, brief in briefs.items()
        }
    except Exception as exc:
        LOGGER.warning("Retail evidence is unavailable (%s)", type(exc).__name__)
    try:
        from scripts.tw_forward_regime import evaluate

        analysis = evaluate(ledger, state_dir / "tw-regime-sealed.json")
        current = _regime_for_observation(observations["tw"], datetime.now(timezone.utc))
        result["taiwan_regimes"] = {
            **analysis,
            "current_regime": current,
            "observation_date": observations["tw"].get("observed_date"),
        }
    except Exception as exc:
        LOGGER.warning("Prospective regime evidence is unavailable (%s)", type(exc).__name__)
    return result
