from __future__ import annotations

import json
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Card, MemoryFact, MemorySummary, StoryTurn
from app.modules.ai.composer import compose_prompt
from app.modules.ai.providers import ProviderConfig
from app.modules.memory.engine import BranchMemoryBundle, apply_async_extraction_if_current
from app.modules.memory.parser import merge_state_slots
from app.modules.preflight.engine import run_preflight
from tests.conftest import register_user


def _parse_sse(body: str) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    cur = ""
    for line in body.splitlines():
        if line.startswith("event: "):
            cur = line[7:].strip()
        elif line.startswith("data: "):
            out[cur] = json.loads(line[6:])
    return out


def test_three_tier_memory_policy_keeps_latest_st_tables_and_strips_old() -> None:
    """Mature ST card (native_card_first) keeps latest 2 full tables & strips older expired tables."""
    turns = [
        StoryTurn(
            id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            branch_id=uuid.uuid4(),
            turn_index=1,
            role="assistant",
            raw_content="第一轮正文。<details>OLD_TABLE_T1</details>",
            narrative_text="第一轮正文。",
        ),
        StoryTurn(
            id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            branch_id=uuid.uuid4(),
            turn_index=2,
            role="assistant",
            raw_content="第二轮正文。<details>TABLE_T2</details>",
            narrative_text="第二轮正文。",
        ),
        StoryTurn(
            id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            branch_id=uuid.uuid4(),
            turn_index=3,
            role="assistant",
            raw_content="第三轮正文。<details>LATEST_TABLE_T3</details>",
            narrative_text="第三轮正文。",
        ),
    ]

    # 1. native_card_first: strip T1 old table, KEEP T2 & T3 latest full tables
    card_st = Card(
        id=uuid.uuid4(),
        author_id=uuid.uuid4(),
        slug="st-1",
        title="修仙RPG",
        system_prompt="sys",
        memory_policy="native_card_first",
    )
    res_st = compose_prompt(
        card=card_st,
        worldbook_entries=[],
        memory=BranchMemoryBundle(),
        turn_chain=turns,
        user_input="继续",
    )
    blob_st = "\n".join(m["content"] for m in res_st.messages)
    assert "OLD_TABLE_T1" not in blob_st
    assert "TABLE_T2" in blob_st
    assert "LATEST_TABLE_T3" in blob_st

    # 2. hybrid_augment: strip T1 & T2, KEEP latest T3 as format reference
    card_hyb = Card(
        id=uuid.uuid4(),
        author_id=uuid.uuid4(),
        slug="st-2",
        title="普通ST",
        system_prompt="sys",
        memory_policy="hybrid_augment",
    )
    res_hyb = compose_prompt(
        card=card_hyb,
        worldbook_entries=[],
        memory=BranchMemoryBundle(),
        turn_chain=turns,
        user_input="继续",
    )
    blob_hyb = "\n".join(m["content"] for m in res_hyb.messages)
    assert "OLD_TABLE_T1" not in blob_hyb
    assert "TABLE_T2" not in blob_hyb
    assert "LATEST_TABLE_T3" in blob_hyb

    # 3. xingmeng_native: strip ALL <details>, rely on platform L1
    card_xm = Card(
        id=uuid.uuid4(),
        author_id=uuid.uuid4(),
        slug="xm-1",
        title="星梦原生",
        system_prompt="sys",
        memory_policy="xingmeng_native",
    )
    res_xm = compose_prompt(
        card=card_xm,
        worldbook_entries=[],
        memory=BranchMemoryBundle(),
        turn_chain=turns,
        user_input="继续",
    )
    blob_xm = "\n".join(m["content"] for m in res_xm.messages)
    assert "OLD_TABLE_T1" not in blob_xm
    assert "TABLE_T2" not in blob_xm
    assert "LATEST_TABLE_T3" not in blob_xm


