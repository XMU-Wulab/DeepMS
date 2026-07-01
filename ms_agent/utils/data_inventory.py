from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from ms_agent.lcms_params.bundled_templates import (
    DEFAULT_DAM_TEMPLATE,
    bundled_dam_template_candidates_rel,
)
from ms_agent.methodology.methodology_plan_input_template import (
    METHODOLOGY_PLAN_INPUT_TEMPLATE_BASENAMES,
    methodology_plan_input_template_filename,
)
from ms_agent.paths import (
    dir_lcms_params_data,
    dir_lcms_sequence_data,
    dir_methodology_data,
    dir_methodology_plan_dir,
    dir_qual_data,
    dir_qual_novel_data,
    dir_quant_data,
    dir_quant_cal_plan_dir,
    dir_quant_cal_result_in,
    dir_quant_isr_batch_in,
    dir_quant_isr_plan_dir,
    dir_quant_other_data,
    dir_quant_pk_plan_dir,
    dir_quant_pk_result_in,
    project_root,
)
from ms_agent.quant.mrm_extract import discover_candidate_data_roots
from ms_agent.utils.i18n import (
    INJECTION_SCHEME_INPUT_MULTICOMPOUND_BASENAME,
    INJECTION_SCHEME_OUTPUT_BASENAMES,
    injection_scheme_output_basename,
)


def filter_methodology_plan_input_candidates_by_language(
    candidates: list[str],
    lang: Optional[str] = None,
) -> list[str]:
    """plan_generate 参数输入表候选：优先保留与 ``output_language`` 一致的模板文件名。"""
    if not candidates:
        return []
    preferred = methodology_plan_input_template_filename(lang)
    preferred_hits = [c for c in candidates if Path(c).name == preferred]
    if preferred_hits:
        return sorted(preferred_hits, key=str.lower)
    custom = [
        c for c in candidates if Path(c).name not in METHODOLOGY_PLAN_INPUT_TEMPLATE_BASENAMES
    ]
    return sorted(custom, key=str.lower)


def filter_injection_scheme_candidates_by_language(
    candidates: list[str],
    lang: Optional[str] = None,
    *,
    multicompound: bool = False,
) -> list[str]:
    """分析用进样方案候选：优先保留与 ``output_language`` 一致的成品文件名。"""
    if not candidates:
        return []
    if multicompound:
        mc_hits = [
            c
            for c in candidates
            if Path(c).name == INJECTION_SCHEME_INPUT_MULTICOMPOUND_BASENAME
        ]
        if mc_hits:
            return sorted(mc_hits, key=str.lower)
        mc_named = [
            c for c in candidates if "multicompound" in Path(c).name.lower()
        ]
        return sorted(mc_named, key=str.lower)
    preferred = injection_scheme_output_basename(lang)
    preferred_hits = [c for c in candidates if Path(c).name == preferred]
    if preferred_hits:
        return sorted(preferred_hits, key=str.lower)
    custom = [
        c for c in candidates if Path(c).name not in INJECTION_SCHEME_OUTPUT_BASENAMES
    ]
    return sorted(custom, key=str.lower)


def rel_posix(path: Path, root: Path) -> str:
    """相对 project_root 的 posix 路径；无法相对时退回 resolve 后的字符串。"""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def walk_relative_entries(top: Path, root: Path, *, max_entries: int = 300) -> List[str]:
    """
    递归列出 top 下的目录与文件（相对 root 的路径），用于交给 LLM 做上下文。
    条目数上限避免提示过长。
    """
    top = top.expanduser()
    if not top.is_dir():
        return []

    out: List[str] = []
    n = 0
    try:
        for p in sorted(top.rglob("*"), key=lambda x: str(x).lower()):
            if n >= max_entries:
                break
            try:
                if not p.exists():
                    continue
            except OSError:
                continue
            out.append(rel_posix(p, root))
            n += 1
    except OSError:
        return out
    return out


def mzml_relative_paths(files: List[Path], root: Path) -> List[str]:
    """去重、排序后的 mzML 相对路径列表。"""
    seen: set[str] = set()
    out: List[str] = []
    for f in files:
        k = rel_posix(f, root)
        if k not in seen:
            seen.add(k)
            out.append(k)
    out.sort(key=str.lower)
    return out


