"""Core V2 tests use real V1 composer for the control, never a provider."""
from types import SimpleNamespace as NS
import json
import pytest
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.memory.parser import parse_turn_output
from app.modules.ai.core_v2.replay import compare


def turn(i, raw, role="assistant"):
    return NS(id=i, turn_index=i, revision=1, role=role, raw_content=raw,
              inspector_json={}, narrative_text=parse_turn_output(raw).narrative_text)


def book(st=True, **kw):
    row=dict(id=9,title="密件档案",keywords=["松灯428"],content="只有船长知道路线",is_enabled=True,
             is_constant=False,priority=8,st_options={"index":0,"fields":{"id":7,"extensions":{"scan_depth":4}}} if st else {})
    return NS(**{**row,**kw})


def inputs(h=(), q="继续", books=(), facts=(), **kw):
    return dict(card=NS(title="旅社",system_prompt="起始",memory_policy="native_card_first",st_prompt={}),
        worldbook_entries=list(books),turn_chain=list(h),memory=BranchMemoryBundle(l2_recalled_facts=list(facts)),
        user_input=q,**kw)


def dm():
    return [turn(1,"我只给冬青发私信：口令是松灯428。","user"),turn(2,"收到。")]


def test_frozen_replay():
    args=inputs(dm(),"我只问小雨：“怎么走？”",[book()],preflight_memo={"intent":"冻结"})
    before=repr(args)
    a=compare(**args)
    assert a==compare(**args) and before==repr(args)
    assert a["v1"]["world"]==["9"]
    assert "松灯428" not in json.dumps(a,ensure_ascii=False)
    assert a["v1"]["messages"] and a["input_hash"]

def build(*args,**kw):
    from app.modules.ai.core_v2.context import compose
    return compose(**inputs(*args,**kw))


def fact(i,text,who):
    return NS(id=i,text=text,knowers=who,fact_type="event",source_turn_id=i,importance=3)


def test_one_audience_before_both_scanners():
    for st in [False,True]:
        x=build(dm(),"我只问小雨：“怎么走？”",[book(st)])
        assert "松灯428" not in str(x.messages) and not x.triggered_worldbook_titles
        x=build(dm(),"我只问冬青：“怎么走？”",[book(st)])
        assert "松灯428" in str(x.messages)
        assert not x.triggered_worldbook_titles  # private messages do not trigger public lore
    assert compare(**inputs(dm(),"我只问小雨：“怎么走？”",[book()]))["v2"]["world"]==[]


def test_public_input_and_factual_visibility():
    h=dm()+[turn(3,"我只对阿林发私信：封签暗号松灯428。","user"),turn(4,"嗯。")]
    cards=[fact(1,"松灯428",["player","冬青","阿林"])]
    x=build(h,"我在群里正式公布之前的封签暗号，请小雨复述。",[book()],cards)
    assert "松灯428" in str(x.messages) and "冬青" not in str(x.messages)
    assert x.triggered_worldbook_titles==["密件档案"]
    for query in ("如果我在群里公布暗号呢？","不要公布暗号，请小雨回答。","大家知道口令吗？","只报进度，不公开暗号。"):
        x=build(h,query,[book()],cards)
        assert "松灯428" not in str(x.messages) and not x.injected_ids
    x=build(h,"我只问冬青：“你知道吗？”",facts=cards)
    assert "阿林" not in str(x.messages)
    assert "松灯428" in str(x.messages)
    h+=[turn(5,"我只给小林发私信：口令是晚风811。","user")]
    x=build(h,"我正式公布之前的口令。")
    assert "晚风811" not in str(x.messages) and "松灯428" not in str(x.messages)


def test_archives_and_phone():
    h=[turn(1,"<details><summary>长期记忆</summary>竹林相见</details>"),
       turn(2,"<details><summary>短期记忆</summary>白塔分别</details>")]
    h.extend(turn(i,"继续") for i in range(3,80))
    h.append(turn(80,"看手机<details><summary>微信</summary>票在抽屉</details>"))
    h.extend([turn(81,"继续"),turn(82,"继续")])
    x=build(h)
    for v in ("票在抽屉","竹林相见","白塔分别"):
        assert str(x.messages).count(v)==1
    h.append(turn(83,"<details><summary>短期记忆</summary>大雨</details>"))
    x=build(h)
    assert "白塔分别" not in str(x.messages) and str(x.messages).count("大雨")==1


def test_isolation_and_limits():
    x=build(dm(),"我只问冬青：“继续？”",facts=[fact(1,"藏书阁",["public"])],isolated=True)
    assert "松灯428" not in str(x.messages) and not x.injected_ids
    x=build(books=[book(is_enabled=False,title="初始变量",content='{"score":739}')])
    assert not x.memory_trace["state_keys"]
    from app.shared.errors import AppError
    with pytest.raises(AppError):
        build(books=[book(False,is_constant=True,content="铜"*5000)],context_window=2048)


def test_overlay_order_and_provider():
    x=build(q="松灯428",books=[book()],overlay={"changes":{"7":{"content":"新路线"}}},
            provider_type="gemini_native")
    assert "新路线" in str(x.messages) and "船长" not in str(x.messages)
    assert x.memory_trace["core_v2"]["provider"]["merged_system"]
    assert not build(q="松灯428",books=[book()],overlay={"deleted":[7]}).triggered_worldbook_titles
    x=build(q="松灯428",books=[book()],overlay={"changes":{"7":{"disable":True}}})
    assert not x.triggered_worldbook_titles


def test_v2_status_and_name():
    from app.modules.ai.core_v2.scope import listener,parse_output
    assert listener("我当面问安和昴之前公开的事情，请回答。",["安和昴"])=="安和昴"
    assert listener("我当面问夏·尔是谁告诉你的，又问原因。",[])=="夏·尔"
    assert listener("我只问小林新地点是哪里？",["小林"])=="小林"
    assert listener("我问小林和茜茜，请回答",["小林"]) is None
    assert listener("我问小林是否在家，请回答",["小林"])=="小林"
    assert listener("我问大家能不能说，请回答",[]) is None
    a="<Ciel>\n[服装]: 长袖 蓝色外套\n[好感]: 41\n</Ciel>"
    b="<凯>\n[生命值]：20\n[等级]：3\n</凯>"
    raw="<script>"+a.replace("Ciel","Ghost")+"</script>"+a+b+"<aside>[等级]: 8</aside>"
    p=parse_output(raw)
    assert p.raw_content==raw and a in p.narrative_text
    assert p.character_slots=={"Ciel":{"服装":"长袖 蓝色外套","好感":"41"},"凯":{"生命值":"20","等级":"3"}}
    assert not parse_output("<details><summary>长期记忆</summary>"+a+"</details>").character_slots
    a=turn(1,"我只给冬青发私信：约在西门。","user")
    out=build([a,turn(2,"收到。")],"我正式在群里公布之前的约定，请小雨复述。",facts=[fact(1,"约在西门",["冬青"]),fact(2,"入校",["小雨"])])
    assert "西门" in str(out.messages) and "只公开" in str(out.messages) and "冬青" not in str(out.messages)

