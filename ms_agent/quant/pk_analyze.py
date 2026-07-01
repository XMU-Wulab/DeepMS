"""
药代分析（PKBatch）：线性测定浓度后绘制 **药时曲线**（各时间点跨受试者均值±标准差，error bar），不计算 NCA。

- ``process_batch`` / ``linear_range`` 等内联自 ``methodology_injection_result_analysis.py``；MRM 匹配见 ``quant/mrm_match.py``（±0.2 Da）。
- 上样表由 ``quant/PK上样方案.py`` 写回；药代分析**只读该上样方案 xlsx**（PKBatch），不读独立「PK 参数输入模板」。
- 入口：``run_pk_folder_nca``（进样方案 xlsx + ``pk_data_root`` 须在 ``quant_data/pk/data`` 下且根含 .mzML；
  R 固定写入 ``--out/quant/pk/results/PKBatch_result/``，药代计算**只读该 out 路径**的 ``result1.csv``）；
  单表管线：``run_pk_conc_time_curve_from_PKbatch_scheme``；**线性拟合权重与 MRM 四元组**由调用方从「PK分析输入模板.xlsx」解析后传入（见 ``ms_agent.quant.pk_report.load_pk_mrm_weight_from_scheme``）。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, List, Optional, Tuple
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from ms_agent.quant.mrm_match import process_batch
from ms_agent.quant.scheme_read import read_quant_injection_scheme_df
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.i18n import linear_range_description_text, normalize_lang, t

def _compute_linear_sample_weights(c, r, sample_weight):
    """
    返回 (weights, ok)。weights 为 None 表示等权 OLS；否则为与 c,r 等长的非负样本权。
    ok 为 False 时该权重方案不适用（如浓度或响应非正导致 1/x、1/y、ln 等无效）。
    """
    c = np.asarray(c, dtype=float).ravel()
    r = np.asarray(r, dtype=float).ravel()
    if len(c) != len(r):
        return None, False
    if sample_weight is None:
        return None, True
    if sample_weight == "1/x":
        if np.any(c <= 0) or np.any(~np.isfinite(c)):
            return None, False
        return 1.0 / c, True
    if sample_weight == "1/x2":
        if np.any(c <= 0) or np.any(~np.isfinite(c)):
            return None, False
        return 1.0 / (c ** 2), True
    if sample_weight == "1/y":
        if np.any(r <= 0) or np.any(~np.isfinite(r)):
            return None, False
        return 1.0 / r, True
    if sample_weight == "1/y2":
        if np.any(r <= 0) or np.any(~np.isfinite(r)):
            return None, False
        return 1.0 / (r ** 2), True
    if sample_weight == "lnx":
        if np.any(c <= 0) or np.any(~np.isfinite(c)):
            return None, False
        w = np.log(c)
        if np.any(~np.isfinite(w)):
            return None, False
        # sklearn 要求非负权重；对 0<c<1 时 ln(c)<0，抬到正小量
        w = np.maximum(w, 1e-12)
        return w, True
    if sample_weight == "lny":
        if np.any(r <= 0) or np.any(~np.isfinite(r)):
            return None, False
        w = np.log(r)
        if np.any(~np.isfinite(w)):
            return None, False
        w = np.maximum(w, 1e-12)
        return w, True
    return None, False


def _linear_regression_fit(
    injection_concentration,
    response,
    sample_weight=None,
    LLOQ_cutoff=20,
    other_cutoff=15,
    min_pass_ratio=0.75,
    min_points=6,
    lloq_strict_15=False,
    output_language: str = "zh",
):
    """
    lloq_strict_15: 若已剔除原最低浓度校正标样，则当前最低浓度档按 ±other_cutoff（15%）判定，
    不再按 LLOQ 的 ±20%。
    """
    c = np.asarray(injection_concentration, dtype=float)
    y_flat = np.asarray(response, dtype=float).ravel()
    weights, wok = _compute_linear_sample_weights(c, y_flat, sample_weight)
    if not wok:
        wsym = _linear_weight_label(sample_weight, output_language)
        raise ValueError(
            qlog.ql(
                output_language,
                f"样本权 {wsym} 与当前校正点数据不兼容",
                f"Sample weight {wsym} is incompatible with current calibration points",
            )
        )
    x = c.reshape(-1, 1)
    y = np.asarray(response).reshape(-1, 1)
    model = LinearRegression()
    model.fit(x, y, sample_weight=weights)
    slope = model.coef_[0][0]
    intercept = model.intercept_[0]
    r2 = model.score(x, y, sample_weight=weights)
    back_calculated = (y_flat - intercept) / slope
    bias_percent = (back_calculated - c) / c * 100
    min_c = np.min(c)
    pass_mask = np.zeros(len(bias_percent), dtype=bool)
    for i in range(len(bias_percent)):
        at_min = np.isclose(c[i], min_c, rtol=1e-12, atol=0.0)
        thresh = other_cutoff if (lloq_strict_15 and at_min) else (
            LLOQ_cutoff if at_min else other_cutoff
        )
        pass_mask[i] = abs(bias_percent[i]) <= thresh
    pass_ratio = np.sum(pass_mask) / len(pass_mask)
    lloq_val = float(min_c)
    uloq_val = float(np.max(c))
    result = {
        "model": model,
        "sample_weight": sample_weight,
        "slope": slope,
        "intercept": intercept,
        "r2": r2,
        "bias_percent": bias_percent,
        "pass_mask": pass_mask,
        "pass_ratio": pass_ratio,
        "LLOQ": lloq_val,
        "ULOQ": uloq_val,
        "lloq_strict_15": lloq_strict_15,
    }
    result["M10_pass"] = pass_ratio >= min_pass_ratio and np.sum(pass_mask) >= min_points
    return result

def _linear_weight_label_zh(sample_weight):
    if sample_weight is None:
        return "无权重（普通最小二乘）"
    if sample_weight == "1/x":
        return "加权最小二乘，权重 1/x"
    if sample_weight == "1/x2":
        return "加权最小二乘，权重 1/x²"
    if sample_weight == "1/y":
        return "加权最小二乘，权重 1/y"
    if sample_weight == "1/y2":
        return "加权最小二乘，权重 1/y²"
    if sample_weight == "lnx":
        return "加权最小二乘，权重 lnx"
    if sample_weight == "lny":
        return "加权最小二乘，权重 lny"
    return str(sample_weight)

def _linear_weight_label_en(sample_weight):
    if sample_weight is None:
        return "OLS (unweighted)"
    if sample_weight == "1/x":
        return "WLS, weight 1/x"
    if sample_weight == "1/x2":
        return "WLS, weight 1/x²"
    if sample_weight == "1/y":
        return "WLS, weight 1/y"
    if sample_weight == "1/y2":
        return "WLS, weight 1/y²"
    if sample_weight == "lnx":
        return "WLS, weight lnx"
    if sample_weight == "lny":
        return "WLS, weight lny"
    return str(sample_weight)

def _linear_excluded_coordinates(full_nominal, full_response, excluded_nominal_list):
    """根据原始校准点与被剔除的真实浓度，取回 (c, r) 便于在图上标出剔除点。"""
    if not excluded_nominal_list:
        return None, None
    c0 = np.asarray(full_nominal, dtype=float)
    r0 = np.asarray(full_response, dtype=float)
    ec, er = [], []
    for ex in excluded_nominal_list:
        mask = np.isclose(c0, float(ex), rtol=1e-9, atol=0.0)
        if not np.any(mask):
            continue
        idx = int(np.where(mask)[0][0])
        ec.append(float(c0[idx]))
        er.append(float(r0[idx]))
    if not ec:
        return None, None
    return np.asarray(ec, dtype=float), np.asarray(er, dtype=float)


def _plot_font_rc() -> dict[str, object]:
    """
    图形字体回退链：优先常见 CJK 字体，避免 Linux 上默认 DejaVu Sans 缺中文 glyph 警告。
    未命中时 matplotlib 会继续回退，不影响出图。
    """
    return {
        "font.family": "sans-serif",
        "font.sans-serif": [
            "Noto Sans CJK SC",
            "Source Han Sans SC",
            "WenQuanYi Zen Hei",
            "Microsoft YaHei",
            "PingFang SC",
            "SimHei",
            "Arial Unicode MS",
            "DejaVu Sans",
        ],
        "axes.unicode_minus": False,
    }

def _linear_weight_label(sample_weight, output_language: str = "zh"):
    if normalize_lang(output_language) == "en":
        return _linear_weight_label_en(sample_weight)
    return _linear_weight_label_zh(sample_weight)


def _save_linear_calibration_figure(
    c,
    r,
    slope,
    intercept,
    r2,
    out_path,
    title,
    status,
    weighting,
    excluded_c=None,
    excluded_r=None,
    analyte_display=None,
    is_display=None,
    output_language: str = "zh",
):
    """复用方法学模块中的校准曲线绘图（支持 output_language 双语标签）。"""
    from ms_agent.methodology.methodology_report import load_methodology_analysis_module

    mod = load_methodology_analysis_module()
    mod._save_linear_calibration_figure(
        c,
        r,
        slope,
        intercept,
        r2,
        out_path,
        title=title,
        status=status,
        weighting=weighting,
        excluded_c=excluded_c,
        excluded_r=excluded_r,
        analyte_display=analyte_display,
        is_display=is_display,
        output_language=output_language,
    )

def _linear_regression_fit_with_optional_rejection(
    injection_concentration,
    response,
    injection_orders,
    sample_weight=None,
    LLOQ_cutoff=20,
    other_cutoff=15,
    min_pass_ratio=0.75,
    min_points=6,
    output_language: str = "zh",
):
    """
    剔点重算（循环多轮）：每轮仅当「当前参与拟合的点数 n > min_points」且「恰有 1 个点不满足偏倚判据」时，
    剔除该点后重算；**只要本轮满足可剔条件即采纳本次剔除**，不因剔后汇总 M10 是否通过而拒绝采纳。
    方程、R²、逐针表与报告中的校准曲线均对应当前已剔除点集的最终拟合；最终是否「接受」由 linear_range 中
    汇总 M10（合格比例与合格点数）判定，不再单独要求最低浓度档逐针全过。
    剔除原最低浓度档后，剩余点中新的最低档按 ±other_cutoff（15%）判定 LLOQ 规则。
    """
    c = np.asarray(injection_concentration, dtype=float).copy()
    r = np.asarray(response, dtype=float).copy()
    orders = np.asarray(injection_orders, dtype=int).copy()
    excluded_detail: list = []

    last = _linear_regression_fit(
        c,
        r,
        sample_weight=sample_weight,
        LLOQ_cutoff=LLOQ_cutoff,
        other_cutoff=other_cutoff,
        min_pass_ratio=min_pass_ratio,
        min_points=min_points,
        lloq_strict_15=False,
        output_language=output_language,
    )
    n0 = len(c)
    n_fail0 = n0 - int(np.sum(last["pass_mask"]))
    eligible_start = n0 > min_points and n_fail0 == 1

    meta = {
        "first_fit_M10_pass": bool(last["M10_pass"]),
        "eligible_single_rejection": bool(eligible_start),
        "single_rejection_performed": False,
        "second_fit_M10_pass": None,
        "calibration_exclusion_rounds": 0,
    }

    max_rounds = max(n0 + 2, 32)
    for _ in range(max_rounds):
        n = len(c)
        pm = np.asarray(last["pass_mask"], dtype=bool)
        n_fail = n - int(np.sum(pm))
        if not (n > min_points and n_fail == 1):
            break

        fail_idx = int(np.where(~pm)[0][0])
        lloq_strict_15 = bool(np.isclose(c[fail_idx], np.min(c), rtol=1e-12, atol=0.0))

        c_try = np.delete(c, fail_idx)
        r_try = np.delete(r, fail_idx)
        orders_try = np.delete(orders, fail_idx)
        fit_try = _linear_regression_fit(
            c_try,
            r_try,
            sample_weight=sample_weight,
            LLOQ_cutoff=LLOQ_cutoff,
            other_cutoff=other_cutoff,
            min_pass_ratio=min_pass_ratio,
            min_points=min_points,
            lloq_strict_15=lloq_strict_15,
            output_language=output_language,
        )

        bp_pre = np.asarray(last["bias_percent"], dtype=float).ravel()[fail_idx]
        excluded_detail.append(
            {
                "injection_order": int(orders[fail_idx]),
                "nominal_concentration_ug_ml": float(c[fail_idx]),
                "response": float(r[fail_idx]),
                "bias_percent_before_exclusion": float(bp_pre)
                if np.isfinite(bp_pre)
                else float("nan"),
            }
        )
        c, r, orders = c_try, r_try, orders_try
        last = fit_try
        meta["single_rejection_performed"] = True
        meta["calibration_exclusion_rounds"] = int(meta["calibration_exclusion_rounds"]) + 1

    meta["second_fit_M10_pass"] = bool(last["M10_pass"])

    last["calibration_excluded_detail"] = excluded_detail
    last["calibration_excluded_nominal"] = [
        p["nominal_concentration_ug_ml"] for p in excluded_detail
    ]
    last["calibration_nominal"] = np.asarray(c, dtype=float)
    last["calibration_response"] = np.asarray(r, dtype=float)
    last["injection_orders"] = np.asarray(orders, dtype=int)
    last.update(meta)
    return last

def _attach_linear_report_fields(
    result, *, linear_acceptable: Optional[bool] = None, output_language: str = "zh"
):
    """附加报告用字段（回算表、平均准确度等）。linear_acceptable 默认取 result['M10_pass']。"""
    if linear_acceptable is None:
        linear_acceptable = bool(result.get("M10_pass"))
    c = result["calibration_nominal"]
    r = result["calibration_response"]
    orders = result["injection_orders"]
    slope = result["slope"]
    intercept = result["intercept"]
    pass_mask = result["pass_mask"]
    back = (r - intercept) / slope
    bias_percent = (back - c) / c * 100
    pts = []
    for i in range(len(c)):
        pts.append({
            "injection_order": int(orders[i]),
            "nominal_concentration_ug_ml": float(c[i]),
            "response": float(r[i]),
            "back_calculated": float(back[i]),
            "bias_percent": float(bias_percent[i]),
            "pass_m10_criterion": bool(pass_mask[i]),
            "excluded_from_fit": False,
        })
    for p in result.get("calibration_excluded_detail") or []:
        c_i = float(p["nominal_concentration_ug_ml"])
        r_i = float(p["response"])
        back_i = (r_i - intercept) / slope
        if c_i != 0:
            bias_i = (back_i - c_i) / c_i * 100
        else:
            bias_i = float("nan")
        pts.append({
            "injection_order": int(p["injection_order"]),
            "nominal_concentration_ug_ml": c_i,
            "response": r_i,
            "back_calculated": float(back_i),
            "bias_percent": float(bias_i),
            "pass_m10_criterion": False,
            "excluded_from_fit": True,
        })
    pts.sort(key=lambda x: x["injection_order"])
    result["calibration_points_detail"] = pts
    result["mean_accuracy_percent"] = float(np.mean(100.0 * back / c))
    result["n_calibration_points"] = int(len(c))
    wsym = _linear_weight_label(result["sample_weight"], output_language)
    result["weighting_description_zh"] = qlog.weighting_description(output_language, wsym)
    try:
        _lo = float(result["LLOQ"])
        _hi = float(result["ULOQ"])
    except (TypeError, ValueError):
        _lo = float("nan")
        _hi = float("nan")
    if np.isfinite(_lo) and np.isfinite(_hi):
        result["linear_range_description_zh"] = linear_range_description_text(
            output_language, _lo, _hi
        )
    else:
        result["linear_range_description_zh"] = linear_range_description_text(
            output_language, result["LLOQ"], result["ULOQ"]
        )
    result["linear_acceptable"] = bool(linear_acceptable)
    result["calibration_curve"] = {
        "slope": float(slope),
        "intercept": float(intercept),
        "r_squared": float(result["r2"]),
        "weighting_description_zh": result["weighting_description_zh"],
    }
    return result


### 至少75%的校正标样（且至少6个浓度水平）测定浓度在 ±15% (LLOQ为 ±20%) 内；
### 剔点：每轮仅当点数 > min_points 且恰 1 点不合格时可剔 1 个并重算；**循环**直至条件不满足。
### 整批是否「线性可接受」仅由汇总 M10 判定。
### **权重**：仅使用调用方传入的 ``sample_weight``（来自 PK分析输入模板），不在此模块内自动比较或切换权重。
### 若指定权重与当前浓度/响应不兼容（如 1/x 要求浓度全正），抛出 ``ValueError`` 由上层提示用户。
def linear_range(
    scheme_df,
    result_df,
    min_points=6,
    verbose=False,
    figure_dir=None,
    figure_stem=None,
    *,
    sample_weight,
    output_language: str = "zh",
):
    cal_df = scheme_df[scheme_df["样品类型"] == "校正标样"].copy()
    injection_orders = cal_df["进样顺序"].values.astype(int)
    injection_concentration = cal_df["浓度 (μg/mL)"].values
    response = result_df.iloc[injection_orders - 1]["Ratio"].values
    c0 = np.asarray(injection_concentration, dtype=float).ravel()
    r0 = np.asarray(response, dtype=float).ravel()

    _, wok = _compute_linear_sample_weights(c0, r0, sample_weight)
    if not wok or len(c0) == 0:
        wsym_err = _linear_weight_label(sample_weight, output_language)
        raise ValueError(
            qlog.ql(
                output_language,
                f"指定的线性权重 {wsym_err} 与当前校正标样数据不兼容"
                f"（如 1/x、1/x² 要求真实浓度全为正；1/y 类要求响应全为正）。",
                f"Specified linear weight {wsym_err} is incompatible with current calibration data "
                f"(e.g. 1/x, 1/x² require all nominal concentrations positive; 1/y weights require all responses positive).",
            )
        )
    fit0 = _linear_regression_fit(
        c0,
        r0,
        sample_weight=sample_weight,
        LLOQ_cutoff=20,
        other_cutoff=15,
        min_pass_ratio=0.75,
        min_points=min_points,
        lloq_strict_15=False,
        output_language=output_language,
    )
    best_r2 = float(fit0["r2"])
    best_n_pass = int(np.sum(fit0["pass_mask"]))

    result = _linear_regression_fit_with_optional_rejection(
        injection_concentration,
        response,
        injection_orders,
        sample_weight=sample_weight,
        min_points=min_points,
        output_language=output_language,
    )
    accept = bool(result["M10_pass"])

    out = _attach_linear_report_fields(result, linear_acceptable=accept, output_language=output_language)
    out["M10_pass"] = accept
    out["weighting_attempts"] = []
    out["selected_sample_weight"] = sample_weight
    out["selected_n_pass_first_fit_all_points"] = best_n_pass
    out["selected_r2_first_fit_all_points"] = float(best_r2) if np.isfinite(best_r2) else float("nan")
    wsym_sel = _linear_weight_label(sample_weight, output_language)
    out["weighting_selection_zh"] = qlog.ql(
        output_language,
        f"线性拟合权重（PK分析输入模板）：{wsym_sel}"
        f"（全点初拟合合格点数={best_n_pass}，加权 R²={best_r2:.4f}）。",
        f"Linearity fit weight (PK input template): {wsym_sel} "
        f"(initial all-point pass count={best_n_pass}, weighted R²={best_r2:.4f}).",
    )
    if "calibration_curve" in out:
        out["calibration_curve"]["weighting_selection_zh"] = out["weighting_selection_zh"]

    excl = out.get("calibration_excluded_nominal") or []
    if not accept:
        out["failure_summary_zh"] = qlog.linear_failure_summary(output_language)
        out["unweighted_display"] = {
            "slope": float(out["slope"]),
            "intercept": float(out["intercept"]),
            "r2": float(out["r2"]),
            "LLOQ": float(out["LLOQ"]),
            "ULOQ": float(out["ULOQ"]),
            "calibration_points_detail": out.get("calibration_points_detail") or [],
            "mean_accuracy_percent": float(out.get("mean_accuracy_percent", float("nan"))),
            "weighting_description_zh": str(out.get("weighting_description_zh") or ""),
        }
        fig_status = qlog.fig_status_linear_fail(output_language)
    else:
        fig_status = qlog.fig_status_linear_pass(output_language)

    if figure_dir and figure_stem:
        cn = np.asarray(out["calibration_nominal"], dtype=float).ravel()
        cr = np.asarray(out["calibration_response"], dtype=float).ravel()
        if len(cn) > 0 and np.isfinite(float(out["slope"])) and np.isfinite(float(out["intercept"])):
            os.makedirs(figure_dir, exist_ok=True)
            out_path = os.path.join(figure_dir, f"{figure_stem}.png")
            exc_c, exc_r = _linear_excluded_coordinates(injection_concentration, response, excl)
            title = (
                figure_stem.replace("_linear", "").replace("_", " ").strip()
                + (" " if normalize_lang(output_language) == "en" else "")
                + (
                    "Calibration Curve"
                    if normalize_lang(output_language) == "en"
                    else " 校准曲线"
                )
            )
            _save_linear_calibration_figure(
                cn,
                cr,
                float(out["slope"]),
                float(out["intercept"]),
                float(out["r2"]),
                out_path,
                title=title,
                status=fig_status,
                weighting=_linear_weight_label(out.get("sample_weight"), output_language),
                excluded_c=exc_c,
                excluded_r=exc_r,
                output_language=output_language,
            )
            out["linear_calibration_figure_path"] = os.path.join("Figures", f"{figure_stem}.png")

    return out


def calculate_back_calculated(response, slope, intercept):
    response_array = np.asarray(response)
    back_calculated = (response_array - intercept) / slope
    return back_calculated


def _get_batch_figure_dir(batch_dir):
    return os.path.join(batch_dir, "figures")

def _collect_peak_figures(batch_dir, file_names, ac_peak_indices, is_peak_indices):
    figure_dir = _get_batch_figure_dir(batch_dir)
    figure_ac = []
    figure_is = []
    for sample_name, ac_peak_index, is_peak_index in zip(
        file_names,
        ac_peak_indices,
        is_peak_indices
    ):
        sample_name = str(sample_name)
        ac_path = None
        is_path = None
        
        if not pd.isna(ac_peak_index):
            ac_peak_index = int(ac_peak_index)
            candidate_ac_path = os.path.join(figure_dir, f"{sample_name}-peak{ac_peak_index}.png")
            if os.path.exists(candidate_ac_path):
                ac_path = candidate_ac_path
        
        if not pd.isna(is_peak_index):
            is_peak_index = int(is_peak_index)
            candidate_is_path = os.path.join(figure_dir, f"{sample_name}-peak{is_peak_index}.png")
            if os.path.exists(candidate_is_path):
                is_path = candidate_is_path
        
        figure_ac.append(ac_path)
        figure_is.append(is_path)
    
    return pd.DataFrame({
        "figure_AC": figure_ac,
        "figure_IS": figure_is
    })

def extract_item(scheme_df, result_df, item, linear_equation, match_type="Exact", batch_dir=None, collect_figures=True):
    if match_type == "Exact":
        item_df = scheme_df[scheme_df["样品类型"] == item].copy()
    else:
        item_df = scheme_df[scheme_df["样品类型"].str.contains(item, na=False)].copy()
    
    selected_rows = result_df.iloc[item_df["进样顺序"].values - 1].reset_index(drop=True).copy()
    result = pd.DataFrame({
        "items": item_df["样品类型"].values,
        "detail": item_df["ICH M10要求与说明"].values,
        "injection_orders": item_df["进样顺序"].values,
        "injection_concentration": item_df["浓度 (μg/mL)"].values,
        "file": selected_rows["file"].values,
        "PeakArea_AC": selected_rows["PeakArea_AC"].values,
        "PeakArea_IS": selected_rows["PeakArea_IS"].values,
        "Response": selected_rows["Ratio"].values,
        "Back_concentration": calculate_back_calculated(
            selected_rows["Ratio"],
            linear_equation["slope"],
            linear_equation["intercept"]
        ),
        "AC_peak_index": selected_rows["AC_peak_index"].values,
        "IS_peak_index": selected_rows["IS_peak_index"].values
    })
    result["PeakArea_AC"] = result["PeakArea_AC"].fillna(0.0)
    result["PeakArea_IS"] = result["PeakArea_IS"].fillna(0.0)
    if collect_figures and batch_dir is not None:
        figure_df = _collect_peak_figures(
            batch_dir,
            result["file"].values,
            result["AC_peak_index"].values,
            result["IS_peak_index"].values
        )
        result = pd.concat([result, figure_df], axis=1)
    return result


def resolve_unknown_pk_ratio_conc(
    row: pd.Series,
) -> Optional[tuple[float, float, str, bool]]:
    """
    未知样品单针：解析峰面积比与回算浓度。

    - 有有效 Ratio → 使用 ``Back_concentration``（负值截断为 0）。
    - 内标峰有效、待测物未检出（Ratio 无效）→ ``ratio=0``, ``conc=0``，
      ``conc_flag=no_ac_peak``。
    - 内标亦无效 → 返回 ``None``（跳过该针）。

    返回 ``(ratio, conc, conc_flag, neg_clamped)`` 或 ``None``。
    """
    ratio_raw = row["Response"] if "Response" in row.index else np.nan
    try:
        ratio = float(ratio_raw) if pd.notna(ratio_raw) else float("nan")
    except (TypeError, ValueError):
        ratio = float("nan")

    if np.isfinite(ratio):
        try:
            pa_is = float(row["PeakArea_IS"]) if pd.notna(row.get("PeakArea_IS")) else 0.0
        except (TypeError, ValueError):
            pa_is = 0.0
        ac_idx = row["AC_peak_index"] if "AC_peak_index" in row.index else np.nan
        ac_peak_missing = ac_idx is None or pd.isna(ac_idx)
        if ratio == 0.0 and ac_peak_missing and pa_is > 0.0 and np.isfinite(pa_is):
            return 0.0, 0.0, "no_ac_peak", False

        conc_raw = row["Back_concentration"] if "Back_concentration" in row.index else np.nan
        try:
            conc = float(conc_raw) if pd.notna(conc_raw) else float("nan")
        except (TypeError, ValueError):
            conc = float("nan")
        if not np.isfinite(conc):
            return None
        neg_clamped = conc < 0.0
        if neg_clamped:
            conc = 0.0
        return ratio, conc, "quantified", neg_clamped

    try:
        pa_is = float(row["PeakArea_IS"]) if pd.notna(row.get("PeakArea_IS")) else 0.0
    except (TypeError, ValueError):
        pa_is = 0.0
    if pa_is > 0.0 and np.isfinite(pa_is):
        return 0.0, 0.0, "no_ac_peak", False
    return None


def _pk_calibrator_sample_mask(type_series: pd.Series) -> pd.Series:
    """校正标样行：``校正标样`` 或 ``CSS1``…``CSSn``（与 PKBatch 模板一致）。"""
    t = type_series.astype(str).str.strip()
    return (t == "校正标样") | t.str.match(r"^CSS\d+$", case=False, na=False)


def _pk_peak_means_at_min_css_nominal(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    n_res: int,
    notes: list[str],
    *,
    output_language: str = "zh",
) -> tuple[bool, Optional[float], Optional[float], Optional[float]]:
    """
    双空白/零浓度参考：取方案中 **CSS 最低真实浓度档**（校正标样或 CSSn）对应进样的
    待测物、内标峰面积算术均值（不用单独 LLOQ 质控针）。

    返回 ``(ok, nominal_ug_ml_used, peak_ac_mean, peak_is_mean)``；无有效档时 ``ok=False``。
    """
    sub = scheme_df.loc[_pk_calibrator_sample_mask(scheme_df["样品类型"])].copy()
    keep_idx: list[Any] = []
    for idx, srow in sub.iterrows():
        try:
            inj = int(srow["进样顺序"])
        except (TypeError, ValueError):
            notes.append(qlog.css_injection_invalid(output_language, srow.get("进样顺序", "?")))
            continue
        if inj < 1 or inj > n_res:
            notes.append(qlog.injection_order_oob(output_language, "[校正标样/CSS]", inj))
            continue
        keep_idx.append(idx)
    sub = sub.loc[keep_idx] if keep_idx else sub.iloc[0:0]
    if sub.empty:
        return False, None, None, None
    conc = pd.to_numeric(sub["浓度 (μg/mL)"], errors="coerce")
    cvals = np.asarray(conc, dtype=float)
    pos = cvals[np.isfinite(cvals) & (cvals > 0)]
    if pos.size == 0:
        return False, None, None, None
    min_c = float(np.min(pos))
    m = np.isfinite(cvals) & np.isclose(cvals, min_c, rtol=0.0, atol=1e-9 * max(1.0, abs(min_c)))
    at_min = sub.loc[m]
    if at_min.empty:
        return False, None, None, None
    ac_list: list[float] = []
    is_list: list[float] = []
    for _, srow in at_min.iterrows():
        inj = int(srow["进样顺序"])
        row = result_df.iloc[inj - 1]
        try:
            ac = float(row["PeakArea_AC"]) if pd.notna(row.get("PeakArea_AC")) else float("nan")
        except (TypeError, ValueError):
            ac = float("nan")
        try:
            isp = float(row["PeakArea_IS"]) if pd.notna(row.get("PeakArea_IS")) else float("nan")
        except (TypeError, ValueError):
            isp = float("nan")
        ac_list.append(ac)
        is_list.append(isp)
    ac_mean = float(np.nanmean(np.asarray(ac_list, dtype=float)))
    is_mean = float(np.nanmean(np.asarray(is_list, dtype=float)))
    ok = bool(np.isfinite(ac_mean) and np.isfinite(is_mean))
    return ok, min_c, ac_mean if ok else None, is_mean if ok else None


def _filter_scheme_valid_injection_orders(
    scheme_df: pd.DataFrame,
    *,
    n_res: int,
    notes: list[str],
    sample_types: tuple[str, ...],
    label: str,
    output_language: str = "zh",
) -> pd.DataFrame:
    """按进样顺序有效性筛行（与药代未知样品预筛逻辑一致）。"""
    sub = scheme_df[scheme_df["样品类型"].isin(sample_types)].copy()
    keep_idx: list[Any] = []
    for idx, srow in sub.iterrows():
        try:
            inj = int(srow["进样顺序"])
        except (TypeError, ValueError):
            notes.append(qlog.injection_order_invalid(output_language, label, srow.get("进样顺序", "?")))
            continue
        if inj < 1 or inj > n_res:
            notes.append(qlog.injection_order_oob(output_language, label, inj))
            continue
        keep_idx.append(idx)
    return sub.loc[keep_idx] if keep_idx else sub.iloc[0:0]


def _filter_scheme_valid_injection_contains(
    scheme_df: pd.DataFrame,
    *,
    n_res: int,
    notes: list[str],
    item_contains: str,
    label: str,
    output_language: str = "zh",
) -> pd.DataFrame:
    """``样品类型`` 含指定子串的行，且进样顺序合法（对应 ``extract_item`` 的 Not Exact 用法）。"""
    sub = scheme_df[scheme_df["样品类型"].str.contains(item_contains, na=False)].copy()
    keep_idx: list[Any] = []
    for idx, srow in sub.iterrows():
        try:
            inj = int(srow["进样顺序"])
        except (TypeError, ValueError):
            notes.append(qlog.injection_order_invalid(output_language, label, srow.get("进样顺序", "?")))
            continue
        if inj < 1 or inj > n_res:
            notes.append(qlog.injection_order_oob(output_language, label, inj))
            continue
        keep_idx.append(idx)
    return sub.loc[keep_idx] if keep_idx else sub.iloc[0:0]


_QC_TYPE_ORDER_PK = ("LQC", "MQC", "HQC")


def _pk_qc_sorted_type_labels(series: pd.Series) -> list[str]:
    raw = {str(x).strip() for x in series.tolist() if x is not None and str(x).strip()}
    def _k(t: str) -> int:
        try:
            return _QC_TYPE_ORDER_PK.index(t)
        except ValueError:
            return 99

    return sorted(raw, key=_k)


def _pk_qc_level_fail_messages(
    level_failures: list[tuple[Optional[float], list[str]]],
    output_language: str = "zh",
) -> str:
    """
    各「浓度档」未满足 ≥50% 准确度时的说明（不写「存在真实浓度档：」类笼统句）。
    ``level_failures`` 每项为 (真实浓度 μg/mL，失败桶内出现的 LQC/MQC/HQC 标签；``None`` 表示无效/缺失真实浓度桶）。
    """
    fragments: list[str] = []
    for nom_v, qtypes in level_failures:
        if nom_v is None:
            if len(qtypes) == 1:
                fragments.append(
                    t(
                        output_language,
                        f"{qtypes[0]} 浓度档内因真实浓度无效或缺失，不足 50% 的 QC 针次满足 ±15% 要求。",
                        f"At {qtypes[0]} level, fewer than 50% of QC injections met ±15% accuracy "
                        f"due to invalid or missing nominal concentration.",
                    )
                )
            elif len(qtypes) > 1:
                joined = "、".join(qtypes)
                fragments.append(
                    t(
                        output_language,
                        f"{joined} 浓度档内因真实浓度无效或缺失，不足 50% 的 QC 针次满足 ±15% 要求。",
                        f"At levels {', '.join(qtypes)}, fewer than 50% of QC injections met ±15% accuracy "
                        f"due to invalid or missing nominal concentration.",
                    )
                )
            else:
                fragments.append(
                    t(
                        output_language,
                        "真实浓度无效或缺失的 QC 针次中，不足 50% 满足 ±15% 要求。",
                        "Among QC injections with invalid or missing nominal concentration, fewer than 50% met ±15% accuracy.",
                    )
                )
        else:
            fmt = f"{float(nom_v):.2f}"
            if len(qtypes) == 1:
                fragments.append(
                    t(
                        output_language,
                        f"{qtypes[0]} 浓度档内不足 50% 的 QC 针次满足 ±15% 要求。",
                        f"At {qtypes[0]} level, fewer than 50% of QC injections met ±15% accuracy.",
                    )
                )
            else:
                joined = "、".join(qtypes)
                fragments.append(
                    t(
                        output_language,
                        f"真实浓度 {fmt} μg/mL 档（{joined}）内不足 50% 的 QC 针次满足 ±15% 要求。",
                        f"At nominal {fmt} μg/mL ({', '.join(qtypes)}), fewer than 50% of QC injections met ±15% accuracy.",
                    )
                )
    if not fragments:
        return t(
            output_language,
            "各真实浓度档或质控类型中，存在不足 50% 的 QC 针次满足 ±15% 要求的情况。",
            "At one or more nominal levels or QC types, fewer than 50% of QC injections met ±15% accuracy.",
        )
    sep = "; " if normalize_lang(output_language) == "en" else "；"
    prefix = "Moreover, " if normalize_lang(output_language) == "en" else "而且"
    return prefix + sep.join(fragments)


def _evaluate_pk_lmh_qc_accuracy(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    linear_eq: dict[str, Any],
    batch_dir: str,
    notes: list[str],
    *,
    output_language: str = "zh",
) -> tuple[bool, dict[str, Any]]:
    """
    LQC/MQC/HQC：与 ``methodology_injection_result_analysis.py`` Batch2 一致——准确度标示值 ±15%（85–115%），
    全体 ≥2/3、各真实浓度档 ≥50%。
    """
    n_res = len(result_df)
    qc_type_results: dict[str, Any] = {}
    qc_frames: list[pd.DataFrame] = []

    for qname in ("LQC", "MQC", "HQC"):
        sub = _filter_scheme_valid_injection_orders(
            scheme_df,
            n_res=n_res,
            notes=notes,
            sample_types=(qname,),
            label=f"[QC {qname}]",
            output_language=output_language,
        )
        part = extract_item(
            sub,
            result_df,
            qname,
            linear_eq,
            match_type="Exact",
            batch_dir=batch_dir,
            collect_figures=True,
        )
        if part.empty:
            qc_type_results[qname] = {
                "n": 0,
                "accuracy": [],
                "accuracy_pass": [],
                "figures": [],
            }
            continue

        part = part.copy()
        part["Nominal_concentration"] = pd.to_numeric(part["injection_concentration"], errors="coerce")
        part["Back_concentration"] = np.asarray(
            calculate_back_calculated(
                part["Response"],
                linear_eq["slope"],
                linear_eq["intercept"],
            ),
            dtype=float,
        )
        part["Accuracy"] = np.where(
            part["Nominal_concentration"] > 0,
            (part["Back_concentration"] / part["Nominal_concentration"]) * 100.0,
            np.nan,
        )
        part["Accuracy_pass"] = (part["Accuracy"] >= 85.0) & (part["Accuracy"] <= 115.0)

        qc_type_results[qname] = {
            "n": int(part.shape[0]),
            "accuracy": [float(x) if pd.notna(x) else None for x in part["Accuracy"]],
            "accuracy_pass": part["Accuracy_pass"].astype(bool).tolist(),
            "figures": part[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
            if "figure_AC" in part.columns
            else [],
        }
        part["qc_type"] = qname
        qc_frames.append(part)

    if not qc_frames:
        detail: dict[str, Any] = {
            "qc_pass": False,
            "error_zh": qlog.pk_lmh_qc_not_found(output_language),
            "per_qc_type": qc_type_results,
            "qc_detail_records": [],
        }
        return False, detail

    qc_all = pd.concat(qc_frames, ignore_index=True)
    nom = pd.to_numeric(qc_all["Nominal_concentration"], errors="coerce")
    acc = pd.to_numeric(qc_all["Accuracy"], errors="coerce")
    acc_pass_sr = qc_all["Accuracy_pass"].fillna(False)
    acc_arr = np.asarray(acc, dtype=float)
    valid = nom.notna() & (nom > 0) & acc.notna() & np.isfinite(acc_arr)
    valid_b = np.asarray(valid, dtype=bool)
    pass_each = valid_b & np.asarray(acc_pass_sr, dtype=bool)

    n_total = int(qc_all.shape[0])
    n_pass = int(np.sum(pass_each))
    if n_total == 0:
        detail = {
            "qc_pass": False,
            "error_zh": qlog.pk_lmh_qc_no_data(output_language),
            "per_qc_type": qc_type_results,
            "qc_detail_records": [],
        }
        return False, detail

    two_thirds_ok = (3 * n_pass) >= (2 * n_total)

    nom_key = np.round(np.asarray(nom, dtype=float), 10)
    per_nominal: list[dict[str, Any]] = []
    all_levels_ok = True
    level_failures: list[tuple[Optional[float], list[str]]] = []
    invalid_nom = ~valid_b
    if np.any(invalid_nom):
        inv_mask = np.asarray(invalid_nom, dtype=bool)
        n_g = int(np.sum(inv_mask))
        n_pg = int(np.sum(pass_each & inv_mask))
        level_ok_inv = (2 * n_pg) >= n_g
        per_nominal.append(
            {
                "nominal_ug_ml": None,
                "n": n_g,
                "n_pass": n_pg,
                "pass_ratio": (n_pg / n_g) if n_g else 0.0,
                "pass_at_least_50pct": bool(level_ok_inv),
            }
        )
        if not level_ok_inv:
            all_levels_ok = False
            level_failures.append((None, _pk_qc_sorted_type_labels(qc_all.loc[inv_mask, "qc_type"])))

    for key in sorted(set(nom_key[~np.isnan(nom_key)].tolist())):
        mask_b = nom_key == key
        n_g = int(np.sum(mask_b))
        if n_g == 0:
            continue
        n_pg = int(np.sum(pass_each & mask_b))
        level_ok = (2 * n_pg) >= n_g
        per_nominal.append(
            {
                "nominal_ug_ml": float(key),
                "n": n_g,
                "n_pass": n_pg,
                "pass_ratio": (n_pg / n_g) if n_g else 0.0,
                "pass_at_least_50pct": bool(level_ok),
            }
        )
        if not level_ok:
            all_levels_ok = False
            m_b = np.asarray(mask_b, dtype=bool)
            level_failures.append((float(key), _pk_qc_sorted_type_labels(qc_all.loc[m_b, "qc_type"])))

    qc_pass = bool(two_thirds_ok and all_levels_ok)
    rec_cols = [
        c
        for c in (
            "qc_type",
            "items",
            "injection_orders",
            "Nominal_concentration",
            "Response",
            "Back_concentration",
            "Accuracy",
            "Accuracy_pass",
            "figure_AC",
            "figure_IS",
        )
        if c in qc_all.columns
    ]
    qc_detail_records = qc_all[rec_cols].to_dict(orient="records")
    detail = {
        "qc_pass": qc_pass,
        "n_qc_total": n_total,
        "n_qc_pass": n_pass,
        "fraction_pass": n_pass / n_total,
        "pass_at_least_two_thirds": two_thirds_ok,
        "per_nominal_level": per_nominal,
        "pass_each_nominal_50pct": all_levels_ok,
        "per_qc_type": qc_type_results,
        "qc_detail_records": qc_detail_records,
    }
    if not qc_pass:
        parts = []
        if not two_thirds_ok:
            parts.append(
                t(
                    output_language,
                    f"全体 QC 准确度在真实值±15%（85–115%）内的比例不足 2/3（当前 {n_pass}/{n_total}）。",
                    f"Overall QC accuracy within ±15% of nominal (85–115%) was below two-thirds ({n_pass}/{n_total}).",
                )
            )
        if not all_levels_ok:
            parts.append(_pk_qc_level_fail_messages(level_failures, output_language))
        detail["error_zh"] = "".join(parts)

    return qc_pass, detail


def evaluate_pk_pre_unknown_acceptance(
    scheme_df: pd.DataFrame,
    result_df: pd.DataFrame,
    linear_eq: dict[str, Any],
    batch_dir: str,
    *,
    notes: Optional[list[str]] = None,
    output_language: str = "zh",
) -> tuple[bool, dict[str, Any]]:
    """
    药代分析前质控（与上样结果分析不完全一致处已标注）：

    - **双空白基质 / 零浓度样品**：仅作**逐针数据摘录**（可选）；**不以该限度判定整批成败**。
      参考限度用 **校正标样（``校正标样`` 或 ``CSSn``）最低真实浓度档** 的待测物/内标峰面积均值（20% / 5%）；
      无有效最低档时仅摘录、不附限度列。
    - **LQC/MQC/HQC**：仍按 ``_evaluate_pk_lmh_qc_accuracy`` 计算 ``qc_pass`` 与 ``error_zh``；
      **不阻断**后续未知样品回算（由调用方决定是否继续）。
    """
    notes = notes if notes is not None else []
    n_res = len(result_df)
    detail: dict[str, Any] = {}

    css_ref_ok, css_nom_u, css_ac_m, css_is_m = _pk_peak_means_at_min_css_nominal(
        scheme_df, result_df, n_res, notes, output_language=output_language
    )
    if css_ref_ok:
        lim_ac = float(css_ac_m)
        lim_is = float(css_is_m)
    else:
        lim_ac = float("nan")
        lim_is = float("nan")
    limits_ok = bool(css_ref_ok)
    detail["blank_limit_peak_ref"] = (
        {
            "source": "min_css_calibrator",
            "nominal_ug_ml": float(css_nom_u),
            "PeakArea_AC_mean": float(css_ac_m),
            "PeakArea_IS_mean": float(css_is_m),
        }
        if css_ref_ok
        else {"source": None}
    )

    blank_sub = _filter_scheme_valid_injection_contains(
        scheme_df,
        n_res=n_res,
        notes=notes,
        item_contains="双空白基质",
        label="[双空白基质]",
        output_language=output_language,
    )
    blank_df = extract_item(
        blank_sub,
        result_df,
        "双空白基质",
        linear_eq,
        match_type="Not Exact",
        batch_dir=batch_dir,
        collect_figures=True,
    )
    blank_records: list[dict[str, Any]] = []
    if not blank_df.empty:
        blank_df = blank_df.copy()
        blank_df["matrix_id"] = blank_df["items"].astype(str).str.extract(r"(来源\d+)")[0]
        if limits_ok:
            blank_df["AC_limit"] = 0.20 * lim_ac
            blank_df["IS_limit"] = 0.05 * lim_is
            blank_df["AC_pass"] = blank_df["PeakArea_AC"] <= blank_df["AC_limit"]
            blank_df["IS_pass"] = blank_df["PeakArea_IS"] <= blank_df["IS_limit"]
            blank_df["Pass"] = blank_df["AC_pass"] & blank_df["IS_pass"]
            bcols = [
                c
                for c in (
                    "matrix_id",
                    "injection_orders",
                    "PeakArea_AC",
                    "PeakArea_IS",
                    "AC_limit",
                    "IS_limit",
                    "AC_pass",
                    "IS_pass",
                    "Pass",
                    "figure_AC",
                    "figure_IS",
                )
                if c in blank_df.columns
            ]
        else:
            bcols = [
                c
                for c in (
                    "matrix_id",
                    "injection_orders",
                    "PeakArea_AC",
                    "PeakArea_IS",
                    "figure_AC",
                    "figure_IS",
                )
                if c in blank_df.columns
            ]
        blank_records = blank_df[bcols].to_dict(orient="records")
    dbl_eval = not blank_df.empty and limits_ok
    dbl_pass = bool(blank_df["Pass"].all()) if dbl_eval else True
    detail["double_blank_matrix"] = {
        "n": int(len(blank_df)),
        "evaluated": dbl_eval,
        "pass_all": dbl_pass,
        "results": blank_records,
    }

    zero_sub = _filter_scheme_valid_injection_orders(
        scheme_df,
        n_res=n_res,
        notes=notes,
        sample_types=("零浓度样品",),
        label="[零浓度样品]",
        output_language=output_language,
    )
    zero_df = extract_item(
        zero_sub,
        result_df,
        "零浓度样品",
        linear_eq,
        match_type="Exact",
        batch_dir=batch_dir,
        collect_figures=True,
    )
    zero_records: list[dict[str, Any]] = []
    if not zero_df.empty:
        zero_df = zero_df.copy()
        if limits_ok:
            zero_df["AC_limit"] = 0.20 * lim_ac
            zero_df["AC_pass"] = zero_df["PeakArea_AC"] <= zero_df["AC_limit"]
            zero_df["Pass"] = zero_df["AC_pass"]
            zcols = [
                c
                for c in (
                    "injection_orders",
                    "PeakArea_AC",
                    "PeakArea_IS",
                    "AC_limit",
                    "AC_pass",
                    "Pass",
                    "figure_AC",
                    "figure_IS",
                )
                if c in zero_df.columns
            ]
        else:
            zcols = [
                c
                for c in (
                    "injection_orders",
                    "PeakArea_AC",
                    "PeakArea_IS",
                    "figure_AC",
                    "figure_IS",
                )
                if c in zero_df.columns
            ]
        zero_records = zero_df[zcols].to_dict(orient="records")
    z_eval = not zero_df.empty and limits_ok
    z_pass = bool(zero_df["Pass"].all()) if z_eval else True
    detail["zero_concentration"] = {
        "n": int(len(zero_df)),
        "evaluated": z_eval,
        "pass_all": z_pass,
        "results": zero_records,
    }

    detail["lloq_reference_ok"] = limits_ok
    detail["blank_zero_detail_records"] = [
        *[{"gate": "double_blank_matrix", **r} for r in blank_records],
        *[{"gate": "zero_concentration", **r} for r in zero_records],
    ]

    lmh_ok, lmh_detail = _evaluate_pk_lmh_qc_accuracy(
        scheme_df, result_df, linear_eq, batch_dir, notes, output_language=output_language
    )
    detail.update(lmh_detail)
    detail["qc_pass"] = bool(lmh_ok)
    if not lmh_ok:
        if not detail.get("error_zh"):
            detail["error_zh"] = lmh_detail.get("error_zh") or qlog.pk_lmh_qc_fail(output_language)
        return False, detail

    return True, detail


# 进样方案固定列名：药代血样在该列以「受试者n，T = 0.0 h」等形式给出时刻（全角逗号、全角等号在解析时归一化）
_ICH_M10_COL = "ICH M10要求与说明"


def _ich_m10_cell_text(row: pd.Series) -> str:
    if _ICH_M10_COL not in row.index or pd.isna(row[_ICH_M10_COL]):
        return ""
    return str(row[_ICH_M10_COL]).strip()


def _parse_time_hours(row: pd.Series, output_language: str = "zh") -> tuple[Optional[float], str]:
    """药代时刻仅从「ICH M10要求与说明」解析 ``T = 0.0 h``（如「受试者1，T = 1.0 h」）。"""
    ich = _ich_m10_cell_text(row).replace("，", ",").replace("＝", "=")
    if ich:
        m = re.search(r"[Tt]\s*=\s*(\d+(?:\.\d+)?)\s*h\b", ich, re.I)
        if m:
            return float(m.group(1)), ""
    return None, t(
        output_language,
        "无法解析采样时间：请在「ICH M10要求与说明」列按「受试者n，T = 0.0 h」形式填写时刻。",
        "Cannot parse sampling time: use “Subject n, T = 0.0 h” in the ICH M10 column.",
    )


def _parse_subject_id(row: pd.Series) -> Optional[str]:
    """受试者编号仅从「ICH M10要求与说明」解析，如「受试者1，T = 0.0 h」「受试者2，T = 0.0 h」。"""
    ich = _ich_m10_cell_text(row).replace("，", ",")
    if not ich:
        return None
    m = re.search(r"受试者\s*(\d+)", ich)
    if m:
        return m.group(1)
    m = re.search(r"Subject\s*(\d+)", ich, re.I)
    if m:
        return m.group(1)
    return None


def _plot_pk_conc_time_figure(
    prep: pd.DataFrame,
    png_path: str | Path,
    *,
    title: str = "Concentration-time profile (pooled subjects, mean + SD)",
    concentration_unit: str = "μg/mL",
) -> None:
    """
    按时间点合并所有受试者：各 ``time_h`` 上对 ``conc_ug_ml`` 取算术均值，误差条为样本标准差（ddof=1）；
    仅 1 个观测时标准差为 NaN，误差条长度按 0 处理。单条 ``errorbar`` 连线。
    误差条仅向上（+SD），不向下延伸，避免低浓度区下半段误差条压到 0 轴以下。
    **图中坐标轴、标题、图例使用英文**（便于论文/英文材料直接引用）。
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    png_path = Path(png_path).resolve()
    png_path.parent.mkdir(parents=True, exist_ok=True)
    # 与线性图统一的版式比例（字体/图例/网格/导出 dpi）
    _report_body_pt = 22.0 * 72.0 / 96.0
    _plot_pt = (_report_body_pt / 5.2) * 0.82
    _axis_title_pt = (_plot_pt * 2.45) * 0.82
    _tick_pt = max(11.0, _plot_pt * 2.32) * 0.82
    _legend_pt = max(11.6, _axis_title_pt * 1.12, _tick_pt * 1.04) * 0.82
    _heading_pt = (_axis_title_pt * 1.14) * 1.10
    _legend_compact_pt = _legend_pt * 0.68
    _plot_area_scale = 0.6 * 0.9
    _rc = {
        "font.size": _plot_pt,
        "axes.titlesize": _axis_title_pt,
        "axes.labelsize": _axis_title_pt,
        "axes.titlepad": 8,
        "xtick.labelsize": _tick_pt,
        "ytick.labelsize": _tick_pt,
        "legend.fontsize": _legend_pt,
    }
    _rc.update(_plot_font_rc())
    with matplotlib.rc_context(_rc):
        fig, ax = plt.subplots(
            figsize=(6.15 * _plot_area_scale, 4.52 * _plot_area_scale),
            dpi=144,
        )
        if prep.empty:
            ax.set_xlabel("Time (h)", fontsize=_heading_pt)
            ax.set_ylabel(f"Plasma concentration ({concentration_unit})", fontsize=_heading_pt)
            ax.set_title(title)
            fig.tight_layout()
            fig.savefig(png_path, bbox_inches="tight", dpi=144)
            plt.close(fig)
            return

        agg = (
            prep.groupby("time_h", sort=True)["conc_ug_ml"]
            .agg(mean="mean", std="std")
            .reset_index()
        )
        tc = agg["time_h"].to_numpy(dtype=float)
        ym = agg["mean"].to_numpy(dtype=float)
        yerr = np.nan_to_num(agg["std"].to_numpy(dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
        yerr_upper_only = np.vstack([np.zeros_like(yerr), yerr])

        ax.errorbar(
            tc,
            ym,
            yerr=yerr_upper_only,
            fmt="-o",
            lw=1.05,
            markersize=max(3.8, 5.5 * _plot_area_scale),
            capsize=3.6,
            capthick=0.95,
            elinewidth=0.95,
            label="Mean + SD",
            color="C0",
            ecolor="C0",
            alpha=0.92,
            zorder=3,
        )
        ax.set_xlabel("Time (h)", fontsize=_heading_pt)
        ax.set_ylabel(f"Plasma concentration ({concentration_unit})", fontsize=_heading_pt)
        ax.set_title(title)
        ax.legend(
            loc="best",
            fontsize=_legend_compact_pt,
            frameon=True,
            borderpad=0.42,
            labelspacing=0.42,
            handlelength=1.65,
            handletextpad=0.5,
            markerscale=0.72,
        )
        ax.grid(True, linestyle=":", alpha=0.55)
        fig.tight_layout()
        fig.savefig(png_path, bbox_inches="tight", dpi=144)
        plt.close(fig)


def run_pk_conc_time_curve_from_PKbatch_scheme(
    *,
    scheme_xlsx: str | Path,
    result_csv: str | Path,
    linear_sample_weight: Optional[str],
    mrm_quartet: Optional[tuple[float, float, float, float]] = None,
    work_dir_for_mrm: Optional[Path] = None,
    sheet_name: int | str = 0,
    figure_dir: Optional[str] = None,
    figure_stem: str = "PKBatch_linear",
    output_dir: Optional[Path] = None,
    output_language: str = "zh",
) -> dict[str, Any]:
    """
    读取 **PK上样方案.py 生成/写回的上样方案**（默认 sheet0 = PKBatch）+ ``result1.csv``；
    校正曲线来自该 xlsx；**药代前**评价 **LQC/MQC/HQC** 与（可选）双空白/零浓度摘录（限度来自最低档校正标样峰面积）；
    **M10 未通过时**：不回算未知样品、不生成药时曲线；仍评价双空白/零浓度与 L/M/H QC（供摘要），
    HTML 报告仅展示标准曲线与双空白、零浓度两节（QC 与药时曲线节略）。
    **M10 通过时**：QC 或摘录未通过仍对未知样品回算并生成药时曲线与报告（见 ``qc_acceptance``）。
    **受试者编号与时刻**仍只从「ICH M10要求与说明」列解析（如「受试者1，T = 0.0 h」）。

    ``linear_sample_weight``：``None`` 表示无权重（OLS），否则为 ``1/x``、``1/x2`` 等；须与 **PK分析输入模板** 中权重字段一致。

    **MRM 四元组**：优先传入 ``mrm_quartet``；若为 ``None``，则回退 ``resolve_mrm_quartet``（方法学结果分析输入模板，兼容旧调用）。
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
        sx, sheet_name=sheet_name, output_language=output_language, batch_label="PKBatch"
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
                "校正标样线性范围未通过 M10：不可以进行药代分析（未回算未知样品浓度，亦不生成药时曲线）。",
                "Calibration linearity M10 not met: PK analysis skipped "
                "(no unknown-sample back-calculation or concentration–time curve).",
            )
        )
        qc_ok_fb, qc_detail_fb = evaluate_pk_pre_unknown_acceptance(
            scheme_df,
            result_df,
            linear_eq,
            batch_dir,
            notes=notes,
            output_language=output_language,
        )
        if not qc_ok_fb:
            qmsg = qc_detail_fb.get("error_zh") or qlog.pk_qc_default_fail(output_language)
            notes.append(qlog.pk_pre_qc_fail_linear(output_language, qmsg))
        dbl_fb = qc_detail_fb.get("double_blank_matrix") or {}
        zc_fb = qc_detail_fb.get("zero_concentration") or {}
        return {
            "ok": True,
            "scheme_xlsx": str(sx),
            "result_csv": str(rc),
            "linear_range": linear_eq,
            "qc_acceptance": qc_detail_fb,
            "qc_lmh_pass": bool(qc_ok_fb),
            "pk_prep": None,
            "pk_curve_has_points": False,
            "conc_negative_clamped_injection_orders": [],
            "conc_negative_clamped_notice_zh": "",
            "double_blank_evaluated": bool(dbl_fb.get("evaluated")),
            "double_blank_pass": bool(dbl_fb.get("pass_all", True)),
            "zero_concentration_evaluated": bool(zc_fb.get("evaluated")),
            "zero_concentration_pass": bool(zc_fb.get("pass_all", True)),
            "conc_time_figure_path": None,
            "notes": notes,
        }

    qc_ok, qc_detail = evaluate_pk_pre_unknown_acceptance(
        scheme_df,
        result_df,
        linear_eq,
        batch_dir,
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
        "未知样品",
        linear_eq,
        match_type="Exact",
        batch_dir=batch_dir,
        collect_figures=True,
    )

    def _pk_unknown_figure_path(series: pd.Series, col: str) -> Optional[str]:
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
        t_h, tnote = _parse_time_hours(srow, output_language)
        if tnote:
            notes.append(tnote)
        sub = _parse_subject_id(srow)
        if sub is None:
            notes.append(
                qlog.ql(
                    output_language,
                    f"进样顺序 {inj}：未在「ICH M10要求与说明」解析到受试者编号（请写「受试者n，T = … h」），已跳过。",
                    f"Injection order {inj}: subject ID not parsed from ICH M10 column "
                    f"(use “Subject n, T = … h”); skipped.",
                )
            )
            continue
        if t_h is None:
            notes.append(
                qlog.ql(
                    output_language,
                    f"受试者 {sub} 进样 {inj} 无有效时间（请在「ICH M10要求与说明」列写「T = x.x h」）。",
                    f"Subject {sub} injection {inj}: no valid time (use “T = x.x h” in ICH M10 column).",
                )
            )
            continue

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
                "subject": sub,
                "time_h": float(t_h),
                "conc_ug_ml": float(conc_ug),
                "injection_concentration": inj_nom,
                "response": float(ratio),
                "conc_flag": conc_flag,
                "figure_AC": _pk_unknown_figure_path(row, "figure_AC"),
                "figure_IS": _pk_unknown_figure_path(row, "figure_IS"),
            }
        )

    if not per_rows:
        notes.append(
            qlog.ql(
                output_language,
                "无有效药代数据点（请检查：样品类型「未知样品」、进样顺序、「ICH M10要求与说明」内「受试者n，T = x h」、Ratio）；"
                "已生成空药时曲线占位图（若已指定 output_dir）。",
                "No valid PK data points (check unknown samples, injection orders, ICH M10 “Subject n, T = x h”, and ratio); "
                "empty concentration–time placeholder generated if output_dir was set.",
            )
        )

    prep = pd.DataFrame(per_rows)
    curve_path: Optional[Path] = None
    if output_dir is not None:
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        fig_out = out / "Figures"
        fig_out.mkdir(parents=True, exist_ok=True)
        curve_path = fig_out / "pk_conc_time_curve.png"
        _plot_pk_conc_time_figure(prep, curve_path)
        if per_rows:
            try:
                prep.to_csv(out / "pk_curve_data.csv", index=False, encoding="utf-8-sig")
            except Exception as e:
                notes.append(qlog.pk_curve_csv_failed(output_language, str(e)))
        bzrec = qc_detail.get("blank_zero_detail_records")
        if bzrec:
            try:
                pd.DataFrame(bzrec).to_csv(
                    out / "pk_blank_zero_acceptance.csv",
                    index=False,
                    encoding="utf-8-sig",
                )
            except Exception as e:
                notes.append(qlog.blank_zero_csv_failed(output_language, str(e)))

    if qc_ok and qc_detail.get("n_qc_total"):
        notes.append(
            qlog.ql(
                output_language,
                f"药代前 L/M/H QC：通过；全体准确度在真实值±15%（85–115%）内 "
                f"{qc_detail['n_qc_pass']}/{qc_detail['n_qc_total']}（≥2/3），各真实浓度档均≥50%。",
                f"Pre-PK L/M/H QC: pass; overall accuracy within ±15% of nominal (85–115%) "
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
    return {
        "ok": True,
        "scheme_xlsx": str(sx),
        "result_csv": str(rc),
        "linear_range": linear_eq,
        "qc_acceptance": qc_detail,
        "qc_lmh_pass": bool(qc_ok),
        "pk_prep": prep,
        "pk_curve_has_points": bool(per_rows),
        "conc_negative_clamped_injection_orders": conc_neg_orders,
        "conc_negative_clamped_notice_zh": conc_neg_clamped_notice_zh,
        "double_blank_evaluated": bool(dbl.get("evaluated")),
        "double_blank_pass": bool(dbl.get("pass_all", True)),
        "zero_concentration_evaluated": bool(zc.get("evaluated")),
        "zero_concentration_pass": bool(zc.get("pass_all", True)),
        "conc_time_figure_path": str(curve_path) if curve_path is not None else None,
        "notes": list(dict.fromkeys(notes)),
    }


def _pk_data_root_has_mzml(data_root: Path) -> bool:
    """判断 ``data_root`` 根目录是否可直接作为 ``quan_extract.R`` 的 ``--batch-dir``（根下含 .mzML）。"""
    if not data_root.is_dir():
        return False
    return bool(list(data_root.glob("*.mzML")) + list(data_root.glob("*.mzml")))


def _pk_mzml_stems(data_root: Path) -> list[str]:
    """``batch-dir`` 下 mzML 文件名（无扩展名），与 ``quan_extract.R`` / ``result1.csv`` 的 ``file`` 列一致。"""
    if not data_root.is_dir():
        return []
    seen: set[str] = set()
    stems: list[str] = []
    for pat in ("*.mzML", "*.mzml"):
        for p in sorted(data_root.glob(pat)):
            if p.stem not in seen:
                seen.add(p.stem)
                stems.append(p.stem)
    return stems


def _pk_result_csv_n_transitions(result_csv: Path) -> int:
    """``result1.csv`` 宽表中 transition 个数（``precursor_1`` … ``precursor_n``）。"""
    header = pd.read_csv(result_csv, nrows=0)
    pattern = re.compile(r"precursor_(\d+)$")
    idx = [int(pattern.match(str(c)).group(1)) for c in header.columns if pattern.match(str(c))]
    if not idx:
        raise ValueError(f"No precursor_N columns in {result_csv.as_posix()}")
    return max(idx)


def _pk_sample_peak_figures_complete(fig_dir: Path, sample_stem: str, n_transitions: int) -> bool:
    """某样品 ``{stem}-peak1.png`` … ``{stem}-peak{n}.png`` 是否齐全。"""
    if n_transitions < 1:
        return False
    for i in range(1, n_transitions + 1):
        if not (fig_dir / f"{sample_stem}-peak{i}.png").is_file():
            return False
    return True


def pk_r_extract_outputs_complete(data_root: Path, r_out: Path) -> bool:
    """
    是否可跳过整次 ``quan_extract.R``：
    ``PKBatch_result/result1.csv`` 存在，且 batch 中每个 mzML 样品在 ``figures/`` 下 peak 图齐全，
    且 CSV 的 ``file`` 列与当前 mzML 列表一致。
    """
    r_out = r_out.resolve()
    data_root = data_root.resolve()
    result_csv = r_out / "result1.csv"
    fig_dir = r_out / "figures"
    if not result_csv.is_file() or not fig_dir.is_dir():
        return False
    mz_stems = _pk_mzml_stems(data_root)
    if not mz_stems:
        return False
    try:
        n_tr = _pk_result_csv_n_transitions(result_csv)
        csv_stems = set(pd.read_csv(result_csv, usecols=["file"])["file"].astype(str))
    except (ValueError, KeyError, pd.errors.EmptyDataError):
        return False
    if csv_stems != set(mz_stems):
        return False
    return all(_pk_sample_peak_figures_complete(fig_dir, stem, n_tr) for stem in mz_stems)


def run_pk_quan_extract_r_if_needed(
    *,
    data_root: Path,
    r_out: Path,
    extract_script: Optional[Path],
    rscript_exe: Optional[str],
    output_language: str,
    lab: str,
    notes: List[str],
) -> Tuple[bool, List[str]]:
    """
    调用 ``quan_extract.R``；若 ``r_out`` 已有完整 ``result1.csv`` + ``figures/`` 则跳过。
    R 脚本内另支持按样品增量跳过（图齐全且 CSV 有行则不再寻峰出图）。
    """
    ex = Path(extract_script).expanduser().resolve() if extract_script is not None else None
    rs = (rscript_exe or "").strip()
    r_out.mkdir(parents=True, exist_ok=True)
    if ex is None or not ex.is_file() or not rs:
        notes.append(qlog.pk_r_skipped(output_language, lab))
        return True, notes

    if pk_r_extract_outputs_complete(data_root, r_out):
        skip_msg = qlog.pk_r_extract_complete_skip(output_language, lab, r_out.as_posix())
        notes.append(skip_msg)
        try:
            from ms_agent.utils.agent_log import AGENT_LOG_TAG, emit_agent_line

            emit_agent_line(skip_msg, tag=AGENT_LOG_TAG, level="step")
        except Exception:
            pass
        return True, notes

    start_msg = qlog.pk_r_extract_start(output_language, lab, r_out.as_posix())
    notes.append(start_msg)
    try:
        from ms_agent.utils.agent_log import AGENT_LOG_TAG, emit_agent_line

        emit_agent_line(start_msg, tag=AGENT_LOG_TAG, level="step")
    except Exception:
        pass
    try:
        from ms_agent.runners.r_runner import run_rscript

        run_rscript(
            ex,
            rscript_exe=rs,
            workdir=str(data_root.parent),
            args={"batch-dir": str(data_root), "out": str(r_out)},
            stream_output=True,
        )
    except Exception as e:
        return False, notes + [qlog.pk_r_extract_failed(output_language, lab, str(e))]
    return True, notes


def _find_pk_result_csv_under_out(out_dir: Path) -> Optional[Path]:
    """
    在药代输出根 ``out_dir`` 下查找定量峰表 CSV。

    优先顺序：``PKBatch_result/result1.csv``、``PKBatch_result/result.csv``、
    最后 ``out_dir`` 根下的 ``result1.csv`` / ``result.csv``。
    ``quan_extract.R`` 默认写出 ``result1.csv``；若手工改名为 ``result.csv`` 亦可识别。
    """
    names = ("result1.csv", "result.csv")
    sub = out_dir / "PKBatch_result"
    for name in names:
        p = sub / name
        if p.is_file():
            return p
    for name in names:
        p = out_dir / name
        if p.is_file():
            return p
    return None


def _pk_result_csv_missing_hint(out_dir: Path, output_language: str = "zh") -> Optional[str]:
    """若存在 ``PKBatch_result`` 但无匹配 CSV，列出其中文件名便于排查。"""
    d = out_dir / "PKBatch_result"
    if not d.is_dir():
        return None
    files = sorted(p.name for p in d.iterdir() if p.is_file())[:40]
    listing = ", ".join(files) if files else t(output_language, "(空)", "(empty)")
    return t(
        output_language,
        f"（排查）PKBatch_result/ 当前文件：{listing}",
        f"(Debug) PKBatch_result/ files: {listing}",
    )


def _require_data_root_under_allowed_parent(
    data_root: Path,
    *,
    allowed_parent: Path,
    label_zh: str,
    candidates_name_zh: str,
    output_language: str = "zh",
) -> Optional[str]:
    """``data_root`` 必须落在 ``allowed_parent`` 之下。"""
    ap = allowed_parent.resolve()
    dr = data_root.resolve()
    try:
        dr.relative_to(ap)
    except ValueError:
        return t(
            output_language,
            f"{label_zh}约定：数据根必须位于项目「{candidates_name_zh}」之下（与 LLM 候选一致），"
            f"当前路径不在该树下：{dr.as_posix()}（期望前缀：{ap.as_posix()}）。",
            f"{label_zh}: data root must be under project “{candidates_name_zh}” (LLM candidates); "
            f"path not in tree: {dr.as_posix()} (expected prefix: {ap.as_posix()}).",
        )
    return None


def _require_pk_data_root_under_quant_pk_in(data_root: Path, output_language: str = "zh") -> Optional[str]:
    """``pk_data_root`` 须在 ``quant_data/pk/data/`` 之下。"""
    from ms_agent.paths import dir_quant_pk_result_in

    return _require_data_root_under_allowed_parent(
        data_root,
        allowed_parent=dir_quant_pk_result_in(),
        label_zh=qlog.pk_lab(output_language),
        candidates_name_zh="input_data/quant_data/pk/data",
        output_language=output_language,
    )


def run_pk_folder_nca(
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
    **药代固定管线**（与「方法学 plan_analyze：数据在methodology_data/data → R 写入 --out/methodology/development」对仗）：

    1. **输入**：``data_root`` = ``pk_data_root``，须位于 ``quant_data/pk/data/`` 下（仅从此处读 .mzML，
       作为 ``quan_extract.R`` 的 ``--batch-dir``）；不在该树下则拒绝执行。
    2. **R 提取**：在存在 ``extract_script`` 与 ``rscript_exe`` 且 ``data_root`` 根目录含 .mzML 时，**总是**调用 R，
       将峰表等写入 ``out_dir/PKBatch_result/``（固定子目录名，与 ``--out/quant/pk/results`` 同根）。
    3. **药代计算**：**只读取** ``out_dir/PKBatch_result/`` 下的 ``result1.csv``（R 默认）
       或 ``result.csv``（兼容），亦可读 ``out_dir`` 根下同名文件；不再从「quant_data」路径读旧结果。

    ``scheme_xlsx``：PK 上样方案 xlsx。``out_dir``：须为 ``paths.dir_quant_pk_analysis_out(out_base)``。

    ``linear_sample_weight``：与 **PK分析输入模板.xlsx** 中权重一致（``None``=无权重）。

    ``mrm_quartet``：由 CLI 从 **PK分析输入模板** 解析后注入；若为 ``None``，则回退 ``resolve_mrm_quartet``（方法学模板，兼容旧调用）。
    """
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

    if scheme_xlsx is None:
        return False, [qlog.pk_scheme_required(output_language)]

    sx = Path(scheme_xlsx).expanduser().resolve()
    if not sx.is_file():
        return False, [qlog.pk_scheme_not_found(output_language, sx.as_posix())]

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

    mrm_work_dir = out_dir

    fig_dir = out_dir / "Figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    notes.append(qlog.pk_pipeline_paths(output_language, lab, sx.as_posix(), br.as_posix()))
    try:
        res = run_pk_conc_time_curve_from_PKbatch_scheme(
            scheme_xlsx=sx,
            result_csv=br,
            linear_sample_weight=linear_sample_weight,
            mrm_quartet=mrm_quartet,
            work_dir_for_mrm=mrm_work_dir,
            figure_dir=str(fig_dir),
            figure_stem="PKBatch_linear",
            output_dir=out_dir,
            output_language=output_language,
        )
    except Exception as e:
        return False, notes + [
            qlog.ql(output_language, f"{lab}管线失败：{e}", f"{lab} pipeline failed: {e}")
        ]

    if not res.get("ok"):
        return False, notes + [str(res.get("error", res))]

    prep = res.get("pk_prep")
    ppath = out_dir / "pk_curve_data.csv"
    if prep is not None and len(prep) > 0 and not ppath.is_file():
        prep.to_csv(ppath, index=False, encoding="utf-8-sig")
        notes.append(qlog.pk_written(output_language, ppath.as_posix()))
    elif prep is not None and len(prep) > 0 and ppath.is_file():
        notes.append(qlog.pk_per_injection_table(output_language, ppath.as_posix()))

    cpath = res.get("conc_time_figure_path")
    if cpath:
        notes.append(qlog.pk_conc_time_fig(output_language, str(cpath)))

    for n in res.get("notes") or []:
        if n:
            notes.append(n)

    try:
        from ms_agent.quant.pk_report import render_pk_analyze_report_html

        rp = render_pk_analyze_report_html(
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

