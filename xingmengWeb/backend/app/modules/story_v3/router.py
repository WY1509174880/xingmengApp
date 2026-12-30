"""Player-Facing Story Core V3 Memory Table Inspection & Edit API.

NOT a developer debugger — this lets players inspect their full Long-Term / Short-Term
memory table, expand any Long-Term row to view the original 5-10 Short-Term rows before
compression (drill-down), and directly edit/pin/delete any row if AI misremembered something.

All Story V3 ledger tables live in the isolated `xingmeng_theater_v3` DB (`get_theater_db`),
while ownership verification checks the user's `StorySession` in `get_db`.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import StorySession, User
from app.modules.auth.deps import get_current_user
from app.modules.memory.engine import get_branch_ancestry_ids, get_branch_turn_chain
from app.modules.story_v3.ledger import (
    DEFAULT_HOT_LONG_LIMIT,
    MANAGED_DELTA_RECOMMEND_THRESHOLD,
    _load_branch_rows,
)
from app.modules.story_v3.models import (
    StoryV3EraIndex,
    StoryV3MemoryRow,
    StoryV3WorldLedger,
)
from app.modules.story_v3.table_parser import _extract_entities_quick
from app.modules.theater.db import get_theater_db
from app.shared.errors import forbidden, not_found

router = APIRouter(prefix="/api/v1/story-v3", tags=["story-v3"])


class MemoryRowCreateReq(BaseModel):
    branch_id: uuid.UUID | None = None
    tier: str = Field(default="long", pattern="^(short|long)$")
    turn_range: str = Field(default="", max_length=64)
    summary_text: str = Field(min_length=1, max_length=600)
    visibility_scope: list[str] = Field(default_factory=lambda: ["public"])


class MemoryRowPatchReq(BaseModel):
    summary_text: str | None = Field(default=None, min_length=1, max_length=600)
    turn_range: str | None = Field(default=None, max_length=64)
    visibility_scope: list[str] | None = None


class StoryV3SettingsPatchReq(BaseModel):
    managed_memory_delta: bool


@router.patch("/sessions/{session_id}/settings")
async def patch_story_v3_settings(
    session_id: uuid.UUID,
    req: StoryV3SettingsPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Toggle Story Core V3 player options (such as Incremental Managed Memory Delta Mode)."""
    sess = await _require_owned_session(db, session_id, user)
    payload = dict(sess.opening_payload_json or {})
    payload["_xm_v3_managed_delta"] = bool(req.managed_memory_delta)
    sess.opening_payload_json = payload
    await db.commit()
    return {
        "session_id": str(sess.id),
        "managed_memory_delta": bool(req.managed_memory_delta),
    }


async def _require_owned_session(db: AsyncSession, session_id: uuid.UUID, user: User) -> StorySession:
    sess = await db.get(StorySession, session_id)
    if sess is None:
        raise not_found("故事会话不存在")
    if sess.user_id != user.id:
        raise forbidden("无权访问该故事会话的记忆表")
    return sess


def _serialize_row(r: StoryV3MemoryRow, children: list[StoryV3MemoryRow] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(r.id),
        "tier": r.tier,
        "seq_no": r.seq_no,
        "table_name": r.table_name,
        "turn_range": r.turn_range,
        "summary_text": r.summary_text,
        "source_turn_id": str(r.source_turn_id) if r.source_turn_id else None,
        "source_turn_index": r.source_turn_index,
        "visibility_scope": list(r.visibility_scope_json or ["public"]),
        "is_archived_cold": r.is_archived_cold,
        "user_edited": r.user_edited,
        "folded_into_row_id": str(r.folded_into_row_id) if r.folded_into_row_id else None,
    }
    if children is not None:
        data["drill_down_short_rows"] = [
            {
                "id": str(c.id),
                "seq_no": c.seq_no,
                "turn_range": c.turn_range,
                "source_turn_index": c.source_turn_index,
                "summary_text": c.summary_text,
                "user_edited": c.user_edited,
            }
            for c in children
        ]
    return data


