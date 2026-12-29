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