def quant_data_root_candidates_rel(root: Path | None = None) -> List[str]:
    """
    在「quant_data/general_quant」下发现可作为 MRM data_root 的目录，返回相对项目根的路径字符串。
    """
    base = root if root is not None else project_root()
    qd = dir_quant_other_data()
    if not qd.is_dir():
        return []
    roots = discover_candidate_data_roots(qd)
    out: List[str] = []
    seen: set[str] = set()
    for p in roots:
        s = rel_posix(p, base)
        if s not in seen:
            seen.add(s)
            out.append(s)
    out.sort(key=str.lower)
    return out


# 上样方案目录内不宜作为「参数输入表」的 xlsx 文件名
_METH_PLAN_INPUT_SKIP_NAMES = frozenset(
    {
        *INJECTION_SCHEME_OUTPUT_BASENAMES,
        "修改后.xlsx",
        "方法学分析输出Btach模板.xlsx",
        "methodology_analysis_output_batch_template.xlsx",
        "PK分析输出Btach模板.xlsx",
        "PK_analysis_output_batch_template.xlsx",
        "PK_analysis_output_batch_template_multiple_compounds.xlsx",
    }
)


def filter_methodology_study_candidates_by_compound_mode(
    candidates: list[str],
    *,
    multicompound: Optional[bool] = None,
) -> list[str]:
    """methodology plan_analyze 结果分析输入模板：按单/多待测物模式筛选。"""
    from ms_agent.methodology.methodology_input_template import (
        is_methodology_multicompound_study_parameters_name,
    )

    if not candidates:
        return []
    multi = [c for c in candidates if is_methodology_multicompound_study_parameters_name(Path(c).name)]
    single = [c for c in candidates if not is_methodology_multicompound_study_parameters_name(Path(c).name)]
    if multicompound is True:
        return sorted(multi, key=str.lower)
    if multicompound is False:
        return sorted(single, key=str.lower)
    return sorted(candidates, key=str.lower)


def filter_methodology_analyze_scheme_candidates_by_compound_mode(
    candidates: list[str],
    *,
    multicompound: Optional[bool] = None,
) -> list[str]:
    """methodology plan_analyze 进样方案：按单/多待测物模式筛选。"""
    if not candidates:
        return []
    multi = [c for c in candidates if "multicompound" in Path(c).name.lower()]
    single = [c for c in candidates if "multicompound" not in Path(c).name.lower()]
    if multicompound is True:
        return sorted(multi, key=str.lower)
    if multicompound is False:
        return sorted(single, key=str.lower)
    return sorted(candidates, key=str.lower)


def filter_pk_plan_input_candidates_by_compound_mode(
    candidates: list[str],
    *,
    multicompound: Optional[bool] = None,
) -> list[str]:
    """pk_plan_generate 参数输入表：按单/多物质模式筛选候选文件名。"""
    from ms_agent.quant.pk_input_template import is_pk_multicompound_input_name

    if not candidates:
        return []
    multi = [c for c in candidates if is_pk_multicompound_input_name(Path(c).name)]
    single = [c for c in candidates if not is_pk_multicompound_input_name(Path(c).name)]
    if multicompound is True:
        return sorted(multi, key=str.lower)
    if multicompound is False:
        return sorted(single, key=str.lower)
    return sorted(candidates, key=str.lower)


def _is_quant_scheme_param_input_template_name(name: str) -> bool:
    """进样方案分析候选中排除参数输入模板（中英文文件名）。"""
    if name.startswith("~$"):
        return True
    if name in METHODOLOGY_PLAN_INPUT_TEMPLATE_BASENAMES:
        return True
    if "输入模板" in name:
        return True
    lower = name.lower()
    if lower.endswith("_analysis_input_template.xlsx"):
        return True
    if "results_analysis_input_template" in lower:
        return True
    return False


