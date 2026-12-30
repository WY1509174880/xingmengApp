from __future__ import annotations

import json
import asyncio
import logging
import httpx
import hashlib
import time
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db, utcnow
from app.db.models import (
    Card,
    CardMod,
    LlmModel,
    LlmProvider,
    MemoryFact,
    MemoryStateSnapshot,
    MemorySummary,
    MemoryThread,
    StoryBranch,
    StorySession,
    StoryTurn,
    User,
    UserByokConfig,
    WorldbookEntry,
)
from app.modules.ai.composer import compose_prompt
from app.modules.ai.core_v2.context import compose as compose_v2
from app.modules.ai.core_v2.history import parse_output
from app.modules.ai.core_v2.protocol import (
    generation_version,
    is_lite,
    is_story_v3,
    is_trial,
    require_write_access,
    story_v3_managed_delta,
    trial_info,
)
from app.modules.ai.core_v2.lite import instructions as lite_instructions, parse_lite
from app.modules.story_v3.composer_v3 import compose_story_v3
from app.modules.story_v3.ledger import (
    invalidate_story_v3_from_turns,
    retrieve_story_v3_context_bundle,
    run_blind_intent_drafts,
    sync_turn_memory_tables,
)
from app.modules.story_v3.models import StoryV3ActorBelief
from app.modules.story_v3.wal_worker import enqueue_story_v3_wal, finalize_story_v3_turn_display
from app.modules.theater.db import get_theater_db
from app.modules.stories.inline import KEY as INLINE_KEY, new_flow, snapshot
from app.modules.stories.st_state import snapshots, patch_warning
from app.modules.stories import st_operations, st_private
from starlette.concurrency import run_in_threadpool
from app.modules.stories.st_plugins import PluginCall, call_plugin
from app.modules.ai.providers import LlmStreamEvent,LlmUsage, ProviderConfig, provider_registry
from app.modules.auth.deps import get_current_user
from app.modules.billing.service import ensure_wallet, settle_turn_usage
from app.modules.memory.engine import (
    BranchMemoryBundle,
    get_branch_ancestry_ids,
    get_branch_turn_chain,
    get_branch_turn_page,
    invalidate_turn_memory,
    retrieve_branch_memory,
)
from app.modules.memory.parser import check_consistency, estimate_tokens, merge_state_slots, parse_turn_output
from app.modules.preflight.engine import OFFICIAL_GENRE_TEMPLATES, run_preflight
from app.shared.arq_pool import enqueue_arq_job
from app.shared.errors import AppError, forbidden, insufficient_stardust, not_found
from app.shared.moderation import acquire_user_chat_lock, check_rate_limit, check_text_safety
from app.shared.security import decrypt_secret

router = APIRouter(prefix="/api/v1", tags=["stories"])


# Immutable original files are private. Cache only the missing prompt metadata,
# never the PNG, and never rewrite a user's edited or disabled regex.
_legacy_prompts: dict[str, tuple[dict, dict]] = {}


def _read_legacy_prompt(raw):
    from app.modules.cards.st_parser import parse_st_card_bytes

    try:
        parsed = parse_st_card_bytes(raw)
    except (AppError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return {}, {}
    dual = {
        i: (r.find_regex, r.replace_string, r.placement)
        for i, r in enumerate(parsed.regex_mods) if r.also_prompt
    }
    return parsed.st_prompt, dual


async def _active_prompt_mods(db, card, enabled_ids, owner_id=None):
    from types import SimpleNamespace
    from app.db.models import StCardSource

    enabled = {key for key in enabled_ids or [] if ":" not in key}
    query = select(CardMod).where((CardMod.card_id == card.id) | CardMod.card_id.is_(None))
    active = [
        m for m in await db.scalars(query)
        if (m.card_id or not (m.config_json or {}).get("_xm_private") or m.author_id == owner_id)
        and (str(m.id) in enabled or (not enabled and m.is_default_enabled and m.card_id == card.id))
    ]
    if not card.slug.startswith("st-") or "_st_prompt" in (card.opening_schema_json or {}):
        return active
    source = StCardSource.card_id == card.id
    digest = await db.scalar(select(StCardSource.sha256).where(source))
    if not digest:
        return active
    if digest not in _legacy_prompts:
        raw = await db.scalar(select(StCardSource.original).where(source))
        metadata = await run_in_threadpool(_read_legacy_prompt, raw)
        if len(_legacy_prompts) >= 32:
            _legacy_prompts.pop(next(iter(_legacy_prompts)))
        _legacy_prompts[digest] = metadata
    # Non-mapped request-local attribute, just like a freshly parsed ST payload.
    card.st_prompt, dual = _legacy_prompts[digest]
    for i, mod in enumerate(active):
        cfg = mod.config_json
        if (mod.card_id != card.id or mod.mod_type != "regex" or not isinstance(cfg, dict)
                or "also_prompt" in cfg or cfg.get("scope") != "display"):
            continue
        order = cfg.get("st_order")
        if isinstance(order, int) and dual.get(order) == (
            cfg.get("find_regex"), cfg.get("replace_string"), cfg.get("placement")
        ):
            active[i] = SimpleNamespace(id=mod.id, mod_type="regex", config_json={**cfg, "also_prompt": True})
    return active


def _mod_instructions(mods):
    presets, checks = [], []
    for mod in mods:
        cfg = mod.config_json or {}
        if not isinstance(cfg, dict):
            continue
        if mod.mod_type == "preset":
            presets.extend(str(x) for x in [cfg.get("prompt") or cfg.get("instructions"), cfg.get("pre")] if x)
        elif mod.mod_type == "preflight_check":
            rules = cfg.get("checks")
            if isinstance(rules, list):
                checks.extend(c for c in rules if isinstance(c, dict))
            elif cfg.get("prompt"):
                checks.append({"id": str(mod.id), "rule": cfg["prompt"]})
    return "\n".join(dict.fromkeys(presets)), checks


class WorldOverlay(BaseModel):
    changes: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=1024)
    deleted: list[str | int] = Field(default_factory=list, max_length=4096)
    entries: list[dict[str, Any]] = Field(default_factory=list, max_length=1024)

    def checked(self):
        data = self.model_dump()
        if len(json.dumps(data, ensure_ascii=False)) > 256000 or any(
            not isinstance(row.get("uid"), (str, int)) for row in self.entries
        ):
            raise AppError("WORLD_OVERLAY", "世界书覆盖过长或缺少条目标识", 422)
        return data


def _reveal_explicit_prop(fact, key, target):
    # Only an explicit UI action changes a prop's metadata. Never infer a recipient from text.
    if fact.source != "theater_prop" or key not in (fact.entities or []):
        return False
    if not isinstance(target, str) or not target.strip() or target.strip() in (fact.knowers or []):
        return False
    fact.knowers = [*(fact.knowers or []), target.strip()]
    return True


def _order_mods(mods, enabled_ids):
    order = {k: i for i, k in enumerate(enabled_ids or [])}

    def key(mod):
        ident = str(mod.id)
        config = mod.config_json if isinstance(mod.config_json, dict) else {}
        position = config.get("st_order")
        return (position if isinstance(position, int) else 0, order.get(ident, len(order)), ident)

    return sorted(mods, key=key)


class SessionCreateReq(BaseModel):
    core_v2_trial: bool = False
    core_lite_trial: bool = False
    core_v3_trial: bool = False
    managed_memory_delta: bool = False
    preflight_level: str | None = Field(default=None, pattern="^(off|standard|strict)$")
    card_id: uuid.UUID
    title: str | None = None
    enabled_mod_ids: list[str] = Field(default_factory=list)
    opening_payload: dict[str, Any] = Field(default_factory=dict)
    opening_text: str | None = None
    model_key: str | None = None


class SessionPatchReq(BaseModel):
    title: str | None = None
    view_mode: str | None = Field(default=None, pattern="^(theater|reading)$")
    model_key: str | None = None
    preflight_level: str | None = Field(default=None, pattern="^(off|standard|strict)$")
    cot_strategy: str | None = Field(default=None, pattern="^(coexist|takeover|enhance)$")
    cache_strategy: str | None = Field(default=None, pattern="^(cost_first|recall_first)$")
    enabled_mod_ids: list[str] | None = None
    disabled_worldbook_ids: list[str] | None = None
    is_archived: bool | None = None


class MemorySummaryPutReq(BaseModel):
    branch_id: uuid.UUID | None = None
    summary_text: str = Field(min_length=1, max_length=4000)


class ChatStreamReq(BaseModel):
    expected_head_id: uuid.UUID | None = None
    core_protocol: int = 1
    world_overlay: WorldOverlay | None = None
    card_context: str = Field(default="", max_length=64000)
    isolated_generation: bool = False
    hidden_messages: list[int] = Field(default_factory=list, max_length=4096)
    branch_id: uuid.UUID | None = None
    content: str = Field(min_length=1)
    stage_action: dict[str, Any] | None = None
    present_cast: list[str] | None = None


class RewriteReq(BaseModel):
    expected_revision: int | None = Field(default=None, ge=1)
    core_protocol: int = 1
    instruction: str | None = None


class TurnPatchReq(BaseModel):
    raw_content: str | None = None
    is_bookmarked: bool | None = None


class StageActionReq(BaseModel):
    branch_id: uuid.UUID | None = None
    action_type: str = Field(pattern="^(reveal_prop|set_scene|set_sprite)$")
    prop_key: str | None = None
    target_character: str | None = None
    bg: str | None = None
    cg_key: str | None = None


