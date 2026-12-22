from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.content.challenge import ChallengeType
from app.schemas.content.course_content import ChallengePublicRead
from app.services.review.review_keys import AskAs, ReviewKind


class ReviewAnswerRequest(BaseModel):
    """One answer, in whichever shape the challenge takes (see AnswerCheckRequest)."""

    challenge_id: str
    selected_option_id: str | None = None
    selected_option_ids: list[str] | None = None
    # The word as spelled by the learner, for an item asked as TYPE.
    typed_text: str | None = Field(default=None, max_length=100)
    # Echoed from the session item, so an answer counts for what it was asked for.
    review_key: str | None = None


# --- remediation gate ---------------------------------------------------------


class RemediationBrief(BaseModel):
    lesson_id: str
    total: int
    remaining: int


class TypingHint(BaseModel):
    """What narrows a typed question down to one answer: several may fit it otherwise.

    Stored as `Challenge.typing_hint` by scripts/import_learning_path.py.
    """

    # One underscore per letter, the first one shown or not: "f_____ ___".
    pattern: str
    # Of a vocabulary word.
    meaning_vi: str = ""
    # The title of the grammar point.
    topic: str | None = None
    # A wrong form of the answer, to be put right.
    fix: str | None = None


class RemediationItemRead(BaseModel):
    # Not always the question that was missed: see LessonRemediationItem.
    challenge: ChallengePublicRead
    cleared: bool
    attempts: int
    # Set when the word is to be spelled out instead of chosen.
    typing: TypingHint | None = None


class RemediationRead(RemediationBrief):
    items: list[RemediationItemRead]


class RemediationAnswerResult(BaseModel):
    challenge_id: str
    correct: bool
    correct_option_ids: list[str]
    explanation: str | None
    remaining: int
    completed: bool
    # After a wrong answer: what to ask in its place, once the others are done.
    retry: RemediationItemRead | None = None


# --- notebook -----------------------------------------------------------------


class MistakeFilter(StrEnum):
    ACTIVE = "active"
    MASTERED = "mastered"
    ALL = "all"


class MistakeOptionRead(BaseModel):
    id: str
    text: str
    # None while the question sits on the learner's open Benchmark Exam paper.
    correct: bool | None
    image_src: str | None
    audio_src: str | None


class MistakeRead(BaseModel):
    challenge_id: str
    lesson_id: str
    lesson_title: str
    question: str
    type: ChallengeType
    options: list[MistakeOptionRead]
    correct_text: str | None
    explanation: str | None
    wrong_count: int
    box: int
    mastered: bool
    last_wrong_at: datetime
    due_at: datetime | None


class MistakePage(BaseModel):
    total: int
    items: list[MistakeRead]


# --- spaced review ------------------------------------------------------------


class ReviewSummary(BaseModel):
    due_count: int
    active_count: int
    mastered_count: int
    open_remediations: int


class ReviewSessionItem(BaseModel):
    challenge: ChallengePublicRead
    box: int
    kind: ReviewKind = ReviewKind.MISTAKE
    review_key: str | None = None
    # The challenge can always be answered as the choice it is stored as, which
    # is what a client that does not know `ask_as` does.
    ask_as: AskAs = AskAs.CHOICE
    # The word to say aloud, for LISTEN only.
    spoken: str | None = None
    # For TYPE only.
    typing: TypingHint | None = None


class ReviewSession(BaseModel):
    due_count: int
    items: list[ReviewSessionItem] = Field(default_factory=list)


class ReviewAnswerResult(BaseModel):
    challenge_id: str
    correct: bool
    correct_option_ids: list[str]
    explanation: str | None
    box: int
    mastered: bool
    next_due_at: datetime | None
