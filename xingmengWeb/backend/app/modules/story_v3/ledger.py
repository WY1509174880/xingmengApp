"""Story Core V3 Branch-Isolated Ledger, Hot/Warm/Cold Archiver & Epistemic Boundary Engine.

Operates strictly on `tdb: AsyncSession` bound to the isolated `xingmeng_theater_v3` database.
Ports Theater V3.3's battle-tested zero-hardcoding invariants to single-stream Story TAB:
  - Lossless short->long folding (`folded_into_row_id` preserves original short-term rows for drill-down)
  - Hot (latest K LTM rows) / Warm (Era Index every M cold rows) / Cold (DB + JIT entity/keyword recall)
  - Delta-upsert World & Immutable Anchors Ledger (first_record never overwritten by summaries)
  - Zero-regex turn visibility tracking (`visibility_scope_json`) for deterministic private-turn folding
  - Copy-on-Read branch ancestry resolution + clean rollback/rewrite/delete invalidation
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.story_v3.models import (
    StoryV3ActorBelief,
    StoryV3EpochSummary,
    StoryV3EraIndex,
    StoryV3MemoryRow,
    StoryV3TurnEpistemic,
    StoryV3WorldLedger,
)
from app.modules.story_v3.table_parser import (
    ExtractedMemoryRow,
    parse_st_memory_tables,
)

# Tunable defaults keeping prompt memory O(1) bounded even at turn 500
DEFAULT_HOT_LONG_LIMIT = 6
DEFAULT_ERA_BATCH_SIZE = 5
MANAGED_DELTA_RECOMMEND_THRESHOLD = 8


def _norm(text: str) -> str:
    return "".join(ch.lower() for ch in (text or "") if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum()))


def _is_visible_to(scope: list[str] | None, active_actor: str | None) -> bool:
    """Return True if a row/turn/anchor with `visibility_scope` may be seen when `active_actor` is present."""
    if not active_actor:
        return True
    vis = [str(x).strip() for x in (scope or ["public"]) if str(x).strip()]
    if not vis or "public" in vis:
        return True
    return active_actor in vis


def _extract_query_terms(text: str) -> list[str]:
    clean = "".join(ch if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum()) else " " for ch in (text or ""))
    terms: list[str] = []
    for part in clean.split():
        if len(part) >= 2:
            terms.append(part)
            if len(part) >= 4:
                terms.append(part[:2])
                terms.append(part[-2:])
    return list(dict.fromkeys(terms))[:24]


def _score_cold_text(text: str, entities: list[str], query: str, terms: list[str]) -> float:
    score = 0.0
    for ent in entities or []:
        if ent and len(ent) >= 2 and ent in query:
            score += 3.0
    for t in terms:
        if t in text:
            score += 1.2 if len(t) >= 3 else 0.6
    # Boost exact numeric/code tokens shared between query and archived record
    q_nums = set(re.findall(r"[A-Za-z0-9#-]{3,}", query))
    if q_nums:
        t_nums = set(re.findall(r"[A-Za-z0-9#-]{3,}", text))
        score += len(q_nums & t_nums) * 4.5
    return score


@dataclass
class StoryV3ContextBundle:
    warm_eras: list[StoryV3EraIndex] = field(default_factory=list)
    hot_long_rows: list[StoryV3MemoryRow] = field(default_factory=list)
    active_short_rows: list[StoryV3MemoryRow] = field(default_factory=list)
    jit_cold_rows: list[StoryV3MemoryRow] = field(default_factory=list)
    jit_drilldown_short_rows: list[StoryV3MemoryRow] = field(default_factory=list)
    jit_world_anchors: list[dict[str, Any]] = field(default_factory=list)
    epoch_summaries: list[StoryV3EpochSummary] = field(default_factory=list)
    turn_epistemics: dict[uuid.UUID, StoryV3TurnEpistemic] = field(default_factory=dict)
    epistemic_boundary_card: str = ""
    total_long_count: int = 0
    recommend_managed_delta: bool = False
    multi_actor_secret_risk: bool = False
    secret_relevant_actors: list[str] = field(default_factory=list)
    # Internal-only list of secret strings hidden from the current solo_actor;
    # used strictly to sanitize format-reference panels so secrets never ride along.
    solo_hidden_secrets: list[str] = field(default_factory=list)


async def _load_branch_rows(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_ids: list[uuid.UUID],
    valid_turn_revs: dict[uuid.UUID, int],
) -> list[StoryV3MemoryRow]:
    rows = (
        await tdb.scalars(
            select(StoryV3MemoryRow)
            .where(
                StoryV3MemoryRow.session_id == session_id,
                StoryV3MemoryRow.branch_id.in_(branch_ids),
                StoryV3MemoryRow.is_active.is_(True),
            )
            .order_by(StoryV3MemoryRow.seq_no, StoryV3MemoryRow.created_at)
        )
    ).all()
    return [
        r
        for r in rows
        if r.source_turn_id is None
        or valid_turn_revs.get(r.source_turn_id) == r.source_turn_revision
    ]


async def sync_turn_memory_tables(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_ids: list[uuid.UUID],
    valid_turn_revs: dict[uuid.UUID, int],
    turn_id: uuid.UUID,
    turn_revision: int,
    turn_index: int,
    raw_content: str,
    stat_data: dict[str, Any] | None = None,
    visibility_scope: list[str] | None = None,
    hot_limit: int = DEFAULT_HOT_LONG_LIMIT,
    era_batch_size: int = DEFAULT_ERA_BATCH_SIZE,
) -> dict[str, Any]:
    """Parse ST short/long memory tables from a completed turn and maintain Hot/Warm/Cold tiers.

    Key guarantees:
      - Lossless short->long compression: when short-term rows clear/shrink and a new long-term row
        arrives, old short-term rows are linked via `folded_into_row_id` instead of being discarded!
      - Never overwrites `user_edited=True` rows.
      - Automatically marks older LTM rows beyond `hot_limit` as `is_archived_cold=True` and rolls
        every `era_batch_size` cold rows into a Warm Era Index line.
    """
    parsed = parse_st_memory_tables(raw_content, stat_data)
    if not parsed.has_memory_section:
        return {"synced": False, "new_row_ids": [], "folded_short_count": 0, "total_long": 0}

    vis = list(visibility_scope or ["public"])
    existing = await _load_branch_rows(
        tdb, session_id=session_id, branch_ids=branch_ids, valid_turn_revs=valid_turn_revs
    )
    existing_long = [r for r in existing if r.tier == "long"]
    existing_short_unfolded = [r for r in existing if r.tier == "short" and r.folded_into_row_id is None]

    existing_long_norms = {_norm(r.summary_text): r for r in existing_long}
    existing_short_norms = {_norm(r.summary_text): r for r in existing_short_unfolded}

    next_long_seq = max((r.seq_no for r in existing_long), default=0) + 1
    next_short_seq = max((r.seq_no for r in existing_short_unfolded), default=0) + 1

    new_long_rows: list[StoryV3MemoryRow] = []
    new_short_rows: list[StoryV3MemoryRow] = []

    # 1. Append truly new long-term rows (never duplicating old rows that AI copy-pasted!)
    for item in parsed.long_rows:
        nkey = _norm(item.summary_text)
        if not nkey or nkey in existing_long_norms:
            continue
        row = StoryV3MemoryRow(
            session_id=session_id,
            branch_id=branch_id,
            source_turn_id=turn_id,
            source_turn_revision=turn_revision,
            source_turn_index=turn_index,
            tier="long",
            seq_no=next_long_seq,
            table_name=item.table_name,
            turn_range=item.turn_range or f"第{turn_index}轮归档",
            summary_text=item.summary_text,
            raw_row_json=item.raw_row,
            entities_json=item.entities,
            visibility_scope_json=vis,
            is_archived_cold=False,
            user_edited=False,
            is_active=True,
        )
        tdb.add(row)
        new_long_rows.append(row)
        existing_long.append(row)
        existing_long_norms[nkey] = row
        next_long_seq += 1

    await tdb.flush()

    # 2. Lossless short->long folding detection!
    #    If a new long-term row was created AND short-term table shrank/cleared (or delta signaled LTM fold),
    #    attach previously active short-term rows to the new LTM row via `folded_into_row_id`!
    folded_count = 0
    if new_long_rows and existing_short_unfolded:
        parsed_short_norms = {_norm(x.summary_text) for x in parsed.short_rows}
        shrank_or_cleared = (
            parsed.is_incremental_delta
            or len(parsed.short_rows) == 0
            or len(parsed.short_rows) < len(existing_short_unfolded)
        )
        if shrank_or_cleared:
            parent_ltm = new_long_rows[-1]
            # Inherit tightest visibility if any folded short row was private, or keep public if all public
            folded_scopes: list[str] = []
            has_private_child = False
            for srow in existing_short_unfolded:
                if _norm(srow.summary_text) in parsed_short_norms:
                    continue
                if srow.branch_id == branch_id:
                    srow.folded_into_row_id = parent_ltm.id
                    folded_count += 1
                s_vis = srow.visibility_scope_json or ["public"]
                if "public" not in s_vis:
                    has_private_child = True
                    for k in s_vis:
                        if k not in folded_scopes:
                            folded_scopes.append(k)
            if has_private_child and folded_scopes and parent_ltm.visibility_scope_json == ["public"]:
                parent_ltm.visibility_scope_json = folded_scopes
            next_short_seq = 1

    # 3. Append newly added short-term rows
    for item in parsed.short_rows:
        nkey = _norm(item.summary_text)
        if not nkey or nkey in existing_short_norms:
            continue
        row = StoryV3MemoryRow(
            session_id=session_id,
            branch_id=branch_id,
            source_turn_id=turn_id,
            source_turn_revision=turn_revision,
            source_turn_index=turn_index,
            tier="short",
            seq_no=next_short_seq,
            table_name=item.table_name,
            turn_range=item.turn_range or f"第{turn_index}轮",
            summary_text=item.summary_text,
            raw_row_json=item.raw_row,
            entities_json=item.entities,
            visibility_scope_json=vis,
            is_archived_cold=False,
            user_edited=False,
            is_active=True,
        )
        tdb.add(row)
        new_short_rows.append(row)
        existing_short_norms[nkey] = row
        next_short_seq += 1

    # 4. Update Hot / Cold boundary on Long-Term rows (keep latest `hot_limit` hot, archive older to cold)
    existing_long.sort(key=lambda r: (r.seq_no, r.source_turn_index))
    cold_cutoff = max(0, len(existing_long) - hot_limit)
    cold_rows: list[StoryV3MemoryRow] = []
    for idx, lrow in enumerate(existing_long):
        should_be_cold = idx < cold_cutoff
        if lrow.branch_id == branch_id:
            lrow.is_archived_cold = should_be_cold
        if should_be_cold:
            cold_rows.append(lrow)

    # 5. Roll every `era_batch_size` cold rows into a Warm Era Index (O(1) chronological backbone!)
    await _ensure_warm_era_indices(
        tdb,
        session_id=session_id,
        branch_id=branch_id,
        cold_rows=cold_rows,
        era_batch_size=era_batch_size,
    )

    await tdb.flush()
    return {
        "synced": True,
        "new_row_ids": [str(r.id) for r in (*new_long_rows, *new_short_rows)],
        "new_long_count": len(new_long_rows),
        "new_short_count": len(new_short_rows),
        "folded_short_count": folded_count,
        "total_long": len(existing_long),
        "cold_long_count": len(cold_rows),
        "recommend_managed_delta": len(existing_long) >= MANAGED_DELTA_RECOMMEND_THRESHOLD,
    }


async def _ensure_warm_era_indices(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    cold_rows: list[StoryV3MemoryRow],
    era_batch_size: int = DEFAULT_ERA_BATCH_SIZE,
) -> None:
    if not cold_rows:
        return
    existing_eras = (
        await tdb.scalars(
            select(StoryV3EraIndex)
            .where(
                StoryV3EraIndex.session_id == session_id,
                StoryV3EraIndex.branch_id == branch_id,
                StoryV3EraIndex.is_active.is_(True),
            )
            .order_by(StoryV3EraIndex.start_seq)
        )
    ).all()
    covered_end = max((e.end_seq for e in existing_eras), default=0)

    uncovered = [r for r in cold_rows if r.seq_no > covered_end]
    # Emit an era index whenever we have at least `era_batch_size` uncovered cold rows,
    # OR if there are any cold rows not yet indexed so the chronological index has zero gaps.
    idx = 0
    while idx < len(uncovered):
        chunk = uncovered[idx : idx + era_batch_size]
        if len(chunk) < era_batch_size and existing_eras:
            # Update the latest open era if it has room, otherwise create a compact tail era
            break
        start_seq = chunk[0].seq_no
        end_seq = chunk[-1].seq_no
        era_num = len(existing_eras) + 1
        # Build ultra-compact deterministic era index line (~40-80 chars per batch)
        snippets = [r.summary_text[:28].rstrip("，。；; ") for r in chunk]
        vis_union: list[str] = []
        any_private = False
        for r in chunk:
            sc = r.visibility_scope_json or ["public"]
            if "public" not in sc:
                any_private = True
                for name in sc:
                    if name not in vis_union:
                        vis_union.append(name)
        era_vis = vis_union if (any_private and vis_union) else ["public"]
        era = StoryV3EraIndex(
            session_id=session_id,
            branch_id=branch_id,
            start_seq=start_seq,
            end_seq=end_seq,
            era_title=f"卷{era_num}（长期记忆 #{start_seq}-#{end_seq}）",
            index_text="；".join(snippets)[:220],
            row_ids_json=[str(r.id) for r in chunk],
            visibility_scope_json=era_vis,
            is_active=True,
        )
        tdb.add(era)
        existing_eras.append(era)
        idx += era_batch_size


async def apply_wal_epistemic_delta(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    turn_id: uuid.UUID,
    turn_revision: int,
    turn_index: int,
    location_name: str = "",
    present_cast: list[str] | None = None,
    visibility_scope: list[str] | None = None,
    private_placeholder: str = "",
    world_deltas: list[dict[str, Any]] | None = None,
    actor_deltas: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Commit semantic WAL updates (zero regex!) into `xingmeng_theater_v3` Story Core V3 ledger.

    - Records `StoryV3TurnEpistemic` for deterministic private-turn folding.
    - Propagates `visibility_scope` onto any `StoryV3MemoryRow` created on this turn so private
      conversations never leak through the ST memory table.
    - Delta-upserts `StoryV3WorldLedger` with append-only `immutable_anchors_json`.
    - Delta-upserts `StoryV3ActorBelief` with immutable `first_record_json`.
    """
    cast = [str(x).strip() for x in (present_cast or []) if str(x).strip()]
    vis = [str(x).strip() for x in (visibility_scope or ["public"]) if str(x).strip()] or ["public"]

    # 1. Upsert Turn Epistemic record
    existing_ep = await tdb.scalar(
        select(StoryV3TurnEpistemic).where(
            StoryV3TurnEpistemic.session_id == session_id,
            StoryV3TurnEpistemic.branch_id == branch_id,
            StoryV3TurnEpistemic.turn_id == turn_id,
            StoryV3TurnEpistemic.turn_revision == turn_revision,
        )
    )
    if existing_ep is None:
        tdb.add(
            StoryV3TurnEpistemic(
                session_id=session_id,
                branch_id=branch_id,
                turn_id=turn_id,
                turn_revision=turn_revision,
                turn_index=turn_index,
                location_name=location_name[:120],
                present_cast_json=cast,
                visibility_scope_json=vis,
                private_placeholder=private_placeholder[:240]
                or (f"玩家与{'、'.join(cast)}私下交谈" if cast else "玩家私下行动"),
                is_active=True,
            )
        )
    else:
        existing_ep.location_name = location_name[:120] or existing_ep.location_name
        existing_ep.present_cast_json = cast or existing_ep.present_cast_json
        existing_ep.visibility_scope_json = vis
        if private_placeholder:
            existing_ep.private_placeholder = private_placeholder[:240]
        existing_ep.is_active = True

    # 2. Propagate non-public visibility_scope to this turn's ST memory rows (anti-leak!)
    if "public" not in vis:
        turn_mem_rows = (
            await tdb.scalars(
                select(StoryV3MemoryRow).where(
                    StoryV3MemoryRow.session_id == session_id,
                    StoryV3MemoryRow.branch_id == branch_id,
                    StoryV3MemoryRow.source_turn_id == turn_id,
                    StoryV3MemoryRow.source_turn_revision == turn_revision,
                    StoryV3MemoryRow.is_active.is_(True),
                )
            )
        ).all()
        for mr in turn_mem_rows:
            if not mr.user_edited:
                mr.visibility_scope_json = vis

    # 3. Delta-upsert World & Immutable Anchors Ledger (NEVER drop existing entities or overwrite first anchors!)
    world_updated = 0
    for wd in world_deltas or []:
        name = str(wd.get("entity_name") or wd.get("name") or "").strip()
        if not name:
            continue
        key = str(wd.get("entity_key") or _norm(name))[:120]
        row = await tdb.scalar(
            select(StoryV3WorldLedger).where(
                StoryV3WorldLedger.session_id == session_id,
                StoryV3WorldLedger.branch_id == branch_id,
                StoryV3WorldLedger.entity_key == key,
                StoryV3WorldLedger.is_active.is_(True),
            )
        )
        if row is None:
            row = StoryV3WorldLedger(
                session_id=session_id,
                branch_id=branch_id,
                entity_key=key,
                entity_name=name[:120],
                entity_type=str(wd.get("entity_type") or "object")[:32],
                location=str(wd.get("location") or location_name)[:120],
                public_facts_json=[],
                hidden_facts_json=[],
                immutable_anchors_json=[],
                source_turn_id=turn_id,
                source_turn_revision=turn_revision,
                is_active=True,
            )
            tdb.add(row)

        if wd.get("location"):
            row.location = str(wd["location"])[:120]

        pub = list(row.public_facts_json or [])
        for f in wd.get("public_facts") or []:
            fs = str(f).strip()
            if fs and fs not in pub:
                pub.append(fs)
        row.public_facts_json = pub

        hid = list(row.hidden_facts_json or [])
        existing_hid_texts = {str(h.get("fact") or "") for h in hid if isinstance(h, dict)}
        for h in wd.get("hidden_facts") or []:
            if isinstance(h, str):
                h_obj = {"fact": h.strip(), "knowers": vis}
            elif isinstance(h, dict):
                h_obj = {
                    "fact": str(h.get("fact") or "").strip(),
                    "knowers": list(h.get("knowers") or vis),
                }
            else:
                continue
            if h_obj["fact"] and h_obj["fact"] not in existing_hid_texts:
                hid.append(h_obj)
                existing_hid_texts.add(h_obj["fact"])
        row.hidden_facts_json = hid

        # Append-only immutable anchors (exact codes, numbers, promises — NEVER overwritten!)
        anchors = list(row.immutable_anchors_json or [])
        existing_anchor_texts = {str(a.get("fact") or "") for a in anchors if isinstance(a, dict)}
        for a in wd.get("immutable_anchors") or []:
            if isinstance(a, str):
                a_obj = {"fact": a.strip(), "first_turn": turn_index, "knowers": vis}
            elif isinstance(a, dict):
                a_obj = {
                    "fact": str(a.get("fact") or "").strip(),
                    "first_turn": int(a.get("first_turn") or turn_index),
                    "knowers": list(a.get("knowers") or vis),
                }
            else:
                continue
            if a_obj["fact"] and a_obj["fact"] not in existing_anchor_texts:
                anchors.append(a_obj)
                existing_anchor_texts.add(a_obj["fact"])
        row.immutable_anchors_json = anchors
        row.source_turn_id = turn_id
        row.source_turn_revision = turn_revision
        world_updated += 1

    # 4. Delta-upsert Per-Actor Belief Ledger (immutable `first_record_json`!)
    actor_updated = 0
    for ad in actor_deltas or []:
        aname = str(ad.get("actor_name") or ad.get("name") or "").strip()
        if not aname:
            continue
        arow = await tdb.scalar(
            select(StoryV3ActorBelief).where(
                StoryV3ActorBelief.session_id == session_id,
                StoryV3ActorBelief.branch_id == branch_id,
                StoryV3ActorBelief.actor_name == aname,
                StoryV3ActorBelief.is_active.is_(True),
            )
        )
        if arow is None:
            arow = StoryV3ActorBelief(
                session_id=session_id,
                branch_id=branch_id,
                actor_name=aname[:80],
                current_location=str(ad.get("location") or location_name)[:120],
                known_facts_json=[],
                first_record_json={},
                pending_commitments_json=[],
                source_turn_id=turn_id,
                source_turn_revision=turn_revision,
                is_active=True,
            )
            tdb.add(arow)

        if ad.get("location"):
            arow.current_location = str(ad["location"])[:120]

        known = list(arow.known_facts_json or [])
        for kf in ad.get("known_facts") or []:
            kfs = str(kf).strip()
            if kfs and kfs not in known:
                known.append(kfs)
        arow.known_facts_json = known

        # Immutable `first_record_json`: once a key's earliest record is stored, NEVER overwrite it!
        fr = dict(arow.first_record_json or {})
        for fk, fv in (ad.get("first_record") or {}).items():
            fks = str(fk).strip()
            if fks and fks not in fr and fv not in (None, ""):
                fr[fks] = {"value": str(fv), "turn_index": turn_index}
        arow.first_record_json = fr

        comms = list(arow.pending_commitments_json or [])
        for cm in ad.get("pending_commitments") or []:
            cms = str(cm).strip()
            if cms and cms not in comms:
                comms.append(cms)
        arow.pending_commitments_json = comms
        arow.source_turn_id = turn_id
        arow.source_turn_revision = turn_revision
        actor_updated += 1

    await tdb.flush()
    return {"world_updated": world_updated, "actor_updated": actor_updated}


