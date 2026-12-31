"""Regression coverage for the authored episodes and original-to-free handoff."""

import json
from copy import deepcopy
from itertools import product
from pathlib import Path
from uuid import uuid4

import pytest

from app.modules.theater.runtime import context, original, protocol
from app.modules.theater.runtime.router import Action, resolve
from tests.conftest import register_user
from tests.legacy_theater import continuity
from tests.legacy_theater.protocol import validate


def _step(work, frame, target, item=""):
    parent = deepcopy(frame)
    child = original.advance(work, frame, {"kind": "original", "id": target, "item_id": item})
    assert frame == parent
    assert child["turn"] == parent["turn"] + 1
    assert original.action_text(frame, {"id": target, "item_id": item})
    # Any beat can be the first frame of free performance. Check its real protocol.
    public = protocol.public_frame(child)
    assert validate(public, None, work) == public
    return child


def _play(work, frame, route):
    for key in route.split():
        frame = _step(work, frame, key)
    return frame


def _explore(work, frame, flags):
    assert frame["canExplore"]
    for hit, spot in zip(flags, frame["spots"], strict=True):
        if hit:
            frame = _step(work, frame, "inspect", spot["id"])
    assert [s["found"] for s in frame["spots"]] == list(flags)
    return frame


def test_all_400_summer_routes():
    work = original.manifest()
    frozen = deepcopy(work)
    start = original.start(work)
    routes = 0
    # Each episode offers two standard choices plus one unlocked by a discovery.
    for flags in product((False, True), repeat=6):
        station = _play(work, start, "breeze turn search")
        decision = _play(work, _explore(work, station, flags[:3]), "ask decision")
        for first in ["offer", "part"] + (["old offer"] if flags[1] else []):
            end = _play(work, decision, first + " arrival last farewell finish")
            assert end["ending"] and end["original"]["ep"] == 1
            assert end["original"]["route"] == ("alone" if first == "part" else "together")
            harbor = _play(work, end, "port remember harbor")
            assert harbor["bag"][1]["owner"] == end["bag"][1]["owner"]
            choice = _step(work, _explore(work, harbor, flags[3:]), "nightChoice")
            for second in ["portrait", "view"] + (["signal"] if flags[3] else []):
                final = _play(work, choice, second + " glow final finish")
                assert final["ending"] and final["original"]["ep"] == 2
                assert final["original"]["shot"] == second
                assert len(final["bag"]) == 2 + sum(flags)
                assert not final["actions"] and not final["canExplore"]
                routes += 1
    assert routes == 400
    assert work == frozen


def test_exploration_can_continue_in_free_mode():
    work = original.manifest()
    station = _play(work, original.start(work), "breeze turn search")
    harbor = _play(work, station, "ask decision part arrival last farewell finish port remember harbor")
    for original_frame, target in ((station, "ask"), (harbor, "nightChoice")):
        frame = protocol.public_frame(original_frame)
        assert "original" not in frame
        assert frame["canExplore"] and not frame["ending"]
        assert frame["actions"][0][0] == target
        assert len(frame["spots"]) == 3 and not any(h["found"] for h in frame["spots"])


def test_unauthorized_actions_never_advance_a_save():
    work = original.manifest()
    start = original.start(work)
    decision = _play(work, start, "breeze turn search ask decision")
    found = _step(work, decision, "inspect", "old")
    for frame, target, item in [
        (start, "port", ""),
        (start, "inspect", "light"),
        (start, "breeze", "photo"),
        (start, "read", "old"),
        (start, "read", "photo"),
        (start, "give", "ticket"),
        (decision, "old", ""),
        (decision, "find", ""),
        (found, "inspect", "old"),
    ]:
        with pytest.raises(ValueError):
            _step(work, frame, target, item)
    with pytest.raises(ValueError):
        original.start(work, episode=2, prior=decision)
    with pytest.raises(ValueError):
        original.advance(work, start, {"kind": "input", "text": "skip"})


def _intervene(work, frame):
    before = deepcopy(frame)
    handoff = original.handoff(work, frame)
    handoff["_stage"] = continuity.initial(work, handoff)
    handoff.pop("original")
    handoff["turn"] = 1
    assert frame == before
    return handoff


