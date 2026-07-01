"""
药代（PKBatch）HTML 报告：版式与 ``methodology_report`` 模板风格一致（Jinja2 + 同目录 ``report/templates``）。
校准曲线小节不展示「各权重全点拟合」表，仅一句概括「采用 PK分析输入模板 指定的线性拟合权重」并附与方法学权重一致性提示（与方法学 Batch2/3 固定权重展示方式类似）。
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional

import numpy as np
import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ms_agent.paths import QUANT_PK_SCHEME
from ms_agent.quant.pk_input_template import (
    pk_input_template_candidates,
    pk_input_template_filename,
)
from ms_agent.methodology.mrm_ion_pairs import (
    MRM_PARAM_KEYS_ANALYTE_PRECURSOR,
    MRM_PARAM_KEYS_ANALYTE_PRODUCT,
    MRM_PARAM_KEYS_IS_PRECURSOR,
    MRM_PARAM_KEYS_IS_PRODUCT,
)
from ms_agent.utils.i18n import (
    build_pk_analyze_report_labels,
    criteria_isr_chromatographic_reanalysis,
    criteria_linearity_m10,
    criteria_pk_run_qc,
    criteria_selectivity_20_5,
    criteria_zero_concentration,
    html_lang_attr,
    normalize_lang,
    pk_conc_time_report_title,
    pk_overview_h2_title,
    post_linear_analysis_label,
    qc_summary_scope_label,
    quant_term,
    sample_type_label,
    t,
)

def _build_pk_calibration_block_from_linear_range(
    leq: dict[str, Any],
    figure_rel: Optional[str],
    *,
    post_linear_analysis_zh: str = "药代分析",
    output_language: str = "zh",
    concentration_unit: str = "μg/mL",
) -> dict[str, Any]:
    """
    与方法学 HTML「各批校准曲线」卡片相同的数据结构：M10 标准、本次分析结果、
    曲线图、回归方程、逐针结果表；**不**含多权重 R² 对比表（药代权重由计划指定）。
    """
    from ms_agent.methodology.methodology_report import (
        CRITERIA_ZH_LINEARITY_M10,
        _format_g,
        _format_table_resp_back,
    )

    _wdesc = str(leq.get("weighting_description_zh") or "").strip()
    _wdisp = _wdesc
    _weight_prefix_zh = "加权最小二乘，权重 "
    _weight_prefix_en = "Weighted least squares, weight "
    if _wdisp.startswith(_weight_prefix_zh):
        _wdisp = _wdisp[len(_weight_prefix_zh):].strip()
    elif _wdisp.startswith(_weight_prefix_en):
        _wdisp = _wdisp[len(_weight_prefix_en):].strip()
    weight_tail = (
        t(
            output_language,
            f"权重：{_wdisp}" if _wdisp else "权重：—",
            f"Weighting: {_wdisp}" if _wdisp else "Weighting: —",
        )
        + t(
            output_language,
            "（请注意核对，需要与方法学中线性使用权重保持一致）。",
            " (verify consistency with linear weighting used in methodology).",
        )
    )
    out: dict[str, Any] = {
        "skipped": False,
        "linear_requirement_zh": criteria_linearity_m10(output_language),
        "linear_ok": bool(leq.get("M10_pass")),
        "linear_weighting_r2_html": None,
        "batch_fixed_weight_note_zh": weight_tail,
        "error_message": str(leq.get("failure_summary_zh") or "").strip(),
        "status_one_liner": "",
        "equation": None,
        "weighting_zh": None,
        "range_zh": None,
        "mean_accuracy": None,
        "r_squared": None,
        "excluded": [],
        "excluded_display": [],
        "calibration_table": [],
        "linear_reference_display": False,
        "figure_rel": figure_rel,
        "linear_plot_in_report": True,
    }
    ok = out["linear_ok"]
    if ok:
        excl = leq.get("calibration_excluded_nominal") or []
        out["excluded"] = [float(x) for x in excl] if excl else []
        out["excluded_display"] = []
        for p in leq.get("calibration_excluded_detail") or []:
            nom = float(p["nominal_concentration_ug_ml"])
            item: dict[str, Any] = {"nominal_str": _format_g(nom), "bias_before_str": None}
            bpre = p.get("bias_percent_before_exclusion")
            try:
                if bpre is not None and float(bpre) == float(bpre) and np.isfinite(float(bpre)):
                    item["bias_before_str"] = f"{float(bpre):.2f}"
            except (TypeError, ValueError):
                pass
            out["excluded_display"].append(item)
        _linear_ok_tail = t(
            output_language,
            f"校准曲线满足预设接受标准，可进行{post_linear_analysis_zh}。",
            f"The calibration curve met preset acceptance criteria; {post_linear_analysis_zh} may proceed.",
        )
        if out["excluded"]:
            conc_zh = "、".join(_format_g(x) for x in out["excluded"]) if normalize_lang(output_language) != "en" else ", ".join(_format_g(x) for x in out["excluded"])
            out["status_one_liner"] = t(
                output_language,
                f"在剔除 {conc_zh} {concentration_unit} 浓度的点后，{_linear_ok_tail}",
                f"After excluding points at {conc_zh} {concentration_unit}, {_linear_ok_tail}",
            )
        else:
            out["status_one_liner"] = _linear_ok_tail
        slope = float(leq["slope"])
        intercept = float(leq["intercept"])
        out["equation"] = f"Y = {slope:.3f} × X + {intercept:.3f}"
        out["weighting_zh"] = str(leq.get("weighting_description_zh") or "")
        out["range_zh"] = str(leq.get("linear_range_description_zh") or "")
        out["mean_accuracy"] = f"{float(leq.get('mean_accuracy_percent', 0)):.2f}"
        out["r_squared"] = f"{float(leq.get('r2', 0)):.4f}"
        for pt in leq.get("calibration_points_detail") or []:
            bias_val = pt.get("bias_percent")
            bias_str = (
                f"{float(bias_val):.2f}"
                if bias_val is not None and bias_val == bias_val
                else "—"
            )
            out["calibration_table"].append(
                {
                    **pt,
                    "excluded_from_fit": bool(pt.get("excluded_from_fit")),
                    "nominal_str": _fmt_conc_with_unit_2dp(pt["nominal_concentration_ug_ml"], concentration_unit),
                    "response_str": _format_table_resp_back(pt["response"]),
                    "back_str": _fmt_conc_with_unit_2dp(pt["back_calculated"], concentration_unit),
                    "bias_str": bias_str,
                    "type_zh": sample_type_label(output_language, "校正标样"),
                }
            )
    else:
        out["status_one_liner"] = t(
            output_language,
            f"该校准曲线未通过，不可以进行{post_linear_analysis_zh}。",
            f"The calibration curve did not pass; {post_linear_analysis_zh} should not proceed.",
        )
        pts = leq.get("calibration_points_detail") or []
        try:
            slope_fail = float(leq.get("slope", np.nan))
            intercept_fail = float(leq.get("intercept", np.nan))
        except (TypeError, ValueError):
            slope_fail = float("nan")
            intercept_fail = float("nan")
        if pts and np.isfinite(slope_fail) and np.isfinite(intercept_fail):
            out["linear_reference_display"] = True
            out["equation"] = f"Y = {slope_fail:.3f} × X + {intercept_fail:.3f}"
            out["weighting_zh"] = str(leq.get("weighting_description_zh") or "")
            out["range_zh"] = str(leq.get("linear_range_description_zh") or "")
            out["mean_accuracy"] = f"{float(leq.get('mean_accuracy_percent', 0)):.2f}"
            out["r_squared"] = f"{float(leq.get('r2', 0)):.4f}"
            excl_f = leq.get("calibration_excluded_nominal") or []
            out["excluded"] = [float(x) for x in excl_f] if excl_f else []
            out["excluded_display"] = []
            for p in leq.get("calibration_excluded_detail") or []:
                nom = float(p["nominal_concentration_ug_ml"])
                item_f: dict[str, Any] = {"nominal_str": _format_g(nom), "bias_before_str": None}
                bpre_f = p.get("bias_percent_before_exclusion")
                try:
                    if bpre_f is not None and float(bpre_f) == float(bpre_f) and np.isfinite(float(bpre_f)):
                        item_f["bias_before_str"] = f"{float(bpre_f):.2f}"
                except (TypeError, ValueError):
                    pass
                out["excluded_display"].append(item_f)
            for pt in pts:
                bias_val = pt.get("bias_percent")
                bias_str = (
                    f"{float(bias_val):.2f}"
                    if bias_val is not None and bias_val == bias_val
                    else "—"
                )
                out["calibration_table"].append(
                    {
                        **pt,
                        "excluded_from_fit": bool(pt.get("excluded_from_fit")),
                        "nominal_str": _fmt_conc_with_unit_2dp(pt["nominal_concentration_ug_ml"], concentration_unit),
                        "response_str": _format_table_resp_back(pt["response"]),
                        "back_str": _fmt_conc_with_unit_2dp(pt["back_calculated"], concentration_unit),
                        "bias_str": bias_str,
                        "type_zh": sample_type_label(output_language, "校正标样"),
                    }
                )
    return out


def resolve_pk_input_template_xlsx(
    scheme_xlsx: Path,
    *,
    output_language: Optional[str] = None,
) -> Optional[Path]:
    """
    在进样方案 xlsx 附近解析 PK 分析输入模板 xlsx。
    中文运行优先「PK分析输入模板.xlsx」，英文运行优先 ``PK_analysis_input_template.xlsx``。
    常见布局：…/quant_data/pk/data/，进样表在 …/quant_data/pk/scheme/ 下。
    """
    for c in pk_input_template_candidates(scheme_xlsx, output_language=output_language):
        if c.is_file():
            return c
    return None


def _norm_tpl_key(k: object) -> str:
    s = unicodedata.normalize("NFKC", str(k).strip())
    if s.startswith("\ufeff"):
        s = s[1:].strip()
    s = s.lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _pk_template_df_to_map(df: pd.DataFrame) -> dict[str, str]:
    """
    将单张工作表解析为「参数符号 → 示例值」映射。

    标准表头：参数符号 | 定义 | 示例值 | 备注（取「参数符号」「示例值」两列）。
    不设两列退化：与进样方案同册的多表 xlsx 中，两列表易被误读，仅认显式表头。
    """
    if df is None or df.empty or not len(df.columns):
        return {}
    col_by_norm: dict[str, str] = {_norm_tpl_key(c): str(c) for c in df.columns}

    def pick_col(*names: str) -> Optional[str]:
        for n in names:
            nn = _norm_tpl_key(n)
            if nn in col_by_norm:
                return col_by_norm[nn]
        return None

    kc = pick_col(
        "参数符号",
        "参数名称",
        "parameter symbol",
        "parameter name",
        "symbol",
    )
    vc = pick_col("示例值", "值", "value", "example value", "example")
    # 「示例值」格合并为空时，列名常为 Unnamed:n，仍按「参数符号 | 定义 | 示例值」第 3 列取数
    if kc is not None and vc is None:
        cols = [str(c) for c in df.columns]
        try:
            ik = cols.index(str(kc))
        except ValueError:
            ik = -1
        if 0 <= ik and ik + 2 < len(cols):
            mid_h = _norm_tpl_key(cols[ik + 1])
            val_h = _norm_tpl_key(cols[ik + 2])
            if mid_h in (_norm_tpl_key("定义"), _norm_tpl_key("definition"), "") or "unnamed" in cols[ik + 1].lower():
                if val_h in (
                    _norm_tpl_key("示例值"),
                    _norm_tpl_key("值"),
                    _norm_tpl_key("example value"),
                    _norm_tpl_key("value"),
                    "",
                ) or "unnamed" in cols[ik + 2].lower():
                    vc = df.columns[ik + 2]
    if kc is None or vc is None:
        return {}
    out: dict[str, str] = {}
    for _, row in df.iterrows():
        raw_k = row[kc]
        if raw_k is None or (isinstance(raw_k, float) and math.isnan(raw_k)):
            continue
        k = str(raw_k).strip()
        if not k or k.lower() == "nan":
            continue
        v = row[vc]
        out[k] = "" if pd.isna(v) else str(v).strip()
    return out


def _pk_template_sheet_sort_key(name: str) -> tuple[int, str]:
    """含「参数/输入/模板」或 parameter/input/template 的工作表优先。"""
    sn = str(name or "")
    sn_low = sn.lower()
    if any(x in sn for x in ("参数", "输入", "模板", "配置")):
        return (0, sn)
    if any(x in sn_low for x in ("parameter", "input", "template", "config")):
        return (0, sn)
    return (1, sn)


def _tpl_cell_str(cell: object) -> str:
    if cell is None:
        return ""
    try:
        if pd.isna(cell):
            return ""
    except (ValueError, TypeError):
        pass
    if isinstance(cell, float) and math.isnan(cell):
        return ""
    s = unicodedata.normalize("NFKC", str(cell).strip())
    if s.startswith("\ufeff"):
        s = s[1:].strip()
    return s


def _read_excel_sheet_safe(
    xlsx_path: Path,
    *,
    sheet_name: str,
    header: Optional[int],
) -> Optional[pd.DataFrame]:
    """
    读取单个 sheet：
    - 先用 pandas 默认引擎（避免环境未装 openpyxl 时直接失败）
    - 失败后对 .xlsx 再尝试 openpyxl（若可用）
    """
    try:
        return pd.read_excel(xlsx_path, sheet_name=sheet_name, header=header)
    except Exception:
        if str(xlsx_path.suffix).lower() != ".xlsx":
            return None
    try:
        return pd.read_excel(xlsx_path, sheet_name=sheet_name, header=header, engine="openpyxl")
    except Exception:
        return None


def _pk_template_raw_grid_to_map(raw: pd.DataFrame, *, max_header_scan: int = 60) -> dict[str, str]:
    """
    无表头行或合并单元格导致 pandas 列名异常时：在原始网格前若干行内查找
    同时出现「参数符号/参数名称」与「示例值」列的表头行，再读取下方数据。

    常见版式为「参数符号 | 定义 | 示例值 | 备注」：若「示例值」表头格因合并显示为空，
    在已定位「参数符号」列后，仍可将第 3 列（索引 j_sym+2）视为示例值列。
    """
    if raw is None or raw.empty or raw.shape[1] < 2:
        return {}
    nscan = min(max_header_scan, len(raw))
    sym_norms = {
        _norm_tpl_key("参数符号"),
        _norm_tpl_key("参数名称"),
        _norm_tpl_key("parameter symbol"),
        _norm_tpl_key("parameter name"),
        _norm_tpl_key("symbol"),
    }
    val_norms = {
        _norm_tpl_key("示例值"),
        _norm_tpl_key("值"),
        _norm_tpl_key("value"),
        _norm_tpl_key("example value"),
        _norm_tpl_key("example"),
        _norm_tpl_key("设定值"),
        _norm_tpl_key("填写值"),
    }
    def_norms = {_norm_tpl_key("定义"), _norm_tpl_key("definition")}
    for i in range(nscan):
        row = raw.iloc[i]
        j_sym: Optional[int] = None
        j_val: Optional[int] = None
        for j in range(raw.shape[1]):
            ns = _norm_tpl_key(_tpl_cell_str(row.iloc[j]))
            if not ns:
                continue
            if ns in sym_norms:
                if j_sym is None or ns == _norm_tpl_key("参数符号"):
                    j_sym = j
            if ns in val_norms:
                if j_val is None or ns == _norm_tpl_key("示例值"):
                    j_val = j
        if j_sym is not None and j_val is None and (j_sym + 2) < raw.shape[1]:
            mid = _norm_tpl_key(_tpl_cell_str(raw.iloc[i, j_sym + 1]))
            val_hdr = _norm_tpl_key(_tpl_cell_str(raw.iloc[i, j_sym + 2]))
            if (mid in def_norms or mid == "") and (val_hdr in val_norms or val_hdr == ""):
                j_val = j_sym + 2
        if j_sym is None or j_val is None or j_sym == j_val:
            continue
        out: dict[str, str] = {}
        for ii in range(i + 1, len(raw)):
            k = _tpl_cell_str(raw.iloc[ii, j_sym])
            if not k or k.lower() == "nan":
                continue
            v = raw.iloc[ii, j_val]
            out[k] = "" if pd.isna(v) else str(v).strip()
        if out:
            return out
    return {}


def _read_pk_template_sheet_as_map(xlsx_path: Path, sheet: str) -> dict[str, str]:
    """
    读取单张工作表为参数字典。先尝试 header=0..5；失败则按原始网格扫描表头行。
    """
    for header in (0, 1, 2, 3, 4, 5):
        df = _read_excel_sheet_safe(xlsx_path, sheet_name=sheet, header=header)
        if df is None:
            continue
        part = _pk_template_df_to_map(df)
        if part:
            return part
    raw = _read_excel_sheet_safe(xlsx_path, sheet_name=sheet, header=None)
    if raw is None:
        return {}
    return _pk_template_raw_grid_to_map(raw)


def load_pk_analysis_input_template_map(xlsx_path: Path) -> dict[str, str]:
    """
    读取「PK分析输入模板.xlsx」：各工作表解析后合并（同名键：先有非空则保留，否则补全）。
    标准列：参数符号、示例值（中间可有「定义」「备注」等列）。
    若 ``pk_scheme_xlsx`` 与模板为同一文件，首张表可能为进样表；会在各 sheet 用多行表头（header=0..5）
    及原始网格扫描查找「参数符号」与「示例值」所在行后再读数据。
    """
    if not xlsx_path.is_file():
        return {}
    try:
        xf = pd.ExcelFile(xlsx_path)
    except Exception:
        if str(xlsx_path.suffix).lower() != ".xlsx":
            return {}
        try:
            xf = pd.ExcelFile(xlsx_path, engine="openpyxl")
        except Exception:
            return {}
    merged: dict[str, str] = {}
    for sheet in sorted(xf.sheet_names, key=_pk_template_sheet_sort_key):
        part = _read_pk_template_sheet_as_map(xlsx_path, sheet)
        for k, v in part.items():
            v = (v or "").strip()
            prev = merged.get(k, "").strip()
            if k not in merged:
                merged[k] = v
            elif not prev and v:
                merged[k] = v
    return merged


def _tpl_get(m: dict[str, str], *keys: str) -> str:
    """按参数符号取值，兼容列内空格/下划线差异。"""
    if not m:
        return ""
    norm_map = {_norm_tpl_key(k): v for k, v in m.items()}
    for key in keys:
        nk = _norm_tpl_key(key)
        if nk in norm_map and str(norm_map[nk]).strip():
            return str(norm_map[nk]).strip()
        if key in m and str(m[key]).strip():
            return str(m[key]).strip()
    return ""


_PK_LINEAR_WEIGHT_ALLOWED = frozenset({"1/x", "1/x2", "1/y", "1/y2", "lnx", "lny"})
_PK_LINEAR_WEIGHT_NONE_KEYWORDS = frozenset(
    {
        "null",
        "none",
        "无",
        "无权重",
        "ols",
        "no weight",
        "ordinary",
        "普通最小二乘",
        "无权重（ols）",
    }
)


def parse_linear_sample_weight_value(raw: str, *, label: str = "linear sample weight") -> Optional[str]:
    """
    解析单条线性拟合权重字符串（``1/x``、``1/x2`` 等；无/OLS/null → ``None``）。
    """
    s = str(raw or "").strip()
    if not s or s in ("—", "-", "/", "…"):
        raise ValueError(
            f"Missing {label}: use no-weight keywords (无/OLS/null) or "
            f"{', '.join(sorted(_PK_LINEAR_WEIGHT_ALLOWED))}."
        )
    low = s.lower().strip()
    if low in _PK_LINEAR_WEIGHT_NONE_KEYWORDS:
        return None
    if s in _PK_LINEAR_WEIGHT_ALLOWED:
        return s
    for allowed in _PK_LINEAR_WEIGHT_ALLOWED:
        if s.lower() == allowed.lower():
            return allowed
    raise ValueError(
        f"Invalid {label} {s!r}; use no-weight keywords (无/OLS/null) or "
        f"{', '.join(sorted(_PK_LINEAR_WEIGHT_ALLOWED))}."
    )


def mrm_quartet_from_pk_template_map(tpl: dict[str, str]) -> tuple[float, float, float, float]:
    """从 PK分析输入模板 的参数字段解析待测物/内标母、子离子 m/z（须为正数）。"""

    def _one(what_zh: str, keys: tuple[str, ...]) -> float:
        s = _tpl_get(tpl, *keys).strip()
        if not s:
            raise ValueError(
                f"PK分析输入模板缺少或无法读取{what_zh}（参数符号可为 {', '.join(keys)} 之一，示例值为正数 m/z）。"
            )
        try:
            v = float(s)
        except ValueError as e:
            raise ValueError(f"PK分析输入模板中 {what_zh} 取值 {s!r} 不是有效数值。") from e
        if not math.isfinite(v) or v <= 0:
            raise ValueError(f"PK分析输入模板中 {what_zh} 取值 {s!r} 须为正数 m/z。")
        return v

    return (
        _one("待测物母离子", MRM_PARAM_KEYS_ANALYTE_PRECURSOR),
        _one("待测物子离子", MRM_PARAM_KEYS_ANALYTE_PRODUCT),
        _one("内标母离子", MRM_PARAM_KEYS_IS_PRECURSOR),
        _one("内标子离子", MRM_PARAM_KEYS_IS_PRODUCT),
    )


def linear_sample_weight_from_pk_template_map(tpl: dict[str, str]) -> Optional[str]:
    """
    从模板读取线性拟合权重：与 ``pk_analyze`` 中 ``sample_weight`` 语义一致。
    参数符号可为 pk_linear_sample_weight、Linear_sample_weight、Weight（与「权重系数」定义列配合）、
    Weighting、权重系数（参数符号列用中文时）等；示例值为 1/x 等或 无/OLS。
    """
    raw = (
        _tpl_get(
            tpl,
            "pk_linear_sample_weight",
            "Linear_sample_weight",
            "linear_sample_weight",
            "Sample_weight",
            "Weight",
        )
        or _tpl_get(tpl, "Weighting", "权重系数", "线性拟合权重")
    ).strip()
    return parse_linear_sample_weight_value(
        raw,
        label="PK analysis input template linear weight (pk_linear_sample_weight / Weight / Weighting)",
    )


def load_pk_mrm_weight_from_scheme(
    scheme_xlsx: Optional[Path],
    *,
    output_language: Optional[str] = None,
) -> tuple[tuple[float, float, float, float], Optional[str]]:
    """
    相对进样方案路径定位 PK 分析输入模板 xlsx，读取 MRM 四元组与线性拟合权重。
    供 ``quant_pk`` / ``quant_isr`` / ``methodology`` 的 pk_analyze 使用（不再依赖 LLM plan 字段）。
    """
    if scheme_xlsx is None:
        raise ValueError("未提供进样方案 xlsx 路径。")
    p = Path(scheme_xlsx).expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"进样方案文件不存在：{p}")
    tpl_name = pk_input_template_filename(output_language)
    candidates = [c for c in pk_input_template_candidates(p, output_language=output_language) if c.is_file()]
    if not candidates:
        raise FileNotFoundError(
            f"未找到 {tpl_name}。请放在进样方案同目录、上级 quant_data/pk/data/ 等位置 "
            f"（已相对于 {p.parent.as_posix()} 检索）。"
        )
    errors: list[str] = []
    for tpl_path in candidates:
        tpl = load_pk_analysis_input_template_map(tpl_path)
        if not tpl:
            errors.append(
                f"{tpl_path.as_posix()}：无有效参数行（需含「参数符号/参数名称」与「示例值」列）"
            )
            continue
        try:
            mrm = mrm_quartet_from_pk_template_map(tpl)
            lsw = linear_sample_weight_from_pk_template_map(tpl)
        except Exception as e:
            errors.append(f"{tpl_path.as_posix()}：{e}")
            continue
        return mrm, lsw
    detail = "；".join(errors[:3])
    if len(errors) > 3:
        detail += f"；其余 {len(errors) - 3} 个候选同样失败"
    raise ValueError(
        f"无法从 {tpl_name} 读取 MRM/线性权重。"
        f"已尝试 {len(candidates)} 个候选：{detail}"
    )


def _fmt_ug_ml_conc(v: Any) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x))} μg/mL"
    return f"{x:g} μg/mL"


def _fmt_conc_2dp(v: Any) -> str:
    """浓度数值固定两位小数（不带单位）。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    return f"{x:.2f}"


