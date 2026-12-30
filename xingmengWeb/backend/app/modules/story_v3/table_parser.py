"""ST Short-Term & Long-Term Memory Table Parser, Scanner-Cleaner, and Display Splicer.

Handles real SillyTavern card conventions without mutating raw display HTML:
  1. `<details>` status panels with HTML `<table>`, Markdown pipe tables, or numbered/bullet lists
     under 短期记忆 / 长期记忆 / Short-Term / Long-Term sections.
  2. Dedicated XML blocks `<short_term_memory>`, `<long_term_memory>`, `<短期记忆>`, `<长期记忆>`,
     and Xingmeng incremental delta blocks `<xm_memory_delta>`.
  3. ST `stat_data` memory arrays (`短期记忆` / `长期记忆` / `short_term_memory` / `long_term_memory`).
  4. Display Splicing: when Incremental Managed Mode is active (AI only outputs the 1 newly added row),
     deterministically splices archived historical long-term rows back into the display copy so players
     still see the complete, ordered memory table right inside every AI reply's status panel!
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.memory.parser import is_memory, panels, plain

_SHORT_HEADER_RE = re.compile(r"(?:短期记忆|近期记忆|当前记忆|short[\s_-]*term[\s_-]*memory)", re.I)
_LONG_HEADER_RE = re.compile(r"(?:长期记忆|历史记忆|远期记忆|永久记忆|long[\s_-]*term[\s_-]*memory)", re.I)
_MEM_TAG_RE = re.compile(
    r"<(short_term_memory|long_term_memory|短期记忆|长期记忆|xm_memory_delta|note|tantei_notes)\b[^>]*>(.*?)</\1\s*>",
    re.I | re.S,
)
_TABLE_RE = re.compile(r"<table\b[^>]*>(.*?)</table\s*>", re.I | re.S)
_TR_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.I | re.S)
_CELL_RE = re.compile(r"<t[hd]\b[^>]*>(.*?)</t[hd]\s*>", re.I | re.S)
_MD_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_SUMMARY_TAG_RE = re.compile(r"<summary\b[^>]*>(.*?)</summary\s*>", re.I | re.S)
_MEMORY_STATE_KEYS = {
    "短期记忆",
    "长期记忆",
    "短期记忆表",
    "长期记忆表",
    "记忆表",
    "short_term_memory",
    "long_term_memory",
    "short_memory",
    "long_memory",
}
_ENTITY_HINT_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9·#-]{2,16}")


@dataclass
class ExtractedMemoryRow:
    tier: str  # "short" | "long"
    table_name: str
    seq_no: int
    turn_range: str
    summary_text: str
    raw_row: dict[str, Any] = field(default_factory=dict)
    entities: list[str] = field(default_factory=list)
    is_delta: bool = False


@dataclass
class ParsedMemoryTables:
    short_rows: list[ExtractedMemoryRow] = field(default_factory=list)
    long_rows: list[ExtractedMemoryRow] = field(default_factory=list)
    is_incremental_delta: bool = False
    has_memory_section: bool = False


def _clean_cell(val: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", val or "")).split()).strip()


def _extract_entities_quick(text: str) -> list[str]:
    """Lightweight deterministic token extractor for indexing cold rows (no LLM call)."""
    stop = {"短期记忆", "长期记忆", "第", "轮", "回合", "剧情", "摘要", "记录", "事件", "时间", "地点", "人物", "备注", "状态"}
    out: list[str] = []
    for m in _ENTITY_HINT_RE.findall(text or ""):
        tok = m.strip("#-·")
        if len(tok) < 2 or tok in stop or tok.isdigit():
            continue
        if tok not in out:
            out.append(tok)
        if len(out) >= 16:
            break
    return out


def _parse_html_table_rows(table_html: str, tier: str, table_name: str, is_delta: bool = False) -> list[ExtractedMemoryRow]:
    tr_chunks = _TR_RE.findall(table_html)
    raw_rows = [[_clean_cell(c) for c in _CELL_RE.findall(tr)] for tr in tr_chunks]
    paired = [(tr, cells) for tr, cells in zip(tr_chunks, raw_rows, strict=False) if any(cells)]
    if not paired:
        return []

    headers: list[str] = []
    first_tr, first_cells = paired[0]
    first_joined = " ".join(first_cells)
    is_header_row = bool(re.search(r"<th\b", first_tr, re.I)) or (
        all(len(c) <= 18 for c in first_cells)
        and any(k in first_joined for k in ("序号", "编号", "轮", "时间", "事件", "内容", "摘要", "人物", "地点", "记忆", "#"))
    )
    if is_header_row:
        headers = first_cells
        data_rows = [cells for _, cells in paired[1:]]
    else:
        data_rows = [cells for _, cells in paired]
    if not data_rows:
        return []

    out: list[ExtractedMemoryRow] = []
    for idx, cells in enumerate(data_rows, start=1):
        row_dict = {
            (headers[i] if i < len(headers) and headers[i] else f"col_{i + 1}"): cell
            for i, cell in enumerate(cells)
        }
        seq = idx
        turn_range = ""
        text_parts: list[str] = []
        for i, cell in enumerate(cells):
            if not cell:
                continue
            hdr = headers[i] if i < len(headers) else ""
            if i == 0 and re.fullmatch(r"#?\d{1,5}", cell):
                seq = int(cell.lstrip("#"))
                continue
            if any(k in hdr for k in ("轮", "时间", "阶段", "周期")) or re.fullmatch(r"第?\d+(?:[-~至]\d+)?[轮回]?", cell):
                turn_range = cell
                continue
            text_parts.append(cell)
        summary = " | ".join(text_parts).strip() or " | ".join(c for c in cells if c).strip()
        if not summary or summary in ("无", "空", "暂无", "-", "—"):
            continue
        out.append(
            ExtractedMemoryRow(
                tier=tier,
                table_name=table_name,
                seq_no=seq,
                turn_range=turn_range,
                summary_text=summary[:600],
                raw_row=row_dict,
                entities=_extract_entities_quick(summary),
                is_delta=is_delta,
            )
        )
    return out


def _parse_text_lines_rows(text: str, tier: str, table_name: str, is_delta: bool = False) -> list[ExtractedMemoryRow]:
    """Parse Markdown pipe tables or numbered/bullet lines inside a memory section."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out: list[ExtractedMemoryRow] = []
    md_headers: list[str] = []
    seq_auto = 1

    for ln in lines:
        if _MD_SEP_RE.match(ln):
            continue
        if ln.startswith("|") and ln.count("|") >= 2:
            cells = [_clean_cell(c) for c in ln.strip("|").split("|")]
            if not md_headers and any(
                k in " ".join(cells) for k in ("序号", "编号", "轮", "时间", "事件", "内容", "摘要", "人物", "地点", "记忆")
            ):
                md_headers = cells
                continue
            row_dict = {
                (md_headers[i] if i < len(md_headers) and md_headers[i] else f"col_{i + 1}"): c
                for i, c in enumerate(cells)
            }
            seq = seq_auto
            turn_range = ""
            parts: list[str] = []
            for i, c in enumerate(cells):
                if not c:
                    continue
                if i == 0 and re.fullmatch(r"#?\d{1,5}", c):
                    seq = int(c.lstrip("#"))
                    continue
                if re.fullmatch(r"第?\d+(?:[-~至]\d+)?[轮回]?", c):
                    turn_range = c
                    continue
                parts.append(c)
            summary = " | ".join(parts).strip()
            if summary and summary not in ("无", "空", "暂无", "-", "—"):
                out.append(
                    ExtractedMemoryRow(
                        tier=tier,
                        table_name=table_name,
                        seq_no=seq,
                        turn_range=turn_range,
                        summary_text=summary[:600],
                        raw_row=row_dict,
                        entities=_extract_entities_quick(summary),
                        is_delta=is_delta,
                    )
                )
                seq_auto = max(seq_auto + 1, seq + 1)
            continue

        # Numbered / bulleted line (e.g. "1. [第3轮] ..." or "- [长期] ...")
        m = re.match(r"^(?:[-*•]|(\d{1,4})[.)、])\s*(.+)$", ln)
        if m:
            seq = int(m.group(1)) if m.group(1) else seq_auto
            body = _clean_cell(m.group(2))
            if not body or body in ("无", "空", "暂无", "-", "—"):
                continue
            tr_m = re.match(r"^[\[【(（](第?\d+(?:[-~至]\d+)?[轮回]?)[\]】)）]\s*(.+)$", body)
            turn_range = tr_m.group(1) if tr_m else ""
            summary = tr_m.group(2) if tr_m else body
            out.append(
                ExtractedMemoryRow(
                    tier=tier,
                    table_name=table_name,
                    seq_no=seq,
                    turn_range=turn_range,
                    summary_text=summary[:600],
                    raw_row={"text": body},
                    entities=_extract_entities_quick(summary),
                    is_delta=is_delta,
                )
            )
            seq_auto = max(seq_auto + 1, seq + 1)
    return out


