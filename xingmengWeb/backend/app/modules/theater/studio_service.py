"""Theater AI Creation Studio service (Author-First Pre-Production + Runtime Fallback).

Core philosophy:
  - Invest creator effort UPFRONT refining multi-character outlines, beats, off-rail detours,
    and pre-generated approved assets (anchors -> sprites -> real locations -> props -> single/multi CGs).
  - Enforce Anchor-First derivation: derived sprites and multi-character CGs always reference
    approved character anchors (never chained generation) and block batch runs if anchors are unapproved.
  - At runtime, 90%+ of visuals hit approved pre-generated assets; only truly unprepared off-rail
    locations or combinations trigger quota-guarded, anchor-referenced real-time fallback generation.
"""

from __future__ import annotations

import copy
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.modules.theater.engine import JsonCallerFn, create_theater_session, js, load_runtime_state
from app.modules.theater.models import TheaterSession, TheaterTurn
from app.modules.theater.studio_models import TheaterWork, TheaterWorkAsset, TheaterWorkAssetJob

WRITER_OUTLINE_SYSTEM = """你是商业级沉浸式 AI 互动视觉小说首席编剧。只输出紧凑 JSON，不要解释。
目标：根据创作者的灵感与参数，产出结构完整、适合「多角色视角隔离剧场」反复打磨的可编辑剧本包。

严格设计要求：
1. 必须有真正的信息不对称：设置明确的 `author_secret`（玩家与角色初始都未知的真相）和 2~4 名立场不同、各自掌握不同局部信息的角色。
2. 实体/道具表 `entities` 必须严格区分 `visible`（肉眼可见外观与刻字/文字，不含历史背景）与 `hidden`（隐藏来源、归属或谁不知情）；`name` 严禁包含具体编号或剧透。
3. 大纲节点 `outline_beats` 必须包含：1 个开场节点（`opening`）、若干主线/分岔节点（`branch`）、1~2 个玩家大概率偏航的合理去处提示（`detour_hint`）、1~2 个高潮节点（`climax`）、2 个以上开放/多元结局（`ending`）。每个节点都标注具体 `location` 和 `present_actors`，方便后续自动推导全套场景图与多人 CG！
4. 为每位主要角色写出清晰稳定的 `visual_anchors`（发型、瞳色、标志配饰、服装轮廓），用于后续定妆锚图与多图一致性。

输出严格 JSON：
{
  "title": "作品名",
  "subtitle": "一句话钩子",
  "summary": "80字内简介",
  "start_location": "开场具体地点",
  "world_public": "150字内公开世界观与开场局势",
  "author_secret": "150字内仅导演可见的完整真相与暗线",
  "actors": [
    {
      "id": "A",
      "name": "角色名",
      "role_type": "lead",
      "persona": "性格、口吻、核心秘密与立场",
      "visual_anchors": ["发色发型", "瞳色与气质", "标志服装与配饰"],
      "outfits": [{"key": "default", "label": "常服", "desc": "服装细节"}],
      "present_at_start": true
    }
  ],
  "entities": [
    {
      "name": "通用物体名（不含编号）",
      "aliases": ["简称"],
      "visible": "肉眼可见外观与文字",
      "location": "初始位置",
      "hidden": "隐藏背景或未告知谁",
      "need_prop_art": true
    }
  ],
  "outline_beats": [
    {
      "id": "B1",
      "parent_id": null,
      "title": "节点名",
      "beat_type": "opening|branch|detour_hint|climax|ending",
      "location": "具体地点名",
      "present_actors": ["A"],
      "mood_tone": "calm|warm|tense|rain_night|mystery",
      "objective": "本节点戏剧目标",
      "conflict": "核心冲突或抉择",
      "offrail_allowance": "允许玩家如何偏航及承接思路",
      "need_cg": false,
      "cg_desc": "若 need_cg=true，写一句画面构图与人物动作描述"
    }
  ]
}"""

