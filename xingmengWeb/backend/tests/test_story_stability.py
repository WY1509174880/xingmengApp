"""Story WEB routing, Lite prompt projection and source boundaries."""
from types import SimpleNamespace as NS

import pytest

from app.config import get_settings
from app.modules.ai.core_v2.lite import instructions
from tests.test_core_v2 import build, turn, book
from tests.test_core_v2_api import ROOT, start

@pytest.mark.asyncio
async def test_regular_lite_pin_and_legacy(client, monkeypatch):
    h, old, data = await start(client, monkeypatch, "regularstory")
    monkeypatch.setattr(get_settings(), "core_v2_trials", False)
    h["X-XM-Core"] = "2"
    payload = dict(card_id=data["card_id"], core_protocol=3)
    created = (await client.post(ROOT, headers=h, json=payload)).json()
    assert created.get("core_protocol") == 3 and not created.get("core_v2_trial")
    url = ROOT + "/" + created["id"]
    monkeypatch.setattr(get_settings(), "story_lite_enabled", False)
    assert (await client.get(url, headers=h)).json()["core_protocol"] == 3
    assert not (await client.post(ROOT, headers=h, json=payload)).json().get("core_protocol")
    assert (await client.get(old, headers=h)).json()["core_v2_trial"]
    assert (await client.patch(url, headers=h, json={"title":"已有新档"})).status_code == 200
    chat = url + "/chat/stream"
    msg = dict(content="出发", core_protocol=3)
    assert (await client.post(chat, headers=h, json=msg)).status_code == 409
    turns = (await client.get(url+"/turns", headers=h)).json()["items"]
    msg["expected_head_id"] = turns[-1]["id"]
    assert "turn_done" in (await client.post(chat, headers=h, json=msg)).text
    assert (await client.post(chat, headers=h, json=msg)).status_code == 409
    assert (await client.post(chat, headers=h, json={"content":"旧客户端"})).status_code == 409
    monkeypatch.setattr(get_settings(), "story_lite_enabled", True)
    legacy = (await client.post(ROOT, headers=h, json={"card_id": data["card_id"]})).json()
    assert not legacy.get("core_protocol")
    assert (await client.post(ROOT, headers=h, json=data)).status_code == 403


def test_snapshot_falls_out_of_window_but_stays_scoped():
    mod = NS(mod_type="preset",config_json={"post":'use data-xm-recap'})
    note = '<details data-xm-recap="1"><summary>备忘</summary>松灯428只告诉了冬青</details>'
    old = note.replace("松灯428","已撤销")
    h = [turn(1, old), turn(2,"原始信封"+note)] + [
        turn(i, str(i)+"窗外雨滴"*90,"user" if i%2 else "assistant") for i in range(3,33)]
    def compose(**kw):
        return build(h, lite=True, context_window=2048, prompt_mods=[mod], books=[book()], **kw)
    ctx = compose()
    assert ctx.memory_trace["core_v2"]["audit"]["first_index"] > 2
    assert "原始信封" not in str(ctx.messages) and "已撤销" not in str(ctx.messages)
    assert str(ctx.messages).count("松灯428") == 1
    assert not ctx.triggered_worldbook_titles
    assert "松灯428" not in str(compose(isolated=True).messages)
    assert "松灯428" not in str(build(h,lite=True,context_window=2048).messages)
    assert str(build(h,lite=True,prompt_mods=[mod]).messages).count("松灯428")==1

def test_unknown_panels_untouched_and_no_duplicate_mod_snapshot():
    marker = '<details data-xm-recap="1"><summary>备忘</summary>松灯428</details>'
    mod = NS(mod_type="preset", config_json={"post": "data-xm-recap"})
    unknown = "<details><summary>人物记忆</summary>几点出门</details>"
    h = [turn(1,"出发"+unknown), turn(2,"回家"+marker+marker+unknown)]
    ctx = build(h, books=[book()], lite=True, prompt_mods=[mod])
    txt = str(ctx.messages)
    assert txt.count("松灯428")==1
    assert txt.count("几点出门")==2 and "出发" in txt and "回家" in txt
    assert not ctx.triggered_worldbook_titles
    assert build(h, "松灯428", books=[book()], lite=True).triggered_worldbook_titles
    assert h[1].raw_content.count(marker)==2

