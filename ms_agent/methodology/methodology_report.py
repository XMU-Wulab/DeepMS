from __future__ import annotations

import html as html_module
import importlib.util
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ms_agent.llm.client import LLMConfig, LLMError, chat_completion
from ms_agent.utils.i18n import (
    batch3_scheme_display_label,
    build_methodology_report_labels,
    build_quant_ui_labels,
    criteria_batch3_stability_display_m10,
    criteria_carryover,
    criteria_dilution_integrity,
    criteria_linearity_m10,
    criteria_matrix_effect,
    criteria_qc_accuracy_precision,
    criteria_selectivity_20_5,
    criteria_selectivity_section_m10,
    criteria_specificity_lqc,
    criteria_stability_baseline,
    html_lang_attr,
    linear_range_description_text,
    llm_ctx_pass_label,
    localize_methodology_report_text,
    methodology_llm_system_prompt,
    methodology_llm_user_prefix,
    methodology_report_title,
    normalize_lang,
    quant_term,
    sample_type_label,
    scheme_sample_type_label,
    matrix_id_display_label,
    specificity_fig_overview_note,
    specificity_strip_item_label,
    t,
)
from ms_agent.methodology.mrm_ion_pairs import MrmQuartet, resolve_mrm_quartet
from ms_agent.methodology.methodology_scheme import read_batch_scheme
from ms_agent.methodology.scheme_locale import (
    BATCH2_MATRIX_EFFECT_SCHEME_PATTERN,
    DEFAULT_METHODOLOGY_CONC_UNIT,
    METHODOLOGY_RESULT_ANALYSIS_SCRIPT,
    resolve_methodology_concentration_unit,
)

_meth_report_conc_unit: str = DEFAULT_METHODOLOGY_CONC_UNIT


def _meth_conc_unit() -> str:
    return _meth_report_conc_unit

_METHODOLOGY_ANALYSIS_SPEC = "ms_agent_methodology_analysis_lib"

# 方法学 HTML 报告仅扫描并展示 Batch1–Batch3（忽略 Batch4/Batch5 等目录）。
# 校准曲线图与校准表仅对此三批导出；批间汇总等逻辑亦仅针对 Batch1–Batch3。
METHODOLOGY_REPORT_BATCH_ORDER = ("Batch1", "Batch2", "Batch3")
LINEAR_REPORT_BATCH_SHEETS = frozenset(METHODOLOGY_REPORT_BATCH_ORDER)
# _build_one_batch_section：不传入 fixed_sample_weight，由 linear_range 自动选权
_LINEAR_RANGE_WEIGHT_AUTO = object()
# Batch1 尚未成功跑完一节时，Batch2/3 无法沿用权重，仍自动选权
_BATCH1_SELECTED_WEIGHT_PENDING = object()

# 报告用：先述 M10接受标准 / 评价说明，再述本次分析结果（与模板配套）。正文不再加 ICH M10： 前缀。
CRITERIA_ZH_LINEARITY_M10 = criteria_linearity_m10("zh")
CRITERIA_ZH_SELECTIVITY_20_5 = criteria_selectivity_20_5("zh")
CRITERIA_ZH_SELECTIVITY_SECTION = criteria_selectivity_section_m10("zh")
CRITERIA_ZH_SPECIFICITY_LQC = criteria_specificity_lqc("zh")
# 特异性小节：与「谱图总览」呼应的固定说明（有 LQC 数据时置于 intro_zh）
SPECIFICITY_FIG_OVERVIEW_ZH = (
    "下面展示双空白基质样品、LLOQ样品和一组更高浓度样品（LQC样品）的定量谱图，以便进一步判断特异性。"
)
CRITERIA_ZH_CARRYOVER = criteria_carryover("zh")
CRITERIA_ZH_DQC = criteria_dilution_integrity("zh")
CRITERIA_ZH_MATRIX_EFFECT = criteria_matrix_effect("zh")

CRITERIA_ZH_QC_INTRA_BATCH = criteria_qc_accuracy_precision("zh")
CRITERIA_ZH_QC_INTERBATCH = criteria_qc_accuracy_precision("zh")
CRITERIA_ZH_STABILITY_BASELINE = criteria_stability_baseline("zh")
# Batch3 短期/冻融/长期稳定性展示小节：requirement_zh 置于模板「M10接受标准：」之后
CRITERIA_ZH_BATCH3_STABILITY_DISPLAY_M10 = criteria_batch3_stability_display_m10("zh")

# 合并表中「类型」相关行顺序：LLOQ → LQC → MQC → HQC；其余无法识别置后
_METHODOLOGY_QC_LEVEL_ORDER: tuple[str, ...] = ("LLOQ", "LQC", "MQC", "HQC")
_QC_LEVEL_IN_LABEL_RE = re.compile(r"\b(LLOQ|LQC|MQC|HQC)\b")


def _qc_level_sort_index(label: str) -> int:
    """从质控缩写或含括号的方案全名（如「新鲜基准QC (LQC)」）解析排序序号；未知为 99。"""
    s = str(label or "").strip()
    if not s:
        return 99
    if s in _METHODOLOGY_QC_LEVEL_ORDER:
        return _METHODOLOGY_QC_LEVEL_ORDER.index(s)
    m = _QC_LEVEL_IN_LABEL_RE.search(s)
    if m:
        tok = m.group(1)
        try:
            return _METHODOLOGY_QC_LEVEL_ORDER.index(tok)
        except ValueError:
            return 99
    return 99


def load_methodology_analysis_module():
    """加载 methodology_injection_result_analysis.py（不执行 _shangyang_main，仅函数定义）。"""
    path = Path(__file__).resolve().parent / METHODOLOGY_RESULT_ANALYSIS_SCRIPT
    spec = importlib.util.spec_from_file_location(_METHODOLOGY_ANALYSIS_SPEC, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载：{path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _format_g(x: Any) -> str:
    """标示/名义浓度（μg/mL）在表格与合成中文句中的展示：固定两位小数。"""
    if x is None:
        return "—"
    try:
        if pd.isna(x):
            return "—"
    except (TypeError, ValueError):
        pass
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(v) or np.isinf(v):
        return "—"
    return f"{v:.2f}"


def _format_ac_is_limit(x: float) -> str:
    """待测物限度 / 内标限度（峰面积阈值）：报告表格与说明文字固定两位小数。"""
    if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))):
        return "—"
    return f"{float(x):.2f}"


def _format_internal_standard_peak_tabular(x: Any) -> str:
    """峰面积类表格数值：固定两位小数（如待测物峰面积、内标峰面积、LLOQ 待测物均值等列）。"""
    if x is None:
        return "—"
    try:
        if pd.isna(x):
            return "—"
    except (TypeError, ValueError):
        pass
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(v) or np.isinf(v):
        return "—"
    return f"{v:.2f}"


def _format_table_resp_back(x: Any) -> str:
    """表格列「响应（待测物/内标）」「测定浓度 (μg/mL)」及对应均值/标准差等：固定两位小数。"""
    if x is None:
        return "—"
    try:
        if pd.isna(x):
            return "—"
    except (TypeError, ValueError):
        pass
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(v) or np.isinf(v):
        return "—"
    return f"{v:.2f}"


def _format_accuracy_percent(x: Any) -> str:
    """正文与表格中的准确度（%）、%CV（精密度）等百分比类数值：固定两位小数。"""
    if x is None:
        return "—"
    try:
        if pd.isna(x):
            return "—"
    except (TypeError, ValueError):
        pass
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if np.isnan(v) or np.isinf(v):
        return "—"
    return f"{v:.2f}"


def _qc_item_label_redundant_to_qc(items_val: Any, qc_label: str) -> bool:
    """items 与质控标签同义时不重复写入「类型」列（避免批间表出现 LLOQ LLOQ）。"""
    lab = str(qc_label).strip()
    if not lab:
        return True
    lab_u = lab.upper().replace(" ", "")
    if items_val is None:
        return True
    try:
        if pd.isna(items_val):
            return True
    except (TypeError, ValueError):
        pass
    st = str(items_val).strip()
    if not st:
        return True
    st_c = st.upper().replace(" ", "")
    if st_c == lab_u:
        return True
    # 去掉开头重复的 QC 缩写（如 LLOQLLOQ、LLOQ LLOQ）
    t = st_c
    while t.startswith(lab_u):
        t = t[len(lab_u) :].lstrip(" \t，,;；")
    if not t:
        return True
    # 去掉前缀 QC 标签后仅剩中文/标点等（如 LLOQ样品、LLOQ 样品）
    if not re.search(r"[A-Za-z0-9]", t):
        return True
    return False


_format_cv_percent = _format_accuracy_percent


def _zh_join_with_he(parts: List[str]) -> str:
    """两项用「和」，多项用顿号且末项前用「和」，如 A、B和C。"""
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]}和{parts[1]}"
    return "、".join(parts[:-1]) + f"和{parts[-1]}"


def _en_join_with_and(parts: List[str]) -> str:
    """English list join: A and B; A, B, and C."""
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + f", and {parts[-1]}"


def _matrix_effect_needles_inner(injections: List[int], output_language: str = "zh") -> str:
    """基质效应摘要中准确度括号内的针次列举。"""
    xs = sorted({int(x) for x in injections})
    if normalize_lang(output_language) == "en":
        if len(xs) == 1:
            return f"inj. {xs[0]}"
        return "inj. " + ", ".join(str(n) for n in xs)
    return "，".join(f"第{n}针" for n in xs)


def _matrix_effect_src_summary_label(source: Any, output_language: str = "zh") -> str:
    if pd.isna(source):
        return t(output_language, "基质未知来源", "matrix of unknown source")
    try:
        n = int(source)
        return t(output_language, f"基质来源{n}", f"matrix source {n}")
    except (TypeError, ValueError):
        return t(output_language, f"基质来源({source})", f"matrix source ({source})")


def _inbatch_qc_needles_inner(injections: List[int], output_language: str = "zh") -> str:
    """批次内 QC 摘要中准确度括号内的针次列举。"""
    xs = sorted({int(x) for x in injections})
    if normalize_lang(output_language) == "en":
        if len(xs) == 1:
            return f"inj. {xs[0]}"
        return "inj. " + ", ".join(str(n) for n in xs)
    return "、".join(f"第{n}针" for n in xs)


_BATCH_SHEET_ORDER: Dict[str, int] = {"Batch1": 1, "Batch2": 2, "Batch3": 3}


def _batch_sheet_sort_key(batch_sheet: str) -> int:
    return _BATCH_SHEET_ORDER.get(batch_sheet, 99)


def methodology_batch3_present(
    batch3: Optional[Dict[str, Any]] = None,
    *,
    batches: Optional[List[Dict[str, Any]]] = None,
) -> bool:
    """是否存在可用于稳定性评价的 Batch3（非 skipped）。"""
    b = batch3
    if b is None and batches:
        for row in batches:
            if str(row.get("batch_sheet") or "") == "Batch3":
                b = row
                break
    if not b or not isinstance(b, dict):
        return False
    if b.get("skipped"):
        return False
    return str(b.get("batch_sheet") or "") == "Batch3"


def _interbatch_batch_needle(batch_sheet: str, inj: int, output_language: str = "zh") -> str:
    if normalize_lang(output_language) == "en":
        return f"{batch_sheet} inj. {inj}"
    return f"{batch_sheet}第{inj}针"


def _interbatch_needles_inner(
    batch_injections: List[tuple[str, int]],
    output_language: str = "zh",
) -> str:
    uniq = sorted(
        {(str(bs), int(inj)) for bs, inj in batch_injections},
        key=lambda p: (_batch_sheet_sort_key(p[0]), p[1]),
    )
    sep = ", " if normalize_lang(output_language) == "en" else "、"
    return sep.join(_interbatch_batch_needle(bs, inj, output_language) for bs, inj in uniq)


def _analyte_is_limit_fail_because(
    ac_fail: bool,
    is_fail: bool,
    output_language: str = "zh",
) -> str:
    if ac_fail and is_fail:
        return t(
            output_language,
            "待测物与内标均未满足M10要求",
            "analyte and IS did not meet M10 criteria",
        )
    if ac_fail:
        return t(output_language, "待测物未满足M10要求", "analyte did not meet M10 criteria")
    return t(output_language, "内标未满足M10要求", "IS did not meet M10 criteria")


def _double_blank_fail_location_phrase(
    *,
    fail_line_prefix: str,
    inj: int,
    mid_raw: Any,
    omit_matrix_id_column: bool,
    output_language: str,
) -> str:
    is_en = normalize_lang(output_language) == "en"
    if omit_matrix_id_column:
        return (
            f"{fail_line_prefix} (inj. {inj})"
            if is_en
            else f"{fail_line_prefix}（第{inj}针）"
        )
    qual = _zh_matrix_source_qualifier(mid_raw)
    if is_en:
        if qual == "未知来源":
            src = "of unknown source"
        elif qual.startswith("来源"):
            src = f"source {qual[2:]}"
        else:
            src = qual
        return f"matrix {src} (inj. {inj})"
    return f"{fail_line_prefix}{qual}（第{inj}针）"


def _merge_double_blank_fail_summary(
    fail_entries: List[tuple[str, str]],
    output_language: str = "zh",
) -> str:
    if not fail_entries:
        return ""
    is_en = normalize_lang(output_language) == "en"
    order: List[str] = []
    by_because: Dict[str, List[str]] = {}
    for loc, bec in fail_entries:
        if bec not in by_because:
            order.append(bec)
            by_because[bec] = []
        by_because[bec].append(loc)
    parts: List[str] = []
    for bec in order:
        locs = by_because[bec]
        if is_en:
            joined = _en_join_with_and(locs) if len(locs) > 1 else locs[0]
            parts.append(f"{joined} did not pass because {bec}.")
        else:
            parts.append(f"{'、'.join(locs)}没有通过，因为{bec}。")
    return " ".join(parts)


def _matrix_id_cell_str(mid_raw: Any) -> str:
    """双空白表 matrix_id 列原始展示串（如 来源2）或 '—'。"""
    if pd.isna(mid_raw):
        return "—"
    s = str(mid_raw).strip()
    return s if s else "—"


def _zh_matrix_source_qualifier(mid_raw: Any) -> str:
    """与 fail_line_prefix 拼接：如 基质 + 来源2 → 基质来源2；未知为 未知来源。"""
    s = _matrix_id_cell_str(mid_raw)
    if s == "—":
        return "未知来源"
    return s


def _matrix_effect_src_qc_label(
    source: Any,
    nominal_v: Any,
    nominal_label_by_float: Dict[float, str],
    output_language: str = "zh",
) -> str:
    if pd.isna(source):
        src_text = t(output_language, "基质未知来源", "matrix unknown")
    else:
        try:
            src_text = t(output_language, f"基质{int(source)}", f"matrix {int(source)}")
        except (TypeError, ValueError):
            src_text = t(output_language, f"基质({source})", f"matrix ({source})")
    if pd.isna(nominal_v):
        qc_lab = "QC"
    else:
        try:
            nv = float(nominal_v)
        except (TypeError, ValueError):
            qc_lab = "QC"
        else:
            qc_lab = "QC"
            for k, lab in nominal_label_by_float.items():
                if np.isclose(nv, k, rtol=0.0, atol=max(1e-12, abs(k) * 1e-9)):
                    qc_lab = lab
                    break
    return f"{src_text}-{qc_lab}"


def _matrix_source_full_label(mid_raw: Any, output_language: str = "zh") -> str:
    if normalize_lang(output_language) == "en":
        qual = _zh_matrix_source_qualifier(mid_raw)
        if qual == "未知来源":
            return "matrix of unknown source"
        if qual.startswith("来源"):
            return f"matrix source {qual[2:]}"
        return f"matrix {qual}"
    return f"基质{_zh_matrix_source_qualifier(mid_raw)}"


def _parse_dqc_nominal_ug_ml(val: Any) -> float:
    """与 methodology_injection_result_analysis.py 中 `float(x.split()[0])` 一致，解析失败返回 nan。"""
    if val is None:
        return float("nan")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return float("nan")
        return v
    s = str(val).strip()
    if not s:
        return float("nan")
    try:
        return float(s.split()[0])
    except (ValueError, IndexError):
        return float("nan")


def _linear_weight_short_label_for_report(sw: Any, output_language: str = "zh") -> str:
    """线性权重在报告对比表中的简称（与 methodology_injection_result_analysis 中 sample_weight 键一致）。"""
    is_en = normalize_lang(output_language) == "en"
    if sw is None:
        return "None" if is_en else "无权重"
    if sw == "1/x2":
        return "1/x²"
    if sw == "1/y2":
        return "1/y²"
    return str(sw)


def _linear_weight_winner_phrase(sw: Any, output_language: str = "zh") -> str:
    """表后说明中的权重前缀（纯文本，由调用方 html.escape）。"""
    is_en = normalize_lang(output_language) == "en"
    if sw is None:
        return "unweighted" if is_en else "不加权重"
    label = _linear_weight_short_label_for_report(sw, output_language)
    return f"{label} weighting" if is_en else f"{label} 权重"


def _linear_weighting_r2_matrix_html(attempts: Any, output_language: str = "zh") -> str:
    """
    各权重全点拟合：首行为方案列名，第二行「合格点数」，第三行 R²（不适用为 —）。
    """
    if not attempts or not isinstance(attempts, list):
        return ""
    headers: List[str] = []
    cells_r2: List[str] = []
    cells_np: List[str] = []
    for row in attempts:
        if not isinstance(row, dict):
            continue
        sw = row.get("sample_weight")
        headers.append(html_module.escape(_linear_weight_short_label_for_report(sw, output_language)))
        r2v = row.get("r2_first_fit_all_points")
        npass = row.get("n_pass_first_fit_all_points")
        valid = bool(row.get("valid"))
        try:
            if valid and npass is not None:
                cells_np.append(html_module.escape(str(int(npass))))
            else:
                cells_np.append("—")
        except (TypeError, ValueError):
            cells_np.append("—")
        try:
            if valid and r2v is not None and np.isfinite(float(r2v)):
                cells_r2.append(html_module.escape(f"{float(r2v):.4f}"))
            else:
                cells_r2.append("—")
        except (TypeError, ValueError):
            cells_r2.append("—")
    if not headers:
        return ""
    is_en = normalize_lang(output_language) == "en"
    corner_w = "Weighting" if is_en else "权重"
    corner_np = "Acceptable points" if is_en else "合格点数"
    th_corner = f'<th scope="col" class="linear-weight-r2-corner">{corner_w}</th>'
    ths = th_corner + "".join(f"<th scope=\"col\">{h}</th>" for h in headers)
    td_np_label = (
        f'<th scope="row" class="linear-weight-r2-corner">{corner_np}</th>'
    )
    tds_np = td_np_label + "".join(f"<td>{c}</td>" for c in cells_np)
    td_r2_label = '<th scope="row" class="linear-weight-r2-corner">R<sup>2</sup></th>'
    tds_r2 = td_r2_label + "".join(f"<td>{c}</td>" for c in cells_r2)
    return (
        '<table class="linear-weight-r2-mini"><tbody>'
        f"<tr>{ths}</tr>"
        f'<tr class="linear-weight-r2-row-npass">{tds_np}</tr>'
        f"<tr>{tds_r2}</tr></tbody></table>"
    )


def _linear_weight_selection_summary_html(sw: Any, output_language: str = "zh") -> str:
    """权重选择结论句 HTML（简称加粗）。"""
    label = _linear_weight_short_label_for_report(sw, output_language)
    label_html = f"<strong>{html_module.escape(label)}</strong>"
    is_en = normalize_lang(output_language) == "en"
    if is_en:
        if sw is None:
            return f"After comprehensive evaluation, {label_html} was selected for linear regression."
        return f"After comprehensive evaluation, {label_html} weighting was selected for linear regression."
    if sw is None:
        return f"在综合考量下选择{label_html}作为拟合权重。"
    return f"在综合考量下选择{label_html}权重作为拟合权重。"


def _linear_weighting_r2_winner_line_html(attempts: Any, output_language: str = "zh") -> str:
    """表后说明：综合考量后选用的拟合权重（以分析阶段标记的选中方案为准）。"""
    if not attempts or not isinstance(attempts, list):
        return ""

    sel: Optional[Dict[str, Any]] = None
    for row in attempts:
        if isinstance(row, dict) and bool(row.get("selected_by_pass_then_r2_first_pass")):
            sel = row
            break

    sw: Any = None
    if sel is not None:
        sw = sel.get("sample_weight")
    else:
        best_r2: Optional[float] = None
        for row in attempts:
            if not isinstance(row, dict) or not bool(row.get("valid")):
                continue
            r2v = row.get("r2_first_fit_all_points")
            if r2v is None:
                continue
            try:
                rv = float(r2v)
            except (TypeError, ValueError):
                continue
            if not np.isfinite(rv):
                continue
            if best_r2 is None or rv > best_r2:
                best_r2 = rv
                sw = row.get("sample_weight")

    if sel is None and sw is None:
        return ""

    return (
        f'<p class="linear-weight-r2-winner">'
        f"{_linear_weight_selection_summary_html(sw, output_language)}"
        f"</p>"
    )


def _weighting_selection_display_text(
    leq: Dict[str, Any],
    mod: Any,
    output_language: str = "zh",
) -> str:
    raw = str(leq.get("weighting_selection_zh") or "").strip()
    if normalize_lang(output_language) != "en":
        return raw
    sw = leq.get("sample_weight")
    if raw.startswith("该批线性权重固定"):
        try:
            wlabel = mod._linear_weight_label(sw, "en")
        except Exception:
            wlabel = _linear_weight_short_label_for_report(sw, "en")
        npass = leq.get("selected_n_pass_first_fit_all_points")
        r2 = leq.get("selected_r2_first_fit_all_points")
        try:
            r2s = f"{float(r2):.4f}" if r2 is not None and np.isfinite(float(r2)) else "—"
        except (TypeError, ValueError):
            r2s = "—"
        try:
            nps = str(int(npass)) if npass is not None else "—"
        except (TypeError, ValueError):
            nps = "—"
        return f"Linear weighting fixed to Batch1: {wlabel} (acceptable points={nps}, R²={r2s})."
    if raw.startswith("在综合考量下选择"):
        label = _linear_weight_short_label_for_report(sw, "en")
        if sw is None:
            return f"After comprehensive evaluation, {label} was selected for linear regression."
        return f"After comprehensive evaluation, {label} weighting was selected for linear regression."
    if raw.startswith("在多种加权方案下选定"):
        try:
            wlabel = mod._linear_weight_label(sw, "en")
        except Exception:
            wlabel = _linear_weight_short_label_for_report(sw, "en")
        return f"Selected under multiple weighting schemes: {wlabel}."
    return localize_methodology_report_text(raw, "en")


