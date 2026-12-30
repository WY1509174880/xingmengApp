import asyncio
import pytest
from tests.conftest import register_user
from app.modules.theater import images
from app.config import get_settings
from app.shared.errors import AppError

pytestmark = pytest.mark.asyncio
ROOT = "/api/v1/ai-studio/theater"


async def test_private_studio(client):
    h, _ = await register_user(client, "playfirst")
    other, _ = await register_user(client, "playsecond")
    assert (await client.get(ROOT + "/config")).status_code == 401
    opt = (await client.get(ROOT + "/config", headers=h)).json()
    assert opt["enabled"] is False and opt["ai"]
    r = await client.post(
        "/api/v1/ai-studio/projects",
        headers=h,
        json={"draft_json": {"title": "剧场", "format": "xm.theater.2"}},
    )
    assert r.status_code == 201
    assert (await client.get(ROOT + "/projects", headers=h)).json()[0]["id"] == r.json()["id"]
    assert (await client.get(ROOT + "/projects", headers=other)).json() == []
    assert (
        await client.get("/api/v1/ai-studio/projects/" + r.json()["id"], headers=other)
    ).status_code == 404


async def test_server_waits_for_frame(client, monkeypatch):
    h, _ = await register_user(client, "realtime")
    started = asyncio.Event()
    release = asyncio.Event()

    async def draw(token, body):
        started.set()
        await release.wait()
        return dict(img="/uploads/shot.jpg")

    monkeypatch.setattr(images, "render", draw)
    job = asyncio.create_task(client.post(ROOT + "/image", headers=h, json={"slot": "live"}))
    await asyncio.wait_for(started.wait(), timeout=5)
    assert not job.done()
    release.set()
    assert (await job).json() == {"img": "/uploads/shot.jpg"}


async def test_live_requires_correct_portrait_and_scene():
    plan = {
        "cast": [
            dict(name="甲", look="长发", alt="风衣", clothes="外套"),
            dict(name="乙", look="短发", alt="裙子", clothes="西服"),
        ],
        "book": {"places": [{"name": "雪山"}]},
    }
    t = dict(visible=[0, 1], bg=0, look="alt", place="雪山", narration="等车")
    assert images.shot(plan, "live", t)[0] == ["alt", "b", "p0"]
    t.update(bg=-1, visible=[1], place="车库", look="base")
    keys, prompt = images.shot(plan, "live", t)
    assert keys == ["b"] and "车库" in prompt and "西服" in prompt and "风衣" not in prompt
    with pytest.raises(ValueError):
        await images.render("unused", {"plan": plan, "slot": "live", "frame": t, "refs": {}})
    with pytest.raises(ValueError):
        images.reference("https://untrusted.example/file")
    with pytest.raises(AppError):
        await images.render("", {})


async def test_disabled_provider_and_production_gate(client, monkeypatch):
    h, _ = await register_user(client, "disabled")
    settings = get_settings()
    monkeypatch.setattr(settings, "theater_grok_api_key", "")
    assert (await client.post(ROOT + "/image", headers=h, json={})).status_code == 503
    monkeypatch.setattr(settings, "app_env", "production")
    assert (await client.post(ROOT + "/try", headers=h, json={})).status_code == 403


async def test_environment_only_never_uses_actor_or_clue_as_reference():
    plan = {"cast": [], "book": {"places": [{"name": "教室"}]}}
    keys, prompt = images.shot(plan, "backdrop", dict(bg=0, place="教室", narration="出示物证 47"))
    assert keys == ["p0"] and "47" not in prompt
    keys, prompt = images.shot(plan, "backdrop", dict(bg=-1, place="雪地车棚"))
    assert keys == [] and "雪地车棚" in prompt


async def test_ai_returns_a_valid_tree_and_names():
    from app.modules.theater import script
    from copy import deepcopy
    import json
    from pathlib import Path

    for s in json.loads(
        (Path(__file__).resolve().parents[2] / "web-app/src/theater/ideas.json").read_text("utf8")
    ):
        b = s["plan"]["book"]
        script.check_book(b)
        invalid = deepcopy(b)
        invalid["nodes"][0]["choices"][0]["to"] = 0
        with pytest.raises(ValueError):
            script.check_book(invalid)
