from copy import deepcopy


def expand(data: dict, previous: dict, book: dict) -> dict:
    out = deepcopy(data)
    if not isinstance(out, dict) or not isinstance(out.get("beats"), list) or not out["beats"]:
        raise ValueError("beats.missing")
    last = out["beats"][-1]
    for key in ("who", "words", "visual"):
        if out["scene"].setdefault(key, last[key]) != last[key]:
            raise ValueError("scene.last")
    prior = {p["id"]: p for p in previous["people"]}
    cast = {c["id"]: c for c in book["cast"]}
    for person in out["people"]:
        base = cast[person["id"]]
        old = prior[person["id"]]
        for k in ("name", "en", "role", "image"):
            if k == "image" and base[k] in book["faces"]:
                continue
            if k == "image":
                # Fixed portraits are owned by the artwork. An extra expression or null
                # is ignored only for these actors, never for a mutable face.
                person[k] = base[k]
            elif old[k] == base[k]:
                if person.setdefault(k, base[k]) != base[k]:
                    raise ValueError("person.fixed")
            elif k not in person:
                raise ValueError("person.dynamic")
    bag = set()
    previous_icons = {item["id"]: item["icon"] for item in previous["bag"]}
    for item in out["bag"]:
        bag.add(item["id"])
        known = book["items"].get(item["id"])
        if known:
            item.setdefault("icon", known[1])
        elif item["id"] in previous_icons:
            item.setdefault("icon", previous_icons[item["id"]])
    ep = out["scene"]["episode"]
    if type(ep) is not int or not 0 < ep < len(book["points"]):
        raise ValueError("episode")
    out.setdefault(
        "spots",
        [dict(id=key, x=x, y=y, name=name, found=key in bag) for key, x, y, name in book["points"][ep]],
    )
    return out
