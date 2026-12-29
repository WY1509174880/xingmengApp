"""Branch-local resources for ST cards. Never serve these paths as static uploads."""
import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from threading import Lock
from urllib.parse import unquote

from pydantic import BaseModel, Field

from app.modules.stories.st_vectors import vectors
from app.shared.errors import AppError

ROOT = Path(__file__).resolve().parents[3] / ".st-private" / "workspaces"
LOCK = Lock()
BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)", re.I)
LIMIT = 8 * 1024 * 1024


class Request(BaseModel):
    branch_id: uuid.UUID
    path: str = Field(pattern=r"^/api/(files|settings|quick-replies|vectors)/[a-z-]{1,32}$")
    body: dict = Field(default_factory=dict)


def workspace(user, session, branch):
    key = hashlib.sha256(f"{user}/{session}/{branch}".encode()).hexdigest()
    root = ROOT / key
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def sanitize(s):
    name = BAD.sub("", s).strip(". ")
    return "" if RESERVED.match(name) else name[:160].rstrip(". ")


def valid(name):
    if not isinstance(name, str) or not name or sanitize(name) != name:
        raise AppError("ST_FILE_NAME", "请使用有效文件名，不能包含路径")
    return name


def item(folder, name):
    path = folder / valid(name)
    if path.is_symlink() or path.resolve().parent != folder.resolve():
        raise AppError("ST_FILE_NAME", "不支持文件链接")
    return path


def from_url(folder, url):
    if not isinstance(url, str) or not url.lstrip("/").startswith("user/files/"):
        raise AppError("ST_FILE_PATH", "无效的附件路径")
    return item(folder, unquote(url.lstrip("/")[11:]))


def write(path, data):
    if len(data) > LIMIT:
        raise AppError("ST_FILE_SIZE", "单个文件不能超过 8 MiB", 413)
    files = [p for p in path.parent.iterdir() if p.is_file() and p != path]
    if len(files) >= 512 or sum(p.stat().st_size for p in files) + len(data) > 64 * 1024 * 1024:
        raise AppError("ST_FILE_QUOTA", "当前目录容量已满", 413)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def files(folder, op, body):
    if op == "sanitize-filename":
        return {"fileName": sanitize(str(body.get("fileName", "")))}
    if op == "list":
        return sorted(p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink()
                      and p.name.startswith(str(body.get("prefix", ""))))
    if op == "upload":
        path = item(folder, body.get("name"))
        try:
            data = base64.b64decode(body.get("data"), validate=True)
        except (binascii.Error, ValueError, TypeError) as exc:
            raise AppError("ST_FILE_DATA", "需要 Base64 文件内容") from exc
        write(path, data)
        return {"path": "user/files/" + path.name}
    if op == "verify":
        urls = body.get("urls")
        if not isinstance(urls, list) or len(urls) > 512:
            raise AppError("ST_FILE_URLS", "需要附件路径数组")
        verified = {}
        for url in urls:
            try:
                exists = from_url(folder, url).is_file()
            except AppError:
                continue
            verified[url] = exists
        return verified
    if op in ("read", "delete"):
        path = from_url(folder, body.get("path"))
        if not path.is_file():
            raise AppError("ST_FILE_MISSING", "附件不存在", 404)
        if op == "delete":
            path.unlink()
            return {"ok": True}
        if path.stat().st_size > LIMIT:
            raise AppError("ST_FILE_SIZE", "文件过大", 413)
        return {"data": base64.b64encode(path.read_bytes()).decode()}
    raise AppError("ST_OPERATION", "不支持该文件操作", 404)


def run(root, req):
    _, _, group, op = req.path.split("/")
    body = req.body
    if len(req.model_dump_json().encode()) > (12 if group == "files" else 2)*1024*1024:
        raise AppError("ST_SIZE", "插件数据超过上限", 413)
    if group == "vectors":
        return vectors(root, op, body)
    with LOCK:
        folder = root / ("files" if group == "files" else "QuickReplies")
        folder.mkdir(exist_ok=True)
        if group == "files":
            return files(folder, op, body)
        if group == "settings":
            path = root / "settings.json"
            if op == "get":
                return {"settings": path.read_text("utf8") if path.exists() else "{}",
                        "quickReplyPresets": [json.loads(p.read_text("utf8")) for p in sorted(folder.glob("*.json"))],
                        "enable_extensions": True}
            if op == "save":
                write(path, json.dumps(body).encode())
                return {"result": "ok"}
        if group == "quick-replies":
            path = item(folder, valid(body.get("name")) + ".json")
            if op == "save":
                write(path, json.dumps(body).encode())
                return {"ok": True}
            if op == "delete":
                path.unlink(missing_ok=True)
                return {"ok": True}
        raise AppError("ST_OPERATION", "未提供此操作", 404)
