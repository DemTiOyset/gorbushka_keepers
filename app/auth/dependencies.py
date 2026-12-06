from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.repo import AuthRepository
from app.auth.services import AuthHandler
from app.infrastructure.database import Provisioner, get_system_db


async def get_auth_handler(
    session: AsyncSession = Depends(get_system_db),
) -> AuthHandler:
    return AuthHandler(repo=AuthRepository(session), provisioner=Provisioner())
