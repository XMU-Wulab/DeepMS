"""方法学上样方案（由「方法学分析输出Btach模板.xlsx」生成）的读取、批次发现与校验。"""

from __future__ import annotations

import re
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from ms_agent.methodology.scheme_locale import (
    SCHEME_COL_CONCENTRATION,
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
    SCHEME_REQUIRED_COLUMNS,
    normalize_scheme_df,
)
from ms_agent.quant.mrm_extract import discover_mrm_batch_dir_paths
from ms_agent.utils.i18n import t

_BATCH_SHEET_RE = re.compile(r"^Batch(\d+)$", re.IGNORECASE)

SCHEME_MULTICOMPOUND_LOOSE_COLUMNS = (
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
)
@dataclass(frozen=True)
class MethodologyBatchJob:
    """单批方法学分析任务：方案表 + mzML 目录 + 结果输出目录。"""

    batch_name: str  # e.g. Batch1
    batch_index: int
    batch_dir: Path
    result_dir: Path
    scheme_df: pd.DataFrame


def discover_batch_sheet_names(scheme_xlsx: Path) -> List[str]:
    """从上样方案 xlsx 发现 Batch1、Batch2… 工作表（按批号排序）。"""
    xl = pd.ExcelFile(scheme_xlsx)
    names: List[Tuple[int, str]] = []
    for sheet in xl.sheet_names:
        m = _BATCH_SHEET_RE.match(str(sheet).strip())
        if m:
            names.append((int(m.group(1)), sheet))
    return [s for _, s in sorted(names)]


def read_batch_scheme(scheme_xlsx: Path, batch_name: str) -> pd.DataFrame:
    """读取指定 Batch 工作表并校验必需列（支持英文列名，归一化为中文 canonical）。"""
    df = pd.read_excel(scheme_xlsx, sheet_name=batch_name)
    df = normalize_scheme_df(df)
    missing = [c for c in SCHEME_REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"上样方案 {batch_name} 缺少列：{missing}（需与批模板输出列一致）。"
        )
    return df


def read_batch_scheme_loose(scheme_xlsx: Path, batch_name: str) -> pd.DataFrame:
    """读取多待测物进样方案（可无浓度列；浓度由 study 参数 enrichment）。"""
    df = pd.read_excel(scheme_xlsx, sheet_name=batch_name)
    df = normalize_scheme_df(df)
    missing = [c for c in SCHEME_MULTICOMPOUND_LOOSE_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"上样方案 {batch_name} 缺少列：{missing}（多待测物方案至少需进样顺序与样品类型）。"
        )
    if SCHEME_COL_CONCENTRATION in df.columns:
        df = df.drop(columns=[SCHEME_COL_CONCENTRATION])
    return df


def validate_scheme_result_alignment(
    scheme_df: pd.DataFrame,
    n_result_rows: int,
    *,
    batch_name: str = "",
) -> List[str]:
    """校验进样顺序与 result1.csv 行数是否匹配；返回警告列表，严重不匹配则抛错。"""
    warnings: List[str] = []
    label = batch_name or "Batch"
    orders = pd.to_numeric(scheme_df[SCHEME_COL_INJECTION_ORDER], errors="coerce")
    if orders.isna().any():
        raise ValueError(f"{label} 方案表「进样顺序」含非数字。")

    max_order = int(orders.max())
    if max_order > n_result_rows:
        raise ValueError(
            f"{label} 方案最大进样顺序为 {max_order}，但 result1.csv 只有 {n_result_rows} 行；"
            f"请核对 mzML 数量与上样方案是否一致。"
        )
    if max_order < n_result_rows:
        warnings.append(
            f"{label}：result1.csv 有 {n_result_rows} 行，方案最大进样顺序为 {max_order}；"
            f"末尾 {n_result_rows - max_order} 行未在方案中使用。"
        )

    unique_orders = sorted(int(x) for x in orders.unique())
    expected = list(range(1, max_order + 1))
    missing = [x for x in expected if x not in unique_orders]
    if missing:
        preview = missing[:10]
        suffix = "…" if len(missing) > 10 else ""
        warnings.append(
            f"{label}：方案进样顺序存在空缺（1–{max_order} 中缺少：{preview}{suffix}）。"
        )
    return warnings


