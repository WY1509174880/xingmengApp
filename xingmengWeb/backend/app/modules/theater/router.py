"""FastAPI REST & SSE routes for standalone Epistemic Stage V3 (`/api/v1/theater/*`).

Reads auth & LLM provider configuration read-only from main DB (`get_db`),
and stores 100% of Theater sessions, branches, turns, world snapshots, actor inboxes,
and actor-local belief sheets inside the isolated Theater database (`get_theater_db`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db
from app.db.models import User
from app.modules.auth.deps import get_current_user
from app.modules.stories.router import _resolve_provider_config
from app.modules.theater.db import get_theater_db
from app.modules.theater.engine import (
    JsonCallerFn,
    create_theater_session,
    execute_turn,
    fork_branch,
    get_branch_turn_chain,
    load_runtime_state,
    make_provider_json_caller,
)
from app.modules.theater.models import TheaterBranch, TheaterSession
from app.shared.errors import AppError, forbidden, not_found

router = APIRouter(prefix="/api/v1/theater", tags=["theater-v3"])


# ============================================================
# Request Schemas
# ============================================================


class ActorInitSpec(BaseModel):
    id: str = Field(..., min_length=1, max_length=48)
    name: str = Field(..., min_length=1, max_length=60)
    persona: str = Field(default="", max_length=800)
    present: bool = False


class EntityInitSpec(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list)
    visible: str = Field(default="", max_length=400)
    location: str = Field(default="", max_length=120)
    hidden: str = Field(default="", max_length=400)


class CreateTheaterSessionReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    world_public: str = Field(default="", max_length=4000)
    author_secret: str = Field(default="", max_length=4000)
    location: str = Field(default="开场场景", max_length=120)
    actors: list[ActorInitSpec] = Field(..., min_length=1, max_length=12)
    initial_entities: list[EntityInitSpec] = Field(default_factory=list)
    canon_beats: dict[str, Any] = Field(default_factory=dict)
    model_key: str = Field(default="deepseek-v4.1-flash", max_length=100)
    source_card_id: uuid.UUID | None = None
    batch_every: int = Field(default=4, ge=1, le=10)


class ExplicitActionReq(BaseModel):
    type: str = Field(..., pattern="^(direct_dm|reveal_prop)$")
    target_actor_ids: list[str] = Field(default_factory=list)
    prop_name: str | None = None


class ExecuteTurnReq(BaseModel):
    branch_id: uuid.UUID | None = None
    content: str = Field(..., min_length=1, max_length=4000)
    explicit_action: ExplicitActionReq | None = None
    consolidate_mode: str = Field(default="batched", pattern="^(batched|immediate|deferred)$")
    available_bg_keys: list[str] = Field(default_factory=list)


class ForkBranchReq(BaseModel):
    from_turn_id: uuid.UUID | None = None
    name: str = Field(..., min_length=1, max_length=80)
    activate: bool = True


# ============================================================
# Dependency Helpers
# ============================================================


async def _get_owned_theater_session(
    tdb: AsyncSession,
    session_id: uuid.UUID,
    user: User,
) -> TheaterSession:
    sess = await tdb.get(TheaterSession, session_id)
    if sess is None:
        raise not_found("剧场会话不存在")
    if sess.owner_user_id != user.id:
        raise forbidden("无权访问该剧场会话")
    return sess


async def resolve_theater_caller(
    main_db: AsyncSession,
    model_key: str,
    user: User,
) -> JsonCallerFn:
    cfg, _, _ = await _resolve_provider_config(main_db, model_key, user=user)
    return make_provider_json_caller(cfg)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _public_session_payload(sess: TheaterSession, branches: list[TheaterBranch], state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Never exposes `author_secret` or World Sheet `hidden` fields to standard player views."""
    payload: dict[str, Any] = {
        "id": str(sess.id),
        "title": sess.title,
        "world_public": sess.world_public,
        "canon_beats": sess.canon_beats_json,
        "active_branch_id": str(sess.active_branch_id) if sess.active_branch_id else None,
        "model_key": sess.model_key,
        "batch_every": sess.batch_every,
        "is_archived": sess.is_archived,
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
    }
    if state is not None:
        payload["scene"] = {
            "turn_index": state["turn_index"],
            "location": state["location"],
            "actors": [
                {"id": a["id"], "name": a["name"], "present": a["present"]}
                for a in state["actors"].values()
            ],
            "on_call": state["on_call"],
            "beat_chain": state["beat_chain"],
        }
    return payload


# ============================================================
# Routes
# ============================================================