def _linear_weighting_r2_block_html(
    attempts: Any,
    output_language: str = "zh",
) -> str:
    """表格 + 表后说明（合格点数最多 → 同点数下 R² 择优 → 故选择该方法）。"""
    tab = _linear_weighting_r2_matrix_html(attempts, output_language)
    if not tab:
        return ""
    return tab + _linear_weighting_r2_winner_line_html(attempts, output_language)


def _rel_path_for_html_report(abs_path: Optional[str], work_dir: Path) -> Optional[str]:
    """峰图绝对路径 → 相对 work_dir 的 URL 路径（与 methodology_report.html 同目录）。"""
    if not abs_path or not isinstance(abs_path, str):
        return None
    p = Path(abs_path).expanduser()
    if not p.is_file():
        return None
    try:
        rel = Path(os.path.relpath(p.resolve(), work_dir.resolve()))
        return rel.as_posix()
    except ValueError:
        return None


def _peak_figures_for_injection(
    result_df: pd.DataFrame,
    injection_order: int,
    *,
    batch_folder: str,
    work_dir: Path,
) -> Tuple[Optional[str], Optional[str]]:
    """按进样顺序从 result 表与 BatchN_result/figures 解析待测物/内标普图相对路径。"""
    try:
        inj = int(injection_order)
    except (TypeError, ValueError):
        return None, None
    idx = inj - 1
    if idx < 0 or idx >= len(result_df):
        return None, None
    row = result_df.iloc[idx]
    file_name = str(row.get("file") or "").strip()
    if not file_name:
        return None, None
    fig_dir = (work_dir / batch_folder / "figures").resolve()
    fig_ac: Optional[str] = None
    fig_is: Optional[str] = None
    ac_pi = row.get("AC_peak_index")
    is_pi = row.get("IS_peak_index")
    if ac_pi is not None and not (isinstance(ac_pi, float) and np.isnan(ac_pi)):
        cand = fig_dir / f"{file_name}-peak{int(ac_pi)}.png"
        fig_ac = _rel_path_for_html_report(str(cand), work_dir)
    if is_pi is not None and not (isinstance(is_pi, float) and np.isnan(is_pi)):
        cand = fig_dir / f"{file_name}-peak{int(is_pi)}.png"
        fig_is = _rel_path_for_html_report(str(cand), work_dir)
    return fig_ac, fig_is


def _validation_status_text(status: str, output_language: str) -> str:
    st = str(status or "").strip().lower()
    if st == "pass":
        return t(output_language, "通过", "Pass")
    if st == "fail":
        return t(output_language, "未通过", "Fail")
    return t(output_language, "未评估", "Not evaluated")


def _validation_flag_from_optional(flag: Any) -> str:
    if flag is None:
        return "skip"
    return "pass" if bool(flag) else "fail"


def _batch_linear_validation_status(batches: List[Dict[str, Any]]) -> str:
    flags: List[str] = []
    for b in batches or []:
        if b.get("skipped"):
            continue
        flags.append("pass" if b.get("linear_ok") else "fail")
    if not flags:
        return "skip"
    if all(f == "pass" for f in flags):
        return "pass"
    if any(f == "fail" for f in flags):
        return "fail"
    return "skip"


def build_methodology_validation_summary(
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    *,
    output_language: str = "zh",
) -> List[Dict[str, str]]:
    """各验证模块通过/未通过/未评估摘要（多待测物报告 overview 后展示）。"""
    labels = build_methodology_report_labels(output_language)
    by_sheet = {str(b.get("batch_sheet") or ""): b for b in batches or []}
    b1 = by_sheet.get("Batch1") or {}

    def _row(label: str, status: str) -> Dict[str, str]:
        return {
            "label": label,
            "status": status,
            "status_text": _validation_status_text(status, output_language),
        }

    rows: List[Dict[str, str]] = [
        _row(
            t(output_language, "各批校准曲线/LLOQ", "Calibration curve / LLOQ (all batches)"),
            _batch_linear_validation_status(batches),
        ),
    ]

    for sheet_key, title_zh, title_en in (
        ("Batch1", "Batch1 双空白基质", "Batch1 double-blank matrix"),
        ("Batch2", "Batch2 双空白基质", "Batch2 double-blank matrix"),
        ("Batch3", "Batch3 双空白基质", "Batch3 double-blank matrix"),
    ):
        sec = (by_sheet.get(sheet_key) or {}).get("blank_matrix")
        rows.append(
            _row(
                t(output_language, title_zh, title_en),
                _validation_flag_from_optional(sec.get("all_pass") if isinstance(sec, dict) else None),
            )
        )

    for sheet_key, title_zh, title_en in (
        ("Batch1", "Batch1 零浓度样品", "Batch1 zero-concentration samples"),
        ("Batch2", "Batch2 零浓度样品", "Batch2 zero-concentration samples"),
        ("Batch3", "Batch3 零浓度样品", "Batch3 zero-concentration samples"),
    ):
        sec = (by_sheet.get(sheet_key) or {}).get("zero_concentration")
        rows.append(
            _row(
                t(output_language, title_zh, title_en),
                _validation_flag_from_optional(sec.get("all_pass") if isinstance(sec, dict) else None),
            )
        )

    rows.extend(
        [
            _row(
                labels.get("selectivity") or t(output_language, "选择性", "Selectivity"),
                _validation_flag_from_optional(
                    (b1.get("selectivity") or {}).get("all_pass") if isinstance(b1.get("selectivity"), dict) else None
                ),
            ),
            _row(
                labels.get("specificity") or t(output_language, "特异性", "Specificity"),
                _validation_flag_from_optional(
                    (b1.get("specificity") or {}).get("all_pass") if isinstance(b1.get("specificity"), dict) else None
                ),
            ),
            _row(
                labels.get("carryover") or t(output_language, "残留", "Carryover"),
                _validation_flag_from_optional(
                    (b1.get("carryover") or {}).get("all_pass") if isinstance(b1.get("carryover"), dict) else None
                ),
            ),
            _row(
                labels.get("dilution_integrity") or t(output_language, "稀释可靠性", "Dilution integrity"),
                _validation_flag_from_optional(
                    (b1.get("dqc") or {}).get("overall_pass") if isinstance(b1.get("dqc"), dict) else None
                ),
            ),
            _row(
                labels.get("matrix_effect") or t(output_language, "基质效应", "Matrix effect"),
                _validation_flag_from_optional(
                    ((by_sheet.get("Batch2") or {}).get("matrix_spike") or {}).get("all_pass")
                    if isinstance((by_sheet.get("Batch2") or {}).get("matrix_spike"), dict)
                    else None
                ),
            ),
        ]
    )

    stab_statuses: List[str] = []
    b3 = by_sheet.get("Batch3") or {}
    has_batch3 = methodology_batch3_present(b3 if isinstance(b3, dict) and b3 else None)
    if has_batch3:
        for key in (
            "stability_baseline",
            "short_term_room_stability",
            "freeze_thaw_stability",
            "long_term_storage_stability",
        ):
            sec = b3.get(key)
            if not isinstance(sec, dict):
                continue
            flag = sec.get("overall_all_pass")
            if flag is None and key != "stability_baseline":
                continue
            if key == "stability_baseline":
                flag = sec.get("overall_all_pass")
            stab_statuses.append(_validation_flag_from_optional(flag))
    if has_batch3:
        if stab_statuses:
            if all(s == "pass" for s in stab_statuses):
                stab = "pass"
            elif any(s == "fail" for s in stab_statuses):
                stab = "fail"
            else:
                stab = "skip"
        else:
            stab = "skip"
        rows.append(
            _row(
                labels.get("stability") or t(output_language, "稳定性", "Stability"),
                stab,
            )
        )

    inbatch_flags = [
        _validation_flag_from_optional((b.get("inbatch_qc") or {}).get("overall_all_pass"))
        for b in batches or []
        if isinstance(b.get("inbatch_qc"), dict)
    ]
    if inbatch_flags:
        inbatch = "pass" if all(f == "pass" for f in inbatch_flags) else ("fail" if any(f == "fail" for f in inbatch_flags) else "skip")
    else:
        inbatch = "skip"
    rows.append(
        _row(
            labels.get("within_batch_accuracy_precision")
            or t(output_language, "批次内准确度与精密度", "Within-run accuracy and precision"),
            inbatch,
        )
    )

    ib = interbatch_qc if isinstance(interbatch_qc, dict) else None
    if ib is not None:
        if ib.get("skipped_due_to_linear_fail"):
            inter = "skip"
        else:
            inter = _validation_flag_from_optional(ib.get("overall_all_pass"))
        rows.append(
            _row(
                labels.get("inter_batch_accuracy_precision")
                or t(output_language, "批间准确度与精密度", "Between-run accuracy and precision"),
                inter,
            )
        )
    return rows


def _eval_double_blank_bdf(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    batch_sheet: str,
    *,
    msg_lloq_read_fail: str,
    msg_lloq_empty: str,
    msg_blank_extract_fail: str,
    msg_blank_empty: str,
    blank_extract_fn=None,
) -> tuple[Optional[pd.DataFrame], str, Optional[bool]]:
    """
    读取 LLOQ 与双空白基质进样，计算 20%/5% 限值与通过列；失败时返回 (None, summary_zh, all_pass)。
    blank_extract_fn：默认 extract_routine_double_blank_items；选择性评价用 extract_selectivity_double_blank_items。
    """
    batch_dir = (work_dir / f"{batch_sheet}_result").resolve()
    batch_dir_str = str(batch_dir) if batch_dir.is_dir() else None
    extract_blank = blank_extract_fn or mod.extract_routine_double_blank_items
    try:
        lloq = mod.extract_item(
            scheme_df,
            result_df,
            "LLOQ",
            leq,
            match_type="Exact",
            batch_dir=None,
            collect_figures=False,
        )
    except Exception:
        return None, msg_lloq_read_fail, None
    if lloq is None or len(lloq) == 0:
        return None, msg_lloq_empty, None
    ac_mean = float(np.nanmean(lloq["PeakArea_AC"]))
    is_mean = float(np.nanmean(lloq["PeakArea_IS"]))
    try:
        blank = extract_blank(
            scheme_df,
            result_df,
            leq,
            batch_dir=batch_dir_str,
            collect_figures=bool(batch_dir_str),
        )
    except Exception:
        return None, msg_blank_extract_fail, None
    if blank is None or len(blank) == 0:
        return None, msg_blank_empty, None

    bdf = blank.copy()
    bdf["matrix_id"] = bdf["items"].astype(str).str.extract(r"(来源\d+)")[0]
    bdf["AC_limit"] = 0.20 * ac_mean
    bdf["IS_limit"] = 0.05 * is_mean
    bdf["AC_pass"] = bdf["PeakArea_AC"] <= bdf["AC_limit"]
    bdf["IS_pass"] = bdf["PeakArea_IS"] <= bdf["IS_limit"]
    bdf["Pass"] = bdf["AC_pass"] & bdf["IS_pass"]
    return bdf, "", None


