"""Pinned historical comparisons and a strictly numeric, optional live observation."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path

from src import option_receipts, txo_receipts
from src.behavior import LABELS, LIMITS

ROOT = Path(__file__).resolve().parents[1]
STUDY = "e5149c52398185cb18f390e83169786d1be513ee6f74c22dae887d2d29ea64f9"
REPLAY = "70aa165fd82cb6b776b69beb7aabf2d11766b83b31848c5693c0704dca80f8e4"
DISTRIBUTIONS = "a9f95757b2f58379065f9fba58b2fb05806f218a78a4a642777a1f4fc17ee680"
MINI_REFERENCE = "26d52a4de22ca0fea5f2a56121b742ca3c440bea5b646ef599c5725737ab6112"
LOG = logging.getLogger(__name__)


def load_study():
    raw = (ROOT/"reports/behavior-study.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != STUDY:
        raise ValueError("unverified behavior report")
    return json.loads(raw)


def mini_reference():
    """MTX ranks use the full period. The historical forecast study stays pinned."""
    raw = (ROOT / "reports/mini-reference.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != MINI_REFERENCE:
        raise ValueError("unverified mini reference")
    item = json.loads(raw)
    cutoffs = item["cutoffs"]
    if (item["study"] != STUDY or (item["n"], item["start"], item["end"])
            != (2605, "2016-01-04", "2026-09-10") or len(item["inputs"]) != 8
            or len(cutoffs) != 99 or not all(math.isfinite(x) for x in cutoffs)
            or cutoffs != sorted(cutoffs)):
        raise ValueError("invalid mini reference")
    return item


def distributions():
    """TWSE payments are expressed in the original holder's units on each ex-date."""
    raw = (ROOT / "reports/0050-distributions.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != DISTRIBUTIONS:
        raise ValueError("unverified 0050 distribution record")
    return json.loads(raw)["cash"]


def _replay_0050(study):
    """Expose only cost summaries. Original study and percentile inputs remain independent."""
    raw = (ROOT / "reports/behavior-0050.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != REPLAY:
        raise ValueError("unverified 0050 report")
    data = json.loads(raw)
    if data.get("distributions") != DISTRIBUTIONS or not distributions():
        raise ValueError("unmatched 0050 distributions")
    if data["study"] != STUDY or data["cases"].keys() != study.keys():
        raise ValueError("unmatched 0050 study")
    out = {}
    for kind, targets in data["cases"].items():
        if targets.keys() != study[kind].keys():
            raise ValueError("unmatched 0050 targets")
        out[kind] = {}
        for target, case in targets.items():
            original = study[kind][target]
            fees = original["etf"]["0050"]
            if (case["n"] != original["n"] or case["rates"].keys() != fees.keys()
                    or (case["blocked"], case["deferred"]) != (5, 5)):
                raise ValueError("unmatched 0050 windows")
            for bp, runs in case["rates"].items():
                if set(runs) != {"skip", "resume"} or fees[bp]["unavailable"] != 12:
                    raise ValueError("incomplete 0050 scenarios")
                for summary in runs.values():
                    if (set(summary) != {"model", "control", "windows", "hold", "all"}
                            or any(type(summary[k]) is not int for k in ("hold", "all"))
                            or not 0 <= summary["all"] <= summary["hold"] <= fees[bp]["phases"]
                            or not all(type(summary[k]) in (int, float) and math.isfinite(summary[k])
                                       for k in ("model", "control", "windows"))):
                        raise ValueError("invalid 0050 outcome")
            out[kind][target] = {k: case[k] for k in ("blocked", "deferred", "rates")}
    return out


def evidence():
    """Only verified summary measures. No coefficients or actionable thresholds."""
    report = load_study()
    replay = _replay_0050(report["markets"]["tw"])
    out = {}
    for code, proposals in report["markets"].items():
        market = out[code] = {}
        for kind, results in proposals.items():
            group = market[kind] = {}
            for target, metrics in results.items():
                row = group[target] = {k:metrics[k] for k in ("n", "start", "end", "research_pass")}
                row.update(control=metrics["loss"]["control"], model=metrics["loss"]["estimate"],
                           naive=metrics["loss"]["naive"], trade_pass=metrics["trade_pass"],
                           insufficient=not all(metrics["checks"][k] for k in ("coverage", "events", "exposure")))
                if kind in ("small", "tension"):
                    row["active"] = metrics["active"]
                if target != "terminal":
                    alerts = metrics["alerts"]
                    row.update(events=alerts["estimate"]["events"], threshold=report["thresholds"][target],
                               nonoverlap=alerts["estimate"]["nonoverlap"])
                    row["alerts"] = [{k: alerts[m][k] for k in ("alerts", "hits", "false_alarms", "missed")}
                                     for m in ("control", "estimate")]
                if code == "tw":
                    row["replay"] = replay[kind][target]
                row["etf"] = {}
                for fund, costs in metrics["etf"].items():
                    summary = row["etf"][fund] = {}
                    for bps, data in costs.items():
                        summary[bps] = dict(
                            phases=data["phases"], hold=data["beat_hold"], all=data["beat_all"],
                            missing=data["unavailable"], model=round(data["mean_net_pp"]["model"], 6),
                            control=round(data["mean_net_pp"]["control"], 6),
                            windows=round(data["mean_net_pp"]["windows"], 6))
    return out


def _time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("missing UTC timestamp")
    return stamp


def _key_day(period):
    day = date.fromisoformat(period)
    if day.isoformat() != period:
        raise ValueError("invalid period")
    return day


def project(ledger, health):
    """Return coarse historical ranks without publishing the underlying readings."""
    refs = load_study()["references"]
    public = {}
    for key, title in LABELS.items():
        status = health[key]
        if status["status"] != "current" or status["event"] not in ("new", "revision", "unchanged"):
            continue
        period = status["period"]
        if period != max(ledger[key]):
            raise ValueError("receipt regression")
        item = ledger[key][period][-1]
        # TXO dealer totals verify volume, not the exchange's end-of-day open interest.
        if key == "tw-puts" and ("provisional" in item or status.get("fallback") == txo_receipts.SOURCE):
            continue
        checked = _time(status["checked_at"])
        received = _time(item["received_at"])
        value = item["value"]
        day = _key_day(period)
        if (item["series"] != title or item["period"] != period or received > checked
                or not day <= received.date() <= checked.date() or not item["receipts"]
                or type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError("invalid behavioral observation")
        ref = mini_reference() if key == "tw-mini" else refs[key]
        public[key] = dict(period=period, checked=checked.isoformat(timespec="seconds"),
                           percentile=bisect_left(ref["cutoffs"], value))
        if key in option_receipts.SYMBOLS and option_receipts.is_provisional(key, item, status):
            public[key]["provisional"] = item["provisional"]
    payload = dict(study=STUDY, observations=public)
    if "tw-mini" in public:
        payload["mini_reference"] = MINI_REFERENCE
    validate(payload)
    return payload


def validate(payload):
    """Reject surprise fields, foreign study versions, future dates and stale source periods."""
    # Untagged observations from the previous collector remain valid until expiry.
    base = {"study", "observations"}
    if (not isinstance(payload, dict) or set(payload) not in (base, base | {"mini_reference"})
            or payload["study"] != STUDY):
        raise ValueError("unexpected observation envelope")
    data = payload["observations"]
    if not isinstance(data, dict) or set(data)-set(LABELS):
        raise ValueError("unexpected series")
    if "mini_reference" in payload and ("tw-mini" not in data or payload["mini_reference"] != MINI_REFERENCE):
        raise ValueError("unexpected mini reference")
    now = datetime.now(timezone.utc)
    for key, row in data.items():
        fields = {"checked", "period", "percentile"}
        if key in option_receipts.SYMBOLS and isinstance(row, dict) and row.get("provisional") == option_receipts.PROVISIONAL:
            fields.add("provisional")
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("non-public fields")
        stamp, day = _time(row["checked"]), _key_day(row["period"])
        rank = row["percentile"]
        if (stamp.isoformat(timespec="seconds") != row["checked"] or stamp > now or
                not 0 <= (stamp.date()-day).days <= LIMITS[key]
                or type(rank) is not int or not 0 <= rank <= 99):
            raise ValueError("invalid observation rank or date")
    return data


def optional_observations():
    """A broken optional file must neither expose its contents nor block prices."""
    name = os.getenv("MOODRING_OBSERVATIONS")
    if not name:
        return {}
    try:
        path = Path(name)
        if path.stat().st_size > 8192:
            raise ValueError("oversize observation file")
        rows = validate(json.loads(path.read_bytes()))
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError) as error:
        LOG.warning("No current behavior observations (%s)", type(error).__name__)
        return {}
    now = datetime.now(timezone.utc)
    return {k: v for k, v in rows.items() if now - _time(v["checked"]) <= timedelta(hours=36)
            and (now.date()-_key_day(v["period"])).days <= LIMITS[k]}


def main():
    parser = argparse.ArgumentParser()
    for name in ("ledger", "health", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    data = project(json.loads(args.ledger.read_bytes()), json.loads(args.health.read_bytes()))
    args.output.write_text(json.dumps(data, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print("Behavior ranks checked", len(data["observations"]), "/", len(LABELS))


if __name__ == "__main__":
    main()
