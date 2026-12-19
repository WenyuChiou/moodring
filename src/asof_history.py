"""Point-in-time MoodRing history reconstruction and evaluation utilities.

The authoritative replay source is the first git commit that published each
``data/snapshot_YYYYMMDD.json`` file.  Parameters are read from that same
commit, so a later calibration can never leak backwards.  Rows without an
explicit source filing timestamp use their commit publication time as the
observed/available time.
"""

from __future__ import annotations

import copy
import io
import json
import math
import random
import re
import subprocess
from functools import lru_cache
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

MARKETS = ("us", "tw", "jp", "kr", "eu")
HORIZON = 20
SEED = 20261201
BOOTSTRAP_REPETITIONS = 400

DEFAULT_PARAMS = {
    "rsi_weight": 1 / 3,
    "vs_high_weight": 1 / 3,
    "momentum_weight": 1 / 3,
    "vs_high_floor": 80.0,
    "vs_high_range": 20.0,
    "momentum_range": 20.0,
}

FIELDS = {
    "us": ("us_market", "SPY_RSI14", "SPY_vs_52w_high_pct", "SPY_20d_return_pct", "SPY_close"),
    "tw": ("tw_market", "TAIEX_RSI14", "TAIEX_vs_52w_high_pct", "TAIEX_20d_return_pct", "TAIEX_close"),
    "jp": ("jp_market", "NIKKEI_RSI14", "NIKKEI_vs_52w_high_pct", "NIKKEI_20d_return_pct", "NIKKEI_close"),
    "kr": ("kr_market", "KOSPI_RSI14", "KOSPI_vs_52w_high_pct", "KOSPI_20d_return_pct", "KOSPI_close"),
    "eu": ("eu_market", "STOXX50_RSI14", "STOXX50_vs_52w_high_pct", "STOXX50_20d_return_pct", "STOXX50_close"),
}


@dataclass(frozen=True)
class Episode:
    market: str
    date: str
    label_date: str
    published_at: str
    label_published_at: str
    commit: str
    active_score: float
    candidate_score: float
    equal_score: float
    return_pct: float
    session_index: int
    label_index: int

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _git(repo: Path, *args: str, allow_missing: bool = False) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, text=True, encoding="utf-8",
        errors="replace", capture_output=True, check=False,
    )
    if result.returncode and not allow_missing:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    if result.returncode and allow_missing:
        return ""
    return result.stdout


def _git_json(repo: Path, commit: str, path: str, default: object) -> object:
    raw = _git(repo, "show", f"{commit}:{path}", allow_missing=True)
    if not raw.strip():
        return copy.deepcopy(default)
    return json.loads(raw)


