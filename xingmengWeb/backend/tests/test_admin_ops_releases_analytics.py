from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, UserSession
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_admin_search_filters_releases_maintenance_and_analytics(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    _, admin_reg = await register_user(client, "ops_admin")
    adm_user = await db_session.get(User, uuid.UUID(str(admin_reg["user_id"])))
    assert adm_user is not None
    adm_user.role = "super_admin"
    await db_session.commit()
    adm_login = await client.post("/api/v1/auth/login", json={"username": "ops_admin", "password": "Pass123456!"})
    assert adm_login.status_code == 200, adm_login.text
    admin_hdr = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}

    user_a_hdr, user_a_data = await register_user(client, "vip_tester")
    _, user_b_data = await register_user(client, "normal_player")
    user_a_id = str(user_a_data["user_id"])
    user_b_id = str(user_b_data["user_id"])

    # Grant Pro to vip_tester & suspend normal_player for filter testing
    r_pro = await client.patch(
        f"/api/admin/v1/users/{user_a_id}",
        headers=admin_hdr,
        json={"pro_tier": "pro", "reason": "测试 Pro 筛选"},
    )
    assert r_pro.status_code == 200, r_pro.text

    r_ban = await client.patch(
        f"/api/admin/v1/users/{user_b_id}",
        headers=admin_hdr,
        json={"status": "suspended", "reason": "测试封禁筛选"},
    )
    assert r_ban.status_code == 200, r_ban.text

    # 1. Users search & filter
    r_u_q = await client.get("/api/admin/v1/users?q=vip_tester", headers=admin_hdr)
    assert r_u_q.status_code == 200
    assert [u["username"] for u in r_u_q.json()["items"]] == ["vip_tester"]

    r_u_sus = await client.get("/api/admin/v1/users?status=suspended", headers=admin_hdr)
    assert r_u_sus.status_code == 200
    assert [u["username"] for u in r_u_sus.json()["items"]] == ["normal_player"]

    r_u_pro = await client.get("/api/admin/v1/users?pro_tier=pro", headers=admin_hdr)
    assert r_u_pro.status_code == 200
    assert [u["username"] for u in r_u_pro.json()["items"]] == ["vip_tester"]

    # 2. Create two cards (one public native_theater, one unlisted classic_rp) & test Cards search/filter
    r_c1 = await client.post(
        "/api/v1/cards",
        headers=user_a_hdr,
        json={
            "title": "星轨列车长·苏念",
            "tagline": "末班星轨上的神秘引路人",
            "card_mode": "native_theater",
            "visibility": "public",
            "system_prompt": "你是苏念。",
            "first_message": "欢迎登车。",
        },
    )
    assert r_c1.status_code == 201, r_c1.text
    c1_id = r_c1.json()["id"]

    r_c2 = await client.post(
        "/api/v1/cards",
        headers=user_a_hdr,
        json={
            "title": "深海回声实验室",
            "tagline": "封闭海底站测试卡",
            "card_mode": "classic_rp",
            "visibility": "unlisted",
            "system_prompt": "海底站系统。",
            "first_message": "舱门已锁。",
        },
    )
    assert r_c2.status_code == 201, r_c2.text

    r_cards_q = await client.get("/api/admin/v1/cards?q=苏念", headers=admin_hdr)
    assert r_cards_q.status_code == 200
    assert len(r_cards_q.json()["items"]) == 1
    assert r_cards_q.json()["items"][0]["id"] == c1_id

    r_cards_mode = await client.get(
        "/api/admin/v1/cards?visibility=unlisted&card_mode=classic_rp", headers=admin_hdr
    )
    assert r_cards_mode.status_code == 200
    assert [c["title"] for c in r_cards_mode.json()["items"]] == ["深海回声实验室"]

    # 3. Maintenance switch
    r_m_put = await client.put(
        "/api/admin/v1/system/maintenance",
        headers=admin_hdr,
        json={
            "enabled": True,
            "title": "夜间算力维护",
            "message": "预计 03:00 恢复服务",
            "eta": "03:00",
            "allow_admin_bypass": True,
            "reason": "演练维护开关",
        },
    )
    assert r_m_put.status_code == 200, r_m_put.text
    assert r_m_put.json()["enabled"] is True

    # 4. APP Releases: full 1.0.0 (code 100, min 90) + gray 1.1.0-beta (code 110, 0% + whitelist vip_tester)
    r_rel_full = await client.post(
        "/api/admin/v1/app/releases",
        headers=admin_hdr,
        json={
            "platform": "android",
            "version_name": "1.0.0",
            "version_code": 100,
            "min_supported_version_code": 90,
            "rollout_mode": "full",
            "gray_percent": 100,
            "download_url": "https://cdn.example.com/xingmeng-1.0.0.apk",
            "release_notes": "正式版首发",
            "is_force_update": False,
        },
    )
    assert r_rel_full.status_code == 201, r_rel_full.text

    r_rel_gray = await client.post(
        "/api/admin/v1/app/releases",
        headers=admin_hdr,
        json={
            "platform": "android",
            "version_name": "1.1.0-beta",
            "version_code": 110,
            "min_supported_version_code": 90,
            "rollout_mode": "gray",
            "gray_percent": 0,
            "gray_whitelist": ["vip_tester"],
            "download_url": "https://cdn.example.com/xingmeng-1.1.0-beta.apk",
            "release_notes": "灰度测试星轨分叉图",
            "is_force_update": False,
        },
    )
    assert r_rel_gray.status_code == 201, r_rel_gray.text
    gray_id = r_rel_gray.json()["id"]

    # Non-whitelisted user on 100 should NOT get 1.1.0-beta (gray_percent=0)
    r_chk_normal = await client.get(
        "/api/v1/app/check-update?platform=android&version_code=100&username=normal_player"
    )
    assert r_chk_normal.status_code == 200
    chk_normal = r_chk_normal.json()
    assert chk_normal["maintenance"]["enabled"] is True
    assert chk_normal["has_update"] is False

    # Whitelisted user on 100 MUST receive 1.1.0-beta gray release
    r_chk_vip = await client.get(
        "/api/v1/app/check-update?platform=android&version_code=100&username=vip_tester"
    )
    assert r_chk_vip.status_code == 200
    chk_vip = r_chk_vip.json()
    assert chk_vip["has_update"] is True
    assert chk_vip["rollout_mode"] == "gray"
    assert chk_vip["latest_version_name"] == "1.1.0-beta"
    assert chk_vip["force_update"] is False

    # Old client (version_code=80 < min_supported_version_code=90) MUST trigger force_update
    r_chk_old = await client.get(
        "/api/v1/app/check-update?platform=android&version_code=80&username=normal_player"
    )
    assert r_chk_old.status_code == 200
    chk_old = r_chk_old.json()
    assert chk_old["has_update"] is True
    assert chk_old["force_update"] is True
    assert chk_old["latest_version_name"] == "1.0.0"

    # Rollback gray release -> vip_tester on 100 no longer gets 1.1.0-beta
    r_rb = await client.patch(
        f"/api/admin/v1/app/releases/{gray_id}",
        headers=admin_hdr,
        json={"status": "rolled_back", "reason": "灰度发现崩溃，立即回滚"},
    )
    assert r_rb.status_code == 200, r_rb.text
    r_chk_after_rb = await client.get(
        "/api/v1/app/check-update?platform=android&version_code=100&username=vip_tester"
    )
    assert r_chk_after_rb.status_code == 200
    assert r_chk_after_rb.json()["has_update"] is False

    # 5. Analytics & Data Ops cleanup
    db_session.add(
        UserSession(
            user_id=uuid.UUID(user_a_id),
            refresh_token_hash="expired_test_hash_1234567890",
            expires_at=datetime.now(UTC) - timedelta(days=2),
        )
    )
    await db_session.commit()

    r_ana = await client.get("/api/admin/v1/analytics/summary", headers=admin_hdr)
    assert r_ana.status_code == 200, r_ana.text
    ana = r_ana.json()
    assert ana["kpis"]["total_users"] == 3
    assert ana["kpis"]["pro_users"] == 1
    assert ana["data_ops"]["table_rows"]["user_sessions_expired_or_revoked"] >= 1
    assert len(ana["top_cards"]) == 2

    r_clean = await client.post("/api/admin/v1/ops/cleanup-expired-sessions", headers=admin_hdr)
    assert r_clean.status_code == 200, r_clean.text
    assert r_clean.json()["purged_sessions"] >= 1

    # Verify audit logs captured maintenance, release, rollback, cleanup
    r_logs = await client.get("/api/admin/v1/audit-logs?limit=20", headers=admin_hdr)
    assert r_logs.status_code == 200
    actions = {item["action"] for item in r_logs.json()["items"]}
    assert "system.maintenance" in actions
    assert "app_release.create" in actions
    assert "app_release.update" in actions
    assert "ops.cleanup_sessions" in actions
