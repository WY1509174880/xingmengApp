from types import SimpleNamespace as NS
import pytest
from app.modules.ai.composer import compose_prompt
from app.modules.ai.providers import BaseLlmAdapter, LlmStreamEvent, ProviderConfig
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.memory.parser import parse_turn_output
from app.worker import _memory_reply


def turn(i, text):
    return NS(id=i, role="assistant", raw_content=text, narrative_text=parse_turn_output(text).narrative_text,
              inspector_json={}, turn_index=i, revision=1)


def compose(history, facts=(), **kw):
    c = NS(title="群像", memory_policy="native_card_first", system_prompt="起始", st_prompt=kw.pop("st", {}))
    m = BranchMemoryBundle(l2_recalled_facts=list(facts))
    return compose_prompt(card=c, worldbook_entries=[], memory=m, turn_chain=history,
                          user_input=kw.pop("action","继续"), **kw)


def fact(i, text, who):
    return NS(id=i, text=text, knowers=who, fact_type="event", source_turn_id=i, importance=3)


@pytest.mark.asyncio
async def test_failed_stream_not_empty_extraction():
    class Broken(BaseLlmAdapter):
        async def stream_chat(self, *args, **kw):
            yield LlmStreamEvent("error",error_code="upstream",error_message="HTTP 500")
    with pytest.raises(RuntimeError, match="500"):
        await Broken().complete_json(ProviderConfig("test","","","x"), [])


def test_long_extraction_keeps_tail_and_splits_author_memory():
    panel = "<details><summary>长期记忆</summary>旧事复述</details><details><summary>状态</summary>体力：37</details>"
    text = _memory_reply(NS(narrative_text="首句"+"长"*5000+"最后收到了钥匙",state_block_raw=panel))
    assert len(text)<=3200 and "最后收到了钥匙" in text and "体力" in text and "旧事复述" not in text


def test_scoped_and_folded_injection_trace():
    fs=[fact(1,"钟楼竣工",["public"]),fact(2,"密钥壹",["甲"]),fact(3,"密钥贰",["乙"])]
    out=compose([turn(i,"睡觉") for i in range(4,45)],fs,action="乙，你记得钟楼吗？")
    assert "钟楼竣工" in str(out.messages) and "密钥壹" not in str(out.messages)
    assert "密钥贰" in str(out.messages)
    assert set(out.injected_ids)=={"1","3"}


def test_author_panels_survive_folding_without_double_render():
    panel="<details><summary>星记忆回廊</summary><details><summary>长期记忆</summary>北塔落成</details>短期记忆：看海</details>"
    hist=[turn(1,"正文"+panel),turn(2,"散步"),turn(3,"归来")]
    out=compose(hist,[fact(1,"北塔落成",["public"])])
    assert str(out.messages).count("北塔落成")==1 and "看海" in str(out.messages)
    assert parse_turn_output("正文"+panel).narrative_text=="正文"
    assert hist[0].raw_content.endswith(panel)


def test_status_owners():
    p=parse_turn_output("<details><summary>甲 · 状态</summary>体力：7</details><details><summary>乙 · 状态</summary>体力：3</details>")
    assert p.parsed_slots == {} and p.character_slots=={"甲":{"体力":"7"},"乙":{"体力":"3"}}


def test_macro_depth_post_hidden_state():
    hidden=turn(1,'<UpdateVariable>_.set("coin",7);</UpdateVariable>隐私')
    st={"post":"余{{getvar::coin}}","depth":{"prompt":"值{{get_variable::stat_data.coin}}","depth":1}}
    out=compose([turn(2,"经过")],st=st,state_chain=[hidden],check_rules=["核对"])
    text="".join(m["content"] for m in out.messages)
    assert "余7" in text and "值7" in text and "隐私" not in text
    assert text.index("核对")>text.index("经过")


def test_st_budget_export_alias():
    from tests.test_st_reference import resolve,book,entry
    assert resolve(book(entry(0,"大"*200),entry(1,"豁免",ignore_budget=True)),"",budget=30).after==["豁免"]

@pytest.mark.asyncio
async def test_auto_public_history_preserves_revision_and_privacy(client,db_session):
    from tests.conftest import register_user
    from sqlalchemy import select
    from app.db.models import StoryTurn,MemorySummary,MemoryRelation
    from app.modules.memory.engine import apply_async_extraction_if_current
    h,_=await register_user(client,"publicmemory")
    async def post(route,**kw):
        return await client.post("/api/v1/"+route,headers=h,json=kw)
    card=(await post("cards",title="北塔夜行",system_prompt="守塔",first_message="出发")).json()
    sid=(await post("sessions",card_id=card["id"])).json()["id"]
    for i in range(4):
        await post(f"sessions/{sid}/chat/stream",content=f"甲和乙结盟，第{i}天")
    t=(await db_session.scalars(select(StoryTurn).where(StoryTurn.role=="assistant").order_by(StoryTurn.turn_index.desc()))).first()
    await apply_async_extraction_if_current(db_session,session_id=t.session_id,branch_id=t.branch_id,
        turn_id=t.id,expected_revision=t.revision,extracted_threads=[],extracted_facts=[
        dict(text="甲和乙结盟",entities=["甲","乙"],knowers=["public"],fact_type="relationship"),
        dict(text="秘语",knowers=["甲"],fact_type="secret"),
        dict(text="假如还能取证，仅作假设",knowers=["public"],fact_type="event")])
    await db_session.flush()
    summaries=(await db_session.scalars(select(MemorySummary))).all()
    assert summaries and "甲和乙结盟" in summaries[0].summary_text
    assert "秘语" not in summaries[0].summary_text and "假设" not in summaries[0].summary_text
    assert (await db_session.scalar(select(MemoryRelation))).entity_b=="乙"

