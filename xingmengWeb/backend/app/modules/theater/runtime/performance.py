"""Project a director reply onto the stage without correcting the story.

Keep the exact completion backstage. Only copy the stage's display fields, never
arbitrary JSON (in particular, no private notes, hidden state or playback cursors).
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from math import isfinite

from pydantic_core import from_json


def _text(value, default=""):
    return value.replace("\0", "") if isinstance(value, str) else default


def _rows(value):
    return value if isinstance(value, list) else []


def _fields(obj, keys, defaults=None):
    defaults = defaults or {}
    return {key: _text(obj.get(key), defaults.get(key, "")) for key in keys.split()}


def _handles(values, kind):
    """Short, unique UI handles for the request DTO, not a cast or inventory rule."""
    used = set()
    for index, row in enumerate(values):
        key = _text(row.get("id"))
        if not key.strip() or len(key) > 64 or key in used:
            key = f"{kind}-{index}"
            while key in used:
                key += "_"
        used.add(key)
        yield key, row


def _choices(value):
    """Keep labels verbatim. Give ambiguous or very long button ids usable handles."""
    options = []
    for option in _rows(value):
        if isinstance(option, dict):
            key, label = option.get("id"), option.get("label", option.get("text"))
        elif isinstance(option, list) and len(option) >= 2:
            key, label = option[:2]
        else:
            key, label = None, option
        if _text(label).strip():
            options.append({"id": key, "label": _text(label)})
    return [[key, row["label"]] for key, row in _handles(options, "choice")]


def _options(data, key, previous):
    rows = data.get(key)
    if not isinstance(rows, list):
        rows = previous.get(key, [])
    return [row for row in rows if isinstance(row, dict)]


def _people(data, previous, book):
    cast = {p["id"]: p for p in book["cast"]}
    cast.update({p["id"]: p for p in previous["people"]})
    people = []
    for ident, row in _handles(_options(data, "people", previous), "actor"):
        default = cast.get(ident, {})
        p = _fields(row, "name en role image location outfit mood", default)
        p["id"] = ident
        p["name"] = p["name"] or ident
        p["notes"] = [note for note in _rows(row.get("notes", default.get("notes"))) if isinstance(note, str)]
        people.append(p)
    return people


def _items(data, previous, book):
    icons = {k: v[1] for k, v in book["items"].items()}
    icons.update({b["id"]: b["icon"] for b in previous["bag"]})
    items = []
    for ident, row in _handles(_options(data, "bag", previous), "item"):
        item = _fields(row, "name icon desc status owner")
        item["id"] = ident
        item["name"] = item["name"] or ident
        item["icon"] = item["icon"] or icons.get(item["id"], "star")
        item["actions"] = _choices(row.get("actions"))
        items.append(item)
    return items


def _coordinate(value):
    return float(value) if type(value) in (float, int) and 0 <= value <= 1 and isfinite(value) else 0.5


def _spots(data, book, episode, bag):
    if isinstance(data.get("spots"), list):
        return [
            dict(
                id=key,
                name=_text(p.get("name")) or key,
                x=_coordinate(p.get("x")),
                y=_coordinate(p.get("y")),
                found=p.get("found") is True,
            )
            for key, p in _handles(_options(data, "spots", {}), "spot")
        ]
    known = {b["id"] for b in bag}
    points = book["points"][episode] if 0 < episode < len(book["points"]) else []
    return [dict(id=k, x=x, y=y, name=name, found=k in known) for k, x, y, name in points]


# A provider can add prose or Markdown fences around a complete frame.
# Match a JSON container, not a direction such as "[林栀的语音]".
_ENVELOPE = re.compile(r'\{\s*(?=["}])|\[\s*(?=[{"\]])')


def _read(raw):
    start = _ENVELOPE.search(raw)
    if not start:
        # Narrative without an envelope is playable as-is. Never print a
        # damaged JSON object (and possibly its backstage fields) as prose.
        if re.search(r"(?m)^\s*\{|[{\s]['\"]?private['\"]?\s*:", raw):
            return {}
        return {"words": raw}
    try:
        data, _ = json.JSONDecoder().raw_decode(raw, start.start())
    except json.JSONDecodeError:
        # Recover completed fields if the wrapper is broken after the last shot.
        data = from_json(raw[start.start() :], allow_partial=True)
        if isinstance(data, dict):
            # A cut-off memo cannot replace the previous one.
            data.pop("private", None)
    return data if isinstance(data, dict) else {"beats": data}


def _line(value, visual):
    if isinstance(value, str):
        value = {"words": value}
    if not isinstance(value, dict):
        return None
    for field in ("words", "text", "dialogue", "line", "narrative"):
        words = _text(value.get(field))
        if words.strip():
            who = _text(value.get("who")) or _text(value.get("speaker")) or "旁白"
            return dict(who=who, words=words, visual=_text(value.get("visual")) or visual)
    return None


def _shots(data, previous):
    base = previous["scene"]
    scene = data.get("scene")
    scene = scene if isinstance(scene, dict) else {}
    view = _fields(scene, "title id face time place route", base)
    number = scene.get("episode")
    view["episode"] = number if type(number) is int and 0 < number <= 2**31 - 1 else base["episode"]
    visual = _text(scene.get("visual")) or base["visual"]
    shots = data.get("beats")
    if not isinstance(shots, list):
        shots = [shots]
    beats = [line for shot in shots if (line := _line(shot, visual))]
    last = _line(scene, visual) or _line(data, visual)
    if last and (not beats or any(last[k] != beats[-1][k] for k in ("words", "who"))):
        beats.append(last)
    # A silent panel or an action-only turn is valid. The browser supplies a
    # presentation fallback, never fictitious dialogue for the next prompt.
    view.update(beats[-1] if beats else dict(who="", words="", visual=visual))
    return view, beats


def read_performance(raw, book, previous):
    try:
        data = _read(raw)
    except (ValueError, RecursionError):
        # Unreadable metadata is not a story veto. Preserve the raw response
        # and allow the player to continue or replay from the same parent.
        data = {}
    scene, beats = _shots(data, previous)
    bag = _items(data, previous, book)
    # Missing panels in a text-only response can inherit the display. An explicit
    # empty list or a new snapshot belongs to the director, never merge old facts into it.
    private = data.get("private", previous.get("private"))
    if isinstance(private, str):
        private = {"summary": _text(private)}
    return dict(
        _generation=raw,
        turn=previous["turn"] + 1,
        scene=scene,
        beats=beats,
        people=_people(data, previous, book),
        edges=[_fields(e, "a b label why") for e in _options(data, "edges", previous)],
        bag=bag,
        spots=_spots(data, book, scene["episode"], bag),
        canExplore=data.get("canExplore") is True,
        ending=data.get("ending") is True,
        actions=_choices(data.get("actions")),
        private=deepcopy(private) if isinstance(private, dict) else {},
    )
