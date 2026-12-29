import json
import uuid
from types import SimpleNamespace as NS

import pytest

from app.db.models import MemorySummary, MemoryStateSnapshot
from app.modules.ai.composer import compose_prompt
from app.modules.ai.world_info import select, insert_depth
from app.modules.cards.st_parser import parse_st_card_payload
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.stories.st_state import patch_warning, update
from tests.conftest import register_user
from tests.test_st_operations import session_for


def entry(uid, text, keys=None, **extra):
    return dict(id=uid, comment=text, keys=keys or [], constant=keys is None, enabled=True,
                content=text, extensions=extra, insertion_order=100-uid)


def book(*items):
    card = parse_st_card_payload(dict(name="北塔", description="守夜", character_book=dict(
        entries=list(items), recursive_scanning=True)))
    for i, item in enumerate(card.worldbook_entries):
        item.id = str(i)
    return card


def resolve(card, text, turns=(), budget=1000):
    return select(card.worldbook_entries, turns, text, budget, lambda s:s)


def test_roles_depth_and_macros():
    card = book(entry(0, "夜色", position=4, depth=1, role=2),
                entry(1, "署名{{user}}", position=4, depth=0, role=0),
                entry(2, "{{char}}", position=0))
    messages = compose_prompt(card=card, worldbook_entries=card.worldbook_entries, memory=BranchMemoryBundle(),
                              user_input="出发", turn_chain=[], player_name="旅人").messages
    assert messages[-3:] == [dict(role="assistant", content="夜色"),dict(role="user", content="出发"),
                             dict(role="system",content="署名旅人")]
    assert "北塔" in messages[0]["content"]
    history = [dict(content=str(n)) for n in range(4)]
    tail = insert_depth(history, dict(content="now"), [(3,"user","A"),(3,"system","B"),(0,"system","C")])
    assert [x["content"] for x in history+tail] == ["0","1","A","B","2","3","now","C"]


def test_scan_scope_secondary_recursion_and_group():
    primary=entry(0,"老船",["/dock/i"])
    primary.update(selective=True,secondary_keys=["地图","罗盘"])
    primary["extensions"]["selectiveLogic"]=3
    card = book(primary,entry(1,"远航",["老船"]),entry(2,"滞留",["老船"],exclude_recursion=True))
    assert resolve(card,"DOCK 地图").trace == []
    assert resolve(card,"DOCK地图和罗盘").trace == []
    primary["extensions"]["match_whole_words"]=False
    assert resolve(book(primary),"DOCK地图和罗盘").trace
    primary["extensions"]["match_whole_words"]=True
    assert [r["reason"] for r in resolve(card,"DOCK 地图和罗盘").trace] == ["key","recursive"]
    card = book(entry(0,"不触发",probability=0),entry(1,"优先",group="天气",group_override=True),
                entry(2,"互斥",group="天气"),entry(3,"超长"*2000))
    choice=resolve(card,"")
    assert choice.after==["优先"] and choice.trace[-1]["reason"]=="budget"


def test_substitute_names_and_comments_before_budget_and_recursion():
    card = book(entry(0, "{{// unused secret }}<user> <bot>"),
                entry(1, "ghost", ["secret"]), entry(2, "key", ["Keeper"]))
    result = select(card.worldbook_entries, [], "go", 20, lambda s: s,
                    character="Keeper", count=len)
    assert result.after == ["key", "User Keeper"]
    assert [r["reason"] for r in result.trace] == ["constant", "recursive"]


