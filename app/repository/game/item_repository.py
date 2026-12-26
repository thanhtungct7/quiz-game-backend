from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game.game_item import EquipmentSlot, GameItem, ItemKind
from app.models.game.user_item import LootGrant, UserEquipment, UserItem


class ItemRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_purchasable(self) -> list[GameItem]:
        """The shop's shelf: active rows carrying a price, cheapest first."""
        statement = (
            select(GameItem)
            .where(GameItem.is_active.is_(True), GameItem.gold_price > 0)
            .order_by(GameItem.gold_price, GameItem.code)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def get_item(self, item_id: str) -> GameItem | None:
        return await self.db.get(GameItem, item_id)

    async def add_to_inventory(self, user_id: str, item_id: str) -> None:
        """Give one copy, counting duplicates instead of adding another row."""
        statement = (
            pg_insert(UserItem)
            .values(user_id=user_id, item_id=item_id, quantity=1)
            .on_conflict_do_update(
                constraint="uq_user_items_user_id_item_id",
                set_={"quantity": UserItem.quantity + 1},
            )
        )
        await self.db.execute(statement)

    async def replace_equipment(
        self, user_id: str, by_slot: dict[EquipmentSlot, str]
    ) -> None:
        """Set every slot at once, so a swap cannot trip the unique constraint."""
        await self.db.execute(
            delete(UserEquipment).where(UserEquipment.user_id == user_id)
        )
        self.db.add_all(
            [
                UserEquipment(user_id=user_id, slot=slot, item_id=item_id)
                for slot, item_id in by_slot.items()
            ]
        )
        await self.db.commit()

    async def claim_loot(self, user_id: str, ref_id: str, item_id: str | None) -> bool:
        """Record that this match has paid out, and say whether it was new.

        Same shape as the gold ledger: the unique (user_id, ref_id) is what
        makes settling a match twice unable to drop a second chest.
        """
        statement = (
            pg_insert(LootGrant)
            .values(user_id=user_id, ref_id=ref_id, item_id=item_id)
            .on_conflict_do_nothing(constraint="uq_loot_grants_user_id_ref_id")
            .returning(LootGrant.id)
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none() is not None
