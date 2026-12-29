import uuid

import pytest
from sqlalchemy import select

from app.db.models import StoryTurn, WalletLedger
from app.modules.ai.providers import LlmStreamEvent, provider_registry
from tests.conftest import register_user


async def session_for(client, name):
    headers, _ = await register_user(client, name)
    card = (await client.post("/api/v1/cards", headers=headers, json={
        "title":"落星港", "system_prompt":"你是港口城主，玩家是旅人。","first_message":"启航"})).json()
    session = (await client.post("/api/v1/sessions", headers=headers, json={"card_id":card["id"]})).json()
    return headers, "/api/v1/sessions/" + session["id"], session["active_branch_id"]


@pytest.mark.asyncio
async def test_quiet_billing_and_no_turn(client, db_session, monkeypatch):
    headers, url, branch = await session_for(client, "st_quiet_user")
    body = {"branch_id":branch,"messages":[{"role":"user","content":"星港天气"}],"request_id":str(uuid.uuid4())}
    async def run():
        return await client.post(url+"/st-quiet", headers=headers, json=body)
    before = await db_session.scalars(select(StoryTurn))
    count = len(before.all())
    r = await run()
    assert r.status_code == 200, r.text
    assert r.json()["text"] and r.json()["cost"] > 0
    assert (await run()).status_code == 409
    async def broken(*args, **kwargs):
        yield LlmStreamEvent(kind="error")
    monkeypatch.setattr(provider_registry.get("mock"), "stream_chat", broken)
    body["request_id"] = str(uuid.uuid4())
    assert (await run()).status_code == 502
    assert len((await db_session.scalars(select(StoryTurn))).all()) == count
    ledger = (await db_session.scalars(select(WalletLedger).where(WalletLedger.entry_type=="st_quiet"))).all()
    assert len(ledger)==1 and float(ledger[0].delta_stardust)==-r.json()["cost"]


@pytest.mark.asyncio
async def test_edit_is_atomic_and_branch_scoped(client):
    h, url, first = await session_for(client, "st_edit_user")
    async def turns(bid):
        return (await client.get(url+"/turns",params={"branch_id":bid},headers=h)).json()["items"]
    await client.post(url+"/chat/stream",headers=h,json={"content":"去码头"})
    old = await turns(first)
    assert len(old)==3
    created=await client.post(url+"/branches",headers=h,json={"fork_from_turn_id":old[-1]["id"],"name":"潮汐"})
    assert created.status_code==201, created.text
    branch=(await client.get(url, headers=h)).json()["active_branch_id"]
    async def edit(changes):
        return await client.post(url+"/st-messages",headers=h,json={"branch_id":branch,"changes":changes})
    edits=[dict(turn=old[0]["id"],revision=old[0]["revision"],message="已登船"),
           dict(turn=old[1]["id"],revision=old[1]["revision"],is_hidden=True),
           dict(turn=old[2]["id"],revision=old[2]["revision"],data={"stat_data":{"港口":2}},extra={"x":1})]
    assert (await edit([edits[0],dict(edits[2],revision=987)])).status_code == 409
    assert (await turns(branch))[0]["raw_content"]==old[0]["raw_content"]
    r=await edit(edits)
    assert r.status_code==200, r.text
    after=await turns(branch)
    assert after[0]["raw_content"]=="已登船" and after[1]["st"]["is_hidden"]
    assert after[2]["stat_data"]=={"港口":2} and after[2]["st"]["extra"]["x"]==1
    assert (await edit(edits)).status_code==409
    sibling=created.json().get("id",created.json().get("branch_id")) if branch==first else first
    assert sibling and (await turns(sibling))==old
    assert (await edit([dict(turn=after[-1]["id"],revision=after[-1]["revision"],
                             swipes=["旧","新"],swipe_id=1)])).status_code==200
    assert (await turns(branch))[-1]["raw_content"]=="新"
