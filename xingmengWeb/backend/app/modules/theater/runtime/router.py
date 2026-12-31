"""Versioned, single-writer theater saves, independent of the story pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db, utcnow
from app.db.models import TheaterBranch, TheaterSession, TheaterTurn, TheaterVersion, User, Wallet
from app.modules.auth.deps import get_current_user
from app.modules.billing.service import credit_or_debit, quote_usage
from app.modules.stories.router import _resolve_provider_config
from app.shared.errors import AppError, conflict, not_found
from app.shared.moderation import check_rate_limit, check_text_safety

from . import engine, original
from .protocol import public_frame

router = APIRouter(prefix="/api/v1/theater", tags=["theater runtime"])
WORK = "summer-last-train"


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Open(Payload):
    mode: Literal["original", "free"]
    restart: bool = False
    resume_id: UUID | None = None
    source_turn: UUID | None = None


class Cursor(Payload):
    head: UUID
    generation: int = Field(ge=0)


class Restore(Cursor):
    target: UUID


class Action(Payload):
    kind: Literal["original", "input", "spot", "item", "action"]
    id: str = Field(default="", max_length=64)
    item_id: str = Field(default="", max_length=64)
    text: str = Field(default="", max_length=500)


class Advance(Cursor):
    request_id: UUID
    action: Action
    redo_turn: UUID | None = None


async def published(db):
    book = original.manifest()
    digest = hashlib.sha256(json.dumps(book, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    query = select(TheaterVersion).filter_by(work=WORK, digest=digest)
    version = await db.scalar(query)
    if not version:
        version = TheaterVersion(work=WORK, digest=digest, manifest=book)
        try:
            async with db.begin_nested():
                db.add(version)
                await db.flush()
        except IntegrityError:
            version = (await db.scalars(query)).one()
    return version


async def owned(db, uid, sid):
    row = await db.scalar(select(TheaterSession).filter_by(id=sid, user_id=uid, work=WORK))
    if not row:
        raise not_found("未找到此剧场存档")
    return row


def project(row):
    frame = public_frame(row.frame)
    if "original" in row.frame:
        frame["original"] = row.frame["original"]
    return dict(
        id=row.id, parent=row.parent_id, branch=row.branch_id, action=row.action, frame=frame, usage=row.usage
    )


async def origin(db, save):
    if save.mode != "free" or not save.source_turn_id:
        return None
    return await db.scalar(
        select(TheaterTurn)
        .join(TheaterSession, TheaterSession.id == TheaterTurn.session_id)
        .filter(
            TheaterTurn.id == save.source_turn_id,
            TheaterSession.user_id == save.user_id,
            TheaterSession.version_id == save.version_id,
            TheaterSession.mode == "original",
        )
    )


async def view(db, save, *, all_nodes=True):
    source = await origin(db, save) if all_nodes else None
    query = select(TheaterTurn).filter_by(session_id=save.id)
    if not all_nodes:
        query = query.filter_by(id=save.cursor)
    rows = list(await db.scalars(query.order_by(TheaterTurn.created_at)))
    parents = {r.id: r.parent_id for r in rows}
    path = set()
    cursor = save.cursor
    while cursor in parents and cursor not in path:
        path.add(cursor)
        cursor = parents[cursor]
    nodes = []
    for row in rows:
        if row.id in path:
            nodes.append(project(row))
        else:
            scene = row.frame["scene"]
            stub = dict(
                turn=row.frame["turn"],
                scene=dict(episode=scene["episode"], time=scene["time"], title="其他路线"),
            )
            nodes.append(
                dict(id=row.id, parent=row.parent_id, branch=row.branch_id, frame=stub, action={}, usage={})
            )
    return dict(
        id=save.id,
        mode=save.mode,
        source_session=source.session_id if source else None,
        version=save.version_id,
        generation=save.generation,
        head=save.cursor,
        nodes=nodes,
        model=get_settings().theater_runtime_model,
    )


async def history(db, row, count=6):
    acc = []
    while row and len(acc) < count:
        acc.append(dict(action=row.action, full=row.frame))
        if not row.parent_id:
            break
        row = await db.scalar(select(TheaterTurn).filter_by(id=row.parent_id, session_id=row.session_id))
    return list(reversed(acc))


def require_current(save, body):
    if save.cursor != body.head or save.generation != body.generation:
        raise conflict("STALE_HEAD", "存档已在其他窗口更新，请重新载入")


@router.post("/open")
async def open_work(body: Open, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    uid = user.id
    if body.resume_id:
        session = await owned(db, uid, body.resume_id)
        if session.mode != body.mode:
            raise not_found("模式不匹配")
        return await view(db, session)
    if not body.restart and not body.source_turn:
        session = await db.scalar(
            select(TheaterSession)
            .filter_by(work=WORK, user_id=uid, mode=body.mode)
            .order_by(TheaterSession.updated_at.desc())
            .limit(1)
        )
        if session:
            return await view(db, session)

    await check_rate_limit(f"theater.new:{uid}", max_hits=30)
    if body.source_turn:
        src = await db.get(TheaterTurn, body.source_turn)
        if not src or body.mode != "free":
            raise not_found()
        parent = await owned(db, uid, src.session_id)
        if parent.mode != "original" or parent.cursor != src.id or src.frame["ending"]:
            raise conflict("STALE_HEAD", "请从当前正在播放的原作进入")
        version = await db.get(TheaterVersion, parent.version_id)
        frame = original.handoff(version.manifest, src.frame)
    else:
        version = await published(db)
        frame = original.start(version.manifest)
    if body.mode == "free":
        frame.pop("original", None)
        frame["turn"] = 1
    save = TheaterSession(
        user_id=uid,
        work=WORK,
        version_id=version.id,
        mode=body.mode,
        source_turn_id=body.source_turn,
        cursor=uuid4(),
    )
    db.add(save)
    await db.flush()
    branch = TheaterBranch(session_id=save.id, head=save.cursor)
    db.add(branch)
    await db.flush()
    db.add(
        TheaterTurn(
            id=save.cursor,
            session_id=save.id,
            branch_id=branch.id,
            request_id=uuid4(),
            action={"kind": "start", "id": frame["scene"]["id"], "text": ""},
            frame=frame,
        )
    )
    result = await view(db, save)
    await db.commit()
    return result


@router.get("/saves")
async def saves(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    query = (
        select(TheaterSession, TheaterTurn)
        .join(TheaterTurn, TheaterSession.cursor == TheaterTurn.id)
        .filter(TheaterSession.user_id == user.id, TheaterSession.work == WORK)
        .order_by(TheaterSession.updated_at.desc())
        .limit(100)
    )
    return [
        {
            "id": s.id,
            "mode": s.mode,
            "at": s.updated_at,
            "title": t.frame["scene"]["title"],
            "episode": t.frame["scene"]["episode"],
        }
        for s, t in await db.execute(query)
    ]


def cas(save, body):
    return (
        update(TheaterSession)
        .filter_by(id=save.id, user_id=save.user_id, cursor=body.head, generation=body.generation)
        .execution_options(synchronize_session=False)
    )


@router.post("/{sid}/restore")
async def restore(
    sid: UUID, body: Restore, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    save = await owned(db, user.id, sid)
    require_current(save, body)
    if not await db.scalar(select(TheaterTurn.id).filter_by(id=body.target, session_id=sid)):
        raise not_found("该星轨不属于本存档")
    result = await db.execute(
        cas(save, body).values(
            cursor=body.target, generation=body.generation + 1, pending=None, pending_until=None
        )
    )
    if not result.rowcount:
        raise conflict("STALE_HEAD", "存档有更新，请重新载入")
    await db.refresh(save)
    data = await view(db, save)
    await db.commit()
    return data


async def clear_pending(db, sid, uid, req):
    await db.execute(
        update(TheaterSession)
        .filter_by(id=sid, user_id=uid, pending=req)
        .values(pending=None, pending_until=None)
    )
    await db.commit()


@router.post("/{sid}/cancel/{request_id}")
async def cancel(
    sid: UUID, request_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await clear_pending(db, sid, user.id, request_id)
    return {"ok": True}


def resolve(frame, choice):
    """Resolve UI handles to text. Story state never vetoes free input."""
    invalid = AppError("INVALID_ACTION", "此处没有该行动，请重新选择")
    kind, key = choice.kind, choice.id
    if kind == "input" and choice.text.strip():
        return Action(kind=kind, text=choice.text.strip()).model_dump()
    if kind == "spot":
        for h in frame["spots"]:
            if h["id"] == key:
                return dict(kind=kind, id=key, item_id="", text="探索" + h["name"])
    if kind == "action":
        options = frame["actions"]
    elif kind == "item":
        options = next((b["actions"] for b in frame["bag"] if b["id"] == choice.item_id), [])
    else:
        raise invalid
    for aid, label in options:
        if aid == key:
            # Server-side labels are model text, not input typed in the 500-character editor.
            return dict(kind=kind, id=key, item_id=choice.item_id if kind == "item" else "", text=label)
    raise invalid


async def charge(db, uid, tid, usage, model, byok):
    amount = await quote_usage(
        db,
        user_id=uid,
        model_key=model,
        input_tokens=usage["prompt_tokens"],
        cached_input_tokens=usage["cached_tokens"],
        output_tokens=usage["completion_tokens"],
        is_byok=byok,
    )
    usage["stardust"] = str(amount)
    if amount:
        await credit_or_debit(
            db,
            user_id=uid,
            idempotency_key=f"theater:{tid}",
            entry_type="chat_deduct",
            delta=-amount,
            ref_type="theater_turn",
            ref_id=str(tid),
            meta=usage,
        )


@router.post("/{sid}/turn")
async def play(
    sid: UUID,
    body: Advance,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    uid, rid, tid = user.id, body.request_id, uuid4()
    save = await owned(db, uid, sid)
    existing = await db.scalar(select(TheaterTurn).filter_by(session_id=sid, request_id=rid))
    if existing:
        before = existing.action.get("redo_turn")
        if (
            existing.id != save.cursor
            or (before or str(existing.parent_id)) != str(body.head)
            or (str(body.redo_turn) if body.redo_turn else None) != before
        ):
            raise conflict("STALE_HEAD", "此行动已经处理，请重新载入")
        return await view(db, save, all_nodes=False)
    require_current(save, body)
    row = await db.get(TheaterTurn, save.cursor)
    book = (await db.get(TheaterVersion, save.version_id)).manifest
    ai = save.mode == "free"
    usage = {}
    redo = None
    if body.redo_turn:
        if not ai or body.redo_turn != row.id or row.parent_id is None:
            raise conflict("INVALID_REDO", "只能从当前已生成的一幕重新演出")
        redo = row
        row = await db.scalar(select(TheaterTurn).filter_by(id=redo.parent_id, session_id=sid))
        if row is None:
            raise not_found("未找到原行动的起点")
    if not ai:
        action = body.action.model_dump()
        try:
            frame = original.advance(book, row.frame, action)
            action["text"] = original.action_text(row.frame, action)
        except ValueError as exc:
            raise AppError("INVALID_ACTION", str(exc)) from None
    else:
        action = resolve(row.frame, body.action)
        if redo:
            action["redo_turn"] = str(redo.id)
        await check_rate_limit(f"theater.turn:{uid}", max_hits=20)
        await check_text_safety(db, action["text"], field_name="玩家行动")
        model = get_settings().theater_runtime_model
        cfg, _, byok = await _resolve_provider_config(db, model, user=user)
        if not byok:
            wallet = await db.get(Wallet, uid)
            if wallet is None or wallet.available_stardust <= 0:
                raise AppError("INSUFFICIENT_STARDUST", "星尘不足，进度已保留", 402)
        recent = await history(db, row)
        # The root is a copy of the exact intervened beat. Fill only from its ancestors,
        # never from the original session's current cursor or an alternate branch.
        if len(recent) < 6 and save.source_turn_id:
            source = await origin(db, save)
            if source:
                prefix = await history(db, source, count=7 - len(recent))
                if prefix and recent[0]["action"].get("kind") == "start":
                    recent[0] = dict(recent[0], action=source.action)
                recent = prefix[:-1] + recent
        lease = await db.execute(
            cas(save, body)
            .where(or_(TheaterSession.pending.is_(None), TheaterSession.pending_until < utcnow()))
            .values(pending=rid, pending_until=utcnow() + timedelta(seconds=cfg.timeout_sec + 15))
        )
        if not lease.rowcount:
            raise conflict("THEATER_BUSY", "本幕正在生成或存档已更新，请稍后重新载入")
        # Do not hold a database connection or row lock during inference.
        await db.commit()
    status = "rolled_back"
    try:
        if ai:
            with engine.attempt(tid, rid, row.id):
                frame, usage = await engine.generate(cfg, book, row.frame, recent, action)
            if await request.is_disconnected():
                raise AppError("CANCELLED", "已取消演出", 409)
        result = await db.execute(
            cas(save, body)
            .where(TheaterSession.pending == (rid if ai else None))
            .values(cursor=tid, generation=body.generation + 1, pending=None, pending_until=None)
        )
        if not result.rowcount:
            raise conflict("STALE_HEAD", "旧演出已取消或存档有更新")
        branch = await db.get(TheaterBranch, row.branch_id)
        if redo or branch.head != row.id:
            branch = TheaterBranch(session_id=sid, fork_from=row.id, head=tid)
            db.add(branch)
            await db.flush()
        else:
            branch.head = tid
        if ai:
            await charge(db, uid, tid, usage, model, byok)
        turn = TheaterTurn(
            id=tid,
            session_id=sid,
            parent_id=row.id,
            request_id=rid,
            action=action,
            branch_id=branch.id,
            frame=frame,
            usage=usage,
        )
        db.add(turn)
        await db.flush()
        await db.refresh(save)
        data = await view(db, save, all_nodes=False)
        await db.commit()
        status = "committed"
        return data
    except (Exception, asyncio.CancelledError) as exc:
        status = exc.code if isinstance(exc, AppError) else type(exc).__name__
        await db.rollback()
        if ai:
            await clear_pending(db, sid, uid, rid)
        raise
    finally:
        if ai:
            logging.getLogger("uvicorn.error.theater").info(
                "theater.settlement request=%s turn=%s status=%s", rid, tid, status
            )
