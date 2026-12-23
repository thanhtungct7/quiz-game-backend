from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, WebSocket, WebSocketException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_access_token
from app.db.session import AsyncSessionFactory, get_db
from app.models.auth.user import User
from app.repository.auth.email_verification_code_repository import (
    EmailVerificationCodeRepository,
)
from app.repository.auth.password_reset_token_repository import PasswordResetTokenRepository
from app.repository.auth.refresh_token_repository import RefreshTokenRepository
from app.repository.auth.user_repository import UserRepository
from app.repository.content.challenge_option_repository import ChallengeOptionRepository
from app.repository.content.challenge_repository import ChallengeRepository
from app.repository.content.course_repository import CourseRepository
from app.repository.content.lesson_repository import LessonRepository
from app.repository.content.topic_repository import TopicRepository
from app.repository.content.unit_repository import UnitRepository
from app.repository.conversation.conversation_repository import ConversationRepository
from app.repository.duo.duo_match_repository import DuoMatchRepository
from app.repository.duo.duo_rating_repository import DuoRatingRepository
from app.repository.game.achievement_repository import AchievementRepository
from app.repository.game.activity_repository import ActivityRepository
from app.repository.game.benchmark_exam_repository import BenchmarkExamRepository
from app.repository.game.catalog_repository import CatalogRepository
from app.repository.game.daily_quest_repository import DailyQuestRepository
from app.repository.game.game_profile_repository import GameProfileRepository
from app.repository.game.gold_transaction_repository import GoldTransactionRepository
from app.repository.game.item_repository import ItemRepository
from app.repository.game.monster_repository import MonsterRepository
from app.repository.game.season_repository import SeasonRepository
from app.repository.game.user_skill_repository import UserSkillRepository
from app.repository.notification.device_token_repository import DeviceTokenRepository
from app.repository.notification.notification_dispatch_repository import (
    NotificationDispatchRepository,
)
from app.repository.profile.profile_stats_repository import ProfileStatsRepository
from app.repository.progress.user_progress_repository import UserProgressRepository
from app.repository.pve.lesson_battle_repository import LessonBattleRepository
from app.repository.review.grammar_repository import GrammarRepository
from app.repository.review.review_repository import ReviewRepository
from app.services.ai.llm_client import get_llm_client
from app.services.auth.auth_service import AuthService
from app.services.auth.avatar_storage import (
    AvatarStorage,
    GoogleDriveAvatarStorage,
    InMemoryAvatarStorage,
)
from app.services.auth.email_service import SmtpEmailService
from app.services.auth.email_verification_service import EmailVerificationService
from app.services.auth.password_reset_service import PasswordResetService
from app.services.auth.user_service import UserService
from app.services.content.course_content_service import CourseContentService
from app.services.content.quiz_service import QuizService
from app.services.conversation.conversation_service import ConversationService
from app.services.duo.duo_service import DuoService
from app.services.game.achievement_service import AchievementService
from app.services.game.benchmark_exam_service import BenchmarkExamService
from app.services.game.daily_quest_service import DailyQuestService, DailyQuestTracker
from app.services.game.game_service import GameService
from app.services.game.lesson_rewards import LessonRewardService
from app.services.notification.notification_service import NotificationService
from app.services.notification.push_sender import get_push_sender
from app.services.profile.profile_service import ProfileService
from app.services.progress.progress_service import ProgressService
from app.services.pve.battle_service import BattleService
from app.services.review.grammar_service import GrammarService
from app.services.review.review_service import ReviewService

bearer_scheme = HTTPBearer(auto_error=False)
DatabaseSession = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
    db: DatabaseSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized

    try:
        user_id = decode_access_token(credentials.credentials)
    except jwt.InvalidTokenError as exc:
        raise unauthorized from exc

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_current_user_ws(websocket: WebSocket) -> User:
    """Authenticate a WebSocket handshake from its `Authorization: Bearer` header.

    Only the header: a token in the query string ends up in the access log of
    every proxy on the way. `HTTPBearer` is unusable here because it only knows
    HTTP requests. The session is opened and closed
    inside this function rather than injected: a duo socket stays open for the
    length of a match and must not hold a transaction for that long.
    """
    unauthorized = WebSocketException(
        code=status.WS_1008_POLICY_VIOLATION,
        reason="Invalid or expired credentials"
    )

    scheme, _, jwt_token = websocket.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not jwt_token.strip():
        raise unauthorized

    try:
        user_id = decode_access_token(jwt_token.strip())
    except jwt.InvalidTokenError as exc:
        raise unauthorized from exc

    async with AsyncSessionFactory() as db:
        user = await db.scalar(select(User).where(User.id == user_id))

    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentWebSocketUser = Annotated[User, Depends(get_current_user_ws)]