@router.get("/sessions/{session_id}/memory-table")
async def get_story_memory_table(
    session_id: uuid.UUID,
    branch_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Return full Long-Term (with lossless drill-down short rows) + active Short-Term + Warm Eras + Anchors."""
    sess = await _require_owned_session(db, session_id, user)
    bid = branch_id or sess.active_branch_id
    if bid is None:
        raise not_found("未找到当前分支")

    turn_chain = await get_branch_turn_chain(db, sess.id, bid)
    valid_revs = {t.id: t.revision for t in turn_chain}
    branch_ids = await get_branch_ancestry_ids(db, bid)

    rows = await _load_branch_rows(tdb, session_id=sess.id, branch_ids=branch_ids, valid_turn_revs=valid_revs)
    long_rows = sorted([r for r in rows if r.tier == "long"], key=lambda r: (r.seq_no, r.source_turn_index))
    active_short = sorted(
        [r for r in rows if r.tier == "short" and r.folded_into_row_id is None],
        key=lambda r: (r.seq_no, r.source_turn_index),
    )
    children_by_parent: dict[uuid.UUID, list[StoryV3MemoryRow]] = {}
    for r in rows:
        if r.tier == "short" and r.folded_into_row_id is not None:
            children_by_parent.setdefault(r.folded_into_row_id, []).append(r)

    eras = (
        await tdb.scalars(
            select(StoryV3EraIndex)
            .where(
                StoryV3EraIndex.session_id == sess.id,
                StoryV3EraIndex.branch_id.in_(branch_ids),
                StoryV3EraIndex.is_active.is_(True),
            )
            .order_by(StoryV3EraIndex.start_seq)
        )
    ).all()

    world_rows = (
        await tdb.scalars(
            select(StoryV3WorldLedger).where(
                StoryV3WorldLedger.session_id == sess.id,
                StoryV3WorldLedger.branch_id.in_(branch_ids),
                StoryV3WorldLedger.is_active.is_(True),
            )
        )
    ).all()
    anchors: list[dict[str, Any]] = []
    for w in world_rows:
        for anc in w.immutable_anchors_json or []:
            if isinstance(anc, dict) and anc.get("fact"):
                anchors.append(
                    {
                        "entity": w.entity_name,
                        "location": w.location,
                        "fact": anc["fact"],
                        "first_turn": anc.get("first_turn"),
                        "knowers": anc.get("knowers") or ["public"],
                    }
                )

    recommend = len(long_rows) >= MANAGED_DELTA_RECOMMEND_THRESHOLD
    return {
        "session_id": str(sess.id),
        "branch_id": str(bid),
        "hot_limit": DEFAULT_HOT_LONG_LIMIT,
        "total_long_count": len(long_rows),
        "active_short_count": len(active_short),
        "recommend_managed_delta": recommend,
        "managed_delta_tip": (
            f"长期记忆已达 {len(long_rows)} 条，建议开启「增量托管」：AI 每轮只输出新增 1 行，系统自动归档并完整展示表格。"
            if recommend
            else ""
        ),
        "long_rows": [_serialize_row(r, children_by_parent.get(r.id, [])) for r in long_rows],
        "active_short_rows": [_serialize_row(r) for r in active_short],
        "warm_eras": [
            {
                "id": str(e.id),
                "start_seq": e.start_seq,
                "end_seq": e.end_seq,
                "era_title": e.era_title,
                "index_text": e.index_text,
            }
            for e in eras
        ],
        "immutable_anchors": anchors,
    }


@router.post("/sessions/{session_id}/memory-rows", status_code=201)
async def create_user_memory_row(
    session_id: uuid.UUID,
    req: MemoryRowCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Allow the player to manually add/pin a memory row (`user_edited=True`)."""
    sess = await _require_owned_session(db, session_id, user)
    bid = req.branch_id or sess.active_branch_id
    if bid is None:
        raise not_found("未找到当前分支")

    existing = (
        await tdb.scalars(
            select(StoryV3MemoryRow).where(
                StoryV3MemoryRow.session_id == sess.id,
                StoryV3MemoryRow.branch_id == bid,
                StoryV3MemoryRow.tier == req.tier,
                StoryV3MemoryRow.is_active.is_(True),
            )
        )
    ).all()
    next_seq = max((r.seq_no for r in existing), default=0) + 1

    row = StoryV3MemoryRow(
        session_id=sess.id,
        branch_id=bid,
        source_turn_id=None,
        source_turn_revision=1,
        source_turn_index=0,
        tier=req.tier,
        seq_no=next_seq,
        table_name="长期记忆" if req.tier == "long" else "短期记忆",
        turn_range=req.turn_range or "玩家手动记录",
        summary_text=req.summary_text.strip(),
        raw_row_json={"text": req.summary_text.strip(), "source": "user_manual"},
        entities_json=_extract_entities_quick(req.summary_text),
        visibility_scope_json=req.visibility_scope or ["public"],
        user_edited=True,
        is_active=True,
    )
    tdb.add(row)
    await tdb.commit()
    await tdb.refresh(row)
    return _serialize_row(row)


@router.patch("/sessions/{session_id}/memory-rows/{row_id}")
async def patch_user_memory_row(
    session_id: uuid.UUID,
    row_id: uuid.UUID,
    req: MemoryRowPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Allow the player to directly fix a mistaken memory row; marks `user_edited=True`."""
    sess = await _require_owned_session(db, session_id, user)
    row = await tdb.get(StoryV3MemoryRow, row_id)
    if row is None or row.session_id != sess.id or not row.is_active:
        raise not_found("记忆条目不存在")

    if req.summary_text is not None:
        row.summary_text = req.summary_text.strip()
        row.entities_json = _extract_entities_quick(row.summary_text)
    if req.turn_range is not None:
        row.turn_range = req.turn_range.strip()
    if req.visibility_scope is not None:
        row.visibility_scope_json = [s.strip() for s in req.visibility_scope if s.strip()] or ["public"]
    row.user_edited = True
    await tdb.commit()
    await tdb.refresh(row)
    return _serialize_row(row)


@router.delete("/sessions/{session_id}/memory-rows/{row_id}")
async def delete_user_memory_row(
    session_id: uuid.UUID,
    row_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    tdb: AsyncSession = Depends(get_theater_db),
) -> dict[str, Any]:
    """Allow the player to remove a hallucinated/unwanted memory row."""
    sess = await _require_owned_session(db, session_id, user)
    row = await tdb.get(StoryV3MemoryRow, row_id)
    if row is None or row.session_id != sess.id or not row.is_active:
        raise not_found("记忆条目不存在")

    row.is_active = False
    await tdb.commit()
    return {"deleted": True, "id": str(row.id)}
