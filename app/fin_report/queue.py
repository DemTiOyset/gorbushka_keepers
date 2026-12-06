import asyncio
from typing import Protocol
from uuid import UUID

from app.celery_app import celery_app
from app.fin_report.exceptions import FinanceQueueUnavailableError

_TASK_NAME = "finance.advance_sync"


class FinanceSyncDispatcherInterface(Protocol):
    async def enqueue(self, job_id: UUID, worker_token: str) -> None: ...


class CeleryFinanceSyncDispatcher:
    def __init__(self, username: str) -> None:
        self.username = username

    async def enqueue(self, job_id: UUID, worker_token: str) -> None:
        try:
            await asyncio.to_thread(
                celery_app.send_task,
                _TASK_NAME,
                args=[self.username, str(job_id), worker_token],
            )
        except Exception as exc:
            raise FinanceQueueUnavailableError from exc
