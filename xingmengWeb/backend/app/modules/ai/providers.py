from __future__ import annotations

import asyncio
import json
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Any

import httpx

from app.shared.errors import AppError


@dataclass
class LlmUsage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0  # Breakdown of output_tokens, never additive.
    reported_total: int | None = None
    reported_completion: int | None = None


def _chat_usage(raw: dict) -> LlmUsage:
    """Normalize OpenAI-compatible usage. Some relays return separate reasoning."""
    prompt = max(0, int(raw.get("prompt_tokens") or 0))
    cached = int((raw.get("prompt_tokens_details") or {}).get("cached_tokens")
                 or raw.get("prompt_cache_hit_tokens") or 0)
    completion = max(0, int(raw.get("completion_tokens") or 0))
    reasoning = max(0, int((raw.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0))
    total = int(raw["total_tokens"]) if raw.get("total_tokens") is not None else None
    # Only an explicit, reconcilable total warrants adding a separate component.
    output = completion
    if reasoning and total == prompt + completion + reasoning:
        output += reasoning
    return LlmUsage(input_tokens=prompt, cached_input_tokens=max(0, min(prompt, cached)),
                    output_tokens=output, reasoning_tokens=reasoning,
                    reported_total=total, reported_completion=completion)


@dataclass
class LlmStreamEvent:
    kind: str  # reasoning_delta | text_delta | usage | done | error
    text: str = ""
    usage: LlmUsage | None = None
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False


@dataclass
class ProviderConfig:
    provider_type: str
    base_url: str
    api_key: str
    upstream_model: str
    timeout_sec: int = 120
    max_concurrency: int = 20
    extra_headers: dict[str, str] | None = None
    lite_timing: dict[str, int] | None = None
    # Opt-in, per request. No prompts, secrets, headers or model reasoning are recorded.
    theater_trace: dict[str, Any] | None = None


class BaseLlmAdapter(ABC):
    provider_type: str

    @abstractmethod
    def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        ...

    async def complete_json(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 512,
        timeout_override: float | None = None,
    ) -> tuple[dict[str, Any], LlmUsage]:
        """Short non-streaming helper for Preflight M2 memo & Memory extraction."""
        chunks: list[str] = []
        usage = LlmUsage()
        cfg = ProviderConfig(
            provider_type=config.provider_type,
            base_url=config.base_url,
            api_key=config.api_key,
            upstream_model=config.upstream_model,
            timeout_sec=int(timeout_override) if timeout_override and timeout_override >= 1 else config.timeout_sec,
            max_concurrency=config.max_concurrency,
            extra_headers=config.extra_headers,
        )
        # Disable reasoning chain on DeepSeek V4 Flash for sub-second structured JSON
        extra_body = {"thinking": {"type": "disabled"}} if config.provider_type == "deepseek_native" else None
        coro = self._collect(
            cfg,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            chunks=chunks,
            extra_body=extra_body,
        )
        if timeout_override is not None:
            usage = await asyncio.wait_for(coro, timeout=timeout_override)
        else:
            usage = await coro
        raw = "".join(chunks).strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return {}, usage
        try:
            parsed = json.loads(raw[start : end + 1])
            return (parsed if isinstance(parsed, dict) else {}), usage
        except json.JSONDecodeError:
            return {}, usage

    async def _collect(
        self,
        cfg: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        max_tokens: int,
        chunks: list[str],
        extra_body: dict[str, Any] | None = None,
    ) -> LlmUsage:
        usage = LlmUsage()
        kwargs: dict[str, Any] = {"temperature": temperature, "max_tokens": max_tokens}
        if extra_body is not None:
            kwargs["extra_body"] = extra_body
        async for ev in self.stream_chat(cfg, messages, **kwargs):
            if ev.kind == "error":
                import re
                status = re.search(r"HTTP \d{3}", ev.error_message or "")
                raise RuntimeError(status[0] if status else "upstream_error")
            if ev.kind == "text_delta":
                chunks.append(ev.text)
            elif ev.kind == "usage" and ev.usage is not None:
                usage = ev.usage
        return usage


def _is_loopback_url(url: str) -> bool:
    u = url.lower()
    return any(
        p in u
        for p in (
            "://127.0.0.1",
            "://localhost",
            "://[::1]",
            "://100.",
            "://10.",
            "://192.168.",
            "://106.53.199.101",
        )
    )


_tls_init = Lock()


@lru_cache(maxsize=2)
def _verification_context(trust_env):
    # Keep httpx's CA policy. No request headers, cookies or clients are shared.
    return httpx.create_ssl_context(trust_env=trust_env)


def _lite_client(timeout, trust_env):
    # On Windows creating a fresh context for each proxy can stall the event
    # loop for several seconds. Load roots once, off the event loop.
    with _tls_init:
        context = _verification_context(trust_env)
    return httpx.AsyncClient(timeout=timeout, trust_env=trust_env, verify=context)


class OpenAICompatAdapter(BaseLlmAdapter):
    """Unified OpenAI-compatible relay adapter (supports cached_tokens & reasoning_content)."""

    provider_type = "openai_compat"

    async def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        url = f"{config.base_url.rstrip('/')}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        if config.extra_headers:
            headers.update(config.extra_headers)

        payload: dict[str, Any] = {
            "model": config.upstream_model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "stream_options": {"include_usage": True},
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra_body:
            payload.update(extra_body)

        timeout = httpx.Timeout(connect=15.0, read=float(config.timeout_sec), write=30.0, pool=15.0)
        trust_env = not _is_loopback_url(url)
        timing = config.lite_timing
        if timing is not None:
            start = time.perf_counter()
            transport = await asyncio.to_thread(_lite_client, timeout, trust_env)
            timing["client_ms"] = round((time.perf_counter() - start) * 1000)
        else:
            transport = httpx.AsyncClient(timeout=timeout, trust_env=trust_env)
        trace = config.theater_trace
        async with transport as client:
            if trace is not None:
                if trace.get("expected_model", payload["model"]) != payload["model"]:
                    raise ValueError("theater.model_mismatch")
                trace.update(wire_model=payload["model"], sent=True)
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if trace is not None:
                    trace.update(http=resp.status_code, request_id=resp.headers.get("x-request-id", "")[:120])
                if timing is not None:
                    timing["headers_ms"] = round((time.perf_counter() - start) * 1000)
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")[:400]
                    yield LlmStreamEvent(
                        kind="error",
                        error_code="MODEL_UNAVAILABLE",
                        error_message=(f"上游返回 HTTP {resp.status_code}" if timing is not None
                                       else f"上游返回 HTTP {resp.status_code}: {body}"),
                        retryable=resp.status_code in (408, 500, 502, 503, 504),
                    )
                    return

                finished = False
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        if trace is not None:
                            trace["done_marker"] = True
                        finished = True
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        if trace is not None:
                            trace["malformed"] = True
                        continue
                    if trace is not None:
                        if not isinstance(chunk, dict):
                            trace["malformed"] = True
                            continue
                        if isinstance(chunk.get("model"), str):
                            models = trace.setdefault("response_models", [])
                            name = chunk["model"][:120]
                            if name not in models and len(models) < 4:
                                models.append(name)
                        if isinstance(chunk.get("id"), str):
                            trace["response_id"] = chunk["id"][:120]
                        if isinstance(chunk.get("usage"), dict):
                            u = chunk["usage"]
                            trace["metered"] = all(type(u.get(k)) is int and u[k] >= 0
                                                   for k in ("prompt_tokens", "completion_tokens"))
                            trace["reasoning_reported"] = "reasoning_tokens" in (u.get("completion_tokens_details") or {})

                    if timing is not None and chunk.get("error"):
                        yield LlmStreamEvent("error", error_code="MODEL_UNAVAILABLE", error_message="上游生成失败")
                        return
                    if timing is not None and "first_event_ms" not in timing:
                        timing["first_event_ms"] = round((time.perf_counter() - start) * 1000)
                    # Usage chunk (OpenAI / DeepSeek / Gemini relay variants)
                    raw_usage = chunk.get("usage")
                    if isinstance(raw_usage, dict):
                        yield LlmStreamEvent(kind="usage", usage=_chat_usage(raw_usage))

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    if trace is not None:
                        if len(choices) != 1 or not isinstance(choices[0], dict):
                            trace["malformed"] = True
                            continue
                        reason = choices[0].get("finish_reason")
                        if reason is not None:
                            trace["finish_reason"] = str(reason)[:60]
                            if reason != "stop":
                                trace["incomplete"] = True
                        elif trace.get("finish_reason") and choices[0].get("delta"):
                            trace["malformed"] = True
                        finished = finished or reason == "stop"
                    delta = choices[0].get("delta") or {}
                    if timing is not None and trace is None:
                        reason = choices[0].get("finish_reason")
                        if delta.get("refusal") or reason == "content_filter":
                            yield LlmStreamEvent("error", error_code="MODEL_REFUSAL",
                                                 error_message="模型拒绝生成，可手动重试或调整内容")
                            return
                        if reason in ("length", "error", "insufficient_system_resource"):
                            yield LlmStreamEvent("error", error_code="MODEL_INCOMPLETE", error_message="模型未能生成完整回复")
                            return
                        if reason:
                            finished = True
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(reasoning, str) and reasoning:
                        yield LlmStreamEvent(kind="reasoning_delta", text=reasoning)
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        yield LlmStreamEvent(kind="text_delta", text=content)

        if trace is not None and (trace.get("malformed") or trace.get("incomplete")):
            # Read the usage trailer even after a length stop. Never accept the partial candidate.
            yield LlmStreamEvent("error", error_code="MODEL_INCOMPLETE")
            return
        if timing is not None and not finished:
            yield _interrupted()
            return
        yield LlmStreamEvent(kind="done")


def _interrupted():
    return LlmStreamEvent("error", error_code="MODEL_INTERRUPTED", retryable=True,
                          error_message="上游连接提前结束，原对话已保留")


class LocalOpenAIAdapter(OpenAICompatAdapter):
    """Local vLLM / SGLang / Ollama adapter with per-endpoint concurrency semaphore."""

    provider_type = "local_openai"
    _semaphores: dict[str, asyncio.Semaphore] = {}

    async def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        key = f"{config.base_url}:{config.max_concurrency}"
        sem = self._semaphores.setdefault(key, asyncio.Semaphore(max(1, config.max_concurrency)))
        async with sem:
            async for ev in super().stream_chat(
                config,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_body=extra_body,
            ):
                yield ev


class AnthropicNativeAdapter(BaseLlmAdapter):
    """Direct Anthropic Messages API adapter with prompt caching (cache_control) support."""

    provider_type = "anthropic_native"

    async def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        url = f"{config.base_url.rstrip('/')}/v1/messages"
        headers = {
            "x-api-key": config.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            **(config.extra_headers or {}),
        }
        sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
        chat_msgs = [
            {"role": "assistant" if m.get("role") == "assistant" else "user", "content": m.get("content", "")}
            for m in messages
            if m.get("role") != "system"
        ]
        payload: dict[str, Any] = {
            "model": config.upstream_model,
            "max_tokens": max_tokens or 2048,
            "temperature": temperature,
            "stream": True,
            "messages": chat_msgs or [{"role": "user", "content": "继续"}],
        }
        if sys_parts:
            payload["system"] = [
                {"type": "text", "text": "\n\n".join(sys_parts), "cache_control": {"type": "ephemeral"}}
            ]

        usage = LlmUsage()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_sec, connect=15.0),
            follow_redirects=False,
            trust_env=not _is_loopback_url(url),
        ) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    if config.lite_timing is not None:
                        yield LlmStreamEvent("error", error_code="MODEL_UNAVAILABLE",
                                             retryable=resp.status_code in (408, 500, 502, 503, 504),
                                             error_message=f"上游返回 HTTP {resp.status_code}")
                        return
                    err_txt = (await resp.aread()).decode("utf-8", errors="ignore")[:400]
                    raise AppError("UPSTREAM_ANTHROPIC_ERROR", f"Anthropic HTTP {resp.status_code}: {err_txt}", 502)
                finished = False
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    ctype = chunk.get("type")
                    if config.lite_timing is not None:
                        if ctype == "error" or (chunk.get("delta") or {}).get("stop_reason") == "max_tokens":
                            yield LlmStreamEvent("error", error_code="MODEL_INCOMPLETE", error_message="模型回复未完成")
                            return
                        finished |= ctype == "message_stop"
                    if ctype == "content_block_delta":
                        delta = chunk.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            yield LlmStreamEvent(kind="text_delta", text=str(delta["text"]))
                        elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                            yield LlmStreamEvent(kind="reasoning_delta", text=str(delta["thinking"]))
                    elif ctype == "message_start":
                        u = (chunk.get("message") or {}).get("usage") or {}
                        usage.input_tokens = int(u.get("input_tokens") or 0)
                        usage.cached_input_tokens = int(u.get("cache_read_input_tokens") or 0)
                    elif ctype == "message_delta":
                        u = chunk.get("usage") or {}
                        usage.output_tokens = int(u.get("output_tokens") or usage.output_tokens)
        if config.lite_timing is not None and not finished:
            yield _interrupted()
            return
        yield LlmStreamEvent(kind="usage", usage=usage)
        yield LlmStreamEvent(kind="done")