WRITER_REFINE_BEAT_SYSTEM = """你是互动视觉小说编剧助手。创作者正在打磨大纲中的某个节点（或希望新增一条玩家偏航分支）。
请结合【完整作品设定】和【创作者修改指令】，只输出紧凑 JSON：
{
  "updated_beat": {
    "id": "节点ID",
    "parent_id": "父节点ID或null",
    "title": "节点名",
    "beat_type": "opening|branch|detour_hint|climax|ending",
    "location": "具体地点名",
    "present_actors": ["A", "B"],
    "mood_tone": "calm|warm|tense|rain_night|mystery",
    "objective": "目标",
    "conflict": "冲突",
    "offrail_allowance": "偏航承接",
    "need_cg": false,
    "cg_desc": "若需CG则写构图动作"
  },
  "extra_detour_beats": [],
  "suggested_entities": []
}"""

DEFAULT_EXPRESSIONS: list[tuple[str, str]] = [
    ("calm", "平静常态"),
    ("smile", "微笑"),
    ("serious", "严肃/警惕"),
    ("surprise", "惊讶"),
    ("down", "低落/动摇"),
]


def _slug_key(prefix: str, text: str, fallback_idx: int) -> str:
    clean = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "_", (text or "").strip()).strip("_")
    if not clean:
        clean = str(fallback_idx)
    return f"{prefix}_{clean[:40]}"


async def ai_generate_outline(
    caller: JsonCallerFn,
    *,
    premise: str,
    genre: str,
    actor_count: int = 3,
    beat_depth: str = "standard",  # compact | standard | rich
) -> dict[str, Any]:
    target_beats = {"compact": "5-6", "standard": "7-9", "rich": "10-14"}.get(beat_depth, "7-9")
    user = (
        f"题材：{genre}\n"
        f"创作者灵感：{premise}\n"
        f"主要角色数量：{max(2, min(5, actor_count))} 人（ID 依次用 A, B, C...）\n"
        f"大纲节点规模：{target_beats} 个节点（务必包含 1~2 个常见偏航去处 detour_hint，以及至少 1 处多人同框高潮 CG）。"
    )
    rec = await caller("studio_writer", WRITER_OUTLINE_SYSTEM, user, 2200, 0.55)
    return rec.result or {}


async def ai_refine_beat(
    caller: JsonCallerFn,
    work: TheaterWork,
    *,
    target_beat_id: str | None,
    instruction: str,
    mode: str = "refine",  # refine | add_detour
) -> dict[str, Any]:
    user = (
        f"作品：{work.title}（{work.genre}）\n"
        f"公开世界观：{work.world_public}\n"
        f"隐藏底稿：{work.author_secret}\n"
        f"角色表：{js([{'id': a.get('id'), 'name': a.get('name'), 'persona': a.get('persona', '')[:80]} for a in (work.actors_json or [])])}\n"
        f"当前全部大纲节点：{js(work.outline_beats_json)}\n"
        f"操作类型：{'扩写/新增偏航子节点' if mode == 'add_detour' else '打磨修改指定节点'}\n"
        f"目标节点ID：{target_beat_id or '新建'}\n"
        f"创作者修改要求：{instruction}"
    )
    rec = await caller("studio_refine", WRITER_REFINE_BEAT_SYSTEM, user, 1200, 0.45)
    return rec.result or {}


