"""ISR 分析输入模板文件名、语言解析与进样方案参数表读写。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ms_agent.paths import QUANT_ISR, QUANT_ISR_DATA
from ms_agent.quant.input_template_i18n import (
    PARAM_COL_SYMBOL_ZH,
    build_english_styled_input_template,
    read_scheme_param_input,
    scheme_header_translations,
    translate_methodology_param_input_cell,
    translate_scheme_input_cell,
)
from ms_agent.utils.i18n import normalize_lang

ISR_INPUT_TEMPLATE_ZH = "ISR分析输入模板.xlsx"
ISR_INPUT_TEMPLATE_EN = "ISR_analysis_input_template.xlsx"

ISR_SCHEME_COL_SYMBOL_ZH = PARAM_COL_SYMBOL_ZH
ISR_SCHEME_COL_VALUE_ZH = "示例值 (μg/mL)"
ISR_SCHEME_COL_VALUE_EN = "Example value (μg/mL)"

_ISR_SCHEME_INPUT_TRANSLATIONS_SORTED = sorted(
    scheme_header_translations(
        ISR_SCHEME_COL_VALUE_ZH,
        ISR_SCHEME_COL_VALUE_EN,
        extra=[
            ("ISR样品Cmax抽样比例", "ISR sample Cmax selection ratio"),
            (
                "ISR抽样时选择的Cmax样品比例，最小比例需要大于0.5",
                "Fraction of ISR samples selected at Cmax; minimum ratio must exceed 0.5",
            ),
        ],
    ),
    key=lambda x: len(x[0]),
    reverse=True,
)


def isr_input_template_filename(output_language: Optional[str] = None) -> str:
    """按运行语言返回 ISR 分析输入模板 xlsx 文件名。"""
    return (
        ISR_INPUT_TEMPLATE_EN
        if normalize_lang(output_language) == "en"
        else ISR_INPUT_TEMPLATE_ZH
    )


def isr_input_template_candidates(
    scheme_xlsx: Path,
    *,
    output_language: Optional[str] = None,
) -> list[Path]:
    """返回按优先级排序的 ISR 分析输入模板候选路径（去重后）。"""
    base = scheme_xlsx.expanduser().resolve()
    pdir = base.parent
    tpl_name = isr_input_template_filename(output_language)
    raw = [
        pdir.parent / QUANT_ISR_DATA / tpl_name,
        pdir.parent.parent / QUANT_ISR_DATA / tpl_name,
        pdir.parent / QUANT_ISR / QUANT_ISR_DATA / tpl_name,
        pdir.parent.parent / QUANT_ISR / QUANT_ISR_DATA / tpl_name,
        pdir / QUANT_ISR_DATA / tpl_name,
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


def translate_isr_scheme_input_cell(value):
    """将 ISR 进样参数表单元格值翻译为英文（保留样式，仅改文本）。"""
    return translate_scheme_input_cell(
        value,
        _ISR_SCHEME_INPUT_TRANSLATIONS_SORTED,
        apply_calibration_level=True,
    )


def build_english_isr_methodology_input_template(zh_path: Path, en_path: Path) -> Path:
    """由中文 ISR 方法学描述参数表复制样式并翻译为英文模板（``isr/data``）。"""
    return build_english_styled_input_template(
        zh_path,
        en_path,
        translate_cell=translate_methodology_param_input_cell,
    )


def build_english_isr_scheme_input_template(zh_path: Path, en_path: Path) -> Path:
    """由中文 ISR 进样参数表复制样式并翻译为英文模板（``isr/scheme``）。"""
    return build_english_styled_input_template(
        zh_path,
        en_path,
        translate_cell=translate_isr_scheme_input_cell,
    )


def read_isr_scheme_param_input(path: str | Path):
    """读取 ISR 进样参数输入表，列名归一化为中文 canonical。"""
    return read_scheme_param_input(path, value_col_zh=ISR_SCHEME_COL_VALUE_ZH)