def test_l1_tri_state_merge_preserves_unmentioned_slots() -> None:
    """Unmentioned earrings from previous turn MUST stay 'unchanged' instead of disappearing."""
    prev = {
        "clothing": {"outfit": "休闲服"},
        "accessories": {"earrings": "银色小耳环"},
        "body": {"posture": "坐", "location": "咖啡店"},
    }
    curr_parsed = {
        "body": {"posture": "站", "location": "咖啡店"},
    }
    merged, diffs = merge_state_slots(prev, curr_parsed, turn_index=2)
    assert merged["accessories"]["earrings"] == "银色小耳环"
    assert merged["_meta"]["slot_flags"]["accessories.earrings"] == "unchanged"
    assert merged["body"]["posture"] == "站"
    assert merged["_meta"]["slot_flags"]["body.posture"] == "changed"
    assert len(diffs) == 1
    assert diffs[0]["slot"] == "body.posture"


@pytest.mark.asyncio
async def test_story_check_standard_zero_llm_and_strict_escalates() -> None:
    bundle = BranchMemoryBundle()
    cfg = ProviderConfig("mock", "mock://local", "", "mock")

    # Standard tier with no prior conflict: 0 extra LLM call (rule_only)
    std = await run_preflight(
        preflight_level="standard",
        card_genre="romance",
        has_inline_cot=False,
        cot_strategy="coexist",
        memory=bundle,
        user_input="我们走吧",
        provider_config=cfg,
        prev_warnings_exist=False,
    )
    assert std.phase == "rule_only"
    assert std.usage.input_tokens == 0
    assert std.memo is None

    # Strict (增强) tier: runs M2 auxiliary model
    strict = await run_preflight(
        preflight_level="strict",
        card_genre="romance",
        has_inline_cot=False,
        cot_strategy="coexist",
        memory=bundle,
        user_input="我们走吧",
        provider_config=cfg,
    )
    assert strict.phase == "done"
    assert strict.mode == "M2+M4"
    assert strict.memo is not None


