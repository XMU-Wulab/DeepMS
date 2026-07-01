"""
项目数据目录约定（与 ms_agent 包同级的项目根下，**仅英文文件夹名**）：

所有**输入数据**统一放在 ``input_data/`` 下：

- input_data/quant_data/general_quant/ —— 常规 MRM 定量 data_root 候选
- input_data/quant_data/pk/scheme/ —— 药代参数输入 xlsx
- input_data/quant_data/pk/data/ —— 药代结果分析输入；输出见 ``--out/quant/pk/results/``
- input_data/quant_data/isr/scheme/ —— ISR 参数与进样方案 xlsx
- input_data/quant_data/isr/data/ —— ISR 结果分析 mzML 根
- input_data/quant_data/cal/scheme/ —— 标曲进样方案 xlsx
- input_data/quant_data/cal/data/ —— CalBatch mzML + Cal_parameters.xlsx；输出见 ``--out/quant/cal/``
- input_data/qual_data/
- input_data/methodology_data/ —— scheme/ 进样方案；data/ 方法学 Batch mzML 与结果分析输入模板
- input_data/instrument_params/ —— 液质参数 CSV（.dam 模板内置在 ms_agent/lcms_params/templates/）
- input_data/sequence_settings/ —— SCIEX Analyst 进样序列 CSV

可通过环境变量 MS_AGENT_PROJECT_ROOT 覆盖项目根路径（``input_data`` 仍在项目根下）。

未设置环境变量时：若 Python 实际加载的是 site-packages 内的副本，而当前工作目录是含本仓库的「项目根」
（存在 ms_agent/paths.py 且与当前加载的文件不是同一路径），则以 cwd 为根。
"""

from __future__ import annotations

import os
from pathlib import Path

# --- 输入数据根及子目录（英文，唯一约定） ---
DIR_INPUT_DATA = "input_data"
DIR_QUANT_DATA = "quant_data"
DIR_QUAL_DATA = "qual_data"
DIR_METHODOLOGY_DATA = "methodology_data"
DIR_INSTRUMENT_PARAMS = "instrument_params"
DIR_SEQUENCE_SETTINGS = "sequence_settings"

# quant_data 子目录
QUANT_GENERAL = "general_quant"
QUANT_PK = "pk"
QUANT_PK_SCHEME = "scheme"
QUANT_PK_DATA = "data"
QUANT_ISR = "isr"
QUANT_ISR_SCHEME = "scheme"
QUANT_ISR_DATA = "data"
QUANT_CAL = "cal"
QUANT_CAL_SCHEME = "scheme"
QUANT_CAL_DATA = "data"

# qual_data 子目录
QUAL_NOVEL = "novel_compounds"

# methodology_data 子目录
METHODOLOGY_SCHEME = "scheme"
METHODOLOGY_ANALYSIS_IN = "data"

# --out 下方法学 / 定量产物子目录
OUT_METHODOLOGY_SCHEME = "scheme"
OUT_METHODOLOGY_DEVELOPMENT = "development"
OUT_PK_SCHEME = "scheme"
OUT_PK_RESULTS = "results"
OUT_ISR_SCHEME = "scheme"
OUT_ISR_RESULTS = "results"
OUT_CAL = "cal"


def dir_r_scripts() -> Path:
    """R 脚本目录：``<项目根>/ms_agent/r_scripts/``（与 ``ms_agent`` 包目录并列）。"""
    return project_root() / "ms_agent" / "r_scripts"


def project_root() -> Path:
    """项目根目录（默认：ms_agent 包上一级；可用 MS_AGENT_PROJECT_ROOT 覆盖）。"""
    env = os.environ.get("MS_AGENT_PROJECT_ROOT", "").strip()
    if env:
        return Path(env).expanduser().resolve()

    here = Path(__file__).resolve()
    pkg_parent = here.parent.parent
    cwd = Path.cwd().resolve()
    cwd_paths = cwd / "ms_agent" / "paths.py"
    if cwd_paths.is_file() and cwd_paths.resolve() != here:
        return cwd
    return pkg_parent


def dir_input_data() -> Path:
    """所有输入数据根目录：``<项目根>/input_data/``。"""
    return project_root() / DIR_INPUT_DATA


def dir_quant_data() -> Path:
    return dir_input_data() / DIR_QUANT_DATA


def dir_quant_other_data() -> Path:
    """常规 MRM 定量：数据放在此目录下的子文件夹中（与 pk 并列）。"""
    return dir_quant_data() / QUANT_GENERAL


