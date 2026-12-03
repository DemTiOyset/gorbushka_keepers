from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.fin_report.repo import FinanceRepository

DAY = date(2026, 6, 1)
NOW = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


@pytest.fixture
def session():
    return AsyncMock(spec=AsyncSession)


def _compile(statement):
    return statement.compile(dialect=postgresql.dialect())


def _result(*rows):
    result = Mock()
    result.tuples.return_value.all.return_value = list(rows)
    return result


@pytest.mark.asyncio
async def test_reports_replace_the_whole_snapshot_only_if_newer(session):
    repo = FinanceRepository(session)
    data = {"sales": [{"order_id": 42, "order_date": DAY, "amount": Decimal("1.01")}]}
    await repo.save_report(3, 5, DAY, DAY, 7, NOW, data)

    saved = _compile(session.execute.await_args.args[0])
    assert "ON CONFLICT (business_id, campaign_id, date_from, date_to)" in str(saved)
    assert "data = excluded.data" in str(saved)
    assert "partner_id = excluded.partner_id" in str(saved)
    assert "WHERE excluded.synced_at > finance_reports.synced_at" in str(saved)
    assert saved.params["data"] == {
        "sales": [{"order_id": 42, "order_date": DAY.isoformat(), "amount": "1.01"}]
    }
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_begin_job_retries_when_conflicting_pending_job_finishes(session):
    job = SimpleNamespace(state={"upstream_id": "existing"})
    session.scalar.side_effect = [None, None, None, job]

    result = await FinanceRepository(session).begin_job(3, 5, DAY, DAY, {}, NOW)

    assert result is job
    assert result.state == {"upstream_id": "existing"}
    session.flush.assert_awaited_once()
    insert, pending, retry_insert, retry_pending = [
        call.args[0] for call in session.scalar.await_args_list
    ]
    assert insert is retry_insert
    assert pending is retry_pending
    assert (
        "ON CONFLICT (business_id, campaign_id, date_from, date_to) "
        "WHERE status = 'pending' DO NOTHING RETURNING"
    ) in str(_compile(insert))
    pending_query = _compile(pending)
    assert {3, 5, DAY, "pending"} <= set(pending_query.params.values())
    assert "finance_sync_jobs.status =" in str(pending_query)
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_job_can_lock_and_active_jobs_cross_campaigns(session):
    repo = FinanceRepository(session)
    excluded = uuid4()
    job = SimpleNamespace(id=uuid4())
    session.scalar.return_value = job
    session.scalars.return_value = [job]

    assert await repo.get_job(3, job.id, for_update=True) is job
    lookup = _compile(session.scalar.await_args.args[0])
    assert str(lookup).endswith("FOR UPDATE")
    assert set(lookup.params.values()) == {3, job.id}

    assert await repo.active_jobs(3, excluded) == [job]
    query = _compile(session.scalars.await_args.args[0])
    assert set(query.params.values()) == {3, "pending", excluded}
    assert "finance_sync_jobs.campaign_id =" not in str(query)


@pytest.mark.asyncio
async def test_list_orders_merges_recent_scoped_imports_with_operational_orders(
    session,
):
    session.execute.side_effect = [
        _result(*((order_id, NOW) for order_id in range(1, 51))),
        [(110, "2026-06-02"), (111, "2026-05-30"), (112, None)],
    ]

    orders = await FinanceRepository(session).list_orders(3, 5)

    assert len(orders) == 50
    assert [row["order_id"] for row in orders] == [110, *range(50, 1, -1)]
    op, imported = [_compile(call.args[0]) for call in session.execute.await_args_list]
    assert "orders.campaign_id =" in str(op)
    assert "finance_reports.business_id =" in str(imported)
    assert "finance_reports.campaign_id =" in str(imported)
    assert "NOT (EXISTS (SELECT orders.order_id" in str(imported)
    assert "JOIN LATERAL jsonb_array_elements" in str(imported)
    assert str(imported).count("LIMIT") == 2


@pytest.mark.asyncio
async def test_order_items_fallback_matches_numeric_id_and_only_uses_explicit_purchases(
    session,
):
    session.execute.side_effect = [_result(), [("ABC", "One"), ("XYZ", None)]]
    session.scalars.return_value = [
        SimpleNamespace(
            order_id=42, shop_sku="ABC", supplier="S", cost_price=Decimal("8")
        ),
        SimpleNamespace(
            order_id=42, shop_sku="not-a-position", supplier="T", cost_price=None
        ),
    ]

    items = await FinanceRepository(session).order_items(3, 5, 42)

    assert items == {
        "ABC": {
            "shop_sku": "ABC",
            "offer_name": "One",
            "quantity": None,
            "supplier": "S",
            "cost_price": Decimal("8"),
        },
        "XYZ": {
            "shop_sku": "XYZ",
            "offer_name": None,
            "quantity": None,
            "supplier": None,
            "cost_price": None,
        },
    }
    op, fallback = [_compile(call.args[0]) for call in session.execute.await_args_list]
    assert "JOIN orders" in str(op)
    assert "orders.campaign_id =" in str(op)
    assert "finance_reports.business_id =" in str(fallback)
    assert "finance_reports.campaign_id =" in str(fallback)
    assert str(fallback).count(" @> ") == 2
    assert {"sales": [{"order_id": 42}]} in fallback.params.values()
    assert {"order_id": 42} in fallback.params.values()


@pytest.mark.asyncio
async def test_current_forecast_is_freshness_guarded_but_order_forecast_is_immutable(
    session,
):
    repo = FinanceRepository(session)
    snapshot = {"ABC": {"offer_name": "One"}}
    await repo.save_forecasts(3, 5, NOW, snapshot)
    await repo.save_order_forecasts(3, 5, 42, snapshot, NOW)

    current, historical = [
        str(_compile(call.args[0])) for call in session.execute.await_args_list
    ]
    assert "WHERE excluded.observed_at > finance_forecasts.observed_at" in current
    assert (
        "ON CONFLICT (business_id, campaign_id, order_id, shop_sku) DO NOTHING"
        in historical
    )
    session.commit.assert_not_awaited()