def _request(work, frame, kind, key, item=""):
    free = _intervene(work, frame)
    action = resolve(free, Action(kind=kind, id=key, item_id=item, text="伪造的标题"))
    messages = context.messages(work, free, [], action)
    body = json.loads(messages[-1]["content"])
    assert body["action"]["text"] == action["text"] != "伪造的标题"
    assert [[c["id"], c["title"]] for c in body["作者候选"]] == frame["actions"]
    return messages


@pytest.mark.parametrize(
    "route,label,holder", [("offer", "继续 · 同行", "xia"), ("part", "继续 · 分别", "me")]
)
def test_handoff_and_navigation_keep_the_chosen_route(route, label, holder):
    work = original.manifest()
    station = _play(work, original.start(work), "breeze turn search ask decision")
    assert [pair[0] for pair in station["actions"]] == ["offer", "part"]
    assert "拿出三年前的照片" not in str(_request(work, station, "action", route))
    arrived = _play(work, station, route + " arrival")
    assert arrived["actions"] == [["last", label]]
    for frame in (arrived, _step(work, arrived, "last")):
        dest = frame["original"]["next"]
        assert original.action_text(frame, {"id": dest}) == label
        assert "和她道别" not in str(_request(work, frame, "action", dest))
        stage = _intervene(work, frame)["_stage"]
        assert stage["objects"] == {"07A": ["me", "intact"], "07B": [holder, "intact"]}
    departed = _play(work, arrived, "last farewell")
    later = _play(work, departed, "finish port")
    for frame in (departed, later):
        stage = _intervene(work, frame)["_stage"]
        assert stage["objects"] == {
            "07A": ["me", "used"],
            "07B": [holder, "used" if holder == "xia" else "intact"],
        }
        assert stage["present"] == (["me"] if frame is departed and holder == "me" else ["me", "xia"])
    undecided = deepcopy(arrived)
    undecided["original"]["route"] = ""
    assert original.handoff(work, undecided)["actions"] == [["last", "继续"]]


def test_reading_and_sharing_photographs_are_distinct():
    work = original.manifest()
    start = original.start(work)
    inscription = work["reveal"]["photo"]["text"]
    assert inscription not in str(start)
    assert inscription in str(_request(work, start, "item", "look", "photo"))
    read = _step(work, start, "look", "photo")
    assert inscription in str(read["bag"])
    with pytest.raises(ValueError):
        _step(work, read, "look", "photo")

    choice = _play(work, start, "breeze turn search ask decision")
    found = _step(work, choice, "inspect", "old")
    assert found["original"]["options"] == found["actions"]
    assert found["actions"][2] == ["old", "拿出三年前的照片"]
    words = work["reveal"]["old"]["text"]
    assert words not in str(found)
    assert words not in str(_request(work, found, "action", "part"))
    assert words in str(_request(work, found, "action", "old"))
    assert words in str(_request(work, found, "item", "read", "old"))
    private = _step(work, found, "read", "old")
    assert words in str(private["bag"])
    assert private["people"] == found["people"] and private["edges"] == found["edges"]
    assert _intervene(work, private)["_stage"]["readers"] == {"old": ["me"]}
    for source in (private, found):
        shared = _step(work, source, "old")
        assert words in shared["scene"]["words"]
        assert _intervene(work, shared)["_stage"]["readers"] == {"old": ["me", "xia"]}
        assert shared["actions"] == [["offer", "继续"]]
        with pytest.raises(ValueError):
            _step(work, shared, "read", "old")