def methodology_plan_input_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    「methodology_data/scheme」下可作为 batch 参数输入的 .xlsx（相对项目根）。
    排除已知输出/批模板文件名，避免 LLM 误选。
    """
    plan = dir_methodology_plan_dir()
    if not plan.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if p.name in _METH_PLAN_INPUT_SKIP_NAMES:
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


_PK_PLAN_INPUT_SKIP_NAMES = _METH_PLAN_INPUT_SKIP_NAMES | frozenset({"PK上样方案输出.xlsx"})

_ISR_PLAN_INPUT_SKIP_NAMES = _METH_PLAN_INPUT_SKIP_NAMES | frozenset(
    {
        "ISR分析输出Btach模板.xlsx",
        "ISR_analysis_output_batch_template.xlsx",
    }
)


def pk_analyze_scheme_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    「quant_data/pk/scheme」下可作为 **pk_analyze 进样方案** 的 .xlsx（相对项目根），供 LLM 选择。

    与 plan_generate 用的 ``pk_plan_input_xlsx_candidates_rel`` 不同：此处**包含**成品进样方案
    （``上样方案输出.xlsx`` / ``injection_scheme_input.xlsx`` 等），
    因药代分析要指定实际用于回算与药时曲线的进样方案文件。
    """
    plan = dir_quant_pk_plan_dir()
    if not plan.is_dir():
        return []

    def _skip_pk_analyze_scheme_name(name: str) -> bool:
        return _is_quant_scheme_param_input_template_name(name)

    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if _skip_pk_analyze_scheme_name(p.name):
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    out.sort(key=str.lower)
    return out[:64]


def methodology_analyze_scheme_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    「methodology_data/scheme」下可作为 **plan_analyze 进样方案** 的 .xlsx（相对项目根）。
    含 ``injection_scheme_input*.xlsx`` / ``上样方案输出.xlsx`` 等成品进样表。
    """
    plan = dir_methodology_plan_dir()
    if not plan.is_dir():
        return []

    def _skip_methodology_analyze_scheme_name(name: str) -> bool:
        if name.startswith("~$"):
            return True
        if _is_quant_scheme_param_input_template_name(name):
            return True
        skip_non_scheme = _METH_PLAN_INPUT_SKIP_NAMES - INJECTION_SCHEME_OUTPUT_BASENAMES
        return name in skip_non_scheme

    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if _skip_methodology_analyze_scheme_name(p.name):
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    out.sort(key=str.lower)
    return out[:64]


def methodology_result_study_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """「methodology_data/data」下方法学结果分析输入模板 xlsx（相对项目根）。"""
    from ms_agent.paths import dir_methodology_result_analysis_in

    root = dir_methodology_result_analysis_in()
    if not root.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(root.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if p.name.startswith("~$"):
                continue
            lower = p.name.lower()
            if "results_analysis_input_template" in lower or "结果分析输入模板" in p.name:
                out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def isr_plan_input_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    「quant_data/isr/scheme」下可作为 ISR 批参数输入的 .xlsx（相对项目根）。
    用于 analysis=isr_plan_generate。
    """
    plan = dir_quant_isr_plan_dir()
    if not plan.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if p.name in _ISR_PLAN_INPUT_SKIP_NAMES:
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def isr_pk_curve_data_candidates_rel(base_dir: Path) -> List[str]:
    """ISR 进样用药时曲线表 pk_curve_data*.csv（相对项目根）。"""
    plan = dir_quant_isr_plan_dir()
    if not plan.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(plan.glob("pk_curve_data*.csv"), key=lambda x: x.name.lower()):
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def _isr_analyze_scheme_xlsx_skip_name(name: str) -> bool:
    if _is_quant_scheme_param_input_template_name(name):
        return True
    # 未填写的批输出空模板，不宜作为分析进样表
    return name in (
        "ISR分析输出Btach模板.xlsx",
        "ISR_analysis_output_batch_template.xlsx",
    )


