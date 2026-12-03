from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

Sku = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
UnitCost = Annotated[
    Decimal, Field(ge=0, max_digits=16, decimal_places=2, allow_inf_nan=False)
]
Supplier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class ReportPeriod(BaseModel):
    campaign_id: int = Field(gt=0, le=2**63 - 1)
    date_from: date
    date_to: date


class Store(BaseModel):
    campaign_id: int


class JobStatus(BaseModel):
    id: UUID
    status: Literal["pending", "done", "failed"]
    completed: int
    total: int
    message: str | None = None


class PurchaseValues(BaseModel):
    shop_sku: Sku
    supplier: Supplier | None = None
    cost_price: UnitCost | None = None


class PurchaseItem(PurchaseValues):
    offer_name: str | None = None
    quantity: int | None = None


class PurchaseOrder(BaseModel):
    order_id: int
    campaign_id: int
    items: list[PurchaseItem]


class OrderSummary(BaseModel):
    order_id: int
    created_at: datetime | date | None = None


class CostPriceEntry(BaseModel):
    shop_sku: Sku
    effective_from: date
    cost_price: UnitCost


class Sale(BaseModel):
    order_id: int
    shop_sku: str
    offer_name: str | None = None
    order_date: date | None = None
    delivery_date: date | None = None
    delivery_quantities: dict[date, int | None] = Field(default_factory=dict)
    returned_date: date | None = None
    unredeemed_date: date | None = None
    quantity_events: list[str] = Field(default_factory=list)
    delivered_quantity: int | None = None
    returned_quantity: int | None = None
    unredeemed_quantity: int | None = None
    total_accruals: Decimal | None = None
    total_refunds: Decimal | None = None
    other_adjustments: Decimal | None = None
    loss_quantity: int | None = None
    reconciliation_income: Decimal | None = None


class ServiceExpense(BaseModel):
    order_id: int | None = None
    shop_sku: str | None = None
    amount: Decimal | None = None
    service_date: date | None = None
    allocatable: bool
    in_scope: bool
    name: str | None = None


class ImportedReport(BaseModel):
    partner_id: int | None = None
    sales: list[Sale] = Field(default_factory=list)
    expenses: list[ServiceExpense] = Field(default_factory=list)
    order_income: dict[int, Decimal | None] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    data_through: date | None = None
    source_windows: dict[str, bool] = Field(default_factory=dict)


class ReportRow(BaseModel):
    shop_sku: str
    offer_name: str | None = None
    selling_price: Decimal | None = None
    cost_price: Decimal | None = None
    sold_quantity: int | None = None
    returned_quantity: int | None = None
    unredeemed_quantity: int | None = None
    total_accruals: Decimal | None = None
    total_refunds: Decimal | None = None
    other_adjustments: Decimal | None = None
    net_accruals: Decimal | None = None
    direct_product_expenses: Decimal | None = None
    allocated_order_expenses: Decimal | None = None
    allocated_general_expenses: Decimal | None = None
    total_expenses: Decimal | None = None
    net_marketplace_income: Decimal | None = None
    total_cost_price: Decimal | None = None
    inventory_losses: Decimal | None = None
    actual_profit: Decimal | None = None
    actual_profit_per_unit: Decimal | None = None
    actual_profit_margin: Decimal | None = None
    expected_marketplace_income: Decimal | None = None
    expected_total_expenses: Decimal | None = None
    expected_total_expenses_min: Decimal | None = None
    expected_total_expenses_max: Decimal | None = None
    expected_profit: Decimal | None = None
    expected_profit_min: Decimal | None = None
    expected_profit_max: Decimal | None = None
    expected_profit_margin: Decimal | None = None
    profit_deviation: Decimal | None = None
    expenses_deviation: Decimal | None = None
    missing_cost_order_ids: list[int] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FinanceReportResponse(ReportPeriod):
    business_id: int
    partner_id: int | None = None
    synced_at: datetime | None = None
    data_through: date | None = None
    unallocated_expenses: Decimal | None = None
    rows: list[ReportRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    preliminary: bool = True
