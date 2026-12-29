"""Read-only worldbook overlays. Indexes are translated to DB IDs by the Web client."""

from collections import Counter
from types import SimpleNamespace

from app.modules.ai.world_info import number
from app.shared.errors import AppError


def resolve(rows, overlay):
    overlay = overlay or {}
    changes = overlay.get("changes") or {}
    deleted = {str(x) for x in overlay.get("deleted", [])}

    def uid(row):
        return str(((row.st_options or {}).get("fields") or {}).get("id", ""))

    aliases = Counter(uid(r) for r in rows)
    ids = {str(r.id) for r in rows}
    result = []

    def apply(row, patch):
        if patch.get("disable") or patch.get("enabled") is False or patch.get("is_enabled") is False:
            return
        keywords = patch.get("key", patch.get("keys", patch.get("keywords", row.keywords or [])))
        if isinstance(keywords, str):
            keywords = [s.strip() for s in keywords.split(",") if s.strip()]
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise AppError("WORLD_OVERLAY", "世界书关键词格式错误", 422)
        opts = row.st_options
        if opts and patch:
            raw = dict(opts["fields"])
            ext = dict(raw.get("extensions") or {})
            for name in ("position", "depth", "role", "probability", "sticky", "cooldown", "scan_depth"):
                if name in patch:
                    ext[name] = patch[name]
            if "keysecondary" in patch:
                raw["secondary_keys"] = patch["keysecondary"]
            opts = {**opts, "fields": {**raw, "extensions": ext}}
        result.append(
            SimpleNamespace(
                id=row.id,
                title=str(patch.get("name", patch.get("title", row.title))),
                content=str(patch.get("content", row.content)),
                keywords=keywords,
                priority=number(patch.get("order", patch.get("priority")), row.priority),
                is_constant=bool(patch.get("constant", patch.get("is_constant", row.is_constant))),
                is_enabled=True,
                st_options=opts,
            )
        )

    for r in rows:
        key = str(r.id)
        alias = uid(r)
        keys = [key]
        if alias and aliases[alias] == 1 and alias not in ids:
            keys.append(alias)
        if not r.is_enabled or deleted.intersection(keys):
            continue
        patch = next((changes[k] for k in keys if k in changes), {})
        apply(r, patch)
    for key, item in {str(x["uid"]): x for x in overlay.get("entries", [])}.items():
        if key in deleted or "local:" + key in deleted:
            continue
        apply(
            SimpleNamespace(
                id="local:" + key,
                title="",
                keywords=[],
                content="",
                priority=100,
                is_constant=False,
                st_options={"index": len(result), "fields": {"id": key}},
            ),
            item,
        )
    return sorted(result, key=lambda w: (w.priority, (w.st_options or {}).get("index", 0), str(w.id)))