async def get_current_admin_user(current_user: CurrentUser) -> User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges are required",
        )
    return current_user


def get_auth_service(db: DatabaseSession) -> AuthService:
    return AuthService(
        users=UserRepository(db),
        refresh_tokens=RefreshTokenRepository(db),
        verification=EmailVerificationService(
            codes=EmailVerificationCodeRepository(db),
            email_service=SmtpEmailService(settings),
        ),
    )


def get_password_reset_service(db: DatabaseSession) -> PasswordResetService:
    return PasswordResetService(
        db=db,
        users=UserRepository(db),
        reset_tokens=PasswordResetTokenRepository(db),
        refresh_tokens=RefreshTokenRepository(db),
        email_service=SmtpEmailService(settings),
    )


_avatar_storage: AvatarStorage | None = None


def get_avatar_storage() -> AvatarStorage:
    """One process-wide instance: it caches the Drive access token and holds the HTTP
    connection pool, both of which would be thrown away by a per-request instance.

    Falls back to in-memory storage when no Drive credentials are configured, so a
    developer can exercise the profile screens without a Google project. `Settings`
    refuses that fallback outside development.
    """
    global _avatar_storage
    if _avatar_storage is None:
        _avatar_storage = (
            GoogleDriveAvatarStorage(settings)
            if settings.is_avatar_storage_configured
            else InMemoryAvatarStorage()
        )
    return _avatar_storage


async def close_avatar_storage() -> None:
    global _avatar_storage
    if isinstance(_avatar_storage, GoogleDriveAvatarStorage):
        await _avatar_storage.aclose()
    _avatar_storage = None


def get_user_service(db: DatabaseSession) -> UserService:
    return UserService(
        user_repository=UserRepository(db),
        avatar_storage=get_avatar_storage(),
        config=settings,
    )


def get_course_content_service(db: DatabaseSession) -> CourseContentService:
    return CourseContentService(
        courses=CourseRepository(db),
        units=UnitRepository(db),
        lessons=LessonRepository(db),
        challenges=ChallengeRepository(db),
        challenge_options=ChallengeOptionRepository(db),
        topics=TopicRepository(db),
    )


def get_quiz_service(db: DatabaseSession) -> QuizService:
    return QuizService(
        challenges=ChallengeRepository(db),
        lessons=LessonRepository(db),
        units=UnitRepository(db),
    )


def get_progress_service(db: DatabaseSession) -> ProgressService:
    return ProgressService(
        progress=UserProgressRepository(db),
        challenges=ChallengeRepository(db),
        lessons=LessonRepository(db),
        units=UnitRepository(db),
        courses=CourseRepository(db),
        rewards=LessonRewardService(
            profiles=GameProfileRepository(db),
            activity=ActivityRepository(db),
            achievements=AchievementService(AchievementRepository(db)),
            quests=DailyQuestTracker(DailyQuestRepository(db)),
        ),
    )


def get_game_service(db: DatabaseSession) -> GameService:
    return GameService(
        profiles=GameProfileRepository(db),
        catalog=CatalogRepository(db),
        skills=UserSkillRepository(db),
        ledger=GoldTransactionRepository(db),
        progress=UserProgressRepository(db),
        items=ItemRepository(db),
        seasons=SeasonRepository(db),
        ratings=DuoRatingRepository(db),
    )


def get_daily_quest_service(db: DatabaseSession) -> DailyQuestService:
    return DailyQuestService(
        quests=DailyQuestRepository(db),
        profiles=GameProfileRepository(db),
        ledger=GoldTransactionRepository(db),
        items=ItemRepository(db),
    )


