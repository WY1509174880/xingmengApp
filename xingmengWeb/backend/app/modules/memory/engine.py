from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    MemoryFact,
    MemoryRelation,
    MemoryStateSnapshot,
    MemorySummary,
    MemoryThread,
    StoryBranch,
    StoryTurn,
)


@dataclass
class BranchMemoryBundle:
    l1_states: list[MemoryStateSnapshot] = field(default_factory=list)
    l2_recalled_facts: list[MemoryFact] = field(default_factory=list)
    l2_private_secrets: list[str] = field(default_factory=list)
    l3_threads: list[MemoryThread] = field(default_factory=list)
    l4_summaries: list[MemorySummary] = field(default_factory=list)
    relations: list[MemoryRelation] = field(default_factory=list)


async def get_branch_turn_chain(
    db: AsyncSession,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> list[StoryTurn]:
    """Walk branch ancestry (copy-on-read tree) to return ordered turns from root to branch head."""
    branch = await db.get(StoryBranch, branch_id)
    if branch is None or branch.session_id != session_id or branch.head_turn_id is None:
        return []

    all_turns = (
        await db.scalars(select(StoryTurn).where(StoryTurn.session_id == session_id))
    ).all()
    by_id = {t.id: t for t in all_turns}

    chain: list[StoryTurn] = []
    visited: set[uuid.UUID] = set()
    cur_id: uuid.UUID | None = branch.head_turn_id
    while cur_id is not None and cur_id not in visited:
        visited.add(cur_id)
        node = by_id.get(cur_id)
        if node is None:
            break
        if not node.is_deleted:
            chain.append(node)
        cur_id = node.parent_turn_id
    chain.reverse()
    return chain


async def get_branch_turn_page(
    db: AsyncSession,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    limit: int = 36,
    before_turn_id: uuid.UUID | None = None,
    ancestors: list[uuid.UUID] | None = None,
) -> tuple[list[StoryTurn], int, int, bool, uuid.UUID | None]:
    """Cursor-paginated branch turns without loading raw_content blobs for unrequested history.

    Returns (turns_in_chronological_order, total_count, total_tokens, has_more, next_before_turn_id).
    """
    branch = await db.get(StoryBranch, branch_id)
    if branch is None or branch.session_id != session_id or branch.head_turn_id is None:
        return [], 0, 0, False, None

    meta_rows = (
        await db.execute(
            select(
                StoryTurn.id,
                StoryTurn.parent_turn_id,
                StoryTurn.is_deleted,
                StoryTurn.token_count,
            ).where(StoryTurn.session_id == session_id)
        )
    ).all()
    by_id = {row.id: row for row in meta_rows}

    ordered_ids: list[uuid.UUID] = []
    total_tokens = 0
    visited: set[uuid.UUID] = set()
    cur_id: uuid.UUID | None = branch.head_turn_id
    while cur_id is not None and cur_id not in visited:
        visited.add(cur_id)
        node = by_id.get(cur_id)
        if node is None:
            break
        if not node.is_deleted:
            ordered_ids.append(node.id)
            total_tokens += int(node.token_count or 0)
        cur_id = node.parent_turn_id
    ordered_ids.reverse()

    total_count = len(ordered_ids)
    if total_count == 0:
        return [], 0, 0, False, None

    end_idx = total_count
    if before_turn_id is not None:
        try:
            end_idx = ordered_ids.index(before_turn_id)
        except ValueError:
            return [], total_count, total_tokens, False, None

    start_idx = max(0, end_idx - limit)
    if ancestors is not None:
        ancestors.extend(ordered_ids[:start_idx])
    page_ids = ordered_ids[start_idx:end_idx]
    has_more = start_idx > 0
    next_before = page_ids[0] if (has_more and page_ids) else None

    if not page_ids:
        return [], total_count, total_tokens, False, None

    rows = (await db.scalars(select(StoryTurn).where(StoryTurn.id.in_(page_ids)))).all()
    row_map = {r.id: r for r in rows}
    page_turns = [row_map[tid] for tid in page_ids if tid in row_map]
    return page_turns, total_count, total_tokens, has_more, next_before


async def get_branch_ancestry_ids(
    db: AsyncSession,
    branch_id: uuid.UUID,
) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    cur: uuid.UUID | None = branch_id
    while cur is not None and cur not in seen:
        seen.add(cur)
        ids.append(cur)
        b = await db.get(StoryBranch, cur)
        cur = b.parent_branch_id if b else None
    return ids


def _score_fact(
    fact: MemoryFact,
    query_text: str,
    current_turn_index: int,
    open_thread_entities: set[str],
    query_embedding: list[float] | None = None,
) -> float:
    match_score = 0.0
    for ent in fact.entities:
        if ent and ent in query_text:
            match_score += 2.0
    if fact.location and fact.location in query_text:
        match_score += 1.5
    # Lightweight character-ngram overlap (BM25 proxy for Chinese/English)
    overlap = sum(1 for tok in _extract_keywords(fact.text) if tok in query_text)
    match_score += min(3.0, overlap * 0.6)

    if query_embedding and fact.embedding and len(query_embedding) == len(fact.embedding):
        dot = sum(a * b for a, b in zip(query_embedding, fact.embedding, strict=False))
        na = math.sqrt(sum(a * a for a in query_embedding)) or 1.0
        nb = math.sqrt(sum(b * b for b in fact.embedding)) or 1.0
        match_score += max(0.0, dot / (na * nb)) * 3.0

    importance_score = float(fact.importance) * 0.9
    thread_link = 1.2 if any(e in open_thread_entities for e in fact.entities) else 0.0

    cooldown = 0.0
    if fact.last_injected_turn is not None:
        gap = max(0, current_turn_index - fact.last_injected_turn)
        if gap <= 2:
            cooldown = 1.8 - gap * 0.5

    return match_score + importance_score + thread_link - cooldown


def _extract_keywords(text: str) -> list[str]:
    clean = "".join(ch if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum()) else " " for ch in text)
    tokens: list[str] = []
    for part in clean.split():
        if len(part) >= 2:
            tokens.append(part)
            if len(part) >= 4:
                tokens.append(part[:2])
                tokens.append(part[-2:])
    return tokens[:12]


