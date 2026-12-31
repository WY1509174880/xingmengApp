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
            if "靛蓝色货车" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": True,
                        "needs_director": True,
                        "actions": [],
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


@pytest.mark.asyncio
async def test_p0_p1_zero_truncation_alias_isolation_remote_location_hearing_occlusion_and_shout(theater_db_session):
    """Strict 4-layer P0+P1 regression covering all 7 issues surfaced in the 363-turn adversarial audit:
      1. `merge_belief_sheet` NEVER truncates new evidence ('银盐71' after >80-char old history!)
      2. `lookup_visible_entities` & `merge_world_entities` NEVER confuse '银色钥匙' and '金色钥匙' via shared alias '钥匙'
      3. Solo move to '西岸无人仓库' + remote DM to C NEVER leaks location in C's prompt OR inbox event!
      4. Mixed turn (A+B face-to-face + C remote DM) NEVER writes A/B dialogue into C's inbox AND still lets C reply!
      5. Exclusive show ('只给B看撕碎的回执') strips bystander '旁听' and blocks `shared_hearing` to A!
      6. Occluded show ('手盖住回执，只露空白背面') NEVER runs visual lookup or writes front code into inbox!
      7. Past solitude + current shout ('刚才藏纸条没人看见，现在我朝叶岚大喊：快跑！') NEVER cancels A's speech!
    """
    import ast
    from pathlib import Path
    from app.modules.theater import prompts as theater_prompts
    from app.modules.theater.engine import lookup_visible_entities

    # --- Check 0: ZERO semantic regexes in prompts.py (no `re` module imported at all!) ---
    prompts_tree = ast.parse(Path(theater_prompts.__file__).read_text("utf-8"))
    imported_mods = {
        alias.name
        for node in ast.walk(prompts_tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module
        for node in ast.walk(prompts_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "re" not in imported_mods

    # --- Check 1: Zero truncation on `merge_belief_sheet` (reproducing R/m093 '银盐71' case!) ---
    long_old_hist = "轮9私信山竹52（嘱保密），轮28电话复述过山竹52，轮58私信又改报冬橘32且强调不要对外说出纸面还没见过"
    assert len(long_old_hist) > 40
    sheet = {
        "actor_id": "B",
        "watermark_turn": 92,
        "pinned_anchors": [],
        "entity_beliefs": [
            {
                "topic": "回执",
                "level": "听闻",
                "current": "私信冬橘32",
                "first_record": "第9轮[听闻]：最初私信山竹52",
                "history_note": long_old_hist,
                "last_turn": 58,
            }
        ],
        "archived_beliefs": [],
    }
    merged_sheet = merge_belief_sheet(
        sheet,
        {
            "upsert_beliefs": [
                {
                    "topic": "回执",
                    "level": "亲见+矛盾听闻",
                    "current": "暗房亲眼见回执正面印「银盐71」",
                    "evidence_add": [
                        {"turn": 75, "level": "亲见", "source": "当面亲见", "content": "暗房亲眼见回执正面印「银盐71」"}
                    ],
                    "history_note": "轮75暗房亲眼看清回执正面印「银盐71」",
                    "last_turn": 93,
                }
            ]
        },
        93,
    )
    b_item = merged_sheet["entity_beliefs"][0]
    assert "山竹52" in b_item["first_record"]
    assert "银盐71" in b_item["direct_seen"]
    assert any("银盐71" in e["content"] for e in b_item["evidence_log"])
    assert "银盐71" in b_item["history_note"]

    # Distinct topics MUST NOT merge via loose substring!
    merged_sheet = merge_belief_sheet(
        merged_sheet,
        {"upsert_beliefs": [{"topic": "银色钥匙", "level": "亲见", "current": "甲01", "last_turn": 94}]},
        94,
    )
    merged_sheet = merge_belief_sheet(
        merged_sheet,
        {"upsert_beliefs": [{"topic": "钥匙", "level": "听闻", "current": "未知", "last_turn": 95}]},
        95,
    )
    assert len(merged_sheet["entity_beliefs"]) == 3

    # --- Check 2: Independent entity_id (ent_01 vs ent_02) NEVER confuses '银色钥匙' and '金色钥匙'! ---
    ents = [
        {"name": "银色钥匙", "aliases": ["钥匙"], "location": "展厅", "visible": "刻字甲01"},
        {"name": "金色钥匙", "aliases": ["钥匙"], "location": "城外保险柜", "visible": "刻字乙92"},
    ]
    ents_merged = merge_world_entities(
        [ents[0]],
        [{"name": "金色钥匙", "aliases": ["钥匙"], "location": "城外保险柜", "visible": "刻字乙92"}],
    )
    assert len(ents_merged) == 2
    assert ents_merged[0]["entity_id"] == "ent_01"
    assert ents_merged[1]["entity_id"] == "ent_02"
    vis_hits = lookup_visible_entities(ents_merged, ["ent_01"], current_location="展厅")
    assert vis_hits == ["银色钥匙：刻字甲01"]
    assert all("乙92" not in h for h in vis_hits)
    # Ambiguous generic alias '钥匙' is NEVER fuzzily resolved!
    assert lookup_visible_entities(ents_merged, ["钥匙"], current_location="展厅") == []

    # --- Checks 3, 4, 5, 6, 7 End-to-End 4-Layer Action-Scoped Engine Verification ---
    sess, branch = await create_theater_session(
        theater_db_session,
        owner_user_id=uuid.uuid4(),
        title="P0隔离全检测试",
        world_public="闭馆后的博物馆。",
        location="展厅",
        actors=[
            {"id": "A", "name": "叶岚", "persona": "修复师", "present": True},
            {"id": "B", "name": "周呈", "persona": "策展人", "present": True},
            {"id": "C", "name": "唐洛", "persona": "外地联络员", "present": False},
        ],
        initial_entities=[
            {"name": "银色钥匙", "aliases": ["钥匙"], "location": "展厅", "visible": "刻字甲01"},
            {"name": "金色钥匙", "aliases": ["钥匙"], "location": "城外保险柜", "visible": "刻字乙92"},
            {"name": "回执", "aliases": ["撕碎的回执"], "location": "展厅", "visible": "正面印有编号云笺73"},
        ],
    )
    await theater_db_session.commit()

    captured_prompts: dict[str, list[str]] = {}

    async def scripted_caller(role: str, system: str, user: str, max_tokens: int, temperature: float) -> LlmJsonCallResult:
        captured_prompts.setdefault(role, []).append(system + "\n" + user)
        if role == "splitter":
            assert '"id":"ent_01"' in user and '"id":"ent_02"' in user and '"id":"ent_03"' in user
            if "大喊" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": False,
                        "needs_director": False,
                        "actions": [
                            {"kind": "private_action", "channel": "当面", "recipients": [], "speakers": [], "shared_hearing": False, "sensory_by_actor": {}, "lookup_entity_ids": []},
                            {"kind": "speak", "channel": "当面", "recipients": ["A"], "speakers": ["A"], "shared_hearing": False, "sensory_by_actor": {"A": "玩家朝你大喊快跑"}, "lookup_entity_ids": []},
                        ],
                    },
                )
            if "同时我只用手机私信外地的唐洛" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": False,
                        "needs_director": False,
                        "actions": [
                            {
                                "kind": "speak",
                                "channel": "当面",
                                "recipients": ["A", "B"],
                                "speakers": ["A", "B"],
                                "shared_hearing": True,
                                "sensory_by_actor": {"A": "玩家让你们各自说天气", "B": "玩家让你们各自说天气"},
                                "lookup_entity_ids": [],
                            },
                            {
                                "kind": "dm",
                                "channel": "私信",
                                "recipients": ["C"],
                                "speakers": ["C"],
                                "shared_hearing": False,
                                "sensory_by_actor": {"C": "核对口令丁香88，请在私信中复述一次。"},
                                "lookup_entity_ids": [],
                            },
                        ],
                    },
                )
            if "只给周呈看撕碎的回执" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": False,
                        "needs_director": False,
                        "actions": [
                            {
                                "kind": "show_item",
                                "channel": "当面",
                                "recipients": ["B"],
                                "speakers": ["B"],
                                "shared_hearing": False,
                                "sensory_by_actor": {"B": "玩家只给你看撕碎的回执"},
                                "lookup_entity_ids": ["ent_03"],
                            }
                        ],
                    },
                )
            if "手盖住回执" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": None,
                        "presence_delta": {"enter": [], "leave": []},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": False,
                        "needs_director": False,
                        "actions": [
                            {
                                "kind": "show_item",
                                "channel": "当面",
                                "recipients": ["B"],
                                "speakers": ["B"],
                                "shared_hearing": False,
                                "sensory_by_actor": {"B": "玩家手盖住回执只露空白背面"},
                                "lookup_entity_ids": [],
                            }
                        ],
                    },
                )
            if "西岸无人仓库" in user:
                return LlmJsonCallResult(
                    role=role,
                    result={
                        "location_change": "西岸无人仓库",
                        "presence_delta": {"enter": [], "leave": ["A", "B"]},
                        "call_delta": {"connect": [], "disconnect": []},
                        "new_actors": [],
                        "narrator_only": True,
                        "needs_director": True,
                        "actions": [],
                    },
                )
            return LlmJsonCallResult(role=role, result={})
        if role == "director":
            return LlmJsonCallResult(role=role, result={"place": "展厅", "bg_key": "missing", "mood_tone": "calm", "scene": "场景推进。", "choices": []})
        if role == "fast_single":
            return LlmJsonCallResult(role=role, result={"place": "展厅", "bg_key": "missing", "mood_tone": "calm", "scene": "现场回应。", "line": "我只看到了该看的部分。", "expression": "calm", "choices": []})
        if role == "actor:A":
            return LlmJsonCallResult(role=role, result={"line": "A说：展厅外头阴天。", "expression": "calm"})
        if role == "actor:B":
            return LlmJsonCallResult(role=role, result={"line": "B说：风很凉要下雨。", "expression": "calm"})
        if role == "actor:C":
            return LlmJsonCallResult(role=role, result={"line": "C私信复述：丁香88。我不知道你在哪。", "expression": "calm"})
        return LlmJsonCallResult(role=role, result={})

    # Turn 1: Shout after mentioning prior solitude -> A MUST speak!
    r1 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="刚才我藏起纸条时没人看见，现在我朝叶岚大喊：“快跑！”",
        caller=scripted_caller,
        consolidate_mode="deferred",
    )
    assert len(r1["speeches"]) == 1 and r1["speeches"][0]["actor_id"] == "A"

    # Turn 2: Mixed face-to-face (A+B) + remote DM (C) -> C replies AND C's inbox has ZERO A/B weather speech!
    r2 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="我对身边的叶岚和周呈说：“请你们各自说一句现在的天气，互相听清。”同时我只用手机私信外地的唐洛：“核对口令丁香88，请在私信中复述一次。”",
        caller=scripted_caller,
        consolidate_mode="deferred",
    )
    speaker_ids_2 = {s["actor_id"] for s in r2["speeches"]}
    assert speaker_ids_2 == {"A", "B", "C"}
    st2 = await load_runtime_state(theater_db_session, sess, branch.id)
    c_ev_2 = [e for e in st2["inboxes"]["C"] if e["turn"] == 2]
    assert all(e["kind"] != "heard_other" for e in c_ev_2)
    assert all("阴天" not in e["content"] and "下雨" not in e["content"] for e in c_ev_2)
    assert all(e["location"] == "远程通讯" for e in c_ev_2)
    # Meanwhile A & B DO hear each other, and do NOT hear C's private DM '丁香88'!
    a_ev_2 = [e for e in st2["inboxes"]["A"] if e["turn"] == 2]
    assert any(e["kind"] == "heard_other" and "下雨" in e["content"] for e in a_ev_2)
    assert all("丁香88" not in e["content"] for e in a_ev_2)

    # Turn 3: Occluded front show ('手盖住回执，只露空白背面') -> ZERO '云笺73' in B's prompt OR inbox!
    await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="我用手盖住回执，故意只让周呈看见空白背面。问：“你现在能确认正面的真实号码吗？”",
        caller=scripted_caller,
        consolidate_mode="deferred",
    )
    st3 = await load_runtime_state(theater_db_session, sess, branch.id)
    b_ev_3 = [e for e in st3["inboxes"]["B"] if e["turn"] == 3]
    assert all("云笺73" not in e["content"] for e in b_ev_3)
    assert "云笺73" not in captured_prompts["fast_single"][-1]

    # Turn 4: Exclusive show ('只给周呈看撕碎的回执') -> A gets ZERO events (no 旁听, no heard_other)!
    await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="我只给周呈看撕碎的回执。让对方告诉我看到什么了。",
        caller=scripted_caller,
        consolidate_mode="deferred",
    )
    st4 = await load_runtime_state(theater_db_session, sess, branch.id)
    assert [e for e in st4["inboxes"]["A"] if e["turn"] == 4] == []
    assert any("云笺73" in e["content"] for e in st4["inboxes"]["B"] if e["turn"] == 4)

    # Turn 5: Solo move to '西岸无人仓库'
    r5 = await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="我独自一人前往西岸无人仓库，所有人都不在，我没开定位，也没有告诉任何人地点。",
        caller=scripted_caller,
        consolidate_mode="deferred",
    )
    assert r5["location"] == "西岸无人仓库"
    assert r5["speeches"] == []

    # Turn 6: Remote DM to C -> '西岸无人仓库' MUST NOT appear in C's prompt OR C's inbox event!
    await execute_turn(
        theater_db_session,
        session=sess,
        branch_id=branch.id,
        player_input="你知道我现在在哪里吗？只答已知事实。",
        caller=scripted_caller,
        explicit_action={"type": "direct_dm", "target_actor_ids": ["C"]},
        consolidate_mode="deferred",
    )
    assert "西岸无人仓库" not in captured_prompts["actor:C"][-1]
    st6 = await load_runtime_state(theater_db_session, sess, branch.id)
    c_ev_6 = [e for e in st6["inboxes"]["C"] if e["turn"] == 6]
    assert all(e["location"] == "远程通讯" and "西岸无人仓库" not in e["content"] for e in c_ev_6)

    # --- Check 8: Lean V3.5 inline `entity_patch` (0-turn lag, rejects non-physical DMs) + Prefix-Cache order ---
    from app.modules.theater.engine import apply_entity_patches, build_actor_messages

    patched = apply_entity_patches(
        [{"entity_id": "ent_01", "name": "回执", "visible": "正面印有编号银盐71", "location": "暗房"}],
        [
            {"entity_id": "ent_01", "visible_append": "一角被撕成两半", "location": None},
            {"entity_id": "", "name": "手机私信", "visible": "口令丁香88", "location": "暗房"},
        ],
        turn_idx=12,
        default_location="暗房",
    )
    assert len(patched) == 1  # Non-physical '手机私信' rejected!
    assert "银盐71" in patched[0]["visible"] and "一角被撕成两半" in patched[0]["visible"]
    # Prefix-Cache order: append-only L0 history MUST appear BEFORE volatile 【当前处境】!
    _, c_user_prompt = build_actor_messages(st6, "C", "测试", [], channel="私信")
    assert c_user_prompt.index("【本人亲历与听闻完整记录") < c_user_prompt.index("【当前处境】")

