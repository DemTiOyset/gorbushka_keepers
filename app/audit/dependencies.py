from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.repo import AuditRepository
from app.audit.services import AuditHandler
from app.infrastructure.database import get_db


async def get_audit_handler(session: AsyncSession = Depends(get_db)) -> AuditHandler:
    return AuditHandler(repo=AuditRepository(session))  # pyright: ignore[reportArgumentType]
