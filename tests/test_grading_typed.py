import pytest

from app.core.exceptions import InvalidAnswerSubmissionError
from app.models.content.challenge import Challenge, ChallengeType
from app.models.content.challenge_option import ChallengeOption
from app.services.content.grading import grade_typed


def _challenge(word: str, kind: ChallengeType = ChallengeType.SELECT) -> Challenge:
    return Challenge(
        id="c",
        type=kind,
        options=[
            ChallengeOption(id="right", text=word, correct=True, order_index=1),
            ChallengeOption(id="wrong", text="other", correct=False, order_index=2),
        ],
    )


@pytest.mark.parametrize(
    ("word", "typed", "correct"),
    [
        ("love", "love", True),
        ("love", "  Love ", True),
        ("love", "loves", False),
        ("love", "other", False),
        ("love", "", False),
        ("love", "...", False),
        ("etc.", "etc", True),
        ("café", "cafe", True),
        ("vice versa", "vice  versa", True),
        ("vice versa", "viceversa", False),
        ("isn't", "is not", True),
        ("isn't", "isn’t", True),
        ("isn't", "isnt", False),
        ("won't open", "will not open", True),
        ("have been", "'ve been", True),
        ("sister's", "sisters", False),
    ],
)
def test_only_the_spelling_counts(word: str, typed: str, correct: bool) -> None:
    graded = grade_typed(_challenge(word), typed)
    assert graded.correct is correct
    assert graded.correct_option_ids == ["right"]


def test_a_sentence_to_order_cannot_be_typed() -> None:
    with pytest.raises(InvalidAnswerSubmissionError):
        grade_typed(_challenge("love", ChallengeType.ORDER), "love")
