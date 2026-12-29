"""Unified media upload & persistence layer (Aliyun OSS + Local /uploads fallback)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
import uuid
from email.utils import formatdate
from pathlib import Path

import httpx
from fastapi import UploadFile

from app.config import get_settings
from app.shared.errors import AppError

logger = logging.getLogger("xingmeng.storage")

UPLOAD_ROOT = Path(__file__).resolve().parents[2] / "uploads"
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB


async def read_upload_bounded(upload: UploadFile, max_bytes: int = MAX_IMAGE_BYTES) -> bytes:
    """Stream-read an UploadFile in 64KB chunks and abort immediately if over max_bytes (anti-OOM)."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AppError("VALIDATION_ERROR", f"上传文件超过 {max_bytes // (1024 * 1024)}MB 限制", 400)
        chunks.append(chunk)
    return b"".join(chunks)


_MAGIC_MAP: list[tuple[bytes, str, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"GIF87a", "image/gif", ".gif"),
    (b"GIF89a", "image/gif", ".gif"),
]


def detect_image_type(data: bytes) -> tuple[str, str]:
    """Validate image magic bytes and return (mime_type, extension)."""
    if not data:
        raise AppError("VALIDATION_ERROR", "上传图片不能为空", 400)
    if len(data) > MAX_IMAGE_BYTES:
        raise AppError("VALIDATION_ERROR", "图片大小不能超过 10MB", 400)
    for magic, mime, ext in _MAGIC_MAP:
        if data.startswith(magic):
            return mime, ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    raise AppError("VALIDATION_ERROR", "仅支持 PNG / JPEG / WEBP / GIF 格式图片", 400)


def sign_oss_get_url(object_key: str, *, expires_sec: int = 3600) -> str:
    """Generate a time-limited Aliyun OSS V1 presigned HTTPS GET URL for private buckets."""
    s = get_settings()
    bucket = s.oss_bucket.strip()
    endpoint_host = s.oss_endpoint.strip().replace("https://", "").replace("http://", "").rstrip("/")
    clean_key = object_key.lstrip("/")
    exp = str(int(time.time()) + expires_sec)
    sts = f"GET\n\n\n{exp}\n/{bucket}/{clean_key}"
    sig = base64.b64encode(
        hmac.new(
            s.oss_access_key_secret.encode("utf-8"),
            sts.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("ascii")
    qs = urllib.parse.urlencode(
        {"OSSAccessKeyId": s.oss_access_key_id, "Expires": exp, "Signature": sig}
    )
    return f"https://{bucket}.{endpoint_host}/{clean_key}?{qs}"


def _upload_to_aliyun_oss(data: bytes, object_key: str, content_type: str) -> str | None:
    """Upload object bytes to Aliyun OSS via standard V1 HMAC-SHA1 REST PUT; return public or proxy-signed URL."""
    s = get_settings()
    if s.storage_backend.lower() != "oss" or not s.oss_access_key_id or not s.oss_access_key_secret:
        return None

    bucket = s.oss_bucket.strip()
    endpoint_host = s.oss_endpoint.strip().replace("https://", "").replace("http://", "").rstrip("/")
    clean_key = object_key.lstrip("/")
    date_hdr = formatdate(usegmt=True)
    content_md5 = base64.b64encode(hashlib.md5(data).digest()).decode("ascii")  # noqa: S324
    canonical_resource = f"/{bucket}/{clean_key}"
    string_to_sign = f"PUT\n{content_md5}\n{content_type}\n{date_hdr}\n{canonical_resource}"
    sig = base64.b64encode(
        hmac.new(
            s.oss_access_key_secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("ascii")

    put_url = f"https://{bucket}.{endpoint_host}/{clean_key}"
    headers = {
        "Date": date_hdr,
        "Content-Type": content_type,
        "Content-MD5": content_md5,
        "Authorization": f"OSS {s.oss_access_key_id}:{sig}",
    }
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.put(put_url, content=data, headers=headers)
        if resp.status_code < 300:
            if s.oss_public_read:
                public_base = (s.oss_public_base_url or f"https://{bucket}.{endpoint_host}").rstrip("/")
                return f"{public_base}/{clean_key}"
            return f"/api/v1/media/oss/{clean_key}"
        logger.warning("Aliyun OSS PUT failed (%s): %s", resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("Aliyun OSS PUT error, falling back to local /uploads: %s", exc)
    return None


def save_image_bytes(data: bytes, *, category: str = "misc") -> dict[str, str | int]:
    """Validate and persist image bytes into Aliyun OSS (if enabled) or backend/uploads/<category>/<uuid>.<ext>."""
    mime, ext = detect_image_type(data)
    safe_cat = "".join(c for c in category if c.isalnum() or c in {"_", "-"}) or "misc"
    filename = f"{uuid.uuid4().hex}{ext}"

    s = get_settings()
    prefix = s.oss_prefix.strip("/")
    obj_key = f"{prefix}/{safe_cat}/{filename}" if prefix else f"{safe_cat}/{filename}"
    oss_url = _upload_to_aliyun_oss(data, obj_key, mime)
    if oss_url:
        thumb = (
            f"{oss_url}?x-oss-process=image/resize,w_480/quality,q_85"
            if oss_url.startswith("http")
            else oss_url
        )
        return {
            "url": oss_url,
            "thumb_url": thumb,
            "mime_type": mime,
            "size_bytes": len(data),
            "filename": filename,
            "storage": "aliyun_oss",
        }

    target_dir = UPLOAD_ROOT / safe_cat
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    target_path.write_bytes(data)
    rel_url = f"/uploads/{safe_cat}/{filename}"
    return {
        "url": rel_url,
        "thumb_url": rel_url,
        "mime_type": mime,
        "size_bytes": len(data),
        "filename": filename,
        "storage": "local",
    }
