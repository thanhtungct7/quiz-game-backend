"""The daily study streak, and the head start it buys in a match.

Pure functions with no I/O. `now` and `today` are always parameters.

Days are counted in the learner's own timezone, not UTC. With a UTC boundary a
Vietnamese student's day would roll over at 07:00 local time, breaking a streak
in the middle of a morning session.
"""

from datetime import UTC, date, datetime, timedelta, timezone

STREAK_TZ = timezone(timedelta(hours=7))


def today_in_streak_tz(now: datetime) -> date:
    """The calendar day `now` falls on, for streak purposes."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(STREAK_TZ).date()


def streak_after(current: int, last_active: date | None, today: date) -> int:
    """The streak once activity is recorded for `today`.

    Same day keeps it, the next day extends it, and any gap starts over at one.
    """
    if last_active is None:
        return 1
    if today == last_active:
        return max(1, current)
    if today == last_active + timedelta(days=1):
        return max(1, current) + 1
    return 1


def streak_as_of(current: int, last_active: date | None, today: date) -> int:
    """The streak as it stands on `today`, before any activity is recorded.

    `day_streak` is only ever rewritten by a learner studying -- see
    `streak_after` and its two callers -- so the stored number outlives the
    streak it describes: a column left at 5 on Monday still reads 5 on Friday.
    Every read goes through here instead, so a dead streak is neither shown on
    a card nor paid a combat buff on the strength of a week-old row.

    Yesterday still counts. The day is not over, `streak_after` would extend
    it, and a learner who studied last night must not open the app to a streak
    already written off. Anything older is gone. So is a day in the future,
    which means a clock that has been pushed backwards somewhere: an unknown
    gap is not evidence of a live streak.
    """
    if current <= 0 or last_active is None:
        return 0
    if last_active <= today <= last_active + timedelta(days=1):
        return current
    return 0
