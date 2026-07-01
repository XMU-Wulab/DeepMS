"""Parse unknown-compound peak tables from xlsx / csv / tsv."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

PEAK_TABLE_SUFFIXES = {".xlsx", ".xlsm", ".csv", ".tsv", ".txt"}

from ms_agent.qual_novel.mass_calc import default_adduct_for_mode, format_ion_mode_adduct, neutral_mass


@dataclass
class PeakRecord:
    peak_id: int
    rt: Optional[float]
    ms1_mz: float
    mode: str
    ms2: str
    adduct: str = ""
    neutral_mass: Optional[float] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_annotation_text(self) -> str:
        ad = self.adduct or default_adduct_for_mode(self.mode)
        nm = self.neutral_mass if self.neutral_mass is not None else neutral_mass(self.ms1_mz, ad)
        lines = [
            f"ID: {self.peak_id}",
            f"RT: {self.rt if self.rt is not None else 'NA'}",
            f"precursor m/z: {self.ms1_mz}",
            f"ion mode/adduct: {format_ion_mode_adduct(self.mode, ad)}",
        ]
        if nm is not None:
            lines.append(f"neutral mass (precomputed): {nm:.5f}")
        for key, val in self.extra.items():
            if val is not None and str(val).strip():
                lines.append(f"{key}: {val}")
        ms2_short = str(self.ms2 or "").strip()
        if len(ms2_short) > 1200:
            ms2_short = ms2_short[:1200] + " …(truncated)"
        lines.append(f"MS2: {ms2_short}")
        return "\n".join(lines)


_COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "id": ("id", "no", "no.", "编号", "峰编号", "peak id", "peak_id"),
    "rt": ("rt", "retention", "保留时间", "retention time"),
    "ms1": ("ms1mz", "ms1 mz", "ms1_mz", "precursor", "precursor m/z", "ms1mz(+)", "ms1mz(-)"),
    "mode": ("mode", "ion mode", "polarity", "离子模式"),
    "ms2": ("ms2", "ms/ms", "ms2(+)", "ms2(-)", "碎片"),
}


def _norm_col(name: str) -> str:
    return re.sub(r"[\s_./()-]+", "", str(name or "").strip().lower())


def _match_column(columns: List[str], field_key: str) -> Optional[str]:
    aliases = {_norm_col(a) for a in _COLUMN_ALIASES[field_key]}
    for col in columns:
        if _norm_col(col) in aliases:
            return col
    for col in columns:
        nc = _norm_col(col)
        for alias in aliases:
            if alias and alias in nc:
                return col
    return None


def _parse_float(val: Any) -> Optional[float]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        s = str(val).strip()
        if not s:
            return None
        m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _cell_str(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return str(val).strip()


def _detect_schema(columns: List[str]) -> str:
    norm = {_norm_col(c) for c in columns}
    has_pos_neg_ms1 = any("ms1mz+" in c or "ms1mz(+)" in c.replace(" ", "") for c in norm) or any(
        "ms1mz-" in c for c in norm
    )
    has_plasma = any("plasma" in c for c in norm)
    if has_pos_neg_ms1 or has_plasma:
        return "metabolite"
    return "simple"


def _mode_from_value(val: Any, default: str = "Negative") -> str:
    s = _cell_str(val).lower()
    if not s:
        return default
    if "pos" in s or "正" in s or s == "+":
        return "Positive"
    if "neg" in s or "负" in s or s == "-":
        return "Negative"
    return default


def _read_peak_table_df(path: Path, *, sheet_name: Optional[str] = None) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    suffix = path.suffix.lower()
    load_meta: Dict[str, Any] = {"format": suffix.lstrip(".") or "unknown"}
    if suffix in {".xlsx", ".xlsm"}:
        xl = pd.ExcelFile(path)
        sheet = sheet_name or (xl.sheet_names[0] if xl.sheet_names else "Sheet1")
        df = pd.read_excel(path, sheet_name=sheet)
        load_meta["sheet"] = sheet
        return df, load_meta
    if suffix in {".csv", ".tsv", ".txt"}:
        sep = "\t" if suffix == ".tsv" else None
        last_err: Optional[Exception] = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb2312"):
            try:
                df = pd.read_csv(
                    path,
                    encoding=enc,
                    sep=sep,
                    engine="python" if sep is None else "c",
                )
                load_meta["encoding"] = enc
                return df, load_meta
            except UnicodeDecodeError as exc:
                last_err = exc
                continue
            except Exception as exc:
                last_err = exc
                break
        if last_err is not None:
            raise last_err
        df = pd.read_csv(path, encoding="utf-8-sig", sep=sep, engine="python")
        load_meta["encoding"] = "utf-8-sig"
        return df, load_meta
    raise ValueError(f"不支持的峰表格式：{suffix}（支持 {', '.join(sorted(PEAK_TABLE_SUFFIXES))}）")


def parse_peak_table(path: Path | str, *, sheet_name: Optional[str] = None) -> Tuple[List[PeakRecord], str, Dict[str, Any]]:
    """
    Parse peak table (xlsx / csv / tsv) into PeakRecord list.

    Returns (peaks, schema, meta).
    """
    table_path = Path(path).expanduser().resolve()
    if not table_path.is_file():
        raise FileNotFoundError(f"未找到输入峰表：{table_path}")
    if table_path.suffix.lower() not in PEAK_TABLE_SUFFIXES:
        raise ValueError(
            f"不支持的文件类型：{table_path.suffix}（支持 {', '.join(sorted(PEAK_TABLE_SUFFIXES))}）"
        )

    df, load_meta = _read_peak_table_df(table_path, sheet_name=sheet_name)
    if df.empty:
        raise ValueError(f"峰表为空：{table_path}")

    columns = [str(c) for c in df.columns]
    schema = _detect_schema(columns)
    meta = {
        **load_meta,
        "schema": schema,
        "source": table_path.as_posix(),
        "row_count": len(df),
    }

    if schema == "metabolite":
        peaks = _parse_metabolite_sheet(df, columns)
    else:
        peaks = _parse_simple_sheet(df, columns)

    if not peaks:
        raise ValueError(f"未能从峰表解析到有效峰记录：{table_path}")

    return peaks, schema, meta


def _parse_simple_sheet(df: pd.DataFrame, columns: List[str]) -> List[PeakRecord]:
    col_id = _match_column(columns, "id")
    col_rt = _match_column(columns, "rt")
    col_ms1 = _match_column(columns, "ms1")
    col_mode = _match_column(columns, "mode")
    col_ms2 = _match_column(columns, "ms2")

    if col_ms1 is None:
        raise ValueError("峰表缺少 MS1/precursor m/z 列（期望 MS1mz、precursor m/z 等）")

    peaks: List[PeakRecord] = []
    for idx, row in df.iterrows():
        ms1 = _parse_float(row.get(col_ms1))
        if ms1 is None:
            continue
        if col_id:
            pid_raw = row.get(col_id)
            try:
                peak_id = int(float(pid_raw)) if pid_raw is not None and str(pid_raw).strip() else idx + 1
            except (TypeError, ValueError):
                peak_id = idx + 1
        else:
            peak_id = idx + 1
        mode = _mode_from_value(row.get(col_mode) if col_mode else None)
        adduct = default_adduct_for_mode(mode)
        rt = _parse_float(row.get(col_rt)) if col_rt else None
        ms2 = _cell_str(row.get(col_ms2)) if col_ms2 else ""
        peaks.append(
            PeakRecord(
                peak_id=peak_id,
                rt=rt,
                ms1_mz=ms1,
                mode=mode,
                ms2=ms2,
                adduct=adduct,
                neutral_mass=neutral_mass(ms1, adduct),
            )
        )
    return peaks


def _find_mode_columns(columns: List[str], prefix: str) -> Dict[str, Optional[str]]:
    """Find metabolite-format columns for + or - mode."""
    norm_map = {c: _norm_col(c) for c in columns}
    out: Dict[str, Optional[str]] = {
        "ms1": None,
        "ms2": None,
        "plasma": None,
        "urine": None,
        "fece": None,
    }
    for col, nc in norm_map.items():
        tag = "+" if prefix == "pos" else "-"
        if "ms1mz" in nc and tag in nc:
            out["ms1"] = col
        elif "ms2" in nc and tag in nc:
            out["ms2"] = col
        elif "plasma" in nc and tag in nc:
            out["plasma"] = col
        elif "urine" in nc and tag in nc:
            out["urine"] = col
        elif ("fece" in nc or "feces" in nc or "faeces" in nc) and tag in nc:
            out["fece"] = col
    return out


def _parse_metabolite_sheet(df: pd.DataFrame, columns: List[str]) -> List[PeakRecord]:
    col_id = _match_column(columns, "id")
    col_rt = _match_column(columns, "rt")
    pos_cols = _find_mode_columns(columns, "pos")
    neg_cols = _find_mode_columns(columns, "neg")

    peaks: List[PeakRecord] = []
    for idx, row in df.iterrows():
        if col_id:
            pid_raw = row.get(col_id)
            try:
                peak_id = int(float(pid_raw)) if pid_raw is not None and str(pid_raw).strip() else idx + 1
            except (TypeError, ValueError):
                peak_id = idx + 1
        else:
            peak_id = idx + 1
        rt = _parse_float(row.get(col_rt)) if col_rt else None

        for mode_label, cols, mode_name in (
            ("+", pos_cols, "Positive"),
            ("-", neg_cols, "Negative"),
        ):
            ms1_col = cols.get("ms1")
            if not ms1_col:
                continue
            ms1 = _parse_float(row.get(ms1_col))
            if ms1 is None:
                continue
            adduct = default_adduct_for_mode(mode_name)
            extra: Dict[str, Any] = {}
            for key in ("plasma", "urine", "fece"):
                c = cols.get(key)
                if c:
                    extra[key.capitalize()] = _cell_str(row.get(c))
            ms2_col = cols.get("ms2")
            ms2 = _cell_str(row.get(ms2_col)) if ms2_col else ""
            peaks.append(
                PeakRecord(
                    peak_id=peak_id if mode_label == "-" else peak_id,
                    rt=rt,
                    ms1_mz=ms1,
                    mode=mode_name,
                    ms2=ms2,
                    adduct=adduct,
                    neutral_mass=neutral_mass(ms1, adduct),
                    extra=extra,
                )
            )
    return peaks
