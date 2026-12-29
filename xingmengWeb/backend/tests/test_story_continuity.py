import uuid
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app.db.models import StoryTurn
from app.modules.ai.composer import compose_prompt
from app.modules.ai.providers import provider_registry
from app.modules.cards.st_parser import parse_st_card_payload
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.preflight.engine import select_triggered_checks
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_trace(client, db_session, monkeypatch):
    a = provider_registry.get("mock")
    orig = a.stream_chat
    calls = []

    async def spy(config, messages, **kw):
        calls.append("\n".join(m["content"] for m in messages))
        async for e in orig(config, messages, **kw):
            yield e

    monkeypatch.setattr(a, "stream_chat", spy)
    h, _ = await register_user(client, "modcheck")

    async def api(url, data, patch=False):
        r = await (client.patch if patch else client.post)("/api/v1/" + url, json=data, headers=h)
        assert r.status_code in (200, 201), (url, r.status_code, r.text[:110])
        return r if url.endswith("stream") else r.json()

    card = await api("cards", dict(title="群像诊断", system_prompt="CARD_FLAG", first_message="集合"))
    ids = []
    for label, typ, cfg in [
        ("模板", "preset", dict(prompt="PRESET_FLAG", pre="PRE_FLAG", post="POST_FLAG")),
        (
            "检查",
            "preflight_check",
            dict(checks=[dict(id="MANUAL_77", trigger="always", severity="hard", rule="MY_RULE_77")]),
        ),
    ]:
        m = await api("mods", dict(name=label, mod_type=typ, config_json=cfg))
        ids.append(m["id"])
    sess = await api("sessions", dict(card_id=card["id"], enabled_mod_ids=ids))
    url = "sessions/" + sess["id"]

    async def turn(level, rew=None):
        calls.clear()
        if not rew:
            await api(url, dict(preflight_level=level), True)
            r = await api(url + "/chat/stream", dict(content="ACTION_FLAG", card_context="LOCAL_STATE_8457"))
        else:
            r = await api(url + "/turns/" + rew + "/rewrite/stream", dict(instruction="改写"))
        assert calls and "turn_done" in r.text
        if level in ("strict", "rewrite"):
            assert "running" in r.text
        current = list((await db_session.scalars(select(StoryTurn).order_by(StoryTurn.turn_index))).all())
        a = current[-1]
        markers = [
            "CARD_FLAG",
            "PRESET_FLAG",
            "PRE_FLAG",
            "POST_FLAG",
            "ACTION_FLAG",
            "LOCAL_STATE_8457",
            "MY_RULE_77",
            "内部写作备忘",
        ]
        return dict(
            level=level,
            calls=[[k for k in markers if k in s] for s in calls],
            user_context_saved="LOCAL_STATE_8457" == current[-2].inspector_json.get("card_context"),
            custom_check_reported="MANUAL_77" in r.text,
            preflight_status="preflight_status" in r.text,
            assistant_id=str(a.id),
        )

    records = [await turn("standard"), await turn("strict")]
    records.append(await turn("rewrite", records[-1]["assistant_id"]))

    for row in records:
        assert row["custom_check_reported"] and row["preflight_status"], row
        assert {"PRE_FLAG", "POST_FLAG", "LOCAL_STATE_8457"} <= set(row["calls"][-1]), row
        assert any("MY_RULE_77" in q for q in row["calls"]), row


