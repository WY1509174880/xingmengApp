"""Offline regression fixture for the retired evidence ledger."""

from __future__ import annotations

from copy import deepcopy
from typing import Literal

from pydantic import Field, ValidationError

from app.modules.theater.runtime.protocol import public_frame

from . import snapshot
from .protocol import Code, Record, Short, Text, validate

CONDITIONS = {
    "intact": "完好",
    "used": "已使用",
    "torn": "撕毁",
    "damaged": "损坏",
    "lost": "遗失",
    "repaired": "已修复",
    "altered": "有改动",
}


class Event(Record):
    at: int = Field(ge=0, le=6)
    kind: Literal[
        "enter",
        "exit",
        "secret",
        "share",
        "object",
        "belief",
        "correct",
        "promise",
        "cancel",
        "repair",
        "observe",
    ]
    by: Code
    to: list[Code] = Field(default_factory=list, max_length=24)
    via: Literal["local", "dm", "phone"]
    ref: Code | None = None
    value: Text | None = None


class RecordSheet(Record):
    present: list[Code] = Field(max_length=24)
    refs: dict[Code, list[Code]]
    objects: dict[Code, list[Short]]
    events: list[Event] = Field(max_length=20)


def require(test, code):
    if not test:
        raise ValueError(code)


def initial(book, frame):
    original = frame.get("original", {})
    bag = {b["id"] for b in frame["bag"]}
    objects = {}
    for group, parts in book.get("protected_items", {}).items():
        if group in bag:
            for p in parts:
                owner = original.get("ticket_owners", {}).get(p["id"], p["owner"])
                objects[p["id"]] = [
                    owner,
                    original.get("ticket_status", {}).get(p["id"], p.get("state", "intact")),
                ]
    readers = {}
    for key, spec in book.get("reveal", {}).items():
        if key in bag and (key in original.get("read", []) or (original.get("used") and spec.get("show_to"))):
            readers[key] = list(spec.get("readers", ["me"]))
            if original.get("used"):
                readers[key] = sorted(set(readers[key]) | set(spec.get("show_to", [])))
    return dict(
        version=2,
        present=list(original.get("present", book["initial_present"])),
        remote=[],
        objects=objects,
        readers=readers,
        refs={p["id"]: [] for p in book["cast"]},
        evidence={},
        events=[],
    )


def unlock(book, action, previous):
    """Only a validated button may request unrevealed author text."""
    if action.get("kind") == "item":
        key = action.get("item_id")
    elif action.get("kind") == "action":
        key = action.get("id")
    else:
        return {}
    spec = book.get("reveal", {}).get(key)
    if not spec or key not in {b["id"] for b in previous["bag"]}:
        return {}
    if action["kind"] == "item" and action.get("id") not in spec.get("actions", []):
        return {}
    if action["kind"] == "action" and not spec.get("show_to"):
        return {}
    readers = set(spec.get("readers", ["me"]))
    if action.get("id") == "show" or action["kind"] == "action":
        readers.update(spec.get("show_to", []))
    return {key: sorted(readers)}


def wire(state):
    return {**{k: deepcopy(state[k]) for k in ("present", "refs", "objects")}, "events": []}


def _has(obj, token):
    if isinstance(obj, str):
        return token in obj
    if isinstance(obj, dict):
        return any(_has(v, token) for v in obj.values())
    return isinstance(obj, list) and any(_has(v, token) for v in obj)