async def plan_assets_from_outline(
    db: AsyncSession,
    work: TheaterWork,
    *,
    include_support_sprites: bool = True,
    expressions_per_lead: int = 5,
    expressions_per_support: int = 3,
) -> dict[str, Any]:
    """Deterministically build/merge a comprehensive pre-production shot list from the refined outline.

    - Preserves any existing `approved` or `is_locked` assets untouched!
    - Enforces Anchor-First derivation: every sprite and CG references character `anchor_<id>` keys.
    - Generates real location backgrounds (including detour locations), props, single & multi-char CGs.
    """
    existing_rows = (
        await db.scalars(select(TheaterWorkAsset).where(TheaterWorkAsset.work_id == work.id))
    ).all()
    existing_by_key = {a.asset_key: a for a in existing_rows}

    actors = work.actors_json or []
    beats = work.outline_beats_json or []
    entities = work.entities_json or []

    planned_specs: list[dict[str, Any]] = []
    sort_idx = 0

    def add_spec(spec: dict[str, Any]) -> None:
        nonlocal sort_idx
        sort_idx += 10
        spec["sort_order"] = sort_idx
        planned_specs.append(spec)

    # 1. Character Anchors (MUST be approved before derived sprites & CGs!)
    actor_visual_map: dict[str, str] = {}
    actor_name_map: dict[str, str] = {}
    for a in actors:
        aid = str(a.get("id") or "").strip()
        name = str(a.get("name") or "").strip()
        if not aid or not name:
            continue
        actor_name_map[aid] = name
        anchors_desc = "，".join(str(x) for x in (a.get("visual_anchors") or []) if str(x).strip())
        outfits = a.get("outfits") or [{"key": "default", "label": "常服", "desc": ""}]
        default_outfit = outfits[0] if isinstance(outfits[0], dict) else {"key": "default", "label": "常服", "desc": ""}
        visual_str = "，".join(filter(None, [name, anchors_desc, str(default_outfit.get("desc") or "")]))
        actor_visual_map[aid] = visual_str

        add_spec({
            "asset_key": f"anchor_{aid}",
            "asset_kind": "anchor",
            "label": f"{name} · 定妆基准锚图",
            "actor_ids_json": [aid],
            "beat_ids_json": [],
            "location_name": "",
            "outfit_key": str(default_outfit.get("key") or "default"),
            "expression_key": "calm",
            "mood_tone": "calm",
            "prompt_text": f"角色正面半身立绘定妆基准图，透明或纯色背景，清晰五官与服装细节：{visual_str}",
            "reference_asset_keys_json": [],
        })

        # 2. Expression & Outfit Sprites (strictly referencing anchor_<aid>!)
        role_type = str(a.get("role_type") or "lead")
        if role_type == "lead" or include_support_sprites:
            expr_limit = expressions_per_lead if role_type == "lead" else expressions_per_support
            for outfit in outfits[:3]:
                if not isinstance(outfit, dict):
                    continue
                okey = str(outfit.get("key") or "default")
                olabel = str(outfit.get("label") or "常服")
                odesc = str(outfit.get("desc") or "")
                for ekey, elabel in DEFAULT_EXPRESSIONS[: max(1, min(len(DEFAULT_EXPRESSIONS), expr_limit))]:
                    skey = f"sprite_{aid}_{okey}_{ekey}" if okey != "default" else f"sprite_{aid}_{ekey}"
                    add_spec({
                        "asset_key": skey,
                        "asset_kind": "sprite",
                        "label": f"{name} · {olabel} · {elabel}",
                        "actor_ids_json": [aid],
                        "beat_ids_json": [],
                        "location_name": "",
                        "outfit_key": okey,
                        "expression_key": ekey,
                        "mood_tone": "calm",
                        "prompt_text": f"保持与参考锚图完全一致的脸型发色与配饰，服装：{olabel} {odesc}，表情：{elabel}，视觉小说立绘",
                        "reference_asset_keys_json": [f"anchor_{aid}"],
                    })

    # 3. Unique Real Locations from start_location + ALL outline beats (including detour_hint!)
    loc_beats: dict[str, dict[str, Any]] = {}
    if work.start_location:
        loc_beats[work.start_location.strip()] = {"beats": [], "mood": "calm"}
    for b in beats:
        loc = str(b.get("location") or "").strip()
        if not loc:
            continue
        entry = loc_beats.setdefault(loc, {"beats": [], "mood": str(b.get("mood_tone") or "calm")})
        if b.get("id"):
            entry["beats"].append(str(b["id"]))
        if b.get("mood_tone"):
            entry["mood"] = str(b["mood_tone"])

    loc_bg_key_map: dict[str, str] = {}
    for idx, (loc, info) in enumerate(loc_beats.items(), 1):
        bkey = _slug_key("bg", loc, idx)
        loc_bg_key_map[loc] = bkey
        add_spec({
            "asset_key": bkey,
            "asset_kind": "background",
            "label": f"场景 · {loc}",
            "actor_ids_json": [],
            "beat_ids_json": list(dict.fromkeys(info["beats"])),
            "location_name": loc,
            "outfit_key": "none",
            "expression_key": "",
            "mood_tone": info["mood"],
            "prompt_text": f"视觉小说无人物空景横屏背景画，地点：{loc}，氛围：{info['mood']}，世界观：{work.world_public[:80]}",
            "reference_asset_keys_json": [],
        })

    # 4. Key Props marked need_prop_art
    for idx, ent in enumerate(entities, 1):
        if not ent.get("need_prop_art"):
            continue
        ename = str(ent.get("name") or "").strip()
        if not ename:
            continue
        add_spec({
            "asset_key": _slug_key("prop", ename, idx),
            "asset_kind": "prop",
            "label": f"道具特写 · {ename}",
            "actor_ids_json": [],
            "beat_ids_json": [],
            "location_name": str(ent.get("location") or ""),
            "outfit_key": "none",
            "expression_key": "",
            "mood_tone": "mystery",
            "prompt_text": f"视觉小说关键道具特写图，主体：{ename}，客观可见细节：{ent.get('visible', '')}",
            "reference_asset_keys_json": [],
        })

    # 5. Single-Character & Multi-Character Key CGs derived from climax/branch beats
    for idx, b in enumerate(beats, 1):
        need_cg = bool(b.get("need_cg")) or str(b.get("beat_type") or "") in ("climax", "ending")
        if not need_cg:
            continue
        bid = str(b.get("id") or f"B{idx}")
        btitle = str(b.get("title") or bid)
        loc = str(b.get("location") or work.start_location or "")
        present = [str(x) for x in (b.get("present_actors") or []) if str(x) in actor_name_map]
        kind = "cg_multi" if len(present) >= 2 else "cg_single"
        refs = [f"anchor_{aid}" for aid in present]
        if loc in loc_bg_key_map:
            refs.append(loc_bg_key_map[loc])
        cast_desc = "、".join(actor_name_map[aid] for aid in present) or "空镜"
        cg_desc = str(b.get("cg_desc") or b.get("conflict") or b.get("objective") or btitle)
        add_spec({
            "asset_key": _slug_key("cg", f"{bid}_{btitle}", idx),
            "asset_kind": kind,
            "label": f"{'多人' if kind == 'cg_multi' else '关键'} CG · {btitle}（{cast_desc}）",
            "actor_ids_json": present,
            "beat_ids_json": [bid],
            "location_name": loc,
            "outfit_key": "default",
            "expression_key": "",
            "mood_tone": str(b.get("mood_tone") or "tense"),
            "prompt_text": f"横屏电影质感视觉小说关键CG，地点：{loc}，出镜人物：{cast_desc}，画面动作与构图：{cg_desc}。严格保持每位参考锚图人物的发型、瞳色与服装轮廓。",
            "reference_asset_keys_json": refs,
        })

    created = 0
    updated = 0
    preserved = 0
    for spec in planned_specs:
        key = spec["asset_key"]
        if key in existing_by_key:
            row = existing_by_key[key]
            if row.status == "approved" or row.is_locked:
                preserved += 1
                continue
            for k, v in spec.items():
                setattr(row, k, v)
            updated += 1
        else:
            db.add(TheaterWorkAsset(work_id=work.id, **spec))
            created += 1

    await db.flush()
    all_assets = (
        await db.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id)
            .order_by(TheaterWorkAsset.sort_order, TheaterWorkAsset.created_at)
        )
    ).all()
    return {
        "created": created,
        "updated": updated,
        "preserved_locked": preserved,
        "total_assets": len(all_assets),
        "by_kind": _count_by_kind(all_assets),
    }


