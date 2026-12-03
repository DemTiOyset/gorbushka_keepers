from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .order import Order


class StockItem(Base):
    __tablename__ = "stock_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    order_posting_number: Mapped[str | None] = mapped_column(String(50), index=True)

    order_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("orders.order_id", name="fk_stock_items_order_id_orders"),
        index=True,
    )

    supplier: Mapped[str] = mapped_column(String, nullable=False)

    serial_number: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)

    purchase_price: Mapped[int] = mapped_column(Integer, nullable=False)

    name: Mapped[str] = mapped_column(String)

    order: Mapped["Order | None"] = relationship(
        back_populates="stock_items",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
