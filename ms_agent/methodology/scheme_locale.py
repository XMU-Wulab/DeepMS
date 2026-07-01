"""方法学上样方案：列名/样品类型双语词汇表、模板路径、读取归一化。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from ms_agent.utils.i18n import (
    _BATCH3_SCHEME_LABEL_EN,
    _SCHEME_SAMPLE_TYPE_PREFIX_EN,
    normalize_lang,
    sample_type_label,
    t,
)

METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH = "方法学分析输出Btach模板.xlsx"
METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_EN = "methodology_analysis_output_batch_template.xlsx"
METHODOLOGY_PLAN_GENERATE_SCRIPT = "methodology_analysis_output_batch.py"
METHODOLOGY_RESULT_ANALYSIS_SCRIPT = "methodology_injection_result_analysis.py"

SCHEME_COL_INJECTION_ORDER = "进样顺序"
SCHEME_COL_SAMPLE_TYPE = "样品类型"
SCHEME_COL_CONCENTRATION = "浓度 (μg/mL)"

SCHEME_REQUIRED_COLUMNS = (
    SCHEME_COL_INJECTION_ORDER,
    SCHEME_COL_SAMPLE_TYPE,
    SCHEME_COL_CONCENTRATION,
)

INPUT_COL_PARAM = "参数符号"
INPUT_COL_VALUE = "示例值"
INPUT_COL_VALUE_LEGACY = "示例值 (μg/mL)"
METHODOLOGY_SYMBOL_CONCENTRATION_UNIT = "Concentration_unit"
DEFAULT_METHODOLOGY_CONC_UNIT = "μg/mL"

# Batch2 基质效应进样匹配（兼容旧版 基质后添加）
BATCH2_MATRIX_EFFECT_SCHEME_PATTERN = r"基质来源|Matrix source|基质后添加|基质效应"

# canonical 中文键（生成脚本锚点查找用）
TYPE_CAL_STANDARD = "校正标样"
TYPE_BLANK_SOLVENT = "空白溶剂"
TYPE_DOUBLE_BLANK_MATRIX = "双空白基质"

_SCHEME_COLUMN_ALIASES: dict[str, str] = {
    "Injection order": SCHEME_COL_INJECTION_ORDER,
    "Sample type": SCHEME_COL_SAMPLE_TYPE,
    "Concentration (μg/mL)": SCHEME_COL_CONCENTRATION,
    "ICH M10 requirements and notes": "ICH M10要求与说明",
    "M10 specific requirements": "M10具体要求",
}


def normalize_methodology_concentration_unit(unit: str) -> str:
    from ms_agent.quant.pk_multicompound_study import normalize_study_concentration_unit

    return normalize_study_concentration_unit(unit)


def methodology_scheme_concentration_header(unit: str, lang: Optional[str] = None) -> str:
    u = normalize_methodology_concentration_unit(unit)
    if normalize_lang(lang) == "en":
        return f"Concentration ({u})"
    return f"浓度 ({u})"


_CONC_UNIT_DISPLAY_SUFFIXES = (
    "μg/mL",
    "µg/mL",
    "ug/mL",
    "ng/mL",
    "mg/mL",
    "pg/mL",
)


def strip_trailing_concentration_unit(text: str) -> str:
    """从展示字符串末尾剥离常见浓度单位（不做数值换算）。"""
    s = str(text or "").strip()
    for suffix in _CONC_UNIT_DISPLAY_SUFFIXES:
        if s.endswith(suffix):
            return s[: -len(suffix)].strip()
        low = s.lower()
        if low.endswith(suffix.lower()):
            return s[: -len(suffix)].strip()
    return s


def display_concentration_unit(unit: Optional[str]) -> str:
    u = normalize_methodology_concentration_unit(str(unit or "").strip())
    return u or DEFAULT_METHODOLOGY_CONC_UNIT


def _example_from_symbol_map(symbol_map: dict[str, Any], *symbols: str) -> str:
    for sym in symbols:
        rec = symbol_map.get(sym)
        if isinstance(rec, dict):
            raw = rec.get("example_value")
            if raw is not None and str(raw).strip() and str(raw).strip().lower() != "nan":
                return str(raw).strip()
    return ""


def concentration_unit_from_symbol_map(symbol_map: dict[str, Any]) -> str:
    raw = _example_from_symbol_map(
        symbol_map,
        METHODOLOGY_SYMBOL_CONCENTRATION_UNIT,
        "浓度单位",
        "Concentration unit",
    )
    return normalize_methodology_concentration_unit(raw) if raw else DEFAULT_METHODOLOGY_CONC_UNIT


def concentration_unit_from_param_df(
    df: pd.DataFrame,
    *,
    value_col: str = INPUT_COL_VALUE,
    param_col: str = INPUT_COL_PARAM,
) -> str:
    if param_col not in df.columns:
        return DEFAULT_METHODOLOGY_CONC_UNIT
    col = value_col if value_col in df.columns else INPUT_COL_VALUE_LEGACY
    if col not in df.columns:
        return DEFAULT_METHODOLOGY_CONC_UNIT
    rows = df.loc[df[param_col].astype(str).str.strip() == METHODOLOGY_SYMBOL_CONCENTRATION_UNIT, col]
    if rows.empty:
        return DEFAULT_METHODOLOGY_CONC_UNIT
    return normalize_methodology_concentration_unit(str(rows.iloc[0]))


def resolve_methodology_concentration_unit(
    *,
    work_dir: Optional[Path] = None,
    symbol_map: Optional[dict[str, Any]] = None,
    param_df: Optional[pd.DataFrame] = None,
    output_language: str = "zh",
    default: str = DEFAULT_METHODOLOGY_CONC_UNIT,
) -> str:
    env_u = str(os.environ.get("MS_AGENT_METHODOLOGY_CONCENTRATION_UNIT") or "").strip()
    if env_u:
        return normalize_methodology_concentration_unit(env_u)
    if param_df is not None:
        return concentration_unit_from_param_df(param_df)
    if symbol_map:
        u = concentration_unit_from_symbol_map(symbol_map)
        if u != DEFAULT_METHODOLOGY_CONC_UNIT or _example_from_symbol_map(
            symbol_map, METHODOLOGY_SYMBOL_CONCENTRATION_UNIT, "浓度单位"
        ):
            return u
    if work_dir is not None:
        try:
            import json

            wd = Path(work_dir).expanduser().resolve()
            for name in (
                "methodology_result_analysis_input_template.json",
                "methodology_results_analysis_input_template.json",
            ):
                jp = wd / name
                if not jp.is_file():
                    continue
                obj = json.loads(jp.read_text(encoding="utf-8"))
                by_sym = obj.get("by_symbol") if isinstance(obj, dict) else None
                if isinstance(by_sym, dict) and by_sym:
                    return concentration_unit_from_symbol_map(by_sym)
        except Exception:
            pass
        try:
            from ms_agent.methodology.methodology_input_template import (
                find_methodology_input_template_xlsx,
                read_methodology_input_template,
            )

            tpl_xlsx = find_methodology_input_template_xlsx(
                Path(work_dir).expanduser().resolve(),
                output_language=output_language,
            )
            if tpl_xlsx is not None:
                tpl = read_methodology_input_template(tpl_xlsx)
                return concentration_unit_from_symbol_map(tpl.by_symbol)
        except Exception:
            pass
    return normalize_methodology_concentration_unit(default)


def resolve_methodology_param_value_col(df: pd.DataFrame) -> str:
    if INPUT_COL_VALUE in df.columns:
        return INPUT_COL_VALUE
    if INPUT_COL_VALUE_LEGACY in df.columns:
        return INPUT_COL_VALUE_LEGACY
    for col in df.columns:
        key = str(col).strip().lower()
        if key.startswith("example value") or key in {"value", "示例值", "样例值"}:
            return str(col)
    raise ValueError(
        f"方法学参数表缺少示例值列（期望 {INPUT_COL_VALUE!r} 或 {INPUT_COL_VALUE_LEGACY!r}）。"
    )

_MATRIX_SOURCE_QC_RE = re.compile(
    r"^(?:基质来源|Matrix\s+source)\s*(\d+)\s*[（(]\s*(LQC|HQC)\s*[）)]$",
    re.IGNORECASE,
)
_SOURCED_TYPE_RES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^Post-extraction spike \(Source (\d+)\)$", re.I), "基质后添加 (来源{})"),
    (re.compile(r"^Double-Blank Matrix \(Source (\d+)\)$", re.I), "双空白基质 (来源{})"),
    (re.compile(r"^Zero-concentration sample \(Source (\d+)\)$", re.I), "零浓度样品 (来源{})"),
)
_SOURCE_EN_RE = re.compile(r"Source\s*(\d+)", re.IGNORECASE)


def resolve_output_language(explicit: Optional[str] = None) -> str:
    raw = explicit if explicit is not None else os.environ.get("MS_AGENT_OUTPUT_LANGUAGE", "")
    return normalize_lang(raw)


def resolve_methodology_output_template_path(
    methodology_pkg: Path,
    lang: Optional[str] = None,
) -> Path:
    """按语言返回方法学批输出模板路径（英文模式仅使用英文文件名，不回退中文）。"""
    pkg = methodology_pkg.resolve()
    name = (
        METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_EN
        if normalize_lang(lang) == "en"
        else METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH
    )
    return (pkg / name).resolve()


def _matrix_source_qc_zh(source_n: int, qc_level: str) -> str:
    return f"基质来源{source_n}（{qc_level.upper()})"


def replace_source_index_in_text(text: Any, source_n: int, lang: Optional[str]) -> Any:
    """将模板行中的「来源1 / Matrix source 1 / Source 1」替换为指定来源编号。"""
    if text is None or not isinstance(text, str):
        return text
    if normalize_lang(lang) == "en":
        if re.search(r"Matrix\s+source\s+\d+", text, re.I):
            return re.sub(
                r"Matrix\s+source\s+\d+",
                f"Matrix source {source_n}",
                text,
                count=1,
                flags=re.I,
            )
        return _SOURCE_EN_RE.sub(f"Source {source_n}", text, count=1)
    return text.replace("来源1", f"来源{source_n}")


def injection_reproducibility_delete_keyword(lang: Optional[str]) -> str:
    return t(lang, "进样重现性", "Injection reproducibility")


def _build_en_to_zh_sample_type_map() -> dict[str, str]:
    en_to_zh: dict[str, str] = {}
    base_types = [
        TYPE_CAL_STANDARD,
        TYPE_BLANK_SOLVENT,
        "双空白",
        TYPE_DOUBLE_BLANK_MATRIX,
        "零浓度样品",
        "稀释QC (DQC)",
        "稀释QC",
        "残留考察样品",
        "基质后添加",
        "基质效应",
        "LLOQ样品",
        "LQC样品",
        "MQC样品",
        "HQC样品",
        "ULOQ样品",
        "双空白基质样品",
        "空白样品",
        "未知样品",
        "ISR样品",
    ]
    for zh in base_types:
        en = sample_type_label("en", zh)
        if en and en != zh:
            en_to_zh[en] = zh
    en_to_zh["Dilution QC (DQC)"] = "稀释QC (DQC)"
    en_to_zh.update({en: zh for zh, en in _BATCH3_SCHEME_LABEL_EN.items()})
    return en_to_zh


_EN_TO_ZH_SAMPLE_TYPE = _build_en_to_zh_sample_type_map()


def canonicalize_sample_type(raw: Any) -> str:
    """英文/中文样品类型 → 内部分析用中文 canonical。"""
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return s
    if s == "Double-Blank Matrix":
        return TYPE_DOUBLE_BLANK_MATRIX
    if s in _EN_TO_ZH_SAMPLE_TYPE:
        return _EN_TO_ZH_SAMPLE_TYPE[s]
    m = _MATRIX_SOURCE_QC_RE.fullmatch(s)
    if m:
        return _matrix_source_qc_zh(int(m.group(1)), m.group(2))
    for pat, zh_fmt in _SOURCED_TYPE_RES:
        m = pat.fullmatch(s)
        if m:
            return zh_fmt.format(m.group(1))
    for zh_prefix, en_prefix in _SCHEME_SAMPLE_TYPE_PREFIX_EN.items():
        if s.startswith(en_prefix):
            return zh_prefix + s[len(en_prefix) :]
    return s


def normalize_scheme_columns(df: pd.DataFrame) -> pd.DataFrame:
    """列名 alias → 中文 canonical（浓度列兼容 ``浓度 (ng/mL)`` 等）。"""
    rename: dict[Any, str] = {}
    for col in df.columns:
        key = str(col).strip()
        if key in _SCHEME_COLUMN_ALIASES:
            rename[col] = _SCHEME_COLUMN_ALIASES[key]
            continue
        kl = key.lower()
        if kl.startswith("concentration (") or key.startswith("浓度 ("):
            rename[col] = SCHEME_COL_CONCENTRATION
    return df.rename(columns=rename) if rename else df


def normalize_scheme_df(df: pd.DataFrame) -> pd.DataFrame:
    """上样方案表：列名 + 样品类型归一化为内部分析用中文。"""
    out = normalize_scheme_columns(df)
    if SCHEME_COL_SAMPLE_TYPE not in out.columns:
        return out
    out = out.copy()
    out[SCHEME_COL_SAMPLE_TYPE] = out[SCHEME_COL_SAMPLE_TYPE].map(canonicalize_sample_type)
    return out


def read_methodology_param_input(path: str | Path) -> pd.DataFrame:
    """读取方法学参数输入表，列名归一化为中文 canonical。"""
    from ms_agent.quant.input_template_i18n import (
        PARAM_COL_DEFINITION_EN,
        PARAM_COL_DEFINITION_ZH,
        PARAM_COL_NOTES_EN,
        PARAM_COL_NOTES_ZH,
        PARAM_COL_SYMBOL_EN,
        PARAM_COL_SYMBOL_ZH,
    )

    df = pd.read_excel(path, sheet_name=0)
    rename: dict[Any, str] = {}
    for col in df.columns:
        key = str(col).strip()
        if key in (PARAM_COL_SYMBOL_EN, PARAM_COL_SYMBOL_ZH, "Symbol"):
            rename[col] = INPUT_COL_PARAM
        elif key in (INPUT_COL_VALUE, INPUT_COL_VALUE_LEGACY) or key.lower().startswith(
            "example value"
        ) or key.strip().lower() in {"value", "示例值", "样例值"}:
            rename[col] = INPUT_COL_VALUE
        elif key in (PARAM_COL_DEFINITION_EN, PARAM_COL_DEFINITION_ZH):
            rename[col] = PARAM_COL_DEFINITION_ZH
        elif key in (PARAM_COL_NOTES_EN, PARAM_COL_NOTES_ZH):
            rename[col] = PARAM_COL_NOTES_ZH
    return df.rename(columns=rename) if rename else df


# --- 英文模板生成 ---

_TEMPLATE_EXACT_TRANSLATIONS: list[tuple[str, str]] = [
    ("进样顺序", "Injection order"),
    ("样品类型", "Sample type"),
    ("浓度 (μg/mL)", "Concentration (μg/mL)"),
    ("ICH M10要求与说明", "ICH M10 requirements and notes"),
    ("M10具体要求", "M10 specific requirements"),
    ("评价指标", "Evaluation criteria"),
    ("目标", "Objective"),
    ("双空白", "Double blank"),
    ("双空白基质", "Double-Blank Matrix"),
    ("零浓度样品", "Zero-concentration sample"),
    ("校正标样", "Calibration standard"),
    ("空白溶剂", "Blank solvent"),
    ("稀释QC (DQC)", "Dilution QC (DQC)"),
    ("残留考察样品", "Carryover assessment sample"),
    ("基质来源1（LQC)", "Matrix source 1 (LQC)"),
    ("基质来源1（HQC)", "Matrix source 1 (HQC)"),
    (
        "选择性、特异性、线性范围、残留、批间准确度与精密度、稀释可靠性",
        "Selectivity, specificity, linear range, carryover, inter-batch accuracy and precision, dilution integrity",
    ),
    (
        "评估方法区分待测物的能力、线性关系、仪器残留、批次间准确度精密度以及高浓度样品稀释后的准确性",
        "Assess selectivity, linearity, carryover, inter-batch accuracy/precision, and accuracy after high-concentration dilution",
    ),
    (
        "批内准确度与精密度、基质效应",
        "Intra-batch accuracy and precision, matrix effect",
    ),
    (
        "评估方法的批次内准确度精密度，并考察不同来源基质的基质效应",
        "Assess intra-batch accuracy/precision and matrix effect across matrix sources",
    ),
    (
        "批间准确度与精密度、稳定性、进样重现性",
        "Inter-batch accuracy and precision, stability, injection reproducibility",
    ),
    (
        "评估方法的批次间准确度精密度，并考察待测物在生物基质中不同储存与处理条件下的稳定性",
        "Assess inter-batch accuracy/precision and analyte stability under storage/handling conditions",
    ),
    (
        "至少75%的校正标样（且至少6个浓度水平）回算浓度在 ±15% (LLOQ为 ±20%) 内",
        "At least 75% of calibration standards (with ≥6 concentration levels) should have "
        "back-calculated concentrations within ±15% (±20% for LLOQ).",
    ),
    (
        "待测物及内标的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%，并且不高于LLOQ样品中内标响应的5%",
        "At analyte and IS retention times, interfering components should be "
        "≤20% of analyte LLOQ response and ≤5% of IS response in the LLOQ sample",
    ),
    (
        "ULOQ后的空白样品中的残留应不超过LLOQ样品中待测物响应的20%和内标响应的5%",
        "Carryover in blank samples after ULOQ injection should not exceed "
        "20% of analyte response and 5% of IS response in the LLOQ sample",
    ),
    (
        "平均准确度应在标示值的 ±15% 内，精密度（%CV）不应超过15%",
        "Mean accuracy should be within ±15% of nominal; precision (%CV) should not exceed 15%",
    ),
    (
        "平均准确度应在标示值的 ±15% 内，精密度(%CV)不应超过15%",
        "Mean accuracy should be within ±15% of nominal; precision (%CV) should not exceed 15%",
    ),
    (
        "待测物的保留时间处，干扰组分的响应不高于待测物LLOQ响应的20%",
        "At analyte retention time, interfering components should be "
        "≤20% of analyte LLOQ response",
    ),
    (
        "准确度应在标示值的±15%以内，精密度（％CV）不应超过15%",
        "Accuracy should be within ±15% of nominal; precision (%CV) should not exceed 15%",
    ),
    (
        "准确度应在标示值的±15%以内，精密度(%CV)不应超过15%",
        "Accuracy should be within ±15% of nominal; precision (%CV) should not exceed 15%",
    ),
    (
        "准确度应在标示值的±20%以内，精密度（％CV）不应超过20%",
        "Accuracy should be within ±20% of nominal; precision (%CV) should not exceed 20%",
    ),
    (
        "准确度应在标示值的±20%以内，精密度(%CV)不应超过20%",
        "Accuracy should be within ±20% of nominal; precision (%CV) should not exceed 20%",
    ),
    (
        "在与实际样品相同的条件下储存预定时间后分析",
        "Analyze after storage for the planned duration under conditions matching study samples",
    ),
    (
        "每一浓度的均值应在标示浓度的±15%范围内",
        "Mean at each concentration level should be within ±15% of nominal concentration",
    ),
    (
        "稀释可靠性：DIL倍稀释的准确度与精密度",
        "Dilution integrity: accuracy and precision at DIL-fold dilution",
    ),
    (
        "残留考察：ULOQ后进样，检查残留",
        "Carryover assessment: inject after ULOQ and assess carryover",
    ),
    (
        "必须使用新鲜配制的标样评估稳定性",
        "Freshly prepared calibration standards must be used to assess stability",
    ),
    (
        "样品前处理期间在室温下的稳定性",
        "Bench-top stability during sample preparation",
    ),
    (
        "稳定性比较的基准 (0时刻)",
        "Stability comparison reference (time zero)",
    ),
    (
        "经历三次冻融循环后的稳定性",
        "Stability after three freeze-thaw cycles",
    ),
    (
        "选择性：检查内源性干扰",
        "Selectivity: assess endogenous interference",
    ),
    (
        "线性范围：建立校准曲线",
        "Linear range: establish calibration curve",
    ),
    ("批次间准确度精密度", "Inter-batch accuracy and precision"),
    ("批次内准确度精密度", "Intra-batch accuracy and precision"),
    ("基质效应：基质来源1", "Matrix effect: matrix source 1"),
    ("校准曲线", "Calibration curve"),
    *list(_BATCH3_SCHEME_LABEL_EN.items()),
]
_TEMPLATE_EXACT_SORTED = sorted(_TEMPLATE_EXACT_TRANSLATIONS, key=lambda x: len(x[0]), reverse=True)

_ZH_TEMPLATE_PUNCT = str.maketrans("（）％", "()%")


def _normalize_template_zh_text(s: str) -> str:
    return s.translate(_ZH_TEMPLATE_PUNCT).strip()


def translate_template_cell_value(value: Any) -> Any:
    """将中文模板单元格值翻译为英文（用于生成 _en.xlsx）。"""
    if value is None or not isinstance(value, str):
        return value
    s = value.strip()
    normalized = _normalize_template_zh_text(s)
    for zh, en in _TEMPLATE_EXACT_SORTED:
        zh_norm = _normalize_template_zh_text(zh)
        if zh in s:
            s = s.replace(zh, en)
        elif zh_norm == normalized:
            return en
    s = re.sub(r"来源(\d+)", r"Source \1", s)
    s = re.sub(r"基质来源(\d+)", r"matrix source \1", s, flags=re.I)
    return s.replace("（", "(").replace("）", ")").replace("，", ", ")


def build_english_methodology_template(zh_path: Path, en_path: Path) -> Path:
    """由中文批模板复制并翻译为英文模板。"""
    from openpyxl import load_workbook

    wb = load_workbook(zh_path)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                new_val = translate_template_cell_value(cell.value)
                if new_val != cell.value:
                    cell.value = new_val
    en_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(en_path)
    wb.close()
    return en_path
