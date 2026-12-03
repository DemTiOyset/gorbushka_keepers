from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class FinanceReport(Base):
    __tablename__ = "finance_reports"

    business_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    date_from: Mapped[date] = mapped_column(Date, primary_key=True)
    date_to: Mapped[date] = mapped_column(Date, primary_key=True)
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)


class FinanceSyncJob(Base):
    __tablename__ = "finance_sync_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'done', 'failed')",
            name="ck_finance_sync_jobs_status",
        ),
        Index(
            "uq_finance_sync_jobs_pending_range",
            "business_id",
            "campaign_id",
            "date_from",
            "date_to",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    business_id: Mapped[int] = mapped_column(BigInteger)
    campaign_id: Mapped[int] = mapped_column(BigInteger)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String)
    message: Mapped[str | None] = mapped_column(Text)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB)


class FinancePurchase(Base):
    __tablename__ = "finance_purchases"

    business_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    shop_sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    supplier: Mapped[str | None] = mapped_column(String(255))
    cost_price: Mapped[Decimal | None] = mapped_column(Numeric(16, 2))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FinanceCostPrice(Base):
    __tablename__ = "finance_cost_prices"

    business_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    shop_sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    effective_from: Mapped[date] = mapped_column(Date, primary_key=True)
    cost_price: Mapped[Decimal] = mapped_column(Numeric(16, 2))


class FinanceForecast(Base):
    __tablename__ = "finance_forecasts"

    business_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    shop_sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)


class FinanceOrderForecast(Base):
    """Historical forecast captured once per order and SKU by the caller."""

    __tablename__ = "finance_order_forecasts"

    business_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    shop_sku: Mapped[str] = mapped_column(String(255), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