def _guard_text(frame, text, known, cast):
    """No semantic matching. Keep a first readable beat for each actor."""
    names = {p["name"]: p["id"] for p in cast}
    if "me" not in known:
        require(not _has(public_frame(frame), text), "secret.viewer")
    for p in frame["people"]:
        if p["id"] not in known:
            require(not _has([p, frame["private"]["knowledge"][p["id"]]], text), "secret.actor")
    for i, beat in enumerate(frame["beats"], 1):
        if text not in beat["words"]:
            continue
        who = names.get(beat["who"], beat["who"])
        if who == "旁白":
            who = "me"
        require(known.get(who, 999) <= i and known.get("me", 999) <= i, "secret.beat")
    if set(known) != set(names.values()):
        require(
            not _has(
                [
                    frame["actions"],
                    frame["edges"],
                    frame["spots"],
                    {k: v for k, v in frame["scene"].items() if k != "words"},
                ],
                text,
            ),
            "secret.public",
        )
        require(not _has(frame["bag"], text), "secret.bag")


def _authors(book, state, frame, previous, action):
    for key, readers in unlock(book, action, previous).items():
        state["readers"][key] = sorted(set(state["readers"].get(key, [])) | set(readers))
    for key, spec in book.get("reveal", {}).items():
        token = spec["text"]
        if key not in state["readers"]:
            require(not _has([frame, state["events"]], token), "author.locked")
            item = next((i for i in frame["bag"] if i["id"] == key), None)
            if item and spec.get("read"):
                read = spec["read"]
                item["actions"] = [read] + [p for p in item["actions"] if p[0] != read[0]][:1]
        else:
            item = next(i for i in frame["bag"] if i["id"] == key)
            # The authored inscription is immutable, displayed only on its original.
            item["desc"] = book["items"][key][2] + spec.get("prefix", "") + "「" + token + "」。"
            probe = {**frame, "bag": [b if b["id"] != key else {**b, "desc": ""} for b in frame["bag"]]}
            _guard_text(probe, token, dict.fromkeys(state["readers"][key], 0), book["cast"])
    known = {b["id"] for b in previous["bag"]}
    for ident, terms in book.get("locked_terms", {}).items():
        if ident not in known and not (action.get("kind") == "spot" and action.get("id") == ident):
            require(not any(_has([frame, state["events"]], word) for word in terms), "author.spoiler")
    for episode in book["points"]:
        for ident, *_ in episode:
            if ident not in known and not (action.get("kind") == "spot" and action["id"] == ident):
                require(all(i["id"] != ident for i in frame["bag"]), "author.undiscovered")


def _objects(book, old, state, frame, changes):
    names = {p["id"]: p["name"] for p in frame["people"]}
    bag = {b["id"]: b for b in frame["bag"]}
    expected = deepcopy(old["objects"])
    for group, parts in book.get("protected_items", {}).items():
        if group not in bag:
            continue
        for part in parts:
            expected.setdefault(part["id"], [part["owner"], part.get("state", "intact")])
    require(expected.keys() == state["objects"].keys(), "object.ids")
    require(changes.keys() <= expected.keys(), "object.ref")
    for key, status in state["objects"].items():
        require(len(status) == 2 and status[0] in names and status[1] in CONDITIONS, "object.state")
        if status != expected[key]:
            require(key in changes, "object.cause")
            if expected[key][1] in {"torn", "damaged", "used", "lost", "altered"} and status[1] == "intact":
                raise ValueError("object.resurrection")
            if status[1] == "repaired" and expected[key][1] != "repaired":
                require(
                    changes[key].kind == "repair" and expected[key][1] in {"torn", "damaged"}, "object.repair"
                )
        if key in changes:
            require(changes[key].value == status[1], "object.mismatch")
    for group, parts in book.get("protected_items", {}).items():
        if group not in bag:
            continue
        item = bag[group]
        details, owners = [], []
        for part in parts:
            code = part["id"]
            owner, condition = state["objects"][code]
            details.append(f"{code} · {names[owner]} · {CONDITIONS[condition]}")
            if owner not in owners:
                owners.append(owner)
        prefix = book["items"][group][2].split("\n", 1)[0]
        item.update(
            name=book["items"][group][0],
            desc="\n".join([prefix, *details]),
            status=" / ".join(dict.fromkeys(CONDITIONS[state["objects"][p["id"]][1]] for p in parts)),
            owner="、".join(names[k] for k in owners),
        )


