"""SCIEX Analyst sequence CSV column aliases and normalization."""

from __future__ import annotations

from typing import Dict, List

DISPLAY_FIELDS = [
    "No.",
    "Sample Name",
    "Rack Code",
    "Rack Position",
    "Plate Code",
    "Plate Position",
    "Vial Position",
    "Acquisition Method",
    "Data File",
    "Inj.Volume (ul)",
]

SEQUENCE_FIELD_ALIASES: Dict[str, List[str]] = {
    "No.": ["no.", "no", "序号", "编号", "#", "number"],
    "Sample Name": ["sample name", "样品名称", "样品名", "sample"],
    "Rack Code": ["rack code", "样品盘代码", "架位代码", "rack"],
    "Rack Position": ["rack position", "样品盘位置", "架位", "rack pos"],
    "Plate Code": ["plate code", "孔板代码", "plate"],
    "Plate Position": ["plate position", "孔板位置", "plate pos"],
    "Vial Position": ["vial position", "瓶位", "vial", "样品瓶位置"],
    "Acquisition Method": ["acquisition method", "采集方法", "method", "方法文件"],
    "Data File": ["data file", "数据文件", "wiff", "数据文件名"],
    "Inj.Volume (ul)": [
        "inj.volume (ul)",
        "inj volume (ul)",
        "injection volume (ul)",
        "injection_volume",
        "进样体积",
        "进样量",
        "inj. volume",
    ],
}


def normalize_sequence_row(row: Dict[str, str]) -> Dict[str, str]:
    """Map localized CSV headers to canonical Analyst DISPLAY_FIELDS keys."""
    if not row:
        return {}
    alias_to_canonical: Dict[str, str] = {}
    for canonical, aliases in SEQUENCE_FIELD_ALIASES.items():
        alias_to_canonical[canonical.lower()] = canonical
        for alias in aliases:
            alias_to_canonical[alias.lower()] = canonical

    out: Dict[str, str] = {}
    for key, value in row.items():
        raw_key = str(key or "").strip()
        if not raw_key:
            continue
        canonical = alias_to_canonical.get(raw_key.lower(), raw_key)
        text = str(value or "").strip()
        if text or canonical not in out:
            out[canonical] = text
    return out
