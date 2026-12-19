"""Validate the deployable tree independently of the private refresh checkpoint."""
from html.parser import HTMLParser
from pathlib import Path
import sys

from scripts.moodring_release import STATIC, ROOT, MARKETS, load, safe_pointer, verify_site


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
    records = load(release / "dashboard.json")["markets"]
    health = load(data / "market-health.json")["markets"]
    if not all(set(d) == set(MARKETS) for d in (records, health, evidence["price_study"],
                                               evidence["forward"], evidence["comparison"]["markets"])):
        raise ValueError("missing market evidence")
    for market, record in records.items():
        day = record["observed_date"]
        if record["calibration"]["sha256"] != evidence["price_study"][market]["calibration"]:
            raise ValueError("study calibration changed")
        last = metadata["trends"][market]["rows"][-1]
        if last["date"] != day or last["score"] != record["score"] or last["score_status"] != "verified":
            raise ValueError(f"{market} chart and observation differ")
        for signal, row in evidence["forward"][market].items():
            snap = metadata["snapshots"][market].get(signal)
            if (signal < evidence["start"] or not snap or row["score"] != snap["score"]
                    or row["formula"] != snap["calibration"]["sha256"]):
                raise ValueError(f"{market} forward record lacks original evidence")
    return manifest["version"]


if __name__ == "__main__":
    print(verify_public(Path(sys.argv[1])))