@router.post("/sessions", status_code=201)
async def api_create_session(
    body: CreateTheaterSessionReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess, branch = await create_theater_session(
        tdb,
        owner_user_id=user.id,
        title=body.title,
        world_public=body.world_public,
        author_secret=body.author_secret,
        location=body.location,
        actors=[a.model_dump() for a in body.actors],
        initial_entities=[e.model_dump() for e in body.initial_entities],
        canon_beats=body.canon_beats,
        model_key=body.model_key,
        source_card_id=body.source_card_id,
        batch_every=body.batch_every,
    )
    await tdb.commit()
    state = await load_runtime_state(tdb, sess, branch.id)
    return _public_session_payload(sess, [branch], state)


@router.get("/sessions")
async def api_list_sessions(
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    rows = (
        await tdb.scalars(
            select(TheaterSession)
            .where(TheaterSession.owner_user_id == user.id, TheaterSession.is_archived.is_(False))
            .order_by(desc(TheaterSession.updated_at))
        )
    ).all()
    return {
        "items": [
            {
                "id": str(s.id),
                "title": s.title,
                "active_branch_id": str(s.active_branch_id) if s.active_branch_id else None,
                "model_key": s.model_key,
                "updated_at": s.updated_at.isoformat(),
            }
            for s in rows
        ]
    }


@router.get("/sessions/{session_id}")
async def api_get_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    branches = (
        await tdb.scalars(
            select(TheaterBranch)
            .where(TheaterBranch.session_id == sess.id)
            .order_by(TheaterBranch.created_at)
        )
    ).all()
    state = await load_runtime_state(tdb, sess, sess.active_branch_id) if sess.active_branch_id else None
    return _public_session_payload(sess, list(branches), state)


@router.get("/sessions/{session_id}/turns")
async def api_list_turns(
    session_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    bid = branch_id or sess.active_branch_id
    if bid is None:
        return {"items": []}
    chain = await get_branch_turn_chain(tdb, sess.id, bid)
    return {
        "branch_id": str(bid),
        "items": [
            {
                "id": str(t.id),
                "parent_turn_id": str(t.parent_turn_id) if t.parent_turn_id else None,
                "turn_index": t.turn_index,
                "revision": t.revision,
                "player_input": t.player_input,
                "mode_used": t.mode_used,
                "location": t.location_name,
                "stage": t.stage_json,
                "speeches": t.speeches_json,
                "created_at": t.created_at.isoformat(),
            }
            for t in chain
        ],
    }


@router.post("/sessions/{session_id}/turns")
async def api_execute_turn(
    session_id: uuid.UUID,
    body: ExecuteTurnReq,
    user: User = Depends(get_current_user),
    main_db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "会话未绑定分支", 400)
    branch = await tdb.get(TheaterBranch, bid)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")

    caller = await resolve_theater_caller(main_db, sess.model_key, user)
    result = await execute_turn(
        tdb,
        session=sess,
        branch_id=bid,
        player_input=body.content,
        caller=caller,
        explicit_action=body.explicit_action.model_dump() if body.explicit_action else None,
        consolidate_mode=body.consolidate_mode,
        available_bg_keys=body.available_bg_keys or None,
    )
    await tdb.commit()
    return result


@router.post("/sessions/{session_id}/turns/stream")
async def api_execute_turn_stream(
    session_id: uuid.UUID,
    body: ExecuteTurnReq,
    user: User = Depends(get_current_user),
    main_db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> StreamingResponse:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    bid = body.branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "会话未绑定分支", 400)
    branch = await tdb.get(TheaterBranch, bid)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")

    caller = await resolve_theater_caller(main_db, sess.model_key, user)

    async def _gen() -> AsyncIterator[str]:
        yield _sse("turn_started", {"branch_id": str(bid)})
        try:
            result = await execute_turn(
                tdb,
                session=sess,
                branch_id=bid,
                player_input=body.content,
                caller=caller,
                explicit_action=body.explicit_action.model_dump() if body.explicit_action else None,
                consolidate_mode=body.consolidate_mode,
                available_bg_keys=body.available_bg_keys or None,
            )
            await tdb.commit()
            yield _sse("stage_update", {"location": result["location"], "stage": result["stage"], "mode_used": result["mode_used"]})
            for sp in result["speeches"]:
                yield _sse("speech", sp)
            yield _sse("turn_done", result)
        except Exception as exc:
            await tdb.rollback()
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(_gen(), media_type="text/event-stream")


@router.post("/sessions/{session_id}/branches", status_code=201)
async def api_fork_branch(
    session_id: uuid.UUID,
    body: ForkBranchReq,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    try:
        branch = await fork_branch(
            tdb,
            session=sess,
            from_turn_id=body.from_turn_id,
            name=body.name,
            activate=body.activate,
        )
    except ValueError as exc:
        raise not_found(str(exc)) from exc
    await tdb.commit()
    return {
        "id": str(branch.id),
        "name": branch.name,
        "parent_branch_id": str(branch.parent_branch_id) if branch.parent_branch_id else None,
        "fork_from_turn_id": str(branch.fork_from_turn_id) if branch.fork_from_turn_id else None,
        "head_turn_id": str(branch.head_turn_id) if branch.head_turn_id else None,
        "turn_count": branch.turn_count,
    }


@router.post("/sessions/{session_id}/branches/{branch_id}/activate")
async def api_activate_branch(
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    sess = await _get_owned_theater_session(tdb, session_id, user)
    branch = await tdb.get(TheaterBranch, branch_id)
    if branch is None or branch.session_id != sess.id:
        raise not_found("分支不存在")
    sess.active_branch_id = branch.id
    await tdb.commit()
    return {"active_branch_id": str(branch.id)}


@router.get("/sessions/{session_id}/debug/epistemic", include_in_schema=False)
async def api_debug_epistemic(
    session_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Internal developer/admin-only epistemic inspector. Never exposed to normal players."""
    settings = get_settings()
    if settings.app_env == "production" and not settings.app_debug:
        raise not_found("接口不存在")
    if user.role not in {"super_admin", "operator", "moderator"}:
        raise forbidden("仅限开发者/管理员访问调试接口")
    sess = await tdb.get(TheaterSession, session_id)
    if sess is None:
        raise not_found("剧场会话不存在")
    bid = branch_id or sess.active_branch_id
    if bid is None:
        raise AppError("BRANCH_REQUIRED", "会话未绑定分支", 400)
    state = await load_runtime_state(tdb, sess, bid)
    return {
        "session_id": str(sess.id),
        "branch_id": str(bid),
        "turn_index": state["turn_index"],
        "location": state["location"],
        "actors": state["actors"],
        "on_call": state["on_call"],
        "beat_chain": state["beat_chain"],
        "world_sheet": state["world_sheet"],
        "belief_sheets": state["belief_sheets"],
        "inbox_counts": {aid: len(evs) for aid, evs in state["inboxes"].items()},
    }