def _fmt_conc_with_unit_2dp(v: Any, unit: str) -> str:
    """浓度固定两位小数并附指定单位。"""
    s = _fmt_conc_2dp(v)
    if s == "—":
        return s
    u = str(unit or "μg/mL").strip() or "μg/mL"
    return f"{s} {u}"


def _fmt_ug_ml_conc_2dp(v: Any) -> str:
    """浓度固定两位小数并附单位 μg/mL。"""
    return _fmt_conc_with_unit_2dp(v, "μg/mL")


def _fmt_linear_span_with_unit(lo: Any, hi: Any, unit: str) -> str:
    """线性范围固定两位小数（xx.xx-yy.yy unit）。"""
    lo_s = _fmt_conc_2dp(lo)
    hi_s = _fmt_conc_2dp(hi)
    if lo_s == "—" or hi_s == "—":
        return "—"
    u = str(unit or "μg/mL").strip() or "μg/mL"
    return f"{lo_s}-{hi_s} {u}"


def _fmt_linear_span_ug_ml_2dp(lo: Any, hi: Any) -> str:
    """线性范围固定两位小数（xx.xx-yy.yy μg/mL）。"""
    return _fmt_linear_span_with_unit(lo, hi, "μg/mL")


def _pk_qc_nominal_for_tag(qc: dict[str, Any], qtag: str, *, concentration_unit: str = "μg/mL") -> str:
    """从 qc_detail_records 取该质控类型首次出现的真实浓度。"""
    tag_u = qtag.strip().upper()
    for r in qc.get("qc_detail_records") or []:
        if str(r.get("qc_type", "")).strip().upper() != tag_u:
            continue
        return _fmt_conc_with_unit_2dp(r.get("Nominal_concentration"), concentration_unit)
    return "—"


