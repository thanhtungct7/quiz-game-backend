from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review.grammar import GrammarAnswer, GrammarPoint
from app.models.review.review_item import ReviewItem


@dataclass(frozen=True)
class LastAnswer:
    correct: bool
    answered_at: datetime


class GrammarRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def learnt_points(self, user_id: str) -> Sequence[tuple[GrammarPoint, ReviewItem]]:
        """The points of every lesson completed, in the order they are taught."""
        statement = (
            select(GrammarPoint, ReviewItem)
            .join(ReviewItem, ReviewItem.review_key == GrammarPoint.review_key)
            .where(ReviewItem.user_id == user_id)
            .order_by(GrammarPoint.order_index)
        )
        return [(row[0], row[1]) for row in (await self.db.execute(statement)).all()]

    async def recent_results(self, user_id: str, last: int) -> dict[str, tuple[int, int]]:
        """key -> (right, answered) over the `last` answers about each point."""
        ranked = (
            select(
                GrammarAnswer.review_key,
                GrammarAnswer.correct,
                func.row_number()
                .over(
                    partition_by=GrammarAnswer.review_key,
                    order_by=(GrammarAnswer.answered_at.desc(), GrammarAnswer.id),
                )
                .label("age"),
            )
            .where(GrammarAnswer.user_id == user_id)
            .subquery()
        )
        statement = (
            select(
                ranked.c.review_key, func.count().filter(ranked.c.correct), func.count()
            )
            .where(ranked.c.age <= last)
            .group_by(ranked.c.review_key)
        )
        result = await self.db.execute(statement)
        return {key: (int(right), int(total)) for key, right, total in result.all()}

    async def last_answers(self, user_id: str, review_key: str) -> dict[str, LastAnswer]:
        """question -> how it went the last time it was asked."""
        statement = (
            select(GrammarAnswer.challenge_id, GrammarAnswer.correct, GrammarAnswer.answered_at)
            .distinct(GrammarAnswer.challenge_id)
            .where(GrammarAnswer.user_id == user_id, GrammarAnswer.review_key == review_key)
            .order_by(GrammarAnswer.challenge_id, GrammarAnswer.answered_at.desc())
        )
        result = await self.db.execute(statement)
        return {cid: LastAnswer(correct, at) for cid, correct, at in result.all()}