def check(frame, sheet, previous, action, book, node):
    """Run against a detached candidate. Nothing is written until every check passes."""
    try:
        sheet = RecordSheet.model_validate(sheet)
    except ValidationError:
        raise ValueError("record.shape") from None
    anchor = frame["private"]["anchor"]
    require(
        anchor == "free" or book.get("nodes", {}).get(anchor, {}).get("episode") == frame["scene"]["episode"],
        "private.anchor",
    )
    old = previous["_stage"]
    state = deepcopy(old)
    cast = set(old["refs"])
    require(sheet.refs.keys() == cast, "refs.cast")
    for who, ids in sheet.refs.items():
        require(sorted(ids) == sorted(old["refs"][who]), "refs.changed")
    present = set(old["present"])
    remote = set()
    changes = {}
    seen = set()
    known = {}
    for who, ids in old["refs"].items():
        for key in ids:
            fact = old["evidence"][key]
            if fact["kind"] in ("secret", "share"):
                known.setdefault(fact["value"], {})[who] = 0
    names = {p["name"]: p["id"] for p in book["cast"]}
    last = 0
    state["events"] = []
    presences = {0: set(present)}
    for beat in frame["beats"]:
        require(beat["who"] in {*names, *cast, "旁白"}, "beat.speaker")
    for n, ev in enumerate(sheet.events):
        require(last <= ev.at <= len(frame["beats"]), "event.order")
        last = ev.at
        recipients = set(ev.to)
        require(len(recipients) == len(ev.to) and recipients <= cast and ev.by in cast, "event.cast")
        signature = (
            ev.kind,
            ev.by,
            tuple(sorted(recipients)),
            ev.value,
            ev.ref,
            ev.at if ev.kind in ("enter", "exit", "observe") else None,
        )
        require(signature not in seen, "event.duplicate")
        seen.add(signature)
        row = ev.model_dump(exclude_none=True)
        state["events"].append(row)
        if ev.kind in ("enter", "exit"):
            require(ev.via == "local" and ((ev.by in present) == (ev.kind == "exit")), "event.presence")
            present.symmetric_difference_update({ev.by})
            presences[ev.at] = set(present)
            require(recipients <= present | {ev.by}, "event.witness")
            continue
        require("to" in ev.model_fields_set, "event.recipient")
        audience = recipients | {ev.by}
        if ev.via == "local":
            require(audience <= present, "event.absent")
        else:
            remote.update(audience - present)
        source = action["text"] if ev.at == 0 else frame["beats"][ev.at - 1]["words"]
        require(bool(source), "event.source")
        if ev.kind in ("object", "repair"):
            require(ev.via == "local" and ev.ref, "object.source")
            require(ev.ref in sheet.objects and len(sheet.objects[ev.ref]) == 2, "object.ref")
            holder = sheet.objects[ev.ref][0]
            old_owner = old["objects"].get(ev.ref, [ev.by])[0]
            # 'to' denotes the new holder or witnesses. The previous owner need not be
            # a witness, but must be reachable. A remote actor cannot hand over a prop.
            require(old_owner in present and holder in present, "object.absent")
            require(ev.by in {holder, old_owner} and holder in audience, "object.transfer")
            require(ev.ref not in changes or (changes[ev.ref].at < ev.at), "object.order")
            prior_status = (
                changes[ev.ref].value
                if ev.ref in changes
                else old["objects"].get(ev.ref, [ev.by, "intact"])[1]
            )
            if prior_status in {"damaged", "torn"}:
                require(
                    ev.value in {"damaged", "torn", "lost"}
                    or (ev.value == "repaired" and ev.kind == "repair"),
                    "object.repair",
                )
            if prior_status == "used":
                require(ev.value != "intact", "object.resurrection")
            changes[ev.ref] = ev
            continue
        if ev.kind == "observe":
            continue
        require(ev.value and ev.value in source, "event.quote")
        if ev.kind in ("correct", "cancel"):
            require(ev.ref in old["refs"][ev.by], "event.authority")
        if ev.kind in ("secret", "share"):
            speaker = frame["beats"][ev.at - 1]["who"] if ev.at else "me"
            if speaker != "旁白":
                require(names.get(speaker, speaker) == ev.by, "event.speaker")
            if ev.kind == "secret":
                require(ev.value not in known, "secret.existing")
        if ev.kind == "share":
            base = state["evidence"].get(ev.ref)
            require(
                base
                and base["kind"] in ("secret", "share")
                and base["value"] == ev.value
                and ev.ref in state["refs"][ev.by],
                "share.authority",
            )
        elif ev.kind in ("correct", "cancel"):
            base = state["evidence"].get(ev.ref)
            require(base and ev.ref in state["refs"][ev.by], "event.authority")
            require(
                (ev.kind, base["kind"])
                in {("correct", "belief"), ("correct", "correct"), ("cancel", "promise")},
                "event.cause",
            )
            for who in audience if ev.kind == "cancel" else [ev.by]:
                if ev.ref in state["refs"][who]:
                    state["refs"][who].remove(ev.ref)
        else:
            require(ev.ref is None, "event.ref")
        if ev.kind in ("secret", "share"):
            require(recipients and recipients != {ev.by}, "secret.recipient")
            for who in audience:
                known.setdefault(ev.value, {}).setdefault(who, ev.at)
        for token, permitted in known.items():
            if token in ev.value:
                require(all(permitted.get(w, 999) <= ev.at for w in audience), "secret.evidence")
        evidence_id = "e" + str(node).replace("-", "")[:12] + "_" + str(n)
        require(evidence_id not in state["evidence"], "event.collision")
        # Authoritative source text is never regenerated. Old nodes remain immutable on correction.
        state["evidence"][evidence_id] = dict(
            row, node=str(node), source=ev.value, offset=source.index(ev.value)
        )
        for who in audience:
            state["refs"][who].append(evidence_id)
    # A participant can speak while leaving, but cannot keep speaking locally
    # in later beats. A remote response needs a live channel in this performance.
    available = presences[0]
    for at, beat in enumerate(frame["beats"], 1):
        here = presences.get(at, available)
        speaker = names.get(beat["who"], beat["who"])
        if speaker != "旁白":
            require(
                speaker in available | here
                or any(e.via != "local" and e.at <= at and speaker in {e.by, *e.to} for e in sheet.events),
                "beat.absent",
            )
        available = here
    require(len(sheet.present) == len(present) and set(sheet.present) == present, "event.final")
    state.update(objects=sheet.objects, remote=sorted(remote - present), present=sheet.present)
    _objects(book, old, state, frame, changes)
    _authors(book, state, frame, previous, action)
    for token, permitted in known.items():
        _guard_text(frame, token, permitted, book["cast"])
    # Revalidate synthesized display fields against UI limits too.
    try:
        public_frame(frame)
    except ValidationError:
        raise ValueError("frame.display") from None
    frame["_stage"] = state
    return frame


def review_legacy(data, book, previous, action, node):
    """Replay an old evidence sheet offline. Never called by a live turn."""
    data = deepcopy(data)
    record = data.pop("record", None)
    frame = validate(snapshot.expand(data, previous, book), previous, book)
    check(frame, record, previous, action, book, node)
    prior = previous.get("private", {}).get("knowledge") or {p["id"]: p["notes"] for p in previous["people"]}
    stage = previous["_stage"]
    for who in prior.keys() - set(stage["present"] + stage["remote"] + ["me"]):
        rows = frame["private"]["knowledge"][who]
        involved = any(who in [event["by"], *event["to"]] for event in frame["_stage"]["events"])
        frame["private"]["knowledge"][who] = list(dict.fromkeys([*prior[who], *(rows if involved else [])]))
    return frame