def _ion_pair_line(prec: str, prod: str, output_language: str = "zh") -> str:
    ps, pr = prec.strip(), prod.strip()
    if not ps and not pr:
        return "—"
    if normalize_lang(output_language) == "en":
        return f"Precursor m/z: {ps}; product m/z: {pr}"
    return f"母离子m/z：{ps}；子离子m/z：{pr}"


def _mz_str_decimal_places(s: str) -> int:
    """按模板原文小数点后的位数计数（如 240.0 -> 1，184 -> 0）。"""
    t = str(s or "").strip()
    if "." not in t:
        return 0
    return len(t.split(".", 1)[1])


def _fmt_mz_with_nd(v: Any, nd: int) -> str:
    """m/z 值按统一小数位显示；无法解析时回退原文。"""
    s = str(v or "").strip()
    if not s:
        return ""
    try:
        fv = float(s)
    except (TypeError, ValueError):
        return s
    if not math.isfinite(fv):
        return s
    return f"{fv:.{nd}f}"


def _ion_pair_rows_consistent_mz_decimals(
    *,
    analyte_prec: Any,
    analyte_prod: Any,
    is_prec: Any,
    is_prod: Any,
    output_language: str = "zh",
) -> tuple[str, str]:
    """
    返回 (待测物母子离子对, 内标物母子离子对)。
    四个 m/z 统一采用相同小数位（取四者模板字符串中小数位数的最大值）。
    """
    raw_vals = [analyte_prec, analyte_prod, is_prec, is_prod]
    decimals: list[int] = []
    for x in raw_vals:
        s = str(x or "").strip()
        if not s:
            continue
        try:
            fv = float(s)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(fv):
            continue
        decimals.append(_mz_str_decimal_places(s))
    if not decimals:
        return (
            _ion_pair_line(str(analyte_prec or ""), str(analyte_prod or ""), output_language),
            _ion_pair_line(str(is_prec or ""), str(is_prod or ""), output_language),
        )

    nd = max(decimals)
    a_prec_s = _fmt_mz_with_nd(analyte_prec, nd)
    a_prod_s = _fmt_mz_with_nd(analyte_prod, nd)
    i_prec_s = _fmt_mz_with_nd(is_prec, nd)
    i_prod_s = _fmt_mz_with_nd(is_prod, nd)
    return (
        _ion_pair_line(a_prec_s, a_prod_s, output_language),
        _ion_pair_line(i_prec_s, i_prod_s, output_language),
    )


