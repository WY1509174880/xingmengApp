"""One model performance per request. Transport and usage failures never commit."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from time import perf_counter
from uuid import uuid4

from app.modules.ai.providers import ProviderConfig, provider_registry
from app.shared.errors import AppError

from .context import messages
from .performance import read_performance

_attempt = ContextVar("theater_attempt", default=None)
log = logging.getLogger("uvicorn.error.theater")


@contextmanager
def attempt(node, request, parent):
    token = _attempt.set(dict(turn=str(node), request=str(request), parent=str(parent)))
    try:
        yield
    finally:
        _attempt.reset(token)


def decode(raw, book, current, action, node):
    """Keep the server cursor independent of decisions made by the director."""
    return read_performance(raw, book, current)


async def generate(
    cfg: ProviderConfig,
    manifest: dict,
    current: dict,
    recent: list[dict],
    action: dict,
    *,
    capture=None,
    expected_model=None,
) -> tuple[dict, dict]:
    """capture is supplied only by the isolated synthetic benchmark, never by HTTP clients."""
    prompt = messages(manifest, current, recent, action)
    adapter = provider_registry.get(cfg.provider_type)
    timing = {}
    wire = {} if expected_model is None else {"expected_model": expected_model}
    config = replace(cfg, lite_timing=timing, theater_trace=wire)
    ident = _attempt.get() or {"turn": str(uuid4())}
    meta = dict(
        **ident,
        model=cfg.upstream_model,
        provider=cfg.provider_type,
        work=manifest.get("version"),
        protocol=manifest.get("theater_protocol", 1),
        wire=wire,
        timing=timing,
        outcome="interrupted",
        metering="unknown",
    )
    raw = []
    usage = None
    done = False
    first = None
    start = perf_counter()
    try:
        async with asyncio.timeout(cfg.timeout_sec):
            async for ev in adapter.stream_chat(
                config,
                prompt,
                temperature=0.35,
                max_tokens=6144,
                extra_body={"response_format": {"type": "json_object"}},
            ):
                if ev.kind == "text_delta" and ev.text:
                    if first is None:
                        first = round((perf_counter() - start) * 1000)
                    raw.append(ev.text)
                elif ev.kind == "usage" and ev.usage:
                    usage = ev.usage
                elif ev.kind == "done":
                    done = True
                elif ev.kind == "error":
                    meta["transport"] = ev.error_code
                    raise AppError("THEATER_PROVIDER", "模型暂时未能完成演出，进度已保留", 502)
        if not done or not any(piece.strip() for piece in raw):
            raise AppError("THEATER_INCOMPLETE", "模型未完成演出，进度已保留", 502)
        if expected_model and (
            wire.get("wire_model") != expected_model
            or any(k != expected_model for k in wire.get("response_models", []))
        ):
            raise AppError("THEATER_MODEL_MISMATCH", "请求模型与回执不符，暂停对照", 502)
        if not usage or wire.get("metered") is False or usage.input_tokens <= 0 or usage.output_tokens <= 0:
            raise AppError("THEATER_USAGE_MISSING", "用量回执不完整，未扣星尘，进度已保留", 502)
        meta["candidate"] = True
        frame = decode("".join(raw), manifest, current, action, ident["turn"])
        meta["outcome"] = "generated"
    except AppError as exc:
        meta.update(outcome=exc.code, issue=exc.details.get("field"))
        raise
    except TimeoutError:
        meta["outcome"] = "THEATER_TIMEOUT"
        raise AppError("THEATER_TIMEOUT", "本轮等待超时，进度已保留", 504) from None
    except Exception as exc:
        meta.update(outcome="THEATER_CONNECTION", error_type=type(exc).__name__)
        raise AppError("THEATER_CONNECTION", "演出连接中断，进度已保留", 502) from None
    finally:
        stats = dict(
            duration_ms=round((perf_counter() - start) * 1000), first_text_ms=first, model=cfg.upstream_model
        )
        if usage and wire.get("metered", True) and usage.input_tokens > 0 and usage.output_tokens > 0:
            meta["metering"] = "reported"
            stats.update(
                prompt_tokens=usage.input_tokens,
                completion_tokens=usage.output_tokens,
                total_tokens=usage.input_tokens + usage.output_tokens,
                cached_tokens=usage.cached_input_tokens,
                reasoning_tokens=usage.reasoning_tokens,
            )
        meta.update(usage=stats, chars=sum(map(len, raw)))
        if capture is not None:
            capture.update(meta, messages=prompt, raw="".join(raw))
        log.log(
            logging.INFO if meta["outcome"] == "generated" else logging.WARNING,
            "theater.attempt %s",
            json.dumps(meta, ensure_ascii=True),
        )
    return frame, stats
