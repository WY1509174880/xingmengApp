from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, Wallet
from app.shared.moderation import reset_rate_limits
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_p0_p1_security_and_billing_hardening(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    reset_rate_limits()

    _, adm_reg = await register_user(client, "sec_admin")
    adm = await db_session.get(User, uuid.UUID(str(adm_reg["user_id"])))
    assert adm is not None
    adm.role = "super_admin"
    await db_session.commit()
    adm_login = await client.post("/api/v1/auth/login", json={"username": "sec_admin", "password": "Pass123456!"})
    adm_hdr = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}

    victim_hdr, _ = await register_user(client, "sec_victim")
    atk_hdr, atk_reg = await register_user(client, "sec_attacker")
    atk_id = uuid.UUID(str(atk_reg["user_id"]))

    # Victim creates a PRIVATE draft card with worldbook & mod
    v_card = (
        await client.post(
            "/api/v1/cards",
            headers=victim_hdr,
            json={
                "title": "私密草稿卡",
                "visibility": "draft",
                "system_prompt": "secret",
                "first_message": "hi",
            },
        )
    ).json()
    v_card_id = v_card["id"]

    # 1. P1 IDOR: attacker cannot read victim's private card worldbook or mods
    r_wb = await client.get(f"/api/v1/cards/{v_card_id}/worldbook", headers=atk_hdr)
    assert r_wb.status_code == 403
    r_mods = await client.get(f"/api/v1/cards/{v_card_id}/mods", headers=atk_hdr)
    assert r_mods.status_code == 403

    # 2. P0 AI Studio exploit: attacker cannot bind victim's card
    atk_proj = (
        await client.post("/api/v1/ai-studio/projects", headers=atk_hdr, json={"pack_tier": "pro_12"})
    ).json()
    r_bind = await client.patch(
        f"/api/v1/ai-studio/projects/{atk_proj['id']}",
        headers=atk_hdr,
        json={"target_card_id": v_card_id},
    )
    assert r_bind.status_code == 403

    # Attacker binds own card without paying generate-pack -> claim-rebate MUST be blocked
    atk_card = (
        await client.post(
            "/api/v1/cards",
            headers=atk_hdr,
            json={"title": "攻击者卡", "visibility": "public", "system_prompt": "a", "first_message": "b"},
        )
    ).json()
    await client.patch(
        f"/api/v1/ai-studio/projects/{atk_proj['id']}",
        headers=atk_hdr,
        json={"target_card_id": atk_card["id"]},
    )
    r_unpaid_rebate = await client.post(
        f"/api/v1/ai-studio/projects/{atk_proj['id']}/claim-rebate", headers=atk_hdr
    )
    assert r_unpaid_rebate.status_code == 400

    # 3. P0 Order confirm channel guard + Refund Pro clawback
    await client.post(
        "/api/admin/v1/billing/plans",
        headers=adm_hdr,
        json={
            "code": "sec_pro_plan",
            "name": "安全测试 Pro",
            "plan_kind": "pro_sub",
            "price_cny": "28.00",
            "stardust_amount": "1000.0000",
            "pro_tier": "pro",
            "pro_days": 30,
        },
    )
    # Non-sandbox order cannot be self-confirmed by regular user
    wechat_ord = (
        await client.post("/api/v1/billing/orders", headers=atk_hdr, json={"plan_code": "sec_pro_plan", "channel": "wechat"})
    ).json()
    r_self_wechat = await client.post(f"/api/v1/billing/orders/{wechat_ord['order_no']}/confirm", headers=atk_hdr)
    assert r_self_wechat.status_code == 403

    # Sandbox order settles Pro -> Admin refund MUST claw back Pro tier back to free
    sb_ord = (
        await client.post("/api/v1/billing/orders", headers=atk_hdr, json={"plan_code": "sec_pro_plan", "channel": "sandbox"})
    ).json()
    r_sb_pay = await client.post(f"/api/v1/billing/orders/{sb_ord['order_no']}/confirm", headers=atk_hdr)
    assert r_sb_pay.status_code == 200

    orders = (await client.get("/api/admin/v1/billing/orders", headers=adm_hdr)).json()["items"]
    paid_id = next(o["id"] for o in orders if o["order_no"] == sb_ord["order_no"])
    r_ref = await client.post(f"/api/admin/v1/billing/orders/{paid_id}/refund", headers=adm_hdr)
    assert r_ref.status_code == 200

    me_after_ref = (await client.get("/api/v1/me", headers=atk_hdr)).json()
    assert me_after_ref["pro_tier"] == "free"

    # 4. P1 Private StoryBook export IDOR check
    v_sess = (
        await client.post("/api/v1/sessions", headers=victim_hdr, json={"card_id": v_card_id})
    ).json()
    turns = (await client.get(f"/api/v1/sessions/{v_sess['id']}/turns", headers=victim_hdr)).json()["items"]
    v_book = (
        await client.post(
            "/api/v1/books",
            headers=victim_hdr,
            json={"session_id": v_sess["id"], "turn_ids": [turns[0]["id"]], "title": "私密日记", "visibility": "private"},
        )
    ).json()
    r_book_idor = await client.get(f"/api/v1/books/{v_book['id']}/export.html", headers=atk_hdr)
    assert r_book_idor.status_code == 403
    r_book_owner = await client.get(f"/api/v1/books/{v_book['id']}/export.html", headers=victim_hdr)
    assert r_book_owner.status_code == 200

    # 5. P0 Zero-balance rewrite_turn_stream MUST be rejected with 402
    a_sess = (
        await client.post("/api/v1/sessions", headers=atk_hdr, json={"card_id": atk_card["id"]})
    ).json()
    r_chat = await client.post(
        f"/api/v1/sessions/{a_sess['id']}/chat/stream",
        headers=atk_hdr,
        json={"content": "第一轮测试"},
    )
    assert r_chat.status_code == 200
    turns = (await client.get(f"/api/v1/sessions/{a_sess['id']}/turns", headers=atk_hdr)).json()["items"]
    asst_tid = next(t["id"] for t in turns if t["role"] == "assistant")

    await db_session.execute(
        update(Wallet).where(Wallet.user_id == atk_id).values(available_stardust=Decimal("0.0000"))
    )
    await db_session.commit()
    r_zero_rw = await client.post(
        f"/api/v1/sessions/{a_sess['id']}/turns/{asst_tid}/rewrite/stream",
        headers=atk_hdr,
        json={"instruction": "免费重写"},
    )
    assert r_zero_rw.status_code == 402

    # 6. P0 BYOK SSRF domain pattern guard
    r_dns_ssrf = await client.put(
        "/api/v1/me/byok",
        headers=atk_hdr,
        json={"provider_type": "openai_compat", "base_url": "http://127.0.0.1.nip.io/v1", "api_key": "k", "model_name": "m"},
    )
    assert r_dns_ssrf.status_code == 400
