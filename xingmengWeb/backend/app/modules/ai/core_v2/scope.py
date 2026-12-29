"""One audience decision for preflight, memory, history and both lore scanners.

Pure projections: never edit a stored turn or write a disclosure to another branch.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import SimpleNamespace as NS

from app.modules.memory.engine import BranchMemoryBundle, _score_fact
from app.modules.memory.parser import parse_turn_output

_DM = re.compile(r"(?:仅给|只给|单独给|私下给|只对|给|对)\s*([\w·‧]{1,24}?)(?:发(?:送)?|的)?私信|私信给\s*([\w·‧]{1,24})")
_ADDRESS = re.compile(r"(?:当面问|只问|询问|我问|私下问|单独问|仅问|告诉|请|让|只对)\s*([\w·‧]{1,36})")
_GROUP = re.compile(r"大家|众人|你们|她们|他们|以及|所有人|全体|两人|同学们|对方|自己")
_BOUND = re.compile(r"之前|刚才|先前|是不是|是谁|是否|知道|能否|为什么|有没有|当面|回答|复述|怎么|说出")
_PUBLISH = re.compile(r"(?:^|[。！\n])\s*(?:我|现在|这次|本轮|正式|决定|在群(?:里|内|聊)|向大家|向全体|当众|把|将)*(?:公布|公开|宣布)")
_UNCERTAIN = re.compile(r"如果|若是|假如|假设|要是|是否|不要|不能|不许|别|禁止|没有|尚未|取消|不公开|[?？]")
_SECRETS = {
    "code": (r"暗号|口令|密码|密令",r"(?:暗号|口令|密码|密令)\s*(?:是|为|[:：])?\s*([^\s。！？，,；;”“「」:：]{1,48})"),
    "place": (r"地点|位置|地址|约定|约在",r"(?:约在|(?:地点|位置|地址)\s*(?:改到|改为|是|为|在|[:：]))\s*([^\s。！？，,；;”“「」:：]{1,48})"),
}
_CODE = re.compile(r"<(script|style|think(?:ing)?)\b[^>]*>.*?</\1\s*>",re.I|re.S)
_PRIVATE_TAG = re.compile(r"【(?:通讯|消息)\|[^】\n]{0,50}(?:私信|私聊)[^】]*】")
_XML = re.compile(r"<([\w·‧-]{1,32})>\s*([^<>]{1,3000})</\1>")
_STAT = re.compile(r"^\s*\[([^\]\r\n]{1,16})\]\s*[:：]\s*([^\r\n]{1,120})$",re.M)


def parse_output(raw:str):
    result=parse_turn_output(raw)
    for match in _XML.finditer(_CODE.sub("",result.narrative_text)):
        tag,body=match.groups()
        fields=dict(_STAT.findall(body))
        if len(fields)<2 or tag.lower() in {"p","code","pre","div","section","span","aside","body","html","table","summary","note","status"}:
            continue
        if {"好感","服装","生命值","等级","状态","体力","好感度","心情","HP","MP"}.intersection(fields):
            result.character_slots.setdefault(tag,{}).update(fields)
    return result


def norm(s):
    return s.replace("‧","·").strip()


def recipient(s):
    m=_DM.search(s)
    return norm(m[1] or m[2]) if m else None


def listener(text,names):
    """Prefer the longest known name, decline coordinated or ambiguous answers."""
    if _PUBLISH.search(text) or re.search(r"群里|群内|群聊|公开宣布|当众",text):
        return None
    known=sorted({norm(n) for n in names if n and n not in {"public","player"}},key=lambda n:(-len(n),n))
    if name:=recipient(text):
        return None if _GROUP.search(name) else name
    query=norm(text)
    matches=list(_ADDRESS.finditer(query))
    choices=set()
    for m in matches:
        tail=m[1]
        candidate=next((n for n in known if tail.startswith(n)),None)
        if not candidate:
            candidate=_BOUND.split(tail,1)[0]
            if candidate==tail and (len(tail)>6 or m[0].startswith(("请","让","告诉"))):
                continue
        if not candidate:
            continue
        if _GROUP.search(candidate):
            return None
        after=query[m.start(1)+len(candidate):]
        if re.match(r"\s*(?:和|与|及|以及|还有|、)",after) or (not known or candidate not in known) and re.search(r"和|与",candidate):
            return None
        choices.add(candidate)
    if not matches:
        choices.update(n for n in known if re.match(re.escape(n)+r"(?:[，：,]|当面|说|回答)",query))
    return next(iter(choices)) if len(choices)==1 else None


def disclosure(text,private):
    """Explicit player disclosure: only a single referenced value, never the source."""
    match=_PUBLISH.search(text)
    if not match or _UNCERTAIN.search(text):
        return ""
    clause=re.split("[，。；,]",text[match.end():],1)[0]
    keys=[k for k,(topic,_) in _SECRETS.items() if re.search(topic,clause)]
    if len(keys)!=1 or not re.search("先前|之前|事先|私下|原来|此前|刚才|原先",clause):
        return ""
    values={m[1] for raw in private for m in re.finditer(_SECRETS[keys[0]][1],raw)}
    return next(iter(values)) if len(values)==1 else ""


@dataclass
class View:
    history:list
    scan:list
    memory:BranchMemoryBundle
    target:str|None
    masked:int
    withheld:set
    released:str
    filtered:dict
    isolated:bool
    private_ids:set
    private_input:bool


def copy_turn(t,raw):
    return NS(id=t.id,turn_index=t.turn_index,revision=t.revision,role=t.role,raw_content=raw,
              narrative_text=raw,inspector_json=t.inspector_json or {})


def prepare(history,user_input,memory,*,isolated=False):
    if isolated:
        return View([],[],BranchMemoryBundle(),None,0,set(),"",{},True,set(),bool(recipient(user_input)))
    names=[k for f in memory.l2_recalled_facts for k in (f.knowers or [])]
    names.extend(s.character_name for s in memory.l1_states)
    names.extend(recipient(t.raw_content) for t in history if t.role=="user")
    target=listener(user_input,names)
    blocked=set()
    private_ids=set()
    permitted=[]
    scan=[]
    private=[]
    active=None
    masked=0
    for t in history:
        raw=t.raw_content or t.narrative_text or ""
        if t.role=="user":
            active=recipient(raw)
            if active:
                private.append(raw)
        if active:
            private_ids.add(t.id)
            if active!=target:
                blocked.add(t.id)
                masked+=int(t.role=="user")
                raw="（未参与的私信）"
            scan.append(copy_turn(t,""))
        else:
            raw=_PRIVATE_TAG.sub("",raw)
            scan.append(copy_turn(t,raw))
        permitted.append(copy_turn(t,raw))
        if t.role!="user":
            active=None

    released=disclosure(user_input,private)
    visible=[]
    excluded={}
    seen=set()
    for f in memory.l2_recalled_facts:
        people={norm(n) for n in (f.knowers or []) if n}
        public="public" in people
        if getattr(f,'source_turn_id',None) in blocked and not public:
            excluded[str(f.id)]='private_source'
            continue
        if not public and (not target or target not in people):
            excluded[str(f.id)]="other_audience"
            continue
        if f.text in seen:
            excluded[str(f.id)]="duplicate"
            continue
        seen.add(f.text)
        visible.append(f)
    def rank(f):
        score=_score_fact(f,user_input,history[-1].turn_index+1 if history else 1,set()) if hasattr(f,"entities") else f.importance
        return (-int(f.importance>=4),-score,str(f.id))
    visible.sort(key=rank)
    for f in visible[12:]:
        excluded[str(f.id)]="limit"
    visible=visible[:12]
    valid={str(f.id) for f in visible}
    def allowed(obj):
        refs={str(k) for k in getattr(obj,"fact_refs",[]) or []}
        return (getattr(obj,"source_turn_id",None) not in blocked and refs<=valid)
    # No unscoped historical aggregates when the branch contains hidden disclosures.
    restricted=bool(blocked or "other_audience" in excluded.values())
    bundle=BranchMemoryBundle(
        l1_states=[s for s in memory.l1_states if s.turn_id not in blocked and
                   (not restricted or norm(s.character_name)==target)],
        l2_recalled_facts=visible,
        l3_threads=[t for t in memory.l3_threads if allowed(t) and (not restricted or t.player_visible)],
        l4_summaries=[s for s in memory.l4_summaries if allowed(s) and
                      (not restricted or (s.level=="auto" and s.fact_refs))],
        relations=[r for r in memory.relations if allowed(r) and (not restricted or r.fact_refs)],
    )
    return View(permitted,scan,bundle,target,masked,blocked,released,excluded,False,private_ids,bool(recipient(user_input)))
