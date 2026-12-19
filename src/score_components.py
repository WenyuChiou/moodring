"""Pure MoodRing score decomposition used by the update pipeline and UI.

The fetch layer supplies rounded RSI, 52-week-high position, and 20-day
momentum values.  This module only maps and combines those three signals; it
does not read calibration files or mutate input data.
"""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from sys import float_info
from typing import Any

if __package__:
    from .utils import safe_clamp
else:
    from utils import safe_clamp


DEFAULT_PARAMS = {
    "rsi_weight": 1 / 3,
    "vs_high_weight": 1 / 3,
    "momentum_weight": 1 / 3,
    "vs_high_floor": 80.0,
    "vs_high_range": 20.0,
    "momentum_range": 20.0,
}


def _sentiment(total: float) -> str:
    """Return the production sentiment class with exact lower boundaries."""
    if total < 25:
        return "EXTREME_FEAR"
    if total < 40:
        return "FEARFUL"
    if total < 55:
        return "NEUTRAL"
    if total < 75:
        return "GREEDY"
    return "EXTREME_GREED"


def _finite_float(value: Any, label: str) -> float:
    """Convert input validation failures into the score API's ValueError."""
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid score component: {label}") from exc
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"non-finite score component: {label}")
    return result


def components(
    market_data: Mapping[str, Any], prefix: str, params: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Decompose a MoodRing score into mapped and weighted components.

    Missing signal keys retain the historical neutral defaults (RSI=50,
    high-position=90, momentum=0). Explicit ``None``/NaN values raise
    ``ValueError`` through :func:`utils.safe_clamp`.
    """
    effective = {**DEFAULT_PARAMS, **(dict(params) if params else {})}
    raw = {
        "rsi": market_data.get(f"{prefix}_RSI14", 50),
        "vs_high": market_data.get(f"{prefix}_vs_52w_high_pct", 90),
        "momentum": market_data.get(f"{prefix}_20d_return_pct", 0),
    }
    floor = _finite_float(effective["vs_high_floor"], "vs_high_floor")
    high_range = max(_finite_float(effective["vs_high_range"], "vs_high_range"), 1.0)
    momentum_range = max(
        _finite_float(effective["momentum_range"], "momentum_range"), 1.0
    )
    raw_rsi = _finite_float(raw["rsi"], f"{prefix}_RSI14")
    raw_high = _finite_float(raw["vs_high"], f"{prefix}_vs_52w_high_pct")
    raw_momentum = _finite_float(raw["momentum"], f"{prefix}_20d_return_pct")
    mapped = {
        "rsi": safe_clamp(raw_rsi, label=f"{prefix}_RSI14"),
        "vs_high": safe_clamp(
            (raw_high - floor) * (100.0 / high_range),
            label=f"{prefix}_vs_52w_high_pct",
        ),
        "momentum": safe_clamp(
            (raw_momentum + momentum_range / 2) * (100.0 / momentum_range),
            label=f"{prefix}_20d_return_pct",
        ),
    }
    weights = {
        "rsi": _finite_float(effective["rsi_weight"], "rsi_weight"),
        "vs_high": _finite_float(effective["vs_high_weight"], "vs_high_weight"),
        "momentum": _finite_float(effective["momentum_weight"], "momentum_weight"),
    }
    if min(weights.values()) < 0:
        raise ValueError("score weights must be non-negative")
    total_weight = sum(weights.values())
    if not isfinite(total_weight) or 0 < total_weight < float_info.min:
        raise ValueError("score weight magnitude is outside the supported arithmetic range")
    if total_weight == 0:
        normalized_weights = {name: 0.0 for name in weights}
        weighted = {name: 0.0 for name in weights}
        total_unrounded = 50.0
    else:
        normalized_weights = {
            name: value / total_weight for name, value in weights.items()
        }
        weighted = {
            name: weights[name] * mapped[name] / total_weight for name in mapped
        }
        # Preserve the pre-refactor operation order at rounding boundaries.
        numerator = (
            weights["rsi"] * mapped["rsi"]
            + weights["vs_high"] * mapped["vs_high"]
            + weights["momentum"] * mapped["momentum"]
        )
        if not isfinite(numerator):
            raise ValueError("score weight magnitude overflowed the weighted components")
        total_unrounded = numerator / total_weight
    total = round(total_unrounded, 1)
    return {
        "raw": raw,
        "mapped": mapped,
        "weights": weights,
        "normalized_weights": normalized_weights,
        "weighted": weighted,
        "total_weight": total_weight,
        "total_unrounded": total_unrounded,
        "total": total,
        "sentiment": _sentiment(total),
    }
