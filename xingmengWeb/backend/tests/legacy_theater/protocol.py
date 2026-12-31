"""One complete snapshot per turn. Validate structure, never infer fictional facts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Code = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Text = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=600, pattern=r"^[^<>\x00-\x08\x0b-\x1f]+$"
    ),
]
Short = Annotated[Text, Field(max_length=60)]
Pair = Annotated[list[Short], Field(min_length=2, max_length=2)]
Actions = Annotated[list[Pair], Field(max_length=2)]
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Beat(Record):
    who: Short
    words: Text
    visual: Code


class Scene(Beat):
    id: Code
    title: Short
    face: Code
    place: Short
    time: Short
    episode: int = Field(ge=1)
    route: Short


class Person(Record):
    id: Code
    name: Short
    en: Short
    role: Short
    location: Short
    image: Code
    outfit: Text
    mood: Text
    notes: list[Text] = Field(max_length=24)


class Item(Record):
    id: Code
    name: Short
    icon: Literal["ticket", "photo", "wind", "wave", "clock", "camera", "star"]
    desc: Text
    status: Short
    owner: Short
    actions: Actions


class Relationship(Record):
    a: Code
    b: Code
    label: Short
    why: Text


class Spot(Record):
    id: Code
    x: Coordinate
    y: Coordinate
    name: Short
    found: bool


class Frame(Record):
    turn: int = Field(ge=1)
    scene: Scene
    people: list[Person] = Field(min_length=1, max_length=24)
    bag: list[Item] = Field(max_length=80)
    edges: list[Relationship] = Field(max_length=200)
    spots: list[Spot] = Field(max_length=32)
    # Original scenes can have an unlocked third choice.
    actions: Annotated[list[Pair], Field(max_length=3)]
    canExplore: bool
    ending: bool
    beats: list[Beat] = Field(default_factory=list, max_length=6)


class Backstage(Record):
    """A director's continuity note and each character's *own* attributed knowledge."""

    goal: Text
    anchor: Code
    knowledge: dict[Code, list[Text]]


def _require(ok, key):
    if not ok:
        raise ValueError(key)


def _validate(full, previous, manifest):
    _require(isinstance(full, dict), "frame")
    view = Frame.model_validate({k: v for k, v in full.items() if k != "private"})
    scene = view.scene
    people = {p.id: p for p in view.people}
    cast = manifest["cast"]
    ids = [p["id"] for p in cast]
    _require(len(people) == len(view.people) == len(ids) and set(ids) == people.keys(), "cast")
    faces = set(manifest["faces"])
    visuals = set(manifest["visuals"]) | faces
    _require(scene.face in faces and scene.visual in visuals, "visual")
    _require(all(b.visual in visuals for b in view.beats), "beats.visual")
    for c in cast:
        person = people[c["id"]]
        _require(person.name == c["name"], "person.name")
        _require(
            person.image == c["image"] or (c["image"] in faces and person.image in faces), "person.image"
        )
    view.people = [people[k] for k in ids]

    # Keep the UI's deterministic order without assuming positions on input.
    edges = {(e.a, e.b): e for e in view.edges}
    _require(len(edges) == len(view.edges), "edge.duplicate")
    _require(all(a != b and a in people and b in people for a, b in edges), "edge.person")
    bag = {i.id for i in view.bag}
    _require(len(bag) == len(view.bag), "bag.duplicate")
    if previous is not None:
        _require(view.turn == previous["turn"] + 1, "turn")
        required = [(e["a"], e["b"]) for e in previous["edges"]]
        _require(edges.keys() == set(required), "edges")
        view.edges = [edges[k] for k in required]
        _require({b["id"] for b in previous["bag"]} <= bag, "bag.missing")
    _require(0 < scene.episode < len(manifest["points"]), "episode")
    points = manifest["points"][scene.episode]
    by_id = {p.id: p for p in view.spots}
    _require(len(by_id) == len(view.spots) == len(points) and by_id.keys() == {p[0] for p in points}, "spots")
    for k, x, y, _ in points:
        # Coordinates belong to the published artwork, not the text generator.
        by_id[k].x, by_id[k].y = x, y
        _require(by_id[k].found == (k in bag), "spot.item")
    view.spots = [by_id[p[0]] for p in points]
    _require(bool(view.actions) != view.ending, "ending.actions")
    for actions in [view.actions, *(b.actions for b in view.bag)]:
        _require(len({k for k, _ in actions}) == len(actions), "actions.duplicate")
        for k, label in actions:
            _require(
                k.isascii() and k.replace("-", "").replace("_", "").isalnum() and len(k) <= 48, "action.id"
            )
            _require(len(label) <= 22, "action.label")
    if view.beats:
        # The current scene is always the final beat. Retain the complete sequence.
        last = view.beats[-1]
        if (last.who, last.words) != (scene.who, scene.words):
            _require(len(view.beats) < 6, "beats.final")
            view.beats.append(Beat(who=scene.who, words=scene.words, visual=scene.visual))
        else:
            last.visual = scene.visual
    result = view.model_dump(exclude_unset=True)
    if full.get("private"):
        backstage = Backstage.model_validate(full["private"])
        _require(set(ids) == backstage.knowledge.keys(), "private.knowledge")
        _require(all(len(notes) <= 24 for notes in backstage.knowledge.values()), "private.knowledge.size")
        result["private"] = backstage.model_dump()
    elif previous and previous.get("private"):
        raise ValueError("private.missing")
    return result


def validate(full: dict, previous: dict | None, manifest: dict) -> dict:
    try:
        return _validate(full, previous, manifest)
    except ValidationError as exc:
        # Never echo a raw reply, prompt, or arbitrary unknown property into logs.
        errors = exc.errors(include_input=False)
        first = errors[0]
        path = ".".join(str(k) for k in first["loc"] if isinstance(k, int) or k in Frame.model_fields)
        raise ValueError(f"{path or 'frame'}.{first['type']}") from None
    except (TypeError, KeyError, IndexError, AttributeError):
        raise ValueError("frame.invalid") from None
