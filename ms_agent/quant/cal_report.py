"""标曲/回算 HTML 报告（多待测物）。"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ms_agent.quant.cal_study import CalAnalyteSpec, CalStudySpec
from ms_agent.quant.pk_report import (
    _build_pk_calibration_block_from_linear_range,
    _fmt_conc_with_unit_2dp,
    _fmt_linear_span_with_unit,
    _ion_pair_rows_consistent_mz_decimals,
    _rel_path_for_report,
)
from ms_agent.utils.i18n import (
    build_pk_analyze_report_labels,
    html_lang_attr,
    normalize_lang,
    t,
)


def _build_cal_unknown_display_rows(
    records: list[dict[str, Any]],
    work_dir: Path,
    output_language: str = "zh",
    *,
    concentration_unit: str = "ng/mL",
) -> list[dict[str, Any]]:
    from ms_agent.methodology.methodology_report import _format_table_resp_back

    work_dir = work_dir.resolve()
    out: list[dict[str, Any]] = []
    for r in records:
        label = str(r.get("sample_label") or "").strip()
        if not label:
            label = t(output_language, "未知样品", "Unknown sample")
        out.append(
            {
                "type_zh": label,
                "injection_order": r.get("injection_order"),
                "response_str": _format_table_resp_back(r.get("response")),
                "conc_str": _fmt_conc_with_unit_2dp(
                    r.get("conc"),
                    concentration_unit,
                ),
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), work_dir),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), work_dir),
            }
        )
    return out


def build_cal_analyte_overview_context(
    *,
    analyte: CalAnalyteSpec,
    study: CalStudySpec,
    pipeline_result: dict[str, Any],
    output_language: str = "zh",
) -> dict[str, Any]:
    unit = study.concentration_unit
    leq = pipeline_result.get("linear_range") or {}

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

    cal_span = "—"
    if analyte.cal_concentrations:
        lo_c = min(analyte.cal_concentrations)
        hi_c = max(analyte.cal_concentrations)
        cal_span = _fmt_linear_span_with_unit(lo_c, hi_c, unit)

    analyte_rows = [
        row(t(output_language, "待测物", "Analyte"), analyte.name),
        row(t(output_language, "待测物母子离子对", "Analyte MRM transition"), a_pair),
        row(t(output_language, "内标物", "Internal standard"), analyte.is_name),
        row(t(output_language, "内标物母子离子对", "IS MRM transition"), i_pair),
        row(t(output_language, "校正浓度范围", "Calibration concentration range"), cal_span),
        row(t(output_language, "回归方程", "Regression equation"), reg_line),
        row(t(output_language, "权重系数", "Weighting"), weight_zh),
        row(t(output_language, "线性范围（LLOQ–ULOQ）", "Linear range (LLOQ–ULOQ)"), linear_span),
        row(t(output_language, "最低定量限（LLOQ）", "LLOQ"), _fmt_conc_with_unit_2dp(leq.get("LLOQ"), unit)),
    ]
    return {
        "h2_title": t(output_language, f"{analyte.name} — 测定概述", f"{analyte.name} — assay overview"),
        "analyte_name": analyte.name,
        "is_name": analyte.is_name,
        "analyte_rows": analyte_rows,
    }


def build_cal_analyte_section_context(
    *,
    work_dir: Path,
    pipeline_result: dict[str, Any],
    analyte: CalAnalyteSpec,
    study: CalStudySpec,
    output_language: str = "zh",
) -> dict[str, Any]:
    from ms_agent.utils.i18n import linear_range_description_text

    unit = study.concentration_unit
    leq = dict(pipeline_result.get("linear_range") or {})
    try:
        lo = float(leq.get("LLOQ"))
        hi = float(leq.get("ULOQ"))
        if math.isfinite(lo) and math.isfinite(hi):
            leq["linear_range_description_zh"] = linear_range_description_text(
                output_language, lo, hi, concentration_unit=unit
            )
    except (TypeError, ValueError):
        pass

    lin_rel = None
    lin_path_str = leq.get("linear_calibration_figure_path")
    if lin_path_str:
        cand = work_dir / str(lin_path_str).replace("\\", "/")
        if cand.is_file():
            lin_rel = _rel_path_for_report(cand, work_dir)

    post_label = t(output_language, "未知样品回算", "unknown-sample back-calculation")
    pk_calib = _build_pk_calibration_block_from_linear_range(
        leq,
        lin_rel,
        post_linear_analysis_zh=post_label,
        output_language=output_language,
        concentration_unit=unit,
    )

    unknown_rows: list[dict[str, Any]] = []
    prep = pipeline_result.get("unknown_prep")
    if prep is not None and hasattr(prep, "to_dict"):
        raw = prep.to_dict(orient="records")
        unknown_rows = _build_cal_unknown_display_rows(
            raw, work_dir, output_language, concentration_unit=unit
        )

    return {
        "section_title": t(
            output_language,
            f"{analyte.name} — 标曲与回算",
            f"{analyte.name} — calibration & back-calculation",
        ),
        "analyte_overview": build_cal_analyte_overview_context(
            analyte=analyte,
            study=study,
            pipeline_result=pipeline_result,
            output_language=output_language,
        ),
        "analyte_display_zh": analyte.name,
        "is_display_zh": analyte.is_name,
        "concentration_unit": unit,
        "pk_calib": pk_calib,
        "unknown_table_rows": unknown_rows,
        "unknown_has_points": bool(unknown_rows),
        "labels": build_pk_analyze_report_labels(output_language, concentration_unit=unit),
        "html_lang": html_lang_attr(output_language),
    }


def build_cal_study_overview_context(
    *,
    study: CalStudySpec,
    output_language: str = "zh",
) -> dict[str, Any]:
    names = "、".join(a.name for a in study.analytes)
    if normalize_lang(output_language) == "en":
        names = ", ".join(a.name for a in study.analytes)
    return {
        "h2_title": t(output_language, "批次概述", "Batch overview"),
        "shared_rows": [
            {
                "label": t(output_language, "待测物数量", "Number of analytes"),
                "value": str(len(study.analytes)),
            },
            {
                "label": t(output_language, "待测物列表", "Analytes"),
                "value": names,
            },
            {
                "label": t(output_language, "浓度单位", "Concentration unit"),
                "value": study.concentration_unit,
            },
            {
                "label": t(output_language, "内标策略", "IS strategy"),
                "value": t(
                    output_language,
                    "各待测物独立内标（见各节概述）",
                    "Per-analyte internal standard (see each section)",
                ),
            },
        ],
    }


def render_cal_multicompound_analyze_report_html(
    *,
    out_dir: Path,
    scheme_xlsx: Path,
    parameters_xlsx: Path,
    result_csv: Path,
    study: CalStudySpec,
    analyte_results: list[dict[str, Any]],
    out_html: Optional[Path] = None,
    output_language: str = "zh",
) -> Path:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_html = (out_html or (out_dir / "cal_analyze_report.html")).expanduser().resolve()

    analyte_by_name = {a.name: a for a in study.analytes}
    sections: list[dict[str, Any]] = []
    for res in analyte_results:
        name = str(res.get("analyte") or "")
        analyte = analyte_by_name.get(name)
        if analyte is None:
            continue
        sections.append(
            build_cal_analyte_section_context(
                work_dir=out_dir,
                pipeline_result=res,
                analyte=analyte,
                study=study,
                output_language=output_language,
            )
        )

    title = t(
        output_language,
        "标曲定量分析报告",
        "Calibration quantification report",
    )
    ctx = {
        "title": title,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scheme_xlsx": scheme_xlsx.resolve().as_posix(),
        "result_csv": result_csv.resolve().as_posix(),
        "parameters_xlsx": Path(parameters_xlsx).resolve().as_posix(),
        "concentration_unit": study.concentration_unit,
        "study_overview": build_cal_study_overview_context(
            study=study, output_language=output_language
        ),
        "analyte_sections": sections,
        "labels": build_pk_analyze_report_labels(
            output_language, concentration_unit=study.concentration_unit
        ),
        "html_lang": html_lang_attr(output_language),
        "scheme_path_label": t(output_language, "进样方案", "Injection scheme"),
        "result_path_label": t(output_language, "定量结果", "Quant result"),
        "parameters_path_label": t(output_language, "标曲参数表", "Cal parameters"),
    }

    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("cal_multicompound_analyze_report.html.j2")
    html = tpl.render(**ctx)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html
