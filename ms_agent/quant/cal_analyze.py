"""
多待测物标曲定量：CalBatch + 进样方案 + Cal_parameters → R 提峰 → 标曲 → 未知样品回算。

不做药代药时曲线、ISR 或 LQC/MQC/HQC 接受度评价。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Tuple

import numpy as np
import pandas as pd

from ms_agent.quant.cal_report import render_cal_multicompound_analyze_report_html
from ms_agent.quant.cal_study import (
    CalAnalyteSpec,
    effective_cal_linear_sample_weight,
    enrich_cal_scheme_for_analyte,
    load_cal_study_spec,
)
from ms_agent.quant.pk_analyze import (
    _find_pk_result_csv_under_out,
    _pk_data_root_has_mzml,
    _pk_result_csv_missing_hint,
    _require_data_root_under_allowed_parent,
    extract_item,
    linear_range,
    process_batch,
    run_pk_quan_extract_r_if_needed,
)
from ms_agent.quant.pk_analyze_multicompound import (
    _patch_linear_range_unit,
    safe_analyte_stem,
)
from ms_agent.quant.scheme_read import read_pk_multicompound_injection_scheme_df
from ms_agent.utils import quant_log as qlog


def _require_cal_data_root_under_quant_cal_in(data_root: Path, output_language: str = "zh") -> Optional[str]:
    from ms_agent.paths import dir_quant_cal_result_in

    return _require_data_root_under_allowed_parent(
        data_root,
        allowed_parent=dir_quant_cal_result_in(),
        label_zh=qlog.ql(output_language, "标曲", "Calibration"),
        candidates_name_zh="input_data/quant_data/cal/data",
        output_language=output_language,
    )


def _find_cal_result_csv_under_out(out_dir: Path) -> Optional[Path]:
    """优先 ``CalBatch_result/``，否则回退 PK 管线同款查找逻辑。"""
    for name in ("result1.csv", "result.csv"):
        p = out_dir / "CalBatch_result" / name
        if p.is_file():
            return p
    return _find_pk_result_csv_under_out(out_dir)


def _run_analyte_cal_pipeline(
    *,
    analyte: CalAnalyteSpec,
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    concentration_unit: str,
    batch_dir: str,
    figure_dir: Optional[str],
    figure_stem: str,
    output_language: str,
) -> dict[str, Any]:
    """单待测物：线性拟合 → 未知样品回算（无 QC / 药时曲线）。"""
    notes: list[str] = []
    lsw = effective_cal_linear_sample_weight(analyte)
    try:
        linear_eq = linear_range(
            scheme_df,
            result_df,
            figure_dir=figure_dir,
            figure_stem=figure_stem,
            verbose=False,
            sample_weight=lsw,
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
                f"待测物 {analyte.name}：校正标样线性未通过 M10，跳过未知样品回算。",
                f"Analyte {analyte.name}: calibration M10 not met; skipping unknown-sample back-calculation.",
            )
        )
        return {
            "ok": True,
            "analyte": analyte.name,
            "analyte_index": analyte.index,
            "linear_range": linear_eq,
            "linear_sample_weight": lsw,
            "unknown_prep": None,
            "unknown_has_points": False,
            "notes": notes,
        }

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

    per_rows: list[dict[str, Any]] = []
    for _, row in unknown_df.iterrows():
        inj = int(row["injection_orders"])
        ratio = float(row["Response"]) if pd.notna(row["Response"]) else np.nan
        if not np.isfinite(ratio):
            continue
        conc = float(row["Back_concentration"]) if pd.notna(row["Back_concentration"]) else np.nan
        if not np.isfinite(conc):
            continue
        if conc < 0.0:
            conc = 0.0
        per_rows.append(
            {
                "analyte": analyte.name,
                "analyte_index": analyte.index,
                "injection_order": inj,
                "sample_label": str(row.get("detail") or "").strip(),
                "conc": float(conc),
                "concentration_unit": concentration_unit,
                "response": float(ratio),
                "figure_AC": row.get("figure_AC") if pd.notna(row.get("figure_AC")) else None,
                "figure_IS": row.get("figure_IS") if pd.notna(row.get("figure_IS")) else None,
            }
        )

    unknown_prep: Optional[pd.DataFrame] = None
    if per_rows:
        unknown_prep = pd.DataFrame(per_rows)

    return {
        "ok": True,
        "analyte": analyte.name,
        "analyte_index": analyte.index,
        "linear_range": linear_eq,
        "linear_sample_weight": lsw,
        "unknown_prep": unknown_prep,
        "unknown_has_points": bool(per_rows),
        "notes": notes,
    }


def run_cal_multicompound_folder(
    *,
    data_root: Path,
    out_dir: Path,
    scheme_xlsx: Path,
    parameters_xlsx: Path,
    extract_script: Optional[Path] = None,
    rscript_exe: Optional[str] = None,
    output_language: str = "zh",
) -> Tuple[bool, List[str]]:
    """标曲/回算固定管线：R 提取 → 逐待测物线性/未知回算 → HTML 报告。"""
    notes: List[str] = []
    data_root = data_root.resolve()
    if not data_root.is_dir():
        return False, [
            qlog.ql(
                output_language,
                f"标曲数据目录不存在：{data_root.as_posix()}",
                f"Calibration data directory not found: {data_root.as_posix()}",
            )
        ]

    bad_in = _require_cal_data_root_under_quant_cal_in(data_root, output_language)
    if bad_in:
        return False, [bad_in]

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    sx = Path(scheme_xlsx).expanduser().resolve()
    if not sx.is_file():
        return False, [
            qlog.ql(
                output_language,
                f"进样方案不存在：{sx.as_posix()}",
                f"Injection scheme not found: {sx.as_posix()}",
            )
        ]

    sp = Path(parameters_xlsx).expanduser().resolve()
    if not sp.is_file():
        return False, [
            qlog.ql(
                output_language,
                f"标曲参数表不存在：{sp.as_posix()}",
                f"Cal parameters not found: {sp.as_posix()}",
            )
        ]

    try:
        study = load_cal_study_spec(sp)
    except Exception as e:
        return False, [
            qlog.ql(
                output_language,
                f"无法解析标曲参数表：{e}",
                f"Failed to parse cal parameters: {e}",
            )
        ]

    unit = study.concentration_unit
    try:
        from ms_agent.utils.agent_log import AGENT_LOG_TAG, emit_agent_line

        emit_agent_line(
            qlog.ql(
                output_language,
                f"标曲分析：{len(study.analytes)} 个待测物，单位 {unit}",
                f"Calibration analysis: {len(study.analytes)} analytes, unit {unit}",
            ),
            tag=AGENT_LOG_TAG,
            level="step",
        )
    except Exception:
        pass
    base_scheme, scheme_err = read_pk_multicompound_injection_scheme_df(
        sx, output_language=output_language, batch_label="CalBatch"
    )
    if scheme_err:
        return False, [scheme_err]

    if not _pk_data_root_has_mzml(data_root):
        return False, [
            qlog.pk_mzml_required(output_language, data_root.as_posix()),
            qlog.pk_mzml_hint(output_language),
        ]

    r_out = out_dir / "CalBatch_result"
    ok_r, notes = run_pk_quan_extract_r_if_needed(
        data_root=data_root,
        r_out=r_out,
        extract_script=extract_script,
        rscript_exe=rscript_exe,
        output_language=output_language,
        lab="",
        notes=notes,
    )
    if not ok_r:
        return False, notes

    br = _find_cal_result_csv_under_out(out_dir)
    if br is None:
        hint = _pk_result_csv_missing_hint(out_dir, output_language)
        err = [
            qlog.ql(
                output_language,
                f"标曲 R 提取后未找到 result1.csv：{out_dir.as_posix()}",
                f"No result1.csv after cal R extraction: {out_dir.as_posix()}",
            ),
        ]
        if hint:
            err.append(hint)
        return False, notes + err

    batch_dir = str(br.parent.resolve())
    fig_dir = out_dir / "Figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    analyte_results: list[dict[str, Any]] = []
    combined_unknown_rows: list[pd.DataFrame] = []
    all_ok = True

    for analyte in study.analytes:
        scheme_df = enrich_cal_scheme_for_analyte(base_scheme, analyte)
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
        res = _run_analyte_cal_pipeline(
            analyte=analyte,
            scheme_df=scheme_df,
            result_df=result_df,
            concentration_unit=unit,
            batch_dir=batch_dir,
            figure_dir=str(fig_dir),
            figure_stem=f"CalBatch_linear_{safe_analyte_stem(analyte.name)}",
            output_language=output_language,
        )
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
        prep = res.get("unknown_prep")
        if prep is not None and len(prep) > 0:
            combined_unknown_rows.append(prep)

    if combined_unknown_rows:
        combined = pd.concat(combined_unknown_rows, ignore_index=True)
        cpath = out_dir / "cal_unknown_all_analytes.csv"
        combined.to_csv(cpath, index=False, encoding="utf-8-sig")
        notes.append(
            qlog.ql(
                output_language,
                f"结果表已写入：{cpath.as_posix()}",
                f"Result table written: {cpath.as_posix()}",
            )
        )

    try:
        rp = render_cal_multicompound_analyze_report_html(
            out_dir=out_dir,
            scheme_xlsx=sx,
            parameters_xlsx=sp,
            result_csv=br,
            study=study,
            analyte_results=analyte_results,
            output_language=output_language,
        )
        notes.append(
            qlog.ql(
                output_language,
                f"已生成标曲 HTML 报告：{rp.as_posix()}",
                f"Calibration HTML report written: {rp.as_posix()}",
            )
        )
    except Exception as e:
        notes.append(
            qlog.ql(
                output_language,
                f"标曲 HTML 报告生成失败：{e}",
                f"Calibration HTML report failed: {e}",
            )
        )

    if not analyte_results:
        return False, notes + [
            qlog.ql(
                output_language,
                "标曲分析：无待测物分析成功。",
                "Calibration analysis: no analyte completed successfully.",
            )
        ]
    return all_ok, notes