class GeminiNativeAdapter(BaseLlmAdapter):
    """Direct Google Gemini GenerateContent SSE adapter."""

    provider_type = "gemini_native"

    async def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        base = config.base_url.rstrip("/")
        url = f"{base}/models/{config.upstream_model}:streamGenerateContent?alt=sse"
        headers = {"Content-Type": "application/json", **(config.extra_headers or {}), "x-goog-api-key": config.api_key}
        sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
        contents = [
            {
                "role": "model" if m.get("role") == "assistant" else "user",
                "parts": [{"text": m.get("content", "")}],
            }
            for m in messages
            if m.get("role") != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents or [{"role": "user", "parts": [{"text": "继续"}]}],
            "generationConfig": {"temperature": temperature},
        }
        if max_tokens:
            payload["generationConfig"]["maxOutputTokens"] = max_tokens
        if sys_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}

        usage = LlmUsage()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_sec, connect=15.0),
            follow_redirects=False,
            trust_env=not _is_loopback_url(url),
        ) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    if config.lite_timing is not None:
                        yield LlmStreamEvent("error", error_code="MODEL_UNAVAILABLE",
                                             retryable=resp.status_code in (408, 500, 502, 503, 504),
                                             error_message=f"上游返回 HTTP {resp.status_code}")
                        return
                    err_txt = (await resp.aread()).decode("utf-8", errors="ignore")[:400]
                    raise AppError("UPSTREAM_GEMINI_ERROR", f"Gemini HTTP {resp.status_code}: {err_txt}", 502)
                finished = False
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    try:
                        chunk = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if config.lite_timing is not None and (chunk.get("error") or
                            (chunk.get("promptFeedback") or {}).get("blockReason")):
                        yield LlmStreamEvent("error", error_code="MODEL_UNAVAILABLE", error_message="上游未完成请求")
                        return
                    for cand in chunk.get("candidates") or []:
                        if config.lite_timing is not None and cand.get("finishReason"):
                            if cand["finishReason"] != "STOP":
                                yield LlmStreamEvent("error", error_code="MODEL_INCOMPLETE", error_message="模型回复未完成")
                                return
                            finished = True
                        for part in (cand.get("content") or {}).get("parts") or []:
                            if part.get("text") and not part.get("thought"):
                                yield LlmStreamEvent(kind="text_delta", text=str(part["text"]))
                    um = chunk.get("usageMetadata")
                    if isinstance(um, dict):
                        usage.input_tokens = int(um.get("promptTokenCount") or usage.input_tokens)
                        usage.cached_input_tokens = int(um.get("cachedContentTokenCount") or usage.cached_input_tokens)
                        # Some gateways include thought tokens in the candidate count.
                        # Only add separately when the reported total confirms it.
                        usage.reported_completion = int(um.get("candidatesTokenCount") or usage.reported_completion or 0)
                        usage.reasoning_tokens = int(um.get("thoughtsTokenCount") or usage.reasoning_tokens)
                        usage.reported_total = int(um.get("totalTokenCount") or usage.reported_total or 0) or None
                        usage.output_tokens = usage.reported_completion
                        if usage.reported_total == usage.input_tokens + usage.output_tokens + usage.reasoning_tokens:
                            usage.output_tokens += usage.reasoning_tokens
        if config.lite_timing is not None and not finished:
            yield _interrupted()
            return
        yield LlmStreamEvent(kind="usage", usage=usage)
        yield LlmStreamEvent(kind="done")


