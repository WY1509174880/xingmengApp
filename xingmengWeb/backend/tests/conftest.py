from __future__ import annotations

import os
from collections.abc import AsyncGenerator

# Fixtures never inherit production services or object-store credentials.
os.environ.update(APP_ENV="test", OSS_ACCESS_KEY_ID="", OSS_ACCESS_KEY_SECRET="",
                  DEFAULT_LLM_API_KEY="", REDIS_URL="redis://127.0.0.1:1/0",
                  DATABASE_URL="sqlite+aiosqlite:///:memory:",
                  THEATER_DATABASE_URL="sqlite+aiosqlite:///:memory:")
import httpx
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import models  # noqa: F401
from app.db.base import Base, get_db, init_db
from app.main import create_app
from app.modules.theater import models as theater_models  # noqa: F401
from app.modules.theater import studio_models as theater_studio_models  # noqa: F401
from app.modules.theater.db import TheaterBase, get_theater_db, init_theater_db


@pytest_asyncio.fixture(autouse=True)
async def local_storage(tmp_path,monkeypatch):
    from app.shared import storage, moderation, arq_pool
    async def offline():return None
    monkeypatch.setattr(arq_pool,"init_arq_pool",offline)
    monkeypatch.setattr(moderation,"_get_redis",lambda:None)
    monkeypatch.setattr(storage, "UPLOAD_ROOT", tmp_path)
    monkeypatch.setattr(storage, "_upload_to_aliyun_oss", lambda *args, **kwargs: None)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    db_url = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    if db_url.startswith("postgresql") and not db_url.endswith("/xingmeng_disposable_test"):
        raise RuntimeError("Only a disposable xingmeng_disposable_test database can be reset")
    engine, factory = init_db(db_url)
    async with engine.begin() as conn:
        if db_url.startswith("postgresql"):
            await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def theater_db_session() -> AsyncGenerator[AsyncSession, None]:
    engine, factory = init_theater_db("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(TheaterBase.metadata.create_all)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def client(
    db_session: AsyncSession,
    theater_db_session: AsyncSession,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    app = create_app()

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    async def override_get_theater_db() -> AsyncGenerator[AsyncSession, None]:
        yield theater_db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_theater_db] = override_get_theater_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


async def register_user(
    client: httpx.AsyncClient,
    username: str = "alice",
    password: str = "Pass123456!",
) -> tuple[dict[str, str], dict[str, object]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password, "nickname": f"昵称_{username}"},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data
