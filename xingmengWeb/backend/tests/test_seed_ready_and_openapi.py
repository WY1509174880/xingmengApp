from __future__ import annotations

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.seed import seed_all


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_populates_flagship_cards(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    first = await seed_all(db_session)
    assert first["users"] == 1
    assert first["cards"] == 13
    assert first["mods"] == 3
    assert first["llm_providers"] == 4
    assert first["image_providers"] == 2

    # Second run must be 100% idempotent (0 duplicates)
    second = await seed_all(db_session)
    assert all(v == 0 for v in second.values())

    # Public cards endpoint returns both flagship cards
    cards = (await client.get("/api/v1/cards")).json()["items"]
    slugs = {c["slug"] for c in cards}
    assert {"before-last-train", "shen-zhiyao"}.issubset(slugs)


@pytest.mark.asyncio
async def test_ready_probe_and_openapi_contract(client: httpx.AsyncClient) -> None:
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = await client.get("/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["postgres"] is True
    assert "redis" in body

    openapi = await client.get("/openapi.json")
    assert openapi.status_code == 200
    spec = openapi.json()
    paths = spec["paths"]
    assert "/api/v1/sessions/{session_id}/chat/stream" in paths
    assert "/api/v1/sessions/{session_id}/turns/{turn_id}" in paths
    assert "/api/v1/sessions/{session_id}/turns/{turn_id}/memory-lens" in paths
    assert "/api/v1/sessions/{session_id}/turns/{turn_id}/inspector" in paths
    assert "/api/admin/v1/metrics/overview" in paths
