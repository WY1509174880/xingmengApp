"""Explicit JSON routes for trusted, separately hosted ST server extensions."""
import json
import re
import uuid

import httpx
from pydantic import BaseModel, Field

from app.config import get_settings
from app.shared.errors import AppError
from app.shared.moderation import check_rate_limit


class PluginCall(BaseModel):
    branch_id: uuid.UUID
    method: str = Field(pattern="^(GET|POST)$")
    path: str = Field(max_length=240)
    query: list[tuple[str, str]] = Field(default_factory=list, max_length=64)
    payload: dict | list | None = None


async def call_plugin(user_id: uuid.UUID, req: PluginCall, workspace: str | None = None) -> dict:
    # An exact verb/path is bound by the operator to a dedicated local port.
    # No caller-controlled destination, ambient proxy, redirects, cookies or auth headers.
    key = f"{req.method} {req.path}"
    port = get_settings().st_plugin_routes.get(key)
    if not re.fullmatch(r"/api/plugins/[\w-]+(?:/[\w-]+)*/?", req.path, re.ASCII) or not port:
        raise AppError("ST_PLUGIN_UNAVAILABLE", "服务器未启用该酒馆插件接口", 404)
    if not 1024 <= port <= 65535:
        raise AppError("ST_PLUGIN_CONFIG", "酒馆插件端口配置无效", 503)
    if len(req.model_dump_json().encode()) > 256 * 1024:
        raise AppError("ST_PLUGIN_SIZE", "插件请求超过 256 KiB", 413)
    await check_rate_limit(f"st-plugin:{user_id}", max_hits=60, window_sec=60)
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
            async with client.stream(
                req.method, f"http://127.0.0.1:{port}{req.path}", params=req.query,
                json=req.payload if req.method == "POST" else None,
                headers={"Accept": "application/json", "Accept-Encoding": "identity",
                         **({"X-XM-Workspace": workspace} if workspace else {})},
            ) as response:
                if response.is_redirect or response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 1024 * 1024:
                        raise ValueError
                result = json.loads(data) if data else None
                json.dumps(result, allow_nan=False)
                return {"status": response.status_code, "body": result}
    except (httpx.HTTPError, ValueError, RecursionError) as exc:
        raise AppError("ST_PLUGIN_FAILED", "插件未响应或没有返回有效 JSON", 502) from exc
