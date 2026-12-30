"""Structured writing and two-pass rehearsal. No disk logs or shared chat state."""

import asyncio
import json
import re

from app.modules.ai.providers import provider_registry
from app.shared.errors import AppError


def guard(test, message):
    if not test:
        raise ValueError(message)


async def ask(cfg, instruction, data, cap, validate, temp=0.5):
    messages = [
        dict(role="system", content=instruction),
        dict(role="user", content=json.dumps(data, ensure_ascii=False, separators=(",", ":"))),
    ]
    for attempt in range(3):
        output = ""
        complete = False
        try:
            async with asyncio.timeout(90):
                async for part in provider_registry.get(cfg.provider_type).stream_chat(
                    cfg,
                    messages,
                    temperature=temp,
                    max_tokens=cap,
                    extra_body={"thinking": {"type": "disabled"}},
                ):
                    if part.kind == "text_delta":
                        output += part.text
                    elif part.kind == "done":
                        complete = True
                    elif part.kind == "error":
                        raise AppError("THEATER_PROVIDER", "模型暂时无法返回，请稍后重试", 502)
        except AppError:
            raise
        except Exception as e:
            raise AppError("THEATER_PROVIDER", "模型连接中断，已保留原稿", 502) from e
        if not complete:
            raise AppError("THEATER_INCOMPLETE", "模型未完成输出", 502)
        try:
            obj = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", output.strip()))
            validate(obj)
            return obj
        except (ValueError, KeyError, AttributeError, TypeError, IndexError) as e:
            messages = messages[:2] + [
                dict(role="user", content="请完整重写合法 JSON，修正以下问题：" + str(e)[:120])
            ]
    raise AppError("THEATER_FORMAT", "输出未通过校验，原稿已保留。请调整后再试。", 422)


AUTHOR = """星梦互动视觉小说编剧。根据创意写可玩短篇，不替玩家表态。不借用已有作品。登场人物只有两名原创成年人和镜头外的玩家本人。只输出中文 JSON 对象。生成自己的剧情树，不是每个节点重复同一选择。埋入可验证的细节、两条不同的因果路径、一次会合与两个代价各异的结局。给玩家退出既定事件的余地，主线只是建议。镜头、台词要像自然的对白，拒绝概括式结局。
{"theme":"主题","truth":"仅导演可见的事实和不可违背的因果约束","people":["姓名甲","姓名乙"],"places":[{"name":"地名","visual":"用于空镜的画面描述，具体时间光线地标"}],"nodes":[{"title":"8字内","place":0,"speaker":0,"text":"当下可见环境与动作，30至70字","line":"人物本人的具体台词","choices":[{"label":"可执行动作，15字内","to":1}],"shot":"画面中两位成年角色的具体位置、动作、情绪。用甲、乙称呼，均要入镜，不画玩家","peak":false}]}
places恰好三处。nodes按从0开始的数组下标连接，共6至9个。place只写0到2，speaker写0或1，分别是甲和乙。所有节点从0可达，选项只连到更大的有效下标，无环无重复去向。最后两节点为结局，choices必须空数组，其余每幕1或2个选项。必须有一处汇合。开局两个选择；恰好一处非开局非结局的高潮peak=true。每条路径独立成立，汇合时不能假定玩家做过某条支线的事。"""
CAST = """星梦视觉小说美术导演。严格按传入剧本两名成年人依次完成人物设定。两人发色发型、脸部特征、外衣颜色和轮廓必须一眼可区别。每人一个标志性细节，不用左右方位。主角甲另备一套颜色和廓形都明显不同的衣装用于另一种结局。不要生成剧本之外的决定性真相。输出单个JSON，所有字段非空中文。{"cast":[{"name":"原名","job":"职业和年龄(25至45岁)","bio":"性格与同伴的关系，一句口头习惯","wish":"动机","secret":"私下才知道的事实","look":"性别、年龄、发色发型、瞳色、脸和饰品，不能含服装","clothes":"固定内外衣颜色和款式、裤或裙、鞋","alt":"备用服装","expression":"另一张立绘需要的明确不同的情绪、动作"}]}"""


def letters(x, fields):
    for k in fields.split():
        guard(isinstance(x.get(k), str) and x[k].strip(), "missing " + k)


def check_book(b):
    letters(b, "theme truth")
    ns = b["nodes"]
    guard(
        len(b["places"]) == 3
        and len(b["people"]) == 2
        and all(isinstance(n, str) for n in b["people"])
        and 6 <= len(ns) <= 9,
        "incorrect count",
    )
    for a in b["places"]:
        letters(a, "name visual")
    counts = [0] * len(ns)
    for i, n in enumerate(ns):
        letters(n, "title text line shot")
        guard(n["place"] in range(3) and n["speaker"] in (0, 1), "unknown speaker/place")
        guard(i == 0 or counts[i] > 0, "unreachable node " + str(i))
        cs = n["choices"]
        guard(
            (not cs if i >= len(ns) - 2 else 1 <= len(cs) <= 2) and (i or len(cs) == 2),
            "choices inconsistent",
        )
        guard(len(set(c["to"] for c in cs)) == len(cs), "duplicate choice")
        for c in cs:
            letters(c, "label")
            guard(i < c["to"] < len(ns), "bad target")
            counts[c["to"]] += 1
    guard(max(counts) > 1, "missing join")
    guard(
        sum(a.get("peak") is True for a in ns) == 1 and any(a.get("peak") is True for a in ns[1:-2]),
        "choose one internal climax",
    )


