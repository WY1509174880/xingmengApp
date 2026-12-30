"""FastAPI routes for Theater V3 AI Creation Studio & Runtime Fallback (`/api/v1/theater/studio/*`).

All data stored strictly in the isolated `xingmeng_theater_v3` database (`get_theater_db`).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db, utcnow
from app.db.models import User
from app.modules.auth.deps import get_current_user
from app.modules.theater.db import get_theater_db, get_theater_session_factory
from app.modules.theater.image_worker import configured_image_channels, execute_theater_asset_job
from app.modules.theater.models import TheaterSession, TheaterTurn
from app.modules.theater.router import _public_session_payload, resolve_theater_caller
from app.modules.theater.studio_models import TheaterWork, TheaterWorkAsset, TheaterWorkAssetJob
from app.modules.theater.studio_service import (
    ai_generate_outline,
    ai_refine_beat,
    build_readiness_report,
    check_anchor_gate_and_queue_batch,
    plan_assets_from_outline,
    publish_work,
    queue_runtime_fallback_image,
    start_session_from_published_work,
)
from app.shared.arq_pool import enqueue_arq_job
from app.shared.errors import AppError, forbidden, not_found

studio_router = APIRouter(prefix="/api/v1/theater", tags=["theater-v3-studio"])


# ============================================================
# Request Schemas
# ============================================================


class CreateWorkReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    subtitle: str = Field(default="", max_length=200)
    genre: str = Field(default="悬疑", max_length=48)
    summary: str = Field(default="", max_length=1000)
    world_public: str = Field(default="", max_length=4000)
    author_secret: str = Field(default="", max_length=4000)
    start_location: str = Field(default="开场场景", max_length=120)
    model_key: str = Field(default="deepseek-v4.1-flash", max_length=100)
    actors: list[dict[str, Any]] = Field(default_factory=list)
    entities: list[dict[str, Any]] = Field(default_factory=list)
    outline_beats: list[dict[str, Any]] = Field(default_factory=list)
    runtime_policy: dict[str, Any] | None = None


class PatchWorkReq(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    subtitle: str | None = Field(default=None, max_length=200)
    genre: str | None = Field(default=None, max_length=48)
    summary: str | None = Field(default=None, max_length=1000)
    cover_url: str | None = None
    world_public: str | None = Field(default=None, max_length=4000)
    author_secret: str | None = Field(default=None, max_length=4000)
    start_location: str | None = Field(default=None, max_length=120)
    model_key: str | None = Field(default=None, max_length=100)
    actors: list[dict[str, Any]] | None = None
    entities: list[dict[str, Any]] | None = None
    outline_beats: list[dict[str, Any]] | None = None
    runtime_policy: dict[str, Any] | None = None


class AiOutlineReq(BaseModel):
    premise: str = Field(..., min_length=4, max_length=2000)
    genre: str | None = None
    actor_count: int = Field(default=3, ge=2, le=5)
    beat_depth: str = Field(default="standard", pattern="^(compact|standard|rich)$")
    apply_to_work: bool = True


class AiRefineBeatReq(BaseModel):
    target_beat_id: str | None = None
    instruction: str = Field(..., min_length=2, max_length=1500)
    mode: str = Field(default="refine", pattern="^(refine|add_detour)$")
    apply_to_work: bool = True


class PlanAssetsReq(BaseModel):
    include_support_sprites: bool = True
    expressions_per_lead: int = Field(default=5, ge=1, le=5)
    expressions_per_support: int = Field(default=3, ge=1, le=5)


class CreateCustomAssetReq(BaseModel):
    asset_key: str = Field(..., min_length=2, max_length=80)
    asset_kind: str = Field(..., pattern="^(anchor|sprite|background|prop|cg_single|cg_multi)$")
    label: str = Field(..., min_length=1, max_length=120)
    actor_ids: list[str] = Field(default_factory=list)
    beat_ids: list[str] = Field(default_factory=list)
    location_name: str = Field(default="", max_length=120)
    outfit_key: str = Field(default="default", max_length=48)
    expression_key: str = Field(default="", max_length=48)
    mood_tone: str = Field(default="calm", max_length=32)
    prompt_text: str = Field(default="", max_length=2000)
    negative_prompt: str = Field(default="", max_length=1000)
    reference_asset_keys: list[str] = Field(default_factory=list)


class PatchAssetReq(BaseModel):
    label: str | None = None
    location_name: str | None = None
    prompt_text: str | None = None
    negative_prompt: str | None = None
    reference_asset_keys: list[str] | None = None
    actor_ids: list[str] | None = None
    beat_ids: list[str] | None = None
    is_locked: bool | None = None


class BatchGenerateReq(BaseModel):
    asset_ids: list[uuid.UUID] | None = None
    only_kind: str | None = Field(default=None, pattern="^(anchor|sprite|background|prop|cg_single|cg_multi)$")
    enforce_anchor_gate: bool = True
    dispatch_mode: str = Field(default="arq_or_bg", pattern="^(arq_or_bg|queue_only)$")


class RegenerateAssetReq(BaseModel):
    prompt_override: str | None = Field(default=None, max_length=2000)
    provider_hint: str | None = Field(default=None, pattern="^(single_fast|multi_high|auto)$")
    enforce_anchor_gate: bool = True
    dispatch_mode: str = Field(default="arq_or_bg", pattern="^(arq_or_bg|queue_only)$")


class ReviewAssetReq(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    candidate_id: str | None = None
    image_url_override: str | None = None
    lock_on_approve: bool = True


class RuntimeFallbackReq(BaseModel):
    scene_description: str | None = Field(default=None, max_length=600)
    dispatch_mode: str = Field(default="arq_or_bg", pattern="^(arq_or_bg|queue_only)$")


# ============================================================
# Helpers
# ============================================================


async def _get_owned_work(tdb: AsyncSession, work_id: uuid.UUID, user: User) -> TheaterWork:
    work = await tdb.get(TheaterWork, work_id)
    if work is None:
        raise not_found("剧场作品不存在")
    if work.author_user_id != user.id:
        raise forbidden("仅作品创作者可编辑该剧场项目")
    return work


def _serialize_work_author(w: TheaterWork) -> dict[str, Any]:
    return {
        "id": str(w.id),
        "title": w.title,
        "subtitle": w.subtitle,
        "genre": w.genre,
        "summary": w.summary,
        "cover_url": w.cover_url,
        "status": w.status,
        "version": w.version,
        "model_key": w.model_key,
        "world_public": w.world_public,
        "author_secret": w.author_secret,
        "start_location": w.start_location,
        "actors": w.actors_json,
        "entities": w.entities_json,
        "outline_beats": w.outline_beats_json,
        "runtime_policy": w.runtime_policy_json,
        "updated_at": w.updated_at.isoformat(),
    }


def _serialize_asset(a: TheaterWorkAsset) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "asset_key": a.asset_key,
        "asset_kind": a.asset_kind,
        "label": a.label,
        "actor_ids": a.actor_ids_json,
        "beat_ids": a.beat_ids_json,
        "location_name": a.location_name,
        "outfit_key": a.outfit_key,
        "expression_key": a.expression_key,
        "mood_tone": a.mood_tone,
        "prompt_text": a.prompt_text,
        "negative_prompt": a.negative_prompt,
        "reference_asset_keys": a.reference_asset_keys_json,
        "status": a.status,
        "image_url": a.image_url,
        "thumb_url": a.thumb_url,
        "candidates": a.candidates_json,
        "attempt_count": a.attempt_count,
        "last_error": a.last_error,
        "is_locked": a.is_locked,
    }


# ============================================================
# Author Studio Endpoints
# ============================================================


@studio_router.post("/studio/works", status_code=201)
async def api_create_work(
    body: CreateWorkReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = TheaterWork(
        author_user_id=user.id,
        title=body.title,
        subtitle=body.subtitle,
        genre=body.genre,
        summary=body.summary,
        world_public=body.world_public,
        author_secret=body.author_secret,
        start_location=body.start_location,
        model_key=body.model_key,
        actors_json=body.actors,
        entities_json=body.entities,
        outline_beats_json=body.outline_beats,
    )
    if body.runtime_policy:
        work.runtime_policy_json = {**(work.runtime_policy_json or {}), **body.runtime_policy}
    tdb.add(work)
    await tdb.commit()
    return _serialize_work_author(work)


@studio_router.get("/studio/works")
async def api_list_my_works(
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    rows = (
        await tdb.scalars(
            select(TheaterWork)
            .where(TheaterWork.author_user_id == user.id, TheaterWork.status != "archived")
            .order_by(desc(TheaterWork.updated_at))
        )
    ).all()
    return {
        "items": [
            {
                "id": str(w.id),
                "title": w.title,
                "genre": w.genre,
                "status": w.status,
                "version": w.version,
                "actor_count": len(w.actors_json or []),
                "beat_count": len(w.outline_beats_json or []),
                "updated_at": w.updated_at.isoformat(),
            }
            for w in rows
        ]
    }


@studio_router.get("/studio/works/{work_id}")
async def api_get_work_author(
    work_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    assets = (
        await tdb.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id)
            .order_by(TheaterWorkAsset.sort_order, TheaterWorkAsset.created_at)
        )
    ).all()
    data = _serialize_work_author(work)
    data["assets"] = [_serialize_asset(a) for a in assets]
    return data


@studio_router.patch("/studio/works/{work_id}")
async def api_patch_work(
    work_id: uuid.UUID,
    body: PatchWorkReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    updates = body.model_dump(exclude_unset=True)
    field_map = {
        "actors": "actors_json",
        "entities": "entities_json",
        "outline_beats": "outline_beats_json",
        "runtime_policy": "runtime_policy_json",
    }
    for k, v in updates.items():
        if k == "runtime_policy" and isinstance(v, dict):
            work.runtime_policy_json = {**(work.runtime_policy_json or {}), **v}
        else:
            setattr(work, field_map.get(k, k), v)
    await tdb.commit()
    return _serialize_work_author(work)


@studio_router.post("/studio/works/{work_id}/ai-outline")
async def api_ai_outline(
    work_id: uuid.UUID,
    body: AiOutlineReq,
    user: User = Depends(get_current_user),
    main_db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    caller = await resolve_theater_caller(main_db, work.model_key, user)
    generated = await ai_generate_outline(
        caller,
        premise=body.premise,
        genre=body.genre or work.genre,
        actor_count=body.actor_count,
        beat_depth=body.beat_depth,
    )
    if body.apply_to_work and generated:
        if generated.get("title"):
            work.title = str(generated["title"])[:160]
        if generated.get("subtitle"):
            work.subtitle = str(generated["subtitle"])[:200]
        if generated.get("summary"):
            work.summary = str(generated["summary"])
        if generated.get("start_location"):
            work.start_location = str(generated["start_location"])[:120]
        if generated.get("world_public"):
            work.world_public = str(generated["world_public"])
        if generated.get("author_secret"):
            work.author_secret = str(generated["author_secret"])
        if isinstance(generated.get("actors"), list):
            work.actors_json = generated["actors"]
        if isinstance(generated.get("entities"), list):
            work.entities_json = generated["entities"]
        if isinstance(generated.get("outline_beats"), list):
            work.outline_beats_json = generated["outline_beats"]
        await tdb.commit()
    return {"applied": body.apply_to_work, "generated": generated, "work": _serialize_work_author(work)}


@studio_router.post("/studio/works/{work_id}/ai-refine-beat")
async def api_ai_refine_beat(
    work_id: uuid.UUID,
    body: AiRefineBeatReq,
    user: User = Depends(get_current_user),
    main_db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    caller = await resolve_theater_caller(main_db, work.model_key, user)
    res = await ai_refine_beat(
        caller,
        work,
        target_beat_id=body.target_beat_id,
        instruction=body.instruction,
        mode=body.mode,
    )
    if body.apply_to_work and res:
        beats = list(work.outline_beats_json or [])
        ub = res.get("updated_beat")
        if isinstance(ub, dict) and ub.get("id"):
            idx = next((i for i, b in enumerate(beats) if b.get("id") == ub["id"]), None)
            if idx is not None:
                beats[idx] = ub
            else:
                beats.append(ub)
        for eb in res.get("extra_detour_beats") or []:
            if isinstance(eb, dict) and eb.get("id") and not any(b.get("id") == eb["id"] for b in beats):
                beats.append(eb)
        work.outline_beats_json = beats

        ents = list(work.entities_json or [])
        for ne in res.get("suggested_entities") or []:
            if isinstance(ne, dict) and ne.get("name") and not any(e.get("name") == ne["name"] for e in ents):
                ents.append(ne)
        work.entities_json = ents
        await tdb.commit()
    return {"applied": body.apply_to_work, "refinement": res, "work": _serialize_work_author(work)}


@studio_router.post("/studio/works/{work_id}/plan-assets")
async def api_plan_assets(
    work_id: uuid.UUID,
    body: PlanAssetsReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    plan = await plan_assets_from_outline(
        tdb,
        work,
        include_support_sprites=body.include_support_sprites,
        expressions_per_lead=body.expressions_per_lead,
        expressions_per_support=body.expressions_per_support,
    )
    await tdb.commit()
    assets = (
        await tdb.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id)
            .order_by(TheaterWorkAsset.sort_order)
        )
    ).all()
    return {**plan, "assets": [_serialize_asset(a) for a in assets]}


@studio_router.post("/studio/works/{work_id}/assets", status_code=201)
async def api_add_custom_asset(
    work_id: uuid.UUID,
    body: CreateCustomAssetReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    existing = await tdb.scalar(
        select(TheaterWorkAsset).where(
            TheaterWorkAsset.work_id == work.id,
            TheaterWorkAsset.asset_key == body.asset_key,
        )
    )
    if existing is not None:
        raise AppError("DUPLICATE_ASSET_KEY", f"素材键 {body.asset_key} 已存在", 409)
    asset = TheaterWorkAsset(
        work_id=work.id,
        asset_key=body.asset_key,
        asset_kind=body.asset_kind,
        label=body.label,
        actor_ids_json=body.actor_ids,
        beat_ids_json=body.beat_ids,
        location_name=body.location_name,
        outfit_key=body.outfit_key,
        expression_key=body.expression_key,
        mood_tone=body.mood_tone,
        prompt_text=body.prompt_text,
        negative_prompt=body.negative_prompt,
        reference_asset_keys_json=body.reference_asset_keys,
    )
    tdb.add(asset)
    await tdb.commit()
    return _serialize_asset(asset)


@studio_router.patch("/studio/works/{work_id}/assets/{asset_id}")
async def api_patch_asset(
    work_id: uuid.UUID,
    asset_id: uuid.UUID,
    body: PatchAssetReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    asset = await tdb.get(TheaterWorkAsset, asset_id)
    if asset is None or asset.work_id != work.id:
        raise not_found("素材条目不存在")
    field_map = {
        "reference_asset_keys": "reference_asset_keys_json",
        "actor_ids": "actor_ids_json",
        "beat_ids": "beat_ids_json",
    }
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(asset, field_map.get(k, k), v)
    await tdb.commit()
    return _serialize_asset(asset)


async def _run_job_in_bg(job_id: uuid.UUID) -> None:
    factory = get_theater_session_factory()
    async with factory() as tdb:
        await execute_theater_asset_job(tdb, job_id)


async def _dispatch_jobs(
    background_tasks: BackgroundTasks,
    job_ids: list[str],
    *,
    dispatch_mode: str,
) -> str:
    if dispatch_mode == "queue_only" or not job_ids:
        return "queued_only"
    used_arq = True
    for jid in job_ids:
        enqueued = await enqueue_arq_job("process_theater_asset_job_task", job_id=jid)
        if not enqueued:
            used_arq = False
            background_tasks.add_task(_run_job_in_bg, uuid.UUID(jid))
    return "arq" if used_arq else "in_process_bg"


def _serialize_job(j: TheaterWorkAssetJob) -> dict[str, Any]:
    return {
        "id": str(j.id),
        "work_id": str(j.work_id) if j.work_id else None,
        "asset_id": str(j.asset_id) if j.asset_id else None,
        "session_id": str(j.session_id) if j.session_id else None,
        "turn_id": str(j.turn_id) if j.turn_id else None,
        "job_scope": j.job_scope,
        "provider_hint": j.provider_hint,
        "status": j.status,
        "result_image_url": j.result_image_url,
        "thumb_url": j.thumb_url,
        "error_message": j.error_message,
        "created_at": j.created_at.isoformat(),
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
    }


@studio_router.get("/studio/image-providers")
async def api_list_image_providers(
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    channels = configured_image_channels()
    return {"enabled": any(c["enabled"] for c in channels), "channels": channels}


@studio_router.post("/studio/works/{work_id}/assets/batch-generate", status_code=202)
async def api_batch_generate_assets(
    work_id: uuid.UUID,
    body: BatchGenerateReq,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    res = await check_anchor_gate_and_queue_batch(
        tdb,
        work,
        author_user_id=user.id,
        asset_ids=body.asset_ids,
        only_kind=body.only_kind,
        enforce_anchor_gate=body.enforce_anchor_gate,
    )
    await tdb.commit()
    dispatch_via = await _dispatch_jobs(
        background_tasks,
        [j["job_id"] for j in res["queued_jobs"]],
        dispatch_mode=body.dispatch_mode,
    )
    res["dispatch_via"] = dispatch_via
    return res


@studio_router.post("/studio/works/{work_id}/assets/{asset_id}/regenerate", status_code=202)
async def api_regenerate_asset(
    work_id: uuid.UUID,
    asset_id: uuid.UUID,
    body: RegenerateAssetReq,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    asset = await tdb.get(TheaterWorkAsset, asset_id)
    if asset is None or asset.work_id != work.id:
        raise not_found("素材条目不存在")

    # Unlock so author can deliberately regenerate even a previously approved slot (old image kept in candidates)
    asset.is_locked = False
    asset.status = "planned"
    if body.prompt_override is not None and body.prompt_override.strip():
        asset.prompt_text = body.prompt_override.strip()
    await tdb.flush()

    res = await check_anchor_gate_and_queue_batch(
        tdb,
        work,
        author_user_id=user.id,
        asset_ids=[asset.id],
        enforce_anchor_gate=body.enforce_anchor_gate,
    )
    if res["blocked_count"]:
        await tdb.rollback()
        raise AppError("ANCHOR_REQUIRED", "请先审核通过依赖的基准锚图后再重画", 400, details=res["blocked_assets"][0])

    job_info = res["queued_jobs"][0]
    if body.provider_hint:
        job_row = await tdb.get(TheaterWorkAssetJob, uuid.UUID(job_info["job_id"]))
        if job_row is not None:
            job_row.provider_hint = body.provider_hint
            job_info["provider_hint"] = body.provider_hint
    await tdb.commit()
    dispatch_via = await _dispatch_jobs(background_tasks, [job_info["job_id"]], dispatch_mode=body.dispatch_mode)
    return {**job_info, "dispatch_via": dispatch_via}


@studio_router.get("/studio/works/{work_id}/jobs")
async def api_list_work_jobs(
    work_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    rows = (
        await tdb.scalars(
            select(TheaterWorkAssetJob)
            .where(TheaterWorkAssetJob.work_id == work.id)
            .order_by(desc(TheaterWorkAssetJob.created_at))
        )
    ).all()
    counts = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0, "cancelled": 0}
    for j in rows:
        counts[j.status] = counts.get(j.status, 0) + 1
    total = len(rows)
    done = counts["succeeded"] + counts["failed"] + counts["cancelled"]
    return {
        "work_id": str(work.id),
        "total": total,
        "counts": counts,
        "percent": round((done / total) * 100, 1) if total else 100.0,
        "items": [_serialize_job(j) for j in rows],
    }


@studio_router.get("/jobs/{job_id}")
async def api_get_job(
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    job = await tdb.get(TheaterWorkAssetJob, job_id)
    if job is None:
        raise not_found("任务不存在")
    if job.author_user_id != user.id:
        raise forbidden("无权查看该生图任务")
    return _serialize_job(job)


@studio_router.post("/jobs/{job_id}/cancel")
async def api_cancel_job(
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    job = await tdb.get(TheaterWorkAssetJob, job_id)
    if job is None:
        raise not_found("任务不存在")
    if job.author_user_id != user.id:
        raise forbidden("无权取消该生图任务")
    if job.status in ("succeeded", "failed", "cancelled"):
        return _serialize_job(job)
    job.status = "cancelled"
    job.finished_at = utcnow()
    if job.asset_id:
        asset = await tdb.get(TheaterWorkAsset, job.asset_id)
        if asset and asset.status in ("queued", "generating") and not asset.is_locked:
            asset.status = "review_pending" if asset.image_url else "planned"
    await tdb.commit()
    return _serialize_job(job)


@studio_router.post("/studio/works/{work_id}/assets/{asset_id}/review")
async def api_review_asset(
    work_id: uuid.UUID,
    asset_id: uuid.UUID,
    body: ReviewAssetReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    asset = await tdb.get(TheaterWorkAsset, asset_id)
    if asset is None or asset.work_id != work.id:
        raise not_found("素材条目不存在")
    if body.decision == "approve":
        chosen_url = body.image_url_override or asset.image_url
        if body.candidate_id:
            cand = next((c for c in (asset.candidates_json or []) if c.get("candidate_id") == body.candidate_id), None)
            if cand is None:
                raise not_found("候选图不存在")
            chosen_url = cand.get("image_url")
        if not chosen_url:
            raise AppError("NO_IMAGE", "该素材尚无可用图片，无法审核通过", 400)
        asset.image_url = chosen_url
        asset.thumb_url = chosen_url
        asset.status = "approved"
        asset.is_locked = body.lock_on_approve
    else:
        asset.status = "rejected"
        asset.is_locked = False
    await tdb.commit()
    return _serialize_asset(asset)


@studio_router.get("/studio/works/{work_id}/readiness")
async def api_work_readiness(
    work_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    return await build_readiness_report(tdb, work)


@studio_router.post("/studio/works/{work_id}/publish")
async def api_publish_work(
    work_id: uuid.UUID,
    require_anchors: bool = Query(default=True),
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await _get_owned_work(tdb, work_id, user)
    try:
        res = await publish_work(tdb, work, require_anchors=require_anchors)
    except ValueError as exc:
        raise AppError("PUBLISH_BLOCKED", str(exc), 400) from exc
    await tdb.commit()
    return res


# ============================================================
# Public Player Discovery, Start Play & Runtime Fallback Image
# ============================================================


@studio_router.get("/works")
async def api_list_published_works(
    genre: str | None = Query(default=None),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Player-facing Theater catalog — NEVER returns author_secret or hidden entities."""
    stmt = select(TheaterWork).where(TheaterWork.status == "published").order_by(desc(TheaterWork.updated_at))
    if genre:
        stmt = stmt.where(TheaterWork.genre == genre)
    rows = (await tdb.scalars(stmt)).all()
    items = []
    for w in rows:
        snap = w.published_snapshot_json or {}
        items.append({
            "id": str(w.id),
            "version": w.version,
            "title": snap.get("title") or w.title,
            "subtitle": snap.get("subtitle") or w.subtitle,
            "genre": snap.get("genre") or w.genre,
            "summary": snap.get("summary") or w.summary,
            "cover_url": w.cover_url,
            "cast": [{"id": a["id"], "name": a["name"]} for a in (snap.get("actors") or [])],
            "approved_assets_count": len(snap.get("approved_assets") or []),
        })
    return {"items": items}


