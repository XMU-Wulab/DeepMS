from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from ms_agent.utils.i18n import normalize_lang

METHODOLOGY_INPUT_TEMPLATE_ZH = "方法学结果分析输入模板.xlsx"
METHODOLOGY_INPUT_TEMPLATE_EN = "methodology_results_analysis_input_template.xlsx"
METHODOLOGY_INPUT_TEMPLATE_MULTICOMPOUND = (
    "methodology_results_analysis_input_template_multicompound.xlsx"
)


@dataclass
class MethodologyInputTemplate:
    path: Path
    sheet_name: str
    rows: List[Dict[str, str]]
    by_symbol: Dict[str, Dict[str, str]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path.as_posix(),
            "sheet_name": self.sheet_name,
            "rows": self.rows,
            "by_symbol": self.by_symbol,
        }


def methodology_input_template_filename(output_language: Optional[str] = None) -> str:
    """按运行语言返回方法学结果分析输入模板 xlsx 文件名。"""
    return (
        METHODOLOGY_INPUT_TEMPLATE_EN
        if normalize_lang(output_language) == "en"
        else METHODOLOGY_INPUT_TEMPLATE_ZH
    )


def _score_name(name: str, *, output_language: Optional[str] = None) -> int:
    s = name.lower()
    lang = normalize_lang(output_language)
    score = 0
    if lang == "en":
        if s == METHODOLOGY_INPUT_TEMPLATE_EN.lower():
            score += 500
        for kw in (
            "methodology_results_analysis_input_template",
            "methodology_result_analysis_input_template",
            "methodology",
            "results",
            "analysis",
            "input",
            "template",
        ):
            if kw in s:
                score += 20
    else:
        if s == METHODOLOGY_INPUT_TEMPLATE_ZH.lower():
            score += 500
        if "方法学结果分析输入模板" in name:
            score += 200
        for kw in ("方法学", "结果", "分析", "输入", "模板"):
            if kw in name:
                score += 20
    if "template" in s:
        score += 8
    return score


def is_methodology_multicompound_template(path: Path | str) -> bool:
    return "multicompound" in Path(path).name.lower()


def is_methodology_multicompound_study_parameters_name(name: str) -> bool:
    return is_methodology_multicompound_template(name)


def methodology_multicompound_study_parameters_candidates(
    scheme_xlsx: Optional[Path] = None,
    *,
    data_dir: Optional[Path] = None,
) -> list[Path]:
    """多待测物方法学结果分析输入模板候选（methodology_data/data 下）。"""
    from ms_agent.paths import dir_methodology_result_analysis_in

    roots: list[Path] = []
    if data_dir is not None:
        roots.append(data_dir.expanduser().resolve())
    roots.append(dir_methodology_result_analysis_in().resolve())
    if scheme_xlsx is not None:
        pdir = Path(scheme_xlsx).expanduser().resolve().parent
        roots.extend([pdir.parent / "results", pdir / "results"])
    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        preferred = (root / METHODOLOGY_INPUT_TEMPLATE_MULTICOMPOUND).resolve()
        key = preferred.as_posix()
        if key not in seen and preferred.is_file():
            seen.add(key)
            out.append(preferred)
        for p in sorted(root.glob("*.xlsx")):
            if not is_methodology_multicompound_study_parameters_name(p.name):
                continue
            key = p.resolve().as_posix()
            if key not in seen:
                seen.add(key)
                out.append(p.resolve())
    return out


def pick_methodology_multicompound_study_parameters(
    candidates: list[Path],
) -> Optional[Path]:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0].resolve()
    canonical = METHODOLOGY_INPUT_TEMPLATE_MULTICOMPOUND.lower()
    for p in candidates:
        if p.name.lower() == canonical:
            return p.resolve()
    non_dup = [
        p
        for p in candidates
        if "副本" not in p.name and "copy" not in p.name.lower() and " - " not in p.name
    ]
    if len(non_dup) == 1:
        return non_dup[0].resolve()
    return None


def find_methodology_multicompound_input_template_xlsx(data_root: Path) -> Optional[Path]:
    root = data_root.expanduser().resolve()
    if not root.is_dir():
        return None
    preferred = root / METHODOLOGY_INPUT_TEMPLATE_MULTICOMPOUND
    if preferred.is_file():
        return preferred
    for p in root.glob("**/*.xlsx"):
        if is_methodology_multicompound_template(p):
            return p
    return None


