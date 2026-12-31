"""Tests use generated credentials and the local test database only."""
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from app.config import get_settings
from app.db.models import LlmModel, LlmProvider
from app.modules.stories.router import _resolve_provider_config
from app.shared.security import decrypt_secret, encrypt_provider_secret, encrypt_secret
from tests.conftest import register_user


def test_provider_key_is_optional_and_legacy_ciphertexts_are_readable(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider_encryption_key", "")
    old = encrypt_provider_secret("legacy")
    user_secret = encrypt_secret("user")
    monkeypatch.setattr(settings, "llm_provider_encryption_key", Fernet.generate_key().decode())
    new = encrypt_provider_secret("relay")
    assert decrypt_secret(new) == "relay"
    assert decrypt_secret(old) == "legacy"
    assert decrypt_secret(user_secret) == "user"
    monkeypatch.setattr(settings, "llm_provider_encryption_key", "")
    with pytest.raises(RuntimeError, match="LLM_PROVIDER_ENCRYPTION_KEY"):
        decrypt_secret(new)


@pytest.mark.asyncio
async def test_default_model_picker_story_and_explicit_selection(client, db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "default_llm_model", "primary")
    monkeypatch.setattr(settings, "llm_provider_encryption_key", Fernet.generate_key().decode())
    headers, _ = await register_user(client)
    provider = LlmProvider(
        code="test-relay", name="Test Relay", provider_type="openai_compat",
        base_url="https://relay.invalid/v1", api_key_encrypted=encrypt_provider_secret("test-api-secret"),
    )
    db_session.add(provider)
    await db_session.flush()
    for key, price in [("cheaper", "0.01"), ("primary", "0.30")]:
        db_session.add(LlmModel(
            provider_id=provider.id, model_key=key, upstream_model=key, display_name=key,
            price_output_per_1k=Decimal(price),
        ))
    await db_session.commit()
    res = await client.get("/api/v1/models")
    assert [m["model_key"] for m in res.json()["items"]] == ["primary", "cheaper"]
    assert "test-api-secret" not in res.text and provider.api_key_encrypted not in res.text
    card = await client.post("/api/v1/cards", headers=headers, json={
        "title": "星港来信", "system_prompt": "讲述旅人的故事", "first_message": "船靠岸了。",
    })
    assert card.status_code == 201
    sessions = "/api/v1/sessions"
    for explicit in [None, "cheaper"]:
        body = {"card_id": card.json()["id"]}
        if explicit:
            body["model_key"] = explicit
        session = await client.post(sessions, headers=headers, json=body)
        assert session.status_code == 201
        saved = (await client.get(sessions + "/" + session.json()["id"], headers=headers)).json()
        assert saved["model_key"] == (explicit or "primary")
        cfg, _, _ = await _resolve_provider_config(db_session, saved["model_key"])
        assert cfg.upstream_model == (explicit or "primary")
        assert cfg.api_key == "test-api-secret"
