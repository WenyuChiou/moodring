"""Native trading calendars with exchange closures missing from the pinned library."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pandas_market_calendars as mcal

# First-party evidence and its acquisition hashes: reports/evidence/calendar-notices/.
# These are full-day equity closures. Half-day and DST timings remain with the
# exchange calendar. The uncorrected calendar is used only for sealed older replays.
CLOSURES = {
    "XTAI": frozenset({
        date(2026, 7, 10), date(2026, 10, 23),
        # Settlement-only sessions and observed holidays confirmed in twse-2027.json.
        date(2027, 2, 2), date(2027, 2, 3), date(2027, 4, 6), date(2027, 12, 24),
    }),
    "XKRX": frozenset({date(2026, 6, 3), date(2026, 7, 17)}),
}

class _NoticeCalendar:
    def __init__(self, base, closures):
        self.base = base
        self.closures = pd.DatetimeIndex(sorted(closures))

    def schedule(self, start_date, end_date, tz="UTC", start="market_open", end="market_close",
                 force_special_times=True, *args, **kwargs):
        schedule = self.base.schedule(start_date, end_date, tz, start, end, force_special_times,
                                      *args, **kwargs)
        # KRX delayed only the regular session open for its 2027 opening ceremony.
        # https://kind.krx.co.kr/external/2026/12/17/000119/20261216003059/99303.htm
        if self.base.name == "XKRX" and force_special_times is not None and "market_open" in schedule:
            day = pd.Timestamp("2027-01-04")
            if day in schedule.index:
                opening = pd.Timestamp(datetime.combine(day.date(), time(10)), tz="Asia/Seoul")
                schedule.at[day, "market_open"] = opening.tz_convert(schedule["market_open"].dt.tz)
        return schedule.loc[~schedule.index.normalize().tz_localize(None).isin(self.closures)]

    def valid_days(self, *args, **kwargs):
        days = self.base.valid_days(*args, **kwargs)
        return days[~days.normalize().tz_localize(None).isin(self.closures)]


def _easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday (Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


class _StoxxEuropeCalendar:
    """STOXX Europe dissemination sessions for the SX5E EUR price index.

    STOXX defines this calendar as every weekday except New Year's Day, Good
    Friday, Easter Monday, 25 December and 26 December.  SX5E calculates from
    09:00 through 18:00 CET/CEST; the latter is the completed-session cutoff.
    """

    tz = ZoneInfo("Europe/Paris")

    @staticmethod
    def _holidays(year: int) -> set[date]:
        easter = _easter_sunday(year)
        return {
            date(year, 1, 1), easter - timedelta(days=2), easter + timedelta(days=1),
            date(year, 12, 25), date(year, 12, 26),
        }

    @classmethod
    def _sessions(cls, start_date, end_date) -> pd.DatetimeIndex:
        start = pd.Timestamp(start_date).date()
        end = pd.Timestamp(end_date).date()
        days = pd.date_range(start, end, freq="B")
        holidays = set().union(*(cls._holidays(year) for year in range(start.year, end.year + 1)))
        return days[~pd.Index(days.date).isin(holidays)]

    def schedule(self, start_date, end_date, *args, **kwargs):
        sessions = self._sessions(start_date, end_date)
        opens = [pd.Timestamp(datetime.combine(day.date(), time(9)), tz=self.tz) for day in sessions]
        closes = [pd.Timestamp(datetime.combine(day.date(), time(18)), tz=self.tz) for day in sessions]
        return pd.DataFrame({"market_open": opens, "market_close": closes}, index=sessions)

    def valid_days(self, start_date, end_date, *args, **kwargs):
        return self._sessions(start_date, end_date).tz_localize("UTC")


def get_calendar(name, *, legacy=False, history_recovery=False):
    if name == "STOXX_EUROPE":
        return _StoxxEuropeCalendar()
    base = mcal.get_calendar(name)
    if not legacy:
        closures = CLOSURES.get(name, frozenset())
        if name == "XTAI" and history_recovery:
            # Later evidence for the archive audit. Earlier sealed reports use the original calendar.
            # See reports/evidence/history-recovery/tw-closures.json.
            closures = closures | {date(2011, 5, 2), date(2022, 2, 4),
                                   date(2023, 1, 18), date(2024, 10, 31)}
        if closures:
            return _NoticeCalendar(base, closures)
    return base
