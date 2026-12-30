"""Release gates. Use only disposable databases and the local test provider."""
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db.models import Card, CommunityPost, StoryBook, StoryBranch, StoryTurn, User
from app.modules.ai.providers import LlmStreamEvent, provider_registry
from tests.conftest import register_user

pytestmark = pytest.mark.asyncio
API = "/api/v1"
CARDS = API + "/cards"
SESS = API + "/sessions"
BOOKS = API + "/books"


async def test_excerpt_only_atomic_publish(client, db_session, monkeypatch):
    db = db_session
    h, me = await register_user(client, "bookscope")
    other, _ = await register_user(client, "bookother")
    card = (await client.post(CARDS, headers=h, json={"title":"旅途"})).json()
    se = (await client.post(SESS, headers=h, json={"card_id":card["id"]})).json()
    sid, bid = UUID(se["id"]), UUID(se["active_branch_id"])
    branch = await db.get(StoryBranch, bid)
    ids = []
    for i in range(50):
        t = StoryTurn(id=uuid4(),session_id=sid, branch_id=bid, turn_index=i+1,
                      parent_turn_id=ids[-1] if ids else None, role="assistant",
                      raw_content=f"段落{i:02d}<details>私密手记</details>",
                      stage_state_json={"cg_url":"private.png"}, inspector_json={"st":{"is_hidden":i==9}})
        db.add(t)
        await db.flush()
        ids.append(t.id)
    branch.head_turn_id=ids[-1]
    branch.turn_count=50
    legacy=StoryBook(author_id=UUID(me["user_id"]),session_id=sid,branch_id=bid,
                     visibility="community",title="旧书",chapters_json=[{"text":"未选择"}])
    db.add(legacy)
    await db.commit()
    monkeypatch.setattr(get_settings(),"community_excerpts",True)
    assert (await client.get(f"{BOOKS}/{legacy.id}/export.html")).status_code==403
    assert (await client.get(BOOKS)).json()["items"]==[]
    payload=dict(session_id=str(sid),title="书摘")
    async def draft(*turns):
        return await client.post(BOOKS,headers=h,json={**payload,"turn_ids":list(map(str,turns))})
    for case in [(),(ids[9],),(ids[1],ids[1]),(uuid4(),)]:
        assert (await draft(*case)).status_code in (409,422)
    result=(await draft(ids[46],ids[3])).json()
    assert [c["text"] for c in result["chapters"]]==["段落03","段落46"]
    url=BOOKS+"/"+result["id"]
    assert (await client.get(url+"/export.html")).status_code==403
    assert (await client.post(url+"/publish",headers=other)).status_code==404
    monkeypatch.setattr(get_settings(),"community_excerpts",False)
    assert (await client.post(url+"/publish",headers=h)).status_code==403
    monkeypatch.setattr(get_settings(),"community_excerpts",True)
    for _ in range(2):
        assert (await client.post(url+"/publish",headers=h)).status_code==200
    assert await db.scalar(select(func.count()).select_from(CommunityPost))==1
    feed = API + "/community/posts"
    assert len((await client.get(feed)).json()["items"])==1
    monkeypatch.setattr(get_settings(),"community_excerpts",False)
    assert not (await client.get(feed)).json()["items"]
    assert (await client.get(feed+"/"+result["id"]+"/comments")).status_code==404
    assert (await client.get(url+"/export.html")).status_code==403
    monkeypatch.setattr(get_settings(),"community_excerpts",True)
    text=(await client.get(url+"/export.html")).text
    assert text.count("段落")==2 and "private.png" not in text and "私密手记" not in text
    assert (await client.delete(url,headers=h)).status_code==200
    assert (await client.get(url+"/export.html")).status_code==404
    assert not (await client.get(API+"/community/posts")).json()["items"]
    draft2=(await draft(ids[3])).json()
    (await db.get(StoryTurn,ids[3])).revision+=1
    await db.commit()
    assert (await client.post(BOOKS+"/"+draft2["id"]+"/publish",headers=h)).status_code==409


