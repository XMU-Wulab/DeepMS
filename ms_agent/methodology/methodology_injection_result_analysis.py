import re
import os
import json
import sys
from pathlib import Path
from typing import Optional, Tuple, Union

import pandas as pd
import numpy as np
from sklearn.linear_model import LinearRegression

from ms_agent.methodology.methodology_scheme import parse_scheme_concentration_ug_ml, read_batch_scheme
from ms_agent.methodology.scheme_locale import (
    BATCH2_MATRIX_EFFECT_SCHEME_PATTERN,
    resolve_methodology_concentration_unit,
)
from ms_agent.utils.i18n import injection_scheme_output_basename, linear_range_description_text, normalize_lang
from ms_agent.quant.mrm_match import process_batch
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.agent_log import emit_agent_line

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


# 线性权重候选：各方案先做全点拟合；合格点数 < min_points 的权重不参与选权。
# 优先组（无权重/1/x/1/x²）均 ≥0.99 时固定选 1/x²；仅部分 ≥0.99 时按 1/x²→1/x→无权重 取首个达标者；
# 否则回退：合格点数多者优先，相同再比 R²。每次剔点后对剩余点重跑全流程。
LINEAR_SAMPLE_WEIGHT_CANDIDATES = (None, "1/x", "1/x2", "1/y", "1/y2", "lnx", "lny")
LINEAR_PREFERRED_WEIGHTS = (None, "1/x", "1/x2")
LINEAR_PREFERRED_PICK_ORDER = ("1/x2", "1/x", None)
LINEAR_R2_PREFERRED_THRESHOLD = 0.99
# 回退到原规则时：合格点数相同，True 取加权 R² 较大者；False 取 R² 较小者（若规程明确要求）
LINEAR_WEIGHT_SELECT_MAX_R2 = True
# linear_range 默认参数：在本函数内自动按规则选权。若要将 Batch2/3 固定为「无权重」，必须显式传入 fixed_sample_weight=None
# （不可再用 None 表示默认，否则与「加权方案为无权重」无法区分）。
LINEAR_NO_FIXED_WEIGHT = object()


def _linear_regression_fit(
    injection_concentration,
    response,
    sample_weight=None,
    LLOQ_cutoff=20,
    other_cutoff=15,
    min_pass_ratio=0.75,
    min_points=6,
    lloq_strict_15=False,
):
    """
    lloq_strict_15: 若已剔除原最低浓度校正标样，则当前最低浓度档按 ±other_cutoff（15%）判定，
    不再按 LLOQ 的 ±20%。
    """
    c = np.asarray(injection_concentration, dtype=float)
    y_flat = np.asarray(response, dtype=float).ravel()
    weights, wok = _compute_linear_sample_weights(c, y_flat, sample_weight)
    if not wok:
        raise ValueError(f"样本权 {sample_weight!r} 与当前校正点数据不兼容")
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


def _linear_weight_label(sample_weight, output_language: str = "zh"):
    is_en = normalize_lang(output_language) == "en"
    if sample_weight is None:
        return "OLS (unweighted)" if is_en else "无权重（普通最小二乘）"
    labels = {
        "1/x": ("WLS, weight 1/x", "加权最小二乘，权重 1/x"),
        "1/x2": ("WLS, weight 1/x²", "加权最小二乘，权重 1/x²"),
        "1/y": ("WLS, weight 1/y", "加权最小二乘，权重 1/y"),
        "1/y2": ("WLS, weight 1/y²", "加权最小二乘，权重 1/y²"),
        "lnx": ("WLS, weight lnx", "加权最小二乘，权重 lnx"),
        "lny": ("WLS, weight lny", "加权最小二乘，权重 lny"),
    }
    if sample_weight in labels:
        return labels[sample_weight][0 if is_en else 1]
    return str(sample_weight)


def _linear_excluded_coordinates(full_nominal, full_response, excluded_nominal_list):
    """根据原始校准点与被剔除的标示浓度，取回 (c, r) 便于在图上标出剔除点。"""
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


def _linear_axis_short_name(raw: Optional[str], default: str) -> str:
    """与报告「待测物/内标」简称一致：取括号前主名，空则 default。"""
    s = str(raw or "").strip()
    if not s:
        return default
    for sep in ("（", "("):
        if sep in s:
            x = s.split(sep, 1)[0].strip()
            return x if x else default
    return s


def _load_analyte_is_from_methodology_template_json(work_dir: str) -> Tuple[Optional[str], Optional[str]]:
    """读取 methodology_result_analysis_input_template.json 中 Analyte / IS 的 example_value（无则 None）。"""
    p = os.path.join(os.path.abspath(work_dir), "methodology_result_analysis_input_template.json")
    if not os.path.isfile(p):
        return None, None
    try:
        with open(p, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        return None, None
    if not isinstance(obj, dict):
        return None, None
    by = obj.get("by_symbol")
    if not isinstance(by, dict):
        return None, None

    def _sym(sym: str) -> Optional[str]:
        rec = by.get(sym)
        if not isinstance(rec, dict):
            return None
        v = str(rec.get("example_value") or "").strip()
        return v if v else None

    a = _sym("Analyte") or _sym("待测物")
    b = _sym("IS") or _sym("内标物")
    return a, b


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
    analyte_display: Optional[str] = None,
    is_display: Optional[str] = None,
    output_language: str = "zh",
):
    """校准曲线散点 + 拟合直线 + 方程与 R²；可选标出已剔除的校准点。"""
    from ms_agent.utils.i18n import linear_calibration_figure_labels, normalize_lang

    labels = linear_calibration_figure_labels(
        output_language,
        analyte_display=analyte_display,
        is_display=is_display,
    )
    lang_en = normalize_lang(output_language) == "en"
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    c = np.asarray(c, dtype=float).ravel()
    r = np.asarray(r, dtype=float).ravel()
    _parent = os.path.dirname(os.path.abspath(out_path))
    if _parent:
        os.makedirs(_parent, exist_ok=True)

    # 图幅与正文字号协调；方程框用 _plot_pt；轴/标题用 _axis_title_pt。
    # 图幅约为放大版的 60%（用户反馈全尺寸过大）；字号按同比例略缩，避免小坐标区内重叠。
    _report_body_pt = 22.0 * 72.0 / 96.0
    _plot_pt = _report_body_pt / 5.2
    _axis_title_pt = _plot_pt * 2.45
    _tick_pt = max(11.0, _plot_pt * 2.32)
    _legend_pt = max(11.6, _axis_title_pt * 1.12, _tick_pt * 1.04)
    _fig_scale = 0.6
    _font_scale = 0.82
    _plot_pt *= _font_scale
    _axis_title_pt *= _font_scale
    _tick_pt *= _font_scale
    _legend_pt *= _font_scale
    # 坐标轴标题（待测物峰面积/内标峰面积、真实浓度）较刻度/图例略大一号；主标题（BatchX 校准曲线）再大一号
    _heading_pt = _axis_title_pt * 1.14
    _axis_label_pt = _heading_pt * 1.10
    _chart_title_pt = _axis_label_pt * 1.11
    # 左上角方程（Response / R² / 权重）：略小于刻度，避免抢占图面
    _eq_box_pt = max(_plot_pt * 1.02, _tick_pt * 0.74)
    # 图例（拟合直线 / 校准点 / 已剔除校准点）：较原先 60% 档略大
    _legend_compact_pt = _legend_pt * 0.68
    from ms_agent.utils.mpl_fonts import mpl_font_rc

    _rc = mpl_font_rc(
        output_language=output_language,
        texts=(
            title,
            analyte_display,
            is_display,
            labels.get("ylabel"),
            labels.get("xlabel"),
            labels.get("fit_line"),
            labels.get("calibration_point"),
            labels.get("excluded_point"),
        ),
        extra={
            "font.size": _plot_pt,
            "axes.titlesize": _axis_title_pt,
            "axes.labelsize": _axis_title_pt,
            "axes.titlepad": 8,
            "xtick.labelsize": _tick_pt,
            "ytick.labelsize": _tick_pt,
            "legend.fontsize": _legend_pt,
        },
    )
    # 在 60% 基准图幅上再缩小 10%（整体视觉约 54% 原大图）
    _plot_area_scale = _fig_scale * 0.9
    with matplotlib.rc_context(_rc):
        fig, ax = plt.subplots(
            figsize=(6.15 * _plot_area_scale, 4.52 * _plot_area_scale),
            dpi=144,
        )
        if len(c) >= 1:
            x_min, x_max = float(np.min(c)), float(np.max(c))
            span = x_max - x_min
            pad = span * 0.06 if span > 0 else max(abs(x_max), 1.0) * 0.06
            xs = np.linspace(x_min - pad, x_max + pad, max(50, len(c) * 10))
            ys = slope * xs + intercept
            ax.plot(xs, ys, color="tab:blue", linewidth=0.95, label=labels["fit_line"], zorder=2)
        ax.scatter(
            c,
            r,
            color="tab:blue",
            s=max(20, int(42 * _plot_area_scale)),
            edgecolors="k",
            linewidths=0.38,
            zorder=3,
            label=labels["calibration_point"],
        )
        if excluded_c is not None and excluded_r is not None and len(excluded_c) > 0:
            ax.scatter(
                excluded_c,
                excluded_r,
                marker="x",
                s=max(32, int(68 * _plot_area_scale)),
                c="tab:red",
                linewidths=0.8,
                zorder=4,
                label=labels["excluded_point"],
            )
        ax.set_xlabel(labels["xlabel"], fontsize=_axis_label_pt)
        ylab = labels["ylabel"]
        ylab_fs = _axis_label_pt
        if lang_en:
            ylab_lines = [ln for ln in str(ylab).split("\n") if ln.strip()]
            ylab_max = max((len(ln) for ln in ylab_lines), default=len(ylab))
            if len(ylab_lines) > 1:
                ylab_fs *= 0.86 if ylab_max > 22 else (0.90 if ylab_max > 16 else 0.92)
            elif ylab_max > 16:
                ylab_fs *= max(0.78, 16.0 / ylab_max)
        ax.set_ylabel(ylab, fontsize=ylab_fs)
        # 图内不再显示标题，避免与报告正文中的图题重复
        ax.set_title("")
        eq_lines = [f"Y = {slope:.3f} × X + {intercept:.3f}", f"R² = {r2:.4f}"]
        if isinstance(weighting, str):
            wtxt = weighting.strip()
            if lang_en:
                if wtxt and wtxt != labels["ols_unweighted"]:
                    eq_lines.append(wtxt)
            else:
                _weight_prefix = "加权最小二乘，权重 "
                if wtxt.startswith(_weight_prefix):
                    wtxt = wtxt[len(_weight_prefix):].strip()
                if wtxt and ("无权重" not in wtxt) and ("普通最小二乘" not in wtxt):
                    eq_lines.append(f"权重：{wtxt}")
        eq = "\n".join(eq_lines)
        ax.text(
            0.02,
            0.98,
            eq,
            transform=ax.transAxes,
            verticalalignment="top",
            fontsize=_eq_box_pt,
            bbox=dict(boxstyle="round,pad=0.45", facecolor="wheat", alpha=0.82),
        )
        ax.grid(True, linestyle=":", alpha=0.55)
        leg = ax.legend(
            loc="lower right",
            fontsize=_legend_compact_pt,
            frameon=True,
            borderpad=0.42,
            labelspacing=0.42,
            handlelength=1.65,
            handletextpad=0.5,
            markerscale=0.72,
        )
        # “拟合直线”图例中的线段略细，与较小字号协调；文字已与散点图例项统一为 _legend_compact_pt
        if leg is not None:
            handles = getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", None) or []
            for handle, txt in zip(handles, leg.get_texts()):
                if txt.get_text() == labels["fit_line"] and hasattr(handle, "get_linewidth") and hasattr(
                    handle, "set_linewidth"
                ):
                    try:
                        lw = float(handle.get_linewidth())
                        handle.set_linewidth(max(0.28, lw * 0.6))
                    except (TypeError, ValueError):
                        pass
        fig.tight_layout()
        if lang_en:
            ylab_text = str(labels.get("ylabel") or "")
            ylab_lines = [ln for ln in ylab_text.split("\n") if ln.strip()]
            ylab_max = max((len(ln) for ln in ylab_lines), default=len(ylab_text))
            left = 0.14 + min(0.12, ylab_max * 0.0045)
            fig.subplots_adjust(left=min(0.30, left))
        fig.savefig(out_path, bbox_inches="tight", dpi=144)
        plt.close(fig)


