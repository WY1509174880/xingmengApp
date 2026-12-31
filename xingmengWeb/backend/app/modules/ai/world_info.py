"""Resolve imported World Info. Existing native and legacy rows keep their old path."""
from __future__ import annotations

import hashlib
import os
from functools import lru_cache
import re
import time
from dataclasses import dataclass, field

import regex

from app.modules.memory.parser import estimate_tokens


@lru_cache(maxsize=4)
def tokenizer(path):
    try:
        from tokenizers import Tokenizer
        model = Tokenizer.from_file(path)
        model.no_truncation()
        model.no_padding()
        return model
    except Exception:
        # Optional deployment asset; the portable estimator remains available.
        return None


def counter(model_key):
    path = os.environ.get("ST_DEEPSEEK_TOKENIZER", "")
    model = tokenizer(path) if path and model_key.lower().startswith("deepseek") else None
    if model is None:
        return estimate_tokens
    return lambda text: len(model.encode(text, add_special_tokens=False).ids)


def number(value, default=0):
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return default


@dataclass
class Selection:
    before: list = field(default_factory=list)
    after: list = field(default_factory=list)
    depth: list = field(default_factory=list)
    trace: list = field(default_factory=list)
    timers: dict = field(default_factory=dict)


def match(key, text, ext):
    if not isinstance(key, str) or not key:
        return False
    literal = re.fullmatch(r"/(.+)/([imsugy]*)", key, flags=re.S)
    if literal:
        flags = "".join(c for c in "ims" if c in literal[2])
        try:
            return bool(regex.search(("(?"+flags+")" if flags else "")+literal[1], text, timeout=.01))
        except (TimeoutError, regex.error, RecursionError, OverflowError):
            return False
    if not ext.get("case_sensitive"):
        key, text = key.casefold(), text.casefold()
    if ext.get("match_whole_words") not in (False, 0) and not re.search(r"\s", key):
        return bool(re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", text, flags=re.ASCII))
    return key in text


def hit(row, raw, text, ext):
    if row.is_constant:
        return True
    if not any(match(k, text, ext) for k in row.keywords or ()):
        return False
    secondary = raw.get("secondary_keys") or raw.get("keysecondary")
    if not raw.get("selective") or not isinstance(secondary, list) or not secondary:
        return True
    hits = [match(k, text, ext) for k in secondary]
    return {0: any(hits), 1: not all(hits), 2: not any(hits), 3: all(hits)}.get(
        number(ext.get("selectiveLogic")), False)


_STATIC = re.compile(r"\{\{//.{0,8192}?\}\}|\{\{(user|char)\}\}|<(user|char|bot)>", re.I | re.S)


def static_macros(text, character, player):
    """One pass: a name containing macro syntax stays literal."""
    def replace(m):
        key = m[1] or m[2]
        return "" if not key else player if key.lower() == "user" else character
    return _STATIC.sub(replace, text) if "{{" in text or "<" in text else text


def prompt_filter(mods):
    """Apply explicit send-side rules on a copy of history, never evaluate templates."""
    rules = []
    for mod in mods:
        cfg = getattr(mod, "config_json", None)
        if cfg is None:
            cfg = vars(mod)
        if (not isinstance(cfg, dict) or not isinstance(cfg.get("placement"), (list, tuple))
                or (cfg.get("scope") != "prompt" and not cfg.get("also_prompt")) or cfg.get("disabled")
                or getattr(mod, "mod_type", "regex") != "regex"):
            continue
        pattern = cfg.get("find_regex")
        if (not isinstance(pattern, str) or not 0 < len(pattern) <= 2048
                or re.search(r"\{\d{5,}|\{\d*,\d{5,}", pattern)):
            continue
        literal = re.fullmatch(r"/(.+)/([gimsu]*)", pattern, flags=re.S)
        expr, flags = literal.groups() if literal else (pattern, "")
        try:
            compiled = regex.compile(expr, sum(flag for key, flag in
                (("i", regex.I), ("m", regex.M), ("s", regex.S)) if key in flags))
        except (regex.error, RecursionError, OverflowError):
            continue
        rules.append((number(cfg.get("st_order")), compiled, cfg, 0 if "g" in flags else 1))
        if len(rules) >= 64:
            break
    rules.sort(key=lambda r: r[0])
    remaining = .08
    if not rules:
        return lambda text, placement, depth: text

    @lru_cache(maxsize=128)
    def clean(text, placement, depth):
        nonlocal remaining
        for _, compiled, cfg, limit in rules:
            if remaining <= 0:
                break
            if (placement not in (cfg.get("placement") or []) or depth < number(cfg.get("min_depth"))
                    or depth > number(cfg.get("max_depth"), 10**9)):
                continue
            start = time.monotonic()
            try:
                template = str(cfg.get("replace_string") or "")
                if not template:
                    text = compiled.sub("", text, count=limit, timeout=min(.01, remaining))
                else:
                    # ST uses JavaScript capture syntax. Bound substitutions per rule
                    # so empty matches cannot expand a tiny input without limit.
                    remaining_chars = max(len(text) * 3, 65536)
                    def replace(match):
                        nonlocal remaining_chars
                        def token(m):
                            name = m[0]
                            if name == "$$":
                                return "$"
                            if name == "$&" or name.lower() == "{{match}}":
                                return match[0]
                            if name.startswith("$<"):
                                return match.groupdict().get(name[2:-1], name) or ""
                            index = int(name[1:])
                            if 0 < index <= compiled.groups:
                                return match[index] or ""
                            if len(name) == 3 and 0 < int(name[1]) <= compiled.groups:
                                return (match[int(name[1])] or "") + name[2]
                            return name
                        if len(template) > remaining_chars:
                            raise OverflowError
                        # Bound intermediate capture expansion as well as the final result.
                        available = remaining_chars
                        def bounded_token(m):
                            nonlocal available
                            part = token(m)
                            available -= len(part)
                            if available < 0:
                                raise OverflowError
                            return part
                        value = re.sub(r"\$(?:[$&]|\d{1,2}|<\w+>)|\{\{match\}\}", bounded_token, template, flags=re.I)
                        remaining_chars -= len(value)
                        if remaining_chars < 0:
                            raise OverflowError
                        return value
                    text = compiled.sub(replace, text, count=limit, timeout=min(.02, remaining))
            except (TimeoutError, regex.error, RecursionError, OverflowError):
                pass
            remaining -= time.monotonic() - start
        return text
    return clean


def select(entries, turns, user_input, budget, expand, *, character="", player="User", count=estimate_tokens,
           clean=None, prefer_constant=False, constant_limit=None):
    result = Selection()
    current = len(turns) + 1
    # Only read the preceding generation on this exact branch path.
    for turn in reversed(turns):
        if turn.role == "assistant":
            result.timers = dict((turn.inspector_json or {}).get("wi_timers") or {})
            break
    seed = str(turns[-1].id if turns else "") + user_input

    def draw(key):
        return int.from_bytes(hashlib.sha256((seed + key).encode()).digest()[:8], "big") / 2**64

    history = []
    remaining = sorted(entries, key=lambda w: (-w.priority, w.st_options.get("index", 0)))
    def scan_depth(row):
        opts = row.st_options
        ext = opts["fields"].get("extensions")
        depth = ext.get("scan_depth") if isinstance(ext, dict) else None
        return max(0, min(1000, number(depth, number(opts.get("scan_depth"), 2))))
    max_scan = max((scan_depth(w) for w in remaining), default=0)
    history.append(player + ": " + user_input)
    for depth, t in enumerate(reversed(turns[-max_scan:]) if max_scan else (), 1):
        if depth >= max_scan:
            break
        raw_text = t.raw_content or t.narrative_text or ""
        if clean:
            raw_text = clean(raw_text, 1 if t.role == "user" else 2, depth)
        text = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", raw_text,
                      flags=re.S | re.I)
        name = player if t.role == "user" else character
        history.append(name + ": " + re.sub(r"<[^<>\n]+>", "", text))
    cache = {}
    groups = set()
    extra = ""
    inserted = []
    spent = 0
    overflow = False
    for step in range(8):
        candidates = []
        pending = []
        for row in remaining:
            options = row.st_options
            raw = options["fields"]
            ext = raw.get("extensions")
            if not isinstance(ext, dict):
                ext = {}
            key = str(row.id)
            start = result.timers.get(key)
            sticky = max(0, number(ext.get("sticky")))
            cooldown = max(0, number(ext.get("cooldown")))
            age = current - start if start is not None else None
            locked = age is not None and 0 < age <= sticky
            if not locked:
                if age is not None and 0 < age <= sticky + cooldown:
                    continue
                if current < number(ext.get("delay")):
                    continue
                if step and (options.get("recursive") is False or ext.get("exclude_recursion")):
                    continue
                scan = scan_depth(row)
                if scan not in cache:
                    cache[scan] = "\n\x01".join(history[:scan])
                if step < number(ext.get("delay_until_recursion")) or not hit(row, raw, cache[scan] + extra, ext):
                    pending.append(row)
                    continue
                if ext.get("useProbability", True) and draw(key)*100 >= number(ext.get("probability"), 100):
                    continue
            names = {s.strip() for s in str(ext.get("group") or "").split(",") if s.strip()}
            weight = max(1, number(ext.get("group_weight"), 100))
            score = (locked, bool(ext.get("group_override")),
                     row.priority if ext.get("group_override") else draw("group"+key)**(1/weight))
            candidates.append((score, row, raw, ext, names, locked))
        selected = []
        for _, row, raw, ext, names, locked in sorted(candidates, key=lambda c: c[0], reverse=True):
            if names & groups:
                continue
            groups.update(names)
            selected.append((row, raw, ext, locked))
        additions = []
        for row, raw, ext, locked in sorted(selected, key=lambda c: (
                not c[3], prefer_constant and not c[0].is_constant, -c[0].priority, c[0].st_options["index"])):
            pos = number(ext.get("position"), 0 if raw.get("position") == "before_char" else 1)
            depth = max(0, number(ext.get("depth"), 4))
            role = {0:"system", 1:"user", 2:"assistant"}.get(number(ext.get("role")), "system")
            # Resolve the author's trigger graph before expanding *live* state.
            # Contents of an inventory must not recursively unlock other entries.
            source = static_macros(row.content, character, player)
            always = constant_limit is not None and row.is_constant
            exempt = ext.get("ignoreBudget", ext.get("ignore_budget"))
            cost = count(source + "\n") if always or not overflow or exempt else 0
            reason = "sticky" if locked else "constant" if row.is_constant else "recursive" if step else "key"
            if pos == 7:
                reason = "outlet"
            elif always and not exempt:
                # Do not let one oversized entry suppress every later template.
                if spent + cost > constant_limit:
                    reason = "budget"
            elif (overflow or spent + cost >= budget) and not exempt:
                overflow = True
                reason = "budget"
            result.trace.append(dict(id=str(row.id), uid=raw.get("id"), position=pos,
                                     depth=depth, role=role, reason=reason))
            if reason in ("budget", "outlet"):
                continue
            spent += cost
            if not locked and (number(ext.get("sticky")) or number(ext.get("cooldown"))):
                result.timers[str(row.id)] = current
            inserted.append((row.priority, pos, depth, role, source))
            if not ext.get("prevent_recursion"):
                additions.append(source)
        if overflow or not additions or not pending:
            break
        extra += "\n" + "\n".join(additions)
        remaining = pending
    # Higher insertion orders are selected first, then placed closer to the end.
    for _, pos, depth, role, source in reversed(sorted(inserted, key=lambda item: -item[0])):
        text = expand(source)
        if pos == 4:
            result.depth.append((depth, role, text))
        elif pos in (0, 2, 5):
            result.before.append(text)
        else:
            result.after.append(text)
    return result


def insert_depth(history, current_input, items):
    # Depth counts chat messages, never other injected entries or system preambles.
    slots = {}
    for depth, role, content in items:
        slots.setdefault(max(0, len(history) + 1 - depth), []).append({"role": role, "content": content})
    tail = slots.pop(len(history) + 1, [])
    for i in range(len(history), -1, -1):
        history[i:i] = slots.get(i, [])
    return [current_input, *tail]
