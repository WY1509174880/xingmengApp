from __future__ import annotations

import asyncio
import copy
import random
from dataclasses import dataclass
from typing import Any

import httpx

from app.db.models import ImageJob, ImageProvider, ImageWorkflow
from app.shared.errors import AppError
from app.shared.security import decrypt_secret


@dataclass
class ImageDispatchResult:
    image_url: str
    thumb_url: str
    upstream_job_id: str
    provider_code: str


class BaseImageAdapter:
    protocol: str

    async def execute(
        self,
        provider: ImageProvider,
        workflow: ImageWorkflow | None,
        job: ImageJob,
        client: httpx.AsyncClient,
    ) -> ImageDispatchResult:
        raise NotImplementedError


class AiStackImageAdapter(BaseImageAdapter):
    """Local Qwen-Image2 durable resumable job protocol (ai-stack-jobs-v1).

    CRITICAL INVARIANT: Never blindly re-POST when job.upstream_job_id is already set;
    perform read-only status polling to resume after restarts/timeouts.
    """

    protocol = "ai-stack-jobs-v1"

    async def execute(
        self,
        provider: ImageProvider,
        workflow: ImageWorkflow | None,
        job: ImageJob,
        client: httpx.AsyncClient,
    ) -> ImageDispatchResult:
        token = decrypt_secret(provider.api_token_encrypted)
        headers = {"X-API-Token": token} if token else {}
        endpoint = provider.endpoint.rstrip("/")

        upstream_id = job.upstream_job_id
        if not upstream_id:
            payload: dict[str, Any] = {
                "model": workflow.upstream_model if workflow else "qwen_image_21",
                "operation": workflow.operation if workflow else ("edit" if job.reference_urls else "generate"),
                "prompt": job.prompt_text,
                "negative_prompt": job.negative_prompt,
                "size": workflow.size if workflow else "1024x1536",
                "references": job.reference_urls[:3],
            }
            resp = await client.post(endpoint, headers=headers, json=payload, timeout=20.0)
            if resp.status_code >= 400:
                raise AppError("AI_STACK_SUBMIT_FAILED", f"ai-stack HTTP {resp.status_code}", 502)
            data = resp.json()
            upstream_id = str(data.get("job_id") or data.get("id") or "")
            if not upstream_id:
                raise AppError("AI_STACK_INVALID_RESPONSE", "ai-stack 未返回 job_id", 502)
            job.upstream_job_id = upstream_id

        # Read-only durable polling with adaptive backoff respecting provider.timeout_sec
        poll_url = f"{endpoint}/{upstream_id}"
        deadline = asyncio.get_running_loop().time() + max(5, int(provider.timeout_sec or 900))
        delay = 0.05
        attempts = 0
        while asyncio.get_running_loop().time() < deadline and attempts < 600:
            attempts += 1
            poll = await client.get(poll_url, headers=headers, timeout=15.0)
            if poll.status_code >= 500:
                raise AppError("AI_STACK_POLL_FAILED", f"ai-stack poll HTTP {poll.status_code}", 502)
            pdata = poll.json()
            status = str(pdata.get("status") or "").lower()
            if status in {"succeeded", "completed", "done"}:
                img_url = str(pdata.get("image_url") or f"{poll_url}/result.png")
                thumb_url = str(pdata.get("thumb_url") or img_url)
                return ImageDispatchResult(
                    image_url=img_url,
                    thumb_url=thumb_url,
                    upstream_job_id=upstream_id,
                    provider_code=provider.code,
                )
            if status in {"failed", "error", "cancelled"}:
                raise AppError("AI_STACK_JOB_FAILED", str(pdata.get("error") or "生图失败"), 502)
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 2.0)

        raise AppError("AI_STACK_TIMEOUT", "ai-stack 生图轮询超时", 504)


