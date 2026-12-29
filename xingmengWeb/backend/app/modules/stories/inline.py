"""Opt-in reading components. No extra model calls, actions or ST transforms."""
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

KEY = "story_inline_v1"
KINDS = {"微信", "QQ", "传音", "定位", "立绘", "CG", "状态"}
LABEL = re.compile(r"[^|\r\n〔〕<>]{1,48}")
INT = re.compile(r"\d{1,9}")


def valid_image(url):
    try:
        return (url.startswith("/") and not url.startswith("//") or
                urlsplit(url).scheme in ("http", "https") and urlsplit(url).hostname) and "\\" not in url
    except ValueError:
        return False


def validate_slots(slots):
    if not isinstance(slots, dict) or KEY not in slots:
        return slots
    rows = slots[KEY]
    if not isinstance(rows, list) or len(rows) > 128:
        raise ValueError("请检查正文组件数量")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("组件内容无效")
        k, name, value = (row.get(key, "") for key in ("kind", "name", "value"))
        if (not isinstance(k, str) or k not in KINDS or not isinstance(name, str)
                or not LABEL.fullmatch(name) or name != name.strip()
                or not isinstance(value, str) or value != value.strip() or len(value) > 512 or re.search(r"[\r\n<>〔〕|]", value)):
            raise ValueError("组件名称或内容无效")
        if (k, name) in seen:
            raise ValueError("同类组件请使用不同的名称")
        seen.add((k, name))
        if k in ("立绘", "CG") and not valid_image(value):
            raise ValueError("请先添加图片")
        if k == "QQ" and not all(LABEL.fullmatch(p.strip()) for p in re.split("[,、，]", value)):
            raise ValueError("请填写群成员，用顿号隔开")
    for row in rows:
        if row["kind"] == "定位" and ("微信", row.get("value")) not in seen:
            raise ValueError("请为定位选择微信联系人")
    return slots


def snapshot(turn):
    record = (getattr(turn, "inspector_json", None) or {}).get(KEY)
    if record and record.get("revision") == turn.revision and turn.role == "assistant":
        return record
    return None


def new_flow(card, history):
    slots = getattr(card, "state_slots_schema_json", None) or {}
    if (getattr(card, "card_mode", "") != "classic_rp" or not slots.get(KEY)
            or str(getattr(card, "slug", "")).startswith("st-")):
        return None
    return StoryStream(slots[KEY], history)


class Protected(HTMLParser):
    """Leave HTML, scripts, comments, quotes and fenced examples entirely to the author."""
    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack = []
        self.line = ""
        self.fence = ""

    def handle_starttag(self, tag, attrs):
        if tag not in self.void:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.stack and tag != "invalid-document":
            del self.stack[len(self.stack)-1-self.stack[::-1].index(tag):]

    def text(self, value):
        for part in value.splitlines(keepends=True):
            self.line += part
            if part.endswith("\n"):
                stripped = self.line.lstrip()
                if stripped.startswith(("\x60\x60\x60", "~~~")) and not self.stack:
                    if not self.fence:
                        self.fence = stripped[:3]
                    elif self.fence == stripped[:3]:
                        self.fence = ""
                elif not self.fence and not stripped.startswith(">"):
                    try:
                        self.feed(self.line)
                    except (AssertionError, ValueError):
                        # Malformed author markup still belongs to the existing renderer.
                        self.stack.append("invalid-document")
                        self.reset()
                self.line = ""

    def blocked(self):
        s = self.line
        return (self.stack or self.fence or self.rawdata or s.lstrip().startswith((">", "~~~"))
                or "<" in s or s.endswith("\\") or s.count("\x60") % 2 or "\x60\x60\x60" in s)


