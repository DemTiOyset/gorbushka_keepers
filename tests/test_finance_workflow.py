from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from app.fin_report.dependencies import get_finance_service
from app.fin_report.forecast import ForecastInput
from app.fin_report.repo import FinanceRepository
from app.fin_report.routers import router
from app.fin_report.services import FinanceService, market_today, report_plan


def test_calendar_plan_splits_realization_by_month_and_services_without_overlap():
    start = market_today().replace(month=1, day=1)
    through = start + timedelta(days=95)
    plan = report_plan(start, through)
    monthly = [r for r in plan if r["kind"] == "goods-realization"]
    assert len(monthly) == 4
    assert monthly[1]["from"] == start.replace(month=2).isoformat()
    periods = [r for r in plan if r["kind"] == "united-marketplace-services"]
    assert len(periods) == 2

    assert date.fromisoformat(periods[0]["to"]) + timedelta(
        days=1
    ) == date.fromisoformat(periods[1]["from"])


@pytest.mark.asyncio
async def test_report_sync_and_purchase_edit_on_postgres(
    tenant_session_factory, monkeypatch
):
    app = FastAPI()
    app.include_router(router)
    today = market_today()
    params = {
        "campaign_id": 501,
        "date_from": today.isoformat(),
        "date_to": today.isoformat(),
    }
    scope = {"BUSINESS_ID": "21", "PARTNER_ID": "31"}
    identity = {"ORDER_ID": "707", "SHOP_SKU": "A-7", "OFFER_NAME": "Чай"}
    revised = False
    missing_realization = False
    dispatched: list[tuple[UUID, str]] = []

    class Dispatcher:
        async def enqueue(self, job_id: UUID, worker_token: str) -> None:
            dispatched.append((job_id, worker_token))

    async def dependency():
        async with tenant_session_factory() as session:
            yield FinanceService(
                FinanceRepository(session),
                21,
                [501, 502],
                "mock-key",
                dispatcher=Dispatcher(),
            )

    app.dependency_overrides[get_finance_service] = dependency

    class Market:
        def __init__(self, _):
            pass

        async def start_report(self, kind, business_id, campaign_id, start, end):
            assert (business_id, campaign_id) == (21, 501)
            assert start <= end
            return kind

        async def read_report(self, report_id, kind):
            assert report_id == kind
            if kind == "goods-realization":
                if missing_realization:
                    return {}
                return {
                    "delivered": [
                        identity
                        | {
                            "DELIVERY_DATE": today.isoformat(),
                            "DELIVERED_COUNT": "2",
                            "ORDER_CREATION_DATE": today.isoformat(),
                        }
                    ]
                }
            if kind == "united-marketplace-services":
                return {
                    "placement": [
                        scope
                        | identity
                        | {
                            "TOTAL_AMOUNT": "90.00" if revised else "80.00",
                            "ORDER_CREATION_DATE_TIME": today.isoformat(),
                            "SERVICE_DATE_TIME": today.isoformat(),
                        }
                    ]
                }
            fields = (
                "BUYER",
                "MARKETPLACE_DISCOUNT",
                "SPASIBO",
                "YANDEX_PLUS",
                "REFUND_BUYER",
                "REFUND_MARKETPLACE_DISCOUNT",
                "REFUND_SPASIBO",
                "REFUND_YANDEX_PLUS",
                "DEFECT_REFUND",
            )
            row = {f"{name}_PAYMENT_AMOUNT": "" for name in fields}
            row.update(
                scope
                | identity
                | {
                    "BUYER_PAYMENT_AMOUNT": "900.00",
                    "MARKETPLACE_DISCOUNT_PAYMENT_AMOUNT": "100.00",
                    "CREATION_DATE": today.isoformat(),
                }
            )
            return {"orders_and_offers_transactions": [row]}

    async def forecasts(*args):
        return {
            "A-7": ForecastInput(
                selling_price=Decimal("500"),
                extra_expenses=Decimal("0"),
                marketplace_expenses_min=Decimal("40"),
                marketplace_expenses_max=Decimal("50"),
            )
        }

    monkeypatch.setattr("app.fin_report.services.MarketFinanceClient", Market)
    monkeypatch.setattr("app.fin_report.services.fetch_forecasts", forecasts)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def synchronize(expected_status="done"):
            response = await client.post("/finance/sync", json=params)
            assert response.status_code == 202, response.text
            job = response.json()
            assert dispatched[-1][0] == UUID(job["id"])
            status = await client.get(f"/finance/sync/{job['id']}")
            assert status.json()["completed"] == 0
            duplicate = await client.post("/finance/sync", json=params)
            assert duplicate.json()["id"] == job["id"]
            assert dispatched[-1][0] == UUID(job["id"])
            assert dispatched[-1][1] != dispatched[-2][1]
            for _ in range(2 * job["total"] + 2):
                async with tenant_session_factory() as session:
                    status = await FinanceService(
                        FinanceRepository(session), 21, [501, 502], "mock-key"
                    ).advance(UUID(job["id"]))
                    assert status is not None
                    job = status.model_dump(mode="json")
                response = await client.get(f"/finance/sync/{job['id']}")
                assert response.status_code == 200, response.text
                assert response.json()["status"] == job["status"]
                if job["status"] != "pending":
                    break
            assert job["status"] == expected_status, job

        await synchronize()
        report = await client.get("/finance/report", params=params)
        assert report.status_code == 200, report.text
        assert report.json()["partner_id"] == 31
        row = report.json()["rows"][0]
        assert Decimal(row["net_marketplace_income"]) == Decimal(920)
        assert row["actual_profit"] is None and row["missing_cost_order_ids"] == [707]

        edit_url = "/finance/purchases/orders/707/items"
        update = {"shop_sku": "A-7", "supplier": "ООО Пример", "cost_price": "120.10"}
        forbidden = await client.put(edit_url, params={"campaign_id": 502}, json=update)
        assert forbidden.status_code == 404
        edit = await client.put(edit_url, params={"campaign_id": 501}, json=update)
        assert edit.status_code == 200, edit.text
        assert edit.json()["cost_price"] == "120.10"
        loaded = await client.get(
            "/finance/purchases/orders/707", params={"campaign_id": 501}
        )
        assert loaded.json()["items"][0]["supplier"] == "ООО Пример"
        listing = await client.get(
            "/finance/purchases/orders", params={"campaign_id": 501}
        )
        assert listing.json()[0]["order_id"] == 707

        await synchronize()
        row = (await client.get("/finance/report", params=params)).json()["rows"][0]
        assert row["sold_quantity"] == 2
        assert Decimal(row["total_expenses"]) == Decimal(80)
        assert Decimal(row["actual_profit"]) == Decimal("679.80")
        revised = True
        await synchronize()
        row = (await client.get("/finance/report", params=params)).json()["rows"][0]
        assert Decimal(row["actual_profit"]) == Decimal("669.80")
        assert row["missing_cost_order_ids"] == []

        missing_realization = True
        await synchronize("failed")
        preserved = (await client.get("/finance/report", params=params)).json()["rows"][
            0
        ]
        assert preserved == row
        attempt = await client.put(
            "/finance/purchases/cost-history",
            params={"campaign_id": 502},
            json={
                "shop_sku": "A-7",
                "effective_from": today.isoformat(),
                "cost_price": "0",
            },
        )
        assert attempt.status_code == 403
