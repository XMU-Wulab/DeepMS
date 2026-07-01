"""定量管线（PK / ISR / 方法学 plan_analyze）终端 notes 与日志双语文案。"""

from __future__ import annotations

from typing import Any, Optional

from ms_agent.utils.i18n import injection_scheme_output_basename, normalize_lang, t


def ql(lang: Optional[str], zh: str, en: str) -> str:
    return t(lang, zh, en)


def _lab_prefix(lang: Optional[str], lab: str) -> str:
    lab_s = str(lab or "").strip()
    if not lab_s:
        return ""
    if normalize_lang(lang) == "en":
        return f"{lab_s}: "
    return f"{lab_s}："


def pk_lab(lang: Optional[str]) -> str:
    return ql(lang, "药代", "PK")


def isr_lab(lang: Optional[str]) -> str:
    return ql(lang, "ISR", "ISR")


def pk_data_dir_missing(lang: Optional[str], path: str) -> str:
    return ql(lang, f"药代 数据目录不存在：{path}", f"PK data directory not found: {path}")


def pk_scheme_required(lang: Optional[str]) -> str:
    return ql(
        lang,
        "药代分析须提供进样方案路径 scheme_xlsx（计划中对应进样方案 xlsx）。",
        "PK analysis requires scheme_xlsx (injection scheme workbook from the plan).",
    )


def pk_scheme_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"进样方案不存在：{path}", f"Injection scheme not found: {path}")


def pk_mzml_required(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"药代约定：数据根在所允许目录树下，且该目录根须直接包含 .mzML 供 XCMS 提峰：{path}",
        f"PK: data root must be under the allowed tree and contain .mzML files for XCMS peak picking: {path}",
    )


def pk_mzml_hint(lang: Optional[str]) -> str:
    return ql(
        lang,
        "请将 mzML 放在该文件夹根下，或把数据根改到「含 mzML 的那一层」后再运行。",
        "Place mzML files in that folder root, or point data_root to the directory that contains them.",
    )


def pk_r_extract_start(lang: Optional[str], lab: str, r_out: str) -> str:
    p = _lab_prefix(lang, lab)
    return ql(
        lang,
        f"{p}调用 XCMS 提峰，输出目录 {r_out}",
        f"{p}XCMS peak picking: {r_out}",
    )


def pk_r_extract_complete_skip(lang: Optional[str], lab: str, r_out: str) -> str:
    p = _lab_prefix(lang, lab)
    return ql(
        lang,
        f"{p}XCMS 提峰结果已就绪（{r_out}），跳过",
        f"{p}XCMS peak-picking outputs already complete at {r_out}; skipping",
    )


def pk_r_extract_failed(lang: Optional[str], lab: str, err: str) -> str:
    p = _lab_prefix(lang, lab)
    return ql(lang, f"{p}XCMS 提峰失败：{err}", f"{p}XCMS peak picking failed: {err}")


def pk_r_skipped(lang: Optional[str], lab: str) -> str:
    lab_s = str(lab or "").strip()
    p = _lab_prefix(lang, lab_s)
    is_isr = lab_s.upper() == "ISR"
    if is_isr:
        return ql(
            lang,
            f"{p}未配置 XCMS 提峰（extract_script / rscript_exe），跳过。",
            f"{p}XCMS peak picking not configured (extract_script / rscript_exe); skipped.",
        ) + " " + ql(
            lang,
            "仅当输出目录已有 ISRBatch_result/ 或 PKBatch_result/ 下的 result1.csv（或 result.csv）时可继续。",
            "Continuing only if result1.csv (or result.csv) exists under ISRBatch_result/ or PKBatch_result/.",
        )
    return ql(
        lang,
        f"{p}未配置 XCMS 提峰（extract_script / rscript_exe），跳过。",
        f"{p}XCMS peak picking not configured (extract_script / rscript_exe); skipped.",
    ) + " " + ql(
        lang,
        "仅当输出目录已有 PKBatch_result/ 下的 result1.csv（或 result.csv）时可继续。",
        "Continuing only if PKBatch_result/result1.csv (or result.csv) already exists.",
    )