def test_lite_pov_and_no_double_checks():
    rule={"id":"pov", "rule":"保留原韵。"}
    out=instructions("standard",[rule, rule])
    assert out.triggered_check_ids.count("pov")==1
    assert "转述" in "".join(out.rules) and "假设" in "".join(out.rules)
    assert not instructions("off",[rule]).rules


@pytest.mark.asyncio
async def test_rewrite_preserves_protocol_and_overlay(client, db_session, monkeypatch):
    from app.db.models import StoryTurn
    from app.modules.ai.providers import provider_registry
    import uuid
    h, _, data = await start(client, monkeypatch, "storyrw")
    h["X-XM-Core"]="2"
    sess=(await client.post(ROOT,headers=h,json={"core_protocol":3,"card_id":data["card_id"]})).json()
    path=ROOT+"/"+sess["id"]
    async def rows():
        return (await client.get(path+"/turns",headers=h)).json()["items"]
    captured=[]
    adapter=provider_registry.get("mock")
    stream=adapter.stream_chat
    async def observe(cfg,messages,**kw):
        captured.append(messages)
        async for ev in stream(cfg,messages,**kw):
            yield ev
    monkeypatch.setattr(adapter,"stream_chat",observe)
    payload=dict(content="入场",expected_head_id=(await rows())[-1]["id"],core_protocol=3,
                 card_context="CARD113",world_overlay={"entries":[{"uid":7,"name":"临时","constant":True,"content":"BOOK315"}]})
    assert "turn_done" in (await client.post(path+"/chat/stream",headers=h,json=payload)).text
    tid=(await rows())[-1]["id"]
    rw=path+"/turns/"+tid+"/rewrite/stream"
    assert "turn_done" in (await client.post(rw,headers=h,json=dict(core_protocol=3,expected_revision=1))).text
    assert len(captured)==2 and captured[0]==captured[1]
    assert str(captured[1]).count("BOOK315")==str(captured[1]).count("CARD113")==1
    row=await db_session.get(StoryTurn,uuid.UUID(tid))
    assert row.inspector_json["pipeline"]["version"]==3 and row.revision==2
    assert row.inspector_json["extraction"]["status"]=="disabled"
    assert (await client.post(rw,headers=h,json=dict(core_protocol=3,expected_revision=1))).status_code==409
    assert len(captured)==2

    stale = dict(raw_content="改写错误副本", expected_revision=1,branch_id=sess["active_branch_id"])
    assert (await client.patch(path+"/turns/"+tid,headers=h,json=stale)).status_code==409
    edited = dict(stale,raw_content="<b>定稿</b>",expected_revision=2)
    assert (await client.patch(path+"/turns/"+tid,headers=h,json=edited)).status_code==200
    result=(await rows())[-1]
    assert result["revision"]==3 and result["raw_content"]=="<b>定稿</b>"
    assert "pipeline" not in row.inspector_json and "memory_trace" not in row.inspector_json
    assert len(captured)==2

