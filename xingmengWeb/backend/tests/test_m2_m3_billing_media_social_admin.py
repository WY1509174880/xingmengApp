from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ImageJob, ImageProvider, ImageWorkflow, User, Wallet
from app.modules.billing.service import hold_stardust
from app.modules.media.router import run_image_job
from app.shared.errors import AppError
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_wallet_concurrent_hold_never_negative(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    """15 concurrent holds of 25 stardust against 200 balance (independent sessions) must never overspend."""
    from app.db.base import get_session_factory

    _, reg = await register_user(client, "concurrent_payer")
    uid = uuid.UUID(str(reg["user_id"]))
    await db_session.commit()

    factory = get_session_factory()

    async def _one_hold(idx: int) -> object:
        async with factory() as s:
            h = await hold_stardust(
                s,
                user_id=uid,
                idempotency_key=f"conc_hold_{idx}",
                amount=Decimal("25.0000"),
                reason="freeze_cg",
            )
            await s.commit()
            return h

    results = await asyncio.gather(*[_one_hold(i) for i in range(15)], return_exceptions=True)
    succeeded = [r for r in results if not isinstance(r, Exception)]
    failed = [r for r in results if isinstance(r, AppError)]
    assert len(succeeded) <= 8
    assert len(failed) >= 7

    db_session.expire_all()
    wallet = await db_session.get(Wallet, uid)
    assert wallet is not None
    assert wallet.available_stardust >= Decimal("0")
    assert wallet.available_stardust + wallet.frozen_stardust == Decimal("200.0000")


@pytest.mark.asyncio
async def test_image_qwen_to_comfy_fallback_and_refund_on_total_failure(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Primary Qwen-Image2 (ai-stack-jobs-v1) 503 -> automatic ComfyUI fallback; total fail -> 100% refund."""
    headers, reg = await register_user(client, "cg_player")
    uid = uuid.UUID(str(reg["user_id"]))

    # Seed primary Qwen-Image2 + fallback ComfyUI providers
    p_qwen = ImageProvider(
        code="local-qwen-image2",
        protocol="ai-stack-jobs-v1",
        endpoint="http://127.0.0.1:19999/rp/v1/jobs",
        priority=1,
        is_enabled=True,
    )
    p_comfy = ImageProvider(
        code="local-comfy-fallback",
        protocol="comfy-workflow-png",
        endpoint="http://127.0.0.1:18188/prompt",
        priority=2,
        is_enabled=True,
    )
    db_session.add_all([p_qwen, p_comfy])
    await db_session.flush()
    db_session.add(
        ImageWorkflow(
            provider_id=p_comfy.id,
            workflow_key="comfy_default",
            upstream_model="xingmeng_base",
            operation="generate",
            size="1024x1536",
            spec_json={"positive": "6", "workflow": {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}}}},
        )
    )
    await db_session.commit()

    # Case 1: Qwen returns 503 -> ComfyUI succeeds!
    def handler_fallback(request: httpx.Request) -> httpx.Response:
        if "19999" in str(request.url):
            return httpx.Response(503, json={"error": "gpu_oom"})
        if "18188" in str(request.url):
            return httpx.Response(200, json={"prompt_id": "comfy_ok_001", "image_url": "http://cdn/comfy_001.png"})
        return httpx.Response(404)

    hold1 = await hold_stardust(
        db_session, user_id=uid, idempotency_key="cg_fallback_1", amount=Decimal("12"), reason="freeze_cg"
    )
    job1 = ImageJob(user_id=uid, job_kind="stage_freeze_cg", prompt_text="雨夜站台定格", hold_id=hold1.id)
    db_session.add(job1)
    await db_session.flush()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_fallback)) as mock_http:
        await run_image_job(db_session, job1, http_client=mock_http)

    assert job1.status == "succeeded"
    assert job1.result_image_url == "http://cdn/comfy_001.png"
    assert len(job1.fallback_history_json) == 1
    assert job1.fallback_history_json[0]["provider"] == "local-qwen-image2"

    # Case 2: Both Qwen & ComfyUI fail -> 12 stardust hold MUST be 100% released back to available!
    wallet_before = (await db_session.get(Wallet, uid))
    assert wallet_before is not None
    avail_before = wallet_before.available_stardust

    def handler_all_fail(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "down"})

    hold2 = await hold_stardust(
        db_session, user_id=uid, idempotency_key="cg_fail_2", amount=Decimal("12"), reason="freeze_cg"
    )
    job2 = ImageJob(user_id=uid, job_kind="stage_freeze_cg", prompt_text="必然失败测试", hold_id=hold2.id)
    db_session.add(job2)
    await db_session.flush()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_all_fail)) as mock_http:
        await run_image_job(db_session, job2, http_client=mock_http)

    assert job2.status == "failed"
    await db_session.refresh(wallet_before)
    assert wallet_before.available_stardust == avail_before
    assert wallet_before.frozen_stardust == Decimal("0")


@pytest.mark.asyncio
async def test_ai_stack_durable_resumable_never_reposts() -> None:
    """When upstream_job_id is already present, AiStackImageAdapter must ONLY poll GET and never re-POST."""
    from app.modules.media.providers import AiStackImageAdapter

    methods_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods_seen.append(request.method)
        if request.method == "GET" and request.url.path.endswith("/rp/v1/jobs/existing_job_777"):
            return httpx.Response(200, json={"status": "succeeded", "image_url": "http://cdn/resumed.png"})
        return httpx.Response(500, json={"error": "must not POST"})

    prov = ImageProvider(
        code="qwen-resumable",
        protocol="ai-stack-jobs-v1",
        endpoint="http://127.0.0.1:19999/rp/v1/jobs",
        priority=1,
    )
    job = ImageJob(
        user_id=uuid.uuid4(),
        job_kind="stage_freeze_cg",
        prompt_text="resume test",
        upstream_job_id="existing_job_777",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
        res = await AiStackImageAdapter().execute(prov, None, job, mock_http)

    assert res.image_url == "http://cdn/resumed.png"
    assert methods_seen == ["GET"]


@pytest.mark.asyncio
async def test_ai_studio_12_pack_rebate_storybook_notifications_and_admin_console(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    creator_h, creator_reg = await register_user(client, "creator_pro")
    reader_h, _ = await register_user(client, "reader_fan")
    admin_h, admin_reg = await register_user(client, "super_admin_u")

    # Promote admin_reg to super_admin directly in DB
    adm_user = await db_session.get(User, uuid.UUID(str(admin_reg["user_id"])))
    assert adm_user is not None
    adm_user.role = "super_admin"
    await db_session.commit()
    # Re-login to get admin role JWT
    adm_login = await client.post("/api/v1/auth/login", json={"username": "super_admin_u", "password": "Pass123456!"})
    admin_h = {"Authorization": f"Bearer {adm_login.json()['access_token']}"}

    # 1. Creator creates card + AI 5-step studio project + 12-asset batch pack
    card = (
        await client.post(
            "/api/v1/cards",
            headers=creator_h,
            json={"visibility": "public", "title": "星海车站", "card_mode": "native_theater", "first_message": "晚风吹过站台。"},
        )
    ).json()
    proj = (
        await client.post(
            "/api/v1/ai-studio/projects",
            headers=creator_h,
            json={"pack_tier": "pro_12", "draft_json": {"visual_prompt": "清新日系海边少女"}},
        )
    ).json()
    await client.patch(
        f"/api/v1/ai-studio/projects/{proj['id']}",
        headers=creator_h,
        json={"target_card_id": card["id"], "anchor_image_url": "https://assets/anchor.png"},
    )
    pack = (
        await client.post(f"/api/v1/ai-studio/projects/{proj['id']}/generate-pack", headers=creator_h)
    ).json()
    assert pack["asset_count"] == 12

    # 2. Reader plays, likes, comments -> triggers consumer notifications for creator
    sess = (
        await client.post("/api/v1/sessions", headers=reader_h, json={"card_id": card["id"]})
    ).json()
    await client.post(
        "/api/v1/reactions/toggle",
        headers=reader_h,
        json={"target_type": "card", "target_id": card["id"], "reaction": "like"},
    )
    await client.post(
        f"/api/v1/cards/{card['id']}/comments",
        headers=reader_h,
        json={"content": "剧情和立绘太顶了！", "rating": 5},
    )

    # Creator claims 100% popularity stardust rebate
    rebate = (
        await client.post(f"/api/v1/ai-studio/projects/{proj['id']}/claim-rebate", headers=creator_h)
    ).json()
    assert rebate["rebated"] is True
    assert rebate["amount"] == 48.0

    # Consumer notification center summary (3 tiles)
    notif_sum = (await client.get("/api/v1/notifications/summary", headers=creator_h)).json()
    assert notif_sum["categories"]["like_fav"] == 1
    assert notif_sum["categories"]["comment_reply"] == 1

    # 3. StoryBook (星梦成书) creation & HTML export
    turns = (await client.get(f"/api/v1/sessions/{sess['id']}/turns", headers=reader_h)).json()["items"]
    book = (
        await client.post(
            "/api/v1/books",
            headers=reader_h,
            json={"session_id": sess["id"], "turn_ids": [turns[0]["id"]], "title": "海风与晚霞", "theme_style": "paper"},
        )
    ).json()
    assert (await client.get(f"/api/v1/books/{book['id']}/export.html")).status_code == 403
    html_export = await client.get(f"/api/v1/books/{book['id']}/export.html", headers=reader_h)
    assert html_export.status_code == 200
    assert "海风与晚霞" in html_export.text

    # 4. Admin Console: configure Local LLM, review card, adjust wallet + verify immutable audit log
    llm_p = await client.post(
        "/api/admin/v1/llm/providers",
        headers=admin_h,
        json={
            "code": "local-vllm-qwen",
            "name": "本地 vLLM",
            "provider_type": "local_openai",
            "base_url": "http://127.0.0.1:8001/v1",
            "max_concurrency": 2,
        },
    )
    assert llm_p.status_code == 201
    llm_pid = llm_p.json()["id"]

    # Online edit provider Base URL / Key / enable flag
    patch_p = await client.patch(
        f"/api/admin/v1/llm/providers/{llm_pid}",
        headers=admin_h,
        json={
            "base_url": "http://127.0.0.1:8002/v1",
            "api_key": "sk-test-local-secret",
            "is_enabled": True,
            "reason": "切换本地端口并配置密钥",
        },
    )
    assert patch_p.status_code == 200
    assert patch_p.json()["has_key"] is True
    assert patch_p.json()["is_enabled"] is True

    adj = await client.post(
        f"/api/admin/v1/users/{creator_reg['user_id']}/wallet-adjust",
        headers=admin_h,
        json={"delta_stardust": 100, "reason": "创作者激励活动补贴"},
    )
    assert adj.status_code == 200

    overview = (await client.get("/api/admin/v1/metrics/overview", headers=admin_h)).json()
    assert overview["total_users"] >= 3

    audits = (await client.get("/api/admin/v1/audit-logs", headers=admin_h)).json()["items"]
    actions = {a["action"] for a in audits}
    assert "llm_provider.create" in actions
    assert "llm_provider.update" in actions
    assert "wallet.adjust" in actions
