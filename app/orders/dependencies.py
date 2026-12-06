from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.database import TenantSessionManager, get_db
from app.orders.client import MarketClient
from app.orders.repo import OrdersRepository
from app.orders.services import (
    CurrentOrdersHandler,
    OrderNotificationHandler,
    ReturnsHandler,
)
from app.users.dependencies import get_user_repo_obj
from app.users.repo import UserRepository


def get_market_client_obj() -> MarketClient:
    return MarketClient()


async def get_order_notification_handler(
    user_repo: UserRepository = Depends(get_user_repo_obj),
    market_client: MarketClient = Depends(get_market_client_obj),
) -> OrderNotificationHandler:
    return OrderNotificationHandler(
        market_client=market_client,
        user_repo=user_repo,  # pyright: ignore[reportArgumentType]
        tenant_manager=TenantSessionManager(),  # pyright: ignore[reportArgumentType]
        order_repo_type=OrdersRepository,  # pyright: ignore[reportArgumentType]
    )


async def get_order_repo_for_user(
    session: AsyncSession = Depends(get_db),
) -> OrdersRepository:
    return OrdersRepository(session)


async def get_current_orders_handler(
    repo: OrdersRepository = Depends(get_order_repo_for_user),
) -> CurrentOrdersHandler:
    return CurrentOrdersHandler(repo)  # pyright: ignore[reportArgumentType]


async def get_returns_handler(
    repo: OrdersRepository = Depends(get_order_repo_for_user),
) -> ReturnsHandler:
    return ReturnsHandler(repo)  # pyright: ignore[reportArgumentType]
