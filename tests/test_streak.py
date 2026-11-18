from datetime import UTC, date, datetime, timedelta

from app.services.game.streak import (
    STREAK_TZ,
    streak_after,
    streak_as_of,
    today_in_streak_tz,
)

TODAY = date(2026, 8, 29)


def test_the_first_day_starts_a_streak() -> None:
    assert streak_after(0, None, TODAY) == 1


def test_more_activity_on_the_same_day_changes_nothing() -> None:
    assert streak_after(6, TODAY, TODAY) == 6


def test_the_next_day_extends_the_streak() -> None:
    assert streak_after(6, TODAY - timedelta(days=1), TODAY) == 7


def test_a_missed_day_starts_over() -> None:
    assert streak_after(30, TODAY - timedelta(days=2), TODAY) == 1
    assert streak_after(30, TODAY - timedelta(days=90), TODAY) == 1


def test_a_streak_is_never_zero_once_there_is_activity() -> None:
    # A stored zero alongside a recorded last-active day is inconsistent state
    # (a profile written before streaks existed). It is read as one rather than
    # left at zero, so recording today produces a real streak either way.
    assert streak_after(0, TODAY, TODAY) == 1
    assert streak_after(0, TODAY - timedelta(days=1), TODAY) == 2


def test_the_day_boundary_follows_the_learner_not_utc() -> None:
    # 23:30 in UTC+7 is still the same study day, though it is already
    # tomorrow in UTC+8 and still yesterday afternoon in UTC.
    late_evening = datetime(2026, 8, 29, 23, 30, tzinfo=STREAK_TZ)
    assert today_in_streak_tz(late_evening) == TODAY
    assert today_in_streak_tz(late_evening.astimezone(UTC)) == TODAY


def test_a_morning_session_is_not_yesterday() -> None:
    # 07:00 local is 00:00 UTC: with a UTC boundary this would have rolled the
    # day over in the middle of a morning session.
    morning = datetime(2026, 8, 29, 7, 0, tzinfo=STREAK_TZ)
    assert today_in_streak_tz(morning) == TODAY


def test_a_naive_timestamp_is_read_as_utc() -> None:
    assert today_in_streak_tz(datetime(2026, 8, 29, 12, 0)) == TODAY


def test_a_streak_touched_today_reads_as_it_stands() -> None:
    assert streak_as_of(6, TODAY, TODAY) == 6


def test_yesterday_still_counts_because_the_day_is_not_over() -> None:
    # The learner studied last night and has until midnight to keep it. Writing
    # this off would show 0 to someone whose next lesson makes it 7.
    assert streak_as_of(6, TODAY - timedelta(days=1), TODAY) == 6


def test_a_streak_nobody_kept_up_is_gone_on_read() -> None:
    # The column still says 30 -- nothing rewrites it until the next lesson --
    # but there is no streak to show, and no buff to pay for one.
    assert streak_as_of(30, TODAY - timedelta(days=2), TODAY) == 0
    assert streak_as_of(30, TODAY - timedelta(days=90), TODAY) == 0


def test_no_activity_ever_is_no_streak() -> None:
    assert streak_as_of(0, None, TODAY) == 0
    # Inconsistent state, the other way round from the one `streak_after`
    # tolerates: a number with no day behind it cannot be placed in time, so it
    # is not shown.
    assert streak_as_of(5, None, TODAY) == 0


def test_a_last_active_day_in_the_future_is_not_a_live_streak() -> None:
    # A clock pushed backwards, on the phone or on the server. An unknown gap
    # is not evidence either way, and the generous reading is the one that
    # tells a learner their streak is safe when it is not.
    assert streak_as_of(6, TODAY + timedelta(days=1), TODAY) == 0


def test_reading_then_recording_agrees_with_recording_alone() -> None:
    # The pair has to compose: whatever a card shows, finishing a lesson today
    # must land on the number `streak_after` would have produced from the
    # stored row. Otherwise a streak would visibly jump on settlement.
    for gap in range(0, 5):
        last = TODAY - timedelta(days=gap)
        shown = streak_as_of(6, last, TODAY)
        after = streak_after(6, last, TODAY)
        assert after == (shown + 1 if gap == 1 else max(1, shown)), gap