def build_pk_overview_context(
    *,
    scheme_xlsx: Path,
    pipeline_result: dict[str, Any],
    post_linear_analysis_zh: str,
    output_language: str = "zh",
    report_kind: str = "pk",
) -> dict[str, Any]:
    """
    报告开头「基本信息概述」：指导原则固定 ICH M10；方法学描述来自 PK分析输入模板.xlsx；
    回归方程/权重/线性范围/LLOQ/LQC/MQC/HQC 来自本次 pipeline 结果。
    """
    tpl_path = resolve_pk_input_template_xlsx(scheme_xlsx, output_language=output_language)
    tpl = load_pk_analysis_input_template_map(tpl_path) if tpl_path else {}
    leq = pipeline_result.get("linear_range") or {}
    qc = pipeline_result.get("qc_acceptance") or {}

    analyte = _tpl_get(tpl, "Analyte", "analyte", "待测物") or t(output_language, "待测物", "Analyte")
    is_name = _tpl_get(tpl, "IS", "内标物", "is", "internal standard") or t(output_language, "内标", "IS")
    is_isr = str(report_kind or "").strip().lower() == "isr" or "ISR" in str(post_linear_analysis_zh or "")
    h2 = pk_overview_h2_title(
        output_language,
        analyte,
        kind="isr" if is_isr else "pk",
    )

    slope = leq.get("slope")
    intercept = leq.get("intercept")
    reg_line = "Y = a × X + b"
    try:
        sf = float(slope)
        inf = float(intercept)
        if math.isfinite(sf) and math.isfinite(inf):
            reg_line = f"Y = {sf:.3f} × X + {inf:.3f}"
    except (TypeError, ValueError):
        pass

    weight_zh = str(leq.get("weighting_description_zh") or "").strip() or "—"
    for prefix in ("加权最小二乘，权重 ", "Weighted least squares, weight "):
        if weight_zh.startswith(prefix):
            weight_zh = weight_zh[len(prefix):].strip() or "—"
            break
    lloq_v = leq.get("LLOQ")
    uloq_v = leq.get("ULOQ")
    linear_span = "—"
    try:
        lo = float(lloq_v)
        hi = float(uloq_v)
        if math.isfinite(lo) and math.isfinite(hi):
            linear_span = _fmt_linear_span_ug_ml_2dp(lo, hi)
    except (TypeError, ValueError):
        if str(leq.get("linear_range_description_zh") or "").strip():
            linear_span = str(leq.get("linear_range_description_zh")).strip()

    def row(label: str, value: str) -> dict[str, str]:
        return {"label": label, "value": value if (value is not None and str(value).strip()) else "—"}

    guiding = [
        row(
            t(output_language, "指导原则", "Guideline"),
            t(
                output_language,
                "ICH指导原则：《M10：生物分析方法验证及样品分析》",
                "ICH Guideline: M10 Bioanalytical Method Validation and Study Sample Analysis",
            ),
        ),
    ]
    sec_21 = [
        row(t(output_language, "样品类型", "Sample type"), _tpl_get(tpl, "Sample_type")),
        row(t(output_language, "抗凝剂", "Anticoagulant"), _tpl_get(tpl, "Anticoagulant")),
        row(t(output_language, "样品来源", "Sample source"), _tpl_get(tpl, "Sample_source")),
    ]
    sec_22 = [
        row(t(output_language, "待测物", "Analyte"), _tpl_get(tpl, "Analyte") or analyte),
        row(t(output_language, "待测物母子离子对", "Analyte MRM transition"), ""),
        row(t(output_language, "内标物", "Internal standard"), _tpl_get(tpl, "IS", "内标物")),
        row(t(output_language, "内标物母子离子对", "IS MRM transition"), ""),
    ]
    _a_prec = _tpl_get(tpl, *MRM_PARAM_KEYS_ANALYTE_PRECURSOR)
    _a_prod = _tpl_get(tpl, *MRM_PARAM_KEYS_ANALYTE_PRODUCT)
    _i_prec = _tpl_get(tpl, *MRM_PARAM_KEYS_IS_PRECURSOR)
    _i_prod = _tpl_get(tpl, *MRM_PARAM_KEYS_IS_PRODUCT)
    _a_pair, _i_pair = _ion_pair_rows_consistent_mz_decimals(
        analyte_prec=_a_prec,
        analyte_prod=_a_prod,
        is_prec=_i_prec,
        is_prod=_i_prod,
        output_language=output_language,
    )
    sec_22[1]["value"] = _a_pair
    sec_22[3]["value"] = _i_pair
    sec_23 = [
        row(t(output_language, "样品前处理方法", "Sample preparation"), _tpl_get(tpl, "Preparation_method")),
        row(t(output_language, "分析仪器", "Instrument"), _tpl_get(tpl, "Instrument")),
        row(t(output_language, "分析方法", "Method"), _tpl_get(tpl, "Method")),
        row(t(output_language, "分析软件", "Software"), _tpl_get(tpl, "Software")),
        row(t(output_language, "离子化方式", "Ionization mode"), _tpl_get(tpl, "Mode")),
        row(t(output_language, "扫描方式", "Scan mode"), _tpl_get(tpl, "Scan_mode")),
        row(t(output_language, "色谱柱型号", "Column"), _tpl_get(tpl, "Column")),
        row(t(output_language, "预柱型号及所用批号", "Guard column"), _tpl_get(tpl, "Guard_column")),
        row(t(output_language, "流动相", "Mobile phase"), _tpl_get(tpl, "Mobile_phase")),
        row(
            t(output_language, "洗脱程序", "Elution program"),
            _tpl_get(tpl, "Elution program", "Elution_program", "洗脱程序"),
        ),
        row(t(output_language, "流速", "Flow rate"), _tpl_get(tpl, "Flow_rate")),
        row(t(output_language, "柱温", "Column temperature"), _tpl_get(tpl, "Temperature")),
        row(t(output_language, "进样量", "Injection volume"), _tpl_get(tpl, "Injection_volume")),
        row(t(output_language, "定量指标", "Quantification index"), _tpl_get(tpl, "Quantification_index")),
        row(t(output_language, "回归方程", "Regression equation"), reg_line),
        row(t(output_language, "权重系数", "Weighting"), weight_zh),
        row(quant_term(output_language, "linear_range"), linear_span),
        row(t(output_language, "最低定量限（LLOQ）", "LLOQ"), _fmt_ug_ml_conc_2dp(lloq_v)),
        row(t(output_language, "低质控浓度（LQC）", "LQC concentration"), _pk_qc_nominal_for_tag(qc, "LQC")),
        row(t(output_language, "中质控浓度（MQC）", "MQC concentration"), _pk_qc_nominal_for_tag(qc, "MQC")),
        row(t(output_language, "高质控浓度（HQC）", "HQC concentration"), _pk_qc_nominal_for_tag(qc, "HQC")),
    ]

    return {
        "h2_title": h2,
        "has_template": bool(tpl),
        "template_path": tpl_path.resolve().as_posix() if tpl_path else "",
        "analyte_name": analyte,
        "is_name": is_name,
        "guiding_rows": guiding,
        "sample_rows": sec_21,
        "analyte_rows": sec_22,
        "method_rows": sec_23,
    }