class StoryStream:
    def __init__(self, rows, history):
        self.allowed = {(r["kind"], r["name"]): r.get("value", "") for r in rows}
        self.state = {name: val for (k, name), val in self.allowed.items() if k == "状态"}
        for turn in reversed(history):
            past = snapshot(turn)
            if past and past.get("state"):
                for name in self.state.keys() & past["state"].keys():
                    self.state[name] = past["state"][name]
                break
        self.before = self.state.copy()
        self.changed = set()
        self.marks = []
        self.offset = 0
        self.waiting = ""
        self.guard = Protected()
        self.rejected = 0

    def instructions(self):
        lines = ["【正文排版】按剧情从上到下直接写正文，在事情实际发生处另起一行写以下短标记，前后继续叙事。"
                 "每条消息单独一行，把●换成符合当前剧情的一条真实台词，台词必须写在括号内，括号外不要重复。只使用下列名称。不输出代码围栏、思考过程或HTML。"
                 "仅回忆、提及、假设、否定时不插消息或图，不代玩家发言。群内不得透露私人消息。"]
        for (k, name), value in self.allowed.items():
            if k == "状态":
                continue
            if k == "QQ":
                lines.append(f"〔QQ|{name}|{re.split('[,、，]', value)[0]}|●〕 发言人限 {value}")
            elif k == "定位":
                lines.append(f"〔定位|{value}|{name}〕 仅{value}私发此定位时使用。地点必须与叙述相符，收到不等于抵达。")
            elif k in ("立绘", "CG"):
                lines.append(f"〔{k}|{name}〕 仅在人物、造型及场景吻合时使用")
            else:
                lines.append(f"〔{k}|{name}|●〕 来自{name}")
        if self.state:
            lines.append("每轮末尾必须逐项核对本轮实际变化，不变也要逐项输出，每项一行〔状态|字段名|最新值〕。纯整数发生变化必须写算式如〔状态|金币|8-2=6〕。"
                         "不足时不扣，不变写原值。上一轮最终值为 " +
                         "，".join(f"{k}={v or '待定'}" for k, v in self.before.items()))
        return "\n".join(lines)

    def number(self, name, value):
        prior = self.before[name]
        if not INT.fullmatch(prior) or prior == value:
            return value
        m = re.fullmatch(r"(\d{1,9})([+-])(\d{1,9})=(\d{1,9})", re.sub(r"\s", "", value))
        if m and int(m[1]) == int(prior):
            result = int(prior) + (1 if m[2] == "+" else -1) * int(m[3])
            if result == int(m[4]):
                return str(result)
        return None

    def parse(self, token):
        f = [p.strip() for p in token[1:-1].split("|")]
        if len(f) < 2 or any(not s or re.search("[<>]", s) for s in f):
            return None
        k, name = f[:2]
        data = {"kind": k, "name": name}
        value = self.allowed.get((k, name))
        if k == "定位" and len(f) == 3 and self.allowed.get((k, f[2])) == name:
            return dict(data, text=f[2])
        if value is None:
            return None
        if k in ("微信", "传音") and len(f) == 3:
            return dict(data, sender=name, text=f[2])
        if k == "QQ" and len(f) == 4 and f[2] in [x.strip() for x in re.split("[,、，]", value)]:
            return dict(data, sender=f[2], text=f[3])
        if k in ("立绘", "CG") and len(f) == 2:
            return dict(data, url=value)
        if k == "状态" and len(f) == 3 and name not in self.changed and len(f[2]) <= 120:
            checked = self.number(name, f[2])
            if checked is not None:
                self.changed.add(name)
                self.state[name] = checked
                return dict(data, text=checked)
        return None

    def emit(self, text, item=None):
        part = {"delta": text}
        size = len(text.encode("utf-16-le", errors="surrogatepass")) // 2
        if item:
            mark = dict(item, at=self.offset, size=size)
            self.marks.append(mark)
            part["inline"] = mark
        else:
            self.guard.text(text)
        self.offset += size
        return part

    def feed(self, text, final=False):
        text = self.waiting + text
        self.waiting = ""
        pos = 0
        while pos < len(text):
            left = text.find("〔", pos)
            if left == -1:
                yield self.emit(text[pos:])
                break
            if left > pos:
                yield self.emit(text[pos:left])
            if self.guard.blocked():
                yield self.emit("〔")
                pos = left + 1
                continue
            stop = re.search(r"[〔〕\r\n]", text[left+1:left+514])
            if stop is None and not final and len(text)-left <= 513:
                self.waiting = text[left:]
                break
            end = left+1+stop.start() if stop else min(left+514, len(text))
            complete = text[end:end+1] == "〕"
            pos = end + int(complete)
            token = text[left:pos]
            if token[1:].split("|", 1)[0].strip().rstrip("〕") not in KINDS:
                yield self.emit(token)
                continue
            item = self.parse(token) if complete else None
            if item and item.get("sender") and item["text"] in ("●", "消息", "消息内容", "内容", "台词"):
                # Some providers close the example before emitting the actual line.
                trailing = re.split(r"[〔〕<>|\r\n]", text[pos:pos+513], 1)[0]
                if not final and pos+len(trailing) == len(text) and len(trailing) < 512:
                    self.waiting = text[left:]
                    break
                if trailing.strip() and len(token)+len(trailing) < 512:
                    pos += len(trailing)
                    item["text"] = trailing.strip()
                    token = token.rsplit("|", 1)[0] + "|" + item["text"] + "〕"
                else:
                    item = None
            if item:
                yield self.emit(token, item)
            else:
                self.rejected += 1

    def record(self, revision):
        return {KEY: {"revision": revision, "marks": self.marks, "state": self.state,
                      "missing": [k for k in self.state if k not in self.changed],
                      "rejected": self.rejected}}
