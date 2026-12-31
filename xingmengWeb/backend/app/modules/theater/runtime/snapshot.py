"""Wire v2. Only deterministic, published or duplicate fields may be omitted."""

from copy import deepcopy

from .protocol import public_frame


def compact(frame: dict, book: dict) -> dict:
    # The caller has already projected the saved frame. Explicitly exclude
    # everything outside the public envelope before adding director notes.
    result = public_frame(frame)
    result["private"] = deepcopy(frame["private"])
    if not result.get("beats"):
        shot = {k: result["scene"][k] for k in ("who", "words", "visual")}
        result["beats"] = [shot] if shot["words"] else []
    for k in ("who", "words", "visual"):
        result["scene"].pop(k)
    cast = {c["id"]: c for c in book["cast"]}
    for person in result["people"]:
        base = cast.get(person["id"])
        if base is None:
            continue
        for key in ("name", "en", "role", "image"):
            if key == "image" and base[key] in book["faces"]:
                continue
            if person[key] == base[key]:
                del person[key]
    for item in result["bag"]:
        known = book["items"].get(item["id"])
        if known and item["icon"] == known[1]:
            item.pop("icon")
    # Only the published hotspots are recoverable from book data.
    episode = frame["scene"]["episode"]
    if 0 < episode < len(book["points"]) and [p["id"] for p in result["spots"]] == [
        p[0] for p in book["points"][episode]
    ]:
        result.pop("spots")
    return result
