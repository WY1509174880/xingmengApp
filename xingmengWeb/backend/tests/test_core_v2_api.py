import uuid

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db.models import StoryTurn
from app.modules.ai.providers import provider_registry
from tests.conftest import register_user

ROOT = "/api/v1/sessions"


async def start(client, monkeypatch, name, level="standard"):
    headers, _ = await register_user(client, name)
    card = (
        await client.post(
            "/api/v1/cards",
            headers=headers,
            json={"title": "星港试演", "system_prompt": "港口城主与旅人", "first_message": "启航"},
        )
    ).json()
    data = dict(card_id=card["id"], core_v2_trial=True, preflight_level=level)
    monkeypatch.setattr(get_settings(), "core_v2_trials", True)
    result = await client.post(ROOT, headers=headers, json=data)
    assert result.status_code == 201, result.text
    assert result.json()["core_v2_trial"]
    return headers, ROOT + "/" + result.json()["id"], data


@pytest.mark.asyncio
async def test_pin_and_rollback(client, monkeypatch):
    h, url, data = await start(client, monkeypatch, "trialgate")
    assert (await client.get(url, headers=h)).json()["core_v2_trial"]
    assert (await client.patch(url, headers=h, json={"title": "旧客户端"})).status_code == 409
    assert (
        await client.patch(url, headers={**h, "X-XM-Core": "2"}, json={"title": "试演"})
    ).status_code == 200

    def send(extra):
        return client.post(url + "/chat/stream", headers=h, json={"content": "前进", **extra})

    assert (await send({})).status_code == 409
    monkeypatch.setattr(get_settings(), "core_v2_trials", False)
    assert (await send({"core_protocol": 2})).status_code == 409
    assert (
        await client.patch(url, headers={**h, "X-XM-Core": "2"}, json={"title": "已关闭"})
    ).status_code == 409
    assert (await client.post(ROOT, headers=h, json=data)).status_code == 403
    data.update(core_v2_trial=False, opening_payload={"_xm_core_v2": True})
    result = await client.post(ROOT, headers=h, json=data)
    assert not result.json().get("core_v2_trial")
    url = ROOT + "/" + result.json()["id"]
    assert (await send({"core_protocol": 2})).status_code == 409
    assert "turn_started" in (await send({})).text