def _count_by_kind(assets: list[TheaterWorkAsset]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for a in assets:
        counts[a.asset_kind] = counts.get(a.asset_kind, 0) + 1
    return counts


async def check_anchor_gate_and_queue_batch(
    db: AsyncSession,
    work: TheaterWork,
    *,
    author_user_id: uuid.UUID,
    asset_ids: list[uuid.UUID] | None = None,
    only_kind: str | None = None,
    enforce_anchor_gate: bool = True,
) -> dict[str, Any]:
    """Queue non-blocking async image generation jobs respecting Anchor-First dependencies."""
    all_assets = (
        await db.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id)
            .order_by(TheaterWorkAsset.sort_order)
        )
    ).all()
    by_key = {a.asset_key: a for a in all_assets}

    targets = all_assets
    if asset_ids:
        id_set = set(asset_ids)
        targets = [a for a in targets if a.id in id_set]
    if only_kind:
        targets = [a for a in targets if a.asset_kind == only_kind]

    queued_jobs: list[dict[str, Any]] = []
    blocked_assets: list[dict[str, Any]] = []
    skipped_approved: list[str] = []

    for asset in targets:
        if asset.status == "approved" or asset.is_locked:
            skipped_approved.append(asset.asset_key)
            continue

        # Anchor-first dependency check!
        ref_urls: list[str] = []
        missing_refs: list[str] = []
        for rkey in asset.reference_asset_keys_json or []:
            ref_asset = by_key.get(rkey)
            if ref_asset is None or ref_asset.status != "approved" or not ref_asset.image_url:
                missing_refs.append(rkey)
            else:
                ref_urls.append(ref_asset.image_url)

        if enforce_anchor_gate and missing_refs:
            blocked_assets.append({
                "asset_id": str(asset.id),
                "asset_key": asset.asset_key,
                "reason": "请先审核通过依赖的基准锚图/场景参考后再批量派生",
                "missing_refs": missing_refs,
            })
            continue

        provider_hint = "multi_high" if asset.asset_kind == "cg_multi" else "single_fast"
        job = TheaterWorkAssetJob(
            work_id=work.id,
            asset_id=asset.id,
            author_user_id=author_user_id,
            job_scope="studio_pregen",
            provider_hint=provider_hint,
            prompt_snapshot=asset.prompt_text,
            reference_urls_json=ref_urls,
            status="queued",
        )
        db.add(job)
        asset.status = "queued"
        asset.attempt_count += 1
        asset.last_error = None
        await db.flush()
        queued_jobs.append({
            "job_id": str(job.id),
            "asset_id": str(asset.id),
            "asset_key": asset.asset_key,
            "asset_kind": asset.asset_kind,
            "provider_hint": provider_hint,
            "reference_urls": ref_urls,
        })

    if queued_jobs and work.status == "draft":
        work.status = "production"
    await db.flush()
    return {
        "queued_count": len(queued_jobs),
        "blocked_count": len(blocked_assets),
        "skipped_approved_count": len(skipped_approved),
        "queued_jobs": queued_jobs,
        "blocked_assets": blocked_assets,
    }