def _parse_section_block(block_html: str, default_tier: str, default_name: str, is_delta: bool = False) -> list[ExtractedMemoryRow]:
    tables = list(_TABLE_RE.finditer(block_html))
    if tables:
        rows: list[ExtractedMemoryRow] = []
        for tb in tables:
            rows.extend(_parse_html_table_rows(tb.group(1), default_tier, default_name, is_delta=is_delta))
        return rows
    stripped = re.sub(r"<br\s*/?>", "\n", block_html, flags=re.I)
    stripped = re.sub(r"</(?:p|div|li|tr|h[1-6])>", "\n", stripped, flags=re.I)
    stripped = re.sub(r"<[^>]+>", "", stripped)
    return _parse_text_lines_rows(html.unescape(stripped), default_tier, default_name, is_delta=is_delta)


def _split_mixed_panel(inner_html: str, is_delta: bool = False) -> tuple[list[ExtractedMemoryRow], list[ExtractedMemoryRow]]:
    """Split a combined status panel that contains both 短期记忆 and 长期记忆 sections."""
    markers: list[tuple[int, int, str, str]] = []
    for m in _SHORT_HEADER_RE.finditer(inner_html):
        markers.append((m.start(), m.end(), "short", "短期记忆"))
    for m in _LONG_HEADER_RE.finditer(inner_html):
        markers.append((m.start(), m.end(), "long", "长期记忆"))
    markers.sort(key=lambda x: x[0])

    # Deduplicate adjacent header hits within 24 chars of the same tier
    dedup: list[tuple[int, int, str, str]] = []
    for item in markers:
        if dedup and dedup[-1][2] == item[2] and item[0] - dedup[-1][1] < 24:
            continue
        dedup.append(item)

    short_rows: list[ExtractedMemoryRow] = []
    long_rows: list[ExtractedMemoryRow] = []
    for i, (_, end_pos, tier, name) in enumerate(dedup):
        next_start = dedup[i + 1][0] if i + 1 < len(dedup) else len(inner_html)
        chunk = inner_html[end_pos:next_start]
        parsed = _parse_section_block(chunk, tier, name, is_delta=is_delta)
        if tier == "short":
            short_rows.extend(parsed)
        else:
            long_rows.extend(parsed)
    return short_rows, long_rows