@pytest.mark.asyncio
async def test_audience(client, db_session):
    from app.db.models import MemoryFact
    from app.modules.memory.engine import apply_async_extraction_if_current, retrieve_branch_memory

    h, _ = await register_user(client, "audienceprobe")
    card = (
        await client.post("/api/v1/cards", headers=h, json=dict(title="乐队", first_message="集合"))
    ).json()
    sess = (await client.post("/api/v1/sessions", headers=h, json=dict(card_id=card["id"]))).json()
    sid, bid = uuid.UUID(sess["id"]), uuid.UUID(sess["active_branch_id"])
    url = "/api/v1/sessions/" + sess["id"]
    rr = []
    for i, (action, knowers) in enumerate(
        [
            ("我私信甲，封签暗号是霜琴731", ["player", "甲"]),
            ("我又私信乙，封签暗号是霜琴731", ["player", "乙"]),
            ("我在群里正式公开，封签暗号是霜琴731", ["public"]),
        ]
    ):
        r = await client.post(url + "/chat/stream", headers=h, json=dict(content=action))
        assert "turn_done" in r.text
        t = await db_session.scalar(
            select(StoryTurn).where(StoryTurn.role == "assistant").order_by(StoryTurn.turn_index.desc())
        )
        fact = dict(
            fact_type="secret",
            text="封签暗号是霜琴731",
            quote="封签暗号是霜琴731",
            knowers=knowers,
            importance=5,
        )
        if i == 2:
            fact["supersedes_fact_id"] = str(id0)
        a = await apply_async_extraction_if_current(
            db_session,
            session_id=sid,
            branch_id=bid,
            turn_id=t.id,
            expected_revision=t.revision,
            extracted_facts=[fact],
            extracted_threads=[],
        )
        await db_session.commit()
        fs = (await db_session.scalars(select(MemoryFact).where(MemoryFact.status == "active"))).all()
        id0 = fs[0].id
        row = {
            "source": knowers,
            "added": a["facts_added"],
            "deduped": a["facts_deduped"],
            "active": [f.knowers for f in fs],
        }
        for name in ["乐队", "甲", "乙"]:
            memory = await retrieve_branch_memory(
                db_session,
                session_id=sid,
                branch_id=bid,
                query_text="暗号",
                current_turn_index=t.turn_index + 1,
                active_character=name,
            )
            row[name + "_unaware"] = bool(memory.l2_private_secrets)
        rr.append(row)

    assert not rr[1]["乙_unaware"]
    assert not rr[2]["乐队_unaware"]
    from app.modules.memory.engine import invalidate_turn_memory

    await invalidate_turn_memory(db_session, t.id, branch_id=bid)
    await db_session.flush()
    restored = await retrieve_branch_memory(
        db_session,
        session_id=sid,
        branch_id=bid,
        query_text="暗号",
        current_turn_index=8,
        active_character="丙",
    )
    assert restored.l2_private_secrets == ["封签暗号是霜琴731"]
    assert set(restored.l2_recalled_facts[0].knowers) == {"甲", "乙", "player"}


def test_genre_is_metadata_only_and_mod_is_opt_in():
    common = dict(
        has_inline_cot=False,
        cot_strategy="coexist",
        user_input="伸手请求回应",
        memory=BranchMemoryBundle(l1_states=[NS(), NS()]),
    )
    checks = select_triggered_checks(card_genre="综合", **common)
    for genre in ("悬疑", "mystery", "恋爱", "romance", "群像", "ensemble", "跑团", "修仙"):
        assert select_triggered_checks(card_genre=genre, **common) == checks
    assert any("文风" in c["rule"] for c in checks)
    assert not any(c["id"].startswith(("mys_", "rom_", "ens_")) for c in checks)
    common["has_inline_cot"] = True
    custom = [dict(id="my_optional_check", rule="自选检查")]
    active = select_triggered_checks(card_genre="恋爱", custom_checks=custom, **common)
    assert "my_optional_check" in {c["id"] for c in active}


def test_panel_only_memory_source_uses_visible_text():
    from app.worker import _memory_reply

    t = NS(
        narrative_text="",
        state_block_raw="<details><summary>群聊</summary>收到快递<script>ignore()</script></details>",
    )
    assert "收到快递" in _memory_reply(t)
    assert "ignore" not in _memory_reply(t)
    t.narrative_text = "正文" * 1700
    assert len(_memory_reply(t)) <= 3200 and "收到快递" in _memory_reply(t)


def compose(payload, rows=(), **kw):
    c = parse_st_card_payload({"name": "港口", "description": "{{user}}进入{{char}}", **payload})
    return compose_prompt(
        card=c,
        worldbook_entries=[],
        turn_chain=rows,
        user_input="启程",
        player_name="小雨",
        memory=BranchMemoryBundle(),
        **kw,
    ).messages


def test_local_context_once():
    m = compose({}, card_context="蜡烛已熄灭")
    assert sum(x["content"].count("蜡烛已熄灭") for x in m) == 1


def test_macro_without_worldbook():
    assert "小雨进入港口" in compose({})[0]["content"]


def test_post_depth():
    m = compose(
        dict(
            post_history_instructions="END_RULE",
            extensions={"depth_prompt": dict(prompt="EARLY", depth=1, role="system")},
        )
    )
    assert [x["content"] for x in m][-3:] == ["EARLY", "启程", "END_RULE"]


def history(n):
    return [
        NS(
            role="user" if i % 2 else "assistant",
            id=str(i),
            raw_content="标记<条目>一</条目>",
            narrative_text="标记<条目>一</条目>",
            inspector_json={},
        )
        for i in range(n)
    ]


