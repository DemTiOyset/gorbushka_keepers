import asyncio
import logging
from dataclasses import dataclass
from uuid import UUID

from celery import Task
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.celery_app import celery_app
from app.fin_report.repo import FinanceRepository
from app.fin_report.services import FinanceService
from app.infrastructure.config import settings
from app.infrastructure.models.user import User

_POLL_DELAY_SECONDS = 5
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _FinanceAccount:
    database_url: str
    business_id: int
    campaign_ids: list[int]
    api_key: str | None


async def _load_account(username: str) -> _FinanceAccount | None:
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            row = (
                await session.execute(
                    select(
                        User.database_url,
                        User.business_id,
                        User.campaign_ids,
                        User.api_key,
                    ).where(User.username == username, User.market_type == "yandex")
                )
            ).one_or_none()
    finally:
        await engine.dispose()
    if row is None:
        return None
    database_url, business_id, campaign_ids, api_key = row
    if (
        not database_url
        or not business_id
        or not business_id.isascii()
        or not business_id.isdecimal()
        or not 0 < int(business_id) < 2**63
    ):
        return None
    return _FinanceAccount(
        database_url=database_url,
        business_id=int(business_id),
        campaign_ids=campaign_ids or [],
        api_key=api_key or None,
    )


async def _advance(username: str, job_id: UUID, worker_token: str) -> str | None:
    account = await _load_account(username)
    if account is None:
        return None
    engine = create_async_engine(account.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    try:
        async with session_factory() as session:
            service = FinanceService(
                FinanceRepository(session),
                account.business_id,
                account.campaign_ids,
                account.api_key,
            )
            status = await service.advance(job_id, worker_token=worker_token)
            return status.status if status is not None else None
    finally:
        await engine.dispose()


@celery_app.task(
    bind=True,
    name="finance.advance_sync",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=None,
)
def advance_finance_sync(
    task: Task, username: str, job_id: str, worker_token: str
) -> None:
    try:
        status = asyncio.run(_advance(username, UUID(job_id), worker_token))
        if status == "pending":
            task.apply_async(
                args=[username, job_id, worker_token],
                countdown=_POLL_DELAY_SECONDS,
            )
    except Exception as exc:
        logger.exception("Finance synchronization task failed and will be retried")
        countdown = min(300, 2 ** min(task.request.retries + 1, 8))
        raise task.retry(exc=exc, countdown=countdown) from exc
