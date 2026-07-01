"""LC-MS parameter input template resolution and CSV column aliases."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ms_agent.paths import DIR_INPUT_DATA, DIR_INSTRUMENT_PARAMS, dir_lcms_params_data
from ms_agent.utils.i18n import normalize_lang

QUAN_PARAMS_CSV = "quan_params_input.csv"
QUAL_PARAMS_CSV = "qual_params_input.csv"
LEGACY_PARAMS_CSV_ZH = "dam_all_params_modified_input.csv"
LEGACY_PARAMS_CSV_EN = "dam_all_params_modified_input_en.csv"

PARAMS_CSV_ZH = QUAN_PARAMS_CSV
PARAMS_CSV_EN = QUAN_PARAMS_CSV

PARAM_NAME_ALIASES = [
    "parameter",
    "参数",
    "参数名",
    "参数名称",
    "parameter name",
    "param",
]
PARAM_VALUE_ALIASES = [
    "value",
    "值",
    "参数值",
    "取值",
    "示例值",
    "填写值",
    "样例值",
]
PARAM_DESC_ALIASES = [
    "description",
    "说明",
    "描述",
    "备注",
    "desc",
    "definition",
]


def params_catalog_filename(
    output_language: Optional[str] = None,
    *,
    params_kind: str = "quant",
) -> str:
    kind = str(params_kind or "quant").strip().lower()
    if kind in {"qual", "qualitative", "ida", "qtof"}:
        return QUAL_PARAMS_CSV
    return PARAMS_CSV_EN if normalize_lang(output_language) == "en" else PARAMS_CSV_ZH


def _pick_col(cols: List[str], aliases: List[str]) -> Optional[str]:
    low_map = {c.lower().strip(): c for c in cols}
    for alias in aliases:
        key = alias.lower().strip()
        if key in low_map:
            return low_map[key]
    for col in cols:
        cl = col.lower().strip()
        if any(alias.lower().strip() in cl for alias in aliases):
            return col
    return None


def pick_param_columns(cols: List[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (parameter_col, value_col, description_col) from header names."""
    return (
        _pick_col(cols, PARAM_NAME_ALIASES),
        _pick_col(cols, PARAM_VALUE_ALIASES),
        _pick_col(cols, PARAM_DESC_ALIASES),
    )


def row_param_fields(row: Dict[str, str], cols: List[str]) -> Tuple[str, str, str]:
    """Extract parameter name, value, and description from a CSV row dict."""
    param_col, value_col, desc_col = pick_param_columns(cols)
    name = str(row.get(param_col or "Parameter", "") if param_col else row.get("Parameter", "")).strip()
    value = str(row.get(value_col or "Value", "") if value_col else row.get("Value", "")).strip()
    desc = str(row.get(desc_col or "Description", "") if desc_col else row.get("Description", "")).strip()
    return name, value, desc


def default_params_catalog_path(
    *,
    output_language: Optional[str] = None,
    base_dir: Optional[Path] = None,
    params_kind: str = "quant",
) -> Path:
    data_dir = dir_lcms_params_data() if base_dir is None else (base_dir / DIR_INPUT_DATA / DIR_INSTRUMENT_PARAMS)
    return data_dir / params_catalog_filename(output_language, params_kind=params_kind)


def resolve_params_catalog_csv(
    *,
    base_dir: Path,
    csv_rel: str = "",
    output_language: Optional[str] = None,
    params_kind: str = "quant",
) -> Optional[Path]:
    """Resolve parameter catalog CSV; explicit ``csv_rel`` wins over language default."""
    rel = str(csv_rel or "").strip().replace("\\", "/")
    if rel:
        for candidate in (
            (base_dir / rel).resolve(),
            Path(rel).expanduser().resolve(),
        ):
            if candidate.is_file():
                return candidate

    data_dir = dir_lcms_params_data()
    preferred = params_catalog_filename(output_language, params_kind=params_kind)
    kind = str(params_kind or "").strip().lower()
    is_qual = kind in {"qual", "qualitative", "ida", "qtof"}
    if is_qual:
        fallback_names = (preferred, QUAL_PARAMS_CSV)
    else:
        fallback_names = (
            preferred,
            QUAN_PARAMS_CSV,
            PARAMS_CSV_ZH,
            PARAMS_CSV_EN,
            LEGACY_PARAMS_CSV_ZH,
            LEGACY_PARAMS_CSV_EN,
        )
    for name in fallback_names:
        path = data_dir / name
        if path.is_file():
            return path.resolve()

    try:
        csvs = sorted(data_dir.glob("*.csv"), key=lambda p: p.name.lower())
    except OSError:
        csvs = []
    for path in csvs:
        if is_qual and path.name.lower() != QUAL_PARAMS_CSV.lower():
            continue
        if not is_qual and path.name.lower() == QUAL_PARAMS_CSV.lower():
            continue
        if path.is_file():
            return path.resolve()
    return None
