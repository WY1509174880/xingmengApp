from __future__ import annotations

import html
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db, utcnow
from app.db.models import (
    BillingPlan,
    Card,
    CardComment,
    CommunityPost,
    CommunityPostComment,
    ContentReport,
    Notification,
    PaymentOrder,
    Reaction,
    StoryBook,
    StoryBranch,
    StorySession,
    SystemConfig,
    TurnUsageRecord,
    User,
    UserCheckin,
    UserFollow,
    WalletLedger,
)
from app.modules.auth.deps import get_current_user, get_optional_user
from app.modules.billing.service import credit_or_debit
from app.modules.memory.engine import get_branch_turn_chain
from app.shared.errors import AppError, forbidden, not_found
from app.shared.moderation import check_text_safety

router = APIRouter(prefix="/api/v1", tags=["social"])


class BookCreateReq(BaseModel):
    session_id: uuid.UUID
    branch_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=120)
    subtitle: str | None = Field(default=None, max_length=200)
    theme_style: str = Field(default="starlight", pattern="^(starlight|paper|theater_poster)$")
    visibility: str = Field(default="private", pattern="^private$")
    turn_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class CommentCreateReq(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    parent_comment_id: uuid.UUID | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    tag: str = Field(default="全部", max_length=32)


class OrderCreateReq(BaseModel):
    plan_code: str = Field(min_length=1, max_length=64)
    channel: str = Field(default="sandbox", pattern="^(wechat|alipay|apple_iap|google_play|sandbox)$")


class ReportCreateReq(BaseModel):
    target_type: str = Field(pattern="^(card|comment|book|post|mod)$")
    target_id: str = Field(min_length=1, max_length=128)
    reason_code: str = Field(default="inappropriate", max_length=32)
    detail: str = Field(default="", max_length=1000)


class CommunityPostCreateReq(BaseModel):
    card_id: uuid.UUID | None = None
    topic: str = Field(default="剧情分享", max_length=40)
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=4000)
    excerpt_quote: str = Field(default="", max_length=1000)


class CommunityCommentCreateReq(BaseModel):
    content: str = Field(min_length=1, max_length=1000)


class ReactionToggleReq(BaseModel):
    target_type: str = Field(pattern="^(card|book|comment)$")
    target_id: uuid.UUID
    reaction: str = Field(pattern="^(like|favorite)$")


class MarkReadReq(BaseModel):
    category: str | None = Field(default=None, pattern="^(like_fav|comment_reply|creator_system)$")
    notification_ids: list[uuid.UUID] | None = None


@router.get("/wallet/ledger")
async def get_wallet_ledger(
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    entries = (
        await db.scalars(
            select(WalletLedger)
            .where(WalletLedger.user_id == user.id)
            .order_by(desc(WalletLedger.created_at))
            .limit(limit)
        )
    ).all()
    usages = (
        await db.scalars(
            select(TurnUsageRecord)
            .where(TurnUsageRecord.user_id == user.id)
            .order_by(desc(TurnUsageRecord.created_at))
            .limit(limit)
        )
    ).all()
    return {
        "ledger": [
            {
                "id": str(e.id),
                "entry_type": e.entry_type,
                "delta_stardust": float(e.delta_stardust),
                "balance_after": float(e.balance_after),
                "ref_type": e.ref_type,
                "ref_id": e.ref_id,
                "meta": e.meta_json,
                "created_at": e.created_at.isoformat(),
            }
            for e in entries
        ],
        "recent_token_usage": [
            {
                "turn_id": str(u.turn_id),
                "model_key": u.model_key,
                "input_tokens": u.input_tokens,
                "cached_input_tokens": u.cached_input_tokens,
                "output_tokens": u.output_tokens,
                "preflight_tokens": u.preflight_input_tokens + u.preflight_output_tokens,
                "stardust_cost": float(u.stardust_cost),
            }
            for u in usages
        ],
    }


# Never expose legacy whole-branch snapshots via anonymous reads.
PUBLIC_EXCERPT = "excerpt_public"


def _quote(text: str) -> str:
    text = re.sub(r"<(script|style|details|think|thinking|template)\b[^>]*>.*?</\1\s*>|<!--.*?-->",
                  "", text, flags=re.S | re.I)
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())


