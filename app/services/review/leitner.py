"""The Leitner schedule behind spaced review. Pure functions, no I/O.

It schedules two things alike: questions answered wrong, and the words, phrases
and grammar points of completed lessons.

A question enters box 1 the moment it is answered wrong and comes back the next
day. Every right answer in a review session moves it up a box and pushes the
next showing further out; a right answer in the last box means it is learnt
and it leaves the queue. Any wrong answer, anywhere, drops it back to box 1.

Answering it right inside a post-battle remediation does *not* move it: that is
the learner fixing a mistake minutes after making it, which says nothing yet
about whether it will be remembered next week.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from app.services.game.streak import STREAK_TZ, today_in_streak_tz

MIN_BOX = 1
MAX_BOX = 5

# Days until the next showing once a question has *reached* this box.
INTERVAL_DAYS: dict[int, int] = {1: 1, 2: 3, 3: 7, 4: 14, 5: 30}


@dataclass(frozen=True)
class Schedule:
    box: int
    due_at: datetime | None
    mastered: bool


def _days_from(now: datetime, days: int) -> datetime:
    """The start of that day for the learner, so everything a day holds is due
    from its morning whatever hour it was last studied at."""
    day = today_in_streak_tz(now) + timedelta(days=days)
    return datetime.combine(day, time.min, tzinfo=STREAK_TZ).astimezone(UTC)


def after_wrong(now: datetime) -> Schedule:
    """Back to the first box, due again tomorrow."""
    return Schedule(
        box=MIN_BOX, due_at=_days_from(now, INTERVAL_DAYS[MIN_BOX]), mastered=False
    )


def after_review_correct(box: int, now: datetime) -> Schedule:
    """One box up, or learnt when it was already in the last one."""
    if box >= MAX_BOX:
        return Schedule(box=MAX_BOX, due_at=None, mastered=True)
    next_box = max(MIN_BOX, box + 1)
    return Schedule(
        box=next_box, due_at=_days_from(now, INTERVAL_DAYS[next_box]), mastered=False
    )


def after_learnt(missed: bool, now: datetime) -> Schedule:
    """First schedule of something whose lesson was just completed: tomorrow if
    the lesson caught the learner out on it, a box further when it did not."""
    box = MIN_BOX if missed else MIN_BOX + 1
    return Schedule(box=box, due_at=_days_from(now, INTERVAL_DAYS[box]), mastered=False)


def is_due(due_at: datetime | None, mastered: bool, now: datetime) -> bool:
    return not mastered and due_at is not None and due_at <= now
