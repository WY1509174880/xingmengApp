"""Lite-only prompt projections. Author output and the renderer keep their originals."""
from types import SimpleNamespace as NS

import httpx
import pytest

from app.modules.ai import providers
from app.modules.ai.core_v2.lite import format_hint, instructions
from app.modules.stories import router as stories
from tests.test_core_v2 import book, build, turn


def pov_mod():
    return NS(mod_type="preset", config_json={
        "pre": "正文后追加【视角|人物或频道|一句内容】。",
        "post": "根据实际知情情况输出【视角|人物或频道|一句内容】。",
    })


def test_multiple_author_templates_after_long_text_and_in_post():
    author = "序言" * 560 + (
        "每次回复末尾先给 <Clock>，再按条件给人物栏。"
        "<Clock>[年|月|日|时刻]</Clock>\n"
        "<Actor_Name>\n[装备]: 内容\n[姿态]: 内容\n</Actor_Name>"
    )
    hint = format_hint([author, author], "仅离开时在末尾输出 <Trip _log>内容</Trip _log>")
    assert hint.count("<Clock>") == 1 and "3 根 |" in hint
    assert hint.index("<Clock>") < hint.index("<Actor_Name>") < hint.index("<Trip _log>")
    assert "装备" in hint and "姿态" in hint and "原卡条件" in hint
    assert "序言" not in hint and "内容" not in hint
    assert not format_hint(["末尾 <script>let tpl='<Fake>x</Fake>'</script><table><tr><td>x</td></tr></table>"], "")


def test_only_selected_author_sources_including_preset_and_st_post():
    template = "正文末尾 <Lead>示例</Lead>"
    entry = book(content="每次回复末尾补 <Quest>详情</Quest>")
    opts = dict(lite=True, books=[entry], preset_instructions=template)
    assert "<Lead>" in build(**opts).messages[-1]["content"]
    assert "<Quest>" not in str(build(**opts).messages)
    ctx = build(q="松灯428", **opts)
    assert "<Quest>" in ctx.messages[-1]["content"]
    assert str(ctx.messages).count("<Quest>详情</Quest>") == 1


def test_view_lines_are_not_evidence_or_lore_triggers():
    snap = '<details data-xm-recap="1"><summary>备忘</summary>仅船长看过密件</details>'
    raw = "靠岸。\n【视角|旅人|不知道松灯428】\n【手记|旅人|下船】\n【通讯|码头|欢迎】\n" + snap
    h = [turn(1, raw), turn(2, "谁见过船长？", "user"), turn(3, "雨声。\n【视角|行商|没听见松灯428】")]
    mods = [pov_mod(), NS(mod_type="preset", config_json={"post": "data-xm-recap"})]
    ctx = build(h, books=[book()], lite=True, prompt_mods=mods, check_rules=instructions("standard", []).rules)
    text = str(ctx.messages)
    assert "松灯428" not in text and not ctx.triggered_worldbook_titles
    assert all(x in text for x in ("仅船长看过密件", "【手记|旅人|下船】", "【通讯|码头|欢迎】", "靠岸", "雨声"))
    assert "只写本人" in ctx.messages[-1]["content"]
    assert h[0].raw_content == raw and "松灯428" in h[2].raw_content
    assert "松灯428" in str(build(h, lite=False, prompt_mods=mods).messages)
    assert "松灯428" in str(build(h, lite=True).messages)


def test_preserve_non_protocol_markers_examples_and_player_input():
    old = "【视角|旅人|听见汽笛】"
    mixed = "【视角|甲|乙|丙】\n他说“【视角|行人|内联】”\n```\n【视角|甲|示例】\n```\n<pre>\n【视角|乙|原样】\n</pre>"
    h = [turn(1, old, "user"), turn(2, mixed)]
    ctx = build(h, lite=True, prompt_mods=[pov_mod()])
    assert old in str(ctx.messages) and mixed in [m["content"] for m in ctx.messages]
    assert "只写本人" not in ctx.messages[-1]["content"]
    for cfg in ({"post": "【视角|人物|文字】"}, {"pre": old, "post": "【视角|甲|乙|丙】"}):
        mod = NS(mod_type="preset", config_json=cfg)
        assert old in str(build([turn(1, old)], lite=True, prompt_mods=[mod]).messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["content_filter", "refusal"])
