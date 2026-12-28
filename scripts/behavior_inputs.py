"""Build auditable research inputs without collapsing missing exchange sessions."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from scripts.return_model_research import RESERVED_FROM, read_prices
from scripts.study_investors import ETF, ROOT
from scripts.study_news import digest
from src import behavior as b
from src.market_sessions import get_calendar
from src.publication import MARKET_CALENDARS

# Confirmed in TWSE MI_5MINS_HIST monthly reports. Do not change frozen earlier
# studies or extrapolate these historical exceptions to future holidays.
TW_EXTRAS = pd.to_datetime([
    "2006-10-14", "2007-03-03", "2007-04-14", "2007-06-23", "2007-09-29",
    "2009-01-10", "2009-01-17", "2009-06-06", "2010-02-06", "2012-02-04",
    "2012-03-03", "2012-12-22", "2013-02-23", "2013-09-14", "2014-12-27",
    "2016-01-30", "2016-06-04", "2016-09-10", "2017-02-18", "2017-06-03",
    "2017-09-30", "2018-03-31", "2018-12-22",
])
START = pd.Timestamp("2016-01-01")
END = pd.Timestamp(RESERVED_FROM) - pd.Timedelta(days=1)


def sessions(market, start=START, end=END):
    cal = get_calendar(MARKET_CALENDARS[market][0], history_recovery=True)
    days = cal.valid_days(start, end).tz_localize(None)
    if market == "tw":
        days = days.difference(pd.DatetimeIndex(["2005-05-02"])).union(
            TW_EXTRAS[(TW_EXTRAS >= start) & (TW_EXTRAS <= end)])
    return days


def daily(path, grid, *, required=True, allow_closed_zero=False):
    frame = pd.read_csv(path, parse_dates=["date"], index_col="date")
    if allow_closed_zero:
        # Some vendors insert zero-volume rows for unscheduled weather closures.
        placeholder = (~frame.index.isin(grid) & frame.volume.eq(0)
                       & (frame.index >= grid[0]) & (frame.index <= grid[-1]))
        frame = frame.loc[~placeholder]
    if (frame.empty or not frame.index.is_unique or not frame.index.is_monotonic_increasing
            or frame.index.hasnans or not frame.index.isin(grid).all()
            or required and not frame.index.equals(grid)
            or np.isinf(frame.to_numpy(float)).any()):
        raise ValueError(f"invalid daily dates or values in {path.name}")
    return frame.reindex(grid)


def prices(market, inputs, folder, early=False):
    if early:
        grid = sessions(market, pd.Timestamp("2003-01-01"), pd.Timestamp("2015-12-31"))
        p = daily(folder/f"early-{market}.csv", grid)
    else:
        prior = json.loads((ROOT/"reports/investor-study.json").read_bytes())["markets"][market]
        source = inputs/f"{market}-study.csv"
        if digest(source) != prior["price_sha256"]:
            raise ValueError("changed index input")
        grid = sessions(market)
        values = read_prices(source)
        if market == "jp":
            # Japan Cabinet Office holiday register, Marine Day. The frozen
            # vendor row repeated Friday's close without reporting volume.
            values = [row for i, row in enumerate(values)
                      if not (row[0].isoformat() == "2018-07-16" and row[2] is None and i > 0
                              and values[i-1][0].isoformat() == "2018-07-13" and row[1] == values[i-1][1])]
        p = pd.DataFrame({"close": [v[1] for v in values]}, index=pd.to_datetime([v[0] for v in values]))
        if not p.index.equals(grid):
            raise ValueError(f"unresolved {market} calendar")
    if not np.isfinite(p.close).all() or p.close.min() <= 0:
        raise ValueError("incomplete index history")
    return p


def audited(path):
    meta = json.loads(path.with_suffix(path.suffix+".meta").read_bytes())
    if meta["status"] != 200 or meta["sha256"] != digest(path):
        raise ValueError(f"input validation failed for {path.name}")
    return path.read_bytes()


# A single request can succeed with only the tail of the requested history.
# Overlap the institutional books. Each interval must be complete in isolation.
BOOK_RANGES = (("2016-01-01", "2018-12-31"), ("2018-12-01", "2021-12-31"),
               ("2021-12-01", "2024-12-31"), ("2024-12-01", "2026-09-10"))
FUTURE_RANGES = (("2016-01-01", "2018-12-31"), ("2019-01-01", "2021-12-31"),
                 ("2022-01-01", "2024-12-31"), ("2025-01-01", "2026-09-10"))


def merge_mini_books(parts, grid):
    """Reconcile both sides of every institutional book, including overlaps."""
    def pairs(days):
        return {(d.isoformat(), group) for d in days.date for group in ("自營商", "投信", "外資")}

    merged, balances = {}, {}
    for days, rows in parts:
        expected = pairs(days)
        for row in rows:
            key = row["date"], row["institutional_investors"]
            if row["futures_id"] != "MTX" or key not in expected:
                raise ValueError("unexpected or duplicate MTX book")
            expected.remove(key)
            sides = tuple(b._count(row[side + "_open_interest_balance_volume"])
                          for side in ("long", "short"))
            if balances.setdefault(key, sides) != sides:
                raise ValueError("conflicting MTX books")
            merged[key] = row
        if expected:
            raise ValueError("incomplete MTX book segment")
    if not merged or merged.keys() != pairs(grid):
        raise ValueError("incomplete MTX history")
    return list(merged.values())


def mini_history(raw, grid):
    parts = []
    for start, end in BOOK_RANGES:
        days = grid[(grid >= start) & (grid <= end)]
        rows = b.finmind_rows(raw(f"TaiwanFuturesInstitutionalInvestors-{start}-{end}"))
        parts.append((days, rows))
    books = merge_mini_books(parts, grid)
    frames = []
    for start, end in FUTURE_RANGES:
        rows = b.finmind_rows(raw(f"TaiwanFuturesDaily-{start}-{end}"))
        if {r["date"] for r in rows} != {d.isoformat() for d in grid[(grid >= start) & (grid <= end)].date}:
            raise ValueError("unexpected MTX futures dates")
        frames.extend(rows)
    return b.mini_positions(books, frames, official=False)


def taiwan_inputs(sources, archive):
    """FinMind snapshots + TAIFEX TXO monthly pages from the investor study."""
    def raw(key):
        return audited(sources/(key+".json"))

    grid = sessions("tw")
    mini = mini_history(raw, grid)
    puts = {}
    for month in pd.period_range(START, END, freq="M"):
        rows = b.put_gap(audited(archive/"archives"/f"twp-{month}"), html=True)
        if any(str(d)[:7] != str(month) for d in rows):
            raise ValueError("wrong option month")
        puts.update({d: v for d, v in rows.items() if d < RESERVED_FROM})
    values = b._table(puts, ["put_volume", "puts"], grid)
    prior = pd.read_csv(archive/"factors/tw-options.csv", index_col="period", parse_dates=True)
    if not np.allclose(prior.value.reindex(grid), values.put_volume, atol=1e-8, rtol=0):
        raise ValueError("inconsistent option history")
    values["mini"] = pd.Series(mini).rename(index=pd.Timestamp).reindex(grid)
    for k in ("00631L", "00632R", "0050"):
        series = b.trading_value(raw("finmind-"+k), k)
        values[k] = pd.Series(series).rename(index=pd.Timestamp).reindex(grid)
    values["inverse"] = b.inverse_share(values["00631L"], values["00632R"], grid)
    margin = b.margin_activity(audited(archive/"inputs/tw_m"))
    financing = b.financing({d: v for d, v in margin.items() if d < RESERVED_FROM}, grid)
    return values[["mini", "put_volume", "puts", "inverse"]].join(financing), values["0050"]


def etf_inputs(folder, market, executable):
    grid = sessions("us")
    def quotes(ticker):
        return daily(folder/(ticker+".csv"), grid, required=False)

    q = quotes(ETF[market])
    traded = daily(executable, grid)
    if (not np.isfinite(traded.close).all() or traded.close.min() <= 0
            or not np.allclose(q.adj.pct_change(fill_method=None).iloc[1:],
                               traded.close.pct_change(fill_method=None).iloc[1:], atol=1e-5, rtol=0)):
        raise ValueError("ETF history disagrees with execution quotes")
    f = pd.DataFrame({"pressure": b.closing_pressure(q),
                      "credit": b.relative_return(quotes("HYG").adj, quotes("IEF").adj)})
    if market == "us":
        f["breadth"] = b.relative_return(quotes("RSP").adj, q.adj)
    return f


def taiwan_execution(folder, amounts):
    """Never trade the exchange suspension or a vendor's zero-volume placeholder."""
    quotes = daily(folder/"0050.TW.csv", amounts.index, required=False, allow_closed_zero=True)
    ok = amounts.gt(0) & quotes.volume.gt(0) & quotes.adj.gt(0) & quotes.close.gt(0)
    return quotes.adj.where(ok).rename("close")