def _normalize_mem_text(text: str) -> str:
    return "".join(
        ch.lower()
        for ch in text
        if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum())
    )


def _text_similarity(a: str, b: str) -> float:
    na = _normalize_mem_text(a)
    nb = _normalize_mem_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 6 and shorter in longer:
        return max(0.85, len(shorter) / len(longer))
    if len(na) < 2 or len(nb) < 2:
        return 0.0
    ba = {na[i : i + 2] for i in range(len(na) - 1)}
    bb = {nb[i : i + 2] for i in range(len(nb) - 1)}
    union = ba | bb
    return (len(ba & bb) / len(union)) if union else 0.0


def _is_near_duplicate(candidate: str, existing: list[str], threshold: float = 0.72) -> bool:
    return any(_text_similarity(candidate, old) >= threshold for old in existing)


def _audience(values, *, private=False):
    names = list(dict.fromkeys(str(k).strip() for k in values if isinstance(k, str) and k.strip())) if isinstance(values, list) else []
    if not names:
        return ["player"] if private else ["public"]
    return names


def _project_audiences(facts):
    grouped = {}
    for fact in facts:
        key = ("extracted", fact.text.strip()) if fact.source == "extracted" else ("id", fact.id)
        grouped.setdefault(key, []).append(fact)
    projected = []
    for group in grouped.values():
        if len(group) == 1:
            projected.append(group[0])
            continue
        latest = group[-1]
        # A transient read projection avoids dirtying the tracked SQLAlchemy rows.
        data = {col.name: getattr(latest, col.name) for col in MemoryFact.__table__.columns}
        names = list(dict.fromkeys(k for f in group for k in (f.knowers or ["public"])))
        data["knowers"] = ["public"] if "public" in names else names
        data["importance"] = max(f.importance for f in group)
        projected.append(MemoryFact(**data))
    return projected


