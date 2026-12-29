"""Replay declarative ST variable updates. Never execute card or model code on the host."""

import ast
import json
import math
import re
from copy import deepcopy
from decimal import Decimal

import yaml
from sqlalchemy import select

from app.db.models import StoryTurn, WorldbookEntry

INIT = re.compile(r"init[_ -]?var(?:iables?)?|变量初始化|初始变量", re.I)
BLOCK = re.compile(r"<(UpdateVariable|JSON_?Patch|init_?var|VariableInsert|VariableEdit|VariableDelete)\b[^>]*>(.*?)</\1\s*>", re.I | re.S)
CALL = re.compile(r"_\.(set|add|insert|remove|delete|assign|push)\s*\(", re.I)
BAD = {"__proto__", "constructor", "prototype"}


def _check(x, depth=0):
    if depth > 48:
        raise ValueError
    if isinstance(x, dict):
        for k, v in x.items():
            if not isinstance(k, str) or k in BAD:
                raise ValueError
            _check(v, depth + 1)
    elif isinstance(x, list):
        for v in x:
            _check(v, depth + 1)
    elif (
        not isinstance(x, (str, int, float, bool, type(None)))
        or isinstance(x, float)
        and not math.isfinite(x)
    ):
        raise ValueError


def _payload(text):
    text = re.sub(r"^"+chr(96)+r"{3}(?:json|yaml|yml)?\s*|\s*"+chr(96)+r"{3}$", "", text.strip(), flags=re.I)
    try:
        try:
            obj = json.loads(text)
        except ValueError:
            if any(isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(text)):
                return None
            obj = yaml.safe_load(text)
        _check(obj)
        return obj
    except (ValueError, TypeError, RecursionError, yaml.YAMLError):
        return None


def initial(entries):
    state = {}
    for entry in entries:
        if INIT.search(entry.title or ""):
            obj = _payload(entry.content)
            if isinstance(obj, dict) and isinstance(obj.get("stat_data", obj), dict):
                state.update(obj.get("stat_data", obj))
    return state


def _merge(target, changes, delete=False):
    for key, val in changes.items():
        if isinstance(val, dict) and val and isinstance(target.get(key), dict):
            _merge(target[key], val, delete)
        elif delete:
            target.pop(key, None)
        else:
            target[key] = val


class _Literals(ast.NodeTransformer):
    def visit_Name(self, node):
        return ast.Constant(json.loads(node.id)) if node.id in ("true", "false", "null") else node


def patch_warning(raw):
    """Expose malformed structured patches without guessing missing balances or paths."""
    starts = re.findall(r"<JSON_?Patch\b[^>]*>", raw, re.I)
    bodies = re.findall(r"<JSON_?Patch\b[^>]*>(.*?)</JSON_?Patch\s*>", raw, re.I | re.S)
    if len(starts) != len(bodies) or any(not isinstance(_payload(b), list) for b in bodies):
        return [{"code":"ST_INVALID_PATCH", "message":"变量补丁格式不完整，未应用损坏的补丁。请检查原回复或重写。"}]
    return []


def operations(raw):
    for block in BLOCK.finditer(raw):
        body = block[2]
        tag = block[1].lower().replace("_", "")
        if tag == "updatevariable" and re.search(r"<(?:init_?var|json_?patch|variable(?:insert|edit|delete))\b",body,re.I):
            yield from operations(body)
            continue
        if tag in ("variableinsert","variableedit","variabledelete","initvar"):
            obj = _payload(body)
            if isinstance(obj, dict):
                obj = obj.get("stat_data",obj)
                if isinstance(obj, dict):
                    yield tag, "", [obj]
            continue
        if tag == "jsonpatch" or body.strip().startswith("["):
            payload = _payload(body)
            if isinstance(payload, list):
                for item in payload:
                    if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("op"),str):
                        op = item["op"].lower()
                        if op in ("add","replace","insert","set","remove","delete","delta") and ("value" in item or op in ("remove","delete")):
                            yield op, item["path"], [item.get("value")]
            continue
        pos = 0
        while match := CALL.search(body, pos):
            start = pos = match.end()
            quote = ""
            while pos < len(body):
                ch = body[pos]
                pos += 1
                if ch == "\\":
                    pos += 1
                elif quote:
                    if quote == ch:
                        quote = ""
                elif ch in "'\"":
                    quote = ch
                elif ch == ")":
                    try:
                        # Parse literals only, including mixed single quotes and JS booleans.
                        tree = ast.parse("[" + body[start : pos - 1] + "]", mode="eval")
                        args = ast.literal_eval(_Literals().visit(tree))
                        if args and isinstance(args[0], str):
                            yield match[1].lower(), args[0], args[1:]
                    except (ValueError, SyntaxError, TypeError, RecursionError, OverflowError):
                        pass
                    break


