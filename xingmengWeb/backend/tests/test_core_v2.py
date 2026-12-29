"""Core V2 tests use real V1 composer for the control, never a provider."""

from types import SimpleNamespace as NS
import json
import pytest
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.memory.parser import parse_turn_output
from app.modules.ai.core_v2.replay import compare


def turn(i, raw, role="assistant"):
    return NS(
        id=i,
        turn_index=i,
        revision=1,
        role=role,
        raw_content=raw,
        inspector_json={},
        narrative_text=parse_turn_output(raw).narrative_text,
    )


def book(st=True, **kw):
    row = dict(
        id=9,
        title="密件档案",
        keywords=["松灯428"],
        content="只有船长知道路线",
        is_enabled=True,
        is_constant=False,
        priority=8,
        st_options={"index": 0, "fields": {"id": 7, "extensions": {"scan_depth": 4}}} if st else {},
    )
    return NS(**{**row, **kw})


def inputs(h=(), q="继续", books=(), facts=(), **kw):
    return dict(
        card=NS(title="旅社", system_prompt="起始", memory_policy="native_card_first", st_prompt={}),
        worldbook_entries=list(books),
        turn_chain=list(h),
        memory=BranchMemoryBundle(l2_recalled_facts=list(facts)),
        user_input=q,
        **kw,
    )


def dm():
    return [turn(1, "我只给冬青发私信：口令是松灯428。", "user"), turn(2, "收到。")]


def test_frozen_replay():
    args = inputs(dm(), "我只问小雨：“怎么走？”", [book()], preflight_memo={"intent": "冻结"})
    before = repr(args)
    a = compare(**args)
    assert a == compare(**args) and before == repr(args)
    assert a["v1"]["world"] == ["9"]
    assert "松灯428" not in json.dumps(a, ensure_ascii=False)
    assert a["v1"]["messages"] and a["input_hash"]


def build(*args, **kw):
    from app.modules.ai.core_v2.context import compose

    return compose(**inputs(*args, **kw))


def fact(i, text, who):
    return NS(id=i, text=text, knowers=who, fact_type="event", source_turn_id=i, importance=3)


def test_role_perspective_belongs_to_model():
    for st in [False, True]:
        for query in [
            "我只问小雨：怎么走？",
            "我只问冬青：怎么走？",
            "假如我公开之前的口令呢？",
            "大家一起回答",
        ]:
            result = build(dm(), query, [book(st)])
            assert result.messages[-1]["content"] == query
            assert "我只给冬青发私信：口令是松灯428。" in str(result.messages)
            assert result.triggered_worldbook_titles == ["密件档案"]
            assert result.memory_trace["core_v2"]["perspective"] == "model"
            assert "target" not in result.memory_trace


def test_disclosures_stay_separate_and_do_not_invent_knowers():
    facts = [
        fact(1, "封签未拆", ["player", "阿冬"]),
        fact(2, "封签未拆", ["player", "阿青"]),
        fact(3, "集合地点改变", []),
    ]
    assert not build(facts=facts).injected_ids
    x = build([turn(1, "之前的事件")], q="请相互讲讲经过。", facts=facts)
    assert x.injected_ids == ["1", "2", "3"]
    assert "player、阿冬" in str(x.messages) and "player、阿青" in str(x.messages)
    assert "未标注" in str(x.messages)
    assert "阿冬、阿青" not in str(x.messages)


def test_summary_and_mod_notes_preserve_perspective():
    h = dm() + [
        turn(3, "给我看看笔记。", "user"),
        turn(4, "【手记|保密】<details><summary>长期记忆</summary>口令松灯428</details>"),
    ]
    x = build(h, "其他人进来了。")
    assert "【手记|保密】" in str(x.messages) and "口令松灯428" in str(x.messages)
    assert "未参与的私信" not in str(x.messages)


def test_archives_and_phone():
    h = [
        turn(1, "<details><summary>长期记忆</summary>竹林相见</details>"),
        turn(2, "<details><summary>短期记忆</summary>白塔分别</details>"),
    ]
    h.extend(turn(i, "继续") for i in range(3, 80))
    h.append(turn(80, "看手机<details><summary>微信</summary>票在抽屉</details>"))
    h.extend([turn(81, "继续"), turn(82, "继续")])
    x = build(h)
    for v in ("票在抽屉", "竹林相见", "白塔分别"):
        assert str(x.messages).count(v) == 1
    h.append(turn(83, "<details><summary>短期记忆</summary>大雨</details>"))
    x = build(h)
    assert "白塔分别" not in str(x.messages) and str(x.messages).count("大雨") == 1