async def invalidate_story_v3_from_turns(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    turn_ids: list[uuid.UUID],
    from_turn_index: int | None = None,
    is_delete: bool = False,
) -> dict[str, int]:
    """Cleanly invalidate Story V3 ledger & memory rows on turn rewrite or deletion.

    - Preserves `user_edited=True` rows on rewrite (removes on delete).
    - Un-folds any short-term rows that had been folded into an invalidated long-term row!
    """
    if not turn_ids:
        return {"rows_deactivated": 0, "short_unfolded": 0, "epistemics_deactivated": 0}

    rows = (
        await tdb.scalars(
            select(StoryV3MemoryRow).where(
                StoryV3MemoryRow.session_id == session_id,
                StoryV3MemoryRow.branch_id == branch_id,
                StoryV3MemoryRow.source_turn_id.in_(turn_ids),
                StoryV3MemoryRow.is_active.is_(True),
            )
        )
    ).all()
    deactivated_ltm_ids: list[uuid.UUID] = []
    rows_deactivated = 0
    for r in rows:
        if r.user_edited and not is_delete:
            continue
        r.is_active = False
        rows_deactivated += 1
        if r.tier == "long":
            deactivated_ltm_ids.append(r.id)

    short_unfolded = 0
    if deactivated_ltm_ids:
        folded_children = (
            await tdb.scalars(
                select(StoryV3MemoryRow).where(
                    StoryV3MemoryRow.session_id == session_id,
                    StoryV3MemoryRow.branch_id == branch_id,
                    StoryV3MemoryRow.folded_into_row_id.in_(deactivated_ltm_ids),
                    StoryV3MemoryRow.is_active.is_(True),
                )
            )
        ).all()
        for child in folded_children:
            child.folded_into_row_id = None
            short_unfolded += 1

    eps = (
        await tdb.scalars(
            select(StoryV3TurnEpistemic).where(
                StoryV3TurnEpistemic.session_id == session_id,
                StoryV3TurnEpistemic.branch_id == branch_id,
                StoryV3TurnEpistemic.turn_id.in_(turn_ids),
                StoryV3TurnEpistemic.is_active.is_(True),
            )
        )
    ).all()
    for ep in eps:
        ep.is_active = False

    if from_turn_index is not None:
        epochs = (
            await tdb.scalars(
                select(StoryV3EpochSummary).where(
                    StoryV3EpochSummary.session_id == session_id,
                    StoryV3EpochSummary.branch_id == branch_id,
                    StoryV3EpochSummary.end_turn_index >= from_turn_index,
                    StoryV3EpochSummary.is_active.is_(True),
                )
            )
        ).all()
        for e in epochs:
            e.is_active = False

    await tdb.flush()
    return {
        "rows_deactivated": rows_deactivated,
        "short_unfolded": short_unfolded,
        "epistemics_deactivated": len(eps),
    }


