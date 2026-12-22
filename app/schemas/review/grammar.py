from pydantic import BaseModel, Field

from app.schemas.content.lesson_guide import GrammarTip


class GrammarPointStats(BaseModel):
    """How the learner stands on one grammar point they have learnt."""

    review_key: str
    title: str
    cefr_level: str
    # Over their last few answers about it, not all time: what counts is now.
    recent_correct: int
    recent_total: int
    weak: bool
    box: int
    mastered: bool
    tip: GrammarTip | None


class GrammarOverview(BaseModel):
    points: list[GrammarPointStats] = Field(default_factory=list)
