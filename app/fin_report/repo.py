from collections.abc import Collection, Mapping
from datetime import date, datetime, time, timezone
from decimal import Decimal
from itertools import batched
from typing import Any, cast
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import (
    BigInteger,
    Table,
    case,
    column,
    func,
    literal,
    select,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.models.finance import (
    FinanceCostPrice,
    FinanceForecast,
    FinanceOrderForecast,
    FinancePurchase,
    FinanceReport,
    FinanceSyncJob,
)
from app.infrastructure.models.order import Order
from app.infrastructure.models.order_item import OrderItem

_BATCH_SIZE = 1000
_ORDER_LIMIT = 50
_RECENT_SNAPSHOTS = 20


def _sales_rows(sales):
    # Missing or null sales must not prevent operational orders from being listed.
    sales_array = case(
        (func.jsonb_typeof(sales) == "array", sales),
        else_=literal([], type_=JSONB),
    )
    return (
        func.jsonb_array_elements(sales_array)
        .table_valued(column("value", JSONB))
        .render_derived()
        .lateral()
    )


def _reported_creation_date(value: str | None) -> datetime | None:
    if value is None:
        return None
    # The normalized report gives only a calendar date, not a creation time.
    return datetime.combine(date.fromisoformat(value), time.min, tzinfo=timezone.utc)


class FinanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def get_report(
        self, business_id: int, campaign_id: int, date_from: date, date_to: date
    ) -> FinanceReport | None:
        return await self.session.get(
            FinanceReport,
            (business_id, campaign_id, date_from, date_to),
            populate_existing=True,
        )

    async def save_report(
        self,
        business_id: int,
        campaign_id: int,
        date_from: date,
        date_to: date,
        partner_id: int | None,
        synced_at: datetime,
        data: dict[str, Any],
    ) -> None:
        table = cast(Table, FinanceReport.__table__)
        statement = insert(table).values(
            business_id=business_id,
            campaign_id=campaign_id,
            date_from=date_from,
            date_to=date_to,
            partner_id=partner_id,
            synced_at=synced_at,
            data=jsonable_encoder(data, custom_encoder={Decimal: str}),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=list(table.primary_key.columns),
                set_={
                    "partner_id": statement.excluded.partner_id,
                    "synced_at": statement.excluded.synced_at,
                    "data": statement.excluded.data,
                },
                where=statement.excluded.synced_at > table.c.synced_at,
            )
        )

    async def begin_job(
        self,
        business_id: int,
        campaign_id: int,
        date_from: date,
        date_to: date,
        state: dict[str, Any],
        created_at: datetime,
    ) -> FinanceSyncJob:
        table = FinanceSyncJob.__table__
        scope = {
            "business_id": business_id,
            "campaign_id": campaign_id,
            "date_from": date_from,
            "date_to": date_to,
        }
        statement = (
            insert(FinanceSyncJob)
            .values(
                id=uuid4(),
                status="pending",
                state=state,
                created_at=created_at,
                **scope,
            )
            .on_conflict_do_nothing(
                index_elements=[table.c[name] for name in scope],
                index_where=text("status = 'pending'"),
            )
            .returning(FinanceSyncJob)
        )
        pending = (
            select(FinanceSyncJob)
            .filter_by(**scope, status="pending")
            .execution_options(populate_existing=True)
        )
        # Tenant sessions disable autoflush; a caller may just have finished a job.
        await self.session.flush()
        while True:
            job = await self.session.scalar(statement)
            if job is not None:
                return job
            # At READ COMMITTED this read sees the conflicting insert. Retry if
            # the winner finished between the conflict and this read.
            job = await self.session.scalar(pending)
            if job is not None:
                return job

    async def get_job(
        self, business_id: int, job_id: UUID, *, for_update: bool = False
    ) -> FinanceSyncJob | None:
        await self.session.flush()
        statement = (
            select(FinanceSyncJob)
            .filter_by(business_id=business_id, id=job_id)
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return await self.session.scalar(statement)

    async def active_jobs(
        self, business_id: int, exclude_id: UUID | None
    ) -> list[FinanceSyncJob]:
        await self.session.flush()
        statement = (
            select(FinanceSyncJob)
            .filter_by(business_id=business_id, status="pending")
            .order_by(FinanceSyncJob.created_at, FinanceSyncJob.id)
            .execution_options(populate_existing=True)
        )
        if exclude_id is not None:
            statement = statement.where(FinanceSyncJob.id != exclude_id)
        return list(await self.session.scalars(statement))

    async def purchase_map(
        self, business_id: int, campaign_id: int, order_ids: Collection[int]
    ) -> dict[tuple[int, str], FinancePurchase]:
        purchases = {}
        for batch in batched(sorted(set(order_ids)), _BATCH_SIZE):
            rows = await self.session.scalars(
                select(FinancePurchase)
                .filter_by(business_id=business_id, campaign_id=campaign_id)
                .where(FinancePurchase.order_id.in_(batch))
                .execution_options(populate_existing=True)
            )
            purchases.update(((row.order_id, row.shop_sku), row) for row in rows)
        return purchases

    async def price_history(
        self, business_id: int, skus: Collection[str]
    ) -> dict[str, list[tuple[date, Decimal]]]:
        prices = FinanceCostPrice.__table__.c
        history: dict[str, list[tuple[date, Decimal]]] = {}
        for batch in batched(sorted(set(skus)), _BATCH_SIZE):
            rows = await self.session.execute(
                select(prices.shop_sku, prices.effective_from, prices.cost_price)
                .where(prices.business_id == business_id, prices.shop_sku.in_(batch))
                .order_by(prices.shop_sku, prices.effective_from)
            )
            for sku, effective_from, cost_price in rows:
                history.setdefault(sku, []).append((effective_from, cost_price))
        return history

    async def put_cost_price(
        self, business_id: int, shop_sku: str, effective_from: date, cost_price: Decimal
    ) -> None:
        table = cast(Table, FinanceCostPrice.__table__)
        statement = insert(table).values(
            business_id=business_id,
            shop_sku=shop_sku,
            effective_from=effective_from,
            cost_price=cost_price,
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=list(table.primary_key.columns),
                set_={"cost_price": statement.excluded.cost_price},
            )
        )

    async def list_orders(self, business_id: int, campaign_id: int) -> list[dict]:
        orders = Order.__table__.c
        reports = FinanceReport.__table__.c
        # Operational tables are tenant-local and carry only the campaign ID.
        operational = await self.session.execute(
            select(orders.order_id, orders.created_at)
            .where(orders.campaign_id == campaign_id)
            .order_by(orders.created_at.desc(), orders.order_id.desc())
            .limit(_ORDER_LIMIT)
        )
        combined = dict(operational.tuples().all())

        recent = (
            select(reports.data["sales"].label("sales"))
            .where(
                reports.business_id == business_id, reports.campaign_id == campaign_id
            )
            .order_by(
                reports.synced_at.desc(),
                reports.date_to.desc(),
                reports.date_from.desc(),
            )
            .limit(_RECENT_SNAPSHOTS)
            .subquery()
        )
        sales = _sales_rows(recent.c.sales)
        order_id = sales.c.value["order_id"].astext.cast(BigInteger)
        order_date = func.max(sales.c.value["order_date"].astext)
        operational_exists = (
            select(orders.order_id)
            .where(orders.campaign_id == campaign_id, orders.order_id == order_id)
            .exists()
        )
        imported = await self.session.execute(
            select(order_id, order_date)
            .select_from(recent.join(sales, true()))
            .where(
                func.jsonb_typeof(sales.c.value["order_id"]) == "number",
                ~operational_exists,
            )
            .group_by(order_id)
            .order_by(order_date.desc().nulls_last(), order_id.desc())
            .limit(_ORDER_LIMIT)
        )
        for imported_id, created_on in imported:
            combined.setdefault(imported_id, _reported_creation_date(created_on))

        latest = sorted(
            combined.items(),
            key=lambda row: (
                row[1] or datetime.min.replace(tzinfo=timezone.utc),
                row[0],
            ),
            reverse=True,
        )[:_ORDER_LIMIT]
        return [
            {"order_id": order_id, "created_at": created_at}
            for order_id, created_at in latest
        ]

    async def order_items(
        self, business_id: int, campaign_id: int, order_id: int
    ) -> dict[str, dict]:
        orders = Order.__table__
        items = OrderItem.__table__
        operational = await self.session.execute(
            select(
                items.c.offer_id, func.min(items.c.offer_name), func.sum(items.c.count)
            )
            .select_from(items.join(orders, items.c.order_id == orders.c.order_id))
            .where(orders.c.campaign_id == campaign_id, orders.c.order_id == order_id)
            .group_by(items.c.offer_id)
        )
        positions = {
            sku: (name, quantity) for sku, name, quantity in operational.tuples().all()
        }
        for sku, name, quantity in await self._reported_items(
            business_id, campaign_id, order_id
        ):
            positions.setdefault(sku, (name, quantity))
        if not positions:
            return {}
        purchases = await self.purchase_map(business_id, campaign_id, [order_id])
        result = {}
        for sku, (name, quantity) in positions.items():
            purchase = purchases.get((order_id, sku))
            result[sku] = {
                "shop_sku": sku,
                "offer_name": name,
                "quantity": quantity,
                "supplier": purchase.supplier if purchase is not None else None,
                "cost_price": purchase.cost_price if purchase is not None else None,
            }
        return result

    async def _reported_items(
        self, business_id: int, campaign_id: int, order_id: int
    ) -> list[tuple[str, str | None, int | None]]:
        reports = FinanceReport.__table__.c
        target = {"order_id": order_id}
        latest = (
            select(reports.data["sales"].label("sales"))
            .where(
                reports.business_id == business_id,
                reports.campaign_id == campaign_id,
                reports.data.contains({"sales": [target]}),
            )
            .order_by(
                reports.synced_at.desc(),
                reports.date_to.desc(),
                reports.date_from.desc(),
            )
            .limit(1)
            .subquery()
        )
        sales = _sales_rows(latest.c.sales)
        rows = await self.session.execute(
            select(sales.c.value["shop_sku"].astext, sales.c.value["offer_name"].astext)
            .select_from(latest.join(sales, true()))
            .where(sales.c.value.contains(target))
        )
        # Outcome counts are not the original ordered quantity.
        return [(sku, name, None) for sku, name in rows if sku]

    async def put_purchase(
        self,
        business_id: int,
        campaign_id: int,
        order_id: int,
        shop_sku: str,
        supplier: str | None,
        cost_price: Decimal | None,
        updated_at: datetime,
    ) -> None:
        table = cast(Table, FinancePurchase.__table__)
        statement = insert(table).values(
            business_id=business_id,
            campaign_id=campaign_id,
            order_id=order_id,
            shop_sku=shop_sku,
            supplier=supplier,
            cost_price=cost_price,
            updated_at=updated_at,
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=list(table.primary_key.columns),
                set_={
                    "supplier": statement.excluded.supplier,
                    "cost_price": statement.excluded.cost_price,
                    "updated_at": statement.excluded.updated_at,
                },
            )
        )

    async def save_forecasts(
        self,
        business_id: int,
        campaign_id: int,
        observed_at: datetime,
        data_by_sku: Mapping[str, dict[str, Any]],
    ) -> None:
        table = cast(Table, FinanceForecast.__table__)
        for batch in batched(sorted(data_by_sku), _BATCH_SIZE):
            statement = insert(table).values(
                [
                    dict(
                        business_id=business_id,
                        campaign_id=campaign_id,
                        shop_sku=sku,
                        observed_at=observed_at,
                        data=data_by_sku[sku],
                    )
                    for sku in batch
                ]
            )
            await self.session.execute(
                statement.on_conflict_do_update(
                    index_elements=list(table.primary_key.columns),
                    set_={
                        "observed_at": statement.excluded.observed_at,
                        "data": statement.excluded.data,
                    },
                    where=statement.excluded.observed_at > table.c.observed_at,
                )
            )

    async def forecasts(
        self, business_id: int, campaign_id: int
    ) -> dict[str, FinanceForecast]:
        rows = await self.session.scalars(
            select(FinanceForecast)
            .filter_by(business_id=business_id, campaign_id=campaign_id)
            .execution_options(populate_existing=True)
        )
        return {row.shop_sku: row for row in rows}

    async def order_forecasts(
        self, business_id: int, campaign_id: int, order_ids: Collection[int]
    ) -> dict[tuple[int, str], FinanceOrderForecast]:
        forecasts = {}
        for batch in batched(sorted(set(order_ids)), _BATCH_SIZE):
            rows = await self.session.scalars(
                select(FinanceOrderForecast)
                .filter_by(business_id=business_id, campaign_id=campaign_id)
                .where(FinanceOrderForecast.order_id.in_(batch))
                .execution_options(populate_existing=True)
            )
            forecasts.update(((row.order_id, row.shop_sku), row) for row in rows)
        return forecasts

    async def save_order_forecasts(
        self,
        business_id: int,
        campaign_id: int,
        order_id: int,
        data_by_sku: Mapping[str, dict[str, Any]],
        observed_at: datetime,
    ) -> None:
        table = cast(Table, FinanceOrderForecast.__table__)
        for batch in batched(sorted(data_by_sku), _BATCH_SIZE):
            statement = insert(table).values(
                [
                    dict(
                        business_id=business_id,
                        campaign_id=campaign_id,
                        order_id=order_id,
                        shop_sku=sku,
                        observed_at=observed_at,
                        data=data_by_sku[sku],
                    )
                    for sku in batch
                ]
            )
            await self.session.execute(
                statement.on_conflict_do_nothing(
                    index_elements=list(table.primary_key.columns)
                )
            )
