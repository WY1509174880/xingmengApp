"""Model-owned continuity and display-only adaptation for free theater."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest

from app.modules.theater.runtime import context, engine, original, protocol
from app.modules.theater.runtime.router import Action, resolve


def start():
    work = original.manifest()
    parent = original.start(work)
    parent.pop("original")
    return work, parent


def test_shared_prompt_without_per_actor_protocol_or_review():
    book, parent = start()
    for person in parent["people"]:
        person["notes"] = ["在场记录-" + person["name"]]
    frozen = deepcopy(parent)
    msg = context.messages(book, parent, [], dict(kind="input", text="自由离开"))
    data = json.loads(msg[1]["content"])
    assert "knowledge" not in str(msg) and "本幕交卷检查" not in data
    assert "summary" in data["current"]["private"]
    for p in parent["people"]:
        assert msg[1]["content"].count("在场记录-" + p["name"]) == 1
    assert frozen == parent


def test_shared_memory_roundtrip_and_legacy_notes():
    book, parent = start()
    parent["_stage"] = {"present": [], "refs": {"xia": ["旧后台"]}}
    parent["private"] = {"knowledge": {"lin": ["旧约定"], "me": ["暗号"]}, "anchor": "free"}
    before = context.messages(book, parent, [], {"text": "开门"})[1]["content"]
    assert "暗号" in before and "旧约定" in before and "旧后台" not in before
    data = {
        "private": {"summary": "临时换船，旧约仍在", "anchor": "码头", "goal": "等船"},
        "people": [],
        "beats": [{"words": "他已经猜到了。"}],
    }
    raw = json.dumps(data, ensure_ascii=False)
    frame = engine.decode(raw, book, parent, {}, uuid4())
    assert frame["_generation"] == raw and frame["people"] == []
    assert "临时换船" not in str(protocol.public_frame(frame))
    latest = context.messages(book, frame, [{"action": {}, "full": parent}], {"text": "继续"})[1]["content"]
    assert latest.count("临时换船") == 1 and "旧约定" not in latest
    assert "knowledge" not in latest and "本幕交卷检查" not in latest
    assert resolve(dict(frame, ending=True), Action(kind="input", text="另作选择"))["text"] == "另作选择"


@pytest.mark.parametrize(
    ("raw", "line"),
    [
        ('{"beats":[{"words":"下船。"}],"private":{"goal":"幕后内容"', "下船。"),
        ('{"scene":{"dialogue":"转弯。"},"private":{"goal":"幕后内容"}}', "转弯。"),
        ('{"beats":"等车。","private":{"goal":"幕后内容"}}', "等车。"),
        ('{"narrative":"雨停了。","people":null,"bag":"非数组"}', "雨停了。"),
        ('{"beats":[{"speaker":"路人","line":"喂！"}]}', "喂！"),
        ('{"scene":{"title":"无声"},"actions":["拾起车票"],"private":{"goal":"幕后内容"}}', ""),
    ],
)
def test_permissive_display_snapshot_and_next_assembly(raw, line):
    book, parent = start()
    frozen = deepcopy(parent)
    result = engine.decode(raw, book, parent, {}, uuid4())
    assert parent == frozen and result["_generation"] == raw
    visible = protocol.public_frame(result)
    assert visible["scene"]["words"] == line
    assert "幕后内容" not in str(visible) and "_generation" not in str(visible)
    assert context.messages(book, result, [], {"text": "接着走"})
    if not line:
        assert result["actions"][0][1] == "拾起车票"
    if "非数组" in raw:
        assert visible["people"] == parent["people"] and visible["bag"] == parent["bag"]


def test_long_or_duplicate_handles_can_act_instead_of_overwriting_other_buttons():
    book, parent = start()
    key = "灯" * 90
    value = dict(
        text="雨",
        canExplore=True,
        spots=[{"id": key, "name": "月台"}, {"id": key, "name": "桥"}],
        bag=[{"id": key, "name": "纸", "actions": ["阅读"]}, {"id": key, "name": "票", "actions": ["购买"]}],
    )
    frame = engine.decode(json.dumps(value), book, parent, {}, uuid4())
    assert [resolve(frame, Action(kind="spot", id=x["id"]))["text"] for x in frame["spots"]] == [
        "探索月台",
        "探索桥",
    ]
    assert [
        resolve(frame, Action(kind="item", item_id=x["id"], id=x["actions"][0][0]))["text"]
        for x in frame["bag"]
    ] == ["阅读", "购买"]


def test_legacy_display_no_strict_schema_or_mutation():
    book, parent = start()
    parent["people"][0]["outfit"] = "长外套" * 300
    parent["private"] = {"summary": "后台"}
    saved = deepcopy(parent)
    assert protocol.public_frame(parent)["people"][0]["outfit"] == parent["people"][0]["outfit"]
    assert "后台" not in str(protocol.public_frame(parent))
    assert "长外套" in str(context.messages(book, parent, [], {}))
    assert parent == saved


def test_text_summary_and_no_private_frame_shown_on_wrapped_invalid_json():
    book, parent = start()
    raw = '{"words":"雾逐渐散了。","private":"原先的约定已取消。"}'
    frame = engine.decode(raw, book, parent, {}, uuid4())
    assert "约定已取消" not in str(protocol.public_frame(frame))
    assert "约定已取消" in context.messages(book, frame, [], {})[1]["content"]
    for bad in ('回复如下\n{private:"幕后文字"}', '{"beats": [', '{ "oops":'):
        result = engine.decode(bad, book, frame, {}, uuid4())
        assert not result["beats"] and result["_generation"] == bad
        assert "幕后文字" not in str(protocol.public_frame(result))
        assert result["private"] == frame["private"]
