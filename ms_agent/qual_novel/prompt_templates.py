"""Domain expert prompt frameworks for qual_novel annotation."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ms_agent.paths import dir_qual_novel_data

BILE_ACID_OUTPUT_COLUMNS = [
    "ID",
    "precursor m/z",
    "ion mode/adduct",
    "neutral mass",
    "candidate formula",
    "ppm error",
    "MS2 key evidence",
    "inferred structural class",
    "candidate name(s)",
    "confidence level",
    "explanation",
]

METABOLITE_OUTPUT_COLUMNS = [
    "ID",
    "precursor m/z",
    "ion mode/adduct",
    "neutral mass",
    "candidate formula",
    "ppm error",
    "putative parent compound",
    "proposed biotransformation",
    "MS2 key evidence",
    "sample distribution evidence",
    "inferred structural class",
    "candidate name(s)",
    "confidence level",
    "explanation",
]

_DOMAIN_TEMPLATE_FILES = {
    "bile_acid": ("胆汁酸", "prompt.log.txt"),
    "metabolite": ("混标体内代谢产物", "prompt.log.txt"),
}

_BILE_ACID_FALLBACK = """你是一名胆汁酸类化合物 LC-MS/MS 注释专家。请根据未知质谱数据，对每个未知峰进行系统注释推理。
已知前提：未知物大概率属于胆汁酸或其衍生物；综合 MS1、离子模式、加合离子、MS2、RT 推理；无法区分异构体时写「候选异构体组」。
按六步分析：MS1 中性质量 → 分子式枚举 → MS2 诊断碎片 → 候选名称 → 证据评分 → 置信等级（Level 1–5）。
输出表格列：ID | precursor m/z | ion mode/adduct | neutral mass | candidate formula | ppm error | MS2 key evidence | inferred structural class | candidate name(s) | confidence level | explanation
"""

_METABOLITE_FALLBACK = """你是一名植物来源小分子体内代谢物 LC-MS/MS 注释专家。根据血浆/尿液/粪便未知图谱注释代谢物。
综合 MS1、离子模式、MS2、RT、Plasma/Urine/Fece 分布推理；优先判断与给药原型及 I/II 相代谢的关系。
输出表格列：ID | precursor m/z | ion mode/adduct | neutral mass | candidate formula | ppm error | putative parent compound | proposed biotransformation | MS2 key evidence | sample distribution evidence | inferred structural class | candidate name(s) | confidence level | explanation
"""


def output_columns_for_domain(domain: str) -> list[str]:
    d = str(domain or "auto").strip().lower()
    if d == "metabolite":
        return list(METABOLITE_OUTPUT_COLUMNS)
    return list(BILE_ACID_OUTPUT_COLUMNS)


def load_reference_prompt(domain: str) -> str:
    """Load prompt.log.txt from qual_data/novel_compounds/ if present."""
    d = str(domain or "auto").strip().lower()
    if d not in _DOMAIN_TEMPLATE_FILES:
        d = "bile_acid"
    subdir, fname = _DOMAIN_TEMPLATE_FILES[d]
    candidates = [
        dir_qual_novel_data() / subdir / fname,
    ]
    for path in candidates:
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        except OSError:
            continue
    return _METABOLITE_FALLBACK if d == "metabolite" else _BILE_ACID_FALLBACK


def resolve_domain(domain: str, *, user_prompt: str = "", input_path: str = "") -> str:
    d = str(domain or "auto").strip().lower()
    if d in {"bile_acid", "metabolite"}:
        return d
    from ms_agent.qual_novel.mass_calc import infer_domain_from_path, infer_domain_from_text

    by_text = infer_domain_from_text(user_prompt)
    if by_text != "auto":
        return by_text
    by_path = infer_domain_from_path(input_path)
    if by_path != "auto":
        return by_path
    return "bile_acid"
