"""Original-mode playback of the frozen summer work; no model or client-owned state."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

Frame = dict[str, Any]


def manifest() -> Frame:
    """Read once at publish time. Playback uses the version bound to the save."""
    return json.loads(Path(__file__).with_name("summer.json").read_text(encoding="utf-8-sig"))


def author_notes(book: Frame) -> Frame:
    """Old published books included the lighthouse answer in their general event synopsis."""
    notes = dict(book.get("art_notes", {}))
    if book.get("version") in ("summer.1", "summer.2") and "events" in notes:
        notes["events"] = notes["events"].partition("两短一长")[0].rstrip()
    return notes


def start(manifest: Frame, episode: int = 1, prior: Frame | None = None) -> Frame:
    if episode not in (1, 2) or episode >= len(manifest["points"]) or episode >= len(manifest["episodes"]):
        raise ValueError("本话尚未开放")
    if episode == 1:
        state = dict(id="start", ep=1, bag=["photo", "ticket"], route="", used=False, shot="")
        if manifest.get("reveal"):
            state["read"] = []
        return _frame(manifest, state, 1)
    if not prior or not prior["ending"] or prior["original"]["ep"] != 1:
        raise ValueError("请先完成第一话")
    return _frame(manifest, {**deepcopy(prior["original"]), "ep": 2, "id": "port"}, prior["turn"] + 1)


def advance(manifest: Frame, current: Frame, action: Frame) -> Frame:
    """Accept only the published next beat, a visible choice, or a hotspot."""
    if action.get("kind") != "original" or action.get("text"):
        raise ValueError("原作只接受已编排的行动")
    state = deepcopy(current["original"])
    dest = action.get("id")
    item = action.get("item_id")
    if current["ending"]:
        if dest == "port" and state["ep"] == 1 and not item:
            return start(manifest, 2, current)
        raise ValueError("本话已结束")
    if dest == "inspect":
        if not current["canExplore"] or item not in {s["id"] for s in current["spots"] if not s["found"]}:
            raise ValueError("当前无法探索此处")
        state["bag"].append(item)
    elif item:
        reveal = manifest.get("reveal", {}).get(item)
        if (
            not reveal
            or state.get("read_actions", {}).get(item) != reveal["read"]
            or dest != reveal["read"][0]
        ):
            raise ValueError("当前无法翻看此物品")
        state["read"].append(item)
    else:
        # Recheck the variant against this branch's actual discoveries.
        _, actions = _resolve(manifest, state)
        if dest not in {key for key, _ in actions}:
            raise ValueError("当前剧情不可跳至此处")
        state["id"] = dest
        if dest == "old":
            state["used"] = True
        if dest in ("offer", "part"):
            state["route"] = "together" if dest == "offer" else "alone"
        if dest in ("signal", "portrait", "view"):
            state["shot"] = dest
    return _frame(manifest, state, current["turn"] + 1)


def action_text(current: Frame, action: Frame) -> str:
    """Describe a validated original step using only the labels shown on its parent frame."""
    dest, item = action["id"], action.get("item_id")
    if dest == "inspect":
        return "探索" + next(s["name"] for s in current["spots"] if s["id"] == item)
    state = current["original"]
    if item:
        return state["read_actions"][item][1]
    if dest == state["next"]:
        return state.get("next_label", "下一话 · 海风有回信" if dest == "port" else "继续")
    return next(label for key, label in state["options"] if key == dest)


def _resolve(book: Frame, state: Frame) -> tuple[Frame, list]:
    """Use one resolved option list for playback, validation and the free-mode handoff."""
    flags = {"found:" + k for k in state["bag"]}
    flags.update(("route:" + state["route"], "shot:" + state["shot"]))
    if state["used"]:
        flags.add("shared:old")
    node = book["nodes"][state["id"]]
    beat = next((v for v in node.get("variants", []) if v["when"] in flags), node)
    # 'find' in older manifests opened the local exploration overlay, never a story beat.
    state["options"] = [list(pair) for pair in beat["options"] if pair[0] != "find"]
    state["next"] = beat["next"]
    state["next_label"] = ""
    actions = deepcopy(state["options"])
    if state["id"] == "finish" and state["ep"] == 1:
        state["next"] = "port"
        state["next_label"] = "下一话 · " + book["episodes"][2]
    elif state["next"]:
        label = book["next_labels"].get(state["next"], "继续")
        if isinstance(label, dict):
            label = label.get(state["route"], "继续")
        elif book.get("version") in ("summer.1", "summer.2"):
            label = "继续"
        state["next_label"] = label
        actions.append([state["next"], label])
    return beat, actions


def handoff(book: Frame, current: Frame) -> Frame:
    """Recover unlocked options even on pre-fix saves. Never rewrite a historical frame."""
    result = deepcopy(current)
    _, result["actions"] = _resolve(book, result["original"])
    return result


def _frame(book: Frame, state: Frame, turn: int) -> Frame:
    key, episode = state["id"], state["ep"]
    ended, night = key == "finish", episode == 2
    together, shown = state["route"] == "together", state["used"]
    beat, actions = _resolve(book, state)
    title = beat.get("title", book["nodes"][key]["title"])
    bg, who, words, time = beat["bg"], beat["who"], beat["words"], beat["time"]
    if ended:
        title = book.get("endings", {}).get(state["shot"] if night else state["route"], title)
        bg = "night" if night else "go" if together else "station"
        time = "20:16" if night else "18:48"
    face = beat["face"] or ("looks0" if night else "cast2" if bg == "surprise" else "cast1")
    departed = night or key in ("farewell", "finish")
    if book.get("initial_present"):
        state["present"] = (
            ["me"] if departed and not night and not together else list(book["initial_present"])
        )
    place = book["places"][1 if night else 2 if departed else 0]
    people, edges = deepcopy(book["cast"]), deepcopy(book["edges"])
    xia, _, player = people
    player["location"] = place
    xia.update(
        image=face,
        location=book["places"][0] if departed and not night and not together else place,
        mood=words.splitlines()[0] if who == xia["name"] else "等待你的回应。",
    )
    if night:
        xia["outfit"] = "白衬衫 · 相机"
    if shown:
        edges[0].update(label="重拾约定", why="你们重新提起了照片背面的约定。")
        xia["notes"].insert(0, "你拿出了三年前的旧照。")
    if together:
        edges[0].update(label="旅伴" if departed else "约好同行", why="你把靠窗的 07B 递给了夏澄。")
        xia["notes"].insert(0, "收下了你给的 07B。")
    if departed:
        xia["notes"].insert(
            0, "和你搭上了末班车。" if together else "在海岬站送你离开，约定一个月后在白灯港重逢。"
        )
        player["notes"].insert(0, "和夏澄一起乘车。" if together else "独自坐车离开海岬站。")
    if state["shot"]:
        xia["notes"].insert(0, book["nodes"][state["shot"]]["title"])
    if "old" in state["bag"]:
        player["notes"].insert(0, "从木长椅中找到了旧照片。")
    objects = []
    state["read_actions"] = {}
    for k in state["bag"]:
        name, icon, description = book["items"][k]
        owner, status = "你", "随身"
        if k == "ticket":
            if tickets := book.get("protected_items", {}).get(k):
                state["ticket_owners"] = {ticket["id"]: ticket["owner"] for ticket in tickets}
                if together:
                    state["ticket_owners"]["07B"] = "xia"
                state["ticket_status"] = {
                    "07A": "used" if departed else "intact",
                    "07B": "used" if departed and together else "intact",
                }
            if together:
                owner = "你 · 07A ／ 夏澄 · 07B"
            status = (
                ("已检票" if together else "07A 已检票 · 07B 未用")
                if departed
                else "07B 已送出"
                if together
                else "未使用"
            )
        elif k == "old":
            status = "已展示" if shown else "未展示"
        elif k == "light" and state["shot"] == "signal":
            status = "已回应"
        elif k == "camera" and key in ("glow", "final", "finish") and night:
            status = "已拍摄"
        use = book["item_actions"].get(k)
        available = (
            not ended
            and use
            and status in ("随身", "未展示", "未使用")
            and (
                night
                and k in ("camera", "light", "sea")
                or not departed
                and k not in ("camera", "light", "sea")
            )
        )
        item_actions = [list(use)] if available else []
        if reveal := book.get("reveal", {}).get(k):
            if k in state["read"] or (k == "old" and shown):
                description += f"{reveal['prefix']}「{reveal['text']}」。"
            elif not ended:
                item_actions.append(list(reveal["read"]))
                state["read_actions"][k] = list(reveal["read"])
        objects.append(
            dict(
                id=k,
                name=name,
                icon=icon,
                desc=description,
                status=status,
                owner=owner,
                actions=item_actions,
            )
        )
    spots = [
        dict(id=k, x=x, y=y, name=name, found=k in state["bag"]) for k, x, y, name in book["points"][episode]
    ]
    return dict(
        turn=turn,
        original=state,
        scene=dict(
            id=key,
            title=title,
            who=who,
            words=words,
            visual=beat["face"] or bg,
            face=face,
            place=place,
            time=time,
            episode=episode,
            route="白灯港" if night else "海岬站",
        ),
        people=people,
        edges=edges,
        bag=objects,
        spots=spots,
        actions=actions,
        canExplore=not ended and (night or not departed),
        ending=ended,
    )