def parse_st_memory_tables(raw_content: str, stat_data: dict[str, Any] | None = None) -> ParsedMemoryTables:
    """Extract short-term and long-term memory rows from ST status panels, XML tags, or stat_data."""
    res = ParsedMemoryTables()
    text = raw_content or ""

    # 1. Explicit XML memory tags & incremental delta tags
    for m in _MEM_TAG_RE.finditer(text):
        tag = m.group(1).lower()
        body = m.group(2)
        res.has_memory_section = True
        if tag == "xm_memory_delta":
            res.is_incremental_delta = True
            s_rows, l_rows = _split_mixed_panel(body, is_delta=True)
            if not s_rows and not l_rows:
                # Single-line delta convention: "[短期] ..." or "[长期] ..."
                for ln in body.splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    if re.match(r"^[\[【]?(?:长期|LTM|long)[\]】:\s：]", ln, re.I):
                        cleaned = re.sub(r"^[\[【]?(?:长期记忆?|LTM|long)[\]】:\s：]+", "", ln, flags=re.I).strip()
                        if cleaned:
                            l_rows.append(
                                ExtractedMemoryRow(
                                    tier="long",
                                    table_name="长期记忆",
                                    seq_no=len(l_rows) + 1,
                                    turn_range="",
                                    summary_text=cleaned[:600],
                                    raw_row={"text": cleaned},
                                    entities=_extract_entities_quick(cleaned),
                                    is_delta=True,
                                )
                            )
                    else:
                        cleaned = re.sub(r"^[\[【]?(?:短期记忆?|STM|short)[\]】:\s：]+", "", ln, flags=re.I).strip()
                        if cleaned:
                            s_rows.append(
                                ExtractedMemoryRow(
                                    tier="short",
                                    table_name="短期记忆",
                                    seq_no=len(s_rows) + 1,
                                    turn_range="",
                                    summary_text=cleaned[:600],
                                    raw_row={"text": cleaned},
                                    entities=_extract_entities_quick(cleaned),
                                    is_delta=True,
                                )
                            )
            res.short_rows.extend(s_rows)
            res.long_rows.extend(l_rows)
        elif tag in ("short_term_memory", "短期记忆"):
            res.short_rows.extend(_parse_section_block(body, "short", "短期记忆"))
        elif tag in ("long_term_memory", "长期记忆"):
            res.long_rows.extend(_parse_section_block(body, "long", "长期记忆"))
        elif tag in ("note", "tantei_notes"):
            # Generic ST narrative note / detective board blocks (e.g. `<note>` event list, `<tantei_notes>` YAML clues)
            cleaned_body = re.sub(r"```(?:yaml|yml|markdown|md|text)?\s*|```", "", body, flags=re.I)
            cleaned_body = re.sub(r"<br\s*/?>", "\n", cleaned_body, flags=re.I)
            parsed_notes = _parse_text_lines_rows(cleaned_body, "short", "剧情笔记")
            if not parsed_notes:
                # Extract key: value clue lines from YAML-like note blocks
                for idx, ln in enumerate(cleaned_body.splitlines(), start=1):
                    s = _clean_cell(ln).lstrip("-•* ").strip()
                    if len(s) >= 8 and not s.endswith(":") and not s.endswith("："):
                        if any(k in s for k in ("线索", "事件", "发现", "委托", "密码", "暗号", "地点", "人物", "推理", "已解", "观察")):
                            parsed_notes.append(
                                ExtractedMemoryRow(
                                    tier="short",
                                    table_name="剧情笔记",
                                    seq_no=idx,
                                    turn_range="",
                                    summary_text=s[:600],
                                    raw_row={"text": s},
                                    entities=_extract_entities_quick(s),
                                )
                            )
            res.short_rows.extend(parsed_notes[:12])

    # 2. `<details>` status panels (handles both standalone memory panels AND combined status panels!)
    for _, _, block in panels(text):
        has_short = bool(_SHORT_HEADER_RE.search(block))
        has_long = bool(_LONG_HEADER_RE.search(block))
        if not (has_short or has_long or is_memory(block)):
            continue
        res.has_memory_section = True
        inner = block[block.index(">") + 1 : block.lower().rfind("</details")]
        title_m = _SUMMARY_TAG_RE.search(inner)
        title = plain(title_m.group(1)) if title_m else ""
        body_wo_title = inner[title_m.end() :] if title_m else inner

        if has_short and has_long:
            s_rows, l_rows = _split_mixed_panel(body_wo_title)
            res.short_rows.extend(s_rows)
            res.long_rows.extend(l_rows)
        elif has_long or _LONG_HEADER_RE.search(title):
            res.long_rows.extend(_parse_section_block(body_wo_title, "long", "长期记忆"))
        elif has_short or _SHORT_HEADER_RE.search(title):
            res.short_rows.extend(_parse_section_block(body_wo_title, "short", "短期记忆"))
        else:
            # Generic memory panel -> treat as long-term archive
            res.long_rows.extend(_parse_section_block(body_wo_title, "long", title or "记忆"))

    # 3. ST `stat_data` arrays (e.g. MVU / UpdateVariable memory lists)
    if isinstance(stat_data, dict):
        for k, v in stat_data.items():
            if not isinstance(v, list):
                continue
            kl = str(k).lower()
            if _LONG_HEADER_RE.search(str(k)) or kl in ("long_term_memory", "long_memory"):
                res.has_memory_section = True
                for idx, item in enumerate(v, start=1):
                    txt = _clean_cell(str(item)) if not isinstance(item, dict) else " | ".join(
                        f"{ik}:{iv}" for ik, iv in item.items() if iv not in (None, "")
                    )
                    if txt:
                        res.long_rows.append(
                            ExtractedMemoryRow(
                                tier="long",
                                table_name=str(k),
                                seq_no=idx,
                                turn_range="",
                                summary_text=txt[:600],
                                raw_row=item if isinstance(item, dict) else {"text": txt},
                                entities=_extract_entities_quick(txt),
                            )
                        )
            elif _SHORT_HEADER_RE.search(str(k)) or kl in ("short_term_memory", "short_memory"):
                res.has_memory_section = True
                for idx, item in enumerate(v, start=1):
                    txt = _clean_cell(str(item)) if not isinstance(item, dict) else " | ".join(
                        f"{ik}:{iv}" for ik, iv in item.items() if iv not in (None, "")
                    )
                    if txt:
                        res.short_rows.append(
                            ExtractedMemoryRow(
                                tier="short",
                                table_name=str(k),
                                seq_no=idx,
                                turn_range="",
                                summary_text=txt[:600],
                                raw_row=item if isinstance(item, dict) else {"text": txt},
                                entities=_extract_entities_quick(txt),
                            )
                        )

    return res


