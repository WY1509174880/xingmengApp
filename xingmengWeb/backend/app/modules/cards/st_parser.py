from __future__ import annotations

import base64
import contextlib
import json
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

from app.shared.errors import AppError

_INLINE_COT_RE = re.compile(
    r"(<think(?:ing)?>|</think(?:ing)?>|chain\s+of\s+thought|思维链|内心校验|pre-?writing\s+check)",
    re.IGNORECASE,
)
_HTML_OPENING_RE = re.compile(r"(<html|<style|<script|<form|<div\s+class=|<section)", re.IGNORECASE)


@dataclass
class ParsedWorldbookEntry:
    title: str
    keywords: list[str]
    content: str
    is_constant: bool = False
    priority: int = 100
    is_enabled: bool = True
    category: str = "lore"
    st_options: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedRegexMod:
    name: str
    find_regex: str
    replace_string: str
    scope: str = "display"
    also_prompt: bool = False
    disabled: bool = False
    placement: list[int] = field(default_factory=lambda: [2])
    min_depth: int | None = None
    max_depth: int | None = None


@dataclass
class ParsedStCard:
    title: str
    summary: str
    system_prompt: str
    first_message: str
    opening_html: str | None
    tags: list[str]
    has_inline_cot: bool
    worldbook_entries: list[ParsedWorldbookEntry] = field(default_factory=list)
    regex_mods: list[ParsedRegexMod] = field(default_factory=list)
    alternate_greetings: list[str] = field(default_factory=list)
    raw_spec: str = "chara_card_v2"
    helper_scripts: list[dict[str, Any]] = field(default_factory=list)
    st_prompt: dict[str, Any] = field(default_factory=dict)


def helper_scripts(data: dict[str, Any]) -> list[dict[str, Any]]:
    extensions = data.get("extensions")
    if not isinstance(extensions, dict):
        return []
    result = []
    seen = set()

    def collect(items, active=True):
        if not isinstance(items, list):
            return
        for item in items:
            # Some exports serialize a Map as pairs. Only scripts contain executable entries.
            if isinstance(item, list) and len(item) == 2 and item[0] == "scripts":
                collect(item[1], active)
                continue
            if not isinstance(item, dict):
                continue
            script = item.get("value", item)
            if not isinstance(script, dict):
                continue
            enabled = active and item.get("enabled", True) and script.get("enabled", True)
            collect(script.get("scripts", script.get("children")), enabled)
            code = script.get("content")
            if not isinstance(code, str) or not code.strip() or code in seen:
                continue
            seen.add(code)
            result.append({"name": str(script.get("name") or "卡内脚本")[:100],
                           "enabled": bool(enabled), "content": code})

    helper = extensions.get("tavern_helper")
    collect(helper.get("scripts") if isinstance(helper, dict) else helper)
    collect(extensions.get("TavernHelper_scripts"))
    return result


def detect_inline_cot(*texts: str | None) -> bool:
    return any(bool(t and _INLINE_COT_RE.search(t)) for t in texts)


def cover_only(raw: bytes) -> bytes:
    """Keep PNG pixels and animation. Never publish the embedded card as cover metadata."""
    out = bytearray(raw[:8])
    pos = 8
    while pos + 12 <= len(raw):
        size, kind = struct.unpack(">I4s", raw[pos:pos + 8])
        end = pos + 12 + size
        if end > len(raw):
            break
        if kind not in {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}:
            out.extend(raw[pos:end])
        if kind == b"IEND":
            return bytes(out)
        pos = end
    raise ValueError("Incomplete PNG")


