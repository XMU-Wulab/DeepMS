"""Neutral mass helpers for qual_novel peak annotation."""

from __future__ import annotations

from typing import Optional, Tuple

PROTON_MASS = 1.007276
SODIUM_MASS = 22.989218
AMMONIUM_MASS = 18.033823
FORMATE_MASS = 44.997655
CHLORIDE_MASS = 34.969402

ADDUCT_OFFSETS = {
    "[M-H]-": PROTON_MASS,
    "[M+H]+": -PROTON_MASS,
    "[M+Na]+": -SODIUM_MASS,
    "[M+NH4]+": -AMMONIUM_MASS,
    "[M+HCOO]-": -FORMATE_MASS,
    "[M+FA-H]-": -FORMATE_MASS,
    "[M+Cl]-": -CHLORIDE_MASS,
}


def default_adduct_for_mode(mode: str) -> str:
    m = str(mode or "").strip().lower()
    if "pos" in m or "+" in m or "正" in m:
        return "[M+H]+"
    return "[M-H]-"


def neutral_mass(precursor_mz: float, adduct: str) -> Optional[float]:
    try:
        mz = float(precursor_mz)
    except (TypeError, ValueError):
        return None
    key = str(adduct or "").strip()
    if key not in ADDUCT_OFFSETS:
        key = default_adduct_for_mode("negative" if "+" not in key else "positive")
    return mz + ADDUCT_OFFSETS[key]


def format_ion_mode_adduct(mode: str, adduct: Optional[str] = None) -> str:
    ad = str(adduct or default_adduct_for_mode(mode)).strip()
    m = str(mode or "").strip()
    if not m:
        m = "Negative" if ad.endswith("-") else "Positive"
    return f"{m} / {ad}"


def mass_hint_line(
    *,
    peak_id: int,
    precursor_mz: float,
    mode: str,
    adduct: Optional[str] = None,
) -> str:
    ad = str(adduct or default_adduct_for_mode(mode)).strip()
    nm = neutral_mass(precursor_mz, ad)
    if nm is None:
        return f"ID {peak_id}: precursor m/z={precursor_mz}, mode={mode}"
    return (
        f"ID {peak_id}: precursor m/z={precursor_mz}, "
        f"{format_ion_mode_adduct(mode, ad)}, neutral mass≈{nm:.5f} (code precomputed)"
    )


def infer_domain_from_text(text: str) -> str:
    t = str(text or "")
    if re_search_any(t, [r"胆汁酸", r"bile\s*acid", r"\bBA\b", r"cholic", r"chenodeoxycholic"]):
        return "bile_acid"
    if re_search_any(
        t,
        [
            r"代谢",
            r"metabolite",
            r"体内",
            r"plasma",
            r"urine",
            r"feces",
            r"fece",
            r"原型",
            r"biotransform",
        ],
    ):
        return "metabolite"
    return "auto"


def re_search_any(text: str, patterns: list[str]) -> bool:
    import re

    for pat in patterns:
        if re.search(pat, text, flags=re.I):
            return True
    return False


def infer_domain_from_path(path: str) -> str:
    p = str(path or "").replace("\\", "/").lower()
    if "胆汁酸" in p or "bile" in p:
        return "bile_acid"
    if "代谢" in p or "metabolite" in p:
        return "metabolite"
    return "auto"
