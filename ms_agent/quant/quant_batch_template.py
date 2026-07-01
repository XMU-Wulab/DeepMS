"""PK/ISR 批输出模板：双语文件名、单元格翻译与按语言解析路径。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from ms_agent.utils.i18n import normalize_lang

PK_BUNDLE_OUTPUT_TEMPLATE_ZH = "PK分析输出Btach模板.xlsx"
PK_BUNDLE_OUTPUT_TEMPLATE_EN = "PK_analysis_output_batch_template.xlsx"
PK_MULTI_BUNDLE_OUTPUT_TEMPLATE_EN = "PK_analysis_output_batch_template_multiple_compounds.xlsx"
ISR_BUNDLE_OUTPUT_TEMPLATE_ZH = "ISR分析输出Btach模板.xlsx"
ISR_BUNDLE_OUTPUT_TEMPLATE_EN = "ISR_analysis_output_batch_template.xlsx"

_QUANT_BATCH_EXTRA_TRANSLATIONS: list[tuple[str, str]] = [
    (
        "至少75%的校正标样（且至少6个浓度水平）回算浓度在 ±15% (LLOQ为 ±20%) 内",
        "At least 75% of calibration standards (with ≥6 concentration levels) should have "
        "back-calculated concentrations within ±15% (±20% for LLOQ).",
    ),
    (
        "至少2/3的QC样品和每个浓度水平至少50%的样品应在标示值的 ±15% 内",
        "At least 2/3 of QC samples and ≥50% at each concentration level should be within ±15% of nominal.",
    ),
    (
        "至少2/3的重新分析的百分偏差应在 ±20% 范围内 ",
        "At least 2/3 of reanalyzed samples should have percent bias within ±20%.",
    ),
    (
        "随机选择，原第X针，个体Y，时间点 Z h，原浓度为 Conc μg/mL",
        "Randomly selected; original injection X, subject Y, time point Z h, original concentration Conc μg/mL",
    ),
    ("受试者1，T = x h", "Subject 1, T = x h"),
    ("ISR样品", "ISR sample"),
    ("未知样品", "Unknown sample"),
    ("LQC质控", "LQC QC"),
    ("MQC质控", "MQC QC"),
    ("HQC质控", "HQC QC"),
    ("校准曲线", "Calibration curve"),
]
_QUANT_BATCH_EXTRA_SORTED = sorted(_QUANT_BATCH_EXTRA_TRANSLATIONS, key=lambda x: len(x[0]), reverse=True)

_SUBJECT_ZH_RE = re.compile(r"受试者\s*(\d+)")


def translate_quant_batch_cell_value(value: Any) -> Any:
    """将 PK/ISR 中文批模板单元格翻译为英文。"""
    from ms_agent.methodology.scheme_locale import translate_template_cell_value

    if value is None or not isinstance(value, str):
        return value
    s = value
    for zh, en in _QUANT_BATCH_EXTRA_SORTED:
        if zh in s:
            s = s.replace(zh, en)
    s = translate_template_cell_value(s)
    s = _SUBJECT_ZH_RE.sub(r"Subject \1", s)
    return s.replace("，", ", ")


def build_english_pk_batch_template(zh_path: Path, en_path: Path) -> Path:
    """由中文 PK 批模板复制样式并翻译为英文 ``PK_analysis_output_batch_template.xlsx``。"""
    from openpyxl import load_workbook

    wb = load_workbook(zh_path)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                new_val = translate_quant_batch_cell_value(cell.value)
                if new_val != cell.value:
                    cell.value = new_val
    en_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(en_path)
    wb.close()
    return en_path


def build_english_isr_batch_template(zh_path: Path, en_path: Path) -> Path:
    """由中文 ISR 批模板复制样式并翻译为英文 ``ISR_analysis_output_batch_template.xlsx``。"""
    from openpyxl import load_workbook

    wb = load_workbook(zh_path)
    ws = wb.worksheets[0]
    if ws.title == "PKBatch":
        ws.title = "ISRBatch"
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            new_val = translate_quant_batch_cell_value(cell.value)
            if new_val != cell.value:
                cell.value = new_val
    en_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(en_path)
    wb.close()
    return en_path


def resolve_pk_bundle_output_template_path(quant_pkg: Path, lang: Optional[str] = None) -> Path:
    """按语言返回 PK 批输出模板路径（英文模式仅使用英文文件名）。"""
    pkg = quant_pkg.resolve()
    name = (
        PK_BUNDLE_OUTPUT_TEMPLATE_EN
        if normalize_lang(lang) == "en"
        else PK_BUNDLE_OUTPUT_TEMPLATE_ZH
    )
    return (pkg / name).resolve()


def resolve_pk_multicompound_bundle_output_template_path(quant_pkg: Path) -> Path:
    """多物质 PK 批输出模板（无浓度列，当前仅英文模板文件名）。"""
    return (quant_pkg.resolve() / PK_MULTI_BUNDLE_OUTPUT_TEMPLATE_EN).resolve()


def resolve_isr_bundle_output_template_path(quant_pkg: Path, lang: Optional[str] = None) -> Path:
    """按语言返回 ISR 批输出模板路径（英文模式仅使用英文文件名）。"""
    pkg = quant_pkg.resolve()
    name = (
        ISR_BUNDLE_OUTPUT_TEMPLATE_EN
        if normalize_lang(lang) == "en"
        else ISR_BUNDLE_OUTPUT_TEMPLATE_ZH
    )
    return (pkg / name).resolve()
