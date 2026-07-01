"""标曲/回算参数表（``Cal_parameters.xlsx``）解析：多待测物、每待测物独立内标。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ms_agent.methodology.scheme_locale import SCHEME_COL_CONCENTRATION
from ms_agent.quant.pk_multicompound_study import normalize_study_concentration_unit
from ms_agent.quant.pk_report import (
    _tpl_get,
    load_pk_analysis_input_template_map,
    parse_linear_sample_weight_value,
)


@dataclass(frozen=True)
class CalAnalyteSpec:
    index: int
    name: str
    precursor_mz: float
    product_mz: float
    cal_concentrations: tuple[float, ...]
    is_name: str
    is_precursor_mz: float
    is_product_mz: float
    linear_sample_weight: Optional[str] = None
    linear_weight_specified: bool = False


@dataclass(frozen=True)
class CalStudySpec:
    analytes: tuple[CalAnalyteSpec, ...]
    concentration_unit: str


def _parse_positive_mz(tpl: dict[str, str], *keys: str, label: str = "") -> float:
    s = _tpl_get(tpl, *keys).strip()
    if not s:
        raise ValueError(f"Cal parameters missing {label or keys[0]!r}.")
    try:
        v = float(s)
    except ValueError as e:
        raise ValueError(f"Cal parameters {label or keys[0]!r} value {s!r} is not numeric.") from e
    if not math.isfinite(v) or v <= 0:
        raise ValueError(f"Cal parameters {label or keys[0]!r} must be a positive m/z; got {s!r}.")
    return v


def _parse_conc(raw: str, *, label: str) -> float:
    s = str(raw or "").strip()
    if not s:
        raise ValueError(f"Cal parameters missing {label}.")
    try:
        v = float(s)
    except ValueError as e:
        raise ValueError(f"Cal parameters {label} value {s!r} is not numeric.") from e
    if not math.isfinite(v):
        raise ValueError(f"Cal parameters {label} must be finite; got {s!r}.")
    return v


def _parse_analyte_linear_weight(tpl: dict[str, str], idx: int, name: str) -> tuple[Optional[str], bool]:
    raw = _tpl_get(tpl, f"Weight_AC{idx}", f"Analyte{idx} Weighting factor").strip()
    if not raw or raw.lower() in {"nan", "na", "n/a"}:
        return None, False
    return parse_linear_sample_weight_value(raw, label=f"Weight_AC{idx} for {name!r}"), True


def _parse_cal_analyte_block(tpl: dict[str, str], idx: int) -> Optional[CalAnalyteSpec]:
    name = _tpl_get(tpl, f"Analyte{idx}").strip()
    if not name:
        return None
    pre = _parse_positive_mz(
        tpl,
        f"Precursor_AC{idx}",
        f"Analyte{idx} precursor m/z",
        label=f"Analyte{idx} precursor m/z",
    )
    prod = _parse_positive_mz(
        tpl,
        f"Product_AC{idx}",
        f"Analyte{idx} product m/z",
        label=f"Analyte{idx} product m/z",
    )
    cals: list[float] = []
    for j in range(1, 9):
        raw = _tpl_get(tpl, f"Cal{j}_AC{idx}", f"Analyte{idx} Calibration standard conc{j}").strip()
        if not raw or raw.lower() in {"nan", "na", "n/a"}:
            continue
        cals.append(_parse_conc(raw, label=f"Cal{j}_AC{idx} for {name!r}"))
    if not cals:
        raise ValueError(f"Analyte{idx} ({name!r}) has no calibration concentrations.")
    is_name = _tpl_get(tpl, f"IS{idx}", f"Internal standard{idx}").strip() or "IS"
    is_pre = _parse_positive_mz(
        tpl,
        f"Precursor_IS{idx}",
        f"IS{idx} precursor m/z",
        label=f"IS{idx} precursor m/z",
    )
    is_prod = _parse_positive_mz(
        tpl,
        f"Product_IS{idx}",
        f"IS{idx} product m/z",
        label=f"IS{idx} product m/z",
    )
    lsw, lsw_specified = _parse_analyte_linear_weight(tpl, idx, name)
    return CalAnalyteSpec(
        index=idx,
        name=name,
        precursor_mz=pre,
        product_mz=prod,
        cal_concentrations=tuple(cals),
        is_name=is_name,
        is_precursor_mz=is_pre,
        is_product_mz=is_prod,
        linear_sample_weight=lsw,
        linear_weight_specified=lsw_specified,
    )


def load_cal_study_spec(path: str | Path) -> CalStudySpec:
    """读取 ``Cal_parameters.xlsx``，解析各待测物 MRM、校准浓度与对应内标。"""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Cal parameters not found: {p}")
    tpl = load_pk_analysis_input_template_map(p)
    if not tpl:
        raise ValueError(f"Cannot parse cal parameters from {p.as_posix()}.")
    unit = normalize_study_concentration_unit(
        _tpl_get(tpl, "Concentration_unit", "浓度单位").strip() or "ng/mL"
    )
    analytes: list[CalAnalyteSpec] = []
    for i in range(1, 33):
        spec = _parse_cal_analyte_block(tpl, i)
        if spec is None:
            if i == 1:
                raise ValueError("Cal parameters contain no Analyte1 entry.")
            break
        analytes.append(spec)
    if not analytes:
        raise ValueError("Cal parameters contain no analytes.")
    return CalStudySpec(analytes=tuple(analytes), concentration_unit=unit)


def enrich_cal_scheme_for_analyte(base_scheme: pd.DataFrame, analyte: CalAnalyteSpec) -> pd.DataFrame:
    """为 4 列进样方案按待测物追加浓度列（仅校正标样）。"""
    df = base_scheme.copy()
    df[SCHEME_COL_CONCENTRATION] = np.nan
    cal_rows = df[df["样品类型"] == "校正标样"].sort_values("进样顺序")
    for i, (idx, _) in enumerate(cal_rows.iterrows()):
        if i < len(analyte.cal_concentrations):
            df.at[idx, SCHEME_COL_CONCENTRATION] = analyte.cal_concentrations[i]
    return df


def effective_cal_linear_sample_weight(analyte: CalAnalyteSpec) -> Optional[str]:
    """待测物已填 ``Weight_AC{n}`` 时用其值；否则 OLS。"""
    if analyte.linear_weight_specified:
        return analyte.linear_sample_weight
    return None