def format_measured_conc_display(
    lang: Optional[str],
    v: Any,
    unit: str,
    conc_flag: Optional[str],
) -> str:
    """与逐针表/报告一致的浓度展示；``no_ac_peak`` 时附未检出标记。"""
    import math

    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    u = str(unit or "μg/mL").strip() or "μg/mL"
    base = f"{x:.2f} {u}"
    if str(conc_flag or "").strip() == "no_ac_peak":
        return ql(lang, f"{base}（未检出）", f"{base} (ND)")
    return base


def pk_result_csv_missing(lang: Optional[str], lab: str, out_dir: str) -> str:
    return ql(
        lang,
        f"{lab}：在输出目录 {out_dir} 下未找到 "
        "PKBatch_result/result1.csv 或 result.csv（也未在输出根发现同名文件）。",
        f"{lab}: PKBatch_result/result1.csv or result.csv not found under {out_dir} "
        "(also checked output root).",
    )


def pk_result_csv_hint(lang: Optional[str]) -> str:
    return ql(
        lang,
        "请确认已配置 Rscript 与 ms_agent/r_scripts/quan_extract.R，且上一步 XCMS 提峰已成功写入上述路径。",
        "Ensure Rscript and ms_agent/r_scripts/quan_extract.R are configured and the prior XCMS peak-picking step succeeded.",
    )


def pk_pipeline_paths(lang: Optional[str], lab: str, scheme: str, result_csv: str) -> str:
    return ql(
        lang,
        f"{lab}：进样方案 {scheme}",
        f"{lab}: scheme {scheme}",
    ) + " | " + ql(
        lang,
        f"峰表 {result_csv}",
        f"peak table {result_csv}",
    )


def pk_written(lang: Optional[str], path: str) -> str:
    return ql(lang, f"已写入：{path}", f"Written: {path}")


def pk_per_injection_table(lang: Optional[str], path: str) -> str:
    return ql(lang, f"逐针浓度表：{path}", f"Per-injection concentration table: {path}")


def pk_conc_time_fig(lang: Optional[str], path: str) -> str:
    return ql(lang, f"药时曲线：{path}", f"Concentration–time curve: {path}")


def pk_html_report(lang: Optional[str], lab: str, path: str) -> str:
    return ql(lang, f"{lab} HTML 报告：{path}", f"{lab} HTML report: {path}")


def pk_html_report_failed(lang: Optional[str], lab: str, err: str) -> str:
    return ql(lang, f"{lab} HTML 报告生成失败（已忽略）：{err}", f"{lab} HTML report generation failed (ignored): {err}")


def injection_order_invalid(lang: Optional[str], label: str, order: object) -> str:
    return ql(
        lang,
        f"{label} 进样顺序 {order} 无效，已跳过。",
        f"{label}: invalid injection order {order}; skipped.",
    )


def injection_order_oob(lang: Optional[str], label: str, inj: int) -> str:
    return ql(
        lang,
        f"{label} 进样顺序 {inj} 越界，已跳过。",
        f"{label}: injection order {inj} out of range; skipped.",
    )


def css_injection_invalid(lang: Optional[str], order: object) -> str:
    return ql(
        lang,
        f"[校正标样/CSS] 进样顺序 {order} 无效，已跳过。",
        f"[Calibration standard/CSS] invalid injection order {order}; skipped.",
    )


def pk_pre_qc_fail_linear(lang: Optional[str], qmsg: str) -> str:
    return ql(
        lang,
        f"药代前 L/M/H QC：{qmsg}（线性未通过时 HTML 中不展示 QC 与药时曲线节。）",
        f"Pre-PK L/M/H QC: {qmsg} (QC and concentration–time sections omitted in HTML when linearity fails).",
    )


def pk_pre_qc_fail_continue(lang: Optional[str], qmsg: str) -> str:
    return ql(
        lang,
        f"药代前 L/M/H QC：未通过（已仍继续未知样品回算与报告）。{qmsg}",
        f"Pre-PK L/M/H QC: failed (unknown-sample back-calculation and report still continued). {qmsg}",
    )


