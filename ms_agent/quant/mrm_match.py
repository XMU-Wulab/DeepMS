"""MRM 离子对匹配与 result1.csv 提峰：参数表 m/z 与数据允许 ±0.2 Da 容差。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Union

import numpy as np
import pandas as pd

# 母离子、子离子均在此绝对容差内视为同一 transition（方法学 / 药代 / ISR / 标曲共用）
MRM_MZ_MATCH_ATOL = 0.2
MRM_MZ_MATCH_RTOL = 1e-5


def mrm_mz_match(a: float, b: float) -> bool:
    return bool(
        np.isclose(a, b, rtol=MRM_MZ_MATCH_RTOL, atol=MRM_MZ_MATCH_ATOL)
    )


def classify_peak_role(
    precursor,
    product,
    AC_precursor,
    AC_product,
    IS_precursor,
    IS_product,
) -> str:
    if mrm_mz_match(precursor, AC_precursor) and mrm_mz_match(product, AC_product):
        return "AC"
    if mrm_mz_match(precursor, IS_precursor) and mrm_mz_match(product, IS_product):
        return "IS"
    return "unknown"


def process_batch(
    csv_path: Union[str, Path],
    AC_precursor: float,
    AC_product: float,
    IS_precursor: float,
    IS_product: float,
) -> pd.DataFrame:
    """从 R ``result1.csv`` 宽表按 MRM 四元组提取待测物/内标峰面积。"""
    df = pd.read_csv(csv_path)
    pattern = re.compile(r"precursor_(\d+)")
    indices = sorted(
        int(pattern.match(col).group(1))
        for col in df.columns
        if pattern.match(col)
    )
    df["PeakArea_AC"] = np.nan
    df["PeakArea_IS"] = np.nan
    ac_peak_indices: list[float] = []
    is_peak_indices: list[float] = []

    for row_idx in df.index:
        ac_peak_index = np.nan
        is_peak_index = np.nan

        for i in indices:
            precursor = df.at[row_idx, f"precursor_{i}"]
            product = df.at[row_idx, f"product_{i}"]
            peak_role = classify_peak_role(
                precursor,
                product,
                AC_precursor,
                AC_product,
                IS_precursor,
                IS_product,
            )
            if peak_role == "AC":
                df.at[row_idx, "PeakArea_AC"] = df.at[row_idx, f"PeakArea_{i}"]
                ac_peak_index = i
            elif peak_role == "IS":
                df.at[row_idx, "PeakArea_IS"] = df.at[row_idx, f"PeakArea_{i}"]
                is_peak_index = i

        ac_peak_indices.append(ac_peak_index)
        is_peak_indices.append(is_peak_index)

    df["AC_peak_index"] = ac_peak_indices
    df["IS_peak_index"] = is_peak_indices

    return df[["file", "PeakArea_AC", "PeakArea_IS", "AC_peak_index", "IS_peak_index"]]