def _rel_path_for_report(abs_path: Optional[str | Path], work_dir: Path) -> Optional[str]:
    """绝对路径 → 相对 ``work_dir`` 的 URL 路径（与 methodology_report 思路一致）。"""
    if abs_path is None:
        return None
    p = Path(abs_path).expanduser().resolve()
    if not p.is_file():
        return None
    try:
        return p.relative_to(work_dir.resolve()).as_posix()
    except ValueError:
        return None


PK_QC_M10_REQUIREMENT_ZH = (
    "至少2/3且每一浓度水平至少50%质控样品的准确度值应该在标示值的±15%范围内。"
)


def _build_pk_qc_block(
    qc: dict[str, Any],
    work_dir: Path,
    *,
    qc_summary_scope_zh: Optional[str] = None,
    output_language: str = "zh",
    report_kind: str = "pk",
    concentration_unit: str = "μg/mL",
) -> dict[str, Any]:
    """
    药代 / ISR 共用 QC 小节：M10 文案、徽章、逐针表（含谱图列）；标题为「QC（LQC / MQC / HQC）」。
    """
    from ms_agent.methodology.methodology_report import (
        _format_accuracy_percent,
        _format_g,
        _format_table_resp_back,
    )

    work_dir = work_dir.resolve()
    scope = (
        qc_summary_scope_zh
        if qc_summary_scope_zh is not None
        else qc_summary_scope_label(output_language, report_kind)
    )
    raw_pass = qc.get("qc_pass")
    if raw_pass is None:
        overall_all_pass: Optional[bool] = None
    else:
        overall_all_pass = bool(raw_pass)

    if overall_all_pass is True:
        is_isr = str(report_kind or "").strip().lower() == "isr"
        summary_zh = t(
            output_language,
            f"{scope} LQC/MQC/HQC 质控样品满足上述 M10 相关要求。",
            (
                "LQC/MQC/HQC samples in the ISR analytical run met the M10 criteria above."
                if is_isr
                else "LQC/MQC/HQC samples met the M10 criteria above."
            ),
        )
    elif overall_all_pass is False:
        err = str(qc.get("error_zh") or "").strip()
        summary_zh = err or t(
            output_language,
            "质控样品未满足上述 M10 相关要求。",
            "QC samples did not meet the M10 criteria above.",
        )
    else:
        summary_zh = t(
            output_language,
            "未找到可用的 LQC/MQC/HQC 质控数据，未评估是否满足 M10。",
            "No usable LQC/MQC/HQC data; M10 compliance was not evaluated.",
        )

    merged_sample_table: list[dict[str, Any]] = []
    for r in qc.get("qc_detail_records") or []:
        acc = r.get("Accuracy")
        acc_str = _format_accuracy_percent(acc)
        nom = r.get("Nominal_concentration")
        nom_f: Optional[float]
        try:
            if nom is None:
                nom_f = None
            else:
                if isinstance(nom, float) and (math.isnan(nom) or math.isinf(nom)):
                    nom_f = None
                else:
                    nom_f = float(nom)
        except (TypeError, ValueError):
            nom_f = None
        merged_sample_table.append(
            {
                "sample_type": (str(r.get("items") or r.get("qc_type") or "—").strip() or "—"),
                "qc_level": (str(r.get("qc_type") or "").strip() or "—"),
                "injection_order": r.get("injection_orders"),
                "nominal_str": _fmt_conc_with_unit_2dp(nom_f, concentration_unit) if nom_f is not None else "—",
                "response_str": _format_table_resp_back(r.get("Response")),
                "back_str": _fmt_conc_with_unit_2dp(r.get("Back_concentration"), concentration_unit),
                "accuracy_str": acc_str,
                "accuracy_pass": bool(r.get("Accuracy_pass")),
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), work_dir),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), work_dir),
            }
        )

    return {
        "requirement_zh": criteria_pk_run_qc(output_language),
        "intro_zh": "",
        "overall_all_pass": overall_all_pass,
        "summary_zh": summary_zh,
        "merged_sample_table": merged_sample_table,
    }


PK_DOUBLE_BLANK_REQUIREMENT_ZH = (
    "每个基质中，干扰组分的响应不应高于待测物定量下限（标准曲线最低浓度点）响应的 20%，"
    "并且不高于定量下限（标准曲线最低浓度点）样品中内标响应的 5%。"
)

def _pk_raw_row_fails_double_blank(r: dict[str, Any]) -> bool:
    if "Pass" in r:
        return not bool(r.get("Pass"))
    if "AC_pass" in r and "IS_pass" in r:
        return not (bool(r["AC_pass"]) and bool(r["IS_pass"]))
    return False


def _pk_double_blank_fail_summary(
    raw_results: list[dict[str, Any]],
    output_language: str = "zh",
) -> str:
    from ms_agent.methodology.methodology_report import (
        _analyte_is_limit_fail_because,
        _double_blank_fail_location_phrase,
        _merge_double_blank_fail_summary,
    )

    fail_entries: list[tuple[str, str]] = []
    prefix = t(output_language, "双空白基质样品", "Double-blank matrix sample")
    for r in raw_results:
        if not _pk_raw_row_fails_double_blank(r):
            continue
        inj = r.get("injection_orders")
        try:
            inj_i = int(inj)
        except (TypeError, ValueError):
            inj_i = inj
        mid_raw = r.get("matrix_id")
        ac_p = bool(r.get("AC_pass", True)) if "AC_pass" in r else True
        is_p = bool(r.get("IS_pass", True)) if "IS_pass" in r else True
        because = _analyte_is_limit_fail_because(not ac_p, not is_p, output_language)
        loc = _double_blank_fail_location_phrase(
            fail_line_prefix=prefix,
            inj=int(inj_i) if inj_i == inj_i else 0,
            mid_raw=mid_raw,
            omit_matrix_id_column=False,
            output_language=output_language,
        )
        fail_entries.append((loc, because))
    fallback = t(
        output_language,
        "双空白基质样品进样未满足M10要求。",
        "Double-blank matrix injections did not meet M10 criteria.",
    )
    return _merge_double_blank_fail_summary(fail_entries, output_language) or fallback


