"""A Lite save never calls a second model or a platform memory writer."""
import uuid
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db.models import StoryTurn, MemoryStateSnapshot
from app.modules.ai.core_v2.lite import instructions
from app.modules.ai.providers import provider_registry
from app.modules.stories import router as stories
from tests.test_core_v2 import book, build, fact, turn
from tests.test_core_v2_api import ROOT, start


def test_lite_chronology_and_variables():
    raw = "<details><summary>人物记忆</summary>旧码头</details>"
    next_raw = "<details><summary>人物记忆</summary>晴空港</details>"
    history = [turn(1, raw), turn(2, next_raw)]
    variables = turn(3, '<UpdateVariable>_.set("存款", 839);</UpdateVariable>')
    x = build(history, lite=True, facts=[fact(1, "未发生的旧档剧情", ["public"])],
              state_chain=[*history, variables], books=[book()],
              prompt_mods=[NS(scope="prompt", placement=[2], find_regex="晴空港", replace_string="晴空码头")])
    text = str(x.messages)
    assert "839" in text and "未发生的旧档剧情" not in text
    assert text.count("旧码头") == text.count("晴空码头") == 1
    assert not x.injected_ids and "slow_memory" not in x.section_tokens
    assert history[-1].raw_content == next_raw
    assert "旧码头" not in str(build(history, lite=True, isolated=True).messages)


def test_lite_protects_constant_format_under_pressure():
    rows = [
        book(id=3, priority=100, content="帆" * 390),
        book(id=5, priority=0, is_constant=True, title="输出协议", content="雨" * 100),
    ]
    v2 = build(q="松灯428", books=rows, context_window=2048)
    lite = build(q="松灯428", books=rows, context_window=2048, lite=True)
    assert v2.triggered_worldbook_titles == ["密件档案"]
    assert lite.triggered_worldbook_titles == ["输出协议"]
    assert lite.worldbook_trace[-1]["reason"] == "budget"


def test_lite_mod_conditions_are_model_led():
    checks = [dict(id="custom", rule="不猜测来源", trigger="has_private_secrets")]
    assert not instructions("off", checks).rules
    response = instructions("standard", checks)
    assert response.triggered_check_ids == ["lite_basic", "custom"]
    assert "私密" in response.rules[-1] and "不猜测来源" in response.rules[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["off", "standard", "strict"])
async def test_lite_stream_and_rewrite(client, db_session, monkeypatch, level):
    h, _, data = await start(client, monkeypatch, "lite" + level, level)
    data.update(core_v2_trial=False, core_lite_trial=True)
    result = await client.post(ROOT, headers=h, json=data)
    assert result.status_code == 201 and result.json()["core_lite_trial"]
    sid = result.json()["id"]
    url = ROOT + "/" + sid
    assert (await client.get(url, headers=h)).json()["core_lite_trial"]
    headers = {**h, "X-XM-Core": "2"}

    def fail(*args, **kwargs):
        pytest.fail("unexpected memory or auxiliary call")

    for fn in ("_resolve_small_model_config", "retrieve_branch_memory", "_save_states", "_enqueue_memory", "run_preflight"):
        monkeypatch.setattr(stories, fn, fail)
    calls = []
    adapter = provider_registry.get("mock")
    original = adapter.stream_chat

    async def record(cfg, messages, **kwargs):
        calls.append(messages)
        async for ev in original(cfg, messages, **kwargs):
            yield ev

    monkeypatch.setattr(adapter, "stream_chat", record)
    msg = {"core_protocol": 3, "content": "入港"}
    assert (await client.post(url + "/chat/stream", headers=h, json={**msg, "core_protocol": 2})).status_code == 409
    response = await client.post(url + "/chat/stream", headers=h, json=msg)
    assert "turn_done" in response.text and len(calls) == 1
    assert ("按作者的文风" in str(calls[0])) == (level != "off")
    t = await db_session.scalar(select(StoryTurn).where(
        StoryTurn.session_id == uuid.UUID(sid), StoryTurn.role == "assistant"))
    assert t.inspector_json["extraction"]["status"] == "disabled"
    path = url + "/turns/" + str(t.id)
    r = await client.post(path + "/rewrite/stream", headers=h, json={"core_protocol": 3})
    assert "turn_done" in r.text and len(calls) == 2
    assert t.inspector_json["extraction"]["status"] == "disabled" and t.revision == 2
    assert not await db_session.scalar(select(MemoryStateSnapshot).where(
        MemoryStateSnapshot.session_id == uuid.UUID(sid)))
    raw = '<details><summary>记忆</summary>密信</details><button>继续</button>'
    assert (await client.patch(path, headers=headers, json={"raw_content": raw})).status_code == 200
    assert t.raw_content == raw
    monkeypatch.setattr(get_settings(), "core_v2_trials", False)
    assert (await client.post(url + "/chat/stream", headers=h, json=msg)).status_code == 409
    assert (await client.post(ROOT, headers=h, json=data)).status_code == 403
