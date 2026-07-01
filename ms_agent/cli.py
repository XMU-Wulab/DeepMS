from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

import ms_agent as ms_agent_pkg
from ms_agent.config import RunConfig
from ms_agent.analysis.npclassifier import (
    classify_highconf_level1_npclassifier,
    count_npclassifier_pathways,
    save_npclassifier_pathway_plot,
)
from ms_agent.report.combined_report import render_combined_report
from ms_agent.report.report import render_report
from ms_agent.llm.quant_root_planner import plan_quant_mrm_data_root_with_llm
from ms_agent.quant.mrm_extract import discover_candidate_data_roots, run_quan_extract_all_batches
from ms_agent.runners.r_runner import run_rscript
from ms_agent.llm.client import LLMConfig, _model_prefers_disable_thinking
from ms_agent.llm.category_picker import ALLOWED_CATEGORIES, CategoryDecision, pick_category_with_llm
from ms_agent.utils import qual_log as qlog_qual
from ms_agent.utils.i18n import (
    build_cli_argparse_texts,
    build_plan_message,
    build_plan_note,
    default_report_title,
    ion_mode_label,
    injection_scheme_input_basename,
    injection_scheme_output_basename,
    normalize_lang,
    output_language_label,
    qual_count_label,
    resolve_cli_language,
    resolve_run_language,
    t,
)
from ms_agent.llm.planner import PlanDecision, plan_mode_from_env, plan_with_llm, reconcile_plan_decision
from ms_agent.utils.human_confirm import confirm_plan_decision_if_needed
from ms_agent.llm.summarize import generate_ai_summary
from ms_agent.paths import (
    dir_lcms_params_out,
    dir_lcms_sequence_out,
    dir_qual_denova_out,
    dir_qual_novel_out,
    dir_methodology_data,
    dir_methodology_development_results_out,
    dir_methodology_plan_dir,
    dir_methodology_result_analysis_in,
    dir_quant_cal_analysis_out,
    dir_quant_cal_plan_dir,
    dir_quant_cal_result_in,
    dir_quant_isr_analysis_out,
    dir_quant_isr_plan_dir,
    dir_quant_pk_analysis_out,
    dir_quant_pk_plan_dir,
    dir_qual_data,
    dir_quant_data,
    dir_r_scripts,
    project_root,
    resolve_data_path,
)
from ms_agent.utils.agent_log import (
    AGENT_LOG_TAG,
    compact_pipeline_notes,
    emit_agent_line,
    emit_agent_notes,
    emit_agent_section,
)
from ms_agent.utils.discovery import expand_mzml_inputs
from ms_agent.methodology.context import methodology_brief_text


def generate_qual_figures(*args, **kwargs):
    from ms_agent.analysis.qual import generate_qual_figures as _impl

    return _impl(*args, **kwargs)


def run_methodology_plan_analyze_pipeline(*args, **kwargs):
    from ms_agent.methodology.methodology_plan_analyze_runner import run_methodology_plan_analyze_pipeline as _impl

    return _impl(*args, **kwargs)


def run_pk_folder_nca(*args, **kwargs):
    from ms_agent.quant.pk_analyze import run_pk_folder_nca as _impl

    return _impl(*args, **kwargs)


def run_pk_multicompound_folder(*args, **kwargs):
    from ms_agent.quant.pk_analyze_multicompound import run_pk_multicompound_folder as _impl

    return _impl(*args, **kwargs)


def run_cal_multicompound_folder(*args, **kwargs):
    from ms_agent.quant.cal_analyze import run_cal_multicompound_folder as _impl

    return _impl(*args, **kwargs)


def load_pk_mrm_weight_from_scheme(*args, **kwargs):
    from ms_agent.quant.pk_report import load_pk_mrm_weight_from_scheme as _impl

    return _impl(*args, **kwargs)


def run_isr_folder_nca(*args, **kwargs):
    from ms_agent.quant.ISR_analyze import run_isr_folder_nca as _impl

    return _impl(*args, **kwargs)


def run_lcms_params_generate(*args, **kwargs):
    from ms_agent.lcms_params import run_lcms_params_generate as _impl

    return _impl(*args, **kwargs)


def run_lcms_sequence_build(*args, **kwargs):
    from ms_agent.lcms_sequence import run_lcms_sequence_build as _impl

    return _impl(*args, **kwargs)


def run_qual_novel_annotation(*args, **kwargs):
    from ms_agent.qual_novel import run_qual_novel_annotation as _impl

    return _impl(*args, **kwargs)


def resolve_methodology_plan_workdir(*args, **kwargs):
    from ms_agent.methodology.plan_batch_runner import resolve_methodology_plan_workdir as _impl

    return _impl(*args, **kwargs)


def run_methodology_plan_generate(*args, **kwargs):
    from ms_agent.methodology.plan_batch_runner import run_methodology_plan_generate as _impl

    return _impl(*args, **kwargs)


def run_quant_isr_plan_generate(*args, **kwargs):
    from ms_agent.methodology.plan_batch_runner import run_quant_isr_plan_generate as _impl

    return _impl(*args, **kwargs)


def run_quant_pk_plan_generate(*args, **kwargs):
    from ms_agent.methodology.plan_batch_runner import run_quant_pk_plan_generate as _impl

    return _impl(*args, **kwargs)
from ms_agent.utils.data_inventory import build_run_inventory, mzml_relative_paths, rel_posix


HIGH_CONF_SCORE_THRESHOLD = 0.9


def _strip_redundant_log_prefix(msg: str) -> str:
    s = str(msg or "").strip()
    for prefix in (
        "[DeepMS]",
        "[agent]",
        "[PK]",
        "[ISR]",
        "[Cal]",
        "[METH]",
        "[Quant]",
        "[debug]",
    ):
        if s.startswith(prefix):
            s = s[len(prefix) :].lstrip()
            break
    if s.upper().startswith("ERROR:"):
        s = s[6:].lstrip()
    return s


def _log(msg: str, *, tag: str = AGENT_LOG_TAG, level: Optional[str] = None) -> None:
    text = str(msg or "")
    if not text.strip():
        return
    for line in text.splitlines():
        part = _strip_redundant_log_prefix(line.rstrip())
        if part:
            emit_agent_line(part, tag=tag, level=level)


def _log_notes(notes: List[str], *, tag: str = AGENT_LOG_TAG, compact: bool = True) -> None:
    if notes:
        emit_agent_notes(notes, tag=tag, compact=compact)


def _resolve_llm_plan_file_path(plan_file: str, base_dir: Path) -> Path:
    raw = Path(str(plan_file or "").strip()).expanduser()
    if raw.is_file():
        return raw.resolve()
    for root in (Path.cwd(), base_dir):
        cand = (root / raw).resolve()
        if cand.is_file():
            return cand
    return raw.resolve()


def _read_llm_plan_text(
    *,
    llm_plan_text: Optional[str],
    llm_plan_file: Optional[str],
    llm_plan_stdin: bool,
    base_dir: Path,
    output_language: Optional[str] = None,
) -> str:
    from ms_agent.utils.i18n import normalize_lang, resolve_cli_language, t

    lang = normalize_lang(output_language or resolve_cli_language())
    text = str(llm_plan_text or "").strip()
    if text:
        return text
    if llm_plan_file:
        plan_path = _resolve_llm_plan_file_path(llm_plan_file, base_dir)
        if not plan_path.is_file():
            _log(
                t(
                    lang,
                    f"错误：找不到 llm plan 文件：{llm_plan_file}（解析路径：{plan_path.as_posix()}）",
                    f"Error: llm plan file not found: {llm_plan_file} (resolved: {plan_path.as_posix()})",
                ),
                level="err",
            )
            return ""
        try:
            return plan_path.read_text(encoding="utf-8").strip()
        except OSError as e:
            _log(
                t(
                    lang,
                    f"错误：无法读取 llm plan 文件 {plan_path.as_posix()}：{e}",
                    f"Error: cannot read llm plan file {plan_path.as_posix()}: {e}",
                ),
                level="err",
            )
            return ""
    if llm_plan_stdin:
        try:
            import sys

            return sys.stdin.read().strip()
        except OSError as e:
            _log(
                t(
                    lang,
                    f"错误：无法从标准输入读取 llm plan：{e}",
                    f"Error: cannot read llm plan from stdin: {e}",
                ),
                level="err",
            )
            return ""
    return ""


def _compound_keys(series: pd.Series) -> pd.Series:
    keys = series.fillna("").astype(str).str.strip().str.casefold()
    return keys.mask(keys == "nan", "")


def _count_unique_compounds(df: Optional[pd.DataFrame], identity_col: str = "Identity") -> int:
    if df is None or df.empty or identity_col not in df.columns:
        return 0
    keys = _compound_keys(df[identity_col])
    return int(keys[keys != ""].nunique())


