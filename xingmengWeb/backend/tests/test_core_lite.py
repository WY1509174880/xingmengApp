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


@pytest.mark.parametrize("total,output", [(125, 25), (None, 25), (135, 35), (999, 25)])
def test_lite_completion_usage(total, output):
    from app.modules.ai.providers import _chat_usage
    u = _chat_usage(dict(prompt_tokens=100, completion_tokens=25, total_tokens=total,
                         prompt_cache_hit_tokens=54, completion_tokens_details={"reasoning_tokens": 10}))
    assert u.cached_input_tokens == 54 and u.output_tokens == output
    assert u.reasoning_tokens == 10 and u.reported_completion == 25
    assert u.reported_total == total


@pytest.mark.asyncio
async def test_lite_reasoning_is_a_breakdown(db_session):
    from decimal import Decimal
    from app.modules.billing.service import quote_usage
    args = dict(user_id=uuid.uuid4(), model_key="uncatalogued", input_tokens=1000,
                cached_input_tokens=200, output_tokens=300)
    normal = await quote_usage(db_session, **args)
    assert normal == Decimal("0.1750")
    assert await quote_usage(db_session, **args, reasoning_tokens=180) == normal


def test_lite_block_window_and_depth(monkeypatch):
    monkeypatch.setattr(get_settings(), "memory_block_fold_k", 8)
    h = [turn(i, str(i), "user" if i % 2 else "assistant") for i in range(105)]
    row = book(content="pin", is_constant=True,
               st_options={"index": 0, "fields": {"extensions": {"position": 4, "depth": 3}}})
    for n in range(31, 100, 2):
        ctx = build(h[:n], books=[row], lite=True)
        a = ctx.memory_trace["core_v2"]["audit"]
        first = a["first_index"]
        assert first == (0 if n < 40 else (n-32)//8 * 8 + 1)
        assert 31 <= ctx.memory_trace["window"] <= 39
        assert ctx.messages[-4]["content"] == "pin"
        assert [m["content"] for m in ctx.messages if m["content"].isdigit()] == list(map(str, range(first,n)))
    for kwargs in [dict(lite=False),dict(lite=True, cache_strategy="recall_first")]:
        assert build(h, **kwargs).memory_trace["window"] == 32
    assert build(h, lite=True, isolated=True).memory_trace["window"] == 0


def test_optional_status_preset_only_in_post():
    mod = NS(mod_type="preset", config_json={"post":"按作者格式校对"})
    pre, checks = stories._mod_instructions([mod])
    assert not pre and not checks
    ctx = build([], "测试", lite=True, prompt_mods=[mod, mod])
    assert str(ctx.messages).count("按作者格式校对") == 1
    assert ctx.messages[-1] == {"role":"system","content":"按作者格式校对"}
    assert "按作者格式校对" not in str(build([], "测试", lite=True).messages)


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

def test_lite_dense_panel_is_not_a_scene_but_stays_in_history():
    rows = "\n".join(f"访客{i}: {i}" for i in range(9))
    raw = f"只有船长到场。\n<details><summary>名册</summary>\n{rows}\n</details>"
    records = [book(id=1, keywords=["访客3"], content="访客的卷宗"),
               book(id=2, keywords=["船长"], content="出航记录")]
    assert len(build([turn(1, raw)], books=records).worldbook_trace) == 2
    ctx = build([turn(1, raw)], books=records, lite=True)
    assert [r["id"] for r in ctx.worldbook_trace] == ["2"]
    assert raw in [m["content"] for m in ctx.messages]
    for h, q in [([turn(1, raw)], "我去找访客3"), ([turn(1, "访客3离场。" + raw)], "继续"),
                 ([turn(1, raw, "user")], "继续"), ([turn(1, "船长<details>访客3: 7</details>")], "继续")]:
        assert len(build(h, q, books=records, lite=True).worldbook_trace) == 2


def test_lite_format_hint_keeps_optional_templates_and_custom_syntax():
    from app.modules.ai.core_v2.lite import format_hint
    assert format_hint(["仅示例 <foo>ok</foo>"], "一般文字") == ""
    assert format_hint(["末尾 <script>run()</script>"], "【名|a】【名|a|b】") == ""
    hint = format_hint(["仅在触发时于末尾加 <Inventory _log>…</Inventory _log>"],
                       "仅交易时用【成交|店主|货物|金额】")
    assert "<Inventory _log>" in hint and "成交 各用 3 根 |" in hint
    assert "按原条件触发" in hint and "原卡条件" in hint


def test_lite_exact_depth_duplicate_and_turn_identity():
    def item(i, depth, role):
        return book(id=i, content="同一项", is_constant=True,
                    st_options={"index":i,"fields":{"id":i,"extensions":{
                        "position":4, "depth":depth, "role":role}}})
    books = [item(1,0,0),item(2,0,0),item(3,1,0),item(4,0,1)]
    history = [turn(1,"同一项"),turn(2,"同一项","user")]
    for lite, expected in [(True,6),(False,7)]:
        ctx = build(history,"同一项",books=books,lite=lite)
        assert sum(m["content"] == "同一项" for m in ctx.messages) == expected
        if lite:
            assert ctx.memory_trace["core_v2"]["audit"]["depth_duplicates"] == 1


def test_lite_transport_shares_verification_only(monkeypatch):
    from app.modules.ai import providers
    import ssl
    contexts = []
    def fake_context(**kw):
        contexts.append(kw)
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(providers.httpx, "create_ssl_context", fake_context)
    providers._verification_context.cache_clear()
    try:
        first = providers._lite_client(30,False)
        second = providers._lite_client(30,False)
        first.cookies.set("private","one")
        assert second is not first and "private" not in second.cookies
        assert contexts == [dict(trust_env=False)]
        providers._verification_context(True)
        assert contexts[-1] == dict(trust_env=True)
    finally:
        providers._verification_context.cache_clear()