class ComfyWorkflowAdapter(BaseImageAdapter):
    """Local ComfyUI trusted operator workflow slot mapping (comfy-workflow-png)."""

    protocol = "comfy-workflow-png"

    @staticmethod
    def build_prompt_graph(
        spec: dict[str, Any],
        prompt_text: str,
        negative_prompt: str,
        seed: int | None = None,
    ) -> dict[str, Any]:
        graph = copy.deepcopy(spec.get("workflow") or {})
        pos_id = str(spec.get("positive") or "")
        if pos_id in graph and "inputs" in graph[pos_id]:
            graph[pos_id]["inputs"]["text"] = prompt_text
        neg_id = str(spec.get("negative") or "")
        if neg_id and neg_id in graph and "inputs" in graph[neg_id]:
            graph[neg_id]["inputs"]["text"] = negative_prompt
        seed_id = str(spec.get("seed") or "")
        if seed_id and seed_id in graph and "inputs" in graph[seed_id]:
            graph[seed_id]["inputs"]["seed"] = seed if seed is not None else random.randint(1, 2**31 - 1)
        return graph

    async def execute(
        self,
        provider: ImageProvider,
        workflow: ImageWorkflow | None,
        job: ImageJob,
        client: httpx.AsyncClient,
    ) -> ImageDispatchResult:
        spec = (workflow.spec_json if workflow else {}) or {}
        graph = self.build_prompt_graph(spec, job.prompt_text, job.negative_prompt)
        token = decrypt_secret(provider.api_token_encrypted)
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        resp = await client.post(provider.endpoint, headers=headers, json={"prompt": graph}, timeout=30.0)
        if resp.status_code >= 400:
            raise AppError("COMFY_SUBMIT_FAILED", f"ComfyUI HTTP {resp.status_code}", 502)
        data = resp.json()
        prompt_id = str(data.get("prompt_id") or "")
        if not prompt_id:
            raise AppError("COMFY_INVALID_RESPONSE", "ComfyUI 未返回 prompt_id", 502)
        job.upstream_job_id = prompt_id

        base = provider.endpoint.rsplit("/prompt", 1)[0]
        if data.get("image_url"):
            img_url = str(data["image_url"])
        else:
            img_url = f"{base}/view?prompt_id={prompt_id}"
            # Poll ComfyUI /history/{prompt_id} for generated output filename
            try:
                hist_url = f"{base}/history/{prompt_id}"
                for _ in range(40):
                    h_resp = await client.get(hist_url, headers=headers, timeout=10.0)
                    if h_resp.status_code == 200:
                        h_json = h_resp.json()
                        entry = h_json.get(prompt_id) if isinstance(h_json, dict) else None
                        if isinstance(entry, dict) and entry.get("outputs"):
                            for node_out in entry["outputs"].values():
                                imgs = node_out.get("images") if isinstance(node_out, dict) else None
                                if imgs and isinstance(imgs, list):
                                    first = imgs[0]
                                    fn = first.get("filename", "")
                                    sub = first.get("subfolder", "")
                                    tp = first.get("type", "output")
                                    if fn:
                                        img_url = f"{base}/view?filename={fn}&subfolder={sub}&type={tp}"
                                        break
                            break
                    elif h_resp.status_code == 404:
                        break
                    await asyncio.sleep(0.5)
            except Exception:
                pass
        return ImageDispatchResult(
            image_url=img_url,
            thumb_url=img_url,
            upstream_job_id=prompt_id,
            provider_code=provider.code,
        )


class MockImageAdapter(BaseImageAdapter):
    protocol = "mock"

    async def execute(
        self,
        provider: ImageProvider,
        workflow: ImageWorkflow | None,
        job: ImageJob,
        client: httpx.AsyncClient,
    ) -> ImageDispatchResult:
        uid = f"mock_img_{job.id.hex[:10]}"
        url = f"https://assets.xingmeng.local/generated/{uid}.webp"
        return ImageDispatchResult(
            image_url=url,
            thumb_url=url,
            upstream_job_id=uid,
            provider_code=provider.code,
        )


IMAGE_ADAPTERS: dict[str, BaseImageAdapter] = {
    "ai-stack-jobs-v1": AiStackImageAdapter(),
    "comfy-workflow-png": ComfyWorkflowAdapter(),
    "mock": MockImageAdapter(),
}


async def dispatch_image_with_fallback(
    providers: list[ImageProvider],
    workflows_by_provider: dict[Any, ImageWorkflow],
    job: ImageJob,
    client: httpx.AsyncClient,
) -> ImageDispatchResult:
    """Try enabled image providers in priority order (e.g. Qwen-Image2 -> ComfyUI fallback)."""
    last_err: Exception | None = None
    history = list(job.fallback_history_json or [])

    for prov in sorted(providers, key=lambda p: p.priority):
        if not prov.is_enabled or prov.health_status == "circuit_open":
            continue
        adapter = IMAGE_ADAPTERS.get(prov.protocol)
        if adapter is None:
            continue
        wf = workflows_by_provider.get(prov.id)
        try:
            if prov.protocol != "mock":
                job.provider_id = prov.id
                job.workflow_id = wf.id if wf else None
            return await adapter.execute(prov, wf, job, client)
        except Exception as exc:
            last_err = exc
            history.append({"provider": prov.code, "protocol": prov.protocol, "error": str(exc)})
            job.fallback_history_json = history
            # Reset upstream_job_id before falling back to a DIFFERENT provider
            job.upstream_job_id = None

    raise AppError(
        "IMAGE_PROVIDER_EXHAUSTED",
        f"所有生图通道均不可用: {last_err}",
        503,
    )
