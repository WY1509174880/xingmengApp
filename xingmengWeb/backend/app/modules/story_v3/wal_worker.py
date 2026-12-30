"""Story Core V3 Async WAL Epistemic Worker & Turn Finalization Helpers.

- Reads StoryTurn rows read-only from `xingmeng_web` (`db`), and writes all derived
  memory tables, turn epistemics, world anchors, and actor beliefs strictly into
  the isolated `xingmeng_theater_v3` database (`tdb`).
- Zero regex guessing for private scenes: uses a lightweight JSON extractor model to
  determine `present_cast`, `visibility_scope`, `world_deltas` (with `immutable_anchors`),
  and `actor_deltas` (with `first_record`).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_session_factory
from app.db.models import LlmModel, LlmProvider, StoryTurn
from app.modules.ai.providers import ProviderConfig, provider_registry
from app.modules.memory.engine import get_branch_ancestry_ids, get_branch_turn_chain
from app.modules.story_v3.ledger import (
    _load_branch_rows,
    apply_wal_epistemic_delta,
    sync_turn_memory_tables,
)
from app.modules.story_v3.table_parser import (
    splice_full_memory_table_for_display,
    strip_memory_sections_for_prompt,
)
from app.modules.theater.db import get_theater_session_factory
from app.shared.arq_pool import enqueue_arq_job
from app.shared.security import decrypt_secret

logger = logging.getLogger("xingmeng.story_v3.wal")

StoryV3WalExtractorFn = Callable[[str, str], Awaitable[dict[str, Any]]]

_WAL_SYSTEM_PROMPT = (
    "你是星梦故事核心 V3 的旁路语义账本提取器。请仅根据本轮玩家输入与 AI 剧情正文，"
    "提取客观、零臆测的在场与认知变化，严格输出 JSON：\n"
    "{\n"
    '  "location_name": "当前场景地点（无明确地点则空串）",\n'
    '  "present_cast": ["本轮实际在场互动的NPC名字列表，不含玩家"],\n'
    '  "visibility_scope": ["public"] 或仅知情者列表如 ["player", "林晚"],\n'
    '  "private_placeholder": "若非public，一句客观占位说明如：玩家与林晚私下交谈",\n'
    '  "world_deltas": [\n'
    "    {\n"
    '      "entity_name": "关键物体/线索/地点名",\n'
    '      "location": "所在位置",\n'
    '      "public_facts": ["公开可见的事实"],\n'
    '      "hidden_facts": [{"fact": "隐藏/私密事实", "knowers": ["player", "林晚"]}],\n'
    '      "immutable_anchors": [{"fact": "精确编号/暗号/承诺/物品交接等硬事实", "knowers": ["public"]}]\n'
    "    }\n"
    "  ],\n"
    '  "actor_deltas": [\n'
    "    {\n"
    '      "actor_name": "NPC名字",\n'
    '      "location": "当前位置",\n'
    '      "known_facts": ["该角色本轮亲历或亲耳听到的事实"],\n'
    '      "first_record": {"关键项名": "首次记录的精确值"},\n'
    '      "pending_commitments": ["未兑现的约定或待办"]\n'
    "    }\n"
    "  ]\n"
    "}\n"
    "规则：\n"
    "1. 只要是避开他人、低声私聊、单独会面、私信等场景，visibility_scope 严禁写 public，必须精确列出知情者（玩家记为 player）。\n"
    "2. 严禁把未公开的私密编号/暗号/密码写进 entity_name（entity_name 只写客观物品名如「纸条」「歌词草稿」，秘密内容必须放进 hidden_facts 或带严格 knowers 的 immutable_anchors）。\n"
    "3. 只记录本轮实际发生的事实，假设/猜测/未执行的不入账。\n"
    "4. 编号、密码、暗号、金额、关键物件归属必须放进 immutable_anchors，以便百轮后仍可精准召回。"
)


async def _default_wal_extractor(db: AsyncSession, user_text: str, assistant_text: str) -> dict[str, Any]:
    m = await db.scalar(
        select(LlmModel).where(LlmModel.purpose == "memory_extract", LlmModel.is_enabled.is_(True))
    )
    if m is None:
        return {}
    prov = await db.get(LlmProvider, m.provider_id)
    if prov is None or not prov.is_enabled:
        return {}
    cfg = ProviderConfig(
        provider_type=prov.provider_type,
        base_url=prov.base_url,
        api_key=decrypt_secret(prov.api_key_encrypted),
        upstream_model=m.upstream_model,
        timeout_sec=prov.timeout_sec,
        max_concurrency=prov.max_concurrency,
    )
    adapter = provider_registry.get(cfg.provider_type)
    clean_asst = strip_memory_sections_for_prompt(assistant_text)[:3200]
    msgs = [
        {"role": "system", "content": _WAL_SYSTEM_PROMPT},
        {"role": "user", "content": f"【玩家本轮输入】\n{user_text[:1000]}\n\n【AI本轮正文】\n{clean_asst}"},
    ]
    parsed, _ = await adapter.complete_json(cfg, msgs, temperature=0.1, max_tokens=1400, timeout_override=30.0)
    if not isinstance(parsed, dict) or not parsed:
        # Retry once with tighter input window in case upstream truncated JSON
        retry_msgs = [
            {"role": "system", "content": _WAL_SYSTEM_PROMPT},
            {"role": "user", "content": f"【玩家本轮输入】\n{user_text[:600]}\n\n【AI本轮正文】\n{clean_asst[:1600]}"},
        ]
        parsed, _ = await adapter.complete_json(cfg, retry_msgs, temperature=0.1, max_tokens=1400, timeout_override=30.0)
    return parsed if isinstance(parsed, dict) else {}


async def finalize_story_v3_turn_display(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_ids: list[uuid.UUID],
    valid_turn_revs: dict[uuid.UUID, int],
    turn_id: uuid.UUID,
    turn_revision: int,
    turn_index: int,
    full_raw: str,
    stat_data: dict[str, Any] | None = None,
    managed_memory_delta: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Sync ST memory tables from completed reply into `xingmeng_theater_v3`, and when
    `managed_memory_delta=True`, deterministically splice the full archived long-term +
    active short-term table back into the display copy (highlighting newly added rows!).
    """
    sync_info = await sync_turn_memory_tables(
        tdb,
        session_id=session_id,
        branch_id=branch_id,
        branch_ids=branch_ids,
        valid_turn_revs=valid_turn_revs,
        turn_id=turn_id,
        turn_revision=turn_revision,
        turn_index=turn_index,
        raw_content=full_raw,
        stat_data=stat_data,
    )

    display_raw = full_raw
    if managed_memory_delta and ("<xm_memory_delta" in full_raw.lower() or sync_info.get("synced")):
        rows = await _load_branch_rows(
            tdb, session_id=session_id, branch_ids=branch_ids, valid_turn_revs=valid_turn_revs
        )
        long_rows = sorted([r for r in rows if r.tier == "long"], key=lambda r: (r.seq_no, r.source_turn_index))
        short_rows = sorted(
            [r for r in rows if r.tier == "short" and r.folded_into_row_id is None],
            key=lambda r: (r.seq_no, r.source_turn_index),
        )
        display_raw = splice_full_memory_table_for_display(
            full_raw,
            all_long_rows=[
                {"id": str(r.id), "seq_no": r.seq_no, "turn_range": r.turn_range, "summary_text": r.summary_text}
                for r in long_rows
            ],
            active_short_rows=[
                {"id": str(r.id), "seq_no": r.seq_no, "turn_range": r.turn_range, "summary_text": r.summary_text}
                for r in short_rows
            ],
            new_row_ids=set(sync_info.get("new_row_ids") or []),
        )
    return display_raw, sync_info


