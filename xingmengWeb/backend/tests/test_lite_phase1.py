"""Phase one tests. No real network or production database."""
from types import SimpleNamespace as NS
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.db.models import StoryTurn, TurnUsageRecord
from app.modules.ai import providers
from app.modules.ai.providers import LlmStreamEvent as Event, LlmUsage
from app.modules.stories import router as stories
from app.shared.errors import AppError
from tests.test_core_v2 import build, turn, book
from tests.test_core_v2_api import start, ROOT


def test_adaptive_window_uses_capacity_and_keeps_author_depth():
    h = [turn(i, f"楼层{i}" + "原" * 56, "user" if i%2 else "assistant") for i in range(121)]
    wi = book(content="指定深度", is_constant=True,
              st_options={"index":0,"fields":{"extensions":{"position":4,"depth":2}}})
    def compose(limit, strategy="cost_first"):
        return build(h, lite=True, books=[wi], context_window=limit, cache_strategy=strategy)
    full=compose(65536)
    assert full.memory_trace["window"]==121 and not full.memory_trace["core_v2"]["reduced"]
    compact=compose(4096)
    assert compact.memory_trace["window"] <= compose(4096,"recall_first").memory_trace["window"]
    for ctx in (compact, compose(4096,"recall_first")):
        audit=ctx.memory_trace["core_v2"]["audit"]
        assert 0 < audit["window_dropped"] < len(h) and audit["first_index"]%2==1
        assert ctx.total_tokens+audit["reserved_output"]<=4096
        assert ctx.messages[-3]["content"]=="指定深度"
        assert ctx.messages[-2]["content"]==h[-1].raw_content
    with pytest.raises(AppError,match=".*") as err:
        build(h,"长"*3000,lite=True,context_window=2048)
    assert err.value.code=="PROMPT_SIZE"


def test_recap_only_projects_latest_marked_note_without_touching_originals():
    marker='<details data-xm-recap="1"><summary>剧情备忘</summary>{}</details>'
    mod=NS(mod_type="preset", config_json={"post":marker.format("示例")})
    author="<details><summary>人物日记</summary>作者自带</details>"
    h=[turn(1,"沉默"+author+marker.format("旧港")),turn(2,"继续","user"),turn(3,"微笑"+marker.format("新港"))]
    args=dict(lite=True,prompt_mods=[mod],books=[book(keywords=["新港"])])
    x=build(h,**args)
    assert "旧港" not in str(x.messages) and "作者自带" in str(x.messages)
    assert str(x.messages).count("新港")==1 and not x.triggered_worldbook_titles
    assert "旧港" in h[0].raw_content and "旧港" in str(build(h,lite=True).messages)
    assert "新港" not in str(build(h,isolated=True,**args).messages)
    assert "新港" not in str(build(h[:2],**args).messages)
    assert "旧港" in str(build(h[:2],**args).messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["empty","timeout","http","partial","permanent","byok","legacy"])
async def test_attempts(kind):
    cfg=NS(lite_timing=None if kind=="legacy" else {},timeout_sec=2)
    calls=[]
    async def stream(cfg,messages):
        calls.append(messages)
        if len(calls)==1:
            if kind=="empty":
                yield Event("usage",usage=LlmUsage(output_tokens=500))
                yield Event("done")
                return
            if kind=="partial":
                yield Event("text_delta",text="半段")
            if kind in ("partial","timeout","legacy","byok"):
                raise TimeoutError()
            yield Event("error",retryable=kind=="http")
            return
        yield Event("text_delta",text="完整")
        yield Event("done")
    evs=[e async for e in stories._chat_events(NS(stream_chat=stream),cfg,[],retry=kind!="byok")]
    if kind in ("empty","timeout","http"):
        assert len(calls)==2 and [e.kind for e in evs]==["retry","text_delta","done"]
    else:
        assert len(calls)==1 and evs[-1].kind=="error"


@pytest.mark.asyncio
@pytest.mark.parametrize("end,ok", [("",False),("data: [DONE]",True),
    ('data: {"choices":[{"finish_reason":"stop"}]}',True),
    ('data: {"choices":[{"finish_reason":"length"}]}',False)])
async def test_upstream_eof_is_not_a_finished_reply(monkeypatch,end,ok):
    def handler(req):
        return httpx.Response(200,text='data: {"choices":[{"delta":{"content":"test"}}]}\n\n'+end+'\n\n')
    monkeypatch.setattr(providers,"_lite_client",lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    cfg=providers.ProviderConfig("openai_compat","http://localhost/v1","","model",lite_timing={})
    adapter=providers.OpenAICompatAdapter()
    evs=[e async for e in stories._chat_events(adapter,cfg,[])]
    assert [e.kind for e in evs]==["text_delta","done" if ok else "error"]


@pytest.mark.asyncio
async def test_no_double_charge_or_double_append(client, db_session, monkeypatch):
    headers,_,data=await start(client,monkeypatch,"phaseone")
    data.update(core_lite_trial=True)
    sid=(await client.post(ROOT,headers=headers,json=data)).json()["id"]
    url=ROOT+"/"+sid
    async def history():
        return (await client.get(url+"/turns",headers=headers)).json()["items"]
    async def bills():
        return list(await db_session.scalars(select(TurnUsageRecord).where(TurnUsageRecord.session_id==uuid.UUID(sid))))
    initial=await history()
    msg={"content":"启程","expected_head_id":initial[-1]["id"],"core_protocol":3}
    calls=[]
    async def stream(cfg,messages):
        calls.append(messages)
        if len(calls)==1:
            yield Event("error",retryable=True,error_code="MODEL_UNAVAILABLE")
            return
        yield Event("text_delta",text="已上船")
        if len(calls)>2:
            raise httpx.ReadError("interrupted")
        yield Event("usage",usage=LlmUsage(input_tokens=20,output_tokens=10))
        yield Event("done")
    monkeypatch.setattr(providers.provider_registry.get("mock"),"stream_chat",stream)
    async def chat():
        return await client.post(url+"/chat/stream",headers=headers,json=msg)
    first=await chat()
    assert first.text.count("event: generation_retry")==first.text.count("event: turn_done")==1
    assert calls[0]==calls[1] and len(await bills())==1
    assert (await chat()).status_code==409 and len(calls)==2
    turns=await history()
    assert len(turns)==len(initial)+2
    msg["expected_head_id"]=turns[-1]["id"]
    assert "event: error" in (await chat()).text
    assert len(calls)==3 and len(await history())==len(turns) and len(await bills())==1
    rw=url+"/turns/"+turns[-1]["id"]+"/rewrite/stream"
    assert (await client.post(rw,headers=headers,json=dict(core_protocol=3,expected_revision=2))).status_code==409
    failed=await client.post(rw,headers=headers,json=dict(core_protocol=3,expected_revision=1))
    assert "event: error" in failed.text and (await history())[-1]["revision"]==1
    assert len(await bills())==1