async def test_visibility_and_mod(client,db_session):
    h,_=await register_user(client,"s0author")
    other,_=await register_user(client,"s0player")
    reviewer,who=await register_user(client,"s0review")
    (await db_session.get(User,UUID(who["user_id"]))).role="moderator"
    await db_session.commit()
    payload=dict(title="档案",system_prompt="剧透",first_message="首句",opening_html="<button>开始</button>",
                 planted_threads_json=[{"one_liner":"剧透"}],opening_schema_json={"_st_prompt":"剧透"},
                 theater_manifest_json={"private_props":[{"key":"prop","fact_text":"剧透"}]})
    card=(await client.post(CARDS,headers=h,json=payload)).json()
    assert card["visibility"]=="draft"
    url=CARDS+"/"+card["id"]
    for headers in ({},other,reviewer):
        assert (await client.get(url,headers=headers)).status_code==403
    assert (await client.patch(url,headers=h,json={"visibility":"public"})).status_code==200
    for headers in ({},other,reviewer):
        r=await client.get(url,headers=headers)
        assert "剧透" not in r.text and r.json()["opening_html"]==payload["opening_html"]
    assert (await client.get(url,headers=h)).json()["system_prompt"]=="剧透"
    await client.patch(url,headers=h,json={"visibility":"draft"})
    assert (await client.get(url,headers=other)).status_code==403
    mods=API+"/mods"
    mid=(await client.post(mods,headers=h,json={"name":"提醒","mod_type":"preset","config_json":{"prompt":"test"}})).json()["id"]
    change=mods+"/"+mid+"/visibility"
    assert mid not in (await client.get(mods)).text
    assert mid in (await client.get(mods,headers=h)).text
    assert (await client.patch(change,headers=other,json={"public":True})).status_code==404
    for value in (True,False):
        assert (await client.patch(change,headers=h,json={"public":value})).status_code==200
        assert (mid in (await client.get(mods,headers=other)).text)==value


async def test_paged_catalog(client,db_session):
    _,me=await register_user(client,"s0pages")
    for i in range(120):
        db_session.add(Card(author_id=UUID(me["user_id"]),title=f"题材{i}",slug=f"work{i}",visibility="public",
                           tags=["夜色"] if i%4==0 else ["夜色之中"]))
    await db_session.commit()
    found=[]
    for offset in [0,11,22]:
        r=(await client.get(CARDS,params=dict(tag="夜色",offset=offset,limit=11))).json()
        assert r["has_more"]==(offset!=22)
        found.extend(c["slug"] for c in r["items"])
    assert len(found)==len(set(found))==30


async def test_lite_stage_private_read_and_fork(client,monkeypatch):
    h,_=await register_user(client,"s0stage")
    cfg=get_settings()
    monkeypatch.setattr(cfg,"core_v2_trials",True)
    manifest={"private_props":[{"key":"a","fact_text":"月台密码427"}]}
    card=(await client.post(CARDS,headers=h,json=dict(title="夜车",card_mode="native_theater",
          summary="简介",first_message="真实开场",theater_manifest_json=manifest))).json()
    body=dict(card_id=card["id"],core_lite_trial=True,opening_text="简介")
    assert (await client.post(SESS,headers=h,json=body)).status_code==400
    monkeypatch.setattr(cfg,"lite_stage_trials",True)
    s=(await client.post(SESS,headers=h,json=body)).json()
    url=SESS+"/"+s["id"]
    main=s["active_branch_id"]
    h["X-XM-Core"]="2"
    async def turns():
        return (await client.get(url+"/turns",headers=h)).json()["items"]
    assert (await turns())[0]["raw_content"]=="真实开场"
    prompts=[]
    async def stream(conf,messages):
        prompts.append(str(messages))
        yield LlmStreamEvent("text_delta",text="知道了。")
        yield LlmStreamEvent("done")
    monkeypatch.setattr(provider_registry.get("mock"),"stream_chat",stream)
    async def send(b):
        r=await client.post(url+"/chat/stream",headers=h,json=dict(content="你看到了吗",branch_id=b,core_protocol=3))
        assert "event: turn_done" in r.text, r.text[-240:]
    assert (await client.get(url+"/props/a",headers=h)).json()["text"]=="月台密码427"
    await send(main)
    assert "月台密码" not in prompts[-1]
    turn=(await turns())[-1]
    fork=(await client.post(url+"/branches",headers=h,json=dict(name="展示",fork_from_turn_id=turn["id"]))).json()["id"]
    async def reveal(b):
        return await client.post(url+"/stage-action",headers=h,json=dict(branch_id=b,action_type="reveal_prop",prop_key="a"))
    assert (await reveal(main)).status_code==409
    assert (await reveal(fork)).status_code==200
    await send(fork)
    assert "月台密码427" in prompts[-1]
    assert (await turns())[-1]["stage_state_json"]["revealed_props"]==["a"]
    assert (await client.post(url+"/branches/"+main+"/activate",headers=h)).status_code==200
    await send(main)
    assert "月台密码" not in prompts[-1] and not (await turns())[-1]["stage_state_json"].get("revealed_props")