@pytest.mark.parametrize("dual", [True, False])
def test_replace(dual):
    r = dict(
        findRegex="/<条目>(.*?)<\\/条目>/g",
        replaceString="值$1",
        promptOnly=True,
        markdownOnly=dual,
        placement=[2],
    )
    row = history(1)
    m = compose(dict(extensions=dict(regex_scripts=[r])), row)
    assert m[1]["content"] == "标记值一"
    assert "<条目>" in row[0].raw_content


def test_17_does_not_drop_opening():
    row = history(17)
    row[0].raw_content = row[0].narrative_text = "开场证据"
    assert "开场证据" in str(compose({}, row))


def test_native_fallback_repeats_private_scope_only_once():
    c = NS(title="乐队", system_prompt="同台", memory_policy="native_card_first")
    m = BranchMemoryBundle(
        l2_recalled_facts=[NS(knowers=["player", "林青"], text="密钥九百", fact_type="secret")]
    )
    out = compose_prompt(card=c, worldbook_entries=[], turn_chain=[], user_input="开门", memory=m)
    assert "林青" in str(out.messages) and "密钥九百" in str(out.messages)


def test_named_details_are_not_assigned_to_the_card_title():
    from app.modules.memory.parser import parse_turn_output

    t = parse_turn_output("<details><summary>许静 · 状态</summary>心情：平静</details>")
    assert getattr(t, "character_name", None) == "许静"


def test_only_known_speaker_facts_are_classed_as_private():
    from app.modules.memory import engine

    choose = getattr(engine, "addressed_character", lambda *args: None)
    assert choose("我问林青：“上次听说过吗？”", ["林青", "何雯"]) == "林青"
    assert choose("我问林青和何雯", ["林青", "何雯"]) is None


def test_rule_checks_cover_changes_without_calling_another_model():
    checks = select_triggered_checks(
        card_genre="跑团",
        has_inline_cot=False,
        cot_strategy="coexist",
        user_input="申请再消耗两次材料",
        memory=BranchMemoryBundle(),
    )
    assert "state_change" in {c["id"] for c in checks}


@pytest.mark.asyncio
async def test_legacy_import_retains_post_depth_and_dual_scope(client, db_session):
    import json

    from app.db.models import Card, CardMod
    from app.modules.ai.world_info import prompt_filter
    from app.modules.stories.router import _active_prompt_mods

    h, _ = await register_user(client, "legacyprobe")
    payload = dict(
        name="海边",
        description="旅行",
        post_history_instructions="END_RULE",
        extensions=dict(
            depth_prompt=dict(prompt="DEPTH_RULE", depth=1),
            regex_scripts=[
                dict(
                    scriptName="双用",
                    findRegex="/(x)/g",
                    replaceString="[$1]",
                    placement=[2],
                    promptOnly=True,
                    markdownOnly=True,
                )
            ],
        ),
    )
    r = await client.post(
        "/api/v1/cards/import/st",
        headers=h,
        files={"file": ("input.json", json.dumps(payload), "application/json")},
    )
    assert r.status_code in (200, 201)
    card = await db_session.scalar(select(Card).where(Card.title == "海边"))
    mod = await db_session.scalar(select(CardMod).where(CardMod.card_id == card.id))
    assert mod.config_json["also_prompt"]
    card.opening_schema_json = None
    mod.config_json = {k: v for k, v in mod.config_json.items() if k != "also_prompt"}
    await db_session.flush()
    active = await _active_prompt_mods(db_session, card, [])
    assert card.st_prompt["post"] == "END_RULE"
    assert card.st_prompt["depth"]["prompt"] == "DEPTH_RULE"
    assert prompt_filter(active)("x", 2, 0) == "[x]"
    assert "also_prompt" not in mod.config_json and not card.opening_schema_json
    assert not await _active_prompt_mods(db_session, card, ["none"])
    mod.config_json = {**mod.config_json, "replace_string": "edited"}
    assert prompt_filter(await _active_prompt_mods(db_session, card, []))("x", 2, 0) == "x"


@pytest.mark.asyncio
async def test_empty_preflight_cannot_report_success(monkeypatch):
    from app.modules.ai.providers import LlmUsage
    from app.modules.preflight.engine import run_preflight

    async def empty(*args, **kwargs):
        return {}, LlmUsage(input_tokens=42)

    monkeypatch.setattr(provider_registry.get("mock"), "complete_json", empty)
    result = await run_preflight(
        preflight_level="strict",
        card_genre="悬疑",
        has_inline_cot=False,
        cot_strategy="coexist",
        memory=BranchMemoryBundle(),
        user_input="调查",
        provider_config=NS(provider_type="mock"),
    )
    assert result.phase == "skipped_error" and result.rules and result.usage.input_tokens == 42
