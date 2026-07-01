"""PK/ISR 进样方案表读取：英文列名与样品类型归一化为内部分析用中文 canonical。"""

from __future__ import annotations

from pathlib import Path
from typing import Union

import pandas as pd

from ms_agent.methodology.scheme_locale import (
    SCHEME_COL_CONCENTRATION,
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
    normalize_scheme_df,
)
from ms_agent.utils import quant_log as qlog

ICH_M10_COL = "ICH M10要求与说明"

QUANT_SCHEME_REQUIRED_COLUMNS = (
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
    SCHEME_COL_CONCENTRATION,
    ICH_M10_COL,
)

QUANT_SCHEME_MULTICOMPOUND_REQUIRED_COLUMNS = (
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
    ICH_M10_COL,
)


def read_quant_injection_scheme_df(
    path: Union[str, Path],
    *,
    sheet_name: Union[int, str] = 0,
    output_language: str = "zh",
    batch_label: str = "PKBatch",
) -> tuple[Optional[pd.DataFrame], Optional[str]]:
    """读取进样方案 xlsx 并归一化列名/样品类型；缺列时返回 ``(None, error)``。"""
    scheme_df = normalize_scheme_df(pd.read_excel(path, sheet_name=sheet_name))
    for col in QUANT_SCHEME_REQUIRED_COLUMNS:
        if col not in scheme_df.columns:
            return None, qlog.ql(
                output_language,
                f"上样表缺少列 {col!r}（须与 {batch_label} 进样表一致）。",
                f"Scheme sheet missing column {col!r} (must match {batch_label} template).",
            )
    return scheme_df, None


def read_pk_multicompound_injection_scheme_df(
    path: Union[str, Path],
    *,
    sheet_name: Union[int, str] = 0,
    output_language: str = "zh",
    batch_label: str = "PKBatch",
) -> tuple[Optional[pd.DataFrame], Optional[str]]:
    """读取多物质 PK 进样方案（4 列，无浓度列）。"""
    scheme_df = normalize_scheme_df(pd.read_excel(path, sheet_name=sheet_name))
    for col in QUANT_SCHEME_MULTICOMPOUND_REQUIRED_COLUMNS:
        if col not in scheme_df.columns:
            return None, qlog.ql(
                output_language,
                f"多物质上样表缺少列 {col!r}（须为 4 列 PKBatch 进样表，浓度由 study parameters 提供）。",
                f"Multicompound scheme missing column {col!r} "
                f"(expected 4-column PKBatch table; concentrations come from study parameters).",
            )
    if SCHEME_COL_CONCENTRATION in scheme_df.columns:
        scheme_df = scheme_df.drop(columns=[SCHEME_COL_CONCENTRATION])
    return scheme_df, None