def _dedup_by_identity_max_intensity(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "Identity" not in df.columns:
        return df
    intensity_col = next(
        (col for col in ["MS1_intensity", "POS_MS1_intensity", "NEG_MS1_intensity", "intensity"] if col in df.columns),
        None,
    )
    intensity = (
        pd.to_numeric(df[intensity_col], errors="coerce")
        if intensity_col is not None
        else pd.Series([pd.NA] * len(df), index=df.index, dtype="Float64")
    )
    score = (
        pd.to_numeric(df["MS2_similarity_score"], errors="coerce")
        if "MS2_similarity_score" in df.columns
        else pd.Series([pd.NA] * len(df), index=df.index, dtype="Float64")
    )
    return (
        df.assign(_compound_key=_compound_keys(df["Identity"]), _dedup_intensity=intensity, _dedup_score=score)
        .query("_compound_key != ''")
        .sort_values(["_dedup_intensity", "_dedup_score"], ascending=[False, False], na_position="last")
        .drop_duplicates(subset=["_compound_key"], keep="first")
        .drop(columns=["_compound_key", "_dedup_intensity", "_dedup_score"])
        .copy()
    )


def _deduplicate_compounds_by_intensity(
    df: pd.DataFrame,
    *,
    identity_col: str = "Identity",
    intensity_col: str = "MS1_intensity",
    score_col: str = "MS2_similarity_score",
) -> pd.DataFrame:
    if df is None or df.empty or identity_col not in df.columns:
        return df

    work = df.copy()
    work["_compound_key"] = _compound_keys(work[identity_col])
    if intensity_col in work.columns:
        work["_dedup_intensity"] = pd.to_numeric(work[intensity_col], errors="coerce")
    else:
        work["_dedup_intensity"] = pd.NA
    if score_col in work.columns:
        work["_dedup_score"] = pd.to_numeric(work[score_col], errors="coerce")
    else:
        work["_dedup_score"] = pd.NA

    return (
        work[work["_compound_key"] != ""]
        .sort_values(["_dedup_intensity", "_dedup_score"], ascending=[False, False], na_position="last")
        .drop_duplicates(subset=["_compound_key"], keep="first")
        .drop(columns=["_compound_key", "_dedup_intensity", "_dedup_score"])
        .copy()
    )


def _run_sirius_denova(*, input_files: List[Path], out_dir: Path, lang: str = "zh") -> None:
    """
    Run SIRIUS de novo workflow for selected mzML files.
    The caller is responsible for deciding which files are sample files.
    """
    if not input_files:
        raise RuntimeError(
            t(lang, "de novo: 未解析到可用于 SIRIUS 的 mzML 文件。", "de novo: no mzML files resolved for SIRIUS.")
        )
    sirius_exe = shutil.which("sirius")
    if not sirius_exe:
        raise RuntimeError(
            t(
                lang,
                "de novo: 未找到 sirius 命令。请确认 SIRIUS 已安装并加入 PATH。",
                "de novo: sirius not found in PATH. Install SIRIUS and ensure it is on PATH.",
            )
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    _log(
        t(
            lang,
            "de novo 鉴别需要 SIRIUS 登录。若尚未登录，请先运行：",
            "De novo identification requires SIRIUS login. If not logged in, run:",
        )
    )
    _log("  sirius login -u=<your email> -p=<your password>")

    for mzml in input_files:
        if not mzml.exists():
            raise RuntimeError(
                t(lang, f"de novo: mzML 不存在：{mzml}", f"de novo: mzML not found: {mzml}")
            )
        cmd = [
            sirius_exe,
            "--input",
            str(mzml.resolve()),
            "formulas",
            "fingerprints",
            "msnovelist",
            "write-summaries",
            "--output",
            str(out_dir.resolve()),
        ]
        _log(t(lang, "正在运行 SIRIUS de novo：", "Running SIRIUS de novo:"))
        _log("  " + " ".join(cmd))
        subprocess.run(cmd, cwd=str(project_root()), check=True)


def _count_rows_safe(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            n = -1
            for n, _ in enumerate(f):
                pass
            return max(n, 0)
    except Exception:
        return 0


def _load_csv_if_exists(path: Path) -> Optional[pd.DataFrame]:
    if not path.exists():
        return None
    try:
        return pd.read_csv(path)
    except Exception:
        return None


def _insert_analysis_data_note_before_output(
    notes: List[str], analysis_data_line: str, out: Path, lang: str = "zh"
) -> None:
    """将「分析数据目录」插在「输出目录」备注之前，便于报告阅读顺序。"""
    out_line = t(lang, f"输出目录：{out.as_posix()}", f"Output directory: {out.as_posix()}")
    try:
        i = notes.index(out_line)
        notes.insert(i, analysis_data_line)
    except ValueError:
        notes.append(analysis_data_line)


def _report_rel_path(path: Path, report_out: Path) -> str:
    """报告 HTML 位于 report_out 时，资源文件相对 URL（跨子目录时用 ..）。"""
    ap = path.resolve()
    ro = report_out.resolve()
    try:
        return ap.relative_to(ro).as_posix()
    except ValueError:
        import os

        return Path(os.path.relpath(str(ap), str(ro))).as_posix()


def _paths_match_plan_entry(f: Path, base: Path, tokens: List[str]) -> bool:
    """匹配 LLM 返回的相对路径或文件名（与 preselected / plan_sample 兼容）。"""
    r = rel_posix(f, base)
    for x in tokens:
        x = str(x).strip()
        if not x:
            continue
        if r == x or f.name == x:
            return True
    return False


def _slugify(s: str) -> str:
    s = str(s or "").strip()
    if not s:
        return "category"
    # keep ascii letters/numbers/_-
    out = re.sub(r"[^A-Za-z0-9_\-]+", "_", s).strip("_")
    return out or "category"


def _count_category_matches_from_np_enriched(df_np: pd.DataFrame, *, category: str) -> int:
    """
    仅按 NPClassifier_pathway 匹配指定 category（支持单元格内多类别，用分号分隔），
    返回命中的“行数”。不解析 RT/mz，也不写文件。
    """
    if df_np is None or df_np.empty:
        return 0
    if "NPClassifier_pathway" not in df_np.columns:
        return 0
    cat = str(category).strip()
    if not cat:
        return 0

    # 类似 grep：在 "A; B" 中匹配任意一个 token（忽略大小写）；用非捕获组避免 pandas 对“捕获组”的 UserWarning
    pat = rf"(?:^|;)\s*{re.escape(cat)}\s*(?:;|$)"
    mask = (
        df_np["NPClassifier_pathway"]
        .astype(str)
        .str.contains(pat, case=False, regex=True, na=False)
    )
    return int(mask.sum())



def _infer_mode_from_filenames(paths: List[Path]) -> str:
    """
    基于文件名的轻量 heuristics 推断正/负离子模式。
    - 强信号：POS/Positive/+ 与 NEG/Negative（以及常见 token 分隔）
    - 弱信号：仅在存在明显 token 时才使用 '-'（因为 '-' 在文件名里过于常见）
    返回 "POS" 或 "NEG"（默认 NEG，兼容旧逻辑）。
    """
    if not paths:
        return "NEG"

    pos_score = 0
    neg_score = 0
    # token 边界：避免把 "position" 误判为 "pos"
    pos_token = re.compile(r"(^|[^a-z0-9])(pos|positive)([^a-z0-9]|$)", re.I)
    neg_token = re.compile(r"(^|[^a-z0-9])(neg|negative)([^a-z0-9]|$)", re.I)
    minus_token = re.compile(r"(^|[^a-z0-9])(-)([^a-z0-9]|$)")
    for p in paths:
        name = p.name
        stem = p.stem  # filename without suffix, e.g. "GC-" for "GC-.mzML"
        low = name.lower()
        if pos_token.search(low):
            pos_score += 3
        if neg_token.search(low):
            neg_score += 3

        # plus sign is quite specific in MS file naming
        if "+" in name or stem.endswith("+"):
            pos_score += 2

        # '-' is too common in general; but in MS naming patterns like "GC-.mzML" / "MeOH-.mzML"
        # the stem often ends with '-' to indicate NEG. We count that as a strong NEG signal.
        if stem.endswith("-"):
            neg_score += 2
        # legacy weak signal: only count '-' when NEG token is also present somewhere
        elif "-" in name and neg_token.search(low) and minus_token.search(name):
            neg_score += 1

    return "POS" if pos_score > neg_score else "NEG"


def _split_files_by_mode(paths: List[Path]) -> tuple[List[Path], List[Path], List[Path]]:
    """
    将输入文件按文件名特征粗略划分为 POS/NEG/UNKNOWN。
    规则尽量保守，避免误判：
    - POS：包含 token POS/Positive 或文件名包含 '+' 或 stem 以 '+' 结尾（xxx+.mzML）
    - NEG：包含 token NEG/Negative 或 stem 以 '-' 结尾（xxx-.mzML）
    其余归为 UNKNOWN（不会在双模式自动运行时使用）。
    """
    pos_token = re.compile(r"(^|[^a-z0-9])(pos|positive)([^a-z0-9]|$)", re.I)
    neg_token = re.compile(r"(^|[^a-z0-9])(neg|negative)([^a-z0-9]|$)", re.I)

    pos_files: List[Path] = []
    neg_files: List[Path] = []
    unknown: List[Path] = []
    for p in paths:
        name = p.name
        low = name.lower()
        stem = p.stem
        # "+/-" 可能出现在 stem 末尾：GC+.mzML / GC-.mzML
        is_pos = bool(pos_token.search(low)) or ("+" in name) or stem.endswith("+")
        is_neg = bool(neg_token.search(low)) or stem.endswith("-")
        if is_pos and not is_neg:
            pos_files.append(p)
        elif is_neg and not is_pos:
            neg_files.append(p)
        else:
            unknown.append(p)
    return pos_files, neg_files, unknown


def _skip_generic_agent_report(
    analysis_tag: str,
    *,
    is_methodology: bool,
    is_pk_plan_generate: bool,
    is_isr_plan_generate: bool,
) -> bool:
    """已有专用 HTML 报告（或无需 HTML）时，跳过通用 report.html（运行备注汇总页）。"""
    if is_pk_plan_generate or is_isr_plan_generate:
        return True
    if is_methodology:
        return True
    if analysis_tag in {"quant_pk", "quant_isr", "quant_cal", "qual_novel"}:
        return True
    return False


def _qual_out_root(out_base: Path) -> Path:
    """定性产物根目录：<--out>/qual/（其下为 POS、NEG、combined_result）。"""
    return (out_base / "qual").resolve()


def _qual_mode_out_dir(out_base: Path, mode: str, *, folder_mode: bool = False) -> Path:
    m = str(mode).strip().upper()
    if folder_mode:
        return (_qual_out_root(out_base) / "Files" / m).resolve()
    return (_qual_out_root(out_base) / m).resolve()


def _mode_results_exist(out_base: Path, mode: str, *, folder_mode: bool = False) -> bool:
    """
    判断某个离子模式是否已完成（用于跳过重复分析）。
    仅以定性主产物为准：
    - qual/模式/qual_result/all.csv（R 脚本主要产物）
    只要 all.csv 存在即视为该模式已跑过（用户可手动删除该文件以强制重跑）。
    """
    mode_dir = _qual_mode_out_dir(out_base, mode, folder_mode=folder_mode)
    all_csv = mode_dir / "qual_result" / "all.csv"
    return all_csv.exists()


def _render_combined_report(
    *,
    combined_dir: Path,
    combined_csv: Path,
    project_title: str,
    notes: List[str],
    output_language: str = "zh",
) -> None:
    """
    为 combined_result.csv 生成一个简易 report.html，便于查看合并结果。
    使用 combined_result 专用模板（不复用 render_report 的 report.html.j2）。
    """
    try:
        if not combined_csv.exists():
            return
        df = pd.read_csv(combined_csv)
        if df is None or df.empty:
            return

        # 简单统计：matched / pos_only / neg_only（按是否同时有 POS_Identity 与 NEG_Identity 判定）
        def _nz(s: pd.Series) -> pd.Series:
            return s.notna() & (s.astype(str).str.strip() != "")

        pos_id_col = "POS_Identity" if "POS_Identity" in df.columns else None
        neg_id_col = "NEG_Identity" if "NEG_Identity" in df.columns else None
        matched = 0
        pos_only = 0
        neg_only = 0
        compound_species = 0
        if pos_id_col and neg_id_col:
            pos_ok = _nz(df[pos_id_col])
            neg_ok = _nz(df[neg_id_col])
            matched = int((pos_ok & neg_ok).sum())
            pos_only = int((pos_ok & (~neg_ok)).sum())
            neg_only = int(((~pos_ok) & neg_ok).sum())
            identity = df[pos_id_col].copy()
            identity[~pos_ok] = df.loc[~pos_ok, neg_id_col]
            compound_species = int(_compound_keys(identity)[_compound_keys(identity) != ""].nunique())

        counts = {
            "合并表总行数": int(len(df)),
            "合并表化合物种数": compound_species,
            "POS/NEG 同时命中行数": matched,
            "仅 POS 命中行数": pos_only,
            "仅 NEG 命中行数": neg_only,
        }

        combined_notes = list(notes or [])
        combined_notes.append(qlog_qual.combined_table_file(output_language, combined_csv.as_posix()))
        combined_notes.append(qlog_qual.combined_match_rule(output_language))

        render_combined_report(
            out_dir=combined_dir,
            project_title=f"{project_title}{qlog_qual.combined_title_suffix(output_language)}",
            combined_csv=combined_csv,
            summary=counts,
            notes=combined_notes,
            preview_rows=200,
            output_language=output_language,
        )
    except Exception:
        # report 失败不影响主流程
        return


def run(
    out_dir: str,
    config_path: Optional[str] = None,
    project_title: str = "",
    r_quant_script: Optional[str] = None,
    r_qual_script: Optional[str] = None,
    r_qual_extract_script: Optional[str] = None,
    r_qual_bg_script: Optional[str] = None,
    r_qual_analysis_script: Optional[str] = None,
    rscript_exe: Optional[str] = None,
    mode: str = "auto",  # "auto"|"POS"|"NEG"
    _internal_child: bool = False,
    # 仅 BOTH 子流程传入：当前模式下的 mzML 路径列表；顶层为 None 时从「input_data/qual_data/」递归扫描
    _mzml_patterns: Optional[List[str]] = None,
    # 内部标记：定性按固定目录 files/POS|NEG 的“文件夹模式”执行（提取全部谱图，不做背景扣除）
    _qual_folder_mode: bool = False,
    category: Optional[str] = None,
    llm_category_text: Optional[str] = None,
    llm_category_file: Optional[str] = None,
    # 可选：由父流程（顶层 LLM category 解析）传入的决策，子流程复用以避免重复调用 LLM
    category_decision: Optional[CategoryDecision] = None,
    llm_model: Optional[str] = None,
    llm_base_url: Optional[str] = None,
    llm_api_key_env: Optional[str] = None,
    llm_plan_text: Optional[str] = None,
    llm_plan_file: Optional[str] = None,
    llm_plan_stdin: bool = False,
    plan_r_quant_dir: Optional[str] = None,
    plan_r_qual_dir: Optional[str] = None,
    qual_db_dir: Optional[str] = None,
    # 可选：由上层（LLM plan / BOTH 拆分）显式指定本次运行使用的样本/背景文件名（仅文件名，不含路径）
    # 若提供，则优先使用这些来选 sample/background；否则走原来的 LLM plan / heuristics。
    preselected_sample_files: Optional[List[str]] = None,
    preselected_background_files: Optional[List[str]] = None,
    output_language: Optional[str] = None,
) -> int:
    cfg = RunConfig.load(config_path)
    base_dir = project_root()
    # 输出根目录默认 ./out；定性分流到 ./out/qual/POS|NEG（文件夹模式为 ./out/qual/Files/POS|NEG）
    out_dir_s = str(out_dir or "out").strip() or "out"
    out_base = Path(out_dir_s).resolve()
    out_base.mkdir(parents=True, exist_ok=True)

    notes: List[str] = []
    llm_plan_text = _read_llm_plan_text(
        llm_plan_text=llm_plan_text,
        llm_plan_file=llm_plan_file,
        llm_plan_stdin=llm_plan_stdin,
        base_dir=base_dir,
        output_language=output_language,
    )

    output_lang = resolve_run_language(explicit=output_language, plan_text=llm_plan_text)

    def _L(zh: str, en: str) -> str:
        return t(output_lang, zh, en)

    _log(
        f"ms_agent v{ms_agent_pkg.__version__} @ {Path(ms_agent_pkg.__file__).resolve().parent.as_posix()}",
        tag=AGENT_LOG_TAG,
    )
    if llm_plan_file:
        pp = _resolve_llm_plan_file_path(llm_plan_file, base_dir)
        _log(f"{_L('plan 路径', 'plan path')}: {pp.as_posix()}")
    elif llm_plan_text and not output_language:
        _log(
            f"i18n: {output_language_label(output_lang)} "
            f"({_L('由 plan 正文推断', 'inferred from plan')})"
        )

    if not str(project_title or "").strip():
        project_title = default_report_title(output_lang)
    _auto_report_title = project_title

    os.environ["MS_AGENT_OUTPUT_LANGUAGE"] = output_lang

    # llm-category text can be provided via --llm-category-file
    if (not llm_category_text or not str(llm_category_text).strip()) and llm_category_file:
        try:
            llm_category_text = Path(llm_category_file).read_text(encoding="utf-8").strip()
        except Exception as e:
            notes.append(qlog_qual.llm_category_read_fail(output_lang, str(e)))

    additional_requested = bool(
        (category and str(category).strip()) or (llm_category_text and str(llm_category_text).strip())
    )

    # 顶层：递归扫描「input_data/qual_data/」；BOTH 子流程：使用父级传入的 _mzml_patterns
    _qdir = dir_qual_data()
    if _mzml_patterns:
        files = expand_mzml_inputs(_mzml_patterns, project_root=base_dir)
        _log(f"{_L(f'子流程：已载入 {len(files)} 个 mzML（按 POS/NEG 拆分）。', f'Sub-process: loaded {len(files)} mzML file(s) (POS/NEG split).')}")
    elif _qdir.is_dir():
        files = expand_mzml_inputs([str(_qdir)], project_root=base_dir)
    else:
        files = []
        _log(
            t(
                output_lang,
                "未找到「input_data/qual_data」目录（项目根下应存在该文件夹）；"
                "定量请在 LLM 计划中说明，并由其在「input_data/quant_data」下选择 data_root；方法学可无 mzML。",
                "Qualitative data directory not found (expected under project root); "
                "for quant workflows specify data_root in the LLM plan; methodology may run without mzML.",
            )
        )

    # Internal R scripts (bundled with tool)
    # base_dir == project_root()；R 脚本在 ms_agent/r_scripts/
    if r_quant_script is None:
        r_quant_script = str(dir_r_scripts() / "quant_example.R")
    if r_qual_extract_script is None:
        r_qual_extract_script = str(dir_r_scripts() / "qual_extract.R")
    if r_qual_bg_script is None:
        r_qual_bg_script = str(dir_r_scripts() / "qual_background_remove.R")
    if r_qual_analysis_script is None:
        r_qual_analysis_script = str(dir_r_scripts() / "qual_analysis.R")
    
    # Internal resources defaults
    if plan_r_qual_dir is None:
        plan_r_qual_dir = str(dir_r_scripts())
    if qual_db_dir is None:
        db_path = base_dir / "database"
        if db_path.exists():
            qual_db_dir = str(db_path)


    # LLM 计划（顶层）；BOTH 子流程仅带 _mzml_patterns，不再调 LLM
    skip_llm_plan = bool(_internal_child and _mzml_patterns)
    plan_result: Optional[PlanDecision] = None
    planned_analysis: Optional[str] = None  # "quant"|"quant_pk"|"quant_isr"|"methodology"|"qual"|"qc_only"|"pk_plan_generate"|"isr_plan_generate"|"lcms_params"|"qual_novel"
    plan_mode: str = "NEG"  # "POS"|"NEG"|"BOTH"
    plan_sample: List[str] = [str(x).strip() for x in (preselected_sample_files or []) if str(x).strip()]
    plan_background: List[str] = [str(x).strip() for x in (preselected_background_files or []) if str(x).strip()]

    if skip_llm_plan:
        planned_analysis = "qual"
        _pm = str(mode or "NEG").strip().upper()
        plan_mode = _pm if _pm in {"POS", "NEG", "BOTH"} else "NEG"
        notes.append(qlog_qual.subprocess_both_split(output_lang, plan_mode, len(files)))
    else:
        if llm_plan_file:
            if not (llm_plan_text and str(llm_plan_text).strip()):
                llm_plan_text = _read_llm_plan_text(
                    llm_plan_text=llm_plan_text,
                    llm_plan_file=llm_plan_file,
                    llm_plan_stdin=False,
                    base_dir=base_dir,
                    output_language=output_lang,
                )
        if not llm_plan_text and llm_plan_stdin:
            try:
                import sys

                llm_plan_text = sys.stdin.read().strip()
            except Exception as e:
                notes.append(qlog_qual.llm_plan_stdin_fail(output_lang, str(e)))
        if not llm_plan_text:
            raise SystemExit(
                _L(
                    "run: 现已切换为仅 LLM 调度模式。请提供 --llm-plan / --llm-plan-file / --llm-plan-stdin。",
                    "run: LLM scheduling only. Provide --llm-plan, --llm-plan-file, or --llm-plan-stdin.",
                )
            )

        inv = build_run_inventory(base_dir=base_dir)
        mzml_rel_paths = mzml_relative_paths(files, base_dir)
        _log(
            f"{_L('正在调用 LLM 生成处理计划（分析类型 / 模式 / 文件与目录）...', 'Calling LLM to build execution plan (analysis / mode / files & paths)...')}"
            f" [{_L('分阶段', 'staged') if plan_mode_from_env() == 'staged' else _L('单次', 'legacy')}]"
        )
        try:
            plan_cfg = LLMConfig(
                enabled=True,
                base_url=str(llm_base_url or cfg.llm.base_url),
                model=str(llm_model or cfg.llm.model),
                api_key_env=str(llm_api_key_env or cfg.llm.api_key_env),
                timeout_sec=int(cfg.llm.timeout_sec),
                max_tokens=int(cfg.llm.max_tokens),
                temperature=float(cfg.llm.temperature),
            )
            if _model_prefers_disable_thinking(plan_cfg.model):
                _log(
                    f"{_L('LLM plan：Qwen3 类模型将关闭 thinking 并提高 max_tokens', 'LLM plan: Qwen3-like model; disabling thinking, raising max_tokens')}"
                )
            plan_result = plan_with_llm(
                cfg=plan_cfg,
                user_prompt=llm_plan_text,
                mzml_relative_paths=mzml_rel_paths,
                qual_inventory=inv["qual_inventory"],
                quant_inventory=inv["quant_inventory"],
                quant_data_root_candidates=inv["quant_data_root_candidates"],
                methodology_inventory=inv["methodology_inventory"],
                methodology_plan_xlsx_candidates=inv["methodology_plan_xlsx_candidates"],
                methodology_analyze_scheme_xlsx_candidates=inv.get(
                    "methodology_analyze_scheme_xlsx_candidates", []
                ),
                methodology_result_study_xlsx_candidates=inv.get(
                    "methodology_result_study_xlsx_candidates", []
                ),
                pk_plan_xlsx_candidates=inv.get("pk_plan_xlsx_candidates", []),
                pk_data_root_candidates=inv.get("pk_data_root_candidates", []),
                pk_analyze_scheme_xlsx_candidates=inv.get("pk_analyze_scheme_xlsx_candidates", []),
                isr_plan_xlsx_candidates=inv.get("isr_plan_xlsx_candidates", []),
                isr_pk_curve_data_candidates=inv.get("isr_pk_curve_data_candidates", []),
                isr_data_root_candidates=inv.get("isr_data_root_candidates", []),
                isr_analyze_scheme_xlsx_candidates=inv.get("isr_analyze_scheme_xlsx_candidates", []),
                cal_data_root_candidates=inv.get("cal_data_root_candidates", []),
                cal_analyze_scheme_xlsx_candidates=inv.get("cal_analyze_scheme_xlsx_candidates", []),
                cal_parameters_xlsx_candidates=inv.get("cal_parameters_xlsx_candidates", []),
                lcms_params_dam_template_candidates=inv.get("lcms_params_dam_template_candidates", []),
                lcms_params_csv_candidates=inv.get("lcms_params_csv_candidates", []),
                lcms_sequence_csv_candidates=inv.get("lcms_sequence_csv_candidates", []),
                qual_novel_xlsx_candidates=inv.get("qual_novel_xlsx_candidates", []),
                r_quant_dir=plan_r_quant_dir or "ms_agent/r_scripts",
                r_qual_dir=plan_r_qual_dir or "ms_agent/r_scripts",
            )
            decision = plan_result
            if getattr(decision, "plan_requires_user_retry", False):
                raw_resp = str(getattr(decision, "raw_response", "") or "").strip()
                if raw_resp:
                    debug_dir = (out_base / "debug").resolve()
                    debug_dir.mkdir(parents=True, exist_ok=True)
                    raw_file = (debug_dir / "llm_plan_raw_response.txt").resolve()
                    try:
                        raw_file.write_text(raw_resp, encoding="utf-8")
                        _log(f"{_L(f'已保存 LLM 原始返回：{raw_file.as_posix()}', f'Saved raw LLM response: {raw_file.as_posix()}')}")
                    except Exception as e_write:
                        _log(f"{_L(f'保存 LLM 原始返回失败：{e_write}', f'Failed to save raw LLM response: {e_write}')}")

                    preview = raw_resp[:2000]
                    if len(raw_resp) > 2000:
                        preview += "\n...[truncated]"
                    _log(f"{_L('LLM 原始返回预览：', 'Raw LLM response preview:')}")
                    _log(preview)
                _hint = getattr(decision, "plan_retry_message", None) or _L(
                    "请重新填写 plan 或需求说明后重试。",
                    "Please revise the plan or requirements and retry.",
                )
                raise SystemExit(f"llm-plan: {_hint}")
            decision = reconcile_plan_decision(decision, llm_plan_text or "")
            plan_result = decision
            planned_analysis = str(getattr(decision, "analysis", "")).strip().lower() or None
            output_lang = resolve_run_language(
                explicit=output_language,
                plan_result=decision,
                plan_text=llm_plan_text,
            )
            os.environ["MS_AGENT_OUTPUT_LANGUAGE"] = output_lang
            if project_title in (
                _auto_report_title,
                default_report_title("zh"),
                default_report_title("en"),
            ):
                project_title = default_report_title(output_lang)
            plan_mode = str(getattr(decision, "mode", "NEG")).strip().upper()
            if plan_mode not in {"POS", "NEG", "BOTH"}:
                plan_mode = "NEG"
            analysis_desc = planned_analysis or "qc_only"
            notes.append(build_plan_note(decision, output_lang))
            emit_agent_section(_L("📋 分析计划已生成", "📋 Analysis plan generated"), tag=AGENT_LOG_TAG)
            plan_msg = build_plan_message(
                decision, output_lang, out_base=out_base, base_dir=base_dir
            )
            _log(plan_msg)
            confirm_plan_decision_if_needed(decision, lang=output_lang)

            if decision.selected_files:
                keep = set(decision.selected_files)
                files = [f for f in files if rel_posix(f, base_dir) in keep]
                if len(files) == 0 and planned_analysis == "qual":
                    raise SystemExit(
                        _L(
                            "llm-plan: 筛选后没有可用的 mzML 文件（定性需要候选文件）。",
                            "llm-plan: no mzML files left after filtering (qual requires candidates).",
                        )
                    )
                if len(files) == 0 and planned_analysis != "qual":
                    notes.append(qlog_qual.llm_plan_selected_no_match(output_lang))
            if decision.sample_files:
                plan_sample = list(decision.sample_files)
            if decision.background_files:
                plan_background = list(decision.background_files)
            if (not decision.selected_files) and (planned_analysis == "quant"):
                keep_quant = set(plan_sample)
                if keep_quant and files:
                    files = [f for f in files if rel_posix(f, base_dir) in keep_quant]
                    if len(files) == 0:
                        raise SystemExit(
                            _L(
                                "llm-plan(quant): sample_files 筛选后没有可用的 mzML 文件。",
                                "llm-plan(quant): no mzML files left after sample_files filter.",
                            )
                        )
                    notes.append(
                        qlog_qual.llm_plan_quant_sample_filter(output_lang, ", ".join(sorted(keep_quant)))
                    )
        except SystemExit:
            raise
        except Exception as e:
            raise SystemExit(
                _L(
                    f"llm-plan: 计划生成失败，已中止（原因：{e}）",
                    f"llm-plan: plan generation failed, aborted ({e})",
                )
            )

    analysis_tag = str(planned_analysis or "").strip().lower()
    if len(files) == 0 and analysis_tag == "qual":
        raise SystemExit(
            _L(
                "run: 定性分析（analysis=qual）需要至少一个 .mzML：请在项目根下「input_data/qual_data/」目录（含子目录）中放入 .mzML。",
                "run: qual analysis requires at least one .mzML under qual_data/ (including subfolders).",
            )
        )

    # 定性 de novo 谱图鉴别：由 LLM plan 决定；使用 SIRIUS + MSNovelist，输出到 --out/qual_denova
    if analysis_tag == "qual" and plan_result is not None and bool(getattr(plan_result, "qual_denova", False)):
        denova_rel = list(getattr(plan_result, "qual_denova_files", None) or [])
        if not denova_rel:
            # 兼容旧/不完整 plan：优先使用样本文件，其次 selected_files，再其次当前 files。
            denova_rel = list(getattr(plan_result, "sample_files", []) or [])
        if not denova_rel:
            denova_rel = list(getattr(plan_result, "selected_files", []) or [])

        rel_to_path = {rel_posix(p, base_dir): p for p in files}
        denova_files: List[Path] = []
        if denova_rel:
            for rel in denova_rel:
                p = rel_to_path.get(str(rel))
                if p is not None:
                    denova_files.append(p.resolve())
        else:
            # 最后兜底：排除 blank/background，仅保留样本倾向文件
            denova_files = [
                p.resolve()
                for p in files
                if "blank" not in p.name.lower() and "background" not in p.name.lower()
            ]
            if not denova_files:
                denova_files = [p.resolve() for p in files]

        denova_out = dir_qual_denova_out(out_base).resolve()
        emit_agent_section(_L("de novo 谱图鉴别 (SIRIUS)", "De novo identification (SIRIUS)"), tag=AGENT_LOG_TAG)
        _log(
            f"{_L('将送入 SIRIUS 的文件：', 'Files for SIRIUS:')} "
            + ", ".join(p.name for p in denova_files)
        )
        try:
            _run_sirius_denova(input_files=denova_files, out_dir=denova_out, lang=output_lang)
            notes.append(qlog_qual.qual_denova_out(output_lang, denova_out.as_posix()))
        except subprocess.CalledProcessError as e:
            raise SystemExit(
                _L(
                    f"qual-denova: SIRIUS 运行失败（exit={e.returncode}）。请检查 SIRIUS 登录状态、输入文件和命令输出。",
                    f"qual-denova: SIRIUS failed (exit={e.returncode}). Check login, inputs, and command output.",
                )
            )
        except Exception as e:
            raise SystemExit(f"qual-denova: {e}")
        return 0

    is_methodology = analysis_tag == "methodology"
    is_pk_plan_generate = analysis_tag == "pk_plan_generate"
    is_isr_plan_generate = analysis_tag == "isr_plan_generate"
    is_lcms_params = analysis_tag == "lcms_params"
    is_lcms_sequence = analysis_tag == "lcms_sequence"
    skip_agent_report = is_lcms_params or is_lcms_sequence
    is_qual_novel = analysis_tag == "qual_novel"
    # 离子模式（POS/NEG/BOTH）只服务于定性流程；quant/methodology 不按离子模式分流。
    use_ion_mode = analysis_tag == "qual"
    skip_generic_report = _skip_generic_agent_report(
        analysis_tag,
        is_methodology=is_methodology,
        is_pk_plan_generate=is_pk_plan_generate,
        is_isr_plan_generate=is_isr_plan_generate,
    )

    # Optional: category LLM (may override mode decision)
    category_mode_from_llm = None
    # Reuse category decision if provided (e.g., from parent BOTH run)
    category_decision_local: Optional[CategoryDecision] = category_decision
    if use_ion_mode and (llm_category_text or llm_category_file) and not _internal_child:
        try:
            if llm_category_file:
                llm_category_text = Path(llm_category_file).read_text(encoding="utf-8").strip()
            if llm_category_text:
                _log(
                    f"{_L('正在调用 LLM 解析类别与模式（7 大类 + POS/NEG/BOTH）...', 'Calling LLM to parse category and ion mode (7 categories + POS/NEG/BOTH)...')}"
                )
                cfg_llm_cat = LLMConfig(
                    enabled=True,
                    base_url=str(llm_base_url or cfg.llm.base_url),
                    model=str(llm_model or cfg.llm.model),
                    api_key_env=str(llm_api_key_env or cfg.llm.api_key_env),
                    timeout_sec=int(cfg.llm.timeout_sec),
                    max_tokens=int(cfg.llm.max_tokens),
                    temperature=float(cfg.llm.temperature),
                )
                cat_dec = pick_category_with_llm(cfg=cfg_llm_cat, user_prompt=str(llm_category_text))
                category_decision_local = cat_dec
                if cat_dec.mode and str(cat_dec.mode).strip().upper() in {"POS", "NEG", "BOTH"}:
                    category_mode_from_llm = str(cat_dec.mode).strip().upper()
                    notes.append(qlog_qual.category_llm_mode(output_lang, category_mode_from_llm))
        except Exception as e:
            notes.append(qlog_qual.category_llm_parse_fail(output_lang, str(e)))

    # mode decision (only for qual flow)
    mode_norm = str(mode or "auto").strip().upper()
    if use_ion_mode:
        # Priority: LLM plan mode > category LLM mode > manual --mode
        if str(plan_mode).strip().upper() in {"POS", "NEG", "BOTH"}:
            pass
        elif category_mode_from_llm:
            plan_mode = category_mode_from_llm
            notes.append(qlog_qual.mode_from_category_llm(output_lang, plan_mode))
        elif mode_norm in {"POS", "NEG"}:
            plan_mode = mode_norm
        else:
            plan_mode = "NEG"

    # 定性运行范围：由 LLM 显式决定 single/folder；子流程通过 _qual_folder_mode 继承。
    qual_run_scope = "folder" if _qual_folder_mode else "single"
    if use_ion_mode and (plan_result is not None):
        qrs = str(getattr(plan_result, "qual_run_scope", "single") or "single").strip().lower()
        qual_run_scope = qrs if qrs in {"single", "folder"} else "single"
    if use_ion_mode and (not _internal_child):
        notes.append(qlog_qual.qual_run_scope(output_lang, qual_run_scope))

    # 定性固定目录模式（folder）：按 mode 选择「input_data/qual_data/files/POS|NEG」下全部 mzML。
    use_fixed_folder_mode = (qual_run_scope == "folder")
    fixed_pos_files: List[Path] = []
    fixed_neg_files: List[Path] = []
    if use_ion_mode and (not _internal_child) and use_fixed_folder_mode:
        qual_files_root = dir_qual_data() / "files"
        fixed_pos_dir = qual_files_root / "POS"
        fixed_neg_dir = qual_files_root / "NEG"
        if fixed_pos_dir.is_dir():
            fixed_pos_files = expand_mzml_inputs([str(fixed_pos_dir)], project_root=base_dir)
        if fixed_neg_dir.is_dir():
            fixed_neg_files = expand_mzml_inputs([str(fixed_neg_dir)], project_root=base_dir)

        mode_upper = str(plan_mode).strip().upper()
        if mode_upper == "POS":
            if not fixed_pos_files:
                raise SystemExit(
                    _L(
                        f"qual(folder): 需要固定目录 {fixed_pos_dir.as_posix()} 下存在 mzML 文件，但当前为空。",
                        f"qual(folder): fixed directory {fixed_pos_dir.as_posix()} must contain mzML files but is empty.",
                    )
                )
            files = fixed_pos_files
            use_fixed_folder_mode = True
            _log(
                f"{_L(f'定性文件夹模式：使用 {fixed_pos_dir.as_posix()} 下全部文件（{len(files)} 个）。', f'Qual folder mode: using all {len(files)} file(s) under {fixed_pos_dir.as_posix()}.')}"
            )
        elif mode_upper == "NEG":
            if not fixed_neg_files:
                raise SystemExit(
                    _L(
                        f"qual(folder): 需要固定目录 {fixed_neg_dir.as_posix()} 下存在 mzML 文件，但当前为空。",
                        f"qual(folder): fixed directory {fixed_neg_dir.as_posix()} must contain mzML files but is empty.",
                    )
                )
            files = fixed_neg_files
            use_fixed_folder_mode = True
            _log(
                f"{_L(f'定性文件夹模式：使用 {fixed_neg_dir.as_posix()} 下全部文件（{len(files)} 个）。', f'Qual folder mode: using all {len(files)} file(s) under {fixed_neg_dir.as_posix()}.')}"
            )
        elif mode_upper == "BOTH":
            if not fixed_pos_files or not fixed_neg_files:
                raise SystemExit(
                    _L(
                        "qual(folder): mode=BOTH 时需要固定目录 files/POS 与 files/NEG 均存在 mzML 文件。",
                        "qual(folder): mode=BOTH requires mzML files in both files/POS and files/NEG.",
                    )
                )
            # 双模式时文件由子流程分别接管；这里只打标记并记录日志。
            use_fixed_folder_mode = True
            files = fixed_pos_files + fixed_neg_files
            _log(
                f"{_L('定性文件夹模式：将分别使用固定目录 ', 'Qual folder mode: will use fixed directories ')}"
                f"{fixed_pos_dir.as_posix()}（{len(fixed_pos_files)}）{_L('与', ' and ')}"
                f"{fixed_neg_dir.as_posix()}（{len(fixed_neg_files)}）。"
            )

    # --- 双模式运行（LLM 触发 BOTH 或 auto 且同时存在 POS/NEG） ---
    if use_ion_mode and not _internal_child:
        if use_fixed_folder_mode and str(plan_mode).strip().upper() == "BOTH" and fixed_pos_files and fixed_neg_files:
            pos_files, neg_files, unknown_files = fixed_pos_files, fixed_neg_files, []
        else:
            pos_files, neg_files, unknown_files = _split_files_by_mode(files)
        want_dual = False
        if str(plan_mode).strip().upper() == "BOTH":
            want_dual = True

        if want_dual:
            # 优先使用 LLM plan 的 BOTH 显式拆分（不依赖文件名规则）
            # 这一步必须在“能否双模式”的判断之前，否则会误退化为单模式。
            if not use_fixed_folder_mode:
                try:
                    dec = plan_result
                    if dec is not None and str(getattr(dec, "mode", "")).strip().upper() == "BOTH":
                        pos_sel = list(getattr(dec, "pos_selected_files", []) or [])
                        neg_sel = list(getattr(dec, "neg_selected_files", []) or [])
                        pset = set(pos_sel)
                        nset = set(neg_sel)
                        if pos_sel:
                            pos_files = [
                                p for p in files if rel_posix(p, base_dir) in pset or p.name in pset
                            ]
                        if neg_sel:
                            neg_files = [
                                p for p in files if rel_posix(p, base_dir) in nset or p.name in nset
                            ]
                        picked = {rel_posix(p, base_dir) for p in pos_files} | {
                            rel_posix(p, base_dir) for p in neg_files
                        }
                        unknown_files = [p for p in files if rel_posix(p, base_dir) not in picked]
                except Exception:
                    pass

            if not (pos_files and neg_files):
                # LLM 说 BOTH 但无法从文件名分出两类，则退化为单模式推断
                plan_mode = _infer_mode_from_filenames(files)
            else:
                _log(
                    f"{_L('将依次运行正离子与负离子分析：', 'Will run positive and negative analyses sequentially:')}"
                    f"\n  - POS: {len(pos_files)} {_L('个文件', 'file(s)')} -> {_qual_mode_out_dir(out_base, 'POS', folder_mode=use_fixed_folder_mode)}"
                    f"\n  - NEG: {len(neg_files)} {_L('个文件', 'file(s)')} -> {_qual_mode_out_dir(out_base, 'NEG', folder_mode=use_fixed_folder_mode)}"
                )
                if unknown_files:
                    notes.append(
                        "提示：有部分文件无法从文件名判断 POS/NEG，双模式自动运行将忽略它们："
                        + ", ".join([p.name for p in unknown_files])
                    )

                # 先 POS 后 NEG：每个模式最多运行一次。
                # - 若结果已存在且用户请求额外分析：仅进入一次子流程生成额外图
                # - 若结果不存在：跑完整 pipeline（同一次内也会生成额外图）
                pos_exists = _mode_results_exist(out_base, "POS", folder_mode=use_fixed_folder_mode)
                pos_sample = []
                pos_bg = []
                try:
                    pos_sample = list(getattr(plan_result, "pos_sample_files", []) or [])
                    pos_bg = list(getattr(plan_result, "pos_background_files", []) or [])
                except Exception:
                    pass

                if pos_exists and (not additional_requested):
                    _log(
                        f"{_L(f'检测到 POS 结果已存在，跳过 POS 分析：', 'POS results already exist; skipping POS analysis:')}"
                        f"{_qual_mode_out_dir(out_base, 'POS', folder_mode=use_fixed_folder_mode).as_posix()}"
                    )
                else:
                    if pos_sample or pos_bg:
                        _log(
                            f"BOTH(POS) LLM: sample={pos_sample or '(auto)'} background={pos_bg or '(auto)'}"
                        )
                    run(
                        out_dir=out_dir_s,
                        config_path=config_path,
                        project_title=project_title,
                        r_quant_script=r_quant_script,
                        r_qual_script=r_qual_script,
                        r_qual_extract_script=r_qual_extract_script,
                        r_qual_bg_script=r_qual_bg_script,
                        r_qual_analysis_script=r_qual_analysis_script,
                        rscript_exe=rscript_exe,
                        mode="POS",
                        _internal_child=True,
                        _mzml_patterns=[str(p) for p in pos_files],
                        category=category,
                        llm_category_text=llm_category_text,
                        llm_category_file=llm_category_file,
                        category_decision=category_decision_local,
                        llm_model=llm_model,
                        llm_base_url=llm_base_url,
                        llm_api_key_env=llm_api_key_env,
                        llm_plan_text=None,
                        llm_plan_file=None,
                        llm_plan_stdin=False,
                        plan_r_quant_dir=plan_r_quant_dir,
                        plan_r_qual_dir=plan_r_qual_dir,
                        qual_db_dir=qual_db_dir,
                        preselected_sample_files=pos_sample,
                        preselected_background_files=pos_bg,
                        _qual_folder_mode=use_fixed_folder_mode,
                        output_language=output_lang,
                    )

                neg_exists = _mode_results_exist(out_base, "NEG", folder_mode=use_fixed_folder_mode)
                neg_sample = []
                neg_bg = []
                try:
                    neg_sample = list(getattr(plan_result, "neg_sample_files", []) or [])
                    neg_bg = list(getattr(plan_result, "neg_background_files", []) or [])
                except Exception:
                    pass

                if neg_exists and (not additional_requested):
                    _log(
                        f"{_L(f'检测到 NEG 结果已存在，跳过 NEG 分析：', 'NEG results already exist; skipping NEG analysis:')}"
                        f"{_qual_mode_out_dir(out_base, 'NEG', folder_mode=use_fixed_folder_mode).as_posix()}"
                    )
                else:
                    if neg_sample or neg_bg:
                        _log(
                            f"BOTH(NEG) LLM: sample={neg_sample or '(auto)'} background={neg_bg or '(auto)'}"
                        )
                    run(
                        out_dir=out_dir_s,
                        config_path=config_path,
                        project_title=project_title,
                        r_quant_script=r_quant_script,
                        r_qual_script=r_qual_script,
                        r_qual_extract_script=r_qual_extract_script,
                        r_qual_bg_script=r_qual_bg_script,
                        r_qual_analysis_script=r_qual_analysis_script,
                        rscript_exe=rscript_exe,
                        mode="NEG",
                        _internal_child=True,
                        _mzml_patterns=[str(p) for p in neg_files],
                        category=category,
                        llm_category_text=llm_category_text,
                        llm_category_file=llm_category_file,
                        category_decision=category_decision_local,
                        llm_model=llm_model,
                        llm_base_url=llm_base_url,
                        llm_api_key_env=llm_api_key_env,
                        llm_plan_text=None,
                        llm_plan_file=None,
                        llm_plan_stdin=False,
                        plan_r_quant_dir=plan_r_quant_dir,
                        plan_r_qual_dir=plan_r_qual_dir,
                        qual_db_dir=qual_db_dir,
                        preselected_sample_files=neg_sample,
                        preselected_background_files=neg_bg,
                        _qual_folder_mode=use_fixed_folder_mode,
                        output_language=output_lang,
                    )

                # 两个模式都跑完后：合并 qual 结果（Level I & MS2_similarity_score>0.9）
                try:
                    combine_script = (dir_r_scripts() / "qual_combind_different_mode.R").resolve()
                    _qr = _qual_out_root(out_base)
                    pos_all = (_qual_mode_out_dir(out_base, "POS", folder_mode=use_fixed_folder_mode) / "qual_result" / "all.csv").resolve()
                    neg_all = (_qual_mode_out_dir(out_base, "NEG", folder_mode=use_fixed_folder_mode) / "qual_result" / "all.csv").resolve()
                    combined_parent = (_qr / "Files") if use_fixed_folder_mode else _qr
                    combined_dir = (combined_parent / "combined_result").resolve()
                    combined_dir.mkdir(parents=True, exist_ok=True)
                    combined_csv = (combined_dir / "combined_result.csv").resolve()
                    combined_report = (combined_dir / "report.html").resolve()
                    if combined_csv.exists():
                        _log(
                            f"{_L(f'combined_result.csv 已存在，跳过合并：{combined_csv.as_posix()}', f'combined_result.csv already exists; skipping merge: {combined_csv.as_posix()}')}"
                        )
                        notes.append(qlog_qual.combined_exists(output_lang, combined_csv.as_posix()))
                        # 若合并表已存在但合并类别图/统计表不存在：基于 combined_result.csv 重新获取类别
                        try:
                            out_png = (combined_dir / "qual_npclassifier_pathway_bar.png").resolve()
                            out_counts_csv = (combined_dir / "qual_npclassifier_pathway_counts.csv").resolve()
                            np_cache_combined = (combined_dir / "npclassifier_cache.json").resolve()
                            np_enriched_out = (combined_dir / "npclassifier_level1_highconf_enriched.csv").resolve()
                            if (not out_png.exists()) or (not out_counts_csv.exists()):
                                counts_all = pd.Series(dtype=int)

                                # 优先复用已生成的 enriched（避免重复请求 NPClassifier）
                                if np_enriched_out.exists():
                                    try:
                                        df_np = pd.read_csv(np_enriched_out)
                                        if df_np is not None and (not df_np.empty) and ("NPClassifier_pathway" in df_np.columns):
                                            if "MS2_similarity_score" in df_np.columns:
                                                df_np = df_np[
                                                    pd.to_numeric(df_np["MS2_similarity_score"], errors="coerce")
                                                    > HIGH_CONF_SCORE_THRESHOLD
                                                ].copy()
                                            if "Identity" in df_np.columns:
                                                df_np = _dedup_by_identity_max_intensity(df_np)
                                            counts_all = count_npclassifier_pathways(df_np["NPClassifier_pathway"], sep=";")
                                    except Exception:
                                        counts_all = pd.Series(dtype=int)

                                df_combined = pd.read_csv(combined_csv)
                                if df_combined is not None and not df_combined.empty:
                                    # 构建统一的列：优先用 POS，否则用 NEG
                                    def _coalesce(pos_col: str, neg_col: str) -> pd.Series:
                                        n = int(len(df_combined))
                                        idx = df_combined.index
                                        pos_vals = (
                                            df_combined[pos_col]
                                            if pos_col in df_combined.columns
                                            else pd.Series([pd.NA] * n, index=idx, dtype=object)
                                        )
                                        neg_vals = (
                                            df_combined[neg_col]
                                            if neg_col in df_combined.columns
                                            else pd.Series([pd.NA] * n, index=idx, dtype=object)
                                        )
                                        result = pos_vals.copy()
                                        mask = pos_vals.isna() | (pos_vals.astype(str).str.strip() == "")
                                        result[mask] = neg_vals[mask]
                                        return result

                                    df_unified = pd.DataFrame()
                                    df_unified["Identity"] = _coalesce("POS_Identity", "NEG_Identity")
                                    df_unified["Smiles"] = _coalesce("POS_Smiles", "NEG_Smiles")
                                    df_unified["Confidence"] = _coalesce("POS_Confidence", "NEG_Confidence")
                                    df_unified["MS2_similarity_score"] = _coalesce("POS_MS2_similarity_score", "NEG_MS2_similarity_score")
                                    df_unified["MS1_intensity"] = _coalesce("POS_MS1_intensity", "NEG_MS1_intensity")
                                    for c in ["RT", "NEG_MS1mz", "POS_MS1mz", "NEG_Identity", "POS_Identity"]:
                                        if c in df_combined.columns:
                                            df_unified[c] = df_combined[c]

                                    # 若上面没有从 enriched 读到 counts，则重新跑一次 NPClassifier（不保存缓存文件）
                                    if counts_all is None or len(counts_all) == 0:
                                        res_np = classify_highconf_level1_npclassifier(
                                            df_unified,
                                            enriched_out_csv=np_enriched_out,
                                            cache_json=np_cache_combined,
                                            score_threshold=HIGH_CONF_SCORE_THRESHOLD,
                                            sleep_sec=0.05,
                                        )
                                        counts_all = res_np.pathway_counts
                                        # 删除缓存文件（用户不需要）
                                        try:
                                            if np_cache_combined.exists():
                                                np_cache_combined.unlink()
                                        except Exception:
                                            pass

                                    if counts_all is not None and len(counts_all) > 0:
                                        counts_all = counts_all.sort_values(ascending=False)
                                        # 输出 counts CSV
                                        try:
                                            pd.DataFrame(
                                                {"NPClassifier_pathway": counts_all.index.astype(str), "count": counts_all.values}
                                            ).to_csv(out_counts_csv, index=False, encoding="utf-8-sig")
                                            notes.append(
                                                qlog_qual.combined_npclassifier_counts(
                                                    output_lang, out_counts_csv.as_posix(), regenerated=True
                                                )
                                            )
                                        except Exception:
                                            pass
                                        if save_npclassifier_pathway_plot(counts_all, out_png=out_png, top_n=12):
                                            notes.append(
                                                qlog_qual.combined_npclassifier_fig(
                                                    output_lang, out_png.as_posix(), regenerated=True
                                                )
                                            )
                        except Exception:
                            pass
                        # 若 report 不存在，则补生成一次
                        if not combined_report.exists():
                            _log(
                                f"{_L('combined report 不存在，正在补生成 report.html ...', 'Combined report missing; regenerating report.html ...')}"
                            )
                            _render_combined_report(
                                combined_dir=combined_dir,
                                combined_csv=combined_csv,
                                project_title=project_title,
                                notes=notes,
                                output_language=output_lang,
                            )
                        return 0
                    if combine_script.exists() and pos_all.exists() and neg_all.exists():
                        _log(
                            f"{_L('正在合并 POS/NEG 定性结果（qual_combind_different_mode.R）...', 'Merging POS/NEG qual results (qual_combind_different_mode.R)...')}"
                        )
                        _qual_root = _qual_out_root(out_base)
                        run_rscript(
                            combine_script,
                            rscript_exe=(rscript_exe or cfg.rscript),
                            workdir=_qual_root,
                            args={
                                "directory": str(_qual_root),
                                "POSqual": str(pos_all),
                                "NEGqual": str(neg_all),
                                "out": str(combined_dir),
                            },
                            stream_output=True,
                        )
                        notes.append(
                            qlog_qual.combined_merge_ok(
                                output_lang, (combined_dir / "combined_result.csv").as_posix()
                            )
                        )
                        # 合并后：基于 combined_result.csv 重新获取类别（避免重复统计）
                        try:
                            if combined_csv.exists():
                                out_counts_csv = (combined_dir / "qual_npclassifier_pathway_counts.csv").resolve()
                                df_combined = pd.read_csv(combined_csv)
                                if df_combined is not None and not df_combined.empty:
                                    # 构建统一的列：优先用 POS，否则用 NEG
                                    def _coalesce(pos_col: str, neg_col: str) -> pd.Series:
                                        n = int(len(df_combined))
                                        idx = df_combined.index
                                        pos_vals = (
                                            df_combined[pos_col]
                                            if pos_col in df_combined.columns
                                            else pd.Series([pd.NA] * n, index=idx, dtype=object)
                                        )
                                        neg_vals = (
                                            df_combined[neg_col]
                                            if neg_col in df_combined.columns
                                            else pd.Series([pd.NA] * n, index=idx, dtype=object)
                                        )
                                        # 优先用 POS，如果为空或 NaN 则用 NEG
                                        result = pos_vals.copy()
                                        mask = pos_vals.isna() | (pos_vals.astype(str).str.strip() == "")
                                        result[mask] = neg_vals[mask]
                                        return result

                                    df_unified = pd.DataFrame()
                                    df_unified["Identity"] = _coalesce("POS_Identity", "NEG_Identity")
                                    df_unified["Smiles"] = _coalesce("POS_Smiles", "NEG_Smiles")
                                    df_unified["Confidence"] = _coalesce("POS_Confidence", "NEG_Confidence")
                                    df_unified["MS2_similarity_score"] = _coalesce("POS_MS2_similarity_score", "NEG_MS2_similarity_score")
                                    df_unified["MS1_intensity"] = _coalesce("POS_MS1_intensity", "NEG_MS1_intensity")
                                    # 保留 RT 等上下文列（如果存在）
                                    for c in ["RT", "NEG_MS1mz", "POS_MS1mz", "NEG_Identity", "POS_Identity"]:
                                        if c in df_combined.columns:
                                            df_unified[c] = df_combined[c]

                                    # 调用 NPClassifier 分类（不保存缓存文件）
                                    np_cache_combined = (combined_dir / "npclassifier_cache.json").resolve()
                                    np_enriched_out = (combined_dir / "npclassifier_level1_highconf_enriched.csv").resolve()
                                    res_np = classify_highconf_level1_npclassifier(
                                        df_unified,
                                        enriched_out_csv=np_enriched_out,
                                        cache_json=np_cache_combined,
                                        score_threshold=HIGH_CONF_SCORE_THRESHOLD,
                                        sleep_sec=0.05,
                                    )
                                    counts_all = res_np.pathway_counts
                                    # 删除缓存文件（用户不需要）
                                    try:
                                        if np_cache_combined.exists():
                                            np_cache_combined.unlink()
                                    except Exception:
                                        pass
                                    if counts_all is not None and len(counts_all) > 0:
                                        counts_all = counts_all.sort_values(ascending=False)
                                        out_png = (combined_dir / "qual_npclassifier_pathway_bar.png").resolve()
                                        # 输出 counts CSV
                                        try:
                                            pd.DataFrame(
                                                {"NPClassifier_pathway": counts_all.index.astype(str), "count": counts_all.values}
                                            ).to_csv(out_counts_csv, index=False, encoding="utf-8-sig")
                                            notes.append(
                                                qlog_qual.combined_npclassifier_counts(
                                                    output_lang, out_counts_csv.as_posix()
                                                )
                                            )
                                        except Exception:
                                            pass
                                        if save_npclassifier_pathway_plot(counts_all, out_png=out_png, top_n=12):
                                            notes.append(
                                                qlog_qual.combined_npclassifier_fig(output_lang, out_png.as_posix())
                                            )
                        except Exception as e:
                            notes.append(qlog_qual.combined_npclassifier_fail(output_lang, str(e)))
                        # 生成 combined report
                        _render_combined_report(
                            combined_dir=combined_dir,
                            combined_csv=combined_csv,
                            project_title=project_title,
                            notes=notes,
                            output_language=output_lang,
                        )
                    else:
                        if not combine_script.exists():
                            notes.append(qlog_qual.combined_script_missing(output_lang))
                        elif not pos_all.exists() or not neg_all.exists():
                            _log(
                                f"{_L('未找到 POS|NEG 的 qual_result/all.csv，跳过合并：', 'qual_result/all.csv missing for POS|NEG; skipping merge:')}"
                                f" POS={pos_all.exists()} NEG={neg_all.exists()}"
                            )
                            notes.append(
                                qlog_qual.combined_skip_no_all(
                                    output_lang, pos_all.exists(), neg_all.exists()
                                )
                            )
                except Exception as e:
                    notes.append(qlog_qual.combined_merge_fail(output_lang, str(e)))

                return 0

    # Output dir:
    # - qual: ./out/qual/POS|NEG；若固定目录文件夹模式则 ./out/qual/Files/POS|NEG
    #         报告与图均落在 qual 子树（不在 --out 根建 figures/）
    # - quant: 报告与汇总 figures 在 ./out/quant/
    # - methodology plan_generate: input_data/methodology_data/scheme（并同步复制至 --out/methodology/scheme/）
    # - methodology plan_analyze: ./out/methodology/development（R 提取 BatchN_result、上样结果分析、methodology_report.html）
    # - quant_pk（药代/PKBatch）: ./out/quant/pk/results
    # - pk_plan_generate: input_data/quant_data/pk/scheme（并同步复制至 --out/quant/pk/scheme/）
    # - isr_plan_generate: input_data/quant_data/isr/scheme（并同步复制至 --out/quant/isr/scheme/）
    # - quant_isr: ./out/quant/isr/results
    # - lcms_params: ./out/LCMS_Parameters
    # - lcms_sequence: ./out/LCMS_Sequence
    # - qual_novel: ./out/qual_denova
    # - 其它: ./out
    quant_report_under_quant = analysis_tag == "quant" and not is_methodology
    if use_ion_mode:
        out = _qual_mode_out_dir(out_base, plan_mode, folder_mode=use_fixed_folder_mode)
    elif quant_report_under_quant:
        out = (out_base / "quant").resolve()
    elif analysis_tag == "quant_pk":
        out = dir_quant_pk_analysis_out(out_base).resolve()
    elif analysis_tag == "quant_isr":
        out = dir_quant_isr_analysis_out(out_base).resolve()
    elif analysis_tag == "quant_cal":
        out = dir_quant_cal_analysis_out(out_base).resolve()
    elif is_pk_plan_generate:
        out = dir_quant_pk_plan_dir().resolve()
    elif is_isr_plan_generate:
        out = dir_quant_isr_plan_dir().resolve()
    elif is_lcms_params:
        out = dir_lcms_params_out(out_base).resolve()
    elif is_lcms_sequence:
        out = dir_lcms_sequence_out(out_base).resolve()
    elif is_qual_novel:
        out = dir_qual_novel_out(out_base).resolve()
    elif is_methodology:
        _mtd = (
            str(getattr(plan_result, "methodology_task", "") or "").strip().lower()
            if plan_result is not None
            else ""
        )
        if _mtd == "plan_analyze":
            out = dir_methodology_development_results_out(out_base).resolve()
        elif _mtd == "pk_analyze":
            out = dir_quant_pk_analysis_out(out_base).resolve()
        else:
            # plan_generate（默认）：上样方案写入 input_data/methodology_data/scheme
            out = dir_methodology_plan_dir().resolve()
    else:
        out = out_base.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if is_methodology or skip_agent_report:
        fig_dir = out
    else:
        fig_dir = out / "figures"
    if not skip_generic_report:
        notes.append(qlog_qual.output_dir_note(output_lang, out.as_posix()))

    # --- 单模式也支持“结果存在则跳过”（路径为 out/qual/POS|NEG 或 out/qual/Files/POS|NEG） ---
    if (
        use_ion_mode
        and str(plan_mode).strip().upper() in {"POS", "NEG"}
        and _mode_results_exist(out_base, plan_mode, folder_mode=use_fixed_folder_mode)
    ):
        _log(
            f"{_L(f'检测到 {plan_mode} 结果已存在，将跳过主分析步骤：', f'{plan_mode} results already exist; skipping main analysis:')}{out.as_posix()}"
        )
        # 注意：不要 return；若用户请求了额外分析（EIC），仍需继续执行后续逻辑。
        if not additional_requested:
            return 0

    # Quant outputs (placeholders)
    mrm_matrix = None
    untargeted_matrix = None

    # 方法学：不跑 MRM/定性链
    if is_methodology:
        mpath = str(getattr(plan_result, "methodology_path", "") or "").strip() if plan_result else ""
        if plan_result is not None:
            mt = str(getattr(plan_result, "methodology_task", "") or "").strip().lower()
            if mt == "plan_generate":
                plan_wd = resolve_methodology_plan_workdir(base_dir, mpath)
                minput_rel = str(getattr(plan_result, "methodology_input_xlsx", "") or "").strip()
                if not minput_rel:
                    _log(
                        _L(
                            "methodology(plan_generate): 未确定参数输入 xlsx。"
                            "请在「methodology_data/scheme」放入至少一个输入表（.xlsx），"
                            "并由 LLM 在 methodology_input_xlsx 中指定相对路径；若仅有一个候选文件可留空以自动选用。",
                            "methodology(plan_generate): parameter input xlsx not resolved. "
                            "Place an input workbook under methodology plan directory and set methodology_input_xlsx in the LLM plan; "
                            "leave empty to auto-pick when only one candidate exists.",
                        ),
                        level="err",
                    )
                else:
                    input_abs = (base_dir / minput_rel).resolve()
                    emit_agent_section(_L("方法学 · 方案生成", "Methodology · plan generate"), tag=AGENT_LOG_TAG)
                    _log(
                        f"methodology plan_generate: "
                        f"{_L('目录', 'workdir')} {plan_wd.as_posix()}，"
                        f"{_L('输入表', 'input')} {input_abs.as_posix()}，"
                        f"{_L('批模板固定为', 'batch template')} ms_agent/methodology/方法学分析输出Btach模板.xlsx"
                    )
                    plan_out_xlsx = out / injection_scheme_output_basename(output_lang)
                    ok_pg, msg_pg = run_methodology_plan_generate(
                        plan_dir=plan_wd,
                        input_xlsx_abs=input_abs,
                        output_xlsx_abs=plan_out_xlsx,
                        mirror_output_to_methodology_plan_dir=False,
                        output_language=output_lang,
                        out_base=out_base,
                    )
                    if ok_pg:
                        _log(
                            _L(
                                f"methodology(plan_generate): 已生成上样方案：{msg_pg}",
                                f"methodology(plan_generate): injection scheme generated: {msg_pg}",
                            ),
                            level="ok",
                        )
                    else:
                        _log(
                            _L(
                                f"methodology(plan_generate): 运行失败：{msg_pg}",
                                f"methodology(plan_generate): run failed: {msg_pg}",
                            ),
                            level="err",
                        )
            elif mt == "pk_analyze":
                pk_rel = str(getattr(plan_result, "pk_data_root", "") or "").strip().replace("\\", "/")
                pk_abs = (base_dir / pk_rel).resolve()
                sch_rel = str(getattr(plan_result, "pk_scheme_xlsx", "") or "").strip().replace("\\", "/")
                scheme_abs: Optional[Path] = (base_dir / sch_rel).resolve() if sch_rel else None
                ok_pk = False
                try:
                    mrm_q, pk_lsw = load_pk_mrm_weight_from_scheme(scheme_abs, output_language=output_lang)
                except Exception as e:
                    _log(
                        _L(
                            f"methodology(pk_analyze): 无法从 PK分析输入模板.xlsx 读取 MRM/线性权重：{e}",
                            f"methodology(pk_analyze): failed to read MRM/linear weight from PK_analysis_input_template.xlsx: {e}",
                        ),
                        level="err",
                    )
                else:
                    emit_agent_section(_L("方法学 · 药代分析", "Methodology · PK analyze"), tag=AGENT_LOG_TAG)
                    emit_agent_line(
                        f"{_L('进样方案', 'Scheme')}: {scheme_abs.as_posix() if scheme_abs else _L('（未填 pk_scheme_xlsx）', '(pk_scheme_xlsx missing)')}",
                        tag=AGENT_LOG_TAG,
                        level="step",
                    )
                    emit_agent_line(f"{_L('数据目录', 'Data')}: {pk_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                    emit_agent_line(f"MRM: {mrm_q}", tag=AGENT_LOG_TAG, level="step")
                    emit_agent_line(_L("\u7ebf\u6027\u6743\u91cd", "Linear weight") + f": {pk_lsw!r}", tag=AGENT_LOG_TAG, level="step")
                    emit_agent_line(f"{_L('输出', 'Output')}: {out.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                    ok_pk, pk_notes = run_pk_folder_nca(
                        data_root=pk_abs,
                        out_dir=out,
                        linear_sample_weight=pk_lsw,
                        scheme_xlsx=scheme_abs,
                        mrm_quartet=mrm_q,
                        extract_script=(dir_r_scripts() / "quan_extract.R").resolve(),
                        rscript_exe=str(rscript_exe or cfg.rscript),
                        output_language=output_lang,
                    )
                    _log_notes(pk_notes, tag=AGENT_LOG_TAG)
                if not ok_pk:
                    _log(
                        _L("methodology pk_analyze 未完全成功（见上方日志）。", "methodology pk_analyze did not fully succeed (see log above)."),
                        tag=AGENT_LOG_TAG,
                        level="warn",
                    )
                else:
                    _log(
                        _L(f"methodology pk_analyze 已完成，输出：{out.as_posix()}", f"methodology pk_analyze completed; output: {out.as_posix()}"),
                        tag=AGENT_LOG_TAG,
                        level="ok",
                    )
            elif mt == "plan_analyze":
                emit_agent_section(_L("方法学评价", "Methodology evaluation"), tag=AGENT_LOG_TAG)
                extract_script = (dir_r_scripts() / "quan_extract.R").resolve()
                meth_multi = bool(getattr(plan_result, "methodology_multicompound", False))
                meth_study_rel = str(
                    getattr(plan_result, "methodology_study_parameters_xlsx", "") or ""
                ).strip()
                meth_scheme_rel = str(getattr(plan_result, "methodology_scheme_xlsx", "") or "").strip()
                scheme_hint: Optional[Path] = None
                if meth_scheme_rel:
                    scheme_hint = (base_dir / meth_scheme_rel.replace("\\", "/")).resolve()
                study_hint: Optional[Path] = None
                if meth_study_rel:
                    study_hint = (base_dir / meth_study_rel.replace("\\", "/")).resolve()
                from ms_agent.methodology.methodology_plan_analyze_runner import (
                    resolve_methodology_plan_analyze_paths,
                )

                scheme_path, study_path = resolve_methodology_plan_analyze_paths(
                    out_base=out_base,
                    output_language=output_lang,
                    scheme_xlsx=scheme_hint,
                    methodology_study_parameters_xlsx=study_hint,
                    multicompound=meth_multi,
                )
                pa_out = dir_methodology_development_results_out(out_base).resolve()
                not_found = _L("（未找到）", "(not found)")
                if scheme_path and scheme_path.is_file():
                    emit_agent_line(
                        f"{_L('进样方案', 'Scheme')}: {scheme_path.as_posix()}",
                        tag=AGENT_LOG_TAG,
                        level="step",
                    )
                else:
                    emit_agent_line(
                        f"{_L('进样方案', 'Scheme')}: {not_found}",
                        tag=AGENT_LOG_TAG,
                        level="warn",
                    )
                if study_path and study_path.is_file():
                    emit_agent_line(
                        f"{_L('分析输入模板', 'Analysis input template')}: {study_path.as_posix()}",
                        tag=AGENT_LOG_TAG,
                        level="step",
                    )
                else:
                    emit_agent_line(
                        f"{_L('分析输入模板', 'Analysis input template')}: {not_found}",
                        tag=AGENT_LOG_TAG,
                        level="warn",
                    )
                emit_agent_line(
                    f"{_L('数据目录', 'Data')}: {dir_methodology_result_analysis_in().resolve().as_posix()}",
                    tag=AGENT_LOG_TAG,
                    level="step",
                )
                emit_agent_line(
                    f"{_L('输出', 'Output')}: {pa_out.as_posix()}",
                    tag=AGENT_LOG_TAG,
                    level="step",
                )
                ok_pa, pa_notes = run_methodology_plan_analyze_pipeline(
                    out_base=out_base,
                    extract_script=extract_script,
                    rscript_exe=(rscript_exe or cfg.rscript),
                    scheme_xlsx=scheme_path,
                    multicompound=meth_multi,
                    methodology_study_parameters_xlsx=study_path,
                    run_cfg=cfg,
                    llm_base_url=llm_base_url,
                    llm_model=llm_model,
                    llm_api_key_env=llm_api_key_env,
                    output_language=output_lang,
                )
                _log_notes(pa_notes, tag=AGENT_LOG_TAG)
                if not ok_pa:
                    _log(
                        _L("methodology evaluation 未完全成功（见上方日志）。", "methodology evaluation did not fully succeed (see log above)."),
                        tag=AGENT_LOG_TAG,
                        level="warn",
                    )
                else:
                    _log(
                        _L(f"methodology evaluation 已完成，输出：{pa_out.as_posix()}", f"methodology evaluation completed; output: {pa_out.as_posix()}"),
                        tag=AGENT_LOG_TAG,
                        level="ok",
                    )

    if plan_result is not None and analysis_tag == "pk_plan_generate":
        plan_wd = resolve_methodology_plan_workdir(base_dir, "", default_to_pk_plan=True)
        pin_rel = str(getattr(plan_result, "pk_plan_input_xlsx", "") or "").strip()
        if not pin_rel:
            _log(
                _L(
                    "pk_plan_generate: 未确定参数输入 xlsx。"
                    "请在「input_data/quant_data/pk/scheme」放入输入表，并由 LLM 在 pk_plan_input_xlsx 中指定相对路径；"
                    "若仅有一个候选文件可留空以自动选用。",
                    "pk_plan_generate: parameter input xlsx not resolved. "
                    "Place input under quant/PK plan directory and set pk_plan_input_xlsx; "
                    "leave empty to auto-pick when only one candidate exists.",
                ),
                level="err",
            )
        else:
            input_abs = (base_dir / pin_rel).resolve()
            from ms_agent.quant.pk_input_template import is_pk_multicompound_input_path

            _pk_multi = is_pk_multicompound_input_path(input_abs)
            plan_out_xlsx = out / injection_scheme_input_basename(
                output_lang, multicompound=_pk_multi
            )
            emit_agent_section(_L("药代 · 方案生成", "PK · plan generate"), tag=AGENT_LOG_TAG)
            _log(
                f"pk_plan_generate: "
                f"{_L('（多物质）', ' (multi-compound)') if _pk_multi else ''}: "
                f"{_L('工作目录', 'workdir')} {plan_wd.as_posix()}，"
                f"{_L('输入表', 'input')} {input_abs.as_posix()}，"
                f"{_L('输出', 'output')} {plan_out_xlsx.as_posix()} "
                f"({_L('pk_scheme_multicompound.py' if _pk_multi else '仅 PK上样方案.py，不经方法学 batch', 'pk_scheme_multicompound.py' if _pk_multi else 'PK scheme script only')})"
            )
            ok_pg, msg_pg = run_quant_pk_plan_generate(
                plan_dir=plan_wd,
                input_xlsx_abs=input_abs,
                output_xlsx_abs=plan_out_xlsx,
                output_language=output_lang,
                out_base=out_base,
                multicompound=_pk_multi,
            )
            if ok_pg:
                _log(
                    _L(
                        f"pk_plan_generate: 已生成药代进样方案：{msg_pg}",
                        f"pk_plan_generate: PK injection scheme generated: {msg_pg}",
                    ),
                    level="ok",
                )
            else:
                _log(
                    _L(
                        f"pk_plan_generate: 运行失败：{msg_pg}",
                        f"pk_plan_generate: run failed: {msg_pg}",
                    ),
                    level="err",
                )

    if plan_result is not None and analysis_tag == "qual_novel":
        xlsx_rel = str(getattr(plan_result, "qual_novel_input_xlsx", "") or "").strip()
        domain = str(getattr(plan_result, "qual_novel_domain", "") or "").strip() or "auto"
        emit_agent_section(_L("新化合物注释 (qual_novel)", "Novel annotation (qual_novel)"), tag=AGENT_LOG_TAG)
        _log(
            f"qual_novel: "
            f"{_L('输入 xlsx', 'input xlsx')} {xlsx_rel or _L('（自动）', '(auto)')}，"
            f"{_L('领域', 'domain')} {domain}，"
            f"{_L('输出目录', 'output')} {out.as_posix()}"
        )
        qual_novel_llm_cfg = LLMConfig(
            enabled=True,
            base_url=str(llm_base_url or cfg.llm.base_url),
            model=str(llm_model or cfg.llm.model),
            api_key_env=str(llm_api_key_env or cfg.llm.api_key_env),
            timeout_sec=int(cfg.llm.timeout_sec),
            max_tokens=max(int(cfg.llm.max_tokens), 8192),
            temperature=float(cfg.llm.temperature),
        )
        ok_qn, msg_qn, log_qn = run_qual_novel_annotation(
            out_dir=out_base,
            base_dir=base_dir,
            input_xlsx_rel=xlsx_rel,
            domain=domain,
            user_prompt=llm_plan_text or "",
            llm_cfg=qual_novel_llm_cfg,
        )
        if ok_qn:
            _log(_L(f"qual_novel: {msg_qn}", f"qual_novel: {msg_qn}"), level="ok")
            _log_notes(log_qn, compact=True)
        else:
            _log(_L(f"qual_novel: 运行失败：{msg_qn}", f"qual_novel: run failed: {msg_qn}"), level="err")

    if plan_result is not None and analysis_tag == "lcms_params":
        dam_rel = str(getattr(plan_result, "lcms_params_dam_template", "") or "").strip()
        csv_rel = str(getattr(plan_result, "lcms_params_csv", "") or "").strip()
        method_text = str(getattr(plan_result, "lcms_method_text", "") or "").strip()
        params_source_hint = (
            _L("方法学文本（自动解析）", "method text (auto-parse)")
            if method_text
            else (
                csv_rel
                or (
                    _L(
                        "（默认定量 quan_params_input.csv；定性 qual_params_input.csv）",
                        "(default quant quan_params_input.csv; qual qual_params_input.csv)",
                    )
                    if normalize_lang(output_lang) == "en"
                    else _L(
                        "（默认定量 quan_params_input.csv；定性 qual_params_input.csv）",
                        "(default quant quan_params_input.csv; qual qual_params_input.csv)",
                    )
                )
            )
        )
        emit_agent_section(_L("仪器参数 (lcms_params)", "Instrument parameters (lcms_params)"), tag=AGENT_LOG_TAG)
        _log(
            f"{_L('模板', 'template')} {dam_rel or _L('（默认定量 LC-MSMS_quant_template.dam；定性 IDA_POS.dam/IDA_NEG.dam）', '(default quant LC-MSMS_quant_template.dam; qual IDA_POS.dam/IDA_NEG.dam)')}，"
            f"{_L('参数来源', 'params source')} {params_source_hint}，"
            f"{_L('输出目录', 'output')} {out.as_posix()}"
        )
        lcms_llm_cfg = LLMConfig(
            enabled=True,
            base_url=str(llm_base_url or cfg.llm.base_url),
            model=str(llm_model or cfg.llm.model),
            api_key_env=str(llm_api_key_env or cfg.llm.api_key_env),
            timeout_sec=int(cfg.llm.timeout_sec),
            max_tokens=max(int(cfg.llm.max_tokens), 2048),
            temperature=float(cfg.llm.temperature),
        )
        ok_lcms, msg_lcms, log_lcms = run_lcms_params_generate(
            out_dir=out_base,
            base_dir=base_dir,
            dam_template_rel=dam_rel,
            params_csv_rel=csv_rel,
            method_text=method_text,
            user_prompt=llm_plan_text or "",
            llm_cfg=lcms_llm_cfg,
            output_language=output_lang,
        )
        if ok_lcms:
            _log(msg_lcms, level="ok")
            _log_notes(log_lcms, compact=True)
            notes.append(f"lcms_params: {msg_lcms}")
            notes.extend(f"lcms_params: {line}" for line in compact_pipeline_notes(log_lcms))
        else:
            _log(_L(f"lcms_params: 运行失败：{msg_lcms}", f"lcms_params: run failed: {msg_lcms}"), level="err")
            notes.append(_L(f"lcms_params: 运行失败：{msg_lcms}", f"lcms_params: run failed: {msg_lcms}"))

    if plan_result is not None and analysis_tag == "lcms_sequence":
        csv_rel = str(getattr(plan_result, "lcms_sequence_csv", "") or "").strip()
        emit_agent_section(_L("进样序列 (lcms_sequence)", "Injection sequence (lcms_sequence)"), tag=AGENT_LOG_TAG)
        _log(
            f"{_L('输入 CSV', 'input CSV')} {csv_rel or _L('（默认 sequence_settings/sequence_input.csv）', '(default sequence_settings/sequence_input.csv)')}，"
            f"{_L('输出目录', 'output')} {out.as_posix()}"
        )
        ok_seq, msg_seq, log_seq = run_lcms_sequence_build(
            out_dir=out_base,
            base_dir=base_dir,
            csv_rel=csv_rel,
            output_language=output_lang,
        )
        if ok_seq:
            _log(msg_seq, level="ok")
            _log_notes(log_seq, compact=True)
            notes.append(f"lcms_sequence: {msg_seq}")
            notes.extend(f"lcms_sequence: {line}" for line in compact_pipeline_notes(log_seq))
        else:
            _log(_L(f"lcms_sequence: 运行失败：{msg_seq}", f"lcms_sequence: run failed: {msg_seq}"), level="err")
            notes.append(_L(f"lcms_sequence: 运行失败：{msg_seq}", f"lcms_sequence: run failed: {msg_seq}"))

    if skip_agent_report:
        _log(
            _L(
                "instrument_params/sequence_settings 任务已完成。",
                "LCMS params/sequence task finished.",
            ),
            level="ok",
        )
        return 0

    if plan_result is not None and analysis_tag == "isr_plan_generate":
        plan_wd = resolve_methodology_plan_workdir(base_dir, "", default_to_isr_plan=True)
        pin_rel = str(getattr(plan_result, "isr_plan_input_xlsx", "") or "").strip()
        curve_rel = str(getattr(plan_result, "isr_pk_curve_data", "") or "").strip()
        if not pin_rel or not curve_rel:
            _log(
                _L(
                    "isr_plan_generate: 未确定参数输入 xlsx 或药时曲线 csv。"
                    "请在「input_data/quant_data/isr/scheme」放入 ISR分析输入模板.xlsx 与 pk_curve_data*.csv，"
                    "并由 LLM 在 isr_plan_input_xlsx、isr_pk_curve_data 中指定相对路径；"
                    "若各项仅有一个候选可留空以自动选用。",
                    "isr_plan_generate: parameter input xlsx or PK curve CSV not resolved. "
                    "Place ISR input template and pk_curve_data*.csv under ISR plan directory "
                    "and set isr_plan_input_xlsx / isr_pk_curve_data; auto-pick when only one candidate each.",
                ),
                level="err",
            )
        else:
            input_abs = (base_dir / pin_rel).resolve()
            curve_abs = (base_dir / curve_rel).resolve()
            plan_out_xlsx = out / injection_scheme_output_basename(output_lang)
            emit_agent_section(_L("ISR · 方案生成", "ISR · plan generate"), tag=AGENT_LOG_TAG)
            _log(
                f"isr_plan_generate: "
                f"{_L('工作目录', 'workdir')} {plan_wd.as_posix()}，"
                f"{_L('输入表', 'input')} {input_abs.as_posix()}，"
                f"{_L('药时曲线', 'PK curve')} {curve_abs.as_posix()}，"
                f"{_L('输出', 'output')} {plan_out_xlsx.as_posix()}"
            )
            ok_pg, msg_pg = run_quant_isr_plan_generate(
                plan_dir=plan_wd,
                input_xlsx_abs=input_abs,
                pk_curve_csv_abs=curve_abs,
                output_xlsx_abs=plan_out_xlsx,
                output_language=output_lang,
                out_base=out_base,
            )
            if ok_pg:
                _log(
                    _L(
                        f"isr_plan_generate: 已生成 ISR 进样方案：{msg_pg}",
                        f"isr_plan_generate: ISR injection scheme generated: {msg_pg}",
                    ),
                    level="ok",
                )
            else:
                _log(
                    _L(
                        f"isr_plan_generate: 运行失败：{msg_pg}",
                        f"isr_plan_generate: run failed: {msg_pg}",
                    ),
                    level="err",
                )

    if plan_result is not None and analysis_tag == "quant_pk":
        pk_rel = str(getattr(plan_result, "pk_data_root", "") or "").strip().replace("\\", "/")
        pk_abs = (base_dir / pk_rel).resolve()
        sch_rel = str(getattr(plan_result, "pk_scheme_xlsx", "") or "").strip().replace("\\", "/")
        scheme_abs: Optional[Path] = (base_dir / sch_rel).resolve() if sch_rel else None
        pk_multi = bool(getattr(plan_result, "pk_multicompound", False))
        study_abs: Optional[Path] = None
        if pk_multi:
            study_rel = str(getattr(plan_result, "pk_study_parameters_xlsx", "") or "").strip().replace("\\", "/")
            study_abs = (base_dir / study_rel).resolve() if study_rel else None
        ok_pk = False
        if pk_multi:
            if study_abs is None or not study_abs.is_file():
                _log(
                    _L(
                        "quant_pk (multicompound): 缺少 PK_analysis_input_template_multicompound.xlsx（pk_study_parameters_xlsx）或文件不存在。",
                        "quant_pk (multicompound): PK_analysis_input_template_multicompound.xlsx (pk_study_parameters_xlsx) missing or not found.",
                    ),
                    level="err",
                )
            else:
                emit_agent_section(_L("多组分药代 (quant_pk)", "Multicompound PK (quant_pk)"), tag=AGENT_LOG_TAG)
                emit_agent_line(
                    f"{_L('进样方案', 'Scheme')}: {scheme_abs.as_posix() if scheme_abs else _L('（未填）', '(missing)')}",
                    tag=AGENT_LOG_TAG,
                    level="step",
                )
                emit_agent_line(
                    f"{_L('分析输入模板', 'Analysis input template')}: {study_abs.as_posix()}",
                    tag=AGENT_LOG_TAG,
                    level="step",
                )
                emit_agent_line(f"{_L('数据目录', 'Data')}: {pk_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                emit_agent_line(f"{_L('输出', 'Output')}: {out.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                ok_pk, pk_notes = run_pk_multicompound_folder(
                    data_root=pk_abs,
                    out_dir=out,
                    scheme_xlsx=scheme_abs,
                    study_parameters_xlsx=study_abs,
                    extract_script=(dir_r_scripts() / "quan_extract.R").resolve(),
                    rscript_exe=str(rscript_exe or cfg.rscript),
                    output_language=output_lang,
                )
                _log_notes(pk_notes, tag=AGENT_LOG_TAG)
        else:
            try:
                mrm_q, pk_lsw = load_pk_mrm_weight_from_scheme(scheme_abs, output_language=output_lang)
            except Exception as e:
                _log(
                    _L(
                        f"quant_pk: 无法从 PK分析输入模板.xlsx 读取 MRM/线性权重：{e}",
                        f"quant_pk: failed to read MRM/linear weight from PK_analysis_input_template.xlsx: {e}",
                    ),
                    level="err",
                )
            else:
                emit_agent_section(_L("单组分药代 (quant_pk)", "Single-analyte PK (quant_pk)"), tag=AGENT_LOG_TAG)
                emit_agent_line(
                    f"{_L('进样方案', 'Scheme')}: {scheme_abs.as_posix() if scheme_abs else _L('（未填 pk_scheme_xlsx）', '(pk_scheme_xlsx missing)')}",
                    tag=AGENT_LOG_TAG,
                    level="step",
                )
                emit_agent_line(f"{_L('数据目录', 'Data')}: {pk_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                emit_agent_line(f"MRM: {mrm_q}", tag=AGENT_LOG_TAG, level="step")
                emit_agent_line(_L("\u7ebf\u6027\u6743\u91cd", "Linear weight") + f": {pk_lsw!r}", tag=AGENT_LOG_TAG, level="step")
                emit_agent_line(f"{_L('输出', 'Output')}: {out.as_posix()}", tag=AGENT_LOG_TAG, level="step")
                ok_pk, pk_notes = run_pk_folder_nca(
                    data_root=pk_abs,
                    out_dir=out,
                    linear_sample_weight=pk_lsw,
                    scheme_xlsx=scheme_abs,
                    mrm_quartet=mrm_q,
                    extract_script=(dir_r_scripts() / "quan_extract.R").resolve(),
                    rscript_exe=str(rscript_exe or cfg.rscript),
                    output_language=output_lang,
                )
                _log_notes(pk_notes, tag=AGENT_LOG_TAG)
        if not ok_pk:
            _log(_L("quant_pk 未完全成功（见上方日志）。", "quant_pk did not fully succeed (see log above)."), tag=AGENT_LOG_TAG, level="warn")
        else:
            _log(_L(f"quant_pk 已完成，输出：{out.as_posix()}", f"quant_pk completed; output: {out.as_posix()}"), tag=AGENT_LOG_TAG, level="ok")

    if plan_result is not None and analysis_tag == "quant_isr":
        isr_rel = str(getattr(plan_result, "isr_data_root", "") or "").strip().replace("\\", "/")
        isr_abs = (base_dir / isr_rel).resolve()
        sch_rel = str(getattr(plan_result, "isr_scheme_xlsx", "") or "").strip().replace("\\", "/")
        scheme_abs: Optional[Path] = (base_dir / sch_rel).resolve() if sch_rel else None
        ok_isr = False
        try:
            mrm_q, pk_lsw = load_pk_mrm_weight_from_scheme(scheme_abs, output_language=output_lang)
        except Exception as e:
            _log(
                _L(
                    f"quant_isr: 无法从 PK分析输入模板.xlsx 读取 MRM/线性权重：{e}",
                    f"quant_isr: failed to read MRM/linear weight from PK_analysis_input_template.xlsx: {e}",
                ),
                level="err",
            )
        else:
            emit_agent_section(_L("ISR 分析 (quant_isr)", "ISR analysis (quant_isr)"), tag=AGENT_LOG_TAG)
            emit_agent_line(
                f"{_L('进样方案', 'Scheme')}: {scheme_abs.as_posix() if scheme_abs else _L('（未填 isr_scheme_xlsx）', '(isr_scheme_xlsx missing)')}",
                tag=AGENT_LOG_TAG,
                level="step",
            )
            emit_agent_line(f"{_L('数据目录', 'Data')}: {isr_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(f"MRM: {mrm_q}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(_L("\u7ebf\u6027\u6743\u91cd", "Linear weight") + f": {pk_lsw!r}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(f"{_L('输出', 'Output')}: {out.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            ok_isr, isr_notes = run_isr_folder_nca(
                data_root=isr_abs,
                out_dir=out,
                linear_sample_weight=pk_lsw,
                scheme_xlsx=scheme_abs,
                mrm_quartet=mrm_q,
                extract_script=(dir_r_scripts() / "quan_extract.R").resolve(),
                rscript_exe=str(rscript_exe or cfg.rscript),
                output_language=output_lang,
            )
            _log_notes(isr_notes, tag=AGENT_LOG_TAG)
        if not ok_isr:
            _log(_L("quant_isr 未完全成功（见上方日志）。", "quant_isr did not fully succeed (see log above)."), tag=AGENT_LOG_TAG, level="warn")
        else:
            _log(_L(f"quant_isr 已完成，输出：{out.as_posix()}", f"quant_isr completed; output: {out.as_posix()}"), tag=AGENT_LOG_TAG, level="ok")

    if plan_result is not None and analysis_tag == "quant_cal":
        cal_rel = str(getattr(plan_result, "cal_data_root", "") or "").strip().replace("\\", "/")
        cal_abs = (base_dir / cal_rel).resolve()
        sch_rel = str(getattr(plan_result, "cal_scheme_xlsx", "") or "").strip().replace("\\", "/")
        scheme_abs: Optional[Path] = (base_dir / sch_rel).resolve() if sch_rel else None
        params_rel = str(getattr(plan_result, "cal_parameters_xlsx", "") or "").strip().replace("\\", "/")
        params_abs: Optional[Path] = (base_dir / params_rel).resolve() if params_rel else None
        ok_cal = False
        if params_abs is None or not params_abs.is_file():
            _log(
                _L(
                    "quant_cal: 缺少 cal_parameters_xlsx 或文件不存在。",
                    "quant_cal: cal_parameters_xlsx missing or not found.",
                ),
                level="err",
            )
        elif scheme_abs is None or not scheme_abs.is_file():
            _log(
                _L(
                    "quant_cal: 缺少 cal_scheme_xlsx 或文件不存在。",
                    "quant_cal: cal_scheme_xlsx missing or not found.",
                ),
                level="err",
            )
        else:
            emit_agent_section(_L("定量计算", "Quant calculation"), tag=AGENT_LOG_TAG)
            emit_agent_line(f"{_L('进样方案', 'Scheme')}: {scheme_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(_L("\u53c2\u6570\u8868", "Parameters") + f": {params_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(f"{_L('数据目录', 'Data')}: {cal_abs.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(f"{_L('输出', 'Output')}: {out.as_posix()}", tag=AGENT_LOG_TAG, level="step")
            emit_agent_line(
                _L(
                    "正在执行标曲分析（如需则 R 提峰，随后逐待测物拟合与生成报告）…",
                    "Running calibration analysis (R peak picking if needed, then per-analyte fit and report)…",
                ),
                tag=AGENT_LOG_TAG,
                level="step",
            )
            ok_cal, cal_notes = run_cal_multicompound_folder(
                data_root=cal_abs,
                out_dir=out,
                scheme_xlsx=scheme_abs,
                parameters_xlsx=params_abs,
                extract_script=(dir_r_scripts() / "quan_extract.R").resolve(),
                rscript_exe=str(rscript_exe or cfg.rscript),
                output_language=output_lang,
            )
            _log_notes(cal_notes, tag=AGENT_LOG_TAG)
        if not ok_cal:
            _log(_L("quant_cal 未完全成功（见上方日志）。", "quant_cal did not fully succeed (see log above)."), tag=AGENT_LOG_TAG, level="warn")
        else:
            _log(_L(f"quant_cal 已完成，输出：{out.as_posix()}", f"quant_cal completed; output: {out.as_posix()}"), tag=AGENT_LOG_TAG, level="ok")

    # R 定量（Quant）：data_root 由 LLM 从「input_data/quant_data」预扫描候选中选择
    quant_qc = None
    quant_diff = None
    want_quant = planned_analysis == "quant"
    if is_methodology or is_pk_plan_generate or is_isr_plan_generate or is_lcms_params or is_lcms_sequence or is_qual_novel or analysis_tag == "quant_cal":
        want_quant = False
    if want_quant:
        quant_data_root: Optional[Path] = None
        qrel = (plan_result.quant_data_root if plan_result else "").strip().replace("\\", "/")
        if qrel:
            cand = (base_dir / qrel).resolve()
            if cand.is_dir():
                quant_data_root = cand
        if quant_data_root is None:
            inv_hint = ""
            if plan_result is None:
                inv_hint = _L("（内部：无 LLM 计划结果）", " (internal: no LLM plan result)")
            raise SystemExit(
                _L(
                    "quant: LLM 须从「input_data/quant_data」扫描到的 data_root 候选中选择一项（含 Batch1/Batch2… 且其中有 .mzML）。"
                    f"当前 quant_data_root 无效或为空{inv_hint}；请检查「input_data/quant_data」目录结构或在计划中明确要分析的批次数据根目录。",
                    "quant: LLM must pick a data_root from quant_data scan (BatchN folders with .mzML). "
                    f"Current quant_data_root is invalid or empty{inv_hint}; check quant_data layout or specify in plan.",
                )
            )

        _insert_analysis_data_note_before_output(
            notes,
            qlog_qual.analysis_data_dir_note(output_lang, quant_data_root.as_posix()),
            out,
            output_lang,
        )

        extract_script = (dir_r_scripts() / "quan_extract.R").resolve()
        if not extract_script.is_file():
            raise SystemExit(
                _L(
                    f"quant: 未找到目录定量脚本：{extract_script}",
                    f"quant: quant directory script not found: {extract_script}",
                )
            )
        quant_results_parent = (out_base / "quant").resolve()
        quant_results_parent.mkdir(parents=True, exist_ok=True)
        emit_agent_section(_L("批量 MRM 提取 (quant)", "Batch MRM extraction (quant)"), tag=AGENT_LOG_TAG)
        emit_agent_line(f"{_L('数据目录', 'Data')}: {quant_data_root.as_posix()}", tag=AGENT_LOG_TAG, level="step")
        emit_agent_line(
            f"{_L('R 结果目录', 'R output')}: {quant_results_parent.as_posix()}/",
            tag=AGENT_LOG_TAG,
            level="step",
        )
        emit_agent_line(
            _L(
                "单批次 → quant/；多批次 → quant/BatchN/",
                "Single batch → quant/; multiple batches → quant/BatchN/",
            ),
            tag=AGENT_LOG_TAG,
            level="info",
        )
        q_notes, q_ran = run_quan_extract_all_batches(
            data_root=quant_data_root,
            extract_script=extract_script,
            rscript_exe=(rscript_exe or cfg.rscript),
            results_parent=quant_results_parent,
            output_language=output_lang,
        )
        notes.extend(q_notes)
        _log_notes(q_notes, tag=AGENT_LOG_TAG)

        # 结果在 out/quant/（单批）或 out/quant/BatchN/（多批），读入报告用 mrm_matrix
        if q_ran:
            dfs: List[pd.DataFrame] = []
            for batch_dir, res_dir in q_ran:
                r2 = res_dir / "result2.csv"
                r1 = res_dir / "result1.csv"
                try:
                    if r2.is_file():
                        dfp = pd.read_csv(r2)
                        # result2：每行一条 MRM 离子对，行序与 quan_extract.R 中 transition 序号 i 一致，
                        # 对应 figures 下「样品基名-peak{i}.png」（与 precursor/product 列一一对应）
                        dfp.insert(0, "sample", batch_dir.name)
                        dfp.insert(
                            1,
                            "peak",
                            [f"peak{i}" for i in range(1, len(dfp) + 1)],
                        )
                    elif r1.is_file():
                        dfp = pd.read_csv(r1)
                        dfp.insert(0, "sample", batch_dir.name)
                    else:
                        notes.append(qlog_qual.quant_no_result_csv(output_lang, res_dir.name))
                        continue
                    dfs.append(dfp)
                except Exception as e:
                    notes.append(qlog_qual.quant_read_fail(output_lang, res_dir.as_posix(), str(e)))
            if dfs:
                mrm_matrix = pd.concat(dfs, ignore_index=True)
        else:
            notes.append(qlog_qual.quant_no_batch(output_lang))

    # R 定性（Qual）：脚本路径固定；是否执行由 LLM plan（planned_analysis）决定
    # 注意：不再“默认执行”，避免在 quant / methodology 场景下误触发定性流程。
    qual_summary = None
    qual_top = None
    qual_all_df = None
    qual_nomatch_df = None
    qual_counts = {}
    want_qual = (
        (planned_analysis == "qual")
        if planned_analysis
        else (r_qual_script is not None or r_qual_analysis_script is not None or r_qual_extract_script is not None)
    )
    if is_methodology or is_pk_plan_generate or is_isr_plan_generate or is_lcms_params or is_lcms_sequence or is_qual_novel or analysis_tag == "quant_cal":
        want_qual = False
    if want_qual and (r_qual_script is not None or r_qual_analysis_script is not None or r_qual_extract_script is not None):
        if not (r_qual_script or r_qual_analysis_script or r_qual_extract_script or r_qual_bg_script):
            notes.append(qlog_qual.qual_no_scripts(output_lang))
        else:
            _insert_analysis_data_note_before_output(
                notes,
                qlog_qual.analysis_data_dir_note(output_lang, dir_qual_data().as_posix()),
                out,
                output_lang,
            )
            folder_mode_this_run = bool(
                use_fixed_folder_mode and str(plan_mode).strip().upper() in {"POS", "NEG"}
            )
            # 识别 sample / background（优先 LLM 计划，其次文件名 heuristics）
            sample_mzml = None
            background_mzml = None
            if folder_mode_this_run:
                sample_mzml = files[0].resolve() if len(files) > 0 else None
                _log(
                    f"{_L(f'定性文件夹模式：{str(plan_mode).strip().upper()} 共 {len(files)} 个文件，', f'Qual folder mode ({str(plan_mode).strip().upper()}): {len(files)} file(s), ')}"
                    f"{_L('将批量提峰后直接库比对（不做背景扣除）。', 'batch peak picking then library matching (no background subtraction).')}"
                )
            else:
                # 若 LLM 提供了样本/背景，优先使用
                if "plan_sample" in locals() and plan_sample:
                    for f in files:
                        if _paths_match_plan_entry(f, base_dir, plan_sample):
                            sample_mzml = f.resolve()
                            break
                if "plan_background" in locals() and plan_background:
                    for f in files:
                        if _paths_match_plan_entry(f, base_dir, plan_background):
                            background_mzml = f.resolve()
                            break
                # 回退逻辑：优先选非 blank/background 作为样本
                if sample_mzml is None:
                    for f in files:
                        name_lower = f.name.lower()
                        if ("blank" not in name_lower) and ("background" not in name_lower):
                            sample_mzml = f.resolve()
                            break
                if sample_mzml is None and len(files) > 0:
                    sample_mzml = files[0].resolve()

                # 回退逻辑：背景优先找 blank/background 文件
                if background_mzml is None:
                    for f in files:
                        name_lower = f.name.lower()
                        if "blank" in name_lower or "background" in name_lower:
                            if sample_mzml is None or f.resolve() != sample_mzml:
                                background_mzml = f.resolve()
                                break

            if sample_mzml is None:
                notes.append(qlog_qual.qual_no_sample(output_lang))
            else:
                # 后续流程以 sample 作为主输入
                current_input = None if folder_mode_this_run else sample_mzml
                sample_table = None
                background_table = None

                # 预先判断主产物是否已存在：存在则无需再跑 Step1/2/3，仅加载并做额外分析/作图
                analysis_script = r_qual_analysis_script or r_qual_script
                analysis_out = out / "qual_result"
                analysis_out.mkdir(parents=True, exist_ok=True)
                analysis_summary = analysis_out / "qual_summary.csv"
                analysis_all = analysis_out / "all.csv"
                analysis_nomatch = analysis_out / "nomatch.csv"
                analysis_top = analysis_out / "qual_top_hits.csv"
                analysis_done = analysis_all.exists()
                qual_result_files = [
                    analysis_out / "qual_table_ACS_result.csv",
                    analysis_out / "qual_table_CS_result.csv",
                    analysis_out / "qual_table_MS2DeepScore_result.csv",
                    analysis_out / "qual_table_Spec2Vec_result.csv",
                ]
                qual_result_done = all(p.exists() for p in qual_result_files)
                if analysis_done:
                    _log(
                        f"{_L('qual_result/all.csv 已存在，复用现有定性结果（跳过峰提取/背景扣除/库比对）。', 'qual_result/all.csv exists; reusing qual results (skipping extraction/BG subtraction/matching).')}",
                        level="warn",
                    )
                elif qual_result_done:
                    _log(
                        f"{_L('检测到四个 qual_table_*_result.csv 已存在，将复用四法库比对结果并继续生成 all.csv/图表。', 'Found four qual_table_*_result.csv files; reusing library matching and continuing to all.csv/figures.')}",
                        level="warn",
                    )
                    notes.append(qlog_qual.qual_reuse_four_methods(output_lang))

                # Step 1: qual_extract
                if (not analysis_done) and r_qual_extract_script:
                    if folder_mode_this_run:
                        out_extract_files = out / "qual_extract_files"
                        out_extract_files.mkdir(parents=True, exist_ok=True)
                        merged_candidate = out_extract_files / "qual_table.csv"
                        extracted_tables: List[pd.DataFrame] = []
                        for i, mzml in enumerate(files, start=1):
                            sub_dir = out_extract_files / f"{i:03d}_{_slugify(mzml.stem)}"
                            sub_dir.mkdir(parents=True, exist_ok=True)
                            per_file_candidate = sub_dir / "qual_table.csv"
                            if not per_file_candidate.exists():
                                try:
                                    run_rscript(
                                        Path(r_qual_extract_script).resolve(),
                                        rscript_exe=(rscript_exe or cfg.rscript),
                                        workdir=out,
                                        args={
                                            "directory": str(out.resolve()),
                                            "qual": str(mzml.resolve()),
                                            "mode": plan_mode,
                                            "out": str(sub_dir),
                                        },
                                        stream_output=True,
                                    )
                                except Exception as e:
                                    notes.append(qlog_qual.qual_folder_extract_fail(output_lang, mzml.name, str(e)))
                            if per_file_candidate.exists():
                                try:
                                    dfi = pd.read_csv(per_file_candidate)
                                    dfi["source_file"] = mzml.name
                                    extracted_tables.append(dfi)
                                except Exception:
                                    pass
                        if extracted_tables:
                            merged = pd.concat(extracted_tables, ignore_index=True)
                            merged.to_csv(merged_candidate, index=False, encoding="utf-8-sig")
                            current_input = merged_candidate
                            qual_counts["文件夹模式输入文件数"] = len(files)
                            qual_counts["文件夹模式提取峰数"] = int(len(merged))
                            notes.append(qlog_qual.qual_folder_merge_ok(output_lang))
                        else:
                            notes.append(qlog_qual.qual_folder_no_result(output_lang))
                    else:
                        # 提取样本
                        out_extract_sample = out / "qual_extract_sample"
                        out_extract_sample.mkdir(parents=True, exist_ok=True)
                        sample_candidate = out_extract_sample / "qual_table.csv"
                        if sample_candidate.exists():
                            sample_table = sample_candidate
                            current_input = sample_candidate
                            try:
                                qual_counts["样本提取峰数"] = len(pd.read_csv(sample_candidate))
                            except Exception:
                                pass
                        else:
                            try:
                                run_rscript(
                                    Path(r_qual_extract_script).resolve(),
                                    rscript_exe=(rscript_exe or cfg.rscript),
                                    workdir=out,
                                    args={
                                        "directory": str(out.resolve()),
                                        "qual": str(sample_mzml),
                                        "mode": plan_mode,
                                        "out": str(out_extract_sample),
                                    },
                                    stream_output=True,
                                )
                                if sample_candidate.exists():
                                    sample_table = sample_candidate
                                    current_input = sample_candidate
                                    notes.append(qlog_qual.qual_sample_extract_ok(output_lang))
                                    try:
                                        qual_counts["样本提取峰数"] = len(sample_table.index)
                                    except Exception:
                                        pass
                            except Exception as e:
                                notes.append(qlog_qual.qual_sample_extract_fail(output_lang, str(e)))

                        # 提取背景（如果有）
                        if background_mzml is not None:
                            out_extract_bg = out / "qual_extract_background"
                            out_extract_bg.mkdir(parents=True, exist_ok=True)
                            bg_candidate = out_extract_bg / "qual_table.csv"
                            if bg_candidate.exists():
                                background_table = bg_candidate
                                try:
                                    qual_counts["背景提取峰数"] = len(pd.read_csv(bg_candidate))
                                except Exception:
                                    pass
                            else:
                                try:
                                    run_rscript(
                                        Path(r_qual_extract_script).resolve(),
                                        rscript_exe=(rscript_exe or cfg.rscript),
                                        workdir=out,
                                        args={
                                            "directory": str(out.resolve()),
                                            "qual": str(background_mzml),
                                            "mode": plan_mode,
                                            "out": str(out_extract_bg),
                                        },
                                        stream_output=True,
                                    )
                                    if bg_candidate.exists():
                                        background_table = bg_candidate
                                        notes.append(qlog_qual.qual_bg_extract_ok(output_lang))
                                        try:
                                            qual_counts["背景提取峰数"] = len(background_table.index)
                                        except Exception:
                                            pass
                                except Exception as e:
                                    notes.append(qlog_qual.qual_bg_extract_fail(output_lang, str(e)))

                # Step 2: background remove
                if (
                    (not analysis_done)
                    and (not folder_mode_this_run)
                    and r_qual_bg_script
                    and sample_mzml is not None
                    and background_mzml is not None
                ):
                    out_bg = out / "qual_background_removed"
                    out_bg.mkdir(parents=True, exist_ok=True)
                    candidate = out_bg / "qual_table.csv"
                    if candidate.exists():
                        current_input = candidate
                        notes.append(qlog_qual.qual_bg_cached(output_lang))
                        try:
                            df_bg = pd.read_csv(candidate)
                            ms2_count = 0
                            no_ms2_count = 0
                            if "MS2" in df_bg.columns:
                                n_ms2 = df_bg["MS2"].notna() & (df_bg["MS2"].astype(str).str.strip() != "")
                                ms2_count = int(n_ms2.sum())
                                no_ms2_count = int((~n_ms2).sum())
                            total_bg = int(len(df_bg))
                            ms2_ratio = (ms2_count / total_bg) if total_bg > 0 else 0.0
                            qual_counts["背景扣除后峰数"] = total_bg
                            qual_counts["背景扣除后含MS2峰数"] = ms2_count
                            qual_counts["背景扣除后无MS2峰数"] = no_ms2_count
                            qual_counts["背景扣除后含MS2的峰占比"] = f"{ms2_ratio:.1%}"
                            qual_counts["Note"] = "定性分析仅对含MS2的特征进行库比对；匹配率建议以“背景扣除后含MS2峰数”为分母。"
                        except Exception:
                            qual_counts["背景扣除后峰数"] = _count_rows_safe(candidate)
                    else:
                        try:
                            run_rscript(
                                Path(r_qual_bg_script).resolve(),
                                rscript_exe=(rscript_exe or cfg.rscript),
                                workdir=out,
                                args={
                                    "directory": str(out.resolve()),
                                    "qual": str(sample_table or sample_mzml),
                                    "background": str(background_table or background_mzml),
                                    "mode": plan_mode,
                                    "out": str(out_bg),
                                },
                                stream_output=True,
                            )
                            if candidate.exists():
                                current_input = candidate
                                notes.append(
                                    f"qual: 已运行 qual_background_remove，"
                                    f"sample={sample_table.name if sample_table else sample_mzml.name}, "
                                    f"background={background_table.name if background_table else background_mzml.name}。"
                                )
                                try:
                                    df_bg = pd.read_csv(candidate)
                                    ms2_count = 0
                                    no_ms2_count = 0
                                    if "MS2" in df_bg.columns:
                                        n_ms2 = df_bg["MS2"].notna() & (
                                            df_bg["MS2"].astype(str).str.strip() != ""
                                        )
                                        ms2_count = int(n_ms2.sum())
                                        no_ms2_count = int((~n_ms2).sum())
                                    total_bg = int(len(df_bg))
                                    ms2_ratio = (ms2_count / total_bg) if total_bg > 0 else 0.0
                                    qual_counts["背景扣除后峰数"] = total_bg
                                    qual_counts["背景扣除后含MS2峰数"] = ms2_count
                                    qual_counts["背景扣除后无MS2峰数"] = no_ms2_count
                                    qual_counts["背景扣除后含MS2的峰占比"] = f"{ms2_ratio:.1%}"
                                    qual_counts["Note"] = "定性分析仅对含MS2的特征进行库比对；匹配率建议以“背景扣除后含MS2峰数”为分母。"
                                except Exception:
                                    qual_counts["背景扣除后峰数"] = _count_rows_safe(candidate)
                        except Exception as e:
                            notes.append(qlog_qual.qual_bg_remove_fail(output_lang, str(e)))
                elif folder_mode_this_run and r_qual_bg_script:
                    notes.append(qlog_qual.qual_folder_skip_bg(output_lang))
                elif r_qual_bg_script and background_mzml is None:
                    notes.append(qlog_qual.qual_no_background(output_lang))

                # Step 3: qual analysis
                if analysis_script:
                    # qual_analysis.R expects "Positive"/"Negative"
                    plan_mode_long = "Positive" if plan_mode == "POS" else "Negative"
                    if current_input is None:
                        notes.append(qlog_qual.qual_no_input_table(output_lang))
                        analysis_done = True
                    try:
                        if not analysis_done:
                            analysis_args = {
                                "directory": str(out.resolve()),
                                "qual": str(current_input),
                                "mode": plan_mode_long,
                                "out": str(analysis_out.resolve()),
                            }
                            if qual_db_dir:
                                analysis_args["database"] = str(Path(qual_db_dir).resolve())
                            run_rscript(
                                Path(analysis_script).resolve(),
                                rscript_exe=(rscript_exe or cfg.rscript),
                                workdir=out,
                                args=analysis_args,
                                stream_output=True,
                            )
                            notes.append(qlog_qual.qual_analysis_ran(output_lang))
                        qual_summary = _load_csv_if_exists(analysis_summary)
                        qual_top = _load_csv_if_exists(analysis_top)
                        # 额外的库比对结果
                        qual_all_df = _load_csv_if_exists(analysis_all)
                        qual_nomatch_df = _load_csv_if_exists(analysis_nomatch)
                        if qual_nomatch_df is not None and not qual_nomatch_df.empty:
                            qual_nomatch_df["Confidence"] = "Level III"
                            try:
                                qual_nomatch_df.to_csv(analysis_nomatch, index=False, encoding="utf-8-sig")
                            except Exception:
                                pass
                        
                        # debug log removed (too verbose in normal runs)

                        try:
                            if qual_all_df is not None:
                                qual_counts["库匹配命中数"] = len(qual_all_df.index)
                                try:
                                    if "level" in qual_all_df.columns:
                                        level_series = qual_all_df["level"]
                                    elif "Confidence" in qual_all_df.columns:
                                        level_series = qual_all_df["Confidence"]
                                    else:
                                        level_series = None
                                    level_counts = level_series.value_counts().to_dict() if level_series is not None else {}
                                    for k, v in level_counts.items():
                                        label = str(k).strip().lower()
                                        if label in {"level i", "i", "level 1", "1"}:
                                            out_label = "I"
                                        elif label in {"level ii", "ii", "level 2", "2"}:
                                            out_label = "II"
                                        elif label in {"level iii", "iii", "level 3", "3"}:
                                            out_label = "III"
                                        else:
                                            out_label = str(k).strip()
                                        qual_counts[f"level {out_label} 命中数"] = int(v)
                                    # 说明等级含义
                                    qual_counts["level 含义"] = "level I: reranked Top1 score > 0.9；level II: reranked Top1 score <= 0.9。"
                                except Exception as e:
                                    _log(_L(f"debug：统计 level 失败：{e}", f"debug: failed counting levels: {e}"))
                            elif analysis_all.exists():
                                c = _count_rows_safe(analysis_all)
                                qual_counts["库匹配命中数"] = c
                                _log(_L(f"debug：自文件统计行数 {c}", f"debug: counted rows from file: {c}"))

                            if qual_nomatch_df is not None:
                                qual_counts["未匹配数"] = len(qual_nomatch_df.index)
                            elif analysis_nomatch.exists():
                                qual_counts["未匹配数"] = _count_rows_safe(analysis_nomatch)
                            
                            # 计算库匹配命中比例
                            matched = qual_counts.get("库匹配命中数", 0)
                            unmatched = qual_counts.get("未匹配数", 0)
                            total = matched + unmatched
                            if total > 0:
                                match_ratio = matched / total
                                qual_counts["库匹配命中比例"] = f"{match_ratio:.1%}"
                        except Exception as e:
                            _log(_L(f"debug：qual_counts 填充失败：{e}", f"debug: qual_counts population failed: {e}"))
                            pass

                        # NPClassifier：Level I 注释结果的结构类别（pathway）
                        try:
                            if qual_all_df is not None and not qual_all_df.empty:
                                d1 = qual_all_df.copy()
                                if "Confidence" in d1.columns and "MS2_similarity_score" in d1.columns:
                                    conf = d1["Confidence"].astype(str).str.strip().str.lower()
                                    d1 = d1[conf == "level i"].copy()
                                    if not d1.empty:
                                        qual_counts["Level I 总行数"] = int(len(d1.index))
                                        qual_counts["Level I 总化合物种数"] = _count_unique_compounds(d1)

                                        np_enriched_out = (analysis_out / "npclassifier_level1_highconf_enriched.csv").resolve()
                                        np_cache = (analysis_out / "npclassifier_cache.json").resolve()

                                        # 如果 enriched 已存在：视为已完成分类，绝不再次请求 NPClassifier（即使读取失败也不重跑）
                                        counts = None
                                        if np_enriched_out.exists():
                                            _log(
                                                f"{_L('NPClassifier enriched 结果已存在，跳过类别获取。', 'NPClassifier enriched output exists; skipping classification.')}"
                                            )
                                            try:
                                                df_np = pd.read_csv(np_enriched_out)
                                                if "NPClassifier_pathway" in df_np.columns:
                                                    if "MS2_similarity_score" in df_np.columns:
                                                        df_np = df_np[
                                                            pd.to_numeric(df_np["MS2_similarity_score"], errors="coerce")
                                                            > HIGH_CONF_SCORE_THRESHOLD
                                                        ].copy()
                                                    if "Identity" in df_np.columns:
                                                        df_np = _dedup_by_identity_max_intensity(df_np)
                                                    # 支持一个化合物对应多个 pathway（用 ; 分隔）时分别计数
                                                    counts = count_npclassifier_pathways(
                                                        df_np["NPClassifier_pathway"], sep=";"
                                                    )
                                                else:
                                                    notes.append(qlog_qual.qual_npclassifier_no_column(output_lang))
                                                    counts = pd.Series(dtype=int)
                                            except Exception as e:
                                                notes.append(qlog_qual.qual_npclassifier_read_fail(output_lang, str(e)))
                                                counts = pd.Series(dtype=int)
                                        else:
                                            res_np = classify_highconf_level1_npclassifier(
                                                qual_all_df,
                                                enriched_out_csv=np_enriched_out,
                                                cache_json=np_cache,
                                                score_threshold=HIGH_CONF_SCORE_THRESHOLD,
                                                sleep_sec=0.05,
                                            )
                                            counts = res_np.pathway_counts

                                        if counts is not None and len(counts) > 0:
                                            qual_counts["NPClassifier_pathway_Top5"] = {
                                                str(k): int(v) for k, v in counts.head(5).to_dict().items()
                                            }

                                            # 输出 counts CSV
                                            out_counts_csv = (analysis_out / "qual_npclassifier_pathway_counts.csv").resolve()
                                            try:
                                                counts_sorted = counts.sort_values(ascending=False)
                                                pd.DataFrame(
                                                    {"NPClassifier_pathway": counts_sorted.index.astype(str), "count": counts_sorted.values}
                                                ).to_csv(out_counts_csv, index=False, encoding="utf-8-sig")
                                                notes.append(qlog_qual.qual_npclassifier_counts_csv(output_lang, out_counts_csv.as_posix()))
                                            except Exception:
                                                pass

                                            if save_npclassifier_pathway_plot(
                                                counts,
                                                out_png=(fig_dir / "qual_npclassifier_pathway_bar.png"),
                                                top_n=12,
                                            ):
                                                notes.append(qlog_qual.qual_npclassifier_fig(output_lang))

                                        # 清理缓存文件：用户希望运行结束后不保留 npclassifier_cache
                                        try:
                                            if np_cache.exists():
                                                np_cache.unlink()
                                        except Exception:
                                            pass
                        except Exception as e:
                            notes.append(qlog_qual.qual_npclassifier_fail(output_lang, str(e)))
                    except Exception as e:
                        notes.append(qlog_qual.qual_analysis_fail(output_lang, str(e)))

                    # Optional: category-based EIC plotting using xcms (via qual_additional_analysis.R task=eic)
                    try:
                        cat_final = None
                        cat_mode_from_llm = None
                        topn = 5
                        if category and str(category).strip():
                            cat_s = str(category).strip()
                            cat_final = cat_s if cat_s in ALLOWED_CATEGORIES else None
                            if cat_final is None:
                                notes.append(qlog_qual.category_invalid(output_lang, cat_s))
                        elif category_decision_local and category_decision_local.category:
                            # 复用父流程（或顶层）已解析好的决策，避免子流程再次调用 LLM
                            cat_final = category_decision_local.category
                            cat_mode_from_llm = category_decision_local.mode
                            if category_decision_local.topn is not None:
                                topn = int(category_decision_local.topn)
                            if category_decision_local.reason:
                                notes.append(f"category-llm: {category_decision_local.reason}")
                        elif llm_category_text and str(llm_category_text).strip():
                            cfg_llm2 = LLMConfig(
                                enabled=True,
                                base_url=str(llm_base_url or cfg.llm.base_url),
                                model=str(llm_model or cfg.llm.model),
                                api_key_env=str(llm_api_key_env or cfg.llm.api_key_env),
                                timeout_sec=int(cfg.llm.timeout_sec),
                                max_tokens=int(cfg.llm.max_tokens),
                                temperature=float(cfg.llm.temperature),
                            )
                            dec = pick_category_with_llm(cfg=cfg_llm2, user_prompt=str(llm_category_text))
                            cat_final = dec.category
                            cat_mode_from_llm = dec.mode
                            topn = int(dec.topn)
                            if dec.reason:
                                notes.append(f"category-llm: {dec.reason}")
                            if cat_final is None:
                                notes.append(qlog_qual.category_llm_no_category(output_lang))
                            elif cat_mode_from_llm:
                                cat_mode_norm = str(cat_mode_from_llm).strip().upper()
                                if cat_mode_norm == "BOTH":
                                    # BOTH: 所有模式都执行
                                    pass
                                elif cat_mode_norm == "POS" and plan_mode != "POS":
                                    notes.append(qlog_qual.category_mode_mismatch(output_lang, "POS", plan_mode))
                                    cat_final = None
                                elif cat_mode_norm == "NEG" and plan_mode != "NEG":
                                    notes.append(qlog_qual.category_mode_mismatch(output_lang, "NEG", plan_mode))
                                    cat_final = None

                        if cat_final:
                            # Prefer NPClassifier enriched table for filtering
                            np_enriched_out = (analysis_out / "npclassifier_level1_highconf_enriched.csv").resolve()
                            if np_enriched_out.exists():
                                df_np = _load_csv_if_exists(np_enriched_out)
                            else:
                                df_np = None
                            if df_np is None or df_np.empty:
                                notes.append(qlog_qual.category_no_npclassifier(output_lang))
                            else:
                                slug = _slugify(cat_final)
                                n_matches = _count_category_matches_from_np_enriched(df_np, category=cat_final)
                                if n_matches <= 0:
                                    notes.append(qlog_qual.category_no_hits(output_lang, cat_final))
                                else:
                                    add_script = (dir_r_scripts() / "qual_additional_analysis.R").resolve()
                                    if add_script.exists():
                                        # 根据正负离子模式选择数据库文件（若存在）
                                        db_ms2_path = ""
                                        if qual_db_dir:
                                            db_dir = Path(qual_db_dir)
                                            # 数据库文件命名：library-POS.tsv / library-NEG.tsv
                                            mode_upper = str(plan_mode).strip().upper()
                                            db_file = db_dir / f"library-{mode_upper}.tsv"
                                            if db_file.exists() and db_file.is_file():
                                                db_ms2_path = str(db_file.resolve())
                                            else:
                                                # 回退：尝试其他可能的命名
                                                fallback_candidates = [
                                                    db_dir / f"{mode_upper}_ms2.csv",
                                                    db_dir / f"{mode_upper}.csv",
                                                    db_dir / "ms2_database.csv",
                                                ]
                                                for cand in fallback_candidates:
                                                    if cand.exists() and cand.is_file():
                                                        db_ms2_path = str(cand.resolve())
                                                        break
                                        run_rscript(
                                            add_script,
                                            rscript_exe=(rscript_exe or cfg.rscript),
                                            workdir=out,
                                            args={
                                                "directory": str(out.resolve()),
                                                "out": str(out.resolve()),
                                                "mzML": str(sample_mzml),
                                                "category": str(cat_final),
                                                "NPenriched": str(np_enriched_out),
                                                # 与 ms_agent/r_scripts/qual_additional_analysis.R 的 optparse 参数保持一致
                                                # R 侧接受 --topN（Top N 条目），不接受 topNms2/mode
                                                "topN": str(int(topn)),
                                                "database": db_ms2_path,  # 可选：MS2 数据库文件（用于镜像谱图）
                                            },
                                            stream_output=True,
                                        )
                                        notes.append(qlog_qual.category_topn_fig(output_lang, topn))
                                    else:
                                        notes.append(qlog_qual.category_script_missing(output_lang))
                    except Exception as e:
                        notes.append(qlog_qual.category_eic_fail(output_lang, str(e)))

                    # Generate qualitative figures
                    try:
                        generate_qual_figures(qual_all_df, qual_nomatch_df, fig_dir)
                    except Exception as e:
                        notes.append(
                            _L(
                                f"debug：定性图表生成失败：{e}",
                                f"debug: failed to generate qual figures: {e}",
                            )
                        )

    if not skip_generic_report:
        extra_figs: Dict[str, str] = {}
        # pick up any extra figures generated by R into report
        try:
            if quant_report_under_quant:
                # 报告在 out/quant/report.html，只收录 quant/ 下各 figures/（含单批 quant/figures 与多批 quant/BatchN/figures）
                qroot = (out_base / "quant").resolve()
                if qroot.is_dir():
                    for p in sorted(qroot.rglob("*.png")):
                        if p.parent.name != "figures":
                            continue
                        key = f"{p.parent.parent.name}_{p.stem}"
                        extra_figs[key] = _report_rel_path(p, qroot)
            elif use_ion_mode:
                # 定性单模式报告只收录当前模式目录的 figures/，避免 NEG 报告混入 POS 图（反之亦然）。
                current_fig_dir = out / "figures"
                if current_fig_dir.is_dir():
                    for p in sorted(current_fig_dir.glob("*.png")):
                        if p.stem == "qual_level1_confidence_pie":
                            continue
                        key = f"{out.name}_{p.stem}"
                        extra_figs[key] = _report_rel_path(p, out)
            else:
                for p in fig_dir.glob("*.png"):
                    extra_figs[p.stem] = _report_rel_path(p, out)
                q_fig_root = out_base / "quant"
                if q_fig_root.is_dir() and out.resolve() != q_fig_root.resolve():
                    for p in sorted(q_fig_root.rglob("*.png")):
                        if p.parent.name != "figures":
                            continue
                        key = f"{p.parent.parent.name}_{p.stem}"
                        extra_figs[key] = _report_rel_path(p, out)
        except Exception:
            pass

        # LLM summary (optional, should not fail the pipeline)
        ai_summary = None
        try:
            cfg_llm = cfg.llm
            # Always enable LLM if API key and URL are available/provided via args
            enabled = True
            if enabled:
                _log(
                    f"{_L('正在调用 LLM 生成报告文字总结...', 'Calling LLM to generate report text summary...')}"
                )

                llm_cfg = LLMConfig(
                    enabled=True,
                    base_url=str(llm_base_url or cfg_llm.base_url),
                    model=str(llm_model or cfg_llm.model),
                    api_key_env=str(llm_api_key_env or cfg_llm.api_key_env),
                    timeout_sec=int(cfg_llm.timeout_sec),
                    max_tokens=int(cfg_llm.max_tokens),
                    temperature=float(cfg_llm.temperature),
                )
                ai_summary = generate_ai_summary(
                    cfg=llm_cfg,
                    project_title=project_title,
                    notes=notes,
                    quant_qc=quant_qc,
                    quant_diff=quant_diff,
                    mrm_matrix=mrm_matrix,
                    qual_summary=qual_summary,
                    qual_top_hits=qual_top,
                    qual_counts=qual_counts if qual_counts else None,
                    methodology_summary=bool(is_methodology),
                    output_language=output_lang,
                )
        except Exception as e:
            notes.append(
                _L(
                    f"llm: 总结生成失败（已忽略，不影响报告生成）：{e}",
                    f"llm: summary generation failed (ignored): {e}",
                )
            )

        render_report(
            out_dir=out,
            project_title=project_title,
            ai_summary=ai_summary,
            mrm_matrix=mrm_matrix,
            untargeted_matrix=untargeted_matrix,
            quant_qc=quant_qc,
            quant_diff=quant_diff,
            qual_summary=qual_summary,
            qual_top_hits=qual_top,
            qual_counts=qual_counts if qual_counts else None,
            qual_all=qual_all_df,
            qual_nomatch=qual_nomatch_df,
            extra_figures=extra_figs,
            notes=notes,
            output_language=output_lang,
        )

    return 0


def main() -> None:
    cli_lang = resolve_cli_language()
    h = build_cli_argparse_texts(cli_lang)

    ap = argparse.ArgumentParser(description=h["description"])
    sub = ap.add_subparsers(dest="cmd", required=True)

    run_ap = sub.add_parser("run", help=h["run_help"])
    run_ap.add_argument("--out", default="out", help=h["run_out_help"])
    run_ap.add_argument(
        "--mode",
        default="auto",
        choices=["auto", "POS", "NEG", "pos", "neg"],
        help=h["run_mode_help"],
    )
    run_ap.add_argument("--config", default=None, help=h["run_config_help"])
    run_ap.add_argument("--title", default="", help=h["run_title_help"])
    run_ap.add_argument("--r-quant-script", default=None, help=h["run_r_quant_help"])
    run_ap.add_argument("--r-qual-script", default=None, help=h["run_r_qual_help"])
    run_ap.add_argument("--r-qual-extract-script", default=None, help=h["run_r_qual_extract_help"])
    run_ap.add_argument("--r-qual-bg-script", default=None, help=h["run_r_qual_bg_help"])
    run_ap.add_argument("--r-qual-analysis-script", default=None, help=h["run_r_qual_analysis_help"])
    run_ap.add_argument("--rscript", default=None, help=h["run_rscript_help"])
    run_ap.add_argument("--llm-model", default=None, help=h["run_llm_model_help"])
    run_ap.add_argument("--llm-base-url", default=None, help=h["run_llm_base_url_help"])
    run_ap.add_argument("--llm-api-key-env", default=None, help=h["run_llm_api_key_env_help"])
    run_ap.add_argument("--llm-plan", default=None, help=h["run_llm_plan_help"])
    run_ap.add_argument("--category", default=None, choices=ALLOWED_CATEGORIES, help=h["run_category_help"])
    run_ap.add_argument("--llm-category", default=None, help=h["run_llm_category_help"])
    run_ap.add_argument("--llm-category-file", default=None, help=h["run_llm_category_file_help"])
    run_ap.add_argument("--llm-plan-file", default=None, help=h["run_llm_plan_file_help"])
    run_ap.add_argument("--llm-plan-stdin", action="store_true", help=h["run_llm_plan_stdin_help"])
    run_ap.add_argument("--plan-r-quant-dir", default=None, help=h["run_plan_r_quant_dir_help"])
    run_ap.add_argument("--plan-r-qual-dir", default=None, help=h["run_plan_r_qual_dir_help"])
    run_ap.add_argument("--qual-db-dir", default=None, help=h["run_qual_db_dir_help"])
    run_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["run_output_language_help"],
    )

    cal_ap = sub.add_parser(
        "quant-cal-analyze",
        help=h.get("cal_help", "标曲定量：CalBatch 提峰、标曲与未知样品回算"),
    )
    cal_ap.add_argument("--out", default="out", metavar="DIR", help=h.get("cal_out_help", "输出根目录（默认 out/quant/cal）"))
    cal_ap.add_argument("--data-root", default=None, help=h.get("cal_data_root_help", "CalBatch mzML 目录"))
    cal_ap.add_argument("--scheme-xlsx", default=None, help=h.get("cal_scheme_help", "进样方案 xlsx"))
    cal_ap.add_argument("--parameters-xlsx", default=None, help=h.get("cal_params_help", "Cal_parameters.xlsx"))
    cal_ap.add_argument("--r-extract-script", default=None, help=h.get("qm_r_extract_help", "R 提取脚本"))
    cal_ap.add_argument("--config", default=None, help=h.get("qm_config_help", "配置文件"))
    cal_ap.add_argument("--rscript", default=None, help=h.get("qm_rscript_help", "Rscript 路径"))
    cal_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h.get("qm_output_language_help", "报告语言"),
    )

    qm_ap = sub.add_parser("quant-mrm-extract", help=h["qm_help"])
    qm_ap.add_argument("--data-root", default=None, help=h["qm_data_root_help"])
    qm_ap.add_argument("--quant-parent", default=None, help=h["qm_quant_parent_help"])
    qm_ap.add_argument("--llm-plan", default=None, help=h["qm_llm_plan_help"])
    qm_ap.add_argument("--llm-plan-file", default=None, help=h["qm_llm_plan_file_help"])
    qm_ap.add_argument("--llm-plan-stdin", action="store_true", help=h["qm_llm_plan_stdin_help"])
    qm_ap.add_argument("--llm-model", default=None, help=h["qm_llm_model_help"])
    qm_ap.add_argument("--llm-base-url", default=None, help=h["qm_llm_base_url_help"])
    qm_ap.add_argument("--llm-api-key-env", default=None, help=h["qm_llm_api_key_env_help"])
    qm_ap.add_argument("--r-extract-script", default=None, help=h["qm_r_extract_help"])
    qm_ap.add_argument("--config", default=None, help=h["qm_config_help"])
    qm_ap.add_argument("--rscript", default=None, help=h["qm_rscript_help"])
    qm_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["qm_output_language_help"],
    )

    meth_ap = sub.add_parser("methodology", help=h["meth_help"])
    meth_ap.add_argument("--out", default=None, metavar="DIR", help=h["meth_out_help"])
    meth_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["meth_output_language_help"],
    )

    lcms_ap = sub.add_parser("lcms-params", help=h["lcms_help"])
    lcms_ap.add_argument("--out", default="out", help=h["lcms_out_help"])
    lcms_ap.add_argument("--dam", default=None, help=h["lcms_dam_help"])
    lcms_ap.add_argument("--csv", default=None, help=h["lcms_csv_help"])
    lcms_ap.add_argument("--output-name", default=None, help=h["lcms_output_name_help"])
    lcms_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["lcms_output_language_help"],
    )

    lseq_ap = sub.add_parser("lcms-sequence", help=h["lcms_sequence_help"])
    lseq_ap.add_argument("--out", default="out", help=h["lcms_out_help"])
    lseq_ap.add_argument("--csv", default=None, help=h["lcms_sequence_csv_help"])
    lseq_ap.add_argument("--output-name", default=None, help=h["lcms_sequence_output_name_help"])
    lseq_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["lcms_output_language_help"],
    )

    qn_ap = sub.add_parser("qual-novel", help=h["qual_novel_help"])
    qn_ap.add_argument("--out", default="out", help=h["qual_novel_out_help"])
    qn_ap.add_argument("--input", "--xlsx", dest="input_table", default=None, help=h["qual_novel_input_help"])
    qn_ap.add_argument(
        "--domain",
        default="auto",
        choices=["auto", "bile_acid", "metabolite"],
        help=h["qual_novel_domain_help"],
    )
    qn_ap.add_argument("--batch-size", type=int, default=8, help=h["qual_novel_batch_help"])
    qn_ap.add_argument("--prompt", default=None, help=h["qual_novel_prompt_help"])
    qn_ap.add_argument("--prompt-file", default=None, help=h["qual_novel_prompt_file_help"])
    qn_ap.add_argument("--config", default=None, help=h["run_config_help"])
    qn_ap.add_argument(
        "--output-language",
        default=None,
        choices=["zh", "en", "ZH", "EN"],
        help=h["qm_output_language_help"],
    )
    qn_ap.add_argument("--llm-model", default=None, help=h["run_llm_model_help"])
    qn_ap.add_argument("--llm-base-url", default=None, help=h["run_llm_base_url_help"])
    qn_ap.add_argument("--llm-api-key-env", default=None, help=h["run_llm_api_key_env_help"])

    args = ap.parse_args()
    cmd_lang = normalize_lang(getattr(args, "output_language", None) or cli_lang)

    def _C(zh: str, en: str) -> str:
        return t(cmd_lang, zh, en)

    if args.cmd == "run":
        run_title = str(args.title or "").strip() or default_report_title(cmd_lang)
        raise SystemExit(
            run(
                out_dir=args.out,
                config_path=args.config,
                project_title=run_title,
                r_quant_script=args.r_quant_script,
                r_qual_script=args.r_qual_script,
                r_qual_extract_script=args.r_qual_extract_script,
                r_qual_bg_script=args.r_qual_bg_script,
                r_qual_analysis_script=args.r_qual_analysis_script,
                rscript_exe=args.rscript,
                mode=args.mode,
                llm_model=args.llm_model,
                llm_base_url=args.llm_base_url,
                llm_api_key_env=args.llm_api_key_env,
                llm_plan_text=args.llm_plan,
                category=args.category,
                llm_category_text=args.llm_category,
                llm_category_file=args.llm_category_file,
                llm_plan_file=args.llm_plan_file,
                llm_plan_stdin=bool(args.llm_plan_stdin),
                plan_r_quant_dir=args.plan_r_quant_dir,
                plan_r_qual_dir=args.plan_r_qual_dir,
                qual_db_dir=args.qual_db_dir,
                output_language=getattr(args, "output_language", None),
            )
        )

    if args.cmd == "qual-novel":
        cfg = RunConfig.load(args.config)
        out_base = Path(str(args.out or "out")).expanduser().resolve()
        base_dir = project_root()
        input_rel = ""
        if args.input_table:
            input_path = resolve_data_path(args.input_table)
            try:
                input_rel = input_path.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                input_rel = input_path.as_posix()
        prompt_text = str(args.prompt or "").strip()
        if args.prompt_file:
            prompt_text = Path(args.prompt_file).expanduser().read_text(encoding="utf-8").strip()
        qn_llm_cfg = LLMConfig(
            enabled=True,
            base_url=str(args.llm_base_url or cfg.llm.base_url),
            model=str(args.llm_model or cfg.llm.model),
            api_key_env=str(args.llm_api_key_env or cfg.llm.api_key_env),
            timeout_sec=int(cfg.llm.timeout_sec),
            max_tokens=max(int(cfg.llm.max_tokens), 8192),
            temperature=float(cfg.llm.temperature),
        )
        ok_qn, msg_qn, log_qn = run_qual_novel_annotation(
            out_dir=out_base,
            base_dir=base_dir,
            input_xlsx_rel=input_rel,
            domain=str(args.domain or "auto"),
            user_prompt=prompt_text,
            llm_cfg=qn_llm_cfg,
            batch_size=int(args.batch_size or 8),
            output_language=cmd_lang,
        )
        if ok_qn:
            emit_agent_section(_C("新化合物注释 (qual-novel)", "Novel annotation (qual-novel)"), tag=AGENT_LOG_TAG)
            _log(msg_qn, level="ok")
            _log_notes(log_qn, compact=True)
            raise SystemExit(0)
        _log(_C(f"错误：{msg_qn}", f"Error: {msg_qn}"), level="err")
        raise SystemExit(1)

    if args.cmd == "lcms-params":
        out_base = Path(str(args.out or "out")).expanduser().resolve()
        base_dir = project_root()
        dam_rel = ""
        csv_rel = ""
        if args.dam:
            dam_path = resolve_data_path(args.dam)
            try:
                dam_rel = dam_path.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                dam_rel = dam_path.as_posix()
        if args.csv:
            csv_path = resolve_data_path(args.csv)
            try:
                csv_rel = csv_path.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                csv_rel = csv_path.as_posix()
        out_dam = None
        if args.output_name:
            out_dam = dir_lcms_params_out(out_base) / str(args.output_name)
        ok_lcms, msg_lcms, log_lcms = run_lcms_params_generate(
            out_dir=out_base,
            base_dir=base_dir,
            dam_template_rel=dam_rel,
            params_csv_rel=csv_rel,
            output_dam=out_dam,
            output_language=cmd_lang,
        )
        if ok_lcms:
            emit_agent_section(_C("仪器参数 (lcms-params)", "Instrument params (lcms-params)"), tag=AGENT_LOG_TAG)
            _log(msg_lcms, level="ok")
            _log_notes(log_lcms, compact=True)
            raise SystemExit(0)
        _log(_C(f"错误：{msg_lcms}", f"Error: {msg_lcms}"), level="err")
        raise SystemExit(1)

    if args.cmd == "lcms-sequence":
        out_base = Path(str(args.out or "out")).expanduser().resolve()
        base_dir = project_root()
        csv_rel = ""
        if args.csv:
            csv_path = resolve_data_path(args.csv)
            try:
                csv_rel = csv_path.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                csv_rel = csv_path.as_posix()
        out_dab = None
        if args.output_name:
            out_dab = dir_lcms_sequence_out(out_base) / str(args.output_name)
        ok_seq, msg_seq, log_seq = run_lcms_sequence_build(
            out_dir=out_base,
            base_dir=base_dir,
            csv_rel=csv_rel,
            output_dab=out_dab,
            output_language=cmd_lang,
        )
        if ok_seq:
            emit_agent_section(_C("进样序列 (lcms-sequence)", "Injection sequence (lcms-sequence)"), tag=AGENT_LOG_TAG)
            _log(msg_seq, level="ok")
            _log_notes(log_seq, compact=True)
            raise SystemExit(0)
        _log(_C(f"错误：{msg_seq}", f"Error: {msg_seq}"), level="err")
        raise SystemExit(1)

    if args.cmd == "methodology":
        text = methodology_brief_text(base_dir=project_root(), output_language=cmd_lang)
        _log(text.rstrip("\n"))
        out_m = getattr(args, "out", None)
        if out_m:
            outp = Path(str(out_m)).expanduser().resolve()
            outp.mkdir(parents=True, exist_ok=True)
            brief_path = outp / "methodology_brief.txt"
            brief_path.write_text(text, encoding="utf-8")
            _log(_C(f"已写入：{brief_path.as_posix()}", f"Wrote: {brief_path.as_posix()}"))
        raise SystemExit(0)

    if args.cmd == "quant-cal-analyze":
        cfg = RunConfig.load(args.config)
        r_exe = args.rscript or cfg.rscript
        out_lang = resolve_cli_language(explicit=getattr(args, "output_language", None))
        out_base = Path(getattr(args, "out", "out") or "out").expanduser().resolve()
        out_dir = dir_quant_cal_analysis_out(out_base).resolve()

        data_root = (
            resolve_data_path(args.data_root)
            if getattr(args, "data_root", None)
            else (dir_quant_cal_result_in() / "CalBatch").resolve()
        )
        scheme_xlsx = (
            Path(args.scheme_xlsx).expanduser().resolve()
            if getattr(args, "scheme_xlsx", None)
            else (dir_quant_cal_plan_dir() / "injection_scheme.xlsx").resolve()
        )
        params_xlsx = (
            Path(args.parameters_xlsx).expanduser().resolve()
            if getattr(args, "parameters_xlsx", None)
            else (dir_quant_cal_result_in() / "Cal_parameters.xlsx").resolve()
        )
        if args.r_extract_script:
            script = Path(args.r_extract_script).expanduser().resolve()
        else:
            script = (dir_r_scripts() / "quan_extract.R").resolve()
        if not script.is_file():
            _log(_C(f"错误：未找到 R 提取脚本：{script}", f"Error: R extract script not found: {script}"))
            raise SystemExit(1)
        _log(
            _C(
                f"quant-cal-analyze：data={data_root.as_posix()}，scheme={scheme_xlsx.as_posix()}，"
                f"parameters={params_xlsx.as_posix()}，out={out_dir.as_posix()}",
                f"quant-cal-analyze: data={data_root.as_posix()}, scheme={scheme_xlsx.as_posix()}, "
                f"parameters={params_xlsx.as_posix()}, out={out_dir.as_posix()}",
            )
        )
        ok_cal, cal_notes = run_cal_multicompound_folder(
            data_root=data_root,
            out_dir=out_dir,
            scheme_xlsx=scheme_xlsx,
            parameters_xlsx=params_xlsx,
            extract_script=script,
            rscript_exe=str(r_exe),
            output_language=out_lang,
        )
        _log_notes(cal_notes, tag=AGENT_LOG_TAG, compact=True)
        raise SystemExit(0 if ok_cal else 1)

    if args.cmd == "quant-mrm-extract":
        cfg = RunConfig.load(args.config)
        r_exe = args.rscript or cfg.rscript
        repo_root = project_root()
        if args.r_extract_script:
            script = Path(args.r_extract_script).expanduser().resolve()
            if not script.is_file():
                _log(_C(f"错误：未找到 R 提取脚本：{script}", f"Error: R extract script not found: {script}"))
                raise SystemExit(1)
        else:
            primary = (dir_r_scripts() / "quan_extract.R").resolve()
            legacy = (repo_root / "r_scripts" / "quan_extract.R").resolve()
            cwd_new = (Path.cwd() / "ms_agent" / "r_scripts" / "quan_extract.R").resolve()
            cwd_old = (Path.cwd() / "r_scripts" / "quan_extract.R").resolve()
            if primary.is_file():
                script = primary
            elif legacy.is_file():
                script = legacy
            elif cwd_new.is_file():
                script = cwd_new
            elif cwd_old.is_file():
                script = cwd_old
            else:
                script = primary
            if not script.is_file():
                _log(
                    _C(
                        "错误：未找到 quan_extract.R。请将工作目录设在项目根，"
                        "或使用 --r-extract-script。已尝试："
                        f"{primary}、{legacy}、{cwd_new}、{cwd_old}",
                        "Error: quan_extract.R not found. Run from project root or use --r-extract-script. Tried: "
                        f"{primary}, {legacy}, {cwd_new}, {cwd_old}",
                    )
                )
                raise SystemExit(1)

        explicit_root = args.data_root
        llm_plan_text: Optional[str] = None
        if getattr(args, "llm_plan_file", None):
            try:
                llm_plan_text = Path(args.llm_plan_file).expanduser().read_text(encoding="utf-8").strip()
            except Exception as e:
                _log(_C(f"错误：无法读取 --llm-plan-file：{e}", f"Error: cannot read --llm-plan-file: {e}"))
                raise SystemExit(1)
        if not llm_plan_text and getattr(args, "llm_plan", None):
            llm_plan_text = str(args.llm_plan).strip()
        if not llm_plan_text and bool(getattr(args, "llm_plan_stdin", False)):
            try:
                import sys

                llm_plan_text = sys.stdin.read().strip()
            except Exception as e:
                _log(_C(f"错误：无法从标准输入读取计划：{e}", f"Error: cannot read plan from stdin: {e}"))
                raise SystemExit(1)

        using_llm = bool(llm_plan_text)
        if explicit_root and using_llm:
            _log(_C("提示：同时指定了 --data-root 与 LLM 计划，将使用 --data-root。", "Note: both --data-root and LLM plan set; using --data-root."))
            using_llm = False

        if explicit_root:
            data_root = resolve_data_path(explicit_root)
        elif using_llm:
            quant_parent = (
                resolve_data_path(args.quant_parent)
                if args.quant_parent
                else dir_quant_data().resolve()
            )
            candidates = discover_candidate_data_roots(quant_parent)
            cand_str = [str(p) for p in candidates]
            if not cand_str:
                _log(
                    _C(
                        f"错误：在「{quant_parent}」下未发现可作为 data_root 的目录"
                        f"（需直接包含 Batch1/Batch2… 且其中有 .mzML）。",
                        f"Error: no data_root under {quant_parent} (need BatchN folders with .mzML).",
                    )
                )
                raise SystemExit(1)
            _log(_C(f"LLM 候选 data_root（共 {len(cand_str)} 个）：", f"LLM data_root candidates ({len(cand_str)}):"))
            for c in cand_str:
                _log(f"  • {c}")
            plan_cfg = LLMConfig(
                enabled=True,
                base_url=str(args.llm_base_url or cfg.llm.base_url),
                model=str(args.llm_model or cfg.llm.model),
                api_key_env=str(args.llm_api_key_env or cfg.llm.api_key_env),
                timeout_sec=int(cfg.llm.timeout_sec),
                max_tokens=int(cfg.llm.max_tokens),
                temperature=float(cfg.llm.temperature),
            )
            try:
                decision = plan_quant_mrm_data_root_with_llm(
                    cfg=plan_cfg,
                    user_prompt=llm_plan_text,
                    candidate_roots=cand_str,
                )
            except Exception as e:
                _log(_C(f"quant-mrm-extract：LLM 选择 data_root 失败：{e}", f"quant-mrm-extract: LLM data_root selection failed: {e}"))
                raise SystemExit(1)
            data_root = Path(decision.data_root).resolve()
            _log(
                _C(
                    f"LLM 选定 data_root：{data_root}\n  理由：{decision.reason or '（无）'}",
                    f"LLM selected data_root: {data_root}\n  reason: {decision.reason or '(none)'}",
                )
            )
            allowed_resolved = {Path(c).resolve() for c in cand_str}
            if data_root not in allowed_resolved:
                _log(_C("错误：LLM 返回的路径不在候选列表中（内部状态异常）。", "Error: LLM path not in candidate list (internal)."))
                raise SystemExit(1)
        else:
            _log(
                _C(
                    "错误：请指定 --data-root，或提供 --llm-plan / --llm-plan-file / --llm-plan-stdin 之一"
                    "（并在「--quant-parent」下能扫描到含 BatchN+mzML 的目录）。",
                    "Error: specify --data-root or one of --llm-plan / --llm-plan-file / --llm-plan-stdin "
                    "(with scannable BatchN+mzML under --quant-parent).",
                )
            )
            raise SystemExit(2)

        mrm_output_lang = resolve_run_language(explicit=cmd_lang, plan_text=llm_plan_text) if using_llm else cmd_lang
        try:
            notes, _ran = run_quan_extract_all_batches(
                data_root=data_root,
                extract_script=script,
                rscript_exe=r_exe,
                output_language=mrm_output_lang,
            )
        except Exception as e:
            _log(_C(f"quant-mrm-extract 失败：{e}", f"quant-mrm-extract failed: {e}"))
            raise SystemExit(1)
        _log_notes(notes, tag=AGENT_LOG_TAG, compact=True)
        raise SystemExit(0)

    raise SystemExit(_C(f"未知子命令：{args.cmd}", f"Unknown subcommand: {args.cmd}"))


if __name__ == "__main__":
    main()