def _pk_raw_row_fails_zero(r: dict[str, Any]) -> bool:
    if "Pass" in r:
        return not bool(r.get("Pass"))
    if "AC_pass" in r:
        return not bool(r.get("AC_pass"))
    return False


def _pk_zero_concentration_fail_summary(
    raw_results: list[dict[str, Any]],
    output_language: str = "zh",
) -> str:
    from ms_agent.methodology.methodology_report import (
        _analyte_is_limit_fail_because,
        _merge_double_blank_fail_summary,
    )

    fail_entries: list[tuple[str, str]] = []
    for r in raw_results:
        if not _pk_raw_row_fails_zero(r):
            continue
        inj = r.get("injection_orders")
        try:
            inj_i = int(inj)
        except (TypeError, ValueError):
            inj_i = inj
        item_label = str(r.get("items", "") or "").strip() or sample_type_label(
            output_language, "零浓度样品"
        )
        loc = t(
            output_language,
            f"{item_label}（第{inj_i}针）",
            f"{item_label} (inj. {inj_i})",
        )
        fail_entries.append(
            (loc, _analyte_is_limit_fail_because(True, False, output_language))
        )
    fallback = t(
        output_language,
        "零浓度样品未满足M10要求。",
        "Zero-concentration samples did not meet M10 criteria.",
    )
    return _merge_double_blank_fail_summary(fail_entries, output_language) or fallback


def _build_pk_double_blank_block(
    qc: dict[str, Any],
    work_dir: Path,
    output_language: str = "zh",
) -> dict[str, Any]:
    from ms_agent.methodology.methodology_report import (
        _format_ac_is_limit,
        _format_internal_standard_peak_tabular,
    )

    work_dir = work_dir.resolve()
    dbl = qc.get("double_blank_matrix") or {}
    raw_results: list[dict[str, Any]] = list(dbl.get("results") or [])
    n_rows = int(dbl.get("n") or 0)
    limits_applied = bool(dbl.get("evaluated"))
    pass_all = bool(dbl.get("pass_all", True))

    all_pass: Optional[bool]
    if n_rows == 0:
        summary_zh = t(
            output_language,
            "方案/结果中未匹配到双空白基质进样，本节无逐针数据。",
            "No double-blank matrix injections matched in scheme/results; no per-injection data.",
        )
        all_pass = None
    elif not limits_applied:
        summary_zh = t(
            output_language,
            f"已摘录 {n_rows} 针峰面积；因无法可靠取得最低档校正标样（或 CSS）峰面积参照，"
            "未附 20% / 5% 限度与通过列。",
            f"Peak areas for {n_rows} injection(s) listed; 20%/5% limits and pass columns omitted "
            "because LLOQ/CSS reference peaks were unavailable.",
        )
        all_pass = None
    elif pass_all:
        summary_zh = t(
            output_language,
            "双空白基质样品进样满足M10要求。",
            "Double-blank matrix injections met M10 criteria.",
        )
        all_pass = True
    else:
        summary_zh = _pk_double_blank_fail_summary(raw_results, output_language)
        all_pass = False

    table: list[dict[str, Any]] = []
    for r in raw_results:
        mid = r.get("matrix_id")
        if mid is None or (isinstance(mid, float) and np.isnan(mid)):
            matrix_id_str = "—"
        else:
            matrix_id_str = str(mid).strip() or "—"
        type_zh = sample_type_label(output_language, "双空白基质样品")
        if matrix_id_str != "—":
            type_zh = f"{type_zh}（{matrix_id_str}）" if normalize_lang(output_language) != "en" else f"{type_zh} ({matrix_id_str})"
        ac_lim = _format_ac_is_limit(r.get("AC_limit")) if "AC_limit" in r else "—"
        is_lim = _format_ac_is_limit(r.get("IS_limit")) if "IS_limit" in r else "—"
        ac_ok: Optional[bool]
        is_ok: Optional[bool]
        if "AC_pass" in r:
            ac_ok = bool(r.get("AC_pass"))
        else:
            ac_ok = None
        if "IS_pass" in r:
            is_ok = bool(r.get("IS_pass"))
        else:
            is_ok = None
        table.append(
            {
                "type_zh": type_zh,
                "injection_order": r.get("injection_orders"),
                "PeakArea_AC_str": _format_internal_standard_peak_tabular(r.get("PeakArea_AC")),
                "PeakArea_IS_str": _format_internal_standard_peak_tabular(r.get("PeakArea_IS")),
                "AC_limit_str": ac_lim,
                "IS_limit_str": is_lim,
                "AC_pass": ac_ok,
                "IS_pass": is_ok,
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), work_dir),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), work_dir),
            }
        )

    return {
        "requirement_zh": criteria_selectivity_20_5(output_language),
        "intro_zh": "",
        "all_pass": all_pass,
        "summary_zh": summary_zh,
        "table": table,
    }


def _build_pk_zero_concentration_block(
    qc: dict[str, Any],
    work_dir: Path,
    output_language: str = "zh",
) -> dict[str, Any]:
    from ms_agent.methodology.methodology_report import (
        _format_ac_is_limit,
        _format_internal_standard_peak_tabular,
    )

    work_dir = work_dir.resolve()
    zc = qc.get("zero_concentration") or {}
    raw_results: list[dict[str, Any]] = list(zc.get("results") or [])
    n_rows = int(zc.get("n") or 0)
    limits_applied = bool(zc.get("evaluated"))
    pass_all = bool(zc.get("pass_all", True))

    all_pass: Optional[bool]
    if n_rows == 0:
        summary_zh = t(
            output_language,
            "方案/结果中未匹配到零浓度样品进样，本节无逐针数据。",
            "No zero-concentration injections matched; no per-injection data.",
        )
        all_pass = None
    elif not limits_applied:
        summary_zh = t(
            output_language,
            f"已摘录 {n_rows} 针待测物峰面积；因无法可靠取得最低档参照，未附 20% 限度与通过列。",
            f"Analyte peak areas for {n_rows} injection(s) listed; 20% limit and pass column omitted "
            "because reference peaks were unavailable.",
        )
        all_pass = None
    elif pass_all:
        summary_zh = t(
            output_language,
            "零浓度样品满足M10要求。",
            "Zero-concentration samples met M10 criteria.",
        )
        all_pass = True
    else:
        summary_zh = _pk_zero_concentration_fail_summary(raw_results, output_language)
        all_pass = False

    table: list[dict[str, Any]] = []
    for r in raw_results:
        ac_lim = _format_ac_is_limit(r.get("AC_limit")) if "AC_limit" in r else "—"
        ac_ok: Optional[bool] = bool(r.get("AC_pass")) if "AC_pass" in r else None
        table.append(
            {
                "type_zh": sample_type_label(output_language, "零浓度样品"),
                "injection_order": r.get("injection_orders"),
                "PeakArea_AC_str": _format_internal_standard_peak_tabular(r.get("PeakArea_AC")),
                "PeakArea_IS_str": _format_internal_standard_peak_tabular(r.get("PeakArea_IS")),
                "AC_limit_str": ac_lim,
                "AC_pass": ac_ok,
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), work_dir),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), work_dir),
            }
        )

    return {
        "requirement_zh": criteria_zero_concentration(output_language),
        "intro_zh": "",
        "all_pass": all_pass,
        "summary_zh": summary_zh,
        "table": table,
    }


