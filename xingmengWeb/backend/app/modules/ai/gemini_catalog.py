"""Operator-only catalog import: python -m app.modules.ai.gemini_catalog.

Add streaming Gemini chat models to the configured WishToApp channel. No prompts,
scheduled requests or user-triggered changes to the model registry.
"""
from __future__ import annotations

import asyncio
import re

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_session_factory
from app.db.models import LlmModel, LlmProvider
from app.shared.security import decrypt_secret

CODE = "wishtoapp-gemini"
BASE_URL = "https://sub2api.wishtoapp.com/v1beta"


async def sync_catalog(db: AsyncSession) -> list[str]:
    provider = await db.scalar(select(LlmProvider).where(LlmProvider.code == CODE))
    if not (provider and provider.is_enabled and provider.provider_type == "gemini_native"
            and provider.base_url.rstrip("/") == BASE_URL and provider.api_key_encrypted):
        raise ValueError("Configure the WishToApp Gemini channel first")
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        response = await client.get(BASE_URL + "/models", headers={
            "x-goog-api-key": decrypt_secret(provider.api_key_encrypted),
        })
        response.raise_for_status()
        entries = response.json()["models"]

    known = (await db.scalars(select(LlmModel).where(LlmModel.purpose == "chat"))).all()
    saved = {m.upstream_model for m in known if m.provider_id == provider.id}
    added = []
    for entry in entries:
        if not isinstance(entry, dict) or "streamGenerateContent" not in (entry.get("supportedGenerationMethods") or []):
            continue
        name = str(entry.get("name")).removeprefix("models/")
        if (name in saved or not re.fullmatch(r"gemini-[a-zA-Z0-9._-]{1,80}", name)
                or set(re.split(r"[-_.]", name.lower())) & {
                    "image", "vision", "audio", "tts", "video", "live", "embedding", "embeddings", "robotics"
                }):
            continue
        # Reuse local policy for exact matches. For a new upstream use the
        # platform defaults, never guess the relay's monetary prices.
        peers = [m for m in known if m.upstream_model == name and m.is_enabled]
        policy = {}
        if peers:
            peer = max(peers, key=lambda m: (m.is_pro_only, m.price_output_per_1k))
            policy = {key: getattr(peer, key) for key in (
                "price_input_per_1k", "price_cached_input_per_1k", "price_output_per_1k",
                "is_pro_only", "context_window", "supports_reasoning",
            )}
        limit = entry.get("inputTokenLimit")
        if type(limit) is int and 4096 <= limit <= 2_097_152:
            policy["context_window"] = limit
        db.add(LlmModel(
            provider_id=provider.id, purpose="chat", model_key="wishtoapp-" + name,
            upstream_model=name, display_name=name.replace("-", " ").title(),
            supports_prefix_cache=False, **policy,
        ))
        saved.add(name)
        added.append(name)
    await db.flush()
    return added


async def main():
    async with get_session_factory()() as db, db.begin():
        added = await sync_catalog(db)
    print("Added Gemini chat models:", added)


if __name__ == "__main__":
    asyncio.run(main())