async def test_user_retries_a_structured_decline_once(monkeypatch, reason):
    requests = []

    def handler(req):
        requests.append(req.content)
        data = ('{"delta":{},"finish_reason":"content_filter"}' if reason == "content_filter"
                else '{"delta":{"refusal":"no"},"finish_reason":"stop"}')
        if len(requests) == 2:
            data = '{"delta":{"content":"到站了"},"finish_reason":"stop"}'
        return httpx.Response(200, text='data: {"choices":[' + data + ']}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(providers, "_lite_client", lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    cfg = providers.ProviderConfig("openai_compat", "http://localhost/v1", "", "model", lite_timing={})

    async def send():
        return [e async for e in stories._chat_events(providers.OpenAICompatAdapter(), cfg, [])]

    failed = (await send())[-1]
    assert len(requests) == 1 and failed.error_code == "MODEL_REFUSAL" and not failed.retryable
    assert "手动" in failed.error_message
    assert any(e.text == "到站了" for e in await send()) and len(requests) == 2

@pytest.mark.asyncio
async def test_lite_decline_rollback_then_manual_send_and_rewrite(client, monkeypatch):
    from tests.test_core_v2_api import ROOT, start

    headers, _, card = await start(client, monkeypatch, "retrycard")
    headers["X-XM-Core"] = "2"
    create = await client.post(ROOT, headers=headers, json={"card_id":card["card_id"], "core_protocol":3})
    path = ROOT + "/" + create.json()["id"]

    async def rows():
        return (await client.get(path + "/turns", headers=headers)).json()["items"]

    before = await rows()
    snapshots = []
    decline = "I cannot continue this story."

    async def stream(config, messages, **kw):
        snapshots.append(messages)
        if len(snapshots) in (1, 3):
            yield providers.LlmStreamEvent("text_delta", text="中断片段")
            yield providers.LlmStreamEvent("error", error_code="MODEL_REFUSAL", error_message="请手动重试")
            return
        yield providers.LlmStreamEvent("text_delta", text=decline if len(snapshots) == 2 else "灯亮了。")
        yield providers.LlmStreamEvent("done")

    monkeypatch.setattr(providers.provider_registry.get("mock"), "stream_chat", stream)
    payload = dict(content="进站", expected_head_id=before[-1]["id"], core_protocol=3)
    assert "手动重试" in (await client.post(path+"/chat/stream", headers=headers, json=payload)).text
    assert len(snapshots) == 1 and await rows() == before
    assert "turn_done" in (await client.post(path+"/chat/stream", headers=headers, json=payload)).text
    after = await rows()
    assert len(after) == len(before) + 2 and after[-1]["raw_content"] == decline
    url = path + "/turns/" + after[-1]["id"] + "/rewrite/stream"
    replace = dict(core_protocol=3, expected_revision=after[-1]["revision"], instruction="")
    assert "手动重试" in (await client.post(url, headers=headers, json=replace)).text
    assert len(snapshots) == 3 and await rows() == after
    assert "turn_done" in (await client.post(url, headers=headers, json=replace)).text
    final = await rows()
    assert len(final) == len(after) and final[-1]["id"] == after[-1]["id"]
    assert final[-1]["revision"] == 2 and final[-1]["raw_content"] == "灯亮了。"
    assert len(snapshots) == 4 and all(m == snapshots[0] for m in snapshots)


def test_view_marker_inside_author_panel_or_nested_example_is_not_a_mod_row():
    marker = "【视角|记录|作者的源文】"
    panel = "<details open><summary>设定</summary>\n" + marker + "\n</details>"
    raw = panel + "\n【视角|本轮|玩家提示】"
    ctx = build([turn(1, raw)], lite=True, prompt_mods=[pov_mod()])
    assert any(panel in m["content"] for m in ctx.messages)
    assert "玩家提示" not in str(ctx.messages)


def test_late_template_cue_does_not_suggest_reasoning_or_hidden_markup():
    template = "<Journal>内容</Journal> 必须在末尾给出，<think>草稿</think>不要展示。"
    hint = format_hint([template], "")
    assert "<Journal>" in hint and "<think>" not in hint
