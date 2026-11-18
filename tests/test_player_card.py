"""The player card: the one shape every screen uses to draw somebody else.

All pure -- a card is assembled from rows that are already in hand, never by
going back to the database, which is what lets a twenty-row history page cost
one profile query instead of twenty.
"""

from datetime import UTC, datetime, timedelta

from app.models.game.user_game_profile import UserGameProfile
from app.services.game.leveling import exp_for_level
from app.services.game.player_card import (
    PlayerStanding,
    build_player_card,
    standing_of,
)
from app.services.game.season import RankTier
from app.services.game.streak import today_in_streak_tz

TODAY = today_in_streak_tz(datetime.now(UTC))


def _profile(*, total_exp: int = 0, level: int = 1, class_code: str | None = None,
             day_streak: int = 0, days_since_active: int = 0) -> UserGameProfile:
    """`days_since_active` is how stale the streak is: 0 is studied today, 1 is
    last night and still alive, more than that is a streak that has lapsed and
    nobody has rewritten the column yet. A zero streak has no day at all."""
    return UserGameProfile(
        user_id="user-1",
        total_exp=total_exp,
        level=level,
        class_code=class_code,
        day_streak=day_streak,
        last_active_date=(
            TODAY - timedelta(days=days_since_active) if day_streak else None
        ),
    )


def test_a_player_with_no_game_profile_still_gets_a_card() -> None:
    """An account older than the game layer must not become a hole in the
    lobby: it shows up at level 1 with no class, not as an error."""
    standing = standing_of(None, 1200)

    card = build_player_card(
        user_id="user-1", username="tung", avatar_url=None, standing=standing
    )

    assert card.level == 1
    assert card.class_code is None
    assert card.day_streak == 0
    assert card.rating == 1200


def test_the_level_on_a_card_comes_from_experience_not_the_cached_column() -> None:
    """`level` is a cache; `total_exp` is the truth. A stale cache must not
    reach another player's screen."""
    standing = standing_of(_profile(total_exp=exp_for_level(7), level=3), 1000)

    assert standing.level == 7


def test_the_tier_is_derived_from_the_rating() -> None:
    gold = build_player_card(
        user_id="user-1",
        username=None,
        avatar_url=None,
        standing=PlayerStanding(rating=1350),
    )
    bronze = build_player_card(
        user_id="user-2",
        username=None,
        avatar_url=None,
        standing=PlayerStanding(rating=900),
    )

    assert gold.tier is RankTier.GOLD
    assert bronze.tier is RankTier.BRONZE


def test_a_lapsed_streak_is_not_drawn_on_a_card() -> None:
    """The column still says 12 -- nothing rewrites it until the next lesson --
    but the learner last studied a week ago, so there is no streak to show.
    Drawing the stored number is how a dead streak ends up on a lobby card."""
    standing = standing_of(_profile(day_streak=12, days_since_active=7), 1000)

    assert standing.day_streak == 0


def test_a_streak_kept_up_last_night_is_still_drawn() -> None:
    """The other half of the rule: the day is not over, and the learner has
    until midnight. Writing this off would be worse than showing a stale one."""
    standing = standing_of(_profile(day_streak=12, days_since_active=1), 1000)

    assert standing.day_streak == 12


def test_a_card_carries_the_class_and_streak_a_profile_holds() -> None:
    standing = standing_of(
        _profile(total_exp=exp_for_level(4), class_code="MAGE", day_streak=12), 1000
    )

    card = build_player_card(
        user_id="user-1",
        username="tung",
        avatar_url="https://example.test/avatar.png",
        standing=standing,
    )

    assert card.level == 4
    assert card.class_code == "MAGE"
    assert card.day_streak == 12
    assert card.username == "tung"
    assert card.avatar_url == "https://example.test/avatar.png"
