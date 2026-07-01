"""定量参数输入表英文化：共用列名、QC 进样参数翻译与样式保留生成。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import pandas as pd

PARAM_COL_SYMBOL_ZH = "参数符号"
PARAM_COL_SYMBOL_EN = "Parameter symbol"
PARAM_COL_DEFINITION_ZH = "定义"
PARAM_COL_DEFINITION_EN = "Definition"
PARAM_COL_NOTES_ZH = "备注"
PARAM_COL_NOTES_EN = "Notes"

_SCHEME_QC_TRANSLATIONS: list[tuple[str, str]] = [
    ("低浓度QC", "Low QC"),
    ("中浓度QC", "Mid QC"),
    ("高浓度QC", "High QC"),
    ("LLOQ浓度三倍以内", "Within 3× LLOQ concentration"),
    ("约为校准曲线范围的30-50%", "~30–50% of calibration curve range"),
    ("至少ULQC的75%", "At least 75% of ULOQ"),
    ("至少ULOQ的75%", "At least 75% of ULOQ"),
    (
        "至少6个浓度水平的校正标样（包括定量下限和定量上限），请从小到大排列",
        "At least 6 calibration levels (including LLOQ and ULOQ), listed in ascending order",
    ),
]

# plan_generate 参数表专有项（QC/表头/描述参数见 _SCHEME_QC_TRANSLATIONS 与 _METHODOLOGY_PARAM_TRANSLATIONS）
_METHODOLOGY_PLAN_INPUT_ONLY: list[tuple[str, str]] = [
    ("定量下限浓度", "Lower limit of quantification (LLOQ) concentration"),
    ("定量上限浓度", "Upper limit of quantification (ULOQ) concentration"),
    ("稀释QC浓度", "Dilution QC concentration"),
    ("应大于ULOQ", "Must be greater than ULOQ"),
    ("稀释因子", "Dilution factor"),
    (
        "研究样品分析过程中所用稀释因子和浓度应该处于方法学验证的稀释因子和浓度范围内",
        "Dilution factor and concentration used during study sample analysis should fall "
        "within the dilution factor and concentration range established in method validation",
    ),
    ("稀释样品个数", "Number of dilution samples"),
    ("选择性基质来源数", "Number of selectivity matrix sources"),
    (
        "至少为6，在不同来源的基质难以获得的情况下，可以使用更少来源的基质",
        "At least 6; when matrix from different sources is difficult to obtain, fewer sources may be used",
    ),
    ("基质效应来源数", "Number of matrix effect sources"),
    (
        "至少为6，如果基质难以获得，可以允许使用更少来源/批次的基质。",
        "At least 6; if matrix is difficult to obtain, fewer sources/batches may be used",
    ),
    ("基质效应样品重复数", "Number of matrix effect sample replicates"),
    ("批内准确度和精密度样品数", "Number of intra-batch accuracy and precision samples"),
    ("批间准确度和精密度样品数", "Number of inter-batch accuracy and precision samples"),
    ("内标浓度设置", "Internal standard concentration setting"),
    ("浓度单位", "Concentration unit"),
]

_METHODOLOGY_PARAM_TRANSLATIONS: list[tuple[str, str]] = [
    (PARAM_COL_SYMBOL_ZH, PARAM_COL_SYMBOL_EN),
    (PARAM_COL_DEFINITION_ZH, PARAM_COL_DEFINITION_EN),
    ("示例值", "Example value"),
    (PARAM_COL_NOTES_ZH, PARAM_COL_NOTES_EN),
    ("样品类型", "Sample type"),
    ("抗凝剂", "Anticoagulant"),
    ("样品来源", "Sample source"),
    ("待测物", "Analyte"),
    ("内标物", "Internal standard"),
    ("待测物母离子m/z", "Analyte precursor m/z"),
    ("待测物子离子m/z", "Analyte product m/z"),
    ("内标物母离子m/z", "IS precursor m/z"),
    ("内标物子离子m/z", "IS product m/z"),
    ("样品前处理方法", "Sample preparation method"),
    ("分析仪器", "Instrument"),
    ("分析方法", "Analytical method"),
    ("分析软件", "Data analysis software"),
    ("离子化方式", "Ionization mode"),
    ("扫描方式", "Scan mode"),
    ("色谱柱型号", "Column"),
    ("预柱型号及所用批号", "Guard column model and lot"),
    ("流动相", "Mobile phase"),
    ("洗脱程序", "Gradient program"),
    ("流速", "Flow rate"),
    ("柱温", "Column temperature"),
    ("进样量", "Injection volume"),
    ("定量指标", "Quantification metric"),
    ("权重系数", "Weighting factor"),
    ("受试者血浆", "Subject plasma"),
    ("肝素钠", "Heparin sodium"),
    ("卡马西平", "Carbamazepine"),
    ("安非他酮", "Bupropion"),
    ("三倍甲醇沉淀法", "Triple methanol precipitation"),
    ("电喷雾", "Electrospray"),
    ("MRM模式，正离子扫描", "MRM, positive ion"),
    ("A液：0.1%甲酸水溶液，B液：乙腈", "A: 0.1% formic acid in water; B: acetonitrile"),
    ("0-1 min 95%A-5% A；1-3 min 5%A；3-3.5 min 95%A", "0-1 min 95%A-5%A; 1-3 min 5%A; 3-3.5 min 95%A"),
    ("35℃", "35 °C"),
    ("卡马西平峰面积和内标安非他酮峰面积比值", "Peak area ratio of carbamazepine to IS bupropion"),
]
_METHODOLOGY_PARAM_TRANSLATIONS_SORTED = sorted(
    _METHODOLOGY_PARAM_TRANSLATIONS, key=lambda x: len(x[0]), reverse=True
)

_CALIBRATION_LEVEL_RE = re.compile(r"矫正标样浓度(\d+)")
_BLOOD_SAMPLING_RE = re.compile(r"采血点(\d+)")
_AT_LEAST_N_RE = re.compile(r"至少为(\d+)")


def scheme_header_translations(
    value_col_zh: str,
    value_col_en: str,
    *,
    extra: Optional[Iterable[tuple[str, str]]] = None,
) -> list[tuple[str, str]]:
    """进样方案参数表表头与 QC 行共用翻译项。"""
    rows = [
        (PARAM_COL_SYMBOL_ZH, PARAM_COL_SYMBOL_EN),
        (PARAM_COL_DEFINITION_ZH, PARAM_COL_DEFINITION_EN),
        (value_col_zh, value_col_en),
        (PARAM_COL_NOTES_ZH, PARAM_COL_NOTES_EN),
        *_SCHEME_QC_TRANSLATIONS,
    ]
    if extra:
        rows.extend(extra)
    return rows


def translate_with_pairs(value: Any, pairs: list[tuple[str, str]]) -> Any:
    """按长度降序的 (zh, en) 对替换字符串单元格。"""
    if value is None or not isinstance(value, str):
        return value
    s = value
    for zh, en in pairs:
        if zh in s:
            s = s.replace(zh, en)
    return s


def translate_scheme_input_cell(
    value: Any,
    pairs: list[tuple[str, str]],
    *,
    apply_calibration_level: bool = False,
    apply_blood_sampling: bool = False,
) -> Any:
    """将进样方案参数表单元格翻译为英文。"""
    s = translate_with_pairs(value, pairs)
    if not isinstance(s, str):
        return s
    if apply_calibration_level:
        m = _CALIBRATION_LEVEL_RE.fullmatch(s)
        if m:
            return f"Calibration standard concentration {m.group(1)}"
    if apply_blood_sampling:
        m = _BLOOD_SAMPLING_RE.fullmatch(s)
        if m:
            return f"Blood sampling time point {m.group(1)}"
    return s


def translate_methodology_param_input_cell(value: Any) -> Any:
    """将方法学描述型参数表单元格值翻译为英文。"""
    return translate_with_pairs(value, _METHODOLOGY_PARAM_TRANSLATIONS_SORTED)


def methodology_plan_input_translation_pairs(
    value_col_zh: str = "示例值 (μg/mL)",
    value_col_en: str = "Example value (μg/mL)",
) -> list[tuple[str, str]]:
    """方法学 plan_generate 参数表英文化翻译对（已按中文长度降序）。"""
    return sorted(
        [
            *scheme_header_translations(value_col_zh, value_col_en),
            *_METHODOLOGY_PARAM_TRANSLATIONS,
            *_METHODOLOGY_PLAN_INPUT_ONLY,
        ],
        key=lambda x: len(x[0]),
        reverse=True,
    )


def _finalize_methodology_plan_input_en(value: Any) -> Any:
    if value is None or not isinstance(value, str):
        return value
    s = _AT_LEAST_N_RE.sub(r"At least \1", value)
    return s.replace("，", ", ").replace("。", ".")


def translate_methodology_plan_input_cell(
    value: Any,
    pairs: Optional[list[tuple[str, str]]] = None,
) -> Any:
    """将方法学 plan_generate 参数表单元格翻译为英文（保留样式）。"""
    s = translate_scheme_input_cell(
        value,
        pairs or methodology_plan_input_translation_pairs(),
        apply_calibration_level=True,
    )
    return _finalize_methodology_plan_input_en(s)


def build_english_methodology_plan_input_template(
    zh_path,
    en_path,
    *,
    value_col_zh: str = "示例值 (μg/mL)",
    value_col_en: str = "Example value (μg/mL)",
) -> Path:
    """由中文方法学 plan_generate 参数表复制样式并翻译为英文模板。"""
    pairs = methodology_plan_input_translation_pairs(value_col_zh, value_col_en)

    def _translate_cell(value: Any) -> Any:
        return translate_methodology_plan_input_cell(value, pairs)

    return build_english_styled_input_template(
        zh_path,
        en_path,
        translate_cell=_translate_cell,
    )


def read_scheme_param_input(path: str | Path, *, value_col_zh: str) -> pd.DataFrame:
    """读取进样方案参数表，列名归一化为中文 canonical。"""
    df = pd.read_excel(path, sheet_name=0)
    rename: dict[Any, str] = {}
    for col in df.columns:
        key = str(col).strip()
        if key in (PARAM_COL_SYMBOL_EN, PARAM_COL_SYMBOL_ZH, "Symbol"):
            rename[col] = PARAM_COL_SYMBOL_ZH
        elif key == value_col_zh or key.lower().startswith("example value"):
            rename[col] = value_col_zh
    return df.rename(columns=rename) if rename else df


def build_english_styled_input_template(
    zh_path,
    en_path,
    *,
    translate_cell: Callable[[Any], Any],
) -> Path:
    """由中文 xlsx 复制样式并翻译单元格文本为英文。"""
    from openpyxl import load_workbook

    src = Path(zh_path)
    dst = Path(en_path)
    wb = load_workbook(src)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                new_val = translate_cell(cell.value)
                if new_val != cell.value:
                    cell.value = new_val
    dst.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dst)
    wb.close()
    return dst