async def retrieve_story_v3_context_bundle(
    tdb: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_ids: list[uuid.UUID],
    valid_turn_revs: dict[uuid.UUID, int],
    user_input: str,
    window_first_turn_index: int = 0,
    present_cast: list[str] | None = None,
    hot_limit: int = DEFAULT_HOT_LONG_LIMIT,
    max_cold_recall: int = 4,
    max_drilldown_short: int = 4,
) -> StoryV3ContextBundle:
    """Assemble visibility-safe Hot/Warm/Cold memory, JIT anchors, and Epistemic Boundary Card."""
    bundle = StoryV3ContextBundle()

    # Load turn epistemics (for deterministic private-turn folding — zero regex!)
    ep_rows = (
        await tdb.scalars(
            select(StoryV3TurnEpistemic)
            .where(
                StoryV3TurnEpistemic.session_id == session_id,
                StoryV3TurnEpistemic.branch_id.in_(branch_ids),
                StoryV3TurnEpistemic.is_active.is_(True),
            )
            .order_by(StoryV3TurnEpistemic.turn_index)
        )
    ).all()
    for ep in ep_rows:
        if valid_turn_revs.get(ep.turn_id) == ep.turn_revision:
            bundle.turn_epistemics[ep.turn_id] = ep

    # Determine current active cast (explicitly passed or inferred from latest epistemic record)
    eff_cast = list(present_cast or [])
    if not eff_cast and ep_rows:
        latest_valid = [ep for ep in ep_rows if valid_turn_revs.get(ep.turn_id) == ep.turn_revision]
        if latest_valid:
            eff_cast = list(latest_valid[-1].present_cast_json or [])
    solo_actor = eff_cast[0] if len(eff_cast) == 1 else None

    # 1. Load Hot / Cold memory rows
    all_rows = await _load_branch_rows(
        tdb, session_id=session_id, branch_ids=branch_ids, valid_turn_revs=valid_turn_revs
    )
    long_rows = [r for r in all_rows if r.tier == "long"]
    short_unfolded = [r for r in all_rows if r.tier == "short" and r.folded_into_row_id is None]
    short_folded = [r for r in all_rows if r.tier == "short" and r.folded_into_row_id is not None]

    bundle.total_long_count = len(long_rows)
    bundle.recommend_managed_delta = len(long_rows) >= MANAGED_DELTA_RECOMMEND_THRESHOLD

    long_rows.sort(key=lambda r: (r.seq_no, r.source_turn_index))
    hot_slice = long_rows[-hot_limit:] if hot_limit > 0 else []
    cold_slice = long_rows[:-hot_limit] if len(long_rows) > hot_limit else []

    bundle.hot_long_rows = [r for r in hot_slice if _is_visible_to(r.visibility_scope_json, solo_actor)]
    bundle.active_short_rows = [r for r in short_unfolded if _is_visible_to(r.visibility_scope_json, solo_actor)]

    # 2. Load Warm Era Indices (bounded chronological spine)
    eras = (
        await tdb.scalars(
            select(StoryV3EraIndex)
            .where(
                StoryV3EraIndex.session_id == session_id,
                StoryV3EraIndex.branch_id.in_(branch_ids),
                StoryV3EraIndex.is_active.is_(True),
            )
            .order_by(StoryV3EraIndex.start_seq)
        )
    ).all()
    bundle.warm_eras = [e for e in eras if _is_visible_to(e.visibility_scope_json, solo_actor)]

    # 3. Load Epoch Summaries strictly older than Layer 3 window
    epochs = (
        await tdb.scalars(
            select(StoryV3EpochSummary)
            .where(
                StoryV3EpochSummary.session_id == session_id,
                StoryV3EpochSummary.branch_id.in_(branch_ids),
                StoryV3EpochSummary.is_active.is_(True),
            )
            .order_by(StoryV3EpochSummary.start_turn_index)
        )
    ).all()
    bundle.epoch_summaries = [
        e
        for e in epochs
        if e.end_turn_index < window_first_turn_index and _is_visible_to(e.visibility_scope_json, solo_actor)
    ]

    # 4. JIT Cold Recall + Lossless Drill-Down into Folded Short-Term Rows!
    terms = _extract_query_terms(user_input)
    scored_cold: list[tuple[float, StoryV3MemoryRow]] = []
    for crow in cold_slice:
        if not _is_visible_to(crow.visibility_scope_json, solo_actor):
            continue
        sc = _score_cold_text(crow.summary_text, crow.entities_json, user_input, terms)
        if sc > 0.0:
            scored_cold.append((sc, crow))
    scored_cold.sort(key=lambda pair: (-pair[0], -pair[1].seq_no))
    bundle.jit_cold_rows = [r for _, r in scored_cold[:max_cold_recall]]

    # Drill-down into folded short-term rows (both direct keyword hits AND children of recalled cold LTM rows!)
    recalled_ltm_ids = {r.id for r in bundle.jit_cold_rows}
    scored_short: list[tuple[float, StoryV3MemoryRow]] = []
    for srow in short_folded:
        if not _is_visible_to(srow.visibility_scope_json, solo_actor):
            continue
        sc = _score_cold_text(srow.summary_text, srow.entities_json, user_input, terms)
        if srow.folded_into_row_id in recalled_ltm_ids:
            sc += 1.5
        if sc >= 1.5:
            scored_short.append((sc, srow))
    scored_short.sort(key=lambda pair: (-pair[0], -pair[1].source_turn_index))
    bundle.jit_drilldown_short_rows = [r for _, r in scored_short[:max_drilldown_short]]

    # 5. JIT World Ledger + Immutable Anchors + Epistemic Boundary Card
    world_rows = (
        await tdb.scalars(
            select(StoryV3WorldLedger).where(
                StoryV3WorldLedger.session_id == session_id,
                StoryV3WorldLedger.branch_id.in_(branch_ids),
                StoryV3WorldLedger.is_active.is_(True),
            )
        )
    ).all()
    actor_rows = (
        await tdb.scalars(
            select(StoryV3ActorBelief).where(
                StoryV3ActorBelief.session_id == session_id,
                StoryV3ActorBelief.branch_id.in_(branch_ids),
                StoryV3ActorBelief.is_active.is_(True),
            )
        )
    ).all()
    actor_by_name = {a.actor_name: a for a in actor_rows}

    # Collect private secrets per present actor & JIT matching immutable anchors
    unknown_by_actor: dict[str, list[str]] = {name: [] for name in eff_cast}
    for w in world_rows:
        w_text = " ".join([w.entity_name, w.location, *(w.public_facts_json or [])])
        ent_hit = (w.entity_name in user_input) or (_score_cold_text(w_text, [w.entity_name], user_input, terms) >= 1.8)

        # Check immutable anchors (exact codes/numbers/promises)
        for anc in w.immutable_anchors_json or []:
            if not isinstance(anc, dict):
                continue
            afact = str(anc.get("fact") or "").strip()
            aknowers = list(anc.get("knowers") or ["public"])
            if not afact:
                continue
            if ent_hit or _score_cold_text(afact, [w.entity_name], user_input, terms) >= 1.8:
                if _is_visible_to(aknowers, solo_actor):
                    bundle.jit_world_anchors.append(
                        {
                            "entity": w.entity_name,
                            "location": w.location,
                            "fact": afact,
                            "first_turn": anc.get("first_turn"),
                            "knowers": aknowers,
                        }
                    )
            if "public" not in aknowers:
                for present_name in eff_cast:
                    if present_name not in aknowers and afact not in unknown_by_actor[present_name]:
                        unknown_by_actor[present_name].append(afact)

        for hf in w.hidden_facts_json or []:
            if not isinstance(hf, dict):
                continue
            hfact = str(hf.get("fact") or "").strip()
            hknowers = list(hf.get("knowers") or [])
            if hfact and "public" not in hknowers:
                for present_name in eff_cast:
                    if present_name not in hknowers and hfact not in unknown_by_actor[present_name]:
                        unknown_by_actor[present_name].append(hfact)

    # Detect high-sensitivity multi-actor secret asymmetry (for optional Blind Intent mode)
    if solo_actor and unknown_by_actor.get(solo_actor):
        bundle.solo_hidden_secrets = list(unknown_by_actor[solo_actor])
        # Defense-in-depth: if an ST card reworded a private clue inside a later public `<tantei_notes>`,
        # strip any memory row containing those hidden secret tokens from solo_actor's prompt bundle!
        sec_tokens: set[str] = set()
        for sec in bundle.solo_hidden_secrets:
            if len(sec) >= 4:
                sec_tokens.add(sec)
            for tok in re.findall(r"[A-Za-z0-9#-]{3,}", sec):
                sec_tokens.add(tok)
        if sec_tokens:
            def _clean_row_list(rlist: list[StoryV3MemoryRow]) -> list[StoryV3MemoryRow]:
                return [r for r in rlist if not any(t in (r.summary_text or "") for t in sec_tokens)]

            bundle.hot_long_rows = _clean_row_list(bundle.hot_long_rows)
            bundle.active_short_rows = _clean_row_list(bundle.active_short_rows)
            bundle.jit_cold_rows = _clean_row_list(bundle.jit_cold_rows)
            bundle.jit_drilldown_short_rows = _clean_row_list(bundle.jit_drilldown_short_rows)
    actors_with_blindspots = [name for name, secrets in unknown_by_actor.items() if secrets]
    if len(eff_cast) >= 2 and actors_with_blindspots:
        bundle.multi_actor_secret_risk = True
        bundle.secret_relevant_actors = actors_with_blindspots

    # Build compact Epistemic Boundary Card for Layer 4
    card_lines: list[str] = []
    if eff_cast:
        card_lines.append(f"当前在场角色：{'、'.join(eff_cast)}")
        for name in eff_cast:
            ab = actor_by_name.get(name)
            known_str = "；".join((ab.known_facts_json or [])[-4:]) if ab else ""
            fr_items = (
                [f"{k}={v.get('value')}" for k, v in (ab.first_record_json or {}).items() if isinstance(v, dict)]
                if ab
                else []
            )
            unk = unknown_by_actor.get(name) or []
            parts: list[str] = []
            if known_str:
                parts.append(f"已知：{known_str}")
            if fr_items:
                parts.append(f"最早亲历记录：{', '.join(fr_items[:4])}")
            if unk:
                if solo_actor:
                    # Physical isolation: in solo scenes, NEVER print secret payloads into the prompt
                    # ("pink elephant" anti-leak rule) — the secrets are already physically absent!
                    parts.append("【认知边界】该角色不了解其未亲历的私下谈话或隐藏情报，严禁臆测编造")
                else:
                    parts.append(f"【明确不知晓，严禁提及或暗示】：{'；'.join(unk[:5])}")
            if parts:
                card_lines.append(f"- {name} | " + " | ".join(parts))
    if card_lines:
        bundle.epistemic_boundary_card = "【本轮在场与认知边界】\n" + "\n".join(card_lines)

    return bundle