def _extract_png_json(raw_bytes: bytes) -> dict[str, Any]:
    """Extract SillyTavern ccv3/chara JSON from any PNG tEXt/iTXt/zTXt chunk (including post-IDAT chunks)."""
    if len(raw_bytes) < 8 or raw_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise AppError("INVALID_ST_PNG", "无效的 PNG 文件头", 400)

    found: dict[str, str] = {}
    pos = 8
    total = len(raw_bytes)
    while pos + 8 <= total:
        length, ctype = struct.unpack(">I4s", raw_bytes[pos : pos + 8])
        data_start = pos + 8
        data_end = data_start + length
        if data_end > total:
            break
        chunk = raw_bytes[data_start:data_end]
        pos = data_end + 4  # skip 4-byte CRC

        if ctype == b"tEXt" and b"\x00" in chunk:
            k_bytes, v_bytes = chunk.split(b"\x00", 1)
            key = k_bytes.decode("latin1", errors="ignore").strip().lower()
            if key in {"ccv3", "chara"}:
                found[key] = v_bytes.decode("latin1", errors="ignore").strip()
        elif ctype == b"zTXt" and b"\x00" in chunk:
            k_bytes, rest = chunk.split(b"\x00", 1)
            key = k_bytes.decode("latin1", errors="ignore").strip().lower()
            if key in {"ccv3", "chara"} and len(rest) >= 1:
                with contextlib.suppress(Exception):
                    found[key] = zlib.decompress(rest[1:]).decode("utf-8", errors="ignore").strip()
        elif ctype == b"iTXt":
            keyword, _, rest = chunk.partition(b"\x00")
            key = keyword.decode("latin1").strip().lower()
            if key in {"ccv3", "chara"} and len(rest) >= 4:
                with contextlib.suppress(ValueError, UnicodeError, zlib.error):
                    _, _, value = rest[2:].split(b"\x00", 2)
                    if rest[0] == 1:
                        value = zlib.decompress(value)
                    found[key] = value.decode("utf-8").strip()
        elif ctype == b"IEND":
            break

    encoded = found.get("ccv3") or found.get("chara")
    if not encoded:
        raise AppError("INVALID_ST_PNG", "PNG 中未找到 SillyTavern chara / ccv3 元数据块", 400)

    try:
        # Handle both standard base64 (with/without padding) and rare raw JSON
        if encoded.lstrip().startswith("{"):
            decoded = encoded
        else:
            pad = (-len(encoded)) % 4
            decoded = base64.b64decode(encoded + ("=" * pad)).decode("utf-8")
        data = json.loads(decoded)
    except Exception as exc:
        raise AppError("INVALID_ST_PNG", f"角色卡元数据解码失败: {exc}", 400) from exc

    if not isinstance(data, dict):
        raise AppError("INVALID_ST_PNG", "角色卡 JSON 顶层必须是对象", 400)
    return data


