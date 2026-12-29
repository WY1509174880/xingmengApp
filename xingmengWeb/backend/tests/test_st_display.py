"""Regression for ST opening/turn display rules. Storage must remain verbatim."""
import json

import httpx
import pytest

from tests.conftest import register_user


@pytest.mark.asyncio
async def test_st_display_order_and_raw_opening(client: httpx.AsyncClient) -> None:
    headers, _ = await register_user(client, "st_display_reader")
    first = "<create>"
    template = '<button onclick="triggerSlash(\'/send $1 | /trigger\')">$1</button>'
    rules = [
        dict(scriptName="开局", findRegex="/<create>/i", replaceString="<pick>向前</pick>", placement=[2]),
        dict(scriptName="选项", findRegex=r"/<pick>(.*?)<\/pick>/gs", replaceString=template,
             markdownOnly=True, promptOnly=True, placement=[1, 2]),
        dict(scriptName="仅提示词", findRegex="向前", replaceString="", promptOnly=True),
        dict(scriptName="玩家", findRegex="向前", replaceString="", placement=[1], disabled=True),
    ]
    payload = {"name": "旅行者", "first_mes": first, "extensions": {"regex_scripts": rules}}
    imported = await client.post("/api/v1/cards/import/st", headers=headers,
                                 files={"file": ("card.json", json.dumps(payload), "application/json")})
    assert imported.status_code == 201
    card = imported.json()
    assert card["visibility"] == "draft"
    details = (await client.get(f"/api/v1/cards/{card['id']}", headers=headers)).json()
    mods = sorted(details["mods"], key=lambda item: item["config_json"]["st_order"])
    assert [m["name"] for m in mods] == [r["scriptName"] for r in rules]
    configs = [m["config_json"] for m in mods]
    assert configs[1]["replace_string"] == template
    assert configs[1]["placement"] == [1, 2]
    assert [c["scope"] for c in configs] == ["display", "display", "prompt", "display"]
    assert mods[3]["is_default_enabled"] is False
    session = (await client.post("/api/v1/sessions", headers=headers,
                                 json={"card_id": card["id"], "title": "出发"})).json()
    turns = await client.get(f"/api/v1/sessions/{session['id']}/turns", headers=headers)
    assert turns.json()["items"][0]["raw_content"] == first
