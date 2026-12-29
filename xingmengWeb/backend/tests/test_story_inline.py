from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from app.modules.ai.providers import LlmStreamEvent, provider_registry
from app.modules.cards.router import CardCreateReq
from app.modules.stories.inline import KEY, new_flow, snapshot
from tests.conftest import register_user

ROWS = [
    dict(kind="QQ", name="摄影社", value="阿白、林音"),
    dict(kind="微信", name="林音"),
    dict(kind="定位", name="旧站台", value="林音"),
    dict(kind="传音", name="长老"),
    dict(kind="立绘", name="雨衣", value="/a.png"),
    dict(kind="CG", name="雨夜", value="/b.jpg"),
    dict(kind="状态", name="胶片", value="3"),
]


def flow(history=(), **settings):
    return new_flow(NS(card_mode="classic_rp", state_slots_schema_json={KEY: ROWS}, **settings), history)


def run(stream, parts):
    output = [p for chunk in parts for p in stream.feed(chunk)]
    output.extend(stream.feed("", final=True))
    return "".join(p["delta"] for p in output), stream.record(1)[KEY]


def test_st_and_author_code_pass_through():
    assert flow(slug="st-103") is None
    assert new_flow(NS(card_mode="classic_rp"), []) is None
    tag = "〔微信|林音|在吗〕"
    raw = (f"<details>\n{tag}\n</details>\n<script>const a='{tag}'</script>\n"
           f"<!--\n{tag}\n-->\n\x60\x60\x60html\n{tag}\n\x60\x60\x60\n> {tag}\n\\{tag}\n"
           f"<think>{tag}</think>\n\x60{tag}\x60\n〔注释〕")
    text, meta = run(flow(), raw)
    assert raw == text and not meta["marks"]


def test_all_chunk_boundaries_order_utf16_repeats_and_snapshot():
    raw = ("📷窗外〔QQ|摄影社|阿白|雨停了〕〔QQ|摄影社|阿白|雨停了〕\n"
           "她说〔微信|林音|来吧〕〔定位|林音|旧站台〕\n〔立绘|雨衣〕〔CG|雨夜〕\n"
           "〔传音|长老|走吧〕\n〔状态|胶片|3-1=2〕")
    text, meta = run(flow(), raw)
    assert raw == text
    assert meta["state"] == {"胶片": "2"}
    assert meta["marks"][0]["at"] == 4
    assert [m["kind"] for m in meta["marks"]] == ["QQ","QQ","微信","定位","立绘","CG","传音","状态"]
    for n in range(len(raw)+1):
        assert run(flow(), [raw[:n], raw[n:]]) == (text, meta)
    assert run(flow(), ["〔微信|林音|消息〕你好\n"])[0] == "〔微信|林音|你好〕\n"
    assert run(flow(), "〔微信|林音|消息〕你好\n")[0] == "〔微信|林音|你好〕\n"


@pytest.mark.parametrize("bad", ["〔QQ|摄影社|陌生人|隐私〕","〔定位|陌生人|旧站台〕","〔CG|https://unknown〕",
                                 "〔微信|林音|未完","〔状态|胶片|3-4=-1〕","〔状态|胶片|3-1=1〕",
                                 "〔状态|胶片|0〕","〔状态|胶片|9+1=10〕","〔状态|未知|0〕"])
def test_invalid_records_do_not_corrupt_story(bad):
    out, meta = run(flow(), "前文"+bad+"\n后文")
    assert out == "前文\n后文" and meta["missing"] == ["胶片"]
    assert meta["state"]["胶片"] == "3" and meta["rejected"] == 1


def test_revision_and_branch():
    f = flow()
    run(f, "〔状态|胶片|3-2=1〕")
    t = NS(role="assistant", revision=1, inspector_json=f.record(1))
    assert flow([t]).state["胶片"] == "1"
    assert flow([]).state["胶片"] == "3"
    t.revision += 1
    assert not snapshot(t)


def test_bad_config():
    for rows in [ROWS*2, [ROWS[2]], [dict(kind="立绘",name="图",value="javascript:alert(1)")]]:
        with pytest.raises(ValidationError):
            CardCreateReq(title="测试",state_slots_schema_json={KEY: rows})


@pytest.mark.asyncio
async def test_stream_read_edit_and_fork_rewrite(client, monkeypatch):
    headers, _ = await register_user(client, "inline_reader")
    base = "/api/v1"
    async def post(path, **data):
        r = await client.post(base+path, headers=headers, json=data)
        assert r.status_code in (200, 201), r.text[:300]
        return r
    c = (await post("/cards", title="晚风", first_message="下雨了", state_slots_schema_json={KEY: ROWS})).json()
    session = (await post("/sessions", card_id=c["id"])).json()
    path = "/sessions/"+session["id"]
    async def last(branch):
        r = await client.get(base+path+"/turns?branch_id="+branch,headers=headers)
        return r.json()["items"][-1]
    calls = []
    async def output(cfg, messages, **kwargs):
        calls.append(messages)
        yield LlmStreamEvent(kind="text_delta", text="下雨了〔微信|林音|消息〕来吧\n〔状态|胶片|")
        yield LlmStreamEvent(kind="text_delta", text="3-1=2〕")
    monkeypatch.setattr(provider_registry.get("mock"), "stream_chat",output)
    main = session["active_branch_id"]
    r = await post(path+"/chat/stream",content="拍一张")
    assert "event: inline_end" in r.text and "event: turn_done" in r.text
    t = await last(main)
    assert t["inline"]["state"] == {"胶片":"2"}
    assert "〔微信|林音|来吧〕" in t["raw_content"]
    edit = path+"/turns/"+t["id"]
    updated = await client.patch(base+edit,headers=headers,json={"raw_content":"〔状态|胶片|3-2=1〕"})
    assert updated.status_code == 200, updated.text
    assert (await last(main))["inline"]["state"]["胶片"] == "1"
    fork = (await post(path+"/branches",name="新选择",fork_from_turn_id=t["id"])).json()["id"]
    r = await post(edit+"/rewrite/stream",instruction="再来")
    assert "event: turn_done" in r.text
    assert (await last(fork))["inline"]["state"]["胶片"] == "2"
    assert (await last(main))["inline"]["state"]["胶片"] == "1"
    assert len(calls)==2
