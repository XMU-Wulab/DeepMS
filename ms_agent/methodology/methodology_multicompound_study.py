"""方法学多待测物：study 参数解析与无浓度列进样方案 enrichment。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ms_agent.methodology.scheme_locale import SCHEME_COL_CONCENTRATION
from ms_agent.quant.pk_multicompound_study import (
    AnalyteSpec,
    MulticompoundStudySpec,
    effective_linear_sample_weight,
    normalize_study_concentration_unit,
    safe_analyte_stem,
)
from ms_agent.quant.pk_report import (
    _tpl_get,
    linear_sample_weight_from_pk_template_map,
    load_pk_analysis_input_template_map,
    parse_linear_sample_weight_value,
)

METHODOLOGY_SCHEME_MULTICOMPOUND = "injection_scheme_input_multicompound.xlsx"
METHODOLOGY_RESULTS_TEMPLATE_MULTICOMPOUND = (
    "methodology_results_analysis_input_template_multicompound.xlsx"
)

__all__ = [
    "METHODOLOGY_SCHEME_MULTICOMPOUND",
    "METHODOLOGY_RESULTS_TEMPLATE_MULTICOMPOUND",
    "AnalyteSpec",
    "MulticompoundStudySpec",
    "effective_linear_sample_weight",
    "enrich_methodology_scheme_for_analyte",
    "is_methodology_multicompound_path",
    "load_methodology_multicompound_study_spec",
    "parse_analyte_lloq_conc",
    "safe_analyte_stem",
]


def is_methodology_multicompound_path(path: Path | str) -> bool:
    return "multicompound" in Path(path).name.lower()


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


def _parse_analyte_linear_weight(tpl: dict[str, str], idx: int, name: str) -> tuple[Optional[str], bool]:
    raw = _tpl_get(tpl, f"Weight_AC{idx}", f"Analyte{idx} Weighting factor").strip()
    if not raw or raw.lower() in {"nan", "na", "n/a"}:
        return None, False
    return parse_linear_sample_weight_value(raw, label=f"Weight_AC{idx} for {name!r}"), True


def _parse_analyte_is(
    tpl: dict[str, str],
    idx: int,
    *,
    analyte_name: str,
) -> tuple[str, float, float]:
    is_name = _tpl_get(tpl, f"IS{idx}", f"Internal standard{idx}").strip()
    pre_raw = _tpl_get(tpl, f"Precursor_IS{idx}", f"IS{idx} precursor m/z").strip()
    prod_raw = _tpl_get(tpl, f"Product_IS{idx}", f"IS{idx} product m/z").strip()
    if not (pre_raw and prod_raw):
        pre_raw = pre_raw or _tpl_get(tpl, "Precursor_IS", "IS precursor m/z").strip()
        prod_raw = prod_raw or _tpl_get(tpl, "Product_IS", "IS product m/z").strip()
        if not (pre_raw and prod_raw):
            raise ValueError(
                f"Study parameters missing IS MRM for Analyte{idx} ({analyte_name!r}); "
                f"expected IS{idx}/Precursor_IS{idx}/Product_IS{idx}."
            )
        is_name = is_name or _tpl_get(tpl, "IS", "Internal standard", "内标物").strip() or "IS"
    else:
        is_name = is_name or "IS"
    is_pre = float(pre_raw)
    is_prod = float(prod_raw)
    if not math.isfinite(is_pre) or is_pre <= 0 or not math.isfinite(is_prod) or is_prod <= 0:
        raise ValueError(
            f"Study parameters IS m/z for Analyte{idx} ({analyte_name!r}) must be positive finite values."
        )
    return is_name, is_pre, is_prod


def parse_analyte_lloq_conc(tpl: dict[str, str], idx: int, *, cal_concentrations: tuple[float, ...]) -> float:
    for key in (
        f"LLOQ_AC{idx}",
        f"LLQC_AC{idx}",
        f"LLOQ_AC{idx} ",
        f"Analyte{idx} LLOQ",
    ):
        raw = _tpl_get(tpl, key).strip()
        if raw:
            return _parse_conc(raw, label=key)
    if cal_concentrations:
        return float(min(cal_concentrations))
    raise ValueError(f"Study parameters missing LLOQ for Analyte{idx}.")


def _parse_methodology_analyte_block(tpl: dict[str, str], idx: int) -> Optional[AnalyteSpec]:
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
        if not raw:
            if j <= 7:
                raise ValueError(f"Study parameters missing Cal{j}_AC{idx} for {name!r}.")
            break
        cals.append(_parse_conc(raw, label=f"Cal{j}_AC{idx} for {name!r}"))
    if len(cals) < 6:
        raise ValueError(f"Analyte{idx} ({name!r}) requires at least 6 calibration levels.")
    lloq = parse_analyte_lloq_conc(tpl, idx, cal_concentrations=tuple(cals))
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


def load_methodology_multicompound_study_spec(path: str | Path) -> MulticompoundStudySpec:
    """读取 ``methodology_results_analysis_input_template_multicompound.xlsx``。"""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Multicompound methodology study parameters not found: {p}")
    tpl = load_pk_analysis_input_template_map(p)
    if not tpl:
        raise ValueError(f"Cannot parse study parameters from {p.as_posix()}.")
    unit = normalize_study_concentration_unit(
        _tpl_get(tpl, "Concentration_unit", "浓度单位").strip() or "ng/mL"
    )
    analytes: list[AnalyteSpec] = []
    for i in range(1, 33):
        spec = _parse_methodology_analyte_block(tpl, i)
        if spec is None:
            if i == 1:
                raise ValueError("Study parameters contain no Analyte1 entry.")
            break
        analytes.append(spec)
    if not analytes:
        raise ValueError("Study parameters contain no analytes.")
    try:
        lsw_fallback = linear_sample_weight_from_pk_template_map(tpl)
    except ValueError:
        lsw_fallback = None
    return MulticompoundStudySpec(
        analytes=tuple(analytes),
        linear_sample_weight=lsw_fallback,
        concentration_unit=unit,
    )


def enrich_methodology_scheme_for_analyte(
    base_scheme: pd.DataFrame,
    analyte: AnalyteSpec,
    *,
    study_tpl: Optional[dict[str, str]] = None,
) -> pd.DataFrame:
    """为无浓度列方法学进样方案按待测物追加浓度（数值与 study 单位一致，不换算）。"""
    df = base_scheme.copy()
    df[SCHEME_COL_CONCENTRATION] = np.nan
    cal_rows = df[df["样品类型"] == "校正标样"].sort_values("进样顺序")
    for i, (idx, _) in enumerate(cal_rows.iterrows()):
        if i < len(analyte.cal_concentrations):
            df.at[idx, SCHEME_COL_CONCENTRATION] = analyte.cal_concentrations[i]
    lloq_val = (
        parse_analyte_lloq_conc(study_tpl or {}, analyte.index, cal_concentrations=analyte.cal_concentrations)
        if study_tpl
        else float(min(analyte.cal_concentrations))
    )
    for st, val in (
        ("LLOQ", lloq_val),
        ("LQC", analyte.lqc_conc),
        ("MQC", analyte.mqc_conc),
        ("HQC", analyte.hqc_conc),
    ):
        for idx in df.index[df["样品类型"] == st]:
            df.at[idx, SCHEME_COL_CONCENTRATION] = val
    return df