@pytest.mark.asyncio
async def test_anti_spoiler_clues_dual_lens_and_delete_memory_safety(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    creator_h, _ = await register_user(client, "lens_creator")
    player_h, _ = await register_user(client, "lens_player")

    card = (
        await client.post(
            "/api/v1/cards",
            headers=creator_h,
            json={
                "title": "雨夜约定", "visibility": "public",
                "card_mode": "native_theater",
                "card_genre": "mystery",
                "first_message": "雨一直下。",
                "planted_threads_json": [
                    {"kind": "secret", "one_liner": "创作者幕后隐藏真凶身份", "player_visible": False},
                    {"kind": "promise", "one_liner": "一起去看海的约定", "player_visible": True},
                ],
            },
        )
    ).json()
    card_id = card["id"]

    # Player starts session
    sess = (await client.post("/api/v1/sessions", headers=player_h, json={"card_id": card_id})).json()
    sid = sess["id"]
    bid = sess["active_branch_id"]

    # 1. Anti-spoiler check: player only sees player_visible=True clues, NEVER author secret!
    mem = (await client.get(f"/api/v1/sessions/{sid}/memory", headers=player_h)).json()
    clue_texts = [t["one_liner"] for t in mem["l3_threads"]]
    assert "一起去看海的约定" in clue_texts
    assert "创作者幕后隐藏真凶身份" not in clue_texts
    assert mem["story_clues_summary"]["unfinished_promises_count"] == 1

    # 2. Chat Turn 1 -> create Fact F_old
    c1 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=player_h,
        json={"branch_id": bid, "content": "我从小就不喜欢下雨。"},
    )
    t1_id = str(_parse_sse(c1.text)["turn_done"]["turn_id"])

    f_old = MemoryFact(
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        source_turn_id=uuid.UUID(t1_id),
        source_turn_revision=1,
        fact_type="preference",
        text="玩家从小不喜欢下雨",
        entities=["下雨"],
        location="便利店门口",
        knowers=["public"],
        quote_ref_json={"turn_id": t1_id, "quote": "我从小就不喜欢下雨。"},
        importance=5,
        status="active",
        source="extracted",
    )
    db_session.add(f_old)
    await db_session.commit()

    # Fork a parallel branch from t1_id BEFORE Turn 2 so we can prove deletion never harms forks
    fork_b = (
        await client.post(
            f"/api/v1/sessions/{sid}/branches",
            headers=player_h,
            json={"name": "平行安全分支", "fork_from_turn_id": t1_id},
        )
    ).json()["id"]
    # Switch back to main branch
    await client.post(f"/api/v1/sessions/{sid}/branches/{bid}/activate", headers=player_h)

    # 3. Chat Turn 2 -> recalls f_old -> check Player Memory Lens vs Creator Inspector!
    c2 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=player_h,
        json={"branch_id": bid, "content": "今天又下雨了。"},
    )
    t2_id = str(_parse_sse(c2.text)["turn_done"]["turn_id"])

    # Player Memory Lens: verifiable source + jump link, NO preflight_memo
    lens = (await client.get(f"/api/v1/sessions/{sid}/turns/{t2_id}/memory-lens", headers=player_h)).json()
    assert lens["related_count"] >= 1
    assert any(it["source_turn_id"] == t1_id and it["quote"] == "我从小就不喜欢下雨。" for it in lens["items"])
    assert "preflight_memo" not in lens

    # Player CANNOT access Creator Diagnostic Inspector (403)
    forbidden_insp = await client.get(f"/api/v1/sessions/{sid}/turns/{t2_id}/inspector", headers=player_h)
    assert forbidden_insp.status_code == 403

    # Seed F_new on Turn 2 superseding F_old + an L4 summary covering Turn 1..3
    f_old.status = "superseded"
    f_new = MemoryFact(
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        source_turn_id=uuid.UUID(t2_id),
        source_turn_revision=1,
        fact_type="preference",
        text="玩家突然爱上了下雨",
        knowers=["public"],
        importance=5,
        status="active",
        supersedes_fact_id=f_old.id,
        source="extracted",
    )
    l4_sum = MemorySummary(
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        level="scene",
        start_turn_index=1,
        end_turn_index=5,
        summary_text="包含第二轮的旧摘要",
        is_active=True,
    )
    db_session.add_all([f_new, l4_sum])
    await db_session.commit()
    f_old_id, f_new_id, l4_id = f_old.id, f_new.id, l4_sum.id

    # 4. DELETE Turn 2 (cascade rollback) -> verify memory restoration & fork safety!
    del_resp = await client.delete(
        f"/api/v1/sessions/{sid}/turns/{t2_id}",
        headers=player_h,
        params={"branch_id": bid, "cascade": "true"},
    )
    assert del_resp.status_code == 200, del_resp.text
    del_data = del_resp.json()
    assert del_data["memory_cleanup"]["l2_restored"] == 1
    assert del_data["memory_cleanup"]["l4_invalidated"] == 1

    db_session.expire_all()
    f_old_after = await db_session.get(MemoryFact, f_old_id)
    f_new_after = await db_session.get(MemoryFact, f_new_id)
    l4_after = await db_session.get(MemorySummary, l4_id)
    assert f_old_after is not None and f_old_after.status == "active"  # Restored! No memory hole!
    assert f_new_after is not None and f_new_after.status == "retracted"
    assert l4_after is not None and l4_after.is_active is False

    # Stale async extraction for deleted Turn 2 MUST be discarded!
    stale = await apply_async_extraction_if_current(
        db_session,
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(bid),
        turn_id=uuid.UUID(t2_id),
        expected_revision=1,
        extracted_facts=[{"text": "已删回合的幽灵事实", "knowers": ["public"]}],
        extracted_threads=[],
    )
    assert stale["discarded"] == 1

    # Parallel fork_b must remain completely intact!
    fork_turns = (
        await client.get(f"/api/v1/sessions/{sid}/turns", headers=player_h, params={"branch_id": fork_b})
    ).json()["items"]
    assert any(t["id"] == t1_id for t in fork_turns)
