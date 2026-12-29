from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.conftest import register_user

REAL_ST_CARD_DIR = Path(r"D:\AIproject\roleCard\Chinese\ChubCN")


@pytest.mark.asyncio
async def test_auth_lifecycle_and_wallet_welcome_bonus(client: httpx.AsyncClient) -> None:
    headers, reg = await register_user(client, "user_auth_1")
    assert reg["role"] == "user"

    # Check /me and welcome bonus wallet
    me = await client.get("/api/v1/me", headers=headers)
    assert me.status_code == 200
    me_data = me.json()
    assert me_data["wallet"]["available_stardust"] == 200.0
    assert me_data["theme_pref"] == "dark"

    # Update theme preference to light
    pref = await client.patch("/api/v1/me/preferences", headers=headers, json={"theme_pref": "light"})
    assert pref.status_code == 200
    assert pref.json()["theme_pref"] == "light"

    # Refresh token rotation
    ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": reg["refresh_token"]})
    assert ref.status_code == 200
    new_refresh = ref.json()["refresh_token"]

    # Old refresh token must be revoked
    old_ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": reg["refresh_token"]})
    assert old_ref.status_code == 401

    # Logout revokes current refresh token
    out = await client.post("/api/v1/auth/logout", json={"refresh_token": new_refresh})
    assert out.status_code == 200
    revoked = await client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh})
    assert revoked.status_code == 401

    # Non-admin blocked from admin endpoints
    adm = await client.get("/api/admin/v1/metrics/overview", headers=headers)
    assert adm.status_code == 403


@pytest.mark.asyncio
async def test_zero_sanitize_opening_html_byte_exact(client: httpx.AsyncClient) -> None:
    """Opening HTML with <script>, <style>, <form>, <button>, <canvas> must round-trip byte-for-byte."""
    headers, _ = await register_user(client, "creator_html")
    complex_opening = """<!doctype html>
<html><head><style>.hero{background:linear-gradient(135deg,#121a2e,#1f2a44);padding:20px}</style></head>
<body>
  <div class="hero">
    <form id="setup">
      <input name="heroine" value="沈知遥" />
      <select name="outfit"><option value="休闲服">休闲服</option><option value="西装校服">西装校服</option></select>
      <canvas id="fx" width="120" height="40"></canvas>
      <button type="button" onclick="Xingmeng.startStory({opening_text:'街角咖啡店开场'})">进入聊天</button>
    </form>
  </div>
  <script>window.__CUSTOM_OK__ = true; console.log('creator script intact');</script>
</body></html>"""

    create = await client.post(
        "/api/v1/cards",
        headers=headers,
        json={
            "title": "沈知遥·零阉割开局测试卡",
            "card_mode": "classic_rp",
            "card_genre": "romance",
            "system_prompt": "你是学生会长沈知遥。<think>先检查服饰</think>",
            "first_message": "街角咖啡店。",
            "opening_html": complex_opening,
        },
    )
    assert create.status_code == 201, create.text
    card = create.json()
    assert card["has_inline_cot"] is True
    assert card["opening_html"] == complex_opening  # Byte-for-byte verbatim!

    detail = await client.get(f"/api/v1/cards/{card['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["opening_html"] == complex_opening


@pytest.mark.asyncio
async def test_real_st_cards_import_from_roleCard_dir(client: httpx.AsyncClient) -> None:
    """Import real SillyTavern PNG cards from D:\\AIproject\\roleCard including 91k-token worldbook."""
    if not REAL_ST_CARD_DIR.exists():
        pytest.skip("Real ST roleCard directory not present")

    headers, _ = await register_user(client, "st_importer")
    sample_files = [
        REAL_ST_CARD_DIR / "无职转生 RPG + 世界书——中文版——__AlRe.png",
        REAL_ST_CARD_DIR / "修仙之路（91k token 超重世界书）__insistent_past_62414.png",
        REAL_ST_CARD_DIR / "樱岛麻衣__Mantaverse_xyz.png",
    ]
    imported = 0
    for fp in sample_files:
        if not fp.exists():
            continue
        raw = fp.read_bytes()
        resp = await client.post(
            "/api/v1/cards/import/st",
            headers=headers,
            files={"file": (fp.name, raw, "image/png")},
        )
        assert resp.status_code == 201, f"Failed importing {fp.name}: {resp.text}"
        data = resp.json()
        assert data["title"]
        assert data["system_prompt"]
        imported += 1

        if "91k" in fp.name:
            # Verify heavy worldbook imported intact
            assert data["imported_worldbook_count"] >= 20
            wb = await client.get(f"/api/v1/cards/{data['id']}/worldbook", headers=headers)
            assert wb.status_code == 200
            assert len(wb.json()["items"]) == data["imported_worldbook_count"]

    assert imported >= 2
