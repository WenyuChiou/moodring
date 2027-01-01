"""Quarantine a single TXO close during exchange maintenance until TAIFEX returns."""
from collections import Counter
from datetime import date
import math
import re

import pandas as pd

from src import behavior as b


KEYS = ("tw-options", "tw-puts")
SOURCE = "FinMind provisional"


def confirmed_pair(pending, day, get):
    """Confirm yesterday even if the regular table has rolled into a new month."""
    older = date.fromisoformat(pending)
    raw = get(b.PC)
    pairs = b.put_gap(raw)
    if max(pairs) > day or older >= day:
        raise ValueError("invalid TXO confirmation day")
    if older in pairs:
        return pairs[older]
    counts = b._official_option_counts(get(b.PC_EXCEL), older, asof=day)
    return b._book_shares(*counts)


def _session_book(rows, day):
    if len(rows) < 1000:
        raise ValueError("truncated TXO session")
    shares = b.option_book(rows, day)
    oi, flow, total, night = {}, Counter(), Counter(), set()
    for row in rows:
        month = row["contract_date"]
        strike = row["strike_price"]
        if (type(strike) not in (int, float) or not float(strike).is_integer()
                or type(row["volume"]) is not int or type(row["open_interest"]) is not int):
            raise ValueError("unexpected TXO quantity")
        key = (month, strike, row["call_put"])
        late = row["trading_session"] == "after_market"
        total[late] += row["volume"]
        flow[key] += row["volume"]
        if late:
            night.add(key)
        else:
            oi[key] = row["open_interest"]
    if not night <= oi.keys() or min(total[False], total[True]) <= 0:
        raise ValueError("unpaired TXO sessions")
    return shares, oi, night, flow, total


def _verify_dealers(get, daily):
    # Both buy and sell sides are included in each session's broker report.
    index = pd.DatetimeIndex(sorted(daily))
    raw = b._finmind(get, "TaiwanOptionDealerTradingVolumeDaily", index, "TXO")
    buckets = {(day, night): {} for day in daily for night in (False, True)}
    for row in b.finmind_rows(raw):
        group = (date.fromisoformat(row["date"]), row["is_after_hour"])
        member, size = row["dealer_code"], row["volume"]
        if (row["option_id"] != "TXO" or type(group[1]) is not bool or group not in buckets
                or not re.fullmatch("[A-Z0-9]{7}", member) or member in buckets[group]
                or type(size) is not int or size < 0):
            raise ValueError("invalid TXO dealer session")
        buckets[group][member] = size
    for (day, night), members in buckets.items():
        if (len(members) < 2 or members.keys() != buckets[min(daily), False].keys()
                or sum(members.values()) != 2 * daily[day][night]):
            raise ValueError("unmatched TXO dealer volume")


def provisional(key, book, get, anchors):
    """A missing two-sided strike can pass an ordinary put/call pair check."""
    day = book.day
    index = b._days("XTAI", day, 1)
    prev = index[-1].date()
    prior = b.finmind_rows(b._finmind(get, "TaiwanOptionDaily", index, "TXO"))
    baseline, before, _, _, totals = _session_book(prior, prev)
    for name, expected in zip(KEYS, baseline, strict=True):
        item = anchors[name].get(prev.isoformat())
        if (not item or "provisional" in item or item["period"] != prev.isoformat()
                or not item["receipts"] or type(item["value"]) not in (int, float)
                or not math.isclose(item["value"], expected, rel_tol=0, abs_tol=1e-9)):
            raise ValueError("unverified previous TXO session")
    values, after, night, flow, today = _session_book(book.rows, day)
    live = {k: v for k, v in before.items() if b._scheduled_expiry(k[0]) > prev}
    if not live or not live.keys() <= night:
        raise ValueError("missing live TXO strikes")
    for contract, count in after.items():
        expiry = b._scheduled_expiry(contract[0])
        # TAIFEX clearing FAQ 41. Offsets can reduce open interest without a trade.
        if expiry <= prev or (expiry > day and count - live.get(contract, 0) > flow[contract]):
            raise ValueError("impossible TXO interest change")
    _verify_dealers(get, {prev: totals, day: today})
    return dict(period=day.isoformat(), value=values[KEYS.index(key)], provisional="finmind")
