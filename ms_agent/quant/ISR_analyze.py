"""
ISR 分析（ISRBatch）：与药代管线结构平行——标准曲线（PK分析输入模板指定权重）→ 双空白基质 / 零浓度样品 →
LQC/MQC/HQC → ISR 样品回算与 M10 再分析报告（**不**生成药时曲线图或浓度-时间数据表）。

- 上样表由 ``quant/ISR上样方案.py`` 生成；本模块**只读** ISR 进样方案 xlsx（首张表 ISRBatch）与 R 输出的 ``result1.csv``。
- 线性/QC/峰提取等核心逻辑复用 ``pk_analyze``；本模块仅保留 ISR 特有解析与再分析接受度。
- 入口：``run_isr_folder_nca``：``isr_data_root`` 须在 ``quant_data/isr/data`` 下且根目录含 .mzML；
  R 提取结果默认写入 ``--out/quant/isr/results/ISRBatch_result/``；亦兼容已存在的 ``PKBatch_result/``（查找峰表时两者皆扫）。
- 核心计算：``run_ISR_evaluation_from_ISRbatch_scheme``；**线性拟合权重与 MRM** 由调用方从「PK分析输入模板.xlsx」解析后传入（与药代相同入口）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Optional, Tuple

import numpy as np
import pandas as pd

from ms_agent.quant.mrm_match import process_batch
from ms_agent.quant.pk_analyze import (
    _ich_m10_cell_text,
    _pk_data_root_has_mzml,
    _require_data_root_under_allowed_parent,
    evaluate_pk_pre_unknown_acceptance as evaluate_ISR_pre_unknown_acceptance,
    extract_item,
    linear_range,
    resolve_unknown_pk_ratio_conc,
    run_pk_quan_extract_r_if_needed,
)
from ms_agent.quant.scheme_read import read_quant_injection_scheme_df
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.i18n import t


def _parse_injection_order(row: pd.Series, output_language: str = "zh") -> tuple[Optional[float], str]:
    """ISR进样顺序仅从「ICH M10要求与说明」解析 ``X = 37``（如「随机选择，原第37针，个体2，时间点 48 h，原浓度为 5.26 μg/mL」）。"""
    ich = _ich_m10_cell_text(row).replace("，", ",").replace("＝", "=")
    if ich:
        m = re.search(r"原第(\d+)针", ich)
        if m:
            return float(m.group(1)), ""
        m = re.search(r"original injection\s*(\d+)", ich, re.I)
        if m:
            return float(m.group(1)), ""
    return None, t(
        output_language,
        "无法解析进样顺序：请在「ICH M10要求与说明」列按「随机选择，原第X针，个体Y，时间点 Z h，原浓度为 Conc μg/mL」形式填写。",
        "Cannot parse original injection order: use the ICH M10 format "
        "“Random selection, original injection X, subject Y, time point Z h, original concentration Conc μg/mL”.",
    )


def _parse_subject_id(row: pd.Series) -> Optional[str]:
    """个体编号仅从「ICH M10要求与说明」解析``Y = 2``，如「随机选择，原第37针，个体2，时间点 48 h，原浓度为 5.26 μg/mL」。"""
    ich = _ich_m10_cell_text(row).replace("，", ",")
    if not ich:
        return None
    m = re.search(r"个体\s*(\d+)", ich, re.I)
    if m:
        return m.group(1)
    m = re.search(r"subject\s*(\d+)", ich, re.I)
    if m:
        return m.group(1)
    return None


def _parse_time_hours(row: pd.Series, output_language: str = "zh") -> tuple[Optional[float], str]:
    """ISR采血点时刻仅从「ICH M10要求与说明」解析 ``Z = 48``（如「随机选择，原第37针，个体2，时间点 48 h，原浓度为 5.26 μg/mL」）。"""
    ich = _ich_m10_cell_text(row).replace("，", ",").replace("＝", "=")
    if ich:
        m = re.search(r"时间点\s*(\d+(?:\.\d+)?)\s*h", ich)
        if m:
            return float(m.group(1)), ""
        m = re.search(r"time point\s*(\d+(?:\.\d+)?)\s*h", ich, re.I)
        if m:
            return float(m.group(1)), ""
    return None, t(
        output_language,
        "无法解析采样时间：请在「ICH M10要求与说明」列按「随机选择，原第X针，个体Y，时间点 Z h，原浓度为 Conc μg/mL」形式填写。",
        "Cannot parse sampling time: use the ICH M10 ISR format with time point Z h.",
    )


def _parse_conc_hours(row: pd.Series, output_language: str = "zh") -> tuple[Optional[float], str]:
    """ISR浓度仅从「ICH M10要求与说明」解析 ``Conc = 5.26``（如「随机选择，原第37针，个体2，时间点 48 h，原浓度为 5.26 μg/mL」）。"""
    ich = _ich_m10_cell_text(row).replace("，", ",").replace("＝", "=")
    if ich:
        m = re.search(r"原浓度为\s*(\d+(?:\.\d+)?) μg/mL", ich)
        if m:
            return float(m.group(1)), ""
        m = re.search(r"original concentration\s*(\d+(?:\.\d+)?)", ich, re.I)
        if m:
            return float(m.group(1)), ""
    return None, t(
        output_language,
        "无法解析浓度：请在「ICH M10要求与说明」列按「随机选择，原第X针，个体Y，时间点 Z h，原浓度为 Conc μg/mL」形式填写。",
        "Cannot parse original concentration: use the ICH M10 ISR format with original concentration Conc μg/mL.",
    )


def _compute_isr_reanalysis_acceptance(per_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """
    ISR 再分析百分偏差（每针）::

        %Bias = 100 × 2 × (C_再测 − C_原始) / (C_再测 + C_原始)

    其中 ``C_再测`` = 本批测定浓度 ``conc_ug_ml``，``C_原始`` = ICH 列解析的原始测得值 ``conc_ug_ml_original``。
    与书写式 ``2×(再测−原始)/(再测+原始)`` 一致，乘以 100 后单位为百分数，与接受限 ±20% 对齐。

    整批：在 **可计算**（分母 ``C_再测 + C_原始`` 非零且有限）的 ISR 针次中，若 ``|%Bias| ≤ 20`` 的针数
    不少于总数的 **2/3**，则 ``batch_pass_two_thirds_rule`` 为 True。
    """
    rule = (
        "ISR 再分析百分偏差：%Bias = 100 × 2 × (再测试测定浓度 − 原始测得值) / (再测试测定浓度 + 原始测得值)；"
        "接受标准：至少 2/3 的 ISR 针次满足 |%Bias| ≤ 20%。"
    )
    per: list[dict[str, Any]] = []
    n_ok = 0
    n_scored = 0
    eps = 1e-15
    for r in per_rows:
        inj = r.get("injection_order")
        orig = r.get("conc_ug_ml_original")
        back = r.get("conc_ug_ml")
        pct: Optional[float] = None
        ok: Optional[bool] = None
        try:
            if orig is not None and back is not None:
                o = float(orig)
                b = float(back)
                den = b + o
                if np.isfinite(o) and np.isfinite(b) and abs(den) > eps:
                    ratio = 2.0 * (b - o) / den
                    pct = 100.0 * ratio
                    ok = bool(abs(pct) <= 20.0)
                    n_scored += 1
                    if ok:
                        n_ok += 1
        except (TypeError, ValueError):
            pass
        per.append(
            {
                "injection_order": inj,
                "injection_order_original": r.get("injection_order_original"),
                "subject": r.get("subject"),
                "time_h": r.get("time_h"),
                "conc_ug_ml_original": orig,
                "response": r.get("response"),
                "conc_ug_ml_retest_back_calculated": back,
                "conc_flag": r.get("conc_flag"),
                "percent_bias": pct,
                "pass_abs_le_20pct": ok,
                "figure_AC": r.get("figure_AC"),
                "figure_IS": r.get("figure_IS"),
            }
        )
    batch_ok: Optional[bool] = None
    if n_scored > 0:
        batch_ok = (3 * n_ok) >= (2 * n_scored)
    return {
        "rule_note_zh": rule,
        "n_scored_injections": n_scored,
        "n_pass": n_ok,
        "fraction_pass": (n_ok / n_scored) if n_scored else None,
        "batch_pass_two_thirds_rule": batch_ok,
        "per_injection": per,
    }


def run_ISR_evaluation_from_ISRbatch_scheme(
    *,
    scheme_xlsx: str | Path,
    result_csv: str | Path,
    linear_sample_weight: Optional[str],
    mrm_quartet: Optional[tuple[float, float, float, float]] = None,
    work_dir_for_mrm: Optional[Path] = None,
    sheet_name: int | str = 0,
    figure_dir: Optional[str] = None,
    figure_stem: str = "ISRBatch_linear",
    output_dir: Optional[Path] = None,
    output_language: str = "zh",
) -> dict[str, Any]:
    """
    读取 **ISR上样方案.py 生成/写回的上样方案**（默认 sheet0 = ISRBatch）+ ``result1.csv``；
    顺序：**标准曲线（计划权重）** → **双空白基质 / 零浓度样品** → **LQC/MQC/HQC** → **ISR 样品**回算与 M10 再分析。
    **M10 未通过时**：不回算 ISR 样品；仍摘录双空白/零浓度与 QC 诊断。
    **M10 通过时**：QC 未通过仍继续 ISR 样品回算（与药代策略一致），报告中标注 QC 结论。
    **原进样顺序、个体、时间点、原浓度**从「ICH M10要求与说明」列解析（见模块内正则说明）。

    ``linear_sample_weight``：``None`` 表示无权重（OLS），否则为 ``1/x`` 等；须与 **PK分析输入模板** 中权重字段一致。

    **MRM 四元组**：优先 ``mrm_quartet``；若为 ``None`` 则回退 ``resolve_mrm_quartet``（兼容旧调用）。
    """
    from ms_agent.methodology.mrm_ion_pairs import resolve_mrm_quartet

    sx = Path(scheme_xlsx).expanduser().resolve()
    rc = Path(result_csv).expanduser().resolve()
    if not sx.is_file():
        return {"ok": False, "error": qlog.pk_scheme_not_found(output_language, str(sx))}
    if not rc.is_file():
        return {
            "ok": False,
            "error": qlog.ql(output_language, f"result csv 不存在：{rc}", f"Result CSV not found: {rc}"),
        }

    if mrm_quartet is None:
        wd_mrm = work_dir_for_mrm if work_dir_for_mrm is not None else sx.parent
        mrm_quartet = resolve_mrm_quartet(work_dir=Path(wd_mrm).resolve())
    ac_p, ac_pr, is_p, is_pr = mrm_quartet

    scheme_df, scheme_err = read_quant_injection_scheme_df(
        sx, sheet_name=sheet_name, output_language=output_language, batch_label="ISRBatch"
    )
    if scheme_err:
        return {"ok": False, "error": scheme_err}

    result_df = process_batch(rc, ac_p, ac_pr, is_p, is_pr)
    result_df["Ratio"] = np.where(
        result_df["PeakArea_IS"] > 0,
        result_df["PeakArea_AC"] / result_df["PeakArea_IS"],
        np.nan,
    )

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
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    notes: list[str] = []
    batch_dir = str(rc.parent.resolve())
    if not linear_eq.get("M10_pass"):
        notes.append(
            qlog.ql(
                output_language,
                "校正标样线性范围未通过 M10：不进行 ISR 样品回算。",
                "Calibration linearity M10 not met: ISR sample back-calculation skipped.",
            )
        )
        qc_ok_fb, qc_detail_fb = evaluate_ISR_pre_unknown_acceptance(
            scheme_df,
            result_df,
            linear_eq,
            batch_dir,
            notes=notes,
            output_language=output_language,
        )
        if not qc_ok_fb:
            qmsg = qc_detail_fb.get("error_zh") or qlog.pk_qc_default_fail(output_language)
            notes.append(
                qlog.ql(
                    output_language,
                    f"ISR 前 L/M/H QC：{qmsg}（线性未通过时报告中不展开 QC 与 ISR 分析节。）",
                    f"Pre-ISR L/M/H QC: {qmsg} (QC and ISR sections omitted in report when linearity fails).",
                )
            )
        dbl_fb = qc_detail_fb.get("double_blank_matrix") or {}
        zc_fb = qc_detail_fb.get("zero_concentration") or {}
        return {
            "ok": True,
            "scheme_xlsx": str(sx),
            "result_csv": str(rc),
            "linear_range": linear_eq,
            "qc_acceptance": qc_detail_fb,
            "qc_lmh_pass": bool(qc_ok_fb),
            "isr_prep": None,
            "isr_sample_acceptance": None,
            "conc_negative_clamped_injection_orders": [],
            "conc_negative_clamped_notice_zh": "",
            "double_blank_evaluated": bool(dbl_fb.get("evaluated")),
            "double_blank_pass": bool(dbl_fb.get("pass_all", True)),
            "zero_concentration_evaluated": bool(zc_fb.get("evaluated")),
            "zero_concentration_pass": bool(zc_fb.get("pass_all", True)),
            "notes": notes,
        }

    qc_ok, qc_detail = evaluate_ISR_pre_unknown_acceptance(
        scheme_df,
        result_df,
        linear_eq,
        batch_dir,
        notes=notes,
        output_language=output_language,
    )
    if not qc_ok:
        qmsg = qc_detail.get("error_zh") or qlog.pk_qc_default_fail(output_language)
        notes.append(
            qlog.ql(
                output_language,
                f"ISR 分析批 L/M/H QC：未通过。{qmsg}",
                f"ISR run L/M/H QC: failed. {qmsg}",
            )
        )

    n_res = len(result_df)
    unk = scheme_df[scheme_df["样品类型"] == "ISR样品"].copy()
    keep_idx = []
    for idx, srow in unk.iterrows():
        try:
            inj = int(srow["进样顺序"])
        except (TypeError, ValueError):
            notes.append(
                qlog.ql(
                    output_language,
                    f"进样顺序 {srow.get('进样顺序', '?')} 无效，已跳过。",
                    f"Injection order {srow.get('进样顺序', '?')} invalid; skipped.",
                )
            )
            continue
        if inj < 1 or inj > n_res:
            notes.append(qlog.ql(output_language, f"进样顺序 {inj} 越界，已跳过。", f"Injection order {inj} out of range; skipped."))
            continue
        keep_idx.append(idx)
    scheme_unknown_ok = unk.loc[keep_idx] if keep_idx else unk.iloc[0:0]

    unknown_df = extract_item(
        scheme_unknown_ok,
        result_df,
        "ISR样品",
        linear_eq,
        match_type="Exact",
        batch_dir=batch_dir,
        collect_figures=True,
    )

    def _isr_unknown_figure_path(series: pd.Series, col: str) -> Optional[str]:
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
            notes.append(qlog.ratio_invalid(output_language, inj))
            continue
        ratio, conc_ug, conc_flag, neg_clamped = resolved
        if neg_clamped:
            neg_conc_clamped_injections.append(inj)

        srow = pd.Series(
            {
                "样品类型": row["items"],
                "ICH M10要求与说明": row["detail"],
                "进样顺序": inj,
            }
        )
        x, xnote = _parse_injection_order(srow, output_language)
        y = _parse_subject_id(srow)
        ynote = (
            ""
            if y is not None
            else t(
                output_language,
                "无法解析个体编号：请在「ICH M10要求与说明」列按「个体n」形式填写。",
                "Cannot parse subject ID: use “Subject n” in the ICH M10 column.",
            )
        )
        z, znote = _parse_time_hours(srow, output_language)
        conc, concnote = _parse_conc_hours(srow, output_language)
        if xnote:
            notes.append(xnote)
        if ynote:
            notes.append(ynote)
        if znote:
            notes.append(znote)
        if concnote:
            notes.append(concnote)

        ic_raw = row["injection_concentration"] if "injection_concentration" in row.index else None
        inj_nom: Optional[float] = None
        try:
            if ic_raw is not None and pd.notna(ic_raw):
                tnf = float(ic_raw)
                if np.isfinite(tnf):
                    inj_nom = tnf
        except (TypeError, ValueError):
            pass

        per_rows.append(
            {
                "injection_order": inj,
                "injection_order_original": x,
                "subject": y,
                "time_h": z,
                "conc_ug_ml_original": conc,
                "conc_ug_ml": float(conc_ug),
                "injection_concentration": inj_nom,
                "response": float(ratio),
                "conc_flag": conc_flag,
                "figure_AC": _isr_unknown_figure_path(row, "figure_AC"),
                "figure_IS": _isr_unknown_figure_path(row, "figure_IS"),
            }
        )

    if not per_rows:
        notes.append(
            qlog.ql(
                output_language,
                "无有效 ISR 样品数据点（请检查：样品类型「ISR样品」、进样顺序、"
                "「ICH M10要求与说明」内原进样顺序/个体/时间点/原浓度、以及 Ratio）。",
                "No valid ISR sample data points (check ISR samples, injection orders, "
                "ICH M10 original order/subject/time/concentration, and ratio).",
            )
        )

    prep = pd.DataFrame(per_rows)
    if output_dir is not None:
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        bzrec = qc_detail.get("blank_zero_detail_records")
        if bzrec:
            try:
                pd.DataFrame(bzrec).to_csv(
                    out / "isr_blank_zero_acceptance.csv",
                    index=False,
                    encoding="utf-8-sig",
                )
            except Exception as e:
                notes.append(qlog.blank_zero_csv_failed(output_language, str(e)))

    if qc_ok and qc_detail.get("n_qc_total"):
        notes.append(
            qlog.ql(
                output_language,
                f"ISR 前 L/M/H QC：通过；全体准确度在真实值±15%（85–115%）内 "
                f"{qc_detail['n_qc_pass']}/{qc_detail['n_qc_total']}（≥2/3），各真实浓度档均≥50%。",
                f"Pre-ISR L/M/H QC: pass; overall accuracy within ±15% of nominal (85–115%) "
                f"{qc_detail['n_qc_pass']}/{qc_detail['n_qc_total']} (≥2/3); all nominal levels ≥50%.",
            )
        )

    dbl = qc_detail.get("double_blank_matrix") or {}
    zc = qc_detail.get("zero_concentration") or {}
    conc_neg_orders: list[int] = []
    conc_neg_clamped_notice_zh = ""
    if neg_conc_clamped_injections:
        conc_neg_orders = sorted({int(x) for x in neg_conc_clamped_injections})
        orders_str = ", ".join(str(x) for x in conc_neg_orders)
        conc_neg_clamped_notice_zh = qlog.conc_clamped_notice(output_language, "", orders_str)
    isr_accept = _compute_isr_reanalysis_acceptance(per_rows)
    return {
        "ok": True,
        "scheme_xlsx": str(sx),
        "result_csv": str(rc),
        "linear_range": linear_eq,
        "qc_acceptance": qc_detail,
        "qc_lmh_pass": bool(qc_ok),
        "isr_prep": prep,
        "isr_sample_acceptance": isr_accept,
        "conc_negative_clamped_injection_orders": conc_neg_orders,
        "conc_negative_clamped_notice_zh": conc_neg_clamped_notice_zh,
        "double_blank_evaluated": bool(dbl.get("evaluated")),
        "double_blank_pass": bool(dbl.get("pass_all", True)),
        "zero_concentration_evaluated": bool(zc.get("evaluated")),
        "zero_concentration_pass": bool(zc.get("pass_all", True)),
        "notes": list(dict.fromkeys(notes)),
    }


def _find_isr_result_csv_under_out(out_dir: Path) -> Optional[Path]:
    """
    在 ISR 输出根 ``out_dir`` 下查找 R 生成的峰表 CSV。

    优先：``ISRBatch_result/``（Agent 默认 R 输出），其次 ``PKBatch_result/``（兼容旧目录或手工放置），
    最后 ``out_dir`` 根下的 ``result1.csv`` / ``result.csv``。
    """
    names = ("result1.csv", "result.csv")
    for subname in ("ISRBatch_result", "PKBatch_result"):
        sub = out_dir / subname
        for name in names:
            p = sub / name
            if p.is_file():
                return p
    for name in names:
        p = out_dir / name
        if p.is_file():
            return p
    return None


def _isr_result_csv_missing_hint(out_dir: Path, output_language: str = "zh") -> Optional[str]:
    """若存在结果子目录但无 result CSV，列出文件名便于排查。"""
    parts: list[str] = []
    for subname in ("ISRBatch_result", "PKBatch_result"):
        d = out_dir / subname
        if not d.is_dir():
            continue
        files = sorted(p.name for p in d.iterdir() if p.is_file())[:40]
        listing = ", ".join(files) if files else t(output_language, "(空)", "(empty)")
        parts.append(f"{subname}/: {listing}")
    if not parts:
        return None
    return t(
        output_language,
        f"（排查）{'；'.join(parts)}",
        f"(Debug) {'; '.join(parts)}",
    )


def _require_isr_data_root_under_quant_isr_in(data_root: Path, output_language: str = "zh") -> Optional[str]:
    """``isr_data_root`` 须在 ``quant_data/isr/data/`` 之下。"""
    from ms_agent.paths import dir_quant_isr_batch_in

    return _require_data_root_under_allowed_parent(
        data_root,
        allowed_parent=dir_quant_isr_batch_in(),
        label_zh=qlog.isr_lab(output_language),
        candidates_name_zh="input_data/quant_data/isr/data",
        output_language=output_language,
    )


def run_isr_folder_nca(
    *,
    data_root: Path,
    out_dir: Path,
    linear_sample_weight: Optional[str],
    scheme_xlsx: Optional[Path] = None,
    mrm_quartet: Optional[Tuple[float, float, float, float]] = None,
    extract_script: Optional[Path] = None,
    rscript_exe: Optional[str] = None,
    output_language: str = "zh",
) -> Tuple[bool, List[str]]:
    """
    ISR 固定管线：数据根在 ``quant_data/isr/data`` → R 写入 ``out_dir/ISRBatch_result/``
    → ``run_ISR_evaluation_from_ISRbatch_scheme`` → HTML/JSON 报告（**不含**药时曲线产物）。
    """
    notes: List[str] = []
    lab = qlog.isr_lab(output_language)
    data_root = data_root.resolve()
    if not data_root.is_dir():
        return False, [
            qlog.ql(output_language, f"ISR 数据目录不存在：{data_root.as_posix()}", f"ISR data directory not found: {data_root.as_posix()}")
        ]

    bad_in = _require_isr_data_root_under_quant_isr_in(data_root, output_language)
    if bad_in:
        return False, [bad_in]

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if scheme_xlsx is None:
        return False, [
            qlog.ql(
                output_language,
                "ISR 分析须提供进样方案路径 scheme_xlsx（计划中 isr_scheme_xlsx）。",
                "ISR analysis requires scheme_xlsx (isr_scheme_xlsx from the plan).",
            )
        ]

    sx = Path(scheme_xlsx).expanduser().resolve()
    if not sx.is_file():
        return False, [qlog.pk_scheme_not_found(output_language, sx.as_posix())]

    if not _pk_data_root_has_mzml(data_root):
        return False, [
            qlog.ql(
                output_language,
                f"ISR：数据根须在所允许目录树下且根目录直接包含 .mzML：{data_root.as_posix()}",
                f"ISR: data root must be under the allowed tree and contain .mzML files: {data_root.as_posix()}",
            ),
            qlog.pk_mzml_hint(output_language),
        ]

    r_out = out_dir / "ISRBatch_result"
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

    br = _find_isr_result_csv_under_out(out_dir)
    if br is None:
        hint = _isr_result_csv_missing_hint(out_dir, output_language)
        err = [
            qlog.ql(
                output_language,
                f"ISR：在 {out_dir.as_posix()} 下未找到 result1.csv / result.csv "
                "（已搜索 ISRBatch_result、PKBatch_result 与输出根）。",
                f"ISR: result1.csv / result.csv not found under {out_dir.as_posix()} "
                "(searched ISRBatch_result, PKBatch_result, and output root).",
            ),
            qlog.ql(output_language, "请确认 R 已成功写入上述路径。", "Ensure R wrote the result CSV to one of the paths above."),
        ]
        if hint:
            err.append(hint)
        return False, notes + err

    fig_dir = out_dir / "Figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    notes.append(qlog.pk_pipeline_paths(output_language, lab, sx.as_posix(), br.as_posix()))
    try:
        res = run_ISR_evaluation_from_ISRbatch_scheme(
            scheme_xlsx=sx,
            result_csv=br,
            linear_sample_weight=linear_sample_weight,
            mrm_quartet=mrm_quartet,
            work_dir_for_mrm=out_dir,
            figure_dir=str(fig_dir),
            figure_stem="ISRBatch_linear",
            output_dir=out_dir,
            output_language=output_language,
        )
    except Exception as e:
        return False, notes + [
            qlog.ql(output_language, f"ISR 管线失败：{e}", f"ISR pipeline failed: {e}")
        ]

    if not res.get("ok"):
        return False, notes + [str(res.get("error", res))]

    for n in res.get("notes") or []:
        if n:
            notes.append(n)

    try:
        from ms_agent.quant.isr_report import render_isr_analyze_report_html

        rp = render_isr_analyze_report_html(
            out_dir=out_dir,
            scheme_xlsx=sx,
            result_csv=br,
            pipeline_result=res,
            output_language=output_language,
        )
        notes.append(qlog.pk_html_report(output_language, lab, rp.as_posix()))
    except Exception as e:
        notes.append(qlog.pk_html_report_failed(output_language, lab, str(e)))

    return True, notes
