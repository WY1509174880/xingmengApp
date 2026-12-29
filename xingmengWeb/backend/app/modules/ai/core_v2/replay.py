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
    if isinstance(value, dict):
        return {str(k): frozen(v) for k, v in value.items() if not str(k).startswith("_sa_")}
    if isinstance(value, (list, tuple)):
        return [frozen(v) for v in value]
    if hasattr(value, "__dict__"):
        return frozen(vars(value))
    return value


def fingerprint(value):
    return digest(json.dumps(frozen(value), default=str, sort_keys=True, ensure_ascii=False))


def manifest(result):
    return {
        "messages": [
            dict(role=m["role"], chars=len(m["content"]), hash=digest(m["content"])) for m in result.messages
        ],
        "world": [
            v["id"] for v in result.worldbook_trace if v["reason"] not in {"budget", "outlet", "limit"}
        ],
        "world_trace": result.worldbook_trace,
        "facts": result.injected_ids,
        "filtered": result.memory_trace.get("filtered", {}),
        "sections": result.section_tokens,
        "estimate": result.total_tokens,
    }


def compare(**inputs):
    """Only replay frozen, already selected data. Never fetch ORM relationships."""
    original = fingerprint(inputs)
    extra = {"overlay", "provider_type", "isolated"}
    control = {k: v for k, v in inputs.items() if k not in extra}
    if inputs.get("isolated"):
        control.update(turn_chain=[], state_chain=[])
    v1 = manifest(compose_prompt(**control))
    v2 = manifest(compose(**inputs))
    if fingerprint(inputs) != original:
        raise RuntimeError("control mutated the fixture")
    differences = {key: "review" for key in v1 if v1[key] != v2[key]}
    return {"input_hash": original, "v1": v1, "v2": v2, "differences": differences}


def fixture(record):
    """Input format for offline JSON files. Only inert data, no executable extensions."""
    args = dict(record)
    args["card"] = NS(**args["card"])
    args["memory"] = BranchMemoryBundle(
        **{
            key: [NS(**v) if isinstance(v, dict) else v for v in values]
            for key, values in args.pop("memory", {}).items()
        }
    )
    for key in ("turn_chain", "state_chain", "worldbook_entries", "prompt_mods"):
        if key in args:
            args[key] = [NS(**v) for v in args[key]]
    for t in args["turn_chain"]:
        if not hasattr(t, "narrative_text"):
            t.narrative_text = parse_turn_output(t.raw_content).narrative_text
    return args


def audit_log(path: Path):
    """Output-only comparison. Never present old role/length metadata as an exact prompt."""
    totals = Counter()
    by_case = Counter()
    issues = []
    seen = set()
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            r = json.loads(line)
            ref = (r["session"], r["branch"], r["turn"], r["revision"])
            if ref in seen:
                raise ValueError("duplicate turn/revision")
            seen.add(ref)
            totals["turns"] += 1
            by_case[r["key"]] += 1
            sig = digest(r["raw"].strip())
            tests = {
                "transport": bool(r["match"]) and sig == r["hash"] == r["pipeline"]["reply_digest"],
                "progress": r["progress"] == [r["expected"]],
                "render_counts": r["reviewed"] and r["counts"] == r["dom"],
            }
            for name, ok in tests.items():
                totals[name] += int(ok)
                if not ok:
                    issues.append([r["key"], r["n"], name])
    return dict(
        mode="output_only",
        exact_requests_available=False,
        totals=dict(totals),
        samples=dict(by_case),
        issues=issues,
    )


def reconstruct(path: Path, sources: Path, mods: list[Path]):
    """Rebuild content from local ST files and previous user/assistant pairs only."""
    from app.modules.cards.st_parser import parse_st_card_bytes

    rows = [json.loads(line) for line in path.read_text("utf-8-sig").splitlines() if line.strip()]
    index = json.loads(sources.read_text("utf-8-sig"))
    packs = [json.loads(p.read_text("utf-8-sig"))["work"] for p in mods]
    cases = {}
    for r in rows:
        cases.setdefault((r["key"], r["card"], r["session"], r["branch"]), []).append(r)
    results = []
    for (key, name, _, _), items in cases.items():
        file = Path(index[name]["path"])
        if file.suffix.lower() not in (".png", ".json"):
            raise ValueError("expected local ST source")
        data = file.read_bytes()
        parsed = parse_st_card_bytes(data, filename=file.name)
        card = NS(
            title=parsed.title,
            system_prompt=parsed.system_prompt,
            st_prompt=parsed.st_prompt,
            memory_policy="native_card_first"
            if parsed.regex_mods or len(parsed.worldbook_entries) >= 5 or parsed.has_inline_cot
            else "hybrid_augment",
        )
        world = [NS(id=f"st-{i}", **vars(w)) for i, w in enumerate(parsed.worldbook_entries)]
        rules = [
            NS(id=f"regex-{i}", mod_type="regex", config_json=dict(st_order=i, **vars(m)))
            for i, m in enumerate(parsed.regex_mods)
            if not m.disabled
        ]
        rules.extend(
            NS(id=f"preset-{i}", mod_type="preset", config_json={"post": m.get("post", "")})
            for i, m in enumerate(packs)
        )
        history = []

        def append(role, raw, ident, rev):
            history.append(
                NS(
                    id=ident,
                    role=role,
                    raw_content=raw,
                    revision=rev,
                    turn_index=len(history) + 1,
                    narrative_text=parse_turn_output(raw).narrative_text,
                    inspector_json={},
                )
            )

        if parsed.first_message:
            append("system_opening", parsed.first_message, "opening", 1)
        turns = []
        for r in sorted(items, key=lambda row: row["n"]):
            if digest(r["raw"].strip()) != r["hash"]:
                raise ValueError("evidence digest changed")
            args = dict(
                card=card,
                turn_chain=history,
                memory=BranchMemoryBundle(),
                user_input=r["action"],
                worldbook_entries=world,
                prompt_mods=rules,
                context_window=65536,
                model_key="frozen",
                preset_instructions="\n".join(m.get("pre", "") for m in packs),
            )
            both = compare(**args)
            turns.append(
                dict(
                    n=r["n"],
                    input_hash=both["input_hash"],
                    differences=both["differences"],
                    **{
                        k: dict(
                            hash=fingerprint(both[k]), estimate=both[k]["estimate"], world=both[k]["world"]
                        )
                        for k in ("v1", "v2")
                    },
                )
            )
            append("user", r["action"], "u-" + str(r["turn"]), 1)
            append("assistant", r["raw"], r["turn"], r["revision"])
        results.append(
            dict(
                case=key,
                card_sha256=hashlib.sha256(data).hexdigest(),
                entries=len(world),
                rules=len(rules),
                turns=turns,
            )
        )
    return dict(
        mode="reconstructed",
        exact_requests_available=False,
        mods_hash=fingerprint(packs),
        evidence_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        cases=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--evidence", type=Path)
    mode.add_argument("--fixture", type=Path)
    mode.add_argument("--reconstruct", type=Path)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--mod", type=Path, action="append", default=[])
    a = parser.parse_args()
    if a.reconstruct:
        if not a.sources:
            parser.error("--reconstruct requires --sources")
        print(json.dumps(reconstruct(a.reconstruct, a.sources, a.mod), ensure_ascii=False, indent=2))
        return
    result = (
        audit_log(a.evidence)
        if a.evidence
        else compare(**fixture(json.loads(a.fixture.read_text("utf-8-sig"))))
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