def dir_quant_pk_data() -> Path:
    """药代/PK 总目录：quant_data/pk/（其下为 scheme、data 等）。"""
    return dir_quant_data() / QUANT_PK


def dir_quant_pk_plan_dir() -> Path:
    """药代上样方案参数输入 .xlsx 目录：quant_data/pk/scheme/"""
    return dir_quant_pk_data() / QUANT_PK_SCHEME


def dir_quant_pk_result_in() -> Path:
    """药代结果分析输入根：quant_data/pk/data/（LLM 在子文件夹中选 pk_data_root）。"""
    return dir_quant_pk_data() / QUANT_PK_DATA


def dir_quant_isr_data() -> Path:
    """ISR 总目录：quant_data/isr/（其下为 scheme、data 等）。"""
    return dir_quant_data() / QUANT_ISR


def dir_quant_isr_plan_dir() -> Path:
    """ISR 进样方案目录：参数、pk_curve_data，以及 quant_isr 可选的进样/上样方案 xlsx。"""
    return dir_quant_isr_data() / QUANT_ISR_SCHEME


def dir_quant_isr_batch_in() -> Path:
    """ISR 定量/结果分析用 mzML 根：quant_data/isr/data/（与 pk/data 对仗）。"""
    return dir_quant_isr_data() / QUANT_ISR_DATA


def dir_quant_isr_scheme_out(out_base: Path) -> Path:
    """``--out/quant/isr/scheme/``：ISR 进样方案成品副本（主输出在 ``dir_quant_isr_plan_dir()``）。"""
    return (Path(out_base).expanduser().resolve() / "quant" / QUANT_ISR / OUT_ISR_SCHEME).resolve()


def dir_quant_isr_analysis_out(out_base: Path) -> Path:
    """``analysis=quant_isr`` 时：``--out/quant/isr/results/``（与 pk/results 对仗）。"""
    return (Path(out_base).expanduser().resolve() / "quant" / QUANT_ISR / OUT_ISR_RESULTS).resolve()


def dir_quant_cal_data() -> Path:
    """标曲/回算总目录：quant_data/cal/（其下为 scheme、data 等）。"""
    return dir_quant_data() / QUANT_CAL


def dir_quant_cal_plan_dir() -> Path:
    """标曲进样方案目录：quant_data/cal/scheme/"""
    return dir_quant_cal_data() / QUANT_CAL_SCHEME


def dir_quant_cal_result_in() -> Path:
    """标曲结果分析输入根：quant_data/cal/data/（LLM 在子文件夹中选 cal_data_root）。"""
    return dir_quant_cal_data() / QUANT_CAL_DATA


def dir_quant_cal_analysis_out(out_base: Path) -> Path:
    """``analysis=quant_cal`` 时：``--out/quant/cal/``。"""
    return (Path(out_base).expanduser().resolve() / "quant" / OUT_CAL).resolve()


def dir_qual_data() -> Path:
    return dir_input_data() / DIR_QUAL_DATA


def dir_qual_novel_data() -> Path:
    """新化合物鉴别输入：qual_data/novel_compounds/（未知图谱 xlsx）。"""
    return dir_qual_data() / QUAL_NOVEL


def dir_qual_denova_out(out_base: Path) -> Path:
    """qual_denova（SIRIUS）与 qual_novel（xlsx 系统注释）产物：``--out/qual_denova/``。"""
    return (Path(out_base).expanduser().resolve() / "qual_denova").resolve()


def dir_qual_novel_out(out_base: Path) -> Path:
    """``analysis=qual_novel`` 时与 qual_denova 共用 ``--out/qual_denova/``。"""
    return dir_qual_denova_out(out_base)


def dir_methodology_data() -> Path:
    return dir_input_data() / DIR_METHODOLOGY_DATA


def dir_lcms_params_data() -> Path:
    """液质参数 CSV：``input_data/instrument_params/``（.dam 模板见 ``ms_agent/lcms_params/templates/``）。"""
    return dir_input_data() / DIR_INSTRUMENT_PARAMS


def dir_lcms_params_out(out_base: Path) -> Path:
    """``analysis=lcms_params`` 时：``--out/LCMS_Parameters/``。"""
    return (Path(out_base).expanduser().resolve() / "LCMS_Parameters").resolve()


def dir_lcms_sequence_data() -> Path:
    """SCIEX Analyst 进样序列输入：``input_data/sequence_settings/``（sequence_input.csv）。"""
    return dir_input_data() / DIR_SEQUENCE_SETTINGS


