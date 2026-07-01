"""方法学 plan_generate 参数输入表：双语文件名与路径解析。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ms_agent.paths import dir_methodology_plan_dir
from ms_agent.quant.input_template_i18n import build_english_methodology_plan_input_template
from ms_agent.utils.i18n import normalize_lang

METHODOLOGY_PLAN_INPUT_TEMPLATE_ZH = "方法学分析输入模板.xlsx"
METHODOLOGY_PLAN_INPUT_TEMPLATE_EN = "methodology_analysis_input_template.xlsx"
METHODOLOGY_PLAN_INPUT_TEMPLATE_BASENAMES = frozenset(
    {METHODOLOGY_PLAN_INPUT_TEMPLATE_ZH, METHODOLOGY_PLAN_INPUT_TEMPLATE_EN}
)

METHODOLOGY_PLAN_COL_VALUE_ZH = "示例值"
METHODOLOGY_PLAN_COL_VALUE_EN = "Example value"


def methodology_plan_input_template_filename(output_language: Optional[str] = None) -> str:
    """按运行语言返回方法学 plan_generate 参数输入表 xlsx 文件名。"""
    return (
        METHODOLOGY_PLAN_INPUT_TEMPLATE_EN
        if normalize_lang(output_language) == "en"
        else METHODOLOGY_PLAN_INPUT_TEMPLATE_ZH
    )


def build_english_methodology_plan_input_from_zh(zh_path: Path, en_path: Path) -> Path:
    """由中文 ``方法学分析输入模板.xlsx`` 复制样式并翻译为英文模板。"""
    return build_english_methodology_plan_input_template(
        zh_path,
        en_path,
        value_col_zh=METHODOLOGY_PLAN_COL_VALUE_ZH,
        value_col_en=METHODOLOGY_PLAN_COL_VALUE_EN,
    )