def addressed_character(text, names):
    """Identify an explicitly addressed known character. Avoid guessing in groups."""
    import re
    # Prefer a complete known name, including names containing 和.
    for name in sorted({n for n in names if n and n not in {"public","player"}}, key=len, reverse=True):
        known = re.search(r"(?:问|只对|仅给|只给)\s*" + re.escape(name), text)
        if known:
            tail = text[known.end():].lstrip()
            if re.match(r"和|与|及|还有|、", tail):
                return None
            if not any(other and other != name and other in tail for other in names):
                return name
    # A narrowly delimited addressee can be new to the story, before any L2 job completes.
    direct=re.search(r"(?:只问|单独问|当面问|私下问|仅问|询问|我问|只对|仅给|只给)\s*([\w·‧]{1,16}?)(?=[：:“「，,]|发私信|私信|是谁|是否|能否)",text)
    if direct and not re.search(r"和|以及|还有|与|众人|大家|所有人|他们|她们|两人|谁|对方|自己",direct[1]):
        return direct[1]
    mentioned = {name for name in names if name and name not in {"player", "public"} and name in text}
    mentioned = {name for name in mentioned if not any(name != other and name in other for other in mentioned)}
    if len(mentioned) == 1:
        name = next(iter(mentioned))
        if re.search(r"(?:问|告诉|私信|发给|对|让|请|喊|叫|给)\s*" + re.escape(name), text) or re.search(
            r"^\s*"+re.escape(name)+r"\s*(?:[，,:：]|当面|回答|说)",text):
            return name
    return None