async def write_plan(cfg, idea):
    def validate(b):
        check_book(b)
        guard(len(set(b["people"])) == 2, "演员姓名不能重复")
        guard(all(x.get("name") in b["people"] for x in idea.get("cast", [])), "保留提供的人物姓名")

    book = await ask(
        cfg,
        AUTHOR + "保留作者人物名及物证细节。建议七幕，0到1/2，1和2到3，3到4，4为高潮通往5/6两个结局。",
        idea,
        4600,
        validate,
    )

    def check_cast(o):
        guard([a["name"] for a in o["cast"]] == book["people"], "人物错位")
        for a in o["cast"]:
            letters(a, "name job bio wish secret look clothes alt expression")

    cast = await ask(cfg, CAST, dict(创意=idea, 剧本=book), 1900, check_cast)
    return dict(idea=idea, book=book, cast=cast["cast"])


GUIDE = """你是视觉小说导演。只输出 JSON。你全知，演员不全知。作者剧本是潜在未来，已演记录和玩家行动才是事实。原始创意的物理法则优先于剧本。不可替玩家决定。玩家声明的行动和经过时间应在当轮兑现，包括新地点，不能只演动身之前。尊重否定和离开，不强制回归。只有明确重启原节点的核心任务、发生对应事件才标 anchor，即便措辞不同或途中有其他经历也可匹配；仅到达同一场所不算。新支线填-1。
当玩家已经说去某处，直接在抵达目的地后开演。先决定实际地点和在场者，延续私有记忆。给一位在场者分派反应，只能给他可见的信息。私聊只当事人知，永不臆造窃听、传话、旁观、目睹或成功猜中。给演员的 scene 与 cue 必须删去他不知道的信息本身，未知就写未知。没有发生的节点不能当依据。选项必须是玩家第一人称的短行动，不许控制任何演员或以他们为主语。场景为玩家的视点，不得切到留下的人。当玩家说与某人去了新地点、另一人留下时，visible只包含同行者，speaker也只能为同行者。若指定静默，只以动作回应。遵从创意的物理、线索与时间约束，选项有具体后果。
{"place":"行动后实际地点","bg":-1,"anchor":-1,"speaker":"所选演员的完整姓名，必须和cue中的你完全一致","visible":["当前真正入画的人物姓名"],"look":"base","scene":"给演员的可见环境、动作和玩家当前公开话语，必须说明此处发生了什么","cue":"该演员能知道的事实及要做的具体动作，对方请你核对时把本人知道的具体原文和证据写全，包含当前限制，不含秘密答案除非本人知情","choices":["下一步短动作","另一选择"],"state":"导演私有记录，人物位置，道具归属，计时，私密信息持有者，是否回归和理由，150字内"}
bg为地点数组下标，没有贴合的原画填-1；anchor为nodes数组下标或-1；speaker填实际回应者姓名，cue用该名字代替你；look只有base、emotion（仅画面动作吻合）、alt（仅甲明确更衣）可选。"""
ACTOR = """你是视觉小说演员。根据现场可见信息演出这一步，旁白从玩家视角写实际可见动作。只演一个演员，不替玩家做决定；遵守静默、动作和时限，不能读心、猜未知答案或发明证据。亲历过且对方当面要求确认私下事实时，给出准确原文。禁止对无关人员泄漏信息。要求不说话时仅以括号内动作回应。必要时以括号内的无声动作代替对白。不介绍设定，不机械重复口头禅。仅输出 JSON {"narration":"当下环境和可观察的关键动作，30至75字","line":"你本人的一句自然反应，60字内，无姓名前缀"}。"""


async def directed(cfg, plan, history, action):
    b = plan["book"]

    def check(x):
        letters(x, "place scene cue state")
        guard(
            x["speaker"] in b["people"]
            and x["bg"] in range(-1, len(b["places"]))
            and x["anchor"] in range(-1, len(b["nodes"])),
            "bad coordinates",
        )
        guard(
            x["speaker"] in x["visible"] and len(x["visible"]) <= 2 and set(x["visible"]) <= set(b["people"]),
            "visible must include speaker",
        )
        guard(
            x["look"] in ("base", "emotion", "alt")
            and (x["look"] != "alt" or x["speaker"] == b["people"][0]),
            "look unavailable",
        )
        guard(not any(t.strip().startswith(tuple(b["people"])) for t in x["choices"]), "只提供玩家视角选项")
        guard(len(x["choices"]) == 2 and all(type(t) == str and t for t in x["choices"]), "need two choices")

    data = dict(
        创意=plan["idea"],
        不可篡改的物证=plan.get("evidence", []),
        约束=b["truth"],
        人物=plan["cast"],
        places=b["places"],
        nodes=[
            dict(id=i, title=n["title"], event=n["text"], line=n["line"]) for i, n in enumerate(b["nodes"])
        ],
        已演=history,
        玩家行动=action,
    )
    d = await ask(cfg, GUIDE, data, 950, check, 0.28)
    d["speaker"] = b["people"].index(d["speaker"])
    actor = plan["cast"][d["speaker"]]
    pov = [{k: r[k] for k in ["narration", "line"]} for r in history if r.get("speaker") == d["speaker"]][-6:]
    view = dict(
        上次亲历=pov,
        本人={k: actor[k] for k in ("name", "job", "bio", "wish", "secret")},
        地点=d["place"],
        所见=d.pop("scene"),
        行动=d.pop("cue"),
    )
    a = await ask(cfg, ACTOR, view, 420, lambda x: letters(x, "narration line"), 0.55)
    return dict(
        user=action,
        visible=[b["people"].index(n) for n in dict.fromkeys(d["visible"])],
        **{k: d[k] for k in ("anchor", "bg", "place", "speaker", "look", "choices", "state")},
        line=a["line"],
        narration=a["narration"],
    )