def _bdf_double_blank_to_table_summary(
    bdf: pd.DataFrame,
    work_dir: Path,
    *,
    all_pass_summary_zh: str,
    fail_line_prefix: str,
    omit_matrix_id_column: bool = False,
    output_language: str = "zh",
) -> tuple[List[Dict[str, Any]], str, bool]:
    """将已带限值与 Pass 列的双空白 DataFrame 转为模板行、summary、all_pass。"""
    rows: List[Dict[str, Any]] = []
    fail_entries: List[tuple[str, str]] = []
    for _, row in bdf.iterrows():
        mid_raw = row["matrix_id"]
        ac_p = bool(row["AC_pass"])
        is_p = bool(row["IS_pass"])
        inj = int(row["injection_orders"])
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        fig_ac_s = str(fig_ac) if fig_ac is not None else None
        fig_is_s = str(fig_is) if fig_is is not None else None
        rec: Dict[str, Any] = {
            "type_zh": sample_type_label(output_language, "双空白基质样品"),
            "injection_order": inj,
            "is_is_evaluated": True,
            "PeakArea_AC": float(row["PeakArea_AC"]),
            "PeakArea_IS": float(row["PeakArea_IS"]),
            "AC_limit": float(row["AC_limit"]),
            "IS_limit": float(row["IS_limit"]),
            "AC_pass": ac_p,
            "IS_pass": is_p,
            "PeakArea_AC_str": _format_internal_standard_peak_tabular(row["PeakArea_AC"]),
            "PeakArea_IS_str": _format_internal_standard_peak_tabular(row["PeakArea_IS"]),
            "AC_limit_str": _format_ac_is_limit(float(row["AC_limit"])),
            "IS_limit_str": _format_ac_is_limit(float(row["IS_limit"])),
            "figure_AC_rel": _rel_path_for_html_report(fig_ac_s, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(fig_is_s, work_dir),
        }
        if not omit_matrix_id_column:
            rec["matrix_id"] = matrix_id_display_label(output_language, mid_raw)
        rows.append(rec)
        if not (ac_p and is_p):
            because = _analyte_is_limit_fail_because(not ac_p, not is_p, output_language)
            loc = _double_blank_fail_location_phrase(
                fail_line_prefix=fail_line_prefix,
                inj=inj,
                mid_raw=mid_raw,
                omit_matrix_id_column=omit_matrix_id_column,
                output_language=output_language,
            )
            fail_entries.append((loc, because))

    all_pass = len(fail_entries) == 0
    summary = (
        all_pass_summary_zh
        if all_pass
        else _merge_double_blank_fail_summary(fail_entries, output_language)
    )
    return rows, summary, all_pass


def _build_batch1_zero_conc_selectivity_table(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> tuple[List[Dict[str, Any]], List[tuple[str, str]], Optional[bool]]:
    """Batch1 选择性：零浓度样品 (来源N)，待测物峰面积 ≤ LLOQ 平均峰面积 20%。"""
    batch_dir = (work_dir / "Batch1_result").resolve()
    batch_dir_str = str(batch_dir) if batch_dir.is_dir() else None
    use_fig = bool(batch_dir_str)
    try:
        lloq = mod.extract_item(
            scheme_df,
            result_df,
            "LLOQ",
            leq,
            match_type="Exact",
            batch_dir=None,
            collect_figures=False,
        )
    except Exception:
        return [], [], None
    if lloq is None or len(lloq) == 0:
        return [], [], None
    ac_limit = 0.20 * float(np.nanmean(lloq["PeakArea_AC"]))
    try:
        zc = mod.extract_selectivity_zero_concentration_items(
            scheme_df,
            result_df,
            leq,
            batch_dir=batch_dir_str,
            collect_figures=use_fig,
        )
    except Exception:
        return [], [], None
    if zc is None or len(zc) == 0:
        return [], [], None

    zdf = zc.sort_values("injection_orders", kind="mergesort")
    fail_entries: List[tuple[str, str]] = []
    ac_limit_str = _format_ac_is_limit(ac_limit)
    table_rows: List[Dict[str, Any]] = []
    for _, row in zdf.iterrows():
        inj = int(row["injection_orders"])
        pa = float(row["PeakArea_AC"])
        ok = pa <= ac_limit
        item_label = str(row.get("items", "") or "").strip() or "零浓度样品"
        mid_raw = re.search(r"(来源\d+)", item_label)
        mid_raw = mid_raw.group(1) if mid_raw else None
        if not ok:
            loc = (
                f"Batch1 {item_label} (inj. {inj})"
                if normalize_lang(output_language) == "en"
                else f"Batch1 {item_label}（第{inj}针）"
            )
            because = t(
                output_language,
                "待测物未满足M10要求",
                "analyte did not meet M10 criteria",
            )
            fail_entries.append((loc, because))
        fig_ac = row.get("figure_AC", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        fig_is = row.get("figure_IS", None)
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        table_rows.append({
            "type_zh": sample_type_label(output_language, "零浓度样品"),
            "matrix_id": matrix_id_display_label(output_language, mid_raw),
            "injection_order": inj,
            "is_is_evaluated": False,
            "PeakArea_AC_str": _format_internal_standard_peak_tabular(row["PeakArea_AC"]),
            "PeakArea_IS_str": _format_internal_standard_peak_tabular(row.get("PeakArea_IS")),
            "AC_limit_str": ac_limit_str,
            "IS_limit_str": "—",
            "AC_pass": ok,
            "IS_pass": None,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    all_pass = len(fail_entries) == 0
    return table_rows, fail_entries, all_pass


def _build_batch1_selectivity_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Optional[Dict[str, Any]]:
    """
    Batch1：双空白基质样品选择性 + 零浓度样品 (来源N) 选择性。
    返回 table 行、summary_zh、all_pass；无数据时仍返回说明性 summary。
    """
    bdf, err, ap = _eval_double_blank_bdf(
        scheme_df,
        result_df,
        leq,
        mod,
        work_dir,
        "Batch1",
        msg_lloq_read_fail=t(output_language, "无法读取 LLOQ 数据，未进行选择性评价。", "LLOQ data unavailable; selectivity was not evaluated."),
        msg_lloq_empty=t(
            output_language,
            "方案表中无 LLOQ 进样，无法计算选择性限值，未进行选择性评价。",
            "No LLOQ injection in scheme; selectivity limits could not be calculated.",
        ),
        msg_blank_extract_fail=t(
            output_language,
            "无法提取双空白基质 (来源N) 选择性进样数据。",
            "Double-blank matrix (source N) selectivity data could not be extracted.",
        ),
        msg_blank_empty=t(
            output_language,
            "方案表中未找到双空白基质 (来源N) 选择性进样。",
            "No double-blank matrix (source N) selectivity injections in scheme.",
        ),
        blank_extract_fn=mod.extract_selectivity_double_blank_items,
    )
    rows: List[Dict[str, Any]] = []
    summary = ""
    all_pass: Optional[bool] = None
    if bdf is not None:
        rows, summary, all_pass = _bdf_double_blank_to_table_summary(
            bdf,
            work_dir,
            all_pass_summary_zh=t(
                output_language,
                "Batch1的全部双空白基质进样均满足M10要求。",
                "All Batch1 double-blank matrix injections met M10 criteria.",
            ),
            fail_line_prefix=t(output_language, "基质", "matrix"),
            output_language=output_language,
        )
    zc_rows, zc_fail, zc_all_pass = _build_batch1_zero_conc_selectivity_table(
        scheme_df, result_df, leq, mod, work_dir, output_language=output_language
    )
    if bdf is None and not zc_rows:
        return {
            "requirement_zh": CRITERIA_ZH_SELECTIVITY_SECTION,
            "zero_conc_requirement_zh": "",
            "table": [],
            "zero_conc_table": [],
            "summary_zh": err,
            "all_pass": ap,
        }
    combined_summary = summary
    combined_pass = all_pass
    if zc_rows:
        zc_ok_summary = t(
            output_language,
            "Batch1的全部零浓度样品进样均满足M10要求。",
            "All Batch1 zero-concentration sample injections met M10 criteria.",
        )
        both_ok_summary = t(
            output_language,
            "Batch1的全部双空白基质进样和全部零浓度样品进样均满足M10要求。",
            "All Batch1 double-blank matrix and zero-concentration sample injections met M10 criteria.",
        )
        if bdf is None:
            combined_summary = (
                zc_ok_summary
                if zc_all_pass
                else _merge_double_blank_fail_summary(zc_fail, output_language)
            )
            combined_pass = zc_all_pass
        elif all_pass and zc_all_pass:
            combined_summary = both_ok_summary
            combined_pass = True
        elif zc_all_pass:
            combined_summary = summary
            combined_pass = False
        elif all_pass:
            combined_summary = _merge_double_blank_fail_summary(zc_fail, output_language)
            combined_pass = False
        else:
            combined_summary = (
                f"{summary} {_merge_double_blank_fail_summary(zc_fail, output_language)}".strip()
            )
            combined_pass = False
    merged_table = list(rows)
    if zc_rows:
        merged_table.extend(zc_rows)
    merged_table.sort(key=lambda r: int(r["injection_order"]))
    return {
        "requirement_zh": CRITERIA_ZH_SELECTIVITY_SECTION,
        "zero_conc_requirement_zh": "",
        "table": merged_table,
        "zero_conc_table": [],
        "summary_zh": combined_summary,
        "all_pass": combined_pass,
    }


def _build_batch_blank_matrix_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    batch_sheet: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch1–3：分析批常规双空白基质进样（不含 Batch1 选择性 来源N 条目）。
    """
    out: Dict[str, Any] = {
        "batch_sheet": batch_sheet,
        "requirement_zh": CRITERIA_ZH_SELECTIVITY_20_5,
        "intro_zh": "",
        "summary_zh": "",
        "all_pass": None,
        "table": [],
    }
    bdf, err, ap = _eval_double_blank_bdf(
        scheme_df,
        result_df,
        leq,
        mod,
        work_dir,
        batch_sheet,
        msg_lloq_read_fail=t(
            output_language,
            f"{batch_sheet}：无法读取 LLOQ 数据，未评价双空白基质样品。",
            f"{batch_sheet}: LLOQ data unavailable; double-blank matrix samples were not evaluated.",
        ),
        msg_lloq_empty=t(
            output_language,
            f"{batch_sheet}：方案表中无 LLOQ 进样，无法计算双空白基质样品相关限值，未评价双空白基质样品。",
            f"{batch_sheet}: no LLOQ injection; double-blank matrix limits undefined; samples not evaluated.",
        ),
        msg_blank_extract_fail=t(
            output_language,
            f"{batch_sheet}：无法提取双空白基质常规进样（双空白 / 双空白基质）数据。",
            f"{batch_sheet}: routine double-blank matrix injection data could not be extracted.",
        ),
        msg_blank_empty=t(
            output_language,
            f"{batch_sheet}：方案表中未找到双空白或双空白基质常规进样。",
            f"{batch_sheet}: no routine double-blank or double-blank matrix injection in scheme.",
        ),
    )
    if bdf is None:
        out["summary_zh"] = err
        out["all_pass"] = ap
        return out
    rows, summary, all_pass = _bdf_double_blank_to_table_summary(
        bdf,
        work_dir,
        all_pass_summary_zh=t(
            output_language,
            f"{batch_sheet}的全部双空白基质样品进样均满足M10要求。",
            f"All {batch_sheet} double-blank matrix injections met M10 criteria.",
        ),
        fail_line_prefix=t(
            output_language,
            f"{batch_sheet} 双空白基质样品",
            f"{batch_sheet} double-blank matrix sample",
        ),
        omit_matrix_id_column=True,
        output_language=output_language,
    )
    out["table"] = rows
    out["summary_zh"] = summary
    out["all_pass"] = all_pass
    return out


def _compose_matrix_effect_failed_summary(
    mdf: pd.DataFrame,
    prec: pd.DataFrame,
    output_language: str = "zh",
) -> str:
    """Batch2 基质效应未通过时的合并摘要。"""
    is_en = normalize_lang(output_language) == "en"
    join_labels = _en_join_with_and if is_en else _zh_join_with_he
    fail_sep = "; " if is_en else "；"
    ok_join = ", " if is_en else "、"

    src_keys: List[Any] = []
    for s in mdf["source"].unique().tolist():
        if s not in src_keys:
            src_keys.append(s)
    src_keys.sort(key=lambda x: (pd.isna(x), float("inf") if pd.isna(x) else int(x)))

    def _sub_for(sk: Any) -> pd.DataFrame:
        return mdf[mdf["source"].isna() & pd.isna(sk)] if pd.isna(sk) else mdf[mdf["source"] == sk]

    def _prec_for(sk: Any) -> pd.DataFrame:
        return prec[prec["source"].isna() & pd.isna(sk)] if pd.isna(sk) else prec[prec["source"] == sk]

    acc_only_blocks: List[str] = []
    both_sentences: List[str] = []
    prec_only_labels: List[str] = []

    for sk in src_keys:
        sub = _sub_for(sk)
        if len(sub) == 0:
            continue
        prec_sub = _prec_for(sk)
        acc_bad = sub[~sub["Accuracy_pass"].fillna(False)]
        prec_bad = prec_sub[~prec_sub["Precision_pass"].fillna(False)]
        if len(acc_bad) == 0 and len(prec_bad) == 0:
            continue
        src_label = _matrix_effect_src_summary_label(sk, output_language)
        if len(acc_bad) > 0:
            inj_list = acc_bad.sort_values("injection_orders", kind="mergesort")[
                "injection_orders"
            ].astype(int).tolist()
            needles = _matrix_effect_needles_inner(inj_list, output_language)
            if is_en:
                acc_phrase = f"{src_label} accuracy ({needles})"
                if len(prec_bad) > 0:
                    both_sentences.append(
                        f"{acc_phrase} and precision did not meet acceptance criteria"
                    )
                else:
                    acc_only_blocks.append(acc_phrase)
            else:
                acc_phrase = f"{src_label}的准确度（{needles}）"
                if len(prec_bad) > 0:
                    both_sentences.append(f"{acc_phrase}与精密度均未通过验证")
                else:
                    acc_only_blocks.append(acc_phrase)
        else:
            prec_only_labels.append(src_label)

    fail_chunks: List[str] = []
    if acc_only_blocks:
        if is_en:
            fail_chunks.append(join_labels(acc_only_blocks) + " did not meet acceptance criteria")
        elif len(acc_only_blocks) == 1:
            fail_chunks.append(acc_only_blocks[0] + "未通过验证")
        else:
            fail_chunks.append(join_labels(acc_only_blocks) + "均未通过验证")
    fail_chunks.extend(both_sentences)
    if prec_only_labels:
        if is_en:
            fail_chunks.append(
                join_labels(prec_only_labels) + " precision did not meet acceptance criteria"
            )
        else:
            fail_chunks.append(join_labels(prec_only_labels) + "的精密度未通过验证")

    narrative = fail_sep.join(fail_chunks)

    ok_sources: List[str] = []
    for sk in src_keys:
        sub = _sub_for(sk)
        acc_bad = sub[~sub["Accuracy_pass"].fillna(False)]
        prec_sub = _prec_for(sk)
        prec_bad = prec_sub[~prec_sub["Precision_pass"].fillna(False)]
        if len(acc_bad) == 0 and len(prec_bad) == 0 and len(sub) > 0:
            ok_sources.append(_matrix_effect_src_summary_label(sk, output_language))

    if ok_sources:
        if is_en:
            summary_body = (
                narrative + "; " + join_labels(ok_sources) + " accuracy and precision were acceptable."
            )
        else:
            summary_body = narrative + "，" + ok_join.join(ok_sources) + " 的准确度与精密度均满足要求。"
    else:
        summary_body = narrative + ("." if is_en else "。")

    detail_parts: List[str] = []
    acc_fail_sorted = mdf[~mdf["Accuracy_pass"].fillna(False)].sort_values(
        ["source", "injection_orders"], kind="mergesort", na_position="last"
    )
    for _, r in acc_fail_sorted.iterrows():
        inj = int(r["injection_orders"])
        sk = r["source"]
        n_s = _format_g(float(r["nominal_float"])) if pd.notna(r["nominal_float"]) else "—"
        b_s = (
            _format_table_resp_back(float(r["Back_concentration"]))
            if pd.notna(r["Back_concentration"])
            else "—"
        )
        a_s = _format_accuracy_percent(r["Accuracy"])
        src_label = _matrix_effect_src_summary_label(sk, output_language)
        if is_en:
            detail_parts.append(
                f"{src_label} inj. {inj}: nominal concentration {n_s} {_meth_conc_unit()}, "
                f"measured concentration {b_s} {_meth_conc_unit()}, accuracy {a_s}%"
            )
        else:
            detail_parts.append(
                f"{src_label}第{inj}针：真实浓度 {n_s} {_meth_conc_unit()}，测定浓度 {b_s} {_meth_conc_unit()}，准确度 {a_s}%"
            )

    prec_fail_sorted = prec[~prec["Precision_pass"].fillna(False)].sort_values(
        ["source", "injection_concentration"], kind="mergesort", na_position="last"
    )
    for _, r in prec_fail_sorted.iterrows():
        sk = r["source"]
        n_s = (
            _format_g(float(r["injection_concentration"]))
            if pd.notna(r["injection_concentration"])
            else "—"
        )
        cv_s = _format_cv_percent(r["Response_cv_percent"])
        src_label = _matrix_effect_src_summary_label(sk, output_language)
        if is_en:
            detail_parts.append(
                f"{src_label} at nominal concentration {n_s} {_meth_conc_unit()}, precision (CV%) was {cv_s}"
            )
        else:
            detail_parts.append(
                f"{src_label}在真实浓度 {n_s} {_meth_conc_unit()} 下精密度(%)计算为 {cv_s}"
            )

    if detail_parts:
        if is_en:
            summary_body += " Specifically, " + "; ".join(detail_parts) + "."
        else:
            summary_body += "其中，" + "；".join(detail_parts) + "。"
    return summary_body


def _build_batch2_matrix_spike_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch2 基质效应：逐针准确度 85%–115%；按 source×真实浓度分组的响应 %CV≤15%。
    """
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_MATRIX_EFFECT,
        "intro_zh": "",
        "summary_zh": "",
        "all_pass": None,
        "sample_table": [],
        "precision_table": [],
        "figure_strip": [],
    }
    b_dir = (work_dir / "Batch2_result").resolve()
    batch_dir_str = str(b_dir) if b_dir.is_dir() else None
    try:
        mdf = mod.extract_item(
            scheme_df,
            result_df,
            BATCH2_MATRIX_EFFECT_SCHEME_PATTERN,
            leq,
            match_type="Not Exact",
            batch_dir=batch_dir_str,
            collect_figures=bool(batch_dir_str),
        )
    except Exception:
        out["summary_zh"] = t(
            output_language,
            "Batch2：无法提取基质效应相关进样数据。",
            "Batch2: matrix-effect injection data could not be extracted.",
        )
        return out
    if mdf is None or len(mdf) == 0:
        out["summary_zh"] = t(
            output_language,
            "Batch2：方案表中未找到基质效应（基质来源 / Matrix source）进样。",
            "Batch2: no matrix-effect (matrix source) injections in scheme.",
        )
        return out

    mdf = mdf.copy()
    # 与脚本一致：来源(\d+)（支持来源10 等）；无法解析的记为 NaN
    mdf["source"] = pd.to_numeric(
        mdf["items"].astype(str).str.extract(r"来源(\d+)", expand=False),
        errors="coerce",
    )
    nom = pd.to_numeric(mdf["injection_concentration"], errors="coerce")
    mdf["nominal_float"] = nom
    back = pd.to_numeric(mdf["Back_concentration"], errors="coerce")
    mdf["Accuracy"] = np.where(
        nom.notna() & (nom != 0),
        (back / nom) * 100.0,
        np.nan,
    )
    mdf["Accuracy_pass"] = (mdf["Accuracy"] >= 85.0) & (mdf["Accuracy"] <= 115.0)

    grouped = mdf.groupby(["source", "injection_concentration"], dropna=False)
    prec = grouped["Response"].agg([
        ("n", "count"),
        ("Response_mean", "mean"),
        ("Response_std", "std"),
        (
            "Response_cv_percent",
            lambda x: (x.std() / x.mean() * 100.0) if x.mean() != 0 else np.nan,
        ),
    ]).reset_index()
    prec["Precision_pass"] = prec["Response_cv_percent"] <= 15.0

    nominal_label_by_float: Dict[float, str] = {}
    uniq_nom = sorted({float(x) for x in mdf["nominal_float"].tolist() if pd.notna(x)})
    if len(uniq_nom) == 1:
        nominal_label_by_float = {uniq_nom[0]: "LQC"}
    elif len(uniq_nom) == 2:
        nominal_label_by_float = {uniq_nom[0]: "LQC", uniq_nom[1]: "HQC"}
    elif len(uniq_nom) == 3:
        nominal_label_by_float = {uniq_nom[0]: "LQC", uniq_nom[1]: "MQC", uniq_nom[2]: "HQC"}
    elif len(uniq_nom) > 3:
        nominal_label_by_float = {v: f"QC{i + 1}" for i, v in enumerate(uniq_nom)}

    def _src_qc_zh(s: Any, nominal_v: Any) -> str:
        return _matrix_effect_src_qc_label(s, nominal_v, nominal_label_by_float, output_language)

    sample_rows: List[Dict[str, Any]] = []
    mdf_sorted = mdf.sort_values("injection_orders", kind="mergesort")
    for _, row in mdf_sorted.iterrows():
        inj = int(row["injection_orders"])
        s_raw = row["source"]
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        acc_v = row["Accuracy"]
        acc_ok = bool(row["Accuracy_pass"]) if not pd.isna(row["Accuracy_pass"]) else False
        sample_rows.append({
            "source_zh": _src_qc_zh(s_raw, row["nominal_float"]),
            "injection_order": inj,
            "nominal_str": _format_g(float(row["nominal_float"])) if pd.notna(row["nominal_float"]) else "—",
            "back_str": _format_table_resp_back(row["Back_concentration"]),
            "response_str": _format_table_resp_back(row["Response"]),
            "accuracy_str": _format_accuracy_percent(acc_v),
            "accuracy_pass": acc_ok,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["sample_table"] = sample_rows

    prec_rows: List[Dict[str, Any]] = []
    for _, row in prec.sort_values(["source", "injection_concentration"], kind="mergesort").iterrows():
        cv = row["Response_cv_percent"]
        prec_rows.append({
            "source_zh": _src_qc_zh(row["source"], row["injection_concentration"]),
            "nominal_str": _format_g(float(row["injection_concentration"])) if pd.notna(row["injection_concentration"]) else "—",
            "n": int(row["n"]),
            "mean_str": _format_table_resp_back(float(row["Response_mean"])) if pd.notna(row["Response_mean"]) else "—",
            "std_str": _format_table_resp_back(float(row["Response_std"])) if pd.notna(row["Response_std"]) else "—",
            "cv_str": _format_cv_percent(cv),
            "precision_pass": bool(row["Precision_pass"]) if not pd.isna(row["Precision_pass"]) else False,
        })
    out["precision_table"] = prec_rows

    # 不再生成横向谱图条：逐针表已含待测物 / 内标列，避免与表格重复展示。
    out["figure_strip"] = []

    acc_all = bool(mdf["Accuracy_pass"].fillna(False).all())
    prec_all = bool(prec["Precision_pass"].fillna(False).all()) if len(prec) > 0 else True
    overall = acc_all and prec_all
    out["all_pass"] = overall

    if overall:
        out["summary_zh"] = t(
            output_language,
            "Batch2的全部基质效应考察进样均满足M10要求。",
            "All Batch2 matrix-effect injections met M10 criteria.",
        )
        return out

    out["summary_zh"] = _compose_matrix_effect_failed_summary(mdf, prec, output_language)
    return out


# 各批批次内准确度/精密度（LLOQ/LQC/MQC/HQC），判据相同
_INBATCH_QC_SPECS: tuple[tuple[str, float, float], ...] = (
    ("LLOQ", 80.0, 120.0),
    ("LQC", 85.0, 115.0),
    ("MQC", 85.0, 115.0),
    ("HQC", 85.0, 115.0),
)


def _one_qc_inbatch_block(
    batch_sheet: str,
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    qc_label: str,
    acc_lo: float,
    acc_hi: float,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """单种 QC：逐针准确度 + 测定浓度批次内 %CV。"""
    b_dir = (work_dir / f"{batch_sheet}_result").resolve()
    batch_dir_str = str(b_dir) if b_dir.is_dir() else None
    out: Dict[str, Any] = {
        "qc_label": qc_label,
        "script_results_name": f"{batch_sheet}_{qc_label}_results",
        "accuracy_range_zh": f"{acc_lo:.0f}%–{acc_hi:.0f}%",
        "intro_zh": "",
        "summary_zh": "",
        "has_samples": False,
        "all_pass": None,
        "sample_table": [],
        "back_mean_str": "—",
        "back_std_str": "—",
        "response_mean_str": "—",
        "precision_cv_str": "—",
        "precision_pass": False,
        "precision_figure_AC_rel": None,
        "precision_figure_IS_rel": None,
        "figure_strip": [],
    }
    try:
        qdf = mod.extract_item(
            scheme_df,
            result_df,
            qc_label,
            leq,
            match_type="Exact",
            batch_dir=batch_dir_str,
            collect_figures=bool(batch_dir_str),
        )
    except Exception:
        out["intro_zh"] = ""
        out["summary_zh"] = f"无法提取 {qc_label} 数据。"
        return out
    if qdf is None or len(qdf) == 0:
        out["intro_zh"] = ""
        out["summary_zh"] = f"本批方案表中无 {qc_label} 进样。"
        return out

    out["has_samples"] = True
    slope = float(leq["slope"])
    intercept = float(leq["intercept"])
    qdf = qdf.sort_values("injection_orders", kind="mergesort").copy().reset_index(drop=True)
    nom = pd.to_numeric(qdf["injection_concentration"], errors="coerce").astype(float)
    resp = pd.to_numeric(qdf["Response"], errors="coerce")
    back_arr = mod.calculate_back_calculated(resp.values, slope, intercept)
    back_s = pd.Series(np.asarray(back_arr, dtype=float), index=qdf.index)
    qdf["Back_concentration"] = back_s
    qdf["Accuracy"] = np.where(
        nom.notna() & (nom != 0),
        (back_s / nom) * 100.0,
        np.nan,
    )
    qdf["Accuracy_pass"] = (qdf["Accuracy"] >= acc_lo) & (qdf["Accuracy"] <= acc_hi)

    bm = float(np.nanmean(back_s))
    bs = float(back_s.std(ddof=1)) if len(back_s) > 1 else float("nan")
    if np.isnan(bs) or bm == 0:
        cv = float("nan")
    else:
        cv = (bs / bm) * 100.0
    prec_pass = (not np.isnan(cv)) and (cv >= 0.0) and (cv <= 15.0)
    out["back_mean_str"] = _format_table_resp_back(bm)
    out["back_std_str"] = _format_table_resp_back(bs)
    resp_mean = float(np.nanmean(resp))
    out["response_mean_str"] = _format_table_resp_back(resp_mean) if np.isfinite(resp_mean) else "—"
    out["precision_cv_str"] = _format_cv_percent(cv)
    out["precision_pass"] = prec_pass

    acc_all = bool(qdf["Accuracy_pass"].fillna(False).all())
    out["all_pass"] = bool(acc_all and prec_pass)

    rows: List[Dict[str, Any]] = []
    for i, (_, row) in enumerate(qdf.iterrows()):
        inj = int(row["injection_orders"])
        av = row["Accuracy"]
        n_i = nom.iloc[i]
        item_label = scheme_sample_type_label(
            output_language,
            str(row.get("items", "") or qc_label),
        )
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        rows.append({
            "sample_type": item_label,
            "injection_order": inj,
            "nominal_str": _format_g(float(n_i)) if pd.notna(n_i) else "—",
            "back_str": _format_table_resp_back(row["Back_concentration"]),
            "response_str": _format_table_resp_back(row["Response"]),
            "accuracy_str": _format_accuracy_percent(av),
            "accuracy_pass": bool(row["Accuracy_pass"]) if not pd.isna(row["Accuracy_pass"]) else False,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["sample_table"] = rows

    r0 = qdf.iloc[0]
    fa0 = r0.get("figure_AC", None)
    fi0 = r0.get("figure_IS", None)
    if fa0 is not None and pd.isna(fa0):
        fa0 = None
    if fi0 is not None and pd.isna(fi0):
        fi0 = None
    out["precision_figure_AC_rel"] = _rel_path_for_html_report(str(fa0) if fa0 else None, work_dir)
    out["precision_figure_IS_rel"] = _rel_path_for_html_report(str(fi0) if fi0 else None, work_dir)

    if out["all_pass"]:
        out["summary_zh"] = f"全部{qc_label}进样均满足批次内准确度与精密度要求。"
    else:
        # 详细叙述由 _build_inbatch_accuracy_precision_section 合并生成（与基质效应摘要风格一致）
        out["summary_zh"] = f"{qc_label}：批次内准确度或精密度未满足要求。"
    return out


def _build_inbatch_accuracy_precision_section(
    batch_sheet: str,
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    单批批次内准确度与精密度：底层仍按 LLOQ/LQC/MQC/HQC 计算，报告层合并为一张逐针表与一张精密度表。
    """
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_QC_INTRA_BATCH,
        "intro_zh": "",
        "summary_zh": "",
        "overall_all_pass": None,
        "qc_blocks": [],
        "merged_sample_table": [],
        "merged_precision_rows": [],
    }
    blocks: List[Dict[str, Any]] = []
    for qc_label, lo, hi in _INBATCH_QC_SPECS:
        blocks.append(
            _one_qc_inbatch_block(
                batch_sheet, scheme_df, result_df, leq, mod, work_dir, qc_label, lo, hi,
                output_language=output_language,
            )
        )
    out["qc_blocks"] = blocks

    evaluated = [b for b in blocks if b.get("has_samples")]
    if not evaluated:
        out["overall_all_pass"] = None
        out["summary_zh"] = t(
            output_language,
            (
                f"{batch_sheet}：方案表中未找到 LLOQ、LQC、MQC、HQC 任一质控进样，"
                "未进行批次内准确度精密度评价。"
            ),
            (
                f"{batch_sheet}: no LLOQ, LQC, MQC, or HQC QC injections in the scheme; "
                "within-run accuracy/precision was not evaluated."
            ),
        )
        return out

    merged_sample: List[Dict[str, Any]] = []
    for b in evaluated:
        ql = str(b["qc_label"])
        for row in b.get("sample_table") or []:
            m = dict(row)
            m["qc_level"] = ql
            merged_sample.append(m)
    merged_sample.sort(
        key=lambda r: (
            _qc_level_sort_index(str(r.get("qc_level") or "")),
            int(r["injection_order"]),
        )
    )
    out["merged_sample_table"] = merged_sample

    merged_prec: List[Dict[str, Any]] = [
        {
            "qc_label": b["qc_label"],
            "response_mean_str": b["response_mean_str"],
            "back_mean_str": b["back_mean_str"],
            "back_std_str": b["back_std_str"],
            "precision_cv_str": b["precision_cv_str"],
            "precision_pass": b["precision_pass"],
            "figure_AC_rel": b.get("precision_figure_AC_rel"),
            "figure_IS_rel": b.get("precision_figure_IS_rel"),
        }
        for b in evaluated
    ]
    merged_prec.sort(key=lambda row: _qc_level_sort_index(str(row.get("qc_label") or "")))
    out["merged_precision_rows"] = merged_prec

    overall_ok = all(b.get("all_pass") is True for b in evaluated)
    out["overall_all_pass"] = overall_ok
    if overall_ok:
        out["summary_zh"] = t(
            output_language,
            f"{batch_sheet}各种QC的批次内准确度与精密度评价均满足要求。",
            f"{batch_sheet}: within-run accuracy and precision were acceptable for all QC levels.",
        )
    else:
        out["summary_zh"] = _compose_inbatch_failed_summary(evaluated, output_language)
    return out


def _compose_inbatch_failed_summary(
    evaluated: List[Dict[str, Any]],
    output_language: str = "zh",
) -> str:
    """
    批次内准确度/精密度未通过时的合并摘要：先按 QC 归纳针次与通过情况，再逐针（及精密度）列数值。
    """
    is_en = normalize_lang(output_language) == "en"
    join_labels = _en_join_with_and if is_en else _zh_join_with_he
    fail_sep = "; " if is_en else "；"
    ok_sep = "; " if is_en else "，"
    ok_join = ", " if is_en else "、"

    acc_only_blocks: List[str] = []
    both_sentences: List[str] = []
    prec_only_labels: List[str] = []
    ok_labels: List[str] = []

    for qc_label, _lo, _hi in _INBATCH_QC_SPECS:
        b = next((x for x in evaluated if x.get("qc_label") == qc_label), None)
        if not b:
            continue
        if b.get("all_pass") is True:
            ok_labels.append(qc_label)
            continue
        rows = b.get("sample_table") or []
        acc_fail = [r for r in rows if not r.get("accuracy_pass")]
        prec_pass = bool(b.get("precision_pass"))
        inj_sorted = sorted({int(r["injection_order"]) for r in acc_fail})
        needles = _inbatch_qc_needles_inner(inj_sorted, output_language)

        if (not prec_pass) and acc_fail:
            if is_en:
                both_sentences.append(
                    f"{qc_label} accuracy ({needles}) and within-run precision "
                    "did not meet acceptance criteria"
                )
            else:
                both_sentences.append(
                    f"{qc_label}的准确度（{needles}）与精密度均未通过验证"
                )
        elif (not prec_pass) and not acc_fail:
            prec_only_labels.append(qc_label)
        elif prec_pass and acc_fail:
            if is_en:
                acc_only_blocks.append(f"{qc_label} accuracy ({needles})")
            else:
                acc_only_blocks.append(f"{qc_label}的准确度（{needles}）")

    fail_chunks: List[str] = []
    if acc_only_blocks:
        if is_en:
            fail_chunks.append(join_labels(acc_only_blocks) + " did not meet acceptance criteria")
        else:
            fail_chunks.append("、".join(acc_only_blocks) + "未通过验证")
    fail_chunks.extend(both_sentences)
    if prec_only_labels:
        if is_en:
            fail_chunks.append(
                join_labels(prec_only_labels) + " within-run precision did not meet acceptance criteria"
            )
        else:
            fail_chunks.append(join_labels(prec_only_labels) + "的精密度未通过验证")

    narrative = fail_sep.join(fail_chunks)
    if ok_labels:
        if is_en:
            summary_body = (
                narrative
                + ok_sep
                + join_labels(ok_labels)
                + " accuracy and precision were acceptable."
            )
        else:
            summary_body = narrative + ok_sep + ok_join.join(ok_labels) + "的准确度与精密度均满足要求。"
    else:
        summary_body = narrative + ("." if is_en else "。")

    detail_parts: List[str] = []
    for qc_label, _lo, _hi in _INBATCH_QC_SPECS:
        b = next((x for x in evaluated if x.get("qc_label") == qc_label), None)
        if not b:
            continue
        bad_rows = sorted(
            [r for r in (b.get("sample_table") or []) if not r.get("accuracy_pass")],
            key=lambda x: int(x["injection_order"]),
        )
        for r in bad_rows:
            inj = int(r["injection_order"])
            if is_en:
                detail_parts.append(
                    f"{qc_label} inj. {inj}: nominal concentration {r.get('nominal_str', '—')} {_meth_conc_unit()}, "
                    f"measured concentration {r.get('back_str', '—')} {_meth_conc_unit()}, "
                    f"accuracy {r.get('accuracy_str', '—')}%"
                )
            else:
                detail_parts.append(
                    f"{qc_label}第{inj}针：真实浓度 {r.get('nominal_str', '—')} {_meth_conc_unit()}，"
                    f"测定浓度 {r.get('back_str', '—')} {_meth_conc_unit()}，准确度 {r.get('accuracy_str', '—')}%"
                )
        if not b.get("precision_pass", False):
            cv = b.get("precision_cv_str") or "—"
            if is_en:
                detail_parts.append(
                    f"{qc_label} within-run precision (CV%) was {cv} (criterion ≤15%)"
                )
            else:
                detail_parts.append(
                    f"{qc_label}批次内精密度(%)计算为 {cv}（要求≤15%）"
                )

    if detail_parts:
        if is_en:
            summary_body += " Specifically, " + "; ".join(detail_parts) + "."
        else:
            summary_body += "其中，" + "；".join(detail_parts) + "。"
    return summary_body


# 批间准确度/精密度（仅纳入 Batch1–3 且 M10 通过批）
_INTERBATCH_QC_SPECS: tuple[tuple[str, float, float, float, str], ...] = (
    ("LLOQ", 80.0, 120.0, 20.0, "Batch1_2_3_LLOQ_results"),
    ("LQC", 85.0, 115.0, 15.0, "Batch1_2_3_LQC_results"),
    ("MQC", 85.0, 115.0, 15.0, "Batch1_2_3_MQC_results"),
    ("HQC", 85.0, 115.0, 15.0, "Batch1_2_3_HQC_results"),
)


def _interbatch_skip_notice_for_linear_failed_batch_sheets(
    batch_sheets: List[str],
    output_language: str = "zh",
) -> str:
    """Batch1–3 中任一批线性未通过时，第七节不汇总批间指标，仅用一句话说明。"""
    xs = [str(x).strip() for x in batch_sheets if str(x).strip()]
    if len(xs) == 1:
        return t(
            output_language,
            f"因为 {xs[0]} 的线性未通过，该批方法学指标不应被采纳。",
            f"Because linearity failed for {xs[0]}, method validation metrics for that run should not be accepted.",
        )
    if len(xs) > 1:
        joined = "、".join(xs) if normalize_lang(output_language) != "en" else ", ".join(xs)
        return t(
            output_language,
            f"因为 {joined} 的线性未通过，上述批次方法学指标不应被采纳。",
            f"Because linearity failed for {joined}, method validation metrics for those runs should not be accepted.",
        )
    return t(
        output_language,
        "因为存在批次线性未通过，相关方法学指标不应被采纳。",
        "Because linearity failed for one or more runs, related method validation metrics should not be accepted.",
    )


def _batch_sheets_linear_failed_for_interbatch(
    batches: Optional[List[Dict[str, Any]]],
) -> List[str]:
    if not batches:
        return []
    failed: List[str] = []
    for b in batches:
        if b.get("skipped"):
            continue
        if b.get("linear_ok"):
            continue
        sheet = str(b.get("batch_sheet") or "").strip()
        if sheet in METHODOLOGY_REPORT_BATCH_ORDER and sheet not in failed:
            failed.append(sheet)
    failed.sort(
        key=lambda s: METHODOLOGY_REPORT_BATCH_ORDER.index(s)
        if s in METHODOLOGY_REPORT_BATCH_ORDER
        else 99
    )
    return failed


def _try_load_batch_scheme_result_leq_m10(
    work_dir: Path,
    scheme_xlsx: Path,
    mod: Any,
    batch_sheet: str,
    mrm_quartet: MrmQuartet,
    *,
    scheme_df: Optional[pd.DataFrame] = None,
) -> Optional[tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]]:
    """读取单批方案与 result1.csv，线性通过则返回 (scheme_df, result_df, leq)，否则 None。"""
    folder = work_dir / f"{batch_sheet}_result"
    if not folder.is_dir():
        return None
    csvs = sorted(folder.glob("*result1.csv"))
    if not csvs:
        return None
    if scheme_df is None:
        try:
            scheme_df = read_batch_scheme(Path(scheme_xlsx), batch_sheet)
        except Exception:
            return None
    if scheme_df.empty:
        return None
    ap, arp, isp, ispr = mrm_quartet
    raw = mod.process_batch(
        str(csvs[0].resolve()),
        ap,
        arp,
        isp,
        ispr,
    )
    if raw.empty:
        return None
    raw = raw.copy()
    raw["Ratio"] = np.where(
        raw["PeakArea_IS"] > 0,
        raw["PeakArea_AC"] / raw["PeakArea_IS"],
        np.nan,
    )
    leq = mod.linear_range(
        scheme_df,
        raw,
        verbose=False,
        figure_dir=None,
        figure_stem=None,
    )
    if not bool(leq.get("M10_pass")):
        return None
    return scheme_df, raw, leq


def _interbatch_one_qc_block(
    work_dir: Path,
    scheme_xlsx: Path,
    mod: Any,
    qc_label: str,
    acc_lo: float,
    acc_hi: float,
    prec_cv_max: float,
    script_results_name: str,
    mrm_quartet: MrmQuartet,
    output_language: str = "zh",
    batch_scheme_dfs: Optional[Dict[str, pd.DataFrame]] = None,
) -> Dict[str, Any]:
    """合并 Batch1–3（M10 通过）该 QC 水平全部进样，计算批间 %CV 与逐针准确度。"""
    out: Dict[str, Any] = {
        "qc_label": qc_label,
        "script_results_name": script_results_name,
        "accuracy_range_zh": f"{acc_lo:.0f}%–{acc_hi:.0f}%",
        "precision_pass_criterion_zh": f"≤{prec_cv_max:.0f}%",
        "intro_zh": "",
        "batches_note_zh": "",
        "summary_zh": "",
        "has_samples": False,
        "all_pass": None,
        "sample_table": [],
        "back_mean_str": "—",
        "back_std_str": "—",
        "response_mean_str": "—",
        "precision_cv_str": "—",
        "precision_pass": False,
    }
    pieces: List[pd.DataFrame] = []
    for batch_sheet in ("Batch1", "Batch2", "Batch3"):
        trip = _try_load_batch_scheme_result_leq_m10(
            work_dir,
            scheme_xlsx,
            mod,
            batch_sheet,
            mrm_quartet,
            scheme_df=(batch_scheme_dfs or {}).get(batch_sheet),
        )
        if trip is None:
            continue
        scheme_df, result_df, leq = trip
        b_dir = (work_dir / f"{batch_sheet}_result").resolve()
        batch_dir_str = str(b_dir) if b_dir.is_dir() else None
        try:
            qdf = mod.extract_item(
                scheme_df,
                result_df,
                qc_label,
                leq,
                match_type="Exact",
                batch_dir=batch_dir_str,
                collect_figures=bool(batch_dir_str),
            )
        except Exception:
            continue
        if qdf is None or len(qdf) == 0:
            continue
        qdf = qdf.copy()
        qdf["_batch_sheet"] = batch_sheet
        pieces.append(qdf)

    if not pieces:
        out["intro_zh"] = ""
        out["summary_zh"] = t(
            output_language,
            f"无可用数据：Batch1–Batch3 均未同时满足线性 M10 通过且方案含 {qc_label} 进样，未汇总批间指标。",
            (
                f"No poolable data: no Batch1–Batch3 run with passing linearity and {qc_label} injections "
                "for between-run pooling."
            ),
        )
        return out

    pool = pd.concat(pieces, ignore_index=True)
    pool = pool.sort_values(["_batch_sheet", "injection_orders"], kind="mergesort").reset_index(drop=True)
    out["has_samples"] = True

    nom = pd.to_numeric(pool["injection_concentration"], errors="coerce").astype(float)
    back_s = pd.to_numeric(pool["Back_concentration"], errors="coerce")
    resp_pool = pd.to_numeric(pool["Response"], errors="coerce")
    pool["Accuracy"] = np.where(
        nom.notna() & (nom != 0),
        (back_s / nom) * 100.0,
        np.nan,
    )
    pool["Accuracy_pass"] = (pool["Accuracy"] >= acc_lo) & (pool["Accuracy"] <= acc_hi)

    bm = float(np.nanmean(back_s))
    bs = float(back_s.std(ddof=1)) if len(back_s) > 1 else float("nan")
    if np.isnan(bs) or bm == 0:
        cv = float("nan")
    else:
        cv = (bs / bm) * 100.0
    prec_pass = (not np.isnan(cv)) and (cv >= 0.0) and (cv <= prec_cv_max)
    out["back_mean_str"] = _format_table_resp_back(bm)
    out["back_std_str"] = _format_table_resp_back(bs)
    resp_mean_ib = float(np.nanmean(resp_pool))
    out["response_mean_str"] = _format_table_resp_back(resp_mean_ib) if np.isfinite(resp_mean_ib) else "—"
    out["precision_cv_str"] = _format_cv_percent(cv)
    out["precision_pass"] = prec_pass

    acc_all = bool(pool["Accuracy_pass"].fillna(False).all())
    out["all_pass"] = bool(acc_all and prec_pass)

    rows: List[Dict[str, Any]] = []
    for i, (_, row) in enumerate(pool.iterrows()):
        inj = int(row["injection_orders"])
        bs_name = str(row["_batch_sheet"])
        av = row["Accuracy"]
        n_i = nom.iloc[i]
        items_raw = row.get("items", "")
        if _qc_item_label_redundant_to_qc(items_raw, qc_label):
            sample_type = ""
        else:
            sample_type = scheme_sample_type_label(
                output_language, str(items_raw).strip()
            )
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        rows.append({
            "batch_sheet": bs_name,
            "injection_order": inj,
            "sample_type": sample_type,
            "nominal_str": _format_g(float(n_i)) if pd.notna(n_i) else "—",
            "back_str": _format_table_resp_back(back_s.iloc[i]),
            "response_str": _format_table_resp_back(row["Response"]),
            "accuracy_str": _format_accuracy_percent(av),
            "accuracy_pass": bool(row["Accuracy_pass"]) if not pd.isna(row["Accuracy_pass"]) else False,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["sample_table"] = rows

    if out["all_pass"]:
        out["summary_zh"] = t(
            output_language,
            f"全部{qc_label}进样批间汇总均满足准确度与精密度要求。",
            f"All {qc_label} injections met between-run accuracy and precision criteria in the pooled summary.",
        )
    else:
        out["summary_zh"] = t(
            output_language,
            f"{qc_label}：批间准确度或精密度未满足要求。",
            f"{qc_label}: between-run accuracy and/or precision criteria were not met.",
        )
    return out


def _compose_interbatch_failed_summary(
    evaluated: List[Dict[str, Any]],
    output_language: str = "zh",
) -> str:
    """
    批间准确度/精密度未通过时的合并摘要；叙述顺序固定为 LLOQ → LQC → MQC → HQC。
    """
    is_en = normalize_lang(output_language) == "en"
    join_labels = _en_join_with_and if is_en else _zh_join_with_he
    fail_sep = "; " if is_en else "；"
    ok_join = ", " if is_en else "、"

    ok_labels: List[str] = []
    fail_chunks: List[str] = []
    acc_run_fragments: List[str] = []

    def _flush_acc_run() -> None:
        if not acc_run_fragments:
            return
        if is_en:
            fail_chunks.append(join_labels(acc_run_fragments) + " did not meet acceptance criteria")
        else:
            fail_chunks.append("、".join(acc_run_fragments) + "未通过验证")
        acc_run_fragments.clear()

    for qc_label, _lo, _hi, _prec_max, _script_name in _INTERBATCH_QC_SPECS:
        b = next((x for x in evaluated if x.get("qc_label") == qc_label), None)
        if not b:
            continue
        if b.get("all_pass") is True:
            ok_labels.append(qc_label)
            continue
        rows = b.get("sample_table") or []
        acc_fail = [r for r in rows if not r.get("accuracy_pass")]
        prec_pass = bool(b.get("precision_pass"))
        pairs = [(str(r.get("batch_sheet", "")), int(r["injection_order"])) for r in acc_fail]
        needles = _interbatch_needles_inner(pairs, output_language)

        if (not prec_pass) and acc_fail:
            _flush_acc_run()
            if is_en:
                fail_chunks.append(
                    f"{qc_label} accuracy ({needles}) and between-run precision "
                    "did not meet acceptance criteria"
                )
            else:
                fail_chunks.append(
                    f"{qc_label}的准确度（{needles}）与精密度均未通过验证"
                )
        elif (not prec_pass) and not acc_fail:
            _flush_acc_run()
            if is_en:
                fail_chunks.append(
                    f"{qc_label} between-run precision did not meet acceptance criteria"
                )
            else:
                fail_chunks.append(f"{qc_label}的精密度未通过验证")
        elif prec_pass and acc_fail:
            if is_en:
                acc_run_fragments.append(f"{qc_label} accuracy ({needles})")
            else:
                acc_run_fragments.append(f"{qc_label}的准确度（{needles}）")

    _flush_acc_run()

    narrative = fail_sep.join(fail_chunks)
    if ok_labels:
        if is_en:
            summary_body = (
                narrative + "; " + join_labels(ok_labels) + " accuracy and precision were acceptable."
            )
        else:
            summary_body = narrative + "，" + ok_join.join(ok_labels) + "的准确度与精密度均满足要求。"
    else:
        summary_body = narrative + ("." if is_en else "。")

    detail_parts: List[str] = []
    for qc_label, _lo, _hi, _prec_max, _script_name in _INTERBATCH_QC_SPECS:
        b = next((x for x in evaluated if x.get("qc_label") == qc_label), None)
        if not b:
            continue
        bad_rows = sorted(
            [r for r in (b.get("sample_table") or []) if not r.get("accuracy_pass")],
            key=lambda x: (
                _batch_sheet_sort_key(str(x.get("batch_sheet", ""))),
                int(x["injection_order"]),
            ),
        )
        for r in bad_rows:
            bs = str(r.get("batch_sheet", ""))
            inj = int(r["injection_order"])
            if is_en:
                detail_parts.append(
                    f"{qc_label} {bs} inj. {inj}: nominal concentration {r.get('nominal_str', '—')} {_meth_conc_unit()}, "
                    f"measured concentration {r.get('back_str', '—')} {_meth_conc_unit()}, "
                    f"accuracy {r.get('accuracy_str', '—')}%"
                )
            else:
                detail_parts.append(
                    f"{qc_label} {bs}第{inj}针：真实浓度 {r.get('nominal_str', '—')} {_meth_conc_unit()}，"
                    f"测定浓度 {r.get('back_str', '—')} {_meth_conc_unit()}，准确度 {r.get('accuracy_str', '—')}%"
                )
        if not b.get("precision_pass", False):
            cv = b.get("precision_cv_str") or "—"
            crit = str(b.get("precision_pass_criterion_zh") or "≤15%").strip()
            if is_en:
                detail_parts.append(
                    f"{qc_label} between-run precision (CV%) was {cv} (criterion {crit})"
                )
            else:
                detail_parts.append(
                    f"{qc_label}批间精密度(%)计算为 {cv}（要求{crit}）"
                )

    if detail_parts:
        if is_en:
            summary_body += " Specifically, " + "; ".join(detail_parts) + "."
        else:
            summary_body += "其中，" + "；".join(detail_parts) + "。"
    return summary_body


def _count_methodology_interbatch_batches(
    *,
    batches: Optional[List[Dict[str, Any]]] = None,
    batch_scheme_dfs: Optional[Dict[str, Any]] = None,
    work_dir: Optional[Path] = None,
) -> int:
    """可用于批间汇总的 Batch 数量（至少 2 个才展示批间准确度与精密度）。"""
    if batches:
        n = len(
            {
                str(b.get("batch_sheet") or "")
                for b in batches
                if not b.get("skipped")
                and str(b.get("batch_sheet") or "") in LINEAR_REPORT_BATCH_SHEETS
            }
        )
        if n:
            return n
    if work_dir is not None:
        wd = work_dir.expanduser().resolve()
        n = sum(
            1
            for sheet in METHODOLOGY_REPORT_BATCH_ORDER
            if (wd / f"{sheet}_result" / "result1.csv").is_file()
        )
        if n:
            return n
    if batch_scheme_dfs:
        names = [
            str(k)
            for k in batch_scheme_dfs
            if str(k).startswith("Batch") and str(k) in LINEAR_REPORT_BATCH_SHEETS
        ]
        if names:
            return len(names)
    return 0


def build_interbatch_accuracy_precision_section(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    mod: Optional[Any] = None,
    batches: Optional[List[Dict[str, Any]]] = None,
    output_language: str = "zh",
    mrm_quartet: Optional[MrmQuartet] = None,
    batch_scheme_dfs: Optional[Dict[str, pd.DataFrame]] = None,
) -> Optional[Dict[str, Any]]:
    """
    批间准确度与精密度：跨 Batch1–Batch3 汇总（仅 M10 通过批）；逐针与精密度各合并为一张表（质控水平分列），附待测物 / 内标普图列。
    若传入 batches 且其中任一批（非 skipped）linear_ok 为假，则不进行批间汇总，仅返回说明句供第七节展示。
    仅有一个 Batch 时不生成批间小节（返回 None）。
    """
    if (
        _count_methodology_interbatch_batches(
            batches=batches,
            batch_scheme_dfs=batch_scheme_dfs,
            work_dir=work_dir,
        )
        < 2
    ):
        return None
    work_dir = work_dir.expanduser().resolve()
    scheme_xlsx = scheme_xlsx.expanduser().resolve()
    if mod is None:
        mod = load_methodology_analysis_module()
    mrm_q = mrm_quartet or resolve_mrm_quartet(work_dir=work_dir, output_language=output_language)
    linear_failed = _batch_sheets_linear_failed_for_interbatch(batches)
    if linear_failed:
        return {
            "requirement_zh": CRITERIA_ZH_QC_INTERBATCH,
            "intro_zh": "",
            "summary_zh": "",
            "overall_all_pass": None,
            "qc_blocks": [],
            "merged_interbatch_sample_table": [],
            "merged_interbatch_precision_rows": [],
            "skipped_due_to_linear_fail": True,
            "skip_notice_zh": _interbatch_skip_notice_for_linear_failed_batch_sheets(
                linear_failed, output_language
            ),
        }
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_QC_INTERBATCH,
        "intro_zh": "",
        "summary_zh": "",
        "overall_all_pass": None,
        "qc_blocks": [],
        "merged_interbatch_sample_table": [],
        "merged_interbatch_precision_rows": [],
    }
    blocks: List[Dict[str, Any]] = []
    for qc_label, lo, hi, prec_max, script_name in _INTERBATCH_QC_SPECS:
        blocks.append(
            _interbatch_one_qc_block(
                work_dir,
                scheme_xlsx,
                mod,
                qc_label,
                lo,
                hi,
                prec_max,
                script_name,
                mrm_q,
                output_language=output_language,
                batch_scheme_dfs=batch_scheme_dfs,
            )
        )
    out["qc_blocks"] = blocks

    evaluated = [b for b in blocks if b.get("has_samples")]
    if not evaluated:
        out["overall_all_pass"] = None
        out["summary_zh"] = t(
            output_language,
            "批间：Batch1–Batch3 中无同时满足线性通过且含 LLOQ/LQC/MQC/HQC 进样的可汇总数据。",
            (
                "Between-run: no poolable data across Batch1–Batch3 with passing linearity "
                "and LLOQ/LQC/MQC/HQC injections."
            ),
        )
        return out

    overall_ok = all(b.get("all_pass") is True for b in evaluated)
    out["overall_all_pass"] = overall_ok
    if overall_ok:
        out["summary_zh"] = t(
            output_language,
            "批间各QC水平的准确度与精密度均满足要求。",
            "Between-run accuracy and precision were acceptable for all QC levels.",
        )
    else:
        out["summary_zh"] = _compose_interbatch_failed_summary(evaluated, output_language)

    merged_ib_sample: List[Dict[str, Any]] = []
    merged_ib_prec: List[Dict[str, Any]] = []
    for b in blocks:
        if not b.get("has_samples"):
            continue
        qcl = str(b["qc_label"])
        st = b.get("sample_table") or []
        for r in st:
            m = dict(r)
            m["qc_label"] = qcl
            merged_ib_sample.append(m)
        r0 = st[0] if st else {}
        merged_ib_prec.append(
            {
                "qc_label": qcl,
                "response_mean_str": b["response_mean_str"],
                "back_mean_str": b["back_mean_str"],
                "back_std_str": b["back_std_str"],
                "precision_cv_str": b["precision_cv_str"],
                "precision_pass_criterion_zh": b["precision_pass_criterion_zh"],
                "precision_pass": b["precision_pass"],
                "all_pass": b.get("all_pass"),
                "figure_AC_rel": r0.get("figure_AC_rel"),
                "figure_IS_rel": r0.get("figure_IS_rel"),
            }
        )
    merged_ib_sample.sort(
        key=lambda row: (
            _qc_level_sort_index(str(row.get("qc_label") or "")),
            str(row.get("batch_sheet") or ""),
            int(row["injection_order"]),
        )
    )
    merged_ib_prec.sort(key=lambda row: _qc_level_sort_index(str(row.get("qc_label") or "")))
    out["merged_interbatch_sample_table"] = merged_ib_sample
    out["merged_interbatch_precision_rows"] = merged_ib_prec
    return out


# Batch3 稳定性比较的基准：新鲜基准 LQC / HQC
_BATCH3_STABILITY_BASELINE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("LQC", "新鲜基准QC (LQC)", "Batch3_FreshLQC_results"),
    ("HQC", "新鲜基准QC (HQC)", "Batch3_FreshHQC_results"),
)


def _batch3_stability_baseline_title_short(
    level_tag: str,
    output_language: str = "zh",
) -> str:
    tag = str(level_tag or "").strip() or "QC"
    return t(
        output_language,
        f"新鲜基准 {tag}",
        f"Freshly spiked QC ({tag})",
    )


def _batch3_one_stability_baseline_block(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    level_tag: str,
    scheme_label: str,
    script_results_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    单水平：测定浓度均值 / 真实浓度均值 ×100% 须在 85%–115%。
    """
    b_dir = (work_dir / "Batch3_result").resolve()
    batch_dir_str = str(b_dir) if b_dir.is_dir() else None
    title_short_zh = _batch3_stability_baseline_title_short(level_tag, output_language)
    out: Dict[str, Any] = {
        "level_tag": level_tag,
        "scheme_label": scheme_label,
        "title_short_zh": title_short_zh,
        "script_results_name": script_results_name,
        "intro_zh": "",
        "summary_zh": "",
        "has_samples": False,
        "all_pass": None,
        "nominal_mean_str": "—",
        "back_mean_str": "—",
        "accuracy_mean_str": "—",
        "sample_table": [],
        "figure_strip": [],
    }
    try:
        qdf = mod.extract_item(
            scheme_df,
            result_df,
            scheme_label,
            leq,
            match_type="Exact",
            batch_dir=batch_dir_str,
            collect_figures=bool(batch_dir_str),
        )
    except Exception:
        out["intro_zh"] = ""
        out["summary_zh"] = t(
            output_language,
            f"无法提取 {title_short_zh} 数据。",
            f"Could not extract {title_short_zh} data.",
        )
        return out
    if qdf is None or len(qdf) == 0:
        out["intro_zh"] = ""
        out["summary_zh"] = t(
            output_language,
            f"本批方案表中无 {title_short_zh} 进样。",
            f"No {title_short_zh} injections in this run's scheme.",
        )
        return out

    out["has_samples"] = True
    slope = float(leq["slope"])
    intercept = float(leq["intercept"])
    qdf = qdf.sort_values("injection_orders", kind="mergesort").copy().reset_index(drop=True)
    nom = pd.to_numeric(qdf["injection_concentration"], errors="coerce").astype(float)
    back_arr = mod.calculate_back_calculated(
        pd.to_numeric(qdf["Response"], errors="coerce").values,
        slope,
        intercept,
    )
    back_s = pd.Series(np.asarray(back_arr, dtype=float), index=qdf.index)

    nom_mean = float(np.nanmean(nom))
    back_mean = float(np.nanmean(back_s))
    if nom_mean == 0 or np.isnan(nom_mean) or np.isnan(back_mean):
        acc_mean = float("nan")
    else:
        acc_mean = (back_mean / nom_mean) * 100.0
    overall_pass = (not np.isnan(acc_mean)) and (85.0 <= acc_mean <= 115.0)
    out["all_pass"] = overall_pass
    out["nominal_mean_str"] = _format_g(nom_mean)
    out["back_mean_str"] = _format_table_resp_back(back_mean)
    out["accuracy_mean_str"] = _format_accuracy_percent(acc_mean)

    rows: List[Dict[str, Any]] = []
    for i, (_, row) in enumerate(qdf.iterrows()):
        inj = int(row["injection_orders"])
        n_i = nom.iloc[i]
        b_i = back_s.iloc[i]
        per_acc = (float(b_i) / float(n_i)) * 100.0 if pd.notna(n_i) and float(n_i) != 0 else float("nan")
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        it_raw = row.get("items", "")
        if it_raw is None or pd.isna(it_raw):
            item_label = title_short_zh
        else:
            it_s = str(it_raw).strip()
            if it_s:
                item_label = scheme_sample_type_label(output_language, it_s)
            else:
                item_label = title_short_zh
        rows.append({
            "sample_type": item_label,
            "injection_order": inj,
            "nominal_str": _format_g(float(n_i)) if pd.notna(n_i) else "—",
            "back_str": _format_table_resp_back(b_i),
            "response_str": _format_table_resp_back(row["Response"]),
            "per_needle_accuracy_str": _format_accuracy_percent(per_acc),
            "overall_pass": overall_pass,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["sample_table"] = rows
    out["figure_strip"] = []

    n_inj = len(qdf)
    if overall_pass:
        out["summary_zh"] = t(
            output_language,
            f"{title_short_zh}的全部进样均满足M10要求。",
            f"All {title_short_zh} injections met M10 criteria.",
        )
    else:
        nom_s = out["nominal_mean_str"]
        back_s = out["back_mean_str"]
        acc_s = out["accuracy_mean_str"]
        out["summary_zh"] = t(
            output_language,
            (
                f"{title_short_zh}：共 {n_inj} 针。真实浓度 {nom_s} {_meth_conc_unit()}，"
                f"测定浓度算术均值 {back_s} {_meth_conc_unit()}，平均准确度 {acc_s}%"
                "未落在 85%–115%（或均值无效），不满足稳定性比较基准。"
            ),
            (
                f"{title_short_zh}: {n_inj} injection(s). Nominal concentration {nom_s} {_meth_conc_unit()}, "
                f"arithmetic mean measured concentration {back_s} {_meth_conc_unit()}, mean accuracy {acc_s}% — "
                "outside 85%–115% (or mean invalid); does not meet the stability comparison baseline."
            ),
        )
    return out


def _compose_batch3_stability_baseline_fail_summary(
    evaluated: List[Dict[str, Any]],
    output_language: str = "zh",
) -> str:
    """新鲜基准未全部通过时的「本次分析结果」汇总句。"""
    is_en = normalize_lang(output_language) == "en"
    tag_order = {"LQC": 0, "HQC": 1}
    ev = sorted(
        evaluated,
        key=lambda b: tag_order.get(str(b.get("level_tag") or ""), 99),
    )
    passed = [b for b in ev if b.get("all_pass") is True]
    failed = [b for b in ev if b.get("all_pass") is not True]

    def acc_phrase(b: Dict[str, Any]) -> str:
        s = str(b.get("accuracy_mean_str") or "").strip()
        if not s or s == "—":
            return "—"
        return f"{s}%" if is_en else f"{s}%"

    if not failed:
        return t(
            output_language,
            "Batch3：已对新鲜基准进行评价；分项结论与总评不一致，详见下表。",
            "Batch3: freshly spiked QC was evaluated; see table for level-wise details inconsistent with overall status.",
        )

    if not passed:
        if len(failed) >= 2:
            t0, t1 = failed[0]["level_tag"], failed[1]["level_tag"]
            if is_en:
                return (
                    f"Freshly spiked QC ({t0}) and Freshly spiked QC ({t1}) did not meet criteria. Specifically, "
                    f"mean accuracy for {t0} was {acc_phrase(failed[0])}, "
                    f"and for {t1} was {acc_phrase(failed[1])}."
                )
            return (
                f"新鲜基准 {t0}、{t1} 未通过要求。其中，{t0} 的平均准确度为 {acc_phrase(failed[0])}，"
                f"{t1} 的平均准确度为 {acc_phrase(failed[1])}。"
            )
        b = failed[0]
        level = str(b.get("level_tag") or "")
        if is_en:
            return (
                f"Freshly spiked QC ({level}) did not meet criteria. "
                f"Specifically, mean accuracy for {level} was {acc_phrase(b)}."
            )
        return f"新鲜基准 {level} 未通过要求。其中，{level} 的平均准确度为 {acc_phrase(b)}。"

    fb = failed[0]
    pb = passed[0]
    ft = str(fb.get("level_tag") or "")
    pt = str(pb.get("level_tag") or "")
    if is_en:
        return (
            f"Freshly spiked QC ({ft}) did not meet criteria; Freshly spiked QC ({pt}) met criteria. "
            f"Specifically, mean accuracy for {ft} was {acc_phrase(fb)}."
        )
    return (
        f"新鲜基准 {ft} 未通过要求，新鲜基准 {pt} 满足要求。其中，{ft} 的平均准确度为 {acc_phrase(fb)}。"
    )


def _build_batch3_stability_baseline_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """Batch3：稳定性比较的基准；LQC/HQC 综合评价与逐针明细各合并为一张表，无数据水平单独提示。"""
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_STABILITY_BASELINE,
        "intro_zh": "",
        "summary_zh": "",
        "overall_all_pass": None,
        "baseline_blocks": [],
        "merged_baseline_summary_rows": [],
        "merged_baseline_sample_table": [],
    }
    blocks: List[Dict[str, Any]] = []
    for level_tag, scheme_label, script_name in _BATCH3_STABILITY_BASELINE_SPECS:
        blocks.append(
            _batch3_one_stability_baseline_block(
                scheme_df,
                result_df,
                leq,
                mod,
                work_dir,
                level_tag,
                scheme_label,
                script_name,
                output_language=output_language,
            )
        )
    out["baseline_blocks"] = blocks

    merged_summary: List[Dict[str, Any]] = []
    merged_sample: List[Dict[str, Any]] = []
    for b in blocks:
        if not b.get("has_samples"):
            continue
        merged_summary.append(
            {
                "qc_level": batch3_scheme_display_label(
                    output_language,
                    str(b.get("scheme_label") or b.get("level_tag") or ""),
                ),
                "nominal_mean_str": b["nominal_mean_str"],
                "back_mean_str": b["back_mean_str"],
                "accuracy_mean_str": b["accuracy_mean_str"],
                "all_pass": b.get("all_pass"),
            }
        )
        for r in b.get("sample_table") or []:
            m = dict(r)
            m["qc_level"] = b["level_tag"]
            merged_sample.append(m)
    merged_sample.sort(
        key=lambda row: (
            _qc_level_sort_index(str(row.get("qc_level") or "")),
            int(row["injection_order"]),
        )
    )
    merged_summary.sort(
        key=lambda sr: (
            _qc_level_sort_index(str(sr.get("qc_level") or "")),
            str(sr.get("qc_level") or ""),
        )
    )
    out["merged_baseline_summary_rows"] = merged_summary
    out["merged_baseline_sample_table"] = merged_sample

    evaluated = [b for b in blocks if b.get("has_samples")]
    if not evaluated:
        out["overall_all_pass"] = None
        out["summary_zh"] = t(
            output_language,
            "Batch3：方案表中未找到新鲜基准 LQC 或新鲜基准 HQC 进样，未评价稳定性比较基准。",
            "Batch3: no freshly spiked QC LQC or HQC injections in scheme; stability comparison baseline was not evaluated.",
        )
        return out

    overall_ok = all(b.get("all_pass") is True for b in evaluated)
    out["overall_all_pass"] = overall_ok
    if overall_ok:
        out["summary_zh"] = t(
            output_language,
            "Batch3的新鲜基准评价均满足要求。",
            "Batch3: freshly spiked QC evaluation met all criteria.",
        )
    else:
        out["summary_zh"] = _compose_batch3_stability_baseline_fail_summary(
            evaluated, output_language
        )
    return out


# Batch3 若干稳定性/重现性小节：仅展示准确度与 %CV，不做 pass 判定
_BATCH3_SHORT_TERM_ROOM_SPECS: tuple[tuple[str, str, str], ...] = (
    ("LQC", "短期室温稳定性 (LQC)", "Batch3_Short_termLQC_results"),
    ("HQC", "短期室温稳定性 (HQC)", "Batch3_Short_termHQC_results"),
)
_BATCH3_FREEZE_THAW_SPECS: tuple[tuple[str, str, str], ...] = (
    ("LQC", "冻融稳定性 (LQC)", "Batch3_FreezeLQC_results"),
    ("HQC", "冻融稳定性 (HQC)", "Batch3_FreezeHQC_results"),
)
_BATCH3_LONG_TERM_STORAGE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("LQC", "长期储存稳定性 (LQC)", "Batch3_Long_termLQC_results"),
    ("HQC", "长期储存稳定性 (HQC)", "Batch3_Long_termHQC_results"),
)


def _batch3_one_display_only_stability_block(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    level_tag: str,
    scheme_label: str,
    script_results_name: str,
    *,
    display_name_zh: str,
    block_heading_zh: Optional[str] = None,
    output_language: str = "zh",
) -> Dict[str, Any]:
    _ = display_name_zh
    b_dir = (work_dir / "Batch3_result").resolve()
    batch_dir_str = str(b_dir) if b_dir.is_dir() else None
    heading_zh = block_heading_zh if block_heading_zh is not None else scheme_label
    heading_zh = batch3_scheme_display_label(output_language, heading_zh)
    scheme_display = batch3_scheme_display_label(output_language, scheme_label)
    out: Dict[str, Any] = {
        "level_tag": level_tag,
        "scheme_label": scheme_label,
        "heading_zh": heading_zh,
        "script_results_name": script_results_name,
        "caption_zh": "",
        "has_samples": False,
        "empty_zh": "",
        "sample_table": [],
        "back_mean_str": "—",
        "response_mean_str": "—",
        "back_std_str": "—",
        "precision_cv_str": "—",
        "figure_strip": [],
    }
    try:
        qdf = mod.extract_item(
            scheme_df,
            result_df,
            scheme_label,
            leq,
            match_type="Exact",
            batch_dir=batch_dir_str,
            collect_figures=bool(batch_dir_str),
        )
    except Exception:
        out["empty_zh"] = t(
            output_language,
            f"无法提取 {scheme_label} 数据。",
            f"Could not extract {scheme_display} data.",
        )
        return out
    if qdf is None or len(qdf) == 0:
        out["empty_zh"] = t(
            output_language,
            f"本批方案表中无 {scheme_label} 进样。",
            f"No {scheme_display} injections in this run's scheme.",
        )
        return out

    out["has_samples"] = True
    slope = float(leq["slope"])
    intercept = float(leq["intercept"])
    qdf = qdf.sort_values("injection_orders", kind="mergesort").copy().reset_index(drop=True)
    nom = pd.to_numeric(qdf["injection_concentration"], errors="coerce").astype(float)
    resp_col = pd.to_numeric(qdf["Response"], errors="coerce")
    back_arr = mod.calculate_back_calculated(
        resp_col.values,
        slope,
        intercept,
    )
    back_s = pd.Series(np.asarray(back_arr, dtype=float), index=qdf.index)
    qdf["Back_concentration"] = back_s
    qdf["Accuracy"] = np.where(
        nom.notna() & (nom != 0),
        (back_s / nom) * 100.0,
        np.nan,
    )

    bm = float(np.nanmean(back_s))
    bs = float(back_s.std(ddof=1)) if len(back_s) > 1 else float("nan")
    if np.isnan(bs) or bm == 0:
        cv = float("nan")
    else:
        cv = (bs / bm) * 100.0
    out["back_mean_str"] = _format_table_resp_back(bm)
    resp_mean = float(np.nanmean(resp_col))
    out["response_mean_str"] = _format_table_resp_back(resp_mean) if np.isfinite(resp_mean) else "—"
    out["back_std_str"] = _format_table_resp_back(bs)
    out["precision_cv_str"] = _format_cv_percent(cv)

    rows: List[Dict[str, Any]] = []
    for i, (_, row) in enumerate(qdf.iterrows()):
        inj = int(row["injection_orders"])
        n_i = nom.iloc[i]
        av = row["Accuracy"]
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        # Batch3 展示型稳定性/重现性小节中，“类型”统一展示 QC 水平（LQC/HQC）。
        level_s = str(level_tag or "").strip()
        raw_items = str(row.get("items", "") or scheme_label).strip()
        if level_s:
            item_label = level_s
        else:
            item_label = scheme_sample_type_label(output_language, raw_items)
        rows.append({
            "sample_type": item_label,
            "injection_order": inj,
            "nominal_str": _format_g(float(n_i)) if pd.notna(n_i) else "—",
            "back_str": _format_table_resp_back(back_s.iloc[i]),
            "response_str": _format_table_resp_back(row["Response"]),
            "accuracy_str": _format_accuracy_percent(av),
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["sample_table"] = rows
    out["figure_strip"] = []
    return out


def _batch3_build_display_only_stability_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    *,
    intro_zh: str,
    requirement_zh: str,
    empty_notice_zh: str,
    specs: tuple[tuple[str, str, str], ...],
    display_name_zh: str,
    block_heading_for_level: Optional[Callable[[str], str]] = None,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch3 展示型稳定性小节（短期室温、冻融、长期储存等）。
    同一小节内 LQC 与 HQC 的逐针表、精密度表各合并为一张表（`merged_*`），无数据水平保留 `room_blocks` 中的说明。
    """
    blocks: List[Dict[str, Any]] = []
    for level_tag, scheme_label, script_name in specs:
        block_heading_zh = (
            block_heading_for_level(level_tag)
            if block_heading_for_level is not None
            else None
        )
        blocks.append(
            _batch3_one_display_only_stability_block(
                scheme_df,
                result_df,
                leq,
                mod,
                work_dir,
                level_tag,
                scheme_label,
                script_name,
                display_name_zh=display_name_zh,
                block_heading_zh=block_heading_zh,
                output_language=output_language,
            )
        )
    merged_sample: List[Dict[str, Any]] = []
    merged_precision: List[Dict[str, Any]] = []
    for b in blocks:
        if not b.get("has_samples"):
            continue
        for r in b.get("sample_table") or []:
            m = dict(r)
            m["qc_level"] = b["level_tag"]
            merged_sample.append(m)
        merged_precision.append(
            {
                "qc_level": b["level_tag"],
                "heading_zh": b["heading_zh"],
                "response_mean_str": b["response_mean_str"],
                "back_mean_str": b["back_mean_str"],
                "back_std_str": b["back_std_str"],
                "precision_cv_str": b["precision_cv_str"],
            }
        )
    merged_sample.sort(
        key=lambda row: (
            _qc_level_sort_index(str(row.get("qc_level") or "")),
            int(row["injection_order"]),
        )
    )
    merged_precision.sort(
        key=lambda pr: (
            _qc_level_sort_index(str(pr.get("qc_level") or "")),
            str(pr.get("heading_zh") or ""),
        )
    )

    out: Dict[str, Any] = {
        "requirement_zh": requirement_zh,
        "intro_zh": intro_zh,
        "empty_notice_zh": None,
        "room_blocks": blocks,
        "merged_sample_table": merged_sample,
        "merged_precision_rows": merged_precision,
    }
    if not any(b.get("has_samples") for b in blocks):
        out["empty_notice_zh"] = empty_notice_zh
    return out


def _build_batch3_short_term_room_stability_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """Batch3 短期室温稳定性：LQC/HQC 逐针与精密度合并为各一张表。"""
    return _batch3_build_display_only_stability_section(
        scheme_df,
        result_df,
        leq,
        mod,
        work_dir,
        requirement_zh=CRITERIA_ZH_BATCH3_STABILITY_DISPLAY_M10,
        intro_zh="",
        empty_notice_zh=t(
            output_language,
            "本批方案表中未找到短期室温稳定性 (LQC) 或短期室温稳定性 (HQC) 进样，无数据可展示。",
            "No short-term bench-top stability (LQC) or (HQC) injections in scheme; nothing to display.",
        ),
        specs=_BATCH3_SHORT_TERM_ROOM_SPECS,
        display_name_zh="短期室温稳定性",
        block_heading_for_level=lambda lt: f"短期室温稳定性 ({lt})",
        output_language=output_language,
    )


def _build_batch3_freeze_thaw_stability_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    return _batch3_build_display_only_stability_section(
        scheme_df,
        result_df,
        leq,
        mod,
        work_dir,
        requirement_zh=CRITERIA_ZH_BATCH3_STABILITY_DISPLAY_M10,
        intro_zh="",
        empty_notice_zh=t(
            output_language,
            "本批方案表中未找到冻融稳定性 (LQC) 或冻融稳定性 (HQC) 进样，无数据可展示。",
            "No freeze-thaw stability (LQC) or (HQC) injections in scheme; nothing to display.",
        ),
        specs=_BATCH3_FREEZE_THAW_SPECS,
        display_name_zh="冻融稳定性",
        output_language=output_language,
    )


def _build_batch3_long_term_storage_stability_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    return _batch3_build_display_only_stability_section(
        scheme_df,
        result_df,
        leq,
        mod,
        work_dir,
        requirement_zh=CRITERIA_ZH_BATCH3_STABILITY_DISPLAY_M10,
        intro_zh="",
        empty_notice_zh=t(
            output_language,
            "本批方案表中未找到长期储存稳定性 (LQC) 或长期储存稳定性 (HQC) 进样，无数据可展示。",
            "No long-term storage stability (LQC) or (HQC) injections in scheme; nothing to display.",
        ),
        specs=_BATCH3_LONG_TERM_STORAGE_SPECS,
        display_name_zh="长期储存稳定性",
        output_language=output_language,
    )


def _build_batch_zero_concentration_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    batch_sheet: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    指定批（Batch1–Batch3）零浓度样品常规进样：待测物峰面积 ≤ 该批待测物 LLOQ 平均峰面积的 20%。
    不含 Batch1 选择性「零浓度样品 (来源N)」条目。
    逐针表格含待测物/内标峰面积、限值、通过及谱图列。
    """
    batch_folder = f"{batch_sheet}_result"
    out: Dict[str, Any] = {
        "batch_sheet": batch_sheet,
        "batch_folder": batch_folder,
        "requirement_zh": "",
        "intro_zh": "",
        "summary_zh": "",
        "all_pass": None,
        "table": [],
    }
    b_dir = (work_dir / batch_folder).resolve()
    batch_dir_str = str(b_dir) if b_dir.is_dir() else None
    use_fig = bool(batch_dir_str)

    try:
        lloq = mod.extract_item(
            scheme_df,
            result_df,
            "LLOQ",
            leq,
            match_type="Exact",
            batch_dir=None,
            collect_figures=False,
        )
    except Exception:
        out["summary_zh"] = f"{batch_sheet}：无法读取 LLOQ 数据，未评价零浓度样品。"
        return out
    if lloq is None or len(lloq) == 0:
        out["summary_zh"] = f"{batch_sheet}：方案表中无 LLOQ 进样，无法定义 20% 限值，未评价零浓度样品。"
        return out

    ac_mean = float(np.nanmean(lloq["PeakArea_AC"]))
    ac_limit = 0.20 * ac_mean

    try:
        zc = mod.extract_routine_zero_concentration_items(
            scheme_df,
            result_df,
            leq,
            batch_dir=batch_dir_str,
            collect_figures=use_fig,
        )
    except Exception:
        out["summary_zh"] = f"{batch_sheet}：无法提取零浓度样品常规进样数据。"
        return out
    if zc is None or len(zc) == 0:
        out["summary_zh"] = f"{batch_sheet}：方案表中未找到零浓度样品常规进样。"
        return out

    zdf = zc.sort_values("injection_orders", kind="mergesort")
    fail_entries: List[tuple[str, str]] = []
    ac_limit_str = _format_ac_is_limit(ac_limit)
    table_rows: List[Dict[str, Any]] = []
    for _, row in zdf.iterrows():
        inj = int(row["injection_orders"])
        pa = float(row["PeakArea_AC"])
        ok = pa <= ac_limit
        item_label = str(row.get("items", "") or "").strip() or "零浓度样品"
        if not ok:
            loc = (
                f"{batch_sheet} {item_label} (inj. {inj})"
                if normalize_lang(output_language) == "en"
                else f"{batch_sheet} {item_label}（第{inj}针）"
            )
            because = t(
                output_language,
                "待测物未满足M10要求",
                "analyte did not meet M10 criteria",
            )
            fail_entries.append((loc, because))
        fig_ac = row.get("figure_AC", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        fig_is = row.get("figure_IS", None)
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        table_rows.append({
            "type_zh": scheme_sample_type_label(output_language, item_label),
            "injection_order": inj,
            "PeakArea_AC_str": _format_internal_standard_peak_tabular(row["PeakArea_AC"]),
            "PeakArea_IS_str": _format_internal_standard_peak_tabular(row.get("PeakArea_IS")),
            "AC_limit_str": ac_limit_str,
            "AC_pass": ok,
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })

    all_pass = len(fail_entries) == 0
    out["all_pass"] = all_pass
    out["summary_zh"] = (
        t(
            output_language,
            f"{batch_sheet}的全部零浓度样品常规进样均满足M10要求。",
            f"All {batch_sheet} routine zero-concentration injections met M10 criteria.",
        )
        if all_pass
        else _merge_double_blank_fail_summary(fail_entries, output_language)
    )
    out["table"] = table_rows
    return out


def _df_to_figure_strip(
    df: Optional[pd.DataFrame],
    work_dir: Path,
    output_language: str = "zh",
) -> List[Dict[str, str]]:
    """按进样顺序，将每针待测物、内标普图（若存在文件）排成横向滚动条用列表。"""
    if df is None or len(df) == 0:
        return []
    df = df.sort_values("injection_orders", kind="mergesort")
    items: List[Dict[str, str]] = []
    for _, row in df.iterrows():
        inj = int(row["injection_orders"])
        for col, is_analyte in (("figure_AC", True), ("figure_IS", False)):
            raw = row.get(col, None)
            if raw is not None and pd.isna(raw):
                raw = None
            rel = _rel_path_for_html_report(str(raw) if raw else None, work_dir)
            if rel:
                items.append({
                    "src": rel,
                    "label": specificity_strip_item_label(
                        output_language, inj, analyte=is_analyte
                    ),
                })
    return items


def _build_batch1_specificity_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    selectivity_all_pass: Optional[bool],
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch1 特异性：以双空白基质选择性（20%/5%）是否通过为唯一判定依据；
    选择性判定为通过则特异性检查通过。附带谱图条：双空白基质样品 / LLOQ / LQC（供目视参考）。
    """
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_SPECIFICITY_LQC,
        "intro_zh": "",
        "lqc_highlight_zh": "",
        "lqc_table": [],
        "strip_selectivity": [],
        "strip_lloq": [],
        "strip_lqc": [],
        "all_pass": None,
    }
    batch1_dir = (work_dir / "Batch1_result").resolve()
    batch1_str = str(batch1_dir) if batch1_dir.is_dir() else None
    use_fig = bool(batch1_str)
    _fig_note = specificity_fig_overview_note(output_language)

    try:
        lloq = mod.extract_item(
            scheme_df,
            result_df,
            "LLOQ",
            leq,
            match_type="Exact",
            batch_dir=batch1_str,
            collect_figures=use_fig,
        )
    except Exception:
        out["intro_zh"] = t(
            output_language,
            "读取 LLOQ 数据失败，未生成特异性段落。",
            "Failed to read LLOQ data; specificity section was not generated.",
        )
        out["all_pass"] = None
        return out
    if lloq is None or len(lloq) == 0:
        out["intro_zh"] = t(
            output_language,
            "方案表中无 LLOQ 进样，无法建立 LLOQ 峰面积参照，未评价特异性。",
            "No LLOQ injection in scheme; LLOQ peak-area reference unavailable; specificity not evaluated.",
        )
        out["all_pass"] = None
        return out

    try:
        blank = mod.extract_selectivity_double_blank_items(
            scheme_df,
            result_df,
            leq,
            batch_dir=batch1_str,
            collect_figures=use_fig,
        )
    except Exception:
        blank = None

    try:
        lqc_all = mod.extract_item(
            scheme_df,
            result_df,
            "LQC",
            leq,
            match_type="Exact",
            batch_dir=batch1_str,
            collect_figures=use_fig,
        )
    except Exception:
        lqc_all = None

    spec_df = pd.DataFrame()
    if lqc_all is not None and len(lqc_all) > 0:
        spec_df = lqc_all.copy()

    if selectivity_all_pass is False:
        out["intro_zh"] = t(
            output_language,
            "上一节选择性未判定为通过，因而干扰组分存在对待测物或内标的干扰，特异性检查不通过。"
            f"{_fig_note}",
            "Selectivity in the prior section was not acceptable; interfering components "
            f"may affect the analyte or IS; specificity check failed. {_fig_note}",
        )
        out["all_pass"] = False
        if lqc_all is None:
            out["lqc_highlight_zh"] = t(
                output_language,
                "无法提取 LQC 数据，未展示 LQC 谱图条。",
                "LQC data could not be extracted; LQC chromatogram strip omitted.",
            )
        elif len(lqc_all) == 0:
            out["lqc_highlight_zh"] = t(
                output_language,
                "方案表中无 LQC 进样，未展示 LQC 谱图条。",
                "No LQC injections in scheme; LQC chromatogram strip omitted.",
            )
    elif selectivity_all_pass is not True:
        out["intro_zh"] = t(
            output_language,
            f"上一节选择性尚无明确通过结论，本批特异性不作最终通过认定。{_fig_note}",
            f"Selectivity in the prior section had no definitive pass/fail conclusion; "
            f"specificity for this run is not finalized. {_fig_note}",
        )
        out["all_pass"] = None
        if lqc_all is None:
            out["lqc_highlight_zh"] = t(
                output_language,
                "无法提取 LQC 数据。",
                "LQC data could not be extracted.",
            )
        elif len(lqc_all) == 0:
            out["lqc_highlight_zh"] = t(
                output_language,
                "方案表中无 LQC 进样。",
                "No LQC injections in scheme.",
            )
    else:
        out["intro_zh"] = t(
            output_language,
            "上一节选择性判定为通过，因而干扰组分不存在对待测物或内标的干扰，特异性检查通过。"
            f"{_fig_note}",
            "Selectivity in the prior section was acceptable; no interfering components "
            f"affecting the analyte or IS were indicated; specificity check passed. {_fig_note}",
        )
        out["all_pass"] = True

    out["strip_selectivity"] = _df_to_figure_strip(
        blank if blank is not None and len(blank) else None,
        work_dir,
        output_language=output_language,
    )
    out["strip_lloq"] = _df_to_figure_strip(lloq, work_dir, output_language=output_language)
    out["strip_lqc"] = _df_to_figure_strip(
        spec_df if len(spec_df) else None,
        work_dir,
        output_language=output_language,
    )
    return out


def _build_batch1_carryover_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch1 残留：ULOQ 后空白（方案类型：空白溶剂或残留考察样品）峰面积 vs LLOQ 均值的 20%（待测物）/ 5%（内标），
    ULOQ 后空白，相对 LLOQ 均值的 20%/5% 限值；无 matrix_id，含说明、汇总、表与谱图列。
    """
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_CARRYOVER,
        "intro_zh": "",
        "summary_zh": "",
        "all_pass": None,
        "table": [],
    }
    batch1_dir = (work_dir / "Batch1_result").resolve()
    batch1_str = str(batch1_dir) if batch1_dir.is_dir() else None
    use_fig = bool(batch1_str)

    try:
        lloq = mod.extract_item(
            scheme_df,
            result_df,
            "LLOQ",
            leq,
            match_type="Exact",
            batch_dir=None,
            collect_figures=False,
        )
    except Exception:
        out["summary_zh"] = t(
            output_language,
            "无法读取 LLOQ 数据，未计算残留限值。",
            "LLOQ data unavailable; carryover limits were not calculated.",
        )
        return out
    if lloq is None or len(lloq) == 0:
        out["summary_zh"] = t(
            output_language,
            "方案表中无 LLOQ 进样，无法计算残留接受限，未评价残留。",
            "No LLOQ injection in scheme; carryover was not evaluated.",
        )
        return out

    ac_mean = float(np.nanmean(lloq["PeakArea_AC"]))
    is_mean = float(np.nanmean(lloq["PeakArea_IS"]))

    try:
        co = mod.extract_carryover_items(
            scheme_df,
            result_df,
            leq,
            batch_dir=batch1_str,
            collect_figures=use_fig,
        )
    except Exception:
        out["summary_zh"] = t(
            output_language,
            "无法提取残留/空白溶剂进样数据。",
            "Carryover / blank-solvent injection data could not be extracted.",
        )
        return out
    if co is None or len(co) == 0:
        out["summary_zh"] = t(
            output_language,
            "方案表中未找到空白溶剂或残留考察样品进样，未评价残留。",
            "No blank-solvent or carryover assessment injections in scheme; carryover was not evaluated.",
        )
        return out

    cdf = co.sort_values("injection_orders", kind="mergesort").copy()
    cdf["AC_limit"] = 0.20 * ac_mean
    cdf["IS_limit"] = 0.05 * is_mean
    cdf["AC_pass"] = cdf["PeakArea_AC"] <= cdf["AC_limit"]
    cdf["IS_pass"] = cdf["PeakArea_IS"] <= cdf["IS_limit"]
    cdf["Pass"] = cdf["AC_pass"] & cdf["IS_pass"]

    rows: List[Dict[str, Any]] = []
    fail_msgs: List[str] = []
    for _, row in cdf.iterrows():
        inj = int(row["injection_orders"])
        ac_p = bool(row["AC_pass"])
        is_p = bool(row["IS_pass"])
        item_label = scheme_sample_type_label(
            output_language,
            str(row.get("items", "") or "").strip()
            or t(output_language, "空白溶剂", "Blank solvent"),
        )
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        rows.append({
            "sample_type": item_label,
            "injection_order": inj,
            "PeakArea_AC_str": _format_internal_standard_peak_tabular(row["PeakArea_AC"]),
            "PeakArea_IS_str": _format_internal_standard_peak_tabular(row["PeakArea_IS"]),
            "AC_limit_str": _format_ac_is_limit(float(row["AC_limit"])),
            "IS_limit_str": _format_ac_is_limit(float(row["IS_limit"])),
            "AC_pass": ac_p,
            "IS_pass": is_p,
            "Pass": bool(row["Pass"]),
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
        if not (ac_p and is_p):
            because = _analyte_is_limit_fail_because(not ac_p, not is_p, output_language)
            if normalize_lang(output_language) == "en":
                fail_msgs.append(
                    f"{item_label} (inj. {inj}) carryover assessment failed because {because}."
                )
            else:
                fail_msgs.append(f"{item_label}（第{inj}针）残留评价未通过，因为{because}。")

    all_pass = len(fail_msgs) == 0
    out["all_pass"] = all_pass
    out["summary_zh"] = (
        t(
            output_language,
            "Batch1的全部残留考察进样均满足M10要求。",
            "All Batch1 carryover assessment injections met M10 criteria.",
        )
        if all_pass
        else " ".join(fail_msgs)
    )
    out["table"] = rows
    return out


def _build_batch1_dqc_section(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    leq: Dict[str, Any],
    mod: Any,
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """
    Batch1 稀释 QC (DQC)：平均准确度 ±15%、精密度 %CV≤15%。
    """
    out: Dict[str, Any] = {
        "requirement_zh": CRITERIA_ZH_DQC,
        "intro_zh": "",
        "summary_zh": "",
        "accuracy_mean_str": "—",
        "precision_cv_str": "—",
        "accuracy_pass": None,
        "precision_pass": None,
        "all_pass": None,
        "overall_pass": None,
        "precision_rows": [],
        "table": [],
    }
    batch1_dir = (work_dir / "Batch1_result").resolve()
    batch1_str = str(batch1_dir) if batch1_dir.is_dir() else None
    use_fig = bool(batch1_str)

    slope = leq.get("slope")
    intercept = leq.get("intercept")
    if slope is None or intercept is None or (
        isinstance(slope, float) and np.isnan(slope)
    ) or (isinstance(intercept, float) and np.isnan(intercept)):
        out["summary_zh"] = t(
            output_language,
            "线性参数无效，无法计算 DQC 测定浓度。",
            "Invalid linear parameters; dilution QC measured concentrations could not be calculated.",
        )
        return out

    try:
        dqc = mod.extract_item(
            scheme_df,
            result_df,
            "稀释QC (DQC)",
            leq,
            match_type="Exact",
            batch_dir=batch1_str,
            collect_figures=use_fig,
        )
    except Exception:
        out["summary_zh"] = t(
            output_language,
            "无法提取稀释QC (DQC) 数据。",
            "Dilution QC data could not be extracted.",
        )
        return out
    if dqc is None or len(dqc) == 0:
        out["summary_zh"] = t(
            output_language,
            "方案表中未找到稀释QC (DQC) 进样，未评价 DQC。",
            "No dilution QC injections in scheme; dilution integrity was not evaluated.",
        )
        return out

    ds = dqc.sort_values("injection_orders", kind="mergesort").reset_index(drop=True)
    nom = np.array([_parse_dqc_nominal_ug_ml(x) for x in ds["injection_concentration"].values], dtype=float)
    back = np.asarray(
        mod.calculate_back_calculated(ds["Response"].values, slope, intercept),
        dtype=float,
    ).ravel()
    with np.errstate(divide="ignore", invalid="ignore"):
        acc = np.where(np.isfinite(nom) & (nom != 0), back / nom * 100.0, np.nan)

    fin_acc = acc[np.isfinite(acc)]
    if fin_acc.size > 0:
        accuracy_mean = float(np.mean(fin_acc))
    else:
        accuracy_mean = float("nan")
    accuracy_pass = bool(np.isfinite(accuracy_mean) and 85.0 <= accuracy_mean <= 115.0)

    back_mean = float(np.mean(back))
    if len(back) > 1:
        back_std = float(np.std(back, ddof=1))
    else:
        back_std = float("nan")
    if np.isfinite(back_std) and back_mean != 0:
        precision_cv = float(back_std / back_mean * 100.0)
    else:
        precision_cv = float("nan")
    precision_pass = bool(np.isfinite(precision_cv) and precision_cv >= 0.0 and precision_cv <= 15.0)

    overall_pass = bool(accuracy_pass and precision_pass)

    out["accuracy_mean_str"] = _format_accuracy_percent(accuracy_mean)
    out["precision_cv_str"] = _format_cv_percent(precision_cv)
    out["accuracy_pass"] = bool(accuracy_pass)
    out["precision_pass"] = bool(precision_pass)
    out["overall_pass"] = bool(overall_pass)
    out["all_pass"] = bool(overall_pass)

    acc_s = out["accuracy_mean_str"]
    cv_s = out["precision_cv_str"]
    if overall_pass:
        out["summary_zh"] = t(
            output_language,
            f"稀释可靠性综合评价为通过。平均准确度为 {acc_s}%，精密度（%CV）为 {cv_s}%。",
            f"Dilution integrity overall assessment: pass. Mean accuracy was {acc_s}%; precision (%CV) was {cv_s}%.",
        )
    else:
        parts_fail: List[str] = []
        if not accuracy_pass:
            parts_fail.append(
                t(
                    output_language,
                    "平均准确度未在 85%–115% 范围内",
                    "mean accuracy was outside 85%–115%",
                )
            )
        if not precision_pass:
            parts_fail.append(
                t(
                    output_language,
                    "精密度（%CV）超过 15%",
                    "precision (%CV) exceeded 15%",
                )
            )
        if normalize_lang(output_language) == "en":
            tail = "; ".join(parts_fail) + "." if parts_fail else ""
            out["summary_zh"] = (
                f"Dilution integrity overall assessment: fail. Mean accuracy was {acc_s}%; "
                f"precision (%CV) was {cv_s}%."
                + (f" Specifically, {tail}" if tail else "")
            )
        else:
            tail = "；".join(parts_fail) + "。" if parts_fail else ""
            out["summary_zh"] = (
                f"稀释可靠性综合评价为未通过。平均准确度为 {acc_s}%，精密度（%CV）为 {cv_s}%。"
                + (f"其中{tail}" if tail else "")
            )

    resp_series = pd.to_numeric(ds["Response"], errors="coerce")
    resp_mean = float(np.nanmean(resp_series)) if resp_series.notna().any() else float("nan")
    response_mean_str = _format_table_resp_back(resp_mean) if np.isfinite(resp_mean) else "—"
    back_mean_str = _format_table_resp_back(back_mean) if np.isfinite(back_mean) else "—"
    back_std_str = _format_table_resp_back(back_std) if np.isfinite(back_std) else "—"
    out["precision_rows"] = [
        {
            "qc_label": t(
                output_language,
                "稀释QC",
                "Dilution QC",
            ),
            "response_mean_str": response_mean_str,
            "back_mean_str": back_mean_str,
            "back_std_str": back_std_str,
            "precision_cv_str": out["precision_cv_str"],
            "precision_pass": bool(precision_pass),
        }
    ]

    rows: List[Dict[str, Any]] = []
    for i, (_, row) in enumerate(ds.iterrows()):
        inj = int(row["injection_orders"])
        item_label = scheme_sample_type_label(
            output_language,
            str(row.get("items", "") or "稀释QC (DQC)"),
        )
        fig_ac = row.get("figure_AC", None)
        fig_is = row.get("figure_IS", None)
        if fig_ac is not None and pd.isna(fig_ac):
            fig_ac = None
        if fig_is is not None and pd.isna(fig_is):
            fig_is = None
        a_i = acc[i] if i < len(acc) else float("nan")
        n_i = nom[i] if i < len(nom) else float("nan")
        rows.append({
            "sample_type": item_label,
            "injection_order": inj,
            "nominal_raw_str": str(row.get("injection_concentration", "")),
            "nominal_ug_ml_str": _format_g(n_i) if np.isfinite(n_i) else "—",
            "response_str": _format_table_resp_back(row["Response"]),
            "back_str": _format_table_resp_back(back[i] if i < len(back) else None),
            "accuracy_str": _format_accuracy_percent(a_i),
            "figure_AC_rel": _rel_path_for_html_report(str(fig_ac) if fig_ac else None, work_dir),
            "figure_IS_rel": _rel_path_for_html_report(str(fig_is) if fig_is else None, work_dir),
        })
    out["table"] = rows
    return out


def _build_one_batch_section(
    *,
    batch_folder: str,
    scheme_xlsx: Path,
    result_df: pd.DataFrame,
    mod: Any,
    work_dir: Path,
    fixed_sample_weight: Any = _LINEAR_RANGE_WEIGHT_AUTO,
    output_language: str = "zh",
    scheme_df: Optional[pd.DataFrame] = None,
    analyte_display: Optional[str] = None,
    is_display: Optional[str] = None,
    figure_stem_suffix: Optional[str] = None,
) -> Dict[str, Any]:
    """
    batch_folder 如 Batch1_result；对应 Excel 表 Batch1。
    """
    sheet = batch_folder.replace("_result", "")
    out: Dict[str, Any] = {
        "batch_folder": batch_folder,
        "batch_sheet": sheet,
        "linear_ok": False,
        "skipped": False,
        "status_one_liner": "",
        "error_message": "",
        "equation": None,
        "weighting_zh": None,
        "weighting_selection_zh": None,
        "range_zh": None,
        "lloq_ug_ml": None,
        "uloq_ug_ml": None,
        "mean_accuracy": None,
        "r_squared": None,
        "linear_weighting_r2_html": None,
        "batch_fixed_weight_note_zh": "",
        "excluded": [],
        "excluded_display": [],
        "calibration_table": [],
        "failure_detail": "",
        "linear_reference_display": False,
        "figure_rel": None,
        "linear_plot_in_report": False,
        "selectivity": None,
        "blank_matrix": None,
        "zero_concentration": None,
        "matrix_spike": None,
        "inbatch_qc": None,
        "stability_baseline": None,
        "short_term_room_stability": None,
        "freeze_thaw_stability": None,
        "long_term_storage_stability": None,
        "specificity": None,
        "carryover": None,
        "dqc": None,
        "linear_requirement_zh": CRITERIA_ZH_LINEARITY_M10,
        "selected_sample_weight": None,
    }
    try:
        if scheme_df is None:
            scheme_df = read_batch_scheme(Path(scheme_xlsx), sheet)
    except Exception as e:
        out["skipped"] = True
        out["status_one_liner"] = t(output_language, "无法读取上样方案表", "Could not read injection scheme worksheet")
        out["error_message"] = t(
            output_language,
            f"未找到或无法打开表 {sheet}：{e}",
            f"Worksheet {sheet} not found or could not be opened: {e}",
        )
        return out

    if scheme_df.empty or result_df.empty:
        out["skipped"] = True
        out["status_one_liner"] = t(output_language, "数据不足", "Insufficient data")
        out["error_message"] = t(
            output_language,
            "方案表或该批 result 表为空。",
            "Scheme or batch result table is empty.",
        )
        return out

    lin_fig_dir: Optional[str] = None
    lin_fig_stem: Optional[str] = None
    if sheet in LINEAR_REPORT_BATCH_SHEETS:
        _fig_dir = work_dir / "Figures"
        _fig_dir.mkdir(parents=True, exist_ok=True)
        lin_fig_dir = str(_fig_dir)
        lin_fig_stem = f"{sheet}_linear"
        if figure_stem_suffix:
            lin_fig_stem = f"{sheet}_linear_{figure_stem_suffix}"
    _linear_kwargs = {
        "verbose": False,
        "figure_dir": lin_fig_dir,
        "figure_stem": lin_fig_stem,
        "output_language": output_language,
    }
    if fixed_sample_weight is not _LINEAR_RANGE_WEIGHT_AUTO:
        _linear_kwargs["fixed_sample_weight"] = fixed_sample_weight
    # 校准曲线纵轴：用输入模板中的待测物/内标名称（与精简报告口径一致）
    if analyte_display and is_display:
        _linear_kwargs["analyte_display"] = analyte_display
        _linear_kwargs["is_display"] = is_display
    else:
        try:
            from ms_agent.methodology import methodology_report_compact as _mrc

            _tj = _mrc._load_input_template_json(work_dir)
            _sm = _mrc._tpl_symbol_map(_tj)
            _ar = _mrc._tpl_value_first(_sm, ("Analyte", "待测物"), "待测物")
            _ir = _mrc._tpl_value_first(_sm, ("IS", "内标物"), "内标")
            _linear_kwargs["analyte_display"] = _mrc._extract_name(_ar, "待测物")
            _linear_kwargs["is_display"] = _mrc._extract_name(_ir, "内标")
        except Exception:
            pass
    leq = mod.linear_range(scheme_df, result_df, **_linear_kwargs)
    out["selected_sample_weight"] = leq.get("sample_weight")
    out["linear_weighting_r2_html"] = _linear_weighting_r2_block_html(
        leq.get("weighting_attempts"), output_language
    )
    if sheet in {"Batch2", "Batch3"}:
        # Batch2/3 线性权重固定沿用 Batch1：隐藏本批各权重全点拟合表，仅保留一句说明。
        out["linear_weighting_r2_html"] = None
        _wdesc = str(leq.get("weighting_description_zh") or "").strip()
        if normalize_lang(output_language) == "en":
            sw = leq.get("sample_weight")
            try:
                _wdesc = mod._linear_weight_label(sw, output_language)
            except Exception:
                _wdesc = localize_methodology_report_text(_wdesc, output_language)
        out["batch_fixed_weight_note_zh"] = (
            t(
                output_language,
                f"采用 Batch1 线性评估的权重：{_wdesc}。",
                f"Weighting from Batch1 linear evaluation: {_wdesc}.",
            )
            if _wdesc
            else t(
                output_language,
                "采用 Batch1 线性评估的权重。",
                "Weighting from Batch1 linear evaluation was applied.",
            )
        )
    ok = bool(leq.get("M10_pass"))
    out["linear_ok"] = ok
    out["figure_rel"] = leq.get("linear_calibration_figure_path")
    out["linear_plot_in_report"] = sheet in LINEAR_REPORT_BATCH_SHEETS

    if ok:
        excl = leq.get("calibration_excluded_nominal") or []
        out["excluded"] = [float(x) for x in excl] if excl else []
        out["excluded_display"] = []
        for p in leq.get("calibration_excluded_detail") or []:
            nom = float(p["nominal_concentration_ug_ml"])
            item: Dict[str, Any] = {"nominal_str": _format_g(nom), "bias_before_str": None}
            bpre = p.get("bias_percent_before_exclusion")
            try:
                if bpre is not None and float(bpre) == float(bpre) and np.isfinite(float(bpre)):
                    item["bias_before_str"] = f"{float(bpre):.2f}"
            except (TypeError, ValueError):
                pass
            out["excluded_display"].append(item)
        _linear_ok_tail = t(
            output_language,
            "校准曲线满足预设接受标准，可进行该批定量与其它方法学评价。",
            "The calibration curve met predefined acceptance criteria; "
            "quantification and other validation assessments may proceed for this run.",
        )
        if out["excluded"]:
            conc_zh = "、".join(_format_g(x) for x in out["excluded"])
            out["status_one_liner"] = t(
                output_language,
                f"在剔除 {conc_zh} {_meth_conc_unit()} 浓度的点后，{_linear_ok_tail}",
                f"After excluding the point(s) at {conc_zh} {_meth_conc_unit()}, {_linear_ok_tail}",
            )
        else:
            out["status_one_liner"] = _linear_ok_tail
        slope = float(leq["slope"])
        intercept = float(leq["intercept"])
        out["equation"] = f"Y = {slope:.3f} × X + {intercept:.3f}"
        sw = leq.get("sample_weight")
        try:
            out["weighting_zh"] = mod._linear_weight_label(sw, output_language)
        except Exception:
            raw_w = str(leq.get("weighting_description_zh") or "").strip()
            out["weighting_zh"] = (
                localize_methodology_report_text(raw_w, output_language)
                if raw_w and normalize_lang(output_language) == "en"
                else raw_w or _linear_weight_short_label_for_report(sw, output_language)
            )
        out["weighting_selection_zh"] = _weighting_selection_display_text(
            leq, mod, output_language
        )
        try:
            _lo = float(leq.get("LLOQ"))
            _hi = float(leq.get("ULOQ"))
            out["lloq_ug_ml"] = _lo
            out["uloq_ug_ml"] = _hi
            out["range_zh"] = linear_range_description_text(
                output_language, _lo, _hi, concentration_unit=_meth_conc_unit()
            )
        except (TypeError, ValueError):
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
            fig_ac, fig_is = _peak_figures_for_injection(
                result_df,
                pt.get("injection_order", 0),
                batch_folder=batch_folder,
                work_dir=work_dir,
            )
            out["calibration_table"].append({
                **pt,
                "excluded_from_fit": bool(pt.get("excluded_from_fit")),
                "nominal_str": _format_g(pt["nominal_concentration_ug_ml"]),
                "response_str": _format_table_resp_back(pt["response"]),
                "back_str": _format_table_resp_back(pt["back_calculated"]),
                "bias_str": bias_str,
                "type_zh": sample_type_label(output_language, "校正标样"),
                "figure_AC_rel": fig_ac,
                "figure_IS_rel": fig_is,
            })
    else:
        out["status_one_liner"] = t(
            output_language,
            "该校准曲线未通过，该批内基于回归的定量及派生指标均不可靠。",
            "The calibration curve did not pass; regression-based quantification "
            "and derived metrics for this run are not reliable.",
        )
        out["failure_detail"] = ""
        # linear_range 在 M10 未通过时仍以「全点拟合择优权重」做剔点重算；主结果在 leq 顶层（与通过时同一结构）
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
            sw_fail = leq.get("sample_weight")
            try:
                out["weighting_zh"] = mod._linear_weight_label(sw_fail, output_language)
            except Exception:
                raw_w = str(leq.get("weighting_description_zh") or "").strip()
                out["weighting_zh"] = (
                    localize_methodology_report_text(raw_w, output_language)
                    if raw_w and normalize_lang(output_language) == "en"
                    else raw_w or _linear_weight_short_label_for_report(sw_fail, output_language)
                )
            out["weighting_selection_zh"] = _weighting_selection_display_text(
            leq, mod, output_language
        )
            try:
                _lo_f = float(leq.get("LLOQ"))
                _hi_f = float(leq.get("ULOQ"))
                out["lloq_ug_ml"] = _lo_f
                out["uloq_ug_ml"] = _hi_f
                out["range_zh"] = linear_range_description_text(
                    output_language, _lo_f, _hi_f, concentration_unit=_meth_conc_unit()
                )
            except (TypeError, ValueError):
                out["range_zh"] = str(leq.get("linear_range_description_zh") or "")
            out["mean_accuracy"] = f"{float(leq.get('mean_accuracy_percent', 0)):.2f}"
            out["r_squared"] = f"{float(leq.get('r2', 0)):.4f}"
            excl_f = leq.get("calibration_excluded_nominal") or []
            out["excluded"] = [float(x) for x in excl_f] if excl_f else []
            out["excluded_display"] = []
            for p in leq.get("calibration_excluded_detail") or []:
                nom = float(p["nominal_concentration_ug_ml"])
                item_f: Dict[str, Any] = {"nominal_str": _format_g(nom), "bias_before_str": None}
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
                fig_ac, fig_is = _peak_figures_for_injection(
                    result_df,
                    pt.get("injection_order", 0),
                    batch_folder=batch_folder,
                    work_dir=work_dir,
                )
                out["calibration_table"].append({
                    **pt,
                    "excluded_from_fit": bool(pt.get("excluded_from_fit")),
                    "nominal_str": _format_g(pt["nominal_concentration_ug_ml"]),
                    "response_str": _format_table_resp_back(pt["response"]),
                    "back_str": _format_table_resp_back(pt["back_calculated"]),
                    "bias_str": bias_str,
                    "type_zh": sample_type_label(output_language, "校正标样"),
                    "figure_AC_rel": fig_ac,
                    "figure_IS_rel": fig_is,
                })

    if sheet in ("Batch1", "Batch2", "Batch3"):
        out["blank_matrix"] = _build_batch_blank_matrix_section(
            scheme_df, result_df, leq, mod, work_dir, sheet, output_language=output_language
        )

    if sheet in ("Batch1", "Batch2", "Batch3"):
        out["zero_concentration"] = _build_batch_zero_concentration_section(
            scheme_df, result_df, leq, mod, work_dir, sheet, output_language=output_language
        )

    if ok and sheet == "Batch2":
        out["matrix_spike"] = _build_batch2_matrix_spike_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )

    if ok and sheet in LINEAR_REPORT_BATCH_SHEETS:
        out["inbatch_qc"] = _build_inbatch_accuracy_precision_section(
            sheet, scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )

    if ok and sheet == "Batch3":
        out["stability_baseline"] = _build_batch3_stability_baseline_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )
        out["short_term_room_stability"] = _build_batch3_short_term_room_stability_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )
        out["freeze_thaw_stability"] = _build_batch3_freeze_thaw_stability_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )
        out["long_term_storage_stability"] = _build_batch3_long_term_storage_stability_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )

    if ok and sheet == "Batch1":
        out["selectivity"] = _build_batch1_selectivity_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )
        out["specificity"] = _build_batch1_specificity_section(
            scheme_df,
            result_df,
            leq,
            mod,
            work_dir,
            selectivity_all_pass=out["selectivity"].get("all_pass") if out["selectivity"] else None,
            output_language=output_language,
        )
        out["carryover"] = _build_batch1_carryover_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )
        out["dqc"] = _build_batch1_dqc_section(
            scheme_df, result_df, leq, mod, work_dir, output_language=output_language
        )

    return out


def build_methodology_report_batches(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    mod: Optional[Any] = None,
    output_language: str = "zh",
    mrm_quartet: Optional[MrmQuartet] = None,
    concentration_unit: Optional[str] = None,
    batch_scheme_dfs: Optional[Dict[str, pd.DataFrame]] = None,
    analyte_display: Optional[str] = None,
    is_display: Optional[str] = None,
    figure_stem_suffix: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    扫描 work_dir 下 Batch*_result，逐批 process_batch + linear_range，生成模板用字典列表。
    """
    work_dir = work_dir.expanduser().resolve()
    scheme_xlsx = scheme_xlsx.expanduser().resolve()
    global _meth_report_conc_unit
    if concentration_unit:
        _meth_report_conc_unit = concentration_unit
    else:
        _meth_report_conc_unit = resolve_methodology_concentration_unit(
            work_dir=work_dir,
            output_language=output_language,
        )
    if mod is None:
        mod = load_methodology_analysis_module()
    mrm_q = mrm_quartet or resolve_mrm_quartet(work_dir=work_dir, output_language=output_language)

    sections: List[Dict[str, Any]] = []
    subdirs = [
        p
        for p in work_dir.iterdir()
        if p.is_dir()
        and p.name.endswith("_result")
        and p.name.replace("_result", "") in LINEAR_REPORT_BATCH_SHEETS
    ]
    subdirs.sort(
        key=lambda p: METHODOLOGY_REPORT_BATCH_ORDER.index(p.name.replace("_result", "")),
    )
    if not subdirs:
        return [
            {
                "batch_folder": "—",
                "batch_sheet": "—",
                "linear_ok": False,
                "skipped": True,
                "status_one_liner": t(
                    output_language,
                    "未找到批次结果目录",
                    "No analytical run result folders found",
                ),
                "error_message": t(
                    output_language,
                    f"在 {work_dir.as_posix()} 下未发现各批结果数据文件夹。",
                    f"No Batch*_result folders found under {work_dir.as_posix()}.",
                ),
                "equation": None,
                "weighting_zh": None,
                "range_zh": None,
                "mean_accuracy": None,
                "r_squared": None,
                "linear_weighting_r2_html": None,
                "excluded": [],
                "excluded_display": [],
                "calibration_table": [],
                "failure_detail": "",
                "linear_reference_display": False,
                "figure_rel": None,
                "linear_plot_in_report": False,
                "selectivity": None,
                "blank_matrix": None,
                "zero_concentration": None,
                "matrix_spike": None,
                "inbatch_qc": None,
                "stability_baseline": None,
                "short_term_room_stability": None,
                "freeze_thaw_stability": None,
                "long_term_storage_stability": None,
                "specificity": None,
                "carryover": None,
                "dqc": None,
                "linear_requirement_zh": CRITERIA_ZH_LINEARITY_M10,
            }
        ]

    batch1_selected_weight: Any = _BATCH1_SELECTED_WEIGHT_PENDING
    for d in subdirs:
        csvs = sorted(d.glob("*result1.csv"))
        if not csvs:
            batch_sheet = d.name.replace("_result", "")
            sections.append(
                {
                    "batch_folder": d.name,
                    "batch_sheet": batch_sheet,
                    "linear_ok": False,
                    "skipped": True,
                    "status_one_liner": t(
                        output_language,
                        "缺少 result1.csv",
                        "Missing result1.csv",
                    ),
                    "error_message": t(
                        output_language,
                        f"{batch_sheet}：该批结果目录中未找到 *result1.csv。",
                        f"{batch_sheet}: no *result1.csv found in the run result folder.",
                    ),
                    "equation": None,
                    "weighting_zh": None,
                    "range_zh": None,
                    "mean_accuracy": None,
                    "r_squared": None,
                    "linear_weighting_r2_html": None,
                    "excluded": [],
                    "excluded_display": [],
                    "calibration_table": [],
                    "failure_detail": "",
                    "linear_reference_display": False,
                    "figure_rel": None,
                    "linear_plot_in_report": False,
                    "selectivity": None,
                    "blank_matrix": None,
                    "zero_concentration": None,
                    "matrix_spike": None,
                    "inbatch_qc": None,
                    "stability_baseline": None,
                    "short_term_room_stability": None,
                    "freeze_thaw_stability": None,
                    "long_term_storage_stability": None,
                    "specificity": None,
                    "carryover": None,
                    "dqc": None,
                    "linear_requirement_zh": CRITERIA_ZH_LINEARITY_M10,
                }
            )
            continue
        ap, arp, isp, ispr = mrm_q
        raw = mod.process_batch(
            str(csvs[0].resolve()),
            ap,
            arp,
            isp,
            ispr,
        )
        raw = raw.copy()
        raw["Ratio"] = np.where(
            raw["PeakArea_IS"] > 0,
            raw["PeakArea_AC"] / raw["PeakArea_IS"],
            np.nan,
        )
        batch_sheet = d.name.replace("_result", "")
        if batch_sheet in {"Batch2", "Batch3"}:
            if batch1_selected_weight is _BATCH1_SELECTED_WEIGHT_PENDING:
                sw_pass: Any = _LINEAR_RANGE_WEIGHT_AUTO
            else:
                sw_pass = batch1_selected_weight
        else:
            sw_pass = _LINEAR_RANGE_WEIGHT_AUTO
        sec = _build_one_batch_section(
            batch_folder=d.name,
            scheme_xlsx=scheme_xlsx,
            result_df=raw,
            mod=mod,
            work_dir=work_dir,
            fixed_sample_weight=sw_pass,
            output_language=output_language,
            scheme_df=(batch_scheme_dfs or {}).get(batch_sheet),
            analyte_display=analyte_display,
            is_display=is_display,
            figure_stem_suffix=figure_stem_suffix,
        )
        sections.append(sec)
        if batch_sheet == "Batch1" and not sec.get("skipped"):
            batch1_selected_weight = sec.get("selected_sample_weight")
    return sections


def _llm_ctx_clip(val: Any, max_len: int = 700) -> str:
    if val is None:
        return "—"
    s = str(val).replace("\r\n", "\n").replace("\r", "\n")
    s = " ".join(s.split()) if "\n" not in s else s
    s = s.strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


def _llm_ctx_append_subsection(
    lines: List[str], title: str, d: Optional[Dict[str, Any]], output_language: str = "zh"
) -> None:
    if not d:
        return
    ap = d.get("all_pass")
    oap = d.get("overall_all_pass")
    op = d.get("overall_pass")
    # 稀释可靠性(DQC) 等块用 overall_pass；批次内 QC 等用 overall_all_pass；选择性等用 all_pass
    if ap is not None:
        flag = ap
    elif oap is not None:
        flag = oap
    else:
        flag = op
    extra = _llm_ctx_clip(d.get("summary_zh") or d.get("intro_zh") or d.get("status_one_liner") or "")
    lines.append(f"- {title}: {llm_ctx_pass_label(output_language, flag)} | {extra}")


def _llm_ctx_display_only_stability(
    lines: List[str], title: str, sec: Optional[Dict[str, Any]], output_language: str = "zh"
) -> None:
    if not sec:
        return
    if sec.get("empty_notice_zh"):
        lines.append(f"- {title}: {_llm_ctx_clip(sec.get('empty_notice_zh'), 400)}")
        return
    n_ok = sum(1 for b in (sec.get("room_blocks") or []) if b.get("has_samples"))
    lines.append(
        t(
            output_language,
            f"- {title}: 有数据子块 {n_ok} 个（本节仅展示准确度与 %CV，不作自动判定）",
            f"- {title}: {n_ok} data block(s) with samples (accuracy and %CV display only; no auto pass/fail)",
        )
    )


def _build_methodology_llm_context(
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    output_language: str = "zh",
) -> str:
    """供 LLM 使用的紧凑摘要（勿编造摘要中未出现的数值）。"""
    lines: List[str] = [
        t(output_language, "# 方法学报告结构化摘要", "# Structured methodology report summary"),
        "",
    ]
    for b in batches:
        bs = str(b.get("batch_sheet") or "?")
        lines.append(t(output_language, f"## 批次 {bs}", f"## Analytical run {bs}"))
        lines.append(
            t(
                output_language,
                f"- 校准曲线: linear_ok={b.get('linear_ok')} skipped={b.get('skipped')} | "
                f"{_llm_ctx_clip(b.get('status_one_liner'))}",
                f"- Calibration curve: linear_ok={b.get('linear_ok')} skipped={b.get('skipped')} | "
                f"{_llm_ctx_clip(b.get('status_one_liner'))}",
            )
        )
        if b.get("error_message"):
            lines.append(
                t(
                    output_language,
                    f"  错误/跳过说明: {_llm_ctx_clip(b.get('error_message'), 500)}",
                    f"  Error/skip note: {_llm_ctx_clip(b.get('error_message'), 500)}",
                )
            )
        if b.get("linear_ok") and b.get("equation"):
            lines.append(
                t(
                    output_language,
                    f"  回归: {_llm_ctx_clip(b.get('equation'), 200)} R²={b.get('r_squared')} 平均准确度%={b.get('mean_accuracy')}",
                    f"  Regression: {_llm_ctx_clip(b.get('equation'), 200)} R²={b.get('r_squared')} "
                    f"mean accuracy %={b.get('mean_accuracy')}",
                )
            )
        _llm_ctx_append_subsection(
            lines,
            t(output_language, "双空白基质样品", "Double-Blank Matrix Samples"),
            b.get("blank_matrix"),
            output_language,
        )
        _llm_ctx_append_subsection(
            lines,
            t(output_language, "零浓度样品", "Zero-concentration sample"),
            b.get("zero_concentration"),
            output_language,
        )
        _llm_ctx_append_subsection(
            lines, quant_term(output_language, "selectivity"), b.get("selectivity"), output_language
        )
        _llm_ctx_append_subsection(
            lines, quant_term(output_language, "specificity"), b.get("specificity"), output_language
        )
        _llm_ctx_append_subsection(
            lines, quant_term(output_language, "carryover"), b.get("carryover"), output_language
        )
        _llm_ctx_append_subsection(
            lines,
            t(output_language, "稀释可靠性(DQC)", "Dilution integrity"),
            b.get("dqc"),
            output_language,
        )
        _llm_ctx_append_subsection(
            lines, quant_term(output_language, "matrix_effect"), b.get("matrix_spike"), output_language
        )
        ib = b.get("inbatch_qc")
        if ib:
            lines.append(
                t(
                    output_language,
                    f"- 批次内准确度精密度: {llm_ctx_pass_label(output_language, ib.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(ib.get('summary_zh'))}",
                    f"- Within-run accuracy/precision: {llm_ctx_pass_label(output_language, ib.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(ib.get('summary_zh'))}",
                )
            )
            for qc in ib.get("qc_blocks") or []:
                lines.append(
                    t(
                        output_language,
                        f"  · {qc.get('qc_label')}: {llm_ctx_pass_label(output_language, qc.get('all_pass'))} "
                        f"精密度%CV通过={qc.get('precision_pass')} | {_llm_ctx_clip(qc.get('summary_zh'), 400)}",
                        f"  · {qc.get('qc_label')}: {llm_ctx_pass_label(output_language, qc.get('all_pass'))} "
                        f"precision %CV pass={qc.get('precision_pass')} | {_llm_ctx_clip(qc.get('summary_zh'), 400)}",
                    )
                )
        sb = b.get("stability_baseline")
        if sb:
            lines.append(
                t(
                    output_language,
                    f"- 新鲜基准(LQC/HQC): {llm_ctx_pass_label(output_language, sb.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(sb.get('summary_zh'))}",
                    f"- Freshly spiked QC (LQC/HQC): {llm_ctx_pass_label(output_language, sb.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(sb.get('summary_zh'))}",
                )
            )
        _llm_ctx_display_only_stability(
            lines,
            quant_term(output_language, "short_term_room_stability"),
            b.get("short_term_room_stability"),
            output_language,
        )
        _llm_ctx_display_only_stability(
            lines,
            quant_term(output_language, "freeze_thaw_stability"),
            b.get("freeze_thaw_stability"),
            output_language,
        )
        _llm_ctx_display_only_stability(
            lines,
            quant_term(output_language, "long_term_storage_stability"),
            b.get("long_term_storage_stability"),
            output_language,
        )
        lines.append("")

    if interbatch_qc is not None:
        lines.append(
            t(
                output_language,
                "## 七、批间准确度与精密度（Batch1–3 汇总）",
                "## Between-run accuracy and precision (Batch1–3 pooled)",
            )
        )
        if interbatch_qc.get("skipped_due_to_linear_fail"):
            lines.append(f"- {_llm_ctx_clip(interbatch_qc.get('skip_notice_zh'), 500)}")
        else:
            lines.append(
                t(
                    output_language,
                    f"- 总评: {llm_ctx_pass_label(output_language, interbatch_qc.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(interbatch_qc.get('summary_zh'))}",
                    f"- Overall: {llm_ctx_pass_label(output_language, interbatch_qc.get('overall_all_pass'))} | "
                    f"{_llm_ctx_clip(interbatch_qc.get('summary_zh'))}",
                )
            )
            for qc in interbatch_qc.get("qc_blocks") or []:
                ib_prefix = t(output_language, "批间", "Between-run ")
                lines.append(
                    t(
                        output_language,
                        f"  · {ib_prefix}{qc.get('qc_label')}: {llm_ctx_pass_label(output_language, qc.get('all_pass'))} "
                        f"精密度%CV通过={qc.get('precision_pass')} | {_llm_ctx_clip(qc.get('summary_zh'), 400)}",
                        f"  · {ib_prefix}{qc.get('qc_label')}: {llm_ctx_pass_label(output_language, qc.get('all_pass'))} "
                        f"precision %CV pass={qc.get('precision_pass')} | {_llm_ctx_clip(qc.get('summary_zh'), 400)}",
                    )
                )
    text = "\n".join(lines)
    max_chars = 14000
    if len(text) > max_chars:
        text = text[: max_chars - 20] + t(output_language, "\n…[摘要已截断]", "\n…[summary truncated]")
    return text


def _methodology_llm_md_inline_to_html(s: str) -> str:
    """将一行内 `**粗体**` / `__粗体__` 转为 HTML（先 escape 再替换）。"""
    t = html_module.escape(s)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"__(.+?)__", r"<strong>\1</strong>", t)
    return t


def _methodology_llm_markdown_fallback_html(text: str) -> str:
    """不依赖第三方库时的轻量 Markdown→HTML（标题、列表、分隔线、粗体）。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[str] = []
    buf: List[str] = []
    in_ul = False
    in_ol = False

    def flush_para() -> None:
        nonlocal buf
        if not buf:
            return
        body = "<br />\n".join(_methodology_llm_md_inline_to_html(x) for x in buf)
        out.append(f"<p>{body}</p>")
        buf = []

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        flush_para()
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            close_lists()
            continue

        if stripped in ("---", "***", "___"):
            close_lists()
            out.append("<hr />")
            continue

        hm = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if hm:
            close_lists()
            level = len(hm.group(1))
            tag = f"h{min(level, 6)}"
            out.append(f"<{tag}>{_methodology_llm_md_inline_to_html(hm.group(2))}</{tag}>")
            continue

        om = re.match(r"^\d+\.\s+(.+)$", stripped)
        if om:
            flush_para()
            if not in_ol:
                if in_ul:
                    out.append("</ul>")
                    in_ul = False
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{_methodology_llm_md_inline_to_html(om.group(1))}</li>")
            continue

        um = re.match(r"^[\*\-]\s+(.+)$", stripped)
        if um:
            flush_para()
            if not in_ul:
                if in_ol:
                    out.append("</ol>")
                    in_ol = False
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_methodology_llm_md_inline_to_html(um.group(1))}</li>")
            continue

        if in_ul or in_ol:
            close_lists()
        buf.append(stripped)

    close_lists()
    return "\n".join(out)


def _normalize_methodology_llm_markdown_indent(raw: str) -> str:
    """
    LLM 常用四个空格缩进段落，会被 Markdown 解析为缩进代码块（等宽字、公式不渲染）。
    逐行去掉行首「每轮 4 个空格」，最多多轮直至稳定（避免整段误显示为代码块）。
    """
    t = raw.replace("\r\n", "\n").replace("\r", "\n")
    for _ in range(12):
        t2 = re.sub(r"(?m)^    ", "", t)
        if t2 == t:
            break
        t = t2
    return t


def methodology_llm_markdown_to_html_fragment(raw: Optional[str]) -> Optional[str]:
    """
    LLM 综合评价常为 Markdown。转为 HTML 片段供模板 ``|safe`` 注入。
    行内公式 ``$...$`` 保留给页面 MathJax 渲染；先规范化行首缩进以免误解析为代码块。
    优先使用 PyPI ``markdown``（extensions: extra, nl2br）；未安装时用内置简化解析器。
    """
    if raw is None:
        return None
    t = str(raw).strip()
    if not t:
        return None
    t = _normalize_methodology_llm_markdown_indent(t)
    try:
        import markdown

        return markdown.markdown(
            t,
            extensions=["extra", "nl2br", "sane_lists"],
            output_format="html",
        )
    except Exception:
        return _methodology_llm_markdown_fallback_html(t)


def prepare_methodology_report_language(
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    output_language: str,
) -> None:
    """在渲染 HTML 或调用 LLM 前，将 batches 中的 M10 条文与叙述字段切换为目标语言。"""
    _localize_m10_criteria_in_batches(batches, output_language, interbatch_qc)
    _localize_methodology_report_batches(batches, interbatch_qc, output_language)


def generate_methodology_llm_evaluation(
    *,
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    llm: LLMConfig,
    output_language: str = "zh",
) -> Tuple[Optional[str], Optional[str]]:
    """
    调用 LLM 对方法学结果做综合评价。返回 (正文, 错误说明)；成功时错误为 None。
    """
    prepare_methodology_report_language(batches, interbatch_qc, output_language)
    ctx = _build_methodology_llm_context(batches, interbatch_qc, output_language)
    system = methodology_llm_system_prompt(output_language)
    user = methodology_llm_user_prefix(output_language) + ctx
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        out = chat_completion(cfg=llm, messages=messages)
        text = (out or "").strip()
        return (text if text else None, None)
    except LLMError as e:
        return (None, str(e))
    except Exception as e:
        return (None, f"{type(e).__name__}: {e}")


def _localize_m10_criteria_in_batches(
    batches: List[Dict[str, Any]],
    output_language: str,
    interbatch_qc: Optional[Dict[str, Any]] = None,
) -> None:
    if normalize_lang(output_language) != "en":
        return
    selectivity_req = criteria_selectivity_20_5(output_language)
    selectivity_section_req = criteria_selectivity_section_m10(output_language)
    specificity_req = criteria_specificity_lqc(output_language)
    matrix_req = criteria_matrix_effect(output_language)
    linear_req = criteria_linearity_m10(output_language)
    qc_req = criteria_qc_accuracy_precision(output_language)
    carryover_req = criteria_carryover(output_language)
    dqc_req = criteria_dilution_integrity(output_language)
    stability_baseline_req = criteria_stability_baseline(output_language)
    stability_display_req = criteria_batch3_stability_display_m10(output_language)
    for batch in batches:
        if not isinstance(batch, dict):
            continue
        if batch.get("linear_requirement_zh"):
            batch["linear_requirement_zh"] = linear_req
        blank = batch.get("blank_matrix")
        if isinstance(blank, dict) and blank.get("requirement_zh"):
            blank["requirement_zh"] = selectivity_req
        sel = batch.get("selectivity")
        if isinstance(sel, dict) and sel.get("requirement_zh"):
            sel["requirement_zh"] = selectivity_section_req
        spec = batch.get("specificity")
        if isinstance(spec, dict) and spec.get("requirement_zh"):
            spec["requirement_zh"] = specificity_req
        matrix = batch.get("matrix_spike")
        if isinstance(matrix, dict) and matrix.get("requirement_zh"):
            matrix["requirement_zh"] = matrix_req
        inbatch = batch.get("inbatch_qc")
        if isinstance(inbatch, dict) and inbatch.get("requirement_zh"):
            inbatch["requirement_zh"] = qc_req
        carryover = batch.get("carryover")
        if isinstance(carryover, dict) and carryover.get("requirement_zh"):
            carryover["requirement_zh"] = carryover_req
        dqc = batch.get("dqc")
        if isinstance(dqc, dict) and dqc.get("requirement_zh"):
            dqc["requirement_zh"] = dqc_req
        baseline = batch.get("stability_baseline")
        if isinstance(baseline, dict) and baseline.get("requirement_zh"):
            baseline["requirement_zh"] = stability_baseline_req
        for key in (
            "short_term_room_stability",
            "freeze_thaw_stability",
            "long_term_storage_stability",
        ):
            sec = batch.get(key)
            if isinstance(sec, dict) and sec.get("requirement_zh"):
                sec["requirement_zh"] = stability_display_req
    if isinstance(interbatch_qc, dict) and interbatch_qc.get("requirement_zh"):
        interbatch_qc["requirement_zh"] = qc_req


_TEXT_LOCALIZE_KEYS = (
    "summary_zh",
    "intro_zh",
    "status_one_liner",
    "error_message",
    "batch_fixed_weight_note_zh",
    "weighting_zh",
    "range_zh",
    "skip_notice_zh",
    "empty_notice_zh",
    "lqc_highlight_zh",
    "failure_detail",
)


def _localize_report_dict_node(node: Any, lang: str) -> None:
    if isinstance(node, dict):
        for k in _TEXT_LOCALIZE_KEYS:
            if k in node and node[k]:
                node[k] = localize_methodology_report_text(str(node[k]), lang)
        if "type_zh" in node and node["type_zh"]:
            node["type_zh"] = sample_type_label(lang, str(node["type_zh"]))
        if "sample_type" in node and node["sample_type"]:
            node["sample_type"] = scheme_sample_type_label(lang, str(node["sample_type"]))
        if "qc_level" in node and node["qc_level"]:
            from ms_agent.utils.i18n import batch3_scheme_display_label

            node["qc_level"] = batch3_scheme_display_label(lang, str(node["qc_level"]))
        if "matrix_id" in node and node["matrix_id"]:
            node["matrix_id"] = matrix_id_display_label(lang, node["matrix_id"])
        for v in node.values():
            _localize_report_dict_node(v, lang)
    elif isinstance(node, list):
        for item in node:
            _localize_report_dict_node(item, lang)


def _localize_methodology_report_batches(
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    lang: str,
) -> None:
    if normalize_lang(lang) != "en":
        return
    for batch in batches:
        if isinstance(batch, dict):
            _localize_report_dict_node(batch, lang)
    if isinstance(interbatch_qc, dict):
        _localize_report_dict_node(interbatch_qc, lang)


def _section_has_rows(section: Any, row_key: str) -> bool:
    return isinstance(section, dict) and len(section.get(row_key) or []) > 0


def _methodology_section_presence(batches: List[Dict[str, Any]], interbatch_qc: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    by_sheet = {str(b.get("batch_sheet") or ""): b for b in batches or [] if isinstance(b, dict)}
    b1 = by_sheet.get("Batch1") or {}
    b2 = by_sheet.get("Batch2") or {}
    b3 = by_sheet.get("Batch3") or {}
    return {
        "calibration": any((not b.get("skipped")) and (b.get("linear_ok") is not None) for b in batches or []),
        "blank_matrix": any(_section_has_rows(b.get("blank_matrix"), "table") for b in batches or []),
        "zero_concentration": any(_section_has_rows(b.get("zero_concentration"), "table") for b in batches or []),
        "selectivity": _section_has_rows(b1.get("selectivity"), "table"),
        "specificity": isinstance(b1.get("specificity"), dict)
        and (b1.get("specificity") or {}).get("all_pass") is not None,
        "carryover": _section_has_rows(b1.get("carryover"), "table"),
        "dilution_integrity": _section_has_rows(b1.get("dqc"), "table"),
        "matrix_effect": _section_has_rows(b2.get("matrix_spike"), "sample_table"),
        "within_run": any(_section_has_rows(b.get("inbatch_qc"), "merged_sample_table") for b in batches or []),
        "stability": _section_has_rows(b3.get("stability_baseline"), "merged_baseline_sample_table")
        or any(
            _section_has_rows(b3.get(key), "merged_sample_table")
            for key in ("short_term_room_stability", "freeze_thaw_stability", "long_term_storage_stability")
        ),
        "between_run": isinstance(interbatch_qc, dict)
        and _section_has_rows(interbatch_qc, "merged_interbatch_sample_table"),
    }


def _methodology_validation_parameters_from_sections(
    analyte_sections: List[Dict[str, Any]],
    output_language: str,
) -> str:
    labels = build_methodology_report_labels(output_language)
    ordered = [
        ("calibration", t(output_language, "线性和最低定量限", "Linearity and LLOQ")),
        ("blank_matrix", labels.get("double_blank_matrix_samples") or t(output_language, "双空白基质样品", "Double-blank matrix samples")),
        ("zero_concentration", labels.get("zero_conc_samples") or t(output_language, "零浓度样品", "Zero-concentration samples")),
        ("selectivity", labels.get("selectivity") or t(output_language, "选择性", "Selectivity")),
        ("specificity", labels.get("specificity") or t(output_language, "特异性", "Specificity")),
        ("carryover", labels.get("carryover") or t(output_language, "残留", "Carryover")),
        ("dilution_integrity", labels.get("dilution_integrity") or t(output_language, "稀释可靠性", "Dilution integrity")),
        ("matrix_effect", labels.get("matrix_effect") or t(output_language, "基质效应", "Matrix effect")),
        ("within_run", labels.get("within_batch_accuracy_precision") or t(output_language, "批次内准确度与精密度", "Within-run accuracy and precision")),
        ("stability", labels.get("stability") or t(output_language, "稳定性", "Stability")),
        ("between_run", labels.get("inter_batch_accuracy_precision") or t(output_language, "批间准确度与精密度", "Between-run accuracy and precision")),
    ]
    present: Dict[str, bool] = {key: False for key, _ in ordered}
    for sec in analyte_sections or []:
        flags = _methodology_section_presence(sec.get("batches") or [], sec.get("interbatch_qc"))
        for key in present:
            present[key] = present[key] or bool(flags.get(key))
    values = [label for key, label in ordered if present.get(key)]
    if not values:
        return t(output_language, "未评价", "Not evaluated")
    return ", ".join(values) if normalize_lang(output_language) == "en" else "、".join(values)


def render_methodology_multicompound_report_html(
    *,
    out_html: Path,
    work_dir: Path,
    scheme_xlsx: Path,
    study_parameters_xlsx: Path,
    study: Any,
    analyte_sections: List[Dict[str, Any]],
    output_language: str = "zh",
) -> Path:
    """多待测物方法学：study 级概述 + 按待测物顺序展示各批可用结果（不生成精简报告）。"""
    from ms_agent.methodology.methodology_report_compact import (
        build_methodology_multicompound_analyte_overview_context,
        build_methodology_multicompound_study_overview_context,
    )

    work_dir = work_dir.expanduser().resolve()
    out_html = out_html.expanduser().resolve()
    unit = getattr(study, "concentration_unit", None) or _meth_conc_unit()
    title = t(
        output_language,
        "多待测物方法学验证报告",
        "Multicompound method validation report",
    )
    for sec in analyte_sections:
        prepare_methodology_report_language(sec.get("batches") or [], sec.get("interbatch_qc") or {}, output_language)
        sec["labels"] = build_methodology_report_labels(
            output_language, concentration_unit=sec.get("concentration_unit") or unit
        )
        sec["section_title"] = str(sec.get("analyte_name") or "").strip()
        sec["meth_overview"] = build_methodology_multicompound_analyte_overview_context(
            overview=sec.get("overview") or {},
            analyte_name=str(sec.get("analyte_name") or ""),
            output_language=output_language,
        )
    validation_parameters = _methodology_validation_parameters_from_sections(
        analyte_sections, output_language
    )
    first_overview = (analyte_sections[0].get("overview") if analyte_sections else {}) or {}
    study_overview = build_methodology_multicompound_study_overview_context(
        overview=first_overview,
        study=study,
        validation_parameters=validation_parameters,
        output_language=output_language,
    )
    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("methodology_multicompound_report.html.j2")
    html = tpl.render(
        title=title,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        scheme_xlsx=Path(scheme_xlsx).resolve().as_posix(),
        study_parameters_xlsx=Path(study_parameters_xlsx).resolve().as_posix(),
        concentration_unit=unit,
        study_overview=study_overview,
        analyte_sections=analyte_sections,
        labels=build_methodology_report_labels(output_language, concentration_unit=unit),
        html_lang=html_lang_attr(output_language),
        output_language=output_language,
    )
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html


def render_methodology_report_html(
    *,
    out_html: Path,
    work_dir: Path,
    scheme_xlsx: Path,
    title: str = "LC-MS定量方法学开发报告",
    mod: Optional[Any] = None,
    batches: Optional[List[Dict[str, Any]]] = None,
    interbatch_qc: Optional[Dict[str, Any]] = None,
    llm_evaluation_zh: Optional[str] = None,
    llm_evaluation_error_zh: Optional[str] = None,
    output_language: str = "zh",
) -> Path:
    if mod is None:
        mod = load_methodology_analysis_module()
    if batches is None:
        batches = build_methodology_report_batches(
            work_dir=work_dir, scheme_xlsx=scheme_xlsx, mod=mod, output_language=output_language
        )
    if interbatch_qc is None:
        interbatch_qc = build_interbatch_accuracy_precision_section(
            work_dir=work_dir,
            scheme_xlsx=scheme_xlsx,
            mod=mod,
            batches=batches,
            output_language=output_language,
        )
    # 复用精简报告中已验证的“基本信息概述”组装逻辑，确保两类报告口径一致。
    overview: Dict[str, Any] = {}
    try:
        from ms_agent.methodology.methodology_report_compact import (
            build_methodology_report_overview,
        )

        overview = build_methodology_report_overview(
            batches=batches,
            work_dir=work_dir,
            output_language=output_language,
        )
    except Exception:
        overview = {}
    analyte_display_zh = (
        str((overview or {}).get("analyte_name") or "").strip()
        or t(output_language, "待测物", "Analyte")
    )
    is_display_zh = (
        str((overview or {}).get("is_name") or "").strip()
        or t(output_language, "内标", "IS")
    )
    prepare_methodology_report_language(batches, interbatch_qc, output_language)
    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("methodology_report.html.j2")

    llm_evaluation_html = methodology_llm_markdown_to_html_fragment(llm_evaluation_zh)
    conc_unit = _meth_conc_unit()

    html = tpl.render(
        title=title if title != "LC-MS定量方法学开发报告" else methodology_report_title(output_language),
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        overview=overview,
        analyte_display_zh=analyte_display_zh,
        is_display_zh=is_display_zh,
        batches=batches,
        interbatch_qc=interbatch_qc,
        llm_evaluation_html=llm_evaluation_html,
        llm_evaluation_error_zh=llm_evaluation_error_zh,
        labels=build_methodology_report_labels(
            output_language, concentration_unit=conc_unit
        ),
        concentration_unit=conc_unit,
        html_lang=html_lang_attr(output_language),
        output_language=output_language,
    )
    out_html = out_html.expanduser().resolve()
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html