@pytest.mark.asyncio
async def test_main_stream_author_card_and_st_edit(client, db_session, monkeypatch):
    import uuid
    from app.db.models import StoryTurn, Card
    from tests.conftest import register_user
    h, _, data = await start(client, monkeypatch, "storywriter")
    monkeypatch.setattr(get_settings(), "core_v2_trials", False)
    card = await db_session.get(Card,uuid.UUID(data["card_id"]))
    card.visibility = "public"
    await db_session.commit()
    h, _ = await register_user(client,"storyplayer")
    h["X-XM-Core"]="2"
    create=await client.post(ROOT,headers=h,json=dict(card_id=data["card_id"],core_protocol=3))
    assert create.status_code == 201 and create.json().get("core_protocol")==3
    path=ROOT+"/"+create.json()["id"]
    branch=create.json()["active_branch_id"]
    async def rows():
        return (await client.get(path+"/turns",headers=h)).json()["items"]
    initial=(await rows())[0]
    payload=dict(content="出发",core_protocol=3,branch_id=branch,expected_head_id=initial["id"],expected_head_revision=1)
    assert "turn_done" in (await client.post(path+"/chat/stream",headers=h,json=payload)).text
    last=(await rows())[-1]
    markup='<details><summary>人物记忆</summary>沉默</details><script>void 0</script>'
    edit=dict(branch_id=branch,changes=[dict(turn=last["id"],revision=1,message=markup,is_hidden=True)])
    assert (await client.post(path+"/st-messages",headers=h,json=edit)).status_code==200
    row=await db_session.get(StoryTurn,uuid.UUID(last["id"]))
    assert "pipeline" not in row.inspector_json and "memory_trace" not in row.inspector_json
    assert row.raw_content==row.narrative_text==markup
    stale=dict(payload,expected_head_id=last["id"])
    assert (await client.post(path+"/chat/stream",headers=h,json=stale)).status_code==409
    rw=path+"/turns/"+last["id"]+"/rewrite/stream"
    resp=await client.post(rw,headers=h,json=dict(core_protocol=3,expected_revision=2,branch_id=branch))
    assert "turn_done" in resp.text and (await rows())[-1]["st"]["is_hidden"]


@pytest.mark.asyncio
async def test_structured_refusal_is_not_a_story_turn(monkeypatch):
    import httpx
    from app.modules.ai import providers
    from app.modules.stories import router as stories
    def handler(req):
        return httpx.Response(200,text='data: {"choices":[{"delta":{"content":"半条"}}]}\n\ndata: {"choices":[{"delta":{"refusal":"declined"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
    monkeypatch.setattr(providers,"_lite_client",lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    cfg=providers.ProviderConfig("openai_compat","http://localhost/v1","","model",lite_timing={})
    evs=[e async for e in stories._chat_events(providers.OpenAICompatAdapter(),cfg,[])]
    assert evs[-1].kind=="error" and evs[-1].error_code=="MODEL_REFUSAL"


def test_styled_recap_survives_missing_turn_ignores_partial():
    mod = NS(mod_type="preset",config_json={"post":'data-xm-recap'})
    note='<details open class="story" data-xm-recap="1"><summary>备忘</summary>原始车票425</details>'
    h = [turn(1,note), turn(2,'<details data-xm-recap="1"><summary>备忘</summary>残缺')] + [
        turn(i, str(i)+"桥下雨点"*90,"user" if i%2 else "assistant") for i in range(3,33)]
    r=build(h,lite=True,context_window=2048,prompt_mods=[mod])
    assert str(r.messages).count("原始车票425")==1 and "残缺" not in str(r.messages)
    assert r.memory_trace["core_v2"]["audit"]["recap_restored"]

@pytest.mark.parametrize("level",["standard","strict"])
def test_knowledge_panel_does_not_echo_unknown_secret(level):
    rules=instructions(level,[]).rules
    combined="".join(rules)
    assert "未知者" in combined and "秘密原文" in combined
    assert "从未发生" in combined
    testprompt=build([turn(1,"甲本人收到的原文PROBE916")],lite=True,check_rules=rules)
    assert str(testprompt.messages).count("秘密原文")==1
    assert "PROBE916" in str(testprompt.messages)

def test_lite_preserves_constant_templates_without_overriding_card_limit():
    def entry(n,content,requested=0):
        return book(id=n, title=str(n), priority=30-n, content=content, is_constant=True,
                    st_options={"index":n, "token_budget":requested,
                                "fields":{"id":n,"extensions":{"position":4,"depth":0}}})
    rows=[entry(1,'序'*390),entry(2,'附录结尾'+'墨'*210)]
    result=build(books=rows,lite=True,context_window=2048)
    assert "附录结尾" in str(result.messages)
    assert "附录结尾" not in str(build(books=rows,lite=False,context_window=2048).messages)
    rows[0]=entry(1,'序'*390,512)
    assert "附录结尾" not in str(build(books=rows,lite=True,context_window=2048).messages)
    rows[0]=entry(1,'序'*2300)
    assert "附录结尾" in str(build(books=rows,lite=True,context_window=2048).messages)