async def complete_asset_job(
    db: AsyncSession,
    *,
    job: TheaterWorkAssetJob,
    image_url: str | None,
    thumb_url: str | None = None,
    error_message: str | None = None,
) -> None:
    """Record async job result into multi-candidate review list without overwriting locked assets."""
    job.finished_at = utcnow()
    if error_message or not image_url:
        job.status = "failed"
        job.error_message = error_message or "生图未返回结果"
        if job.asset_id:
            asset = await db.get(TheaterWorkAsset, job.asset_id)
            if asset and not asset.is_locked:
                asset.status = "failed"
                asset.last_error = job.error_message
        await db.flush()
        return

    job.status = "succeeded"
    job.result_image_url = image_url
    job.thumb_url = thumb_url or image_url
    if job.asset_id:
        asset = await db.get(TheaterWorkAsset, job.asset_id)
        if asset and not asset.is_locked:
            cands = list(asset.candidates_json or [])
            cands.append({
                "candidate_id": str(job.id),
                "image_url": image_url,
                "thumb_url": thumb_url or image_url,
                "prompt": job.prompt_snapshot,
                "provider_hint": job.provider_hint,
                "created_at": utcnow().isoformat(),
            })
            asset.candidates_json = cands[-8:]
            asset.image_url = image_url
            asset.thumb_url = thumb_url or image_url
            asset.status = "review_pending"
            asset.last_error = None
    await db.flush()


