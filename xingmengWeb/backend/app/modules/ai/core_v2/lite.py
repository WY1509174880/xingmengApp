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
        "按作者的文风与输出格式续写，不替玩家做决定。按事件先后区分亲历、私信、转述和推测，"
        "入场前的事、旁白、世界书与玩家面板不等于角色已知。分别获知不等于互相知情，公开结果不等于公开来源。"
        "未知者的视角与手记只写本人见闻，否定句也不复述秘密原文。缺少记录不能断言从未发生。若有状态，从上次有效值按实际发生的次数更新，先核对整笔条件，假设与取消不计。正文与各栏一致。"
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
        if rule not in rules:
            ids.append(str(check.get("id") or f"custom_{i}"))
            rules.append(rule)
    return PreflightResult(phase="rule_only", mode="lite_" + level, memo=None,
                           rules=list(dict.fromkeys(rules)), triggered_check_ids=ids)

# Only inspect the prompt copy. A scoreboard can name the entire cast every
# turn. Its rows are data, not mentions in the current scene.
_SCORE = re.compile(r"^[ \t]*[^<>\n:：]{1,88}[:：][ \t]*[+-]?\d+(?:\.\d+)?%?[ \t\r]*$", re.M)
_WRAP = re.compile(r"<(/?)([A-Za-z_\u4e00-\u9fff][\w.-]{0,38}(?: {1,6}\w{1,24})?)>")
_SKIP = re.compile(r"<(script|style|think(?:ing)?|reasoning|analysis|g-cot)\b[^>]*>.*?(?:</\1\s*>|\Z)", re.S | re.I)
_HTML_TAGS = frozenset("""
    html head body title main div section span article aside header footer nav
    p b i a u em strong small pre code details summary table tr th td thead
    tbody tfoot colgroup caption ul ol li dl dt dd label button form select
    option textarea canvas svg video audio picture blockquote h1 h2 h3 h4 h5 h6
    script style template think thinking reasoning analysis g-cot
""".split())
_FIELD = re.compile(r"^[ \t]*\[([^\]\r\n|]{1,16})\][ \t]*[:：]", re.M)
_ROW = re.compile(r"^\s*\[([^\[\]\r\n]{1,320})\]\s*$", re.M)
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


def _declares_view(text):
    return {f.count("|") for name, f in _MARKER.findall(str(text or "")) if name == "视角"} == {2}


def view_panel_enabled(mods):
    """The transient POV preset declares the same two-field shape on both sides."""
    for mod in mods:
        cfg = getattr(mod, "config_json", None)
        if getattr(mod, "mod_type", None) != "preset" or not isinstance(cfg, dict):
            continue
        if _declares_view(cfg.get("pre") or cfg.get("prompt")) and _declares_view(cfg.get("post")):
            return True
    return False


def _template_shapes(block):
    """Pair literal author tags in one pass. Never execute card regexes or copy example values."""
    block = _SKIP.sub("", block)
    cue = _END.search(block)
    if not cue:
        return
    opened = {}
    # Also accept a template immediately followed by its placement instruction.
    for match in _WRAP.finditer(block, max(0, cue.start() - 680)):
        closing, tag = match.groups()
        if tag.lower() in _HTML_TAGS:
            continue
        if not closing:
            opened[tag] = match.end()
            continue
        pos = opened.pop(tag, None)
        if pos is None or match.end() < cue.start() - 60:
            continue
        body = block[pos:min(pos + 1600, match.start())]
        fields = _FIELD.findall(body)
        row = _ROW.search(body)
        shape = ""
        if 2 <= len(fields) <= 10 and sum(map(len, fields)) <= 64:
            shape = "（" + "、".join(f"[{x}]" for x in fields) + "，按原分隔符逐行填值）"
        elif row and 1 <= row[1].count("|") <= 16:
            shape = f"（方括号内 {row[1].count('|')} 根 |）"
        yield tag, shape


def format_hint(sources, post):
    """Reference the author's own delimiters without generating or fixing output."""
    tags = {}
    for block in [*sources, post]:
        for tag, shape in _template_shapes(block):
            if len(tags) < 5 or tag in tags:
                tags[tag] = tags.get(tag) or shape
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
        anchors = " ".join(f"<{tag}>{shape}" for tag, shape in tags.items())
        parts.append("按原卡条件、顺序和完整模板核对结尾标签（不计入正文字数）：" + anchors
                     + "。成对闭合。若原卡用占位名列出可选标签，只换成当轮符合条件者的原定标签。")
    return "\n".join(parts)