def _cat_json_batch(repo: Path, specs: Sequence[str]) -> dict[str, object | None]:
    """Read many git JSON blobs through one cat-file process."""
    process = subprocess.Popen(
        ["git", "cat-file", "--batch"], cwd=repo,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    payload = ("\n".join(specs) + "\n").encode("utf-8")
    stdout, stderr = process.communicate(payload)
    if process.returncode:
        raise RuntimeError(f"git cat-file --batch failed: {stderr.decode(errors='replace')}")
    stream = io.BytesIO(stdout)
    result: dict[str, object | None] = {}
    for spec in specs:
        header = stream.readline().decode("utf-8", errors="replace").strip()
        if header.endswith(" missing"):
            result[spec] = None
            continue
        parts = header.rsplit(" ", 2)
        if len(parts) != 3:
            raise RuntimeError(f"unexpected cat-file header: {header}")
        size = int(parts[-1])
        content = stream.read(size)
        stream.read(1)
        result[spec] = json.loads(content.decode("utf-8"))
    return result


def snapshot_publications(repo: Path, ref: str = "HEAD") -> list[dict]:
    """Return the full first-parent publication stream for snapshot_latest.

    Dated snapshot files are periodically pruned, so enumerating the current
    tree loses archived releases. Committer time (``%cI``) is the publication
    time used for availability checks.
    """
    lines = _git(
        repo, "log", "--first-parent", "--format=%H%x09%cI", ref,
        "--", "data/snapshot_latest.json",
    ).splitlines()
    records = []
    for line in reversed(lines):
        if "\t" in line:
            commit, published_at = line.split("\t", 1)
            records.append({"path": "data/snapshot_latest.json", "commit": commit, "published_at": published_at})
    return records


CALENDARS = {"us": "NYSE", "tw": "XTAI", "jp": "JPX", "kr": "XKRX", "eu": "XPAR"}


@lru_cache(maxsize=None)
def _calendar(name: str, legacy: bool = False):
    if __package__:
        from .market_sessions import get_calendar
    else:
        from market_sessions import get_calendar
    return get_calendar(name, legacy=legacy)


@lru_cache(maxsize=None)
def _session_closes(market: str, year: int, legacy: bool = False) -> dict[str, datetime]:
    schedule = _calendar(CALENDARS[market], legacy).schedule(
        start_date=f"{year}-01-01", end_date=f"{year}-12-31"
    )
    return {
        index.strftime("%Y-%m-%d"): row["market_close"].to_pydatetime()
        for index, row in schedule.iterrows()
    }


def _post_close_session(market: str, date: str, published_at: str, legacy: bool = False) -> bool:
    """Require an exchange session date and publication after its actual close."""
    try:
        close = _session_closes(market, int(date[:4]), legacy).get(date)
        if close is None:
            return False
        publication = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if close.tzinfo is None:
            close = close.replace(tzinfo=timezone.utc)
        publication = publication.astimezone(timezone.utc)
        close = close.astimezone(timezone.utc)
        lag_hours = (publication - close).total_seconds() / 3600
        return 0 <= lag_hours <= 18
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def shrink_weights(params: Mapping[str, object], fraction: float = 0.5) -> dict:
    """Return a copy with weights halfway from active toward equal weights."""
    result = {**DEFAULT_PARAMS, **copy.deepcopy(dict(params))}
    for key in ("rsi_weight", "vs_high_weight", "momentum_weight"):
        result[key] = float(result[key]) * (1 - fraction) + (1 / 3) * fraction
    return result


def equal_weights(params: Mapping[str, object]) -> dict:
    result = {**DEFAULT_PARAMS, **copy.deepcopy(dict(params))}
    result.update({
        "rsi_weight": 1 / 3,
        "vs_high_weight": 1 / 3,
        "momentum_weight": 1 / 3,
    })
    return result


def score_components(rsi: float, vs_high: float, momentum: float, params: Mapping[str, object]) -> float:
    p = {**DEFAULT_PARAMS, **dict(params)}
    clamp = lambda value: max(0.0, min(100.0, float(value)))
    rsi_s = clamp(rsi)
    high_s = clamp((float(vs_high) - float(p["vs_high_floor"])) * (100 / max(float(p["vs_high_range"]), 1)))
    m_range = max(float(p["momentum_range"]), 1)
    mom_s = clamp((float(momentum) + m_range / 2) * (100 / m_range))
    weights = [float(p["rsi_weight"]), float(p["vs_high_weight"]), float(p["momentum_weight"])]
    total = sum(weights)
    if total == 0:
        return 50.0
    return round((weights[0] * rsi_s + weights[1] * high_s + weights[2] * mom_s) / total, 1)


def reconstruct_point_in_time(
    repo: Path, ref: str = "HEAD", *, as_of: str | None = None, legacy: bool = False,
) -> dict[str, list[dict]]:
    """Reconstruct releases visible at ``as_of`` before same-date deduplication."""
    rows = {market: [] for market in MARKETS}
    cutoff_raw = as_of or _git(repo, "show", "-s", "--format=%cI", ref).strip()
    cutoff = datetime.fromisoformat(cutoff_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    publications = [
        publication for publication in snapshot_publications(repo, ref)
        if datetime.fromisoformat(publication["published_at"].replace("Z", "+00:00")).astimezone(timezone.utc) <= cutoff
    ]
    small_specs = [
        f"{publication['commit']}:{path}"
        for publication in publications
        for path in ("data/snapshot_latest.json", "data/calibration_params.json", "data/phase2_agent_results.json")
    ]
    small_objects = _cat_json_batch(repo, small_specs)
    provisional: list[tuple[dict, str, dict]] = []
    for publication in publications:
        commit = publication["commit"]
        snapshot = small_objects.get(f"{commit}:data/snapshot_latest.json") or {}
        params_by_market = small_objects.get(f"{commit}:data/calibration_params.json") or {}
        phase2 = small_objects.get(f"{commit}:data/phase2_agent_results.json") or {}
        date = snapshot.get("date")
        if not isinstance(date, str) or phase2.get("date") != date:
            continue
        for market in MARKETS:
            if not _post_close_session(market, date, publication["published_at"], legacy):
                continue
            section, rsi_key, high_key, mom_key, close_key = FIELDS[market]
            values = snapshot.get(section, {})
            required = [values.get(k) for k in (rsi_key, high_key, mom_key, close_key)]
            if any(v is None or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in required):
                continue
            active = copy.deepcopy(params_by_market.get(market, {}))
            score_args = tuple(float(v) for v in required[:3])
            active_score = score_components(*score_args, active)
            release_score = phase2.get(f"{market}_base_score")
            if not isinstance(release_score, (int, float)) or round(float(release_score), 1) != active_score:
                continue
            provisional.append((publication, market, {
                "market": market,
                "date": date,
                "observed_at": publication["published_at"],
                "published_at": publication["published_at"],
                "commit": commit,
                "close": float(required[3]),
                "active_params": active,
                "active_score": active_score,
                "candidate_score": score_components(*score_args, shrink_weights(active)),
                "equal_score": score_components(*score_args, equal_weights(active)),
                "published_base_score": round(float(release_score), 1),
                "availability_rule": "no filing timestamp; commit publication is observed/available time",
            }))

    overlay_specs = sorted({f"{publication['commit']}:data/overlay_data.json" for publication, _, _ in provisional})
    overlays = _cat_json_batch(repo, overlay_specs)
    price_prefix = {"us": "spy", "tw": "twii", "jp": "nikkei", "kr": "kospi", "eu": "stoxx50"}
    for publication, market, row in provisional:
        overlay = overlays.get(f"{publication['commit']}:data/overlay_data.json") or {}
        score_dates = overlay.get(f"{market}_dates", []) if market in ("jp", "kr", "eu") else overlay.get("dates", [])
        scores = overlay.get(f"{market}_score", [])
        prefix = price_prefix[market]
        price_dates, prices = overlay.get(f"{prefix}_dates", []), overlay.get(prefix, [])
        score_map, price_map = dict(zip(score_dates, scores)), dict(zip(price_dates, prices))
        date = row["date"]
        observed_score, observed_price = score_map.get(date), price_map.get(date)
        if (
            not isinstance(observed_score, (int, float)) or not isinstance(observed_price, (int, float))
            or round(float(observed_score), 1) != row["published_base_score"]
            or not math.isclose(float(observed_price), row["close"], rel_tol=0, abs_tol=1e-6)
        ):
            continue
        row["vintage_crosscheck"] = "snapshot close + phase2 base score matched same-commit overlay at session date"
        rows[market].append(row)
    for market in MARKETS:
        rows[market].sort(key=lambda row: (row["date"], row["published_at"]))
        # Post-close validation above establishes a real exchange session date.
        # Retain the last post-close release for a session; do not infer sessions
        # from price changes or from the latest overlay's long date array.
        # Publication order is oldest to newest; this deterministically retains
        # the final same-session revision available by the archive cutoff.
        deduped = {row["date"]: row for row in rows[market]}
        rows[market] = sorted(deduped.values(), key=lambda item: item["date"])
        if rows[market]:
            schedule = _calendar(CALENDARS[market], legacy).schedule(
                start_date=rows[market][0]["date"], end_date=rows[market][-1]["date"]
            )
            ordinal = {date.strftime("%Y-%m-%d"): index for index, date in enumerate(schedule.index)}
            for row in rows[market]:
                row["exchange_session_index"] = ordinal[row["date"]]
    return rows


def mature_episodes(
    rows: Sequence[Mapping[str, object]], horizon: int = HORIZON, *, non_overlapping: bool = False,
) -> list[Episode]:
    """Label matured episodes; optionally greedily prevent analogue overlap."""
    episodes: list[Episode] = []
    next_allowed = 0
    uses_exchange_index = bool(rows and "exchange_session_index" in rows[0])
    target_rows = {
        int(row["exchange_session_index"]): row for row in rows
    } if uses_exchange_index else {}
    for start in range(len(rows)):
        if uses_exchange_index:
            start_index = int(rows[start]["exchange_session_index"])
            end_row = target_rows.get(start_index + horizon)
            if end_row is None:
                continue
            end_index = start_index + horizon
        else:
            start_index = start
            end_index = start + horizon
            if end_index >= len(rows):
                continue
            end_row = rows[end_index]
        if non_overlapping and start_index < next_allowed:
            continue
        begin_row = rows[start]
        begin, finish = float(begin_row["close"]), float(end_row["close"])
        if begin <= 0:
            continue
        episodes.append(Episode(
            market=str(begin_row["market"]),
            date=str(begin_row["date"]),
            label_date=str(end_row["date"]),
            published_at=str(begin_row["published_at"]),
            label_published_at=str(end_row["published_at"]),
            commit=str(begin_row["commit"]),
            active_score=float(begin_row["active_score"]),
            candidate_score=float(begin_row["candidate_score"]),
            equal_score=float(begin_row["equal_score"]),
            return_pct=(finish / begin - 1) * 100,
            session_index=start_index,
            label_index=end_index,
        ))
        if non_overlapping:
            next_allowed = end_index
    return episodes


def mature_non_overlapping(rows: Sequence[Mapping[str, object]], horizon: int = HORIZON) -> list[Episode]:
    return mature_episodes(rows, horizon, non_overlapping=True)


def select_analogues(
    episodes: Sequence[Mapping[str, object]], query_score: float, *, tolerance: float = 5.0,
) -> list[dict]:
    """Select score-conditioned, deterministic nearest-first non-overlapping episodes."""
    candidates = [
        dict(row) for row in episodes
        if abs(float(row["active_score"]) - query_score) <= tolerance
    ]
    candidates.sort(key=lambda row: (abs(float(row["active_score"]) - query_score), row["date"]))
    selected: list[dict] = []
    for row in candidates:
        interval = (int(row["session_index"]), int(row["label_index"]))
        if any(not (interval[1] <= int(other["session_index"]) or interval[0] >= int(other["label_index"])) for other in selected):
            continue
        selected.append(row)
    return selected


def latest_analogue_summary(studies, market: str, score: float, available_at: str) -> dict | None:
    """Use the most recent eligible audit while preserving earlier as-of outputs."""
    newest_first = sorted(studies, key=lambda s: datetime.fromisoformat(s["archive_as_of"]), reverse=True)
    for study in newest_first:
        if "market" in study and study["market"] != market:
            continue
        matched = archived_analogue_summary(study, market, score, available_at)
        if matched is not None:
            return matched
    return None


def archived_analogue_summary(
    study: Mapping[str, object], market: str, score: float, available_at: str,
) -> dict | None:
    """Summarize a complete archived PIT vintage without leaking it backward."""
    archive_as_of = str(study["archive_as_of"])
    requested = datetime.fromisoformat(available_at.replace("Z", "+00:00")).astimezone(timezone.utc)
    archived = datetime.fromisoformat(archive_as_of.replace("Z", "+00:00")).astimezone(timezone.utc)
    if requested < archived:
        return None
    markets = study["markets"]
    if not isinstance(markets, Mapping) or market not in markets:
        raise KeyError(market)
    market_study = markets[market]
    if not isinstance(market_study, Mapping):
        raise TypeError(f"invalid study market: {market}")
    point_in_time = market_study["point_in_time"]
    if not isinstance(point_in_time, Mapping):
        raise TypeError(f"invalid point-in-time study: {market}")
    raw_episodes = point_in_time["episodes"]
    if not isinstance(raw_episodes, Sequence):
        raise TypeError(f"invalid point-in-time episodes: {market}")
    episodes = select_analogues(raw_episodes, score)
    values = [float(row["return_pct"]) for row in episodes]
    summary = describe(values)
    if len(values) < 5:
        summary["quantiles"] = {key: None for key in ("p10", "p25", "p50", "p75", "p90")}
    analogue_ci = mean_block_ci(values) if len(values) >= 10 else [None, None]
    return {
        "as_of": archive_as_of,
        **({"study_kind": study["study_kind"]} if "study_kind" in study else {}),
        "query_score": score,
        "n": summary["n"],
        "mean_return_pct": summary["mean"],
        "quantiles": summary["quantiles"],
        "uncertainty": {
            "method": "iid episode bootstrap over mutually non-overlapping 20-session analogues; suppressed below 10 episodes",
            "confidence_level": 0.95,
            "mean_ci_low_pct": analogue_ci[0],
            "mean_ci_high_pct": analogue_ci[1],
        },
        "analogues": [
            {
                "date": row["date"],
                "label_date": row["label_date"],
                "score": round(float(row["active_score"]), 1),
                "return_pct": round(float(row["return_pct"]), 4),
            }
            for row in episodes
        ],
    }


def ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    result = [0.0] * len(values)
    pos = 0
    while pos < len(order):
        end = pos
        while end + 1 < len(order) and values[order[end + 1]] == values[order[pos]]:
            end += 1
        average = (pos + end) / 2 + 1
        for offset in range(pos, end + 1):
            result[order[offset]] = average
        pos = end + 1
    return result


def spearman(scores: Sequence[float], returns: Sequence[float]) -> float | None:
    if len(scores) < 3 or len(set(scores)) < 2 or len(set(returns)) < 2:
        return None
    x, y = ranks(scores), ranks(returns)
    mx, my = sum(x) / len(x), sum(y) / len(y)
    numerator = sum((a - mx) * (b - my) for a, b in zip(x, y))
    denominator = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return numerator / denominator if denominator else None


def quantile_spread(scores: Sequence[float], returns: Sequence[float]) -> float | None:
    if len(scores) < 10:
        return None
    paired = sorted(zip(scores, returns))
    size = max(1, len(paired) // 5)
    low = sum(v for _, v in paired[:size]) / size
    high = sum(v for _, v in paired[-size:]) / size
    return low - high


def fixed_quantile_spread(
    scores: Sequence[float], returns: Sequence[float], low_cut: float, high_cut: float,
) -> float | None:
    low = [value for score, value in zip(scores, returns) if score <= low_cut]
    high = [value for score, value in zip(scores, returns) if score >= high_cut]
    if not low or not high:
        return None
    return sum(low) / len(low) - sum(high) / len(high)


def _percentile(values: Sequence[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def block_ci(
    scores: Sequence[float], returns: Sequence[float], metric,
    *, block_length: int = 1, repetitions: int = BOOTSTRAP_REPETITIONS, seed: int = SEED,
) -> list[float | None]:
    if len(scores) < 3:
        return [None, None]
    rng = random.Random(seed)
    n = len(scores)
    estimates = []
    for _ in range(repetitions):
        indices: list[int] = []
        while len(indices) < n:
            start = rng.randrange(n)
            indices.extend((start + offset) % n for offset in range(block_length))
        indices = indices[:n]
        value = metric([scores[i] for i in indices], [returns[i] for i in indices])
        if value is not None and math.isfinite(value):
            estimates.append(value)
    return [_percentile(estimates, 0.025), _percentile(estimates, 0.975)]


def paired_delta_ci(
    candidate_scores: Sequence[float], active_scores: Sequence[float],
    returns: Sequence[float], candidate_metric, active_metric=None, *,
    repetitions: int = BOOTSTRAP_REPETITIONS, seed: int = SEED,
) -> list[float | None]:
    """Paired bootstrap CI for candidate minus active on identical episodes."""
    if len(returns) < 3:
        return [None, None]
    rng = random.Random(seed)
    n, estimates = len(returns), []
    block_length = min(HORIZON, n)
    active_metric = active_metric or candidate_metric
    for _ in range(repetitions):
        indices = []
        while len(indices) < n:
            start = rng.randrange(n)
            indices.extend((start + offset) % n for offset in range(block_length))
        indices = indices[:n]
        sampled_returns = [returns[i] for i in indices]
        # Both models use the exact same resampled positions.
        candidate = candidate_metric([candidate_scores[i] for i in indices], sampled_returns)
        active = active_metric([active_scores[i] for i in indices], sampled_returns)
        if candidate is not None and active is not None:
            estimates.append(candidate - active)
    return [_percentile(estimates, 0.025), _percentile(estimates, 0.975)]


def session_block_draws(episodes, start, stop, repetitions=BOOTSTRAP_REPETITIONS, seed=SEED):
    """Draw blocks of exchange-session slots. Missing observations stay in their slots."""
    width = stop - start
    if width < HORIZON:
        return []
    slot = {int(row["session_index"]): i for i, row in enumerate(episodes)}
    rng = random.Random(seed)
    draws = []
    for _ in range(repetitions):
        picked = []
        for offset in range(0, width, HORIZON):
            left = rng.randint(start, stop - HORIZON)
            picked.extend(slot[day] for day in range(left, left + min(HORIZON, width - offset)) if day in slot)
        draws.append(picked)
    return draws


def disjoint_label_count(episodes):
    boundary, count = -1, 0
    for row in sorted(episodes, key=lambda r: int(r["label_index"])):
        if int(row["session_index"]) >= boundary:
            count += 1
            boundary = int(row["label_index"])
    return count


def draw_interval(draws, measure):
    values = [measure(indices) for indices in draws if indices]
    finite = [v for v in values if v is not None and math.isfinite(v)]
    if not draws or len(finite) < 0.95 * len(draws):
        return [None, None]
    return [_percentile(finite, 0.025), _percentile(finite, 0.975)]


def metric_bundle(
    episodes: Sequence[Mapping[str, object]], score_key: str,
    cutpoints: tuple[float, float], draws, independent,
) -> dict:
    scores = [float(row[score_key]) for row in episodes]
    returns = [float(row["return_pct"]) for row in episodes]
    ic = spearman(scores, returns)
    spread_metric = lambda x, y: fixed_quantile_spread(x, y, *cutpoints)
    spread = spread_metric(scores, returns)
    return {
        "n": len(episodes),
        "signed_ic": ic,
        "signed_ic_block_95ci": draw_interval(draws, lambda ix: spearman([scores[i] for i in ix], [returns[i] for i in ix])),
        "low_minus_high_quintile_spread_pct": spread,
        "spread_block_95ci_pct": draw_interval(draws, lambda ix: spread_metric([scores[i] for i in ix], [returns[i] for i in ix])),
        "non_overlapping_20_session_episodes": independent,
        "training_fixed_quintile_cuts": {"low": cutpoints[0], "high": cutpoints[1]},
        "group_counts": {
            "low": sum(score <= cutpoints[0] for score in scores),
            "high": sum(score >= cutpoints[1] for score in scores),
        },
    }


def walk_forward(
    episodes: Sequence[Mapping[str, object]], quarantine_holdout: bool = True,
    model_labels: Sequence[tuple[str, str]] | None = None,
    session_count: int | None = None,
) -> dict:
    n = len(episodes)
    total_sessions = session_count if session_count is not None else max((int(row["label_index"]) for row in episodes), default=-1) + 1
    boundaries = [0, int(total_sessions * 0.50), int(total_sessions * 0.65), int(total_sessions * 0.80), total_sessions]
    names = ("initial_train_50", "evaluation_1_15", "evaluation_2_15", "final_holdout_20")
    folds = {}
    for index, name in enumerate(names):
        subset = [
            row for row in episodes
            if int(row["session_index"]) >= boundaries[index]
            and int(row["label_index"]) < boundaries[index + 1]
        ]
        if name == "final_holdout_20" and quarantine_holdout:
            folds[name] = {"n": len(subset), "status": "quarantined", "metrics": None}
            continue
        if name == "initial_train_50":
            folds[name] = {"n": len(subset), "status": "training_only", "metrics": None}
            continue
        preceding = [row for row in episodes if int(row["label_index"]) < boundaries[index]]
        if not preceding:
            folds[name] = {"n": len(subset), "status": "no_mature_training", "metrics": None}
            continue
        returns = [float(row["return_pct"]) for row in subset]
        candidate_scores = [float(row["candidate_score"]) for row in subset]
        active_scores = [float(row["active_score"]) for row in subset]
        labels = model_labels or (
            ("candidate_half_shrink", "candidate_score"),
            ("active_contemporaneous", "active_score"),
            ("equal_weight", "equal_score"),
        )
        cutpoints = {
            key: (
                float(_percentile([float(row[key]) for row in preceding], 0.2)),
                float(_percentile([float(row[key]) for row in preceding], 0.8)),
            )
            for _, key in labels
        }
        independent = disjoint_label_count(subset)
        draws = (session_block_draws(subset, boundaries[index], boundaries[index + 1] - HORIZON)
                 if independent >= 10 else [])
        def delta(ix, spread=False):
            y = [returns[i] for i in ix]
            def measure(scores, name):
                x = [scores[i] for i in ix]
                return fixed_quantile_spread(x, y, *cutpoints[name]) if spread else spearman(x, y)
            c, a = measure(candidate_scores, "candidate_score"), measure(active_scores, "active_score")
            return None if c is None or a is None else c - a
        folds[name] = {
            "n": len(subset),
            "status": "reported" if independent >= 10 else "insufficient_independent_blocks",
            "metrics": {
                label: metric_bundle(subset, key, cutpoints[key], draws, independent)
                for label, key in labels
            },
            "candidate_minus_active": {
                "signed_ic_delta_block_95ci": draw_interval(draws, delta),
                "spread_delta_block_95ci_pct": draw_interval(draws, lambda ix: delta(ix, spread=True)),
            },
        }
    return {"n": n, "boundaries": boundaries, "folds": folds}


def describe(values: Sequence[float]) -> dict:
    if not values:
        return {"n": 0, "mean": None, "median": None, "quantiles": {k: None for k in ("p10", "p25", "p50", "p75", "p90")}}
    return {
        "n": len(values),
        "mean": sum(values) / len(values),
        "median": _percentile(values, 0.5),
        "quantiles": {f"p{int(p * 100)}": _percentile(values, p) for p in (0.1, 0.25, 0.5, 0.75, 0.9)},
    }


def mean_block_ci(values: Sequence[float]) -> list[float | None]:
    return block_ci([float(i) for i in range(len(values))], values, lambda _x, y: sum(y) / len(y), seed=SEED + 2)
