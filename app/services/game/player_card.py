"""Assembling a player card out of the rows it projects.

`PlayerStanding` is the half of the card that is not identity, kept as its own
value so the engine can carry it around a live match without dragging a
`User` or an ORM session along.

Assembled from rows already in hand -- nothing here goes back to the database.
The one thing it does reach for is the clock, in `live_day_streak`, because a
streak cannot be read without knowing what day it is.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.models.duo.duo_rating import DEFAULT_RATING
from app.models.game.user_game_profile import UserGameProfile
from app.schemas.game.player_card import PlayerCardRead
from app.services.game.leveling import effective_level
from app.services.game.season import tier_for_rating
from app.services.game.streak import streak_as_of, today_in_streak_tz

DEFAULT_LEVEL = 1


@dataclass(frozen=True)
class PlayerStanding:
    """How far along a player is: ladder rating from `duo_ratings`, the rest
    from `user_game_profiles`.

    The defaults are what a player carries before either row exists — the same
    call `default_loadout` makes, for the same reason: an account older than
    the game layer must not turn into a hole in the lobby.
    """

    rating: int = DEFAULT_RATING
    level: int = DEFAULT_LEVEL
    class_code: str | None = None
    day_streak: int = 0


def live_day_streak(profile: UserGameProfile | None) -> int:
    """The streak as it stands right now, rather than as the column was left.

    The one reader of `day_streak` the rest of the app is meant to go through:
    `game_service`, the profile card, the duo lobby and `LoadoutBuilder` all
    read the same column, and a streak shown on the learn header but gone from
    the profile card would be read as a bug in whichever screen was opened
    second. `streak.streak_as_of` has the rule and why a stored value on its
    own cannot be trusted; the clock is read here so that every read path does
    not have to grow a `today` parameter for one subtraction.
    """
    if profile is None:
        return 0
    return streak_as_of(
        profile.day_streak,
        profile.last_active_date,
        today_in_streak_tz(datetime.now(UTC)),
    )


def standing_of(profile: UserGameProfile | None, rating: int = DEFAULT_RATING) -> PlayerStanding:
    """Flatten a game profile into a standing.

    Level is recomputed from `total_exp` (held at the player's Benchmark Exam
    cap, see `leveling.effective_level`) rather than read from the cached
    `level` column, matching `LoadoutBuilder.build` — one source of truth for
    how much experience buys a level.
    """
    if profile is None:
        return PlayerStanding(rating=rating)
    return PlayerStanding(
        rating=rating,
        level=effective_level(profile.total_exp, profile.benchmark_cleared_level),
        class_code=profile.class_code,
        day_streak=live_day_streak(profile),
    )


def build_player_card(
    *,
    user_id: str,
    username: str | None,
    avatar_url: str | None,
    standing: PlayerStanding,
) -> PlayerCardRead:
    """`avatar_url` is the resolved URL from `resolve_avatar_url`, not the raw
    column — the same rule `build_user_read` follows."""
    return PlayerCardRead(
        id=user_id,
        username=username,
        avatar_url=avatar_url,
        rating=standing.rating,
        tier=tier_for_rating(standing.rating),
        level=standing.level,
        class_code=standing.class_code,
        day_streak=standing.day_streak,
    )