def find_methodology_input_template_xlsx(
    data_root: Path,
    *,
    output_language: Optional[str] = None,
    prefer_multicompound: bool = False,
) -> Optional[Path]:
    """
    在「methodology_data/data」下查找方法学结果分析输入模板 xlsx。
    中文运行优先「方法学结果分析输入模板.xlsx」，英文运行优先
    ``methodology_results_analysis_input_template.xlsx``。
    """
    root = data_root.expanduser().resolve()
    if not root.is_dir():
        return None

    if prefer_multicompound:
        mc = find_methodology_multicompound_input_template_xlsx(root)
        if mc is not None:
            return mc

    preferred_name = methodology_input_template_filename(output_language)

    def _collect_xlsx() -> List[Path]:
        candidates: List[Path] = []
        candidates.extend([p for p in root.glob("*.xlsx") if p.is_file()])
        candidates.extend([p for p in root.glob("*.xls") if p.is_file()])
        if not candidates:
            candidates.extend([p for p in root.glob("**/*.xlsx") if p.is_file()])
            candidates.extend([p for p in root.glob("**/*.xls") if p.is_file()])
        return candidates

    for p in _collect_xlsx():
        if p.name == preferred_name:
            return p

    candidates = _collect_xlsx()
    if not candidates:
        return None

    scored = sorted(
        candidates,
        key=lambda p: (_score_name(p.name, output_language=output_language), -len(p.as_posix())),
        reverse=True,
    )
    best = scored[0]
    return best if _score_name(best.name, output_language=output_language) > 0 else None


def _pick_col(cols: List[str], aliases: List[str]) -> Optional[str]:
    low_map = {c.lower().strip(): c for c in cols}
    for a in aliases:
        key = a.lower().strip()
        if key in low_map:
            return low_map[key]
    # contains fallback
    for c in cols:
        cl = c.lower().strip()
        if any(a.lower().strip() in cl for a in aliases):
            return c
    return None


def read_methodology_input_template(path: Path) -> MethodologyInputTemplate:
    p = path.expanduser().resolve()
    xl = pd.ExcelFile(p)
    if not xl.sheet_names:
        raise ValueError(f"模板文件无工作表：{p.as_posix()}")
    sheet = xl.sheet_names[0]
    df = pd.read_excel(p, sheet_name=sheet)
    if df is None or df.empty:
        return MethodologyInputTemplate(path=p, sheet_name=sheet, rows=[], by_symbol={})

    cols = [str(c).strip() for c in df.columns]
    col_symbol = _pick_col(
        cols,
        [
            "参数符号",
            "parameter symbol",
            "parameter_symbol",
            "parameter",
            "symbol",
        ],
    )
    col_def = _pick_col(cols, ["定义", "definition", "desc"])
    col_example = _pick_col(
        cols,
        [
            "示例值",
            "样例值",
            "取值",
            "填写值",
            "示例内容",
            "value",
            "example",
            "example_value",
            "sample",
        ],
    )
    col_note = _pick_col(cols, ["备注", "note", "remark"])

    rows: List[Dict[str, str]] = []
    by_symbol: Dict[str, Dict[str, str]] = {}

    for _, row in df.iterrows():
        symbol = str(row.get(col_symbol, "") if col_symbol else "").strip()
        definition = str(row.get(col_def, "") if col_def else "").strip()
        example = str(row.get(col_example, "") if col_example else "").strip()
        note = str(row.get(col_note, "") if col_note else "").strip()
        if symbol.lower() == "nan":
            symbol = ""
        if definition.lower() == "nan":
            definition = ""
        if example.lower() == "nan":
            example = ""
        if note.lower() == "nan":
            note = ""
        if not any([symbol, definition, example, note]):
            continue
        rec = {
            "parameter_symbol": symbol,
            "definition": definition,
            "example_value": example,
            "note": note,
        }
        rows.append(rec)
        # 参数符号列可为空：此时用「定义」列文本作为查找键（与示例表「待测物母离子m/z」等一致）
        if symbol:
            by_symbol[symbol] = rec
        if definition:
            by_symbol[definition] = rec

    return MethodologyInputTemplate(path=p, sheet_name=sheet, rows=rows, by_symbol=by_symbol)