class BranchCreateReq(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    fork_from_turn_id: uuid.UUID


class MemoryStatePatchReq(BaseModel):
    slots_json: dict[str, Any]


class MemoryFactCreateReq(BaseModel):
    branch_id: uuid.UUID | None = None
    fact_type: str = "event"
    text: str = Field(min_length=1, max_length=200)
    entities: list[str] = Field(default_factory=list)
    knowers: list[str] = Field(default_factory=lambda: ["public"])
    importance: int = Field(default=3, ge=1, le=5)


class MemoryThreadCreateReq(BaseModel):
    branch_id: uuid.UUID | None = None
    kind: str = "mystery"
    one_liner: str = Field(min_length=1, max_length=200)
    importance: int = Field(default=4, ge=1, le=5)


class MemoryThreadPatchReq(BaseModel):
    status: str = Field(pattern="^(open|hinted|due|resolved|abandoned)$")


async def _chat_events(adapter, cfg, messages, *, retry=True):
    """Retry once before text only. A failed attempt never reaches settlement."""
    timing = getattr(cfg, "lite_timing", None)
    if timing is None:
        async for event in _chat_attempt(adapter, cfg, messages):
            yield event
        return

    for attempt in (1, 2):
        timing["attempts"] = attempt
        started = time.monotonic()
        written = False
        usage = failure = None
        async for event in _chat_attempt(adapter, cfg, messages):
            if event.kind == "error":
                failure = event
                continue
            if event.kind == "usage":
                usage = event
                continue
            if event.kind == "done":
                continue
            if event.kind == "text_delta" and event.text.strip():
                written = True
            yield event
        if not failure and written:
            if usage:
                yield usage
            yield LlmStreamEvent("done")
            return
        failure = failure or LlmStreamEvent("error", error_code="EMPTY_REPLY", retryable=True,
                                           error_message="模型未返回正文，原对话已保留")
        if written or not retry or attempt == 2 or not failure.retryable:
            yield failure
            return
        timing["failed_ms"] = round((time.monotonic() - started) * 1000)
        timing.pop("first_event_ms", None)
        logging.getLogger("uvicorn.error").warning("Lite retry before text: %s", failure.error_code)
        yield LlmStreamEvent("retry", error_code=failure.error_code)
        await asyncio.sleep(0.5)


async def _chat_attempt(adapter,cfg,messages):
    """Only visible progress extends the idle deadline, not upstream keepalives."""
    iterator=adapter.stream_chat(cfg,messages)
    loop=asyncio.get_running_loop()
    deadline=loop.time()+cfg.timeout_sec
    try:
        while True:
            async with asyncio.timeout_at(deadline):
                ev=await anext(iterator,None)
            if ev is None:
                break
            if ev.kind=="text_delta" and ev.text.strip():
                deadline=loop.time()+cfg.timeout_sec
            yield ev
    except (httpx.HTTPError,TimeoutError) as err:
        logging.getLogger("uvicorn.error").warning("model stream interrupted: %s",type(err).__name__)
        yield LlmStreamEvent("error",error_code="MODEL_UNAVAILABLE",retryable=True,error_message="模型响应超时或连接中断，原文已保留")
    finally:
        if hasattr(iterator,"aclose"):
            await iterator.aclose()


def _save_states(db,turn,card,parsed,memory):
    warnings,diffs=[],[]
    for owner,slots in (parsed.character_slots or {card.title:parsed.parsed_slots}).items():
        previous=next((x.slots_json for x in memory.l1_states if x.character_name==owner),None)
        merged,changes=merge_state_slots(previous,slots or None,turn_index=turn.turn_index)
        diffs.extend({**d,"character":owner} for d in changes)
        warnings.extend(check_consistency(prev_slots=previous,curr_slots=merged if slots else None,
            narrative_text=parsed.narrative_text,secret_facts_not_known_by_char=memory.l2_private_secrets))
        if slots or previous:
            db.add(MemoryStateSnapshot(session_id=turn.session_id,branch_id=turn.branch_id,turn_id=turn.id,
                turn_revision=turn.revision,character_name=owner,slots_json=merged,
                source="parsed" if slots else "inferred",is_active=True))
    return warnings+patch_warning(parsed.raw_content),diffs


def _trace_memory(turn,composed,memory):
    if composed.memory_policy_applied == "author_only":
        turn.recalled_fact_ids = []
        return {"memory_trace": composed.memory_trace, "memory_policy": "author_only",
                "extraction": {"revision": turn.revision, "status": "disabled"}, "recalled_facts": []}
    turn.recalled_fact_ids=composed.injected_ids
    used=[f for f in memory.l2_recalled_facts if str(f.id) in composed.injected_ids]
    for f in used:
        if f.branch_id==turn.branch_id:
            f.last_injected_turn=turn.turn_index
    return {"memory_trace":composed.memory_trace,
            "extraction":{"revision":turn.revision,"status":"pending"},
            "recalled_facts":[{"id":str(f.id),"text":f.text,"knowers":f.knowers} for f in used]}


async def _enqueue_memory(db,turn):
    revision=turn.revision
    queued=await enqueue_arq_job("extract_turn_memory_job",session_id=str(turn.session_id),
        branch_id=str(turn.branch_id),turn_id=str(turn.id),expected_revision=revision,
        extracted_facts=[],extracted_threads=[])
    if not queued:
        await db.refresh(turn,with_for_update=True)
        if turn.revision==revision and (turn.inspector_json or {}).get("extraction",{}).get("status")=="pending":
            turn.inspector_json={**turn.inspector_json,"extraction":{"status":"queue_unavailable","revision":revision}}
        await db.commit()
    return queued


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _resolve_provider_config(
    db: AsyncSession, model_key: str, *, user: User | None = None
) -> tuple[ProviderConfig, int, bool]:
    # Support user BYOK (0 stardust) when model_key == 'byok-custom'
    if model_key == "byok-custom" and user is not None:
        byok = await db.scalar(
            select(UserByokConfig).where(UserByokConfig.user_id == user.id, UserByokConfig.is_enabled.is_(True))
        )
        if byok is None or not byok.base_url or (byok.provider_type=="mock" and get_settings().app_env!="test"):
            raise AppError("BYOK_NOT_CONFIGURED", "请先在「我的 → 模型与 API」配置并启用 BYOK", 400)
        return (
            ProviderConfig(
                provider_type=byok.provider_type,
                base_url=byok.base_url,
                api_key=decrypt_secret(byok.api_key_encrypted),
                upstream_model=byok.model_name or "gpt-4o-mini",
            ),
            65536,
            True,
        )

    model = await db.scalar(select(LlmModel).where(LlmModel.model_key == model_key, LlmModel.is_enabled.is_(True)))
    if model is not None:
        if model.is_pro_only and user is not None:
            is_active_pro = user.pro_tier in {"pro", "pro_max"} and (
                user.pro_expires_at is None or user.pro_expires_at.replace(tzinfo=utcnow().tzinfo) > utcnow()
            )
            if not is_active_pro and user.role not in {"operator", "super_admin"}:
                raise AppError("PRO_REQUIRED", f"模型 {model.display_name} 仅限星梦 Pro 会员使用", 403)
        prov = await db.get(LlmProvider, model.provider_id)
        if prov is not None and prov.is_enabled and (prov.provider_type != "mock" or get_settings().app_env == "test"):
            return (
                ProviderConfig(
                    provider_type=prov.provider_type,
                    base_url=prov.base_url,
                    api_key=decrypt_secret(prov.api_key_encrypted),
                    upstream_model=model.upstream_model,
                    timeout_sec=prov.timeout_sec,
                    max_concurrency=prov.max_concurrency,
                    extra_headers={str(k): str(v) for k, v in (prov.extra_headers_json or {}).items()},
                ),
                model.context_window,
                False,
            )

    settings = get_settings()
    if settings.app_env == "production":
        raise AppError("MODEL_UNAVAILABLE", "所选模型暂不可用，请切换模型后重试", 503)
    if settings.default_llm_api_key and settings.default_llm_api_key != "sk-placeholder":
        return (
            ProviderConfig(
                provider_type="openai_compat",
                base_url=settings.default_llm_base_url,
                api_key=settings.default_llm_api_key,
                upstream_model=model_key or settings.default_llm_model,
            ),
            65536,
            False,
        )
    if settings.app_env != "test":
        raise AppError("MODEL_UNAVAILABLE", "请先配置可用的模型服务", 503)
    # Offline / local test fallback
    return (
        ProviderConfig(
            provider_type="mock",
            base_url="mock://local",
            api_key="",
            upstream_model=model_key or "mock-model",
        ),
        65536,
        False,
    )


async def _resolve_small_model_config(
    db: AsyncSession, purpose: str, fallback: ProviderConfig
) -> ProviderConfig:
    """Resolve unified small model (DeepSeek V4.1 Flash) for preflight / memory_extract."""
    m = await db.scalar(
        select(LlmModel).where(LlmModel.purpose == purpose, LlmModel.is_enabled.is_(True))
    )
    if m is not None:
        prov = await db.get(LlmProvider, m.provider_id)
        if prov is not None and prov.is_enabled and (prov.provider_type != "mock" or get_settings().app_env == "test"):
            return ProviderConfig(
                provider_type=prov.provider_type,
                base_url=prov.base_url,
                api_key=decrypt_secret(prov.api_key_encrypted),
                upstream_model=m.upstream_model,
                timeout_sec=prov.timeout_sec,
                max_concurrency=prov.max_concurrency,
                extra_headers={str(k): str(v) for k, v in (prov.extra_headers_json or {}).items()},
            )
    return fallback


async def _get_owned_session(db: AsyncSession, session_id: uuid.UUID, user: User) -> StorySession:
    sess = await db.get(StorySession, session_id)
    if sess is None:
        raise not_found("会话不存在")
    if sess.user_id != user.id:
        raise forbidden("无权访问他人故事存档")
    return sess


async def _protect_trial_write(request: Request, session_id: uuid.UUID,
                               user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)):
    # Chat and rewrite negotiate via their body. Other mutations use the Web client header.
    sess = await _get_owned_session(db, session_id, user)
    require_write_access(sess, request)
    if is_lite(sess) and "/memory/" in request.url.path:
        raise forbidden("Lite 存档不写入旧版记忆")


_trial_write = [Depends(_protect_trial_write)]


