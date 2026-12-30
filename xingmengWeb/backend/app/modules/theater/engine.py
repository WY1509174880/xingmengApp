"""Epistemic Stage V3.3 — Production Async Engine backed by isolated `xingmeng_theater_v3` DB.

Core architectural guarantees:
  - Copy-on-read tree ancestry isolation: branches and forks can NEVER read sibling or future turns.
  - Blind Sensory Splitter NEVER receives author_secret, hidden entity fields, or private DMs.
  - World Sheet delta upsert + JIT flush before visible-only grounding lookup.
  - Actor-local belief_sheet[p] delta upsert with immutable `first_record` (capped for bounded size) + WAL watermark.
  - Default parallel multi-actor speaking (`[["A","B"]]`), post-wave `shared_hearing` writeback.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai.providers import LlmUsage, ProviderConfig, provider_registry
from app.modules.theater.models import (
    TheaterActorBelief,
    TheaterActorEvent,
    TheaterBranch,
    TheaterSession,
    TheaterTurn,
    TheaterWorldSnapshot,
)
from app.modules.theater.prompts import (
    ACTOR_SYSTEM_BASE,
    CONSOLIDATOR_DELTA_SYSTEM,
    DIRECTOR_SYSTEM_BASE,
    FAST_SINGLE_SYSTEM_BASE,
    SPLITTER_SYSTEM,
    WORLD_DELTA_SYSTEM,
    has_early_cue,
    is_strict_solo_silent,
    sanitize_sensory,
)


def js(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def parse_json_obj(raw: str) -> dict[str, Any]:
    s = (raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", s)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


@dataclass
class LlmJsonCallResult:
    role: str
    result: dict[str, Any]
    raw: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0
    first_s: float | None = None
    error: str | None = None
    prompt: list[dict[str, str]] = field(default_factory=list)


# Callable signature for LLM JSON calls (allows easy dependency injection in tests)
JsonCallerFn = Callable[[str, str, str, int, float], Awaitable[LlmJsonCallResult]]


def make_provider_json_caller(
    cfg: ProviderConfig,
    *,
    disable_thinking: bool = True,
    max_retries: int = 2,
) -> JsonCallerFn:
    """Create a streaming-backed structured JSON caller using Xingmeng's provider_registry."""

    async def _call(
        role: str,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
    ) -> LlmJsonCallResult:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        adapter = provider_registry.get(cfg.provider_type)
        extra_body = (
            {"thinking": {"type": "disabled"}}
            if disable_thinking and ("deepseek" in cfg.upstream_model.lower() or cfg.provider_type == "deepseek_native")
            else None
        )
        last = LlmJsonCallResult(role=role, result={}, prompt=messages)
        for attempt in range(max_retries + 1):
            t0 = time.perf_counter()
            raw = ""
            first_s: float | None = None
            usage: dict[str, Any] = {}
            err: str | None = None
            call_cfg = dataclasses.replace(cfg, lite_timing={})
            try:
                async def _collect() -> None:
                    nonlocal raw, first_s, usage, err
                    async for ev in adapter.stream_chat(
                        call_cfg,
                        messages,
                        temperature=temperature,
                        max_tokens=max_tokens + attempt * 200,
                        extra_body=extra_body,
                    ):
                        if ev.kind == "text_delta":
                            if ev.text.strip() and first_s is None:
                                first_s = round(time.perf_counter() - t0, 3)
                            raw += ev.text
                        elif ev.kind == "usage" and ev.usage:
                            usage = dataclasses.asdict(ev.usage)
                        elif ev.kind == "error":
                            err = f"{ev.error_code}:{ev.error_message}"

                await asyncio.wait_for(_collect(), timeout=min(60, max(15, cfg.timeout_sec)))
            except Exception as ex:
                err = type(ex).__name__

            sec = round(time.perf_counter() - t0, 3)
            parsed = parse_json_obj(raw)
            last = LlmJsonCallResult(
                role=role,
                result=parsed,
                raw=raw,
                usage=usage,
                seconds=sec,
                first_s=first_s,
                error=err,
                prompt=messages,
            )
            if not err and parsed:
                return last
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))
        return last

    return _call


# ============================================================
# Deterministic Delta Merge Helpers (Zero Plot Hardcoding)
# ============================================================