def pk_qc_default_fail(lang: Optional[str]) -> str:
    return ql(lang, "L/M/H QC 未满足接受标准。", "L/M/H QC did not meet acceptance criteria.")


def pk_lmh_qc_not_found(lang: Optional[str]) -> str:
    return ql(
        lang,
        "未找到 LQC/MQC/HQC 质控行（或进样顺序均无效），无法进行药代前质控。",
        "LQC/MQC/HQC QC rows not found (or all injection orders invalid); pre-PK QC skipped.",
    )


def pk_lmh_qc_no_data(lang: Optional[str]) -> str:
    return ql(
        lang,
        "LQC/MQC/HQC 合并后无有效真实浓度/准确度数据。",
        "No valid nominal concentration/accuracy data after pooling LQC/MQC/HQC.",
    )


def pk_lmh_qc_fail(lang: Optional[str]) -> str:
    return ql(lang, "LQC/MQC/HQC 质控接受标准未满足。", "LQC/MQC/HQC acceptance criteria not met.")


def ratio_invalid(lang: Optional[str], inj: int) -> str:
    return ql(lang, f"进样顺序 {inj} Ratio 无效，已跳过。", f"Injection order {inj}: invalid ratio; skipped.")


def conc_invalid(lang: Optional[str], inj: int) -> str:
    return ql(
        lang,
        f"进样顺序 {inj} 测定浓度无效，已跳过。",
        f"Injection order {inj}: invalid measured concentration; skipped.",
    )


def pk_curve_csv_failed(lang: Optional[str], err: str) -> str:
    return ql(lang, f"pk_curve_data.csv 写入失败（已忽略）：{err}", f"Failed to write pk_curve_data.csv (ignored): {err}")


def blank_zero_csv_failed(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"双空白/零浓度明细 CSV 写入失败（已忽略）：{err}",
        f"Failed to write double-blank/zero-concentration CSV (ignored): {err}",
    )


def conc_clamped_notice(lang: Optional[str], analyte: str, orders: str) -> str:
    return ql(
        lang,
        f"部分药代样品（进样顺序 {orders}）回算浓度为负，已在作图与汇总中按 0 μg/mL 处理。",
        f"Some PK samples (injection orders {orders}) had negative back-calculated concentrations; "
        f"clamped to 0 μg/mL for plotting and summary.",
    )


def fig_status_linear_fail(lang: Optional[str]) -> str:
    return ql(
        lang,
        "M10 未满足（按方案指定加权与剔点规则得到最终拟合）",
        "M10 not met (final fit per plan weighting and exclusion rules)",
    )


def fig_status_linear_pass(lang: Optional[str]) -> str:
    return ql(lang, "线性通过（M10 通过）", "Linearity acceptable (M10 pass)")


def linear_failure_summary(lang: Optional[str]) -> str:
    return ql(
        lang,
        "线性/校正标样接受标准不满足（汇总 M10：合格比例与合格点数）。",
        "Linearity/calibration standard criteria not met (M10 pooled pass rate and point count).",
    )


def weighting_description(lang: Optional[str], wsym: str) -> str:
    return ql(lang, f"加权最小二乘，权重 {wsym}", f"Weighted least squares, weight {wsym}")


# --- methodology plan_analyze ---

def meth_plan_prefix(lang: Optional[str]) -> str:
    return "methodology(plan_analyze): "


def meth_input_dir_missing(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 未找到输入目录 {path}，"
        "请创建「methodology_data/data」并在其下放置 Batch1、Batch2…（内含 .mzML）。",
        f"methodology(plan_analyze): input directory not found: {path}. "
        "Create methodology_data/data with Batch1, Batch2, … (.mzML inside).",
    )


def meth_scheme_missing(lang: Optional[str], pk_path: str, meth_path: str) -> str:
    fname = injection_scheme_output_basename(lang)
    return ql(
        lang,
        "methodology(plan_analyze): 未找到上样方案 xlsx。请先执行 plan_generate，或手动将 "
        f"「{fname}」置于 {pk_path}（药代 PK）或 {meth_path}（常规划样）。",
        "methodology(plan_analyze): injection scheme xlsx not found. Run plan_generate or place "
        f"「{fname}」 under {pk_path} (PK) or {meth_path} (methodology).",
    )


