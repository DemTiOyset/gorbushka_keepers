import logging
from datetime import date, datetime
from typing import Protocol, Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.infrastructure.models.order import Order
from app.infrastructure.models.order_item import OrderItem
from app.orders.schemas import CreateOrderItemSchema, CreateOrderSchema

logger = logging.getLogger(__name__)


class OrdersRepositoryInterface(Protocol):
    async def get_orders_by_day(self, day: date) -> Sequence[OrderItem]: ...
    async def get_orders_with_items_by_day(self, day: date) -> Sequence[Order]: ...
    async def get_order_by_posting_number_or_none(self, order_id: int) -> Order: ...
    async def commit(self) -> None: ...
    async def create_order_with_items(
        self, order: CreateOrderSchema, order_items: list[CreateOrderItemSchema]
    ) -> Order: ...
    async def capture_finance_forecast(
        self, order: Order, business_id: int, placed_at: datetime
    ) -> None: ...
    async def update_order_status(self, order: Order, new_status: str): ...
    async def cancel_order(self, order: Order): ...
    async def reduce_order_item_count(self, order_item: OrderItem, count: int): ...
    async def get_order_item_by_offer_id_order_id(
        self, order_id: int, offer_id: str
    ) -> OrderItem | None: ...
    async def add_order_item_returned_count(
        self, order_item: OrderItem, count: int
    ): ...
    async def mark_has_returned_order(self, order: Order): ...
    async def mark_return_type_order_item(
        self, order_item: OrderItem, return_type: str
    ): ...
    async def get_returns(self) -> list[OrderItem]: ...
    async def get_pending_returns(self) -> list[OrderItem]: ...
    async def get_order_item_by_id(self, item_id: int) -> OrderItem | None: ...
    async def mark_return_finished(
        self, order_item: OrderItem, finished: bool = True
    ) -> None: ...
    async def get_cancellations(self) -> list[Order]: ...


class OrdersRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_orders_by_day(self, day: date):
        stmt = select(OrderItem).join(Order).where(func.date(Order.created_at) == day)

        result = await self.session.execute(stmt)
        orders_items = result.scalars().all()

        return orders_items

    async def get_orders_with_items_by_day(self, day: date):
        stmt = (
            select(Order)
            .where(func.date(Order.created_at) == day)
            .options(selectinload(Order.items))
            .order_by(Order.created_at.desc())
        )

        result = await self.session.execute(stmt)
        orders = result.scalars().all()

        return orders

    async def get_order_by_posting_number_or_none(self, order_id: int):
        stmt = select(Order).where(Order.order_id == order_id)

        result = await self.session.execute(stmt)
        order = result.scalar_one_or_none()

        return order

    async def create_order_with_items(
        self,
        order_data: CreateOrderSchema,
        order_items_data: list[CreateOrderItemSchema],
    ) -> Order:
        order_items_model = [
            OrderItem(**item.model_dump()) for item in order_items_data
        ]
        order_model: Order = Order(**order_data.model_dump(), items=order_items_model)
        self.session.add(order_model)

        await self.session.flush()

        return order_model

    async def capture_finance_forecast(
        self, order: Order, business_id: int, placed_at: datetime
    ) -> None:
        from app.fin_report.repo import FinanceRepository
        from app.fin_report.services import capture_order_forecast

        try:
            async with self.session.begin_nested():
                await capture_order_forecast(
                    FinanceRepository(self.session),
                    business_id,
                    order.campaign_id,
                    order.order_id,
                    {item.offer_id for item in order.items},
                    placed_at,
                )
        except SQLAlchemyError:
            logger.warning("Не удалось записать прогноз для заказа %s", order.order_id)

    async def update_order_status(self, order: Order, new_status: str):
        order.status = new_status

    async def cancel_order(self, order: Order):
        order.is_cancelled = True

    async def reduce_order_item_count(self, order_item: OrderItem, count: int):
        order_item.count -= count

    async def get_order_item_by_offer_id_order_id(
        self, order_id: int, offer_id: str
    ) -> OrderItem | None:
        stmt = select(OrderItem).where(
            OrderItem.order_id == order_id, OrderItem.offer_id == offer_id
        )
        result = await self.session.execute(stmt)
        order_item = result.scalar_one_or_none()

        return order_item

    async def add_order_item_returned_count(self, order_item: OrderItem, count: int):
        order_item.returned_count = (order_item.returned_count or 0) + count

    async def mark_has_returned_order(self, order: Order):
        order.has_returned = True

    async def mark_return_type_order_item(
        self, order_item: OrderItem, return_type: str
    ):
        order_item.return_type = return_type

    async def get_returns(self):
        stmt = select(OrderItem).where(OrderItem.returned_count > 0)
        result = await self.session.execute(stmt)
        returns = result.scalars().all()

        return returns

    async def get_pending_returns(self):
        stmt = select(OrderItem).where(
            OrderItem.returned_count > 0,
            OrderItem.is_returned_finished.is_(False),
        )
        result = await self.session.execute(stmt)
        returns = result.scalars().all()

        return returns

    async def get_order_item_by_id(self, item_id: int) -> OrderItem | None:
        stmt = select(OrderItem).where(OrderItem.id == item_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_return_finished(self, order_item: OrderItem, finished: bool = True):
        order_item.is_returned_finished = finished

    async def get_cancellations(self):
        stmt = (
            select(Order).where(Order.is_cancelled).options(selectinload(Order.items))
        )
        result = await self.session.execute(stmt)
        cancellations = result.scalars().all()

        return cancellations

    async def commit(self) -> None:
        await self.session.commit()