# Exclude the entire backlog windows, even when some weeks later caught up in
# seven days. Keep dated empty rows to prevent a merge from carrying old data.
BACKLOGS = (("2018-12-24", "2019-03-12"), ("2023-01-31", "2023-03-14"),
            ("2025-09-30", "2025-12-16"))


def disclosures(raw):
    values = b.cot_positions(raw)
    out = pd.Series(values, name="small").sort_index()
    out.index = pd.to_datetime(out.index)
    if (out.index.min() != pd.Timestamp("2016-01-05") or out.index.max() != pd.Timestamp("2026-09-08")
            or not out.index.to_series().diff().dt.days.dropna().between(6, 8).all()):
        raise ValueError("CFTC report grid incomplete")
    for first, last in BACKLOGS:
        out.loc[first:last] = np.nan
    return out


def us_inputs(folder):
    grid = sessions("us")
    snapshots = {b.CBOE.format(k): audited(folder/(k+"-raw.csv"))
                 for k in ("VIX", "VIX9D", "VIX3M", "VVIX")}
    daily_inputs = pd.DataFrame({k: b.us_option_series(k, grid, snapshots.__getitem__)
                                 for k in ("vix", "term", "convexity")})
    return daily_inputs, disclosures(audited(folder/"gpe5-46if-study.json"))