def _build_pk_unknown_display_rows(
    records: list[dict[str, Any]],
    work_dir: Path,
    output_language: str = "zh",
    *,
    concentration_unit: str = "μg/mL",
) -> list[dict[str, Any]]:
    """药代未知样品逐针表：类型、进样顺序、受试者、时间、响应、测定浓度、谱图相对路径（不含真实浓度列）。"""
    from ms_agent.methodology.methodology_report import _format_table_resp_back
    from ms_agent.utils import quant_log as qlog

    work_dir = work_dir.resolve()
    out: list[dict[str, Any]] = []
    for r in records:
        th_str = "—"
        try:
            th = r.get("time_h")
            if th is not None and float(th) == float(th) and np.isfinite(float(th)):
                th_str = f"{float(th):.4g}"
        except (TypeError, ValueError):
            pass

        out.append(
            {
                "type_zh": t(output_language, "药代样品", "PK sample"),
                "injection_order": r.get("injection_order"),
                "subject": str(r.get("subject") or ""),
                "time_h_str": th_str,
                "response_str": _format_table_resp_back(r.get("response")),
                "conc_str": qlog.format_measured_conc_display(
                    output_language,
                    r.get("conc") if r.get("conc") is not None else r.get("conc_ug_ml"),
                    concentration_unit,
                    r.get("conc_flag"),
                ),
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), work_dir),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), work_dir),
            }
        )
    return out


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, tuple):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, set):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(obj, (np.integer, np.bool_)):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, pd.Timestamp):
        return str(obj)
    return obj


def build_pk_analyze_report_context(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    result_csv: Path,
    pipeline_result: dict[str, Any],
    post_linear_analysis_zh: Optional[str] = None,
    qc_summary_scope_zh: Optional[str] = None,
    output_language: str = "zh",
    report_kind: str = "pk",
    concentration_unit: str = "μg/mL",
    include_pre_unknown_qc_sections: bool = True,
) -> dict[str, Any]:
    work_dir = work_dir.resolve()
    post_label = (
        post_linear_analysis_zh
        if post_linear_analysis_zh is not None
        else post_linear_analysis_label(output_language, "pk")
    )
    qc_scope = (
        qc_summary_scope_zh
        if qc_summary_scope_zh is not None
        else qc_summary_scope_label(output_language, "pk")
    )
    leq = pipeline_result.get("linear_range") or {}
    qc = pipeline_result.get("qc_acceptance") or {}
    prep = pipeline_result.get("pk_prep")

    lin_rel = None
    lin_path_str = leq.get("linear_calibration_figure_path")
    if lin_path_str:
        cand = work_dir / str(lin_path_str).replace("\\", "/")
        if cand.is_file():
            lin_rel = _rel_path_for_report(cand, work_dir)
        else:
            p2 = Path(lin_path_str)
            if p2.is_file():
                lin_rel = _rel_path_for_report(p2, work_dir)

    conc_rel = _rel_path_for_report(pipeline_result.get("conc_time_figure_path"), work_dir)

    m10_pass = bool(leq.get("M10_pass"))

    prep_rows: List[dict[str, Any]] = []
    pk_unknown_table_rows: list[dict[str, Any]] = []
    if prep is not None and isinstance(prep, pd.DataFrame) and not prep.empty:
        raw_prep = prep.to_dict(orient="records")
        prep_rows = _json_safe(raw_prep)
        pk_unknown_table_rows = _build_pk_unknown_display_rows(
            _json_safe(raw_prep), work_dir, output_language, concentration_unit=concentration_unit
        )

    qc_pass = qc.get("qc_pass")
    if qc_pass is None:
        qc_pass = False
    qc_pass = bool(qc_pass)

    pk_qc = _build_pk_qc_block(
        qc,
        work_dir,
        qc_summary_scope_zh=qc_scope,
        output_language=output_language,
        report_kind=report_kind,
        concentration_unit=concentration_unit,
    )
    pk_double_blank = _build_pk_double_blank_block(qc, work_dir, output_language)
    pk_zero_concentration = _build_pk_zero_concentration_block(qc, work_dir, output_language)
    if not include_pre_unknown_qc_sections:
        pk_qc = {"skipped": True, "overall_all_pass": None}
        pk_double_blank = {"skipped": True, "all_pass": None}
        pk_zero_concentration = {"skipped": True, "all_pass": None}

    curve_has_points = bool(pipeline_result.get("pk_curve_has_points"))
    if not curve_has_points and pk_unknown_table_rows:
        curve_has_points = True

    pk_calib = _build_pk_calibration_block_from_linear_range(
        leq,
        lin_rel,
        post_linear_analysis_zh=post_label,
        output_language=output_language,
        concentration_unit=concentration_unit,
    )

    conc_neg_notice = str(pipeline_result.get("conc_negative_clamped_notice_zh") or "").strip()

    pk_overview = build_pk_overview_context(
        scheme_xlsx=scheme_xlsx,
        pipeline_result=pipeline_result,
        post_linear_analysis_zh=post_label,
        output_language=output_language,
    )
    analyte_title_zh = str(pk_overview.get("analyte_name") or t(output_language, "待测物", "Analyte")).strip()
    if not analyte_title_zh:
        analyte_title_zh = t(output_language, "待测物", "Analyte")
    report_title = pk_conc_time_report_title(output_language, analyte_title_zh)

    return {
        "title": report_title,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scheme_xlsx": scheme_xlsx.resolve().as_posix(),
        "result_csv": result_csv.resolve().as_posix(),
        "m10_pass": m10_pass,
        "post_linear_analysis_zh": post_label,
        "pk_overview": pk_overview,
        "analyte_display_zh": str(pk_overview.get("analyte_name") or t(output_language, "待测物", "Analyte")),
        "is_display_zh": str(pk_overview.get("is_name") or t(output_language, "内标", "IS")),
        "pk_calib": pk_calib,
        "qc_pass": qc_pass,
        "pk_double_blank": pk_double_blank,
        "pk_zero_concentration": pk_zero_concentration,
        "pk_qc": pk_qc,
        "curve_has_points": curve_has_points,
        "prep_rows": prep_rows,
        "pk_unknown_table_rows": pk_unknown_table_rows,
        "conc_figure_rel": conc_rel,
        "conc_negative_clamped_notice_zh": conc_neg_notice,
        "labels": build_pk_analyze_report_labels(output_language, concentration_unit=concentration_unit),
        "html_lang": html_lang_attr(output_language),
        "concentration_unit": concentration_unit,
        "include_pre_unknown_qc_sections": include_pre_unknown_qc_sections,
    }


def render_pk_analyze_report_html(
    *,
    out_dir: Path,
    scheme_xlsx: Path,
    result_csv: Path,
    pipeline_result: dict[str, Any],
    out_html: Optional[Path] = None,
    title: Optional[str] = None,
    output_language: str = "zh",
) -> Path:
    """
    将 ``run_pk_conc_time_curve_from_PKbatch_scheme`` 的返回体 ``pipeline_result`` 渲染为 HTML
    （``ok=True`` 且含 ``linear_range`` 时即可；``M10_pass`` 为假时仍渲染，但省略 QC 与药时曲线节）。

    默认输出：``out_dir / pk_analyze_report.html``（与 ``Figures/``、曲线 PNG、CSV 同目录，便于相对引用）。
    """
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_html = (out_html or (out_dir / "pk_analyze_report.html")).expanduser().resolve()

    ctx = build_pk_analyze_report_context(
        work_dir=out_dir,
        scheme_xlsx=scheme_xlsx,
        result_csv=result_csv,
        pipeline_result=pipeline_result,
        output_language=output_language,
    )
    if title:
        ctx["title"] = title

    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("pk_analyze_report.html.j2")
    html = tpl.render(**ctx)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html


def build_pk_multicompound_study_overview_context(
    *,
    study_tpl: dict[str, str],
    study: "MulticompoundStudySpec",
    output_language: str = "zh",
) -> dict[str, Any]:
    """多物质 PK 报告：study 级共享概述（方法学、内标等）。"""
    from ms_agent.quant.pk_multicompound_study import MulticompoundStudySpec

    _ = MulticompoundStudySpec  # typing only

    def row(label: str, value: str) -> dict[str, str]:
        return {"label": label, "value": value if str(value or "").strip() else "—"}

    shared = [
        row(
            t(output_language, "指导原则", "Guideline"),
            t(
                output_language,
                "ICH指导原则：《M10：生物分析方法验证及样品分析》",
                "ICH Guideline: M10 Bioanalytical Method Validation and Study Sample Analysis",
            ),
        ),
        row(t(output_language, "待测物数量", "Number of analytes"), str(len(study.analytes))),
        row(
            t(output_language, "内标物", "Internal standard"),
            t(output_language, "各待测物独立配置（见分节）", "Configured per analyte (see sections below)"),
        ),
        row(t(output_language, "样品类型", "Sample type"), _tpl_get(study_tpl, "Sample_type")),
        row(t(output_language, "抗凝剂", "Anticoagulant"), _tpl_get(study_tpl, "Anticoagulant")),
        row(t(output_language, "样品来源", "Sample source"), _tpl_get(study_tpl, "Sample_source")),
        row(t(output_language, "分析仪器", "Instrument"), _tpl_get(study_tpl, "Instrument")),
        row(t(output_language, "分析方法", "Method"), _tpl_get(study_tpl, "Method")),
    ]
    return {
        "h2_title": t(output_language, "研究概述", "Study overview"),
        "shared_rows": shared,
    }


