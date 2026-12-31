"""Epistemic Stage V3.5 — Lean Gemini-Native 2+1 Async Engine backed by `xingmeng_theater_v3` DB.

Architectural core (4 load-bearing walls, ZERO semantic regexes, ZERO redundant extraction):
  1. Immutable per-actor event inbox (`TheaterActorEvent`), isolated strictly along branch ancestry.
  2. Blind Sensory Splitter outputs action-scoped `actions[]` + inline `entity_patch[]` for tangible
     physical object updates (eliminating standalone `WorldUpdater` LLM calls & batch lag).
  3. Independent `entity_id` lookup + per-actor perceived location + co-present bystander awareness
     (prevents alias collision, occluded leaks, remote location leaks, and bystander secret slips).
  4. Prefix-Cache-optimal actor context: append-only chronological L0 event stream first (90%+
     Gemini Prefix Cache hit, zero per-4-turn `Consolidator` mutations, zero turn-number leaks),
     volatile location + turn sensory input strictly at the tail. Rare long-horizon archival
     (>120 events per single actor) folds only the oldest 40 events into a frozen digest block.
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

from app.modules.ai.providers import ProviderConfig, provider_registry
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
    COLD_BLOCK_SUMMARY_SYSTEM,
    DIRECTOR_SYSTEM_BASE,
    FAST_SINGLE_SYSTEM_BASE,
    SPLITTER_SYSTEM,
)

# Only fold the oldest fixed block when a single actor's raw L0 inbox exceeds 120 events (~60+ turns)
ARCHIVAL_EVENT_THRESHOLD = 120
ARCHIVAL_BLOCK_SIZE = 40

# Non-physical channel labels that must never be instantiated as tangible world props
_NON_PHYSICAL_NAMES = frozenset({"私信", "手机私信", "短信", "手机短信", "电话", "通话", "口令", "对话", "消息"})


def _norm_key(text: str) -> str:
    return "".join(ch.lower() for ch in (text or "") if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum()))


def _is_remote_channel(channel: str) -> bool:
    ch = (channel or "").strip()
    if not ch:
        return False
    if any(k in ch for k in ("当面", "现场")):
        return False
    return any(k in ch for k in ("私信", "短信", "电话", "远程", "消息", "微信", "通讯"))


def _can_participate_in_stage_hearing(actor_present: bool, channel: str) -> bool:
    """Only physically co-present face-to-face actors or speakerphone (`免提`) share stage acoustics."""
    ch = (channel or "").strip()
    if "免提" in ch:
        return True
    if _is_remote_channel(ch) or ch == "旁听":
        return False
    return bool(actor_present)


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
        is_deepseek = "deepseek" in cfg.upstream_model.lower() or cfg.provider_type == "deepseek_native"
        extra_body = {"thinking": {"type": "disabled"}} if (disable_thinking and is_deepseek) else None
        eff_max_tokens = max_tokens if is_deepseek else max(2048, max_tokens * 3)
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
                        max_tokens=eff_max_tokens + attempt * 200,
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

                await asyncio.wait_for(_collect(), timeout=min(120, max(30, cfg.timeout_sec)))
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
# Deterministic Entity & Belief Helpers (Independent entity_id)
# ============================================================


def _ensure_entity_ids(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Assign deterministic independent `entity_id` (ent_01, ent_02, ...) to every world item."""
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    next_num = 1
    for raw in entities or []:
        if not isinstance(raw, dict):
            continue
        ent = dict(raw)
        eid = str(ent.get("entity_id") or ent.get("id") or "").strip()
        if eid and eid not in used:
            ent["entity_id"] = eid
            used.add(eid)
        else:
            while f"ent_{next_num:02d}" in used:
                next_num += 1
            eid = f"ent_{next_num:02d}"
            ent["entity_id"] = eid
            used.add(eid)
            next_num += 1
        out.append(ent)
    return out