def isr_analyze_scheme_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    ISR 结果分析（``quant_isr``）用进样方案 .xlsx 候选（相对项目根），与药代 ``pk_analyze_scheme_xlsx_candidates_rel`` 对仗：

    - **主要**：「quant_data/isr/scheme」目录下成品/参数表 .xlsx（不要求再放到 ISR数据 下）；
    - **兼容**：「quant_data/isr/data」下递归 .xlsx（与 mzML 同批存放时）。
    """
    seen: set[str] = set()
    out: List[str] = []

    plan = dir_quant_isr_plan_dir()
    if plan.is_dir():
        try:
            for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
                if _isr_analyze_scheme_xlsx_skip_name(p.name):
                    continue
                if not p.is_file():
                    continue
                s = rel_posix(p, base_dir)
                if s not in seen:
                    seen.add(s)
                    out.append(s)
        except OSError:
            pass

    batch_in = dir_quant_isr_batch_in()
    if batch_in.is_dir():
        try:
            for p in sorted(batch_in.rglob("*.xlsx"), key=lambda x: str(x).lower()):
                if _isr_analyze_scheme_xlsx_skip_name(p.name):
                    continue
                if not p.is_file():
                    continue
                s = rel_posix(p, base_dir)
                if s not in seen:
                    seen.add(s)
                    out.append(s)
        except OSError:
            pass

    out.sort(key=str.lower)
    return out[:64]


def isr_data_root_candidates_rel(base_dir: Path | None = None) -> List[str]:
    """
    「quant_data/isr/data」下可作为 quant_isr 的 isr_data_root 的文件夹（相对项目根）。
    规则与 pk_data_root_candidates_rel 对仗。
    """
    base = base_dir if base_dir is not None else project_root()
    pk_parent = dir_quant_isr_batch_in()
    if not pk_parent.is_dir():
        return []

    roots = discover_candidate_data_roots(pk_parent)
    seen: set[str] = set()
    out: List[str] = []
    for p in roots:
        s = rel_posix(p.resolve(), base)
        if s not in seen:
            seen.add(s)
            out.append(s)

    if not out:
        try:
            for child in sorted(pk_parent.iterdir(), key=lambda x: str(x).lower()):
                if child.is_dir():
                    s = rel_posix(child.resolve(), base)
                    if s not in seen:
                        seen.add(s)
                        out.append(s)
        except OSError:
            pass

    if not out:
        try:
            has_files = (pk_parent / "ISRBatch_result").is_dir() or (pk_parent / "PKBatch_result").is_dir()
            if has_files:
                out.append(rel_posix(pk_parent.resolve(), base))
        except OSError:
            pass

    out.sort(key=str.lower)
    return out[:64]


def pk_plan_input_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """
    「quant_data/pk/scheme」下可作为药代批参数输入的 .xlsx（相对项目根）。
    用于 analysis=pk_plan_generate（药代进样表）。
    """
    plan = dir_quant_pk_plan_dir()
    if not plan.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if p.name in _PK_PLAN_INPUT_SKIP_NAMES:
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def pk_data_root_candidates_rel(base_dir: Path | None = None) -> List[str]:
    """
    「quant_data/pk/data」下可作为 **quant_pk / pk_analyze 的 pk_data_root** 的文件夹（相对项目根），供 LLM 选择。

    与 MRM 定量类似：对「PK数据」调用 ``discover_candidate_data_roots``；
    若无此类结构，则退化为**一级子目录**。药代主流程固定：从该路径读 mzML 跑 R → 结果写入 ``--out/quant/pk/results/PKBatch_result/``。
    进样方案 xlsx 由 LLM 从 ``pk_analyze_scheme_xlsx_candidates`` 另选，**不必**与本目录同放。
    """
    base = base_dir if base_dir is not None else project_root()
    pk_parent = dir_quant_pk_result_in()
    if not pk_parent.is_dir():
        return []

    roots = discover_candidate_data_roots(pk_parent)
    seen: set[str] = set()
    out: List[str] = []
    for p in roots:
        s = rel_posix(p.resolve(), base)
        if s not in seen:
            seen.add(s)
            out.append(s)

    if not out:
        try:
            for child in sorted(pk_parent.iterdir(), key=lambda x: str(x).lower()):
                if child.is_dir():
                    s = rel_posix(child.resolve(), base)
                    if s not in seen:
                        seen.add(s)
                        out.append(s)
        except OSError:
            pass

    if not out:
        try:
            has_files = (pk_parent / "PKBatch_result").is_dir()
            if has_files:
                out.append(rel_posix(pk_parent.resolve(), base))
        except OSError:
            pass

    out.sort(key=str.lower)
    return out[:64]


def cal_analyze_scheme_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """「quant_data/cal/scheme」下标曲进样方案 .xlsx（相对项目根）。"""
    plan = dir_quant_cal_plan_dir()
    if not plan.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(plan.glob("*.xlsx"), key=lambda x: x.name.lower()):
            if _is_quant_scheme_param_input_template_name(p.name):
                continue
            if not p.is_file():
                continue
            out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    out.sort(key=str.lower)
    return out[:64]


def cal_parameters_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """「quant_data/cal/data」下 ``Cal_parameters*.xlsx``（相对项目根）。"""
    data = dir_quant_cal_result_in()
    if not data.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(data.glob("Cal_parameters*.xlsx"), key=lambda x: x.name.lower()):
            if p.is_file():
                out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out[:32]


def cal_data_root_candidates_rel(base_dir: Path | None = None) -> List[str]:
    """「quant_data/cal/data」下含 .mzML 的 batch 目录（相对项目根）。"""
    base = base_dir if base_dir is not None else project_root()
    cal_parent = dir_quant_cal_result_in()
    if not cal_parent.is_dir():
        return []

    roots = discover_candidate_data_roots(cal_parent)
    seen: set[str] = set()
    out: List[str] = []
    for p in roots:
        s = rel_posix(p.resolve(), base)
        if s not in seen:
            seen.add(s)
            out.append(s)

    if not out:
        try:
            for child in sorted(cal_parent.iterdir(), key=lambda x: str(x).lower()):
                if child.is_dir() and any(child.glob("*.mzML")):
                    s = rel_posix(child.resolve(), base)
                    if s not in seen:
                        seen.add(s)
                        out.append(s)
        except OSError:
            pass

    out.sort(key=str.lower)
    return out[:64]


def lcms_params_dam_template_candidates_rel(base_dir: Path) -> List[str]:
    """内置 ms_agent/lcms_params/templates/ 及 input_data/instrument_params/ 自定义 .dam（相对项目根）。"""
    out: List[str] = list(bundled_dam_template_candidates_rel(base_dir))
    seen = set(out)
    data_dir = dir_lcms_params_data()
    if not data_dir.is_dir():
        return out
    try:
        dams = [p for p in data_dir.glob("*.dam") if p.is_file()]
    except OSError:
        return out

    def _sort_key(p: Path) -> tuple[int, str]:
        preferred = 0 if p.name.lower() == DEFAULT_DAM_TEMPLATE.lower() else 1
        return preferred, p.name.lower()

    for p in sorted(dams, key=_sort_key):
        rel = rel_posix(p, base_dir)
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _qual_novel_output_artifact_name(name: str) -> bool:
    """排除注释结果/核对表等产物，避免误当作输入峰表。"""
    n = str(name or "")
    nl = n.lower()
    markers = (
        "系统注释结果",
        "人工核对",
        "annotation",
        "_redone",
        "副本",
        "corrected",
        "results",
    )
    return any(m.lower() in nl for m in markers)


def _qual_novel_input_name_hint(name: str) -> bool:
    n = str(name or "")
    nl = n.lower()
    return any(k in n for k in ("未知", "代谢", "图谱", "原始")) or "unknown" in nl


def qual_novel_xlsx_candidates_rel(base_dir: Path) -> List[str]:
    """「qual_data/novel_compounds/」下未知图谱输入表 xlsx/csv/tsv（相对项目根）。"""
    data_dir = dir_qual_novel_data()
    if not data_dir.is_dir():
        return []
    patterns = ("*.xlsx", "*.xlsm", "*.csv", "*.tsv")
    all_files: List[Path] = []
    try:
        for pattern in patterns:
            all_files.extend(p for p in data_dir.rglob(pattern) if p.is_file())
    except OSError:
        return []
    all_files = sorted({p.resolve() for p in all_files}, key=lambda x: str(x).lower())

    preferred: List[str] = []
    fallback: List[str] = []
    for p in all_files:
        if _qual_novel_output_artifact_name(p.name):
            continue
        rel = rel_posix(p, base_dir)
        if _qual_novel_input_name_hint(p.name):
            preferred.append(rel)
        else:
            fallback.append(rel)

    out = preferred or fallback
    return out[:32]


def lcms_params_csv_candidates_rel(base_dir: Path) -> List[str]:
    """「instrument_params/」下参数 CSV/XLSX（相对项目根）。"""
    data_dir = dir_lcms_params_data()
    if not data_dir.is_dir():
        return []
    out: List[str] = []
    preferred = {
        "quan_params_input.csv": 0,
        "qual_params_input.csv": 1,
        "dam_all_params_modified_input.csv": 2,
        "dam_all_params_modified_input_en.csv": 3,
    }
    try:
        for pattern in ("*.csv", "*.xlsx", "*.xlsm"):
            for p in sorted(
                data_dir.glob(pattern),
                key=lambda x: (preferred.get(x.name.lower(), 99), x.name.lower()),
            ):
                if p.is_file():
                    out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def lcms_sequence_csv_candidates_rel(base_dir: Path) -> List[str]:
    """「sequence_settings/」下进样序列 CSV（相对项目根）。"""
    data_dir = dir_lcms_sequence_data()
    if not data_dir.is_dir():
        return []
    out: List[str] = []
    try:
        for p in sorted(data_dir.glob("*.csv"), key=lambda x: x.name.lower()):
            if p.is_file():
                out.append(rel_posix(p, base_dir))
    except OSError:
        return out
    return out


def build_run_inventory(*, base_dir: Path) -> dict[str, List[str]]:
    """
    预扫描三大数据目录，供 run + LLM 主计划使用。
    键：qual_inventory, quant_inventory, quant_data_root_candidates, methodology_inventory,
        methodology_plan_xlsx_candidates, pk_plan_xlsx_candidates,
        pk_analyze_scheme_xlsx_candidates, pk_data_root_candidates。
    pk_plan_xlsx_candidates：「quant_data/pk/scheme」下参数输入 xlsx（供 analysis=pk_plan_generate）。
    isr_*：ISR 进样方案与 ISR 定量结果分析（与药代对仗）。
    lcms_params_*：内置 .dam 模板 + input_data/instrument_params/ 参数 CSV（供 analysis=lcms_params）。
    lcms_sequence_csv_candidates：「sequence_settings/」下 sequence_input.csv 等（供 analysis=lcms_sequence）。
    qual_novel_xlsx_candidates：「qual_data/novel_compounds/」下未知图谱输入表 xlsx/csv/tsv（供 analysis=qual_novel）。
    """
    qual_dir = dir_qual_data()
    quant_dir = dir_quant_data()
    meth_dir = dir_methodology_data()
    return {
        "qual_inventory": walk_relative_entries(qual_dir, base_dir, max_entries=280)
        if qual_dir.is_dir()
        else [],
        "quant_inventory": walk_relative_entries(quant_dir, base_dir, max_entries=280)
        if quant_dir.is_dir()
        else [],
        "quant_data_root_candidates": quant_data_root_candidates_rel(base_dir),
        "methodology_inventory": walk_relative_entries(meth_dir, base_dir, max_entries=280)
        if meth_dir.is_dir()
        else [],
        "methodology_plan_xlsx_candidates": methodology_plan_input_xlsx_candidates_rel(base_dir),
        "methodology_analyze_scheme_xlsx_candidates": methodology_analyze_scheme_xlsx_candidates_rel(
            base_dir
        ),
        "methodology_result_study_xlsx_candidates": methodology_result_study_xlsx_candidates_rel(
            base_dir
        ),
        "pk_plan_xlsx_candidates": pk_plan_input_xlsx_candidates_rel(base_dir),
        "pk_analyze_scheme_xlsx_candidates": pk_analyze_scheme_xlsx_candidates_rel(base_dir),
        "pk_data_root_candidates": pk_data_root_candidates_rel(base_dir),
        "isr_plan_xlsx_candidates": isr_plan_input_xlsx_candidates_rel(base_dir),
        "isr_pk_curve_data_candidates": isr_pk_curve_data_candidates_rel(base_dir),
        "isr_analyze_scheme_xlsx_candidates": isr_analyze_scheme_xlsx_candidates_rel(base_dir),
        "isr_data_root_candidates": isr_data_root_candidates_rel(base_dir),
        "cal_analyze_scheme_xlsx_candidates": cal_analyze_scheme_xlsx_candidates_rel(base_dir),
        "cal_parameters_xlsx_candidates": cal_parameters_xlsx_candidates_rel(base_dir),
        "cal_data_root_candidates": cal_data_root_candidates_rel(base_dir),
        "lcms_params_dam_template_candidates": lcms_params_dam_template_candidates_rel(base_dir),
        "lcms_params_csv_candidates": lcms_params_csv_candidates_rel(base_dir),
        "lcms_sequence_csv_candidates": lcms_sequence_csv_candidates_rel(base_dir),
        "qual_novel_xlsx_candidates": qual_novel_xlsx_candidates_rel(base_dir),
    }
