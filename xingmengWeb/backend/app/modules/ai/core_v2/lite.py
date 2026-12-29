"""One main completion. Author markup and variables stay on the ST path."""
import re

from app.modules.memory.parser import ParsedTurnOutput, panels
from app.modules.preflight.engine import PreflightResult


def parse_lite(raw):
    # Do not interpret arbitrary author labels as platform state or character names.
    return ParsedTurnOutput(raw_content=raw, narrative_text=raw, state_block_raw=None)


def instructions(level, checks):
    if level == "off":
        return PreflightResult(phase="off", mode="off", memo=None)
    rules = [
        "按作者的文风与输出格式续写，不替玩家做决定。根据原文判断在场、私聊和各人实际所知，"
        "推测不当成事实，分别获知不等于互相知情，公开结果不等于公开来源。"
        "本轮动作次数是增量，累计从上轮接着算。先核对整笔余额，假设与取消不扣费。正文和作者各栏保持一致。"
    ]
    ids = ["lite_basic"]
    if level == "strict":
        rules.append("写完前再核对一次角色出入场、发言依据与数值，按作者要求补齐标签，不输出检查过程。")
        ids.append("lite_review")
    conditions = {
        "multi_character": "多人场景", "has_private_secrets": "涉及私密信息",
        "has_l1": "已有状态", "has_due_threads": "有到期伏笔", "intimate_or_push": "亲密或推进情节",
    }
    for i, check in enumerate(checks or []):
        rule = str(check.get("rule") or "").strip()
        if not rule:
            continue
        trigger = check.get("trigger") or "always"
        # Let the main model evaluate conditions, without a second inference.
        if trigger != "always":
            rule = f"仅当满足条件「{conditions.get(trigger, trigger)}」时：{rule}"
        ids.append(str(check.get("id") or f"custom_{i}"))
        rules.append(rule)
    return PreflightResult(phase="rule_only", mode="lite_" + level, memo=None,
                           rules=list(dict.fromkeys(rules)), triggered_check_ids=ids)

# Only inspect the prompt copy. A scoreboard can name the entire cast every
# turn. Its rows are data, not mentions in the current scene.
_SCORE = re.compile(r"^[ \t]*[^<>\n:：]{1,88}[:：][ \t]*[+-]?\d+(?:\.\d+)?%?[ \t\r]*$", re.M)
_WRAP = re.compile(r"<([A-Za-z_\u4e00-\u9fff][\w.-]{0,38}(?: +\w{1,24})?)>")
_END = re.compile(r"末尾|底部|结尾|每次回复|每轮输出|at the (?:very )?end", re.I)
_MARKER = re.compile(r"【([\w·-]{1,20})((?:\|[^|\n【】]{1,40}){1,6})】")


def scan_copy(text):
    """Retain the narrative, not dense numeric rosters in folded panels."""
    pieces, offset = [], 0
    for a, b, block in panels(text):
        if len(_SCORE.findall(block)) >= 6:
            pieces.extend([text[offset:a], _SCORE.sub("", block)])
            offset = b
    return "".join([*pieces, text[offset:]]) if offset else text


def format_hint(sources, post):
    """Reference the author's own delimiters without generating or fixing output."""
    tags = []
    for block in sources:
        if not _END.search(block[:480]):
            continue
        for tag in _WRAP.findall(block[:680]):
            if tag.lower() in {"html", "script", "style", "div", "section", "span", "details", "summary", "p", "body"}:
                continue
            if f"</{tag}>" in block:
                tags.append(f"<{tag}>")
                break
    parts = []
    shapes = {}
    for name, fields in _MARKER.findall(post):
        shapes.setdefault(name, set()).add(fields.count("|"))
    if shapes:
        groups = {}
        for name, sizes in shapes.items():
            if len(sizes) == 1:
                groups.setdefault(next(iter(sizes)), []).append(name)
        counts = "，".join("、".join(names) + f" 各用 {size} 根 |" for size, names in groups.items())
        if counts and len(counts) <= 280:
            parts.append("只按原条件触发。保留标签名和字段顺序，逐条数半角竖线，冒号或箭头不能替代竖线。"
                         + counts + "。不同频道也遵守同一模板。")
    if tags:
        parts.append("按原卡条件、顺序和完整模板核对结尾标签（不计入正文字数）：" + " ".join(list(dict.fromkeys(tags))[:5]))
    return "\n".join(parts)
