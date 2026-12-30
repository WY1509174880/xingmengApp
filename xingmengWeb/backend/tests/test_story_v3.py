"""End-to-end tests for Story Core V3 (4-layer cache stability, Hot/Warm/Cold ST memory tables,
lossless short->long drill-down, zero-regex epistemic isolation, display splicing, and player API).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app.db.base import Base
from app.db.models import Card, StoryBranch, StorySession, StoryTurn
from app.modules.story_v3.composer_v3 import compose_story_v3
from app.modules.story_v3.ledger import (
    apply_wal_epistemic_delta,
    invalidate_story_v3_from_turns,
    retrieve_story_v3_context_bundle,
    run_blind_intent_drafts,
    sync_turn_memory_tables,
)
from app.modules.story_v3.models import StoryV3ActorBelief, StoryV3MemoryRow
from app.modules.story_v3.table_parser import (
    parse_st_memory_tables,
    splice_full_memory_table_for_display,
)
from app.modules.theater.db import TheaterBase
from tests.conftest import register_user


def _make_turn(session_id, branch_id, idx: int, role: str, raw: str, rev: int = 1):
    return NS(
        id=uuid.uuid4(),
        session_id=session_id,
        branch_id=branch_id,
        turn_index=idx,
        revision=rev,
        role=role,
        raw_content=raw,
        narrative_text=raw,
        inspector_json={},
    )


def _make_card(title: str = "青岚镇疑云"):
    return NS(
        id=uuid.uuid4(),
        title=title,
        system_prompt="你是沉浸式悬疑故事叙述者，保持细腻文风与状态栏格式。",
        memory_policy="hybrid_augment",
        regex_mods=(),
        st_prompt={},
        opening_schema_json={},
    )


def _make_wb(title: str, content: str, *, is_constant: bool = False, keywords: list[str] | None = None):
    return NS(
        id=uuid.uuid4(),
        title=title,
        content=content,
        is_enabled=True,
        is_constant=is_constant,
        keywords=keywords or [],
        priority=10,
        st_options=None,
    )


def test_story_v3_tables_isolated_in_theater_db():
    """All 6 `story_v3_*` tables live strictly in `TheaterBase` (`xingmeng_theater_v3`), 0 in `xingmeng_web`."""
    main_tables = set(Base.metadata.tables.keys())
    isolated_tables = set(TheaterBase.metadata.tables.keys())
    expected = {
        "story_v3_memory_rows",
        "story_v3_era_indices",
        "story_v3_turn_epistemics",
        "story_v3_world_ledger",
        "story_v3_actor_beliefs",
        "story_v3_epoch_summaries",
    }
    assert expected <= isolated_tables
    assert not (expected & main_tables)


@pytest.mark.asyncio
async def test_60_turn_st_memory_table_cold_hot_drilldown_and_rollback(theater_db_session):
    """Simulate a 60-turn ST card where every 5 turns folds 5 short-term rows into 1 long-term row (12 LTM total).

    Verifies:
      - Lossless folding preserves original short-term rows (including Turn 3's exact code `A-7391` dropped from LTM summary!)
      - Hot/Warm/Cold keeps prompt memory bounded (`hot <= 6`, Warm Era Index created for cold rows)
      - At Turn 60, asking about Turn 3's safe-box recalls BOTH the cold LTM row AND original Turn 3 short row + anchor!
      - Rewrite/rollback of the last compression turn cleanly un-folds its short-term children!
    """
    sid = uuid.uuid4()
    bid = uuid.uuid4()
    turns = []
    valid_revs: dict[uuid.UUID, int] = {}

    ltm_accum: list[tuple[int, str, str]] = []
    stm_accum: list[tuple[int, str]] = []
    last_fold_turn_id = None

    for t_idx in range(1, 61):
        if t_idx == 3:
            stm_text = "在青岚旅社地下室保险柜里发现刻着编号 A-7391 的铜牌"
        else:
            stm_text = f"第{t_idx}轮在镇上收集常规线索与日常对话"
        stm_accum.append((t_idx, stm_text))

        # Every 5 turns, ST card folds 5 short-term rows into 1 condensed long-term row & clears short-term!
        if t_idx % 5 == 0:
            batch_start = t_idx - 4
            if batch_start == 1:
                # Notice: realistic lossy 5->1 summary drops the exact code `A-7391`!
                ltm_text = "初到青岚旅社调查地下室并发现线索铜牌"
            else:
                ltm_text = f"第{batch_start}-{t_idx}轮镇上常规调查阶段总结"
            ltm_accum.append((len(ltm_accum) + 1, f"第{batch_start}-{t_idx}轮", ltm_text))
            stm_accum = []

        ltm_html = "".join(f"<tr><td>#{seq}</td><td>{rng}</td><td>{txt}</td></tr>" for seq, rng, txt in ltm_accum)
        stm_html = "".join(f"<tr><td>#{i}</td><td>第{ti}轮</td><td>{txt}</td></tr>" for i, (ti, txt) in enumerate(stm_accum, 1))
        raw = (
            f"第{t_idx}轮正文叙述。\n"
            "<details><summary>状态与记忆表</summary>"
            f"<h4>长期记忆</h4><table><tr><th>编号</th><th>轮次</th><th>内容</th></tr>{ltm_html}</table>"
            f"<h4>短期记忆</h4><table><tr><th>编号</th><th>轮次</th><th>内容</th></tr>{stm_html}</table>"
            "</details>"
        )
        turn = _make_turn(sid, bid, t_idx, "assistant", raw)
        turns.append(turn)
        valid_revs[turn.id] = 1
        if t_idx == 60:
            last_fold_turn_id = turn.id

        res = await sync_turn_memory_tables(
            theater_db_session,
            session_id=sid,
            branch_id=bid,
            branch_ids=[bid],
            valid_turn_revs=valid_revs,
            turn_id=turn.id,
            turn_revision=1,
            turn_index=t_idx,
            raw_content=raw,
        )
        if t_idx == 3:
            # WAL records immutable anchor for Turn 3's exact code
            await apply_wal_epistemic_delta(
                theater_db_session,
                session_id=sid,
                branch_id=bid,
                turn_id=turn.id,
                turn_revision=1,
                turn_index=3,
                location_name="青岚旅社地下室",
                present_cast=["林晚"],
                visibility_scope=["public"],
                world_deltas=[
                    {
                        "entity_name": "地下室保险柜",
                        "location": "青岚旅社地下室",
                        "immutable_anchors": [{"fact": "铜牌编号为 A-7391", "first_turn": 3, "knowers": ["public"]}],
                    }
                ],
            )
        if t_idx % 5 == 0:
            assert res["folded_short_count"] >= 4

    await theater_db_session.commit()

    # Query at Turn 60 about Turn 3's forgotten safe-box code!
    bundle = await retrieve_story_v3_context_bundle(
        theater_db_session,
        session_id=sid,
        branch_ids=[bid],
        valid_turn_revs=valid_revs,
        user_input="我记得最早在青岚旅社地下室保险柜里看到过一个铜牌，它的编号是多少？",
        window_first_turn_index=45,
        present_cast=["林晚"],
    )
    assert bundle.total_long_count == 12
    assert bundle.recommend_managed_delta is True
    assert len(bundle.hot_long_rows) == 6  # Strictly O(1) bounded hot window!
    assert len(bundle.warm_eras) >= 1  # Older cold rows rolled into Warm Era Index!
    # Cold LTM #1 AND folded Turn 3 short-term row AND immutable anchor are ALL recovered!
    assert any("青岚旅社" in r.summary_text for r in bundle.jit_cold_rows)
    assert any("A-7391" in r.summary_text for r in bundle.jit_drilldown_short_rows)
    assert any("A-7391" in a["fact"] for a in bundle.jit_world_anchors)

    # Now rewrite/invalidate Turn 60 (the 12th compression turn) -> its folded short rows MUST cleanly unfold!
    inv = await invalidate_story_v3_from_turns(
        theater_db_session,
        session_id=sid,
        branch_id=bid,
        turn_ids=[last_fold_turn_id],
        from_turn_index=60,
    )
    assert inv["rows_deactivated"] >= 1
    assert inv["short_unfolded"] >= 4


@pytest.mark.asyncio
async def test_4_layer_prefix_cache_stability_and_zero_regex_epistemic_isolation(theater_db_session):
    """Verify:
      1. Dynamic keyword worldbook changes NEVER mutate Layer 1 `static_prefix` digest (Prefix Cache intact!).
      2. Worldbook scanner ignores old keywords inside archived memory tables.
      3. Solo scene with `沈墨` physically folds `林晚`'s private turn & blocks `K-8842` from ALL 4 layers (zero regex!).
      4. Multi-actor scene (`林晚` + `沈墨`) flags `multi_actor_secret_risk`, emits Epistemic Boundary Card,
         and supports Blind Intent isolated actor drafts.
    """
    sid = uuid.uuid4()
    bid = uuid.uuid4()
    card = _make_card()
    wb_entries = [
        _make_wb("世界观总纲", "青岚镇终年多雾。", is_constant=True),
        _make_wb("龙渊剑设定", "龙渊剑藏于古井。", keywords=["龙渊剑"]),
        _make_wb("寒冰诀设定", "寒冰诀需在雪夜修炼。", keywords=["寒冰诀"]),
        _make_wb("旧案误触测试", "不应被记忆表里的词误触发。", keywords=["记忆表旧词"]),
    ]

    # Turn 1: public opening (with a memory panel mentioning `记忆表旧词`)
    t1 = _make_turn(
        sid,
        bid,
        1,
        "assistant",
        '雨夜抵达客栈。\n<details><summary>长期记忆</summary><table><tr><td>#1</td><td>第1轮</td><td>记录了记忆表旧词</td></tr></table></details>',
    )
    # Turn 2: private talk with 林晚 (NO regex keywords like "私信/只给" — pure semantic WAL!)
    t2_u = _make_turn(sid, bid, 2, "user", "趁大家去泡茶，我低声问林晚密室的接头暗号。")
    t2_a = _make_turn(
        sid,
        bid,
        3,
        "assistant",
        '林晚压低声音凑近：“接头暗号是 K-8842，千万别让沈墨知道。”\n'
        '<details><summary>短期记忆</summary><table><tr><td>#1</td><td>第3轮</td><td>林晚悄悄告知密室暗号 K-8842</td></tr></table></details>',
    )
    turns = [t1, t2_u, t2_a]
    valid_revs = {t.id: 1 for t in turns}

    for t in (t1, t2_a):
        await sync_turn_memory_tables(
            theater_db_session,
            session_id=sid,
            branch_id=bid,
            branch_ids=[bid],
            valid_turn_revs=valid_revs,
            turn_id=t.id,
            turn_revision=1,
            turn_index=t.turn_index,
            raw_content=t.raw_content,
        )

    # Semantic WAL marks turns 2 & 3 as private to [player, 林晚] and records immutable secret K-8842
    for pt in (t2_u, t2_a):
        await apply_wal_epistemic_delta(
            theater_db_session,
            session_id=sid,
            branch_id=bid,
            turn_id=pt.id,
            turn_revision=1,
            turn_index=pt.turn_index,
            location_name="茶室角落",
            present_cast=["林晚"],
            visibility_scope=["player", "林晚"],
            private_placeholder="玩家与林晚私下交谈",
            world_deltas=[
                {
                    "entity_name": "密室暗号",
                    "immutable_anchors": [{"fact": "接头暗号为 K-8842", "first_turn": 3, "knowers": ["player", "林晚"]}],
                }
            ],
            actor_deltas=[
                {
                    "actor_name": "林晚",
                    "known_facts": ["告知玩家接头暗号 K-8842"],
                    "first_record": {"密室暗号": "K-8842"},
                },
                {
                    "actor_name": "沈墨",
                    "known_facts": ["在客厅倒茶"],
                },
            ],
        )
    await theater_db_session.commit()

    # Check 1: Prefix Cache Stability across different Dynamic Worldbook hits!
    b_a = await retrieve_story_v3_context_bundle(
        theater_db_session,
        session_id=sid,
        branch_ids=[bid],
        valid_turn_revs=valid_revs,
        user_input="我打听龙渊剑的下落。",
        present_cast=["沈墨"],
    )
    c1 = compose_story_v3(
        card=card,
        worldbook_entries=wb_entries,
        turn_chain=turns,
        user_input="我打听龙渊剑的下落。",
        v3_bundle=b_a,
        present_cast=["沈墨"],
    )
    c2 = compose_story_v3(
        card=card,
        worldbook_entries=wb_entries,
        turn_chain=turns,
        user_input="我打听寒冰诀的下落。",
        v3_bundle=b_a,
        present_cast=["沈墨"],
    )
    # Layer 1 static_prefix MUST have the exact same digest even when dynamic worldbook changed!
    assert c1.memory_trace["story_v3"]["static_prefix_digest"] == c2.memory_trace["story_v3"]["static_prefix_digest"]
    assert "龙渊剑设定" in c1.triggered_worldbook_titles
    assert "寒冰诀设定" in c2.triggered_worldbook_titles
    # Memory-table keyword MUST NOT false-trigger Worldbook!
    assert "旧案误触测试" not in c1.triggered_worldbook_titles

    # Check 2: Solo scene with 沈墨 -> K-8842 is COMPLETELY ABSENT from EVERY message sent to LLM!
    c_solo = compose_story_v3(
        card=card,
        worldbook_entries=wb_entries,
        turn_chain=turns,
        user_input="沈墨，你刚才听见密室暗号了吗？",
        v3_bundle=b_a,
        present_cast=["沈墨"],
    )
    assert c_solo.memory_trace["story_v3"]["folded_private_turns"] == 2
    full_prompt_text = "\n".join(m["content"] for m in c_solo.messages)
    assert "K-8842" not in full_prompt_text
    assert "沈墨不在场，不知其内容" in full_prompt_text

    # Check 3: Multi-actor scene [林晚, 沈墨] -> Epistemic Boundary Card + Blind Intent Drafts!
    b_multi = await retrieve_story_v3_context_bundle(
        theater_db_session,
        session_id=sid,
        branch_ids=[bid],
        valid_turn_revs=valid_revs,
        user_input="我当着林晚和沈墨的面提起密室。",
        present_cast=["林晚", "沈墨"],
    )
    assert b_multi.multi_actor_secret_risk is True
    assert "沈墨" in b_multi.secret_relevant_actors
    assert "明确不知晓" in b_multi.epistemic_boundary_card
    assert "K-8842" in b_multi.epistemic_boundary_card

    belief_rows = (
        await theater_db_session.scalars(
            select(StoryV3ActorBelief).where(StoryV3ActorBelief.session_id == sid)
        )
    ).all()
    belief_map = {a.actor_name: a for a in belief_rows}
    seen_prompts: dict[str, str] = {}

    async def fake_blind_caller(actor_name: str, msgs: list[dict[str, str]]) -> str:
        seen_prompts[actor_name] = "\n".join(m["content"] for m in msgs)
        return f"{actor_name}的独立反应草案"

    drafts = await run_blind_intent_drafts(
        actors=["林晚", "沈墨"],
        actor_beliefs=belief_map,
        public_context="客厅里雾气渐浓。",
        user_input="我提起密室。",
        caller=fake_blind_caller,
    )
    assert "K-8842" in seen_prompts["林晚"]
    assert "K-8842" not in seen_prompts["沈墨"]
    assert set(drafts.keys()) == {"林晚", "沈墨"}


def test_incremental_managed_delta_parser_and_display_splicer():
    """Verify `<xm_memory_delta>` parsing and deterministic full-table display splicing with `[本轮新增]` badge."""
    raw_delta = (
        "林晚轻轻合上笔记本，窗外雨势渐小。\n\n"
        "<xm_memory_delta>\n"
        "[短期] 第16轮：在阁楼找到半张泛黄船票\n"
        "</xm_memory_delta>"
    )
    parsed = parse_st_memory_tables(raw_delta)
    assert parsed.is_incremental_delta is True
    assert len(parsed.short_rows) == 1
    assert "半张泛黄船票" in parsed.short_rows[0].summary_text

    spliced = splice_full_memory_table_for_display(
        raw_delta,
        all_long_rows=[
            {"id": "l1", "seq_no": 1, "turn_range": "第1-5轮", "summary_text": "初到青岚镇"},
            {"id": "l2", "seq_no": 2, "turn_range": "第6-10轮", "summary_text": "探查旧码头"},
        ],
        active_short_rows=[
            {"id": "s_new", "seq_no": 1, "turn_range": "第16轮", "summary_text": "在阁楼找到半张泛黄船票"},
        ],
        new_row_ids={"s_new"},
    )
    assert "<xm_memory_delta>" not in spliced
    assert "初到青岚镇" in spliced
    assert "探查旧码头" in spliced
    assert "半张泛黄船票" in spliced
    assert "[本轮新增]" in spliced


@pytest.mark.asyncio
async def test_player_memory_table_api_inspection_edit_delete_and_authz(client, db_session, theater_db_session):
    """Test player-facing `/api/v1/story-v3/sessions/{sid}/memory-table` CRUD, drill-down, and ownership check."""
    from app.db.models import User

    owner_hdr, _ = await register_user(client, username="story_v3_owner")
    other_hdr, _ = await register_user(client, username="story_v3_stranger")
    owner_row = await db_session.scalar(select(User).where(User.username == "story_v3_owner"))
    assert owner_row is not None
    owner_uid = owner_row.id

    card = Card(
        author_id=owner_uid,
        title="记忆表测试卡",
        slug=f"mem-test-{uuid.uuid4().hex[:8]}",
        summary="测试",
        system_prompt="测试角色",
        first_message="开场白",
    )
    db_session.add(card)
    await db_session.flush()

    sess = StorySession(user_id=owner_uid, card_id=card.id, title="测试存档")
    db_session.add(sess)
    await db_session.flush()

    branch = StoryBranch(session_id=sess.id, name="主线", turn_count=2)
    db_session.add(branch)
    await db_session.flush()

    t1 = StoryTurn(
        session_id=sess.id,
        branch_id=branch.id,
        turn_index=1,
        role="assistant",
        raw_content="第1轮正文",
        narrative_text="第1轮正文",
    )
    db_session.add(t1)
    await db_session.flush()

    t2 = StoryTurn(
        session_id=sess.id,
        branch_id=branch.id,
        parent_turn_id=t1.id,
        turn_index=2,
        role="assistant",
        raw_content="第2轮正文",
        narrative_text="第2轮正文",
    )
    db_session.add(t2)
    await db_session.flush()
    branch.head_turn_id = t2.id
    sess.active_branch_id = branch.id
    await db_session.commit()

    # Seed 1 long-term row + 1 folded short-term drill-down child in isolated `xingmeng_theater_v3`
    ltm = StoryV3MemoryRow(
        session_id=sess.id,
        branch_id=branch.id,
        source_turn_id=t2.id,
        source_turn_revision=1,
        source_turn_index=2,
        tier="long",
        seq_no=1,
        table_name="长期记忆",
        turn_range="第1-2轮",
        summary_text="在港口接头成功",
        is_active=True,
    )
    theater_db_session.add(ltm)
    await theater_db_session.flush()

    stm_child = StoryV3MemoryRow(
        session_id=sess.id,
        branch_id=branch.id,
        source_turn_id=t1.id,
        source_turn_revision=1,
        source_turn_index=1,
        tier="short",
        seq_no=1,
        table_name="短期记忆",
        turn_range="第1轮",
        summary_text="码头3号仓库暗号为蓝鲸",
        folded_into_row_id=ltm.id,
        is_active=True,
    )
    theater_db_session.add(stm_child)
    await theater_db_session.commit()

    # Stranger gets 403
    forb = await client.get(f"/api/v1/story-v3/sessions/{sess.id}/memory-table", headers=other_hdr)
    assert forb.status_code == 403

    # Owner gets full table + lossless drill-down short rows
    get_resp = await client.get(f"/api/v1/story-v3/sessions/{sess.id}/memory-table", headers=owner_hdr)
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["total_long_count"] == 1
    assert body["long_rows"][0]["summary_text"] == "在港口接头成功"
    assert len(body["long_rows"][0]["drill_down_short_rows"]) == 1
    assert "蓝鲸" in body["long_rows"][0]["drill_down_short_rows"][0]["summary_text"]

    # Owner directly edits mistaken row -> `user_edited=True`
    patch_resp = await client.patch(
        f"/api/v1/story-v3/sessions/{sess.id}/memory-rows/{ltm.id}",
        headers=owner_hdr,
        json={"summary_text": "在3号仓库港口接头成功"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["user_edited"] is True
    assert patch_resp.json()["summary_text"] == "在3号仓库港口接头成功"

    # Owner manually adds a new short-term row, then deletes it
    add_resp = await client.post(
        f"/api/v1/story-v3/sessions/{sess.id}/memory-rows",
        headers=owner_hdr,
        json={"tier": "short", "summary_text": "玩家手动补充的关键线索"},
    )
    assert add_resp.status_code == 201
    new_id = add_resp.json()["id"]

    del_resp = await client.delete(
        f"/api/v1/story-v3/sessions/{sess.id}/memory-rows/{new_id}",
        headers=owner_hdr,
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True


@pytest.mark.asyncio
async def test_story_v3_end_to_end_streaming_wal_managed_delta_and_rewrite(
    client, db_session, theater_db_session, monkeypatch
):
    """Full HTTP/SSE integration test for Story Core V3:
      - `POST /api/v1/sessions` with `core_v3_trial=True`
      - `POST /api/v1/sessions/{sid}/chat/stream` (`core_protocol=4`)
      - Async WAL extraction -> zero-regex private turn folding on next solo turn
      - `PATCH /api/v1/story-v3/sessions/{sid}/settings` (`managed_memory_delta=True`)
      - 1-line `<xm_memory_delta>` -> full spliced HTML display table with `[本轮新增]`
      - `POST /api/v1/sessions/{sid}/turns/{tid}/rewrite/stream` -> invalidates old row cleanly!
    """
    import json
    from app.db.models import User
    from app.modules.ai.providers import LlmStreamEvent, LlmUsage, provider_registry
    from app.modules.story_v3.wal_worker import run_story_v3_wal_extraction

    owner_hdr, _ = await register_user(client, username="story_v3_stream_user")
    owner_row = await db_session.scalar(select(User).where(User.username == "story_v3_stream_user"))
    assert owner_row is not None

    card = Card(
        author_id=owner_row.id,
        title="雨夜孤岛",
        slug=f"v3-stream-{uuid.uuid4().hex[:8]}",
        summary="悬疑测试卡",
        system_prompt="你是悬疑故事叙述者。",
        first_message=(
            "渡轮停靠在青岚岛码头。\n"
            "<details><summary>记忆表</summary>"
            "<h4>长期记忆</h4><table><tr><th>编号</th><th>轮次</th><th>内容</th></tr>"
            "<tr><td>#1</td><td>开局</td><td>乘渡轮抵达青岚岛码头</td></tr></table>"
            "</details>"
        ),
    )
    db_session.add(card)
    await db_session.commit()

    # Create Story V3 session (opening memory table auto-synced into `xingmeng_theater_v3`)
    sess_resp = await client.post(
        "/api/v1/sessions",
        headers=owner_hdr,
        json={"card_id": str(card.id), "core_v3_trial": True},
    )
    assert sess_resp.status_code == 201, sess_resp.text
    sdata = sess_resp.json()
    assert sdata["core_v3_trial"] is True
    assert sdata["managed_memory_delta"] is False
    sid = sdata["id"]
    bid = sdata["active_branch_id"]

    # Wrong protocol gets 409
    bad_proto = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=owner_hdr,
        json={"core_protocol": 1, "content": "测试协议校验"},
    )
    assert bad_proto.status_code == 409

    # Mock streaming adapter to capture exact prompts & return scripted replies
    adapter = provider_registry.get("mock")
    captured_prompts: list[list[dict[str, str]]] = []
    scripted_replies = [
        (
            "林晚趁四下无人低声说：“暗门密码是 X-9901，千万别告诉沈墨。”\n"
            "<details><summary>记忆表</summary><h4>短期记忆</h4>"
            "<table><tr><th>编号</th><th>轮次</th><th>内容</th></tr>"
            "<tr><td>#1</td><td>第3轮</td><td>林晚私下告知暗门密码 X-9901</td></tr></table></details>"
        ),
        "沈墨抬头看了一眼窗外的雨：“我一直在客厅泡茶，没听说过什么密码。”",
        "沈墨将一枚旧铜铃放到桌上。\n<xm_memory_delta>\n[短期] 沈墨递来一枚旧铜铃\n</xm_memory_delta>",
        "沈墨改成递来一张泛黄车票。\n<xm_memory_delta>\n[短期] 沈墨递来一张泛黄车票\n</xm_memory_delta>",
    ]

    async def fake_stream(cfg, messages, **kwargs):
        captured_prompts.append(messages)
        reply = scripted_replies.pop(0)
        yield LlmStreamEvent(kind="text_delta", text=reply)
        yield LlmStreamEvent(kind="usage", usage=LlmUsage(input_tokens=120, output_tokens=40))

    monkeypatch.setattr(adapter, "stream_chat", fake_stream)

    def _parse_turn_done(sse_text: str) -> dict:
        blocks = sse_text.split("\n\n")
        for blk in blocks:
            if "event: turn_done" in blk:
                for ln in blk.splitlines():
                    if ln.startswith("data: "):
                        return json.loads(ln[6:])
        raise AssertionError(f"turn_done not found in SSE: {sse_text[:400]}")

    # Turn 1: private talk with 林晚
    r1 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=owner_hdr,
        json={"core_protocol": 4, "content": "趁沈墨不在，我问林晚暗门密码。", "present_cast": ["林晚"]},
    )
    assert r1.status_code == 200
    td1 = _parse_turn_done(r1.text)
    assert td1["story_v3"]["synced"] is True
    t1_id = uuid.UUID(td1["turn_id"])

    # Run sidecar WAL extraction (marks Turn 1 as private to [player, 林晚] with immutable secret X-9901)
    async def fake_wal(u_txt: str, a_txt: str) -> dict:
        return {
            "location_name": "走廊拐角",
            "present_cast": ["林晚"],
            "visibility_scope": ["player", "林晚"],
            "private_placeholder": "玩家与林晚私下交谈",
            "world_deltas": [
                {
                    "entity_name": "暗门密码",
                    "immutable_anchors": [{"fact": "暗门密码为 X-9901", "knowers": ["player", "林晚"]}],
                }
            ],
            "actor_deltas": [
                {"actor_name": "林晚", "known_facts": ["告知玩家暗门密码 X-9901"], "first_record": {"暗门密码": "X-9901"}}
            ],
        }

    wal_res = await run_story_v3_wal_extraction(
        db_session,
        theater_db_session,
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        turn_id=t1_id,
        expected_revision=1,
        extractor=fake_wal,
    )
    assert wal_res["status"] == "ok"

    # Turn 2: solo scene with 沈墨 -> X-9901 MUST NOT appear anywhere in prompt sent to LLM!
    r2 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=owner_hdr,
        json={"core_protocol": 4, "content": "沈墨，你知道暗门密码吗？", "present_cast": ["沈墨"]},
    )
    assert r2.status_code == 200
    _parse_turn_done(r2.text)
    prompt_to_shenmo = "\n".join(m["content"] for m in captured_prompts[-1])
    assert "X-9901" not in prompt_to_shenmo
    assert "沈墨不在场，不知其内容" in prompt_to_shenmo

    # Toggle Incremental Managed Memory Delta Mode ON!
    tog = await client.patch(
        f"/api/v1/story-v3/sessions/{sid}/settings",
        headers=owner_hdr,
        json={"managed_memory_delta": True},
    )
    assert tog.status_code == 200 and tog.json()["managed_memory_delta"] is True

    # Turn 3: AI outputs only 1-line `<xm_memory_delta>` -> server splices full table into display raw_content!
    r3 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=owner_hdr,
        json={"core_protocol": 4, "content": "我问沈墨带了什么物件。", "present_cast": ["沈墨"]},
    )
    assert r3.status_code == 200
    td3 = _parse_turn_done(r3.text)
    assert td3["story_v3"]["managed_memory_delta"] is True
    assert "<xm_memory_delta>" not in td3["raw_content"]
    assert "乘渡轮抵达青岚岛码头" in td3["raw_content"]  # Historical LTM #1 spliced back for player!
    assert "沈墨递来一枚旧铜铃" in td3["raw_content"]
    assert "[本轮新增]" in td3["raw_content"]
    t3_id = td3["turn_id"]

    # Rewrite Turn 3 -> old "旧铜铃" row is invalidated, new "泛黄车票" row replaces it!
    rw = await client.post(
        f"/api/v1/sessions/{sid}/turns/{t3_id}/rewrite/stream",
        headers=owner_hdr,
        json={"core_protocol": 4, "instruction": "改成递车票"},
    )
    assert rw.status_code == 200
    td_rw = _parse_turn_done(rw.text)
    assert "沈墨递来一张泛黄车票" in td_rw["raw_content"]
    assert "沈墨递来一枚旧铜铃" not in td_rw["raw_content"]

    mem_resp = await client.get(f"/api/v1/story-v3/sessions/{sid}/memory-table", headers=owner_hdr)
    assert mem_resp.status_code == 200
    short_texts = [r["summary_text"] for r in mem_resp.json()["active_short_rows"]]
    assert any("泛黄车票" in txt for txt in short_texts)
    assert not any("旧铜铃" in txt for txt in short_texts)

