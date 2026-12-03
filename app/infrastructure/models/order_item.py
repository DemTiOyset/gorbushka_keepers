from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .order import Order


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.order_id"), index=True
    )

    offer_id: Mapped[str] = mapped_column(String)

    offer_name: Mapped[str] = mapped_column(String)

    count: Mapped[int] = mapped_column(Integer)

    payment: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    subsidy: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    cashback: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    vat: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    returned_count: Mapped[int] = mapped_column(Integer, nullable=True)

    is_returned_finished: Mapped[bool] = mapped_column(Boolean, default=False)

    # Тип возврата последнего события ORDER_RETURN_CREATED:
    # "UNREDEEMED" (невыкуп) или "RETURN" (возврат).
    return_type: Mapped[str | None] = mapped_column(String, nullable=True)

    order: Mapped["Order"] = relationship(
        back_populates="items",
    )