def dir_lcms_sequence_out(out_base: Path) -> Path:
    """``analysis=lcms_sequence`` 时：``--out/LCMS_Sequence/``。"""
    return (Path(out_base).expanduser().resolve() / "LCMS_Sequence").resolve()


def dir_methodology_plan_dir() -> Path:
    """方法学「上样方案」工作目录：放置输入模板与批输出模板 xlsx，并由脚本生成上样方案。"""
    return dir_methodology_data() / METHODOLOGY_SCHEME


def dir_methodology_result_analysis_in() -> Path:
    """
    方法学「结果分析」输入根目录：放置 Batch1…BatchN（内含 .mzML），供 plan_analyze 调用 R 定量提取。
    约定路径：methodology_data/data/
    """
    return dir_methodology_data() / METHODOLOGY_ANALYSIS_IN


def dir_methodology_development_results_out(out_base: Path) -> Path:
    """
    方法学 plan_analyze 产物根目录（与进样方案并列）：--out/methodology/development/
    其下生成 Batch1_result、Batch2_result…（含 result1.csv）并作为上样结果分析的工作目录。
    """
    return (
        Path(out_base).expanduser().resolve()
        / "methodology"
        / OUT_METHODOLOGY_DEVELOPMENT
    ).resolve()


def dir_methodology_agent_out(out_base: Path) -> Path:
    """
    ``--out/methodology/scheme/``：方法学进样方案成品副本（主输出在 ``dir_methodology_plan_dir()``）。
    plan_analyze 解析方案时也会在此目录检索。
    """
    return (
        Path(out_base).expanduser().resolve() / "methodology" / OUT_METHODOLOGY_SCHEME
    ).resolve()


def dir_quant_pk_scheme_out(out_base: Path) -> Path:
    """
    ``--out/quant/pk/scheme/``：药代进样方案成品副本（主输出在 ``dir_quant_pk_plan_dir()``）。
    plan_analyze / quant_pk 解析方案时也会在此目录检索。
    """
    return (
        Path(out_base).expanduser().resolve() / "quant" / QUANT_PK / OUT_PK_SCHEME
    ).resolve()


def dir_quant_pk_analysis_out(out_base: Path) -> Path:
    """
    药代/PKBatch 的 **Agent 输出根**（``analysis=quant_pk`` 或兼容 ``methodology_task=pk_analyze``）：
    ``--out/quant/pk/results/``。

    与 ``dir_methodology_development_results_out`` 对仗：R 从 ``quant_data/pk/data`` 下所选目录读 mzML，
    将 ``quan_extract.R`` 产物固定写入本目录下 ``PKBatch_result/``，药代 Python 仅使用该路径下的 ``result1.csv``。
    """
    return (
        Path(out_base).expanduser().resolve() / "quant" / QUANT_PK / OUT_PK_RESULTS
    ).resolve()

def _allow_external_paths() -> bool:
    return os.environ.get("MS_AGENT_ALLOW_EXTERNAL_PATHS", "").strip().lower() in {"1", "true", "yes", "on"}


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _guard_project_path(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if _allow_external_paths() or _is_relative_to(resolved, root):
        return resolved
    raise ValueError(
        f"Data path escapes project root: {resolved}. "
        "Set MS_AGENT_ALLOW_EXTERNAL_PATHS=1 to allow explicit external paths."
    )


def resolve_data_path(path: str | Path) -> Path:
    """
    Resolve a data path under the project root by default.

    Relative paths are anchored at ``project_root()``; ``quant_data/...`` and
    related data folders are automatically interpreted under ``input_data/``.
    Absolute paths and ``..`` escapes are rejected unless
    ``MS_AGENT_ALLOW_EXTERNAL_PATHS=1`` is set.
    """
    p = Path(path).expanduser()
    root = project_root()
    if p.is_absolute():
        return _guard_project_path(p, root)
    rel = p.as_posix().lstrip("./")
    first = rel.split("/", 1)[0] if rel else ""
    if first == DIR_INPUT_DATA:
        return _guard_project_path(root / rel, root)
    if first in (
        DIR_QUANT_DATA,
        DIR_QUAL_DATA,
        DIR_METHODOLOGY_DATA,
        DIR_INSTRUMENT_PARAMS,
        DIR_SEQUENCE_SETTINGS,
    ):
        return _guard_project_path(root / DIR_INPUT_DATA / rel, root)
    return _guard_project_path(root / rel, root)
