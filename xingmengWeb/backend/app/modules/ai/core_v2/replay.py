"""P0: pure prompt comparison, or check saved evidence. No sessions, jobs or network."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS

from app.modules.ai.composer import compose_prompt
from .context import compose
from app.modules.memory.engine import BranchMemoryBundle
from app.modules.memory.parser import parse_turn_output


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def frozen(value):
    if isinstance(value,dict):
        return {str(k):frozen(v) for k,v in value.items() if not str(k).startswith("_sa_")}
    if isinstance(value,(list,tuple)):
        return [frozen(v) for v in value]
    if hasattr(value,"__dict__"):
        return frozen(vars(value))
    return value


def fingerprint(value):
    return digest(json.dumps(frozen(value),default=str,sort_keys=True,ensure_ascii=False))


def manifest(result):
    return {
        "messages":[dict(role=m["role"],chars=len(m["content"]),hash=digest(m["content"])) for m in result.messages],
        "world":[v["id"] for v in result.worldbook_trace if v["reason"] not in {"budget","outlet","limit"}],
        "world_trace":result.worldbook_trace,
        "facts":result.injected_ids,
        "filtered":result.memory_trace.get("filtered",{}),
        "sections":result.section_tokens,
        "estimate":result.total_tokens,
    }


def compare(**inputs):
    """Only replay frozen, already selected data. Never fetch ORM relationships."""
    original=fingerprint(inputs)
    extra={"overlay","provider_type","isolated"}
    control={k:v for k,v in inputs.items() if k not in extra}
    if inputs.get("isolated"):
        control.update(turn_chain=[],state_chain=[])
    v1=manifest(compose_prompt(**control))
    v2=manifest(compose(**inputs))
    if fingerprint(inputs)!=original:
        raise RuntimeError("control mutated the fixture")
    differences={key:"review" for key in v1 if v1[key]!=v2[key]}
    return {"input_hash":original,"v1":v1,"v2":v2,"differences":differences}


def fixture(record):
    """Input format for offline JSON files. Only inert data, no executable extensions."""
    args=dict(record)
    args["card"]=NS(**args["card"])
    args["memory"]=BranchMemoryBundle(**{
        key:[NS(**v) if isinstance(v,dict) else v for v in values]
        for key,values in args.pop("memory",{}).items()
    })
    for key in ("turn_chain","state_chain","worldbook_entries","prompt_mods"):
        if key in args:
            args[key]=[NS(**v) for v in args[key]]
    for t in args["turn_chain"]:
        if not hasattr(t,"narrative_text"):
            t.narrative_text=parse_turn_output(t.raw_content).narrative_text
    return args


def audit_log(path:Path):
    """Output-only comparison. Never present old role/length metadata as an exact prompt."""
    totals=Counter()
    by_case=Counter()
    issues=[]
    seen=set()
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            r=json.loads(line)
            ref=(r["session"],r["branch"],r["turn"],r["revision"])
            if ref in seen:
                raise ValueError("duplicate turn/revision")
            seen.add(ref)
            totals["turns"]+=1
            by_case[r["key"]]+=1
            sig=digest(r["raw"].strip())
            tests={
                "transport":bool(r["match"]) and sig==r["hash"]==r["pipeline"]["reply_digest"],
                "progress":r["progress"]==[r["expected"]],
                "render_counts":r["reviewed"] and r["counts"]==r["dom"],
            }
            for name,ok in tests.items():
                totals[name]+=int(ok)
                if not ok:
                    issues.append([r["key"],r["n"],name])
    return dict(mode="output_only",exact_requests_available=False,totals=dict(totals),
                samples=dict(by_case),issues=issues)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--evidence",type=Path)
    mode.add_argument("--fixture",type=Path)
    a=parser.parse_args()
    result=audit_log(a.evidence) if a.evidence else compare(**fixture(json.loads(a.fixture.read_text("utf-8-sig"))))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
