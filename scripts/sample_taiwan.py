"""Retain counts and source hashes only, for the fixed pre-holdout CNYes sample."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import sleep

import pandas as pd

from scripts.collect_investors import download
from src.local_media import taiwan, taiwan_url


def collect(directory):
    directory.mkdir(exist_ok=True, parents=True)
    for stamp in pd.date_range("2016-01-31", "2026-08-31", freq="ME"):
        period = stamp.date()
        target = directory / f"{period}.json"
        if target.is_file():
            continue
        url = taiwan_url(period)
        try:
            raw = download(url)
            summary = taiwan(raw, period)
            row = dict(period=str(period), **summary, url=url, sha256=sha256(raw).hexdigest(),
                       retrieved=datetime.now(timezone.utc).isoformat())
        except Exception as err:
            print(period, "unavailable", type(err).__name__, str(err)[:70], flush=True)
        else:
            target.write_text(json.dumps(row, allow_nan=False)+"\n", encoding="utf-8")
            print(period, row["n"], row["negative"], row["positive"], flush=True)
        sleep(1)
    print("available months", len(list(directory.glob("*.json"))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    collect(parser.parse_args().directory)
