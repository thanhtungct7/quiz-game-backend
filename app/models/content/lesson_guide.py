from typing import Any

from sqlalchemy import ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LessonGuide(Base):
    """What a learner is shown before the battle of one lesson.

    Written by scripts/import_learning_path.py from the very questions of the
    lesson, so it teaches what the battle is about to ask and nothing else. A
    lesson with nothing worth teaching has no row.

    `content` holds a `LessonGuideContent` (app/schemas/content/lesson_guide.py).
    It is one document because it is only ever read whole, by one screen.
    """

    __tablename__ = "lesson_guides"

    lesson_id: Mapped[str] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