async def retrieve_branch_memory(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    query_text: str,
    current_turn_index: int,
    max_facts: int = 12,
    active_character: str | None = None,
    excluded_turn_ids: set | None = None,
    before_index: int | None = None,
    model_perspective: bool = False,
) -> BranchMemoryBundle:
    """Retrieve branch-isolated L1-L4 memory respecting turn revisions and knowers[] boundaries."""
    turn_chain = await get_branch_turn_chain(db, session_id, branch_id)
    turn_chain = [t for t in turn_chain if (not excluded_turn_ids or t.id not in excluded_turn_ids)
                  and (before_index is None or t.turn_index < before_index)]
    valid_turn_revs = {t.id: t.revision for t in turn_chain}
    branch_ids = await get_branch_ancestry_ids(db, branch_id)

    # L1 latest active state per character (prefer user_edit or latest turn on branch chain)
    all_l1 = (
        await db.scalars(
            select(MemoryStateSnapshot)
            .where(
                MemoryStateSnapshot.session_id == session_id,
                MemoryStateSnapshot.branch_id.in_(branch_ids),
                MemoryStateSnapshot.is_active.is_(True),
            )
            .order_by(desc(MemoryStateSnapshot.created_at))
        )
    ).all()
    l1_by_char: dict[str, MemoryStateSnapshot] = {}
    for snap in all_l1:
        if valid_turn_revs.get(snap.turn_id) != snap.turn_revision:
            continue
        if snap.character_name not in l1_by_char:
            l1_by_char[snap.character_name] = snap

    # L3 open/hinted/due threads
    all_threads = (
        await db.scalars(
            select(MemoryThread)
            .where(
                MemoryThread.session_id == session_id,
                MemoryThread.branch_id.in_(branch_ids),
                MemoryThread.status.in_(["open", "hinted", "due"]),
            )
            .order_by(desc(MemoryThread.importance), MemoryThread.planted_turn_index)
        )
    ).all()
    valid_threads: list[MemoryThread] = []
    open_thread_entities: set[str] = set()
    for th in all_threads:
        if th.source_turn_id is None and th.branch_id != branch_id:
            continue
        if th.source_turn_id is not None:
            if th.source_turn_id not in valid_turn_revs:
                continue
            if valid_turn_revs[th.source_turn_id] != th.source_turn_revision:
                continue
        # Auto-mark stale high-importance threads as due
        if not model_perspective and th.branch_id == branch_id and th.status == "open" and th.importance >= 4 and (current_turn_index - th.last_touched_turn_index) >= 8:
            th.status = "due"
        valid_threads.append(th)
        trig = th.trigger_json or {}
        for k in ("entities", "items", "locations"):
            for v in trig.get(k) or []:
                open_thread_entities.add(str(v))

    # L2 active facts
    all_facts = (
        await db.scalars(
            select(MemoryFact).where(
                MemoryFact.session_id == session_id,
                MemoryFact.branch_id.in_(branch_ids),
                ((MemoryFact.source != "theater_prop") | (MemoryFact.branch_id == branch_id)),
                MemoryFact.status == "active",
            )
        )
    ).all()
    turn_order = {t.id: t.turn_index for t in turn_chain}
    all_facts = sorted(all_facts, key=lambda f: (turn_order.get(f.source_turn_id, -1), str(f.id)))
    valid_facts: list[MemoryFact] = []
    private_secrets: list[str] = []
    for fact in all_facts:
        if fact.source_turn_id is None and fact.branch_id != branch_id:
            continue
        if fact.source_turn_id is not None:
            if fact.source_turn_id not in valid_turn_revs:
                continue
            if valid_turn_revs[fact.source_turn_id] != fact.source_turn_revision:
                continue
        valid_facts.append(fact)
    # Disclosure events belong to individual revisions. Project the union only
    # after branch/revision filtering, never write a child's audience to an ancestor.
    # V2 preserves model-authored disclosures separately, without guessing a listener.
    if not model_perspective:
        valid_facts = _project_audiences(valid_facts)
        if active_character:
            names = [name for f in valid_facts for name in (f.knowers or [])]
            names.extend(l1_by_char.keys())
            active_character = addressed_character(query_text, names) or active_character
        for fact in valid_facts:
            knowers = fact.knowers or ["public"]
            if "public" not in knowers and active_character and active_character not in knowers:
                private_secrets.append(fact.text)

    # Mandatory high-importance facts + scored recall
    if len(query_text.strip()) <= 6:
        query_text += "\n" + "\n".join((t.narrative_text or "")[-160:] for t in turn_chain[-4:] if t.role=="assistant")
    mandatory = sorted((f for f in valid_facts if f.importance >= 4),
        key=lambda f: (_score_fact(f,query_text,current_turn_index,open_thread_entities),turn_order.get(f.source_turn_id,-1)),reverse=True)
    others = [f for f in valid_facts if f.importance < 4]
    others.sort(
        key=lambda f: _score_fact(f, query_text, current_turn_index, open_thread_entities),
        reverse=True,
    )
    selected: list[MemoryFact] = []
    seen_ids: set[uuid.UUID] = set()
    for f in mandatory + others:
        if f.id not in seen_ids:
            seen_ids.add(f.id)
            selected.append(f)
        if len(selected) >= max_facts:
            break

    # L4 summaries & relations
    summaries = (
        await db.scalars(
            select(MemorySummary)
            .where(
                MemorySummary.session_id == session_id,
                MemorySummary.branch_id.in_(branch_ids),
                MemorySummary.is_active.is_(True),
            )
            .order_by(MemorySummary.start_turn_index)
        )
    ).all()
    relations = (
        await db.scalars(
            select(MemoryRelation).where(
                MemoryRelation.session_id == session_id,
                MemoryRelation.branch_id.in_(branch_ids),
                MemoryRelation.is_active.is_(True),
            )
        )
    ).all()
    valid_relations = [
        r
        for r in relations
        if (r.source_turn_id is None and r.branch_id == branch_id)
        or (r.source_turn_id in valid_turn_revs and valid_turn_revs[r.source_turn_id] == r.source_turn_revision)
    ]

    # A child may grow beyond its parent's fork. Its own turn count is not
    # the cutoff for an inherited summary. Only accept intact source ranges.
    ceilings = {}
    for t in turn_chain:
        ceilings[t.branch_id] = max(ceilings.get(t.branch_id, 0), t.turn_index)
    visible_indices = {t.turn_index for t in turn_chain}
    summaries = [s for s in summaries
                 if s.end_turn_index <= ceilings.get(s.branch_id, 0)
                 and 0 < s.start_turn_index <= s.end_turn_index
                 and s.end_turn_index - s.start_turn_index < len(visible_indices)
                 and all(i in visible_indices for i in range(s.start_turn_index, s.end_turn_index + 1))]
    active_ids={str(f.id) for f in valid_facts}
    summaries=[s for s in summaries if s.level!="auto" or set(s.fact_refs or []) <= active_ids]
    relation_map={}
    for r in sorted(valid_relations,key=lambda r:turn_order.get(r.source_turn_id,-1)):
        if not r.fact_refs or set(r.fact_refs)<=active_ids:
            relation_map[(r.entity_a,r.entity_b)] = r
    valid_relations=list(relation_map.values())
    return BranchMemoryBundle(
        l1_states=list(l1_by_char.values()),
        l2_recalled_facts=selected,
        l2_private_secrets=private_secrets,
        l3_threads=valid_threads,
        l4_summaries=list(summaries),
        relations=valid_relations,
    )


