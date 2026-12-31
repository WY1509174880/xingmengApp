"""The prompt copy only. Never rewrite the stored HTML used by ReplyFrame."""

import re
from types import SimpleNamespace as NS

from .lite import scan_copy

from app.modules.memory.parser import panels, plain, is_memory
from app.modules.memory.parser import parse_turn_output

_CODE = re.compile(r"<(script|style|think(?:ing)?)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_XML = re.compile(r"<([\w·‧-]{1,32})>\s*([^<>]{1,3000})</\1>")
_STAT = re.compile(r"^\s*\[([^\]\r\n]{1,16})\]\s*[:：]\s*([^\r\n]{1,120})$", re.M)


def parse_output(raw: str):
    result = parse_turn_output(raw)
    for match in _XML.finditer(_CODE.sub("", result.narrative_text)):
        tag, body = match.groups()
        fields = dict(_STAT.findall(body))
        if len(fields) < 2 or tag.lower() in {
            "p",
            "code",
            "pre",
            "div",
            "section",
            "span",
            "aside",
            "body",
            "html",
            "table",
            "summary",
            "note",
            "status",
        }:
            continue
        if {"好感", "服装", "生命值", "等级", "状态", "体力", "好感度", "心情", "HP", "MP"}.intersection(
            fields
        ):
            result.character_slots.setdefault(tag, {}).update(fields)
    return result


def copy_turn(t, raw):
    return NS(
        id=t.id,
        turn_index=t.turn_index,
        revision=t.revision,
        role=t.role,
        raw_content=raw,
        narrative_text=raw,
        inspector_json=t.inspector_json or {},
    )


_TITLE = re.compile(r"<summary\b[^>]*>(.*?)</summary\s*>", re.I | re.S)
_MARKED = re.compile(
    r"<(long_term_memory|short_term_memory|memory|长期记忆|短期记忆)>(.*?)</\1>", re.I | re.S
)
_MARKERS = re.compile(r"(LONG_TERM_MEMORY|SHORT_TERM_MEMORY|MEMORY)_START(.*?)\1_END\b", re.I | re.S)


def extract(text, latest, depth=0):
    if depth > 12:
        return text
    parts = []
    pos = 0
    for a, b, block in panels(text):
        parts.append(text[pos:a])
        pos = b
        start = block.index(">") + 1
        end = block.lower().rfind("</details")
        inner = extract(block[start:end], latest, depth + 1)
        panel = block[:start] + inner + block[end:]
        title = _TITLE.search(inner)
        if title and is_memory(panel):
            latest[plain(title[1])] = plain(inner[title.end() :])
        else:
            parts.append(panel)
    parts.append(text[pos:])

    def capture(m):
        latest[m[1].lower()] = plain(m[2])
        return ""

    return _MARKERS.sub(capture, _MARKED.sub(capture, "".join(parts)))


# Reserved markup of the opt-in rolling note. Never match ordinary ST panels.
_RECAP = re.compile(r"""<details\b[^<>]*?\sdata-xm-recap\s*=\s*["']1["'][^<>]*>\s*<summary\b[^<>]*>[^<]*</summary\s*>([^<]{1,2048})</details\s*>""", re.I)


# Only standalone display rows from the opted-in MOD are ephemeral. Protect
# examples and preformatted author markup, including incomplete fences.
_VIEW_LINE = re.compile(
    r"(?P<example>^[ \t]*(?P<fence>\x60{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*(?P=fence)[ \t]*\r?$|\Z)"
    r"|<(?P<tag>pre|code|textarea|template)\b[^>]*>.*?(?:</(?P=tag)\s*>|\Z))"
    r"|^[ \t]*【视角\|[^|【】\r\n]+\|[^|【】\r\n]+】[ \t]*(?:\r?\n|$)", re.M | re.S | re.I,
)


def _without_view_rows(text):
    # Even an opted-in MOD does not own the contents of an author's details.
    protected = iter(panels(text))
    panel = next(protected, None)

    def replace(match):
        nonlocal panel
        while panel and panel[1] <= match.start():
            panel = next(protected, None)
        if match["example"] or (panel and panel[0] <= match.start()):
            return match[0]
        return ""

    return _VIEW_LINE.sub(replace, text)


def project(turns, clean, keep, *, lite=False, recap=False, snapshots=None, transient_view=False):
    recent = set(t.id for t in [x for x in turns if x.role != "user"][-keep:]) if keep else set()
    latest = {}
    messages = []
    scan = []
    seen_recap = False
    # For this MOD only, scan newest first to retain one complete note.
    for i in (reversed(range(len(turns))) if recap else range(len(turns))):
        t = turns[i]
        user = t.role == "user"
        depth = len(turns) - i
        text = clean(t.raw_content or t.narrative_text or "", 1 if user else 2, depth)
        if not user:
            text = _CODE.sub("", text)
            if lite and transient_view and t.role == "assistant" and "【视角|" in text:
                text = _without_view_rows(text)
            if not lite:
                text = extract(text, latest)
        scan_text = scan_copy(text) if lite and not user else text
        if recap and not user and "data-xm-recap" in text.lower():
            # Only this explicit rolling-note contract means "replace". Keep
            # unrecognised panels, nested markup and incomplete notes verbatim.
            matches = [m for m in _RECAP.finditer(text) if m[1].strip()]
            if matches:
                scan_text = _RECAP.sub("", scan_text)
                chosen = None if seen_recap else matches[-1]
                for match in reversed(matches):
                    if match is not chosen:
                        text = text[:match.start()] + text[match.end():]
                if chosen is not None:
                    seen_recap = True
                    if snapshots is not None:
                        snapshots.append((t, plain(chosen[0])))
        scan.append(copy_turn(t, plain(scan_text)))
        if not user and t.id not in recent:
            text = plain(text)
        if text.strip():
            messages.append((t, dict(role="user" if user else "assistant", content=text.strip())))
    archive = "\n".join(f"{k}：{v}" for k, v in latest.items() if v)
    if recap:
        messages.reverse()
        scan.reverse()
    return messages, archive, scan
