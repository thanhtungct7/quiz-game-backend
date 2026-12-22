from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import ColumnElement, case, delete, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth.user import User
from app.models.game.daily_quest import UserDailyActivityChest, UserDailyQuest
from app.models.game.user_game_profile import UserGameProfile
from app.models.notification.notification_dispatch import NotificationDispatch
from app.models.notification.user_device_token import DeviceType, UserDeviceToken
from app.repository.review.review_repository import due_by_user


@dataclass(frozen=True)
class Recipient:
    """A user a scheduled push is due for, with the standing its wording reads."""

    user_id: str
    day_streak: int
    last_active_date: date | None


@dataclass(frozen=True)
class QuestRecipient:
    """A user the evening quest nudge is due for, with where their day stands."""

    user_id: str
    quests_left: int
    chests_ready: int


@dataclass(frozen=True)
class ReviewRecipient:
    """A user the review reminder is due for, with how much waits for them."""

    user_id: str
    due: int


class DeviceTokenRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def upsert(self, user_id: str, fcm_token: str, device_type: DeviceType) -> None:
        """Store a token for this user, taking it over if another account held it."""
        now = datetime.now(UTC)
        statement = (
            pg_insert(UserDeviceToken)
            .values(
                user_id=user_id,
                fcm_token=fcm_token,
                device_type=device_type,
                is_active=True,
                updated_at=now,
            )
            .on_conflict_do_update(
                constraint="uq_user_device_tokens_fcm_token",
                set_={
                    "user_id": user_id,
                    "device_type": device_type,
                    "is_active": True,
                    "updated_at": now,
                },
            )
        )
        await self.db.execute(statement)
        await self.db.commit()

    async def remove(self, user_id: str, fcm_token: str) -> None:
        """Only the caller's own token: a token another account now holds stays put."""
        statement = delete(UserDeviceToken).where(
            UserDeviceToken.user_id == user_id,
            UserDeviceToken.fcm_token == fcm_token,
        )
        await self.db.execute(statement)
        await self.db.commit()

    async def deactivate(self, fcm_tokens: list[str]) -> None:
        if not fcm_tokens:
            return
        statement = (
            update(UserDeviceToken)
            .where(UserDeviceToken.fcm_token.in_(fcm_tokens))
            .values(is_active=False, updated_at=datetime.now(UTC))
        )
        await self.db.execute(statement)
        await self.db.commit()

    async def pending_recipients(
        self,
        kind: str,
        dedupe_key: str,
        *,
        limit: int,
        not_active_on: date | None = None,
    ) -> list[Recipient]:
        """Users with a live device who have not been sent this occasion yet.

        `not_active_on` narrows it to users who have not studied on that day. A
        user with no game profile has never studied at all, so is included.
        """
        already_sent = exists().where(
            NotificationDispatch.user_id == User.id,
            NotificationDispatch.kind == kind,
            NotificationDispatch.dedupe_key == dedupe_key,
        )
        has_live_device = exists().where(
            UserDeviceToken.user_id == User.id,
            UserDeviceToken.is_active.is_(True),
        )
        statement = (
            select(User.id, UserGameProfile.day_streak, UserGameProfile.last_active_date)
            .select_from(User)
            .outerjoin(UserGameProfile, UserGameProfile.user_id == User.id)
            .where(User.is_active.is_(True), has_live_device, ~already_sent)
            .order_by(User.id)
            .limit(limit)
        )
        if not_active_on is not None:
            statement = statement.where(
                or_(
                    UserGameProfile.last_active_date.is_(None),
                    UserGameProfile.last_active_date < not_active_on,
                )
            )
        result = await self.db.execute(statement)
        return [
            Recipient(user_id=user_id, day_streak=streak or 0, last_active_date=last_active)
            for user_id, streak, last_active in result.all()
        ]

    async def pending_quest_recipients(
        self,
        kind: str,
        dedupe_key: str,
        day: date,
        *,
        milestones: list[int],
        limit: int,
    ) -> list[QuestRecipient]:
        """Users with a live device, not yet sent this occasion, who studied on
        `day` and have something left there: a quest unfinished, or a chest
        reached and not opened.

        "Studied on `day`" keeps this apart from the streak reminder, which goes
        to exactly the users who did not -- so nobody gets both in one evening.
        The day's points are summed from the quests finished, the same way the
        quest screen counts them.
        """
        points = func.coalesce(
            func.sum(
                case(
                    (UserDailyQuest.completed_at.is_not(None), UserDailyQuest.activity_points),
                    else_=0,
                )
            ),
            0,
        )
        quests = (
            select(
                UserDailyQuest.user_id.label("user_id"),
                points.label("points"),
                func.count().filter(UserDailyQuest.completed_at.is_(None)).label("quests_left"),
            )
            .where(UserDailyQuest.quest_date == day)
            .group_by(UserDailyQuest.user_id)
            .subquery()
        )
        opened = (
            select(
                UserDailyActivityChest.user_id.label("user_id"),
                func.count().label("opened"),
            )
            .where(UserDailyActivityChest.quest_date == day)
            .group_by(UserDailyActivityChest.user_id)
            .subquery()
        )
        reached: ColumnElement[int] = literal(0)
        for milestone in milestones:
            reached = reached + case((quests.c.points >= milestone, 1), else_=0)
        chests_ready = reached - func.coalesce(opened.c.opened, 0)
        already_sent = exists().where(
            NotificationDispatch.user_id == User.id,
            NotificationDispatch.kind == kind,
            NotificationDispatch.dedupe_key == dedupe_key,
        )
        has_live_device = exists().where(
            UserDeviceToken.user_id == User.id,
            UserDeviceToken.is_active.is_(True),
        )
        statement = (
            select(User.id, quests.c.quests_left, chests_ready)
            .select_from(User)
            .join(quests, quests.c.user_id == User.id)
            .join(UserGameProfile, UserGameProfile.user_id == User.id)
            .outerjoin(opened, opened.c.user_id == User.id)
            .where(
                User.is_active.is_(True),
                has_live_device,
                ~already_sent,
                UserGameProfile.last_active_date == day,
                or_(quests.c.quests_left > 0, chests_ready > 0),
            )
            .order_by(User.id)
            .limit(limit)
        )
        result = await self.db.execute(statement)
        return [
            QuestRecipient(user_id=user_id, quests_left=int(left), chests_ready=max(0, int(ready)))
            for user_id, left, ready in result.all()
        ]

    async def pending_review_recipients(
        self, kind: str, dedupe_key: str, now: datetime, *, minimum: int, limit: int
    ) -> list[ReviewRecipient]:
        """Users with a live device, not yet sent this occasion, who have at
        least `minimum` reviews due."""
        due = due_by_user(now)
        already_sent = exists().where(
            NotificationDispatch.user_id == User.id,
            NotificationDispatch.kind == kind,
            NotificationDispatch.dedupe_key == dedupe_key,
        )
        has_live_device = exists().where(
            UserDeviceToken.user_id == User.id,
            UserDeviceToken.is_active.is_(True),
        )
        statement = (
            select(User.id, due.c.due)
            .join(due, due.c.user_id == User.id)
            .where(
                User.is_active.is_(True), has_live_device, ~already_sent, due.c.due >= minimum
            )
            .order_by(User.id)
            .limit(limit)
        )
        result = await self.db.execute(statement)
        return [ReviewRecipient(user_id=user_id, due=int(count)) for user_id, count in result.all()]

    async def active_tokens_by_user(self, user_ids: list[str]) -> dict[str, list[str]]:
        if not user_ids:
            return {}
        statement = select(UserDeviceToken.user_id, UserDeviceToken.fcm_token).where(
            UserDeviceToken.user_id.in_(user_ids),
            UserDeviceToken.is_active.is_(True),
        )
        result = await self.db.execute(statement)
        tokens: dict[str, list[str]] = {}
        for user_id, fcm_token in result.all():
            tokens.setdefault(user_id, []).append(fcm_token)
        return tokens