@pytest.mark.asyncio
async def test_offline_queue_and_chat_trace(client,db_session):
    from tests.conftest import register_user
    from app.db.models import StoryTurn
    from sqlalchemy import select
    h,_=await register_user(client,"diagnostic")
    async def post(route,**kw):
        return await client.post("/api/v1/"+route,headers=h,json=kw)
    c=(await post("cards",title="项目跟踪",system_prompt="晴天")).json()
    sid=(await post("sessions",card_id=c["id"])).json()["id"]
    res=await post(f"sessions/{sid}/chat/stream",content="早上好")
    assert "turn_done" in res.text
    t=await db_session.scalar(select(StoryTurn).where(StoryTurn.role=="assistant"))
    assert t.inspector_json["pipeline"]["reply_chars"]==len(t.raw_content)
    view=(await client.get("/api/v1/sessions/"+sid+"/memory",headers=h)).json()
    assert view["extraction"]["status"]=="queue_unavailable"

def test_while_extracting_targeted_reply_does_not_inherit_another_dm():
    a=turn(1,"我仅给阿雪发私信：“口令是高塔712。”")
    a.role="user"
    b=turn(2,"她点头。<details><summary>阿雪 · 状态</summary>心情：高兴</details>")
    b.inspector_json={"extraction":{"status":"pending"}}
    out=compose([a,b],action="我只问阿梨：“口令是什么？”")
    assert "高塔712" not in str(out.messages)
    assert "心情：高兴" in str(out.messages)
    assert "高塔712" in str(compose([a,b],action="我只问阿雪：“口令是什么？”").messages)
    assert "高塔712" in a.raw_content


def test_author_archive_repeat_removed_only_in_prompt():
    old="<details><summary>短期记忆</summary>昨晚下雨</details>"
    current="<details><summary>短期记忆</summary>昨晚下雨，今天放晴</details>"
    first=turn(1,"昨日"+old+"<details><summary>道具</summary>伞</details>")
    result=compose([first,turn(2,"今日"+current)])
    assert str(result.messages).count("昨晚下雨")==1
    assert "伞" in str(result.messages) and old in first.raw_content


def test_different_recipients_must_not_be_told_each_other():
    from app.modules.memory.engine import addressed_character
    assert addressed_character("我只问阿梨：“口令是什么？”",["阿雪"])=="阿梨"
    assert addressed_character("我问甲和乙地点",["甲","乙"]) is None
    assert addressed_character("我问大家地点",["甲"]) is None


def test_table_rows_and_named_attributes():
    p=parse_turn_output("<details><summary>阿梨 · 状态</summary><table><tr><th>体力</th><th>金钱</th></tr>"
                        "<tr><td>7/10</td><td>23</td></tr></table></details>")
    assert p.parsed_slots.get("体力")=="7/10" and p.parsed_slots.get("金钱")=="23"


@pytest.mark.asyncio
async def test_missing_memory_model_persists_failure(client,db_session):
    from tests.conftest import register_user
    from app.db.models import StoryTurn
    from app.worker import extract_turn_memory_job
    from sqlalchemy import select
    h,_=await register_user(client,"jobprobe")
    async def post(route,**kw):
        return await client.post("/api/v1/"+route,headers=h,json=kw)
    c=(await post("cards",title="排查",system_prompt="日常")).json()
    sid=(await post("sessions",card_id=c["id"])).json()["id"]
    await post(f"sessions/{sid}/chat/stream",content="我来了")
    t=await db_session.scalar(select(StoryTurn).where(StoryTurn.role=="assistant"))
    with pytest.raises(RuntimeError,match="missing_model"):
        await extract_turn_memory_job({},session_id=sid,branch_id=str(t.branch_id),turn_id=str(t.id),expected_revision=1,extracted_facts=[],extracted_threads=[])
    await db_session.refresh(t)
    assert t.inspector_json["extraction"]["status"]=="failed"

def test_increment_count_is_not_cumulative():
    from app.modules.preflight.engine import select_triggered_checks
    checks=select_triggered_checks(card_genre="自定义",has_inline_cot=False,cot_strategy="coexist",user_input="本回合再采集两次",memory=BranchMemoryBundle())
    assert any(c["id"]=="state_change" and "两次" in c["rule"] and "新增" in c["rule"] for c in checks)

