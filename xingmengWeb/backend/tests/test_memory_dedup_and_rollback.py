from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MemoryFact, MemoryThread, StoryTurn
from app.modules.memory.engine import (
    apply_async_extraction_if_current,
    retrieve_branch_memory,
)
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_five_turn_memory_dedup_supersede_resolve_and_rewrite_rollback(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    """5-turn coherent story E2E:
    - Turn 1: extract initial L2 facts + L3 mystery thread
    - Turn 2: near-duplicate mentions -> deduped, zero memory inflation
    - Turn 3: venue changed -> supersedes Turn 1 venue fact
    - Turn 4: venue changed again + L3 thread resolved
    - Turn 4 rewrite: retracts Turn 4 fact, restores Turn 3 fact to active, AND restores L3 thread to open!
    - Turn 5: continues cleanly and GET /sessions reports accurate turn_count
    """
    hdr, _ = await register_user(client, "mem_dedup_user")

    card_res = await client.post(
        "/api/v1/cards",
        headers=hdr,
        json={
            "title": "沈知遥 · 记忆连贯性测试",
            "card_genre": "mystery",
            "system_prompt": "你是学生会长沈知遥。",
            "first_message": "秋雨敲在咖啡店窗上，沈知遥抬眼望向你。",
        },
    )
    assert card_res.status_code == 201
    card_id = card_res.json()["id"]

    sess_res = await client.post(
        "/api/v1/sessions",
        headers=hdr,
        json={"card_id": card_id, "title": "五轮记忆去重与回滚"},
    )
    assert sess_res.status_code == 201
    sess = sess_res.json()
    sid = uuid.UUID(sess["id"])
    bid = uuid.UUID(sess["active_branch_id"])

    async def play_turn(user_msg: str) -> StoryTurn:
        r = await client.post(
            f"/api/v1/sessions/{sid}/chat/stream",
            headers=hdr,
            json={"branch_id": str(bid), "content": user_msg},
        )
        assert r.status_code == 200
        # Grab latest assistant turn on this branch
        t = (
            await db_session.scalars(
                select(StoryTurn)
                .where(
                    StoryTurn.session_id == sid,
                    StoryTurn.branch_id == bid,
                    StoryTurn.role == "assistant",
                    StoryTurn.is_deleted.is_(False),
                )
                .order_by(StoryTurn.turn_index.desc())
            )
        ).first()
        assert t is not None
        return t

    # === Turn 1: initial facts + open L3 thread ===
    t1 = await play_turn("我把在三楼走廊捡到的银色活动室钥匙扣放在桌角，约她明晚七点在旧实验楼核对账本。")
    res1 = await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=t1.id,
        expected_revision=t1.revision,
        extracted_facts=[
            {
                "fact_type": "item",
                "text": "玩家在三楼走廊捡到银色活动室钥匙扣并交给沈知遥查看",
                "quote": "银色活动室钥匙扣",
                "entities": ["银色活动室钥匙扣", "沈知遥"],
                "importance": 4,
            },
            {
                "fact_type": "agreement",
                "text": "玩家与沈知遥约定明晚七点在旧实验楼核对神秘账本",
                "quote": "明晚七点在旧实验楼核对账本",
                "entities": ["旧实验楼", "账本"],
                "importance": 5,
            },
        ],
        extracted_threads=[
            {
                "kind": "mystery",
                "one_liner": "周叙留下的神秘账本内容与真伪尚未核对",
                "importance": 5,
            }
        ],
    )
    await db_session.commit()
    assert res1["facts_added"] == 2
    assert res1["threads_added"] == 1

    mem1 = await retrieve_branch_memory(db_session, session_id=sid, branch_id=bid, query_text="钥匙 账本", current_turn_index=t1.turn_index)
    assert len(mem1.l2_recalled_facts) == 2
    assert len(mem1.l3_threads) == 1
    venue_fact_t1 = next(f for f in mem1.l2_recalled_facts if "旧实验楼" in f.text)
    ledger_thread = mem1.l3_threads[0]

    # === Turn 2: near-duplicate restatement -> MUST dedup without inflating counts ===
    t2 = await play_turn("她再次端详桌上那把银色活动室钥匙扣，确认我们关于神秘账本的约定。")
    res2 = await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=t2.id,
        expected_revision=t2.revision,
        extracted_facts=[
            {
                "fact_type": "item",
                "text": "玩家在三楼走廊捡到银色活动室钥匙扣并交给沈知遥",
                "quote": "银色活动室钥匙扣",
                "entities": ["银色活动室钥匙扣"],
                "importance": 4,
            },
        ],
        extracted_threads=[
            {
                "kind": "mystery",
                "one_liner": "周叙留下的神秘账本内容与真伪尚未核对清楚",
                "importance": 5,
            }
        ],
    )
    await db_session.commit()
    assert res2["facts_added"] == 0
    assert res2["facts_deduped"] == 1
    assert res2["threads_added"] == 0
    assert res2["threads_deduped"] == 1

    # === Turn 3: venue changed (Old Lab -> Library 3F West Study Room) -> supersedes Turn 1 venue fact ===
    t3 = await play_turn("沈知遥觉得旧实验楼太偏僻，把明晚七点核对账本的地点改到图书馆三楼西侧自习区。")
    res3 = await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=t3.id,
        expected_revision=t3.revision,
        extracted_facts=[
            {
                "fact_type": "agreement",
                "text": "核对神秘账本的会面地点已从旧实验楼改为明晚七点图书馆三楼西侧自习区",
                "quote": "图书馆三楼西侧自习区",
                "entities": ["图书馆三楼西侧自习区", "账本"],
                "importance": 5,
                "supersedes_fact_id": str(venue_fact_t1.id),
            },
        ],
        extracted_threads=[],
    )
    await db_session.commit()
    assert res3["facts_added"] == 1
    assert res3["facts_superseded"] == 1

    mem3 = await retrieve_branch_memory(db_session, session_id=sid, branch_id=bid, query_text="图书馆", current_turn_index=t3.turn_index)
    # Still only 2 active L2 facts (key + updated venue) - zero inflation!
    assert len(mem3.l2_recalled_facts) == 2
    assert any("图书馆三楼西侧自习区" in f.text for f in mem3.l2_recalled_facts)
    assert not any(f.id == venue_fact_t1.id for f in mem3.l2_recalled_facts)
    venue_fact_t3 = next(f for f in mem3.l2_recalled_facts if "图书馆三楼西侧自习区" in f.text)

    # === Turn 4: venue changed again + L3 ledger thread RESOLVED ===
    t4 = await play_turn("我们提前进入学生会档案室，当场核对完了周叙留下的神秘账本，确认财务记录被篡改。")
    res4 = await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=t4.id,
        expected_revision=t4.revision,
        extracted_facts=[
            {
                "fact_type": "event",
                "text": "两人在学生会档案室当场完成了神秘账本核对，确认财务记录被篡改",
                "quote": "学生会档案室",
                "entities": ["学生会档案室", "账本"],
                "importance": 5,
                "supersedes_fact_id": str(venue_fact_t3.id),
            },
        ],
        extracted_threads=[],
        resolved_thread_ids=[str(ledger_thread.id)],
    )
    await db_session.commit()
    assert res4["facts_added"] == 1
    assert res4["facts_superseded"] == 1
    assert res4["threads_resolved"] == 1

    mem4 = await retrieve_branch_memory(db_session, session_id=sid, branch_id=bid, query_text="档案室", current_turn_index=t4.turn_index)
    assert len(mem4.l2_recalled_facts) == 2
    assert any("学生会档案室" in f.text for f in mem4.l2_recalled_facts)
    assert len(mem4.l3_threads) == 0  # Resolved thread no longer in open L3!

    # Verify HTTP GET /memory exposes resolved thread in l3_resolved_threads for ArchiveView!
    mem_api_4 = await client.get(f"/api/v1/sessions/{sid}/memory?branch_id={bid}", headers=hdr)
    assert mem_api_4.status_code == 200
    assert len(mem_api_4.json()["l3_threads"]) == 0
    assert len(mem_api_4.json()["l3_resolved_threads"]) == 1
    assert mem_api_4.json()["l3_resolved_threads"][0]["id"] == str(ledger_thread.id)

    # === Turn 4 REWRITE ROLLBACK: MUST retract T4 fact, restore T3 fact, AND restore L3 thread to open! ===
    t4_idx = t4.turn_index
    venue_t1_id = venue_fact_t1.id
    ledger_th_id = ledger_thread.id
    rw = await client.post(
        f"/api/v1/sessions/{sid}/turns/{t4.id}/rewrite/stream",
        headers=hdr,
        json={"instruction": "先不要核对账本，改为继续试探"},
    )
    assert rw.status_code == 200
    db_session.expire_all()

    mem_after_rw = await retrieve_branch_memory(db_session, session_id=sid, branch_id=bid, query_text="图书馆 账本", current_turn_index=t4_idx)
    # T3 fact restored back to active; T1 fact remains superseded; T4 fact retracted!
    active_texts = [f.text for f in mem_after_rw.l2_recalled_facts]
    assert len(active_texts) == 2
    assert any("图书馆三楼西侧自习区" in tx for tx in active_texts)
    assert not any("学生会档案室" in tx for tx in active_texts)
    old_t1_row = await db_session.get(MemoryFact, venue_t1_id)
    assert old_t1_row is not None and old_t1_row.status == "superseded"

    # L3 thread resolved by T4 MUST be restored back to open!
    restored_th = await db_session.get(MemoryThread, ledger_th_id)
    assert restored_th is not None and restored_th.status == "open"
    assert len(mem_after_rw.l3_threads) == 1
    mem_api_rw = await client.get(f"/api/v1/sessions/{sid}/memory?branch_id={bid}", headers=hdr)
    assert mem_api_rw.status_code == 200
    assert len(mem_api_rw.json()["l3_resolved_threads"]) == 0
    assert len(mem_api_rw.json()["l3_threads"]) == 1

    # === Turn 5: continues cleanly & GET /sessions reports accurate turn_count ===
    t5 = await play_turn("我们走出咖啡店，决定按原计划明晚在图书馆三楼西侧自习区会合。")
    assert t5.turn_index >= 10  # opening + 5 user + 5 assistant = 11 turns

    sess_list = await client.get("/api/v1/sessions", headers=hdr)
    assert sess_list.status_code == 200
    cur = next(s for s in sess_list.json()["items"] if s["id"] == str(sid))
    assert cur["turn_count"] == 11


