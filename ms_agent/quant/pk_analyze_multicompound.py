"""
多物质 PKBatch 药代定量分析：study parameters + 4 列进样方案 + R 提取 result1.csv。

与单物质 ``run_pk_folder_nca`` 对仗；逐待测物循环线性/QC/未知样品回算与药时曲线。
浓度单位与 study parameters 中 ``Concentration_unit`` 一致，不做 ng/mL ↔ μg/mL 换算。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, List, Optional, Tuple

import numpy as np
import pandas as pd

from ms_agent.quant.pk_analyze import (
    _find_pk_result_csv_under_out,
    _parse_subject_id,
    _parse_time_hours,
    _pk_data_root_has_mzml,
    _pk_result_csv_missing_hint,
    _plot_pk_conc_time_figure,
    _require_pk_data_root_under_quant_pk_in,
    evaluate_pk_pre_unknown_acceptance,
    extract_item,
    linear_range,
    process_batch,
    resolve_unknown_pk_ratio_conc,
    run_pk_quan_extract_r_if_needed,
)
from ms_agent.quant.pk_multicompound_flags import (
    PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC,
    pk_multicompound_skipped_qc_acceptance,
)
from ms_agent.quant.pk_multicompound_study import (
    AnalyteSpec,
    MulticompoundStudySpec,
    effective_linear_sample_weight,
    enrich_pk_scheme_for_analyte,
    load_multicompound_study_spec,
    safe_analyte_stem,
)
from ms_agent.quant.pk_report import (
    load_pk_analysis_input_template_map,
    render_pk_multicompound_analyze_report_html,
)
from ms_agent.quant.scheme_read import read_pk_multicompound_injection_scheme_df
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.i18n import linear_range_description_text


def _patch_linear_range_unit(leq: dict[str, Any], *, unit: str, output_language: str) -> dict[str, Any]:
    out = dict(leq)
    try:
        lo = float(out.get("LLOQ"))
        hi = float(out.get("ULOQ"))
        if math.isfinite(lo) and math.isfinite(hi):
            out["linear_range_description_zh"] = linear_range_description_text(
                output_language, lo, hi, concentration_unit=unit
            )
    except (TypeError, ValueError):
        pass
    return out


def _evaluate_pre_unknown_qc_multicompound(
    *,
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    linear_eq: dict[str, Any],
    batch_dir: str,
    notes: list[str],
    output_language: str,
) -> tuple[bool, dict[str, Any]]:
    """双空白 / 零浓度 / L·M·H QC；可由 ``PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC`` 临时关闭。"""
    if not PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC:
        return True, pk_multicompound_skipped_qc_acceptance(output_language=output_language)
    return evaluate_pk_pre_unknown_acceptance(
        scheme_df,
        result_df,
        linear_eq,
        batch_dir,
        notes=notes,
        output_language=output_language,
    )


def _run_analyte_pk_pipeline(
    *,
    analyte: AnalyteSpec,
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    linear_sample_weight: Optional[str],
    concentration_unit: str,
    batch_dir: str,
    figure_dir: Optional[str],
    figure_stem: str,
    output_dir: Path,
    output_language: str,
) -> dict[str, Any]:
    """单待测物：线性 → QC → 未知样品 → 药时曲线。"""
    notes: list[str] = []
    try:
        linear_eq = linear_range(
            scheme_df,
            result_df,
            figure_dir=figure_dir,
            figure_stem=figure_stem,
            verbose=False,
            sample_weight=linear_sample_weight,
            output_language=output_language,
        )
        linear_eq = _patch_linear_range_unit(
            linear_eq, unit=concentration_unit, output_language=output_language
        )
    except ValueError as e:
        return {"ok": False, "error": str(e), "analyte": analyte.name, "notes": notes}

    if not linear_eq.get("M10_pass"):
        notes.append(
            qlog.ql(
                output_language,
                f"待测物 {analyte.name}：校正标样线性未通过 M10，跳过未知样品回算与药时曲线。",
                f"Analyte {analyte.name}: calibration M10 not met; "
                f"skipping unknown-sample back-calculation and concentration–time curve.",
            )
        )
        qc_ok_fb, qc_detail_fb = _evaluate_pre_unknown_qc_multicompound(
            scheme_df=scheme_df,
            result_df=result_df,
            linear_eq=linear_eq,
            batch_dir=batch_dir,
            notes=notes,
            output_language=output_language,
        )
        return {
            "ok": True,
            "analyte": analyte.name,
            "analyte_index": analyte.index,
            "linear_range": linear_eq,
            "qc_acceptance": qc_detail_fb,
            "qc_lmh_pass": bool(qc_ok_fb),
            "pk_prep": None,
            "pk_curve_has_points": False,
            "conc_time_figure_path": None,
            "notes": notes,
        }

    qc_ok, qc_detail = _evaluate_pre_unknown_qc_multicompound(
        scheme_df=scheme_df,
        result_df=result_df,
        linear_eq=linear_eq,
        batch_dir=batch_dir,
        notes=notes,
        output_language=output_language,
    )
    if not qc_ok:
        qmsg = qc_detail.get("error_zh") or qlog.pk_qc_default_fail(output_language)
        notes.append(qlog.pk_pre_qc_fail_continue(output_language, qmsg))

    n_res = len(result_df)
    unk = scheme_df[scheme_df["样品类型"] == "未知样品"].copy()
    keep_idx = []
    for idx, srow in unk.iterrows():
        try:
            inj = int(srow["进样顺序"])
        except (TypeError, ValueError):
            continue
        if 1 <= inj <= n_res:
            keep_idx.append(idx)
    scheme_unknown_ok = unk.loc[keep_idx] if keep_idx else unk.iloc[0:0]

    unknown_df = extract_item(
        scheme_unknown_ok,
        result_df,
        "未知样品",
        linear_eq,
        match_type="Exact",
        batch_dir=batch_dir,
        collect_figures=True,
    )

    def _unknown_figure_path(series: pd.Series, col: str) -> Optional[str]:
        if col not in series.index:
            return None
        v = series[col]
        if v is None or pd.isna(v):
            return None
        s = str(v).strip()
        return s or None

    per_rows: list[dict[str, Any]] = []
    neg_conc_clamped_injections: list[int] = []
    for _, row in unknown_df.iterrows():
        inj = int(row["injection_orders"])
        resolved = resolve_unknown_pk_ratio_conc(row)
        if resolved is None:
            continue
        ratio, conc, conc_flag, neg_clamped = resolved
        if neg_clamped:
            neg_conc_clamped_injections.append(inj)

        srow = pd.Series(
            {
                "样品类型": row["items"],
                "ICH M10要求与说明": row["detail"],
                "进样顺序": inj,
            }
        )
        t_h, _ = _parse_time_hours(srow, output_language)
        sub = _parse_subject_id(srow)
        if sub is None or t_h is None:
            continue
        per_rows.append(
            {
                "analyte": analyte.name,
                "analyte_index": analyte.index,
                "injection_order": inj,
                "subject": sub,
                "time_h": float(t_h),
                "conc": float(conc),
                "concentration_unit": concentration_unit,
                "response": float(ratio),
                "conc_flag": conc_flag,
                "figure_AC": _unknown_figure_path(row, "figure_AC"),
                "figure_IS": _unknown_figure_path(row, "figure_IS"),
            }
        )

    conc_neg_orders: list[int] = []
    conc_neg_clamped_notice_zh = ""
    if neg_conc_clamped_injections:
        conc_neg_orders = sorted({int(x) for x in neg_conc_clamped_injections})
        orders_str = ", ".join(str(x) for x in conc_neg_orders)
        conc_neg_clamped_notice_zh = qlog.conc_clamped_notice(output_language, "", orders_str)

    prep = pd.DataFrame(per_rows)
    stem = safe_analyte_stem(analyte.name)
    curve_path: Optional[Path] = None
    fig_out = output_dir / "Figures"
    fig_out.mkdir(parents=True, exist_ok=True)
    if per_rows:
        curve_path = fig_out / f"pk_conc_time_{stem}.png"
        plot_prep = prep.rename(columns={"conc": "conc_ug_ml"})
        _plot_pk_conc_time_figure(
            plot_prep,
            curve_path,
            title=f"{analyte.name} — concentration–time (mean + SD)",
            concentration_unit=concentration_unit,
        )
        prep.to_csv(
            output_dir / f"pk_curve_data_{stem}.csv",
            index=False,
            encoding="utf-8-sig",
        )

    return {
        "ok": True,
        "analyte": analyte.name,
        "analyte_index": analyte.index,
        "linear_range": linear_eq,
        "qc_acceptance": qc_detail,
        "qc_lmh_pass": bool(qc_ok),
        "pk_prep": prep if per_rows else None,
        "pk_curve_has_points": bool(per_rows),
        "conc_negative_clamped_injection_orders": conc_neg_orders,
        "conc_negative_clamped_notice_zh": conc_neg_clamped_notice_zh,
        "conc_time_figure_path": str(curve_path) if curve_path else None,
        "notes": notes,
    }


def run_pk_multicompound_folder(
    *,
    data_root: Path,
    out_dir: Path,
    scheme_xlsx: Path,
    study_parameters_xlsx: Path,
    extract_script: Optional[Path] = None,
    rscript_exe: Optional[str] = None,
    output_language: str = "zh",
) -> Tuple[bool, List[str]]:
    """多物质 PK 固定管线：R 提取 → 逐待测物线性/QC/药时曲线 → 统一 HTML 报告。"""
    notes: List[str] = []
    lab = qlog.pk_lab(output_language)
    data_root = data_root.resolve()
    if not data_root.is_dir():
        return False, [qlog.pk_data_dir_missing(output_language, data_root.as_posix())]

    bad_in = _require_pk_data_root_under_quant_pk_in(data_root, output_language)
    if bad_in:
        return False, [bad_in]

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    sx = Path(scheme_xlsx).expanduser().resolve()
    if not sx.is_file():
        return False, [qlog.pk_scheme_not_found(output_language, sx.as_posix())]

    sp = Path(study_parameters_xlsx).expanduser().resolve()
    if not sp.is_file():
        return False, [
            qlog.ql(
                output_language,
                f"多物质 study parameters 不存在：{sp.as_posix()}",
                f"Multicompound study parameters not found: {sp.as_posix()}",
            )
        ]

    try:
        study = load_multicompound_study_spec(sp)
        study_tpl = load_pk_analysis_input_template_map(sp)
    except Exception as e:
        return False, [
            qlog.ql(
                output_language,
                f"无法解析 study parameters：{e}",
                f"Failed to parse study parameters: {e}",
            )
        ]

    unit = study.concentration_unit
    base_scheme, scheme_err = read_pk_multicompound_injection_scheme_df(
        sx, output_language=output_language
    )
    if scheme_err:
        return False, [scheme_err]

    if not _pk_data_root_has_mzml(data_root):
        return False, [
            qlog.pk_mzml_required(output_language, data_root.as_posix()),
            qlog.pk_mzml_hint(output_language),
        ]

    r_out = out_dir / "PKBatch_result"
    ok_r, notes = run_pk_quan_extract_r_if_needed(
        data_root=data_root,
        r_out=r_out,
        extract_script=extract_script,
        rscript_exe=rscript_exe,
        output_language=output_language,
        lab=lab,
        notes=notes,
    )
    if not ok_r:
        return False, notes

    br = _find_pk_result_csv_under_out(out_dir)
    if br is None:
        hint = _pk_result_csv_missing_hint(out_dir, output_language)
        err = [
            qlog.pk_result_csv_missing(output_language, lab, out_dir.as_posix()),
            qlog.pk_result_csv_hint(output_language),
        ]
        if hint:
            err.append(hint)
        return False, notes + err

    notes.append(
        qlog.ql(
            output_language,
            f"多物质 PK：study={sp.name}，单位={unit}，scheme={sx.name}，待测物 {len(study.analytes)} 个，result={br.name}",
            f"Multicompound PK: study={sp.name}, unit={unit}, scheme={sx.name}, "
            f"{len(study.analytes)} analytes, result={br.name}",
        )
    )

    batch_dir = str(br.parent.resolve())
    fig_dir = out_dir / "Figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    analyte_results: list[dict[str, Any]] = []
    combined_curve_rows: list[pd.DataFrame] = []
    all_ok = True

    for analyte in study.analytes:
        scheme_df = enrich_pk_scheme_for_analyte(base_scheme, analyte)
        result_df = process_batch(
            br,
            analyte.precursor_mz,
            analyte.product_mz,
            analyte.is_precursor_mz,
            analyte.is_product_mz,
        )
        result_df["Ratio"] = np.where(
            result_df["PeakArea_IS"] > 0,
            result_df["PeakArea_AC"] / result_df["PeakArea_IS"],
            np.nan,
        )
        stem = safe_analyte_stem(analyte.name)
        lsw = effective_linear_sample_weight(analyte, study)
        res = _run_analyte_pk_pipeline(
            analyte=analyte,
            scheme_df=scheme_df,
            result_df=result_df,
            linear_sample_weight=lsw,
            concentration_unit=unit,
            batch_dir=batch_dir,
            figure_dir=str(fig_dir),
            figure_stem=f"PKBatch_linear_{stem}",
            output_dir=out_dir,
            output_language=output_language,
        )
        res["linear_sample_weight"] = lsw
        if not res.get("ok"):
            all_ok = False
            notes.append(
                qlog.ql(
                    output_language,
                    f"待测物 {analyte.name} 失败：{res.get('error', res)}",
                    f"Analyte {analyte.name} failed: {res.get('error', res)}",
                )
            )
            continue
        for n in res.get("notes") or []:
            if n:
                notes.append(n)
        analyte_results.append(res)
        prep = res.get("pk_prep")
        if prep is not None and len(prep) > 0:
            combined_curve_rows.append(prep)

    if combined_curve_rows:
        combined = pd.concat(combined_curve_rows, ignore_index=True)
        cpath = out_dir / "pk_multicompound_curve_data.csv"
        combined.to_csv(cpath, index=False, encoding="utf-8-sig")
        notes.append(
            qlog.ql(
                output_language,
                f"已写入合并药时数据（{unit}）：{cpath.as_posix()}",
                f"Combined concentration–time table written ({unit}): {cpath.as_posix()}",
            )
        )

    try:
        rp = render_pk_multicompound_analyze_report_html(
            out_dir=out_dir,
            scheme_xlsx=sx,
            study_parameters_xlsx=sp,
            result_csv=br,
            study=study,
            study_tpl=study_tpl,
            analyte_results=analyte_results,
            output_language=output_language,
        )
        notes.append(qlog.pk_html_report(output_language, lab, rp.as_posix()))
    except Exception as e:
        notes.append(qlog.pk_html_report_failed(output_language, lab, str(e)))

    if not analyte_results:
        return False, notes + [
            qlog.ql(
                output_language,
                "多物质 PK：无待测物分析成功。",
                "Multicompound PK: no analyte completed successfully.",
            )
        ]
    return all_ok, notes