def parse_scheme_concentration_ug_ml(val: Any) -> Optional[float]:
    """解析方案「浓度 (μg/mL)」；如 ``15 (150/10)`` → 15.0。"""
    if val is None:
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        v = float(val)
        if pd.isna(v):
            return None
        return v
    s = str(val).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    try:
        return float(s.split()[0])
    except (ValueError, IndexError):
        return None


def scheme_sample_type_summary(scheme_df: pd.DataFrame) -> Dict[str, Any]:
    """按样品类型汇总进样数量与浓度（用于方案核对 JSON）。"""
    out: Dict[str, Any] = {}
    for st, g in scheme_df.groupby(SCHEME_COL_SAMPLE_TYPE, sort=False):
        orders = sorted(int(x) for x in g[SCHEME_COL_INJECTION_ORDER].tolist())
        conc: List[float] = []
        for x in g[SCHEME_COL_CONCENTRATION].tolist():
            v = parse_scheme_concentration_ug_ml(x)
            if v is not None:
                conc.append(v)
        out[str(st)] = {"n": int(len(g)), "进样顺序": orders, "浓度": sorted(set(conc))}
    return out


def read_batch_goal_from_info(scheme_xlsx: Path, batch_name: str) -> Optional[str]:
    """从 Info 工作表读取该批实验目的（若存在）。"""
    try:
        info = pd.read_excel(scheme_xlsx, sheet_name="Info")
    except Exception:
        return None
    if "Batch" not in info.columns:
        return None
    goal_col = None
    for c in info.columns:
        if str(c).strip() in ("目的", "目标"):
            goal_col = c
            break
    if goal_col is None:
        return None
    row = info.loc[info["Batch"].astype(str).str.strip() == batch_name]
    if row.empty:
        return None
    val = row.iloc[0][goal_col]
    return None if pd.isna(val) else str(val)


def discover_methodology_batch_jobs(
    data_root: Path,
    scheme_xlsx: Path,
    results_parent: Path,
    *,
    output_language: Optional[str] = None,
    multicompound: bool = False,
) -> List[MethodologyBatchJob]:
    """
    发现可执行的方法学批次：上样方案含 BatchN 工作表 且 数据目录下有同名含 mzML 的文件夹。

    与 ``methodology_analysis_output_batch.py`` 产物约定一致：Batch1/2/3 表行数 = 对应 BatchN 目录 mzML 数。
    """
    scheme_xlsx = scheme_xlsx.expanduser().resolve()
    data_root = data_root.expanduser().resolve()
    results_parent = results_parent.expanduser().resolve()

    sheet_names = discover_batch_sheet_names(scheme_xlsx)
    if not sheet_names:
        raise ValueError(
            t(
                output_language,
                f"上样方案未含 BatchN 工作表：{scheme_xlsx}",
                f"Scheme has no BatchN sheets: {scheme_xlsx}",
            )
        )

    mzml_dirs = {p.name: p for p in discover_mrm_batch_dir_paths(data_root, output_language=output_language)}
    jobs: List[MethodologyBatchJob] = []
    for sheet in sheet_names:
        m = _BATCH_SHEET_RE.match(sheet)
        if not m:
            continue
        batch_dir = mzml_dirs.get(sheet)
        if batch_dir is None:
            continue
        if multicompound:
            scheme_df = read_batch_scheme_loose(scheme_xlsx, sheet)
            if scheme_df.empty:
                continue
        else:
            scheme_df = read_batch_scheme(scheme_xlsx, sheet)
        jobs.append(
            MethodologyBatchJob(
                batch_name=sheet,
                batch_index=int(m.group(1)),
                batch_dir=batch_dir,
                result_dir=(results_parent / f"{sheet}_result").resolve(),
                scheme_df=scheme_df,
            )
        )
    return jobs
