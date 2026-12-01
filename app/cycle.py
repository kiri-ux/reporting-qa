"""The monthly reporting cycle.

A cycle is named for the month the DATA covers - the "2026-07" cycle is July's
numbers, assembled and sent in August. Everything else follows from that:

  * Monthly reports are due for every client with an order live in July.
  * A lifetime report is due for every order that ENDED in the window running
    from July 1 through the 3rd business day of August. An order ending Aug 3
    is close enough to fold into this cycle; one ending on the 4th or 5th
    business day is not, and waits for next month.
  * The whole cycle goes out on the 5th business day of August.

BUSINESS DAYS SKIP FEDERAL HOLIDAYS, not just weekends. Counting weekdays only
is right for eight months of the year and quietly wrong for the other four -
January's MLK day, and the run of Thanksgiving, Christmas and New Year's that
lands squarely in the cycles nobody has slack to fix.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

# Which business day of the following month each thing happens on.
LIFETIME_CUTOFF_BDAY = 3     # orders ending on or before this join the cycle
DELIVERY_BDAY = 5            # the cycle is due out


# ---------------------------------------------------------------- holidays
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """The nth <weekday> of a month; n = -1 means the last one."""
    if n > 0:
        d = dt.date(year, month, 1)
        offset = (weekday - d.weekday()) % 7
        return d + dt.timedelta(days=offset + 7 * (n - 1))
    d = dt.date(year + (month == 12), (month % 12) + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: dt.date) -> dt.date:
    """A fixed-date holiday on a weekend is observed on the nearest weekday."""
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def federal_holidays(year: int) -> set[dt.date]:
    return {
        _observed(dt.date(year, 1, 1)),                    # New Year's Day
        _nth_weekday(year, 1, 0, 3),                       # MLK Day
        _nth_weekday(year, 2, 0, 3),                       # Presidents Day
        _nth_weekday(year, 5, 0, -1),                      # Memorial Day
        _observed(dt.date(year, 6, 19)),                   # Juneteenth
        _observed(dt.date(year, 7, 4)),                    # Independence Day
        _nth_weekday(year, 9, 0, 1),                       # Labor Day
        _nth_weekday(year, 10, 0, 2),                      # Columbus Day
        _observed(dt.date(year, 11, 11)),                  # Veterans Day
        _nth_weekday(year, 11, 3, 4),                      # Thanksgiving
        _observed(dt.date(year, 12, 25)),                  # Christmas
    }


def is_business_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in federal_holidays(d.year)


def nth_business_day(year: int, month: int, n: int) -> dt.date:
    """The nth business day of a month, counting from 1."""
    d, seen = dt.date(year, month, 1), 0
    while True:
        if is_business_day(d):
            seen += 1
            if seen == n:
                return d
        d += dt.timedelta(days=1)


# ---------------------------------------------------------------- the cycle
def period_bounds(period: str) -> tuple[dt.date, dt.date]:
    y, m = (int(x) for x in period.split("-"))
    start = dt.date(y, m, 1)
    end = dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)
    return start, end


def next_month(period: str) -> tuple[int, int]:
    y, m = (int(x) for x in period.split("-"))
    return (y + (m == 12), (m % 12) + 1)


@dataclass(frozen=True)
class Cycle:
    period: str                  # the month the data covers, "2026-07"
    starts_on: dt.date           # first day of that month
    ends_on: dt.date             # last day of that month
    lifetime_cutoff: dt.date     # 3rd business day of the following month
    due_on: dt.date              # 5th business day of the following month

    @property
    def label(self) -> str:
        return self.starts_on.strftime("%B %Y")

    def days_until_due(self, today: dt.date | None = None) -> int:
        return (self.due_on - (today or dt.date.today())).days

    def is_open(self, today: dt.date | None = None) -> bool:
        """Still being assembled - the data month is over but delivery is not."""
        t = today or dt.date.today()
        return self.ends_on < t <= self.due_on

    def needs_lifetime(self, ends_on: dt.date | None) -> bool:
        """An order ending inside the window owes a lifetime report in this
        cycle. The window deliberately reaches a few days past month end."""
        return bool(ends_on and self.starts_on <= ends_on <= self.lifetime_cutoff)

    def was_live(self, starts_on: dt.date | None, ends_on: dt.date | None) -> bool:
        """Delivered at some point during the data month, so it owes a monthly.

        A missing date is treated as open-ended rather than as a reason to
        exclude: a blank end date means still running, and dropping those would
        silently lose the longest campaigns.
        """
        if ends_on and ends_on < self.starts_on:
            return False
        if starts_on and starts_on > self.ends_on:
            return False
        return True


def month_label(value) -> str:
    """"2026-07" as "July 2026", everywhere a person reads it.

    The period is stored and compared as "2026-07" because it sorts, and it
    leaked onto the screen in a dozen places - a viewer head reading
    "Bloom Heating · 2026-07", a panel reading "delivered impressions in
    2026-07", a cycle dropdown of nothing but hyphenated numbers - while the
    board next to them said "July 2026 reports". Same month, two names, one
    screen.

    Anything that is not a period comes back untouched, so this is safe on a
    value that might be blank or might hold something else entirely.
    """
    s = str(value or "")
    if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit():
        try:
            return dt.date(int(s[:4]), int(s[5:]), 1).strftime("%B %Y")
        except ValueError:
            return s
    return s


def cycle_for(period: str) -> Cycle:
    start, end = period_bounds(period)
    y, m = next_month(period)
    return Cycle(period=period, starts_on=start, ends_on=end,
                 lifetime_cutoff=nth_business_day(y, m, LIFETIME_CUTOFF_BDAY),
                 due_on=nth_business_day(y, m, DELIVERY_BDAY))


def current_period(today: dt.date | None = None) -> str:
    """The cycle people are working on right now.

    Through the delivery date it is last month's data. Once that has shipped
    the useful default rolls forward, so the board is never showing a finished
    cycle to someone who came to work on the live one.
    """
    t = today or dt.date.today()
    prev = (t.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    return prev if t <= cycle_for(prev).due_on else t.strftime("%Y-%m")


def recent_periods(n: int = 13, today: dt.date | None = None) -> list[str]:
    """Newest first, starting at the current cycle."""
    y, m = (int(x) for x in current_period(today).split("-"))
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


# ----------------------------------------------------------- the pinned cycle
# THE PIN IS SET FROM THE BOARD, not the config file. The person who knows the
# month has rolled is not the person who can deploy, and a deploy to move one
# string left the board on last month for days. The config value is only the
# fallback for a database with no pin in it; blank there means follow the
# calendar.
#
# Cached for fifteen seconds for the same reason the check switches are: it is
# read on every page, and the other gunicorn worker catching up within fifteen
# seconds is the lag the board already has on everything a person changes.
# A database that cannot be read falls back to the config value rather than
# failing the page.
PIN_KEY = "default_period"
_PIN_TTL = 15.0
_pin_cache: dict = {"at": -_PIN_TTL, "value": None, "db": None}


def _read_pin() -> str | None:
    import time

    from .config import settings
    # Keyed on the database too, so a cached answer never outlives the
    # database it was read from (the tests swap one in per fixture).
    if (_pin_cache["db"] == settings.database_url
            and time.monotonic() - _pin_cache["at"] < _PIN_TTL):
        return _pin_cache["value"]
    value = None
    try:
        from sqlalchemy import select

        from .db import AppSetting, SessionLocal
        db = SessionLocal()
        try:
            row = db.scalar(select(AppSetting).where(AppSetting.key == PIN_KEY))
            value = row.value if row else None
        finally:
            db.close()
    except Exception:                                            # noqa: BLE001
        value = None
    _pin_cache.update(at=time.monotonic(), value=value, db=settings.database_url)
    return value


def pinned_period() -> str:
    """The pinned cycle, or "" when the board follows the calendar."""
    from .config import settings
    pin = _read_pin()
    return settings.default_period if pin is None else pin


def working_period(today: dt.date | None = None) -> str:
    """The cycle the board lands on when no period is asked for."""
    return pinned_period() or current_period(today)


def pick_period(period: str | None) -> str:
    """The cycle a page was asked for, or the working one.

    A link pasted with the month name stuck to it - "2026-11. November" - took
    the whole board down with a ValueError. The YYYY-MM at the front is the
    request; anything that has none is no request at all.
    """
    import re
    m = re.match(r"\s*(\d{4})-(0[1-9]|1[0-2])", period or "")
    return f"{m.group(1)}-{m.group(2)}" if m else working_period()


def set_working_period(db, period: str, who: str = "") -> None:
    """Pin the board to `period`; "" goes back to following the calendar."""
    from sqlalchemy import select

    from .db import AppSetting
    import re
    if period and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        raise ValueError(period)
    row = db.scalar(select(AppSetting).where(AppSetting.key == PIN_KEY))
    if row is None:
        row = AppSetting(key=PIN_KEY)
        db.add(row)
    row.value = period
    row.changed_by = who[:128]
    row.changed_at = dt.datetime.utcnow()
    db.commit()
    _pin_cache["at"] = -_PIN_TTL
