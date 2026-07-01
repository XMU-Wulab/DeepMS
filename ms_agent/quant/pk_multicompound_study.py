"""多物质 PK 分析输入模板（``PK_analysis_input_template_multicompound.xlsx``）解析。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ms_agent.methodology.scheme_locale import SCHEME_COL_CONCENTRATION
from ms_agent.quant.pk_report import (
    _tpl_get,
    linear_sample_weight_from_pk_template_map,
    load_pk_analysis_input_template_map,
    parse_linear_sample_weight_value,
)


@dataclass(frozen=True)
class AnalyteSpec:
    index: int
    name: str
    precursor_mz: float
    product_mz: float
    cal_concentrations: tuple[float, ...]
    lqc_conc: float
    mqc_conc: float
    hqc_conc: float
    is_name: str
    is_precursor_mz: float
    is_product_mz: float
    linear_sample_weight: Optional[str] = None
    linear_weight_specified: bool = False


@dataclass(frozen=True)
class MulticompoundStudySpec:
    analytes: tuple[AnalyteSpec, ...]
    linear_sample_weight: Optional[str]
    concentration_unit: str


def _parse_analyte_linear_weight(tpl: dict[str, str], idx: int, name: str) -> tuple[Optional[str], bool]:
    """
    读取 ``Weight_AC{idx}``。返回 (权重, 是否已在模板中指定)。
    未填/空白 → (None, False)；显式无/OLS → (None, True)。
    """
    raw = _tpl_get(tpl, f"Weight_AC{idx}", f"Analyte{idx} Weighting factor").strip()
    if not raw or raw.lower() in {"nan", "na", "n/a"}:
        return None, False
    return parse_linear_sample_weight_value(raw, label=f"Weight_AC{idx} for {name!r}"), True


def effective_linear_sample_weight(analyte: AnalyteSpec, study: MulticompoundStudySpec) -> Optional[str]:
    """待测物已填 ``Weight_AC{n}`` 时用其值；否则回退 study 级全局权重（旧表）。"""
    if analyte.linear_weight_specified:
        return analyte.linear_sample_weight
    return study.linear_sample_weight


def normalize_study_concentration_unit(unit: str) -> str:
    """归一化 study 参数表中的浓度单位字符串（不做数值换算）。"""
    u = str(unit or "").strip()
    if not u:
        return "ng/mL"
    u_lower = u.lower().replace(" ", "")
    if u_lower in {"ng/ml", "ng/ml"} or "ng/ml" in u_lower:
        return "ng/mL"
    if u_lower in {"μg/ml", "ug/ml", "µg/ml", "mcg/ml"}:
        return "μg/mL"
    if u_lower in {"mg/ml"}:
        return "mg/mL"
    if u_lower in {"pg/ml"}:
        return "pg/mL"
    return u


def _parse_positive_mz(tpl: dict[str, str], *keys: str, label: str = "") -> float:
    s = _tpl_get(tpl, *keys).strip()
    if not s:
        raise ValueError(f"Study parameters missing {label or keys[0]!r}.")
    try:
        v = float(s)
    except ValueError as e:
        raise ValueError(f"Study parameters {label or keys[0]!r} value {s!r} is not numeric.") from e
    if not math.isfinite(v) or v <= 0:
        raise ValueError(f"Study parameters {label or keys[0]!r} must be a positive m/z; got {s!r}.")
    return v


def _parse_conc(raw: str, *, label: str) -> float:
    s = str(raw or "").strip()
    if not s:
        raise ValueError(f"Study parameters missing {label}.")
    try:
        v = float(s)
    except ValueError as e:
        raise ValueError(f"Study parameters {label} value {s!r} is not numeric.") from e
    if not math.isfinite(v):
        raise ValueError(f"Study parameters {label} must be finite; got {s!r}.")
    return v


def _parse_analyte_is(
    tpl: dict[str, str],
    idx: int,
    *,
    analyte_name: str,
) -> tuple[str, float, float]:
    """读取待测物对应内标 ``IS{idx}`` / ``Precursor_IS{idx}`` / ``Product_IS{idx}``；缺省回退旧版全局 IS 行。"""
    is_name = _tpl_get(tpl, f"IS{idx}", f"Internal standard{idx}").strip()
    pre_raw = _tpl_get(tpl, f"Precursor_IS{idx}", f"IS{idx} precursor m/z").strip()
    prod_raw = _tpl_get(tpl, f"Product_IS{idx}", f"IS{idx} product m/z").strip()
    if not (pre_raw and prod_raw):
        pre_raw = pre_raw or _tpl_get(tpl, "Precursor_IS", "IS precursor m/z").strip()
        prod_raw = prod_raw or _tpl_get(tpl, "Product_IS", "IS product m/z").strip()
        if not (pre_raw and prod_raw):
            raise ValueError(
                f"Study parameters missing IS MRM for Analyte{idx} ({analyte_name!r}); "
                f"expected IS{idx}/Precursor_IS{idx}/Product_IS{idx} or legacy Precursor_IS/Product_IS."
            )
        is_name = is_name or _tpl_get(tpl, "IS", "Internal standard", "内标物").strip() or "IS"
    else:
        is_name = is_name or "IS"
    try:
        is_pre = float(pre_raw)
        is_prod = float(prod_raw)
    except ValueError as e:
        raise ValueError(
            f"Study parameters IS m/z for Analyte{idx} ({analyte_name!r}) is not numeric."
        ) from e
    if not math.isfinite(is_pre) or is_pre <= 0 or not math.isfinite(is_prod) or is_prod <= 0:
        raise ValueError(
            f"Study parameters IS m/z for Analyte{idx} ({analyte_name!r}) must be positive finite values."
        )
    return is_name, is_pre, is_prod


def _parse_analyte_block(tpl: dict[str, str], idx: int) -> Optional[AnalyteSpec]:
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
        cals.append(_parse_conc(raw, label=f"Cal{j}_AC{idx} for {name!r}"))
    lqc = _parse_conc(_tpl_get(tpl, f"LQC_AC{idx}", f"Analyte{idx} LQC").strip(), label=f"LQC_AC{idx}")
    mqc = _parse_conc(_tpl_get(tpl, f"MQC_AC{idx}", f"Analyte{idx} MQC").strip(), label=f"MQC_AC{idx}")
    hqc = _parse_conc(_tpl_get(tpl, f"HQC_AC{idx}", f"Analyte{idx} HQC").strip(), label=f"HQC_AC{idx}")
    lsw, lsw_specified = _parse_analyte_linear_weight(tpl, idx, name)
    is_name, is_pre, is_prod = _parse_analyte_is(tpl, idx, analyte_name=name)
    return AnalyteSpec(
        index=idx,
        name=name,
        precursor_mz=pre,
        product_mz=prod,
        cal_concentrations=tuple(cals),
        lqc_conc=lqc,
        mqc_conc=mqc,
        hqc_conc=hqc,
        is_name=is_name,
        is_precursor_mz=is_pre,
        is_product_mz=is_prod,
        linear_sample_weight=lsw,
        linear_weight_specified=lsw_specified,
    )


def load_multicompound_study_spec(path: str | Path) -> MulticompoundStudySpec:
    """读取 ``PK_analysis_input_template_multicompound.xlsx``，解析各待测物 MRM/QC/校准浓度与对应内标。"""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Multicompound study parameters not found: {p}")
    tpl = load_pk_analysis_input_template_map(p)
    if not tpl:
        raise ValueError(f"Cannot parse study parameters from {p.as_posix()}.")
    unit = normalize_study_concentration_unit(
        _tpl_get(tpl, "Concentration_unit", "浓度单位").strip() or "ng/mL"
    )
    analytes: list[AnalyteSpec] = []
    for i in range(1, 33):
        spec = _parse_analyte_block(tpl, i)
        if spec is None:
            if i == 1:
                raise ValueError("Study parameters contain no Analyte1 entry.")
            break
        analytes.append(spec)
    if not analytes:
        raise ValueError("Study parameters contain no analytes.")
    # 全局权重（旧版单表）：仅作各待测物未填 Weight_AC{n} 时的回退
    try:
        lsw_fallback = linear_sample_weight_from_pk_template_map(tpl)
    except ValueError:
        lsw_fallback = None
    return MulticompoundStudySpec(
        analytes=tuple(analytes),
        linear_sample_weight=lsw_fallback,
        concentration_unit=unit,
    )


def enrich_pk_scheme_for_analyte(base_scheme: pd.DataFrame, analyte: AnalyteSpec) -> pd.DataFrame:
    """
    为 4 列进样方案按待测物追加浓度列（校正/QC 从 study 参数映射，**数值与 study 单位一致，不换算**）。

    内部列名沿用 ``SCHEME_COL_CONCENTRATION``（``浓度 (μg/mL)``）以兼容 ``pk_analyze`` 管线；仅列名 legacy，数值单位为 study 表指定单位。
    """
    df = base_scheme.copy()
    df[SCHEME_COL_CONCENTRATION] = np.nan
    cal_rows = df[df["样品类型"] == "校正标样"].sort_values("进样顺序")
    for i, (idx, _) in enumerate(cal_rows.iterrows()):
        if i < len(analyte.cal_concentrations):
            df.at[idx, SCHEME_COL_CONCENTRATION] = analyte.cal_concentrations[i]
    for qc_type, val in (
        ("LQC", analyte.lqc_conc),
        ("MQC", analyte.mqc_conc),
        ("HQC", analyte.hqc_conc),
    ):
        for idx in df.index[df["样品类型"] == qc_type]:
            df.at[idx, SCHEME_COL_CONCENTRATION] = val
    return df


def safe_analyte_stem(name: str) -> str:
    """文件名片段：去除非法字符。"""
    s = re.sub(r"[^\w\-]+", "_", str(name or "").strip(), flags=re.UNICODE)
    return s.strip("_") or "analyte"
