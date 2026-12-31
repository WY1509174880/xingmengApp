"""Offline regression of legacy evidence sheets. Live behavior is covered in test_theater_free."""

import json
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from app.modules.ai import providers
from app.modules.theater.runtime import context, engine, protocol, snapshot
from app.shared.errors import AppError
from tests.legacy_theater import continuity
from tests.test_theater_protocol import setup_round


def prepare():
    book, parent, reply = setup_round()
    parent["_stage"] = continuity.initial(book, parent)
    return book, parent, reply


def step(book, parent, reply, text, events, mutate=lambda d: None):
    wire = snapshot.compact(reply, book)
    wire["turn"] = parent["turn"] + 1
    wire["record"] = continuity.wire(parent["_stage"])
    wire["record"]["events"] = events
    mutate(wire)
    return continuity.review_legacy(wire, book, parent, {"kind": "input", "text": text}, uuid4())


def event(kind="secret", **kw):
    return dict(dict(at=0, by="me", to=["lin"], via="dm", kind=kind), **kw)


def test_handoff_and_hidden_authorship():
    book, parent, _ = prepare()
    prompt = context.messages(book, parent, [], {"kind": "input", "text": "继续"})
    raw = json.dumps(prompt, ensure_ascii=False)
    assert all(spec["text"] not in raw for spec in book["reveal"].values())
    assert "玻璃灯" not in raw
    assert "record" not in json.loads(prompt[1]["content"])["current"]
    assert "_stage" not in protocol.public_frame(parent)
    assert "record" not in protocol.public_frame(parent)
    before = deepcopy(parent)
    del parent["_stage"]
    assert "record" not in json.loads(context.messages(book, parent, [], {})[1]["content"])["current"]
    assert protocol.public_frame(parent) == protocol.public_frame(before)


def test_double_disclosure_and_parallel_rewind():
    book, root, reply = prepare()
    act = "仅私信她：松针七。"
    a = step(book, root, reply, act, [event(value="松针七")])
    refs = a["_stage"]["refs"]
    assert refs["me"] == refs["lin"] and not refs["xia"]
    key = refs["me"][0]
    proof = a["_stage"]["evidence"][key]
    assert proof["source"] == "松针七" and act[proof["offset"] :].startswith(proof["source"])
    tell = event("share", ref=key, value="松针七", via="local", to=["xia"])
    before = deepcopy(a)
    b = step(book, a, reply, "我轻声说松针七。", [tell])
    assert b["_stage"]["refs"]["xia"][0] != key
    assert a == before and not root["_stage"]["refs"]["me"]
    with pytest.raises(ValueError):
        step(book, root, reply, "我轻声说松针七。", [tell])
    for mutate in (
        lambda d: d["record"]["refs"].update(lin=[]),
        lambda d: d["record"]["refs"].update(xia=[key]),
        lambda d: d["private"]["knowledge"]["xia"].append("不知道暗号松针七"),
        lambda d: d["edges"][0].update(why="松针七"),
        lambda d: d["beats"][0].update(who="夏澄", words="松针七"),
        lambda d: d["people"][0].update(mood="松针七"),
        lambda d: d["actions"][0].__setitem__(1, "追问松针七"),
        lambda d: d["record"].update(events=[event("share", by="xia", to=["me"], value="松针七", ref=key)]),
    ):
        with pytest.raises(ValueError):
            step(book, a, reply, "松针七", [], mutate)
    assert a == before


