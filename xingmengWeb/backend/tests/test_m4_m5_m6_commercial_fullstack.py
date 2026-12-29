from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.shared.moderation import reset_rate_limits
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_m4_m5_m6_commercial_fullstack_lifecycle(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    reset_rate_limits()

    # 1. Admin & regular user bootstrap
    _, adm_reg = await register_user(client, "m4_super_admin")
    adm = await db_session.get(User, uuid.UUID(str(adm_reg["user_id"])))
    assert adm is not None
    adm.role = "super_admin"
    await db_session.commit()
    adm_login = await client.post("/api/v1/auth/login", json={"username": "m4_super_admin", "password": "Pass123456!"})
    adm_hdr = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}

    u_hdr, u_reg = await register_user(client, "m4_player")
    u_id = str(u_reg["user_id"])

    # 2. M4.1 Unified Image Upload (valid PNG magic bytes vs invalid bytes)
    tiny_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    r_up = await client.post(
        "/api/v1/uploads/image?category=avatars",
        headers=u_hdr,
        files={"file": ("avatar.png", tiny_png, "image/png")},
    )
    assert r_up.status_code == 201, r_up.text
    assert str(r_up.json()["url"]).startswith("/uploads/avatars/")

    r_bad_up = await client.post(
        "/api/v1/uploads/image",
        headers=u_hdr,
        files={"file": ("bad.txt", b"not-an-image", "text/plain")},
    )
    assert r_bad_up.status_code == 400

    # 3. M5.2 Taxonomies, Banners & Economy Config CRUD + Public read
    r_tax = await client.post(
        "/api/admin/v1/taxonomies",
        headers=adm_hdr,
        json={"kind": "tag", "name": "赛博悬疑", "slug": "cyber-mystery", "is_featured": True},
    )
    assert r_tax.status_code == 201, r_tax.text
    r_pub_tax = await client.get("/api/v1/taxonomies?kind=tag")
    assert r_pub_tax.status_code == 200
    assert any(t["name"] == "赛博悬疑" for t in r_pub_tax.json()["items"])

    r_ban = await client.post(
        "/api/admin/v1/banners",
        headers=adm_hdr,
        json={"title": "夏日星轨企划", "subtitle": "限时双倍签到", "platform": "web", "target_value": "before-last-train"},
    )
    assert r_ban.status_code == 201
    r_pub_ban = await client.get("/api/v1/ops/banners?platform=web")
    assert r_pub_ban.status_code == 200
    assert len(r_pub_ban.json()["items"]) >= 1

    r_eco = await client.put(
        "/api/admin/v1/system/economy-config",
        headers=adm_hdr,
        json={"checkin_reward_stardust": 150, "freeze_cg_stardust_cost": 12, "pro_discount_rate": 0.75, "reason": "活动加码"},
    )
    assert r_eco.status_code == 200

    # 4. M5.1 Daily Check-in (idempotent 409 on repeat) + Billing Plan / Order / Confirm / Refund
    r_chk = await client.post("/api/v1/me/checkin", headers=u_hdr)
    assert r_chk.status_code == 201, r_chk.text
    assert r_chk.json()["reward_stardust"] == 150.0
    r_chk2 = await client.post("/api/v1/me/checkin", headers=u_hdr)
    assert r_chk2.status_code == 409

    r_plan = await client.post(
        "/api/admin/v1/billing/plans",
        headers=adm_hdr,
        json={
            "code": "pro_test_month",
            "name": "测试 Pro 月卡",
            "plan_kind": "pro_sub",
            "price_cny": "28.00",
            "stardust_amount": "3000.0000",
            "pro_tier": "pro",
            "pro_days": 30,
        },
    )
    assert r_plan.status_code == 201, r_plan.text
    catalog = (await client.get("/api/v1/billing/plans")).json()
    assert catalog["pro_discount_rate"] == 0.75
    monthly = next(item for item in catalog["items"] if item["code"] == "pro_test_month")
    assert monthly["plan_kind"] == "pro_sub" and monthly["stardust_amount"] == 3000
    assert monthly["price_cny"] == 28 and monthly["pro_days"] == 30

    r_ord = await client.post(
        "/api/v1/billing/orders", headers=u_hdr, json={"plan_code": "pro_test_month", "channel": "sandbox"}
    )
    assert r_ord.status_code == 201
    order_no = r_ord.json()["order_no"]

    r_pay = await client.post(f"/api/v1/billing/orders/{order_no}/confirm", headers=u_hdr)
    assert r_pay.status_code == 200
    assert r_pay.json()["pro_tier_granted"] == "pro"

    # Admin order list + refund clawback
    r_ords = await client.get("/api/admin/v1/billing/orders", headers=adm_hdr)
    assert r_ords.status_code == 200
    order_id = r_ords.json()["items"][0]["id"]
    r_ref = await client.post(f"/api/admin/v1/billing/orders/{order_id}/refund", headers=adm_hdr)
    assert r_ref.status_code == 200
    assert r_ref.json()["status"] == "refunded"

    # 5. M5.3 Sensitive Words & Content Reports + M6.1 Community Plaza
    r_sw = await client.post(
        "/api/admin/v1/sensitive-words",
        headers=adm_hdr,
        json={"word": "违禁测试词", "level": "block", "category": "compliance"},
    )
    assert r_sw.status_code == 201

    r_post_blk = await client.post(
        "/api/v1/community/posts",
        headers=u_hdr,
        json={"title": "包含违禁测试词的帖子", "body": "内容", "topic": "剧情分享"},
    )
    assert r_post_blk.status_code == 400

    r_post_ok = await client.post(
        "/api/v1/community/posts",
        headers=u_hdr,
        json={"title": "末班车前隐藏结局攻略", "body": "出示车票后触发真结局", "topic": "剧情分享"},
    )
    assert r_post_ok.status_code == 201
    post_id = r_post_ok.json()["id"]

    r_like = await client.post(f"/api/v1/community/posts/{post_id}/like", headers=u_hdr)
    assert r_like.status_code == 200 and r_like.json()["stats_likes"] == 1

    r_rep = await client.post(
        "/api/v1/reports",
        headers=u_hdr,
        json={"target_type": "post", "target_id": post_id, "reason_code": "spam", "detail": "测试举报"},
    )
    assert r_rep.status_code == 201
    rep_id = r_rep.json()["id"]
    r_handle = await client.patch(
        f"/api/admin/v1/reports/{rep_id}",
        headers=adm_hdr,
        json={"status": "resolved", "hide_target": True, "resolution_note": "确认隐藏"},
    )
    assert r_handle.status_code == 200

    # 6. M6.2 BYOK SSRF Guard + User Detail + Analytics Timeseries + Public Models
    r_ssrf = await client.put(
        "/api/v1/me/byok",
        headers=u_hdr,
        json={"provider_type": "openai_compat", "base_url": "http://127.0.0.1:8000/v1", "api_key": "sk-1", "model_name": "gpt-4o"},
    )
    assert r_ssrf.status_code == 400

    r_byok = await client.put(
        "/api/v1/me/byok",
        headers=u_hdr,
        json={"provider_type": "openai_compat", "base_url": "https://api.openai.com/v1", "api_key": "sk-test", "model_name": "gpt-4o-mini"},
    )
    assert r_byok.status_code == 200 and r_byok.json()["has_api_key"] is True

    r_udet = await client.get(f"/api/admin/v1/users/{u_id}/detail", headers=adm_hdr)
    assert r_udet.status_code == 200 and len(r_udet.json()["recent_ledger"]) >= 2

    r_ts = await client.get("/api/admin/v1/analytics/timeseries?days=7", headers=adm_hdr)
    assert r_ts.status_code == 200 and len(r_ts.json()["series"]) == 7

    r_models = await client.get("/api/v1/models")
    assert r_models.status_code == 200

    # 7. M4.3 Account security: change password & account deletion
    r_cp = await client.post(
        "/api/v1/auth/change-password",
        headers=u_hdr,
        json={"old_password": "Pass123456!", "new_password": "NewPass#2026"},
    )
    assert r_cp.status_code == 200
    r_del = await client.delete("/api/v1/me", headers=u_hdr)
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True