@pytest.mark.asyncio
async def test_trial_send_rewrite(client, db_session, monkeypatch):
    h, url, _ = await start(client, monkeypatch, "trialsend")
    received = []
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat

    async def record(cfg, messages, **kwargs):
        received.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    monkeypatch.setattr(adapter, "stream_chat", record)
    for content in ("我只给冬青发私信：口令是松灯428。", "我只问小雨：“怎么走？”"):
        r = await client.post(
            url + "/chat/stream",
            headers=h,
            json=dict(
                content=content,
                core_protocol=2,
                world_overlay=dict(entries=[dict(uid=101, content="航海日记", constant=True)]),
            ),
        )
        assert "turn_started" in r.text, r.text
    assert len(received) == 2
    assert "松灯428" in str(received[-1]) and "航海日记" in str(received[-1])
    sid = uuid.UUID(url.split("/")[-1])
    turn = await db_session.scalar(
        select(StoryTurn)
        .where(StoryTurn.session_id == sid, StoryTurn.role == "assistant")
        .order_by(StoryTurn.turn_index.desc())
    )
    assert turn.inspector_json["memory_trace"]["core_v2"]["provider"]["kind"] == "mock"
    path = url + "/turns/" + str(turn.id) + "/rewrite/stream"
    assert (await client.post(path, headers=h, json={})).status_code == 409
    r = await client.post(path, headers=h, json={"core_protocol": 2})
    assert len(received) == 3 and turn.revision == 2, r.text
    assert "松灯428" in str(received[-1]) and "航海日记" in str(received[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["off", "standard", "strict"])
async def test_control_calls(client, db_session, monkeypatch, level):
    h, url, _ = await start(client, monkeypatch, "checks" + level, level)
    opening = await db_session.scalar(select(StoryTurn))
    opening.consistency_warnings_json = [{"message": "此前未处理的私密提示"}]
    await db_session.commit()
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat
    seen = []

    async def record(cfg, messages, **kwargs):
        seen.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    async def timeout(cfg, messages, **kwargs):
        seen.append(messages)
        raise TimeoutError

    monkeypatch.setattr(adapter, "stream_chat", record)
    monkeypatch.setattr(adapter, "complete_json", timeout)
    r = await client.post(
        url + "/chat/stream", headers=h, json=dict(core_protocol=2, content="继续", isolated_generation=True)
    )
    assert "turn_started" in r.text and len(seen) == (2 if level == "strict" else 1)
    assert ("skipped_timeout" in r.text) == (level == "strict")
    assert "启航" not in str(seen) and "此前未处理" not in str(seen)


@pytest.mark.asyncio
async def test_selected_mods_default_none_reordered_and_global(client, db_session, monkeypatch):
    from app.db.models import CardMod

    h, url, data = await start(client, monkeypatch, "trialmods")
    cid = uuid.UUID(data["card_id"])
    mods = [
        CardMod(
            card_id=cid if i < 2 else None,
            name="mod" + str(i),
            mod_type="preset",
            config_json=dict(pre="预设" + tag, post="后置" + tag),
            is_default_enabled=True,
        )
        for i, tag in enumerate("甲乙丙")
    ]
    db_session.add_all(mods)
    await db_session.commit()
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat
    seen = []

    async def record(cfg, messages, **kwargs):
        seen.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    monkeypatch.setattr(adapter, "stream_chat", record)
    for order in [None, [], [2], [1, 0, 2]]:
        if order is not None:
            selected = [str(mods[i].id) for i in order] or ["none"]
            r = await client.patch(url, headers={**h, "X-XM-Core": "2"}, json={"enabled_mod_ids": selected})
            assert r.status_code == 200
            assert (await client.get(url, headers=h)).json()["enabled_mod_ids"] == selected
        r = await client.post(
            url + "/chat/stream",
            headers=h,
            json=dict(core_protocol=2, content="继续", isolated_generation=True),
        )
        assert "turn_started" in r.text
        if order is None:
            assert "预设甲" in str(seen[-1]) and "预设乙" in str(seen[-1]) and "预设丙" not in str(seen[-1])
        else:
            assert [s for s in seen[-1][0]["content"].splitlines() if s.startswith("预设")] == [
                "预设" + "甲乙丙"[i] for i in order
            ]
            if order:
                assert seen[-1][-1]["content"].splitlines() == ["后置" + "甲乙丙"[i] for i in order]


@pytest.mark.asyncio
async def test_model_only_never_calls_legacy_recognizer(client, monkeypatch):
    from app.modules.memory import engine

    def fail(*args):
        raise AssertionError("legacy recognition called")

    h, url, _ = await start(client, monkeypatch, "trialmodel")
    monkeypatch.setattr(engine, "addressed_character", fail)
    monkeypatch.setattr(engine, "_project_audiences", fail)
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat
    seen = []

    async def record(cfg, messages, **kwargs):
        seen.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    monkeypatch.setattr(adapter, "stream_chat", record)
    for content in ["我只给冬青发私信：口令是松灯428。", "她回到门口。", "谁知道之前的约定？"]:
        r = await client.post(
            url + "/chat/stream",
            headers=h,
            json=dict(core_protocol=2, content=content, hidden_messages=[1, 2] if len(seen) == 2 else []),
        )
        assert "turn_started" in r.text
    assert "松灯428" in str(seen[1]) and "松灯428" not in str(seen[2])


@pytest.mark.asyncio
async def test_trial_cg_guard(client, db_session, monkeypatch):
    h, url, _ = await start(client, monkeypatch, "cgtrial")
    turn = await db_session.scalar(select(StoryTurn))
    path = url + "/turns/" + str(turn.id) + "/freeze-cg"
    for headers in (h, {**h, "X-XM-Core": "2"}):
        if headers != h:
            monkeypatch.setattr(get_settings(), "core_v2_trials", False)
        res = await client.post(path, headers=headers, json={"execute_inline": False})
        assert res.status_code == 409, res.text


@pytest.mark.asyncio
async def test_hidden_input_does_not_return_during_rewrite(client, db_session, monkeypatch):
    h, url, _ = await start(client, monkeypatch, "hiddenrewrite")
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat
    seen = []

    async def record(cfg, messages, **kwargs):
        seen.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    monkeypatch.setattr(adapter, "stream_chat", record)
    await client.post(
        url + "/chat/stream",
        headers=h,
        json=dict(core_protocol=2, content="隐藏旧楼", card_context="隐藏设定"),
    )
    prev = await db_session.scalar(select(StoryTurn).where(StoryTurn.role == "user"))
    turn = await db_session.scalar(select(StoryTurn).where(StoryTurn.role == "assistant"))
    prev.inspector_json = {**prev.inspector_json, "st": {"is_hidden": True}}
    await db_session.commit()
    await client.post(
        url + "/turns/" + str(turn.id) + "/rewrite/stream", headers=h, json={"core_protocol": 2}
    )
    assert len(seen) == 2 and "隐藏" not in str(seen[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize("inline", [True, False])
async def test_explicit_prop_scope(client, db_session, monkeypatch, inline):
    from app.db.models import MemoryFact

    h, url, _ = await start(client, monkeypatch, "proptrial" + str(inline))
    turn = await db_session.scalar(select(StoryTurn))
    facts = [
        MemoryFact(
            session_id=turn.session_id,
            branch_id=turn.branch_id,
            source_turn_id=turn.id,
            fact_type="secret",
            text="信物" + src,
            entities=["key"],
            knowers=["player"],
            source=src,
        )
        for src in ["theater_prop", "extracted"]
    ]
    db_session.add_all(facts)
    await db_session.commit()
    args = dict(prop_key="key", target_character="阿雪")
    if inline:
        r = await client.post(
            url + "/chat/stream",
            headers=h,
            json=dict(core_protocol=2, content="出示", stage_action=dict(type="reveal_prop", **args)),
        )
    else:
        r = await client.post(
            url + "/stage-action",
            headers={**h, "X-XM-Core": "2"},
            json=dict(action_type="reveal_prop", **args),
        )
    assert r.status_code == 200, r.text
    assert facts[0].knowers == ["player", "阿雪"]
    assert facts[1].knowers == ["player"]
