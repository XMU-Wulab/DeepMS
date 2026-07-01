"""
多待测物方法学 plan_analyze：study 参数 + 无浓度列进样方案 + 共享 Batch*_result/result1.csv。

逐待测物 enrichment 浓度、独立 MRM 与报告节；有哪些 Batch/指标就展示哪些。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ms_agent.methodology.methodology_multicompound_study import (
    METHODOLOGY_SCHEME_MULTICOMPOUND,
    AnalyteSpec,
    MulticompoundStudySpec,
    effective_linear_sample_weight,
    enrich_methodology_scheme_for_analyte,
    load_methodology_multicompound_study_spec,
    safe_analyte_stem,
)
from ms_agent.methodology.methodology_report import (
    build_interbatch_accuracy_precision_section,
    build_methodology_report_batches,
    build_methodology_validation_summary,
    load_methodology_analysis_module,
    render_methodology_multicompound_report_html,
)
from ms_agent.methodology.methodology_report_compact import build_methodology_report_overview
from ms_agent.methodology.methodology_scheme import discover_batch_sheet_names, read_batch_scheme_loose
from ms_agent.methodology.mrm_ion_pairs import mrm_quartet_from_analyte_spec
from ms_agent.quant.pk_report import load_pk_analysis_input_template_map
from ms_agent.utils import quant_log as qlog


def resolve_methodology_multicompound_scheme_xlsx(
    search_dirs: List[Path],
) -> Optional[Path]:
    for plan_dir in search_dirs:
        p = (plan_dir / METHODOLOGY_SCHEME_MULTICOMPOUND).resolve()
        if p.is_file():
            return p
    return None


def _load_base_batch_schemes(scheme_xlsx: Path) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for sheet in discover_batch_sheet_names(scheme_xlsx):
        try:
            df = read_batch_scheme_loose(scheme_xlsx, sheet)
        except Exception:
            continue
        if df is not None and not df.empty:
            out[sheet] = df
    return out


def _analyte_symbol_map_patch(analyte: AnalyteSpec) -> dict[str, dict[str, str]]:
    def _rec(value: str) -> dict[str, str]:
        return {"example_value": value}

    def _conc(v: float) -> str:
        return f"{v:g}"

    pre_ac = str(analyte.precursor_mz)
    prod_ac = str(analyte.product_mz)
    pre_is = str(analyte.is_precursor_mz)
    prod_is = str(analyte.is_product_mz)
    idx = analyte.index
    lloq = (
        float(min(analyte.cal_concentrations))
        if analyte.cal_concentrations
        else float("nan")
    )
    patch = {
        "Analyte": _rec(analyte.name),
        "待测物": _rec(analyte.name),
        "IS": _rec(analyte.is_name),
        "内标物": _rec(analyte.is_name),
        "Precursor_AC": _rec(pre_ac),
        "待测物母离子m/z": _rec(pre_ac),
        "Product_AC": _rec(prod_ac),
        "待测物子离子m/z": _rec(prod_ac),
        "Precursor_IS": _rec(pre_is),
        "内标物母离子m/z": _rec(pre_is),
        "Product_IS": _rec(prod_is),
        "内标物子离子m/z": _rec(prod_is),
        "LQC": _rec(_conc(analyte.lqc_conc)),
        "MQC": _rec(_conc(analyte.mqc_conc)),
        "HQC": _rec(_conc(analyte.hqc_conc)),
        f"LQC_AC{idx}": _rec(_conc(analyte.lqc_conc)),
        f"MQC_AC{idx}": _rec(_conc(analyte.mqc_conc)),
        f"HQC_AC{idx}": _rec(_conc(analyte.hqc_conc)),
    }
    if lloq == lloq:
        patch["LLOQ"] = _rec(_conc(lloq))
        patch[f"LLQC_AC{idx}"] = _rec(_conc(lloq))
    return patch


def _build_analyte_section(
    *,
    analyte: AnalyteSpec,
    study: MulticompoundStudySpec,
    study_tpl: dict[str, str],
    base_schemes: Dict[str, Any],
    work_dir: Path,
    scheme_xlsx: Path,
    mod: Any,
    output_language: str,
) -> Dict[str, Any]:
    enriched = {
        sheet: enrich_methodology_scheme_for_analyte(df, analyte, study_tpl=study_tpl)
        for sheet, df in base_schemes.items()
    }
    stem = safe_analyte_stem(analyte.name)
    mrm = mrm_quartet_from_analyte_spec(analyte)
    unit = study.concentration_unit
    batches = build_methodology_report_batches(
        work_dir=work_dir,
        scheme_xlsx=scheme_xlsx,
        mod=mod,
        output_language=output_language,
        mrm_quartet=mrm,
        concentration_unit=unit,
        batch_scheme_dfs=enriched,
        analyte_display=analyte.name,
        is_display=analyte.is_name,
        figure_stem_suffix=stem,
    )
    interbatch = build_interbatch_accuracy_precision_section(
        work_dir=work_dir,
        scheme_xlsx=scheme_xlsx,
        mod=mod,
        batches=batches,
        output_language=output_language,
        mrm_quartet=mrm,
        batch_scheme_dfs=enriched,
    )
    overview = build_methodology_report_overview(
        batches=batches,
        work_dir=work_dir,
        output_language=output_language,
        analyte_raw=analyte.name,
        is_raw=analyte.is_name,
        symbol_map_override=_analyte_symbol_map_patch(analyte),
    )
    validation_summary = build_methodology_validation_summary(
        batches,
        interbatch,
        output_language=output_language,
    )
    return {
        "analyte_name": analyte.name,
        "is_name": analyte.is_name,
        "analyte_index": analyte.index,
        "linear_sample_weight": effective_linear_sample_weight(analyte, study),
        "concentration_unit": unit,
        "overview": overview,
        "validation_summary": validation_summary,
        "batches": batches,
        "interbatch_qc": interbatch,
        "batch_sheets_present": list(enriched.keys()),
    }


def run_methodology_multicompound_analysis(
    *,
    work_dir: Path,
    scheme_xlsx: Path,
    study_parameters_xlsx: Path,
    output_language: str = "en",
) -> Tuple[bool, List[str], Optional[Path]]:
    """多待测物方法学分析 + 合并 HTML 报告（无精简报告）。"""
    notes: List[str] = []
    work_dir = work_dir.expanduser().resolve()
    scheme_xlsx = scheme_xlsx.expanduser().resolve()
    study_path = study_parameters_xlsx.expanduser().resolve()

    try:
        study = load_methodology_multicompound_study_spec(study_path)
        study_tpl = load_pk_analysis_input_template_map(study_path)
    except Exception as e:
        return False, [
            qlog.ql(
                output_language,
                f"无法解析多待测物 study parameters：{e}",
                f"Failed to parse multicompound study parameters: {e}",
            )
        ], None

    base_schemes = _load_base_batch_schemes(scheme_xlsx)
    if not base_schemes:
        return False, [
            qlog.ql(
                output_language,
                "上样方案中无有效 Batch 工作表（需含进样顺序与样品类型）。",
                "No usable Batch worksheets in the injection scheme.",
            )
        ], None

    mod = load_methodology_analysis_module()
    sections: List[Dict[str, Any]] = []
    for analyte in study.analytes:
        try:
            sec = _build_analyte_section(
                analyte=analyte,
                study=study,
                study_tpl=study_tpl,
                base_schemes=base_schemes,
                work_dir=work_dir,
                scheme_xlsx=scheme_xlsx,
                mod=mod,
                output_language=output_language,
            )
            sections.append(sec)
        except Exception as e:
            notes.append(
                qlog.ql(
                    output_language,
                    f"待测物 {analyte.name} 分析失败：{e}",
                    f"Analyte {analyte.name} analysis failed: {e}",
                )
            )

    if not sections:
        return False, notes + [
            qlog.ql(
                output_language,
                "无待测物成功完成分析。",
                "No analyte completed analysis successfully.",
            )
        ], None

    out_html = work_dir / "methodology_multicompound_report.html"
    try:
        render_methodology_multicompound_report_html(
            out_html=out_html,
            work_dir=work_dir,
            scheme_xlsx=scheme_xlsx,
            study_parameters_xlsx=study_path,
            study=study,
            analyte_sections=sections,
            output_language=output_language,
        )
    except Exception as e:
        return False, notes + [
            qlog.ql(
                output_language,
                f"生成多待测物报告失败：{e}",
                f"Failed to render multicompound report: {e}",
            )
        ], None

    return True, notes, out_html
