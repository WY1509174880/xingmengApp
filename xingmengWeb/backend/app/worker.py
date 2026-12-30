from __future__ import annotations

import uuid
import time
import logging
from arq import Retry
from app.modules.memory.parser import clip, panels, plain, is_memory
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import select

from app.config import get_settings
from app.db.base import get_session_factory, utcnow
from app.db.models import ImageJob, LlmModel, LlmProvider, StoryTurn, WalletHold
from app.modules.ai.providers import ProviderConfig, provider_registry
from app.modules.billing.service import release_hold
from app.modules.media.router import run_image_job
from app.modules.memory.engine import apply_async_extraction_if_current, retrieve_branch_memory
from app.modules.story_v3.wal_worker import extract_story_v3_wal_task
from app.modules.theater.image_worker import process_theater_asset_job_task
from app.shared.security import decrypt_secret


async def _call_small_model_memory_extract(
    db: Any,
    turn_text: str,
    *,
    telemetry: dict | None = None,
    existing_facts: list[Any] | None = None,
    existing_threads: list[Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Invoke unified small model (DeepSeek V4.1 Flash) for incremental L2/L3 dedup, supersede & resolution."""
    m = await db.scalar(
        select(LlmModel).where(LlmModel.purpose == "memory_extract", LlmModel.is_enabled.is_(True))
    )
    if m is None:
        raise RuntimeError("missing_model")
    prov = await db.get(LlmProvider, m.provider_id)
    if prov is None or not prov.is_enabled:
        raise RuntimeError("missing_provider")

    cfg = ProviderConfig(
        provider_type=prov.provider_type,
        base_url=prov.base_url,
        api_key=decrypt_secret(prov.api_key_encrypted),
        upstream_model=m.upstream_model,
        timeout_sec=prov.timeout_sec,
        max_concurrency=prov.max_concurrency,
    )
    adapter = provider_registry.get(cfg.provider_type)

    fact_id_map: dict[str, str] = {}
    fact_lines: list[str] = []
    for idx, f in enumerate((existing_facts or [])[:24], 1):
        code = f"F{idx}"
        fact_id_map[code] = str(f.id)
        fact_lines.append(f"[{code}] ({f.fact_type}，知情者={f.knowers}) {f.text}")

    thread_id_map: dict[str, str] = {}
    thread_lines: list[str] = []
    for idx, th in enumerate((existing_threads or [])[:16], 1):
        code = f"T{idx}"
        thread_id_map[code] = str(th.id)
        thread_lines.append(f"[{code}] ({th.kind}/{th.status}) {th.one_liner}")

    existing_ctx = (
        "【当前已有活跃 L2 记忆事实（禁止重复输出）】\n"
        + ("\n".join(fact_lines) if fact_lines else "（暂无）")
        + "\n\n【当前已有未结 L3 伏笔线索（禁止重复输出；若本轮已兑现/揭晓请列入 resolved_threads）】\n"
        + ("\n".join(thread_lines) if thread_lines else "（暂无）")
    )

    messages = [
        {
            "role": "system",
            "content": (
                "你是星梦增量记忆引擎。请对照「当前已有活跃 L2 事实」与「当前未结 L3 伏笔」，仅从本轮剧情抽取增量变化：\n"
                "1. 相同事实不重复记录，除非新增知情人。分别私信时沿用原事实文本，knowers 只列本次收件人和发送者，彼此不自动知晓。明确公开时才用 public。私密事实必须列出知情人，玩家记为 player；\n"
                "2. 若某条已有事实在本轮发生状态/地点/时间/关系变更或被推翻，输出新事实并填 \"supersedes\": \"F编号\" 以自动替换旧条目；\n"
                "3. 严禁重复输出已存在于 [T1..Tm] 中的伏笔；仅新增真正新出现的未解伏笔/约定；\n"
                "4. 若本轮剧情明确解决、兑现或揭晓了已有伏笔，将其编号（如 \"T2\"）放入 resolved_threads 数组。\n"
                "5. 只记录已发生事实。假设、预估、未执行的结算与旧记忆回顾不入账。公开结果不公开私信来源。关系变化按双方全名填写 entities，私密约定不可写成公共伏笔。\n"
                '只输出严格 JSON，不要解释：{"facts":[{"fact_type":"event|item|relationship|agreement|secret|location","text":"一句精炼中文事实","quote":"直接摘自本轮原文的短语","entities":["人名或物品"],"knowers":["public"],"importance":3,"supersedes":null}],"threads":[{"kind":"mystery|agreement","one_liner":"一句精炼新伏笔","importance":4}],"resolved_threads":[]}'
            ),
        },
        {"role": "user", "content": f"{existing_ctx}\n\n{turn_text[:3200]}"},
    ]
    await db.rollback()
    parsed, usage = await adapter.complete_json(cfg, messages, temperature=0.1, max_tokens=1024, timeout_override=25.0)
    if telemetry is not None:
        telemetry.update(model=cfg.upstream_model,input_tokens=usage.input_tokens,output_tokens=usage.output_tokens)
    if not all(isinstance(parsed.get(k), list) for k in ("facts","threads","resolved_threads")):
        raise RuntimeError("invalid_json")
    if not all(isinstance(v,dict) for v in parsed["facts"] + parsed["threads"]):
        raise RuntimeError("invalid_items")
    raw_facts = parsed.get("facts") if isinstance(parsed.get("facts"), list) else []
    raw_threads = parsed.get("threads") if isinstance(parsed.get("threads"), list) else []
    raw_resolved = parsed.get("resolved_threads") if isinstance(parsed.get("resolved_threads"), list) else []

    facts: list[dict[str, Any]] = []
    for item in raw_facts:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        sup_ref = str(entry.pop("supersedes", None) or entry.get("supersedes_fact_id") or "").strip().upper()
        if sup_ref in fact_id_map:
            entry["supersedes_fact_id"] = fact_id_map[sup_ref]
        facts.append(entry)

    resolved_ids: list[str] = []
    for ref in raw_resolved:
        key = str(ref or "").strip().upper()
        if key in thread_id_map and thread_id_map[key] not in resolved_ids:
            resolved_ids.append(thread_id_map[key])

    return facts, [t for t in raw_threads if isinstance(t, dict)], resolved_ids



def _memory_reply(turn, limit: int = 3200) -> str:
    """Keep a short, visible appendix even on long or panel-only replies."""
    text = turn.narrative_text.strip()
    # A rolling author archive is context, not a fresh event on every turn.
    panel = turn.state_block_raw or ""
    blocks = [plain(b) for _,_,b in panels(panel) if not is_memory(b)]
    appendix = clip(" ".join(blocks), min(500,limit//2))
    tail = "\n【附录，仅参考本轮新事实】" + appendix if appendix else ""
    return clip(text,limit-len(tail)) + tail


async def extract_turn_memory_job(
    ctx: dict[str, Any],
    *,
    session_id: str,
    branch_id: str,
    turn_id: str,
    expected_revision: int,
    extracted_facts: list[dict[str, Any]],
    extracted_threads: list[dict[str, Any]],
    resolved_thread_ids: list[str] | None = None,
) -> dict[str, Any]:
    """ARQ background task: incremental DeepSeek V4.1 Flash dedup/supersede/resolve guarded by turn revision."""
    factory = get_session_factory()
    async with factory() as db:
        sid = uuid.UUID(session_id)
        bid = uuid.UUID(branch_id)
        start = time.monotonic()
        tid = uuid.UUID(turn_id)
        trace = {"turn":turn_id,"branch":branch_id,"session":session_id,"revision":expected_revision,
                 "attempt":ctx.get("job_try",1)}
        if ctx.get("enqueue_time"):
            trace["queue_ms"]=max(0,int((time.time()-ctx["enqueue_time"].timestamp())*1000))
        facts = list(extracted_facts or [])
        threads = list(extracted_threads or [])
        resolved_ids = list(resolved_thread_ids or [])
        if not facts and not threads and not resolved_ids:
            turn = await db.get(StoryTurn, uuid.UUID(turn_id))
            if (turn is not None and not turn.is_deleted and turn.revision == expected_revision
                    and (turn.narrative_text.strip() or turn.state_block_raw)):
                user_part = ""
                if turn.parent_turn_id is not None:
                    parent = await db.get(StoryTurn, turn.parent_turn_id)
                    if parent is not None and parent.role == "user" and parent.narrative_text.strip():
                        user_part = f"【本轮玩家行动】\n{clip(parent.narrative_text.strip(),800)}\n\n"
                combined = f"{user_part}【本轮角色回复】\n" + _memory_reply(turn, 3180 - len(user_part))
                existing = await retrieve_branch_memory(
                    db,
                    session_id=sid,
                    branch_id=bid,
                    query_text=combined[:400],
                    current_turn_index=turn.turn_index,
                    max_facts=24, before_index=turn.turn_index,
                )
                trace["chars"] = len(combined)
                # No connection or stale ORM identity map held across the upstream request.
                try:
                    facts, threads, resolved_ids = await _call_small_model_memory_extract(
                        db,combined,telemetry=trace,existing_facts=existing.l2_recalled_facts,existing_threads=existing.l3_threads)
                except Exception as exc:
                    import re
                    code = str(exc) if re.fullmatch(r"HTTP \d{3}|missing_model|missing_provider|invalid_json|invalid_items|upstream_error",str(exc)) else type(exc).__name__
                    retry = (code.startswith("HTTP 5") or code in ("TimeoutError","HTTP 429","upstream_error","invalid_json")) and trace["attempt"] < 2 and ctx.get("job_id")
                    trace.update(status="retry" if retry else "failed",error=code)
        await db.rollback()
        # Re-read after the model call, serialize with edits, rewrites and duplicate deliveries.
        # A concurrent next turn holds a KEY SHARE lock on the parent FK.
        # We update JSON only. NO KEY UPDATE protects revisions without blocking that FK.
        lock_start=time.monotonic()
        turn = await db.scalar(select(StoryTurn).where(StoryTurn.id==tid).with_for_update(key_share=True))
        trace["lock_ms"]=int((time.monotonic()-lock_start)*1000)
        if not turn or turn.session_id!=sid or turn.branch_id!=bid or turn.is_deleted or turn.revision!=expected_revision:
            return {"discarded":1,"status":"stale"}
        last=(turn.inspector_json or {}).get("extraction",{})
        if last.get("revision")==expected_revision and last.get("status") in ("ok","empty","filtered"):
            return last
        if "error" in trace:
            res={}
        else:
            res = await apply_async_extraction_if_current(
                db,session_id=sid,branch_id=bid,turn_id=tid,expected_revision=expected_revision,
                extracted_facts=facts,extracted_threads=threads,resolved_thread_ids=resolved_ids)
            changed=any(res.get(field) for field in ("facts_added","threads_added","threads_resolved"))
            trace.update(status="stale" if res.get("discarded") else "ok" if changed else "filtered" if facts or threads or resolved_ids else "empty",
                         facts_received=len(facts),threads_received=len(threads))
        trace.update(res,elapsed_ms=int((time.monotonic()-start)*1000))
        turn.inspector_json={**(turn.inspector_json or {}),"extraction":trace}
        await db.commit()
        logging.getLogger("arq.worker").info("memory %s",trace)
        if trace["status"]=="retry":
            raise Retry(defer=2)
        if trace["status"]=="failed":
            raise RuntimeError("memory extraction failed: "+trace["error"])
        return trace


async def process_image_job_task(ctx: dict[str, Any], *, job_id: str) -> dict[str, Any]:
    """ARQ background task: executes durable Qwen-Image2 -> ComfyUI fallback image job."""
    factory = get_session_factory()
    async with factory() as db:
        job = await db.get(ImageJob, uuid.UUID(job_id))
        if job is None:
            return {"status": "not_found"}
        await run_image_job(db, job)
        await db.commit()
        return {"job_id": str(job.id), "status": job.status, "result_image_url": job.result_image_url}


async def release_expired_holds_cron(ctx: dict[str, Any]) -> dict[str, int]:
    """Periodic ARQ cron job: automatically releases stale WalletHolds past expires_at."""
    factory = get_session_factory()
    released = 0
    async with factory() as db:
        now = utcnow()
        stale = (
            await db.scalars(
                select(WalletHold).where(
                    WalletHold.status == "held",
                    WalletHold.expires_at.is_not(None),
                    WalletHold.expires_at < now,
                )
            )
        ).all()
        for h in stale:
            await release_hold(db, hold_id=h.id, reason="hold_expired_auto_release")
            released += 1
        await db.commit()
    return {"released_holds": released}


class WorkerSettings:
    functions = [extract_turn_memory_job, process_image_job_task, process_theater_asset_job_task, extract_story_v3_wal_task]
    cron_jobs = [cron(release_expired_holds_cron, minute={0, 10, 20, 30, 40, 50})]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 1800
