from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.database import get_system_db
from app.users.repo import UserRepository
from app.users.services import UserHandler


async def get_user_repo_obj(
    session: AsyncSession = Depends(get_system_db),
) -> UserRepository:
    return UserRepository(session)


async def get_user_handler(
    repo: UserRepository = Depends(get_user_repo_obj),
) -> UserHandler:
    return UserHandler(repo=repo)