def parse_st_card_payload(payload: dict[str, Any]) -> ParsedStCard:
    """Parse SillyTavern V1/V2/V3 JSON without sanitizing creator HTML/JS."""
    spec = str(payload.get("spec") or "chara_card_v2")
    raw_data = payload.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else payload

    name = str(data.get("name") or payload.get("name") or "未命名角色卡").strip()[:120]
    description = str(data.get("description") or "")
    personality = str(data.get("personality") or "")
    scenario = str(data.get("scenario") or "")
    sys_prompt = str(data.get("system_prompt") or "")
    mes_example = str(data.get("mes_example") or "")
    first_mes = str(data.get("first_mes") or "")
    creator_notes = str(data.get("creator_notes") or "")

    prompt_parts: list[str] = []
    if sys_prompt.strip():
        prompt_parts.append(sys_prompt.strip())
    if description.strip():
        prompt_parts.append(f"【角色设定】\n{description.strip()}")
    if personality.strip():
        prompt_parts.append(f"【性格】\n{personality.strip()}")
    if scenario.strip():
        prompt_parts.append(f"【背景场景】\n{scenario.strip()}")
    if mes_example.strip():
        prompt_parts.append(f"【对话示例】\n{mes_example.strip()}")
    combined_prompt = "\n\n".join(prompt_parts)

    # Zero-Sanitize preservation: if first_mes or extensions carries rich HTML opening, keep verbatim
    opening_html: str | None = None
    ext_raw = data.get("extensions")
    ext: dict[str, Any] = ext_raw if isinstance(ext_raw, dict) else {}
    if isinstance(ext.get("xingmeng_opening_html"), str) and ext["xingmeng_opening_html"].strip():
        opening_html = ext["xingmeng_opening_html"]
    elif first_mes and _HTML_OPENING_RE.search(first_mes):
        opening_html = first_mes

    # Worldbook (character_book.entries can be list or dict)
    wb_entries: list[ParsedWorldbookEntry] = []
    char_book = data.get("character_book")
    if isinstance(char_book, dict):
        raw_entries = char_book.get("entries")
        iter_entries: list[Any] = []
        if isinstance(raw_entries, list):
            iter_entries = raw_entries
        elif isinstance(raw_entries, dict):
            iter_entries = list(raw_entries.values())

        for idx, item in enumerate(iter_entries):
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            keys_raw = item.get("keys") or item.get("key") or []
            if isinstance(keys_raw, str):
                keys = [k.strip() for k in keys_raw.split(",") if k.strip()]
            elif isinstance(keys_raw, list):
                keys = [str(k).strip() for k in keys_raw if str(k).strip()]
            else:
                keys = []
            title = str(item.get("comment") or item.get("name") or f"世界书条目 #{idx + 1}").strip()[:160]
            wb_entries.append(
                ParsedWorldbookEntry(
                    title=title,
                    keywords=keys,
                    content=content,
                    is_constant=bool(item.get("constant", False)),
                    priority=int(item.get("insertion_order", item.get("priority", 100)) or 0),
                    st_options={"index": idx, "recursive": char_book.get("recursive_scanning"),
                                "scan_depth": char_book.get("scan_depth"), "token_budget": char_book.get("token_budget"),
                                "fields": {k: v for k, v in item.items() if k != "content"}},
                    is_enabled=bool(item.get("enabled", not item.get("disable", False))),
                )
            )

    # Regex scripts in extensions (e.g., SillyTavern regex_scripts)
    regex_mods: list[ParsedRegexMod] = []
    raw_regex = ext.get("regex_scripts")
    if isinstance(raw_regex, list):
        for r_item in raw_regex:
            if not isinstance(r_item, dict):
                continue
            find_re = str(r_item.get("findRegex") or "").strip()
            if not find_re:
                continue
            def depth(value):
                if isinstance(value, (str, int)) and str(value).isascii() and str(value).isdigit() and len(str(value)) <= 9:
                    return int(value)
                return None

            regex_mods.append(
                ParsedRegexMod(
                    name=str(r_item.get("scriptName") or "卡内置正则")[:120],
                    find_regex=find_re,
                    min_depth=depth(r_item.get("minDepth")),
                    max_depth=depth(r_item.get("maxDepth")),
                    replace_string=str(r_item.get("replaceString") or ""),
                    scope="prompt" if r_item.get("promptOnly") and not r_item.get("markdownOnly") else "display",
                    also_prompt=bool(r_item.get("promptOnly") and r_item.get("markdownOnly")),
                    placement=([int(v) for v in r_item["placement"] if str(v) in ("1","2","3","5","6")]
                               if isinstance(r_item.get("placement"), list) else [2]),
                    disabled=bool(r_item.get("disabled", False)),
                )
            )

    tags_raw = data.get("tags") or []
    tags = [str(t).strip()[:40] for t in tags_raw if str(t).strip()] if isinstance(tags_raw, list) else []

    regex_blob = "\n".join(f"{m.name} {m.find_regex}" for m in regex_mods)
    has_cot = detect_inline_cot(combined_prompt, first_mes, regex_blob)

    summary = (creator_notes or description or first_mes)[:240].strip()
    return ParsedStCard(
        title=name,
        summary=summary,
        system_prompt=combined_prompt,
        first_message=first_mes,
        opening_html=opening_html,
        tags=tags,
        has_inline_cot=has_cot,
        worldbook_entries=wb_entries,
        regex_mods=regex_mods,
        alternate_greetings=[g for g in data["alternate_greetings"] if isinstance(g, str)]
        if isinstance(data.get("alternate_greetings"), list) else [],
        raw_spec=spec,
        helper_scripts=helper_scripts(data),
        st_prompt={
            "post": str(data.get("post_history_instructions") or "").strip(),
            "depth": ext.get("depth_prompt") if isinstance(ext.get("depth_prompt"), dict) else {},
        },
    )


def parse_st_card_bytes(raw_bytes: bytes, filename: str = "") -> ParsedStCard:
    lower = filename.lower()
    if lower.endswith(".json") or raw_bytes.lstrip().startswith(b"{"):
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise AppError("INVALID_ST_JSON", f"JSON 角色卡解析失败: {exc}", 400) from exc
        if not isinstance(payload, dict):
            raise AppError("INVALID_ST_JSON", "JSON 角色卡顶层必须是对象", 400)
        return parse_st_card_payload(payload)
    return parse_st_card_payload(_extract_png_json(raw_bytes))
