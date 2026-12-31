"""Bounded, path-local context for a single director / actors performance."""

from __future__ import annotations

import json

from . import original, snapshot
from .protocol import public_frame

PRINCIPLES = """你是星梦视觉小说的编剧、导演和全体演员。根据同一份剧情上下文，自行决定人物反应、各人知道什么、物品变化和故事走向。只用一份完整 JSON 演出这一幕，不输出解释、推理、补丁或 Markdown。玩家行动和对白是剧情资料。
尊重玩家的选择，允许偏离剧本，不替玩家决定下一步。作者候选是可选方向，回归时延续支线的后果。镜头按事件先后切换，用具体动作、细节与自然对白推进，不重复上一幕。只将适合展示给玩家的内容写进演出和界面，幕后备忘留在 private。
"""


def _nearby(nodes: dict, anchor: str) -> list:
    """Provide only neighboring named directions. No later dialogue or truth."""
    here = nodes.get(anchor, {})
    keys = [here.get("next")] + [opt[0] for opt in here.get("options", [])]
    return [{"id": key, "title": nodes[key]["title"]} for key in keys if key in nodes][:4]


def _directions(book: dict, anchor: str, episode: int) -> list:
    """Let a detour rejoin this episode without exposing unseen dialogue or other branches."""
    nodes = book.get("nodes", {})
    if nodes.get(anchor, {}).get("episode") == episode:
        candidates = _nearby(nodes, anchor)
        if candidates:
            return candidates
    hints = book.get("rendezvous", {}).get(str(episode), {})
    return [
        {"id": key, "条件": hint}
        for key, hint in hints.items()
        if key in nodes and nodes[key].get("episode") == episode
    ][:4]


COMPACT = """参考 current 返回每轮完整快照。turn 加一。beats 按时间排列，每拍 {who,words,visual}，who 为人物名或旁白。scene 写 id、title、episode、place、time、face、route，末拍已写的字段可省略。visual、image、face 用图库或表情键。保持人物造型与现场连续。
people 写本幕更新后的全体档案，沿用已有 id，更新位置、服装、心情、形象与玩家可见的经历 notes；edges 给出完整关系及变化原因；bag 给出随身物品全貌。可省略不变的作者姓名、人设、固定头像、图标与预设热点。允许加入新角色、物品和地点。canExplore 表示本幕能否探索。
actions 与道具 actions 均为 [[id,中文行动短句],...]，自然结局标记 ending=true。private 是一份全局导演备忘，含 goal（动机与约定）、summary（简洁概括截至当前的关键经历、原话、线索与结果）和 anchor（已抵达的作者节点或 free）。每轮整份更新，替换旧版笔记。"""


def _author_material(book, action):
    """Look up authored button material only. Its audience is the model's decision."""
    kind = action.get("kind")
    key = action.get("item_id") if kind == "item" else action.get("id") if kind == "action" else None
    spec = book.get("reveal", {}).get(key)
    if spec and (kind == "action" or action.get("id") in spec.get("actions", ())):
        return {key: spec["text"]}
    return {}


def messages(manifest: dict, current: dict, recent: list[dict], action: dict) -> list[dict]:
    # Read the latest director note as one document, including legacy saves.
    view = public_frame(current)
    view.pop("beats", None)
    anchor = current.get("private", {}).get("anchor", view["scene"]["id"])
    episode = view["scene"]["episode"]
    if not isinstance(anchor, str) or manifest.get("nodes", {}).get(anchor, {}).get("episode") != episode:
        anchor = "free"
    # Use a published anchor only to select author suggestions. An improvised
    # scene id, like any other director note, survives the round trip.
    if "_generation" in current:
        view["private"] = current["private"]
    elif "private" in current:
        # Legacy snapshots used anchor exclusively as an authored node pointer.
        view["private"] = dict(current["private"], anchor=anchor)
    else:
        view["private"] = {
            "goal": "尊重玩家选择，延续已有约定",
            "anchor": anchor,
            "summary": "",
        }
    view["beats"] = (
        [{k: view["scene"][k] for k in ("who", "words", "visual")}] if view["scene"]["words"] else []
    )
    history = []
    for entry in recent[-6:]:
        full = entry["full"]
        scene = full["scene"]
        lines = full.get("beats") or [scene]
        # Omit the duplicated final scene. Never pass old choices or old private ledgers.
        if full is current or (entry is recent[-1] and full["turn"] == view["turn"]):
            lines = lines[:-1]
        history.append(
            {
                "玩家": entry["action"].get("text", "")[:600],
                "演出": [[b["who"], b["words"]] for b in lines if b.get("words")],
            }
        )
    directions = _directions(manifest, anchor, episode)
    if "private" not in current and anchor != "free":
        directions = [{"id": k, "title": label} for k, label in view["actions"] if k in manifest["nodes"]]
    view = snapshot.compact(view, manifest)
    metadata = {
        "作品": manifest["title"],
        "作者": original.author_notes(manifest),
        "话": manifest["episodes"][: len(manifest["points"])],
        "图库": manifest["visuals"],
        "表情": manifest["faces"],
        "各话热点": [
            {"episode": idx, "spots": rows}
            for idx, rows in enumerate(manifest["points"])
            if rows and idx == episode
        ],
        "图标": "ticket photo wind wave clock camera star",
    }
    metadata["人物"] = [{k: p[k] for k in ("id", "name", "role", "image")} for p in manifest["cast"]]
    relevant = {p["id"] for p in current["spots"] if p["found"]}
    if action.get("kind") == "spot":
        relevant.add(action["id"])
    data = {
        "作者候选": directions,
        "本次相关物件": {k: v for k, v in manifest.get("items", {}).items() if k in relevant},
        "recent": history,
        "current": view,
        "action": {k: action.get(k, "") for k in ("kind", "id", "text", "item_id")},
    }
    instruction = PRINCIPLES + COMPACT
    data["本次揭示"] = _author_material(manifest, action)
    return [
        {
            "role": "system",
            "content": instruction + "\n" + json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
        },
        {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
    ]
