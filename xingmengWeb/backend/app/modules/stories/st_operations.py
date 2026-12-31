"""ST operations on authenticated, active branches. No card code executes here."""
import uuid
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.db.base import utcnow
from app.db.models import StoryTurn, StoryBranch, StorySession, WalletLedger
from app.modules.ai.core_v2.protocol import is_lite
from app.modules.ai.core_v2.lite import parse_lite
from app.modules.ai.providers import provider_registry, LlmUsage
from app.modules.billing.service import credit_or_debit, quote_usage, ensure_wallet
from app.modules.memory.engine import get_branch_turn_chain, invalidate_turn_memory
from app.modules.memory.parser import estimate_tokens, parse_turn_output
from app.modules.stories.st_state import _check
from app.shared.errors import AppError, insufficient_stardust
from app.shared.moderation import check_rate_limit, acquire_user_chat_lock


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn: uuid.UUID
    revision: int = Field(ge=1)
    message: str | None = Field(default=None, max_length=250000)
    data: dict | None = None
    extra: dict | None = None
    is_hidden: bool | None = None
    swipes: list[str] | None = Field(default=None, min_length=1, max_length=128)
    swipe_id: int | None = Field(default=None, ge=0)
    swipes_data: list[dict | None] | None = None
    swipes_info: list[dict | None] | None = None


class Batch(BaseModel):
    branch_id: uuid.UUID
    changes: list[Edit] = Field(min_length=1, max_length=200)


class Prompt(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=128000)


class Quiet(BaseModel):
    branch_id: uuid.UUID
    request_id: uuid.UUID
    messages: list[Prompt] = Field(min_length=1, max_length=240)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    temperature: float = Field(default=0.7, ge=0, le=2)


def conflict():
    return AppError("STALE_TURN", "存档或楼层已更新，请刷新后重试", 409)


def prepare(turn, change):
    if turn.revision != change.revision:
        raise conflict()
    original = (turn.inspector_json or {}).get("st", {})
    values = change.model_dump(exclude_none=True, exclude={"turn", "revision"})
    text = values.pop("message", None)
    patch = {**original, **values}
    if "swipes" in patch or "swipe_id" in patch:
        pages = list(patch.get("swipes", [turn.raw_content]))
        index = patch.get("swipe_id", 0)
        if index >= len(pages):
            raise AppError("BAD_SWIPE", "候选页不存在")
        if text is None:
            text = pages[index]
        pages[index] = text
        patch.update(swipes=pages, swipe_id=index)
        for field, target in (("swipes_data", "data"), ("swipes_info", "extra")):
            if field in patch:
                items = list(patch[field])
                if len(items) != len(pages):
                    raise AppError("BAD_SWIPE", "候选页数量与附加数据不一致")
                if target in values:
                    items[index] = values[target]
                patch[field] = items
                patch[target] = items[index] or {}
    if text is not None and text != turn.raw_content and "data" not in values and "swipes_data" not in patch:
        patch.pop("data", None)
    try:
        _check(patch)
        if "stat_data" in patch.get("data", {}) and not isinstance(patch["data"]["stat_data"], dict):
            raise ValueError
    except (ValueError, RecursionError) as exc:
        raise AppError("BAD_EXTENSION_DATA", "楼层附加数据格式不正确") from exc
    return text if text is not None else turn.raw_content, patch


async def shared_ids(db, session_id, branches, bid):
    links = dict((await db.execute(select(StoryTurn.id, StoryTurn.parent_turn_id)
                                  .where(StoryTurn.session_id == session_id))).all())
    protected = set()
    for other in branches:
        if other.id == bid:
            continue
        for cursor in (other.head_turn_id, other.fork_from_turn_id):
            while cursor is not None and cursor not in protected:
                protected.add(cursor)
                cursor = links.get(cursor)
    return protected


async def writable_path(db, sess, branches, branch, chain, first):
    """Detach the shared suffix, including indirect ancestors of other branch heads."""
    protected = await shared_ids(db, sess.id, branches, branch.id)
    parent = chain[first].parent_turn_id
    copies = []
    for old in chain[first:]:
        turn = old
        if old.id in protected or old.branch_id != branch.id:
            fields = {c.key:deepcopy(getattr(old,c.key)) for c in StoryTurn.__table__.columns
                      if c.key not in {"id","branch_id","parent_turn_id","updated_at"}}
            turn = StoryTurn(**fields, id=uuid.uuid4(), branch_id=branch.id, parent_turn_id=parent)
            db.add(turn)
            await db.flush([turn])
        elif turn.parent_turn_id != parent:
            turn.parent_turn_id = parent
        parent = turn.id
        copies.append(turn)
    branch.head_turn_id = parent
    return copies


async def writable_turn(db, sess, turn_id):
    branches = (await db.scalars(select(StoryBranch).where(
        StoryBranch.session_id == sess.id).order_by(StoryBranch.id).with_for_update())).all()
    branch = next((b for b in branches if b.id == sess.active_branch_id), None)
    if branch is None:
        raise conflict()
    chain = await get_branch_turn_chain(db, sess.id, branch.id)
    first = next((i for i,t in enumerate(chain) if t.id == turn_id), None)
    if first is None:
        raise conflict()
    result = await writable_path(db, sess, branches, branch, chain, first)
    await db.flush()
    return result[0]


