"""Exercise real registry and session routing with synthetic local credentials."""
import httpx
import pytest
from sqlalchemy import select

from app.db.models import LlmModel, LlmProvider
from app.modules.ai.gemini_catalog import BASE_URL, CODE, sync_catalog
from app.modules.stories.router import _resolve_provider_config
from app.shared.security import encrypt_provider_secret
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_gemini_catalog_routes(client, db_session, monkeypatch):
    headers, _ = await register_user(client)
    relay = LlmProvider(code=CODE, name="WishToApp", provider_type="gemini_native",
                        base_url=BASE_URL, api_key_encrypted=encrypt_provider_secret("test-wish-secret"))
    original = LlmProvider(code="old", name="Old", provider_type="openai_compat",
                           base_url="https://old.invalid/v1", api_key_encrypted=encrypt_provider_secret("old"))
    db_session.add_all([relay, original])
    await db_session.flush()
    db_session.add(LlmModel(provider_id=original.id, model_key="gemini-alpha", upstream_model="gemini-alpha",
                            display_name="Alpha", context_window=131072))
    await db_session.commit()
    ids = ["alpha", "alpha", "3.5-flash", "image-preview", "tts", "embedding-001", "2.0-live", "bad/path", "video"]
    entries = [{"name": "models/gemini-" + suffix, "supportedGenerationMethods": ["streamGenerateContent"]}
               for suffix in ids]
    entries.extend([{"name": "models/gemini-not-streamable"}, None, {}])
    orig_get = httpx.AsyncClient.get

    async def get(self, url, **kwargs):
        if str(url).startswith("https://sub2api."):
            assert url == relay.base_url + "/models"
            assert kwargs["headers"]["x-goog-api-key"] == "test-wish-secret"
            return httpx.Response(200, json={"models": entries}, request=httpx.Request("GET", url))
        return await orig_get(self, url, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert await sync_catalog(db_session) == ["gemini-alpha", "gemini-3.5-flash"]
    assert await sync_catalog(db_session) == []
    await db_session.commit()
    reply = await client.get("/api/v1/models")
    assert "test-wish-secret" not in reply.text
    assert len(reply.json()["items"]) == 3
    options = [m for m in reply.json()["items"] if m["provider_name"] == "WishToApp"]
    assert len(options) == 2
    key = next(m["model_key"] for m in options if m["context_window"] == 131072)
    assert key != "gemini-alpha"
    old_cfg, _, _ = await _resolve_provider_config(db_session, "gemini-alpha")
    cfg, _, _ = await _resolve_provider_config(db_session, key)
    assert old_cfg.base_url == original.base_url and old_cfg.api_key == "old"
    assert cfg.upstream_model == "gemini-alpha" and cfg.api_key == "test-wish-secret"
    assert cfg.base_url == relay.base_url and cfg.provider_type == "gemini_native"
    card = await client.post("/api/v1/cards", headers=headers, json={
        "title": "车站的星光", "system_prompt": "test", "first_message": "欢迎。"})
    sessions = "/api/v1/sessions"
    session = await client.post(sessions, headers=headers, json={
        "card_id": card.json()["id"], "model_key": key, "core_protocol": 3})
    url = sessions + "/" + session.json()["id"]
    assert (await client.get(url, headers=headers)).json()["model_key"] == key
    h = {**headers, "X-XM-Core": "2"}
    assert (await client.patch(url, headers=h, json={"model_key": "gemini-alpha"})).is_success
    assert (await client.get(url, headers=headers)).json()["model_key"] == "gemini-alpha"
    item = await db_session.scalar(select(LlmModel).where(LlmModel.model_key == key))
    item.is_enabled = False
    await db_session.commit()
    assert await sync_catalog(db_session) == []
    assert key not in [m["model_key"] for m in (await client.get("/api/v1/models")).json()["items"]]

@pytest.mark.asyncio
async def test_native_stream_uses_header_and_only_exposes_dialogue(monkeypatch):
    from app.modules.ai.providers import GeminiNativeAdapter, ProviderConfig

    def serve(req):
        assert req.url.path.endswith("/models/gemini-alpha:streamGenerateContent")
        assert req.headers["x-goog-api-key"] == "synthetic-key"
        assert "synthetic-key" not in str(req.url)
        return httpx.Response(200, text=(
            'data: {"candidates":[{"content":{"parts":[{"text":"private","thought":true},'
            '{"text":"欢迎回来"}]},"finishReason":"STOP"}],'
            '"usageMetadata":{"promptTokenCount":12,"candidatesTokenCount":7,'
            '"thoughtsTokenCount":3,"totalTokenCount":22}}\n\n'
        ))

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(serve), **kw))
    cfg = ProviderConfig("gemini_native", BASE_URL, "synthetic-key", "gemini-alpha", lite_timing={})
    events = [e async for e in GeminiNativeAdapter().stream_chat(cfg, [{"role": "user", "content": "你好"}])]
    assert [e.kind for e in events] == ["text_delta", "usage", "done"]
    assert events[0].text == "欢迎回来"
    assert events[1].usage.output_tokens == 10
    assert events[1].usage.reasoning_tokens == 3