@pytest.mark.asyncio
async def test_delete_user_turn_cascades_ai_and_multihop_memory_rollback(
    client, db_session: AsyncSession
) -> None:
    """Deleting a user turn removes its paired AI reply + subsequent turns and rolls back multi-hop memory chains."""
    r = await client.post(
        "/api/v1/auth/register",
        json={"username": "del_cascade_tester", "password": "Password123!", "nickname": "删档测试员"},
    )
    assert r.status_code == 201
    hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

    c = await client.post(
        "/api/v1/cards",
        headers=hdr,
        json={
            "title": "林晚",
            "card_mode": "classic_rp",
            "system_prompt": "你是林晚。",
            "first_message": "海风吹过无人小站。",
            "visibility": "public",
        },
    )
    assert c.status_code == 201
    card_id = c.json()["id"]

    s = await client.post("/api/v1/sessions", headers=hdr, json={"card_id": card_id, "title": "级联删除测试"})
    assert s.status_code == 201
    sid = uuid.UUID(s.json()["id"])
    bid = uuid.UUID(s.json()["active_branch_id"])

    async def play_round(msg: str) -> tuple[StoryTurn, StoryTurn]:
        resp = await client.post(
            f"/api/v1/sessions/{sid}/chat/stream",
            headers=hdr,
            json={"branch_id": str(bid), "content": msg},
        )
        assert resp.status_code == 200
        db_session.expire_all()
        turns = (
            await db_session.scalars(
                select(StoryTurn)
                .where(StoryTurn.session_id == sid, StoryTurn.branch_id == bid, StoryTurn.is_deleted.is_(False))
                .order_by(StoryTurn.turn_index.desc())
                .limit(2)
            )
        ).all()
        ai_t, user_t = turns[0], turns[1]
        return user_t, ai_t

    u1, a1 = await play_round("我们在旧码头约定明天见。")
    a1_id = a1.id
    await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=a1.id,
        expected_revision=a1.revision,
        extracted_facts=[{"fact_type": "agreement", "text": "约定地点在旧码头", "entities": ["林晚"], "importance": 4}],
        extracted_threads=[{"kind": "mystery", "one_liner": "车票背面的隐藏日期", "importance": 4}],
    )
    await db_session.commit()

    fact_a_id = (
        await db_session.scalars(
            select(MemoryFact).where(MemoryFact.session_id == sid, MemoryFact.status == "active")
        )
    ).one().id
    th_1_id = (
        await db_session.scalars(
            select(MemoryThread).where(MemoryThread.session_id == sid, MemoryThread.status == "open")
        )
    ).one().id

    # Round 2 supersedes Fact A -> Fact B
    u2, a2 = await play_round("地点改到灯塔下方吧。")
    u2_id = u2.id
    await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=a2.id,
        expected_revision=a2.revision,
        extracted_facts=[
            {
                "fact_type": "agreement",
                "text": "约定地点改到灯塔下方",
                "entities": ["林晚"],
                "importance": 4,
                "supersedes_fact_id": str(fact_a_id),
            }
        ],
        extracted_threads=[],
    )
    await db_session.commit()

    fact_b_id = (
        await db_session.scalars(
            select(MemoryFact).where(MemoryFact.session_id == sid, MemoryFact.status == "active")
        )
    ).one().id

    # Round 3 supersedes Fact B -> Fact C AND resolves th_1
    u3, a3 = await play_round("改到钟楼，而且我发现了车票背面的日期。")
    await apply_async_extraction_if_current(
        db_session,
        session_id=sid,
        branch_id=bid,
        turn_id=a3.id,
        expected_revision=a3.revision,
        extracted_facts=[
            {
                "fact_type": "agreement",
                "text": "约定地点改到钟楼",
                "entities": ["林晚"],
                "importance": 5,
                "supersedes_fact_id": str(fact_b_id),
            }
        ],
        extracted_threads=[],
        resolved_thread_ids=[str(th_1_id)],
    )
    await db_session.commit()

    # Now delete HISTORICAL user turn u2 -> MUST delete u2, a2, u3, a3 (4 turns), retract B & C, restore A & th_1!
    del_res = await client.delete(
        f"/api/v1/sessions/{sid}/turns/{u2_id}?branch_id={bid}&cascade=true",
        headers=hdr,
    )
    assert del_res.status_code == 200
    body = del_res.json()
    assert body["affected_count"] == 4
    assert len(body["deleted_turn_ids"]) == 4
    assert body["new_turn_count"] == 3  # opening + u1 + a1
    assert body["memory_cleanup"]["l2_retracted"] == 2
    assert body["memory_cleanup"]["l2_restored"] == 1
    assert body["memory_cleanup"]["l3_restored"] == 1

    db_session.expire_all()
    turns_after = (await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={bid}", headers=hdr)).json()["items"]
    assert len(turns_after) == 3
    assert turns_after[-1]["id"] == str(a1_id)

    mem_after = (await client.get(f"/api/v1/sessions/{sid}/memory?branch_id={bid}", headers=hdr)).json()
    assert [f["text"] for f in mem_after["l2_facts"]] == ["约定地点在旧码头"]
    assert len(mem_after["l3_threads"]) == 1
    assert len(mem_after["l3_resolved_threads"]) == 0


@pytest.mark.asyncio
async def test_turns_cursor_pagination_matches_full_chain(
    client, db_session: AsyncSession
) -> None:
    """Cursor-paginated GET /turns returns exact slices in chronological order and preserves full-chain compatibility."""
    r = await client.post(
        "/api/v1/auth/register",
        json={"username": "cursor_page_tester", "password": "Password123!", "nickname": "分页测试员"},
    )
    assert r.status_code == 201
    hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

    c = await client.post(
        "/api/v1/cards",
        headers=hdr,
        json={
            "title": "分页测试卡",
            "card_mode": "classic_rp",
            "system_prompt": "你是测试角色。",
            "first_message": "开场第 1 条",
            "visibility": "public",
        },
    )
    s = await client.post("/api/v1/sessions", headers=hdr, json={"card_id": c.json()["id"], "title": "80条分页档"})
    sid = uuid.UUID(s.json()["id"])
    bid = uuid.UUID(s.json()["active_branch_id"])

    # Seed 79 more turns (total 80) directly on the branch linked list
    from app.db.models import StoryBranch
    branch = await db_session.get(StoryBranch, bid)
    assert branch is not None
    parent_id = branch.head_turn_id
    for idx in range(2, 81):
        t = StoryTurn(
            session_id=sid,
            branch_id=bid,
            parent_turn_id=parent_id,
            turn_index=idx,
            role="user" if idx % 2 == 0 else "assistant",
            raw_content=f"第 {idx} 条消息内容",
            narrative_text=f"第 {idx} 条消息内容",
            token_count=10,
        )
        db_session.add(t)
        await db_session.flush()
        parent_id = t.id
    branch.head_turn_id = parent_id
    branch.turn_count = 80
    await db_session.commit()

    # Full chain (no limit) remains 100% backward-compatible for StoryBook / Archive
    full = (await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={bid}", headers=hdr)).json()
    assert full["total_count"] == 80
    assert full["has_more"] is False
    assert len(full["items"]) == 80

    # Page 1: latest 36 turns (45..80)
    p1 = (await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={bid}&limit=36", headers=hdr)).json()
    assert p1["total_count"] == 80
    assert p1["total_tokens"] >= 790
    assert p1["has_more"] is True
    assert [x["turn_index"] for x in p1["items"]] == list(range(45, 81))
    assert p1["next_before_turn_id"] == p1["items"][0]["id"]

    # Page 2: previous 36 turns (9..44)
    p2 = (
        await client.get(
            f"/api/v1/sessions/{sid}/turns?branch_id={bid}&limit=36&before_turn_id={p1['next_before_turn_id']}",
            headers=hdr,
        )
    ).json()
    assert p2["has_more"] is True
    assert [x["turn_index"] for x in p2["items"]] == list(range(9, 45))

    # Page 3: remaining 8 turns (1..8)
    p3 = (
        await client.get(
            f"/api/v1/sessions/{sid}/turns?branch_id={bid}&limit=36&before_turn_id={p2['next_before_turn_id']}",
            headers=hdr,
        )
    ).json()
    assert p3["has_more"] is False
    assert p3["next_before_turn_id"] is None
    assert [x["turn_index"] for x in p3["items"]] == list(range(1, 9))

    combined_ids = [x["id"] for x in p3["items"] + p2["items"] + p1["items"]]
    assert combined_ids == [x["id"] for x in full["items"]]