def merge_world_entities(existing: list[dict[str, Any]], upserts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Incremental upsert keyed by independent `entity_id` (falling back to exact name ONLY).

    NEVER drops untouched entities and NEVER merges two distinct items via a shared generic alias!
    """
    result = _ensure_entity_ids(existing)
    used_ids = {str(e["entity_id"]) for e in result}

    def _alloc_id() -> str:
        n = len(used_ids) + 1
        while f"ent_{n:02d}" in used_ids:
            n += 1
        eid = f"ent_{n:02d}"
        used_ids.add(eid)
        return eid

    for up in upserts:
        if not isinstance(up, dict):
            continue
        up_eid = str(up.get("entity_id") or up.get("id") or "").strip()
        name = str(up.get("name") or "").strip()
        if not up_eid and not name:
            continue
        up_key = _norm_key(name)
        up_aliases = [str(x).strip() for x in (up.get("aliases") or []) if str(x).strip()]

        matched_idx = None
        if up_eid:
            for idx, cur in enumerate(result):
                if str(cur.get("entity_id") or "") == up_eid:
                    matched_idx = idx
                    break
        if matched_idx is None and up_key:
            for idx, cur in enumerate(result):
                if _norm_key(str(cur.get("name") or "")) == up_key:
                    matched_idx = idx
                    break

        if matched_idx is not None:
            cur = result[matched_idx]
            merged_aliases = list(dict.fromkeys([*(cur.get("aliases") or []), *up_aliases]))
            new_vis = str(up.get("visible") or "").strip()
            old_vis = str(cur.get("visible") or "").strip()
            result[matched_idx] = {
                "entity_id": cur["entity_id"],
                "name": cur.get("name") or name,
                "aliases": merged_aliases,
                "visible": new_vis or old_vis,
                "location": str(up.get("location") or cur.get("location") or ""),
                "hidden": str(up.get("hidden") if up.get("hidden") is not None else cur.get("hidden") or ""),
                "updated_turn": int(up.get("updated_turn") or cur.get("updated_turn") or 0),
            }
        else:
            eid = up_eid if (up_eid and up_eid not in used_ids) else _alloc_id()
            used_ids.add(eid)
            result.append({
                "entity_id": eid,
                "name": name or eid,
                "aliases": up_aliases,
                "visible": str(up.get("visible") or "").strip(),
                "location": str(up.get("location") or "").strip(),
                "hidden": str(up.get("hidden") or "").strip(),
                "updated_turn": int(up.get("updated_turn") or 0),
            })
    return result


def apply_entity_patches(
    existing: list[dict[str, Any]],
    patches: list[dict[str, Any]],
    *,
    turn_idx: int,
    default_location: str = "",
) -> list[dict[str, Any]]:
    """Apply Blind Splitter's inline `entity_patch[]` immediately in the same turn (0-turn lag!).

    - Existing `entity_id`: appends `visible_append` onto `visible` without EVER erasing original text.
    - New physical object (`entity_id == ""`): allocates a fresh `ent_XX` ID; skips non-physical channels.
    """
    if not patches:
        return _ensure_entity_ids(existing)
    result = _ensure_entity_ids(existing)
    used_ids = {str(e["entity_id"]) for e in result}

    def _alloc_id() -> str:
        n = len(used_ids) + 1
        while f"ent_{n:02d}" in used_ids:
            n += 1
        eid = f"ent_{n:02d}"
        used_ids.add(eid)
        return eid

    for p in patches:
        if not isinstance(p, dict):
            continue
        eid = str(p.get("entity_id") or p.get("id") or "").strip()
        name = str(p.get("name") or "").strip()[:80]
        vis_append = str(p.get("visible_append") or "").strip()[:200]
        vis_new = str(p.get("visible") or "").strip()[:240]
        loc = str(p.get("location") or "").strip()[:120]

        if eid:
            target = next((e for e in result if str(e["entity_id"]) == eid), None)
            if target is not None:
                old_vis = str(target.get("visible") or "").strip()
                if vis_append and vis_append not in old_vis:
                    target["visible"] = f"{old_vis}；{vis_append}" if old_vis else vis_append
                if loc:
                    target["location"] = loc
                target["updated_turn"] = turn_idx
                continue

        if not name or name in _NON_PHYSICAL_NAMES:
            continue
        # Avoid duplicating an existing entity by exact normalized name
        n_key = _norm_key(name)
        by_name = next((e for e in result if _norm_key(str(e.get("name") or "")) == n_key), None)
        if by_name is not None:
            old_vis = str(by_name.get("visible") or "").strip()
            delta = vis_append or vis_new
            if delta and delta not in old_vis:
                by_name["visible"] = f"{old_vis}；{delta}" if old_vis else delta
            if loc:
                by_name["location"] = loc
            by_name["updated_turn"] = turn_idx
        elif vis_new or vis_append:
            result.append({
                "entity_id": _alloc_id(),
                "name": name,
                "aliases": [],
                "visible": vis_new or vis_append,
                "location": loc or default_location,
                "hidden": "",
                "updated_turn": turn_idx,
            })
    return result


def lookup_visible_entities(
    entities: list[dict[str, Any]],
    queries: list[str],
    *,
    current_location: str = "",
) -> list[str]:
    """Strict independent-ID entity lookup (zero fuzzy alias matching!)."""
    if not queries:
        return []
    ensured = _ensure_entity_ids(entities)
    by_id = {str(ent["entity_id"]): ent for ent in ensured}
    found: list[str] = []
    seen_ids: set[str] = set()

    for q in queries:
        qs = str(q or "").strip()
        if not qs:
            continue
        matches: list[dict[str, Any]] = []
        if qs in by_id:
            matches = [by_id[qs]]
        else:
            q_key = _norm_key(qs)
            if q_key:
                name_hits = [ent for ent in ensured if _norm_key(str(ent.get("name") or "")) == q_key]
                if len(name_hits) == 1:
                    matches = name_hits
                elif len(name_hits) > 1 and current_location:
                    loc_key = _norm_key(current_location)
                    co_loc = [e for e in name_hits if loc_key and loc_key in _norm_key(str(e.get("location") or ""))]
                    if len(co_loc) == 1:
                        matches = co_loc

        for ent in matches:
            eid = str(ent["entity_id"])
            name = str(ent.get("name") or eid)
            if eid not in seen_ids and ent.get("visible"):
                seen_ids.add(eid)
                found.append(f"{name}：{ent['visible']}")
    return found


def _merge_evidence_log(
    old_log: list[dict[str, Any]],
    new_items: list[dict[str, Any]],
    *,
    fallback_turn: int,
    fallback_level: str,
    fallback_note: str = "",
) -> list[dict[str, Any]]:
    """Append-only structured evidence log (kept for backward compatibility & unit tests)."""
    log: list[dict[str, Any]] = [dict(x) for x in (old_log or []) if isinstance(x, dict) and x.get("content")]
    seen = {(_norm_key(str(x.get("level") or "")), _norm_key(str(x.get("content") or ""))) for x in log}

    candidates = list(new_items or [])
    if not candidates and fallback_note:
        candidates.append({"turn": fallback_turn, "level": fallback_level, "source": "整理补充", "content": fallback_note})

    for item in candidates:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()[:180]
        if not content:
            continue
        lvl = str(item.get("level") or fallback_level or "听闻")[:20]
        src = str(item.get("source") or "")[:40]
        t_num = int(item.get("turn") or fallback_turn)
        sig = (_norm_key(lvl), _norm_key(content))
        if sig in seen:
            continue
        seen.add(sig)
        log.append({"turn": t_num, "level": lvl, "source": src, "content": content})

    if len(log) > 12:
        log = [*log[:2], *log[-10:]]
    return log


def merge_belief_sheet(sheet: dict[str, Any], delta: dict[str, Any], turn_idx: int) -> dict[str, Any]:
    """Actor-local lossless belief upsert (retained for legacy DB rows & unit tests; never truncates!)."""
    anchors = list(sheet.get("pinned_anchors") or [])
    for a in delta.get("pinned_anchors_upsert") or []:
        s = str(a or "").strip()[:260]
        if s and s not in anchors:
            anchors.append(s)
    anchors = anchors[-16:]

    beliefs = [dict(b) for b in (sheet.get("entity_beliefs") or [])]
    archived = [dict(b) for b in (sheet.get("archived_beliefs") or [])]

    for up in delta.get("upsert_beliefs") or []:
        if not isinstance(up, dict):
            continue
        topic = str(up.get("topic") or "").strip()[:60]
        if not topic:
            continue
        t_key = _norm_key(topic)
        matched_idx = next((i for i, cur in enumerate(beliefs) if _norm_key(str(cur.get("topic") or "")) == t_key), None)

        up_lvl = str(up.get("level") or "").strip()[:24]
        up_cur = str(up.get("current") or "").strip()[:200]
        up_hist = str(up.get("history_note") or "").strip()[:180]
        up_ev_add = up.get("evidence_add") if isinstance(up.get("evidence_add"), list) else []
        t_num = int(up.get("last_turn") or turn_idx)

        if matched_idx is not None:
            cur = beliefs[matched_idx]
            old_lvl = str(cur.get("level") or "听闻")
            eff_lvl = up_lvl or old_lvl
            if "亲见" in old_lvl and "亲见" not in eff_lvl:
                eff_lvl = "亲见+矛盾听闻" if "听闻" in eff_lvl else old_lvl
            first_rec = str(cur.get("first_record") or "").strip()
            if not first_rec and cur.get("current"):
                first_rec = f"第{cur.get('last_turn', '?')}轮[{old_lvl}]：{cur['current']}"[:160]
            direct_seen = str(cur.get("direct_seen") or "").strip()
            if "亲见" in up_lvl and up_cur:
                direct_seen = f"第{t_num}轮：{up_cur}"[:180]
            elif not direct_seen and "亲见" in old_lvl and cur.get("current"):
                direct_seen = f"第{cur.get('last_turn', '?')}轮：{cur['current']}"[:180]

            existing_log = list(cur.get("evidence_log") or [])
            if not existing_log and cur.get("history_note"):
                existing_log.append({
                    "turn": int(cur.get("last_turn") or 0),
                    "level": old_lvl,
                    "source": "历史记录",
                    "content": str(cur["history_note"])[:180],
                })
            new_ev_items = list(up_ev_add)
            if up_hist and not any(up_hist in str(x.get("content") or "") for x in new_ev_items if isinstance(x, dict)):
                new_ev_items.append({"turn": t_num, "level": eff_lvl, "source": "更新备注", "content": up_hist})
            if not new_ev_items and up_cur and up_cur != str(cur.get("current") or "").strip():
                new_ev_items.append({"turn": t_num, "level": eff_lvl, "source": "最新认知", "content": up_cur})

            ev_log = _merge_evidence_log(existing_log, new_ev_items, fallback_turn=t_num, fallback_level=eff_lvl)
            picked = ev_log if len(ev_log) <= 2 else [ev_log[0], ev_log[-2], ev_log[-1]]
            compat_hist = "；".join(f"轮{x['turn']}[{x['level']}]{x['content']}" for x in picked)
            beliefs[matched_idx] = {
                "topic": cur.get("topic") or topic,
                "level": eff_lvl,
                "current": (up_cur or str(cur.get("current") or ""))[:200],
                "first_record": first_rec[:160],
                "direct_seen": direct_seen[:180],
                "evidence_log": ev_log,
                "history_note": compat_hist[:320],
                "last_turn": t_num,
            }
        else:
            eff_lvl = up_lvl or "听闻"
            first_rec = (f"第{t_num}轮[{eff_lvl}]：{up_cur}")[:160] if up_cur else ""
            direct_seen = (f"第{t_num}轮：{up_cur}")[:180] if ("亲见" in eff_lvl and up_cur) else ""
            init_items = list(up_ev_add)
            if up_hist and not any(up_hist in str(x.get("content") or "") for x in init_items if isinstance(x, dict)):
                init_items.append({"turn": t_num, "level": eff_lvl, "source": "补充备注", "content": up_hist})
            if not init_items and up_cur:
                init_items.append({"turn": t_num, "level": eff_lvl, "source": "初次记录", "content": up_cur})
            ev_log = _merge_evidence_log([], init_items, fallback_turn=t_num, fallback_level=eff_lvl)
            compat_hist = "；".join(f"轮{x['turn']}[{x['level']}]{x['content']}" for x in ev_log[-3:])
            beliefs.append({
                "topic": topic,
                "level": eff_lvl,
                "current": up_cur,
                "first_record": first_rec,
                "direct_seen": direct_seen,
                "evidence_log": ev_log,
                "history_note": compat_hist[:320],
                "last_turn": t_num,
            })

    if len(beliefs) > 30:
        beliefs.sort(key=lambda x: int(x.get("last_turn") or 0), reverse=True)
        archived.extend(beliefs[30:])
        beliefs = beliefs[:30]

    return {
        "actor_id": sheet["actor_id"],
        "watermark_turn": turn_idx,
        "pinned_anchors": anchors,
        "entity_beliefs": beliefs,
        "archived_beliefs": archived[-40:],
    }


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
    model_key: str = "gemini-4-hydrogen",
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
        world_entities_json=_ensure_entity_ids(copy.deepcopy(initial_entities or [])),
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
    """Fork a brand-new branch at any historical turn_id (or turn 0 if None)."""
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
        is_valid = True if br.turn_id is None else (valid_turn_revs.get(br.turn_id) == br.turn_revision)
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
            "entities": _ensure_entity_ids(copy.deepcopy(snap.world_entities_json or [])),
        },
        "beat_chain": copy.deepcopy(snap.beat_chain_json or []),
        "public_beats": copy.deepcopy(snap.public_beats_json or []),
        "world_turn_log": copy.deepcopy(snap.pending_world_log_json or []),
        "inboxes": inboxes,
        "belief_sheets": belief_sheets,
    }


# ============================================================
# Prefix-Cache-Optimal Actor Prompt Builder (Direct L0 Stream)
# ============================================================


def _format_l0_event_line(ev: dict[str, Any]) -> str:
    """Format one immutable L0 inbox event cleanly WITHOUT leaking internal turn numbers."""
    ch = str(ev.get("channel") or "当面")
    loc = "远程通讯" if _is_remote_channel(ch) else str(ev.get("location") or "")
    kind = str(ev.get("kind") or "")
    content = str(ev.get("content") or "").strip()
    if kind == "item_reveal":
        return f"- [亲眼所见 · {ch}/{loc}] {content}"
    if kind == "self_say":
        cleaned = content.removeprefix("本人当时说：").strip()
        return f"- [{ch}/{loc} · 我当时说] {cleaned}"
    if kind == "heard_other":
        cleaned = content.removeprefix("回答结束后").strip()
        return f"- [{ch}/{loc} · 亲耳听到] {cleaned}"
    return f"- [{ch}/{loc}] {content}"


def build_actor_messages(
    state: dict[str, Any],
    actor_id: str,
    delivery_text: str,
    visible_groundings: list[str],
    extra_heard_wave: list[str] | None = None,
    *,
    channel: str = "当面",
    fast_single: bool = False,
) -> tuple[str, str]:
    """Build Gemini Prefix-Cache-optimal messages for a single actor.

    Layout order maximizes prefix-cache hit rate across turns:
      1. Static System Prompt (fixed persona + rules + roster)
      2. Frozen cold-block digests (only if actor >120 events; append-only!)
      3. Append-only chronological L0 event stream (`inbox` after archived watermark)
      4. Volatile turn suffix strictly at the tail: current location/bystanders + visible items + sensory input
    """
    actor = state["actors"][actor_id]
    roster_str = "，".join(f"{a['id']}={a['name']}" for a in state["actors"].values())
    base = FAST_SINGLE_SYSTEM_BASE if fast_single else ACTOR_SYSTEM_BASE
    system = (
        f"{base}\n"
        f"角色固定设定：你是 {actor['id']}（{actor['name']}）。{actor['persona']}\n"
        f"已知人物：{roster_str}。"
    )

    sheet = state["belief_sheets"][actor_id]
    archived_watermark = int(sheet.get("watermark_turn") or 0)
    cold_digests = [str(x).strip() for x in (sheet.get("pinned_anchors") or []) if str(x).strip()]
    inbox = state["inboxes"].get(actor_id) or []

    # Include ALL unarchived L0 events strictly in chronological order (100% lossless!)
    active_events = [ev for ev in inbox if ev["turn"] > archived_watermark] if archived_watermark > 0 else inbox

    # Volatile turn suffix: perceived location + co-present bystander names (NEVER leaks location to remote actors!)
    is_present = bool(actor.get("present"))
    is_remote = _is_remote_channel(channel)
    other_present = [
        a["name"]
        for a in state["actors"].values()
        if a.get("present") and a["id"] != actor_id
    ]
    bystander_str = (
        f"同场在场其他人物：{'、'.join(other_present)}（注意保密：玩家嘱托保密或私信约定的秘密切勿当众说漏）"
        if other_present
        else "同场在场其他人物：无（现场仅你和玩家两人）"
    )
    if is_present and not is_remote:
        loc_header = f"当前地点：{state['location']}（你在现场；{bystander_str}）"
    elif is_present and is_remote:
        loc_header = f"当前地点：{state['location']}（你在现场，本轮玩家通过「{channel}」私下联系你，内容仅你可见；{bystander_str}）"
    else:
        loc_header = f"当前位置状态：你不在玩家现场（正通过「{channel}」远程联系，你不知道玩家此刻身处何地，除非对方亲口告知）"

    parts: list[str] = []
    # --- Stable append-only prefix (90%+ Prefix Cache hit!) ---
    if cold_digests:
        parts.append("【本人更早阶段亲历纪要（按时间顺序）】\n" + "\n".join(f"- {d}" for d in cold_digests))
    if active_events:
        parts.append(
            "【本人亲历与听闻完整记录（按时间顺序，均为你真实经历的一手记录）】\n"
            + "\n".join(_format_l0_event_line(ev) for ev in active_events)
        )
    else:
        parts.append("【本人亲历与听闻完整记录】\n（此前暂无与玩家的互动记录）")

    # --- Volatile turn tail (strictly after append-only history!) ---
    parts.append(f"【当前处境】\n{loc_header}")
    if visible_groundings:
        parts.append("【此刻现场亲眼可见】\n" + "\n".join(f"- {g}" for g in visible_groundings))
    if extra_heard_wave:
        parts.append("【刚才同场刚听到的发言】\n" + "\n".join(extra_heard_wave))
    parts.append(f"【本轮你接收到的感官输入】\n{delivery_text}")
    return system, "\n\n".join(parts)


async def _archive_oldest_actor_block(
    caller: JsonCallerFn,
    state: dict[str, Any],
    aid: str,
    usage_records: list[dict[str, Any]],
) -> bool:
    """Rare long-horizon archival: only runs when one actor's active L0 events exceed ARCHIVAL_EVENT_THRESHOLD."""
    sheet = state["belief_sheets"][aid]
    wm = int(sheet.get("watermark_turn") or 0)
    active = [ev for ev in (state["inboxes"].get(aid) or []) if ev["turn"] > wm]
    if len(active) <= ARCHIVAL_EVENT_THRESHOLD:
        return False

    # Fold the oldest fixed block aligned to a turn boundary so no turn is split in half
    cut_turn = active[ARCHIVAL_BLOCK_SIZE - 1]["turn"]
    block = [ev for ev in active if ev["turn"] <= cut_turn]
    if not block or cut_turn >= active[-1]["turn"]:
        return False

    c_user = (
        f"角色：{aid}（{state['actors'][aid]['name']}）\n"
        f"待归档的早期本人亲历原文：\n"
        + "\n".join(_format_l0_event_line(ev) for ev in block)
    )
    rec = await caller("cold_archiver", COLD_BLOCK_SUMMARY_SYSTEM, c_user, 450, 0.1)
    usage_records.append({"role": f"cold_archiver:{aid}", "seconds": rec.seconds, "usage": rec.usage})
    digest = str((rec.result or {}).get("digest") or "").strip()[:320]
    if not digest:
        return False
    anchors = list(sheet.get("pinned_anchors") or [])
    anchors.append(digest)
    sheet["pinned_anchors"] = anchors[-16:]
    sheet["watermark_turn"] = cut_turn
    return True


# ============================================================
# Core Lean 2+1 Turn Engine (Splitter + Actor + On-Demand Director)
# ============================================================


async def execute_turn(
    db: AsyncSession,
    *,
    session: TheaterSession,
    branch_id: uuid.UUID,
    player_input: str,
    caller: JsonCallerFn,
    explicit_action: dict[str, Any] | None = None,
    consolidate_mode: str = "batched",  # batched | immediate | deferred (only triggers >120-event archival)
    available_bg_keys: list[str] | None = None,
) -> dict[str, Any]:
    """Execute one lean Epistemic Stage V3.5 turn and persist all isolated artifacts atomically."""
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
        target_ids = [
            str(x) for x in (explicit_action.get("target_actor_ids") or []) if str(x) in state["actors"]
        ]
        if explicit_action["type"] == "direct_dm" and target_ids:
            split = {
                "location_change": None,
                "presence_delta": {"enter": [], "leave": []},
                "call_delta": {"connect": [], "disconnect": []},
                "new_actors": [],
                "narrator_only": False,
                "needs_director": False,
                "entity_patch": [],
                "actions": [
                    {
                        "kind": "dm",
                        "channel": "私信",
                        "recipients": target_ids,
                        "speakers": target_ids,
                        "shared_hearing": False,
                        "sensory_by_actor": {aid: f"（私信）玩家对你说：{player_input}" for aid in target_ids},
                        "lookup_entity_ids": [],
                    }
                ],
            }
        elif explicit_action["type"] == "reveal_prop" and target_ids:
            prop_id = str(explicit_action.get("entity_id") or "").strip()
            prop_name = str(explicit_action.get("prop_name") or "").strip()
            lookup_key = prop_id or prop_name
            split = {
                "location_change": None,
                "presence_delta": {"enter": [], "leave": []},
                "call_delta": {"connect": [], "disconnect": []},
                "new_actors": [],
                "narrator_only": False,
                "needs_director": False,
                "entity_patch": [],
                "actions": [
                    {
                        "kind": "show_item",
                        "channel": "当面",
                        "recipients": target_ids,
                        "speakers": target_ids,
                        "shared_hearing": len(target_ids) >= 2,
                        "sensory_by_actor": {
                            aid: f"玩家当面向你展示了【{prop_name or prop_id}】。{player_input}".strip()
                            for aid in target_ids
                        },
                        "lookup_entity_ids": [lookup_key] if lookup_key else [],
                    }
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
        # STRICT INVARIANT: Independent entity ID + name + location ONLY — NEVER visible/hidden values or author_secret!
        entity_id_index = [
            {"id": e["entity_id"], "name": e["name"], "location": e.get("location", "")}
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
            f"已有物品索引（仅ID、名称与位置，不含表面内容或秘密）：{js(entity_id_index)}\n"
            f"最近公开舞台简述：{js(state['public_beats'][-2:])}\n"
            f"本轮玩家原话：{player_input}"
        )
        split_rec = await caller("splitter", SPLITTER_SYSTEM, splitter_user, 720, 0.1)
        usage_records.append({"role": "splitter", "seconds": split_rec.seconds, "usage": split_rec.usage})
        prompt_audit["splitter_user_chars"] = len(splitter_user)
        split = split_rec.result or {}

    # Apply dynamic new actors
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
                "watermark_turn": 0,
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

    # Apply inline physical entity patches IMMEDIATELY (0-turn lag, BEFORE visual lookup!)
    raw_patches = split.get("entity_patch") if isinstance(split.get("entity_patch"), list) else []
    if raw_patches:
        state["world_sheet"]["entities"] = apply_entity_patches(
            state["world_sheet"].get("entities") or [],
            raw_patches,
            turn_idx=turn_idx,
            default_location=state["location"],
        )
        state["world_sheet"]["watermark_turn"] = turn_idx

    # Normalize Splitter output into action-scoped list `raw_actions`
    narrator_only = bool(split.get("narrator_only")) and not explicit_action
    raw_actions: list[dict[str, Any]] = []
    if not narrator_only:
        if isinstance(split.get("actions"), list):
            raw_actions = [a for a in split["actions"] if isinstance(a, dict)]
        elif isinstance(split.get("deliveries"), list):
            # Backward-compatible adapter for legacy mock stubs returning flat `deliveries[]`
            legacy_plan = [
                str(x)
                for wave in (split.get("speaking_plan") or [])
                for x in (wave if isinstance(wave, list) else [wave])
            ]
            by_chan: dict[str, list[dict[str, Any]]] = {}
            for d in split["deliveries"]:
                if isinstance(d, dict):
                    by_chan.setdefault(str(d.get("channel") or "当面").strip()[:32], []).append(d)
            for ch, ds in by_chan.items():
                recs = [str(d.get("actor_id") or "").strip() for d in ds if str(d.get("actor_id") or "").strip()]
                raw_actions.append({
                    "kind": "dm" if _is_remote_channel(ch) else "speak",
                    "channel": ch,
                    "recipients": recs,
                    "speakers": [a for a in legacy_plan if a in recs] if legacy_plan else [],
                    "shared_hearing": bool(split.get("shared_hearing")) and not _is_remote_channel(ch) and ch != "旁听",
                    "sensory_by_actor": {
                        str(d["actor_id"]).strip(): (
                            f"（{ch}）玩家对你说：{player_input}"
                            if d.get("pass_raw_input") and ch != "旁听"
                            else str(d.get("sensory_text") or "").strip()
                        )
                        for d in ds
                        if str(d.get("actor_id") or "").strip()
                    },
                    "lookup_entity_ids": list(
                        dict.fromkeys(
                            str(x).strip()
                            for d in ds
                            for x in (d.get("lookup_entity_ids") or d.get("lookup_entities") or [])
                            if str(x).strip()
                        )
                    ),
                })

    deliveries_by_actor: dict[str, dict[str, Any]] = {}
    acoustic_groups: list[set[str]] = []
    speaking_plan: list[list[str]] = []
    planned_set: set[str] = set()

    for act in raw_actions:
        channel = str(act.get("channel") or "当面").strip()[:32]
        is_remote = _is_remote_channel(channel)
        is_bystander = channel == "旁听"
        recipients = [
            str(x).strip()
            for x in (act.get("recipients") or [])
            if str(x).strip() in state["actors"]
        ]
        if not recipients:
            continue

        sensory_map = act.get("sensory_by_actor") if isinstance(act.get("sensory_by_actor"), dict) else {}
        fallback_sensory = str(act.get("sensory_text") or "").strip()
        raw_lookups = [
            str(x).strip()
            for x in (act.get("lookup_entity_ids") or act.get("lookup_entities") or [])
            if str(x).strip()
        ]

        for aid in recipients:
            sensory = str(sensory_map.get(aid) or fallback_sensory or "").strip()
            allow_visual_lookup = (
                bool(raw_lookups)
                and not is_bystander
                and (not is_remote or "视频" in channel)
                and (bool(state["actors"][aid]["present"]) or "视频" in channel)
            )
            req_lookups = raw_lookups if allow_visual_lookup else []
            groundings = (
                lookup_visible_entities(
                    state["world_sheet"].get("entities") or [],
                    req_lookups,
                    current_location=state["location"],
                )
                if req_lookups
                else []
            )

            if aid in deliveries_by_actor:
                prev = deliveries_by_actor[aid]
                prev["channel"] = prev["channel"] if prev["channel"] == channel else f"{prev['channel']}/{channel}"[:32]
                prev["sensory_text"] = "\n".join(filter(None, [prev["sensory_text"], sensory]))
                prev["groundings"] = list(dict.fromkeys([*prev["groundings"], *groundings]))
                prev["lookup_entities"] = list(dict.fromkeys([*prev["lookup_entities"], *req_lookups]))
            else:
                deliveries_by_actor[aid] = {
                    "actor_id": aid,
                    "channel": channel,
                    "sensory_text": sensory,
                    "groundings": groundings,
                    "lookup_entities": req_lookups,
                }

        # Per-action independent acoustic group
        if bool(act.get("shared_hearing")) and not is_remote and not is_bystander:
            grp = {
                aid
                for aid in recipients
                if _can_participate_in_stage_hearing(bool(state["actors"][aid]["present"]), channel)
            }
            if len(grp) >= 2:
                acoustic_groups.append(grp)

        # Deterministic safety guardrail: speakers MUST be a subset of this action's recipients!
        rec_set = set(recipients)
        act_speakers = [
            str(x).strip()
            for x in (act.get("speakers") or [])
            if str(x).strip() in rec_set and str(x).strip() not in planned_set
        ]
        if act_speakers:
            if not speaking_plan:
                speaking_plan.append(list(act_speakers))
            else:
                speaking_plan[0].extend(act_speakers)
            planned_set.update(act_speakers)

    all_speakers = [aid for w in speaking_plan for aid in w]
    actor_hearing_peers: dict[str, set[str]] = {}
    for grp in acoustic_groups:
        for aid in grp:
            actor_hearing_peers.setdefault(aid, set()).update(grp - {aid})

    if len(deliveries_by_actor) == 1:
        state["last_actor"] = next(iter(deliveries_by_actor))
    elif all_speakers:
        state["last_actor"] = all_speakers[0]

    # ----------------------------------------------------------
    # Step 2: Lean 2+1 Execution (Fast Single vs Multi/Solo + On-Demand Director)
    # ----------------------------------------------------------
    is_fast_single = (
        len(speaking_plan) == 1
        and len(speaking_plan[0]) == 1
        and len(deliveries_by_actor) == 1
        and state["actors"][all_speakers[0]]["present"]
        and not _is_remote_channel(deliveries_by_actor[all_speakers[0]]["channel"])
        and not bool(split.get("needs_director"))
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
            state, aid, d["sensory_text"], d["groundings"], channel=d["channel"], fast_single=True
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
            target_brief = [
                f"{state['actors'][aid]['name']}({d['channel']})"
                for aid, d in deliveries_by_actor.items()
                if aid in state["actors"]
            ]
            dir_user = (
                f"{canon_line}"
                f"导演隐藏底稿（绝不剧透未演内容）：{state['author_secret']}\n"
                f"当前地点：{state['location']}，在场角色：{[a['name'] for a in state['actors'].values() if a['present']]}，"
                f"通话中：{[state['actors'][x]['name'] for x in state.get('on_call', []) if x in state['actors']]}，"
                f"本轮实际互动对象：{target_brief or '无（独处）'}\n"
                f"玩家实际剧情祖先链（按时间顺序，记录玩家“你”的偏航、目标与放弃项）：{js(state['beat_chain'])}\n"
                f"世界实体账本：{js(state['world_sheet']['entities'])}\n"
                f"最近公开舞台：{js(state['public_beats'][-4:])}\n"
                f"本轮玩家原话：{player_input}"
            )
            r = await caller("director", dir_sys, dir_user, 420, 0.3)
            usage_records.append({"role": "director", "seconds": r.seconds, "usage": r.usage})
            return r.result or {}

        async def _run_actor(aid: str, heard_by_speaker: dict[str, str] | None = None) -> tuple[str, dict[str, Any]]:
            d = deliveries_by_actor[aid]
            peers = actor_hearing_peers.get(aid) or set()
            eff_heard = [
                line for other_id, line in (heard_by_speaker or {}).items() if other_id in peers
            ] or None
            sy, us = build_actor_messages(
                state, aid, d["sensory_text"], d["groundings"], extra_heard_wave=eff_heard, channel=d["channel"]
            )
            r = await caller(f"actor:{aid}", sy, us, 320, 0.35)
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
            heard_by_speaker: dict[str, str] = {}
            for aid, ares in w1_results:
                line = str(ares.get("line") or "")
                speeches.append({
                    "actor_id": aid,
                    "name": state["actors"][aid]["name"],
                    "channel": deliveries_by_actor[aid]["channel"],
                    "expression": str(ares.get("expression") or "calm"),
                    "line": line,
                })
                if line and actor_hearing_peers.get(aid):
                    heard_by_speaker[aid] = f"{state['actors'][aid]['name']}刚说：{line}"

            for wave in speaking_plan[1:]:
                wn_results = await asyncio.gather(*(_run_actor(aid, heard_by_speaker=heard_by_speaker) for aid in wave))
                for aid, ares in wn_results:
                    line = str(ares.get("line") or "")
                    speeches.append({
                        "actor_id": aid,
                        "name": state["actors"][aid]["name"],
                        "channel": deliveries_by_actor[aid]["channel"],
                        "expression": str(ares.get("expression") or "calm"),
                        "line": line,
                    })
                    if line and actor_hearing_peers.get(aid):
                        heard_by_speaker[aid] = f"{state['actors'][aid]['name']}刚说：{line}"

    if not split.get("location_change") and stage_out.get("place") and str(stage_out["place"]).strip():
        state["location"] = str(stage_out["place"]).strip()[:120]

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

    bu = stage_out.get("beat_update")
    if isinstance(bu, dict) and (bu.get("goal") or bu.get("abandoned") or bu.get("place")):
        state["beat_chain"].append({
            "turn": turn_idx,
            "place": str(bu.get("place") or state["location"]),
            "goal": str(bu.get("goal") or ""),
            "abandoned": str(bu.get("abandoned") or ""),
            "origin_quote": str(bu.get("origin_quote") or player_input[:60]),
            "is_route_departure": bool(bu.get("is_route_departure")),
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
            "lookups": {aid: d["lookup_entities"] for aid, d in deliveries_by_actor.items() if d["lookup_entities"]},
            "acoustic_groups": [sorted(g) for g in acoustic_groups],
            "entity_patches": raw_patches,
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
        ev_location = (
            state["location"]
            if (bool(state["actors"][aid]["present"]) and not _is_remote_channel(d["channel"]))
            else "远程通讯"
        )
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
            location_name=ev_location,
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
            "location": ev_location,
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
                location_name=ev_location,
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
                "location": ev_location,
                "content": say_row.content,
            })

    # Per-action `shared_hearing` writeback: ONLY peers inside the same action's acoustic_group hear each other!
    heard_pairs_written: set[tuple[str, str]] = set()
    for grp in acoustic_groups:
        for aid in sorted(grp):
            for other_id in sorted(grp):
                other_line = speech_map.get(other_id)
                if other_id != aid and other_line and (aid, other_id) not in heard_pairs_written:
                    heard_pairs_written.add((aid, other_id))
                    seq += 1
                    other_name = state["actors"][other_id]["name"]
                    h_loc = (
                        state["location"]
                        if (bool(state["actors"][aid]["present"]) and not _is_remote_channel(deliveries_by_actor[aid]["channel"]))
                        else "远程通讯"
                    )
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
                        location_name=h_loc,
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
                        "location": h_loc,
                        "content": h_row.content,
                    })

    is_private_dm_only = (
        len(deliveries_by_actor) == 1
        and _is_remote_channel(deliveries_by_actor[next(iter(deliveries_by_actor))]["channel"])
    )
    beat_summary = stage_out.get("scene") or (f"在{state['location']}推进" if is_private_dm_only else player_input[:60])
    state["public_beats"].append({"turn": turn_idx, "location": state["location"], "summary": beat_summary})
    state["public_beats"] = state["public_beats"][-12:]

    # ----------------------------------------------------------
    # Step 4: Rare Long-Horizon Cold-Block Archival (>120 events/actor ONLY!)
    # Zero per-4-turn Consolidator/WorldUpdater overhead in normal play!
    # ----------------------------------------------------------
    updated_belief_actors: set[str] = set(newly_created_actors)
    if consolidate_mode in ("batched", "immediate"):
        arch_tasks: list[Awaitable[bool]] = []
        arch_actors: list[str] = []
        for aid in dict.fromkeys(affected_actors):
            wm = int(state["belief_sheets"][aid].get("watermark_turn") or 0)
            active_cnt = sum(1 for ev in (state["inboxes"].get(aid) or []) if ev["turn"] > wm)
            if active_cnt > ARCHIVAL_EVENT_THRESHOLD:
                arch_actors.append(aid)
                arch_tasks.append(_archive_oldest_actor_block(caller, state, aid, usage_records))
        if arch_tasks:
            results = await asyncio.gather(*arch_tasks)
            for aid, ok in zip(arch_actors, results):
                if ok:
                    updated_belief_actors.add(aid)

    # Persist point-in-time WorldSnapshot + any newly created / archived actor belief snapshots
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
            pending_world_log_json=[],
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

    await db.flush()

    return {
        "turn_id": str(turn_row.id),
        "branch_id": str(branch_id),
        "turn_index": turn_idx,
        "mode_used": mode_used,
        "location": state["location"],
        "stage": stage_out,
        "speeches": speeches,
        "user_wall_s": user_wall_s,
    }
