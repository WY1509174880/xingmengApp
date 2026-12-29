from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import utcnow
from app.db.models import LlmModel, SystemConfig, TurnUsageRecord, User, Wallet, WalletHold, WalletLedger
from app.shared.errors import AppError, conflict, insufficient_stardust, not_found


def _d(val: float | int | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.0001"))


async def ensure_wallet(
    db: AsyncSession,
    user_id: uuid.UUID,
    welcome_bonus: Decimal | None = None,
) -> Wallet:
    wallet = await db.get(Wallet, user_id)
    if wallet is not None:
        return wallet
    bonus = welcome_bonus if welcome_bonus is not None else _d(get_settings().welcome_bonus_stardust)
    wallet = Wallet(
        user_id=user_id,
        available_stardust=bonus,
        frozen_stardust=_d(0),
        version=1,
    )
    db.add(wallet)
    await db.flush()
    if bonus > 0:
        db.add(
            WalletLedger(
                user_id=user_id,
                idempotency_key=f"welcome:{user_id}",
                entry_type="pro_grant",
                delta_stardust=bonus,
                balance_after=bonus,
                ref_type="user",
                ref_id=str(user_id),
                meta_json={"reason": "新用户注册赠送星尘"},
            )
        )
        await db.flush()
    return wallet


async def credit_or_debit(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    idempotency_key: str,
    entry_type: str,
    delta: Decimal,
    ref_type: str | None = None,
    ref_id: str | None = None,
    meta: dict[str, Any] | None = None,
    allow_negative: bool = False,
) -> WalletLedger:
    """Append-only idempotent ledger update with optimistic locking on wallet."""
    existing = await db.scalar(
        select(WalletLedger).where(WalletLedger.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    delta_q = _d(delta)
    for _ in range(5):
        wallet = await ensure_wallet(db, user_id, welcome_bonus=_d(0))
        new_balance = _d(wallet.available_stardust + delta_q)
        if not allow_negative and new_balance < 0:
            raise insufficient_stardust(float(wallet.available_stardust), float(-delta_q))

        stmt = (
            update(Wallet)
            .where(Wallet.user_id == user_id, Wallet.version == wallet.version)
            .values(available_stardust=new_balance, version=wallet.version + 1)
        )
        res = await db.execute(stmt)
        if res.rowcount == 1:  # type: ignore[attr-defined]
            entry = WalletLedger(
                user_id=user_id,
                idempotency_key=idempotency_key,
                entry_type=entry_type,
                delta_stardust=delta_q,
                balance_after=new_balance,
                ref_type=ref_type,
                ref_id=ref_id,
                meta_json=meta or {},
            )
            db.add(entry)
            await db.flush()
            return entry
        await db.refresh(wallet)

    raise conflict("WALLET_CONFLICT", "钱包并发更新冲突，请重试")


async def hold_stardust(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    idempotency_key: str,
    amount: Decimal,
    reason: str,
) -> WalletHold:
    existing = await db.scalar(select(WalletHold).where(WalletHold.idempotency_key == idempotency_key))
    if existing is not None:
        return existing

    amt = _d(amount)
    if amt <= 0:
        raise AppError("VALIDATION_ERROR", "冻结金额必须大于 0", 400)

    for _ in range(5):
        wallet = await ensure_wallet(db, user_id, welcome_bonus=_d(0))
        if wallet.available_stardust < amt:
            raise insufficient_stardust(float(wallet.available_stardust), float(amt))
        stmt = (
            update(Wallet)
            .where(Wallet.user_id == user_id, Wallet.version == wallet.version)
            .values(
                available_stardust=_d(wallet.available_stardust - amt),
                frozen_stardust=_d(wallet.frozen_stardust + amt),
                version=wallet.version + 1,
            )
        )
        res = await db.execute(stmt)
        if res.rowcount == 1:  # type: ignore[attr-defined]
            hold = WalletHold(
                user_id=user_id,
                idempotency_key=idempotency_key,
                amount=amt,
                reason=reason,
                status="held",
                expires_at=utcnow() + timedelta(minutes=30),
            )
            db.add(hold)
            await db.flush()
            return hold
        await db.refresh(wallet)

    raise conflict("WALLET_CONFLICT", "星尘预冻结冲突，请重试")


async def capture_hold(
    db: AsyncSession,
    *,
    hold_id: uuid.UUID,
    entry_type: str,
    ref_type: str | None = None,
    ref_id: str | None = None,
    meta: dict[str, Any] | None = None,
) -> WalletLedger:
    hold = await db.get(WalletHold, hold_id)
    if hold is None:
        raise not_found("预冻结记录不存在")
    idem = f"capture:{hold.id}"
    existing = await db.scalar(select(WalletLedger).where(WalletLedger.idempotency_key == idem))
    if existing is not None:
        return existing
    if hold.status != "held":
        raise conflict("HOLD_INVALID_STATE", f"冻结单当前状态不可结算: {hold.status}")

    for _ in range(5):
        wallet = await ensure_wallet(db, hold.user_id, welcome_bonus=_d(0))
        new_frozen = max(_d(0), _d(wallet.frozen_stardust - hold.amount))
        stmt = (
            update(Wallet)
            .where(Wallet.user_id == hold.user_id, Wallet.version == wallet.version)
            .values(frozen_stardust=new_frozen, version=wallet.version + 1)
        )
        res = await db.execute(stmt)
        if res.rowcount == 1:  # type: ignore[attr-defined]
            hold.status = "captured"
            entry = WalletLedger(
                user_id=hold.user_id,
                idempotency_key=idem,
                entry_type=entry_type,
                delta_stardust=-hold.amount,
                balance_after=wallet.available_stardust,
                ref_type=ref_type,
                ref_id=ref_id,
                meta_json={"hold_id": str(hold.id), **(meta or {})},
            )
            db.add(entry)
            await db.flush()
            return entry
        await db.refresh(wallet)

    raise conflict("WALLET_CONFLICT", "冻结单结算并发冲突")


async def release_hold(db: AsyncSession, *, hold_id: uuid.UUID, reason: str = "task_failed") -> WalletHold:
    hold = await db.get(WalletHold, hold_id)
    if hold is None:
        raise not_found("预冻结记录不存在")
    if hold.status == "released":
        return hold
    if hold.status != "held":
        raise conflict("HOLD_INVALID_STATE", f"冻结单当前状态不可释放: {hold.status}")

    for _ in range(5):
        wallet = await ensure_wallet(db, hold.user_id, welcome_bonus=_d(0))
        new_available = _d(wallet.available_stardust + hold.amount)
        new_frozen = max(_d(0), _d(wallet.frozen_stardust - hold.amount))
        stmt = (
            update(Wallet)
            .where(Wallet.user_id == hold.user_id, Wallet.version == wallet.version)
            .values(
                available_stardust=new_available,
                frozen_stardust=new_frozen,
                version=wallet.version + 1,
            )
        )
        res = await db.execute(stmt)
        if res.rowcount == 1:  # type: ignore[attr-defined]
            hold.status = "released"
            db.add(
                WalletLedger(
                    user_id=hold.user_id,
                    idempotency_key=f"release:{hold.id}",
                    entry_type="hold_release",
                    delta_stardust=hold.amount,
                    balance_after=new_available,
                    ref_type="wallet_hold",
                    ref_id=str(hold.id),
                    meta_json={"reason": reason},
                )
            )
            await db.flush()
            return hold
        await db.refresh(wallet)

    raise conflict("WALLET_CONFLICT", "冻结单释放并发冲突")


async def quote_usage(db: AsyncSession, *, user_id: uuid.UUID, model_key: str, input_tokens: int,
                      cached_input_tokens: int, output_tokens: int, reasoning_tokens: int = 0,
                      preflight_input_tokens: int = 0, preflight_output_tokens: int = 0,
                      is_byok: bool = False) -> Decimal:
    if is_byok:
        cost_q = _d(0)
    else:
        model = await db.scalar(select(LlmModel).where(LlmModel.model_key == model_key))
        p_in = model.price_input_per_1k if model else Decimal("0.1000")
        p_cached = model.price_cached_input_per_1k if model else Decimal("0.0250")
        p_out = model.price_output_per_1k if model else Decimal("0.3000")

        uncached_in = max(0, input_tokens - cached_input_tokens)
        cost = (
            (Decimal(uncached_in) / Decimal(1000)) * p_in
            + (Decimal(cached_input_tokens) / Decimal(1000)) * p_cached
            # output_tokens includes reasoning. Keep the breakdown for the ledger only.
            + (Decimal(output_tokens) / Decimal(1000)) * p_out
            + (Decimal(preflight_input_tokens) / Decimal(1000)) * Decimal("0.0200")
            + (Decimal(preflight_output_tokens) / Decimal(1000)) * Decimal("0.0600")
        )
        u = await db.get(User, user_id)
        if u is not None and u.pro_tier in {"pro", "pro_max"} and (
            u.pro_expires_at is None or u.pro_expires_at.replace(tzinfo=utcnow().tzinfo) > utcnow()
        ):
            eco = await db.get(SystemConfig, "economy_settings")
            disc = Decimal(str(((eco.value_json if eco else None) or {}).get("pro_discount_rate", 0.8)))
            cost = cost * disc
        cost_q = _d(max(Decimal("0.0001"), cost)) if (input_tokens + output_tokens) > 0 else _d(0)

    return cost_q


async def settle_turn_usage(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    turn_revision: int,
    model_key: str,
    provider_type: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    reasoning_tokens: int = 0,
    preflight_input_tokens: int = 0,
    preflight_output_tokens: int = 0,
    latency_ms: int = 0,
    is_byok: bool = False,
) -> tuple[TurnUsageRecord, Decimal, Decimal]:
    """Calculate exact cached/uncached stardust cost, deduct idempotently, and record usage."""
    cost_q = await quote_usage(db, user_id=user_id, model_key=model_key, input_tokens=input_tokens,
                               cached_input_tokens=cached_input_tokens, output_tokens=output_tokens,
                               reasoning_tokens=reasoning_tokens, preflight_input_tokens=preflight_input_tokens,
                               preflight_output_tokens=preflight_output_tokens, is_byok=is_byok)

    usage_rec = TurnUsageRecord(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        model_key=model_key,
        provider_type=provider_type,
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        preflight_input_tokens=preflight_input_tokens,
        preflight_output_tokens=preflight_output_tokens,
        stardust_cost=cost_q,
        latency_ms=latency_ms,
    )
    db.add(usage_rec)
    await db.flush()

    idem = f"chat_turn:{turn_id}:rev:{turn_revision}"
    ledger = await credit_or_debit(
        db,
        user_id=user_id,
        idempotency_key=idem,
        entry_type="chat_deduct",
        delta=-cost_q,
        ref_type="story_turn",
        ref_id=str(turn_id),
        meta={
            "model_key": model_key,
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "output_tokens": output_tokens,
        },
        allow_negative=True,  # Do not drop an already-streamed turn; wallet checks occur before chat starts
    )
    return usage_rec, cost_q, ledger.balance_after