def update(state, raw):
    for op, path, args in operations(raw):
        if op in ("variableinsert", "variableedit", "variabledelete", "initvar"):
            _merge(state, args[0], op == "variabledelete")
            continue
        pointer = path.startswith("/")
        if pointer and op == "insert":
            op = "add"
        parts = (
            [x.replace("~1", "/").replace("~0", "~") for x in path[1:].split("/")]
            if pointer
            else re.sub(r"""\[['"]?([^'"\]]+)['"]?\]""", r".\1", path).split(".")
        )
        if parts == ["stat_data"] and op in ("set", "replace", "add") and args and isinstance(args[-1],dict):
            state.clear()
            state.update(args[-1])
            continue
        if parts[0] == "stat_data":
            parts.pop(0)
        if not parts or len(parts) > 40 or any(not p or p in BAD for p in parts):
            continue
        try:
            _check(args)
            parent = state
            for key in parts[:-1]:
                parent = parent[int(key)] if isinstance(parent, list) else parent.setdefault(key, {})
            key = parts[-1]
            if isinstance(parent, list):
                key = len(parent) if key == "-" else int(key)
                if key < 0:
                    continue
            if op in ("remove", "delete"):
                if args and not pointer:
                    target = parent[key]
                    if isinstance(target, list) and not isinstance(args[0], int):
                        target.remove(args[0])
                    else:
                        target.pop(args[0])
                else:
                    parent.pop(key)
            elif op in ("push", "insert", "assign"):
                if isinstance(parent, dict) and key not in parent:
                    parent[key] = {} if len(args) > 1 else []
                target = parent[key]
                if isinstance(target, list):
                    if len(args) > 1:
                        target.insert(int(args[0]), args[-1])
                    else:
                        target.append(args[-1])
                elif len(args) > 1 and str(args[0]) not in BAD:
                    target[str(args[0])] = args[-1]
                elif isinstance(args[-1], dict):
                    target.update(args[-1])
            elif op in ("add", "delta") and (not pointer or op == "delta"):
                old = parent[key] if isinstance(parent, list) or key in parent else 0
                if not isinstance(old, (int, float)) or not isinstance(args[-1], (int, float)):
                    continue
                value = old + args[-1]
                if isinstance(value, float) and not isinstance(old, bool) and not isinstance(args[-1], bool):
                    value = float(Decimal(str(old)) + Decimal(str(args[-1])))
                _check(value)
                parent[key] = value
            elif op in ("add", "set", "replace"):
                if isinstance(parent, list) and (op == "add" or key == len(parent)):
                    parent.insert(key, args[-1])
                else:
                    parent[key] = args[-1]
        except (IndexError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
            continue
    return state


TABLE = re.compile(r"<tableEdit\b[^>]*>(.*?)</tableEdit\s*>", re.I | re.S)
ROW = re.compile(r"^\s*(insertRow|updateRow|deleteRow)\s*\((.*?)\)\s*;?\s*(?://.*)?$", re.M)


def update_tables(tables, raw):
    for block in TABLE.finditer(raw):
        for row in ROW.finditer(block[1]):
            try:
                args = ast.literal_eval(_Literals().visit(ast.parse("[" + row[2] + "]", mode="eval")))
                key = str(int(args[0]))
                rows = tables.setdefault(key, [])
                if row[1] == "deleteRow":
                    if 0 <= int(args[1]) < len(rows):
                        rows.pop(int(args[1]))
                    continue
                cells = args[-1]
                changes = {str(int(k)): v for k, v in cells.items()}
                _check(changes)
                if row[1] == "insertRow":
                    rows.append(changes)
                elif 0 <= int(args[1]) < len(rows):
                    rows[int(args[1])].update(changes)
            except (
                AttributeError,
                ValueError,
                TypeError,
                IndexError,
                RecursionError,
                SyntaxError,
                OverflowError,
            ):
                continue
    return tables


def replay(state, turn):
    if getattr(turn, "role", None) != "user":
        update(state, turn.raw_content or "")
    override = ((getattr(turn, "inspector_json", None) or {}).get("st", {}).get("data") or {}).get("stat_data")
    if isinstance(override, dict):
        state.clear()
        state.update(deepcopy(override))


async def snapshots(db, session, earlier, page):
    # Only fetch update-bearing messages on the selected ancestor path, never another fork.
    entries = (
        await db.scalars(
            select(WorldbookEntry)
            .where(
                WorldbookEntry.card_id == session.card_id,
                WorldbookEntry.title.ilike("%init%") | WorldbookEntry.title.contains("变量"),
            )
            .order_by(WorldbookEntry.priority)
        )
    ).all()
    state = initial(w for w in entries if str(w.id) not in (session.disabled_worldbook_ids or []))
    tables = {}
    for offset in range(0, len(earlier), 500):
        ids = earlier[offset : offset + 500]
        previous = {t.id:t for t in (
            (
                await db.execute(
                    select(StoryTurn.id, StoryTurn.raw_content, StoryTurn.inspector_json, StoryTurn.role).where(
                        StoryTurn.session_id == session.id,
                        StoryTurn.id.in_(ids),
                        StoryTurn.inspector_json["st"]["data"]["stat_data"].as_string().is_not(None)
                        | StoryTurn.raw_content.ilike("%<UpdateVariable%")
                        | StoryTurn.raw_content.ilike("%<JSONPatch%")
                        | StoryTurn.raw_content.ilike("%<json_patch%")
                        | StoryTurn.raw_content.ilike("%<Variable%")
                        | StoryTurn.raw_content.ilike("%<init%")
                        | StoryTurn.raw_content.ilike("%<tableEdit%"),
                    )
                )
            ).all()
        )}
        for key in ids:
            if key in previous:
                replay(state, previous[key])
                if previous[key].role != "user":
                    update_tables(tables, previous[key].raw_content)
    result = {}
    for turn in page:
        replay(state, turn)
        if turn.role != "user":
            update_tables(tables, turn.raw_content)
        if state or tables or (turn.inspector_json or {}).get("st", {}).get("data"):
            result[turn.id] = {"stat_data": deepcopy(state), "card_tables": deepcopy(tables)}
    return result