@studio_router.post("/works/{work_id}/start", status_code=201)
async def api_start_from_work(
    work_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    work = await tdb.get(TheaterWork, work_id)
    if work is None or work.status != "published":
        raise not_found("该剧场作品不存在或尚未发布")
    try:
        sess, branch = await start_session_from_published_work(tdb, work=work, player_user_id=user.id)
    except ValueError as exc:
        raise AppError("WORK_NOT_READY", str(exc), 400) from exc
    await tdb.commit()
    from app.modules.theater.engine import load_runtime_state

    state = await load_runtime_state(tdb, sess, branch.id)
    snap = work.published_snapshot_json or {}
    payload = _public_session_payload(sess, [branch], state)
    # Only pass approved public backgrounds & anchors/sprites (never secret CG triggers or hidden facts)
    payload["approved_bg_keys"] = snap.get("approved_bg_keys") or []
    return payload


@studio_router.post("/sessions/{session_id}/turns/{turn_id}/fallback-image", status_code=202)
async def api_runtime_fallback_image(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    body: RuntimeFallbackReq,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Quota-guarded, anchor-referenced real-time image generation ONLY when pre-generated assets miss."""
    sess = await tdb.get(TheaterSession, session_id)
    if sess is None:
        raise not_found("剧场会话不存在")
    if sess.owner_user_id != user.id:
        raise forbidden("无权操作该剧场会话")
    turn = await tdb.get(TheaterTurn, turn_id)
    if turn is None or turn.session_id != sess.id:
        raise not_found("回合不存在")
    try:
        res = await queue_runtime_fallback_image(
            tdb,
            session=sess,
            turn=turn,
            user_id=user.id,
            scene_description=body.scene_description,
        )
    except ValueError as exc:
        raise AppError("FALLBACK_REJECTED", str(exc), 400) from exc
    await tdb.commit()
    dispatch_via = await _dispatch_jobs(background_tasks, [res["job_id"]], dispatch_mode=body.dispatch_mode)
    res["dispatch_via"] = dispatch_via
    return res
