from __future__ import annotations

import json
import re

from app.modules.stories.st_state import initial, replay
from app.modules.ai import world_info
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.db.models import Card, StoryTurn, WorldbookEntry
from app.modules.memory.engine import BranchMemoryBundle, addressed_character
from app.modules.memory.parser import estimate_tokens, panels, is_memory, plain, clip
from app.modules.preflight.engine import STATIC_CHARTER_UNIVERSAL


@dataclass
class ComposedPrompt:
    messages: list[dict[str, str]]
    section_tokens: dict[str, int] = field(default_factory=dict)
    total_tokens: int = 0
    cache_prefix_tokens: int = 0
    triggered_worldbook_titles: list[str] = field(default_factory=list)
    worldbook_trace: list = field(default_factory=list)
    wi_timers: dict = field(default_factory=dict)
    injected_ids: list[str] = field(default_factory=list)
    memory_trace: dict = field(default_factory=dict)
    memory_policy_applied: str = "hybrid_augment"


def compose_prompt(
    *,
    card: Card,
    worldbook_entries: list[WorldbookEntry],
    memory: BranchMemoryBundle,
    turn_chain: list[StoryTurn],
    state_chain: list[StoryTurn] | None = None,
    user_input: str,
    preflight_memo: dict[str, Any] | None = None,
    cache_strategy: str = "cost_first",
    preset_instructions: str = "",
    check_rules: list[str] | None = None,
    card_context: str = "",
    context_window: int = 65536,
    player_name: str = "User",
    model_key: str = "",
    inline_instructions: str = "",
    prompt_mods: list | None = None,
    prev_warnings: list[dict[str, Any]] | None = None,
) -> ComposedPrompt:
    """Assemble Prefix-Cache-friendly prompt with historical <details> stripped and K-turn block window.

    Order (cost_first):
      1. Static Prefix: System + Card + Charter + Preset + Constant Worldbook
      2. Slow Memory: L4 Summaries + L3 Open/Due Threads + Relation Matrix
      3. Block-Folded History Window: narrative_text ONLY (all old <details> stripped!)
      4. Fast Dynamic: Keyword Worldbook + L2 Recalled Facts + L1 Latest Snapshot + Preflight Memo + User Input
    """
    sections: dict[str, int] = {}

    # 1. Static Prefix (maximizes Prefix Cache hits)
    imported = [w for w in worldbook_entries if getattr(w, "st_options", None) and w.is_enabled]
    clean = world_info.prompt_filter(getattr(card, "regex_mods", ()) if prompt_mods is None else prompt_mods)
    prompt_input = clean(user_input, 1, 0) or user_input
    legacy = [w for w in worldbook_entries if not getattr(w, "st_options", None)]
    constant_wb = [w for w in legacy if w.is_enabled and w.is_constant]
    constant_wb.sort(key=lambda w: w.priority)
    static_parts = [STATIC_CHARTER_UNIVERSAL]
    if card.system_prompt:
        static_parts.append(card.system_prompt)
    if preset_instructions:
        static_parts.append(f"【卡级预设】\n{preset_instructions}")
    if constant_wb:
        wb_txt = "\n".join(f"- {w.title}: {w.content}" for w in constant_wb)
        static_parts.append(f"【常驻世界书】\n{wb_txt}")
    static_prefix = "\n\n".join(static_parts)
    state = initial(worldbook_entries)
    for turn in turn_chain if state_chain is None else state_chain:
        replay(state,turn)
    values = json.dumps(state, ensure_ascii=False)
    macro = re.compile(r"\{\{\s*(?:getvar|(?:get|format)_(?:message_)?variable)::\s*([\w.·-]+)\s*\}\}",re.I)

    def value(match):
        parts = match[1].split(".")
        if parts[0] == "stat_data":
            parts.pop(0)
        node = state
        for name in parts:
            if isinstance(node,dict) and name in node:
                node = node[name]
            elif isinstance(node,list) and name.isdecimal() and len(name)<8 and int(name)<len(node):
                node = node[int(name)]
            else:
                return match[0]
        return node if isinstance(node,str) else json.dumps(node,ensure_ascii=False)

    def expand(text):
        text = macro.sub(value, text)
        return re.sub(r"<status_current_variables?>\s*<%[\s\S]*?</status_current_variables?\s*>",
                      lambda _: "<status_current_variables>" + values + "</status_current_variables>",
                      text, flags=re.I)

    wi = world_info.Selection()
    if imported:
        default_budget = max(1, context_window // 4)
        limit = world_info.number(imported[0].st_options.get("token_budget"), default_budget)
        wi = world_info.select(imported, turn_chain, prompt_input,
                               min(default_budget, limit) if limit > 0 else default_budget, expand,
                               character=card.title, player=player_name, count=world_info.counter(model_key), clean=clean)
        if wi.before or wi.after:
            anchor = static_parts[0]
            rest = world_info.static_macros(static_prefix[len(anchor):].lstrip(), card.title, player_name)
            static_prefix = "\n\n".join([anchor, *wi.before, expand(rest), *wi.after])
    if not wi.before and not wi.after:
        static_prefix = expand(world_info.static_macros(static_prefix, card.title, player_name))
    schema = getattr(card, "opening_schema_json", None) or {}
    st = getattr(card, "st_prompt", None) or schema.get("_st_prompt") or {}
    st = st if isinstance(st, dict) else {}
    depth = st.get("depth")
    if isinstance(depth, dict) and str(depth.get("prompt") or "").strip():
        role = str(depth.get("role") or "system")
        if role not in ("assistant", "system", "user"):
            role = "system"
        text = world_info.static_macros(str(depth["prompt"]), card.title, player_name)
        wi.depth.append((max(0, world_info.number(depth.get("depth"), 4)), role, expand(text)))
    sections["static_prefix"] = estimate_tokens(static_prefix)

    # 3. Block-Folded History Window respecting 3-tier memory_policy:
    #    - native_card_first: strip older turns (1..N-2), KEEP latest 2 assistant turns' raw_content (full ST table intact!)
    #    - hybrid_augment: strip older turns, KEEP latest 1 assistant turn's raw_content as format reference
    #    - xingmeng_native: strip ALL turns' <details>, rely on platform L1 snapshot
    policy = getattr(card, "memory_policy", "hybrid_augment") or "hybrid_augment"
    keep_raw_latest_assistant = 2 if policy == "native_card_first" else (1 if policy == "hybrid_augment" else 0)

    fold_k = max(4, get_settings().memory_block_fold_k)
    # A short conversation should not lose half its context at a block boundary.
    # Extend back in pairs while the actual prose fits. Cap scanning on large saves.
    window_turns = turn_chain[-2 * fold_k:]
    allowance = min(context_window // 3, 8192)
    if len(turn_chain) > len(window_turns):
        available = allowance - sum(estimate_tokens(t.narrative_text or t.raw_content) for t in window_turns)
        cursor = len(turn_chain) - len(window_turns)
        while cursor and available > 0 and len(turn_chain) - cursor < 4 * fold_k:
            start = max(0, cursor - 2)
            available -= sum(estimate_tokens(t.narrative_text or t.raw_content) for t in turn_chain[start:cursor])
            if available < 0:
                break
            cursor = start
        window_turns = turn_chain[cursor:]

    # Identify IDs of latest N assistant/opening turns whose raw_content should stay intact
    assistant_ids = [t.id for t in window_turns if t.role in {"assistant", "system_opening"}]
    keep_raw_ids = set(assistant_ids[-keep_raw_latest_assistant:]) if keep_raw_latest_assistant > 0 else set()

    latest = {}
    archive_id=None
    for t in reversed(turn_chain):
        if t.role == "user":
            continue
        found = False
        for _,_,b in panels(t.raw_content or ""):
            if is_memory(b):
                archive_id=t.id
                found = True
                heading = plain(b.split("</summary>")[0])
                latest.setdefault(heading,b)
        if found:
            break
    archive = "\n".join(plain(b) for b in latest.values())
    facts = memory.l2_recalled_facts
    target = addressed_character(user_input,[n for f in facts for n in (f.knowers or [])]+[s.character_name for s in memory.l1_states])
    disclosure = bool(re.search(r"(?:^|[，。])我(?:正式|现在|决定)?(?:在群里|在群内|当众|向大家)(?:公布|公开|宣布)", user_input))
    if disclosure:
        target = None
    redactions=0
    dm_hidden=False
    history_messages: list[dict[str, str]] = []
    hist_tokens = 0
    for depth, t in enumerate(window_turns):
        role = "assistant" if t.role in {"assistant", "system_opening"} else "user"
        if t.id in keep_raw_ids:
            text = (t.raw_content or t.narrative_text).strip()
        else:
            text = (t.narrative_text or t.raw_content).strip()
        if role=="user":
            dm = re.search(r"(?:仅给|只给|单独给|只对|私信给)\s*([\w·‧]{1,16}?)(?:发私信|私信)",text)
            dm_hidden=bool(dm and target and dm[1].replace("‧","·")!=target.replace("‧","·")
                           and not re.search(r"群里|群内|群聊|公开|公告|同时|以及|和|[与、]",dm[1]))
            if dm_hidden and not re.search(r"群里|群内|群聊|公开|公告|同时",text):
                text="（其他人物单独私信，当前角色不在场）"
                redactions+=1
            else:
                dm_hidden=False
        elif dm_hidden:
            # Only mask the private exchange in the prompt copy. Keep independent public state.
            text="（私信回复，当前角色不可知）"+"".join(
                b for _,_,b in panels(text) if re.search(r"<summary\b[^>]*>[^<]*状态栏?\s*</summary>",b,re.I))
            dm_hidden=False
        if role=="assistant" and archive and t.id!=archive_id:
            for a,b,block in reversed(list(panels(text))):
                if is_memory(block) and plain(block) in archive:
                    text=text[:a]+text[b:]
        text = clean(text, 2 if role == "assistant" else 1, len(window_turns) - depth).strip()
        if not text:
            continue
        history_messages.append({"role": role, "content": text})
        hist_tokens += estimate_tokens(text)
    sections["history_window"] = hist_tokens

    # An author's archive is a rolling snapshot, not a sequence of new disclosures.
    visible = "\n".join(m["content"] for m in history_messages)
    carry = clip(archive,1600) if not redactions and archive and not all(b in visible for b in latest.values()) else ""
    first_index = getattr(window_turns[0],"turn_index",0) if window_turns else 0
    summaries = [m for m in memory.l4_summaries if getattr(m,"level","")!="auto" or
                 (not archive and m.end_turn_index < first_index)]
    # 2. Slow Memory (L4 summaries + L3 threads + Relations)
    slow_parts: list[str] = []
    if summaries:
        s_txt = "\n".join(
            f"[第{s.start_turn_index}-{s.end_turn_index}轮] {s.summary_text}"
            for s in summaries[-4:]
        )
        slow_parts.append(f"【剧情章节与场景摘要】\n{s_txt}")
    if memory.l3_threads:
        t_lines: list[str] = []
        for th in memory.l3_threads[:12]:
            hint = "（可在合适时机自然回收）" if th.status == "due" else ""
            t_lines.append(f"- [{th.kind}/{th.status}] {th.one_liner}{hint}")
        slow_parts.append("【开放伏笔账】\n" + "\n".join(t_lines))
    if memory.relations:
        r_txt = "\n".join(
            f"- {r.entity_a} ↔ {r.entity_b}：{r.stage}（称呼：{r.addressing}）{r.attitude_one_liner}"
            for r in memory.relations[:8]
        )
        slow_parts.append(f"【在场人物关系】\n{r_txt}")
    slow_memory = "\n\n".join(slow_parts)
    sections["slow_memory"] = estimate_tokens(slow_memory)

    # 4. Fast Dynamic Block (Keyword Worldbook + L2 Recalled Facts + L1 Latest State + Warnings + Preflight Memo)
    # UI scripts, style sheets and HTML attributes are not story mentions.
    recent = "\n".join(m["content"] for m in history_messages[-2:])
    recent = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", recent, flags=re.I|re.S)
    recent_context = user_input + "\n" + re.sub(r"<[^<>\n]+>", "", recent)
    triggered_wb = [
        w
        for w in legacy
        if w.is_enabled and not w.is_constant and any(k and k in recent_context for k in w.keywords)
    ]
    triggered_wb.sort(key=lambda w: w.priority)

    dynamic_parts: list[str] = []
    triggered_wb_titles = [w.title for w in triggered_wb[:8]]
    if triggered_wb:
        dynamic_parts.append(
            "【本轮触发世界书】\n" + "\n".join(f"- {w.title}: {w.content}" for w in triggered_wb[:8])
        )
    used = {a["id"] for a in wi.trace if a["reason"] not in {"budget", "outlet"}}
    triggered_wb_titles.extend(w.title for w in imported if str(w.id) in used)
    injected, filtered, lines = [], {}, []
    native = policy=="native_card_first"
    window_ids = {t.id for t in window_turns}
    if carry:
        dynamic_parts.append("【作者记忆区，沿用原有知情范围，不重复输出平台摘要】\n"+carry)
    for fact in facts:
        key = str(getattr(fact,"id",""))
        people = fact.knowers or ["public"]
        scoped = "public" not in people
        if scoped and target and target not in people:
            filtered[key]="other_audience"
        elif fact.text in archive or fact.text in slow_memory:
            filtered[key]="already_in_context"
        elif native and not scoped and fact.fact_type!="secret" and (
                fact.text in visible or getattr(fact,"source_turn_id",None) in window_ids):
            filtered[key]="recent_source"
        elif native and len(lines)>=5:
            filtered[key]="limit"
        else:
            lines.append(f"[知情者:{','.join(people)}] {fact.text}")
            injected.append(key)
    if lines:
        dynamic_parts.append("【已知范围，分别获知者不自动知道彼此知情】\n" + "\n".join(lines))
    # Adjacent turns already include the fresh prose. Do not wait for a second model.
    pending=[str(t.id) for t in window_turns[-4:] if t.role=="assistant" and
             (getattr(t,"inspector_json",None) or {}).get("extraction",{}).get("status") in ("pending","failed","retry","queue_unavailable")]
    if disclosure:
        dynamic_parts.append("玩家已声明披露。只公开本次指定内容，未披露的其他私信仍然保密。")
    if pending or target or lines:
        dynamic_parts.append("以最近实际发生的行动为准，假设或失败不改变状态。私聊仅收发双方可知，公开结论不公开来源。"
                             + (f"当前被问者为{target}，只按其亲历与获知内容作答。" if target else ""))
    if policy == "xingmeng_native" and memory.l1_states:
        st_lines = [
            f"- {s.character_name}: {json.dumps(s.slots_json, ensure_ascii=False)}"
            for s in memory.l1_states
        ]
        dynamic_parts.append("【当前角色状态快照 L1（最新覆盖）】\n" + "\n".join(st_lines))
    if prev_warnings:
        w_lines = [f"- 提醒：{w.get('message', '')}" for w in prev_warnings]
        dynamic_parts.append("【连续性自检提醒】\n" + "\n".join(w_lines))
    if check_rules:
        dynamic_parts.append("【本轮写作检查，不复述】\n" + "\n".join(check_rules))
    if preflight_memo:
        dynamic_parts.append(
            "【内部写作备忘（仅作约束，禁止复述）】\n" + json.dumps(preflight_memo, ensure_ascii=False)
        )
    if state and values not in static_prefix and not any(values in text for _, _, text in wi.depth):
        dynamic_parts.append("【当前分支变量，以本轮前的实际状态为准】\n" + values)
    if history_messages and worldbook_entries:
        dynamic_parts.append("遵循玩家已选开局和当前分支。世界书中的候选开场与示例不代表已发生。除非剧情明确切换，正文、状态与选项应延续同一视角、人物与场景。")
    if inline_instructions:
        dynamic_parts.append(inline_instructions)
    dynamic_block = "\n\n".join(dynamic_parts)
    if state:
        dynamic_block = macro.sub(value, dynamic_block)
    if card_context:
        prompt_input = "【当前玩家分支的卡内资料】\n" + card_context + "\n【本轮输入】\n" + prompt_input
    sections["dynamic_memory"] = estimate_tokens(dynamic_block)
    sections["user_input"] = estimate_tokens(prompt_input)

    messages: list[dict[str, str]] = [{"role": "system", "content": static_prefix}]
    if slow_memory:
        messages.append({"role": "system", "content": slow_memory})

    original_messages = {id(m) for m in history_messages}
    tail = world_info.insert_depth(history_messages, {"role":"user", "content":prompt_input}, wi.depth)
    if wi.depth:
        sections["worldbook_depth"] = sum(estimate_tokens(text) for _, _, text in wi.depth)
    if cache_strategy == "recall_first" and not wi.depth:
        if dynamic_block:
            messages.append({"role": "system", "content": dynamic_block})
        messages.extend(history_messages)
    else:
        # cost_first (default): keep history before per-turn dynamic block for maximum prefix cache hit
        # Preserve contiguous depth injections next to the user input.
        cut = len(history_messages)
        if wi.depth:
            while cut and id(history_messages[cut-1]) not in original_messages:
                cut -= 1
        messages.extend(history_messages[:cut])
        if dynamic_block:
            messages.append({"role":"system","content":dynamic_block})
        messages.extend(history_messages[cut:])

    messages.extend(tail)
    post = [str(m.config_json["post"]) for m in (prompt_mods or [])
            if getattr(m, "mod_type", None) == "preset" and isinstance(m.config_json, dict) and m.config_json.get("post")]
    if st.get("post"):
        post.insert(0, str(st["post"]))
    if post:
        body = world_info.static_macros("\n".join(post), card.title, player_name)
        body = expand(body)
        messages.append({"role": "system", "content": body})
        sections["post_history"] = estimate_tokens(body)

    total = sum(sections.values())
    cache_prefix = sections["static_prefix"] + sections["slow_memory"] + (
        sections["history_window"] if cache_strategy == "cost_first" and not wi.depth else 0
    )
    return ComposedPrompt(
        messages=messages,
        injected_ids=injected,
        memory_trace=dict(candidates=[str(getattr(f,"id","")) for f in facts],injected=injected,filtered=filtered,
                          masked_dm=redactions,author_archive=bool(archive),archive_carry=len(carry),pending=pending,target=target,
                          summaries=len(summaries[-4:]),window=len(window_turns),state_keys=len(state)),
        section_tokens=sections,
        total_tokens=total,
        cache_prefix_tokens=cache_prefix,
        triggered_worldbook_titles=triggered_wb_titles,
        memory_policy_applied=policy,
        worldbook_trace=wi.trace,
        wi_timers=wi.timers,
    )
