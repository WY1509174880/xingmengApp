"""The prompt copy only. Never rewrite the stored HTML used by ReplyFrame."""
import re

from app.modules.memory.parser import panels,plain,is_memory
from .scope import _CODE,copy_turn

_TITLE=re.compile(r"<summary\b[^>]*>(.*?)</summary\s*>",re.I|re.S)
_MARKED=re.compile(r"<(long_term_memory|short_term_memory|memory|长期记忆|短期记忆)>(.*?)</\1>",re.I|re.S)
_MARKERS=re.compile(r"(LONG_TERM_MEMORY|SHORT_TERM_MEMORY|MEMORY)_START\b(.*?)\1_END\b",re.I|re.S)


def extract(text,latest,depth=0):
    if depth>12:
        return text
    parts=[]
    pos=0
    for a,b,block in panels(text):
        parts.append(text[pos:a])
        pos=b
        start=block.index(">")+1
        end=block.lower().rfind("</details")
        inner=extract(block[start:end],latest,depth+1)
        panel=block[:start]+inner+block[end:]
        title=_TITLE.search(inner)
        if title and is_memory(panel):
            latest[plain(title[1])]=plain(inner[title.end():])
        else:
            parts.append(panel)
    parts.append(text[pos:])
    def capture(m):
        latest[m[1].lower()]=plain(m[2])
        return ""
    return _MARKERS.sub(capture,_MARKED.sub(capture,"".join(parts)))


def project(view,clean,keep):
    recent=set(t.id for t in [x for x in view.history if x.role!="user"][-keep:]) if keep else set()
    latest={}
    messages=[]
    scan=[]
    for i,t in enumerate(view.history):
        user=t.role=="user"
        depth=len(view.history)-i
        text=clean(t.raw_content,1 if user else 2,depth)
        if not user:
            text=extract(_CODE.sub("",text),latest)
        scan.append(copy_turn(t,'' if t.id in view.private_ids else plain(text)))
        if not user and t.id not in recent:
            text=plain(text)
        if text.strip():
            messages.append((t,dict(role="user" if user else "assistant",content=text.strip())))
    archive="\n".join(f"{k}：{v}" for k,v in latest.items() if v)
    return messages,archive,scan
