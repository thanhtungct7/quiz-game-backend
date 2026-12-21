from datetime import UTC, datetime, timedelta

import pytest

from app.services.review.leitner import (
    INTERVAL_DAYS,
    MAX_BOX,
    after_review_correct,
    after_wrong,
    is_due,
)

NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)


def test_wrong_answer_goes_to_box_one_due_tomorrow() -> None:
    schedule = after_wrong(NOW)
    assert schedule.box == 1
    assert schedule.due_at == NOW + timedelta(days=1)
    assert schedule.mastered is False


@pytest.mark.parametrize(("box", "expected_box"), [(1, 2), (2, 3), (3, 4), (4, 5)])
def test_right_answer_moves_up_one_box(box: int, expected_box: int) -> None:
    schedule = after_review_correct(box, NOW)
    assert schedule.box == expected_box
    assert schedule.due_at == NOW + timedelta(days=INTERVAL_DAYS[expected_box])
    assert schedule.mastered is False


def test_intervals_grow_one_three_seven_fourteen_thirty() -> None:
    assert [INTERVAL_DAYS[box] for box in range(1, MAX_BOX + 1)] == [1, 3, 7, 14, 30]


def test_right_answer_in_last_box_masters_the_question() -> None:
    schedule = after_review_correct(MAX_BOX, NOW)
    assert schedule.mastered is True
    assert schedule.due_at is None
    assert schedule.box == MAX_BOX


def test_is_due() -> None:
    assert is_due(NOW - timedelta(seconds=1), False, NOW)
    assert is_due(NOW, False, NOW)
    assert not is_due(NOW + timedelta(seconds=1), False, NOW)
    assert not is_due(None, True, NOW)
    assert not is_due(NOW - timedelta(days=3), True, NOW)
