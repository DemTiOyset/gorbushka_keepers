"""
Данный модуль - обработка существующих заказов.
"""

from datetime import date, datetime, timezone

from fastapi import APIRouter, Body, Depends
from app.orders.dependencies import (
    get_current_orders_handler,
    get_order_notification_handler,
    get_returns_handler,
)
from app.orders.schemas import (
    OrderCancelledNotificationSchema,
    OrderCreatedNotificationSchema,
    OrderReturnCreatedNotificationSchema,
    OrderStatusUpdatedNotificationSchema,
)
from app.orders.services import (
    CurrentOrdersHandler,
    OrderNotificationHandler,
    ReturnsHandler,
)

router = APIRouter(tags=["orders"])


@router.post("/notification")
async def webhook_listener(
    payload: dict = Body(),
    handler: OrderNotificationHandler = Depends(get_order_notification_handler),
):
    notification_type: str | None = payload.get("notificationType")
    if notification_type == "PING":
        return {"version": "1.0.0", "name": "Dozor", "time": datetime.now(timezone.utc)}

    if notification_type == "ORDER_CREATED":
        order_created_notification = OrderCreatedNotificationSchema.model_validate(
            payload
        )
        return await handler.add_order_created(order_created_notification)

    elif notification_type == "ORDER_STATUS_UPDATED":
        order_updated_notification = (
            OrderStatusUpdatedNotificationSchema.model_validate(payload)
        )
        return await handler.update_order_status(order_updated_notification)

    elif notification_type == "ORDER_CANCELLED":
        cancelled_order_notification = OrderCancelledNotificationSchema.model_validate(
            payload
        )
        return await handler.cancel_order(cancelled_order_notification)

    elif notification_type == "ORDER_RETURN_CREATED":
        return_notification = OrderReturnCreatedNotificationSchema.model_validate(
            payload
        )
        return await handler.create_return_order(return_notification)


@router.get("/orders")
async def get_orders_by_day(
    day: date,
    handler: CurrentOrdersHandler = Depends(get_current_orders_handler),
):
    """
    Отображает заказы созданные за указанный день.
    На фронте должна быть возможность выбора даты.
    """
    return await handler.handle_get_orders_by_day(day)


@router.get("/returns")
async def get_returns_and_cancellations(
    handler: ReturnsHandler = Depends(get_returns_handler),
):
    return await handler.handle_get_returns_and_cancellations()
