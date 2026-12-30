"""Story Core V3 — 4-Layer Prefix-Cache-Stable Prompt Composer.

Architectural upgrades over V1 (`composer.py`), V2, and Lite (`core_v2/context.py`):
  - Layer 1 (`static_prefix`): Charter + Card + Preset + CONSTANT Worldbook ONLY.
    Keyword-triggered Dynamic Worldbook entries are NEVER inserted into Layer 1, preventing
    per-turn Prefix Cache invalidation (the root cause of Lite's ~55% cache hit ceiling).
  - Layer 2 (`frozen_archive`): Sliding Epoch Summaries (turns scrolled out of Layer 3) +
    Warm Era Index + Hot Tail of Long-Term Memory (mutates only every 5-10 turns on LTM fold).
  - Layer 3 (`history_window`): Block-aligned (step=8) recent turns with redundant memory tables
    stripped from prompt copies AND zero-regex Deterministic Epistemic Folding driven by
    `StoryV3TurnEpistemic.visibility_scope`.
  - Layer 4 (`dynamic_tail` + `user_input` + `post_history`): Keyword-triggered Dynamic Worldbook +
    JIT Cold Memory Recall + Lossless Drill-Down Short Rows + Immutable Anchors +
    Active Short-Term Memory + Epistemic Boundary Card (+ optional Blind Intent drafts) +
    cleaned ST `stat_data` (bloated memory arrays stripped) + optional Incremental Managed Delta instruction.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.modules.ai import world_info as wi
from app.modules.ai.composer import ComposedPrompt
from app.modules.ai.core_v2.books import resolve as resolve_worldbook
from app.modules.ai.core_v2.context import _macros, _provider
from app.modules.ai.core_v2.history import copy_turn
from app.modules.ai.core_v2.lite import format_hint, scan_copy
from app.modules.memory.parser import plain
from app.modules.stories.st_state import initial, replay
from app.modules.story_v3.ledger import StoryV3ContextBundle, _is_visible_to
from app.modules.story_v3.table_parser import (
    strip_memory_arrays_from_state,
    strip_memory_sections_for_prompt,
)
from app.shared.errors import AppError

_MANAGED_DELTA_INSTRUCTION = (
    "【记忆表格增量托管（已开启）】历史长期记忆已由系统完整归档并自动拼接展示，无需重复抄写旧行。"
    "本轮请在回复末尾输出一个 <xm_memory_delta> 块，只写本轮新增的 1 条短期记忆"
    "（若短期记忆已达归档阈值，额外写出合并后的 1 条新长期记忆即可），格式：\n"
    "<xm_memory_delta>\n[短期] 本轮关键事件与状态变化\n</xm_memory_delta>"
)


def _sha16(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _select_worldbook_split(
    rows: list[Any],
    scan_turns: list[Any],
    query: str,
    context_window: int,
    expand,
    character: str,
    player: str,
    count,
) -> tuple[list[str], list[str], list[tuple[int, str, str]], list[dict[str, Any]], dict[str, Any], set[str]]:
    """Split Worldbook output strictly into:
    - `constant_blocks`: truly constant entries -> safe for Layer 1 (`static_prefix`)
    - `dynamic_blocks`: keyword-triggered entries -> placed in Layer 4 (`dynamic_tail`) so Prefix Cache never breaks!
    - `depth_entries`: explicit ST depth entries respected in place.
    """
    constant_rows = [r for r in rows if getattr(r, "is_constant", False)]
    dynamic_rows = [r for r in rows if not getattr(r, "is_constant", False)]

    st_const = [r for r in constant_rows if getattr(r, "st_options", None)]
    st_dyn = [r for r in dynamic_rows if getattr(r, "st_options", None)]
    budget = max(1, context_window // 4)
    if st_const or st_dyn:
        first_st = (st_const or st_dyn)[0]
        req = wi.number(first_st.st_options.get("token_budget"))
        if req > 0:
            budget = min(budget, req)

    const_sel = wi.select(
        st_const, scan_turns, query, budget, expand, character=character, player=player, count=count, prefer_constant=True
    ) if st_const else wi.Selection()

    used_const_budget = sum(count(x) for x in [*const_sel.before, *const_sel.after])
    dyn_budget = max(256, budget - used_const_budget)
    dyn_sel = wi.select(
        st_dyn, scan_turns, query, dyn_budget, expand, character=character, player=player, count=count, prefer_constant=False
    ) if st_dyn else wi.Selection()

    const_blocks: list[str] = [*const_sel.before, *const_sel.after]
    dyn_blocks: list[str] = [*dyn_sel.before, *dyn_sel.after]
    depth_entries: list[tuple[int, str, str]] = list(dict.fromkeys([*const_sel.depth, *dyn_sel.depth]))
    trace = [*const_sel.trace, *dyn_sel.trace]
    timers = {**const_sel.timers, **dyn_sel.timers}

    # Legacy (non-ST) worldbook rows
    recent_scan = "\n".join([query, *(t.raw_content for t in scan_turns[-2:])])
    matched_dyn = 0
    for r in rows:
        if getattr(r, "st_options", None):
            continue
        if getattr(r, "is_constant", False):
            trace.append({"id": str(r.id), "reason": "constant", "layer": "L1_static"})
            const_blocks.append(expand(wi.static_macros(f"{r.title}：{r.content}", character, player)))
        elif any(k and k in recent_scan for k in (r.keywords or [])):
            matched_dyn += 1
            reason = "key" if matched_dyn <= 8 else "limit"
            trace.append({"id": str(r.id), "reason": reason, "layer": "L4_dynamic"})
            if reason != "limit":
                dyn_blocks.append(expand(wi.static_macros(f"{r.title}：{r.content}", character, player)))

    used_ids = {t["id"] for t in trace if t.get("reason") not in {"limit", "outlet", "budget"}}
    return const_blocks, dyn_blocks, depth_entries, trace, timers, used_ids


def compose_story_v3(
    *,
    card,
    worldbook_entries: list[Any],
    turn_chain: list[Any],
    user_input: str,
    v3_bundle: StoryV3ContextBundle | None = None,
    present_cast: list[str] | None = None,
    blind_intent_drafts: dict[str, str] | None = None,
    managed_memory_delta: bool = False,
    cache_strategy: str = "cost_first",
    preset_instructions: str = "",
    check_rules: list[str] | None = None,
    context_window: int = 65536,
    player_name: str = "User",
    model_key: str = "",
    inline_instructions: str = "",
    prompt_mods: list[Any] | None = None,
    state_chain: list[Any] | None = None,
    overlay: Any = None,
    provider_type: str = "openai_compat",
) -> ComposedPrompt:
    """Assemble a 4-layer Prefix-Cache-stable prompt for Story Core V3."""
    bundle = v3_bundle or StoryV3ContextBundle()
    rows = resolve_worldbook(worldbook_entries, overlay)
    mods = getattr(card, "regex_mods", ()) if prompt_mods is None else prompt_mods
    clean = wi.prompt_filter(mods)
    prompt = clean(user_input, 1, 0) or user_input

    # Replay ST variables accurately on full state_chain, but strip bloated memory arrays from prompt copy
    full_state = initial(rows)
    for t in turn_chain if state_chain is None else state_chain:
        replay(full_state, t)
    prompt_state = strip_memory_arrays_from_state(full_state) if (bundle.total_long_count > 0 or managed_memory_delta) else full_state
    values, expand = _macros(prompt_state)
    count = wi.counter(model_key)

    eff_cast = list(present_cast or [])
    solo_actor = eff_cast[0] if len(eff_cast) == 1 else None

    # Build clean prompt history & memory-free Worldbook scan copies (NEVER mutates stored raw_content!)
    # Older assistant turns (1..N-3) strip redundant memory/note blocks deterministically so Layer 3 stays
    # byte-stable for Prefix Cache, while the latest 2 visible assistant turns keep their status/note block
    # intact (with solo hidden secrets sanitized) to preserve 2-shot in-context tag/status-bar stability!
    asst_ids = [t.id for t in turn_chain if t.role != "user"]
    keep_recent_asst_ids = set(asst_ids[-2:]) if (asst_ids and not managed_memory_delta) else set()
    solo_sec_tokens: set[str] = set()
    if bundle.solo_hidden_secrets:
        import re as _re
        for sec in bundle.solo_hidden_secrets:
            if len(sec) >= 4:
                solo_sec_tokens.add(sec)
            for tok in _re.findall(r"[A-Za-z0-9#-]{3,}", sec):
                solo_sec_tokens.add(tok)

    latest_note_ref = ""
    history: list[tuple[Any, dict[str, str]]] = []
    scan_turns: list[Any] = []
    folded_private_turns = 0
    total_turns = len(turn_chain)
    for i, t in enumerate(turn_chain):
        is_user = t.role == "user"
        depth = total_turns - i
        raw = clean(t.raw_content or t.narrative_text or "", 1 if is_user else 2, depth)

        # Deterministic Epistemic Folding (ZERO regex — driven strictly by `StoryV3TurnEpistemic`!)
        ep = bundle.turn_epistemics.get(t.id)
        if ep is not None and solo_actor and not _is_visible_to(ep.visibility_scope_json, solo_actor):
            placeholder = ep.private_placeholder or "玩家与他人私下交流"
            folded_txt = f"（第{t.turn_index}轮：{placeholder}；{solo_actor}不在场，不知其内容）"
            folded_private_turns += 1
            history.append((t, {"role": "user" if is_user else "assistant", "content": folded_txt}))
            # Do not feed folded private dialogue into Worldbook keyword scanning!
            scan_turns.append(copy_turn(t, ""))
            continue

        stripped_mem = strip_memory_sections_for_prompt(raw) if not is_user else raw
        if not is_user and not managed_memory_delta and len(raw) > len(stripped_mem) + 20:
            tail_excerpt = raw[len(stripped_mem) :].strip()
            if tail_excerpt:
                latest_note_ref = tail_excerpt[:1800]

        if not is_user and t.id in keep_recent_asst_ids:
            if solo_sec_tokens:
                # Preserve status/note block structure for 2-shot tag fidelity while removing any hidden secret line!
                prompt_text = "\n".join(
                    ln for ln in raw.splitlines() if not any(tok in ln for tok in solo_sec_tokens)
                )
            else:
                prompt_text = raw
        else:
            prompt_text = stripped_mem
        # Worldbook scanner ALWAYS skips BOTH memory tables AND dense numeric scoreboards!
        scan_text = scan_copy(stripped_mem) if not is_user else raw
        scan_turns.append(copy_turn(t, plain(scan_text)))

        if prompt_text.strip():
            history.append((t, {"role": "user" if is_user else "assistant", "content": prompt_text.strip()}))

    # Split Worldbook into Layer 1 Constant vs Layer 4 Dynamic
    scan_input = plain(prompt)
    const_wb, dyn_wb, depth_entries, wb_trace, wb_timers, used_wb_ids = _select_worldbook_split(
        rows, scan_turns, scan_input, context_window, expand, card.title, player_name, count
    )

    st_prompt = (
        getattr(card, "st_prompt", None)
        or (getattr(card, "opening_schema_json", None) or {}).get("_st_prompt")
        or {}
    )
    if not isinstance(st_prompt, dict):
        st_prompt = {}

    def render(s: Any) -> str:
        return expand(wi.static_macros(str(s), card.title, player_name))

    st_depth = st_prompt.get("depth")
    if isinstance(st_depth, dict) and st_depth.get("prompt"):
        drole = st_depth.get("role")
        depth_entries.append(
            (
                max(0, wi.number(st_depth.get("depth"), 4)),
                drole if drole in ("system", "user", "assistant") else "system",
                render(st_depth["prompt"]),
            )
        )
    depth_entries = list(dict.fromkeys(depth_entries))

    # ============================================================
    # LAYER 1: ABSOLUTE STATIC PREFIX (0 dynamic keyword worldbook -> maximizes Prefix Cache!)
    # ============================================================
    static_prefix = "\n\n".join(
        dict.fromkeys(
            filter(
                None,
                [
                    "按作者的文风、人称与格式契约续写，绝不替玩家说话或做决定。严格遵守角色知情边界，不泄露未公开私密信息。",
                    render(preset_instructions),
                    render(card.system_prompt or ""),
                    *const_wb,
                ],
            )
        )
    )

    # ============================================================
    # LAYER 2: FROZEN ARCHIVE (mutates ONLY every 5-10 turns on LTM fold or block shift!)
    # ============================================================
    def _build_frozen_archive(first_window_turn_index: int) -> str:
        parts: list[str] = []
        older_epochs = [e for e in bundle.epoch_summaries if e.end_turn_index < first_window_turn_index]
        if older_epochs:
            parts.append(
                "【已归档章节摘要】\n"
                + "\n".join(f"[第{e.start_turn_index}-{e.end_turn_index}轮] {e.summary_text}" for e in older_epochs[-4:])
            )
        if bundle.warm_eras:
            parts.append(
                "【长期记忆卷纲目录（早期总览）】\n"
                + "\n".join(f"- {e.era_title}：{e.index_text}" for e in bundle.warm_eras)
            )
        if bundle.hot_long_rows:
            parts.append(
                "【近期长期记忆（热区）】\n"
                + "\n".join(
                    f"- #{r.seq_no}" + (f" [{r.turn_range}]" if r.turn_range else "") + f" {r.summary_text}"
                    for r in bundle.hot_long_rows
                )
            )
        return "\n\n".join(parts)

    # ============================================================
    # LAYER 4: DYNAMIC TAIL (keyword worldbook + JIT cold recall + short-term + epistemic card)
    # ============================================================
    dyn_parts: list[str] = []
    if dyn_wb:
        dyn_parts.append("【本轮触发世界书】\n" + "\n\n".join(dyn_wb))
    if bundle.jit_cold_rows:
        dyn_parts.append(
            "【按需召回的早期长期记忆】\n"
            + "\n".join(
                f"- #{r.seq_no}" + (f" [{r.turn_range}]" if r.turn_range else "") + f" {r.summary_text}"
                for r in bundle.jit_cold_rows
            )
        )
    if bundle.jit_drilldown_short_rows:
        dyn_parts.append(
            "【下钻召回的原始细节记录（压缩前原稿）】\n"
            + "\n".join(
                f"- [第{r.source_turn_index}轮] {r.summary_text}"
                for r in bundle.jit_drilldown_short_rows
            )
        )
    if bundle.jit_world_anchors:
        dyn_parts.append(
            "【精确硬事实锚点（不可篡改）】\n"
            + "\n".join(
                f"- {a['entity']}（第{a.get('first_turn') or '?'}轮）：{a['fact']}"
                for a in bundle.jit_world_anchors[:8]
            )
        )
    if bundle.active_short_rows:
        dyn_parts.append(
            "【当前短期记忆（未归档）】\n"
            + "\n".join(
                f"- #{r.seq_no}" + (f" [{r.turn_range}]" if r.turn_range else "") + f" {r.summary_text}"
                for r in bundle.active_short_rows
            )
        )
    if bundle.epistemic_boundary_card:
        dyn_parts.append(bundle.epistemic_boundary_card)
    if blind_intent_drafts:
        dyn_parts.append(
            "【各角色独立认知草案（仅作一致性依据，请自然融入统一文风正文，勿直接复述标签）】\n"
            + "\n".join(f"- {name}：{draft}" for name, draft in blind_intent_drafts.items())
        )
    if prompt_state and values not in static_prefix and all(values not in s for _, _, s in depth_entries):
        dyn_parts.append("【分支变量】" + values)
    if latest_note_ref and not managed_memory_delta:
        safe_ref = latest_note_ref
        if bundle.solo_hidden_secrets:
            # Strip any single line containing a hidden secret or its high-entropy code token
            import re as _re
            secret_tokens: set[str] = set()
            for sec in bundle.solo_hidden_secrets:
                if len(sec) >= 4:
                    secret_tokens.add(sec)
                for tok in _re.findall(r"[A-Za-z0-9#-]{3,}", sec):
                    secret_tokens.add(tok)
            if secret_tokens:
                kept_lines = [
                    ln for ln in safe_ref.splitlines() if not any(tok in ln for tok in secret_tokens)
                ]
                safe_ref = "\n".join(kept_lines).strip()
        if safe_ref:
            dyn_parts.append("【上轮状态/笔记区块参考（延续原格式与完整标签更新）】\n" + safe_ref)
    if managed_memory_delta:
        dyn_parts.append(_MANAGED_DELTA_INSTRUCTION)
    if check_rules:
        dyn_parts.extend(dict.fromkeys(check_rules))
    if inline_instructions:
        dyn_parts.append(inline_instructions)
    dynamic_tail = expand("\n\n".join(filter(None, dyn_parts)))

    post_items = [st_prompt.get("post")] + [
        m.config_json.get("post")
        for m in mods
        if getattr(m, "mod_type", None) == "preset" and isinstance(m.config_json, dict)
    ]
    post_history = "\n".join(dict.fromkeys(render(x) for x in post_items if x))
    depth_texts = [s for _, _, s in depth_entries]
    hint = format_hint([render(card.system_prompt or ""), *const_wb, *dyn_wb, *depth_texts], post_history)
    if hint:
        post_history = "\n".join(filter(None, (post_history, hint)))

    # Fit within context_window using block-aligned trimming (step=8 in cost_first!)
    step = 8 if cache_strategy == "cost_first" else 1
    window = list(history)
    while True:
        first_idx = window[0][0].turn_index if window else (turn_chain[-1].turn_index + 1 if turn_chain else 0)
        frozen_archive = _build_frozen_archive(first_idx)

        messages: list[dict[str, str]] = []
        sections: dict[str, int] = {}

        def add(sec_name: str, role: str, text: str) -> None:
            if text:
                messages.append({"role": role, "content": text})
                sections[sec_name] = sections.get(sec_name, 0) + count(text)

        # Layer 1: Static Prefix
        add("static_prefix", "system", static_prefix)
        # Layer 2: Frozen Archive
        add("frozen_archive", "system", frozen_archive)

        # Layer 3: Block-Aligned History Window (+ explicit ST depth insertions)
        ordered = [m for _, m in window]
        hist_obj_ids = {id(m) for m in ordered}
        tail_depth = wi.insert_depth(ordered, {"role": "user", "content": prompt}, depth_entries)

        def emit(msg: dict[str, str]) -> None:
            add("history_window" if id(msg) in hist_obj_ids else "worldbook_depth", msg["role"], msg["content"])

        cut = len(ordered)
        while cut and id(ordered[cut - 1]) not in hist_obj_ids:
            cut -= 1
        for msg in ordered[:cut]:
            emit(msg)

        # Layer 4: Dynamic Tail -> User Input -> Post History
        add("dynamic_tail", "system", dynamic_tail)
        for msg in ordered[cut:]:
            emit(msg)
        add("user_input", "user", prompt)
        for msg in tail_depth[1:]:
            emit(msg)
        add("post_history", "system", post_history)

        layout, sent = _provider(messages, provider_type)
        total_tokens = sum(count(m["content"]) + count(m["role"]) + 4 for m in sent) + 3
        reserve = max(
            2048 if provider_type == "anthropic_native" else min(512, context_window // 8),
            min(4096, context_window // 8),
        )
        if total_tokens + reserve <= context_window:
            break
        if window:
            excess = total_tokens + reserve - context_window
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
        else:
            raise AppError("PROMPT_SIZE", "输入超过模型上下文上限，请精简角色卡或选择更长上下文的模型", 413)

    cache_prefix_tokens = sections.get("static_prefix", 0) + sections.get("frozen_archive", 0)
    return ComposedPrompt(
        messages=messages,
        section_tokens=sections,
        total_tokens=total_tokens,
        cache_prefix_tokens=cache_prefix_tokens,
        memory_policy_applied="story_core_v3",
        worldbook_trace=wb_trace,
        wi_timers=wb_timers,
        injected_ids=[str(r.id) for r in (*bundle.jit_cold_rows, *bundle.jit_drilldown_short_rows)],
        triggered_worldbook_titles=[r.title for r in rows if str(r.id) in used_wb_ids],
        memory_trace={
            "story_v3": {
                "provider": layout,
                "static_prefix_digest": _sha16(static_prefix),
                "frozen_archive_digest": _sha16(frozen_archive),
                "dynamic_wi_count": len(dyn_wb),
                "constant_wi_count": len(const_wb),
                "folded_private_turns": folded_private_turns,
                "warm_era_count": len(bundle.warm_eras),
                "hot_long_count": len(bundle.hot_long_rows),
                "active_short_count": len(bundle.active_short_rows),
                "jit_cold_recalled": len(bundle.jit_cold_rows),
                "jit_drilldown_short_recalled": len(bundle.jit_drilldown_short_rows),
                "jit_anchors_recalled": len(bundle.jit_world_anchors),
                "total_long_count": bundle.total_long_count,
                "recommend_managed_delta": bundle.recommend_managed_delta,
                "managed_memory_delta": managed_memory_delta,
                "multi_actor_secret_risk": bundle.multi_actor_secret_risk,
                "window_turns": len(window),
                "window_dropped": len(history) - len(window),
            }
        },
    )
