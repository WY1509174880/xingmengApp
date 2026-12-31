"""Free performances must survive real director output without editorial gates."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest

from app.modules.theater.runtime import context, engine, protocol, snapshot
from app.modules.theater.runtime.router import Action, resolve
from tests.legacy_theater import continuity
from tests.test_theater_protocol import setup_round


def previous():
    book, old, proposed = setup_round()
    old.pop("original", None)
    old["_stage"] = continuity.initial(book, old)
    return book, old, snapshot.compact(proposed, book)


def accept(book, old, data, action=None):
    raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    parent = deepcopy(old)
    result = engine.decode(raw, book, old, action or {"kind": "input", "text": "我转告她约定。"}, uuid4())
    assert old == parent
    return result


def test_share_and_changed_props_are_the_directors_decision_even_on_an_old_save():
    book, old, d = previous()
    d["record"] = {"events": [dict(kind="share", ref="private-id", value="到了青川再聚")]}
    d["beats"] = [{"who": "你", "words": "我把林栀的回复念给她听。", "visual": "linzhi"}]
    d["bag"] = [dict(id="ticket", name="车票", owner="夏澄", desc="靠窗位换成了 08D。", status="已换票")]
    d["private"]["knowledge"] = {"xia": ["获悉：林栀约好在青川再聚。"]}
    d["people"][0]["extra"] = "只供导演"
    frame = accept(book, old, d)
    shown = protocol.public_frame(frame)
    assert shown["beats"] == d["beats"]
    assert shown["bag"][0]["desc"] == "靠窗位换成了 08D。"
    assert frame["private"] == d["private"]
    assert "只供导演" not in json.dumps(shown, ensure_ascii=False)
    assert not {"_stage", "private", "record", "original", "_generation"}.intersection(shown)
    assert "_stage" not in frame
    body = json.loads(context.messages(book, frame, [], {"text": "继续"})[-1]["content"])
    assert body["current"]["private"]["knowledge"] == d["private"]["knowledge"]
    assert "record" not in body["current"] and "已核准证据" not in body


def test_existing_saves_without_an_active_actor_do_not_hide_their_notes_from_the_director():
    book, old, d = previous()
    old["private"] = d["private"]
    old["private"]["knowledge"]["lin"] = ["只告诉过旧友的约定"]
    body = json.loads(context.messages(book, old, [], {"text": "联系她"})[1]["content"])
    assert "record" not in body["current"]
    assert body["current"]["private"]["knowledge"]["lin"] == ["只告诉过旧友的约定"]
    assert "只告诉过旧友的约定" not in json.dumps(protocol.public_frame(old), ensure_ascii=False)


def test_extra_actor_new_scene_and_nonstandard_art_survive_save_and_next_turn():
    book, old, d = previous()
    d["people"].append(dict(id="guest", name="摊主", image="new-art", notes=["今天很冷。"]))
    d["edges"] = [{"a": "guest", "b": "xia", "label": "初见", "why": "她来买鱼丸。"}]
    d["scene"].update(episode=3, face="surprise")
    d["beats"] = [{"who": "摊主", "words": "热的，拿好。", "visual": "未知插画"}]
    d["actions"] = [["自由:新选项", "拜托摊主把剩下两份关东煮一起包好，我想给学姐带一份。"]]
    d.pop("turn")
    frame = accept(book, old, d, {"kind": "spot", "id": "old"})
    public = protocol.public_frame(frame)
    assert public["turn"] == old["turn"] + 1
    assert public["people"][-1]["name"] == "摊主"
    assert public["scene"]["face"] == "surprise" and public["scene"]["episode"] == 3
    assert public["beats"] == d["beats"] and public["edges"] == d["edges"]
    assert resolve(public, Action(kind="action", id=public["actions"][0][0]))["text"] == d["actions"][0][1]
    nxt = json.loads(context.messages(book, frame, [], {"text": "再来两份"})[1]["content"])
    assert nxt["current"]["people"][-1]["name"] == "摊主"


@pytest.mark.parametrize("text", ["夜风忽然静了。", '{"beats":[{"words":"夜风忽然静了。"}]}'])
def test_text_or_minimal_shot_can_be_played_and_continued(text):
    book, old, _ = previous()
    frame = accept(book, old, text)
    shown = protocol.public_frame(frame)
    assert shown["scene"]["words"] == "夜风忽然静了。"
    assert shown["beats"][0]["words"] == "夜风忽然静了。"
    assert frame["_generation"] == text
    assert not shown["ending"]
    assert "夜风忽然静了。" in context.messages(book, frame, [], {"text": "回头"})[1]["content"]


def test_ending_order_and_player_copy_remain_literal():
    book, old, d = previous()
    d.update(people=[], bag=[], edges=[], ending=True, private={"goal": "不公开"}, original={"id": "no"})
    d["beats"] = [dict(who="路人", words="第" + str(i) + "拍 <雨>", visual="alt1") for i in range(9)]
    frame = accept(book, old, d)
    public = protocol.public_frame(frame)
    assert public["beats"] == d["beats"]
    assert public["ending"] and public["edges"] == public["people"] == public["bag"] == []
    assert "original" not in frame
    assert "不公开" not in json.dumps(public, ensure_ascii=False)


def test_generated_option_is_not_limited_by_the_keyboard_or_mapped_to_another_choice():
    book, old, d = previous()
    long_text = "我把沿途的站名逐字念给她听，" * 40
    d["actions"] = [["talk", long_text], ["talk", "再去问问"]]
    shown = protocol.public_frame(accept(book, old, d))
    assert len(shown["actions"]) == 2
    for (tag, label), wanted in zip(shown["actions"], [long_text, "再去问问"], strict=True):
        assert label == wanted
        assert resolve(shown, Action(kind="action", id=tag))["text"] == wanted


def test_damaged_private_envelope_is_never_rendered_as_dialogue():
    book, old, _ = previous()
    raw = '{"private": {"goal":"不要公开"}'
    frame = accept(book, old, raw)
    assert frame["_generation"] == raw
    assert "不要公开" not in str(protocol.public_frame(frame))
    assert not frame["scene"]["words"] and not frame["beats"]


async def test_free_turn_reload_rewind_and_charge_with_actual_transport_boundary(
    monkeypatch, db_session, client
):
    from uuid import UUID

    import httpx

    from app.config import get_settings
    from app.db.models import TheaterTurn
    from app.modules.ai import providers
    from tests.conftest import register_user
    from tests.test_theater_runtime import send, turn

    h, _ = await register_user(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "theater_runtime_model", "gemini-4-hydrogen")
    monkeypatch.setattr(settings, "default_llm_base_url", "https://relay.invalid/v1")
    monkeypatch.setattr(settings, "default_llm_api_key", "local-test-only")
    requests = []
    _, _, d = previous()
    d["beats"] = [dict(who="林栀", words="你可以把明天的约定转告她。", visual="linzhi")]
    d["people"][0]["mystery"] = "作者后台描述"
    d["actions"] = [["dm:send", "将刚刚收到的约定告诉夏澄"]]
    d["private"]["knowledge"]["lin"] = ["从未公开的蓝信封"]
    d["record"] = {"events": [dict(kind="share", ref="unavailable")]}
    replies = [json.dumps(d, ensure_ascii=False), "夏澄轻声应下了。", "风把车票吹到了长椅旁。"]

    def transport(request):
        prompt = json.loads(request.content)["messages"]
        requests.append(json.loads(prompt[1]["content"]))
        chunk = {
            "choices": [{"delta": {"content": replies[len(requests) - 1]}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 215, "completion_tokens": 118},
        }
        return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n")

    monkeypatch.setattr(
        providers, "_lite_client", lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(transport))
    )
    root = await send(client, h, "open", {"mode": "free"})
    path = root["id"] + "/"
    original_action = turn(root, text="给林栀发消息")
    first = await send(client, h, path + "turn", original_action)
    assert await send(client, h, path + "turn", original_action) == first
    assert len(requests) == 1
    saved = await db_session.get(TheaterTurn, UUID(first["head"]))
    assert saved.frame["_generation"] == replies[0] and saved.usage["total_tokens"] == 333
    assert "record" not in requests[0]["current"]
    resumed = await send(client, h, "open", {"mode": "free", "resume_id": first["id"]})
    assert resumed["nodes"][-1]["frame"]["beats"] == d["beats"]
    for hidden in ("蓝信封", "作者后台描述", "_generation", "record", "private"):
        assert hidden not in json.dumps(resumed, ensure_ascii=False)
    second = await send(client, h, path + "turn", turn(resumed, kind="action", id="dm:send"))
    assert second["nodes"][0]["frame"]["scene"]["words"] == replies[1]
    assert requests[1]["current"]["private"]["knowledge"]["lin"] == ["从未公开的蓝信封"]
    assert requests[1]["action"]["text"] == "将刚刚收到的约定告诉夏澄"
    back = await send(
        client,
        h,
        path + "restore",
        {"head": second["head"], "generation": second["generation"], "target": root["head"]},
    )
    branch = await send(client, h, path + "turn", turn(back, text="去长椅旁看看"))
    assert branch["nodes"][0]["parent"] == root["head"]
    assert "蓝信封" not in json.dumps(requests[2], ensure_ascii=False)
    assert "轻声应下" not in json.dumps(requests[2], ensure_ascii=False)
    assert len(requests) == 3


@pytest.mark.parametrize(
    ("reply", "prose"),
    [
        (
            '下面是演出。\n~~~JSON\n{"beats":[{"words":"到了。"}],"private":{"goal":"晚点才会揭晓"}}\n~~~',
            "到了。",
        ),
        ('{"text":"到站了。","private":{"goal":"晚点才会揭晓"}}\n（完）', "到站了。"),
        ("[林栀的语音] 下一站见。", "[林栀的语音] 下一站见。"),
        ('[{"who":"林栀","words":"回头。"}]', "回头。"),
    ],
)
def test_prose_and_wrapped_frames_share_no_backstage_notes(reply, prose):
    book, old, _ = previous()
    result = accept(book, old, reply)
    public = protocol.public_frame(result)
    assert public["scene"]["words"] == prose
    assert result["_generation"] == reply
    assert "晚点才会揭晓" not in json.dumps(public, ensure_ascii=False)


@pytest.mark.parametrize("bad", ["  \n  ", '回复如下\n{"private":{"goal":"秘密"}'])
def test_no_fabricated_dialogue_or_exposed_private_frame(bad):
    book, old, _ = previous()
    frame = accept(book, old, bad)
    visible = protocol.public_frame(frame)
    assert frame["_generation"] == bad
    assert not visible["scene"]["words"].strip() and not visible["beats"]
    assert "秘密" not in json.dumps(visible, ensure_ascii=False)
    assert old["scene"]["words"] and frame["turn"] == old["turn"] + 1


@pytest.mark.parametrize("key", ["free-night-market", "harbor"])
def test_director_can_keep_a_free_scene_key_outside_the_author_outline(key):
    book, old, d = previous()
    d["private"]["anchor"] = key
    frame = accept(book, old, d)
    wire = json.loads(context.messages(book, frame, [], {"text": "继续"})[1]["content"])
    assert wire["current"]["private"] == d["private"]
    assert wire["作者候选"]
    assert all(book["nodes"][c["id"]]["episode"] == frame["scene"]["episode"] for c in wire["作者候选"])


def test_no_autogenerated_knowledge_when_the_director_empties_their_notes():
    book, old, d = previous()
    d["private"] = {}
    d["people"][0]["notes"] = ["对话之外的人物简介"]
    frame = accept(book, old, d)
    wire = json.loads(context.messages(book, frame, [], {"text": "继续"})[1]["content"])
    assert wire["current"]["private"] == {}
