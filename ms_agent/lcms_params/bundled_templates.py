"""Bundled Shimadzu / QTOF .dam templates shipped with ms_agent."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

LCMS_BUNDLED_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

DEFAULT_DAM_TEMPLATE = "LC-MSMS_quant_template.dam"
DEFAULT_QTOF_POS_TEMPLATE = "IDA_POS.dam"
DEFAULT_QTOF_NEG_TEMPLATE = "IDA_NEG.dam"

BUNDLED_DAM_TEMPLATE_NAMES = (
    DEFAULT_DAM_TEMPLATE,
    DEFAULT_QTOF_POS_TEMPLATE,
    DEFAULT_QTOF_NEG_TEMPLATE,
)


def bundled_lcms_dam_templates_dir() -> Path:
    return LCMS_BUNDLED_TEMPLATES_DIR.resolve()


def bundled_lcms_dam_template_path(name: str) -> Optional[Path]:
    p = (LCMS_BUNDLED_TEMPLATES_DIR / name).resolve()
    return p if p.is_file() else None


def resolve_lcms_dam_template_file(
    *,
    base_dir: Path,
    template_rel: str = "",
) -> Optional[Path]:
    """Resolve quant MRM .dam: explicit rel → bundled → user instrument_params/."""
    from ms_agent.paths import dir_lcms_params_data

    rel = str(template_rel or "").strip().replace("\\", "/")
    if rel:
        for cand in (
            (base_dir / rel).resolve(),
            Path(rel).expanduser().resolve(),
            (LCMS_BUNDLED_TEMPLATES_DIR / Path(rel).name).resolve(),
        ):
            if cand.is_file():
                return cand

    for name in (DEFAULT_DAM_TEMPLATE, "LC-MSMS_quant_template.DAM"):
        found = bundled_lcms_dam_template_path(name)
        if found is not None:
            return found

    data_dir = dir_lcms_params_data()
    if data_dir.is_dir():
        try:
            dams = sorted(data_dir.glob("*.dam"), key=lambda p: p.name.lower())
        except OSError:
            dams = []
        for p in dams:
            if p.is_file():
                return p.resolve()
    return None


def resolve_qtof_dam_template_files(
    *,
    base_dir: Path,
    template_rel: str = "",
) -> tuple[Optional[Path], Optional[Path]]:
    """Resolve QTOF IDA pos/neg templates: explicit rel → bundled → instrument_params/."""
    from ms_agent.paths import dir_lcms_params_data

    pos = bundled_lcms_dam_template_path(DEFAULT_QTOF_POS_TEMPLATE)
    neg = bundled_lcms_dam_template_path(DEFAULT_QTOF_NEG_TEMPLATE)

    rel = str(template_rel or "").strip().replace("\\", "/")
    if rel:
        for candidate in ((base_dir / rel).resolve(), Path(rel).expanduser().resolve()):
            if not candidate.is_file():
                continue
            low = candidate.name.lower()
            if "neg" in low:
                neg = candidate
            elif "pos" in low:
                pos = candidate
            else:
                pos = candidate
                neg = candidate

    data_dir = dir_lcms_params_data()
    if data_dir.is_dir():
        if pos is None:
            p = (data_dir / DEFAULT_QTOF_POS_TEMPLATE).resolve()
            if p.is_file():
                pos = p
        if neg is None:
            p = (data_dir / DEFAULT_QTOF_NEG_TEMPLATE).resolve()
            if p.is_file():
                neg = p

    return pos, neg


def bundled_dam_template_candidates_rel(base_dir: Path) -> list[str]:
    """Bundled .dam templates as paths relative to project root (for LLM inventory)."""
    root = base_dir.resolve()
    out: list[str] = []
    seen: set[str] = set()
    for name in BUNDLED_DAM_TEMPLATE_NAMES:
        p = bundled_lcms_dam_template_path(name)
        if p is None:
            continue
        try:
            rel = p.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = p.as_posix()
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out
