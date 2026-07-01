"""Call 2: batch LLM annotation for unknown peaks."""

from __future__ import annotations

import csv
import re
from dataclasses import replace
from typing import Dict, List, Optional, Sequence

import pandas as pd

from ms_agent.llm.client import LLMConfig, LLMError, chat_completion
from ms_agent.qual_novel.prompt_templates import output_columns_for_domain
from ms_agent.qual_novel.xlsx_parser import PeakRecord


def _chunk_peaks(peaks: Sequence[PeakRecord], batch_size: int) -> List[List[PeakRecord]]:
    size = max(1, int(batch_size))
    return [list(peaks[i : i + size]) for i in range(0, len(peaks), size)]


def _format_batch_user_message(peaks: Sequence[PeakRecord]) -> str:
    blocks = [p.to_annotation_text() for p in peaks]
    return (
        "请对以下未知峰按专家 prompt 要求完成系统注释，并**仅**输出一张 markdown 表格（含表头行），"
        "列名与 prompt 中要求一致。不要输出多余说明。\n\n"
        + "\n\n---\n\n".join(blocks)
    )


def _extract_markdown_table(text: str) -> Optional[pd.DataFrame]:
    raw = str(text or "").strip()
    if not raw:
        return None

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    table_lines: List[str] = []
    in_table = False
    for ln in lines:
        if "|" in ln:
            in_table = True
            table_lines.append(ln)
        elif in_table:
            break

    if len(table_lines) < 2:
        return None

    cleaned: List[str] = []
    for ln in table_lines:
        if re.match(r"^\|?[\s\-:|]+\|?$", ln):
            continue
        row = ln.strip().strip("|")
        cleaned.append(row)

    if not cleaned:
        return None

    try:
        reader = csv.reader(cleaned, delimiter="|")
        rows = [[c.strip() for c in row] for row in reader if any(c.strip() for c in row)]
    except csv.Error:
        return None
    if len(rows) < 1:
        return None

    header = rows[0]
    data_rows = rows[1:]
    if not data_rows:
        return None
    width = len(header)
    norm_rows = []
    for row in data_rows:
        if len(row) < width:
            row = row + [""] * (width - len(row))
        norm_rows.append(row[:width])
    return pd.DataFrame(norm_rows, columns=header)


def _align_to_columns(df: pd.DataFrame, expected: Sequence[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=list(expected))
    out = df.copy()
    out.columns = [str(c).strip() for c in out.columns]
    rename_map: Dict[str, str] = {}
    exp_lower = {e.lower(): e for e in expected}
    for col in out.columns:
        key = col.lower()
        if key in exp_lower:
            rename_map[col] = exp_lower[key]
    out = out.rename(columns=rename_map)
    for col in expected:
        if col not in out.columns:
            out[col] = ""
    return out[list(expected)]


def annotate_peaks_in_batches(
    *,
    peaks: Sequence[PeakRecord],
    expert_prompt: str,
    domain: str,
    cfg: LLMConfig,
    batch_size: int = 8,
) -> tuple[pd.DataFrame, List[str]]:
    if not cfg.enabled:
        raise LLMError("LLM 未启用，无法执行峰注释")
    if not peaks:
        raise ValueError("峰列表为空")

    expected_cols = output_columns_for_domain(domain)
    llm_cfg = cfg
    if int(cfg.max_tokens) < 8192:
        llm_cfg = replace(cfg, max_tokens=8192)

    log: List[str] = []
    frames: List[pd.DataFrame] = []
    batches = _chunk_peaks(peaks, batch_size)

    for bi, batch in enumerate(batches, start=1):
        ids = ", ".join(str(p.peak_id) for p in batch)
        log.append(f"批次 {bi}/{len(batches)}：峰 ID {ids}")
        user_msg = _format_batch_user_message(batch)
        raw = chat_completion(
            cfg=llm_cfg,
            messages=[
                {"role": "system", "content": expert_prompt},
                {"role": "user", "content": user_msg},
            ],
            json_mode=False,
            disable_thinking=True,
        )
        df_batch = _extract_markdown_table(raw)
        if df_batch is None or df_batch.empty:
            log.append(f"  警告：批次 {bi} 未能解析表格，保留空行占位")
            placeholder = pd.DataFrame([{c: "" for c in expected_cols} for _ in batch])
            placeholder["ID"] = [str(p.peak_id) for p in batch]
            placeholder["precursor m/z"] = [str(p.ms1_mz) for p in batch]
            frames.append(placeholder)
            continue
        aligned = _align_to_columns(df_batch, expected_cols)
        frames.append(aligned)
        log.append(f"  完成：解析 {len(aligned)} 行")

    result = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=expected_cols)
    return result, log

