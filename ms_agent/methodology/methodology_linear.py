"""方法学单批线性拟合（复用 methodology_injection_result_analysis.linear_range）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from ms_agent.methodology.methodology_plan_analyze_runner import resolve_methodology_scheme_xlsx
from ms_agent.methodology.methodology_report import load_methodology_analysis_module
from ms_agent.methodology.methodology_scheme import (
    read_batch_scheme,
    validate_scheme_result_alignment,
)
from ms_agent.methodology.mrm_ion_pairs import resolve_mrm_quartet
from ms_agent.paths import project_root
from ms_agent.utils.i18n import injection_scheme_output_basename


def resolve_scheme_xlsx(
    explicit: Optional[Path] = None,
    out_base: Optional[Path] = None,
    *,
    output_language: str = "zh",
) -> Path:
    if explicit is not None:
        p = explicit.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"上样方案不存在：{p}")
        return p
    base = (out_base or project_root() / "out").resolve()
    resolved = resolve_methodology_scheme_xlsx(base, output_language=output_language)
    if resolved is not None and resolved.is_file():
        return resolved.resolve()
    preferred = injection_scheme_output_basename(output_language)
    raise FileNotFoundError(
        f"未找到与 output_language={output_language!r} 匹配的上样方案（{preferred!r}）。"
        "请指定 scheme_xlsx，或放置于 methodology_data/scheme/。"
    )


def build_result_df(
    result_csv: Path,
    work_dir: Path,
) -> pd.DataFrame:
    mod = load_methodology_analysis_module()
    ac_p, ac_pr, is_p, is_pr = resolve_mrm_quartet(work_dir=work_dir)
    raw = mod.process_batch(
        str(result_csv),
        ac_p,
        ac_pr,
        is_p,
        is_pr,
    )
    raw["Ratio"] = np.where(
        raw["PeakArea_IS"] > 0,
        raw["PeakArea_AC"] / raw["PeakArea_IS"],
        np.nan,
    )
    return raw


def run_batch_linear_analysis(
    batch_name: str,
    *,
    result_csv: Path,
    scheme_xlsx: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    min_points: int = 6,
    fixed_sample_weight: Optional[str] = None,
    output_language: str = "zh",
) -> Tuple[Dict[str, Any], Dict[str, Path]]:
    """
    对单批 result1.csv 做线性拟合，结合上样方案对应 BatchN 工作表。

    batch_name: Batch1 / Batch2 / Batch3
    """
    result_csv = result_csv.expanduser().resolve()
    if not result_csv.is_file():
        raise FileNotFoundError(f"result1.csv 不存在：{result_csv}")

    if work_dir is None:
        work_dir = result_csv.parent.parent
    work_dir = work_dir.expanduser().resolve()

    if out_dir is None:
        out_dir = result_csv.parent / "linear_analysis"
    out_dir = out_dir.expanduser().resolve()

    scheme_path = resolve_scheme_xlsx(scheme_xlsx, output_language=output_language)
    scheme_df = read_batch_scheme(scheme_path, batch_name)
    mod = load_methodology_analysis_module()
    result_df = build_result_df(result_csv, work_dir)
    validate_scheme_result_alignment(
        scheme_df, len(result_df), batch_name=batch_name
    )

    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    kwargs: Dict[str, Any] = {
        "min_points": min_points,
        "verbose": True,
        "figure_dir": str(fig_dir),
        "figure_stem": f"{batch_name}_linear",
        "output_language": output_language,
    }
    if fixed_sample_weight is not None:
        kwargs["fixed_sample_weight"] = fixed_sample_weight

    leq = mod.linear_range(scheme_df, result_df, **kwargs)
    fig_path = fig_dir / f"{batch_name}_linear.png"

    out_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}

    pts = leq.get("calibration_points_detail") or []
    if pts:
        pts_path = out_dir / "calibration_points.csv"
        pd.DataFrame(pts).to_csv(pts_path, index=False, encoding="utf-8-sig")
        paths["calibration_points"] = pts_path

    attempts = leq.get("weighting_attempts") or []
    if attempts:
        att_path = out_dir / "weighting_attempts.csv"
        pd.DataFrame(attempts).to_csv(att_path, index=False, encoding="utf-8-sig")
        paths["weighting_attempts"] = att_path

    if fig_path.is_file():
        paths["figure"] = fig_path.resolve()

    return leq, paths


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="方法学单批线性拟合")
    parser.add_argument("--batch", required=True, help="Batch1 / Batch2 / Batch3")
    parser.add_argument("--result-csv", type=Path, required=True)
    parser.add_argument("--scheme-xlsx", type=Path, default=None)
    parser.add_argument("--work-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--min-points", type=int, default=6)
    parser.add_argument("--lang", choices=("zh", "en"), default="zh")
    args = parser.parse_args(argv)

    work_dir = args.work_dir
    if work_dir is None:
        work_dir = args.result_csv.resolve().parent.parent

    out_dir = args.out_dir
    if out_dir is None:
        out_dir = args.result_csv.resolve().parent / "linear_analysis"

    try:
        leq, exported = run_batch_linear_analysis(
            args.batch,
            result_csv=args.result_csv,
            scheme_xlsx=args.scheme_xlsx,
            work_dir=work_dir,
            out_dir=out_dir,
            min_points=args.min_points,
            output_language=args.lang,
        )
    except Exception as exc:
        from ms_agent.utils.agent_log import emit_agent_line

        emit_agent_line(str(exc), level="err")
        return 1

    from ms_agent.utils.agent_log import emit_agent_line
    from ms_agent.utils.i18n import normalize_lang, t

    lang = normalize_lang(args.lang)
    emit_agent_line(t(lang, "=== 输出文件 ===", "=== Output files ==="))
    for key, path in exported.items():
        emit_agent_line(f"  {key}: {path}")
    m10_ok = bool(leq.get("M10_pass"))
    m10 = t(lang, "通过" if m10_ok else "未通过", "pass" if m10_ok else "fail")
    emit_agent_line(t(lang, f"线性 M10：{m10}", f"Linearity M10: {m10}"))
    desc = leq.get("linear_range_description_zh") if lang != "en" else leq.get("linear_range_description_en")
    if not desc:
        desc = leq.get("linear_range_description_zh")
    if desc:
        emit_agent_line(str(desc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
