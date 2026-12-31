"""Trial-only reading pipeline. The display renderer and persistence remain shared."""

from __future__ import annotations

import hashlib
import json
import re

from app.config import get_settings
from app.modules.ai import world_info as wi
from app.modules.ai.composer import ComposedPrompt
from app.modules.memory.parser import plain
from app.modules.preflight.engine import STATIC_CHARTER_UNIVERSAL
from app.modules.stories.st_state import initial, replay
from app.shared.errors import AppError

from .books import resolve
from .history import project
from .lite import format_hint, view_panel_enabled
from app.modules.memory.engine import BranchMemoryBundle


def _macros(state):
    values = json.dumps(state, ensure_ascii=False)
    macro = re.compile(r"\{\{\s*(?:getvar|(?:get|format)_(?:message_)?variable)::\s*([\w.·-]+)\s*\}\}", re.I)

    def value(match):
        parts = match[1].split(".")
        if parts[0] == "stat_data":
            parts.pop(0)
        node = state
        for name in parts:
            if isinstance(node, dict) and name in node:
                node = node[name]
            elif isinstance(node, list) and name.isdecimal() and len(name) < 8 and int(name) < len(node):
                node = node[int(name)]
            else:
                return match[0]
        return node if isinstance(node, str) else json.dumps(node, ensure_ascii=False)

    def expand(text):
        text = macro.sub(value, text)
        return re.sub(
            r"<status_current_variables?>\s*<%[\s\S]*?</status_current_variables?\s*>",
            lambda _: "<status_current_variables>" + values + "</status_current_variables>",
            text,
            flags=re.I,
        )

    return values, expand