def test_isolation_and_limits():
    x = build(dm(), "我只问冬青：“继续？”", facts=[fact(1, "藏书阁", ["public"])], isolated=True)
    assert "松灯428" not in str(x.messages) and not x.injected_ids
    x = build(books=[book(is_enabled=False, title="初始变量", content='{"score":739}')])
    assert not x.memory_trace["state_keys"]
    from app.shared.errors import AppError

    with pytest.raises(AppError):
        build(books=[book(False, is_constant=True, content="铜" * 5000)], context_window=2048)


def test_overlay_order_and_provider():
    x = build(
        q="松灯428",
        books=[book()],
        overlay={"changes": {"7": {"content": "新路线"}}},
        provider_type="gemini_native",
    )
    assert "新路线" in str(x.messages) and "船长" not in str(x.messages)
    assert x.memory_trace["core_v2"]["provider"]["merged_system"]
    assert not build(q="松灯428", books=[book()], overlay={"deleted": [7]}).triggered_worldbook_titles
    x = build(q="松灯428", books=[book()], overlay={"changes": {"7": {"disable": True}}})
    assert not x.triggered_worldbook_titles


def test_v2_explicit_xml_status():
    from app.modules.ai.core_v2.history import parse_output

    a = "<Ciel>\n[服装]: 长袖 蓝色外套\n[好感]: 41\n</Ciel>"
    b = "<凯>\n[生命值]：20\n[等级]：3\n</凯>"
    raw = "<script>" + a.replace("Ciel", "Ghost") + "</script>" + a + b + "<aside>[等级]: 8</aside>"
    p = parse_output(raw)
    assert p.raw_content == raw and a in p.narrative_text
    assert p.character_slots == {
        "Ciel": {"服装": "长袖 蓝色外套", "好感": "41"},
        "凯": {"生命值": "20", "等级": "3"},
    }
    assert not parse_output("<details><summary>长期记忆</summary>" + a + "</details>").character_slots


def test_rollover_nested_empty_and_marked_memory():
    h = [
        turn(
            1, "<details><summary>档案</summary><details><summary>短期记忆</summary>早晨</details></details>"
        ),
        turn(2, "LONG_TERM_MEMORY_START初遇LONG_TERM_MEMORY_END"),
        turn(3, "<details><summary>短期记忆</summary></details>"),
    ]
    h.extend(turn(i, "继续") for i in range(4, 90))
    result = build(h)
    assert "早晨" not in str(result.messages)
    assert str(result.messages).count("初遇") == 1


def test_depth_timer_overlay_and_presets():
    opts = {
        "fields": {"id": 7, "extensions": {"sticky": 3, "position": 4, "depth": 0, "scan_depth": 1}},
        "index": 0,
    }
    rows = [book(st_options=opts), book(id=10, content="另一书", st_options=opts)]
    mods = [NS(id=i, mod_type="preset", config_json=dict(post="尾声")) for i in ["a", "b"]]
    x = build(q="松灯428", books=rows, overlay={"changes": {"9": {"content": "改后"}}}, prompt_mods=mods)
    assert x.messages[-1]["content"] == "尾声" and "改后" in str(x.messages[-3:])
    assert "另一书" in str(x.messages) and "船长" not in str(x.messages)
    h = turn(1, "雨停了")
    h.inspector_json = {"wi_timers": x.wi_timers}
    y = build([h], books=rows, provider_type="anthropic_native")
    assert [t["reason"] for t in y.worldbook_trace] == ["sticky", "sticky"]
    assert y.memory_trace["core_v2"]["provider"]["position_degraded"]
    assert not build(
        q="松灯428", books=[book(st_options={"fields": {"extensions": {"position": 7}}, "index": 1})]
    ).triggered_worldbook_titles


def test_scan_filtered_choice_and_public_var():
    mods = [
        NS(
            id="p",
            mod_type="regex",
            config_json=dict(placement=[2], scope="prompt", find_regex="旧路", replace_string="松灯428"),
        )
    ]
    h = turn(1, "旧路")
    state = turn(2, '<UpdateVariable>_.set("金钱", 99);</UpdateVariable>')
    x = build([h], books=[book()], prompt_mods=mods, state_chain=[h, state])
    assert x.triggered_worldbook_titles and "99" in str(x.messages)
    assert h.raw_content == "旧路"
    assert not build(q="<script>松灯428</script>", books=[book()]).triggered_worldbook_titles


def test_prompt_only_mod_is_not_required_to_be_orm():
    h = [turn(1, "旧路")]
    mods = [NS(scope="prompt", placement=[2], find_regex="旧路", replace_string="新路")]
    assert "新路" in str(build(h, prompt_mods=mods).messages)
