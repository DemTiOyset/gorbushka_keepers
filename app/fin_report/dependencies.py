from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.fin_report.queue import CeleryFinanceSyncDispatcher
from app.fin_report.repo import FinanceRepository
from app.fin_report.services import FinanceService
from app.infrastructure.database import get_current_username, get_db, get_system_db
from app.infrastructure.models.user import User


async def get_finance_service(
    username: Annotated[str, Depends(get_current_username)],
    tenant: Annotated[AsyncSession, Depends(get_db)],
    system: Annotated[AsyncSession, Depends(get_system_db)],
) -> FinanceService:
    columns = User.__table__.c
    other = User.__table__.alias("other_user").c
    shared_tenant = (
        select(other.username)
        .where(other.database_url == columns.database_url, other.username != username)
        .exists()
    )
    query = select(
        columns.business_id, columns.campaign_ids, columns.api_key, shared_tenant
    ).where(columns.username == username, columns.market_type == "yandex")
    row = (await system.execute(query)).one_or_none()
    await system.rollback()
    if row is None:
        raise HTTPException(409, "Привяжите кабинет Яндекс Маркета.")
    business_id, campaigns, api_key, tenant_is_shared = row
    if (
        not business_id
        or len(business_id) > 19
        or not business_id.isascii()
        or not business_id.isdecimal()
        or not 0 < int(business_id) < 2**63
    ):
        raise HTTPException(409, "Не настроен идентификатор кабинета Яндекс Маркета.")
    return FinanceService(
        FinanceRepository(tenant),
        int(business_id),
        campaigns or [],
        api_key or None,
        dispatcher=CeleryFinanceSyncDispatcher(username),
        can_edit_cost_history=not tenant_is_shared,
    )