def edited_lite_metadata(turn):
    # Retain ST generation inputs but never present the previous model trace
    # as evidence for rewritten player or plugin text.
    old = turn.inspector_json or {}
    keep = ("hidden", "isolated", "world_overlay", "card_context")
    return {**{k: old[k] for k in keep if k in old},
            "extraction": {"status": "disabled", "revision": turn.revision + 1}}


async def edit_batch(db, sess, body):
    if len(body.model_dump_json().encode()) > 2_000_000:
        raise AppError("BATCH_SIZE", "单次修改不能超过 2 MB", 413)
    branches = (await db.scalars(select(StoryBranch).where(
        StoryBranch.session_id == sess.id).order_by(StoryBranch.id).with_for_update())).all()
    branch = next((b for b in branches if b.id == body.branch_id), None)
    if not branch or sess.active_branch_id != branch.id:
        raise conflict()
    chain = await get_branch_turn_chain(db, sess.id, branch.id)
    positions = {t.id:i for i,t in enumerate(chain)}
    changes = {}
    for change in body.changes:
        if change.turn not in positions or change.turn in changes:
            raise conflict()
        changes[change.turn] = prepare(chain[positions[change.turn]], change)

    first = min(positions[key] for key in changes)
    copies = await writable_path(db, sess, branches, branch, chain, first)
    edited = []
    for old, turn in zip(chain[first:], copies):
        if old.id not in changes:
            continue
        text, patch = changes[old.id]
        if text != old.raw_content:
            parsed = parse_lite(text) if is_lite(sess) else parse_turn_output(text)
            if is_lite(sess):
                turn.inspector_json = edited_lite_metadata(turn)
                turn.consistency_warnings_json = []
            turn.reasoning_content = None
            turn.raw_content = text
            turn.narrative_text = parsed.narrative_text if turn.role != "user" else text
            turn.state_block_raw = parsed.state_block_raw
            turn.token_count = estimate_tokens(turn.narrative_text)
            await invalidate_turn_memory(db, old.id, branch_id=branch.id, session_id=sess.id,
                                         invalidate_summaries_from_turn_index=old.turn_index)
        turn.inspector_json = {**(turn.inspector_json or {}), "st": patch}
        turn.revision += 1
        edited.append(turn.turn_index-1)
    sess.last_active_at = utcnow()
    await db.commit()
    return {"updated": edited}


async def quiet(db, sess, user, body, resolve):
    if sess.active_branch_id != body.branch_id:
        raise conflict()
    if sum(len(m.content) for m in body.messages) > 200000:
        raise AppError("PROMPT_SIZE", "插件请求过长", 413)
    key = f"st_quiet:{user.id}:{body.request_id}"
    await check_rate_limit(f"chat:{user.id}", max_hits=30, window_sec=60)
    async with acquire_user_chat_lock(str(user.id)):
        if await db.scalar(select(WalletLedger.id).where(WalletLedger.idempotency_key == key)):
            raise AppError("ALREADY_SETTLED", "本次推理已结算，请勿重复提交", 409)
        cfg, window, byok = await resolve(db, sess.model_key, user=user)
        prompt = [m.model_dump() for m in body.messages]
        estimate = sum(estimate_tokens(m.content) + 4 for m in body.messages)
        if estimate + body.max_tokens > window:
            raise AppError("PROMPT_SIZE", "请求超过当前模型上下文", 413)
        if not byok:
            wallet = await ensure_wallet(db,user.id)
            if wallet.available_stardust <= 0:
                raise insufficient_stardust(float(wallet.available_stardust), 0.1)
        chunks = []
        usage = LlmUsage()
        async for event in provider_registry.get(cfg.provider_type).stream_chat(
            cfg, prompt, max_tokens=body.max_tokens, temperature=body.temperature
        ):
            if event.kind == "error":
                raise AppError("QUIET_FAILED", "模型调用失败，未扣费", 502)
            if event.kind == "text_delta":
                chunks.append(event.text)
            if event.kind == "usage" and event.usage:
                usage = event.usage
        output = "".join(chunks)
        if not output.strip():
            raise AppError("EMPTY_RESPONSE", "模型未返回内容，未扣费", 502)
        metrics = dict(input_tokens=usage.input_tokens or estimate, cached_input_tokens=usage.cached_input_tokens,
                       output_tokens=usage.output_tokens or estimate_tokens(output), reasoning_tokens=usage.reasoning_tokens)
        cost = await quote_usage(db, user_id=user.id, model_key=sess.model_key, is_byok=byok, **metrics)
        try:
            await credit_or_debit(db, user_id=user.id, idempotency_key=key, entry_type="st_quiet",
                delta=-cost, ref_type="story_session", ref_id=str(sess.id),
                meta={"model_key": sess.model_key, **metrics}, allow_negative=False)
            result = await db.execute(update(StorySession).where(
                StorySession.id == sess.id, StorySession.active_branch_id == body.branch_id
            ).values(total_stardust_spent=StorySession.total_stardust_spent + cost))
            if not result.rowcount:
                raise conflict()
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise conflict() from exc
        return {"text":output, "usage":metrics, "cost":float(cost)}
