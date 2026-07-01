"""PK 分析输入模板文件名、语言解析与药代进样方案参数表读写。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ms_agent.paths import QUANT_PK, QUANT_PK_DATA
from ms_agent.quant.input_template_i18n import (
    PARAM_COL_SYMBOL_ZH,
    build_english_styled_input_template,
    read_scheme_param_input,
    scheme_header_translations,
    translate_scheme_input_cell,
)
from ms_agent.utils.i18n import normalize_lang

PK_INPUT_TEMPLATE_ZH = "PK分析输入模板.xlsx"
PK_INPUT_TEMPLATE_EN = "PK_analysis_input_template.xlsx"
PK_MULTI_INPUT_TEMPLATE_EN = "PK_analysis_input_template_multiple_compounds.xlsx"
PK_ANALYSIS_INPUT_TEMPLATE_MULTICOMPOUND_EN = "PK_analysis_input_template_multicompound.xlsx"
PK_MULTICOMPOUND_STUDY_PARAMETERS_LEGACY_EN = "PK_multicompound_study_parameters.xlsx"

PK_SCHEME_COL_SYMBOL_ZH = PARAM_COL_SYMBOL_ZH
PK_SCHEME_COL_VALUE_ZH = "示例值 (μg/mL或h)"
PK_SCHEME_COL_VALUE_EN = "Example value (μg/mL or h)"
PK_MULTI_SCHEME_COL_VALUE_ZH = "示例值 (h)"
PK_MULTI_SCHEME_COL_VALUE_EN = "Example value (h)"
PK_MULTI_STUDY_COL_VALUE_ZH = "示例值"
PK_MULTI_STUDY_COL_VALUE_EN = "Example value"

_PK_MULTI_SCHEME_INPUT_MARKERS = ("multiple_compounds", "multi_compound")

_PK_SCHEME_INPUT_TRANSLATIONS_SORTED = sorted(
    scheme_header_translations(
        PK_SCHEME_COL_VALUE_ZH,
        PK_SCHEME_COL_VALUE_EN,
        extra=[
            ("PK研究受试者数", "Number of PK study subjects"),
            ("受试者数为1时请自行调整输出的表格", "If number of subjects is 1, adjust the output table manually"),
        ],
    ),
    key=lambda x: len(x[0]),
    reverse=True,
)


def pk_input_template_filename(output_language: Optional[str] = None) -> str:
    """按运行语言返回 PK 分析输入模板 xlsx 文件名。"""
    return (
        PK_INPUT_TEMPLATE_EN
        if normalize_lang(output_language) == "en"
        else PK_INPUT_TEMPLATE_ZH
    )


def pk_input_template_candidates(
    scheme_xlsx: Path,
    *,
    output_language: Optional[str] = None,
) -> list[Path]:
    """返回按优先级排序的 PK 分析输入模板候选路径（去重后）。"""
    base = scheme_xlsx.expanduser().resolve()
    pdir = base.parent
    tpl_name = pk_input_template_filename(output_language)
    raw = [
        pdir.parent / QUANT_PK_DATA / tpl_name,
        pdir.parent.parent / QUANT_PK_DATA / tpl_name,
        pdir.parent / QUANT_PK / QUANT_PK_DATA / tpl_name,
        pdir.parent.parent / QUANT_PK / QUANT_PK_DATA / tpl_name,
        pdir / QUANT_PK_DATA / tpl_name,
        pdir / tpl_name,
    ]
    out: list[Path] = []
    seen: set[str] = set()
    for p in raw:
        key = p.as_posix()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def translate_pk_scheme_input_cell(value):
    """将药代进样参数表单元格值翻译为英文（保留样式，仅改文本）。"""
    return translate_scheme_input_cell(
        value,
        _PK_SCHEME_INPUT_TRANSLATIONS_SORTED,
        apply_calibration_level=True,
        apply_blood_sampling=True,
    )


def build_english_pk_scheme_input_template(zh_path: Path, en_path: Path) -> Path:
    """由中文 PK 进样参数表复制样式并翻译为英文模板。"""
    return build_english_styled_input_template(
        zh_path,
        en_path,
        translate_cell=translate_pk_scheme_input_cell,
    )


def read_pk_scheme_param_input(path: str | Path):
    """读取药代进样参数输入表，列名归一化为中文 canonical。"""
    return read_scheme_param_input(path, value_col_zh=PK_SCHEME_COL_VALUE_ZH)


def is_pk_multicompound_analysis_input_template_name(name: str) -> bool:
    """多物质 PK 分析输入模板（MRM/QC/校准浓度等，非进样方案生成输入）。"""
    lower = str(name or "").strip().lower()
    if lower in {
        PK_ANALYSIS_INPUT_TEMPLATE_MULTICOMPOUND_EN.lower(),
        PK_MULTICOMPOUND_STUDY_PARAMETERS_LEGACY_EN.lower(),
    }:
        return True
    if "multiple_compounds" in lower:
        return False
    if "input_template_multicompound" in lower:
        return True
    if "study_parameters" in lower:
        return True
    return False


# 兼容旧名
is_pk_multicompound_study_parameters_name = is_pk_multicompound_analysis_input_template_name


def is_pk_multicompound_input_name(name: str) -> bool:
    """判断 PK 参数输入表文件名是否为多物质进样方案生成模板。"""
    if is_pk_multicompound_analysis_input_template_name(name):
        return False
    lower = str(name or "").strip().lower()
    return any(m in lower for m in _PK_MULTI_SCHEME_INPUT_MARKERS)


def is_pk_multicompound_input_path(path: str | Path) -> bool:
    return is_pk_multicompound_input_name(Path(path).name)


def pk_multicompound_analysis_input_template_candidates(
    scheme_xlsx: Optional[Path] = None,
    *,
    data_dir: Optional[Path] = None,
) -> list[Path]:
    """多物质 PK 分析输入模板候选：优先 ``quant_data/pk/data/PK_analysis_input_template_multicompound.xlsx``。"""
    from ms_agent.paths import dir_quant_pk_result_in

    names = {
        PK_ANALYSIS_INPUT_TEMPLATE_MULTICOMPOUND_EN,
        PK_MULTICOMPOUND_STUDY_PARAMETERS_LEGACY_EN,
    }
    roots: list[Path] = []
    if data_dir is not None:
        roots.append(data_dir.expanduser().resolve())
    roots.append(dir_quant_pk_result_in().resolve())
    if scheme_xlsx is not None:
        pdir = Path(scheme_xlsx).expanduser().resolve().parent
        roots.extend([pdir, pdir.parent / QUANT_PK_DATA, pdir.parent.parent / QUANT_PK_DATA])
    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for name in names:
            p = (root / name).resolve()
            key = p.as_posix()
            if key in seen:
                continue
            seen.add(key)
            if p.is_file():
                out.append(p)
        for p in sorted(root.glob("*.xlsx")):
            if not is_pk_multicompound_analysis_input_template_name(p.name):
                continue
            key = p.resolve().as_posix()
            if key not in seen:
                seen.add(key)
                out.append(p.resolve())
    return out


def pick_pk_multicompound_analysis_input_template(candidates: list[Path]) -> Optional[Path]:
    """
    从多物质 PK 分析输入模板候选中择一。多个候选时优先标准文件名
    ``PK_analysis_input_template_multicompound.xlsx``，其次排除名称含「副本/copy」的重复文件。
    """
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0].resolve()
    canonical = PK_ANALYSIS_INPUT_TEMPLATE_MULTICOMPOUND_EN.lower()
    for p in candidates:
        if p.name.lower() == canonical:
            return p.resolve()
    legacy = PK_MULTICOMPOUND_STUDY_PARAMETERS_LEGACY_EN.lower()
    for p in candidates:
        if p.name.lower() == legacy:
            return p.resolve()
    non_dup = [
        p
        for p in candidates
        if "副本" not in p.name and "copy" not in p.name.lower() and " - " not in p.name
    ]
    if len(non_dup) == 1:
        return non_dup[0].resolve()
    return None


pk_multicompound_study_parameters_candidates = pk_multicompound_analysis_input_template_candidates
pick_pk_multicompound_study_parameters = pick_pk_multicompound_analysis_input_template


def read_pk_multicompound_scheme_param_input(path: str | Path):
    """读取多物质 PK 进样参数输入表（仅时间点/受试者数/CSS 个数，无浓度列）。"""
    return read_scheme_param_input(path, value_col_zh=PK_MULTI_SCHEME_COL_VALUE_ZH)