def test_unpublished_and_undiscovered_material_is_not_sent():
    work = original.manifest()
    start = original.start(work)
    assert work["version"] == "summer.3"
    assert len(work["episodes"]) == len(work["points"]) == 3  # index 0 is the empty placeholder
    with pytest.raises(ValueError, match="尚未开放"):
        original.start(work, episode=3)
    assets = Path(__file__).resolve().parents[2] / "web-app" / "public" / "theater-summer"
    public_assets = "".join(
        p.read_text(encoding="utf-8") for p in assets.iterdir() if p.suffix in (".html", ".js")
    )
    opening = str(start) + str(_request(work, start, "action", "breeze"))
    for hidden in (
        "玻璃灯",
        "两短一长",
        "两短，一长",
        "我在这里",
        "下一站，晴天",
        "ep-3",
        "用灯光回答她",
        "拿出三年前的照片",
        work["reveal"]["old"]["text"],
        work["reveal"]["photo"]["text"],
    ):
        assert hidden not in opening
        assert hidden not in public_assets
    choice = _play(
        work,
        start,
        "breeze turn search ask decision part arrival last farewell finish port remember harbor nightChoice",
    )
    assert "潮水" in str(choice)
    assert [pair[0] for pair in choice["actions"]] == ["portrait", "view"]
    with pytest.raises(ValueError):
        _step(work, choice, "signal")
    tide = _step(work, choice, "inspect", "sea")
    light = _step(work, choice, "inspect", "light")
    assert "玻璃灯" in str(tide["bag"]) and "两短一长" not in str(tide)
    assert "玻璃灯" not in str(light) and "两短一长" in str(light["bag"])
    assert light["actions"][2] == ["signal", "用灯光回答她"]
    assert "玻璃灯" not in str(_request(work, light, "action", "signal"))
    assert "两短一长" not in str(_request(work, choice, "spot", "sea"))
    assert "玻璃灯" in str(_request(work, choice, "spot", "sea"))
    assert "两短一长" in str(_request(work, choice, "spot", "light"))
    assert "玻璃灯" not in str(_request(work, choice, "action", "view"))


@pytest.mark.parametrize("version", ["summer.1", "summer.2"])
def test_legacy_frozen_versions_repair_handoff_without_rewriting_the_source(version):
    work = original.manifest()
    work["version"] = version
    for key in ("reveal", "protected_items", "initial_present", "theater_protocol"):
        del work[key]
    work["episodes"].append("下一站，晴天")
    work["art_notes"]["events"] += "两短一长的灯光暗号代表「我在这里」。"
    work["next_labels"]["last"] = "和她道别"
    before = deepcopy(work)
    start = original.start(work)
    assert "两短一长" not in str(original.author_notes(work))
    decision = _play(work, start, "breeze turn search ask decision")
    found = _step(work, decision, "inspect", "old")
    found["actions"] = found["actions"][:2]
    frozen = deepcopy(found)
    assert original.handoff(work, found)["actions"][2][0] == "old"
    arrival = _play(work, found, "offer arrival")
    arrival["actions"] = [["last", "和她道别"]]
    assert original.handoff(work, arrival)["actions"] == [["last", "继续"]]
    assert found == frozen and work == before


async def test_original_http_handoff_and_restore_do_not_preload_sibling_discoveries(client):
    headers, _ = await register_user(client)

    async def post(route, **body):
        result = await client.post("/api/v1/theater/" + route, json=body, headers=headers)
        assert result.status_code == 200, result.text
        return result.json()

    save = await post("open", mode="original")
    path = save["id"] + "/"

    async def step(key, item=""):
        nonlocal save
        save = await post(
            path + "turn",
            head=save["head"],
            generation=save["generation"],
            request_id=str(uuid4()),
            action={"kind": "original", "id": key, "item_id": item},
        )
        return save["nodes"][0]

    for target in ["breeze", "turn", "search", "ask", "decision"]:
        await step(target)
    found = await step("inspect", "old")
    free = await post("open", mode="free", source_turn=save["head"])
    assert free["nodes"][0]["frame"]["actions"] == found["frame"]["original"]["options"]
    assert free["nodes"][0]["frame"]["actions"][2][0] == "old"
    assert "谁先走" not in str(free)
    assert (await step("old"))["action"]["text"] == found["frame"]["actions"][2][1]
    for target in ["offer", "arrival", "last", "farewell", "finish", "port", "remember", "harbor"]:
        node = await step(target)
        if target == "last":
            assert node["action"]["text"] == "继续 · 同行"
    harbor = save["head"]
    assert "玻璃灯" in str(await step("inspect", "sea"))
    tide = save["head"]
    restored = await post(path + "restore", head=tide, generation=save["generation"], target=harbor)
    assert "玻璃灯" not in str(restored) and "水里的星光" not in str(restored)
    assert "玻璃灯" in str(
        await post(path + "restore", head=harbor, generation=restored["generation"], target=tide)
    )