def strip_memory_sections_for_prompt(text: str) -> str:
    """Remove redundant memory panels/tags from historical turns' prompt copies and Worldbook scans.

    NEVER mutates stored display raw_content! Keeps non-memory status panels (e.g. HP/coins) intact.
    """
    if not text:
        return ""
    cleaned = _MEM_TAG_RE.sub("", text)
    parts: list[str] = []
    pos = 0
    for start, end, block in panels(cleaned):
        parts.append(cleaned[pos:start])
        pos = end
        if is_memory(block):
            continue
        # If a combined status panel embeds a memory sub-section, strip only the memory sub-tables
        # while keeping outfit/HP/coins intact!
        if _SHORT_HEADER_RE.search(block) or _LONG_HEADER_RE.search(block):
            inner_start = block.index(">") + 1
            inner_end = block.lower().rfind("</details")
            inner = block[inner_start:inner_end]
            # Remove any HTML table immediately following a 短期/长期记忆 header
            inner = re.sub(
                r"(?:<[^>]+>)*\s*(?:短期记忆|长期记忆|short[\s_-]*term[\s_-]*memory|long[\s_-]*term[\s_-]*memory)[^<]*(?:</[^>]+>)*\s*<table\b[^>]*>.*?</table\s*>",
                "",
                inner,
                flags=re.I | re.S,
            )
            parts.append(block[:inner_start] + inner + block[inner_end:])
        else:
            parts.append(block)
    parts.append(cleaned[pos:])
    return re.sub(r"\n{3,}", "\n\n", "".join(parts)).strip()


