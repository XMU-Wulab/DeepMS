"""
ISR（ISRBatch）HTML 报告：与 ``pk_report`` 版式一致，复用同一 Jinja 模板的数据结构，
通过将 ``isr_*`` 结果字段映射为 ``build_pk_analyze_report_context`` 所需键完成渲染。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ms_agent.quant.pk_report import (
    _fmt_conc_2dp,
    _json_safe,
    _rel_path_for_report,
    build_pk_analyze_report_context,
    build_pk_overview_context,
)
from ms_agent.utils.i18n import (
    criteria_isr_chromatographic_reanalysis,
    isr_report_title,
    normalize_lang,
    post_linear_analysis_label,
    qc_summary_scope_label,
    sample_type_label,
    t,
)


def _format_isr_conc_cell(v: Any, *, conc_flag: Optional[str] = None, output_language: str = "zh") -> str:
    from ms_agent.utils import quant_log as qlog

    return qlog.format_measured_conc_display(output_language, v, "μg/mL", conc_flag)


def _format_isr_percent_bias_cell(v: Any) -> str:
    if v is None:
        return "—"
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(fv):
        return "—"
    return f"{fv:.2f}"


def _format_orig_injection_cell(v: Any) -> str:
    if v is None:
        return "—"
    try:
        fv = float(v)
        if math.isfinite(fv):
            if abs(fv - round(fv)) < 1e-9:
                return str(int(round(fv)))
            return f"{fv:.4g}"
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return s if s else "—"


def _format_subject_cell(v: Any) -> str:
    if v is None:
        return "—"
    s = str(v).strip()
    return s if s else "—"


def _format_isr_time_h_cell(v: Any) -> str:
    if v is None:
        return "—"
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(fv):
        return "—"
    return f"{fv:.4g}"


def _build_isr_reanalysis_m10_block(
    isr_sample_acceptance: Optional[dict[str, Any]],
    *,
    report_work_dir: Path,
    output_language: str = "zh",
) -> dict[str, Any]:
    """第五节「ISR分析」：M10 接受标准 → 徽章+摘要 → 逐针表。"""
    req = criteria_isr_chromatographic_reanalysis(output_language)
    if not isinstance(isr_sample_acceptance, dict):
        return {
            "requirement_zh": req,
            "overall_pass": None,
            "summary_zh": t(
                output_language,
                "线性未通过或未进行 ISR 样品回算，未评估 M10 再分析接受标准。",
                "Linearity failed or ISR samples were not back-calculated; "
                "M10 reanalysis criteria were not evaluated.",
            ),
            "injection_rows": [],
        }

    wd = report_work_dir.expanduser().resolve()

    n_scored = int(isr_sample_acceptance.get("n_scored_injections") or 0)
    n_pass = int(isr_sample_acceptance.get("n_pass") or 0)
    raw_batch = isr_sample_acceptance.get("batch_pass_two_thirds_rule")
    batch_ok: Optional[bool]
    if raw_batch is None:
        batch_ok = None
    else:
        batch_ok = bool(raw_batch)

    if n_scored <= 0:
        summary_zh = t(
            output_language,
            "无有效可评分的 ISR 针次（须同时具有原始测得值与再测测定浓度，且再测测定与原始浓度之和不为 0），"
            "未评估批次是否满足至少 2/3 在 ±20% 内。",
            "No scorable ISR injections (original and retest concentrations required, sum ≠ 0); "
            "batch 2/3 within ±20% rule was not evaluated.",
        )
        overall_pass: Optional[bool] = None
    else:
        ratio_pct = 100.0 * float(n_pass) / float(n_scored)
        summary_zh = t(
            output_language,
            f"ISR 样品共 {n_scored} 针，其中 {n_pass} 针百分偏差在±20%范围内（占比{ratio_pct:.1f}%），",
            f"{n_scored} ISR injection(s) scored; {n_pass} within ±20% bias ({ratio_pct:.1f}%); ",
        )
        if batch_ok is True:
            summary_zh += t(output_language, "满足M10要求。", "Meets M10 criteria.")
        elif batch_ok is False:
            summary_zh += t(output_language, "未达到M10要求。", "Does not meet M10 criteria.")
        else:
            summary_zh += t(
                output_language,
                "批次是否满足M10未判定。",
                "Batch M10 compliance was not determined.",
            )
        overall_pass = batch_ok

    from ms_agent.methodology.methodology_report import _format_table_resp_back

    rows: list[dict[str, Any]] = []
    for r in isr_sample_acceptance.get("per_injection") or []:
        inj = r.get("injection_order")
        rows.append(
            {
                "type_zh": sample_type_label(output_language, "ISR样品"),
                "injection_order": inj if inj is not None else "—",
                "orig_injection_order_str": _format_orig_injection_cell(r.get("injection_order_original")),
                "orig_subject_str": _format_subject_cell(r.get("subject")),
                "orig_time_h_str": _format_isr_time_h_cell(r.get("time_h")),
                "original_str": _format_isr_conc_cell(r.get("conc_ug_ml_original")),
                "response_str": _format_table_resp_back(r.get("response")),
                "back_str": _format_isr_conc_cell(
                    r.get("conc_ug_ml_retest_back_calculated"),
                    conc_flag=r.get("conc_flag"),
                    output_language=output_language,
                ),
                "percent_bias_str": _format_isr_percent_bias_cell(r.get("percent_bias")),
                "pass_le_20": r.get("pass_abs_le_20pct"),
                "figure_AC_rel": _rel_path_for_report(r.get("figure_AC"), wd),
                "figure_IS_rel": _rel_path_for_report(r.get("figure_IS"), wd),
            }
        )

    return {
        "requirement_zh": req,
        "overall_pass": overall_pass,
        "summary_zh": summary_zh,
        "injection_rows": rows,
    }


def _pipeline_result_for_pk_template(pipeline_result: dict[str, Any]) -> dict[str, Any]:
    out = dict(pipeline_result)
    prep = out.get("isr_prep")
    if prep is not None:
        out["pk_prep"] = prep
    return out


def build_isr_analyze_report_context(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    result_csv: Path,
    pipeline_result: dict[str, Any],
    output_language: str = "zh",
) -> dict[str, Any]:
    post_label = post_linear_analysis_label(output_language, "isr")
    qc_scope = qc_summary_scope_label(output_language, "isr")
    ctx = build_pk_analyze_report_context(
        work_dir=work_dir,
        scheme_xlsx=scheme_xlsx,
        result_csv=result_csv,
        pipeline_result=_pipeline_result_for_pk_template(pipeline_result),
        post_linear_analysis_zh=post_label,
        qc_summary_scope_zh=qc_scope,
        output_language=output_language,
        report_kind="isr",
    )
    ctx["title"] = isr_report_title(output_language)
    isr_overview = build_pk_overview_context(
        scheme_xlsx=scheme_xlsx,
        pipeline_result=_pipeline_result_for_pk_template(pipeline_result),
        post_linear_analysis_zh=post_label,
        output_language=output_language,
        report_kind="isr",
    )
    ctx["pk_overview"] = isr_overview
    ctx["analyte_display_zh"] = str(
        isr_overview.get("analyte_name") or t(output_language, "待测物", "Analyte")
    )
    ctx["is_display_zh"] = str(isr_overview.get("is_name") or t(output_language, "内标", "IS"))
    isr_sample_label = sample_type_label(output_language, "ISR样品")
    for row in ctx.get("pk_unknown_table_rows") or []:
        if isinstance(row, dict) and row.get("type_zh") in ("药代样品", "PK sample", "ISR 样品"):
            row["type_zh"] = isr_sample_label
    acc = pipeline_result.get("isr_sample_acceptance")
    if isinstance(acc, dict):
        ctx["isr_sample_acceptance"] = _json_safe(acc)
    else:
        ctx["isr_sample_acceptance"] = None
    ctx["isr_html_report"] = True
    ctx["isr_reanalysis_m10"] = _json_safe(
        _build_isr_reanalysis_m10_block(
            acc if isinstance(acc, dict) else None,
            report_work_dir=work_dir,
            output_language=output_language,
        )
    )
    return ctx


def render_isr_analyze_report_html(
    *,
    out_dir: Path,
    scheme_xlsx: Path,
    result_csv: Path,
    pipeline_result: dict[str, Any],
    out_html: Optional[Path] = None,
    title: Optional[str] = None,
    output_language: str = "zh",
) -> Path:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_html = (out_html or (out_dir / "isr_analyze_report.html")).expanduser().resolve()

    ctx = build_isr_analyze_report_context(
        work_dir=out_dir,
        scheme_xlsx=scheme_xlsx,
        result_csv=result_csv,
        pipeline_result=pipeline_result,
        output_language=output_language,
    )
    if title:
        ctx["title"] = title
    elif normalize_lang(output_language) == "en":
        ctx["title"] = isr_report_title(output_language)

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