async def build_readiness_report(db: AsyncSession, work: TheaterWork) -> dict[str, Any]:
    """Audit pre-publish coverage across anchors, locations, sprites, and multi-character CGs."""
    assets = (
        await db.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id)
            .order_by(TheaterWorkAsset.sort_order)
        )
    ).all()

    by_status: dict[str, int] = {}
    for a in assets:
        by_status[a.status] = by_status.get(a.status, 0) + 1

    approved_anchors = {a.actor_ids_json[0] for a in assets if a.asset_kind == "anchor" and a.status == "approved" and a.actor_ids_json}
    approved_bgs = {a.location_name for a in assets if a.asset_kind == "background" and a.status == "approved" and a.location_name}
    approved_cgs_by_beat: dict[str, list[str]] = {}
    for a in assets:
        if a.asset_kind in ("cg_single", "cg_multi") and a.status == "approved":
            for bid in a.beat_ids_json or []:
                approved_cgs_by_beat.setdefault(bid, []).append(a.asset_key)

    missing_anchors = [
        {"actor_id": a["id"], "name": a["name"]}
        for a in (work.actors_json or [])
        if a.get("id") not in approved_anchors
    ]

    beat_coverage = []
    for b in work.outline_beats_json or []:
        bid = str(b.get("id") or "")
        loc = str(b.get("location") or "")
        has_bg = loc in approved_bgs
        needs_cg = bool(b.get("need_cg")) or str(b.get("beat_type") or "") in ("climax", "ending")
        has_cg = bool(approved_cgs_by_beat.get(bid))
        beat_coverage.append({
            "beat_id": bid,
            "title": b.get("title", ""),
            "location": loc,
            "bg_ready": has_bg,
            "cg_required": needs_cg,
            "cg_ready": has_cg if needs_cg else True,
            "ready": has_bg and (has_cg or not needs_cg),
        })

    return {
        "work_id": str(work.id),
        "status": work.status,
        "version": work.version,
        "total_assets": len(assets),
        "by_status": by_status,
        "approved_count": by_status.get("approved", 0),
        "missing_anchors": missing_anchors,
        "beats_ready": sum(1 for x in beat_coverage if x["ready"]),
        "beats_total": len(beat_coverage),
        "beat_coverage": beat_coverage,
        "can_publish": bool(work.world_public.strip()) and len(work.actors_json or []) >= 1 and len(missing_anchors) == 0,
    }


async def publish_work(db: AsyncSession, work: TheaterWork, *, require_anchors: bool = True) -> dict[str, Any]:
    """Freeze an immutable published snapshot of outline + approved assets for live players."""
    readiness = await build_readiness_report(db, work)
    if require_anchors and readiness["missing_anchors"]:
        missing_names = "、".join(x["name"] for x in readiness["missing_anchors"])
        raise ValueError(f"尚有角色未通过基准定妆锚图审核：{missing_names}")

    approved_assets = (
        await db.scalars(
            select(TheaterWorkAsset)
            .where(TheaterWorkAsset.work_id == work.id, TheaterWorkAsset.status == "approved")
            .order_by(TheaterWorkAsset.sort_order)
        )
    ).all()

    asset_catalog = [
        {
            "asset_key": a.asset_key,
            "asset_kind": a.asset_kind,
            "label": a.label,
            "actor_ids": a.actor_ids_json,
            "beat_ids": a.beat_ids_json,
            "location_name": a.location_name,
            "outfit_key": a.outfit_key,
            "expression_key": a.expression_key,
            "mood_tone": a.mood_tone,
            "image_url": a.image_url,
            "thumb_url": a.thumb_url,
        }
        for a in approved_assets
    ]
    canon_beats = {str(b.get("id")): str(b.get("title") or "") for b in (work.outline_beats_json or []) if b.get("id")}

    work.version += 1
    work.status = "published"
    work.published_snapshot_json = {
        "work_id": str(work.id),
        "version": work.version,
        "title": work.title,
        "subtitle": work.subtitle,
        "genre": work.genre,
        "summary": work.summary,
        "world_public": work.world_public,
        "author_secret": work.author_secret,
        "start_location": work.start_location,
        "model_key": work.model_key,
        "actors": copy.deepcopy(work.actors_json or []),
        "entities": copy.deepcopy(work.entities_json or []),
        "outline_beats": copy.deepcopy(work.outline_beats_json or []),
        "canon_beats": canon_beats,
        "approved_assets": asset_catalog,
        "approved_bg_keys": [a["asset_key"] for a in asset_catalog if a["asset_kind"] == "background"],
        "runtime_policy": copy.deepcopy(work.runtime_policy_json or {}),
    }
    await db.flush()
    return {
        "work_id": str(work.id),
        "version": work.version,
        "status": work.status,
        "approved_assets_count": len(asset_catalog),
        "approved_bg_keys": work.published_snapshot_json["approved_bg_keys"],
    }


