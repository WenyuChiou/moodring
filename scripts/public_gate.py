"""Validate the deployable tree independently of the private refresh checkpoint."""
import csv
from datetime import date, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import sys

from scripts.moodring_release import (STATIC, ROOT, MARKETS, load, news_evidence, safe_pointer,
                                       signal_evidence, stress_evidence, verify_site)
from scripts.heat_scenarios import fingerprint, load_report
from scripts.behavior_release import STUDY, evidence as behavior_evidence, validate as validate_ranks
from scripts.public_evidence import _timestamp, get_calendar, MARKET_CALENDARS
from scripts.volatility_outlook import check_entry, reading, summary
from src.publication import confirmation_delay, provisional_index, validate_index_quote


def check_forward(market, entries, snapshots, first_session, model_hash):
    if not entries:
        return
    calendar = get_calendar(MARKET_CALENDARS[market][0])
    schedule = calendar.schedule(min(entries), date.fromisoformat(max(entries)) + timedelta(days=60))
    dates = schedule.index.strftime("%Y-%m-%d").tolist()
    for signal, row in entries.items():
        snap = snapshots.get(signal)
        if (signal < first_session or not snap or row["score"] != snap["score"]
                or provisional_index(market, signal, row["available_at"]) or "superseded" in row
                or row["formula"] != snap["calibration"]["sha256"] or signal not in dates
                or _timestamp(row["available_at"]) != _timestamp(snap["available_at"])):
            raise ValueError(f"{market} forward record lacks original evidence")
        check_entry(market, signal, row)
        i = dates.index(signal)
        if not (schedule.iloc[i].market_close <= _timestamp(row["available_at"])
                <= _timestamp(row["recorded_at"]) < schedule.iloc[i+1].market_open):
            raise ValueError(f"{market} forward record missed its deadline")
        if row.get("estimates", {}).get("model_sha256") != model_hash:
            raise ValueError(f"{market} unknown forward estimator")
        if "return_pct" in row and (row.get("entry_date") != dates[i+1] or row.get("end_date") != dates[i+21]
                                    or _timestamp(row["settled_at"]) < schedule.iloc[i+21].market_close):
            raise ValueError(f"{market} invalid forward settlement")


def check_exclusions(market, excluded, snapshots, record, scores, observations):
    for day, old in excluded.items():
        if ("return_pct" in old or "superseded" in old
                or not provisional_index(market, day, old["available_at"])):
            raise ValueError(f"{market} invalid excluded forecast")
        if day in snapshots:
            if _timestamp(snapshots[day]["available_at"]) <= _timestamp(old["available_at"]):
                raise ValueError(f"{market} premature receipt in snapshots")
            continue
        row = observations[market, day]
        if (scores.get(day, {}).get(market + "_score")
                or any(p["date"] == day for p in record["trend"])
                or row["score_status"] not in {"missing", "recomputed"}
                or row["available_at"] or row["score"] or row["original_published_close_score"]):
            raise ValueError(f"{market} withdrawn forecast leaked into public history")


def verify_public(site):
    manifest = verify_site(site)
    data = site / "data"
    pointer = safe_pointer(data)
    release = (data / pointer["dashboard"]).parent
    allowed = {site / n for n in STATIC}
    allowed.update(data / n for n in ("current.json", "market-health.json", "update_status.json"))
    allowed.update(release / n for n in (*manifest["sha256"], "manifest.json", "moodring-research.zip"))
    files = {p for p in site.rglob("*") if p.is_file()}
    if files != allowed or any(p.is_symlink() for p in site.rglob("*")):
        raise ValueError("unexpected public artifact contents")
    for name in STATIC:
        if (site / name).read_bytes() != (ROOT / "docs" / name).read_bytes():
            raise ValueError(f"static file mismatch: {name}")
        if name.endswith(".html"):
            parser = HTMLParser()
            parser.feed((site / name).read_text(encoding="utf-8"))
            parser.close()
    for path in files:
        if path.suffix in (".json", ".csv", ".md"):
            text = path.read_text(encoding="utf-8-sig")
            if any(term in text for term in ('"price_window":', 'local_only', 'ledger.sqlite', 'C:/Users/', '/home/', 'C:\\\\Users')):
                raise ValueError("non-public field or machine path in artifact")
    metadata = load(release / "v1.json")
    if any(k.startswith("local_") for k in metadata):
        raise ValueError("local overlay in public release")
    evidence = metadata["public_validation"]
    if evidence.get("news") != news_evidence():
        raise ValueError("public news evidence does not match the study")
    if evidence.get("stress") != stress_evidence():
        raise ValueError("public stress evidence does not match the study")
    if evidence.get("signals") != signal_evidence():
        raise ValueError("public signal evidence does not match the study")
    if evidence.get("behavior") != behavior_evidence():
        raise ValueError("public behavior evidence does not match the study")
    validate_ranks(dict(study=STUDY, observations=metadata["behavior_observations"]))
    risk = summary()
    if set(evidence["volatility"]) != set(risk):
        raise ValueError("invalid risk coverage")
    model = load_report()
    if set(evidence["heat"]["markets"]) != set(MARKETS):
        raise ValueError("incomplete heat study")
    calibration = sha256((ROOT / "data/calibration_params.json").read_bytes()).hexdigest()
    records = load(release / "dashboard.json")["markets"]
    health = load(data / "market-health.json")["markets"]
    with (release / "scores.csv").open(encoding="utf-8-sig") as handle:
        scores = {row["date"]: row for row in csv.DictReader(handle)}
    with (release / "observations.csv").open(encoding="utf-8-sig") as handle:
        observations = {(r["market"], r["session_date"]): r for r in csv.DictReader(handle)}
    if not all(set(d) == set(MARKETS) for d in (records, health, evidence["price_study"],
                                               evidence["forward"], evidence["excluded_forward"],
                                               evidence["comparison"]["markets"])):
        raise ValueError("missing market evidence")
    for market, record in records.items():
        day = record["observed_date"]
        if record["calibration"]["sha256"] != evidence["price_study"][market]["calibration"]:
            raise ValueError("study calibration changed")
        last = metadata["trends"][market]["rows"][-1]
        if last["date"] != day or last["score"] != record["score"] or last["score_status"] != "verified":
            raise ValueError(f"{market} chart and observation differ")
        if confirmation_delay(market, day):
            validate_index_quote(market, record, published_close=last["index_close"])
        check_exclusions(market, evidence["excluded_forward"][market], metadata["snapshots"][market],
                         record, scores, observations)
        report = dict(evidence["heat"]["markets"][market])
        current = report.pop("current")
        if (report != model["markets"][market] or report["calibration"] != calibration
                or current["as_of"] != day or current["model_sha256"] != fingerprint(report["model"])):
            raise ValueError(f"{market} unverified heat scenario")
        if market in risk:
            trend = metadata["trends"][market]
            key, length = ("taiex_close", 21) if market == "tw" else ("index_close", 61)
            closes = [r[key] for r in trend["rows"][-length:]]
            current_risk = reading(market, day, closes)
            if evidence["volatility"][market] != dict(risk[market], current=current_risk):
                raise ValueError(f"{market} volatility does not match the published closes")
            entry = evidence["forward"][market].get(day, {})
            if ("volatility" in entry and entry.get("window") == trend["price_window_sha256"]
                    and entry["volatility"] != current_risk):
                raise ValueError("current risk differs from same-vintage projection")
        check_forward(market, evidence["forward"][market], metadata["snapshots"][market],
                      evidence["start"], current["model_sha256"])
    return manifest["version"]


if __name__ == "__main__":
    print(verify_public(Path(sys.argv[1])))
