from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai.providers import BaseLlmAdapter, LlmStreamEvent, ProviderConfig, provider_registry
from app.modules.memory.engine import apply_async_extraction_if_current
from app.modules.memory.parser import check_consistency, parse_turn_output
from app.modules.preflight.engine import run_preflight, select_triggered_checks
from tests.conftest import register_user


def _parse_sse_events(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    cur_event = ""
    for line in body.splitlines():
        if line.startswith("event: "):
            cur_event = line[7:].strip()
        elif line.startswith("data: "):
            events.append((cur_event, json.loads(line[6:])))
    return events


@pytest.mark.asyncio
async def test_theater_knowers_isolation_sse_rewrite_starmap_and_revision_guard(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    headers, _ = await register_user(client, "player_theater")

    # 1. Create Native Theater card 《末班车前》 with private prop & planted thread
    c_resp = await client.post(
        "/api/v1/cards",
        headers=headers,
        json={
            "title": "末班车前·林晚",
            "card_mode": "native_theater",
            "card_genre": "mystery",
            "system_prompt": "你是海边小站等末班车的林晚。",
            "first_message": "雨点敲打在站台雨棚上，她攥着旧伞看向铁轨尽头。",
            "default_preflight_mode": "standard",
            "planted_threads_json": [
                {"kind": "key_item", "one_liner": "七年前未寄出的纸飞机日期", "importance": 5}
            ],
            "theater_manifest_json": {
                "initial_stage": {"bg": "rain_station", "sprites": [{"char": "林晚", "expr": "neutral"}]},
                "private_props": [
                    {"key": "last_train_ticket", "fact_text": "玩家口袋里藏着两张返程车票"}
                ],
            },
        },
    )
    assert c_resp.status_code == 201
    card_id = c_resp.json()["id"]

    # 2. Start session -> defaults to theater mode, seeds knowers=['player'] & planted thread
    s_resp = await client.post("/api/v1/sessions", headers=headers, json={"card_id": card_id})
    assert s_resp.status_code == 201
    sess = s_resp.json()
    assert sess["view_mode"] == "theater"
    sid = sess["id"]
    main_branch = sess["active_branch_id"]

    # Verify knowers=['player'] before reveal, and author-planted secret is hidden from player clues (anti-spoiler!)
    mem_before = (await client.get(f"/api/v1/sessions/{sid}/memory", headers=headers)).json()
    assert any(f["knowers"] == ["player"] for f in mem_before["l2_facts"])
    assert len(mem_before["l3_threads"]) == 0  # Anti-spoiler: hidden until discovered!

    # 3. Chat turn 1 via SSE -> verify Preflight ran, raw_content keeps <details>+<button>, narrative strips <details>
    chat1 = await client.post(
        f"/api/v1/sessions/{sid}/chat/stream",
        headers=headers,
        json={"branch_id": main_branch, "content": "我坐在她旁边的长椅上，没有拿出车票。"},
    )
    assert chat1.status_code == 200
    evs1 = _parse_sse_events(chat1.text)
    ev_names = [e[0] for e in evs1]
    assert "preflight_status" in ev_names
    assert "turn_started" in ev_names
    assert "usage_settled" in ev_names
    assert "turn_done" in ev_names

    done1 = dict(evs1)["turn_done"]
    turn1_id = str(done1["turn_id"])
    assert "<button" in str(done1["raw_content"])
    assert "<details>" in str(done1["raw_content"])
    assert "<details>" not in str(done1["narrative_text"])  # Stripped for prompt track!

    # 4. Read-only theater history must not convert a new save to a story.
    sw = await client.patch(f"/api/v1/sessions/{sid}", headers=headers, json={"view_mode": "reading"})
    assert sw.status_code == 403
    assert (await client.get(f"/api/v1/sessions/{sid}",headers=headers)).json()["view_mode"] == "theater"

    # 5. Star Map Fork: fork parallel branch from turn1, reveal private ticket ONLY on fork branch
    fork_resp = await client.post(
        f"/api/v1/sessions/{sid}/branches",
        headers=headers,
        json={"name": "出示车票分叉", "fork_from_turn_id": turn1_id},
    )
    assert fork_resp.status_code == 201
    fork_branch = fork_resp.json()["id"]

    # Reveal prop on fork branch
    act = await client.post(
        f"/api/v1/sessions/{sid}/stage-action",
        headers=headers,
        json={
            "branch_id": fork_branch,
            "action_type": "reveal_prop",
            "prop_key": "last_train_ticket",
            "target_character": "末班车前·林晚",
            "cg_key": "cg_ticket_reveal",
        },
    )
    assert act.status_code == 200
    assert act.json()["updated_facts"] >= 1
    main=(await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={main_branch}",headers=headers)).json()
    fork=(await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={fork_branch}",headers=headers)).json()
    assert "last_train_ticket" not in main["items"][-1]["stage_state_json"].get("revealed_props",[])
    assert "last_train_ticket" in fork["items"][-1]["stage_state_json"]["revealed_props"]
    assert "last_train_ticket" in act.json()["stage_state"]["revealed_props"]

    starmap = (await client.get(f"/api/v1/sessions/{sid}/starmap", headers=headers)).json()
    assert len(starmap["branches"]) == 2

    # 6. Turn Rewrite (NO Swipe) + Revision Guard against stale async memory extraction!
    rw = await client.post(
        f"/api/v1/sessions/{sid}/turns/{turn1_id}/rewrite/stream",
        headers=headers,
        json={"instruction": "语气更克制一些"},
    )
    assert rw.status_code == 200
    rw_done = dict(_parse_sse_events(rw.text))["turn_done"]
    assert rw_done["revision"] == 2  # In-place revision increment, no swipe versions

    # Rewriting a shared turn creates a private revision in the active fork.
    assert rw_done["turn_id"] != turn1_id
    untouched = (await client.get(f"/api/v1/sessions/{sid}/turns?branch_id={main_branch}", headers=headers)).json()
    assert untouched["items"][-1]["id"] == turn1_id
    assert untouched["items"][-1]["revision"] == 1
    # Simulate stale ARQ job arriving with expected_revision=1 after rewrite bumped it to 2
    stale_res = await apply_async_extraction_if_current(
        db_session,
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(fork_branch),
        turn_id=uuid.UUID(rw_done["turn_id"]),
        expected_revision=1,
        extracted_facts=[{"text": "过期幻觉事实", "knowers": ["public"], "importance": 5}],
        extracted_threads=[],
    )
    assert stale_res["discarded"] == 1
    assert stale_res["facts_added"] == 0

    # Valid ARQ job with matching revision=2 & hallucination quote guard
    valid_res = await apply_async_extraction_if_current(
        db_session,
        session_id=uuid.UUID(sid),
        branch_id=uuid.UUID(fork_branch),
        turn_id=uuid.UUID(rw_done["turn_id"]),
        expected_revision=2,
        extracted_facts=[
            {"text": "合法事实", "quote": "抬眼看向你", "knowers": ["public"], "importance": 4},
            {"text": "无出处幻觉", "quote": "原文绝对不存在的句子", "knowers": ["public"], "importance": 5},
        ],
        extracted_threads=[],
    )
    assert valid_res["discarded"] == 0
    assert valid_res["facts_added"] == 1  # Hallucinated quote rejected!


@pytest.mark.asyncio
async def test_preflight_timeout_fallback_and_cot_coexistence() -> None:
    """Verify Preflight silently skips on timeout and filters checks in coexist mode."""
    class SlowAdapter(BaseLlmAdapter):
        provider_type = "slow_test"

        async def stream_chat(
            self,
            config: ProviderConfig,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.85,
            max_tokens: int | None = None,
        ) -> AsyncIterator[LlmStreamEvent]:
            await asyncio.sleep(0.5)
            yield LlmStreamEvent(kind="done")

    provider_registry.register("slow_test", SlowAdapter())

    from app.modules.memory.engine import BranchMemoryBundle

    bundle = BranchMemoryBundle(l2_private_secrets=["隐藏车票"])
    # Coexist mode with inline COT must filter out non-coexist genre checks
    selected = select_triggered_checks(
        card_genre="romance",
        has_inline_cot=True,
        cot_strategy="coexist",
        memory=bundle,
        user_input="我靠近她",
    )
    ids = {c["id"] for c in selected}
    assert "rom_stage" not in ids
    assert "univ_knowers" in ids
    assert "univ_player_agency" in ids

    # Timeout fallback on strict (增强) tier must return skipped_timeout and never raise
    res = await run_preflight(
        preflight_level="strict",
        card_genre="mystery",
        has_inline_cot=False,
        cot_strategy="coexist",
        memory=bundle,
        user_input="我问她车票的事",
        provider_config=ProviderConfig("slow_test", "mock://slow", "", "slow"),
        timeout_sec=0.05,
    )
    assert res.phase == "skipped_timeout"
    assert res.memo is None


def test_parser_and_consistency_rules() -> None:
    raw = "她端起咖啡。\n<details><summary>状态</summary>西装校服_站_天台\n情绪：冷静</details>"
    parsed = parse_turn_output(raw)
    assert parsed.raw_content == raw
    assert "<details>" not in parsed.narrative_text
    assert parsed.parsed_slots["clothing"]["outfit"] == "西装校服"

    warns = check_consistency(
        prev_slots={"clothing": {"outfit": "休闲服"}, "body": {"location": "咖啡店"}},
        curr_slots=parsed.parsed_slots,
        narrative_text=parsed.narrative_text + "我其实知道两张返程车票",
        secret_facts_not_known_by_char=["两张返程车票"],
    )
    codes = {w["code"] for w in warns}
    assert "CLOTHING_JUMP" in codes
    assert "LOCATION_JUMP" in codes
    assert "KNOWERS_LEAK" in codes