def meth_scheme_no_batch1(lang: Optional[str], scheme: str) -> str:
    return ql(
        lang,
        "methodology(plan_analyze): 所选上样方案缺少 Batch1 工作表，无法用于方法学结果分析。"
        f"当前文件：{scheme}。请使用包含 Batch1/Batch2/Batch3 的方法学上样方案。",
        "methodology(plan_analyze): selected scheme lacks Batch1 sheet; cannot run methodology analysis. "
        f"File: {scheme}. Use a scheme with Batch1/Batch2/Batch3.",
    )


def meth_template_missing(lang: Optional[str]) -> str:
    from ms_agent.methodology.methodology_input_template import (
        METHODOLOGY_INPUT_TEMPLATE_EN,
        METHODOLOGY_INPUT_TEMPLATE_ZH,
    )

    if normalize_lang(lang) == "en":
        expected = METHODOLOGY_INPUT_TEMPLATE_EN
    else:
        expected = METHODOLOGY_INPUT_TEMPLATE_ZH
    return ql(
        lang,
        f"methodology(plan_analyze): 未在方法学结果分析目录中找到「{METHODOLOGY_INPUT_TEMPLATE_ZH}」；"
        "无法读取待测物/内标母离子与子离子 m/z。",
        f"methodology(plan_analyze): methodology input template xlsx not found "
        f"(expected {expected}); cannot read analyte/IS MRM m/z.",
    )


def meth_template_read_ok(
    lang: Optional[str], tpl: str, sheet: str, n_rows: int, json_path: str
) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 已读取方法学结果分析输入模板：{tpl}（sheet={sheet}，记录{n_rows}条）；"
        f"结构化输出：{json_path}",
        f"methodology(plan_analyze): read methodology input template: {tpl} (sheet={sheet}, {n_rows} rows); "
        f"JSON: {json_path}",
    )


def meth_mrm_parse_fail(lang: Optional[str], detail: str) -> str:
    return ql(
        lang,
        "methodology(plan_analyze): 无法从输入模板解析四项 MRM m/z（待测物/内标母离子与子离子）。"
        f"详情：{detail}",
        "methodology(plan_analyze): failed to parse four MRM m/z values from input template. "
        f"Detail: {detail}",
    )


def meth_template_read_error(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 方法学结果分析输入模板读取失败：{err}",
        f"methodology(plan_analyze): failed to read methodology input template: {err}",
    )


def meth_r_script_missing(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 未找到 R 提取脚本：{path}",
        f"methodology(plan_analyze): R extraction script not found: {path}",
    )


def meth_no_batch_extract(lang: Optional[str]) -> str:
    return ql(
        lang,
        "methodology(plan_analyze): 未执行任何 Batch 的 R 提取，已跳过 上样结果分析。",
        "methodology(plan_analyze): no Batch R extraction ran; skipped result analysis script.",
    )


def meth_scheme_batch_extract_ok(
    lang: Optional[str],
    batch_name: str,
    batch_dir: str,
    result_dir: str,
    scheme_rows: int,
) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): {batch_name} 提取完成（方案 {scheme_rows} 针 → {result_dir}）。",
        f"methodology(plan_analyze): {batch_name} extraction done ({scheme_rows} scheme rows → {result_dir}).",
    )


def meth_scheme_batch_extract_skipped(
    lang: Optional[str],
    batch_name: str,
    result_csv: str,
    scheme_rows: int,
) -> str:
    rows_part = f"方案 {scheme_rows} 针，" if scheme_rows > 0 else ""
    return ql(
        lang,
        f"methodology(plan_analyze): {batch_name} 已存在 {result_csv}，{rows_part}跳过 R 峰提取。",
        f"methodology(plan_analyze): {batch_name} — {result_csv} already exists"
        + (f" ({scheme_rows} scheme rows);" if scheme_rows > 0 else ";")
        + " skipping R peak extraction.",
    )


