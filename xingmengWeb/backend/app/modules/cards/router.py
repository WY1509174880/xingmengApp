from __future__ import annotations

import hashlib
import secrets
from fastapi.responses import Response
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field, field_validator
from app.modules.stories.inline import validate_slots
from sqlalchemy import any_, desc, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import Card, CardAsset, CardMod, StCardSource, User, WorldbookEntry
from app.modules.auth.deps import get_current_user, get_optional_user
from app.modules.cards.st_parser import cover_only, detect_inline_cot, parse_st_card_bytes
from app.shared.errors import forbidden, not_found
from app.shared.moderation import check_text_safety
from app.shared.storage import read_upload_bounded, save_image_bytes

router = APIRouter(prefix="/api/v1", tags=["cards"])


class InlineFields(BaseModel):
    _inline = field_validator("state_slots_schema_json", check_fields=False)(validate_slots)


class CardCreateReq(InlineFields):
    title: str = Field(min_length=1, max_length=120)
    subtitle: str | None = Field(default=None, max_length=200)
    summary: str = ""
    card_mode: str = Field(default="classic_rp", pattern="^(classic_rp|native_theater)$")
    card_genre: str = "romance"
    cover_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    system_prompt: str = ""
    first_message: str = ""
    # Zero-Sanitize: stored verbatim
    opening_html: str | None = None
    opening_schema_json: dict[str, Any] | None = None
    memory_policy: str | None = Field(
        default=None, pattern="^(native_card_first|hybrid_augment|xingmeng_native)$"
    )
    default_preflight_mode: str = Field(default="standard", pattern="^(off|standard|strict)$")
    default_cot_strategy: str = Field(default="coexist", pattern="^(coexist|takeover|enhance)$")
    state_slots_schema_json: dict[str, Any] = Field(default_factory=dict)
    planted_threads_json: list[dict[str, Any]] = Field(default_factory=list)
    theater_manifest_json: dict[str, Any] = Field(default_factory=dict)
    visibility: str = Field(default="draft", pattern="^(draft|pending_review|public|unlisted)$")


class CardUpdateReq(InlineFields):
    title: str | None = None
    subtitle: str | None = None
    summary: str | None = None
    card_mode: str | None = None
    card_genre: str | None = None
    cover_url: str | None = None
    tags: list[str] | None = None
    system_prompt: str | None = None
    first_message: str | None = None
    opening_html: str | None = None
    memory_policy: str | None = None
    default_preflight_mode: str | None = None
    default_cot_strategy: str | None = None
    state_slots_schema_json: dict[str, Any] | None = None
    planted_threads_json: list[dict[str, Any]] | None = None
    theater_manifest_json: dict[str, Any] | None = None
    visibility: str | None = Field(default=None, pattern="^(draft|pending_review|public|unlisted)$")