async def invalidate_turn_memory(
    db: AsyncSession,
    turn_id: uuid.UUID,
    *,
    extra_turn_ids: list[uuid.UUID] | None = None,
    invalidate_summaries_from_turn_index: int | None = None,
    session_id: uuid.UUID | None = None,
    branch_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Safely invalidate L1-L4 memory on turn rewrite OR deletion.

    - Deactivates L1 snapshots (preserving user_edit only on rewrite, deactivating on delete)
    - Retracts L2 facts AND restores any superseded parent facts back to 'active' (no memory hole!)
    - Abandons L3 threads derived from affected turns
    - Deactivates stale L4 summaries covering >= invalidated turn_index
    """
    target_ids = [turn_id, *(extra_turn_ids or [])]
    target_id_set = set(target_ids)
    is_delete_batch = extra_turn_ids is not None

    l1_stmt = select(MemoryStateSnapshot).where(MemoryStateSnapshot.turn_id.in_(target_ids))
    if branch_id is not None:
        l1_stmt = l1_stmt.where(MemoryStateSnapshot.branch_id == branch_id)
    l1_rows = (await db.scalars(l1_stmt)).all()
    for r in l1_rows:
        if r.source != "user_edit" or is_delete_batch:
            r.is_active = False

    l2_stmt = select(MemoryFact).where(MemoryFact.source_turn_id.in_(target_ids))
    if branch_id is not None:
        l2_stmt = l2_stmt.where(MemoryFact.branch_id == branch_id)
    l2_rows = (await db.scalars(l2_stmt)).all()
    retracted_facts: list[MemoryFact] = []
    for f in l2_rows:
        if f.source != "user_edit" or is_delete_batch:
            f.status = "retracted"
            retracted_facts.append(f)

    # Restore superseded ancestor facts whose source turn survives (handles multi-hop supersede chains safely)
    restored_facts = 0
    restored_ids: set[uuid.UUID] = set()
    for f in retracted_facts:
        sup_id = f.supersedes_fact_id
        visited: set[uuid.UUID] = set()
        while sup_id is not None and sup_id not in visited:
            visited.add(sup_id)
            old_fact = await db.get(MemoryFact, sup_id)
            if old_fact is None:
                break
            if old_fact.source_turn_id in target_id_set:
                sup_id = old_fact.supersedes_fact_id
                continue
            if old_fact.status == "superseded" and old_fact.id not in restored_ids:
                old_fact.status = "active"
                restored_ids.add(old_fact.id)
                restored_facts += 1
            break

    l3_stmt = select(MemoryThread).where(MemoryThread.source_turn_id.in_(target_ids))
    if branch_id is not None:
        l3_stmt = l3_stmt.where(MemoryThread.branch_id == branch_id)
    l3_rows = (await db.scalars(l3_stmt)).all()
    for t in l3_rows:
        if t.source != "user_pinned" or is_delete_batch:
            t.status = "abandoned"

    # Also restore any earlier L3 threads that were marked 'resolved' by the invalidated turn(s)
    target_id_strs = {str(tid) for tid in target_ids}
    eff_session_id = session_id
    if eff_session_id is None:
        first_turn = await db.get(StoryTurn, turn_id)
        eff_session_id = first_turn.session_id if first_turn is not None else None
    l3_restored = 0
    if eff_session_id is not None:
        res_stmt = select(MemoryThread).where(
            MemoryThread.session_id == eff_session_id,
            MemoryThread.status == "resolved",
        )
        if branch_id is not None:
            res_stmt = res_stmt.where(MemoryThread.branch_id == branch_id)
        resolved_threads = (await db.scalars(res_stmt)).all()
        for th in resolved_threads:
            trig = dict(th.trigger_json or {})
            if str(trig.get("resolved_by_turn_id") or "") in target_id_strs:
                prev_status = str(trig.pop("prev_status", "open") or "open")
                trig.pop("resolved_by_turn_id", None)
                trig.pop("resolved_by_turn_revision", None)
                th.trigger_json = trig
                th.status = prev_status if prev_status in {"open", "hinted", "due"} else "open"
                l3_restored += 1

    rel_stmt = select(MemoryRelation).where(MemoryRelation.source_turn_id.in_(target_ids))
    if branch_id is not None:
        rel_stmt = rel_stmt.where(MemoryRelation.branch_id == branch_id)
    rel_rows = (await db.scalars(rel_stmt)).all()
    for rel in rel_rows:
        rel.is_active = False

    summaries_invalidated = 0
    if invalidate_summaries_from_turn_index is not None and session_id is not None and branch_id is not None:
        sums = (
            await db.scalars(
                select(MemorySummary).where(
                    MemorySummary.session_id == session_id,
                    MemorySummary.branch_id == branch_id,
                    MemorySummary.is_active.is_(True),
                    MemorySummary.end_turn_index >= invalidate_summaries_from_turn_index,
                )
            )
        ).all()
        for s in sums:
            s.is_active = False
            summaries_invalidated += 1

    return {
        "l1_deactivated": len(l1_rows),
        "l2_retracted": len(l2_rows),
        "l2_restored": restored_facts,
        "l3_abandoned": len(l3_rows),
        "l3_restored": l3_restored,
        "l4_invalidated": summaries_invalidated,
    }


async def apply_async_extraction_if_current(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
    turn_id: uuid.UUID,
    expected_revision: int,
    extracted_facts: list[dict[str, Any]],
    extracted_threads: list[dict[str, Any]],
    resolved_thread_ids: list[str] | None = None,
) -> dict[str, int]:
    """Commit async ARQ memory extraction ONLY if turn is not deleted and revision still matches.

    Supports incremental deduplication, automatic fact superseding (conflict resolution with lossless rollback),
    and automatic L3 thread resolution (also rolled back cleanly on turn rewrite/delete).
    """
    turn = await db.get(StoryTurn, turn_id)
    active_chain = await get_branch_turn_chain(db, session_id, branch_id)
    visible = {item.id: item.revision for item in active_chain}
    if turn is None or turn.is_deleted or turn.branch_id != branch_id or visible.get(turn_id) != expected_revision:
        return {
            "discarded": 1,
            "facts_added": 0,
            "facts_superseded": 0,
            "facts_deduped": 0,
            "threads_added": 0,
            "threads_resolved": 0,
            "threads_deduped": 0,
        }

    parent_text = ""
    if turn.parent_turn_id is not None:
        parent = await db.get(StoryTurn, turn.parent_turn_id)
        if parent is not None and parent.role == "user":
            parent_text = parent.narrative_text or parent.raw_content or ""
    corpus = f"{parent_text}\n{turn.narrative_text}\n{turn.raw_content}"
    compact_corpus = "".join(ch for ch in corpus if not ch.isspace())

    branch_ids = await get_branch_ancestry_ids(db, branch_id)
    active_facts = (
        await db.scalars(
            select(MemoryFact).where(
                MemoryFact.session_id == session_id,
                MemoryFact.branch_id.in_(branch_ids),
                ((MemoryFact.source != "theater_prop") | (MemoryFact.branch_id == branch_id)),
                MemoryFact.status == "active",
            )
        )
    ).all()
    active_facts = [f for f in active_facts if
                    (f.source_turn_id is None and f.branch_id == branch_id)
                    or visible.get(f.source_turn_id) == f.source_turn_revision]
    active_facts_by_id = {f.id: f for f in active_facts if f.branch_id == branch_id}
    active_fact_texts = [f.text for f in active_facts]

    open_threads = (
        await db.scalars(
            select(MemoryThread).where(
                MemoryThread.session_id == session_id,
                MemoryThread.branch_id.in_(branch_ids),
                MemoryThread.status.in_(["open", "hinted", "due"]),
            )
        )
    ).all()
    open_threads = [t for t in open_threads if
                    (t.source_turn_id is None and t.branch_id == branch_id)
                    or visible.get(t.source_turn_id) == t.source_turn_revision]
    open_threads_by_id = {t.id: t for t in open_threads if t.branch_id == branch_id}
    open_thread_texts = [t.one_liner for t in open_threads]

    facts_added = 0
    derived = []
    facts_superseded = 0
    facts_deduped = 0
    for item in extracted_facts:
        text = str(item.get("text") or "").strip()[:200]
        quote = str(item.get("quote") or "").strip()
        if not text or any(marker in text for marker in ("仅作假设","未实际执行","仅讨论","只是推演","假设性","仅作推演")):
            continue
        # Hallucination guard: quote (or its first 8 non-space chars) must exist in current turn or its user prompt
        if quote:
            q_compact = "".join(ch for ch in quote.strip("“”\"'「」….") if not ch.isspace())
            if q_compact and q_compact not in compact_corpus and q_compact[:8] not in compact_corpus:
                continue

        kind = str(item.get("fact_type") or item.get("type") or "event")[:24]
        audience = _audience(item.get("knowers"), private=kind == "secret")
        previous = [f for f in active_facts if f.status == "active" and f.source == "extracted" and f.text.strip() == text]
        known = {k for f in previous for k in (f.knowers or ["public"])}
        if previous and (not item.get("knowers") or "public" in known or set(audience) <= known):
            facts_deduped += 1
            continue

        supersedes_uuid: uuid.UUID | None = None
        raw_sup = item.get("supersedes_fact_id")
        if raw_sup and not previous:
            try:
                cand_uuid = uuid.UUID(str(raw_sup))
            except (ValueError, TypeError):
                cand_uuid = None
            if cand_uuid is not None and cand_uuid in active_facts_by_id:
                old_fact = active_facts_by_id[cand_uuid]
                if _normalize_mem_text(old_fact.text) == _normalize_mem_text(text):
                    facts_deduped += 1
                    continue
                old_fact.status = "superseded"
                supersedes_uuid = old_fact.id
                facts_superseded += 1
                # Remove superseded text from active dedup pool
                active_fact_texts = [t for t in active_fact_texts if t != old_fact.text]
                active_facts_by_id.pop(cand_uuid, None)

        if not previous and supersedes_uuid is None and _is_near_duplicate(text, active_fact_texts, threshold=0.72):
            facts_deduped += 1
            continue

        fact = MemoryFact(
            session_id=session_id,
            branch_id=branch_id,
            source_turn_id=turn.id,
            source_turn_revision=expected_revision,
            fact_type=kind,
            text=text,
            entities=[str(e) for e in (item.get("entities") or [])][:10],
            location=str(item["location"])[:80] if item.get("location") else None,
            knowers=audience,
            quote_ref_json={"turn_id": str(turn.id), "quote": quote} if quote else None,
            importance=max(1, min(5, int(item.get("importance") or 3))),
            status="active",
            supersedes_fact_id=supersedes_uuid,
            source="extracted",
        )
        db.add(fact)
        derived.append(fact)
        active_facts.append(fact)
        active_fact_texts.append(text)
        facts_added += 1

    threads_resolved = 0
    for raw_tid in resolved_thread_ids or []:
        try:
            tid = uuid.UUID(str(raw_tid))
        except (ValueError, TypeError):
            continue
        th = open_threads_by_id.get(tid)
        if th is None or th.status == "resolved":
            continue
        trig = dict(th.trigger_json or {})
        trig["prev_status"] = th.status
        trig["resolved_by_turn_id"] = str(turn.id)
        trig["resolved_by_turn_revision"] = expected_revision
        th.trigger_json = trig
        th.status = "resolved"
        th.last_touched_turn_index = turn.turn_index
        open_thread_texts = [t for t in open_thread_texts if t != th.one_liner]
        open_threads_by_id.pop(tid, None)
        threads_resolved += 1

    threads_added = 0
    threads_deduped = 0
    for th in extracted_threads:
        one_liner = str(th.get("one_liner") or "").strip()[:200]
        if not one_liner:
            continue
        if _is_near_duplicate(one_liner, open_thread_texts, threshold=0.68):
            threads_deduped += 1
            continue
        db.add(
            MemoryThread(
                session_id=session_id,
                branch_id=branch_id,
                source_turn_id=turn.id,
                source_turn_revision=expected_revision,
                kind=str(th.get("kind") or "mystery")[:24],
                one_liner=one_liner,
                trigger_json=th.get("trigger") if isinstance(th.get("trigger"), dict) else {},
                importance=max(1, min(5, int(th.get("importance") or 3))),
                status="open",
                planted_turn_index=turn.turn_index,
                last_touched_turn_index=turn.turn_index,
                source="extracted",
            )
        )
        open_thread_texts.append(one_liner)
        threads_added += 1

    await db.flush()
    for f in derived:
        if f.fact_type=="relationship" and "public" in f.knowers and len(f.entities)==2 and all(
            name and name in f.text and len(name)<=80 for name in f.entities):
            db.add(MemoryRelation(session_id=session_id, branch_id=branch_id, source_turn_id=turn.id,
                source_turn_revision=turn.revision,entity_a=f.entities[0],entity_b=f.entities[1],
                stage="公开关系",attitude_one_liner=f.text,fact_refs=[str(f.id)]))
    # Extractive, public-only summaries. Never re-summarize a private conversation as public.
    completed=[t.turn_index for t in active_chain if t.role=="assistant"]
    if turn.turn_index in completed and len(completed)>=4:
        order = {t.id:t.turn_index for t in active_chain}
        block=min(completed.index(turn.turn_index)//4, len(completed)//4 - 1)
        end = completed[block*4+3]
        start = completed[block*4-1]+1 if block else active_chain[0].turn_index
        public = [f for f in active_facts if f.branch_id==branch_id and f.status=="active"
                  and start<=order.get(f.source_turn_id,-1)<=end and "public" in (f.knowers or [])
                  and f.fact_type!="secret" and f.source=="extracted"]
        if public:
            public.sort(key=lambda f:(-f.importance,order[f.source_turn_id]))
            chosen=sorted(public[:8],key=lambda f:order[f.source_turn_id])
            row=await db.scalar(select(MemorySummary).where(MemorySummary.branch_id==branch_id,
                MemorySummary.level=="auto",MemorySummary.end_turn_index==end,MemorySummary.is_active.is_(True)))
            if not row:
                row=MemorySummary(session_id=session_id,branch_id=branch_id,level="auto",
                                  start_turn_index=start,end_turn_index=end)
                db.add(row)
            row.summary_text="；".join(f.text[:100] for f in chosen)
            row.fact_refs=[str(f.id) for f in chosen]
    await db.flush()
    return {
        "discarded": 0,
        "facts_added": facts_added,
        "facts_superseded": facts_superseded,
        "facts_deduped": facts_deduped,
        "threads_added": threads_added,
        "threads_resolved": threads_resolved,
        "threads_deduped": threads_deduped,
    }
