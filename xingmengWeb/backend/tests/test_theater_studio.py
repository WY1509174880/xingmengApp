"""End-to-end tests for Theater V3 AI Creation Studio & Runtime Fallback.

Verifies the author-first pre-production workflow:
  1. AI outline generation + iterative beat refinement (adding off-rail detour beats).
  2. Automatic Shot List derivation (anchors, sprites, real + detour backgrounds, props, multi-char CGs).
  3. Anchor-First batch gate (blocks derived sprites & multi-char CGs until anchors are approved).
  4. Re-planning after outline edits preserves locked approved assets untouched.
  5. Publish freezes immutable snapshot; live session inherits approved assets with zero secret leak.
  6. Runtime fallback image automatically attaches present actors' approved anchor URLs & enforces quota.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.modules.theater.engine import LlmJsonCallResult
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_studio_author_first_pipeline_to_live_fallback(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author_hdr, _ = await register_user(client, username="studio_author")
    player_hdr, _ = await register_user(client, username="studio_player")

    async def fake_resolve(_main_db: Any, _model_key: str, _user: Any):
        async def _caller(role: str, system: str, user: str, max_tokens: int, temperature: float) -> LlmJsonCallResult:
            if role == "studio_writer":
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "title": "潮汐之后",
                        "subtitle": "七分钟后的两种人生",
                        "summary": "黄昏站台与海边灯塔的多角色悬疑恋爱互动剧。",
                        "start_location": "海岬站台",
                        "world_public": "黄昏的海岬站台，离末班车七分钟。",
                        "author_secret": "ULTRA_SECRET_ENDING_KEY_777",
                        "actors": [
                            {
                                "id": "A",
                                "name": "林晚",
                                "role_type": "lead",
                                "persona": "摄影师，克制有主见",
                                "visual_anchors": ["栗色短发", "青绿瞳", "白衬衫蓝领结"],
                                "outfits": [{"key": "default", "label": "常服", "desc": "白衬衫配蓝领结"}],
                                "present_at_start": True,
                            },
                            {
                                "id": "B",
                                "name": "店主",
                                "role_type": "support",
                                "persona": "海边夜宵店老板，谨慎简练",
                                "visual_anchors": ["深蓝围裙", "短黑发"],
                                "outfits": [{"key": "default", "label": "店服", "desc": "深蓝围裙"}],
                                "present_at_start": False,
                            },
                        ],
                        "entities": [
                            {
                                "name": "银色钥匙",
                                "aliases": ["钥匙"],
                                "visible": "刻字“风笛39”的银色钥匙",
                                "location": "玩家手里",
                                "hidden": "林晚尚不知晓刻字",
                                "need_prop_art": True,
                            }
                        ],
                        "outline_beats": [
                            {
                                "id": "B1",
                                "parent_id": None,
                                "title": "站台重逢",
                                "beat_type": "opening",
                                "location": "海岬站台",
                                "present_actors": ["A"],
                                "mood_tone": "warm",
                                "objective": "决定是否递出车票",
                                "conflict": "林晚明早有面试",
                                "offrail_allowance": "允许退票独自离开",
                                "need_cg": False,
                                "cg_desc": "",
                            },
                            {
                                "id": "B2",
                                "parent_id": "B1",
                                "title": "温室对质",
                                "beat_type": "climax",
                                "location": "玻璃温室",
                                "present_actors": ["A", "B"],
                                "mood_tone": "tense",
                                "objective": "三人核对钥匙与秘密",
                                "conflict": "双方信息不对称",
                                "offrail_allowance": "允许推迟揭晓",
                                "need_cg": True,
                                "cg_desc": "林晚与店主隔桌相望，银色钥匙放在明亮桌面上",
                            },
                        ],
                    },
                )
            if role == "studio_refine":
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "updated_beat": {
                            "id": "B3_DETOUR",
                            "parent_id": "B1",
                            "title": "灯塔偏航",
                            "beat_type": "detour_hint",
                            "location": "废弃灯塔",
                            "present_actors": ["A"],
                            "mood_tone": "rain_night",
                            "objective": "办一场一夜摄影展",
                            "conflict": "海风与停电",
                            "offrail_allowance": "继续转向其他海边地点",
                            "need_cg": False,
                            "cg_desc": "",
                        },
                        "extra_detour_beats": [],
                        "suggested_entities": [],
                    },
                )
            if role == "splitter":
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": "悬崖旧暗房",
                        "presence_delta": {"enter": ["A", "B"], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "speaking_plan": [["A", "B"]],
                        "shared_hearing": True,
                        "deliveries": [
                            {"actor_id": "A", "channel": "当面", "pass_raw_input": False, "sensory_text": "大家来到悬崖旧暗房。", "lookup_entities": [], "needs_recall": False},
                            {"actor_id": "B", "channel": "当面", "pass_raw_input": False, "sensory_text": "大家来到悬崖旧暗房。", "lookup_entities": [], "needs_recall": False},
                        ],
                    },
                )
            if role == "director":
                return LlmJsonCallResult(
                    role=role,
                    result={"place": "悬崖旧暗房", "bg_key": "missing", "mood_tone": "rain_night", "scene": "红灯亮起，三人站在暗房工作台旁。", "beat_update": None, "choices": ["继续"]},
                )
            if role.startswith("actor:"):
                return LlmJsonCallResult(role=role, result={"line": "这里灯光很暗，我们核对一下。", "expression": "serious"})
            return LlmJsonCallResult(role=role, result={"upsert_entities": [], "upsert_beliefs": []})

        return _caller

    from app.modules.theater import router as theater_router_mod
    from app.modules.theater import studio_router as studio_router_mod

    monkeypatch.setattr(theater_router_mod, "resolve_theater_caller", fake_resolve)
    monkeypatch.setattr(studio_router_mod, "resolve_theater_caller", fake_resolve)

    # 1. Create draft work & run AI outline writer
    w_resp = await client.post(
        "/api/v1/theater/studio/works",
        headers=author_hdr,
        json={"title": "未命名草稿", "genre": "悬疑", "runtime_policy": {"max_realtime_imgs_per_session": 1}},
    )
    assert w_resp.status_code == 201, w_resp.text
    wid = w_resp.json()["id"]

    ol_resp = await client.post(
        f"/api/v1/theater/studio/works/{wid}/ai-outline",
        headers=author_hdr,
        json={"premise": "海边黄昏站台与末班车，摄影师与夜宵店主卷入钥匙谜团", "actor_count": 2},
    )
    assert ol_resp.status_code == 200, ol_resp.text
    assert ol_resp.json()["work"]["title"] == "潮汐之后"

    # 2. Author refines outline by adding a detour beat ("废弃灯塔")
    ref_resp = await client.post(
        f"/api/v1/theater/studio/works/{wid}/ai-refine-beat",
        headers=author_hdr,
        json={"target_beat_id": "B1", "instruction": "增加一条玩家退票跑去废弃灯塔办摄影展的偏航节点", "mode": "add_detour"},
    )
    assert ref_resp.status_code == 200
    assert len(ref_resp.json()["work"]["outline_beats"]) == 3

    # 3. Auto-plan full pre-production asset shot list
    plan_resp = await client.post(
        f"/api/v1/theater/studio/works/{wid}/plan-assets",
        headers=author_hdr,
        json={"include_support_sprites": True, "expressions_per_lead": 3, "expressions_per_support": 2},
    )
    assert plan_resp.status_code == 200, plan_resp.text
    plan_data = plan_resp.json()
    assets = plan_data["assets"]
    kinds = plan_data["by_kind"]
    assert kinds["anchor"] == 2
    assert kinds["sprite"] == 5  # 3 for lead A + 2 for support B
    assert kinds["background"] == 3  # 海岬站台 + 玻璃温室 + 废弃灯塔 (detour included!)
    assert kinds["prop"] == 1
    assert kinds["cg_multi"] == 1  # Multi-character CG referencing BOTH anchors!

    cg_multi = next(a for a in assets if a["asset_kind"] == "cg_multi")
    assert "anchor_A" in cg_multi["reference_asset_keys"]
    assert "anchor_B" in cg_multi["reference_asset_keys"]

    # 4. Anchor-First Gate: trying to batch-generate all BEFORE approving anchors blocks sprites & cg_multi!
    batch1 = await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/batch-generate",
        headers=author_hdr,
        json={"enforce_anchor_gate": True, "dispatch_mode": "queue_only"},
    )
    assert batch1.status_code == 202
    b1_data = batch1.json()
    assert b1_data["blocked_count"] == 6  # 5 sprites + 1 cg_multi blocked until anchors approved!
    assert b1_data["queued_count"] == 6  # 2 anchors + 3 backgrounds + 1 prop queued!

    # Publish must fail while anchors are unapproved
    pub_fail = await client.post(f"/api/v1/theater/studio/works/{wid}/publish", headers=author_hdr)
    assert pub_fail.status_code == 400

    # 5. Approve both anchors + station background (simulating completed generation & review)
    for a in assets:
        if a["asset_key"] in ("anchor_A", "anchor_B") or a["asset_kind"] == "background":
            rev = await client.post(
                f"/api/v1/theater/studio/works/{wid}/assets/{a['id']}/review",
                headers=author_hdr,
                json={"decision": "approve", "image_url_override": f"https://cdn.example/{a['asset_key']}.png", "lock_on_approve": True},
            )
            assert rev.status_code == 200

    # Re-running plan-assets MUST preserve all locked approved assets untouched!
    replan = await client.post(
        f"/api/v1/theater/studio/works/{wid}/plan-assets",
        headers=author_hdr,
        json={"include_support_sprites": True, "expressions_per_lead": 3, "expressions_per_support": 2},
    )
    assert replan.status_code == 200
    assert replan.json()["preserved_locked"] == 5  # 2 anchors + 3 backgrounds locked & untouched!

    # Now batch-generate cg_multi -> UNBLOCKED and automatically carries BOTH anchor URLs + bg URL!
    batch_cg = await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/batch-generate",
        headers=author_hdr,
        json={"only_kind": "cg_multi", "enforce_anchor_gate": True, "dispatch_mode": "queue_only"},
    )
    assert batch_cg.status_code == 202
    q_cg = batch_cg.json()["queued_jobs"][0]
    assert q_cg["provider_hint"] == "multi_high"
    assert "https://cdn.example/anchor_A.png" in q_cg["reference_urls"]
    assert "https://cdn.example/anchor_B.png" in q_cg["reference_urls"]

    # 6. Publish work & verify player catalog NEVER exposes author_secret
    pub_ok = await client.post(f"/api/v1/theater/studio/works/{wid}/publish", headers=author_hdr)
    assert pub_ok.status_code == 200, pub_ok.text
    assert pub_ok.json()["version"] == 1

    cat_resp = await client.get("/api/v1/theater/works")
    assert cat_resp.status_code == 200
    assert "ULTRA_SECRET_ENDING_KEY_777" not in cat_resp.text

    # 7. Player starts session from published work & plays off-rail into unprepared "悬崖旧暗房"
    start_resp = await client.post(f"/api/v1/theater/works/{wid}/start", headers=player_hdr)
    assert start_resp.status_code == 201, start_resp.text
    start_data = start_resp.json()
    assert "ULTRA_SECRET_ENDING_KEY_777" not in json.dumps(start_data, ensure_ascii=False)
    sid = start_data["id"]
    assert len(start_data["approved_bg_keys"]) == 3

    turn_resp = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns",
        headers=player_hdr,
        json={"content": "我带着林晚和店主一起去悬崖旧暗房。", "consolidate_mode": "deferred"},
    )
    assert turn_resp.status_code == 200, turn_resp.text
    tid = turn_resp.json()["turn_id"]
    assert turn_resp.json()["stage"]["bg_key"] == "missing"

    # 8. Trigger runtime fallback image ONLY because bg_key == missing -> carries BOTH anchors!
    fb1 = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns/{tid}/fallback-image",
        headers=player_hdr,
        json={"dispatch_mode": "queue_only"},
    )
    assert fb1.status_code == 202, fb1.text
    fb_data = fb1.json()
    assert fb_data["provider_hint"] == "multi_high"
    assert sorted(fb_data["reference_urls"]) == [
        "https://cdn.example/anchor_A.png",
        "https://cdn.example/anchor_B.png",
    ]
    assert fb_data["quota_used"] == 1

    # Quota limit (max=1) blocks a second runtime fallback in the same session!
    fb2 = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns/{tid}/fallback-image",
        headers=player_hdr,
        json={"dispatch_mode": "queue_only"},
    )
    assert fb2.status_code == 400


@pytest.mark.asyncio
async def test_image_worker_execution_polling_regenerate_cancel_and_fallback_writeback(
    client: httpx.AsyncClient,
    theater_db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real async image worker execution, local ref -> base64 conversion,
    multi-candidate regenerate, cancel, progress polling, and runtime fallback turn writeback."""
    import uuid
    from app.modules.theater.image_worker import GeneratedImageBytes, execute_theater_asset_job
    from app.modules.theater.models import TheaterTurn

    author_hdr, _ = await register_user(client, username="worker_author")

    # 1. Check image providers status endpoint (never leaks secrets)
    prov_resp = await client.get("/api/v1/theater/studio/image-providers", headers=author_hdr)
    assert prov_resp.status_code == 200
    codes = {c["code"] for c in prov_resp.json()["channels"]}
    assert codes == {"qwen_dashscope", "grok_imagine"}

    # 2. Create work with 1 character & plan assets
    w_resp = await client.post(
        "/api/v1/theater/studio/works",
        headers=author_hdr,
        json={
            "title": "生图Worker测试剧",
            "world_public": "海边车站。",
            "start_location": "站台",
            "actors": [{"id": "A", "name": "林晚", "role_type": "lead", "persona": "摄影师", "visual_anchors": ["短发"], "present_at_start": True}],
        },
    )
    wid = w_resp.json()["id"]
    plan_resp = await client.post(
        f"/api/v1/theater/studio/works/{wid}/plan-assets",
        headers=author_hdr,
        json={"expressions_per_lead": 1},
    )
    assets = plan_resp.json()["assets"]
    anchor = next(a for a in assets if a["asset_key"] == "anchor_A")
    sprite = next(a for a in assets if a["asset_kind"] == "sprite")

    # 3. Queue anchor job, execute via worker with fake PNG bytes
    b_anc = await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/batch-generate",
        headers=author_hdr,
        json={"only_kind": "anchor", "dispatch_mode": "queue_only"},
    )
    anc_job_id = b_anc.json()["queued_jobs"][0]["job_id"]

    fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_png_payload"
    seen_ref_uris: list[list[str]] = []

    async def fake_exec(job, asset_kind, ref_uris, http_client):
        seen_ref_uris.append(ref_uris)
        return GeneratedImageBytes(data=fake_png, ext="png", provider_code="qwen_dashscope", model="qwen-image-2.1-turbo")

    res_anc = await execute_theater_asset_job(theater_db_session, uuid.UUID(anc_job_id), executor=fake_exec)
    assert res_anc["status"] == "succeeded"
    assert res_anc["image_url"].startswith("/uploads/theater/")

    # Poll work jobs -> 1 succeeded, 100%
    jobs_resp = await client.get(f"/api/v1/theater/studio/works/{wid}/jobs", headers=author_hdr)
    assert jobs_resp.status_code == 200
    assert jobs_resp.json()["counts"]["succeeded"] == 1
    assert jobs_resp.json()["percent"] == 100.0

    # Approve anchor so sprite can derive from local `/uploads/theater/...` anchor!
    await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/{anchor['id']}/review",
        headers=author_hdr,
        json={"decision": "approve", "lock_on_approve": True},
    )

    # 4. Regenerate sprite with prompt override -> worker converts local `/uploads/...` anchor to base64 data URI!
    reg1 = await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/{sprite['id']}/regenerate",
        headers=author_hdr,
        json={"prompt_override": "林晚微笑持相机", "provider_hint": "single_fast", "dispatch_mode": "queue_only"},
    )
    assert reg1.status_code == 202
    spr_job_1 = reg1.json()["job_id"]
    res_spr1 = await execute_theater_asset_job(theater_db_session, uuid.UUID(spr_job_1), executor=fake_exec)
    assert res_spr1["status"] == "succeeded"
    assert seen_ref_uris[-1] and seen_ref_uris[-1][0].startswith("data:image/png;base64,")

    # Regenerate a 2nd time & cancel before running -> preserves candidate 1!
    reg2 = await client.post(
        f"/api/v1/theater/studio/works/{wid}/assets/{sprite['id']}/regenerate",
        headers=author_hdr,
        json={"prompt_override": "林晚侧身微风", "dispatch_mode": "queue_only"},
    )
    spr_job_2 = reg2.json()["job_id"]
    cancel_resp = await client.post(f"/api/v1/theater/jobs/{spr_job_2}/cancel", headers=author_hdr)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    # Single job poll returns cancelled
    poll_one = await client.get(f"/api/v1/theater/jobs/{spr_job_2}", headers=author_hdr)
    assert poll_one.status_code == 200
    assert poll_one.json()["status"] == "cancelled"

    # 5. Publish, start session, create turn, run runtime fallback worker -> writes fallback_image_url into turn.stage_json!
    pub = await client.post(f"/api/v1/theater/studio/works/{wid}/publish", headers=author_hdr)
    assert pub.status_code == 200
    st_resp = await client.post(f"/api/v1/theater/works/{wid}/start", headers=author_hdr)
    sid = st_resp.json()["id"]
    bid = st_resp.json()["active_branch_id"]

    turn_row = TheaterTurn(
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        turn_index=1,
        player_input="我去海边废弃灯塔。",
        mode_used="solo_narrator",
        location_name="海边废弃灯塔",
        stage_json={"place": "海边废弃灯塔", "bg_key": "missing", "scene": "海风拍打灯塔。"},
        speeches_json=[],
    )
    theater_db_session.add(turn_row)
    await theater_db_session.commit()

    fb = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns/{turn_row.id}/fallback-image",
        headers=author_hdr,
        json={"dispatch_mode": "queue_only"},
    )
    assert fb.status_code == 202
    fb_job_id = fb.json()["job_id"]
    res_fb = await execute_theater_asset_job(theater_db_session, uuid.UUID(fb_job_id), executor=fake_exec)
    assert res_fb["status"] == "succeeded"

    await theater_db_session.refresh(turn_row)
    assert turn_row.stage_json["fallback_image_url"] == res_fb["image_url"]
    assert turn_row.stage_json["fallback_provider"] == "qwen_dashscope"


