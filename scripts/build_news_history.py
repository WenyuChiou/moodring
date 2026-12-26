"""Extract research-only releases from archived public inputs, without publishing text."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tarfile

import pandas as pd

from scripts.return_model_research import RESERVED_FROM
from src import news_sources as news

END = pd.Timestamp(RESERVED_FROM)
START = pd.Timestamp("2016-01-01")


def extract(raw, output):
    output.mkdir(exist_ok=True, parents=True)
    manifest = {}

    def read(name):
        body = (raw/name).read_bytes()
        meta = json.loads((raw/(name+".meta")).read_bytes())
        if sha256(body).hexdigest() != meta["sha256"] or meta["status"] != 200:
            raise ValueError(f"source mismatch {name}")
        manifest[name] = meta
        return body

    def save(key, records):
        df = pd.DataFrame(records, columns=["period", "ready", "value"]).sort_values("ready")
        df = df.loc[(df.period >= START) & (df.ready < END)]
        if df.empty or df.ready.duplicated().any() or (df.ready <= df.period).any():
            raise ValueError(f"invalid release dates {key}")
        df.to_csv(output/f"{key}.csv", index=False)
        print(key, len(df), df.iloc[0].ready.date(), df.iloc[-1].ready.date(), flush=True)

    releases = {"global": [], **{m: [] for m in news.COUNTRY}}
    for year in range(2021, END.year+1):
        body = read(f"gpr_vintages_{year}.tar.xz")
        with tarfile.open(fileobj=BytesIO(body), mode="r|xz") as archive:
            for member in archive:
                match = re.fullmatch(r"data_gpr_(export|daily_recent)_(\d{6}|\d{8})\.dta",
                                     Path(member.name).name)
                if not match or not member.isfile():
                    continue
                if member.size > 32_000_000:
                    raise ValueError("unexpected vintage size")
                daily = match[1] == "daily_recent"
                stamp = pd.to_datetime(match[2], format="%Y%m%d" if daily else "%Y%m")
                ready = stamp + (pd.Timedelta(days=2) if daily else pd.offsets.MonthBegin(1))
                if ready >= END:
                    continue
                df = pd.read_stata(BytesIO(archive.extractfile(member).read()), convert_categoricals=False)
                for key in (["global"] if daily else news.COUNTRY):
                    s = news.daily_gpr(df) if daily else news.regional_gpr(df, key)
                    s = s.loc[(s.index < stamp) & (s.index >= START)]
                    if s.empty:
                        raise ValueError(f"empty archive {member.name}")
                    releases[key].append((ready, s))
        print("read", year, [len(v) for v in releases.values()], flush=True)
    for key, vintages in releases.items():
        vintages.sort(key=lambda x: x[0])
        first, s = vintages[0]
        if first >= pd.Timestamp("2022-04-01"):
            raise ValueError("missing early archives")
        if key == "global":
            seed = [(d, d+pd.Timedelta(days=3), v) for d, v in s.items() if d.weekday() == 6]
        else:
            seed = [(d, d+pd.offsets.MonthBegin(2), v) for d, v in s.items()]
        # Seed is only for fitting. Test rows require a dated archive.
        rows = [row for row in seed if row[1] < first]
        rows.extend((s.index[-1], ready, s.iloc[-1]) for ready, s in vintages)
        save(key, rows)
    save("sentiment", [(d, d+pd.Timedelta(days=10), v) for d, v in news.sentiment(read("fr_fixed")).items()])
    days = {}
    for month in pd.date_range(START, END, freq="MS"):
        key = "wiki" if month == pd.Timestamp("2022-01-01") else f"wiki-{month:%Y-%m}"
        rows = news.events(read(key), month.date())
        days.update({d: v for d, v in rows.items() if d < END.date()})
        if month.month == 1:
            print("events through", month.date(), len(days), flush=True)
    counts = pd.DataFrame.from_dict(days, orient="index", columns=["items", "adverse", "relief"]).sort_index()
    counts.to_csv(output/"counts.csv", index_label="day")
    print(counts.sum().to_dict(), counts.groupby(pd.to_datetime(counts.index).year).size().to_dict())
    save("events", [(pd.Timestamp(d), pd.Timestamp(d)+pd.Timedelta(days=2), v)
                    for d, v in news.weekly(days).items()])
    (output/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    extract(**vars(parser.parse_args()))