def meth_scheme_validate_warn(lang: Optional[str], batch_name: str, detail: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): {batch_name} 方案核对警告：{detail}",
        f"methodology(plan_analyze): {batch_name} scheme check warning: {detail}",
    )


def meth_scheme_validate_fail(lang: Optional[str], batch_name: str, detail: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): {batch_name} 方案与提取结果不一致：{detail}",
        f"methodology(plan_analyze): {batch_name} scheme/result mismatch: {detail}",
    )


def meth_scheme_batches_planned(lang: Optional[str], batch_names: str, n: int) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 将按上样方案提取 {n} 个批次：{batch_names}。",
        f"methodology(plan_analyze): will extract {n} batch(es) per scheme: {batch_names}.",
    )


def meth_report_ok(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 已生成方法学报告：{path}",
        f"methodology(plan_analyze): methodology report generated: {path}",
    )


def meth_compact_ok(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 已生成方法学精简报告：{path}",
        f"methodology(plan_analyze): compact methodology report generated: {path}",
    )


def meth_compact_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 生成方法学精简报告失败：{err}",
        f"methodology(plan_analyze): compact report generation failed: {err}",
    )


def meth_evidence_ok(lang: Optional[str], pdf: str, html_name: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 已生成存证版图片化PDF：{pdf}（来源HTML：{html_name}）",
        f"methodology(plan_analyze): evidence image PDF generated: {pdf} (source HTML: {html_name})",
    )


def meth_evidence_fail(lang: Optional[str], detail: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 未能生成存证版图片化PDF。{detail}",
        f"methodology(plan_analyze): could not generate evidence image PDF. {detail}",
    )


def meth_evidence_error(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 生成存证版图片化PDF时发生异常：{err}",
        f"methodology(plan_analyze): exception while generating evidence PDF: {err}",
    )


def meth_report_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 方法学报告生成失败：{err}",
        f"methodology(plan_analyze): methodology report generation failed: {err}",
    )


def meth_shangyang_missing(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 未找到 {path}",
        f"methodology(plan_analyze): script not found: {path}",
    )


def meth_shangyang_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): methodology_injection_result_analysis.py 失败：{err}",
        f"methodology(plan_analyze): methodology_injection_result_analysis.py failed: {err}",
    )


def meth_done(lang: Optional[str], n_batch: int, out_dir: str, scheme: str) -> str:
    return ql(
        lang,
        f"methodology(plan_analyze): 已完成 {n_batch} 个 Batch 的 R 提取与上样结果分析；"
        f"输出目录 {out_dir}；方案表 {scheme}。",
        f"methodology(plan_analyze): completed R extraction and loading analysis for {n_batch} batch(es); "
        f"output {out_dir}; scheme {scheme}.",
    )


def meth_single_summary(
    lang: Optional[str],
    *,
    n_batch: int,
    report_html: str,
    compact_html: Optional[str] = None,
    evidence_pdf: Optional[str] = None,
) -> str:
    """单化合物方法学完成摘要（仅主报告路径，与多组分一致）。"""
    _ = (n_batch, compact_html, evidence_pdf)
    return meth_html_report(lang, report_html)


def meth_html_report(lang: Optional[str], path: str) -> str:
    return ql(lang, f"方法学 HTML 报告：{path}", f"Methodology HTML report: {path}")


def meth_multicompound_progress(
    lang: Optional[str],
    *,
    study_name: str,
    unit: str,
    scheme_name: str,
    n_analytes: int,
    n_batch: int,
) -> str:
    return ql(
        lang,
        f"多待测物方法学：study={study_name}，单位={unit}，scheme={scheme_name}，"
        f"待测物 {n_analytes} 个，{n_batch} 个 Batch",
        f"Multicompound methodology: study={study_name}, unit={unit}, scheme={scheme_name}, "
        f"{n_analytes} analytes, {n_batch} batch(es)",
    )


