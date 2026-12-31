"""Runtime integration through authentication, sessions, ORM, wallet and branches."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.models import TheaterSession, TheaterTurn, WalletLedger
from app.modules.theater.runtime import engine
from app.shared.errors import AppError
from tests.conftest import register_user

BASE = "/api/v1/theater/"


def cursor(data):
    return dict(head=data["head"], generation=data["generation"])


def turn(data, kind="input", **kwargs):
    return {**cursor(data), "request_id": str(uuid4()), "action": {"kind": kind, **kwargs}}


async def send(client, headers, path, body, status=200):
    r = await client.post(BASE + path, json=body, headers=headers)
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def director(monkeypatch):
    calls = []

    async def generate(cfg, book, current, recent, action):
        calls.append((current, recent, action))
        full = deepcopy(current)
        full["turn"] += 1
        full["scene"]["words"] = action["text"]
        full["private"] = {"goal": "幕后目标不可见", "anchor": "free", "knowledge": {}}
        return full, dict(
            prompt_tokens=4500,
            completion_tokens=2000,
            cached_tokens=1000,
            reasoning_tokens=300,
            duration_ms=2200,
        )

    monkeypatch.setattr(engine, "generate", generate)
    return calls


async def test_branch_rewind_privacy_and_spending(client, db_session, director):
    h, _ = await register_user(client)
    other, _ = await register_user(client, "tester_second")
    a = await send(client, h, "open", {"mode": "original"})
    aroot = a["head"]
    pa = a["id"] + "/turn"
    await send(client, h, pa, turn(a, "original", id="finish"), 400)
    a = await send(client, h, pa, turn(a, "original", id="breeze"))
    assert not director
    assert a["nodes"][0]["frame"]["original"]["id"] == "breeze"
    await send(client, other, "open", {"mode": "free", "source_turn": a["head"]}, 404)
    b = await send(client, h, "open", {"mode": "free", "source_turn": a["head"]})
    assert a["id"] != b["id"] and b["nodes"][0]["frame"]["scene"] == a["nodes"][0]["frame"]["scene"]
    assert "original" not in b["nodes"][0]["frame"]
    path = b["id"] + "/"
    await send(client, other, path + "turn", turn(b, text="越权演出"), 404)
    await send(client, h, path + "turn", turn(b, "item", id="t", item_id="unseen"), 400)
    await send(client, h, path + "turn", turn(b, "action", id="not-an-action"), 400)
    await send(client, h, path + "turn", {**turn(b, text="非法字段"), "frame": {"turn": 9}}, 422)
    assert not director
    req = turn(b, text="青春暗号")
    x = await send(client, h, path + "turn", req)
    assert "private" not in x["nodes"][0]["frame"]
    assert (await db_session.get(TheaterTurn, UUID(x["head"]))).frame["private"]["goal"] == "幕后目标不可见"
    y = await send(client, h, path + "turn", req)
    assert x == y and len(director) == 1
    await send(client, h, path + "turn", turn(b, text="延迟"), 409)
    await send(client, h, path + "restore", {**cursor(x), "target": aroot}, 404)
    restored = await send(client, h, path + "restore", {**cursor(x), "target": b["head"]})
    assert restored["head"] == b["head"]
    await send(client, h, path + "turn", turn(b, text="同一节点旧游标"), 409)
    z = await send(client, h, path + "turn", turn(restored, text="另一条路线"))
    assert z["nodes"][0]["branch"] != x["nodes"][0]["branch"]
    assert "青春暗号" not in str(director[-1])
    assert director[-1][1][0]["full"]["scene"]["id"] == "start"
    assert b["source_session"] == a["id"]
    assert (await send(client, h, "open", {"mode": "original"}))["head"] == a["head"]
    all_nodes = await send(client, h, "open", {"mode": "free"})
    assert len(all_nodes["nodes"]) == 3
    assert (await client.get(BASE + "saves", headers=other)).json() == []
    records = list(await db_session.scalars(select(WalletLedger).filter_by(ref_type="theater_turn")))
    assert len(records) == 2
    assert str(records[0].delta_stardust) == "-0.9750"


async def test_failure_then_retry_and_cancel(client, db_session, monkeypatch, director):
    h, _ = await register_user(client)
    b = await send(client, h, "open", {"mode": "free"})
    path = b["id"] + "/turn"
    real = engine.generate

    async def fail(*args):
        raise AppError("THEATER_FORMAT", "无效", 502)

    monkeypatch.setattr(engine, "generate", fail)
    await send(client, h, path, turn(b, text="失败"), 502)
    assert (await send(client, h, "open", {"mode": "free"}))["head"] == b["head"]
    bad = turn(b, text="取消")

    async def interrupted(*args):
        await send(client, h, b["id"] + "/cancel/" + bad["request_id"], {})
        return await real(*args)

    monkeypatch.setattr(engine, "generate", interrupted)
    await send(client, h, path, bad, 409)
    assert (await db_session.scalar(select(TheaterSession))).pending is None
    assert not (await db_session.scalar(select(WalletLedger).filter_by(ref_type="theater_turn")))
    monkeypatch.setattr(engine, "generate", real)
    nxt = await send(client, h, path, turn(b, text="再次提交"))
    assert nxt["nodes"][0]["parent"] == b["head"]
    assert len((await send(client, h, "open", {"mode": "free"}))["nodes"]) == 2


async def test_one_http_request_includes_director_and_memory(client, monkeypatch, db_session):
    """Inspect the outgoing HTTP payload, not only the requested model in the usage log."""
    import json

    import httpx

    from app.config import get_settings
    from app.modules.ai import providers
    from tests.test_theater_protocol import setup_round

    h, _ = await register_user(client)
    settings = get_settings()
    model = "gemini-4-hydrogen"
    monkeypatch.setattr(settings, "theater_runtime_model", model)
    monkeypatch.setattr(settings, "default_llm_base_url", "https://relay.invalid/v1")
    monkeypatch.setattr(settings, "default_llm_api_key", "local-test-only")
    requests = []
    from app.modules.theater.runtime import snapshot
    from tests.legacy_theater import continuity

    work, parent, reply = setup_round()
    wire = snapshot.compact(reply, work)
    wire["record"] = continuity.wire(continuity.initial(work, parent))

    def capture(request):
        requests.append((str(request.url), json.loads(request.content)))
        chunk = {
            "choices": [{"delta": {"content": json.dumps(wire)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 123, "completion_tokens": 321},
        }
        return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n")

    monkeypatch.setattr(
        providers,
        "_lite_client",
        lambda *_: httpx.AsyncClient(transport=httpx.MockTransport(capture)),
    )
    initial = await send(client, h, "open", {"mode": "free"})
    body = turn(initial, text="看看站台上有没有燕子")
    path = initial["id"] + "/turn"
    result = await send(client, h, path, body)
    assert await send(client, h, path, body) == result
    assert len(requests) == 1
    url, payload = requests[0]
    assert url == "https://relay.invalid/v1/chat/completions"
    assert payload["model"] == model
    assert "knowledge" not in str(payload["messages"])
    assert "summary" in json.loads(payload["messages"][1]["content"])["current"]["private"]
    assert "看看站台上有没有燕子" in payload["messages"][-1]["content"]
    saved = await db_session.get(TheaterTurn, UUID(result["head"]))
    assert saved.frame["private"] == reply["private"]
    assert saved.usage["model"] == model
    assert saved.usage["total_tokens"] == 444
    assert "private" not in result["nodes"][0]["frame"]


async def test_edit_replays_from_parent_without_overwriting(director, client, db_session, monkeypatch):
    h, _ = await register_user(client)
    root = await send(client, h, "open", {"mode": "free"})
    path = root["id"] + "/turn"
    await send(client, h, path, dict(turn(root, text="编辑"), redo_turn=root["head"]), 409)
    a = await send(client, h, path, turn(root, text="第一条路"))
    redo = dict(turn(a, text="走另一条路"), redo_turn=a["head"])
    with monkeypatch.context() as m:

        async def fail(*args):
            raise AppError("THEATER_FORMAT", "无效", 502)

        m.setattr(engine, "generate", fail)
        await send(client, h, path, redo, 502)
        assert (await send(client, h, "open", {"mode": "free"}))["head"] == a["head"]
    redo["request_id"] = str(uuid4())
    b = await send(client, h, path, redo)
    assert await send(client, h, path, redo) == b
    assert b["nodes"][0]["parent"] == root["head"]
    assert b["nodes"][0]["branch"] != a["nodes"][0]["branch"]
    assert len(director) == 2 and len(director[-1][1]) == 1
    save = await send(client, h, "open", {"mode": "free", "resume_id": root["id"]})
    assert "第一条路" not in str(save)
    restored = await send(client, h, root["id"] + "/restore", dict(cursor(b), target=a["head"]))
    assert "第一条路" in str(restored) and "走另一条路" not in str(restored)
    assert len(list(await db_session.scalars(select(WalletLedger).filter_by(ref_type="theater_turn")))) == 2