def get_profile_service(db: DatabaseSession) -> ProfileService:
    """Two repositories, not the eight `GameService` needs: an aggregated
    profile is a read across a fixed set of tables, and pulling in the other
    services would drag their write paths along with them.

    The catalog repository is here for the combat stat block, and is the same
    one a match resolves its class from. A repository rather than
    `GameService` or `LoadoutBuilder` on purpose -- both of those write, and
    this endpoint must not.
    """
    return ProfileService(
        stats=ProfileStatsRepository(db),
        catalog=CatalogRepository(db),
        achievements=AchievementService(AchievementRepository(db)),
        config=settings,
    )


def get_duo_service(db: DatabaseSession) -> DuoService:
    return DuoService(
        matches=DuoMatchRepository(db),
        ratings=DuoRatingRepository(db),
        profiles=GameProfileRepository(db),
        seasons=SeasonRepository(db),
    )


def get_battle_service(db: DatabaseSession) -> BattleService:
    return BattleService(
        monsters=MonsterRepository(db),
        lessons=LessonRepository(db),
        units=UnitRepository(db),
        courses=CourseRepository(db),
        battles=LessonBattleRepository(db),
    )


def get_benchmark_exam_service(db: DatabaseSession) -> BenchmarkExamService:
    return BenchmarkExamService(
        attempts=BenchmarkExamRepository(db),
        profiles=GameProfileRepository(db),
        game=get_game_service(db),
        quiz=get_quiz_service(db),
        challenges=ChallengeRepository(db),
        courses=CourseRepository(db),
        lessons=LessonRepository(db),
        progress=UserProgressRepository(db),
    )


def get_review_service(db: DatabaseSession) -> ReviewService:
    """Shares one session with the progress service it completes lessons
    through, so closing a gate and completing its lesson is one commit."""
    progress = get_progress_service(db)
    exams = get_benchmark_exam_service(db)
    return ReviewService(
        review=ReviewRepository(db),
        challenges=ChallengeRepository(db),
        progress=UserProgressRepository(db),
        complete_lesson=progress.mark_lesson_completed,
        locked_ids=exams.locked_challenge_ids,
        quests=DailyQuestTracker(DailyQuestRepository(db)),
    )


def get_grammar_service(db: DatabaseSession) -> GrammarService:
    return GrammarService(
        grammar=GrammarRepository(db),
        candidates=ReviewRepository(db),
        challenges=ChallengeRepository(db),
        locked_ids=get_benchmark_exam_service(db).locked_challenge_ids,
    )


def get_conversation_service(db: DatabaseSession) -> ConversationService:
    return ConversationService(
        conversations=ConversationRepository(db),
        profiles=GameProfileRepository(db),
        llm=get_llm_client(),
        config=settings,
        quests=DailyQuestTracker(DailyQuestRepository(db)),
    )


def get_notification_service(db: DatabaseSession) -> NotificationService:
    return NotificationService(
        tokens=DeviceTokenRepository(db),
        dispatches=NotificationDispatchRepository(db),
        sender=get_push_sender(),
    )


AdminUser = Annotated[User, Depends(get_current_admin_user)]
AuthServiceDependency = Annotated[AuthService, Depends(get_auth_service)]
PasswordResetServiceDependency = Annotated[
    PasswordResetService, Depends(get_password_reset_service)
]
CourseContentServiceDependency = Annotated[
    CourseContentService, Depends(get_course_content_service)
]
QuizServiceDependency = Annotated[QuizService, Depends(get_quiz_service)]
ProgressServiceDependency = Annotated[ProgressService, Depends(get_progress_service)]
DuoServiceDependency = Annotated[DuoService, Depends(get_duo_service)]
GameServiceDependency = Annotated[GameService, Depends(get_game_service)]
DailyQuestServiceDependency = Annotated[DailyQuestService, Depends(get_daily_quest_service)]
BenchmarkExamServiceDependency = Annotated[
    BenchmarkExamService, Depends(get_benchmark_exam_service)
]
UserServiceDependency = Annotated[UserService, Depends(get_user_service)]
BattleServiceDependency = Annotated[BattleService, Depends(get_battle_service)]
ProfileServiceDependency = Annotated[ProfileService, Depends(get_profile_service)]
NotificationServiceDependency = Annotated[
    NotificationService, Depends(get_notification_service)
]
ReviewServiceDependency = Annotated[ReviewService, Depends(get_review_service)]
GrammarServiceDependency = Annotated[GrammarService, Depends(get_grammar_service)]
ConversationServiceDependency = Annotated[
    ConversationService, Depends(get_conversation_service)
]
