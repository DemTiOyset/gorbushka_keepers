from datetime import timedelta
import re
from unittest.mock import AsyncMock

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.auth.utils import create_access_token
from app.infrastructure.config import settings
from app.infrastructure.database import get_current_username
from app.main import app
from app.users.dependencies import get_user_handler, get_user_repo_obj


@pytest.mark.asyncio
async def test_all_api_routes_require_credentials():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for path, operations in app.openapi()["paths"].items():
            target = re.sub(r"\{[^}]+\}", "1", path)
            if path == "/auth/login":
                assert (await client.post(target, json={})).status_code == 422
                continue
            for method in operations:
                response = await client.request(method, target, json={})
                assert response.status_code == 401, (method, path, response.text)


@pytest.mark.asyncio
async def test_jwt_validation_rejects_bad_expired_and_unbounded_tokens(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", "test-auth-key-with-more-than-32-bytes")
    tokens = [
        "bad",
        create_access_token({"sub": "seller"}, timedelta(minutes=-1)),
        jwt.encode(
            {"sub": "seller"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM
        ),
    ]
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for token in tokens:
            response = await client.get(
                "/health", headers={"Authorization": f"Bearer {token}"}
            )
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_store_binding_is_only_for_current_account(monkeypatch):
    handler = AsyncMock()
    handler.create_store.return_value = {"business_id": "42"}
    monkeypatch.setitem(
        app.dependency_overrides, get_current_username, lambda: "seller"
    )
    monkeypatch.setitem(app.dependency_overrides, get_user_handler, lambda: handler)
    store = {
        "username": "other",
        "business_id": "42",
        "market_type": "yandex",
        "api_key": "test",
        "campaign_ids": [100],
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.post("/users/", json=store)).status_code == 403
        handler.create_store.assert_not_awaited()
        assert (
            await client.post("/users/", json=store | {"username": "seller"})
        ).status_code == 200
        handler.create_store.assert_awaited_once()


@pytest.mark.asyncio
async def test_market_webhook_uses_separate_secret(monkeypatch):
    monkeypatch.setattr(settings, "MARKET_NOTIFICATION_KEY", "notification-test-key")
    monkeypatch.setitem(app.dependency_overrides, get_user_repo_obj, lambda: object())
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        denied = await client.post(
            "/notification", params={"key": "wrong"}, json={"notificationType": "PING"}
        )
        assert denied.status_code == 401
        accepted = await client.post(
            "/notification",
            params={"key": settings.MARKET_NOTIFICATION_KEY},
            json={"notificationType": "PING"},
        )
        assert accepted.status_code == 200
        assert accepted.json().keys() == {"name", "version", "time"}