def merge_world_entities(existing: list[dict[str, Any]], upserts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Incremental upsert for World Sheet — NEVER drops untouched existing entities."""
    result = [dict(e) for e in existing]
    for up in upserts:
        if not isinstance(up, dict):
            continue
        name = str(up.get("name") or "").strip()
        if not name:
            continue
        up_aliases = [str(x).strip() for x in (up.get("aliases") or []) if str(x).strip()]
        matched_idx = None
        for idx, cur in enumerate(result):
            cur_names = {cur.get("name", ""), *(cur.get("aliases") or [])}
            if name in cur_names or any(a in cur_names for a in up_aliases):
                matched_idx = idx
                break
        if matched_idx is not None:
            cur = result[matched_idx]
            merged_aliases = list(dict.fromkeys([*(cur.get("aliases") or []), *up_aliases]))
            new_vis = str(up.get("visible") or "").strip()
            old_vis = str(cur.get("visible") or "").strip()
            result[matched_idx] = {
                "name": cur.get("name") or name,
                "aliases": merged_aliases,
                "visible": new_vis or old_vis,
                "location": str(up.get("location") or cur.get("location") or ""),
                "hidden": str(up.get("hidden") if up.get("hidden") is not None else cur.get("hidden") or ""),
                "updated_turn": int(up.get("updated_turn") or cur.get("updated_turn") or 0),
            }
        else:
            result.append({
                "name": name,
                "aliases": up_aliases,
                "visible": str(up.get("visible") or "").strip(),
                "location": str(up.get("location") or "").strip(),
                "hidden": str(up.get("hidden") or "").strip(),
                "updated_turn": int(up.get("updated_turn") or 0),
            })
    return result


def merge_belief_sheet(sheet: dict[str, Any], delta: dict[str, Any], turn_idx: int) -> dict[str, Any]:
    """Actor-local incremental upsert with immutable `first_record` and bounded length."""
    anchors = list(sheet.get("pinned_anchors") or [])
    for a in delta.get("pinned_anchors_upsert") or []:
        s = str(a or "").strip()[:80]
        if s and s not in anchors:
            anchors.append(s)
    anchors = anchors[-8:]

    beliefs = [dict(b) for b in (sheet.get("entity_beliefs") or [])]
    archived = [dict(b) for b in (sheet.get("archived_beliefs") or [])]

    for up in delta.get("upsert_beliefs") or []:
        if not isinstance(up, dict):
            continue
        topic = str(up.get("topic") or "").strip()[:40]
        if not topic:
            continue
        matched_idx = None
        for idx, cur in enumerate(beliefs):
            ct = str(cur.get("topic") or "")
            if ct == topic or (len(topic) >= 2 and len(ct) >= 2 and (topic in ct or ct in topic)):
                matched_idx = idx
                break
        if matched_idx is not None:
            cur = beliefs[matched_idx]
            old_hist = str(cur.get("history_note") or "").strip()
            new_hist = str(up.get("history_note") or "").strip()
            first_rec = str(cur.get("first_record") or "").strip()
            if not first_rec and cur.get("current"):
                first_rec = f"第{cur.get('last_turn', '?')}轮[{cur.get('level', '')}]：{cur['current']}"[:60]
            combined_hist = new_hist
            if old_hist and old_hist not in new_hist:
                combined_hist = f"{old_hist}；{new_hist}" if new_hist else old_hist
            beliefs[matched_idx] = {
                "topic": cur.get("topic") or topic,
                "level": str(up.get("level") or cur.get("level") or "听闻")[:20],
                "current": str(up.get("current") or cur.get("current") or "")[:90],
                "first_record": first_rec[:60],
                "history_note": combined_hist[:80],
                "last_turn": int(up.get("last_turn") or turn_idx),
            }
        else:
            cur_txt = str(up.get("current") or "")[:90]
            lvl_txt = str(up.get("level") or "听闻")[:20]
            t_num = int(up.get("last_turn") or turn_idx)
            beliefs.append({
                "topic": topic,
                "level": lvl_txt,
                "current": cur_txt,
                "first_record": (f"第{t_num}轮[{lvl_txt}]：{cur_txt}")[:60] if cur_txt else "",
                "history_note": str(up.get("history_note") or "")[:80],
                "last_turn": t_num,
            })

    if len(beliefs) > 25:
        beliefs.sort(key=lambda x: int(x.get("last_turn") or 0), reverse=True)
        overflow = beliefs[25:]
        beliefs = beliefs[:25]
        archived.extend(overflow)

    return {
        "actor_id": sheet["actor_id"],
        "watermark_turn": turn_idx,
        "pinned_anchors": anchors,
        "entity_beliefs": beliefs,
        "archived_beliefs": archived[-30:],
    }


def lookup_visible_entities(entities: list[dict[str, Any]], queries: list[str]) -> list[str]:
    if not queries:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for q in queries:
        qs = str(q or "").strip()
        if not qs:
            continue
        for ent in entities:
            name = str(ent.get("name") or "")
            aliases = [str(x) for x in (ent.get("aliases") or [])]
            if any(c and (c in qs or qs in c) for c in [name, *aliases]):
                if name not in seen and ent.get("visible"):
                    seen.add(name)
                    found.append(f"{name}：{ent['visible']}")
    return found


def recall_personal_inbox(
    inbox: list[dict[str, Any]],
    query: str,
    exclude_turns: set[int],
    limit: int = 4,
) -> list[dict[str, Any]]:
    grams = {z[i : i + 2] for z in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", query) for i in range(len(z) - 1)}
    if not grams:
        return []
    scored = []
    for ev in inbox:
        if ev["turn"] in exclude_turns:
            continue
        txt = ev.get("content", "")
        eg = {z[i : i + 2] for z in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", txt) for i in range(len(z) - 1)}
        hit = len(grams & eg)
        if hit > 0:
            scored.append((hit, ev["turn"], ev))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    picks = [x[2] for x in scored[:limit]]
    picks.sort(key=lambda x: (x["turn"], x["seq"]))
    return picks


# ============================================================
# Database-Backed Branch Ancestry & Runtime State Loader
# ============================================================


async def get_branch_turn_chain(
    db: AsyncSession,
    session_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> list[TheaterTurn]:
    """Copy-on-read tree walk from root to branch head — guarantees 100% branch isolation."""
    branch = await db.get(TheaterBranch, branch_id)
    if branch is None or branch.session_id != session_id or branch.head_turn_id is None:
        return []

    all_turns = (
        await db.scalars(select(TheaterTurn).where(TheaterTurn.session_id == session_id))
    ).all()
    by_id = {t.id: t for t in all_turns}

    chain: list[TheaterTurn] = []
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


async def create_theater_session(
    db: AsyncSession,
    *,
    owner_user_id: uuid.UUID,
    title: str,
    world_public: str,
    author_secret: str = "",
    location: str = "开场场景",
    actors: list[dict[str, Any]],
    initial_entities: list[dict[str, Any]] | None = None,
    canon_beats: dict[str, Any] | None = None,
    model_key: str = "deepseek-v4.1-flash",
    source_card_id: uuid.UUID | None = None,
    batch_every: int = 4,
) -> tuple[TheaterSession, TheaterBranch]:
    """Create an isolated Theater V3 session + root branch + initial turn-0 world/belief snapshots."""
    sess = TheaterSession(
        owner_user_id=owner_user_id,
        source_card_id=source_card_id,
        title=title[:160],
        world_public=world_public,
        author_secret=author_secret,
        canon_beats_json=canon_beats or {},
        model_key=model_key,
        batch_every=max(1, min(10, batch_every)),
    )
    db.add(sess)
    await db.flush()

    branch = TheaterBranch(
        session_id=sess.id,
        name="主线",
        parent_branch_id=None,
        fork_from_turn_id=None,
        head_turn_id=None,
        turn_count=0,
    )
    db.add(branch)
    await db.flush()

    sess.active_branch_id = branch.id

    actor_map: dict[str, Any] = {}
    for a in actors:
        aid = str(a["id"]).strip()
        actor_map[aid] = {
            "id": aid,
            "name": str(a["name"]).strip(),
            "persona": str(a.get("persona") or "").strip(),
            "present": bool(a.get("present", False)),
        }

    init_snap = TheaterWorldSnapshot(
        session_id=sess.id,
        branch_id=branch.id,
        turn_id=None,
        turn_revision=1,
        turn_index=0,
        location_name=location,
        actors_json=actor_map,
        on_call_json=[],
        last_actor_id=next(iter(actor_map), None),
        world_watermark_turn=0,
        world_entities_json=copy.deepcopy(initial_entities or []),
        beat_chain_json=[
            {"turn": 1, "place": location, "goal": "开场原定路线", "abandoned": "", "origin_quote": ""}
        ],
        public_beats_json=[],
        pending_world_log_json=[],
    )
    db.add(init_snap)

    for aid in actor_map:
        db.add(
            TheaterActorBelief(
                session_id=sess.id,
                branch_id=branch.id,
                turn_id=None,
                turn_revision=1,
                turn_index=0,
                actor_id=aid,
                watermark_turn=0,
                pinned_anchors_json=[],
                entity_beliefs_json=[],
                archived_beliefs_json=[],
            )
        )

    await db.flush()
    return sess, branch


async def fork_branch(
    db: AsyncSession,
    *,
    session: TheaterSession,
    from_turn_id: uuid.UUID | None,
    name: str,
    activate: bool = True,
) -> TheaterBranch:
    """Fork a brand-new branch at any historical turn_id (or turn 0 if None).

    Zero mutation of the parent branch; copy-on-read guarantees 100% isolation.
    """
    parent_branch_id = session.active_branch_id
    turn_count = 0
    if from_turn_id is not None:
        anchor = await db.get(TheaterTurn, from_turn_id)
        if anchor is None or anchor.session_id != session.id or anchor.is_deleted:
            raise ValueError("fork anchor turn not found")
        parent_branch_id = anchor.branch_id
        turn_count = anchor.turn_index

    new_branch = TheaterBranch(
        session_id=session.id,
        name=name[:80],
        parent_branch_id=parent_branch_id,
        fork_from_turn_id=from_turn_id,
        head_turn_id=from_turn_id,
        turn_count=turn_count,
    )
    db.add(new_branch)
    await db.flush()

    if activate:
        session.active_branch_id = new_branch.id
    await db.flush()
    return new_branch


async def load_runtime_state(
    db: AsyncSession,
    session: TheaterSession,
    branch_id: uuid.UUID,
) -> dict[str, Any]:
    """Reconstruct exact epistemic state strictly along `branch_id`'s valid ancestor turn chain."""
    chain = await get_branch_turn_chain(db, session.id, branch_id)
    valid_turn_revs = {t.id: t.revision for t in chain}
    head_turn = chain[-1] if chain else None

    # 1. Load latest valid WorldSnapshot along this branch's ancestry (or turn-0 seed snapshot)
    snap: TheaterWorldSnapshot | None = None
    if head_turn is not None:
        snap = await db.scalar(
            select(TheaterWorldSnapshot)
            .where(
                TheaterWorldSnapshot.session_id == session.id,
                TheaterWorldSnapshot.turn_id == head_turn.id,
                TheaterWorldSnapshot.turn_revision == head_turn.revision,
            )
            .order_by(desc(TheaterWorldSnapshot.created_at))
        )
    if snap is None:
        snap = await db.scalar(
            select(TheaterWorldSnapshot)
            .where(
                TheaterWorldSnapshot.session_id == session.id,
                TheaterWorldSnapshot.turn_id.is_(None),
            )
            .order_by(desc(TheaterWorldSnapshot.created_at))
        )
    if snap is None:
        raise ValueError("missing initial TheaterWorldSnapshot for session")

    actors = copy.deepcopy(snap.actors_json or {})

    # 2. Load per-actor immutable inbox events strictly matching valid ancestor (turn_id, revision)
    inboxes: dict[str, list[dict[str, Any]]] = {aid: [] for aid in actors}
    if valid_turn_revs:
        ev_rows = (
            await db.scalars(
                select(TheaterActorEvent)
                .where(
                    TheaterActorEvent.session_id == session.id,
                    TheaterActorEvent.turn_id.in_(list(valid_turn_revs.keys())),
                )
                .order_by(TheaterActorEvent.turn_index, TheaterActorEvent.seq, TheaterActorEvent.created_at)
            )
        ).all()
        for ev in ev_rows:
            if valid_turn_revs.get(ev.turn_id) != ev.turn_revision:
                continue
            inboxes.setdefault(ev.actor_id, []).append({
                "event_id": str(ev.id),
                "turn": ev.turn_index,
                "seq": ev.seq,
                "kind": ev.kind,
                "channel": ev.channel,
                "source": ev.source,
                "location": ev.location_name,
                "content": ev.content,
            })

    # 3. Load per-actor latest valid belief_sheet along ancestor chain (or turn-0 seed)
    belief_rows = (
        await db.scalars(
            select(TheaterActorBelief)
            .where(TheaterActorBelief.session_id == session.id)
            .order_by(desc(TheaterActorBelief.turn_index), desc(TheaterActorBelief.created_at))
        )
    ).all()
    belief_sheets: dict[str, dict[str, Any]] = {}
    for br in belief_rows:
        if br.actor_id in belief_sheets:
            continue
        if br.turn_id is None:
            is_valid = True
        else:
            is_valid = valid_turn_revs.get(br.turn_id) == br.turn_revision
        if not is_valid:
            continue
        belief_sheets[br.actor_id] = {
            "actor_id": br.actor_id,
            "watermark_turn": br.watermark_turn,
            "pinned_anchors": copy.deepcopy(br.pinned_anchors_json or []),
            "entity_beliefs": copy.deepcopy(br.entity_beliefs_json or []),
            "archived_beliefs": copy.deepcopy(br.archived_beliefs_json or []),
        }
    for aid in actors:
        belief_sheets.setdefault(
            aid,
            {
                "actor_id": aid,
                "watermark_turn": 0,
                "pinned_anchors": [],
                "entity_beliefs": [],
                "archived_beliefs": [],
            },
        )

    return {
        "session_id": session.id,
        "branch_id": branch_id,
        "parent_turn_id": head_turn.id if head_turn else None,
        "turn_index": head_turn.turn_index if head_turn else 0,
        "world_public": session.world_public,
        "author_secret": session.author_secret,
        "canon_beats": copy.deepcopy(session.canon_beats_json or {}),
        "location": snap.location_name,
        "actors": actors,
        "on_call": list(snap.on_call_json or []),
        "last_actor": snap.last_actor_id,
        "world_sheet": {
            "watermark_turn": snap.world_watermark_turn,
            "entities": copy.deepcopy(snap.world_entities_json or []),
        },
        "beat_chain": copy.deepcopy(snap.beat_chain_json or []),
        "public_beats": copy.deepcopy(snap.public_beats_json or []),
        "world_turn_log": copy.deepcopy(snap.pending_world_log_json or []),
        "inboxes": inboxes,
        "belief_sheets": belief_sheets,
    }


# ============================================================
# Core Epistemic Stage V3.3 Turn Engine
# ============================================================


def build_actor_messages(
    state: dict[str, Any],
    actor_id: str,
    delivery_text: str,
    visible_groundings: list[str],
    needs_recall: bool,
    extra_heard_wave: list[str] | None = None,
    *,
    fast_single: bool = False,
) -> tuple[str, str]:
    actor = state["actors"][actor_id]
    roster_str = "，".join(f"{a['id']}={a['name']}" for a in state["actors"].values())
    base = FAST_SINGLE_SYSTEM_BASE if fast_single else ACTOR_SYSTEM_BASE
    system = (
        f"{base}\n"
        f"角色固定设定：你是 {actor['id']}（{actor['name']}）。{actor['persona']}\n"
        f"已知人物：{roster_str}。"
    )

    sheet = state["belief_sheets"][actor_id]
    watermark = int(sheet.get("watermark_turn") or 0)
    inbox = state["inboxes"].get(actor_id) or []

    # WAL + Watermark guarantee: ALWAYS include all unconsolidated events + last 5 events
    recent_tail = inbox[-5:]
    unconsolidated = [ev for ev in inbox if ev["turn"] > watermark]
    merged_by_id = {ev["event_id"]: ev for ev in recent_tail + unconsolidated}
    rolling_events = sorted(merged_by_id.values(), key=lambda x: (x["turn"], x["seq"]))
    included_turns = {ev["turn"] for ev in rolling_events}

    is_early = has_early_cue(delivery_text)
    recalled: list[dict[str, Any]] = []
    if needs_recall or is_early:
        kw_hits = recall_personal_inbox(inbox, delivery_text, included_turns, limit=4)
        early_hits = [ev for ev in inbox[:5] if ev["turn"] not in included_turns] if is_early else []
        merged_rec = {ev["event_id"]: ev for ev in early_hits + kw_hits}
        recalled = sorted(merged_rec.values(), key=lambda x: (x["turn"], x["seq"]))[:6]

    parts = [
        f"当前地点：{state['location']}",
        f"【本人常驻认知笔记（已整理至第{watermark}轮）】\n"
        + js({
            "pinned_anchors": sheet.get("pinned_anchors", []),
            "entity_beliefs": sheet.get("entity_beliefs", []),
        }),
        f"【本人近期亲历与未合并记录】\n"
        + js([{"渠道": e["channel"], "地点": e["location"], "内容": e["content"]} for e in rolling_events]),
    ]
    if recalled:
        parts.append(
            "【本人更早亲历回溯】\n"
            + js([{"渠道": e["channel"], "地点": e["location"], "内容": e["content"]} for e in recalled])
        )
    if visible_groundings:
        parts.append("【此刻现场亲眼可见】\n" + "\n".join(f"- {g}" for g in visible_groundings))
    if extra_heard_wave:
        parts.append("【刚才同场刚听到的发言】\n" + "\n".join(extra_heard_wave))
    parts.append(f"【本轮你接收到的感官输入】\n{delivery_text}")
    return system, "\n\n".join(parts)


async def _flush_world_sheet(
    caller: JsonCallerFn,
    state: dict[str, Any],
    usage_records: list[dict[str, Any]],
) -> bool:
    wm = int(state["world_sheet"].get("watermark_turn") or 0)
    pending = [t for t in state["world_turn_log"] if t["turn"] > wm]
    if not pending:
        return False
    entity_index = [
        {
            "name": e["name"],
            "aliases": e.get("aliases", []),
            "location": e.get("location", ""),
            "visible": e.get("visible", "")[:40],
        }
        for e in (state["world_sheet"].get("entities") or [])
    ]
    w_user = (
        f"当前最新轮次：{pending[-1]['turn']}，当前地点：{state['location']}\n"
        f"已有实体索引：{js(entity_index)}\n"
        f"本段新增轮次：{js(pending)}"
    )
    rec = await caller("world_updater", WORLD_DELTA_SYSTEM, w_user, 550, 0.1)
    usage_records.append({"role": "world_updater", "seconds": rec.seconds, "usage": rec.usage})
    upserts = rec.result.get("upsert_entities") if isinstance(rec.result.get("upsert_entities"), list) else []
    merged = merge_world_entities(state["world_sheet"].get("entities") or [], upserts)
    state["world_sheet"] = {"watermark_turn": pending[-1]["turn"], "entities": merged}
    return True


async def _consolidate_actor_delta(
    caller: JsonCallerFn,
    state: dict[str, Any],
    aid: str,
    usage_records: list[dict[str, Any]],
) -> bool:
    sheet = state["belief_sheets"][aid]
    wm = int(sheet.get("watermark_turn") or 0)
    new_evs = [ev for ev in (state["inboxes"].get(aid) or []) if ev["turn"] > wm]
    if not new_evs:
        return False
    last_t = new_evs[-1]["turn"]
    compact_sheet = {
        "pinned_anchors": sheet.get("pinned_anchors", []),
        "entity_beliefs": [
            {"topic": b["topic"], "level": b["level"], "current": b["current"], "last_turn": b.get("last_turn")}
            for b in (sheet.get("entity_beliefs") or [])
        ],
    }
    c_user = (
        f"角色：{aid}（{state['actors'][aid]['name']}）\n"
        f"已有个人认知笔记摘要：{js(compact_sheet)}\n"
        f"新增本人亲历事件（轮次>{wm}）："
        + js([{"轮": e["turn"], "渠道": e["channel"], "地点": e["location"], "内容": e["content"]} for e in new_evs])
    )
    rec = await caller("consolidator", CONSOLIDATOR_DELTA_SYSTEM, c_user, 550, 0.1)
    usage_records.append({"role": f"consolidator:{aid}", "seconds": rec.seconds, "usage": rec.usage})
    if isinstance(rec.result.get("upsert_beliefs"), list) or isinstance(rec.result.get("pinned_anchors_upsert"), list):
        state["belief_sheets"][aid] = merge_belief_sheet(sheet, rec.result, last_t)
        return True
    return False


async def execute_turn(
    db: AsyncSession,
    *,
    session: TheaterSession,
    branch_id: uuid.UUID,
    player_input: str,
    caller: JsonCallerFn,
    explicit_action: dict[str, Any] | None = None,
    consolidate_mode: str = "batched",  # batched | immediate | deferred
    available_bg_keys: list[str] | None = None,
) -> dict[str, Any]:
    """Execute one Epistemic Stage V3.3 turn and persist all isolated artifacts atomically."""
    t0 = time.perf_counter()
    state = await load_runtime_state(db, session, branch_id)
    turn_idx = state["turn_index"] + 1
    usage_records: list[dict[str, Any]] = []
    prompt_audit: dict[str, Any] = {}

    # ----------------------------------------------------------
    # Step 1: Explicit UI Action Fast-Track OR Blind Sensory Splitter
    # ----------------------------------------------------------
    split: dict[str, Any] = {}
    if explicit_action and explicit_action.get("type") in ("direct_dm", "reveal_prop"):
        # Hard deterministic channel — zero LLM guessing for explicit UI controls!
        target_ids = [
            str(x) for x in (explicit_action.get("target_actor_ids") or []) if str(x) in state["actors"]
        ]
        if explicit_action["type"] == "direct_dm" and target_ids:
            split = {
                "location_change": None,
                "presence_delta": {"enter": [], "leave": []},
                "call_delta": {"connect": [], "disconnect": []},
                "new_actors": [],
                "speaking_plan": [target_ids],
                "shared_hearing": False,
                "deliveries": [
                    {
                        "actor_id": aid,
                        "channel": "私信",
                        "pass_raw_input": True,
                        "sensory_text": "",
                        "lookup_entities": [],
                        "needs_recall": False,
                    }
                    for aid in target_ids
                ],
            }
        elif explicit_action["type"] == "reveal_prop" and target_ids:
            prop_name = str(explicit_action.get("prop_name") or "").strip()
            split = {
                "location_change": None,
                "presence_delta": {"enter": [], "leave": []},
                "call_delta": {"connect": [], "disconnect": []},
                "new_actors": [],
                "speaking_plan": [target_ids],
                "shared_hearing": len(target_ids) >= 2,
                "deliveries": [
                    {
                        "actor_id": aid,
                        "channel": "当面",
                        "pass_raw_input": False,
                        "sensory_text": f"玩家当面向你展示了【{prop_name}】。{player_input}".strip(),
                        "lookup_entities": [prop_name] if prop_name else [],
                        "needs_recall": False,
                    }
                    for aid in target_ids
                ],
            }

    if not split:
        present_list = [
            {"id": a["id"], "name": a["name"], "brief": a["persona"][:24]}
            for a in state["actors"].values()
            if a["present"]
        ]
        on_call_ids = set(state.get("on_call") or [])
        on_call_list = [
            {"id": a["id"], "name": a["name"], "brief": a["persona"][:24]}
            for a in state["actors"].values()
            if a["id"] in on_call_ids and not a["present"]
        ]
        offstage_list = [
            {"id": a["id"], "name": a["name"], "brief": a["persona"][:24]}
            for a in state["actors"].values()
            if not a["present"] and a["id"] not in on_call_ids
        ]
        # STRICT INVARIANT: Names + location only, NEVER visible/hidden values or author_secret!
        entity_name_index = [
            {"name": e["name"], "aliases": e.get("aliases", []), "location": e.get("location", "")}
            for e in (state["world_sheet"].get("entities") or [])
        ]
        last_aid = state.get("last_actor")
        last_actor_str = (
            f"{last_aid}({state['actors'][last_aid]['name']})" if last_aid in state["actors"] else "无"
        )
        splitter_user = (
            f"当前地点：{state['location']}\n"
            f"在场角色：{js(present_list)}\n"
            f"通话/免提连线中角色：{js(on_call_list)}\n"
            f"离场未连线角色：{js(offstage_list)}\n"
            f"最近交互对象（用于消解“她/他/对方”）：{last_actor_str}\n"
            f"已有实体名称与位置索引（仅名字位置，无内容）：{js(entity_name_index)}\n"
            f"最近公开舞台简述：{js(state['public_beats'][-2:])}\n"
            f"本轮玩家原话：{player_input}"
        )
        split_rec = await caller("splitter", SPLITTER_SYSTEM, splitter_user, 520, 0.1)
        usage_records.append({"role": "splitter", "seconds": split_rec.seconds, "usage": split_rec.usage})
        prompt_audit["splitter_user_chars"] = len(splitter_user)
        split = split_rec.result or {}

    # Apply dynamic new actors (zero hardcoding for 3rd/4th NPCs)
    newly_created_actors: list[str] = []
    for na in split.get("new_actors") or []:
        if not isinstance(na, dict):
            continue
        aid = str(na.get("id") or "").strip()[:48]
        name = str(na.get("name") or "").strip()[:60]
        if aid and name and aid not in state["actors"]:
            state["actors"][aid] = {
                "id": aid,
                "name": name,
                "persona": str(na.get("persona") or f"{name}，现场人物，务实简洁。"),
                "present": True,
            }
            state["inboxes"][aid] = []
            state["belief_sheets"][aid] = {
                "actor_id": aid,
                "watermark_turn": turn_idx - 1,
                "pinned_anchors": [],
                "entity_beliefs": [],
                "archived_beliefs": [],
            }
            newly_created_actors.append(aid)

    # Apply location, presence & call state deltas
    if split.get("location_change"):
        state["location"] = str(split["location_change"]).strip()[:120]
    pdelta = split.get("presence_delta") or {}
    cur_calls = list(state.get("on_call") or [])
    for aid in pdelta.get("enter") or []:
        if aid in state["actors"]:
            state["actors"][aid]["present"] = True
            if aid in cur_calls:
                cur_calls.remove(aid)
    for aid in pdelta.get("leave") or []:
        if aid in state["actors"]:
            state["actors"][aid]["present"] = False
    cdelta = split.get("call_delta") or {}
    for aid in cdelta.get("connect") or []:
        if aid in state["actors"] and aid not in cur_calls and not state["actors"][aid]["present"]:
            cur_calls.append(aid)
    for aid in cdelta.get("disconnect") or []:
        if aid in cur_calls:
            cur_calls.remove(aid)
    state["on_call"] = cur_calls

    strict_solo = is_strict_solo_silent(player_input) and not explicit_action
    raw_deliveries = [] if strict_solo else (split.get("deliveries") or [])

    # JIT World Sheet flush before visible-only grounding lookup!
    needs_jit_world = any(d.get("lookup_entities") for d in raw_deliveries if isinstance(d, dict))
    if needs_jit_world and int(state["world_sheet"].get("watermark_turn") or 0) < turn_idx - 1:
        await _flush_world_sheet(caller, state, usage_records)

    deliveries_by_actor: dict[str, dict[str, Any]] = {}
    meta_sanitized = 0
    for d in raw_deliveries:
        if not isinstance(d, dict):
            continue
        aid = str(d.get("actor_id") or "").strip()
        if aid not in state["actors"]:
            continue
        channel = str(d.get("channel") or "当面").strip()[:32]
        if d.get("pass_raw_input"):
            sensory = f"（{channel}）玩家对你说：{player_input}"
        else:
            sensory, was_san = sanitize_sensory(str(d.get("sensory_text") or ""))
            if was_san:
                meta_sanitized += 1
        groundings = lookup_visible_entities(state["world_sheet"].get("entities") or [], d.get("lookup_entities") or [])
        if aid in deliveries_by_actor:
            prev = deliveries_by_actor[aid]
            prev["channel"] = prev["channel"] if prev["channel"] == channel else f"{prev['channel']}/{channel}"[:32]
            prev["sensory_text"] = "\n".join(filter(None, [prev["sensory_text"], sensory]))
            prev["groundings"] = list(dict.fromkeys([*prev["groundings"], *groundings]))
            prev["needs_recall"] = prev["needs_recall"] or bool(d.get("needs_recall"))
            prev["lookup_entities"] = list(dict.fromkeys([*prev["lookup_entities"], *(d.get("lookup_entities") or [])]))
        else:
            deliveries_by_actor[aid] = {
                "actor_id": aid,
                "channel": channel,
                "sensory_text": sensory,
                "groundings": groundings,
                "needs_recall": bool(d.get("needs_recall")),
                "lookup_entities": list(d.get("lookup_entities") or []),
            }

    raw_plan = [] if strict_solo else (split.get("speaking_plan") or [])
    speaking_plan: list[list[str]] = []
    for wave in raw_plan:
        if isinstance(wave, list):
            w = [str(x) for x in wave if str(x) in deliveries_by_actor]
            if w:
                speaking_plan.append(w)
        elif isinstance(wave, str) and wave in deliveries_by_actor:
            speaking_plan.append([wave])

    shared_hearing = bool(split.get("shared_hearing")) and not strict_solo
    all_speakers = [aid for w in speaking_plan for aid in w]

    if len(deliveries_by_actor) == 1:
        state["last_actor"] = next(iter(deliveries_by_actor))
    elif all_speakers:
        state["last_actor"] = all_speakers[0]

    # ----------------------------------------------------------
    # Step 2: Dual-Mode Execution (Fast Single vs Isolated Multi / Solo Narrator)
    # ----------------------------------------------------------
    is_fast_single = (
        len(speaking_plan) == 1
        and len(speaking_plan[0]) == 1
        and len(deliveries_by_actor) == 1
        and state["actors"][all_speakers[0]]["present"]
        and not bool(re.search(r"旁白|回顾|不再走原定|决定|新计划|放弃", player_input))
    )

    speeches: list[dict[str, Any]] = []
    stage_out: dict[str, Any] = {
        "place": state["location"],
        "bg_key": "missing",
        "mood_tone": "calm",
        "scene": "",
        "choices": [],
    }
    bg_hint = f"可用背景素材键：{js(available_bg_keys)}" if available_bg_keys else "若无匹配背景素材，bg_key 填 missing。"

    if is_fast_single:
        mode_used = "fast_single"
        aid = all_speakers[0]
        d = deliveries_by_actor[aid]
        sy, us = build_actor_messages(
            state, aid, d["sensory_text"], d["groundings"], d["needs_recall"], fast_single=True
        )
        rec = await caller("fast_single", f"{sy}\n{bg_hint}", us, 450, 0.35)
        usage_records.append({"role": "fast_single", "seconds": rec.seconds, "usage": rec.usage})
        res = rec.result or {}
        stage_out = {
            "place": str(res.get("place") or state["location"]),
            "bg_key": str(res.get("bg_key") or "missing"),
            "mood_tone": str(res.get("mood_tone") or "calm"),
            "scene": str(res.get("scene") or ""),
            "choices": list(res.get("choices") or [])[:4],
        }
        speeches.append({
            "actor_id": aid,
            "name": state["actors"][aid]["name"],
            "channel": d["channel"],
            "expression": str(res.get("expression") or "calm"),
            "line": str(res.get("line") or ""),
        })
    else:
        mode_used = "solo_narrator" if not speaking_plan else "isolated_multi"

        async def _run_director() -> dict[str, Any]:
            dir_sys = f"{DIRECTOR_SYSTEM_BASE}\n作品设定：{state['world_public']}\n{bg_hint}"
            canon_line = f"作者预设骨架（未演不算发生）：{js(state['canon_beats'])}\n" if state["canon_beats"] else ""
            dir_user = (
                f"{canon_line}"
                f"导演隐藏底稿（绝不剧透未演内容）：{state['author_secret']}\n"
                f"当前地点：{state['location']}，在场角色：{[a['name'] for a in state['actors'].values() if a['present']]}，"
                f"通话中：{[state['actors'][x]['name'] for x in state.get('on_call', []) if x in state['actors']]}\n"
                f"玩家实际剧情祖先链（按时间顺序，记录玩家“你”的偏航、目标与放弃项）：{js(state['beat_chain'])}\n"
                f"世界实体账本：{js(state['world_sheet']['entities'])}\n"
                f"最近公开舞台：{js(state['public_beats'][-4:])}\n"
                f"本轮玩家原话：{player_input}"
            )
            r = await caller("director", dir_sys, dir_user, 420, 0.3)
            usage_records.append({"role": "director", "seconds": r.seconds, "usage": r.usage})
            return r.result or {}

        async def _run_actor(aid: str, extra_heard: list[str] | None = None) -> tuple[str, dict[str, Any]]:
            d = deliveries_by_actor[aid]
            sy, us = build_actor_messages(
                state, aid, d["sensory_text"], d["groundings"], d["needs_recall"], extra_heard_wave=extra_heard
            )
            r = await caller(f"actor:{aid}", sy, us, 280, 0.35)
            usage_records.append({"role": f"actor:{aid}", "seconds": r.seconds, "usage": r.usage})
            return aid, (r.result or {})

        if not speaking_plan:
            dres = await _run_director()
            stage_out = {
                "place": str(dres.get("place") or state["location"]),
                "bg_key": str(dres.get("bg_key") or "missing"),
                "mood_tone": str(dres.get("mood_tone") or "calm"),
                "scene": str(dres.get("scene") or ""),
                "beat_update": dres.get("beat_update"),
                "choices": list(dres.get("choices") or [])[:4],
            }
        else:
            # Default parallel: Director + Wave 1 actors run concurrently!
            wave1 = speaking_plan[0]
            dir_task = asyncio.create_task(_run_director())
            w1_tasks = [asyncio.create_task(_run_actor(aid)) for aid in wave1]
            dres = await dir_task
            w1_results = await asyncio.gather(*w1_tasks)
            stage_out = {
                "place": str(dres.get("place") or state["location"]),
                "bg_key": str(dres.get("bg_key") or "missing"),
                "mood_tone": str(dres.get("mood_tone") or "calm"),
                "scene": str(dres.get("scene") or ""),
                "beat_update": dres.get("beat_update"),
                "choices": list(dres.get("choices") or [])[:4],
            }
            heard_so_far: list[str] = []
            for aid, ares in w1_results:
                line = str(ares.get("line") or "")
                speeches.append({
                    "actor_id": aid,
                    "name": state["actors"][aid]["name"],
                    "channel": deliveries_by_actor[aid]["channel"],
                    "expression": str(ares.get("expression") or "calm"),
                    "line": line,
                })
                if shared_hearing and line:
                    heard_so_far.append(f"{state['actors'][aid]['name']}刚说：{line}")

            for wave in speaking_plan[1:]:
                wn_results = await asyncio.gather(*(_run_actor(aid, extra_heard=heard_so_far) for aid in wave))
                for aid, ares in wn_results:
                    line = str(ares.get("line") or "")
                    speeches.append({
                        "actor_id": aid,
                        "name": state["actors"][aid]["name"],
                        "channel": deliveries_by_actor[aid]["channel"],
                        "expression": str(ares.get("expression") or "calm"),
                        "line": line,
                    })
                    if shared_hearing and line:
                        heard_so_far.append(f"{state['actors'][aid]['name']}刚说：{line}")

    # Sync location from Director if Splitter missed a solo move
    if not split.get("location_change") and stage_out.get("place") and str(stage_out["place"]).strip():
        state["location"] = str(stage_out["place"]).strip()[:120]

    # Attach present stage sprites list for frontend layered rendering
    stage_out["on_stage"] = [
        {
            "actor_id": a["id"],
            "name": a["name"],
            "expression": next((s["expression"] for s in speeches if s["actor_id"] == a["id"]), "calm"),
        }
        for a in state["actors"].values()
        if a["present"]
    ]
    stage_out["on_call"] = [
        {"actor_id": aid, "name": state["actors"][aid]["name"]}
        for aid in state.get("on_call") or []
        if aid in state["actors"]
    ]

    # Append Elastic Beat Graph node if major beat occurred
    bu = stage_out.get("beat_update")
    if isinstance(bu, dict) and (bu.get("goal") or bu.get("abandoned") or bu.get("place")):
        state["beat_chain"].append({
            "turn": turn_idx,
            "place": str(bu.get("place") or state["location"]),
            "goal": str(bu.get("goal") or ""),
            "abandoned": str(bu.get("abandoned") or ""),
            "origin_quote": str(bu.get("origin_quote") or player_input[:45]),
        })

    user_wall_s = round(time.perf_counter() - t0, 3)

    # ----------------------------------------------------------
    # Step 3: Deterministic Commit to Isolated DB (`xingmeng_theater_v3`)
    # ----------------------------------------------------------
    turn_row = TheaterTurn(
        session_id=session.id,
        branch_id=branch_id,
        parent_turn_id=state["parent_turn_id"],
        turn_index=turn_idx,
        revision=1,
        player_input=player_input,
        explicit_action_json=explicit_action,
        mode_used=mode_used,
        location_name=state["location"],
        stage_json=stage_out,
        speeches_json=speeches,
        splitter_json=split,
        audit_json={
            "user_wall_s": user_wall_s,
            "meta_sanitized": meta_sanitized,
            "lookups": {aid: d["lookup_entities"] for aid, d in deliveries_by_actor.items() if d["lookup_entities"]},
            "usage": usage_records,
            **prompt_audit,
        },
    )
    db.add(turn_row)
    await db.flush()

    branch = await db.get(TheaterBranch, branch_id)
    if branch is not None:
        branch.head_turn_id = turn_row.id
        branch.turn_count = turn_idx

    speech_map = {sp["actor_id"]: sp["line"] for sp in speeches}
    affected_actors: list[str] = []
    seq = 0
    for aid, d in deliveries_by_actor.items():
        affected_actors.append(aid)
        ev_content = d["sensory_text"]
        if d["groundings"]:
            ev_content += " | 亲眼所见：" + "；".join(d["groundings"])
        seq += 1
        in_row = TheaterActorEvent(
            session_id=session.id,
            branch_id=branch_id,
            turn_id=turn_row.id,
            turn_revision=turn_row.revision,
            turn_index=turn_idx,
            seq=seq,
            actor_id=aid,
            kind="item_reveal" if d["groundings"] else "sensory_in",
            channel=d["channel"],
            source="player",
            location_name=state["location"],
            content=ev_content,
        )
        db.add(in_row)
        state["inboxes"].setdefault(aid, []).append({
            "event_id": str(in_row.id),
            "turn": turn_idx,
            "seq": seq,
            "kind": in_row.kind,
            "channel": d["channel"],
            "source": "player",
            "location": state["location"],
            "content": ev_content,
        })
        if speech_map.get(aid):
            seq += 1
            say_row = TheaterActorEvent(
                session_id=session.id,
                branch_id=branch_id,
                turn_id=turn_row.id,
                turn_revision=turn_row.revision,
                turn_index=turn_idx,
                seq=seq,
                actor_id=aid,
                kind="self_say",
                channel=d["channel"],
                source=aid,
                location_name=state["location"],
                content=f"本人当时说：{speech_map[aid]}",
            )
            db.add(say_row)
            state["inboxes"][aid].append({
                "event_id": str(say_row.id),
                "turn": turn_idx,
                "seq": seq,
                "kind": "self_say",
                "channel": d["channel"],
                "source": aid,
                "location": state["location"],
                "content": say_row.content,
            })

    if shared_hearing and len(deliveries_by_actor) >= 2:
        for aid in deliveries_by_actor:
            for other_id, other_line in speech_map.items():
                if other_id != aid and other_line:
                    seq += 1
                    other_name = state["actors"][other_id]["name"]
                    h_row = TheaterActorEvent(
                        session_id=session.id,
                        branch_id=branch_id,
                        turn_id=turn_row.id,
                        turn_revision=turn_row.revision,
                        turn_index=turn_idx,
                        seq=seq,
                        actor_id=aid,
                        kind="heard_other",
                        channel=deliveries_by_actor[aid]["channel"],
                        source=other_id,
                        location_name=state["location"],
                        content=f"回答结束后亲耳听{other_name}（{other_id}）说：{other_line}",
                    )
                    db.add(h_row)
                    state["inboxes"][aid].append({
                        "event_id": str(h_row.id),
                        "turn": turn_idx,
                        "seq": seq,
                        "kind": "heard_other",
                        "channel": h_row.channel,
                        "source": other_id,
                        "location": state["location"],
                        "content": h_row.content,
                    })

    is_private_dm_only = (
        len(deliveries_by_actor) == 1
        and deliveries_by_actor[next(iter(deliveries_by_actor))]["channel"] in ("私信", "短信", "电话")
    )
    beat_summary = stage_out.get("scene") or (f"在{state['location']}推进" if is_private_dm_only else player_input[:60])
    state["public_beats"].append({"turn": turn_idx, "location": state["location"], "summary": beat_summary})
    state["public_beats"] = state["public_beats"][-12:]

    state["world_turn_log"].append({
        "turn": turn_idx,
        "place": state["location"],
        "player": player_input,
        "speeches": [{"id": s["actor_id"], "line": s["line"]} for s in speeches],
    })

    # ----------------------------------------------------------
    # Step 4: Batched / Immediate Delta Consolidation (WAL protects deferred turns!)
    # ----------------------------------------------------------
    updated_belief_actors: set[str] = set(newly_created_actors)
    if consolidate_mode in ("batched", "immediate"):
        bg_tasks: list[Awaitable[Any]] = []
        batch_every = max(1, int(session.batch_every or 4))

        world_lag = turn_idx - int(state["world_sheet"].get("watermark_turn") or 0)
        has_signal = bool(re.search(r"[“”\"'「」\d]", player_input))
        if consolidate_mode == "immediate" or world_lag >= batch_every or (has_signal and world_lag >= 2) or split.get("location_change"):
            bg_tasks.append(_flush_world_sheet(caller, state, usage_records))

        actors_to_consolidate: list[str] = []
        for aid in dict.fromkeys(affected_actors):
            wm = int(state["belief_sheets"][aid].get("watermark_turn") or 0)
            uncons_cnt = sum(1 for ev in (state["inboxes"].get(aid) or []) if ev["turn"] > wm)
            if consolidate_mode == "immediate" or uncons_cnt >= max(4, batch_every + 1):
                actors_to_consolidate.append(aid)
                bg_tasks.append(_consolidate_actor_delta(caller, state, aid, usage_records))

        if bg_tasks:
            await asyncio.gather(*bg_tasks)
            updated_belief_actors.update(actors_to_consolidate)

    w_wm = int(state["world_sheet"].get("watermark_turn") or 0)
    if len(state["world_turn_log"]) > 16:
        state["world_turn_log"] = [x for x in state["world_turn_log"] if x["turn"] > w_wm]

    # Persist point-in-time WorldSnapshot + updated ActorBelief snapshots bound to this turn
    db.add(
        TheaterWorldSnapshot(
            session_id=session.id,
            branch_id=branch_id,
            turn_id=turn_row.id,
            turn_revision=turn_row.revision,
            turn_index=turn_idx,
            location_name=state["location"],
            actors_json=state["actors"],
            on_call_json=state["on_call"],
            last_actor_id=state["last_actor"],
            world_watermark_turn=int(state["world_sheet"].get("watermark_turn") or 0),
            world_entities_json=state["world_sheet"].get("entities") or [],
            beat_chain_json=state["beat_chain"],
            public_beats_json=state["public_beats"],
            pending_world_log_json=state["world_turn_log"],
        )
    )
    for aid in updated_belief_actors:
        bs = state["belief_sheets"][aid]
        db.add(
            TheaterActorBelief(
                session_id=session.id,
                branch_id=branch_id,
                turn_id=turn_row.id,
                turn_revision=turn_row.revision,
                turn_index=turn_idx,
                actor_id=aid,
                watermark_turn=int(bs.get("watermark_turn") or 0),
                pinned_anchors_json=bs.get("pinned_anchors") or [],
                entity_beliefs_json=bs.get("entity_beliefs") or [],
                archived_beliefs_json=bs.get("archived_beliefs") or [],
            )
        )

    turn_row.audit_json = {**(turn_row.audit_json or {}), "usage": usage_records}
    await db.flush()

    return {
        "turn_id": str(turn_row.id),
        "branch_id": str(branch_id),
        "turn_index": turn_idx,
        "revision": turn_row.revision,
        "mode_used": mode_used,
        "location": state["location"],
        "stage": stage_out,
        "speeches": speeches,
        "beat_chain_len": len(state["beat_chain"]),
        "user_wall_s": user_wall_s,
        "usage": usage_records,
    }