def _linear_regression_fit_with_optional_rejection(
    injection_concentration,
    response,
    injection_orders,
    sample_weight=None,
    LLOQ_cutoff=20,
    other_cutoff=15,
    min_pass_ratio=0.75,
    min_points=6,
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
    result,
    *,
    linear_acceptable: Optional[bool] = None,
    output_language: str = "zh",
    work_dir: Optional[Union[str, Path]] = None,
    concentration_unit: Optional[str] = None,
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
    result["weighting_description_zh"] = _linear_weight_label(result["sample_weight"])
    unit = concentration_unit or resolve_methodology_concentration_unit(
        work_dir=Path(work_dir) if work_dir else Path.cwd(),
        output_language=output_language,
    )
    try:
        _lo = float(result["LLOQ"])
        _hi = float(result["ULOQ"])
    except (TypeError, ValueError):
        _lo = float("nan")
        _hi = float("nan")
    if np.isfinite(_lo) and np.isfinite(_hi):
        result["linear_range_description_zh"] = linear_range_description_text(
            output_language, _lo, _hi, concentration_unit=unit
        )
    else:
        result["linear_range_description_zh"] = linear_range_description_text(
            output_language,
            float(result.get("LLOQ") or 0),
            float(result.get("ULOQ") or 0),
            concentration_unit=unit,
        )
    result["concentration_unit"] = unit
    result["linear_acceptable"] = bool(linear_acceptable)
    result["calibration_curve"] = {
        "slope": float(slope),
        "intercept": float(intercept),
        "r_squared": float(result["r2"]),
        "weighting_description_zh": result["weighting_description_zh"],
    }
    return result


def _linear_compute_attempt_summaries(c, r, min_points: int) -> list:
    """对当前校正点集，各权重做一轮全点拟合（无剔点），供选权与报告对比表。"""
    c0 = np.asarray(c, dtype=float).ravel()
    r0 = np.asarray(r, dtype=float).ravel()
    attempt_summaries: list = []
    for sample_weight in LINEAR_SAMPLE_WEIGHT_CANDIDATES:
        _, wok = _compute_linear_sample_weights(c0, r0, sample_weight)
        r2_first = None
        n_pass_first = None
        if wok and len(c0) > 0:
            fit0 = _linear_regression_fit(
                c0,
                r0,
                sample_weight=sample_weight,
                LLOQ_cutoff=20,
                other_cutoff=15,
                min_pass_ratio=0.75,
                min_points=min_points,
                lloq_strict_15=False,
            )
            r2_first = float(fit0["r2"])
            n_pass_first = int(np.sum(fit0["pass_mask"]))
        attempt_summaries.append({
            "sample_weight": sample_weight,
            "weighting_description_zh": _linear_weight_label(sample_weight),
            "n_pass_first_fit_all_points": n_pass_first,
            "r2_first_fit_all_points": r2_first,
            "valid": bool(wok),
            "min_points": min_points,
            "r2_tiebreak_prefers_max": bool(LINEAR_WEIGHT_SELECT_MAX_R2),
            "eligible_for_selection": bool(
                wok
                and n_pass_first is not None
                and int(n_pass_first) >= int(min_points)
            ),
        })
    return attempt_summaries


def _linear_pick_preferred_by_order(
    candidates: list,
    pick_order: Tuple = LINEAR_PREFERRED_PICK_ORDER,
):
    """在候选 (sw, n_pass, r2) 中按 1/x²→1/x→无权重 顺序取首个。"""
    pick_set = {item[0] for item in candidates}
    for sw in pick_order:
        if sw in pick_set:
            return next(item for item in candidates if item[0] == sw)
    return None


def _linear_select_sample_weight(
    attempt_summaries: list,
    *,
    fixed_sample_weight=LINEAR_NO_FIXED_WEIGHT,
    min_points: int = 6,
) -> dict:
    """选权：先剔除合格点数 < min_points 的方案；优先组规则见模块头注释。"""
    eligible: list = []
    emergency: list = []
    for row in attempt_summaries:
        if not bool(row.get("valid")):
            continue
        r2_val = row.get("r2_first_fit_all_points")
        n_pass_val = row.get("n_pass_first_fit_all_points")
        if r2_val is None or n_pass_val is None:
            continue
        try:
            r2_f = float(r2_val)
            n_pass_i = int(n_pass_val)
        except (TypeError, ValueError):
            continue
        item = (row.get("sample_weight"), n_pass_i, r2_f)
        emergency.append(item)
        if n_pass_i >= int(min_points):
            eligible.append(item)

    if fixed_sample_weight is not LINEAR_NO_FIXED_WEIGHT:
        matched = [it for it in eligible if it[0] == fixed_sample_weight]
        if not matched:
            raise ValueError(
                "固定线性权重与当前批次校正点数据不兼容、不可用，"
                f"或合格点数不足 {min_points}：{fixed_sample_weight!r}"
            )
        best_sw, best_n_pass, best_r2 = matched[0]
        return {
            "best_sw": best_sw,
            "best_n_pass": best_n_pass,
            "best_r2": best_r2,
            "rule": "fixed",
        }

    pool = eligible if eligible else emergency
    if not pool:
        return {
            "best_sw": None,
            "best_n_pass": -1,
            "best_r2": float("nan"),
            "rule": "none",
        }

    preferred_remaining = [it for it in pool if it[0] in LINEAR_PREFERRED_WEIGHTS]
    if preferred_remaining:
        ge_thr = [
            it
            for it in preferred_remaining
            if np.isfinite(it[2]) and it[2] >= LINEAR_R2_PREFERRED_THRESHOLD
        ]
        if ge_thr and len(ge_thr) == len(preferred_remaining):
            picked = _linear_pick_preferred_by_order(preferred_remaining)
            if picked is not None:
                best_sw, best_n_pass, best_r2 = picked
                return {
                    "best_sw": best_sw,
                    "best_n_pass": best_n_pass,
                    "best_r2": best_r2,
                    "rule": "preferred_all_ge_threshold",
                }
        if ge_thr:
            picked = _linear_pick_preferred_by_order(ge_thr)
            if picked is not None:
                best_sw, best_n_pass, best_r2 = picked
                return {
                    "best_sw": best_sw,
                    "best_n_pass": best_n_pass,
                    "best_r2": best_r2,
                    "rule": "preferred_some_ge_threshold",
                }

    best_sw = None
    best_n_pass = -1
    best_r2 = float("nan")
    for sw, n_pass_i, r2_f in pool:
        better = False
        if best_sw is None:
            better = True
        elif n_pass_i > best_n_pass:
            better = True
        elif n_pass_i == best_n_pass:
            better = (
                r2_f > best_r2
                if LINEAR_WEIGHT_SELECT_MAX_R2
                else (r2_f < best_r2)
            )
        if better:
            best_sw = sw
            best_n_pass = n_pass_i
            best_r2 = r2_f
    return {
        "best_sw": best_sw,
        "best_n_pass": best_n_pass,
        "best_r2": best_r2,
        "rule": "fallback",
    }


def _linear_lloq_strict_after_exclusions(
    original_concentration,
    excluded_detail: list,
) -> bool:
    if not excluded_detail:
        return False
    orig_min = float(np.min(np.asarray(original_concentration, dtype=float)))
    return any(
        np.isclose(p["nominal_concentration_ug_ml"], orig_min, rtol=1e-12, atol=0.0)
        for p in excluded_detail
    )


def _linear_calibrate_with_reselection(
    injection_concentration,
    response,
    injection_orders,
    *,
    fixed_sample_weight=LINEAR_NO_FIXED_WEIGHT,
    min_points: int = 6,
):
    """
    选权 → 拟合 → 若可剔 1 点则剔除并对剩余点重跑全流程（7 种权重对比与再选权）。
    """
    c = np.asarray(injection_concentration, dtype=float).copy()
    r = np.asarray(response, dtype=float).copy()
    orders = np.asarray(injection_orders, dtype=int).copy()
    excluded_detail: list = []
    reselection_rounds = 0
    last_attempts: list = []
    last_sel: dict = {}
    first_fit_m10_pass = None

    while True:
        last_attempts = _linear_compute_attempt_summaries(c, r, min_points)
        last_sel = _linear_select_sample_weight(
            last_attempts,
            fixed_sample_weight=fixed_sample_weight,
            min_points=min_points,
        )
        best_sw = last_sel.get("best_sw")
        if best_sw is None:
            raise ValueError("当前校正点集下无可用线性权重方案。")

        lloq_strict = _linear_lloq_strict_after_exclusions(
            injection_concentration, excluded_detail
        )
        fit = _linear_regression_fit(
            c,
            r,
            sample_weight=best_sw,
            LLOQ_cutoff=20,
            other_cutoff=15,
            min_pass_ratio=0.75,
            min_points=min_points,
            lloq_strict_15=lloq_strict,
        )
        if first_fit_m10_pass is None:
            first_fit_m10_pass = bool(fit["M10_pass"])

        n = len(c)
        pm = np.asarray(fit["pass_mask"], dtype=bool)
        n_fail = n - int(np.sum(pm))
        if n > min_points and n_fail == 1:
            fail_idx = int(np.where(~pm)[0][0])
            bp_pre = float(np.asarray(fit["bias_percent"], dtype=float).ravel()[fail_idx])
            excluded_detail.append(
                {
                    "injection_order": int(orders[fail_idx]),
                    "nominal_concentration_ug_ml": float(c[fail_idx]),
                    "response": float(r[fail_idx]),
                    "bias_percent_before_exclusion": float(bp_pre)
                    if np.isfinite(bp_pre)
                    else float("nan"),
                    "reselection_round": int(reselection_rounds),
                    "weight_at_exclusion": best_sw,
                }
            )
            c = np.delete(c, fail_idx)
            r = np.delete(r, fail_idx)
            orders = np.delete(orders, fail_idx)
            reselection_rounds += 1
            continue

        fit["calibration_excluded_detail"] = excluded_detail
        fit["calibration_excluded_nominal"] = [
            p["nominal_concentration_ug_ml"] for p in excluded_detail
        ]
        fit["calibration_nominal"] = np.asarray(c, dtype=float)
        fit["calibration_response"] = np.asarray(r, dtype=float)
        fit["injection_orders"] = np.asarray(orders, dtype=int)
        fit["single_rejection_performed"] = bool(excluded_detail)
        fit["calibration_exclusion_rounds"] = int(len(excluded_detail))
        fit["calibration_reselection_rounds"] = int(reselection_rounds)
        fit["weighting_reselection_performed"] = bool(reselection_rounds > 0)
        fit["first_fit_M10_pass"] = first_fit_m10_pass
        fit["eligible_single_rejection"] = bool(
            len(np.asarray(injection_concentration, dtype=float)) > min_points
            and reselection_rounds > 0
        )
        fit["second_fit_M10_pass"] = bool(fit["M10_pass"]) if excluded_detail else None
        fit["weight_selection_rule"] = last_sel.get("rule")
        return fit, last_attempts, last_sel


def _linear_weight_short_label_zh(sample_weight):
    if sample_weight is None:
        return "无权重"
    if sample_weight == "1/x2":
        return "1/x²"
    if sample_weight == "1/y2":
        return "1/y²"
    return str(sample_weight)


def _linear_weight_selection_summary_zh(sample_weight) -> str:
    label = _linear_weight_short_label_zh(sample_weight)
    if sample_weight is None:
        return f"在综合考量下选择{label}作为拟合权重。"
    return f"在综合考量下选择{label}权重作为拟合权重。"


def _linear_format_weighting_selection_zh(
    *,
    best_sw,
    best_n_pass: int,
    best_r2: float,
    rule: str,
    attempt_summaries: list,
    used_fixed_rule: bool,
) -> str:
    if used_fixed_rule or rule == "fixed":
        return (
            "该批线性权重固定沿用 Batch1："
            f"{_linear_weight_label(best_sw)}（合格点数={best_n_pass}，R²={best_r2:.4f}）。"
        )
    return _linear_weight_selection_summary_zh(best_sw)


### 至少75%的校正标样（且至少6个浓度水平）回算浓度在 ±15% (LLOQ为 ±20%) 内；
### 剔点：每轮仅当点数 > min_points 且恰 1 点不合格时可剔 1 个；**每剔除 1 点后**对剩余点重跑 7 种权重并再选权。
### 选权前排除合格点数 < min_points 的权重；优先组均 R²≥0.99 时选 1/x²；部分达标时按 1/x²→1/x→无权重 取首个；
### 否则回退：合格点数多者优先，相同再比 R²。最终 M10 以最终点集与最终权重判定。
### fixed_sample_weight：默认自动选权；None 强制无权重；"1/x" 等固定该方案（剔点后不重新选权）。
def linear_range(
    scheme_df,
    result_df,
    min_points=6,
    verbose=True,
    figure_dir=None,
    figure_stem=None,
    fixed_sample_weight=LINEAR_NO_FIXED_WEIGHT,
    analyte_display=None,
    is_display=None,
    output_language: str = "zh",
):
    cal_df = scheme_df[scheme_df["样品类型"] == "校正标样"].copy()
    injection_orders = cal_df["进样顺序"].values.astype(int)
    injection_concentration = cal_df["浓度 (μg/mL)"].values
    response = result_df.iloc[injection_orders - 1]["Ratio"].values

    result, attempt_summaries, sel = _linear_calibrate_with_reselection(
        injection_concentration,
        response,
        injection_orders,
        fixed_sample_weight=fixed_sample_weight,
        min_points=min_points,
    )
    best_sw = sel.get("best_sw")
    best_n_pass = int(sel.get("best_n_pass", -1))
    best_r2 = float(sel.get("best_r2", float("nan")))
    rule = str(sel.get("rule") or "")
    used_fixed_rule = fixed_sample_weight is not LINEAR_NO_FIXED_WEIGHT

    _sel_key = "selected_by_pass_then_r2_first_pass"
    for row in attempt_summaries:
        row[_sel_key] = bool(row["valid"] and row["sample_weight"] == best_sw)

    accept = bool(result["M10_pass"])

    out = _attach_linear_report_fields(
        result,
        linear_acceptable=accept,
        output_language=output_language,
        work_dir=os.getcwd(),
    )
    out["M10_pass"] = accept
    out["weighting_attempts"] = attempt_summaries
    out["selected_sample_weight"] = best_sw
    out["selected_n_pass_first_fit_all_points"] = (
        int(best_n_pass) if best_n_pass >= 0 else None
    )
    out["selected_r2_first_fit_all_points"] = (
        float(best_r2) if np.isfinite(best_r2) else float("nan")
    )
    out["weight_selection_rule"] = rule
    out["calibration_reselection_rounds"] = int(
        result.get("calibration_reselection_rounds") or 0
    )
    out["weighting_reselection_performed"] = bool(
        result.get("weighting_reselection_performed")
    )
    if np.isfinite(best_r2) and best_n_pass >= 0:
        out["weighting_selection_zh"] = _linear_format_weighting_selection_zh(
            best_sw=best_sw,
            best_n_pass=best_n_pass,
            best_r2=best_r2,
            rule=rule,
            attempt_summaries=attempt_summaries,
            used_fixed_rule=used_fixed_rule,
        )
    else:
        out["weighting_selection_zh"] = _linear_weight_selection_summary_zh(best_sw)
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
            t_an, t_is = (None, None)
            if figure_dir:
                _wd = os.path.dirname(os.path.abspath(figure_dir))
                t_an, t_is = _load_analyte_is_from_methodology_template_json(_wd)
            ad_eff = (
                str(analyte_display).strip()
                if analyte_display is not None and str(analyte_display).strip()
                else t_an
            )
            is_eff = (
                str(is_display).strip()
                if is_display is not None and str(is_display).strip()
                else t_is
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
                analyte_display=ad_eff,
                is_display=is_eff,
                output_language=output_language,
            )
            out["linear_calibration_figure_path"] = os.path.join("Figures", f"{figure_stem}.png")

    return out


def _linear_m10_pass(linear_equation) -> bool:
    """校准曲线是否通过 M10；未通过则不应使用该批回归做定量及派生指标。"""
    return bool(linear_equation.get("M10_pass"))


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

def _extract_from_item_df(
    item_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    item_df = item_df.sort_values("进样顺序", kind="mergesort").reset_index(drop=True)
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


def extract_item(scheme_df, result_df, item, linear_equation, match_type="Exact", batch_dir=None, collect_figures=True):
    if match_type == "Exact":
        item_df = scheme_df[scheme_df["样品类型"] == item].copy()
    else:
        item_df = scheme_df[scheme_df["样品类型"].str.contains(item, na=False)].copy()
    return _extract_from_item_df(
        item_df,
        result_df,
        linear_equation,
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


def _carryover_scheme_row(scheme_df: pd.DataFrame) -> pd.DataFrame:
    """校正标样块之后的第一针（残留考察进样）。"""
    if scheme_df is None or scheme_df.empty:
        return scheme_df.iloc[0:0]
    df = scheme_df.sort_values("进样顺序", kind="mergesort").reset_index(drop=True)
    css_mask = df["样品类型"] == "校正标样"
    if css_mask.any():
        next_idx = css_mask[css_mask].index.max() + 1
        if next_idx < len(df):
            return df.iloc[[next_idx]]
    for item in ("空白溶剂", "残留考察样品"):
        hit = df[df["样品类型"] == item]
        if not hit.empty:
            return hit.iloc[[0]]
    return df.iloc[0:0]


def extract_carryover_items(
    scheme_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    """
    残留考察：仅取校正标样块之后的第一针（新版多为「空白溶剂」，旧版可能为「残留考察样品」）。
    """
    carryover_scheme = _carryover_scheme_row(scheme_df)
    if carryover_scheme.empty:
        return carryover_scheme
    sample_type = carryover_scheme.iloc[0]["样品类型"]
    if sample_type not in ("空白溶剂", "残留考察样品"):
        return carryover_scheme.iloc[0:0]
    return extract_item(
        carryover_scheme,
        result_df,
        sample_type,
        linear_equation,
        match_type="Exact",
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


def _routine_double_blank_scheme_rows(scheme_df: pd.DataFrame) -> pd.DataFrame:
    """分析批常规进样：「双空白」或「双空白基质」（精确匹配，不含 来源N 选择性条目）。"""
    types = scheme_df["样品类型"].astype(str)
    mask = (types == "双空白") | (types == "双空白基质")
    return scheme_df.loc[mask].copy()


def _selectivity_double_blank_scheme_rows(scheme_df: pd.DataFrame) -> pd.DataFrame:
    """Batch1 选择性：「双空白基质 (来源N)」等含来源的条目。"""
    types = scheme_df["样品类型"].astype(str)
    mask = types.str.contains("双空白基质", na=False) & types.str.contains("来源", na=False)
    return scheme_df.loc[mask].copy()


def extract_routine_double_blank_items(
    scheme_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    """分析批常规双空白基质进样（Batch1–3；不含选择性 来源N 条目）。"""
    item_df = _routine_double_blank_scheme_rows(scheme_df)
    return _extract_from_item_df(
        item_df,
        result_df,
        linear_equation,
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


def extract_selectivity_double_blank_items(
    scheme_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    """Batch1 选择性：双空白基质 (来源N)。"""
    item_df = _selectivity_double_blank_scheme_rows(scheme_df)
    return _extract_from_item_df(
        item_df,
        result_df,
        linear_equation,
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


def _routine_zero_concentration_scheme_rows(scheme_df: pd.DataFrame) -> pd.DataFrame:
    """分析批常规进样：「零浓度样品」（精确匹配，不含 来源N 选择性条目）。"""
    types = scheme_df["样品类型"].astype(str)
    mask = types == "零浓度样品"
    return scheme_df.loc[mask].copy()


def _selectivity_zero_concentration_scheme_rows(scheme_df: pd.DataFrame) -> pd.DataFrame:
    """Batch1 选择性：「零浓度样品 (来源N)」等含来源的条目。"""
    types = scheme_df["样品类型"].astype(str)
    mask = types.str.contains("零浓度样品", na=False) & types.str.contains("来源", na=False)
    return scheme_df.loc[mask].copy()


def extract_routine_zero_concentration_items(
    scheme_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    """分析批常规零浓度进样（Batch1–3；不含选择性 来源N 条目）。"""
    item_df = _routine_zero_concentration_scheme_rows(scheme_df)
    return _extract_from_item_df(
        item_df,
        result_df,
        linear_equation,
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


def extract_selectivity_zero_concentration_items(
    scheme_df,
    result_df,
    linear_equation,
    batch_dir=None,
    collect_figures=True,
):
    """Batch1 选择性：零浓度样品 (来源N)。"""
    item_df = _selectivity_zero_concentration_scheme_rows(scheme_df)
    return _extract_from_item_df(
        item_df,
        result_df,
        linear_equation,
        batch_dir=batch_dir,
        collect_figures=collect_figures,
    )


# 读取所有的batch结果
# 环境变量（Agent plan_analyze）：MS_AGENT_SHANGYANG_WORKDIR=含 Batch*_result 的目录；
# MS_AGENT_SHANGYANG_SCHEME_XLSX=上样方案 xlsx 绝对路径（缺省为工作目录下与 MS_AGENT_OUTPUT_LANGUAGE 匹配的成品名）。
def _shangyang_runtime_paths():
    wr = os.environ.get("MS_AGENT_SHANGYANG_WORKDIR", "").strip()
    root_dir = os.path.abspath(wr) if wr else os.path.abspath(".")
    sx = os.environ.get("MS_AGENT_SHANGYANG_SCHEME_XLSX", "").strip()
    if sx:
        scheme = os.path.abspath(sx)
    else:
        lang = normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE", "zh"))
        scheme = os.path.join(root_dir, injection_scheme_output_basename(lang))
    return root_dir, scheme


def _resolve_shangyang_mrm_quartet():
    """仅从 methodology_result_analysis_input_template.json 解析 MRM 四元组；缺失或无效则抛错。"""
    from pathlib import Path

    from ms_agent.methodology.mrm_ion_pairs import resolve_mrm_quartet

    root_dir, _ = _shangyang_runtime_paths()
    return resolve_mrm_quartet(
        work_dir=Path(root_dir),
        output_language=_shangyang_output_language(),
    )


def _shangyang_output_language() -> str:
    return normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE", "zh"))


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _shangyang_main():
    _configure_stdio_utf8()
    output_language = _shangyang_output_language()
    root_dir, SHANGYANG_SCHEME_XLSX = _shangyang_runtime_paths()
    ac_p, ac_pr, is_p, is_pr = _resolve_shangyang_mrm_quartet()
    linear_fig_dir = os.path.join(root_dir, "Figures")
    all_results = []

    for folder in os.listdir(root_dir):
        if folder.startswith("Batch") and folder.endswith("_result"):
            folder_path = os.path.join(root_dir, folder)
            for file in os.listdir(folder_path):
                if file.endswith("result1.csv"):
                    csv_path = os.path.join(folder_path, file)
                    emit_agent_line(qlog.shangyang_processing_csv(output_language, csv_path))
                    result_df = process_batch(
                        csv_path,
                        ac_p,
                        ac_pr,
                        is_p,
                        is_pr,
                    )
                    result_df["Batch"] = folder   # 标记来源
                    all_results.append(result_df)

    final_df = pd.concat(all_results, ignore_index=True)
    final_df["Ratio"] = np.where(final_df["PeakArea_IS"] > 0, 
                                 final_df["PeakArea_AC"] / final_df["PeakArea_IS"], np.nan)

    # Batch1
    _scheme_path = Path(SHANGYANG_SCHEME_XLSX)
    Batch1_Scheme = read_batch_scheme(_scheme_path, "Batch1")
    Batch1_result = final_df[final_df["Batch"] == "Batch1_result"]
    ## 线性范围
    Batch1_Linear_equation = linear_range(
        Batch1_Scheme,
        Batch1_result,
        figure_dir=linear_fig_dir,
        figure_stem="Batch1_linear",
        output_language=output_language,
    )
    # Batch2/3 的线性权重固定沿用 Batch1（无权重、1/x、1/x²、1/y…）
    Batch1_fixed_weight = Batch1_Linear_equation.get("sample_weight")
    if Batch1_Linear_equation.get("M10_pass"):
        ## LLOQ水平
        Batch1_LLOQ = extract_item(Batch1_Scheme, Batch1_result, "LLOQ", Batch1_Linear_equation, match_type="Exact")
        Batch1_LLOQ_AC_mean = np.nanmean(Batch1_LLOQ["PeakArea_AC"])
        Batch1_LLOQ_IS_mean = np.nanmean(Batch1_LLOQ["PeakArea_IS"])
        ## 选择性 每个基质，待测物及内标的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，并且不高于LLOQ样品中内标响应的5% 
        Batch1_Blank = extract_selectivity_double_blank_items(
            Batch1_Scheme, Batch1_result, Batch1_Linear_equation,
            batch_dir="Batch1_result", collect_figures=True,
        )
        Batch1_Blank["matrix_id"] = Batch1_Blank["items"].astype(str).str.extract(r"(来源\d+)")[0]
        Batch1_Blank["AC_limit"] = 0.20 * Batch1_LLOQ_AC_mean
        Batch1_Blank["IS_limit"] = 0.05 * Batch1_LLOQ_IS_mean
        Batch1_Blank["AC_pass"] = Batch1_Blank["PeakArea_AC"] <= Batch1_Blank["AC_limit"]
        Batch1_Blank["IS_pass"] = Batch1_Blank["PeakArea_IS"] <= Batch1_Blank["IS_limit"]
        Batch1_Blank["Pass"] = Batch1_Blank["AC_pass"] & Batch1_Blank["IS_pass"]
        Batch1_Blank_matrix_results = Batch1_Blank[[
            "matrix_id", "injection_orders", "PeakArea_AC", "PeakArea_IS", "AC_limit", "IS_limit",
            "AC_pass", "IS_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        ## 特异性 干扰组分的响应不应超过待测物定量下限响应的20% , 并不高于定量下限样品中内标响应的5%
        ## 空白+低浓度质控+一个真实样本（浓度高于LLOQ） ## 因为可以直接用选择性的结果，所以这里不单独进行提取了
        ## 一个真实的样本要拿到
        Batch1_Specificity = extract_item(Batch1_Scheme, Batch1_result, "LQC", Batch1_Linear_equation, match_type="Exact",
                                          batch_dir="Batch1_result", collect_figures=True)
        Batch1_Specificity["AC_pass"] = Batch1_Specificity["PeakArea_AC"] > Batch1_LLOQ_AC_mean
        Batch1_Specificity = Batch1_Specificity[Batch1_Specificity["AC_pass"]]
        Batch1_Specificity_results = Batch1_Specificity[[
            "injection_orders", "PeakArea_AC", "PeakArea_IS",  "AC_pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")

        ## 0浓度样品 自创标准，待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，
        Batch1_ZeroConcentration = extract_routine_zero_concentration_items(
            Batch1_Scheme, Batch1_result, Batch1_Linear_equation,
            batch_dir="Batch1_result", collect_figures=True,
        )
        Batch1_ZeroConcentration_selectivity = extract_selectivity_zero_concentration_items(
            Batch1_Scheme, Batch1_result, Batch1_Linear_equation,
            batch_dir="Batch1_result", collect_figures=True,
        )
        if Batch1_ZeroConcentration_selectivity is not None and len(Batch1_ZeroConcentration_selectivity) > 0:
            Batch1_ZeroConcentration_selectivity["AC_limit"] = 0.20 * Batch1_LLOQ_AC_mean
            Batch1_ZeroConcentration_selectivity["AC_pass"] = (
                Batch1_ZeroConcentration_selectivity["PeakArea_AC"]
                <= Batch1_ZeroConcentration_selectivity["AC_limit"]
            )
            Batch1_ZeroConcentration_selectivity["Pass"] = Batch1_ZeroConcentration_selectivity["AC_pass"]
            Batch1_ZeroConcentration_selectivity_results = Batch1_ZeroConcentration_selectivity[[
                "injection_orders", "PeakArea_AC", "AC_limit", "AC_pass", "Pass", "figure_AC", "figure_IS"
            ]].to_dict(orient="records")
        Batch1_ZeroConcentration["AC_limit"] = 0.20 * Batch1_LLOQ_AC_mean
        Batch1_ZeroConcentration["AC_pass"] = Batch1_ZeroConcentration["PeakArea_AC"] <= Batch1_ZeroConcentration["AC_limit"]
        Batch1_ZeroConcentration["Pass"] = Batch1_ZeroConcentration["AC_pass"]
        Batch1_ZeroConcentration_matrix_results = Batch1_ZeroConcentration[[
            "injection_orders", "PeakArea_AC", "AC_limit", "AC_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        # 残留 ULOQ后的空白样品中的残留应不超过LLOQ样品中待测物响应的20%和内标响应的5%
        Batch1_Carryover = extract_carryover_items(
            Batch1_Scheme, Batch1_result, Batch1_Linear_equation,
            batch_dir="Batch1_result", collect_figures=True,
        )
        Batch1_Carryover["AC_limit"] = 0.20 * Batch1_LLOQ_AC_mean
        Batch1_Carryover["IS_limit"] = 0.05 * Batch1_LLOQ_IS_mean
        Batch1_Carryover["AC_pass"] = Batch1_Carryover["PeakArea_AC"] <= 0.20 * Batch1_LLOQ_AC_mean
        Batch1_Carryover["IS_pass"] = Batch1_Carryover["PeakArea_IS"] <= 0.05 * Batch1_LLOQ_IS_mean
        Batch1_Carryover["Pass"] = Batch1_Carryover["AC_pass"] & Batch1_Carryover["IS_pass"]
        Batch1_Carryover_matrix_results = Batch1_Carryover[[
            "injection_orders", "PeakArea_AC", "PeakArea_IS", "AC_limit", "IS_limit",
            "AC_pass", "IS_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        ## 稀释QC (DQC) 平均准确度应在标示值的 ±15% 内，精密度（%CV）不应超过15%
        Batch1_DQC = extract_item(Batch1_Scheme, Batch1_result, "稀释QC (DQC)", Batch1_Linear_equation, match_type="Exact",
                                  batch_dir="Batch1_result", collect_figures=True)
        Batch1_DQC_nominal_concentration = [
            parse_scheme_concentration_ug_ml(x) for x in Batch1_DQC["injection_concentration"]
        ]
        Batch1_DQC_back_concentration = calculate_back_calculated(
            Batch1_DQC["Response"], Batch1_Linear_equation["slope"], Batch1_Linear_equation["intercept"]
        )
        Batch1_DQC_accuracy = (Batch1_DQC_back_concentration / Batch1_DQC_nominal_concentration) * 100
        Batch1_DQC_accuracy_mean = np.mean(Batch1_DQC_accuracy)
        Batch1_DQC_accuracy_pass = (Batch1_DQC_accuracy_mean >= 85) and (Batch1_DQC_accuracy_mean <= 115)
        Batch1_DQC_back_mean = np.mean(Batch1_DQC_back_concentration)
        Batch1_DQC_back_std = np.std(Batch1_DQC_back_concentration, ddof=1)
        Batch1_DQC_precision_cv = (Batch1_DQC_back_std / Batch1_DQC_back_mean) * 100
        Batch1_DQC_precision_cv_pass = (Batch1_DQC_precision_cv >= 0) and (Batch1_DQC_precision_cv <= 15)
        Batch1_DQC_results = {
            "injection_orders": Batch1_DQC["injection_orders"].tolist(),
            "accuracy": Batch1_DQC_accuracy.tolist(),
            "accuracy_mean": Batch1_DQC_accuracy_mean,
            "accuracy_pass": Batch1_DQC_accuracy_pass,
            "precision_cv": Batch1_DQC_precision_cv,
            "precision_pass": Batch1_DQC_precision_cv_pass,
            "overall_pass": Batch1_DQC_accuracy_pass and Batch1_DQC_precision_cv_pass,
            "figures": Batch1_DQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        ## LQC水平
        Batch1_LQC = extract_item(Batch1_Scheme, Batch1_result, "LQC", Batch1_Linear_equation, match_type="Exact")
        ## MQC水平
        Batch1_MQC = extract_item(Batch1_Scheme, Batch1_result, "MQC", Batch1_Linear_equation, match_type="Exact")
        ## HQC水平
        Batch1_HQC = extract_item(Batch1_Scheme, Batch1_result, "HQC", Batch1_Linear_equation, match_type="Exact")

    else:
        emit_agent_line(qlog.shangyang_batch_linear_skip(output_language, "Batch1"))

    # Batch2
    Batch2_Scheme = read_batch_scheme(_scheme_path, "Batch2")
    Batch2_result = final_df[final_df["Batch"] == "Batch2_result"]
    ## 线性范围
    Batch2_Linear_equation = linear_range(
        Batch2_Scheme,
        Batch2_result,
        figure_dir=linear_fig_dir,
        figure_stem="Batch2_linear",
        fixed_sample_weight=Batch1_fixed_weight,
        output_language=output_language,
    )
    if Batch2_Linear_equation.get("M10_pass"):
        ## LLOQ水平
        Batch2_LLOQ = extract_item(Batch2_Scheme, Batch2_result, "LLOQ", Batch2_Linear_equation, match_type="Exact",
                                   batch_dir="Batch2_result", collect_figures=True)
        Batch2_LLOQ_AC_mean = np.nanmean(Batch2_LLOQ["PeakArea_AC"])
        Batch2_LLOQ_IS_mean = np.nanmean(Batch2_LLOQ["PeakArea_IS"])
        ## 双空白基质样品 自创标准，待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，并且不高于LLOQ样品中内标响应的5% 
        Batch2_Blank = extract_routine_double_blank_items(
            Batch2_Scheme, Batch2_result, Batch2_Linear_equation,
            batch_dir="Batch2_result", collect_figures=True,
        )
        Batch2_Blank["AC_limit"] = 0.20 * Batch2_LLOQ_AC_mean
        Batch2_Blank["IS_limit"] = 0.05 * Batch2_LLOQ_IS_mean
        Batch2_Blank["AC_pass"] = Batch2_Blank["PeakArea_AC"] <= Batch2_Blank["AC_limit"]
        Batch2_Blank["IS_pass"] = Batch2_Blank["PeakArea_IS"] <= Batch2_Blank["IS_limit"]
        Batch2_Blank["Pass"] = Batch2_Blank["AC_pass"] & Batch2_Blank["IS_pass"]
        Batch2_Blank_matrix_results = Batch2_Blank[[
            "injection_orders", "PeakArea_AC", "PeakArea_IS", "AC_limit", "IS_limit",
            "AC_pass", "IS_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        ## 0浓度样品 自创标准，待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，
        Batch2_ZeroConcentration = extract_routine_zero_concentration_items(
            Batch2_Scheme, Batch2_result, Batch2_Linear_equation,
            batch_dir="Batch2_result", collect_figures=True,
        )
        Batch2_ZeroConcentration["AC_limit"] = 0.20 * Batch2_LLOQ_AC_mean
        Batch2_ZeroConcentration["AC_pass"] = Batch2_ZeroConcentration["PeakArea_AC"] <= Batch2_ZeroConcentration["AC_limit"]
        Batch2_ZeroConcentration["Pass"] = Batch2_ZeroConcentration["AC_pass"]
        Batch2_ZeroConcentration_matrix_results = Batch2_ZeroConcentration[[
            "injection_orders", "PeakArea_AC", "AC_limit", "AC_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")

        ## LQC水平
        Batch2_LQC = extract_item(Batch2_Scheme, Batch2_result, "LQC", Batch2_Linear_equation, match_type="Exact",
                                  batch_dir="Batch2_result", collect_figures=True)
        ## MQC水平
        Batch2_MQC = extract_item(Batch2_Scheme, Batch2_result, "MQC", Batch2_Linear_equation, match_type="Exact",
                                  batch_dir="Batch2_result", collect_figures=True)
        ## HQC水平
        Batch2_HQC = extract_item(Batch2_Scheme, Batch2_result, "HQC", Batch2_Linear_equation, match_type="Exact",
                                  batch_dir="Batch2_result", collect_figures=True)
        ## 基质效应（方案表「样品类型」为 基质来源N（LQC/HQC）/ Matrix source N (LQC/HQC)）
        Batch2_Matrix = extract_item(
            Batch2_Scheme,
            Batch2_result,
            BATCH2_MATRIX_EFFECT_SCHEME_PATTERN,
            Batch2_Linear_equation,
            match_type="Not Exact",
            batch_dir="Batch2_result",
            collect_figures=True,
        )
        Batch2_Matrix["source"] = Batch2_Matrix["items"].str.extract(r"来源(\d+)")[0].astype(int)
        Batch2_Matrix["Accuracy"] = (Batch2_Matrix["Back_concentration"] / Batch2_Matrix["injection_concentration"]) * 100
        Batch2_Matrix["Accuracy_pass"] = (Batch2_Matrix["Accuracy"] >= 85) & (Batch2_Matrix["Accuracy"] <= 115)
        Batch2_Matrix_grouped = Batch2_Matrix.groupby(["source", "injection_concentration"])
        Batch2_Matrix_group_precision = Batch2_Matrix_grouped["Response"].agg([
            ("n", "count"),
            ("Response_mean", "mean"),
            ("Response_std", "std"),
            ("Response_cv_percent", lambda x: (x.std() / x.mean() * 100) if x.mean() != 0 else np.nan),
        ]).reset_index()
        Batch2_Matrix_group_precision["Precision_pass"] = Batch2_Matrix_group_precision["Response_cv_percent"] <= 15
        Batch2_Matrix_sample_results = Batch2_Matrix[[
            "source", "Accuracy", "Accuracy_pass", "injection_concentration", "Back_concentration", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        Batch2_Matrix_group_precision_results = Batch2_Matrix_group_precision[[
            "source", "injection_concentration", "Response_mean", "Response_std", "Response_cv_percent", "Precision_pass"
        ]].to_dict(orient="records")
        ## 批次内准确度精密度
        Batch2_LLOQ["Nominal_concentration"] = Batch2_LLOQ["injection_concentration"].astype(float)
        Batch2_LLOQ["Back_concentration"] = calculate_back_calculated(
            Batch2_LLOQ["Response"],
            Batch2_Linear_equation["slope"],
            Batch2_Linear_equation["intercept"]
        )
        Batch2_LLOQ["Accuracy"] = (Batch2_LLOQ["Back_concentration"] / Batch2_LLOQ["Nominal_concentration"]) * 100
        Batch2_LLOQ["Accuracy_pass"] = (Batch2_LLOQ["Accuracy"] >= 80) & (Batch2_LLOQ["Accuracy"] <= 120)
        Batch2_LLOQ_back_mean = Batch2_LLOQ["Back_concentration"].mean()
        Batch2_LLOQ_back_std = Batch2_LLOQ["Back_concentration"].std(ddof=1)
        Batch2_LLOQ_precision_cv = (Batch2_LLOQ_back_std / Batch2_LLOQ_back_mean) * 100
        Batch2_LLOQ_precision_cv_pass = (Batch2_LLOQ_precision_cv >= 0) and (Batch2_LLOQ_precision_cv <= 15)
        Batch2_LLOQ_results = {
            "accuracy": Batch2_LLOQ["Accuracy"].tolist(),
            "accuracy_pass": Batch2_LLOQ["Accuracy_pass"].tolist(),
            "precision_cv": Batch2_LLOQ_precision_cv,
            "precision_pass": Batch2_LLOQ_precision_cv_pass,
            "figures": Batch2_LLOQ[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        Batch2_LQC["Nominal_concentration"] = Batch2_LQC["injection_concentration"].astype(float)
        Batch2_LQC["Back_concentration"] = calculate_back_calculated(
            Batch2_LQC["Response"],
            Batch2_Linear_equation["slope"],
            Batch2_Linear_equation["intercept"]
        )
        Batch2_LQC["Accuracy"] = (Batch2_LQC["Back_concentration"] / Batch2_LQC["Nominal_concentration"]) * 100
        Batch2_LQC["Accuracy_pass"] = (Batch2_LQC["Accuracy"] >= 85) & (Batch2_LQC["Accuracy"] <= 115)
        Batch2_LQC_back_mean = Batch2_LQC["Back_concentration"].mean()
        Batch2_LQC_back_std = Batch2_LQC["Back_concentration"].std(ddof=1)
        Batch2_LQC_precision_cv = (Batch2_LQC_back_std / Batch2_LQC_back_mean) * 100
        Batch2_LQC_precision_cv_pass = (Batch2_LQC_precision_cv >= 0) and (Batch2_LQC_precision_cv <= 15)
        Batch2_LQC_results = {
            "accuracy": Batch2_LQC["Accuracy"].tolist(),
            "accuracy_pass": Batch2_LQC["Accuracy_pass"].tolist(),
            "precision_cv": Batch2_LQC_precision_cv,
            "precision_pass": Batch2_LQC_precision_cv_pass,
            "figures": Batch2_LQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        Batch2_MQC["Nominal_concentration"] = Batch2_MQC["injection_concentration"].astype(float)
        Batch2_MQC["Back_concentration"] = calculate_back_calculated(
            Batch2_MQC["Response"],
            Batch2_Linear_equation["slope"],
            Batch2_Linear_equation["intercept"]
        )
        Batch2_MQC["Accuracy"] = (Batch2_MQC["Back_concentration"] / Batch2_MQC["Nominal_concentration"]) * 100
        Batch2_MQC["Accuracy_pass"] = (Batch2_MQC["Accuracy"] >= 85) & (Batch2_MQC["Accuracy"] <= 115)
        Batch2_MQC_back_mean = Batch2_MQC["Back_concentration"].mean()
        Batch2_MQC_back_std = Batch2_MQC["Back_concentration"].std(ddof=1)
        Batch2_MQC_precision_cv = (Batch2_MQC_back_std / Batch2_MQC_back_mean) * 100
        Batch2_MQC_precision_cv_pass = (Batch2_MQC_precision_cv >= 0) and (Batch2_MQC_precision_cv <= 15)
        Batch2_MQC_results = {
            "accuracy": Batch2_MQC["Accuracy"].tolist(),
            "accuracy_pass": Batch2_MQC["Accuracy_pass"].tolist(),
            "precision_cv": Batch2_MQC_precision_cv,
            "precision_pass": Batch2_MQC_precision_cv_pass,
            "figures": Batch2_MQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        Batch2_HQC["Nominal_concentration"] = Batch2_HQC["injection_concentration"].astype(float)
        Batch2_HQC["Back_concentration"] = calculate_back_calculated(
            Batch2_HQC["Response"],
            Batch2_Linear_equation["slope"],
            Batch2_Linear_equation["intercept"]
        )
        Batch2_HQC["Accuracy"] = (Batch2_HQC["Back_concentration"] / Batch2_HQC["Nominal_concentration"]) * 100
        Batch2_HQC["Accuracy_pass"] = (Batch2_HQC["Accuracy"] >= 85) & (Batch2_HQC["Accuracy"] <= 115)
        Batch2_HQC_back_mean = Batch2_HQC["Back_concentration"].mean()
        Batch2_HQC_back_std = Batch2_HQC["Back_concentration"].std(ddof=1)
        Batch2_HQC_precision_cv = (Batch2_HQC_back_std / Batch2_HQC_back_mean) * 100
        Batch2_HQC_precision_cv_pass = (Batch2_HQC_precision_cv >= 0) and (Batch2_HQC_precision_cv <= 15)
        Batch2_HQC_results = {
            "accuracy": Batch2_HQC["Accuracy"].tolist(),
            "accuracy_pass": Batch2_HQC["Accuracy_pass"].tolist(),
            "precision_cv": Batch2_HQC_precision_cv,
            "precision_pass": Batch2_HQC_precision_cv_pass,
            "figures": Batch2_HQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }


    else:
        emit_agent_line(qlog.shangyang_batch_linear_skip(output_language, "Batch2"))

    # Batch3
    Batch3_Scheme = read_batch_scheme(_scheme_path, "Batch3")
    Batch3_result = final_df[final_df["Batch"] == "Batch3_result"]
    ## 线性范围
    Batch3_Linear_equation = linear_range(
        Batch3_Scheme,
        Batch3_result,
        figure_dir=linear_fig_dir,
        figure_stem="Batch3_linear",
        fixed_sample_weight=Batch1_fixed_weight,
        output_language=output_language,
    )
    if Batch3_Linear_equation.get("M10_pass"):
        ## LLOQ水平
        Batch3_LLOQ = extract_item(Batch3_Scheme, Batch3_result, "LLOQ", Batch3_Linear_equation, match_type="Exact",
                                   batch_dir="Batch3_result", collect_figures=True)
        Batch3_LLOQ_AC_mean = np.nanmean(Batch3_LLOQ["PeakArea_AC"])
        Batch3_LLOQ_IS_mean = np.nanmean(Batch3_LLOQ["PeakArea_IS"])
        ## 双空白基质样品 自创标准，待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，并且不高于LLOQ样品中内标响应的5% 
        Batch3_Blank = extract_routine_double_blank_items(
            Batch3_Scheme, Batch3_result, Batch3_Linear_equation,
            batch_dir="Batch3_result", collect_figures=True,
        )
        Batch3_Blank["AC_limit"] = 0.20 * Batch3_LLOQ_AC_mean
        Batch3_Blank["IS_limit"] = 0.05 * Batch3_LLOQ_IS_mean
        Batch3_Blank["AC_pass"] = Batch3_Blank["PeakArea_AC"] <= Batch3_Blank["AC_limit"]
        Batch3_Blank["IS_pass"] = Batch3_Blank["PeakArea_IS"] <= Batch3_Blank["IS_limit"]
        Batch3_Blank["Pass"] = Batch3_Blank["AC_pass"] & Batch3_Blank["IS_pass"]
        Batch3_Blank_matrix_results = Batch3_Blank[[
            "injection_orders", "PeakArea_AC", "PeakArea_IS", "AC_limit", "IS_limit",
            "AC_pass", "IS_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        ## 0浓度样品 自创标准，待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，
        Batch3_ZeroConcentration = extract_routine_zero_concentration_items(
            Batch3_Scheme, Batch3_result, Batch3_Linear_equation,
            batch_dir="Batch3_result", collect_figures=True,
        )
        Batch3_ZeroConcentration["AC_limit"] = 0.20 * Batch3_LLOQ_AC_mean
        Batch3_ZeroConcentration["AC_pass"] = Batch3_ZeroConcentration["PeakArea_AC"] <= Batch3_ZeroConcentration["AC_limit"]
        Batch3_ZeroConcentration["Pass"] = Batch3_ZeroConcentration["AC_pass"]
        Batch3_ZeroConcentration_matrix_results = Batch3_ZeroConcentration[[
            "injection_orders", "PeakArea_AC", "AC_limit", "AC_pass", "Pass", "figure_AC", "figure_IS"
        ]].to_dict(orient="records")
        ## 稳定性比较的基准 每一浓度的均值应在标示浓度的±15%范围内
        Batch3_FreshLQC = extract_item(Batch3_Scheme, Batch3_result, "新鲜基准QC (LQC)", Batch3_Linear_equation, match_type="Exact",
                                     batch_dir="Batch3_result", collect_figures=True)
        Batch3_FreshLQC["Nominal_concentration"] = Batch3_FreshLQC["injection_concentration"].astype(float)
        Batch3_FreshLQC["Back_concentration"] = calculate_back_calculated(
            Batch3_FreshLQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_FreshLQC_back_mean = Batch3_FreshLQC["Back_concentration"].mean()
        Batch3_FreshLQC_nominal_mean = Batch3_FreshLQC["Nominal_concentration"].mean()
        Batch3_FreshLQC_accuracy_mean = (Batch3_FreshLQC_back_mean / Batch3_FreshLQC_nominal_mean) * 100
        Batch3_FreshLQC_overall_accuracy_pass = (85 <= Batch3_FreshLQC_accuracy_mean <= 115)
        Batch3_FreshLQC["Accuracy_pass"] = Batch3_FreshLQC_overall_accuracy_pass
        Batch3_FreshLQC_results = {
            "injection_orders": Batch3_FreshLQC["injection_orders"].tolist(),
            "back_concentration": Batch3_FreshLQC["Back_concentration"].tolist(),
            "accuracy_mean": Batch3_FreshLQC_accuracy_mean,
            "overall_accuracy_pass": Batch3_FreshLQC_overall_accuracy_pass,
            "figures": Batch3_FreshLQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        Batch3_FreshHQC = extract_item(Batch3_Scheme, Batch3_result, "新鲜基准QC (HQC)", Batch3_Linear_equation, match_type="Exact",
                                       batch_dir="Batch3_result", collect_figures=True)
        Batch3_FreshHQC["Nominal_concentration"] = Batch3_FreshHQC["injection_concentration"].astype(float)
        Batch3_FreshHQC["Back_concentration"] = calculate_back_calculated(
            Batch3_FreshHQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_FreshHQC_back_mean = Batch3_FreshHQC["Back_concentration"].mean()
        Batch3_FreshHQC_nominal_mean = Batch3_FreshHQC["Nominal_concentration"].mean()
        Batch3_FreshHQC_accuracy_mean = (Batch3_FreshHQC_back_mean / Batch3_FreshHQC_nominal_mean) * 100
        Batch3_FreshHQC_overall_accuracy_pass = (85 <= Batch3_FreshHQC_accuracy_mean <= 115)
        Batch3_FreshHQC["Accuracy_pass"] = Batch3_FreshHQC_overall_accuracy_pass
        Batch3_FreshHQC_results = {
            "injection_orders": Batch3_FreshHQC["injection_orders"].tolist(),
            "back_concentration": Batch3_FreshHQC["Back_concentration"].tolist(),
            "accuracy_mean": Batch3_FreshHQC_accuracy_mean,
            "overall_accuracy_pass": Batch3_FreshHQC_overall_accuracy_pass,
            "figures": Batch3_FreshHQC[["injection_orders", "figure_AC", "figure_IS"]].to_dict(orient="records")
        }
        ## 短期室温稳定性 需要计算准确度和精密度（仅展示，不做 pass 判定）
        Batch3_Short_termLQC = extract_item(Batch3_Scheme, Batch3_result, "短期室温稳定性 (LQC)", Batch3_Linear_equation, match_type="Exact",
                                            batch_dir="Batch3_result", collect_figures=True)
        Batch3_Short_termLQC["Nominal_concentration"] = Batch3_Short_termLQC["injection_concentration"].astype(float)
        Batch3_Short_termLQC["Back_concentration"] = calculate_back_calculated(
            Batch3_Short_termLQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_Short_termLQC["Accuracy"] = (Batch3_Short_termLQC["Back_concentration"] / Batch3_Short_termLQC["Nominal_concentration"]) * 100
        Batch3_Short_termLQC_back_mean = Batch3_Short_termLQC["Back_concentration"].mean()
        Batch3_Short_termLQC_back_std = Batch3_Short_termLQC["Back_concentration"].std(ddof=1)
        Batch3_Short_termLQC_precision_cv = (Batch3_Short_termLQC_back_std / Batch3_Short_termLQC_back_mean) * 100
        Batch3_Short_termLQC_results = {
            "injection_orders": Batch3_Short_termLQC["injection_orders"].tolist(),
            "back_concentration": Batch3_Short_termLQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_Short_termLQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_Short_termLQC_precision_cv) if pd.notna(Batch3_Short_termLQC_precision_cv) else None
        }

        Batch3_Short_termHQC = extract_item(Batch3_Scheme, Batch3_result, "短期室温稳定性 (HQC)", Batch3_Linear_equation, match_type="Exact",
                                            batch_dir="Batch3_result", collect_figures=True)
        Batch3_Short_termHQC["Nominal_concentration"] = Batch3_Short_termHQC["injection_concentration"].astype(float)
        Batch3_Short_termHQC["Back_concentration"] = calculate_back_calculated(
            Batch3_Short_termHQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_Short_termHQC["Accuracy"] = (Batch3_Short_termHQC["Back_concentration"] / Batch3_Short_termHQC["Nominal_concentration"]) * 100
        Batch3_Short_termHQC_back_mean = Batch3_Short_termHQC["Back_concentration"].mean()
        Batch3_Short_termHQC_back_std = Batch3_Short_termHQC["Back_concentration"].std(ddof=1)
        Batch3_Short_termHQC_precision_cv = (Batch3_Short_termHQC_back_std / Batch3_Short_termHQC_back_mean) * 100
        Batch3_Short_termHQC_results = {
            "injection_orders": Batch3_Short_termHQC["injection_orders"].tolist(),
            "back_concentration": Batch3_Short_termHQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_Short_termHQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_Short_termHQC_precision_cv) if pd.notna(Batch3_Short_termHQC_precision_cv) else None
        }
        ## 冻融稳定性 需要计算准确度和精密度（仅展示，不做 pass 判定）
        Batch3_FreezeLQC = extract_item(Batch3_Scheme, Batch3_result, "冻融稳定性 (LQC)", Batch3_Linear_equation, match_type="Exact",
                                        batch_dir="Batch3_result", collect_figures=True)
        Batch3_FreezeLQC["Nominal_concentration"] = Batch3_FreezeLQC["injection_concentration"].astype(float)
        Batch3_FreezeLQC["Back_concentration"] = calculate_back_calculated(
            Batch3_FreezeLQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_FreezeLQC["Accuracy"] = (Batch3_FreezeLQC["Back_concentration"] / Batch3_FreezeLQC["Nominal_concentration"]) * 100
        Batch3_FreezeLQC_back_mean = Batch3_FreezeLQC["Back_concentration"].mean()
        Batch3_FreezeLQC_back_std = Batch3_FreezeLQC["Back_concentration"].std(ddof=1)
        Batch3_FreezeLQC_precision_cv = (Batch3_FreezeLQC_back_std / Batch3_FreezeLQC_back_mean) * 100
        Batch3_FreezeLQC_results = {
            "injection_orders": Batch3_FreezeLQC["injection_orders"].tolist(),
            "back_concentration": Batch3_FreezeLQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_FreezeLQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_FreezeLQC_precision_cv) if pd.notna(Batch3_FreezeLQC_precision_cv) else None
        }
        Batch3_FreezeHQC = extract_item(Batch3_Scheme, Batch3_result, "冻融稳定性 (HQC)", Batch3_Linear_equation, match_type="Exact",
                                        batch_dir="Batch3_result", collect_figures=True)
        Batch3_FreezeHQC["Nominal_concentration"] = Batch3_FreezeHQC["injection_concentration"].astype(float)
        Batch3_FreezeHQC["Back_concentration"] = calculate_back_calculated(
            Batch3_FreezeHQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_FreezeHQC["Accuracy"] = (Batch3_FreezeHQC["Back_concentration"] / Batch3_FreezeHQC["Nominal_concentration"]) * 100
        Batch3_FreezeHQC_back_mean = Batch3_FreezeHQC["Back_concentration"].mean()
        Batch3_FreezeHQC_back_std = Batch3_FreezeHQC["Back_concentration"].std(ddof=1)
        Batch3_FreezeHQC_precision_cv = (Batch3_FreezeHQC_back_std / Batch3_FreezeHQC_back_mean) * 100
        Batch3_FreezeHQC_results = {
            "injection_orders": Batch3_FreezeHQC["injection_orders"].tolist(),
            "back_concentration": Batch3_FreezeHQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_FreezeHQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_FreezeHQC_precision_cv) if pd.notna(Batch3_FreezeHQC_precision_cv) else None
        }
        ## 长期储存稳定性 需要计算准确度和精密度（仅展示，不做 pass 判定）
        Batch3_Long_termLQC = extract_item(Batch3_Scheme, Batch3_result, "长期储存稳定性 (LQC)", Batch3_Linear_equation, match_type="Exact",
                                           batch_dir="Batch3_result", collect_figures=True)
        Batch3_Long_termLQC["Nominal_concentration"] = Batch3_Long_termLQC["injection_concentration"].astype(float)
        Batch3_Long_termLQC["Back_concentration"] = calculate_back_calculated(
            Batch3_Long_termLQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_Long_termLQC["Accuracy"] = (Batch3_Long_termLQC["Back_concentration"] / Batch3_Long_termLQC["Nominal_concentration"]) * 100
        Batch3_Long_termLQC_back_mean = Batch3_Long_termLQC["Back_concentration"].mean()
        Batch3_Long_termLQC_back_std = Batch3_Long_termLQC["Back_concentration"].std(ddof=1)
        Batch3_Long_termLQC_precision_cv = (Batch3_Long_termLQC_back_std / Batch3_Long_termLQC_back_mean) * 100
        Batch3_Long_termLQC_results = {
            "injection_orders": Batch3_Long_termLQC["injection_orders"].tolist(),
            "back_concentration": Batch3_Long_termLQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_Long_termLQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_Long_termLQC_precision_cv) if pd.notna(Batch3_Long_termLQC_precision_cv) else None
        }
        Batch3_Long_termHQC = extract_item(Batch3_Scheme, Batch3_result, "长期储存稳定性 (HQC)", Batch3_Linear_equation, match_type="Exact",
                                           batch_dir="Batch3_result", collect_figures=True)
        Batch3_Long_termHQC["Nominal_concentration"] = Batch3_Long_termHQC["injection_concentration"].astype(float)
        Batch3_Long_termHQC["Back_concentration"] = calculate_back_calculated(
            Batch3_Long_termHQC["Response"],
            Batch3_Linear_equation["slope"],
            Batch3_Linear_equation["intercept"]
        )
        Batch3_Long_termHQC["Accuracy"] = (Batch3_Long_termHQC["Back_concentration"] / Batch3_Long_termHQC["Nominal_concentration"]) * 100
        Batch3_Long_termHQC_back_mean = Batch3_Long_termHQC["Back_concentration"].mean()
        Batch3_Long_termHQC_back_std = Batch3_Long_termHQC["Back_concentration"].std(ddof=1)
        Batch3_Long_termHQC_precision_cv = (Batch3_Long_termHQC_back_std / Batch3_Long_termHQC_back_mean) * 100
        Batch3_Long_termHQC_results = {
            "injection_orders": Batch3_Long_termHQC["injection_orders"].tolist(),
            "back_concentration": Batch3_Long_termHQC["Back_concentration"].astype(float).tolist(),
            "accuracy": Batch3_Long_termHQC["Accuracy"].astype(float).tolist(),
            "precision_cv": float(Batch3_Long_termHQC_precision_cv) if pd.notna(Batch3_Long_termHQC_precision_cv) else None
        }
        ## LQC水平
        Batch3_LQC = extract_item(Batch3_Scheme, Batch3_result, "LQC", Batch3_Linear_equation, match_type="Exact")
        ## MQC水平
        Batch3_MQC = extract_item(Batch3_Scheme, Batch3_result, "MQC", Batch3_Linear_equation, match_type="Exact")
        ## HQC水平
        Batch3_HQC = extract_item(Batch3_Scheme, Batch3_result, "HQC", Batch3_Linear_equation, match_type="Exact")

    else:
        emit_agent_line(qlog.shangyang_batch_linear_skip(output_language, "Batch3"))

    ## 批间准确度、精密度  准确度应在标示值的±15%以内（LLOQ为20%），精密度（％CV）不应超过15%（LLOQ为20%）
    ## 仅纳入线性(M10)通过的批次
    Batch1_2_3_LLOQ_rows = []
    if Batch1_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch1_LLOQ["Back_concentration"]):
            Batch1_2_3_LLOQ_rows.append({
                "batch": 1,
                "injection_order": Batch1_LLOQ["injection_orders"][i],
                "nominal_concentration": Batch1_LLOQ["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch2_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch2_LLOQ["Back_concentration"]):
            Batch1_2_3_LLOQ_rows.append({
                "batch": 2,
                "injection_order": Batch2_LLOQ["injection_orders"][i],
                "nominal_concentration": Batch2_LLOQ["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch3_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch3_LLOQ["Back_concentration"]):
            Batch1_2_3_LLOQ_rows.append({
                "batch": 3,
                "injection_order": Batch3_LLOQ["injection_orders"][i],
                "nominal_concentration": Batch3_LLOQ["injection_concentration"][i],
                "back_concentration": conc,
            })
    if not Batch1_2_3_LLOQ_rows:
        Batch1_2_3_LLOQ_precision_cv = float("nan")
        Batch1_2_3_LLOQ_precision_cv_pass = False
        Batch1_2_3_LLOQ_results = {
            "batch": [],
            "injection_orders": [],
            "nominal_concentration": [],
            "back_concentration": [],
            "accuracy": [],
            "accuracy_pass": [],
            "precision_cv": Batch1_2_3_LLOQ_precision_cv,
            "precision_pass": Batch1_2_3_LLOQ_precision_cv_pass,
        }
    else:
        Batch1_2_3_LLOQ_df = pd.DataFrame(Batch1_2_3_LLOQ_rows)
        Batch1_2_3_LLOQ_df["nominal_concentration"] = pd.to_numeric(
            Batch1_2_3_LLOQ_df["nominal_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_LLOQ_df["back_concentration"] = pd.to_numeric(
            Batch1_2_3_LLOQ_df["back_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_LLOQ_df["accuracy"] = (
            Batch1_2_3_LLOQ_df["back_concentration"] / Batch1_2_3_LLOQ_df["nominal_concentration"]
        ) * 100
        Batch1_2_3_LLOQ_df["accuracy_pass"] = (Batch1_2_3_LLOQ_df["accuracy"] >= 80) & (
            Batch1_2_3_LLOQ_df["accuracy"] <= 120
        )
        Batch1_2_3_LLOQ_precision_cv = (
            Batch1_2_3_LLOQ_df["back_concentration"].std(ddof=1) / Batch1_2_3_LLOQ_df["back_concentration"].mean()
        ) * 100
        Batch1_2_3_LLOQ_precision_cv_pass = (Batch1_2_3_LLOQ_precision_cv >= 0) and (Batch1_2_3_LLOQ_precision_cv <= 20)
        Batch1_2_3_LLOQ_df["precision_cv"] = Batch1_2_3_LLOQ_precision_cv
        Batch1_2_3_LLOQ_df["precision_pass"] = Batch1_2_3_LLOQ_precision_cv_pass
        Batch1_2_3_LLOQ_results = {
            "batch": Batch1_2_3_LLOQ_df["batch"].tolist(),
            "injection_orders": Batch1_2_3_LLOQ_df["injection_order"].tolist(),
            "nominal_concentration": Batch1_2_3_LLOQ_df["nominal_concentration"].astype(float).tolist(),
            "back_concentration": Batch1_2_3_LLOQ_df["back_concentration"].astype(float).tolist(),
            "accuracy": Batch1_2_3_LLOQ_df["accuracy"].astype(float).tolist(),
            "accuracy_pass": Batch1_2_3_LLOQ_df["accuracy_pass"].tolist(),
            "precision_cv": Batch1_2_3_LLOQ_precision_cv,
            "precision_pass": Batch1_2_3_LLOQ_precision_cv_pass,
        }

    Batch1_2_3_LQC_rows = []
    if Batch1_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch1_LQC["Back_concentration"]):
            Batch1_2_3_LQC_rows.append({
                "batch": 1,
                "injection_order": Batch1_LQC["injection_orders"][i],
                "nominal_concentration": Batch1_LQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch2_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch2_LQC["Back_concentration"]):
            Batch1_2_3_LQC_rows.append({
                "batch": 2,
                "injection_order": Batch2_LQC["injection_orders"][i],
                "nominal_concentration": Batch2_LQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch3_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch3_LQC["Back_concentration"]):
            Batch1_2_3_LQC_rows.append({
                "batch": 3,
                "injection_order": Batch3_LQC["injection_orders"][i],
                "nominal_concentration": Batch3_LQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if not Batch1_2_3_LQC_rows:
        Batch1_2_3_LQC_precision_cv = float("nan")
        Batch1_2_3_LQC_precision_cv_pass = False
        Batch1_2_3_LQC_results = {
            "batch": [],
            "injection_orders": [],
            "nominal_concentration": [],
            "back_concentration": [],
            "accuracy": [],
            "accuracy_pass": [],
            "precision_cv": Batch1_2_3_LQC_precision_cv,
            "precision_pass": Batch1_2_3_LQC_precision_cv_pass,
        }
    else:
        Batch1_2_3_LQC_df = pd.DataFrame(Batch1_2_3_LQC_rows)
        Batch1_2_3_LQC_df["nominal_concentration"] = pd.to_numeric(
            Batch1_2_3_LQC_df["nominal_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_LQC_df["back_concentration"] = pd.to_numeric(
            Batch1_2_3_LQC_df["back_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_LQC_df["accuracy"] = (
            Batch1_2_3_LQC_df["back_concentration"] / Batch1_2_3_LQC_df["nominal_concentration"]
        ) * 100
        Batch1_2_3_LQC_df["accuracy_pass"] = (Batch1_2_3_LQC_df["accuracy"] >= 85) & (
            Batch1_2_3_LQC_df["accuracy"] <= 115
        )
        Batch1_2_3_LQC_precision_cv = (
            Batch1_2_3_LQC_df["back_concentration"].std(ddof=1) / Batch1_2_3_LQC_df["back_concentration"].mean()
        ) * 100
        Batch1_2_3_LQC_precision_cv_pass = (Batch1_2_3_LQC_precision_cv >= 0) and (Batch1_2_3_LQC_precision_cv <= 15)
        Batch1_2_3_LQC_df["precision_cv"] = Batch1_2_3_LQC_precision_cv
        Batch1_2_3_LQC_df["precision_pass"] = Batch1_2_3_LQC_precision_cv_pass
        Batch1_2_3_LQC_results = {
            "batch": Batch1_2_3_LQC_df["batch"].tolist(),
            "injection_orders": Batch1_2_3_LQC_df["injection_order"].tolist(),
            "nominal_concentration": Batch1_2_3_LQC_df["nominal_concentration"].astype(float).tolist(),
            "back_concentration": Batch1_2_3_LQC_df["back_concentration"].astype(float).tolist(),
            "accuracy": Batch1_2_3_LQC_df["accuracy"].astype(float).tolist(),
            "accuracy_pass": Batch1_2_3_LQC_df["accuracy_pass"].tolist(),
            "precision_cv": Batch1_2_3_LQC_precision_cv,
            "precision_pass": Batch1_2_3_LQC_precision_cv_pass,
        }

    Batch1_2_3_MQC_rows = []
    if Batch1_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch1_MQC["Back_concentration"]):
            Batch1_2_3_MQC_rows.append({
                "batch": 1,
                "injection_order": Batch1_MQC["injection_orders"][i],
                "nominal_concentration": Batch1_MQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch2_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch2_MQC["Back_concentration"]):
            Batch1_2_3_MQC_rows.append({
                "batch": 2,
                "injection_order": Batch2_MQC["injection_orders"][i],
                "nominal_concentration": Batch2_MQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch3_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch3_MQC["Back_concentration"]):
            Batch1_2_3_MQC_rows.append({
                "batch": 3,
                "injection_order": Batch3_MQC["injection_orders"][i],
                "nominal_concentration": Batch3_MQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if not Batch1_2_3_MQC_rows:
        Batch1_2_3_MQC_precision_cv = float("nan")
        Batch1_2_3_MQC_precision_cv_pass = False
        Batch1_2_3_MQC_results = {
            "batch": [],
            "injection_orders": [],
            "nominal_concentration": [],
            "back_concentration": [],
            "accuracy": [],
            "accuracy_pass": [],
            "precision_cv": Batch1_2_3_MQC_precision_cv,
            "precision_pass": Batch1_2_3_MQC_precision_cv_pass,
        }
    else:
        Batch1_2_3_MQC_df = pd.DataFrame(Batch1_2_3_MQC_rows)
        Batch1_2_3_MQC_df["nominal_concentration"] = pd.to_numeric(
            Batch1_2_3_MQC_df["nominal_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_MQC_df["back_concentration"] = pd.to_numeric(
            Batch1_2_3_MQC_df["back_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_MQC_df["accuracy"] = (
            Batch1_2_3_MQC_df["back_concentration"] / Batch1_2_3_MQC_df["nominal_concentration"]
        ) * 100
        Batch1_2_3_MQC_df["accuracy_pass"] = (Batch1_2_3_MQC_df["accuracy"] >= 85) & (
            Batch1_2_3_MQC_df["accuracy"] <= 115
        )
        Batch1_2_3_MQC_precision_cv = (
            Batch1_2_3_MQC_df["back_concentration"].std(ddof=1) / Batch1_2_3_MQC_df["back_concentration"].mean()
        ) * 100
        Batch1_2_3_MQC_precision_cv_pass = (Batch1_2_3_MQC_precision_cv >= 0) and (Batch1_2_3_MQC_precision_cv <= 15)
        Batch1_2_3_MQC_df["precision_cv"] = Batch1_2_3_MQC_precision_cv
        Batch1_2_3_MQC_df["precision_pass"] = Batch1_2_3_MQC_precision_cv_pass
        Batch1_2_3_MQC_results = {
            "batch": Batch1_2_3_MQC_df["batch"].tolist(),
            "injection_orders": Batch1_2_3_MQC_df["injection_order"].tolist(),
            "nominal_concentration": Batch1_2_3_MQC_df["nominal_concentration"].astype(float).tolist(),
            "back_concentration": Batch1_2_3_MQC_df["back_concentration"].astype(float).tolist(),
            "accuracy": Batch1_2_3_MQC_df["accuracy"].astype(float).tolist(),
            "accuracy_pass": Batch1_2_3_MQC_df["accuracy_pass"].tolist(),
            "precision_cv": Batch1_2_3_MQC_precision_cv,
            "precision_pass": Batch1_2_3_MQC_precision_cv_pass,
        }

    Batch1_2_3_HQC_rows = []
    if Batch1_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch1_HQC["Back_concentration"]):
            Batch1_2_3_HQC_rows.append({
                "batch": 1,
                "injection_order": Batch1_HQC["injection_orders"][i],
                "nominal_concentration": Batch1_HQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch2_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch2_HQC["Back_concentration"]):
            Batch1_2_3_HQC_rows.append({
                "batch": 2,
                "injection_order": Batch2_HQC["injection_orders"][i],
                "nominal_concentration": Batch2_HQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if Batch3_Linear_equation.get("M10_pass"):
        for i, conc in enumerate(Batch3_HQC["Back_concentration"]):
            Batch1_2_3_HQC_rows.append({
                "batch": 3,
                "injection_order": Batch3_HQC["injection_orders"][i],
                "nominal_concentration": Batch3_HQC["injection_concentration"][i],
                "back_concentration": conc,
            })
    if not Batch1_2_3_HQC_rows:
        Batch1_2_3_HQC_precision_cv = float("nan")
        Batch1_2_3_HQC_precision_cv_pass = False
        Batch1_2_3_HQC_results = {
            "batch": [],
            "injection_orders": [],
            "nominal_concentration": [],
            "back_concentration": [],
            "accuracy": [],
            "accuracy_pass": [],
            "precision_cv": Batch1_2_3_HQC_precision_cv,
            "precision_pass": Batch1_2_3_HQC_precision_cv_pass,
        }
    else:
        Batch1_2_3_HQC_df = pd.DataFrame(Batch1_2_3_HQC_rows)
        Batch1_2_3_HQC_df["nominal_concentration"] = pd.to_numeric(
            Batch1_2_3_HQC_df["nominal_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_HQC_df["back_concentration"] = pd.to_numeric(
            Batch1_2_3_HQC_df["back_concentration"], errors="coerce"
        ).astype(float)
        Batch1_2_3_HQC_df["accuracy"] = (
            Batch1_2_3_HQC_df["back_concentration"] / Batch1_2_3_HQC_df["nominal_concentration"]
        ) * 100
        Batch1_2_3_HQC_df["accuracy_pass"] = (Batch1_2_3_HQC_df["accuracy"] >= 85) & (
            Batch1_2_3_HQC_df["accuracy"] <= 115
        )
        Batch1_2_3_HQC_precision_cv = (
            Batch1_2_3_HQC_df["back_concentration"].std(ddof=1) / Batch1_2_3_HQC_df["back_concentration"].mean()
        ) * 100
        Batch1_2_3_HQC_precision_cv_pass = (Batch1_2_3_HQC_precision_cv >= 0) and (Batch1_2_3_HQC_precision_cv <= 15)
        Batch1_2_3_HQC_df["precision_cv"] = Batch1_2_3_HQC_precision_cv
        Batch1_2_3_HQC_df["precision_pass"] = Batch1_2_3_HQC_precision_cv_pass
        Batch1_2_3_HQC_results = {
            "batch": Batch1_2_3_HQC_df["batch"].tolist(),
            "injection_orders": Batch1_2_3_HQC_df["injection_order"].tolist(),
            "nominal_concentration": Batch1_2_3_HQC_df["nominal_concentration"].astype(float).tolist(),
            "back_concentration": Batch1_2_3_HQC_df["back_concentration"].astype(float).tolist(),
            "accuracy": Batch1_2_3_HQC_df["accuracy"].astype(float).tolist(),
            "accuracy_pass": Batch1_2_3_HQC_df["accuracy_pass"].tolist(),
            "precision_cv": Batch1_2_3_HQC_precision_cv,
            "precision_pass": Batch1_2_3_HQC_precision_cv_pass,
        }


if __name__ == "__main__":
    _shangyang_main()
