from fastapi import APIRouter, Depends, HTTPException, status

from app.infrastructure.database import get_current_username
from app.users.dependencies import get_user_handler
from app.users.schemas import StoreDataSchema
from app.users.services import UserHandler

router = APIRouter(prefix="/users", tags=["user"])


@router.post("/")
async def create_store(
    store_data: StoreDataSchema,
    username: str = Depends(get_current_username),
    handler: UserHandler = Depends(get_user_handler),
):
    if store_data.username != username:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Можно привязать магазин только к своему аккаунту.",
        )
    return await handler.create_store(store_data=store_data)