def test_objects_provenance_and_order():
    book, parent, reply = prepare()
    transfer = event("object", ref="07B", via="local", to=["xia"], value="intact")

    def give(d):
        d["record"]["objects"]["07B"][0] = "xia"

    a = step(book, parent, reply, "递票给她", [transfer], give)
    assert a["_stage"]["objects"]["07A"] == ["me", "intact"]
    with pytest.raises(ValueError):
        step(book, parent, reply, "保持原样", [], give)
    with pytest.raises(ValueError):
        step(book, parent, reply, "换号", [], lambda d: d["record"]["objects"].pop("07B"))
    with pytest.raises(ValueError):
        step(book, parent, reply, "伪证", [dict(transfer, at=4)], give)
    with pytest.raises(ValueError):
        step(
            book,
            parent,
            reply,
            "离开",
            [
                event("exit", by="xia", to=[], via="local"),
                transfer,
            ],
            give,
        )
    torn = step(
        book,
        a,
        reply,
        "撕毁",
        [dict(transfer, value="torn")],
        lambda d: d["record"]["objects"].update({"07B": ["me", "torn"]}),
    )
    with pytest.raises(ValueError):
        step(
            book,
            torn,
            reply,
            "希望复原",
            [transfer],
            lambda d: d["record"]["objects"].update({"07B": ["me", "intact"]}),
        )
    assert "撕毁" in next(i["desc"] for i in torn["bag"] if i["id"] == "ticket")


def test_belief_and_correction_leave_original_evidence_intact():
    book, parent, reply = prepare()
    a = step(book, parent, reply, "我听成了07D", [event("belief", via="local", to=[], value="07D")])
    k = a["_stage"]["refs"]["me"][0]
    b = step(book, a, reply, "确认是07B", [event("correct", via="local", to=[], ref=k, value="07B")])
    assert k not in b["_stage"]["refs"]["me"] and k in a["_stage"]["refs"]["me"]
    assert a["_stage"]["evidence"][k] == b["_stage"]["evidence"][k]
    assert a["_stage"]["objects"] == b["_stage"]["objects"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["unknown", "data", "absent", "length", "no_stop", "bad_usage"])
async def test_paid_rejection_is_recorded_without_retry(monkeypatch, fault):
    book, parent, reply = prepare()
    data = snapshot.compact(reply, book)
    data["record"] = continuity.wire(parent["_stage"])
    calls = []

    def serve(req):
        calls.append(1)
        finish = {"unknown": "other", "length": "length", "no_stop": None}.get(fault, "stop")
        packet = {"choices": [{"delta": {"content": json.dumps(data)}, "finish_reason": finish}]}
        body = "data: " + json.dumps(packet) + "\n\n"
        if fault == "data":
            body += "data: {oops\n\n"
        if fault != "absent":
            body += 'data: {"usage":{"prompt_tokens":12,"completion_tokens":34}}\n\n'
        if fault == "bad_usage":
            body += 'data: {"usage":{}}\n\n'
        if fault != "no_stop":
            body += "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    monkeypatch.setattr(
        providers, "_lite_client", lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(serve))
    )
    out = {}
    with pytest.raises(AppError):
        await engine.generate(
            providers.ProviderConfig("openai_compat", "https://invalid.test", "key", "unit"),
            book,
            parent,
            [],
            {"kind": "input", "text": "等车"},
            capture=out,
        )
    assert len(calls) == 1
    if fault in ("absent", "bad_usage"):
        assert out["metering"] == "unknown" and "total_tokens" not in out["usage"]
    else:
        assert out["usage"]["total_tokens"] == 46


def test_disclosure_cannot_be_forged_as_another_event():
    book, root, reply = prepare()
    a = step(book, root, reply, "私信零号", [event(value="零号")])
    key = a["_stage"]["refs"]["me"][0]
    for ev in (
        event(value="零号", by="xia", to=["me"]),
        event(value="零号", to=["xia"]),
        event("belief", value="零号", by="xia", to=[]),
        event("share", value="零号", by="xia", to=["me"], ref=key),
        event(value="新秘密", by="xia"),
    ):
        with pytest.raises(ValueError):
            step(book, a, reply, "零号和新秘密", [ev])
    fake = event("share", ref=key, at=1, via="local", to=["xia"], value="零号")
    with pytest.raises(ValueError):
        step(book, a, reply, "沉默", [fake], lambda d: d["beats"][0].update(who="夏澄", words="零号"))
    secret = event("secret", by="lin", to=["xia"], via="dm", at=1, value="不公开")
    with pytest.raises(ValueError):
        step(book, a, reply, "沉默", [secret], lambda d: d["beats"][0].update(who="林栀", words="不公开"))