def strip_memory_arrays_from_state(state: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of ST `stat_data` without unbounded memory arrays for prompt injection."""
    if not isinstance(state, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in state.items():
        if k in _MEMORY_STATE_KEYS or _SHORT_HEADER_RE.search(str(k)) or _LONG_HEADER_RE.search(str(k)):
            continue
        out[k] = v
    return out


def splice_full_memory_table_for_display(
    raw_content: str,
    *,
    all_long_rows: list[dict[str, Any]],
    active_short_rows: list[dict[str, Any]],
    new_row_ids: set[str] | None = None,
) -> str:
    """For Incremental Managed Mode: deterministically splice full archived long-term + active short-term
    tables into the display copy so players can inspect EVERY row right inside the AI reply's status panel,
    with newly added rows subtly marked as `[本轮新增]`, while AI only had to output 1 incremental line!
    """
    new_ids = new_row_ids or set()
    if not all_long_rows and not active_short_rows:
        return raw_content

    def _render_rows_html(rows: list[dict[str, Any]], empty_hint: str) -> str:
        if not rows:
            return f"<tr><td colspan=\"3\">{empty_hint}</td></tr>"
        trs: list[str] = []
        for r in rows:
            rid = str(r.get("id") or "")
            is_new = rid in new_ids
            badge = " <strong>[本轮新增]</strong>" if is_new else ""
            row_attr = ' data-xm-new="1"' if is_new else ""
            seq = html.escape(str(r.get("seq_no", "")))
            tr_txt = html.escape(str(r.get("turn_range") or ""))
            body = html.escape(str(r.get("summary_text") or ""))
            trs.append(f"<tr{row_attr}><td>#{seq}</td><td>{tr_txt}</td><td>{body}{badge}</td></tr>")
        return "\n".join(trs)

    spliced_panel = (
        '<details data-xm-managed-memory="1">\n'
        f"<summary>记忆表格（长期 {len(all_long_rows)} 条 / 短期 {len(active_short_rows)} 条）</summary>\n"
        "<h4>长期记忆</h4>\n"
        "<table><thead><tr><th>编号</th><th>轮次</th><th>内容</th></tr></thead><tbody>\n"
        f"{_render_rows_html(all_long_rows, '暂无归档长期记忆')}\n"
        "</tbody></table>\n"
        "<h4>短期记忆</h4>\n"
        "<table><thead><tr><th>编号</th><th>轮次</th><th>内容</th></tr></thead><tbody>\n"
        f"{_render_rows_html(active_short_rows, '当前短期记忆已归档清空')}\n"
        "</tbody></table>\n"
        "</details>"
    )

    if "<xm_memory_delta" in raw_content.lower():
        return re.sub(
            r"<xm_memory_delta\b[^>]*>.*?</xm_memory_delta\s*>",
            spliced_panel,
            raw_content,
            flags=re.I | re.S,
        )
    return raw_content.rstrip() + "\n\n" + spliced_panel
