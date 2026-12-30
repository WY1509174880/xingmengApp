"""Comprehensive tests for standalone Epistemic Stage V3 (`app.modules.theater`).

Covers:
  1. Isolated DB schema separation (`TheaterBase` vs main `Base`).
  2. Blind Sensory Splitter zero-secret invariant & names-only entity index.
  3. Visible-only grounding + JIT World Sheet flush before lookup.
  4. Actor-local belief_sheet delta upsert + immutable `first_record` + bounded sizes.
  5. WAL watermark resilience under deferred consolidation.
  6. Default parallel speaking + post-wave `shared_hearing` writeback.
  7. Solo silent action zero-delivery guard (even when actor is on_call).
  8. Copy-on-read Branch Fork / Rollback physical isolation.
  9. Explicit UI actions (`direct_dm`, `reveal_prop`) + dynamic 3rd NPC.
  10. End-to-end FastAPI REST & SSE endpoints + ownership & secret protection.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.modules.theater.db import TheaterBase
from app.modules.theater.engine import (
    LlmJsonCallResult,
    create_theater_session,
    execute_turn,
    fork_branch,
    load_runtime_state,
    merge_belief_sheet,
    merge_world_entities,
)
from tests.conftest import register_user


def test_isolated_metadata_zero_table_overlap() -> None:
    main_tables = set(Base.metadata.tables.keys())
    theater_tables = set(TheaterBase.metadata.tables.keys())
    expected_theater = {
        "theater_sessions",
        "theater_branches",
        "theater_turns",
        "theater_world_snapshots",
        "theater_actor_events",
        "theater_actor_beliefs",
        "theater_works",
        "theater_work_assets",
        "theater_work_asset_jobs",
    }
    assert expected_theater <= theater_tables
    assert main_tables.isdisjoint(theater_tables)


def test_delta_merge_helpers_preserve_entities_and_first_record() -> None:
    # World Sheet upsert never wipes untouched entities
    entities = [
        {"name": "银色钥匙", "aliases": ["钥匙"], "visible": "刻字白帆34", "location": "玩家口袋", "hidden": "A不知", "updated_turn": 1},
        {"name": "棕色信封", "aliases": [], "visible": "未拆封", "location": "桌面", "hidden": "", "updated_turn": 2},
    ]
    merged = merge_world_entities(
        entities,
        [{"name": "白色贝壳", "aliases": ["贝壳"], "visible": "刻字海风12", "location": "林晚口袋", "hidden": "未察觉", "updated_turn": 3}],
    )
    names = [e["name"] for e in merged]
    assert names == ["银色钥匙", "棕色信封", "白色贝壳"]

    # Belief Sheet upsert keeps immutable first_record when same topic updates later
    sheet = {"actor_id": "A", "watermark_turn": 0, "pinned_anchors": [], "entity_beliefs": [], "archived_beliefs": []}
    s1 = merge_belief_sheet(
        sheet,
        {"upsert_beliefs": [{"topic": "报到暗号", "level": "听闻", "current": "电话听报雾桃47", "history_note": "", "last_turn": 5}]},
        5,
    )
    s2 = merge_belief_sheet(
        s1,
        {"upsert_beliefs": [{"topic": "报到暗号", "level": "亲见", "current": "屏幕见枫叶19", "history_note": "已更新", "last_turn": 8}]},
        8,
    )
    assert len(s2["entity_beliefs"]) == 1
    b = s2["entity_beliefs"][0]
    assert "枫叶19" in b["current"]
    assert "雾桃47" in b["first_record"]  # Immutable earliest record survived!


@pytest.mark.asyncio
async def test_epistemic_isolation_jit_lookup_wal_and_branch_fork(theater_db_session: AsyncSession) -> None:
    uid = uuid.uuid4()
    sess, main_branch = await create_theater_session(
        theater_db_session,
        owner_user_id=uid,
        title="侦探测试剧",
        world_public="站外街道黄昏。顾微(A)与记者(B)。",
        author_secret="DIRECTOR_SECRET_TOP_CONFIDENTIAL_999",
        location="站外街道",
        actors=[
            {"id": "A", "name": "顾微", "persona": "严谨调查员", "present": True},
            {"id": "B", "name": "记者", "persona": "谨慎记者", "present": False},
        ],
        initial_entities=[
            {
                "name": "银色钥匙",
                "aliases": ["钥匙"],
                "visible": "刻字为“白帆34”",
                "location": "玩家口袋",
                "hidden": "HIDDEN_ORIGIN_SECRET_XYZ",
                "updated_turn": 0,
            }
        ],
        batch_every=4,
    )
    await theater_db_session.commit()

    recorded_prompts: list[tuple[str, str, str]] = []

    async def mock_caller(role: str, system: str, user: str, max_tokens: int, temperature: float) -> LlmJsonCallResult:
        recorded_prompts.append((role, system, user))
        if role == "splitter":
            # Invariant check: author_secret & hidden value NEVER reach Blind Splitter!
            assert "DIRECTOR_SECRET_TOP_CONFIDENTIAL_999" not in user
            assert "HIDDEN_ORIGIN_SECRET_XYZ" not in user
            assert "白帆34" not in user  # Names-only index!
            if "私信给记者" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "speaking_plan": [["B"]],
                        "shared_hearing": False,
                        "deliveries": [
                            {"actor_id": "B", "channel": "私信", "pass_raw_input": True, "sensory_text": "", "lookup_entities": [], "needs_recall": False}
                        ],
                    },
                )
            if "银色钥匙放桌上" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": "公开听证厅",
                        "presence_delta": {"enter": ["A", "B"], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "speaking_plan": [["A", "B"]],
                        "shared_hearing": True,
                        "deliveries": [
                            {"actor_id": "A", "channel": "当面", "pass_raw_input": False, "sensory_text": "玩家把银色钥匙放桌上请你看清刻字。", "lookup_entities": ["银色钥匙"], "needs_recall": False},
                            {"actor_id": "B", "channel": "当面", "pass_raw_input": False, "sensory_text": "玩家把银色钥匙放桌上请你看清刻字。", "lookup_entities": ["银色钥匙"], "needs_recall": False},
                        ],
                    },
                )
            if "雪松旅社" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": "雪松旅社",
                        "presence_delta": {"enter": ["A", "B"], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "speaking_plan": [["A"]],
                        "shared_hearing": False,
                        "deliveries": [
                            {"actor_id": "A", "channel": "当面", "pass_raw_input": False, "sensory_text": "在雪松旅社看到行李牌溪雨96。", "lookup_entities": [], "needs_recall": False}
                        ],
                    },
                )
            if "门卫老周" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [{"id": "C", "name": "老周", "persona": "门卫大叔"}],
                        "speaking_plan": [["C"]],
                        "shared_hearing": False,
                        "deliveries": [
                            {"actor_id": "C", "channel": "当面", "pass_raw_input": False, "sensory_text": "玩家问你钥匙刻字。", "lookup_entities": ["银色钥匙"], "needs_recall": False}
                        ],
                    },
                )
            return LlmJsonCallResult(
                role=role,
                result={
                    "location_change": None,
                    "presence_delta": {"enter": [], "leave": []},
                    "call_delta": {"connect": ["A"], "disconnect": []},
                    "new_actors": [],
                    "speaking_plan": [["A"]],
                    "shared_hearing": False,
                    "deliveries": [
                        {"actor_id": "A", "channel": "当面", "pass_raw_input": False, "sensory_text": "玩家问你情况。", "lookup_entities": [], "needs_recall": False}
                    ],
                },
            )

        if role == "director":
            return LlmJsonCallResult(
                role=role,
                result={"place": "公开听证厅", "bg_key": "missing", "mood_tone": "tense", "scene": "灯光照在桌面上。", "beat_update": None, "choices": ["继续追问"]},
            )
        if role.startswith("actor:") or role == "fast_single":
            assert "DIRECTOR_SECRET_TOP_CONFIDENTIAL_999" not in user
            assert "HIDDEN_ORIGIN_SECRET_XYZ" not in user
            if role == "actor:A":
                assert "乌桕59" not in user  # B's private DM never leaks into A!
                return LlmJsonCallResult(role=role, result={"line": "我看见刻字白帆34。", "expression": "serious"})
            if role == "actor:B":
                return LlmJsonCallResult(role=role, result={"line": "白帆34，私信是乌桕59。", "expression": "calm"})
            if role == "actor:C" or (role == "fast_single" and "老周" in system):
                assert "白帆34" in user  # Dynamic 3rd NPC received visible grounding!
                return LlmJsonCallResult(role=role, result={"place": "公开听证厅", "bg_key": "missing", "mood_tone": "calm", "scene": "老周凑近看钥匙。", "line": "老周看清了白帆34。", "expression": "calm", "choices": []})
            return LlmJsonCallResult(role=role, result={"place": "雪松旅社", "bg_key": "missing", "mood_tone": "calm", "scene": "推进", "line": "收到了。", "expression": "calm", "choices": []})
        if role == "world_updater":
            return LlmJsonCallResult(role=role, result={"upsert_entities": []})
        if role == "consolidator":
            return LlmJsonCallResult(role=role, result={"pinned_anchors_upsert": [], "upsert_beliefs": []})
        return LlmJsonCallResult(role=role, result={})

    # Turn 1 (deferred consolidation to test WAL resilience!): Secret DM to B with 乌桕59
    r1 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=main_branch.id,
        player_input="我私信给记者：编号改为乌桕59。",
        caller=mock_caller,
        consolidate_mode="deferred",
    )
    await theater_db_session.commit()
    assert r1["turn_index"] == 1

    # Turn 2: Place silver key on table for both A and B (parallel speaking + shared_hearing + visible grounding!)
    r2 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=main_branch.id,
        player_input="我把银色钥匙放桌上，让两人都看清刻字。",
        caller=mock_caller,
        consolidate_mode="deferred",
    )
    await theater_db_session.commit()
    assert r2["mode_used"] == "isolated_multi"
    assert len(r2["speeches"]) == 2
    # Verify WAL: B's Turn 1 DM (乌桕59) was STILL included in B's Turn 2 prompt despite deferred consolidation!
    b_t2_prompt = next(u for role, _, u in reversed(recorded_prompts) if role == "actor:B")
    assert "乌桕59" in b_t2_prompt
    assert "白帆34" in b_t2_prompt  # Visible grounding injected!
    # Verify post-wave shared_hearing wrote A's line into B's inbox and B's line into A's inbox!
    st_after_t2 = await load_runtime_state(theater_db_session, sess, main_branch.id)
    assert any(ev["kind"] == "heard_other" and "白帆34" in ev["content"] for ev in st_after_t2["inboxes"]["B"])
    assert any(ev["kind"] == "heard_other" and "乌桕59" in ev["content"] for ev in st_after_t2["inboxes"]["A"])

    # Turn 3: Solo silent action -> ZERO deliveries to actors even when A is present!
    r3 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=main_branch.id,
        player_input="我没开摄像头也没出声，只有我在，自己看见窗外靛蓝色货车。",
        caller=mock_caller,
        consolidate_mode="deferred",
    )
    await theater_db_session.commit()
    assert r3["mode_used"] == "solo_narrator"
    assert r3["speeches"] == []

    # Fork Branch X from Turn 1 (before Turn 2/3!) -> visits 雪松旅社 & sees 溪雨96
    fork_x = await fork_branch(
        theater_db_session,
        session=sess,
        from_turn_id=uuid.UUID(r1["turn_id"]),
        name="雪松旅社支线",
        activate=True,
    )
    await theater_db_session.commit()
    await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=fork_x.id,
        player_input="我去雪松旅社让林晚看溪雨96。",
        caller=mock_caller,
        consolidate_mode="deferred",
    )
    await theater_db_session.commit()

    # Verify Main Branch has ZERO trace of 溪雨96 or 雪松旅社!
    st_main = await load_runtime_state(theater_db_session, sess, main_branch.id)
    main_dump = json.dumps(st_main, ensure_ascii=False, default=str)
    assert "溪雨96" not in main_dump
    assert "雪松旅社" not in main_dump

    # Dynamic 3rd NPC C on Main Branch!
    r4 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=main_branch.id,
        player_input="我叫来门卫老周看银色钥匙。",
        caller=mock_caller,
        consolidate_mode="deferred",
    )
    await theater_db_session.commit()
    assert any(sp["actor_id"] == "C" and "白帆34" in sp["line"] for sp in r4["speeches"])


@pytest.mark.asyncio
async def test_theater_http_api_and_sse_endpoints(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    headers_a, _ = await register_user(client, username="theater_owner")
    headers_b, _ = await register_user(client, username="theater_stranger")

    async def fake_resolve(_main_db: Any, _model_key: str, _user: Any):
        async def _caller(role: str, system: str, user: str, max_tokens: int, temperature: float) -> LlmJsonCallResult:
            if role == "fast_single":
                return LlmJsonCallResult(
                    role=role,
                    result={"place": "黄昏站台", "bg_key": "station", "mood_tone": "warm", "scene": "微风吹过站台。", "line": "车票我看到了。", "expression": "smile", "choices": ["继续聊天"]},
                )
            if role == "director":
                return LlmJsonCallResult(
                    role=role,
                    result={"place": "黄昏站台", "bg_key": "station", "mood_tone": "warm", "scene": "夕阳照亮站台。", "beat_update": None, "choices": ["下一步"]},
                )
            if role.startswith("actor:"):
                return LlmJsonCallResult(role=role, result={"line": "收到你的展示。", "expression": "surprise"})
            return LlmJsonCallResult(role=role, result={"upsert_entities": [], "upsert_beliefs": []})

        return _caller

    from app.modules.theater import router as theater_router_mod

    monkeypatch.setattr(theater_router_mod, "resolve_theater_caller", fake_resolve)

    # 1. Create Theater Session
    create_resp = await client.post(
        "/api/v1/theater/sessions",
        headers=headers_a,
        json={
            "title": "末班车前 · V3",
            "world_public": "黄昏站台，离末班车七分钟。",
            "author_secret": "TOP_SECRET_MUST_NOT_EXPOSE_TO_CLIENT",
            "location": "黄昏站台",
            "actors": [
                {"id": "A", "name": "林晚", "persona": "摄影师", "present": True},
                {"id": "B", "name": "店主", "persona": "夜宵店店主", "present": False},
            ],
            "initial_entities": [
                {"name": "车票", "aliases": ["相邻车票"], "visible": "G102 靠窗相邻票", "location": "玩家手里", "hidden": "背面写着雾桃47"}
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    sess_data = create_resp.json()
    sid = sess_data["id"]
    assert "TOP_SECRET_MUST_NOT_EXPOSE_TO_CLIENT" not in json.dumps(sess_data, ensure_ascii=False)

    # 2. Stranger gets 403
    forbid_resp = await client.get(f"/api/v1/theater/sessions/{sid}", headers=headers_b)
    assert forbid_resp.status_code == 403

    # 3. Execute turn via explicit UI reveal_prop (zero LLM splitter guess!)
    t1_resp = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns",
        headers=headers_a,
        json={
            "content": "你看这张票。",
            "explicit_action": {"type": "reveal_prop", "target_actor_ids": ["A"], "prop_name": "车票"},
            "consolidate_mode": "deferred",
        },
    )
    assert t1_resp.status_code == 200, t1_resp.text
    t1 = t1_resp.json()
    assert t1["mode_used"] == "fast_single"
    assert t1["speeches"][0]["actor_id"] == "A"

    # 4. Execute turn via SSE stream
    sse_resp = await client.post(
        f"/api/v1/theater/sessions/{sid}/turns/stream",
        headers=headers_a,
        json={
            "content": "私信给店主：准备好了。",
            "explicit_action": {"type": "direct_dm", "target_actor_ids": ["B"]},
            "consolidate_mode": "deferred",
        },
    )
    assert sse_resp.status_code == 200
    assert "event: stage_update" in sse_resp.text
    assert "event: speech" in sse_resp.text
    assert "event: turn_done" in sse_resp.text

    # 5. Fork branch & verify /debug/epistemic is BLOCKED (403) for normal players!
    fork_resp = await client.post(
        f"/api/v1/theater/sessions/{sid}/branches",
        headers=headers_a,
        json={"from_turn_id": t1["turn_id"], "name": "分叉测试", "activate": True},
    )
    assert fork_resp.status_code == 201
    dbg_resp = await client.get(f"/api/v1/theater/sessions/{sid}/debug/epistemic", headers=headers_a)
    assert dbg_resp.status_code == 403  # Developer-only tool, never exposed to normal users!

    # Verify forked branch turn list cleanly stops at turn 1 (zero leak of turn 2)
    turns_resp = await client.get(f"/api/v1/theater/sessions/{sid}/turns", headers=headers_a)
    assert turns_resp.status_code == 200
    assert len(turns_resp.json()["items"]) == 1