class WorldbookReq(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    category: str = "lore"
    keywords: list[str] = Field(default_factory=list)
    content: str = Field(min_length=1)
    is_constant: bool = False
    priority: int = 100
    is_enabled: bool = True


class CardModReq(BaseModel):
    mod_type: str = Field(pattern="^(preset|regex|preflight_check)$")
    name: str = Field(min_length=1, max_length=120)
    config_json: dict[str, Any] = Field(default_factory=dict)
    is_default_enabled: bool = False


def _serialize_card(card: Card, include_full: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(card.id),
        "slug": card.slug,
        "author_id": str(card.author_id),
        "title": card.title,
        "subtitle": card.subtitle,
        "summary": card.summary,
        "card_mode": card.card_mode,
        "card_genre": card.card_genre,
        "cover_url": card.cover_url,
        "tags": card.tags,
        "has_custom_opening": bool(card.opening_html),
        "has_inline_cot": card.has_inline_cot,
        "memory_policy": card.memory_policy,
        "default_preflight_mode": card.default_preflight_mode,
        "default_cot_strategy": card.default_cot_strategy,
        "visibility": card.visibility,
        "stats_likes": card.stats_likes,
        "stats_plays": card.stats_plays,
        "stats_rating_avg": float(card.stats_rating_avg),
    }
    if include_full:
        data.update(
            {
                "system_prompt": card.system_prompt,
                "first_message": card.first_message,
                # Verbatim zero-sanitize HTML
                "opening_html": card.opening_html,
                "opening_schema_json": card.opening_schema_json,
                "state_slots_schema_json": card.state_slots_schema_json,
                "planted_threads_json": card.planted_threads_json,
                "theater_manifest_json": card.theater_manifest_json,
            }
        )
    return data


@router.get("/cards")
async def list_cards(
    card_mode: str | None = Query(default=None),
    genre: str | None = Query(default=None),
    target: str | None = None,
    tag: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Card).where(Card.visibility == "public")
    if card_mode:
        stmt = stmt.where(Card.card_mode == card_mode)
    if genre:
        names={"恋爱":"romance","悬疑":"mystery","治愈":"healing","都市":"urban","科幻":"scifi","奇幻":"fantasy","修仙":"xianxia","群像":"ensemble","跑团":"rpg"}
        stmt = stmt.where(Card.card_genre.in_([genre,names.get(genre,genre)] + (["sci-fi"] if genre=="科幻" else [])))
    if target:
        stmt = stmt.where((Card.slug == target) | (Card.id == uuid.UUID(target)) if _is_uuid(target)
                          else Card.slug == target)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(Card.title.ilike(term) | Card.summary.ilike(term) |
                          Card.subtitle.ilike(term) | Card.card_genre.ilike(term))
    if tag:
        if db.get_bind().dialect.name == "postgresql":
            stmt = stmt.where(tag == any_(Card.tags))
        else:
            tags = func.json_each(Card.tags).table_valued("value")
            stmt = stmt.where(exists(select(1).select_from(tags).where(tags.c.value == tag)))
    stmt = stmt.order_by(desc(Card.recommend_weight), desc(Card.stats_plays), desc(Card.created_at), Card.id)
    rows = (await db.scalars(stmt.offset(offset).limit(limit + 1))).all()
    return {"items": [_serialize_card(c) for c in rows[:limit]], "count": min(limit, len(rows)),
            "has_more": len(rows) > limit}


def _is_uuid(value):
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


@router.get("/cards/ranking")
async def cards_ranking(
    period: str = Query(default="week", pattern="^(day|week|month)$"),
    limit: int = Query(default=10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Popularity ranking by plays, likes, and recommend weight."""
    rows = (
        await db.scalars(
            select(Card)
            .where(Card.visibility == "public")
            .order_by(desc(Card.stats_plays), desc(Card.stats_likes), desc(Card.recommend_weight))
            .limit(limit)
        )
    ).all()
    return {"period": period, "items": [_serialize_card(c) for c in rows]}


@router.get("/me/cards")
async def list_my_cards(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(Card)
            .where(Card.author_id == user.id, Card.visibility != "deleted")
            .order_by(desc(Card.updated_at))
        )
    ).all()
    return {"items": [_serialize_card(c, include_full=True) for c in rows]}


@router.delete("/cards/{card_id}")
async def delete_my_card(
    card_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id and user.role not in {"operator", "super_admin"}:
        raise forbidden("仅创作者或管理员可删除角色卡")
    card.visibility = "deleted"
    await db.commit()
    return {"id": str(card.id), "visibility": card.visibility}


@router.get("/cards/{card_id}")
async def get_card_detail(
    card_id: uuid.UUID,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.visibility == "deleted" or (card.visibility not in {"public", "unlisted"} and (user is None or user.id != card.author_id)):
        raise forbidden("该角色卡未公开")

    assets = (
        await db.scalars(
            select(CardAsset)
            .where(CardAsset.card_id == card.id, True if user and card.author_id==user.id else CardAsset.is_enabled.is_(True))
            .order_by(CardAsset.sort_order)
        )
    ).all()
    mods = (await db.scalars(select(CardMod).where(CardMod.card_id == card.id))).all()
    wb_count = len(
        (await db.scalars(select(WorldbookEntry.id).where(WorldbookEntry.card_id == card.id))).all()
    )

    payload = _serialize_card(card, include_full=True)
    if not user or user.id != card.author_id:
        payload.pop("system_prompt", None)
        payload.pop("planted_threads_json", None)
        schema = dict(card.opening_schema_json or {})
        schema.pop("_st_prompt", None)
        payload["opening_schema_json"] = schema
        manifest = dict(card.theater_manifest_json or {})
        payload["theater_manifest_json"] = {
            key: manifest[key] for key in ("scene_image", "initial_stage", "choices", "reveal_image", "focus_x")
            if key in manifest
        }
        payload["theater_manifest_json"]["private_props"] = [
            {k: item[k] for k in ("key", "name", "cg_key") if k in item}
            for item in manifest.get("private_props") or [] if isinstance(item, dict)
        ]
    payload["worldbook_count"] = wb_count
    payload["assets"] = [
        {
            "id": str(a.id),
            "asset_type": a.asset_type,
            "asset_key": a.asset_key,
            "label": a.label,
            "image_url": a.image_url,
            "thumb_url": a.thumb_url,
            "is_enabled": a.is_enabled,
        }
        for a in assets
    ]
    payload["mods"] = [
        {
            "id": str(m.id),
            "mod_type": m.mod_type,
            "name": m.name,
            "config_json": m.config_json,
            "is_default_enabled": m.is_default_enabled,
        }
        for m in mods
    ]
    return payload


@router.post("/cards", status_code=201)
async def create_card(
    body: CardCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    has_cot = detect_inline_cot(body.system_prompt, body.first_message)
    policy = body.memory_policy or (
        "xingmeng_native" if body.card_mode == "native_theater" else "hybrid_augment"
    )
    card = Card(
        author_id=user.id,
        slug=f"card-{secrets.token_hex(6)}",
        title=body.title,
        subtitle=body.subtitle,
        summary=body.summary,
        card_mode=body.card_mode,
        card_genre=body.card_genre,
        cover_url=body.cover_url,
        tags=body.tags,
        system_prompt=body.system_prompt,
        first_message=body.first_message,
        opening_html=body.opening_html,  # Verbatim, never sanitized
        opening_schema_json=body.opening_schema_json,
        has_inline_cot=has_cot,
        memory_policy=policy,
        default_preflight_mode=body.default_preflight_mode,
        default_cot_strategy=body.default_cot_strategy,
        state_slots_schema_json=body.state_slots_schema_json,
        planted_threads_json=body.planted_threads_json,
        theater_manifest_json=body.theater_manifest_json,
        visibility=body.visibility,
    )
    db.add(card)
    await db.commit()
    await db.refresh(card)
    return _serialize_card(card, include_full=True)


@router.patch("/cards/{card_id}")
async def update_card(
    card_id: uuid.UUID,
    body: CardUpdateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id and user.role not in {"operator", "super_admin"}:
        raise forbidden("仅创作者或管理员可编辑此角色卡")

    if body.card_mode and body.card_mode != card.card_mode:
        raise forbidden("作品类型不可更改，请另建作品")
    for field_name, value in body.model_dump(exclude_unset=True).items():
        setattr(card, field_name, value)
    card.has_inline_cot = detect_inline_cot(card.system_prompt, card.first_message)
    await db.commit()
    await db.refresh(card)
    return _serialize_card(card, include_full=True)


@router.get("/cards/{card_id}/st-source")
async def download_st_source(card_id: uuid.UUID, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    src = await db.scalar(select(StCardSource).join(Card, Card.id == StCardSource.card_id)
                          .where(Card.id == card_id, Card.author_id == user.id))
    if src is None:
        raise not_found("没有可下载的导入原件")
    ext = "png" if src.original.startswith(b"\x89PNG") else "json"
    return Response(src.original, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{card_id}.{ext}"',
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "X-Content-SHA256": src.sha256,
    })


@router.post("/cards/import/st", status_code=201)
async def import_st_card(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    raw_bytes = await read_upload_bounded(file, max_bytes=20 * 1024 * 1024)
    parsed = parse_st_card_bytes(raw_bytes, filename=file.filename or "")

    cover_url: str | None = None
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        try:
            saved = save_image_bytes(cover_only(raw_bytes), category="card_covers")
            cover_url = str(saved["url"])
        except Exception:
            cover_url = None

    inferred_policy = (
        "native_card_first"
        if (parsed.regex_mods or len(parsed.worldbook_entries) >= 5 or parsed.has_inline_cot)
        else "hybrid_augment"
    )
    safe_title = await check_text_safety(db, parsed.title, field_name="角色卡标题")
    card = Card(
        author_id=user.id,
        slug=f"st-{secrets.token_hex(6)}",
        title=safe_title,
        summary=parsed.summary,
        cover_url=cover_url,
        card_mode="classic_rp",
        card_genre=next((g for g in ("修仙","跑团","RPG","科幻","悬疑","奇幻","治愈","都市","恋爱") if g in (parsed.title + " " + " ".join(parsed.tags or []))), "综合"),
        tags=parsed.tags,
        system_prompt=parsed.system_prompt,
        first_message=parsed.first_message,
        opening_html=parsed.opening_html,
        opening_schema_json={
            **({"alternate_greetings": parsed.alternate_greetings} if parsed.alternate_greetings else {}),
            "_st_prompt": parsed.st_prompt,
        },
        has_inline_cot=parsed.has_inline_cot,
        memory_policy=inferred_policy,
        visibility="draft",
    )
    db.add(card)
    await db.flush()

    db.add(StCardSource(card_id=card.id, original=raw_bytes, spec=parsed.raw_spec[:64],
                         sha256=hashlib.sha256(raw_bytes).hexdigest()))
    for wb in parsed.worldbook_entries:
        db.add(
            WorldbookEntry(
                card_id=card.id,
                title=wb.title,
                category=wb.category,
                st_options=wb.st_options,
                keywords=wb.keywords,
                content=wb.content,
                is_constant=wb.is_constant,
                priority=wb.priority,
                is_enabled=wb.is_enabled,
            )
        )

    for index, script in enumerate(parsed.helper_scripts):
        db.add(CardMod(
            card_id=card.id, author_id=user.id, mod_type="st_script", name=script["name"],
            config_json={"content": script["content"], "st_order": index},
            is_default_enabled=script["enabled"],
        ))

    for index, rmod in enumerate(parsed.regex_mods):
        db.add(
            CardMod(
                card_id=card.id,
                mod_type="regex",
                name=rmod.name,
                author_id=user.id,
                config_json={
                    "find_regex": rmod.find_regex,
                    "replace_string": rmod.replace_string,
                    "scope": rmod.scope,
                    "also_prompt": rmod.also_prompt,
                    "placement": rmod.placement,
                    "min_depth": rmod.min_depth,
                    "max_depth": rmod.max_depth,
                    "st_order": index,
                },
                is_default_enabled=not rmod.disabled,
            )
        )

    await db.commit()
    result = _serialize_card(card, include_full=True)
    result["imported_worldbook_count"] = len(parsed.worldbook_entries)
    result["imported_regex_count"] = len(parsed.regex_mods)
    result["imported_script_count"] = len(parsed.helper_scripts)
    return result


@router.get("/cards/{card_id}/worldbook")
async def list_worldbook(
    card_id: uuid.UUID,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.visibility not in {"public", "unlisted"} and (
        user is None or (card.author_id != user.id and user.role not in {"operator", "super_admin", "moderator"})
    ):
        raise forbidden("该私有角色卡的世界书仅创作者可查看")
    rows = (
        await db.scalars(
            select(WorldbookEntry)
            .where(WorldbookEntry.card_id == card_id)
            .order_by(WorldbookEntry.priority)
        )
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "title": r.title,
                "category": r.category,
                "keywords": r.keywords,
                "content": r.content,
                "is_constant": r.is_constant,
                "priority": r.priority,
                "is_enabled": r.is_enabled,
            }
            for r in rows
        ]
    }


@router.post("/cards/{card_id}/worldbook", status_code=201)
async def add_worldbook_entry(
    card_id: uuid.UUID,
    body: WorldbookReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id:
        raise forbidden("仅创作者可修改世界书")
    entry = WorldbookEntry(card_id=card_id, **body.model_dump())
    db.add(entry)
    await db.commit()
    return {"id": str(entry.id), "title": entry.title}


@router.get("/cards/{card_id}/mods")
async def list_card_mods(
    card_id: uuid.UUID,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.visibility not in {"public", "unlisted"} and (
        user is None or (card.author_id != user.id and user.role not in {"operator", "super_admin", "moderator"})
    ):
        raise forbidden("该私有角色卡的 MOD 仅创作者可查看")
    rows = (await db.scalars(select(CardMod).where(CardMod.card_id == card_id))).all()
    return {
        "items": [
            {
                "id": str(m.id),
                "mod_type": m.mod_type,
                "name": m.name,
                "config_json": m.config_json,
                "is_default_enabled": m.is_default_enabled,
            }
            for m in rows
        ]
    }


@router.post("/cards/{card_id}/mods", status_code=201)
async def create_card_mod(
    card_id: uuid.UUID,
    body: CardModReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id:
        raise forbidden("仅创作者可配置卡级 MOD")
    mod = CardMod(
        card_id=card_id,
        mod_type=body.mod_type,
        name=body.name,
        author_id=user.id,
        config_json=body.config_json,
        is_default_enabled=body.is_default_enabled,
    )
    db.add(mod)
    await db.commit()
    return {"id": str(mod.id), "name": mod.name, "mod_type": mod.mod_type}


@router.patch("/cards/{card_id}/worldbook/{entry_id}")
async def update_worldbook_entry(
    card_id: uuid.UUID,
    entry_id: uuid.UUID,
    body: WorldbookReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id and user.role not in {"operator", "super_admin"}:
        raise forbidden("仅创作者可修改世界书")
    entry = await db.get(WorldbookEntry, entry_id)
    if entry is None or entry.card_id != card_id:
        raise not_found("世界书条目不存在")
    for k, v in body.model_dump().items():
        setattr(entry, k, v)
    await db.commit()
    return {"id": str(entry.id), "title": entry.title, "is_enabled": entry.is_enabled}


@router.delete("/cards/{card_id}/worldbook/{entry_id}")
async def delete_worldbook_entry(
    card_id: uuid.UUID,
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    if card.author_id != user.id and user.role not in {"operator", "super_admin"}:
        raise forbidden("仅创作者可删除世界书")
    entry = await db.get(WorldbookEntry, entry_id)
    if entry is None or entry.card_id != card_id:
        raise not_found("世界书条目不存在")
    await db.delete(entry)
    await db.commit()
    return {"deleted": True}


@router.get("/mods")
async def list_public_mods(
    mod_type: str | None = Query(default=None),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(CardMod).where(CardMod.card_id.is_(None))
    if mod_type:
        stmt = stmt.where(CardMod.mod_type == mod_type)
    rows = (await db.scalars(stmt.order_by(desc(CardMod.is_official), desc(CardMod.created_at)))).all()
    items = []
    for m in rows:
        owner = bool(user and user.id == m.author_id)
        private = (m.config_json or {}).get("_xm_private") is True
        if not private or owner:
            items.append(dict(id=str(m.id), mod_type=m.mod_type, name=m.name,
                              is_official=m.is_official, config_json=m.config_json,
                              is_default_enabled=m.is_default_enabled, mine=owner, private=private))
    return {"items": items}


class ModVisibility(BaseModel):
    public: bool


@router.patch("/mods/{mod_id}/visibility")
async def change_mod_visibility(mod_id: uuid.UUID, body: ModVisibility,
                                user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    mod = await db.get(CardMod, mod_id)
    if not mod or mod.card_id is not None or mod.author_id != user.id:
        raise not_found("找不到自建 MOD")
    mod.config_json = {**mod.config_json, "_xm_private": not body.public}
    await db.commit()
    return {"private": not body.public}


@router.post("/mods", status_code=201)
async def create_public_mod(
    body: CardModReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    safe_name = await check_text_safety(db, body.name, field_name="MOD 名称")
    mod = CardMod(
        card_id=None,
        mod_type=body.mod_type,
        name=safe_name,
        author_id=user.id,
        config_json={**body.config_json, "_xm_private": True},
        is_official=user.role in {"operator", "super_admin"},
        is_default_enabled=body.is_default_enabled,
    )
    db.add(mod)
    await db.commit()
    return {"id": str(mod.id), "name": mod.name, "mod_type": mod.mod_type}