# Optional strict-mode helper: Blind Intent drafts for co-present actors with asymmetric secrets
BlindIntentCaller = Callable[[str, list[dict[str, str]]], Awaitable[str]]


async def run_blind_intent_drafts(
    *,
    actors: list[str],
    actor_beliefs: dict[str, StoryV3ActorBelief],
    public_context: str,
    user_input: str,
    caller: BlindIntentCaller,
) -> dict[str, str]:
    """Generate short isolated cognitive drafts per actor (each actor ONLY sees their own ledger + public context).

    The single main streaming narrator then weaves these drafts into one cohesive ST-compatible prose reply.
    """

    async def _one(name: str) -> tuple[str, str]:
        belief = actor_beliefs.get(name)
        known = "；".join((belief.known_facts_json or [])[-8:]) if belief else "无额外私密记忆"
        fr = json.dumps(belief.first_record_json or {}, ensure_ascii=False) if belief else "{}"
        msgs = [
            {
                "role": "system",
                "content": (
                    f"你是角色「{name}」的独立认知草案器。你只能基于【公开场景】和【{name}本人已知事实】"
                    f"给出不超过100字的真实心理反应与发言意图。绝对禁止编造未出现在你已知事实里的情报。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"【公开场景】\n{public_context}\n\n"
                    f"【{name}本人已知事实】\n{known}\n最早记录：{fr}\n\n"
                    f"【玩家本轮输入】\n{user_input}\n\n"
                    f"请用100字以内写出{name}此刻的真实认知、不知情之处和发言意图："
                ),
            },
        ]
        draft = await caller(name, msgs)
        return name, (draft or "").strip()[:240]

    results = await asyncio.gather(*(_one(a) for a in actors))
    return {name: txt for name, txt in results if txt}