def build_pk_multicompound_analyte_overview_context(
    *,
    analyte: "AnalyteSpec",
    study: "MulticompoundStudySpec",
    pipeline_result: dict[str, Any],
    output_language: str = "zh",
) -> dict[str, Any]:
    """单待测物概述（MRM、线性范围、LQC/MQC/HQC，浓度使用 study 指定单位）。"""
    from ms_agent.quant.pk_multicompound_study import AnalyteSpec, MulticompoundStudySpec
    from ms_agent.utils.i18n import linear_range_description_text, quant_term

    _ = (AnalyteSpec, MulticompoundStudySpec)

    unit = study.concentration_unit
    leq = pipeline_result.get("linear_range") or {}
    qc = pipeline_result.get("qc_acceptance") or {}

    def row(label: str, value: str) -> dict[str, str]:
        return {"label": label, "value": value if str(value or "").strip() else "—"}

    a_pair, i_pair = _ion_pair_rows_consistent_mz_decimals(
        analyte_prec=str(analyte.precursor_mz),
        analyte_prod=str(analyte.product_mz),
        is_prec=str(analyte.is_precursor_mz),
        is_prod=str(analyte.is_product_mz),
        output_language=output_language,
    )
    slope = leq.get("slope")
    intercept = leq.get("intercept")
    reg_line = "Y = a × X + b"
    try:
        sf = float(slope)
        inf = float(intercept)
        if math.isfinite(sf) and math.isfinite(inf):
            reg_line = f"Y = {sf:.3f} × X + {inf:.3f}"
    except (TypeError, ValueError):
        pass

    weight_zh = str(leq.get("weighting_description_zh") or "").strip() or "—"
    linear_span = "—"
    try:
        lo = float(leq.get("LLOQ"))
        hi = float(leq.get("ULOQ"))
        if math.isfinite(lo) and math.isfinite(hi):
            linear_span = _fmt_linear_span_with_unit(lo, hi, unit)
    except (TypeError, ValueError):
        if str(leq.get("linear_range_description_zh") or "").strip():
            linear_span = str(leq.get("linear_range_description_zh")).strip()

    analyte_rows = [
        row(t(output_language, "待测物", "Analyte"), analyte.name),
        row(t(output_language, "待测物母子离子对", "Analyte MRM transition"), a_pair),
        row(t(output_language, "内标物", "Internal standard"), analyte.is_name),
        row(t(output_language, "内标物母子离子对", "IS MRM transition"), i_pair),
        row(t(output_language, "回归方程", "Regression equation"), reg_line),
        row(t(output_language, "权重系数", "Weighting"), weight_zh),
        row(quant_term(output_language, "linear_range"), linear_span),
        row(t(output_language, "最低定量限（LLOQ）", "LLOQ"), _fmt_conc_with_unit_2dp(leq.get("LLOQ"), unit)),
        row(t(output_language, "低质控浓度（LQC）", "LQC concentration"), _fmt_conc_with_unit_2dp(analyte.lqc_conc, unit)),
        row(t(output_language, "中质控浓度（MQC）", "MQC concentration"), _fmt_conc_with_unit_2dp(analyte.mqc_conc, unit)),
        row(t(output_language, "高质控浓度（HQC）", "HQC concentration"), _fmt_conc_with_unit_2dp(analyte.hqc_conc, unit)),
    ]

    h2 = pk_overview_h2_title(output_language, analyte.name, kind="pk")
    return {
        "h2_title": h2,
        "has_template": True,
        "analyte_name": analyte.name,
        "is_name": analyte.is_name,
        "analyte_rows": analyte_rows,
        "method_rows": [],
    }


def build_pk_multicompound_analyte_section_context(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    result_csv: Path,
    pipeline_result: dict[str, Any],
    analyte: "AnalyteSpec",
    study: "MulticompoundStudySpec",
    output_language: str = "zh",
) -> dict[str, Any]:
    """单待测物报告节：复用 PK 报告块结构，浓度单位来自 study。"""
    from ms_agent.quant.pk_multicompound_flags import PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC
    from ms_agent.quant.pk_multicompound_study import AnalyteSpec, MulticompoundStudySpec
    from ms_agent.utils.i18n import linear_range_description_text

    unit = study.concentration_unit
    pr = dict(pipeline_result)
    leq = dict(pr.get("linear_range") or {})
    try:
        lo = float(leq.get("LLOQ"))
        hi = float(leq.get("ULOQ"))
        if math.isfinite(lo) and math.isfinite(hi):
            leq["linear_range_description_zh"] = linear_range_description_text(
                output_language, lo, hi, concentration_unit=unit
            )
    except (TypeError, ValueError):
        pass
    pr["linear_range"] = leq

    ctx = build_pk_analyze_report_context(
        work_dir=work_dir,
        scheme_xlsx=scheme_xlsx,
        result_csv=result_csv,
        pipeline_result=pr,
        output_language=output_language,
        concentration_unit=unit,
        include_pre_unknown_qc_sections=PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC,
    )
    ctx["pk_overview"] = build_pk_multicompound_analyte_overview_context(
        analyte=analyte,
        study=study,
        pipeline_result=pr,
        output_language=output_language,
    )
    ctx["analyte_display_zh"] = analyte.name
    ctx["is_display_zh"] = analyte.is_name
    ctx["concentration_unit"] = unit
    ctx["section_title"] = str(analyte.name or "").strip() or t(
        output_language, "待测物", "Analyte"
    )
    return ctx


def render_pk_multicompound_analyze_report_html(
    *,
    out_dir: Path,
    scheme_xlsx: Path,
    study_parameters_xlsx: Path,
    result_csv: Path,
    study: "MulticompoundStudySpec",
    study_tpl: dict[str, str],
    analyte_results: list[dict[str, Any]],
    out_html: Optional[Path] = None,
    output_language: str = "zh",
) -> Path:
    """多物质 PK：同一 HTML 内按待测物顺序依次展示线性/QC/药时曲线等结果。"""
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_html = (out_html or (out_dir / "pk_multicompound_analyze_report.html")).expanduser().resolve()

    unit = study.concentration_unit
    analyte_by_name = {a.name: a for a in study.analytes}
    sections: list[dict[str, Any]] = []
    for res in analyte_results:
        name = str(res.get("analyte") or "")
        analyte = analyte_by_name.get(name)
        if analyte is None:
            continue
        sections.append(
            build_pk_multicompound_analyte_section_context(
                work_dir=out_dir,
                scheme_xlsx=scheme_xlsx,
                result_csv=result_csv,
                pipeline_result=res,
                analyte=analyte,
                study=study,
                output_language=output_language,
            )
        )

    title = t(
        output_language,
        "多物质 PK 定量分析报告",
        "Multicompound PK quantification report",
    )
    ctx = {
        "title": title,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scheme_xlsx": scheme_xlsx.resolve().as_posix(),
        "result_csv": result_csv.resolve().as_posix(),
        "study_parameters_xlsx": Path(study_parameters_xlsx).resolve().as_posix(),
        "concentration_unit": unit,
        "study_overview": build_pk_multicompound_study_overview_context(
            study_tpl=study_tpl,
            study=study,
            output_language=output_language,
        ),
        "analyte_sections": sections,
        "labels": build_pk_analyze_report_labels(output_language, concentration_unit=unit),
        "html_lang": html_lang_attr(output_language),
        "scheme_path_label": t(output_language, "进样方案", "Injection scheme"),
        "result_path_label": t(output_language, "定量结果", "Quant result"),
        "study_params_label": t(output_language, "分析输入模板", "Analysis input template"),
    }

    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("pk_multicompound_analyze_report.html.j2")
    html = tpl.render(**ctx)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html