async def start_session_from_published_work(
    db: AsyncSession,
    *,
    work: TheaterWork,
    player_user_id: uuid.UUID,
) -> tuple[TheaterSession, Any]:
    """Instantiate an isolated Theater V3 session from a published work's immutable snapshot."""
    snap = work.published_snapshot_json
    if work.status != "published" or not isinstance(snap, dict):
        raise ValueError("该剧场作品尚未封版发布")

    actors_init = [
        {
            "id": a["id"],
            "name": a["name"],
            "persona": a.get("persona", ""),
            "present": bool(a.get("present_at_start", False)),
        }
        for a in (snap.get("actors") or [])
    ]
    entities_init = [
        {
            "name": e["name"],
            "aliases": e.get("aliases", []),
            "visible": e.get("visible", ""),
            "location": e.get("location", ""),
            "hidden": e.get("hidden", ""),
            "updated_turn": 0,
        }
        for e in (snap.get("entities") or [])
    ]
    return await create_theater_session(
        db,
        owner_user_id=player_user_id,
        source_card_id=work.id,
        title=snap.get("title") or work.title,
        world_public=snap.get("world_public") or work.world_public,
        author_secret=snap.get("author_secret") or "",
        location=snap.get("start_location") or work.start_location,
        actors=actors_init,
        initial_entities=entities_init,
        canon_beats=snap.get("canon_beats") or {},
        model_key=snap.get("model_key") or work.model_key,
    )


async def queue_runtime_fallback_image(
    db: AsyncSession,
    *,
    session: TheaterSession,
    turn: TheaterTurn,
    user_id: uuid.UUID,
    scene_description: str | None = None,
) -> dict[str, Any]:
    """Queue a quota-guarded, anchor-referenced real-time image ONLY when pre-generated assets miss."""
    work = await db.get(TheaterWork, session.source_card_id) if session.source_card_id else None
    snap = (work.published_snapshot_json if work else None) or {}
    policy = snap.get("runtime_policy") or {"allow_realtime_fallback": True, "max_realtime_imgs_per_session": 6}

    if not policy.get("allow_realtime_fallback", True):
        raise ValueError("该作品未启用运行期实时补图")

    existing_fallbacks = (
        await db.scalars(
            select(TheaterWorkAssetJob).where(
                TheaterWorkAssetJob.session_id == session.id,
                TheaterWorkAssetJob.job_scope == "runtime_fallback",
                TheaterWorkAssetJob.status.in_(["queued", "running", "succeeded"]),
            )
        )
    ).all()
    max_quota = int(policy.get("max_realtime_imgs_per_session", 6))
    if len(existing_fallbacks) >= max_quota:
        raise ValueError(f"本局实时补图已达上限（{max_quota} 张）")

    state = await load_runtime_state(db, session, turn.branch_id)
    present_actors = [a for a in state["actors"].values() if a.get("present")]
    present_ids = [a["id"] for a in present_actors]

    # Pull approved character anchor URLs from the published work so realtime images stay on-model!
    ref_urls: list[str] = []
    for asset in snap.get("approved_assets") or []:
        if asset.get("asset_kind") == "anchor" and asset.get("image_url"):
            if any(aid in (asset.get("actor_ids") or []) for aid in present_ids):
                ref_urls.append(str(asset["image_url"]))

    location = turn.location_name or state["location"]
    scene_txt = (scene_description or (turn.stage_json or {}).get("scene") or "").strip()
    cast_names = "、".join(a["name"] for a in present_actors) or "无人物空景"
    prompt = f"视觉小说实时补镜，地点：{location}，在场人物：{cast_names}，氛围：{(turn.stage_json or {}).get('mood_tone', 'calm')}，画面：{scene_txt}"
    provider_hint = "multi_high" if len(present_ids) >= 2 else "single_fast"

    job = TheaterWorkAssetJob(
        work_id=work.id if work else None,
        asset_id=None,
        session_id=session.id,
        turn_id=turn.id,
        author_user_id=user_id,
        job_scope="runtime_fallback",
        provider_hint=provider_hint,
        prompt_snapshot=prompt,
        reference_urls_json=ref_urls,
        status="queued",
    )
    db.add(job)
    await db.flush()
    return {
        "job_id": str(job.id),
        "scope": "runtime_fallback",
        "location": location,
        "present_actors": present_ids,
        "provider_hint": provider_hint,
        "reference_urls": ref_urls,
        "quota_used": len(existing_fallbacks) + 1,
        "quota_max": max_quota,
        "status": job.status,
    }
