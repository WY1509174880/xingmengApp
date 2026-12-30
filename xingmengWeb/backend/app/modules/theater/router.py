"""Authenticated creator endpoints, independent of the story chat runtime."""

import asyncio
import importlib.util
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db
from app.db.models import AiCardProject, User
from app.modules.auth.deps import get_current_user
from app.modules.stories.router import _resolve_provider_config
from app.shared.errors import AppError, forbidden
from app.shared.moderation import check_rate_limit, check_text_safety

from . import images, script

router = APIRouter(prefix="/api/v1/ai-studio/theater", tags=["theater studio"])


def allowed(request, user):
    s = get_settings()
    return (
        s.app_env in ("test", "development")
        and request.client
        and request.client.host in ("127.0.0.1", "::1")
    ) or str(user.id) in s.theater_ai_creators.split(",")


def token():
    s = get_settings()
    if s.theater_grok_api_key:
        return s.theater_grok_api_key
    if s.app_env != "development" or not s.theater_grok_helper:
        return None
    try:
        spec = importlib.util.spec_from_file_location("theater_local_provider", Path(s.theater_grok_helper))
        provider = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(provider)
        return provider.get_access_token()
    except Exception as e:
        raise AppError("GROK_LOGIN", "本地生图服务未登录或配置不可用", 503) from e


@router.get("/config")
async def config(request: Request, user: User = Depends(get_current_user)):
    s = get_settings()
    return dict(
        enabled=s.theater_review_enabled,
        ai=bool(allowed(request, user)),
        image=bool(
            allowed(request, user)
            and (s.theater_grok_api_key or s.app_env == "development" and s.theater_grok_helper)
        ),
    )


@router.get("/projects")
async def projects(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.scalars(
            select(AiCardProject)
            .where(AiCardProject.author_id == user.id)
            .order_by(AiCardProject.updated_at.desc())
        )
    ).all()
    return [
        dict(
            id=str(r.id),
            target=r.target_card_id,
            title=r.draft_json.get("title"),
            step=r.current_step,
            cover=r.draft_json.get("cover"),
        )
        for r in rows
        if r.draft_json.get("format") == "xm.theater.2"
    ]


@router.post("/{task}")
async def generate(
    task: str,
    body: dict,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if task not in ("write", "edit", "try", "image"):
        raise AppError("NO_TASK", "未知任务", 404)
    if not allowed(request, user):
        raise forbidden("剧场模型尚未对当前账号开放，仍可编辑作品")
    await check_rate_limit(
        f"theater:{user.id}:{task}",
        max_hits={"write": 4, "edit": 15, "try": 24, "image": 20}[task],
        window_sec=60,
    )
    try:
        data = {k: v for k, v in body.items() if k != "refs"}
        script.guard(len(json.dumps(data, ensure_ascii=False)) < 100000, "请缩短内容")
        if task == "image":
            script.guard(len(body.get("refs", {})) <= 3, "参考图数量过多")
            await check_text_safety(
                db, body.get("note", "") + " " + str(body.get("frame", {})), field_name="画面"
            )
            await db.rollback()
            return await images.render(await asyncio.to_thread(token), body)
        cfg, _, _ = await _resolve_provider_config(db, "deepseek-v4.1-flash", user=user)
        if cfg.upstream_model != "deepseek-flash":
            raise AppError("MODEL_UNAVAILABLE", "未配置 DeepSeek V4.1 Flash", 503)
        await check_text_safety(db, json.dumps(data, ensure_ascii=False), field_name="剧场创作")
        await db.rollback()
        if task == "write":
            idea = body["idea"]
            script.letters(idea, "title outline genre")
            script.guard(len(idea.get("cast", [])) <= 2, "本版支持两位主演")
            return await script.write_plan(cfg, idea)
        if task == "edit":
            return await script.ask(
                cfg,
                '互动剧编剧。根据作者要求润色，保持事实，返回 {"text":"新的中文段落，最多300字"}',
                data,
                800,
                lambda x: script.letters(x, "text"),
            )
        script.guard(0 < len(body["action"]) <= 450, "请填写动作或台词")
        return await script.directed(cfg, body["plan"], body["history"][-24:], body["action"])
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as e:
        raise AppError("THEATER_INVALID", "请检查人物、场景与参考图是否齐全", 422) from e