class _NativePlaceholderAdapter(OpenAICompatAdapter):
    """OpenAI-compatible native direct adapter (DeepSeek / Qwen / xAI)."""

    def __init__(self, provider_type: str) -> None:
        self.provider_type = provider_type


class MockEchoAdapter(BaseLlmAdapter):
    """Deterministic local adapter for offline dev & automated integration tests."""

    provider_type = "mock"

    async def stream_chat(
        self,
        config: ProviderConfig,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.85,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        user_msg = messages[-1]["content"] if messages else ""
        # If called by Preflight M2 JSON mode
        if messages and "星梦内部预检器" in messages[0].get("content", ""):
            memo = json.dumps(
                {
                    "intent": "承接玩家动作并保持角色服饰与知情边界",
                    "must": ["保持当前场景连贯", "不得替玩家说话"],
                    "must_not": ["泄露未公开私密信息"],
                    "carry": {"保持项": ["休闲服"], "预期变化": []},
                    "threads": [],
                    "pacing": {"length": "中", "tension": "稳"},
                    "speakers": ["角色"],
                    "risks": [],
                },
                ensure_ascii=False,
            )
            yield LlmStreamEvent(kind="text_delta", text=memo)
            yield LlmStreamEvent(
                kind="usage",
                usage=LlmUsage(input_tokens=320, cached_input_tokens=160, output_tokens=95),
            )
            yield LlmStreamEvent(kind="done")
            return

        reply = (
            f"她抬眼看向你，指尖轻轻停在杯沿，回应着你的举动（{user_msg[:24]}）。\n\n"
            "<details><summary>角色状态栏</summary>\n"
            "休闲服_坐_咖啡店\n"
            "情绪：表面平静，眼底微澜\n"
            "<button onclick=\"Xingmeng.sendMessage('继续追问')\">继续追问</button>\n"
            "</details>"
        )
        for i in range(0, len(reply), 24):
            yield LlmStreamEvent(kind="text_delta", text=reply[i : i + 24])
        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        est_in = max(120, prompt_chars // 2)
        yield LlmStreamEvent(
            kind="usage",
            usage=LlmUsage(
                input_tokens=est_in,
                cached_input_tokens=int(est_in * 0.7),
                output_tokens=max(40, len(reply) // 2),
            ),
        )
        yield LlmStreamEvent(kind="done")


class ProviderRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, BaseLlmAdapter] = {
            "openai_compat": OpenAICompatAdapter(),
            "local_openai": LocalOpenAIAdapter(),
            "gemini_native": GeminiNativeAdapter(),
            "anthropic_native": AnthropicNativeAdapter(),
            "deepseek_native": _NativePlaceholderAdapter("deepseek_native"),
            "qwen_native": _NativePlaceholderAdapter("qwen_native"),
            "xai_native": _NativePlaceholderAdapter("xai_native"),
            "mock": MockEchoAdapter(),
        }

    def get(self, provider_type: str) -> BaseLlmAdapter:
        adapter = self._adapters.get(provider_type)
        if adapter is None:
            raise AppError("UNSUPPORTED_PROVIDER", f"不支持的 LLM 协议类型: {provider_type}", 400)
        return adapter

    def register(self, provider_type: str, adapter: BaseLlmAdapter) -> None:
        self._adapters[provider_type] = adapter


provider_registry = ProviderRegistry()