@router.post("/sessions/{session_id}/st-messages", dependencies=_trial_write)
async def st_messages(session_id: uuid.UUID, req: st_operations.Batch, user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    sess = await _get_owned_session(db, session_id, user)
    await db.refresh(sess, with_for_update=True)
    return await st_operations.edit_batch(db, sess, req)


@router.post("/sessions/{session_id}/st-quiet", dependencies=_trial_write)
async def st_quiet(session_id: uuid.UUID, req: st_operations.Quiet, user: User = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict:
    return await st_operations.quiet(db, await _get_owned_session(db, session_id, user), user, req,
                                     _resolve_provider_config)


@router.post("/sessions/{session_id}/st-private", dependencies=_trial_write)
async def st_resources(session_id: uuid.UUID, req: st_private.Request,
                       user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    sess = await _get_owned_session(db, session_id, user)
    if sess.is_deleted or sess.active_branch_id != req.branch_id:
        raise forbidden("请切换到当前存档分支")
    await check_rate_limit(f"st-resource:{user.id}", max_hits=240, window_sec=60)
    root = await run_in_threadpool(st_private.workspace, user.id, session_id, req.branch_id)
    try:
        result = await run_in_threadpool(st_private.run, root, req)
        return {"status": 200, "body": result}
    except AppError as err:
        return {"status": err.status_code, "body": {"error": True, "message": err.message}}


@router.post("/sessions/{session_id}/st-plugin", dependencies=_trial_write)
async def st_plugin(session_id: uuid.UUID, req: PluginCall, user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict:
    sess = await _get_owned_session(db, session_id, user)
    if sess.active_branch_id != req.branch_id:
        raise forbidden("请切换到当前存档分支")
    workspace = None
    plugin = req.path.split("/")[3:4]
    if plugin and plugin[0] in get_settings().st_workspace_plugins and not sess.is_deleted:
        workspace = (await run_in_threadpool(st_private.workspace, user.id, session_id, req.branch_id)).name
    return await call_plugin(user.id, req, workspace)


@router.get("/mods/official")
async def list_official_preflight_templates() -> dict[str, Any]:
    return {"templates": OFFICIAL_GENRE_TEMPLATES}


@router.post("/sessions", status_code=201)
async def create_session(
    body: SessionCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    card = await db.get(Card, body.card_id)
    if not card or card.visibility == "deleted" or (card.visibility not in {"public","unlisted"} and card.author_id != user.id):
        raise not_found("角色卡不存在")

    trial = (body.core_v2_trial or body.core_lite_trial) and not body.core_v3_trial
    if body.core_lite_trial and card.card_mode == "native_theater" and not get_settings().lite_stage_trials:
        raise AppError("LITE_READING_ONLY", "极简试演仅用于故事聊天", 400)
    if trial and (not get_settings().core_v2_trials or card.author_id != user.id):
        raise forbidden("V2 仅限已开放试演的本人角色卡")

    view_mode = "theater" if card.card_mode == "native_theater" else "reading"
    sess = StorySession(
        user_id=user.id,
        card_id=card.id,
        title=body.title or f"{card.title} · 新开局",
        view_mode=view_mode,
        model_key=body.model_key or get_settings().default_llm_model,
        preflight_level=body.preflight_level or card.default_preflight_mode,
        cot_strategy=card.default_cot_strategy,
        opening_payload_json={
            k: v
            for k, v in body.opening_payload.items()
            if not k.startswith("_stage_")
            and k not in {"_xm_core_v2", "_xm_core_lite", "_xm_core_v3", "_xm_v3_managed_delta"}
        },
        enabled_mod_ids=body.enabled_mod_ids,
    )
    sess.opening_payload_json = {**sess.opening_payload_json, "_xm_play_mode": view_mode}
    db.add(sess)
    await db.flush()

    if body.core_v3_trial:
        sess.opening_payload_json = {
            **sess.opening_payload_json,
            "_xm_core_v3": str(sess.id),
            "_xm_v3_managed_delta": bool(body.managed_memory_delta),
        }
    elif trial:
        sess.opening_payload_json = {**sess.opening_payload_json, "_xm_core_v2": str(sess.id)}
        if body.core_lite_trial:
            sess.opening_payload_json["_xm_core_lite"] = str(sess.id)
    main_branch = StoryBranch(session_id=sess.id, name="主线", turn_count=0)
    db.add(main_branch)
    await db.flush()
    sess.active_branch_id = main_branch.id

    # Seed opening turn (verbatim raw_content)
    opening_raw = (body.opening_text or card.first_message or "").strip()
    if view_mode == "theater" and not card.opening_html and card.first_message:
        opening_raw = card.first_message.strip()
    initial_stage = dict((card.theater_manifest_json or {}).get("initial_stage") or {})
    if opening_raw:
        parsed = (parse_lite if (body.core_lite_trial or body.core_v3_trial) else parse_output if trial else parse_turn_output)(opening_raw)
        t0 = StoryTurn(
            session_id=sess.id,
            branch_id=main_branch.id,
            parent_turn_id=None,
            turn_index=1,
            role="system_opening",
            revision=1,
            raw_content=parsed.raw_content,
            narrative_text=parsed.narrative_text,
            state_block_raw=parsed.state_block_raw,
            stage_state_json=initial_stage,
            token_count=estimate_tokens(parsed.narrative_text),
        )
        db.add(t0)
        await db.flush()
        main_branch.head_turn_id = t0.id
        main_branch.turn_count = 1
        if body.core_v3_trial:
            await sync_turn_memory_tables(
                tdb,
                session_id=sess.id,
                branch_id=main_branch.id,
                branch_ids=[main_branch.id],
                valid_turn_revs={t0.id: 1},
                turn_id=t0.id,
                turn_revision=1,
                turn_index=1,
                raw_content=opening_raw,
            )
            await tdb.commit()

    # Seed theater private props into L2 knowers=['player'] (Information Asymmetry)
    for prop in ([] if body.core_lite_trial else (card.theater_manifest_json or {}).get("private_props") or []):
        if isinstance(prop, dict) and prop.get("fact_text"):
            db.add(
                MemoryFact(
                    session_id=sess.id,
                    branch_id=main_branch.id,
                    source_turn_id=main_branch.head_turn_id,
                    source_turn_revision=1,
                    fact_type="secret",
                    text=str(prop["fact_text"])[:200],
                    entities=[str(prop.get("key") or "prop")],
                    knowers=["player"],
                    importance=5,
                    status="active",
                    source="theater_prop",
                )
            )

    # Seed creator-planted threads into L3 (hidden from player by default to prevent spoilers!)
    for th in ([] if body.core_lite_trial else card.planted_threads_json or []):
        if isinstance(th, dict) and th.get("one_liner"):
            db.add(
                MemoryThread(
                    session_id=sess.id,
                    branch_id=main_branch.id,
                    kind=str(th.get("kind") or "mystery"),
                    one_liner=str(th["one_liner"])[:200],
                    trigger_json=th.get("trigger") if isinstance(th.get("trigger"), dict) else {},
                    importance=int(th.get("importance") or 4),
                    status="open",
                    planted_turn_index=1,
                    last_touched_turn_index=1,
                    player_visible=bool(th.get("player_visible", False)),
                    source="card_planted",
                )
            )

    card.stats_plays += 1
    await db.commit()
    return {
        "id": str(sess.id),
        "card_id": str(card.id),
        "title": sess.title,
        "view_mode": sess.view_mode,
        "active_branch_id": str(main_branch.id),
        **trial_info(sess),
        "preflight_level": sess.preflight_level,
        "cot_strategy": sess.cot_strategy,
    }


@router.get("/sessions")
async def list_sessions(
    card_id: uuid.UUID | None = Query(default=None),
    include_archived: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(StorySession).where(StorySession.user_id == user.id, StorySession.is_deleted.is_(False))
    if card_id:
        stmt = stmt.where(StorySession.card_id == card_id)
    if not include_archived:
        stmt = stmt.where(StorySession.is_archived.is_(False))
    rows = (await db.scalars(stmt.order_by(desc(StorySession.last_active_at)))).all()
    # Cards outside the first discover page still need a lightweight resume tile.
    cards = (await db.execute(select(Card.id, Card.title, Card.slug, Card.cover_url, Card.card_mode,
                                     Card.card_genre, Card.summary).where(
        Card.id.in_({s.card_id for s in rows}),
        (Card.visibility.in_(["public","unlisted"])) | (Card.author_id == user.id)))).mappings()
    tiles = {c["id"]: {**c, "id":str(c["id"])} for c in cards}
    branch_ids = [s.active_branch_id for s in rows if s.active_branch_id is not None]
    branch_turns: dict[uuid.UUID, int] = {}
    if branch_ids:
        brs = (await db.scalars(select(StoryBranch).where(StoryBranch.id.in_(branch_ids)))).all()
        branch_turns = {b.id: max(0, int(b.turn_count or 0)) for b in brs}
    return {
        "items": [
            {
                "id": str(s.id),
                "card_id": str(s.card_id),
                "card": tiles.get(s.card_id),
                "title": s.title,
                "view_mode": s.view_mode,
                "active_branch_id": str(s.active_branch_id) if s.active_branch_id else None,
                "turn_count": branch_turns.get(s.active_branch_id, 0) if s.active_branch_id else 0,
                "model_key": s.model_key,
                **trial_info(s),
                "preflight_level": s.preflight_level,
                "is_archived": s.is_archived,
                "total_stardust_spent": float(s.total_stardust_spent),
                "last_active_at": s.last_active_at.isoformat(),
            }
            for s in rows
        ]
    }


def _prop_items(card):
    return [p for p in (card.theater_manifest_json or {}).get("private_props") or []
            if isinstance(p, dict) and p.get("key")]


def _stage_prompt(sess, card, state):
    # S0 trial only. No passive inspection, player inventory or unrevealed text in the prompt.
    if not is_lite(sess) or sess.view_mode != "theater":
        return ""
    revealed = set(state.get("revealed_props") or [])
    lines = [str(p["fact_text"])[:1000] for p in _prop_items(card)
             if p["key"] in revealed and p.get("fact_text")]
    return ("\n【本分支玩家已公开的道具】\n" + "\n".join(lines)) if lines else ""


@router.get("/sessions/{session_id}/props/{prop_key}")
async def peek_prop(session_id: uuid.UUID, prop_key: str, user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)):
    sess = await _get_owned_session(db, session_id, user)
    card = await db.get(Card, sess.card_id)
    if (sess.view_mode != "theater" or not card or card.visibility == "deleted" or
            (card.author_id != user.id and card.visibility not in {"public", "unlisted"})):
        raise not_found("道具不可用")
    for prop in _prop_items(card):
        if prop["key"] == prop_key:
            return {"text": prop.get("player_text") or prop.get("fact_text") or ""}
    raise not_found("道具不可用")


@router.get("/sessions/{session_id}")
async def get_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    return {
        "id": str(sess.id),
        "card_id": str(sess.card_id),
        "title": sess.title,
        "view_mode": sess.view_mode,
        "active_branch_id": str(sess.active_branch_id) if sess.active_branch_id else None,
        "model_key": sess.model_key,
        **trial_info(sess),
        "preflight_level": sess.preflight_level,
        "cot_strategy": sess.cot_strategy,
        "cache_strategy": sess.cache_strategy,
        "enabled_mod_ids": sess.enabled_mod_ids,
        "opening_payload_json": sess.opening_payload_json,
        "total_stardust_spent": float(sess.total_stardust_spent),
    }


@router.patch("/sessions/{session_id}", dependencies=_trial_write)
async def patch_session(
    session_id: uuid.UUID,
    body: SessionPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    if (sess.opening_payload_json or {}).get("_xm_play_mode") and "view_mode" in body.model_fields_set and body.view_mode != sess.view_mode:
        raise forbidden("存档模式不可更改")
    if body.model_key is not None:
        await _resolve_provider_config(db,body.model_key,user=user)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(sess, k, v)
    await db.commit()
    return {
        "id": str(sess.id),
        "title": sess.title,
        "view_mode": sess.view_mode,
        "model_key": sess.model_key,
        **trial_info(sess),
        "preflight_level": sess.preflight_level,
        "enabled_mod_ids": sess.enabled_mod_ids,
        "is_archived": sess.is_archived,
    }


@router.delete("/sessions/{session_id}", dependencies=_trial_write)
async def delete_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    sess = await _get_owned_session(db, session_id, user)
    sess.is_deleted = True
    await db.commit()
    return {"deleted": True}


def _stage_at(sess: StorySession,bid: uuid.UUID,turn: StoryTurn) -> dict[str,Any]:
    state=dict(turn.stage_state_json or {})
    patch=(sess.opening_payload_json or {}).get("_stage_"+str(bid))
    if isinstance(patch,dict) and patch.get("turn")==str(turn.id):
        state.update(patch["state"])
    return state


@router.get("/sessions/{session_id}/turns")
async def list_turns(
    session_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
    before_turn_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = branch_id or sess.active_branch_id
    if bid is None:
        return {
            "items": [],
            "total_count": 0,
            "total_tokens": 0,
            "has_more": False,
            "next_before_turn_id": None,
        }
    ancestors = []
    if limit is not None or before_turn_id is not None:
        chain, total_count, total_tokens, has_more, next_before = await get_branch_turn_page(
            db,
            sess.id,
            bid,
            ancestors=ancestors,
            limit=limit or 36,
            before_turn_id=before_turn_id,
        )
    else:
        chain = await get_branch_turn_chain(db, sess.id, bid)
        total_count = len(chain)
        total_tokens = sum(int(t.token_count or 0) for t in chain)
        has_more = False
        next_before = None
    states = await snapshots(db, sess, ancestors, chain)
    return {
        "branch_id": str(bid),
        "total_count": total_count,
        "total_tokens": total_tokens,
        "has_more": has_more,
        "next_before_turn_id": str(next_before) if next_before else None,
        "items": [
            {
                "id": str(t.id),
                "branch_id": str(t.branch_id),
                "parent_turn_id": str(t.parent_turn_id) if t.parent_turn_id else None,
                "turn_index": t.turn_index,
                "role": t.role,
                "revision": t.revision,
                "raw_content": t.raw_content,  # Zero-Sanitize verbatim
                **states.get(t.id, {}),
                **({"inline": data} if (data := snapshot(t)) else {}),
                "st": (t.inspector_json or {}).get("st", {}),
                "narrative_text": t.narrative_text,
                "stage_state_json": _stage_at(sess,bid,t),
                "consistency_warnings": t.consistency_warnings_json,
                "is_bookmarked": t.is_bookmarked,
                "token_count": t.token_count,
            }
            for t in chain
        ],
    }


@router.post("/sessions/{session_id}/stage-action", dependencies=_trial_write)
async def trigger_stage_action(
    session_id: uuid.UUID,
    body: StageActionReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Commit an explicit player action to the active branch only."""
    sess = await _get_owned_session(db, session_id, user)
    await db.refresh(sess, with_for_update=True)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "会话未绑定分支", 400)
    branch = await db.get(StoryBranch, bid)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")

    if bid != sess.active_branch_id:
        raise st_operations.conflict()
    if is_lite(sess) and sess.view_mode == "theater":
        if not get_settings().lite_stage_trials:
            raise forbidden("剧场试演已关闭")
        card = await db.get(Card, sess.card_id)
        if body.action_type == "reveal_prop" and not any(p["key"] == body.prop_key for p in _prop_items(card)):
            raise not_found("道具不存在")
    updated_facts = 0
    if body.action_type == "reveal_prop" and body.prop_key:
        facts = (
            await db.scalars(
                select(MemoryFact).where(
                    MemoryFact.session_id == sess.id,
                    MemoryFact.branch_id == bid,
                    MemoryFact.status == "active",
                )
            )
        ).all()
        target = body.target_character or "public"
        for f in facts:
            if is_trial(sess):
                updated_facts += int(_reveal_explicit_prop(f, body.prop_key, body.target_character))
                continue
            if body.prop_key in (f.entities or []):
                knowers = list(f.knowers or [])
                if target not in knowers:
                    knowers.append(target)
                    f.knowers = knowers
                    updated_facts += 1

    stage_state: dict[str, Any] = {}
    if branch.head_turn_id:
        head = await db.get(StoryTurn, branch.head_turn_id)
        if head is not None:
            stage_state = _stage_at(sess,bid,head)
            if body.prop_key:
                revealed = list(stage_state.get("revealed_props") or [])
                if body.prop_key not in revealed:
                    revealed.append(body.prop_key)
                stage_state["revealed_props"] = revealed
            if body.bg:
                stage_state["bg"] = body.bg
            if body.cg_key:
                stage_state["cg_key"] = body.cg_key
            # A shared fork head must never be edited in place.
            data=dict(sess.opening_payload_json or {})
            data["_stage_"+str(bid)]={"turn":str(head.id),"state":stage_state}
            sess.opening_payload_json=data

    await db.commit()
    return {"ok": True, "updated_facts": updated_facts, "stage_state": stage_state}


@router.post("/sessions/{session_id}/chat/stream")
async def chat_stream(
    session_id: uuid.UUID,
    body: ChatStreamReq,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> StreamingResponse:
    sess = await _get_owned_session(db, session_id, user)
    trial = generation_version(sess, body)
    lite = is_lite(sess)
    v3 = is_story_v3(sess)
    v3_managed = story_v3_managed_delta(sess)
    if lite or v3 or sess.view_mode == "theater":
        # Serialize the check and commit even across workers. A lost response
        # must not let the same web request append to a newer branch head.
        await db.refresh(sess, with_for_update=True)
    await check_rate_limit(f"chat:{user.id}", max_hits=30, window_sec=60)
    card = await db.get(Card, sess.card_id)
    if card is None:
        raise not_found("角色卡不存在")

    provider_cfg, ctx_window, is_byok = await _resolve_provider_config(db, sess.model_key, user=user)
    if not is_byok:
        wallet = await ensure_wallet(db, user.id)
        if wallet.available_stardust <= 0:
            raise insufficient_stardust(float(wallet.available_stardust), 0.1)

    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    branch = await db.get(StoryBranch, bid)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")

    if sess.active_branch_id != bid:
        raise st_operations.conflict()
    if (lite or sess.view_mode == "theater") and "expected_head_id" in body.model_fields_set and branch.head_turn_id != body.expected_head_id:
        raise AppError("STALE_TURN", "当前分支已有变化，请核对最新消息", 409)

    stages = {}
    def checkpoint(name):
        if lite:
            stages[name] = round((time.monotonic() - request.state.received_at) * 1000)

    checkpoint("access")
    # Apply inline stage_action (e.g. reveal_prop) before memory retrieval
    if body.stage_action and body.stage_action.get("type") == "reveal_prop":
        prop_key = str(body.stage_action.get("prop_key") or "")
        if prop_key:
            facts = (
                await db.scalars(
                    select(MemoryFact).where(MemoryFact.session_id == sess.id, MemoryFact.branch_id==bid, MemoryFact.status == "active")
                )
            ).all()
            for f in facts:
                if trial:
                    _reveal_explicit_prop(f, prop_key, body.stage_action.get("target_character"))
                elif prop_key in (f.entities or []) and card.title not in (f.knowers or []):
                    f.knowers = [*(f.knowers or []), card.title, "public"]

    chain = await get_branch_turn_chain(db, sess.id, bid)
    checkpoint("history")
    next_idx = (chain[-1].turn_index + 1) if chain else 1
    parent_id = chain[-1].id if chain else None
    prev_stage = _stage_at(sess,branch.id,chain[-1]) if chain else {}
    prev_warnings = list(chain[-1].consistency_warnings_json) if chain else []

    user_turn = StoryTurn(
        session_id=sess.id,
        branch_id=bid,
        parent_turn_id=parent_id,
        turn_index=next_idx,
        role="user",
        revision=1,
        raw_content=body.content,
        narrative_text=body.content,
        inspector_json={"card_context": body.card_context, "isolated": body.isolated_generation,
                        "hidden": body.hidden_messages,
                        **({"world_overlay": body.world_overlay.checked()} if trial and body.world_overlay else {})},
        stage_state_json=prev_stage,
        token_count=estimate_tokens(body.content),
    )
    db.add(user_turn)
    await db.flush()

    asst_turn = StoryTurn(
        session_id=sess.id,
        branch_id=bid,
        parent_turn_id=user_turn.id,
        turn_index=next_idx + 1,
        role="assistant",
        revision=1,
        raw_content="",
        narrative_text="",
        stage_state_json=prev_stage,
    )
    db.add(asst_turn)
    await db.flush()

    branch.head_turn_id = asst_turn.id
    branch.turn_count = next_idx + 1
    sess.last_active_at = utcnow()

    memory = BranchMemoryBundle() if (lite or v3) else await retrieve_branch_memory(
        db,
        session_id=sess.id,
        branch_id=bid,
        excluded_turn_ids={t.id for t in chain if t.turn_index-1 in body.hidden_messages
                           or (t.inspector_json or {}).get("st", {}).get("is_hidden")},
        query_text=body.content,
        current_turn_index=next_idx + 1,
        active_character=card.title, model_perspective=trial,
    )
    disabled_wb = set(sess.disabled_worldbook_ids or [])
    wb_entries = [
        w
        for w in (await db.scalars(select(WorldbookEntry).where(WorldbookEntry.card_id == card.id))).all()
        if str(w.id) not in disabled_wb
    ]

    checkpoint("world")
    # Load active card/session MODs (preset, preflight_check, regex)
    active_mods = await _active_prompt_mods(db, card, sess.enabled_mod_ids, user.id)
    prompt_history = [] if body.isolated_generation else [t for t in chain if t.turn_index-1 not in body.hidden_messages and not (t.inspector_json or {}).get("st", {}).get("is_hidden")]
    if trial:
        active_mods = _order_mods(active_mods, sess.enabled_mod_ids)
        if not prompt_history:
            memory = BranchMemoryBundle()
    preset_instructions, custom_checks = _mod_instructions(active_mods)
    flow = new_flow(card, prompt_history)
    prompt_args = dict(
        card=card,
        prompt_mods=active_mods,
        worldbook_entries=wb_entries,
        context_window=ctx_window,
        model_key=sess.model_key,
        player_name=str((sess.opening_payload_json or {}).get("player_name") or user.nickname or "User"),
        memory=memory,
        turn_chain=prompt_history,
        state_chain=[] if body.isolated_generation else chain,
        inline_instructions=(flow.instructions() if flow else "") + (
            "" if body.isolated_generation else _stage_prompt(sess, card, prev_stage)),
        card_context=body.card_context,
        user_input=body.content,
        preset_instructions=preset_instructions,
        cache_strategy=sess.cache_strategy,
    )
    if trial:
        prompt_args.update(isolated=body.isolated_generation, provider_type=provider_cfg.provider_type, overlay=user_turn.inspector_json.get("world_overlay"))
        prompt_args["lite"] = lite
        if lite:
            provider_cfg.lite_timing = {}
        if not lite and sess.preflight_level == "strict":
            # Check essential input before incurring an auxiliary call.
            compose_v2(**prompt_args)
    preflight_cfg = None if lite else await _resolve_small_model_config(db, "preflight", provider_cfg)
    v3_branch_ids: list[uuid.UUID] = []
    v3_bundle = None
    if v3:
        v3_branch_ids = await get_branch_ancestry_ids(db, bid)
        v3_valid_revs = {t.id: t.revision for t in prompt_history}
        v3_bundle = await retrieve_story_v3_context_bundle(
            tdb,
            session_id=sess.id,
            branch_ids=v3_branch_ids,
            valid_turn_revs=v3_valid_revs,
            user_input=body.content,
            window_first_turn_index=prompt_history[0].turn_index if prompt_history else 0,
            present_cast=body.present_cast,
        )
    # Commit only when a complete reply and settlement are ready.
    await db.flush()

    checkpoint("prepared")

    async def event_generator() -> AsyncIterator[str]:
        t0 = time.perf_counter()
        nonlocal flow
        checkpoint("stream")

        # 1. 「剧情检查」 (Standard=zero extra LLM rule-first; Strict=M2+M4 via unified DeepSeek V4.1 Flash)
        if preflight_cfg and not v3 and (sess.preflight_level == "strict" or (sess.preflight_level == "standard" and prev_warnings and not trial)):
            yield _sse("preflight_status", {"phase": "running"})
        pf_res = lite_instructions(sess.preflight_level, custom_checks) if (lite or v3) else await run_preflight(
            preflight_level=sess.preflight_level,
            card_genre=card.card_genre,
            has_inline_cot=card.has_inline_cot,
            cot_strategy=sess.cot_strategy,
            memory=memory,
            user_input=body.content,
            provider_config=preflight_cfg,
            custom_checks=custom_checks or None,
            prev_warnings_exist=bool(prev_warnings) and not trial,
        )
        if pf_res.phase != "off":
            yield _sse(
                "preflight_status",
                {
                    "phase": pf_res.phase,
                    "mode": pf_res.mode,
                    "elapsed_ms": pf_res.elapsed_ms,
                    "triggered_checks": pf_res.triggered_check_ids,
                },
            )

        blind_drafts: dict[str, str] | None = None
        if v3 and v3_bundle and sess.preflight_level == "strict" and v3_bundle.multi_actor_secret_risk and preflight_cfg:
            belief_rows = (
                await tdb.scalars(
                    select(StoryV3ActorBelief).where(
                        StoryV3ActorBelief.session_id == sess.id,
                        StoryV3ActorBelief.branch_id.in_(v3_branch_ids),
                        StoryV3ActorBelief.is_active.is_(True),
                    )
                )
            ).all()
            belief_map = {a.actor_name: a for a in belief_rows}
            pf_adapter = provider_registry.get(preflight_cfg.provider_type)

            async def _blind_call(_actor: str, msgs: list[dict[str, str]]) -> str:
                txt_out, _ = await pf_adapter.complete_text(preflight_cfg, msgs, temperature=0.3, max_tokens=220)
                return txt_out

            try:
                blind_drafts = await run_blind_intent_drafts(
                    actors=v3_bundle.secret_relevant_actors,
                    actor_beliefs=belief_map,
                    public_context=prompt_history[-1].narrative_text[:400] if prompt_history else "",
                    user_input=body.content,
                    caller=_blind_call,
                )
            except Exception:
                blind_drafts = None

        try:
            if v3:
                composed = compose_story_v3(
                    card=card,
                    worldbook_entries=wb_entries,
                    turn_chain=prompt_history,
                    user_input=body.content,
                    v3_bundle=v3_bundle,
                    present_cast=body.present_cast,
                    blind_intent_drafts=blind_drafts,
                    managed_memory_delta=v3_managed,
                    cache_strategy=sess.cache_strategy,
                    preset_instructions=preset_instructions,
                    check_rules=pf_res.rules,
                    context_window=ctx_window,
                    player_name=prompt_args["player_name"],
                    model_key=sess.model_key,
                    inline_instructions=prompt_args["inline_instructions"],
                    prompt_mods=active_mods,
                    state_chain=prompt_args["state_chain"],
                    overlay=user_turn.inspector_json.get("world_overlay"),
                    provider_type=provider_cfg.provider_type,
                )
            else:
                composed = (compose_v2 if trial else compose_prompt)(
                    **prompt_args, preflight_memo=pf_res.memo, check_rules=pf_res.rules,
                    prev_warnings=None if trial else prev_warnings,
                )
        except AppError as err:
            if not (trial or v3):
                raise
            await db.rollback()
            yield _sse("error", {"code": err.code, "message": err.message})
            return
        yield _sse(
            "turn_started",
            {
                "user_turn_id": str(user_turn.id),
                "assistant_turn_id": str(asst_turn.id),
                "turn_index": asst_turn.turn_index,
                "revision": asst_turn.revision,
                "context_budget": {
                    "used": composed.total_tokens,
                    "limit": ctx_window,
                    "cache_prefix_tokens": composed.cache_prefix_tokens,
                    "sections": composed.section_tokens,
                },
            },
        )

        # 3. Stream from LLM adapter (verbatim passthrough to display track)
        adapter = provider_registry.get(provider_cfg.provider_type)
        raw_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage = LlmUsage(input_tokens=composed.total_tokens)

        checkpoint("composed")
        upstream_start=time.perf_counter()
        first_ms=None
        async for ev in _chat_events(adapter,provider_cfg,composed.messages,retry=not is_byok):
            if ev.kind == "retry":
                reasoning_parts.clear()
                raw_parts.clear()
                flow = new_flow(card, prompt_history)
                yield _sse("generation_retry", {"code": ev.error_code})
                continue
            if ev.kind == "error":
                await db.rollback()
                yield _sse(
                    "error",
                    {
                        "code": ev.error_code or "MODEL_UNAVAILABLE",
                        "message": ev.error_message or "模型调用失败",
                        "recoverable": True,
                    },
                )
                return
            if ev.kind == "reasoning_delta":
                reasoning_parts.append(ev.text)
                yield _sse("reasoning_delta", {"delta": ev.text})
            elif ev.kind == "text_delta":
                if first_ms is None and ev.text.strip():
                    first_ms=round((time.perf_counter()-upstream_start)*1000)
                for part in flow.feed(ev.text) if flow else ({"delta": ev.text},):
                    raw_parts.append(part["delta"])
                    yield _sse("text_delta", part)
            elif ev.kind == "usage" and ev.usage is not None:
                usage = ev.usage

        if flow:
            for part in flow.feed("", final=True):
                raw_parts.append(part["delta"])
                yield _sse("text_delta", part)
            yield _sse("inline_end", flow.record(0)[INLINE_KEY])
        full_raw = "".join(raw_parts)
        if not full_raw.strip():
            await db.rollback()
            yield _sse("error",{"message":"模型未返回正文，原对话已保留"})
            return
        checkpoint("model_done")
        full_reasoning = "".join(reasoning_parts) or None
        v3_sync_info: dict[str, Any] | None = None
        if v3:
            v3_revs_with_new = {t.id: t.revision for t in chain}
            v3_revs_with_new[user_turn.id] = user_turn.revision
            v3_revs_with_new[asst_turn.id] = asst_turn.revision
            full_raw, v3_sync_info = await finalize_story_v3_turn_display(
                tdb,
                session_id=sess.id,
                branch_id=bid,
                branch_ids=v3_branch_ids,
                valid_turn_revs=v3_revs_with_new,
                turn_id=asst_turn.id,
                turn_revision=asst_turn.revision,
                turn_index=asst_turn.turn_index,
                full_raw=full_raw,
                managed_memory_delta=v3_managed,
            )
        parsed = (parse_lite if (lite or v3) else parse_output if trial else parse_turn_output)(full_raw)

        # 4. Sync L1 tri-state merge (unchanged/changed/unknown) + rule-based consistency check
        warnings,l1_diffs = (patch_warning(parsed.raw_content), []) if (lite or v3) else _save_states(db,asst_turn,card,parsed,memory)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        asst_turn.raw_content = parsed.raw_content
        asst_turn.narrative_text = parsed.narrative_text
        asst_turn.state_block_raw = parsed.state_block_raw
        asst_turn.reasoning_content = full_reasoning
        asst_turn.preflight_memo_json = pf_res.memo
        asst_turn.consistency_warnings_json = warnings
        asst_turn.token_count = estimate_tokens(parsed.narrative_text)
        asst_turn.inspector_json = {
            **(flow.record(asst_turn.revision) if flow else {}),
            "worldbook_trace": composed.worldbook_trace,
            "wi_timers": composed.wi_timers,
            "memory_policy": composed.memory_policy_applied,
            "triggered_worldbooks": composed.triggered_worldbook_titles,
            **_trace_memory(asst_turn,composed,memory),
            "pipeline":dict(version=3 if lite else 2,
                **({"stages_ms": dict(stages), "upstream_ms": provider_cfg.lite_timing,
                    "reported_total": usage.reported_total, "reported_completion": usage.reported_completion,
                    "reasoning_tokens": usage.reasoning_tokens} if lite else {}),
                model=sess.model_key,upstream=provider_cfg.upstream_model,
                first_ms=first_ms,model_ms=round((time.perf_counter()-upstream_start)*1000),
                setup_ms=round((upstream_start-t0)*1000),input_tokens=usage.input_tokens,
                cached_tokens=usage.cached_input_tokens,output_tokens=usage.output_tokens,
                mods=[str(m.id) for m in active_mods if hasattr(m,"id")],
                roles=[(m["role"],len(m["content"])) for m in composed.messages],
                reply_chars=len(full_raw),reply_digest=hashlib.sha256(full_raw.strip().encode()).hexdigest()[:16]),
            "present_characters":list(parsed.character_slots),
            "preflight_phase": pf_res.phase,
            "preflight_mode": pf_res.mode,
            "triggered_checks": pf_res.triggered_check_ids,
            "consistency_warnings": warnings,
            "l1_diffs": l1_diffs,
            "section_tokens": composed.section_tokens,
            "latency_ms": latency_ms,
        }

        # Keep source turns intact. ST display rules use JavaScript syntax and
        # run at read time, including on openings, rewrites and branch history.

        _, cost_q, balance_after = await settle_turn_usage(
            db,
            user_id=user.id,
            session_id=sess.id,
            turn_id=asst_turn.id,
            turn_revision=asst_turn.revision,
            model_key=sess.model_key,
            provider_type=provider_cfg.provider_type,
            input_tokens=usage.input_tokens or composed.total_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            output_tokens=usage.output_tokens or estimate_tokens(full_raw),
            reasoning_tokens=usage.reasoning_tokens,
            preflight_input_tokens=pf_res.usage.input_tokens,
            preflight_output_tokens=pf_res.usage.output_tokens,
            latency_ms=latency_ms,
            is_byok=is_byok,
        )
        sess.total_stardust_spent = Decimal(sess.total_stardust_spent) + cost_q
        await db.commit()
        if v3:
            await tdb.commit()

        checkpoint("committed")
        if v3:
            enqueued_mem = await enqueue_story_v3_wal(
                session_id=sess.id,
                branch_id=bid,
                turn_id=asst_turn.id,
                expected_revision=asst_turn.revision,
            )
        else:
            enqueued_mem = False if lite else await _enqueue_memory(db,asst_turn)
        yield _sse(
            "usage_settled",
            {
                "model_key": sess.model_key,
                "input_tokens": usage.input_tokens or composed.total_tokens,
                "cached_input_tokens": usage.cached_input_tokens,
                "output_tokens": usage.output_tokens or estimate_tokens(full_raw),
                "preflight_tokens": pf_res.usage.input_tokens + pf_res.usage.output_tokens,
                "stardust_cost": float(cost_q),
                "balance_after": float(balance_after),
                "is_byok": is_byok,
            },
        )
        yield _sse(
            "turn_done",
            {
                "turn_id": str(asst_turn.id),
                "revision": asst_turn.revision,
                "raw_content": asst_turn.raw_content,
                "narrative_text": asst_turn.narrative_text,
                **({"stages_ms": stages} if lite else {}),
                **({"story_v3": {**(v3_sync_info or {}), "managed_memory_delta": v3_managed}} if v3 else {}),
                "consistency_warnings": warnings,
                "memory_job_enqueued": enqueued_mem,
            },
        )

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/sessions/{session_id}/turns/{turn_id}/rewrite/stream")
async def rewrite_turn_stream(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    body: RewriteReq | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> StreamingResponse:
    """In-place turn rewrite (NO Swipe): increments revision and invalidates derived L1-L3 memory."""
    sess = await _get_owned_session(db, session_id, user)
    trial = generation_version(sess, body)
    lite = is_lite(sess)
    v3 = is_story_v3(sess)
    v3_managed = story_v3_managed_delta(sess)
    if lite or v3 or sess.view_mode == "theater":
        # Serialize the check and commit even across workers. A lost response
        # must not let the same web request append to a newer branch head.
        await db.refresh(sess, with_for_update=True)
    await check_rate_limit(f"chat:{user.id}", max_hits=30, window_sec=60)
    card = await db.get(Card, sess.card_id)
    if card is None:
        raise not_found("角色卡不存在")
    provider_cfg, ctx_window, is_byok = await _resolve_provider_config(db, sess.model_key, user=user)
    if not is_byok:
        wallet = await ensure_wallet(db, user.id)
        if wallet.available_stardust <= 0:
            raise insufficient_stardust(float(wallet.available_stardust), 0.1)
    turn = await db.get(StoryTurn, turn_id)
    if turn is None or turn.session_id != sess.id or turn.role != "assistant":
        raise not_found("可重写的 AI 回合不存在")

    turn = await st_operations.writable_turn(db, sess, turn_id)
    if lite and body.expected_revision is not None and turn.revision != body.expected_revision:
        raise AppError("STALE_TURN", "回复已更新，请刷新后再重写", 409)
    # Invalidate old derived memory, restore superseded facts, invalidate stale L4 summaries, & bump revision
    await invalidate_turn_memory(
        db,
        turn.id,
        invalidate_summaries_from_turn_index=turn.turn_index,
        session_id=sess.id,
        branch_id=turn.branch_id,
    )
    if v3:
        await invalidate_story_v3_from_turns(
            tdb,
            session_id=sess.id,
            branch_id=turn.branch_id,
            turn_ids=[turn.id],
            from_turn_index=turn.turn_index,
        )
    turn.revision += 1

    chain = await get_branch_turn_chain(db, sess.id, turn.branch_id)
    prior_chain = [t for t in chain if t.turn_index < turn.turn_index]
    has_input = bool(prior_chain and prior_chain[-1].role == "user")
    options = (prior_chain[-1].inspector_json or {}) if has_input else {}
    hidden_input = trial and has_input and (
        options.get("st", {}).get("is_hidden") or prior_chain[-1].turn_index - 1 in options.get("hidden", [])
    )
    if hidden_input:
        options = {k: options[k] for k in ("hidden", "isolated") if k in options}
    user_input = prior_chain[-1].narrative_text if has_input and not hidden_input else "继续剧情"
    if body and body.instruction:
        safe_inst = await check_text_safety(db, body.instruction, field_name="重写要求")
        user_input = f"{user_input}\n（重写要求：{safe_inst}）"

    memory = BranchMemoryBundle() if (lite or v3) else await retrieve_branch_memory(
        db,
        session_id=sess.id,
        branch_id=turn.branch_id,
        query_text=user_input,
        before_index=turn.turn_index,
        excluded_turn_ids={t.id for t in prior_chain if (t.inspector_json or {}).get("st", {}).get("is_hidden")
                           or t.turn_index-1 in ((prior_chain[-1].inspector_json or {}).get("hidden") or [])},
        current_turn_index=turn.turn_index,
        active_character=card.title, model_perspective=trial,
    )
    disabled_wb = set(sess.disabled_worldbook_ids or [])
    wb_entries = [
        w
        for w in (await db.scalars(select(WorldbookEntry).where(WorldbookEntry.card_id == card.id))).all()
        if str(w.id) not in disabled_wb
    ]
    active_mods = await _active_prompt_mods(db, card, sess.enabled_mod_ids, user.id)
    history = prior_chain[:-1] if has_input else prior_chain
    prompt_history = [] if options.get("isolated") else [
            t for t in history if t.turn_index-1 not in options.get("hidden", []) and not (t.inspector_json or {}).get("st", {}).get("is_hidden")
        ]
    if trial:
        active_mods = _order_mods(active_mods, sess.enabled_mod_ids)
        if not prompt_history:
            memory = BranchMemoryBundle()
    preset_instructions, custom_checks = _mod_instructions(active_mods)
    flow = new_flow(card, prompt_history)
    prompt_args = dict(
        card=card,
        prompt_mods=active_mods,
        worldbook_entries=wb_entries,
        context_window=ctx_window,
        model_key=sess.model_key,
        player_name=str((sess.opening_payload_json or {}).get("player_name") or user.nickname or "User"),
        memory=memory,
        turn_chain=prompt_history,
        state_chain=[] if options.get("isolated") else history,
        inline_instructions=(flow.instructions() if flow else "") + (
            "" if options.get("isolated") else _stage_prompt(sess, card, turn.stage_state_json or {})),
        card_context=options.get("card_context", ""),
        user_input=user_input,
        preset_instructions=preset_instructions,
        cache_strategy=sess.cache_strategy,
    )
    if trial:
        prompt_args.update(isolated=bool(options.get("isolated")), provider_type=provider_cfg.provider_type, overlay=options.get("world_overlay"))
        prompt_args["lite"] = lite
        if lite:
            provider_cfg.lite_timing = {}
        if not lite and sess.preflight_level == "strict":
            # Check essential input before incurring an auxiliary call.
            compose_v2(**prompt_args)
    preflight_cfg = None if lite else await _resolve_small_model_config(db, "preflight", provider_cfg)
    v3_branch_ids: list[uuid.UUID] = []
    v3_bundle = None
    if v3:
        v3_branch_ids = await get_branch_ancestry_ids(db, turn.branch_id)
        v3_valid_revs = {t.id: t.revision for t in prompt_history}
        v3_bundle = await retrieve_story_v3_context_bundle(
            tdb,
            session_id=sess.id,
            branch_ids=v3_branch_ids,
            valid_turn_revs=v3_valid_revs,
            user_input=user_input,
            window_first_turn_index=prompt_history[0].turn_index if prompt_history else 0,
        )
    # Commit only when a complete reply and settlement are ready.
    await db.flush()

    async def event_generator() -> AsyncIterator[str]:
        nonlocal flow
        async with acquire_user_chat_lock(str(user.id)):
            prev_warnings = list(prior_chain[-2].consistency_warnings_json or []) if len(prior_chain) > 1 else []
            if preflight_cfg and not v3 and (sess.preflight_level == "strict" or (sess.preflight_level == "standard" and prev_warnings and not trial)):
                yield _sse("preflight_status", {"phase": "running"})
            pf_res = lite_instructions(sess.preflight_level, custom_checks) if (lite or v3) else await run_preflight(
                preflight_level=sess.preflight_level,
                card_genre=card.card_genre,
                has_inline_cot=card.has_inline_cot,
                cot_strategy=sess.cot_strategy,
                memory=memory,
                user_input=user_input,
                provider_config=preflight_cfg,
                custom_checks=custom_checks or None,
                prev_warnings_exist=bool(prev_warnings) and not trial,
            )
            if pf_res.phase != "off":
                yield _sse(
                    "preflight_status",
                    {
                        "phase": pf_res.phase,
                        "mode": pf_res.mode,
                        "elapsed_ms": pf_res.elapsed_ms,
                        "triggered_checks": pf_res.triggered_check_ids,
                    },
                )

            try:
                if v3:
                    composed = compose_story_v3(
                        card=card,
                        worldbook_entries=wb_entries,
                        turn_chain=prompt_history,
                        user_input=user_input,
                        v3_bundle=v3_bundle,
                        managed_memory_delta=v3_managed,
                        cache_strategy=sess.cache_strategy,
                        preset_instructions=preset_instructions,
                        check_rules=pf_res.rules,
                        context_window=ctx_window,
                        player_name=prompt_args["player_name"],
                        model_key=sess.model_key,
                        inline_instructions=prompt_args["inline_instructions"],
                        prompt_mods=active_mods,
                        state_chain=prompt_args["state_chain"],
                        overlay=options.get("world_overlay"),
                        provider_type=provider_cfg.provider_type,
                    )
                else:
                    composed = (compose_v2 if trial else compose_prompt)(
                        **prompt_args, preflight_memo=pf_res.memo, check_rules=pf_res.rules,
                        prev_warnings=None if trial else prev_warnings,
                    )
            except AppError as err:
                if not (trial or v3):
                    raise
                await db.rollback()
                yield _sse("error", {"code": err.code, "message": err.message})
                return
            adapter = provider_registry.get(provider_cfg.provider_type)
            raw_parts: list[str] = []
            usage = LlmUsage(input_tokens=composed.total_tokens)
            async for ev in _chat_events(adapter,provider_cfg,composed.messages,retry=not is_byok):
                if ev.kind == "retry":
                    raw_parts.clear()
                    flow = new_flow(card, prompt_history)
                    yield _sse("generation_retry", {"code": ev.error_code})
                    continue
                if ev.kind == "text_delta":
                    for part in flow.feed(ev.text) if flow else ({"delta": ev.text},):
                        raw_parts.append(part["delta"])
                        yield _sse("text_delta", part)
                elif ev.kind == "error":
                    await db.rollback()
                    yield _sse("error",{"message":ev.error_message or "重写失败"})
                    return
                elif ev.kind == "usage" and ev.usage is not None:
                    usage = ev.usage

            if flow:
                for part in flow.feed("", final=True):
                    raw_parts.append(part["delta"])
                    yield _sse("text_delta", part)
                yield _sse("inline_end", flow.record(0)[INLINE_KEY])
            if not "".join(raw_parts).strip():
                await db.rollback()
                yield _sse("error",{"message":"重写未完成，已保留原文"})
                return
            rw_raw = "".join(raw_parts)
            v3_sync_info: dict[str, Any] | None = None
            if v3:
                v3_revs_rw = {t.id: t.revision for t in prior_chain}
                v3_revs_rw[turn.id] = turn.revision
                rw_raw, v3_sync_info = await finalize_story_v3_turn_display(
                    tdb,
                    session_id=sess.id,
                    branch_id=turn.branch_id,
                    branch_ids=v3_branch_ids,
                    valid_turn_revs=v3_revs_rw,
                    turn_id=turn.id,
                    turn_revision=turn.revision,
                    turn_index=turn.turn_index,
                    full_raw=rw_raw,
                    managed_memory_delta=v3_managed,
                )
            parsed = (parse_lite if (lite or v3) else parse_output if trial else parse_turn_output)(rw_raw)
            turn.inspector_json = {**{k:v for k,v in (turn.inspector_json or {}).items() if k not in ("st", INLINE_KEY) and not (is_lite(sess) and k == "pipeline")},
                                   **(flow.record(turn.revision) if flow else {}),
                                   "worldbook_trace": composed.worldbook_trace, "wi_timers": composed.wi_timers,
                                   "triggered_worldbooks": composed.triggered_worldbook_titles}
            turn.consistency_warnings_json,diffs = (patch_warning(parsed.raw_content), []) if (lite or v3) else _save_states(db,turn,card,parsed,memory)
            turn.preflight_memo_json = pf_res.memo
            turn.reasoning_content = None
            turn.inspector_json = {**turn.inspector_json, "preflight_phase": pf_res.phase,
                "preflight_mode": pf_res.mode, "triggered_checks": pf_res.triggered_check_ids,
                "present_characters":list(parsed.character_slots),
                "section_tokens":composed.section_tokens,"l1_diffs":diffs,
                "consistency_warnings":turn.consistency_warnings_json,
                **_trace_memory(turn,composed,memory)}
            turn.raw_content = parsed.raw_content
            turn.narrative_text = parsed.narrative_text
            turn.state_block_raw = parsed.state_block_raw
            turn.token_count = estimate_tokens(parsed.narrative_text)

            _, cost_q, balance_after = await settle_turn_usage(
                db,
                user_id=user.id,
                session_id=sess.id,
                turn_id=turn.id,
                turn_revision=turn.revision,
                model_key=sess.model_key,
                provider_type=provider_cfg.provider_type,
                input_tokens=usage.input_tokens or composed.total_tokens,
                cached_input_tokens=usage.cached_input_tokens,
                output_tokens=usage.output_tokens or estimate_tokens(parsed.raw_content),
                reasoning_tokens=usage.reasoning_tokens,
                preflight_input_tokens=pf_res.usage.input_tokens,
                preflight_output_tokens=pf_res.usage.output_tokens,
                is_byok=is_byok,
            )
            await db.commit()
            if v3:
                await tdb.commit()
                enqueued_mem = await enqueue_story_v3_wal(
                    session_id=sess.id,
                    branch_id=turn.branch_id,
                    turn_id=turn.id,
                    expected_revision=turn.revision,
                )
            else:
                enqueued_mem = False if lite else await _enqueue_memory(db,turn)
            yield _sse(
                "usage_settled",
                {"stardust_cost": float(cost_q), "balance_after": float(balance_after)},
            )
            yield _sse(
                "turn_done",
                {
                    "turn_id": str(turn.id),
                    "memory_job_enqueued":enqueued_mem,
                    "revision": turn.revision,
                    "raw_content": turn.raw_content,
                    "narrative_text": turn.narrative_text,
                    **({"story_v3": {**(v3_sync_info or {}), "managed_memory_delta": v3_managed}} if v3 else {}),
                },
            )

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.patch("/sessions/{session_id}/turns/{turn_id}", dependencies=_trial_write)
async def patch_turn(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    body: TurnPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    turn = await db.get(StoryTurn, turn_id)
    if turn is None or turn.session_id != sess.id:
        raise not_found("回合不存在")
    if body.raw_content is not None:
        turn = await st_operations.writable_turn(db, sess, turn_id)
        await invalidate_turn_memory(db, turn.id, session_id=sess.id, branch_id=turn.branch_id,
                                     invalidate_summaries_from_turn_index=turn.turn_index)
        if is_story_v3(sess):
            await invalidate_story_v3_from_turns(
                tdb,
                session_id=sess.id,
                branch_id=turn.branch_id,
                turn_ids=[turn.id],
                from_turn_index=turn.turn_index,
            )
        content = body.raw_content
        extras = {}
        if turn.role == "assistant" and snapshot(turn):
            card = await db.get(Card, sess.card_id)
            history = await get_branch_turn_chain(db, sess.id, turn.branch_id)
            flow = new_flow(card, [t for t in history if t.turn_index < turn.turn_index])
            if flow:
                content = "".join(p["delta"] for p in flow.feed(content, final=True))
                if flow.rejected:
                    raise AppError("INLINE_INVALID", "请检查消息对象、素材名称或状态算式，原文已保留", 422)
                extras = flow.record(turn.revision + 1)
        parsed = (parse_lite if (is_lite(sess) or is_story_v3(sess)) else parse_output if is_trial(sess) else parse_turn_output)(content)
        turn.inspector_json = {**{k:v for k,v in (turn.inspector_json or {}).items() if k not in ("st", INLINE_KEY) and not (is_lite(sess) and k == "pipeline")}, **extras}
        turn.raw_content = parsed.raw_content
        turn.narrative_text = parsed.narrative_text
        turn.state_block_raw = parsed.state_block_raw
        turn.revision += 1
        if is_story_v3(sess) and turn.role == "assistant":
            v3_b_ids = await get_branch_ancestry_ids(db, turn.branch_id)
            hist_now = await get_branch_turn_chain(db, sess.id, turn.branch_id)
            v3_revs = {t.id: t.revision for t in hist_now}
            v3_revs[turn.id] = turn.revision
            await sync_turn_memory_tables(
                tdb,
                session_id=sess.id,
                branch_id=turn.branch_id,
                branch_ids=v3_b_ids,
                valid_turn_revs=v3_revs,
                turn_id=turn.id,
                turn_revision=turn.revision,
                turn_index=turn.turn_index,
                raw_content=turn.raw_content,
            )
    if body.is_bookmarked is not None:
        turn.is_bookmarked = body.is_bookmarked
    await db.commit()
    if is_story_v3(sess):
        await tdb.commit()
    return {"id": str(turn.id), "revision": turn.revision, "is_bookmarked": turn.is_bookmarked}


@router.delete("/sessions/{session_id}/turns/{turn_id}", dependencies=_trial_write)
async def delete_turn(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    cascade: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Safely delete/rollback turn(s) without corrupting memory recall or parallel branches.

    - Soft-deletes turns exclusively owned by this branch & bumps revision (invalidating in-flight ARQ jobs).
    - Rolls back branch head_turn_id & turn_count cleanly.
    - Invalidates L1/L2/L3/L4 derived from deleted turns AND restores superseded L2 facts back to active.
    - Protects shared ancestor turns referenced by other parallel branches (moves pointer without soft-deleting shared ancestor).
    """
    sess = await _get_owned_session(db, session_id, user)
    bid = branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    branch = await db.get(StoryBranch, bid)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")

    chain = await get_branch_turn_chain(db, sess.id, bid)
    idx_map = {t.id: i for i, t in enumerate(chain)}
    if turn_id not in idx_map:
        raise not_found("当前分支路径中不存在该回合")

    pos = idx_map[turn_id]
    target_turn = chain[pos]

    # Check which turns are protected because another branch forks from them or owns them
    other_branches = (
        await db.scalars(
            select(StoryBranch).where(StoryBranch.session_id == sess.id, StoryBranch.id != bid)
        )
    ).all()
    protected_turn_ids = await st_operations.shared_ids(db, sess.id, other_branches, bid)

    if cascade:
        affected = chain[pos:]
        new_head = chain[pos - 1] if pos > 0 else None
        branch.head_turn_id = new_head.id if new_head else None
        branch.turn_count = len(chain[:pos])
    else:
        # Deleting a user turn must also remove its paired assistant reply so the conversation never desyncs
        if target_turn.role == "user" and pos + 1 < len(chain) and chain[pos + 1].role == "assistant":
            affected = [target_turn, chain[pos + 1]]
            next_pos = pos + 2
        else:
            affected = [target_turn]
            next_pos = pos + 1
        prev_turn = chain[pos - 1] if pos > 0 else None
        if next_pos < len(chain):
            tail = await st_operations.writable_path(db, sess, other_branches, branch, chain, next_pos)
            tail[0].parent_turn_id = prev_turn.id if prev_turn else None
            branch.turn_count = max(0, len(chain) - len(affected))
        else:
            branch.head_turn_id = prev_turn.id if prev_turn else None
            branch.turn_count = len(chain[:pos])

    soft_deleted_ids: list[uuid.UUID] = []
    for t in affected:
        if t.branch_id == bid and t.id not in protected_turn_ids:
            t.is_deleted = True
            t.revision += 1
            soft_deleted_ids.append(t.id)

    affected_ids = [t.id for t in affected]
    mem_cleanup: dict[str, int] = {}
    if affected_ids:
        mem_cleanup = await invalidate_turn_memory(
            db,
            affected_ids[0],
            extra_turn_ids=affected_ids[1:],
            invalidate_summaries_from_turn_index=target_turn.turn_index,
            session_id=sess.id,
            branch_id=bid,
        )
        if is_story_v3(sess):
            v3_cleanup = await invalidate_story_v3_from_turns(
                tdb,
                session_id=sess.id,
                branch_id=bid,
                turn_ids=affected_ids,
                from_turn_index=target_turn.turn_index,
                is_delete=True,
            )
            mem_cleanup["story_v3"] = v3_cleanup

    await db.commit()
    if is_story_v3(sess):
        await tdb.commit()
    return {
        "deleted_turn_ids": [str(tid) for tid in soft_deleted_ids],
        "affected_turn_ids": [str(tid) for tid in affected_ids],
        "affected_count": len(affected_ids),
        "new_head_turn_id": str(branch.head_turn_id) if branch.head_turn_id else None,
        "new_turn_count": branch.turn_count,
        "memory_cleanup": mem_cleanup,
    }


# ============================================================
# Star Map Branches (M2.1)
# ============================================================


@router.get("/sessions/{session_id}/starmap")
async def get_starmap(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    branches = (
        await db.scalars(
            select(StoryBranch).where(StoryBranch.session_id == sess.id).order_by(StoryBranch.created_at)
        )
    ).all()
    turns = (
        await db.scalars(
            select(StoryTurn).where(StoryTurn.session_id == sess.id).order_by(StoryTurn.turn_index)
        )
    ).all()
    return {
        "session_id": str(sess.id),
        "active_branch_id": str(sess.active_branch_id) if sess.active_branch_id else None,
        "branches": [
            {
                "id": str(b.id),
                "name": b.name,
                "parent_branch_id": str(b.parent_branch_id) if b.parent_branch_id else None,
                "fork_from_turn_id": str(b.fork_from_turn_id) if b.fork_from_turn_id else None,
                "head_turn_id": str(b.head_turn_id) if b.head_turn_id else None,
                "turn_count": b.turn_count,
            }
            for b in branches
        ],
        "nodes": [
            {
                "id": str(t.id),
                "branch_id": str(t.branch_id),
                "parent_turn_id": str(t.parent_turn_id) if t.parent_turn_id else None,
                "turn_index": t.turn_index,
                "role": t.role,
                "preview": (t.narrative_text or t.raw_content)[:60],
                "is_bookmarked": t.is_bookmarked,
            }
            for t in turns
        ],
    }


@router.post("/sessions/{session_id}/branches", status_code=201, dependencies=_trial_write)
async def create_branch(
    session_id: uuid.UUID,
    body: BranchCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    await db.refresh(sess, with_for_update=True)
    fork_turn = await db.get(StoryTurn, body.fork_from_turn_id)
    if fork_turn is None or fork_turn.is_deleted or fork_turn.session_id != sess.id:
        raise not_found("分叉源回合不存在")

    branch = StoryBranch(
        session_id=sess.id,
        name=body.name,
        parent_branch_id=fork_turn.branch_id,
        fork_from_turn_id=fork_turn.id,
        head_turn_id=fork_turn.id,
        turn_count=fork_turn.turn_index,
    )
    db.add(branch)
    await db.flush()
    props=(await db.scalars(select(MemoryFact).where(MemoryFact.session_id==sess.id,
        MemoryFact.branch_id==fork_turn.branch_id,MemoryFact.source=="theater_prop",
        MemoryFact.status=="active"))).all()
    for prop in props:
        visible=any(k in (fork_turn.stage_state_json or {}).get("revealed_props",[]) for k in prop.entities or [])
        db.add(MemoryFact(session_id=sess.id,branch_id=branch.id,source_turn_id=prop.source_turn_id,
            source_turn_revision=prop.source_turn_revision,fact_type=prop.fact_type,text=prop.text,
            entities=prop.entities,knowers=prop.knowers if visible else ["player"],importance=prop.importance,
            status="active",source="theater_prop"))
    sess.active_branch_id = branch.id
    await db.commit()
    return {
        "id": str(branch.id),
        "name": branch.name,
        "parent_branch_id": str(branch.parent_branch_id),
        "fork_from_turn_id": str(branch.fork_from_turn_id),
        "turn_count": branch.turn_count,
    }


@router.post("/sessions/{session_id}/branches/{branch_id}/activate", dependencies=_trial_write)
async def activate_branch(
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    await db.refresh(sess, with_for_update=True)
    branch = await db.get(StoryBranch, branch_id)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")
    sess.active_branch_id = branch.id
    await db.commit()
    return {"active_branch_id": str(branch.id)}


# ============================================================
# Right Inspector Memory & Creator Preflight Inspector
# ============================================================


@router.get("/sessions/{session_id}/memory")
async def get_session_memory(
    session_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = branch_id or sess.active_branch_id
    if bid is None:
        return {
            "l1_states": [],
            "l2_facts": [],
            "l3_threads": [],
            "l3_resolved_threads": [],
            "l4_summaries": [],
            "relations": [],
        }
    target_branch = await db.get(StoryBranch, bid)
    if target_branch is None or target_branch.session_id != sess.id:
        raise not_found("分支不存在")
    bundle = await retrieve_branch_memory(
        db, session_id=sess.id, branch_id=bid, query_text="", current_turn_index=target_branch.turn_count, max_facts=50
    )
    # Player-facing 「故事线索」: strictly filter player_visible=True to NEVER spoil author secrets!
    visible_threads = [t for t in bundle.l3_threads if t.player_visible]
    story_clues = {
        "unfinished_promises": [t for t in visible_threads if t.kind == "promise"],
        "discovered_mysteries": [t for t in visible_threads if t.kind in {"mystery", "secret", "open_question"}],
        "ongoing_events": [t for t in visible_threads if t.kind in {"key_item", "countdown"}],
    }

    # Resolved L3 threads on this branch ancestry for Story Archive retrospective
    branch_ids = await get_branch_ancestry_ids(db, bid)
    turn_chain = await get_branch_turn_chain(db, sess.id, bid)
    valid_turn_revs = {t.id: t.revision for t in turn_chain}
    raw_resolved = (
        await db.scalars(
            select(MemoryThread)
            .where(
                MemoryThread.session_id == sess.id,
                MemoryThread.branch_id.in_(branch_ids),
                MemoryThread.status == "resolved",
                MemoryThread.player_visible.is_(True),
            )
            .order_by(desc(MemoryThread.last_touched_turn_index), desc(MemoryThread.importance))
        )
    ).all()
    resolved_threads = [
        t
        for t in raw_resolved
        if (t.source_turn_id is None and t.branch_id == bid)
        or (t.source_turn_id in valid_turn_revs and valid_turn_revs[t.source_turn_id] == t.source_turn_revision)
    ]

    latest=next((t for t in reversed(turn_chain) if t.role=="assistant"),None)
    extraction=((latest.inspector_json or {}).get("extraction") or {}) if latest else {}
    return {
        "extraction":extraction if latest and extraction.get("revision")==latest.revision else {},
        "l1_states": [
            {
                "id": str(s.id),
                "character_name": s.character_name,
                "slots_json": s.slots_json,
                "source": s.source,
            }
            for s in bundle.l1_states
        ],
        "l2_facts": [
            {
                "id": str(f.id),
                "fact_type": f.fact_type,
                "text": f.text,
                "entities": f.entities,
                "knowers": f.knowers,
                "importance": f.importance,
                "status": f.status,
                "source": f.source,
            }
            for f in bundle.l2_recalled_facts
        ],
        "l3_threads": [
            {
                "id": str(t.id),
                "kind": t.kind,
                "one_liner": t.one_liner,
                "status": t.status,
                "importance": t.importance,
                "first_turn_index": t.planted_turn_index,
                "source": t.source,
            }
            for t in visible_threads
        ],
        "l3_resolved_threads": [
            {
                "id": str(t.id),
                "kind": t.kind,
                "one_liner": t.one_liner,
                "status": t.status,
                "importance": t.importance,
                "first_turn_index": t.planted_turn_index,
                "resolved_turn_index": t.last_touched_turn_index,
                "source": t.source,
            }
            for t in resolved_threads
        ],
        "story_clues_summary": {
            "unfinished_promises_count": len(story_clues["unfinished_promises"]),
            "discovered_mysteries_count": len(story_clues["discovered_mysteries"]),
            "ongoing_events_count": len(story_clues["ongoing_events"]),
        },
        "l4_summaries": [
            {
                "id": str(s.id),
                "level": s.level,
                "range": [s.start_turn_index, s.end_turn_index],
                "summary_text": s.summary_text,
            }
            for s in bundle.l4_summaries
        ],
        "relations": [
            {
                "id": str(r.id),
                "entity_a": r.entity_a,
                "entity_b": r.entity_b,
                "stage": r.stage,
                "addressing": r.addressing,
                "attitude_one_liner": r.attitude_one_liner,
            }
            for r in bundle.relations
        ],
    }


@router.patch("/sessions/{session_id}/memory/state/{snapshot_id}", dependencies=_trial_write)
async def patch_memory_state(
    session_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    body: MemoryStatePatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    snap = await db.get(MemoryStateSnapshot, snapshot_id)
    if snap is None or snap.session_id != sess.id:
        raise not_found("状态快照不存在")
    snap.slots_json = body.slots_json
    snap.source = "user_edit"  # Highest priority: async extractor must not overwrite
    await db.commit()
    return {"id": str(snap.id), "source": snap.source, "slots_json": snap.slots_json}


@router.post("/sessions/{session_id}/memory/facts", status_code=201, dependencies=_trial_write)
async def add_memory_fact(
    session_id: uuid.UUID,
    body: MemoryFactCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    fact = MemoryFact(
        session_id=sess.id,
        branch_id=bid,
        fact_type=body.fact_type,
        text=body.text,
        entities=body.entities,
        knowers=body.knowers,
        importance=body.importance,
        status="active",
        source="user_edit",
    )
    db.add(fact)
    await db.commit()
    return {"id": str(fact.id), "text": fact.text, "knowers": fact.knowers}


@router.post("/sessions/{session_id}/memory/threads", status_code=201, dependencies=_trial_write)
async def pin_memory_thread(
    session_id: uuid.UUID,
    body: MemoryThreadCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    th = MemoryThread(
        session_id=sess.id,
        branch_id=bid,
        kind=body.kind,
        one_liner=body.one_liner,
        importance=body.importance,
        status="open",
        source="user_pinned",
    )
    db.add(th)
    await db.commit()
    return {"id": str(th.id), "status": th.status}


@router.patch("/sessions/{session_id}/memory/threads/{thread_id}", dependencies=_trial_write)
async def patch_memory_thread(
    session_id: uuid.UUID,
    thread_id: uuid.UUID,
    body: MemoryThreadPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    th = await db.get(MemoryThread, thread_id)
    if th is None or th.session_id != sess.id:
        raise not_found("伏笔条目不存在")
    th.status = body.status
    await db.commit()
    return {"id": str(th.id), "status": th.status}


@router.get("/sessions/{session_id}/turns/{turn_id}/memory-lens")
async def get_player_memory_lens(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Player-facing 「记忆透视」: verifiable past experiences & jump-to-source links.

    NEVER exposes private model reasoning or internal writing memos.
    """
    sess = await _get_owned_session(db, session_id, user)
    turn = await db.get(StoryTurn, turn_id)
    if turn is None or turn.session_id != sess.id or turn.is_deleted:
        raise not_found("回合不存在")

    items: list[dict[str, Any]] = []
    for fid_str in turn.recalled_fact_ids or []:
        try:
            fid = uuid.UUID(fid_str)
        except ValueError:
            continue
        fact = await db.get(MemoryFact, fid)
        if fact is None or fact.status != "active":
            continue
        src_turn_idx: int | None = None
        if fact.source_turn_id:
            src_turn = await db.get(StoryTurn, fact.source_turn_id)
            if src_turn and not src_turn.is_deleted:
                src_turn_idx = src_turn.turn_index
        quote = (fact.quote_ref_json or {}).get("quote") if isinstance(fact.quote_ref_json, dict) else None
        items.append(
            {
                "fact_id": str(fact.id),
                "text": fact.text,
                "location": fact.location,
                "source_turn_id": str(fact.source_turn_id) if fact.source_turn_id else None,
                "source_turn_index": src_turn_idx,
                "quote": quote,
                "can_correct": True,
            }
        )
    return {
        "turn_id": str(turn.id),
        "related_count": len(items),
        "items": items,
    }


@router.get("/sessions/{session_id}/turns/{turn_id}/inspector")
async def get_turn_inspector(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Creator/Admin-only 「剧情透视镜」: full diagnostic trace (worldbooks, memory, checks, L1 diffs, tokens)."""
    sess = await _get_owned_session(db, session_id, user)
    card = await db.get(Card, sess.card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id and user.role not in {"operator", "super_admin"}:
        raise forbidden("剧情透视镜仅对本卡创作者与管理员开放")

    turn = await db.get(StoryTurn, turn_id)
    if turn is None or turn.session_id != sess.id or turn.is_deleted:
        raise not_found("回合不存在")
    return {
        "turn_id": str(turn.id),
        "revision": turn.revision,
        "diagnostics": turn.inspector_json or {},
        "preflight_memo": turn.preflight_memo_json,
        "consistency_warnings": turn.consistency_warnings_json,
        "state_block_raw": turn.state_block_raw,
        "narrative_token_count": turn.token_count,
    }


@router.delete("/sessions/{session_id}/memory/facts/{fact_id}", dependencies=_trial_write)
async def delete_memory_fact(
    session_id: uuid.UUID,
    fact_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    sess = await _get_owned_session(db, session_id, user)
    fact = await db.get(MemoryFact, fact_id)
    if fact is None or fact.session_id != sess.id:
        raise not_found("记忆事实不存在")
    fact.status = "retracted"
    await db.commit()
    return {"deleted": True}


@router.put("/sessions/{session_id}/memory/summary", dependencies=_trial_write)
async def put_memory_summary(
    session_id: uuid.UUID,
    body: MemorySummaryPutReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    chain = await get_branch_turn_chain(db, sess.id, bid)
    end_idx = chain[-1].turn_index if chain else 0
    summary = MemorySummary(
        session_id=sess.id,
        branch_id=bid,
        start_turn_index=1,
        end_turn_index=max(1, end_idx),
        summary_text=body.summary_text,
        is_active=True,
    )
    db.add(summary)
    await db.commit()
    return {"id": str(summary.id), "summary_text": summary.summary_text, "end_turn_index": summary.end_turn_index}


@router.post("/sessions/{session_id}/memory/summary/auto", dependencies=_trial_write)
async def auto_generate_memory_summary(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    sess = await _get_owned_session(db, session_id, user)
    bid = sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "未指定分支", 400)
    chain = await get_branch_turn_chain(db, sess.id, bid)
    included=[t for t in chain[-8:] if t.narrative_text.strip() and not (t.inspector_json or {}).get("st",{}).get("is_hidden")]
    snippets = [t.narrative_text.strip()[:90] for t in included]
    auto_text = "；".join(snippets) if snippets else "故事刚刚启程。"
    summary = MemorySummary(
        session_id=sess.id,
        branch_id=bid,
        start_turn_index=included[0].turn_index if included else 1,
        end_turn_index=included[-1].turn_index if included else 1,
        summary_text=f"【自动阶段摘要】{auto_text}",
        is_active=True,
    )
    db.add(summary)
    await db.commit()
    return {"id": str(summary.id), "summary_text": summary.summary_text}
