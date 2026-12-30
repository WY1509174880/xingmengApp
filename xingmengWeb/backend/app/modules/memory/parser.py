from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_DETAILS_RE = re.compile(r"</?details\b[^>]*>", re.I)
_MEMORY = re.compile(r"记忆|記憶|回忆录|memory|memories", re.I)
_SUMMARY = re.compile(r"<summary\b[^>]*>(.*?)</summary\s*>",re.I|re.S)


def panels(text):
    """Balanced top-level slices. Never rewrite the display copy."""
    depth = 0
    for tag in _DETAILS_RE.finditer(text):
        if tag[0][1] != "/":
            if not depth:
                start = tag.start()
            depth += 1
        elif depth:
            depth -= 1
            if not depth:
                yield start, tag.end(), text[start:tag.end()]


def plain(text):
    text = re.sub(r"<(script|style|think(?:ing)?)\b[^>]*>.*?</\1\s*>", "", text, flags=re.S | re.I)
    return " ".join(re.sub(r"<[^>]*>", " ", text).split())


def is_memory(panel):
    title = _SUMMARY.search(panel)
    return bool(title and _MEMORY.search(plain(title[1])))


def clip(text, size):
    if len(text) <= size:
        return text
    if size <= 3:
        return text[:max(0,size)]
    return text[:size//2] + "…" + text[-(size-size//2-1):]


def _slots(panel):
    slots = {}
    data = plain(panel)
    match = _SNAPSHOT_LINE_RE.search(data)
    if match:
        slots["clothing"] = {"outfit": match[1]}
        slots["body"] = {"posture": match[2], "location": match[3]}
    emo = _EMOTION_RE.search(panel)
    if emo:
        slots["emotion"] = emo[1].strip()
    fields = "好感度|好感|金钱|金币|余额|体力|生命值|时间|地点|服装|门派|境界|身份|等级|HP|MP"
    for key, value in re.findall(r'(?:^|[\s|,，;；{])["\[]?('+fields+r')["\]]?\s*[:：|]\s*"?([^"\s|,，;；}]{1,48})',data):
        slots[key] = value
    for table in re.findall(r"<table\b[^>]*>(.*?)</table\s*>",panel,re.I|re.S):
        rows=[re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]\s*>",row,re.I|re.S)
              for row in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>",table,re.I|re.S)]
        if len(rows)==2 and len(rows[0])==len(rows[1]):
            for key,val in zip(*rows):
                if plain(key) in fields.split("|") and 0<len(plain(val))<=48:
                    slots[plain(key)]=plain(val)
    return slots
_THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.IGNORECASE | re.DOTALL)
_SNAPSHOT_LINE_RE = re.compile(r"([^\s_<>]{2,12})_([^\s_<>]{1,10})_([^\s_<>]{1,20})")
_EMOTION_RE = re.compile(r"(?:情绪|心情|态度)\s*[:：]\s*([^\n<]{1,60})")


@dataclass
class ParsedTurnOutput:
    raw_content: str
    narrative_text: str
    state_block_raw: str | None
    parsed_slots: dict[str, Any] = field(default_factory=dict)
    character_name: str | None = None
    character_slots: dict = field(default_factory=dict)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    # Conservative CJK + Latin token heuristic
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.15 + other / 3.5))


def parse_turn_output(raw_content: str) -> ParsedTurnOutput:
    """Split display raw_content into prompt-safe narrative_text + extracted state_block_raw.

    CRITICAL: Never mutates raw_content. Display track always uses raw_content verbatim.
    """
    blocks, parts, named, other = [], [], {}, {}
    index = 0
    for start, end, block in panels(raw_content):
        parts.append(raw_content[index:start])
        index = end
        blocks.append(block)
        if is_memory(block):
            continue
        title = _SUMMARY.search(block)
        owner = re.fullmatch(r"(?:[^\w<>]{0,4})?([\w·]{1,24}?)\s*[·•|｜—-]\s*(?:状态栏?|人物状态)",
                             plain(title[1]) if title else "")
        if owner:
            named.setdefault(owner[1], {}).update(_slots(block))
        elif len(_SUMMARY.findall(block)) <= 1:
            other.update(_slots(block))
    parts.append(raw_content[index:])
    narrative = re.sub(r"\n{3,}", "\n\n", _THINK_RE.sub("", "".join(parts))).strip()
    # XML panels remain intact on the narrative and display tracks.
    scan = re.sub(r"<(script|style|pre|code|textarea)\b[^>]*>.*?</\1\s*>|\x60{3}.*?\x60{3}|<!--.*?-->", "", narrative, flags=re.I | re.S)
    for m in re.finditer(r"<([\w·]{1,24})>([^<>]{1,8192})</\1>", scan):
        if m[1].lower() in {"div","aside","section","p","summary","span","body","html"}:
            continue
        pairs = dict(re.findall(r"(?m)^[ \t]*\[([^\]\n<>]{1,40})\][ \t]*[:：][ \t]*([^\n<>]+)", m[2]))
        if len(pairs) >= 2:
            named.setdefault(m[1], {}).update({k.strip(): v.strip() for k, v in pairs.items()})
    single = next(iter(named)) if len(named) == 1 else None
    return ParsedTurnOutput(raw_content, narrative, "\n\n".join(blocks) or None,
                            named[single] if single else ({} if named else other), single, named)