async def _selected(db, user, session_id, branch_id, ids):
    sess = await db.get(StorySession, session_id)
    if not sess or sess.user_id != user.id or sess.is_deleted:
        raise not_found("会话不存在")
    branch = await db.get(StoryBranch, branch_id or sess.active_branch_id)
    if not branch or branch.session_id != sess.id:
        raise not_found("分支不存在")
    chain = await get_branch_turn_chain(db, sess.id, branch.id)
    hidden = {i for t in chain for i in ((t.inspector_json or {}).get("hidden") or [])}
    selected = set(ids)
    chapters = []
    for t in chain:
        if (t.id not in selected or t.is_deleted or t.role not in {"user", "assistant", "system_opening"}
                or (t.inspector_json or {}).get("st", {}).get("is_hidden") or t.turn_index - 1 in hidden):
            continue
        text = _quote(t.raw_content or t.narrative_text or "")
        if text:
            chapters.append(dict(turn_id=str(t.id), revision=t.revision, role=t.role, text=text))
    if not ids or len(chapters) != len(ids):
        raise AppError("BOOK_SELECTION", "含重复、隐藏、无正文或不属于该分支的消息，请重新选择", 409)
    return branch.id, chapters


@router.post("/books", status_code=201)
async def create_story_book(body: BookCreateReq, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    bid, chapters = await _selected(db, user, body.session_id, body.branch_id, body.turn_ids)
    book = StoryBook(author_id=user.id, session_id=body.session_id, branch_id=bid,
                     title=body.title, subtitle=body.subtitle, theme_style=body.theme_style,
                     chapters_json=chapters, visibility="excerpt_draft")
    db.add(book)
    await db.commit()
    return {"id": str(book.id), "title": book.title, "theme_style": book.theme_style,
            "chapter_count": len(chapters), "visibility": "private", "chapters": chapters,
            "can_publish": get_settings().community_excerpts}


@router.post("/books/{book_id}/publish")
async def publish_story_book(book_id: uuid.UUID, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    if not get_settings().community_excerpts:
        raise forbidden("社区书摘暂未开放")
    book = await db.scalar(select(StoryBook).where(StoryBook.id == book_id,
                           StoryBook.author_id == user.id).with_for_update())
    if not book:
        raise not_found("书摘不存在")
    if book.visibility == PUBLIC_EXCERPT:
        return {"id": str(book.id), "visibility": "community"}
    if book.visibility != "excerpt_draft":
        raise forbidden("旧书请重新选择摘录并预览")
    ids = [uuid.UUID(ch["turn_id"]) for ch in book.chapters_json]
    _, chapters = await _selected(db, user, book.session_id, book.branch_id, ids)
    if chapters != book.chapters_json:
        raise AppError("BOOK_CHANGED", "对话已变更，请重新预览", 409)
    await check_text_safety(db, book.title, field_name="书名")
    if book.subtitle:
        await check_text_safety(db, book.subtitle, field_name="题记")
    for chapter in chapters:
        await check_text_safety(db, chapter["text"], field_name="书摘")
    db.add(CommunityPost(id=book.id, author_id=user.id, topic="星梦成书",
                         title="【星梦成书】" + book.title,
                         body=f"{book.subtitle or ''} · 共收录 {len(chapters)} 条书摘",
                         excerpt_quote=chapters[0]["text"][:96]))
    book.visibility = PUBLIC_EXCERPT
    await db.commit()
    return {"id": str(book.id), "visibility": "community"}


@router.get("/books")
async def list_community_books(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(StoryBook)
            .where(StoryBook.visibility == PUBLIC_EXCERPT, get_settings().community_excerpts)
            .order_by(desc(StoryBook.created_at))
            .limit(limit)
        )
    ).all()
    return {
        "items": [
            {
                "id": str(b.id),
                "title": b.title,
                "subtitle": b.subtitle,
                "theme_style": b.theme_style,
                "cover_url": b.cover_url,
                "stats_likes": b.stats_likes,
                "chapter_count": len(b.chapters_json or []),
            }
            for b in rows
        ]
    }


@router.get("/books/{book_id}/export.html", response_class=HTMLResponse)
async def export_book_html(
    book_id: uuid.UUID,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    book = await db.get(StoryBook, book_id)
    if book is None:
        raise not_found("成书不存在")
    if not (book.visibility == PUBLIC_EXCERPT and get_settings().community_excerpts) and (
        user is None or book.author_id != user.id
    ):
        raise forbidden("该私有成书仅作者本人可导出")
    bg = "#0c1222" if book.theme_style == "starlight" else ("#f7f3eb" if book.theme_style == "paper" else "#12101a")
    fg = "#e8edf7" if book.theme_style != "paper" else "#231f1a"
    blocks: list[str] = []
    for ch in book.chapters_json or []:
        if ch.get("cg_url"):
            blocks.append(f'<figure><img src="{html.escape(str(ch["cg_url"]))}" style="max-width:100%;border-radius:12px"/></figure>')
        blocks.append(f'<p style="line-height:1.85;margin:16px 0">{html.escape(str(ch.get("text") or ""))}</p>')

    doc = (
        f"<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>{html.escape(book.title)}</title>"
        f"<body style='background:{bg};color:{fg};max-width:740px;margin:48px auto;padding:0 24px;font-family:serif'>"
        f"<h1>{html.escape(book.title)}</h1>"
        f"<p style='opacity:.72'>{html.escape(book.subtitle or '')}</p><hr/>"
        f"{''.join(blocks)}</body></html>"
    )
    return HTMLResponse(content=doc)


@router.post("/cards/{card_id}/comments", status_code=201)
async def create_comment(
    card_id: uuid.UUID,
    body: CommentCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if not card or (card.visibility not in {"public","unlisted"} and card.author_id!=user.id):
        raise not_found("角色卡不存在")
    safe_content = await check_text_safety(db, body.content, field_name="评论内容")
    comment = CardComment(
        card_id=card.id,
        user_id=user.id,
        parent_comment_id=body.parent_comment_id,
        rating=body.rating,
        tag=body.tag,
        content=safe_content,
    )
    db.add(comment)
    await db.flush()

    if body.rating is not None:
        avg_val = await db.scalar(
            select(func.avg(CardComment.rating)).where(
                CardComment.card_id == card.id,
                CardComment.status == "visible",
                CardComment.rating.is_not(None),
            )
        )
        if avg_val is not None:
            card.stats_rating_avg = Decimal(str(round(float(avg_val), 2)))

    if card.author_id != user.id:
        db.add(
            Notification(
                recipient_id=card.author_id,
                category="comment_reply",
                actor_id=user.id,
                target_type="card",
                target_id=str(card.id),
                target_thumb_url=card.cover_url,
                title=f"{user.nickname} 评论了你的作品《{card.title}》",
                body_preview=safe_content[:140],
            )
        )
    await db.commit()
    return {
        "id": str(comment.id),
        "content": comment.content,
        "rating": comment.rating,
        "tag": comment.tag,
        "author_nickname": user.nickname,
    }


@router.get("/cards/{card_id}/comments")
async def list_comments(
    card_id: uuid.UUID,
    tag: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(CardComment, User.nickname, User.avatar_url)
        .join(User, User.id == CardComment.user_id)
        .where(CardComment.card_id == card_id, CardComment.status == "visible")
    )
    if tag and tag != "全部":
        stmt = stmt.where(CardComment.tag == tag)
    rows = (await db.execute(stmt.order_by(desc(CardComment.created_at)).limit(50))).all()
    distribution = (await db.execute(select(CardComment.rating,func.count()).where(
        CardComment.card_id==card_id, CardComment.status=="visible",CardComment.rating.is_not(None)
    ).group_by(CardComment.rating))).all()
    return {
        "ratings": dict(distribution),
        "items": [
            {
                "id": str(c.id),
                "user_id": str(c.user_id),
                "author_nickname": nick,
                "author_avatar": avatar,
                "rating": c.rating,
                "tag": c.tag,
                "stats_likes": c.stats_likes,
                "content": c.content,
                "created_at": c.created_at.isoformat(),
            }
            for c, nick, avatar in rows
        ]
    }


@router.post("/reactions/toggle")
async def toggle_reaction(
    body: ReactionToggleReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if body.target_type=="card":
        target=await db.get(Card,body.target_id)
        if not target or target.visibility not in {"public","unlisted"}:
            raise not_found("角色卡不可用")
    existing = await db.scalar(
        select(Reaction).where(
            Reaction.user_id == user.id,
            Reaction.target_type == body.target_type,
            Reaction.target_id == body.target_id,
            Reaction.reaction == body.reaction,
        )
    )
    if existing is not None:
        await db.delete(existing)
        active = False
    else:
        db.add(
            Reaction(
                user_id=user.id,
                target_type=body.target_type,
                target_id=body.target_id,
                reaction=body.reaction,
            )
        )
        active = True

    if body.target_type == "card":
        card = await db.get(Card, body.target_id)
        if card is not None:
            if body.reaction == "like":
                card.stats_likes = max(0, card.stats_likes + (1 if active else -1))
            if active and card.author_id != user.id:
                db.add(
                    Notification(
                        recipient_id=card.author_id,
                        category="like_fav",
                        actor_id=user.id,
                        target_type="card",
                        target_id=str(card.id),
                        target_thumb_url=card.cover_url,
                        title=f"{user.nickname} {'赞了' if body.reaction == 'like' else '收藏了'}《{card.title}》",
                        body_preview="",
                    )
                )
    elif body.target_type == "book":
        book = await db.get(StoryBook, body.target_id)
        if book is not None and body.reaction == "like":
            book.stats_likes = max(0, book.stats_likes + (1 if active else -1))

    await db.commit()
    return {"active": active}


@router.get("/notifications/summary")
async def notification_summary(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Consumer-app notification summary: 3 quick tiles (like_fav / comment_reply / creator_system)."""
    rows = (
        await db.execute(
            select(Notification.category, func.count())
            .where(Notification.recipient_id == user.id, Notification.is_read.is_(False))
            .group_by(Notification.category)
        )
    ).all()
    counts = {"like_fav": 0, "comment_reply": 0, "creator_system": 0}
    for cat, cnt in rows:
        if cat in counts:
            counts[str(cat)] = int(cnt)
    return {"total_unread": sum(counts.values()), "categories": counts}


@router.get("/notifications")
async def list_notifications(
    offset: int = Query(default=0, ge=0),
    category: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Notification).where(Notification.recipient_id == user.id)
    if category:
        stmt = stmt.where(Notification.category == category)
    rows = (await db.scalars(stmt.order_by(desc(Notification.created_at),Notification.id).offset(offset).limit(limit))).all()
    return {
        "items": [
            {
                "id": str(n.id),
                "category": n.category,
                "target_type": n.target_type,
                "target_id": n.target_id,
                "target_thumb_url": n.target_thumb_url,
                "title": n.title,
                "body_preview": n.body_preview,
                "agg_count": n.agg_count,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ]
    }


@router.post("/notifications/mark-read")
async def mark_notifications_read(
    body: MarkReadReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    stmt = select(Notification).where(
        Notification.recipient_id == user.id,
        Notification.is_read.is_(False),
    )
    if body.category:
        stmt = stmt.where(Notification.category == body.category)
    if body.notification_ids:
        stmt = stmt.where(Notification.id.in_(body.notification_ids))
    rows = (await db.scalars(stmt)).all()
    for n in rows:
        n.is_read = True
    await db.commit()
    return {"marked_read": len(rows)}


@router.delete("/books/{book_id}")
async def delete_book(
    book_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    book = await db.get(StoryBook, book_id)
    if book is None:
        raise not_found("成书不存在")
    if book.author_id != user.id:
        raise forbidden("仅作者可删除成书")
    if book.visibility == PUBLIC_EXCERPT:
        post = await db.get(CommunityPost, book.id)
        if post and post.author_id == user.id:
            post.status = "hidden"
    await db.delete(book)
    await db.commit()
    return {"ok": True}


# ============================================================
# Daily Check-in, Billing Plans & Orders (M5.1)
# ============================================================


@router.get("/me/checkin-status")
async def get_checkin_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    today_row = await db.scalar(
        select(UserCheckin).where(UserCheckin.user_id == user.id, UserCheckin.checkin_date == today)
    )
    total_days = int(
        (await db.scalar(select(func.count()).select_from(UserCheckin).where(UserCheckin.user_id == user.id))) or 0
    )
    return {
        "checked_in_today": today_row is not None,
        "streak_days": today_row.streak_days if today_row else total_days,
        "total_days": total_days,
    }


@router.post("/me/checkin", status_code=201)
async def daily_checkin(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    existing = await db.scalar(
        select(UserCheckin).where(UserCheckin.user_id == user.id, UserCheckin.checkin_date == today)
    )
    if existing is not None:
        raise AppError("ALREADY_CHECKED_IN", "今天已经签过到啦", 409)

    cfg = await db.get(SystemConfig, "economy_settings")
    reward_val = Decimal(str(((cfg.value_json if cfg else None) or {}).get("checkin_reward_stardust", 120)))

    yesterday = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
    prev = await db.scalar(
        select(UserCheckin).where(UserCheckin.user_id == user.id, UserCheckin.checkin_date == yesterday)
    )
    streak = (prev.streak_days + 1) if prev else 1

    rec = UserCheckin(
        user_id=user.id,
        checkin_date=today,
        reward_stardust=reward_val,
        streak_days=streak,
    )
    db.add(rec)
    entry = await credit_or_debit(
        db,
        user_id=user.id,
        idempotency_key=f"checkin:{user.id}:{today}",
        entry_type="daily_checkin",
        delta=reward_val,
        ref_type="checkin",
        ref_id=today,
        meta={"streak_days": streak},
    )
    await db.commit()
    return {
        "checked_in": True,
        "reward_stardust": float(reward_val),
        "streak_days": streak,
        "balance_after": float(entry.balance_after),
    }


@router.get("/billing/plans")
async def list_public_billing_plans(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    economy = await db.get(SystemConfig, "economy_settings")
    settings = (economy.value_json if economy else None) or {}
    rows = (
        await db.scalars(
            select(BillingPlan).where(BillingPlan.is_enabled.is_(True)).order_by(BillingPlan.sort_order)
        )
    ).all()
    return {
        # Only expose the rate used by billing; order confirmation remains disabled in the storefront.
        "pro_discount_rate": float(settings.get("pro_discount_rate", 0.8)),
        "items": [
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "plan_kind": p.plan_kind,
                "price_cny": float(p.price_cny),
                "stardust_amount": float(p.stardust_amount),
                "pro_tier": p.pro_tier,
                "pro_days": p.pro_days,
                "iap_product_id": p.iap_product_id,
                "badge_text": p.badge_text,
            }
            for p in rows
        ]
    }


@router.post("/billing/orders", status_code=201)
async def create_payment_order(
    body: OrderCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if get_settings().app_env == "production":
        raise forbidden("暂未开放充值")
    plan = await db.scalar(
        select(BillingPlan).where(BillingPlan.code == body.plan_code, BillingPlan.is_enabled.is_(True))
    )
    if plan is None:
        raise not_found("套餐不存在或已下线")
    order_no = f"XM{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}{secrets.token_hex(4).upper()}"
    order = PaymentOrder(
        order_no=order_no,
        user_id=user.id,
        plan_id=plan.id,
        channel=body.channel,
        amount_cny=plan.price_cny,
        stardust_granted=plan.stardust_amount,
        pro_tier_granted=plan.pro_tier,
        pro_days_granted=plan.pro_days,
        status="pending",
    )
    db.add(order)
    await db.commit()
    return {
        "order_no": order.order_no,
        "amount_cny": float(order.amount_cny),
        "channel": order.channel,
        "status": order.status,
    }


@router.post("/billing/orders/{order_no}/confirm")
async def confirm_payment_order(
    order_no: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Settle a sandbox/verified payment order idempotently with row lock (forbidden for regular users in prod)."""
    is_admin = user.role in {"operator", "super_admin"}
    if get_settings().app_env == "production" and not is_admin:
        raise forbidden("生产环境仅支持支付网关验签回调或超级管理员核销订单")
    order = await db.scalar(
        select(PaymentOrder).where(PaymentOrder.order_no == order_no).with_for_update()
    )
    if order is None or (order.user_id != user.id and not is_admin):
        raise not_found("订单不存在")
    if not is_admin and order.channel != "sandbox":
        raise forbidden("普通用户仅允许确认 sandbox 演练订单")
    if order.status == "paid":
        return {"order_no": order.order_no, "status": "paid", "already_settled": True}
    if order.status != "pending":
        raise AppError("ORDER_INVALID_STATE", f"订单当前状态不可支付: {order.status}", 409)

    order.status = "paid"
    order.paid_at = utcnow()
    balance_after = 0.0
    if order.stardust_granted > 0:
        entry = await credit_or_debit(
            db,
            user_id=order.user_id,
            idempotency_key=f"order_pay:{order.order_no}",
            entry_type="recharge",
            delta=order.stardust_granted,
            ref_type="payment_order",
            ref_id=order.order_no,
            meta={"channel": order.channel, "amount_cny": float(order.amount_cny)},
        )
        balance_after = float(entry.balance_after)

    if order.pro_tier_granted and order.pro_days_granted > 0:
        buyer = await db.get(User, order.user_id)
        if buyer is not None:
            buyer.pro_tier = order.pro_tier_granted
            base_dt = buyer.pro_expires_at if (buyer.pro_expires_at and buyer.pro_expires_at > utcnow()) else utcnow()
            buyer.pro_expires_at = base_dt + timedelta(days=order.pro_days_granted)

    await db.commit()
    return {
        "order_no": order.order_no,
        "status": "paid",
        "stardust_granted": float(order.stardust_granted),
        "pro_tier_granted": order.pro_tier_granted,
        "balance_after": balance_after,
    }


@router.get("/billing/orders")
async def list_my_orders(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(PaymentOrder).where(PaymentOrder.user_id == user.id).order_by(desc(PaymentOrder.created_at)).limit(30)
        )
    ).all()
    return {
        "items": [
            {
                "order_no": o.order_no,
                "channel": o.channel,
                "amount_cny": float(o.amount_cny),
                "stardust_granted": float(o.stardust_granted),
                "pro_tier_granted": o.pro_tier_granted,
                "status": o.status,
                "created_at": o.created_at.isoformat(),
            }
            for o in rows
        ]
    }


# ============================================================
# Favorites, Reports & Community Plaza (M5.3 + M6.1)
# ============================================================


@router.get("/me/favorites")
async def list_my_favorites(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Card)
            .join(Reaction, Reaction.target_id == Card.id)
            .where(
                Reaction.user_id == user.id,
                Reaction.target_type == "card",
                Reaction.reaction == "favorite",
                Card.visibility == "public",
            )
            .order_by(desc(Reaction.created_at))
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": str(c.id),
                "slug": c.slug,
                "title": c.title,
                "subtitle": c.subtitle,
                "cover_url": c.cover_url,
                "card_mode": c.card_mode,
                "card_genre": c.card_genre,
                "stats_plays": c.stats_plays,
                "stats_likes": c.stats_likes,
                "stats_rating_avg": float(c.stats_rating_avg),
            }
            for c in rows
        ]
    }


@router.post("/reports", status_code=201)
async def submit_content_report(
    body: ReportCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rep = ContentReport(
        reporter_id=user.id,
        target_type=body.target_type,
        target_id=body.target_id,
        reason_code=body.reason_code,
        detail=body.detail,
        status="open",
    )
    db.add(rep)
    await db.commit()
    return {"id": str(rep.id), "status": rep.status}


def _visible_post():
    visible = CommunityPost.status == "visible"
    if not get_settings().community_excerpts:
        visible = visible & ~select(StoryBook.id).where(StoryBook.id == CommunityPost.id).exists()
    return visible


@router.get("/community/posts")
async def list_community_posts(
    post_id: uuid.UUID | None = None,
    topic: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(CommunityPost, User.nickname, User.avatar_url, Card.title, Card.cover_url, Card.card_genre, Card.slug)
        .outerjoin(Card, (Card.id == CommunityPost.card_id) & (Card.visibility == "public"))
        .join(User, User.id == CommunityPost.author_id)
        .where(_visible_post())
    )
    if post_id:
        stmt = stmt.where(CommunityPost.id == post_id)
    if topic and topic != "全部":
        stmt = stmt.where(CommunityPost.topic == topic)
    rows = (await db.execute(stmt.order_by(desc(CommunityPost.created_at)).limit(limit))).all()
    return {
        "items": [
            {
                "id": str(p.id),
                "author_id": str(p.author_id),
                "author_nickname": nick,
                "author_avatar": avatar,
                "card_id": str(p.card_id) if p.card_id else None,
                "card": dict(id=str(p.card_id), title=title, cover_url=cover, card_genre=genre, slug=slug)
                        if title else None,
                "topic": p.topic,
                "title": p.title,
                "body": p.body,
                "excerpt_quote": p.excerpt_quote,
                "stats_likes": p.stats_likes,
                "stats_comments": p.stats_comments,
                "created_at": p.created_at.isoformat(),
            }
            for p, nick, avatar, title, cover, genre, slug in rows
        ]
    }


@router.post("/community/posts", status_code=201)
async def create_community_post(
    body: CommunityPostCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    safe_title = await check_text_safety(db, body.title, field_name="帖子标题")
    safe_body = await check_text_safety(db, body.body, field_name="帖子正文")
    post = CommunityPost(
        author_id=user.id,
        card_id=body.card_id,
        topic=body.topic,
        title=safe_title,
        body=safe_body,
        excerpt_quote=body.excerpt_quote,
    )
    db.add(post)
    await db.commit()
    return {"id": str(post.id), "title": post.title, "topic": post.topic}


@router.get("/community/posts/{post_id}/comments")
async def list_community_post_comments(
    post_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not await db.scalar(select(CommunityPost.id).where(CommunityPost.id == post_id, _visible_post())):
        raise not_found("帖子不存在")
    rows = (
        await db.execute(
            select(CommunityPostComment, User.nickname)
            .join(User, User.id == CommunityPostComment.user_id)
            .where(CommunityPostComment.post_id == post_id, CommunityPostComment.status == "visible")
            .order_by(CommunityPostComment.created_at)
        )
    ).all()
    return {
        "items": [
            {
                "id": str(c.id),
                "user_id": str(c.user_id),
                "author_nickname": nick,
                "content": c.content,
                "created_at": c.created_at.isoformat(),
            }
            for c, nick in rows
        ]
    }


@router.post("/community/posts/{post_id}/comments", status_code=201)
async def create_community_post_comment(
    post_id: uuid.UUID,
    body: CommunityCommentCreateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    post = await db.scalar(select(CommunityPost).where(CommunityPost.id == post_id, _visible_post()))
    if post is None:
        raise not_found("帖子不存在")
    safe_content = await check_text_safety(db, body.content, field_name="评论内容")
    c = CommunityPostComment(post_id=post.id, user_id=user.id, content=safe_content)
    db.add(c)
    post.stats_comments += 1
    await db.commit()
    return {"id": str(c.id), "content": c.content, "author_nickname": user.nickname}


@router.post("/community/posts/{post_id}/like")
async def toggle_post_like(
    post_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    post = await db.scalar(select(CommunityPost).where(CommunityPost.id == post_id, _visible_post()))
    if post is None:
        raise not_found("帖子不存在")
    existing = await db.scalar(
        select(Reaction).where(
            Reaction.user_id == user.id,
            Reaction.target_type == "post",
            Reaction.target_id == post.id,
            Reaction.reaction == "like",
        )
    )
    if existing is not None:
        await db.delete(existing)
        post.stats_likes = max(0, post.stats_likes - 1)
        active = False
    else:
        db.add(Reaction(user_id=user.id, target_type="post", target_id=post.id, reaction="like"))
        post.stats_likes += 1
        active = True
    await db.commit()
    return {"active": active, "stats_likes": post.stats_likes}


@router.post("/users/{target_user_id}/follow")
async def toggle_user_follow(
    target_user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    if target_user_id == user.id:
        raise AppError("SELF_FOLLOW", "不能关注自己", 400)
    existing = await db.scalar(
        select(UserFollow).where(UserFollow.follower_id == user.id, UserFollow.followee_id == target_user_id)
    )
    if existing is not None:
        await db.delete(existing)
        following = False
    else:
        db.add(UserFollow(follower_id=user.id, followee_id=target_user_id))
        following = True
    await db.commit()
    return {"following": following}