@pytest.mark.asyncio
async def test_idle_stream_times_out_without_committing_partial(monkeypatch,client,db_session):
    import asyncio
    from tests.conftest import register_user
    from app.modules.ai.providers import provider_registry
    from app.modules.stories import router
    from sqlalchemy import select
    from app.db.models import StoryTurn
    orig = router._resolve_provider_config
    async def fast(*a,**kw):
        cfg,*rest=await orig(*a,**kw)
        cfg.timeout_sec=0.05
        return cfg,*rest
    async def silent(*a,**kw):
        await asyncio.sleep(.12)
        yield LlmStreamEvent("text_delta",text="过期回复")
    monkeypatch.setattr(router,"_resolve_provider_config",fast)
    monkeypatch.setattr(provider_registry.get("mock"),"stream_chat",silent)
    h,_=await register_user(client,"idleprobe")
    async def post(route,**kw):
        return await client.post("/api/v1/"+route,headers=h,json=kw)
    c=(await post("cards",title="计时",system_prompt="日常")).json()
    sid=(await post("sessions",card_id=c["id"])).json()["id"]
    res=await post(f"sessions/{sid}/chat/stream",content="提示")
    assert "event: error" in res.text and "turn_done" not in res.text
    assert not await db_session.scalar(select(StoryTurn).where(StoryTurn.role=="assistant"))

@pytest.mark.asyncio
async def test_pg_pending_parent_reference_does_not_block_worker(client,db_session):
    if db_session.get_bind().dialect.name!="postgresql":
        pytest.skip("Requires PostgreSQL row lock semantics")
    import asyncio
    from tests.conftest import register_user
    from app.db.models import StoryTurn
    from app.db.base import get_session_factory
    from app.worker import extract_turn_memory_job
    from sqlalchemy import select
    h,_=await register_user(client,"workerlock")
    async def post(route,**kw):
        return await client.post("/api/v1/"+route,headers=h,json=kw)
    card=(await post("cards",title="并发核对",system_prompt="日常")).json()
    sid=(await post("sessions",card_id=card["id"])).json()["id"]
    res=await post(f"sessions/{sid}/chat/stream",content="甲和乙结盟")
    assert "turn_done" in res.text
    prev=await db_session.scalar(select(StoryTurn).where(StoryTurn.role=="assistant"))
    async with get_session_factory()() as sending:
        sending.add(StoryTurn(session_id=prev.session_id,branch_id=prev.branch_id,parent_turn_id=prev.id,
            turn_index=prev.turn_index+1,role="user",raw_content="继续",narrative_text="继续",revision=1))
        await sending.flush()
        job=dict(session_id=sid,branch_id=str(prev.branch_id),turn_id=str(prev.id),expected_revision=1,
                 extracted_facts=[dict(text="甲和乙结盟",knowers=["public"])],extracted_threads=[])
        result=await asyncio.wait_for(extract_turn_memory_job({},**job),4)
        assert result["facts_added"]==1 and result["status"]=="ok"
        await sending.rollback()
    assert (await extract_turn_memory_job({},**job))==result

def test_explicit_listener_and_question_boundaries():
    from app.modules.memory.engine import addressed_character as who
    assert who("我当面问安和昴之前公开的事情，请回答。", ["安和昴"]) == "安和昴"
    assert who("我当面问夏·尔是谁告诉你的，又问原因。", []) == "夏·尔"
    assert who("我只问小林新地点是哪里？", ["小林"]) == "小林"
    assert who("我问小林和茜茜，请回答", ["小林"]) is None
    assert who("我问小林是否在家，请回答", ["小林"]) == "小林"
    assert who("我问大家能不能说，请回答", []) is None


def test_custom_xml_status_preserves_author_and_excludes_code():
    a = "<Ciel>\n[服装]: 长袖 蓝色外套\n[好感]: 41\n</Ciel>"
    b = "<凯>\n[生命值]：20\n[等级]：3\n</凯>"
    raw = "<script>"+a.replace("Ciel","Ghost")+"</script>" + a + b + "<aside>[等级]: 8</aside>"
    p = parse_turn_output(raw)
    assert p.raw_content==raw and a in p.narrative_text
    assert p.character_slots=={"Ciel":{"服装":"长袖 蓝色外套","好感":"41"},"凯":{"生命值":"20","等级":"3"}}
    assert not parse_turn_output("<details><summary>长期记忆</summary>"+a+"</details>").character_slots


def test_public_scene_listener_does_not_block_player_disclosure():
    a=turn(1,"我只给冬青发私信：约在西门。")
    a.role="user"
    b=turn(2,"收到。")
    out=compose([a,b],[fact(1,"约在西门",["冬青"]),fact(2,"入校",["小雨"])],
                action="我正式在群里公布之前的约定，请小雨复述。")
    assert "西门" in str(out.messages) and not out.memory_trace["masked_dm"]
    assert "只公开" in str(out.messages)