def test_prompt_exclusions_apply_before_world_info_without_mutating_history():
    card = book(entry(0, "triggered", ["Beacon"]))
    raw = "Hello <note>Beacon</note>."
    turn = NS(role="assistant", id="first", raw_content=raw, narrative_text=raw, inspector_json={})
    cfg = dict(scope="prompt", placement=[2], find_regex=r"/<note>.*?<\/note>/gs",
               replace_string="", min_depth=1, max_depth=1)
    def compose(**changes):
        return compose_prompt(card=card, worldbook_entries=card.worldbook_entries,
                              memory=BranchMemoryBundle(), turn_chain=[turn], user_input="continue",
                              prompt_mods=[NS(mod_type="regex", config_json={**cfg, **changes})])
    result = compose()
    assert not result.worldbook_trace
    assert [m["content"] for m in result.messages if m["role"] == "assistant"] == ["Hello ."]
    assert turn.raw_content == raw
    for changes in (dict(min_depth=2), dict(max_depth=0), dict(scope="display"),
                    dict(placement=[1]), dict(disabled=True), dict(find_regex="/[/g")):
        assert compose(**changes).worldbook_trace


def test_clock_replays_only_on_same_branch():
    card=book(entry(0,"入场",["灯塔"],sticky=2,cooldown=2,scan_depth=1))
    def turns(timers,n):
        return [NS(id=k,role="assistant",raw_content="散步",inspector_json={"wi_timers":timers}) for k in range(n)]
    first=resolve(card,"灯塔")
    assert first.timers=={"0":1}
    assert resolve(card,"远处",turns(first.timers,2)).trace[0]["reason"]=="sticky"
    assert not resolve(card,"灯塔",turns(first.timers,4)).trace
    assert resolve(card,"灯塔",turns(first.timers,6)).trace
    assert not resolve(card,"远处",turns({},2)).trace


def test_malformed_patch_never_invents_a_balance():
    raw='<UpdateVariable><JSONPatch>[{"op":"delta","path":"/gold","value":2}</JSONPatch></UpdateVariable>'
    assert patch_warning(raw)[0]["code"]=="ST_INVALID_PATCH"
    assert update({"gold":3},raw)=={"gold":3}
    assert not patch_warning('<JSONPatch>[]</JSONPatch>')


@pytest.mark.asyncio
async def test_private_source_is_exact_and_owner_only(client):
    auth,_=await register_user(client,"source_owner")
    other,_=await register_user(client,"source_other")
    data=json.dumps({"name":"云港","first_mes":"夜航","extensions":{"unknown":{"untouched":100}}}).encode()
    r=await client.post("/api/v1/cards/import/st",headers=auth,files={"file":("input.json",data,"application/json")})
    assert r.is_success
    url="/api/v1/cards/"+r.json()["id"]+"/st-source"
    assert (await client.get(url,headers=other)).status_code==404
    assert (await client.get(url,headers=auth)).content==data


@pytest.mark.asyncio
async def test_fork_does_not_inherit_future_or_mutate_ancestor(client,db_session):
    h,url,main=await session_for(client,"fork_clock")
    await client.post(url+"/chat/stream",headers=h,json={"content":"开门"})
    async def turns(b):
        return (await client.get(url+"/turns",headers=h,params={"branch_id":b})).json()["items"]
    old=await turns(main)
    sid=uuid.UUID(url.split("/")[-1])
    for idx in (1,3):
        db_session.add(MemorySummary(session_id=sid,branch_id=uuid.UUID(main),start_turn_index=1,
                        end_turn_index=idx,summary_text="未来秘密" if idx==3 else "出发"))
        db_session.add(MemoryStateSnapshot(session_id=sid,branch_id=uuid.UUID(main),
                        turn_id=uuid.UUID(old[idx-1]["id"]),turn_revision=1,character_name="旅人",
                        slots_json={"物品":idx},source="parsed"))
    await db_session.commit()
    b=(await client.post(url+"/branches",headers=h,json={"fork_from_turn_id":old[0]["id"],"name":"早晨"})).json()["id"]
    memory=(await client.get(url+"/memory",headers=h,params={"branch_id":b})).json()
    assert "未来秘密" not in str(memory) and "出发" in str(memory)
    assert memory["l1_states"][0]["slots_json"]["物品"]==1
    r=await client.patch(url+"/turns/"+old[0]["id"],headers=h,json={"raw_content":"改为晚间"})
    assert r.is_success and r.json()["id"]!=old[0]["id"]
    assert (await turns(b))[0]["raw_content"]=="改为晚间"
    assert await turns(main)==old