@pytest.mark.asyncio
async def test_qwen_and_grok_protocol_routing_and_fallback(monkeypatch):
    """Verify Qwen (0/1-ref + multimodal multi-ref) and Grok (0/1/multi-ref) payloads, routing, and fallback."""
    import base64
    import json
    import uuid
    import httpx
    from app.config import get_settings
    from app.modules.theater.image_worker import default_image_executor
    from app.modules.theater.studio_models import TheaterWorkAssetJob

    s = get_settings()
    monkeypatch.setattr(s, "theater_qwen_image_api_key", "test-qwen-key")
    monkeypatch.setattr(s, "theater_grok_image_api_key", "test-grok-key")

    fake_png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRok").decode("ascii")
    calls: list[tuple[str, dict]] = []
    fail_grok = False

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((url, body))
        if "api.x.ai" in url:
            if fail_grok:
                return httpx.Response(503, text="grok overloaded")
            return httpx.Response(200, json={"data": [{"b64_json": fake_png_b64}]})
        if "multimodal-generation" in url:
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [
                            {"message": {"content": [{"image": "https://dashscope-result.oss-cn-beijing.aliyuncs.com/out.png"}]}}
                        ]
                    }
                },
            )
        if "aliyuncs.com/out.png" in url:
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRmulti")
        return httpx.Response(200, json={"data": [{"b64_json": fake_png_b64}]})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        # 1. single_fast with 1 ref -> Qwen /images/generations with `image`
        job_single = TheaterWorkAssetJob(
            id=uuid.uuid4(),
            work_id=uuid.uuid4(),
            job_scope="pregen",
            provider_hint="single_fast",
            prompt_snapshot="单人立绘",
        )
        res1 = await default_image_executor(job_single, "sprite", ["data:image/png;base64,AAA"], http_client)
        assert res1.provider_code == "qwen_dashscope"
        assert calls[-1][0].endswith("/images/generations")
        assert calls[-1][1]["image"] == "data:image/png;base64,AAA"
        assert calls[-1][1]["size"] == "832x1248"

        # 2. multi_high with 2 refs -> Grok /images/edits with `images` array
        job_multi = TheaterWorkAssetJob(
            id=uuid.uuid4(),
            work_id=uuid.uuid4(),
            job_scope="pregen",
            provider_hint="multi_high",
            prompt_snapshot="双人雨夜合照",
        )
        res2 = await default_image_executor(
            job_multi, "cg_multi", ["data:image/png;base64,AAA", "data:image/png;base64,BBB"], http_client
        )
        assert res2.provider_code == "grok_imagine"
        assert calls[-1][0].endswith("/images/edits")
        assert len(calls[-1][1]["images"]) == 2
        assert calls[-1][1]["aspect_ratio"] == "16:9"

        # 3. multi_high when Grok 503 -> automatic fallback to Qwen multimodal endpoint!
        fail_grok = True
        res3 = await default_image_executor(
            job_multi, "cg_multi", ["data:image/png;base64,AAA", "data:image/png;base64,BBB"], http_client
        )
        assert res3.provider_code == "qwen_dashscope"
        assert any("multimodal-generation" in u for u, _ in calls[-3:])
        assert res3.data.startswith(b"\x89PNG\r\n\x1a\n")


