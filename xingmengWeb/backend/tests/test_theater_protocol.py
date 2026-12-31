"""A local adapter exercises the one-call contract without network or credentials."""

import json
from copy import deepcopy

import pytest

from app.modules.ai.providers import LlmStreamEvent, LlmUsage, ProviderConfig, provider_registry
from app.modules.theater.runtime import context, engine, original, protocol
from app.shared.errors import AppError
from tests.legacy_theater.protocol import validate


def setup_round():
    manifest = original.manifest()
    current = original.start(manifest)
    reply = protocol.public_frame(current)
    reply["turn"] += 1
    reply["scene"].update(who="旁白", words="一只燕子掠过候车棚。", visual="station")
    reply["private"] = {
        "goal": "等最后一班车。",
        "anchor": "free",
        "knowledge": {p["id"]: list(p["notes"]) for p in current["people"]},
    }
    reply["private"]["knowledge"]["me"].append("亲见：铅笔字藏在背面。")
    return manifest, current, reply


def test_complete_snapshot_and_projection():
    work, previous, reply = setup_round()
    reply["people"].reverse()
    reply["edges"].reverse()
    reply["spots"][0]["x"] = 0.4
    result = validate(reply, previous, work)
    public = protocol.public_frame(result)
    assert public["people"] == previous["people"]
    assert public["edges"] == previous["edges"]
    assert public["spots"] == previous["spots"]
    assert "private" not in public
    assert "original" not in protocol.public_frame(previous)
    assert "铅笔字藏" not in json.dumps(public, ensure_ascii=False)
    public["bag"].clear()
    assert result["bag"]


@pytest.mark.parametrize(
    "bad",
    [
        lambda d: d.pop("bag"),
        lambda d: d["people"].pop(),
        lambda d: d["edges"].pop(),
        lambda d: d["bag"].pop(),
        lambda d: d["spots"].pop(),
        lambda d: d["spots"][0].update(found=True),
        lambda d: d["people"][0].update(image="no-asset"),
        lambda d: d["people"][0].update(notes=["<img>"]),
        lambda d: d["people"][0].update(secret="hidden"),
        lambda d: d["scene"].update(visual="missing"),
        lambda d: d["actions"].append(["bad:id", "看一看"]),
        lambda d: d.update(turn=True),
        lambda d: d.update(ending=True),
        lambda d: d["private"]["knowledge"].pop("lin"),
    ],
)
def test_invalid_result_does_not_mutate_parent(bad):
    work, previous, reply = setup_round()
    parent = deepcopy(previous)
    bad(reply)
    with pytest.raises(ValueError):
        validate(reply, previous, work)
    assert previous == parent


def test_assembly_limits_history_and_hidden_material():
    work, _, reply = setup_round()
    work["nodes"]["other"] = {"title": "原作未到达", "words": "幕后真相"}
    entries = [{"action": {"text": "历史" + str(k)}, "full": reply} for k in range(9)]
    act = {"kind": "input", "text": "我拿出照片。"}
    req = context.messages(work, reply, entries, act)
    body = json.loads(req[1]["content"])
    assert body["action"]["text"] == act["text"]
    assert len(body["recent"]) == 6
    assert body["recent"][0]["玩家"] == "历史3"
    assert "private" not in json.dumps(body["recent"])
    assert "幕后真相" not in req[1]["content"]
    assert body["current"]["private"] == reply["private"]


@pytest.mark.asyncio
async def test_single_call_order_and_usage(monkeypatch):
    work, previous, reply = setup_round()
    calls = []
    reply["beats"] = [{"who": "旁白", "words": "远处响起汽笛。", "visual": "station"}]

    async def stream_chat(config, messages, **opts):
        calls.append(opts)
        yield LlmStreamEvent("reasoning_delta", text="not a frame")
        yield LlmStreamEvent("text_delta", text=json.dumps(reply))
        yield LlmStreamEvent("usage", usage=LlmUsage(input_tokens=31, output_tokens=12, reasoning_tokens=5))
        yield LlmStreamEvent("done")

    monkeypatch.setattr(provider_registry.get("mock"), "stream_chat", stream_chat)
    cfg = ProviderConfig("mock", "", "", "test")
    frame, usage = await engine.generate(cfg, work, previous, [], {"kind": "input", "text": "车来了吗？"})
    assert len(calls) == 1
    assert usage["total_tokens"] == 43
    assert usage["reasoning_tokens"] == 5
    assert frame["beats"][0]["words"] == "远处响起汽笛。"
    assert frame["beats"][-1]["words"] == frame["scene"]["words"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["disconnect", "provider", "format", "missing_spot"])
async def test_failure_does_not_retry_or_leak_reply(monkeypatch, fault):
    work, previous, reply = setup_round()
    calls = []

    async def stream_chat(config, messages, **opts):
        calls.append(True)
        if fault == "provider":
            yield LlmStreamEvent("error", error_message="server-only")
            return
        yield LlmStreamEvent("text_delta", text="server-only" if fault == "format" else json.dumps(reply))
        if fault != "disconnect":
            yield LlmStreamEvent("done")

    monkeypatch.setattr(provider_registry.get("mock"), "stream_chat", stream_chat)
    with pytest.raises(AppError) as exc:
        await engine.generate(
            ProviderConfig("mock", "", "", "test"), work, previous, [], {"kind": "spot", "id": "old"}
        )
    assert len(calls) == 1
    assert exc.value.status_code == 502
    assert "server-only" not in str(exc.value) + str(exc.value.details)


def test_all_original_states_support_free_handoff():
    work = original.manifest()
    pending = [original.start(work)]
    seen = set()
    while pending:
        frame = pending.pop()
        o = frame["original"]
        key = (o["id"], o["ep"], tuple(sorted(o["bag"])), o["route"], o["shot"], o["used"])
        if key in seen:
            continue
        seen.add(key)
        visible = protocol.public_frame(frame)
        assert visible["actions"] == frame["actions"]
        targets = {dest for dest, _ in o["options"] if dest != "find"}
        if o["next"]:
            targets.add(o["next"])
        for dest in targets:
            pending.append(original.advance(work, frame, {"kind": "original", "id": dest}))
        if frame["canExplore"]:
            for point in frame["spots"]:
                if not point["found"]:
                    pending.append(
                        original.advance(
                            work, frame, {"kind": "original", "id": "inspect", "item_id": point["id"]}
                        )
                    )
    assert {k[1] for k in seen} == {1, 2}


@pytest.mark.parametrize("anchor", ["free", "unmapped", "harbor"])
def test_detour_directions_do_not_assume_reunion(anchor):
    work, _, reply = setup_round()
    reply["private"]["anchor"] = anchor
    before = deepcopy(reply)
    body = json.loads(context.messages(work, reply, [], {"text": "先去买书"})[1]["content"])
    options = body["作者候选"]
    assert "arrival" in {c["id"] for c in options}
    assert all(set(c) == {"id", "条件"} and work["nodes"][c["id"]]["episode"] == 1 for c in options)
    assert body["current"]["private"]["anchor"] == "free"
    assert reply == before
    assert context._directions(work, "arrival", 1)[0]["id"] == "last"
    assert {"glow", "nightChoice"} <= {v["id"] for v in context._directions(work, "free", 2)}
