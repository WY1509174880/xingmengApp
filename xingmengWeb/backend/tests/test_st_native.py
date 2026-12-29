import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import get_settings
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_plugin_session_and_forwarding(client, monkeypatch):
    headers, _ = await register_user(client, "plugin_owner")
    other, _ = await register_user(client, "plugin_guest")
    card = await client.post("/api/v1/cards", headers=headers, json={
        "title": "星空剧院", "system_prompt": "星空剧院游戏主持人", "first_message": "开幕了。"})
    session = (await client.post("/api/v1/sessions", headers=headers, json={"card_id": card.json()["id"]})).json()
    url = f"/api/v1/sessions/{session['id']}/st-plugin"
    route = "/api/plugins/example/roll"
    body = dict(method="POST", branch_id=session["active_branch_id"], path=route, payload={"dice": 2})
    assert (await client.post(url, headers=other, json=body)).status_code == 403
    assert (await client.post(url, headers=headers, json=body)).status_code == 404
    calls = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append((self.path, self.headers.get("Authorization"), self.headers.get("Cookie"),
                          json.loads(self.rfile.read(int(self.headers["content-length"])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"roll":[3,4]}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        monkeypatch.setattr(get_settings(), "st_plugin_routes", {"POST " + route: server.server_port})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = await client.post(url, headers=headers, json=body)
            assert result.json() == {"status": 200, "body": {"roll": [3, 4]}}
            assert calls == [(route, None, None, {"dice": 2})]
            assert (await client.post(url, headers=headers, json=dict(body, method="GET"))).status_code == 404
        finally:
            server.shutdown()
            thread.join()