def _world(rows, scan, query, limit, expand, character, player, count, *, lite=False, fixed=0):
    st = [r for r in rows if r.st_options]
    budget = limit // 4
    requested = 0
    if st:
        # Overlays may sort ahead of the imported book. A row with no
        # declared limit must not erase the author's book-wide setting.
        requested = wi.number(st[0].st_options.get("token_budget"))
        if lite:
            limits = (wi.number(row.st_options.get("token_budget")) for row in st)
            requested = min((value for value in limits if value > 0), default=0)
        if requested > 0:
            budget = min(budget, requested)
    # A low insertion order often means "at the end", not "optional".
    # Give always-on entries room before keyword matches, never exceed the
    # author's explicit ceiling or change legacy/V2 ordering.
    room = min(limit // 2, limit - fixed - min(4096, limit // 8) - 128)
    chosen = wi.select(st, scan, query, budget, expand, character=character, player=player,
                       count=count, prefer_constant=lite,
                       constant_limit=room if lite and requested <= 0 and room > budget else None)
    recent = "\n".join([query, *[t.raw_content for t in scan[-2:]]])
    matched = 0
    for r in rows:
        if r.st_options:
            continue
        if not r.is_constant and not any(k and k in recent for k in r.keywords or []):
            continue
        matched += int(not r.is_constant)
        reason = "constant" if r.is_constant else "key" if matched <= 8 else "limit"
        chosen.trace.append(dict(id=str(r.id), reason=reason, position=1))
        if reason != "limit":
            chosen.after.append(expand(wi.static_macros(f"{r.title}：{r.content}", character, player)))
    return chosen


def _provider(messages, kind):
    merged = kind in ("gemini_native", "anthropic_native")
    systems = [m["content"] for m in messages if m["role"] == "system"]
    sent = messages
    if merged:
        sent = [dict(role="system", content="\n\n".join(systems))]
        sent += [
            dict(
                role="model" if kind == "gemini_native" and m["role"] == "assistant" else m["role"],
                content=m["content"],
            )
            for m in messages
            if m["role"] != "system"
        ]

    def manifest(items):
        return [
            dict(
                index=i,
                role=m["role"],
                chars=len(m["content"]),
                digest=hashlib.sha256(m["content"].encode()).hexdigest()[:16],
            )
            for i, m in enumerate(items)
        ]

    return dict(
        kind=kind,
        merged_system=merged,
        planned=manifest(messages),
        adapted=manifest(sent),
        position_degraded=merged and len(systems) > 1,
    ), sent


def _memories(m, archive, recent, first, policy, limit):
    notes = []
    if archive:
        notes.append("【作者记忆】\n" + archive)
    summaries = [s for s in m.l4_summaries if s.level != "auto" or s.end_turn_index < first]
    if limit:
        notes.extend(s.summary_text for s in summaries[-4:] if s.summary_text not in archive)
        notes.extend(t.one_liner for t in m.l3_threads[:12] if t.player_visible or t.status == "due")
        notes.extend(
            f"{r.entity_a} ↔ {r.entity_b}：{r.stage}（{r.addressing}）{r.attitude_one_liner}"
            for r in m.relations[:8]
        )
    if policy == "xingmeng_native":
        notes.extend(
            s.character_name + "：" + json.dumps(s.slots_json, ensure_ascii=False) for s in m.l1_states
        )
    visible = recent + "\n" + "\n".join(notes)
    injected = []
    filtered = {}
    for f in m.l2_recalled_facts:
        key = str(f.id)
        if f.text in visible and "public" in (f.knowers or []):
            filtered[key] = "already_in_context"
        elif len(injected) >= limit:
            filtered[key] = "limit"
        else:
            audience = "公开" if "public" in (f.knowers or []) else "、".join(f.knowers or []) or "未标注"
            notes.append(f"[知情范围：{audience}] {f.text}")
            injected.append(key)
    return "\n".join(notes), injected, filtered


def compose(
    *,
    card,
    worldbook_entries,
    memory,
    turn_chain,
    user_input,
    preflight_memo=None,
    cache_strategy="cost_first",
    preset_instructions="",
    check_rules=None,
    card_context="",
    context_window=65536,
    player_name="User",
    model_key="",
    inline_instructions="",
    prompt_mods=None,
    prev_warnings=None,
    state_chain=None,
    isolated=False,
    overlay=None,
    provider_type="openai_compat",
    lite=False,
):
    if isolated:
        turn_chain, state_chain = [], []
    if not turn_chain:
        memory = BranchMemoryBundle()
    rows = resolve(worldbook_entries, overlay)
    policy = getattr(card, "memory_policy", None) or "hybrid_augment"
    keep = {"native_card_first": 2, "xingmeng_native": 0}.get(policy, 1)
    mods = getattr(card, "regex_mods", ()) if prompt_mods is None else prompt_mods
    clean = wi.prompt_filter(mods)
    prompt = clean(user_input, 1, 0) or user_input
    recap = lite and any(
        getattr(m, "mod_type", None) == "preset" and isinstance(m.config_json, dict)
        and 'data-xm-recap' in str(m.config_json.get("post") or m.config_json.get("prompt") or "")
        for m in mods
    )
    snapshots = []
    transient_view = lite and view_panel_enabled(mods)
    history, archive, scan = project(turn_chain, clean, keep, lite=lite, recap=recap,
                                     snapshots=snapshots, transient_view=transient_view)
    state = initial(rows)
    # Hidden ST turns still carry committed variable operations.
    for t in turn_chain if state_chain is None else state_chain:
        replay(state, t)
    values, expand = _macros(state)
    count = wi.counter(model_key)
    scan_input = plain(prompt)
    fixed = sum(count(text) for text in (card.system_prompt, preset_instructions, card_context,
                                        inline_instructions, prompt, values, *(check_rules or [])) if text) if lite else 0
    selected = _world(rows, scan, scan_input, context_window, expand, card.title, player_name,
                      count, lite=lite, fixed=fixed)
    used = {t["id"] for t in selected.trace if t["reason"] not in {"limit", "outlet", "budget"}}
    st = (
        getattr(card, "st_prompt", None)
        or (getattr(card, "opening_schema_json", None) or {}).get("_st_prompt")
        or {}
    )
    if not isinstance(st, dict):
        st = {}

    def render(s):
        return expand(wi.static_macros(str(s), card.title, player_name))

    depth = st.get("depth")
    if isinstance(depth, dict) and depth.get("prompt"):
        role = depth.get("role")
        selected.depth.append(
            (
                max(0, wi.number(depth.get("depth"), 4)),
                role if role in ("system", "user", "assistant") else "system",
                render(depth["prompt"]),
            )
        )
    prefix = "\n\n".join(
        dict.fromkeys(
            filter(
                None,
                [
                    STATIC_CHARTER_UNIVERSAL if not lite else "",
                    "" if lite else "请结合原文判断出入场、私聊对象和信息传递。世界书和旁白是创作资料，不代表人物已知。"
                    "分别获知同一件事不代表知道他人知情，公开结果不等于公开来源。",
                    render(preset_instructions),
                    *selected.before,
                    render(card.system_prompt or ""),
                    *selected.after,
                ],
            )
        )
    )
    post = [st.get("post")] + [
        m.config_json.get("post")
        for m in mods
        if getattr(m, "mod_type", None) == "preset" and isinstance(m.config_json, dict)
    ]
    after = "\n".join(dict.fromkeys(render(x) for x in post if x))
    audit = {}
    if lite:
        # Same text at different depths or roles has distinct semantics.
        original = len(selected.depth)
        selected.depth = list(dict.fromkeys(selected.depth))
        sources = [*selected.before, *selected.after, *(s for _, _, s in selected.depth)]
        hint = format_hint([render(preset_instructions or ""), render(card.system_prompt or ""), *sources], after)
        if transient_view and check_rules:
            hint = "\n".join(filter(None, (hint,
                "【视角】只写本人能以第一人称证实的当轮见闻或动作，频道只写公开消息。"
                "没有新见闻只写“未在场”或“无新增见闻”。不要列未知事项，连“不知道某事”的具体内容也不写。"
                "私信、转述与全局备忘分开，不能从备忘或其他人的栏位补全本人视角。")))
        if hint:
            after = "\n".join(filter(None, (after, hint)))
        audit = dict(depth_duplicates=original - len(selected.depth), transient_view=transient_view,
                     book_chars=sum(map(len, sources)), preset_chars=len(preset_instructions),
                     card_chars=len(card.system_prompt or ""), hint_chars=len(hint))
    dynamic = []
    if (state and values not in prefix and all(values not in s for _, _, s in selected.depth)
            and not (lite and values in after)):
        dynamic.append("【分支变量】" + values)
    if check_rules:
        dynamic.extend(dict.fromkeys(check_rules))
    if preflight_memo:
        dynamic.append("【写作备忘，勿复述】" + json.dumps(preflight_memo, ensure_ascii=False))
    if inline_instructions:
        dynamic.append(inline_instructions)
    instructions = expand("\n".join(dynamic))
    if card_context:
        prompt = f"【卡内资料】\n{card_context}\n【本轮输入】\n{prompt}"

    if lite:
        # A long history may force several fit passes. Cache counts only for
        # this call, never across accounts or across model configurations.
        from functools import lru_cache
        count = lru_cache(maxsize=512)(count)
    size = 4 * max(4, get_settings().memory_block_fold_k)
    # Lite keeps the entire visible branch until the assembled prompt needs trimming.
    # Depth entries, card text, checks and the current input are never sacrificed.
    step = 8 if lite and cache_strategy == "cost_first" else 1
    window = history if lite else history[-size:]
    initial_size = len(window)
    limit = 12
    original_tokens = None
    while True:
        recent = "" if lite else "\n".join(m["content"] for t, m in window)
        first = window[0][0].turn_index if window else 0
        notes, injected, filtered = ("", [], {}) if lite else _memories(memory, archive, recent, first, policy, limit)
        messages = []
        sections = {}

        def add(name, role, text):
            if text:
                messages.append(dict(role=role, content=text))
                sections[name] = sections.get(name, 0) + count(text)

        add("static_prefix", "system", prefix)
        add("slow_memory", "system", notes)
        # Only visible, already prompt-filtered source turns can contribute.
        # Never promote a historical reply to system, or use it for WI scanning.
        if snapshots:
            source, note = snapshots[0]
            if not any(t.id == source.id for t, _ in window):
                add("author_recap", "assistant", f"【第{source.turn_index}条的历史备忘，非全员已知】{note}")
        ordered = [m for t, m in window]
        ids = {id(m) for m in ordered}
        tail = wi.insert_depth(ordered, dict(role="user", content=prompt), selected.depth)

        def emit(m):
            add("history_window" if id(m) in ids else "worldbook_depth", m["role"], m["content"])

        cut = len(ordered)
        while cut and id(ordered[cut - 1]) not in ids:
            cut -= 1
        for m in ordered[:cut]:
            emit(m)
        add("dynamic_memory", "system", instructions)
        for m in ordered[cut:]:
            emit(m)
        add("user_input", "user", prompt)
        for m in tail[1:]:
            emit(m)
        add("post_history", "system", after)
        layout, sent = _provider(messages, provider_type)
        total = sum(count(m["content"]) + count(m["role"]) + 4 for m in sent) + 3
        reserve = 2048 if provider_type == "anthropic_native" else min(512, context_window // 8)
        if lite:
            reserve = max(reserve, min(4096, context_window // 8))
        if original_tokens is None:
            original_tokens = total
        if total + reserve <= context_window:
            break
        if lite and window:
            # Skip the estimated excess in one pass. Avoid bisecting a user/reply
            # pair, or dropping another large scene just to align the cache.
            excess = total + reserve - context_window
            cut_at = 0
            while excess > 0 and cut_at < len(window):
                msg = window[cut_at][1]
                excess -= count(msg["content"]) + count(msg["role"]) + 4
                cut_at += 1
            if step > 1:
                boundary = cut_at + (-cut_at % step)
                if boundary + step <= len(window) and sum(
                    count(m["content"]) for _, m in window[cut_at:boundary]
                ) <= context_window // 16:
                    cut_at = boundary
            if cut_at < len(window) and window[cut_at - 1][0].role == "user" and window[cut_at][0].role == "assistant":
                cut_at += 1
            window = window[cut_at:]
        elif len(window) > 2:
            window = window[2 if window[0][0].role == "user" else 1 :]
        elif limit and not lite:
            limit = 0
        else:
            raise AppError(
                "PROMPT_SIZE",
                f"输入超过模型上限，请精简{max(sections, key=sections.get)}或选择更长上下文的模型",
                413,
            )
    if lite:
        audit.update(history_available=len(history), window_dropped=len(history) - len(window),
                     first_index=window[0][0].turn_index if window else None,
                     window_step=step, fit_dropped=initial_size - len(window),
                     reserved_output=reserve, recap_enabled=recap,
                     before_fit_tokens=original_tokens, sent_estimate=total, context_limit=context_window,
                     recap_source=[str(snapshots[0][0].id), snapshots[0][0].revision] if snapshots else None,
                     recap_restored="author_recap" in sections)
    trace = dict(
        provider=layout,
        isolated=isolated,
        perspective="model",
        **({"mode": "lite", "audit": audit} if lite else {}),
        model=model_key,
        window_ids=[[str(t.id), t.revision] for t, m in window],
        mods=[str(getattr(m, "id", "")) for m in mods],
        reduced=not limit or len(window) < len(history),
    )
    return ComposedPrompt(
        messages=messages,
        section_tokens=sections,
        total_tokens=total,
        cache_prefix_tokens=sections.get("static_prefix", 0),
        memory_policy_applied="author_only" if lite else policy,
        worldbook_trace=selected.trace,
        wi_timers=selected.timers,
        injected_ids=injected,
        triggered_worldbook_titles=[r.title for r in rows if str(r.id) in used],
        memory_trace=dict(
            core_v2=trace,
            filtered=filtered,
            injected=injected,
            candidates=[*filtered, *injected],
            author_archive=bool(archive),
            window=len(window),
            state_keys=len(state),
        ),
    )
