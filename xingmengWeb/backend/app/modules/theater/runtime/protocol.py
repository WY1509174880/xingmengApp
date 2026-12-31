"""Public stage fields. The original script and the model use the same player."""

from copy import deepcopy

STAGE_FIELDS = frozenset(
    (
        "turn",
        "scene",
        "beats",
        "people",
        "edges",
        "bag",
        "spots",
        "actions",
        "canExplore",
        "ending",
    )
)


def public_frame(full: dict) -> dict:
    """Only the stage projection goes to the player, never backstage notes or the raw completion."""
    return {k: deepcopy(v) for k, v in full.items() if k in STAGE_FIELDS}