def merge_state_slots(
    prev_slots: dict[str, Any] | None,
    curr_parsed_slots: dict[str, Any] | None,
    *,
    turn_index: int = 1,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tri-state L1 slot merger: distinguishes unchanged / changed / unknown.

    Crucial rule: if a slot (e.g., earrings, outfit) is NOT mentioned in the current turn,
    it is carried forward as 'unchanged' instead of being silently dropped.
    Returns (merged_slots, diffs_for_inspector).
    """
    prev = dict(prev_slots or {})
    curr = dict(curr_parsed_slots or {})
    merged: dict[str, Any] = {}
    diffs: list[dict[str, Any]] = []

    all_groups = set(prev.keys()) | set(curr.keys())
    for group in sorted(all_groups):
        if group == "_meta":
            continue
        p_val = prev.get(group)
        c_val = curr.get(group)

        if isinstance(p_val, dict) or isinstance(c_val, dict):
            p_dict = p_val if isinstance(p_val, dict) else {}
            c_dict = c_val if isinstance(c_val, dict) else {}
            sub: dict[str, Any] = {}
            for k in sorted(set(p_dict.keys()) | set(c_dict.keys())):
                if k not in c_dict or c_dict[k] in (None, ""):
                    # Unmentioned in this turn -> carry forward unchanged!
                    sub[k] = p_dict[k]
                elif k not in p_dict or p_dict[k] != c_dict[k]:
                    sub[k] = c_dict[k]
                    diffs.append(
                        {
                            "slot": f"{group}.{k}",
                            "state_flag": "changed",
                            "before": p_dict.get(k),
                            "after": c_dict[k],
                            "turn_index": turn_index,
                        }
                    )
                else:
                    sub[k] = c_dict[k]
            merged[group] = sub
        else:
            if c_val in (None, ""):
                merged[group] = p_val
            elif p_val != c_val:
                merged[group] = c_val
                diffs.append(
                    {
                        "slot": group,
                        "state_flag": "changed",
                        "before": p_val,
                        "after": c_val,
                        "turn_index": turn_index,
                    }
                )
            else:
                merged[group] = c_val

    slot_flags: dict[str, str] = {}
    changed_keys = {d["slot"] for d in diffs}
    for group, val in merged.items():
        if isinstance(val, dict):
            for k, v in val.items():
                sk = f"{group}.{k}"
                slot_flags[sk] = "changed" if sk in changed_keys else ("unknown" if v in (None, "") else "unchanged")
        else:
            slot_flags[group] = "changed" if group in changed_keys else ("unknown" if val in (None, "") else "unchanged")
    merged["_meta"] = {"slot_flags": slot_flags, "turn_index": turn_index}
    return merged, diffs


def check_consistency(
    *,
    prev_slots: dict[str, Any] | None,
    curr_slots: dict[str, Any] | None,
    narrative_text: str,
    secret_facts_not_known_by_char: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Synchronous lightweight rule-based consistency checker (L1 continuity + L2 knowers boundary)."""
    warnings: list[dict[str, Any]] = []

    if prev_slots and curr_slots:
        prev_outfit = (prev_slots.get("clothing") or {}).get("outfit")
        curr_outfit = (curr_slots.get("clothing") or {}).get("outfit")
        if (
            prev_outfit
            and curr_outfit
            and prev_outfit != curr_outfit
            and not any(k in narrative_text for k in ("换", "脱", "穿", "衣", "裙", "套"))
        ):
            warnings.append(
                {
                    "code": "CLOTHING_JUMP",
                    "severity": "soft",
                    "message": f"着装从「{prev_outfit}」变为「{curr_outfit}」但正文未交代换装过程",
                }
            )

        prev_loc = (prev_slots.get("body") or {}).get("location")
        curr_loc = (curr_slots.get("body") or {}).get("location")
        if (
            prev_loc
            and curr_loc
            and prev_loc != curr_loc
            and not any(k in narrative_text for k in ("走", "来到", "离开", "推门", "进入", "转场", "回到"))
        ):
            warnings.append(
                {
                    "code": "LOCATION_JUMP",
                    "severity": "soft",
                    "message": f"地点从「{prev_loc}」跳变为「{curr_loc}」且缺少移动描写",
                }
            )

    if secret_facts_not_known_by_char:
        for secret in secret_facts_not_known_by_char:
            token = secret.strip()
            if len(token) >= 4 and token in narrative_text:
                warnings.append(
                    {
                        "code": "KNOWERS_LEAK",
                        "severity": "hard",
                        "message": f"疑似知情越界：正文提及了未向当前角色公开的私密信息「{token[:20]}」",
                    }
                )

    return warnings