def meth_multicompound_summary(
    lang: Optional[str],
    *,
    n_analytes: int,
    unit: str,
    n_batch: int,
    report_html: str,
    evidence_pdf: Optional[str] = None,
) -> str:
    ev = ""
    if evidence_pdf:
        ev = ql(
            lang,
            f"；存证 PDF {evidence_pdf}",
            f"; evidence PDF {evidence_pdf}",
        )
    return ql(
        lang,
        f"多待测物方法学：{n_analytes} 个待测物（{unit}），{n_batch} 个 Batch；"
        f"报告 {report_html}{ev}",
        f"Multicompound methodology: {n_analytes} analytes ({unit}), {n_batch} batch(es); "
        f"report {report_html}{ev}",
    )


def evidence_pdf_filename(lang: Optional[str]) -> str:
    return ql(lang, "存证版_图片化.pdf", "Evidence_image_export.pdf")


def plan_script_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"未找到脚本：{path}", f"Script not found: {path}")


def plan_input_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"参数输入表不存在：{path}", f"Parameter input workbook not found: {path}")


def plan_bundle_template_missing(lang: Optional[str], name: str, quant_dir: str) -> str:
    return ql(
        lang,
        f"未找到批输出模板 {name}，请置于 {quant_dir}",
        f"Batch output template {name} not found; place it under {quant_dir}",
    )


def plan_no_output_file(lang: Optional[str], path: str) -> str:
    return ql(lang, f"脚本结束但未生成文件：{path}", f"Script finished but output file missing: {path}")


def plan_mirrored_to(lang: Optional[str], path: str) -> str:
    return ql(lang, f"；已同步复制至 {path}", f"; mirrored to {path}")


def plan_mirror_failed(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"（未能复制到methodology_data/scheme：{err}）",
        f"(could not mirror to methodology plan directory: {err})",
    )


def pk_scheme_script_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"未找到药代 PK 脚本：{path}", f"PK scheme script not found: {path}")


def pk_scheme_script_failed(lang: Optional[str], err: str) -> str:
    return ql(lang, f"PK上样方案.py 失败：{err}", f"PK scheme script failed: {err}")


def pk_plan_no_output(lang: Optional[str], path: str) -> str:
    return ql(lang, f"PK 步骤结束但未找到输出：{path}", f"PK step finished but output missing: {path}")


def pk_plan_success(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"{path}（药代专链：模板复制 + PK上样方案.py）",
        f"{path} (PK chain: template copy + PK scheme script)",
    )


def isr_curve_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"药时曲线表不存在：{path}", f"PK curve CSV not found: {path}")


def isr_scheme_script_not_found(lang: Optional[str], path: str) -> str:
    return ql(lang, f"未找到 ISR 脚本：{path}", f"ISR scheme script not found: {path}")


def isr_scheme_script_failed(lang: Optional[str], err: str) -> str:
    return ql(lang, f"ISR上样方案.py 失败：{err}", f"ISR scheme script failed: {err}")


def isr_plan_no_output(lang: Optional[str], path: str) -> str:
    return ql(lang, f"ISR 步骤结束但未找到输出：{path}", f"ISR step finished but output missing: {path}")


def isr_plan_success(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"{path}（ISR：模板复制 + ISR上样方案.py）",
        f"{path} (ISR: template copy + ISR scheme script)",
    )


def mrm_no_batches_skip(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"未在 {path} 下发现「BatchN」且含 .mzML 的子目录，已跳过 MRM 提取。",
        f"No BatchN subdirectories with .mzML under {path}; MRM extraction skipped.",
    )


def mrm_methodology_no_batches_skip(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"方法学结果分析：未在 {path} 下发现含 .mzML 的 BatchN 子目录，已跳过 R 提取。",
        f"Methodology result analysis: no BatchN with .mzML under {path}; R extraction skipped.",
    )


def shangyang_processing_csv(lang: Optional[str], path: str) -> str:
    return ql(lang, f"Processing: {path}", f"Processing: {path}")


def shangyang_batch_linear_skip(lang: Optional[str], batch: str) -> str:
    return ql(
        lang,
        f"{batch}：线性拟合未通过(M10)，本批后续样品分析已跳过。",
        f"{batch}: linearity M10 not met; remaining sample analysis for this batch skipped.",
    )
