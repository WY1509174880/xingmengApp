"""Reference-only synchronous renders. No background jobs or arbitrary URL reads."""

import asyncio
import base64

import httpx

from app.shared import storage
from app.shared.errors import AppError

from .script import guard

STYLE = "商业级原创成年角色日系视觉小说，干净线稿，细腻光影，统一人物比例。拒绝字幕、水印、分格。不可画任何可供推理的文字、暗号、物证特写或新线索，细节由原图展示。"


def shot(plan, slot, frame=None):
    cast = plan["cast"]
    b = plan["book"]

    def identity(i, alt=False):
        r = cast[i]
        return r["name"] + "，" + r["look"] + "。" + r["alt" if alt else "clothes"]

    if slot in ("a", "b", "a2", "b2", "alt"):
        i = 0 if slot[0] == "a" else 1
        who = identity(i, slot == "alt")
        if slot == "alt":
            return ["a"], who + "。按以上设定换装，保留参考图原人物五官、发型、发色和配饰。"
        if slot.endswith("2"):
            return [slot[0]], who + "。严格保留同一人、发型和衣服。单人半身立绘，纯色背景，动作表情：" + cast[
                i
            ]["expression"]
        return [], who + "。单人定妆，正面平视，头顶至膝，纯色背景。"
    if slot in ("p0", "p1", "p2"):
        place = b["places"][int(slot[1])]
        return [], "无人场景空镜。" + place["name"] + "。" + place["visual"]
    if slot == "backdrop":
        bg = frame["bg"]
        keys = ["p" + str(bg)] if bg in range(len(b["places"])) else []
        return keys, "视觉小说环境空镜。场景为" + frame["place"] + "。" + (
            "严格沿用参考环境、陈设与光线。" if keys else ""
        ) + "所有人物在镜头外，空无一人，不要人物、手、文字、展示物或可辨认的证据。"
    if slot == "live":
        ids = frame["visible"]
        guard(1 <= len(ids) <= 2 and all(i in (0, 1) for i in ids), "演员不完整")
        alt = frame["look"] == "alt"
        location = frame["place"]
        bg = frame["bg"]
        action = frame["narration"]
    else:
        guard(slot in ("cover", "peak", "end1", "end2"), "画面类型无效")
        n = next((x for x in b["nodes"] if x.get("slot") == slot), None)
        guard(n, "请先为该镜头分配节点")
        bg = n["place"]
        guard(0 <= bg < len(b["places"]), "请先确认场景")
        location = b["places"][bg]["name"]
        action = n["shot"] + "。" + n["text"]
        ids = [0, 1]
        alt = slot == "end2"
    refs = ["alt" if alt and i == 0 else "ab"[i] for i in ids]
    who = "。".join(
        f"参考图{j + 1}是" + ("甲" if i == 0 else "乙") + identity(i, alt and i == 0)
        for j, i in enumerate(ids)
    )
    if 0 <= bg < len(b["places"]):
        refs.append("p" + str(bg))
        who += "。最后一张只参考环境"
    return (
        refs,
        f"{who}。严格保持各自面孔与衣服，禁止串装。玩家在镜头外，仅以上角色出镜。当前地点为{location}，动作：{action}",
    )


def reference(value):
    guard(isinstance(value, str) and value.startswith("data:image/"), "参考图缺失，请先定妆或上传原画")
    raw = base64.b64decode(value.split(",", 1)[1], validate=True)
    guard(len(raw) <= storage.MAX_IMAGE_BYTES, "参考图过大")
    mime, _ = storage.detect_image_type(raw)
    guard(mime in ("image/jpeg", "image/png", "image/webp"), "不支持该格式")
    return dict(type="image_url", url="data:" + mime + ";base64," + base64.b64encode(raw).decode())


async def render(token, body):
    if not token:
        raise AppError("NO_RENDERER", "尚未配置剧场生图服务，可先上传素材", 503)
    slot = body["slot"]
    keys, prompt = shot(body["plan"], slot, body.get("frame"))
    refs = body.get("refs", {})
    if slot in ("a", "b") and slot in refs:
        keys = [slot]
        prompt += " 严格沿用原画人物面部和发型。"
    images = [reference(refs.get(k)) for k in keys]
    payload = dict(
        model="grok-imagine-image-2.0",
        prompt=STYLE + prompt + "。" + body.get("note", "")[:400],
        resolution="1k",
        quality="low",
        response_format="b64_json",
        aspect_ratio="3:4" if slot in ("a", "b", "a2", "b2", "alt") else "16:9",
    )
    if len(images) == 1:
        payload["image"] = images[0]
    elif images:
        payload["images"] = images
    try:
        async with httpx.AsyncClient(timeout=160) as client:
            result = await client.post(
                "https://api.grok.com/v1/images/" + ("edits" if images else "generations"),
                headers={"Authorization": "Bearer " + token},
                json=payload,
            )
            result.raise_for_status()
            raw = base64.b64decode(result.json()["data"][0]["b64_json"], validate=True)
            info = await asyncio.to_thread(storage.save_image_bytes, raw, category="theater")
            return dict(img=info["url"])
    except Exception as e:
        raise AppError("RENDER_FAILED", "未收到可用画面，保留上一幕。请核对服务状态后重试。", 502) from e