async def run_story_v3_wal_extraction(
    db: AsyncSession,
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    turn_id: uuid.UUID,
    expected_revision: int,
    extractor: StoryV3WalExtractorFn | None = None,
) -> dict[str, Any]:
    """Execute sidecar WAL semantic extraction for a completed Story V3 assistant turn."""
    turn = await db.get(StoryTurn, turn_id)
    chain = await get_branch_turn_chain(db, session_id, branch_id)
    visible = {t.id: t.revision for t in chain}
    if turn is None or turn.is_deleted or visible.get(turn_id) != expected_revision:
        return {"status": "discarded_stale"}

    parent_turn: StoryTurn | None = None
    if turn.parent_turn_id is not None:
        parent_turn = await db.get(StoryTurn, turn.parent_turn_id)
        if parent_turn is not None and parent_turn.role != "user":
            parent_turn = None

    user_text = (parent_turn.narrative_text or parent_turn.raw_content or "") if parent_turn else ""
    asst_text = turn.narrative_text or turn.raw_content or ""

    if extractor is not None:
        data = await extractor(user_text, asst_text)
    else:
        data = await _default_wal_extractor(db, user_text, asst_text)
    if not isinstance(data, dict) or not data:
        return {"status": "skipped_empty"}

    location_name = str(data.get("location_name") or "")
    present_cast = [str(x).strip() for x in (data.get("present_cast") or []) if str(x).strip()]
    visibility_scope = [str(x).strip() for x in (data.get("visibility_scope") or ["public"]) if str(x).strip()]
    private_placeholder = str(data.get("private_placeholder") or "")

    # Record turn epistemic on BOTH paired user turn & assistant turn so private-turn folding is symmetric!
    if parent_turn is not None:
        await apply_wal_epistemic_delta(
            tdb,
            session_id=session_id,
            branch_id=branch_id,
            turn_id=parent_turn.id,
            turn_revision=parent_turn.revision,
            turn_index=parent_turn.turn_index,
            location_name=location_name,
            present_cast=present_cast,
            visibility_scope=visibility_scope,
            private_placeholder=private_placeholder,
        )

    # Tighten anchor/hidden knowers on non-public turns so a private turn can never accidentally tag an anchor public!
    raw_world_deltas = data.get("world_deltas") if isinstance(data.get("world_deltas"), list) else []
    if "public" not in visibility_scope:
        for wd in raw_world_deltas:
            if not isinstance(wd, dict):
                continue
            for key in ("hidden_facts", "immutable_anchors"):
                items = wd.get(key)
                if isinstance(items, list):
                    fixed = []
                    for item in items:
                        if isinstance(item, dict):
                            kw = list(item.get("knowers") or [])
                            if not kw or "public" in kw:
                                item = {**item, "knowers": list(visibility_scope)}
                        fixed.append(item)
                    wd[key] = fixed

    res = await apply_wal_epistemic_delta(
        tdb,
        session_id=session_id,
        branch_id=branch_id,
        turn_id=turn.id,
        turn_revision=expected_revision,
        turn_index=turn.turn_index,
        location_name=location_name,
        present_cast=present_cast,
        visibility_scope=visibility_scope,
        private_placeholder=private_placeholder,
        world_deltas=raw_world_deltas,
        actor_deltas=data.get("actor_deltas") if isinstance(data.get("actor_deltas"), list) else [],
    )
    await tdb.commit()
    return {"status": "ok", **res}


async def enqueue_story_v3_wal(
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    turn_id: uuid.UUID,
    expected_revision: int,
) -> bool:
    """Enqueue async WAL extraction onto ARQ (best-effort, never blocks streaming reply)."""
    try:
        return await enqueue_arq_job(
            "extract_story_v3_wal_task",
            session_id=str(session_id),
            branch_id=str(branch_id),
            turn_id=str(turn_id),
            expected_revision=expected_revision,
        )
    except Exception as exc:
        logger.warning("Story V3 WAL enqueue skipped: %s", exc)
        return False


async def extract_story_v3_wal_task(
    ctx: dict[str, Any],
    *,
    session_id: str,
    branch_id: str,
    turn_id: str,
    expected_revision: int,
) -> dict[str, Any]:
    """ARQ background worker task for Story Core V3 semantic WAL extraction."""
    db_factory = get_session_factory()
    tdb_factory = get_theater_session_factory()
    async with db_factory() as db, tdb_factory() as tdb:
        return await run_story_v3_wal_extraction(
            db,
            tdb,
            session_id=uuid.UUID(session_id),
            branch_id=uuid.UUID(branch_id),
            turn_id=uuid.UUID(turn_id),
            expected_revision=int(expected_revision),
        )
