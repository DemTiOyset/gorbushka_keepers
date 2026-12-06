from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.fin_report.dependencies import get_finance_service
from app.fin_report.exceptions import (
    CostHistoryAccessDeniedError,
    FinanceQueueUnavailableError,
    PurchaseNotFoundError,
)
from app.fin_report.schemas import (
    CostPriceEntry,
    FinanceReportResponse,
    JobStatus,
    OrderSummary,
    PurchaseItem,
    PurchaseOrder,
    PurchaseValues,
    ReportPeriod,
    Store,
)
from app.fin_report.services import FinanceService, market_today, validate_period

router = APIRouter(prefix="/finance", tags=["finance"])

CampaignID = Annotated[int, Query(gt=0, le=2**63 - 1)]
OrderID = Annotated[int, Path(gt=0, le=2**63 - 1)]


def require_campaign(service: FinanceService, campaign_id: int) -> None:
    if campaign_id not in service.campaign_ids:
        raise HTTPException(404, "Магазин не найден.")


def require_period(
    service: FinanceService, period: ReportPeriod, *, sync: bool = False
) -> None:
    require_campaign(service, period.campaign_id)
    try:
        validate_period(period, market_today(), sync=sync)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/stores")
async def stores(service: FinanceService = Depends(get_finance_service)) -> list[Store]:
    return [Store(campaign_id=value) for value in sorted(service.campaign_ids)]


@router.get("/report")
async def report(
    period: Annotated[ReportPeriod, Query()],
    service: FinanceService = Depends(get_finance_service),
) -> FinanceReportResponse:
    require_period(service, period)
    return await service.report(period)


@router.post("/sync", status_code=202)
async def start_sync(
    period: ReportPeriod, service: FinanceService = Depends(get_finance_service)
) -> JobStatus:
    require_period(service, period, sync=True)
    if service.api_key is None:
        raise HTTPException(409, "API-ключ Маркета не настроен.")
    try:
        return await service.start(period)
    except FinanceQueueUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Очередь синхронизации временно недоступна. Повторите попытку.",
        ) from exc


@router.get("/sync/{job_id}")
async def sync_status(
    job_id: UUID, service: FinanceService = Depends(get_finance_service)
) -> JobStatus:
    job = await service.status(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Загрузка отчёта не найдена.",
        )
    return job


@router.get("/purchases/orders")
async def list_orders(
    campaign_id: CampaignID, service: FinanceService = Depends(get_finance_service)
) -> list[OrderSummary]:
    require_campaign(service, campaign_id)
    return await service.list_purchase_orders(campaign_id)


@router.get("/purchases/orders/{order_id}")
async def purchase_order(
    order_id: OrderID,
    campaign_id: CampaignID,
    service: FinanceService = Depends(get_finance_service),
) -> PurchaseOrder:
    require_campaign(service, campaign_id)
    try:
        return await service.get_purchase_order(campaign_id, order_id)
    except PurchaseNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.put("/purchases/orders/{order_id}/items")
async def put_purchase(
    order_id: OrderID,
    campaign_id: CampaignID,
    values: PurchaseValues,
    service: FinanceService = Depends(get_finance_service),
) -> PurchaseItem:
    require_campaign(service, campaign_id)
    try:
        return await service.update_purchase_item(campaign_id, order_id, values)
    except PurchaseNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.put("/purchases/cost-history")
async def put_cost_history(
    entry: CostPriceEntry,
    campaign_id: CampaignID,
    service: FinanceService = Depends(get_finance_service),
) -> CostPriceEntry:
    require_campaign(service, campaign_id)
    try:
        return await service.update_cost_history(entry)
    except CostHistoryAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="История себестоимости общая для кабинета; доступ к записи ограничен.",
        ) from exc