def test_cannot_transfer_to_absent_or_restore_destroyed_prop():
    book, parent, reply = prepare()
    change = event("object", by="me", to=[], via="local", ref="07B", value="intact")
    with pytest.raises(ValueError):
        step(
            book,
            parent,
            reply,
            "交给远方的人",
            [change],
            lambda d: d["record"]["objects"].update({"07B": ["lin", "intact"]}),
        )
    destroy = dict(change, value="torn")
    with pytest.raises(ValueError):
        step(book, parent, reply, "撕毁后又凭空恢复", [destroy, dict(change, at=1)])
    torn = step(
        book,
        parent,
        reply,
        "撕毁",
        [destroy],
        lambda d: d["record"]["objects"].update({"07B": ["me", "torn"]}),
    )
    with pytest.raises(ValueError):
        step(
            book,
            torn,
            reply,
            "直接使用",
            [dict(change, value="used")],
            lambda d: d["record"]["objects"].update({"07B": ["me", "used"]}),
        )


def test_unrelated_private_notes_survive_reentry():
    book, root, reply = prepare()
    root["private"] = deepcopy(reply["private"])
    root["private"]["knowledge"]["lin"] = ["保管约定的旧底片"]
    prompt = context.messages(book, root, [], {"text": "联系她"})
    assert "保管约定的旧底片" in json.dumps(prompt, ensure_ascii=False)
    reply["private"]["knowledge"]["lin"] = ["收到私信风声"]
    frame = step(book, root, reply, "私信风声", [event(value="风声")])
    assert frame["private"]["knowledge"]["lin"] == ["保管约定的旧底片", "收到私信风声"]


def test_spoilers_and_dynamic_portraits_cannot_bypass_guard():
    book, parent, reply = prepare()
    for mutate in (
        lambda d: d["beats"][0].update(words="潮水里有玻璃灯"),
        lambda d: d["people"][0].pop("image"),
        lambda d: d["private"].update(anchor="unknown"),
        lambda d: d["beats"][0].update(who="无来源的人"),
        lambda d: d["actions"][0].__setitem__(1, "两短一长"),
    ):
        with pytest.raises(ValueError):
            step(book, parent, reply, "等车", [], mutate)
    frame = step(
        book,
        parent,
        reply,
        "她离开",
        [
            {"at": 0, "by": "xia", "kind": "exit", "via": "local"},
        ],
        lambda d: (d["record"].update(present=["me"]), d["people"][1].update(image="cast0")),
    )
    assert frame["people"][1]["image"] == book["cast"][1]["image"]


def test_same_frozen_proof_replays_across_two_hundred_turns():
    book, root, reply = prepare()
    a = step(book, root, reply, "私信海岸九", [event(value="海岸九")])
    evidence = deepcopy(a["_stage"]["evidence"])
    parent = a
    for _ in range(200):
        parent = step(book, parent, reply, "继续", [])
    assert parent["_stage"]["evidence"] == evidence
    assert parent["_stage"]["refs"] == a["_stage"]["refs"]
    assert not root["_stage"]["evidence"]


def test_departed_actor_cannot_talk_without_a_channel():
    book, root, reply = prepare()

    def speaking(d):
        d["record"]["present"] = ["me"]
        d["beats"][0]["who"] = "夏澄"

    departure = event("exit", by="xia", via="local", to=[])
    with pytest.raises(ValueError):
        step(book, root, reply, "她已经离开", [departure], speaking)
    call = event("observe", by="xia", via="phone", to=["me"], at=1)
    result = step(book, root, reply, "她离开后打来电话", [departure, call], speaking)
    assert result["_stage"]["remote"] == ["xia"]


def test_known_prop_icon_can_be_derived_but_new_prop_without_icon_is_invalid():
    book, root, reply = prepare()
    prop = dict(id="extra", icon="star", owner="你", name="书", desc="有夹页的书", status="随身", actions=[])
    reply["bag"].append(prop)

    def omit(d):
        d["bag"][-1].pop("icon")

    with pytest.raises(ValueError):
        step(book, root, reply, "拿到书", [], omit)
    root["bag"].append(prop)
    frame = step(book, root, reply, "翻开书", [], omit)
    assert frame["bag"][-1]["icon"] == "star"
