from __future__ import annotations

from pathlib import Path
from typing import Optional

from ms_agent.methodology.scheme_locale import (
    METHODOLOGY_PLAN_GENERATE_SCRIPT,
    METHODOLOGY_RESULT_ANALYSIS_SCRIPT,
)
from ms_agent.paths import (
    dir_methodology_data,
    dir_methodology_plan_dir,
    dir_quant_data,
    dir_quant_isr_data,
    dir_quant_pk_data,
    project_root,
)
from ms_agent.utils.i18n import normalize_lang, t


def _exists_line(label: str, p: Path, lang: str) -> str:
    if p.is_file():
        status = t(lang, "存在", "present")
    else:
        status = t(lang, "未找到", "not found")
    sep = t(lang, "：", ": ")
    return f"{label}{sep}{p.as_posix()}（{status}）"


def methodology_brief_text(*, base_dir: Optional[Path] = None, output_language: str = "zh") -> str:
    """
    供 `ms_agent methodology` 子命令打印的纯文本说明。
    """
    lang = normalize_lang(output_language)
    root = base_dir or project_root()
    meth = dir_methodology_data()
    quant = dir_quant_data()
    lines = [
        t(lang, f"项目根：{root.as_posix()}", f"Project root: {root.as_posix()}"),
        t(
            lang,
            f"methodology_data：{meth.as_posix()}（存在：{meth.is_dir()}）",
            f"Methodology data: {meth.as_posix()} (exists: {meth.is_dir()})",
        ),
        t(
            lang,
            f"quant_data：{quant.as_posix()}（存在：{quant.is_dir()}）",
            f"Quant data: {quant.as_posix()} (exists: {quant.is_dir()})",
        ),
        t(
            lang,
            f"药代数据（pk_analyze 输入根）：{dir_quant_pk_data().as_posix()}（存在：{dir_quant_pk_data().is_dir()}）",
            f"PK data (pk_analyze input root): {dir_quant_pk_data().as_posix()} (exists: {dir_quant_pk_data().is_dir()})",
        ),
        t(
            lang,
            f"ISR 数据（isr_plan_generate / quant_isr）：{dir_quant_isr_data().as_posix()}（存在：{dir_quant_isr_data().is_dir()}）",
            f"ISR data: {dir_quant_isr_data().as_posix()} (exists: {dir_quant_isr_data().is_dir()})",
        ),
        "",
        _exists_line(
            t(
                lang,
                "methodology_injection_result_analysis.py",
                "methodology_injection_result_analysis.py",
            ),
            (Path(__file__).resolve().parent / METHODOLOGY_RESULT_ANALYSIS_SCRIPT).resolve(),
            lang,
        ),
        _exists_line(
            t(
                lang,
                f"ms_agent/methodology/{METHODOLOGY_PLAN_GENERATE_SCRIPT}（生成上样方案）",
                f"ms_agent/methodology/{METHODOLOGY_PLAN_GENERATE_SCRIPT} (generate injection scheme)",
            ),
            (Path(__file__).resolve().parent / METHODOLOGY_PLAN_GENERATE_SCRIPT).resolve(),
            lang,
        ),
        _exists_line(
            t(
                lang,
                "PK上样方案.py（药代 PKBatch 表，独立于方法学 batch 脚本）",
                "PK上样方案.py (PK PKBatch sheet, separate from methodology batch)",
            ),
            (Path(__file__).resolve().parent.parent / "quant" / "PK上样方案.py").resolve(),
            lang,
        ),
        _exists_line(
            t(
                lang,
                "ISR上样方案.py（ISR 进样表；模板 ISR分析输出Btach模板.xlsx）",
                "ISR上样方案.py (ISR injection table; template ISR分析输出Btach模板.xlsx)",
            ),
            (Path(__file__).resolve().parent.parent / "quant" / "ISR上样方案.py").resolve(),
            lang,
        ),
        t(lang, f"上样方案目录：{dir_methodology_plan_dir().as_posix()}", f"Scheme directory: {dir_methodology_plan_dir().as_posix()}"),
        "",
        t(lang, "建议工作流：", "Suggested workflow:"),
        t(
            lang,
            "  1）批输出模板已固定在 ms_agent/methodology/方法学分析输出Btach模板.xlsx；在「methodology_data/scheme」放入参数输入 .xlsx（文件名自定）；",
            "  1) Batch template: ms_agent/methodology/方法学分析输出Btach模板.xlsx; place parameter input .xlsx under methodology scheme dir;",
        ),
        t(
            lang,
            "  2）plan_generate：常规划样→「input_data/methodology_data/scheme/」；药代 PK→「input_data/quant_data/pk/scheme/」；ISR 进样表→「input_data/quant_data/isr/scheme/」；",
            "  2) plan_generate: methodology → input_data/methodology_data/scheme/; PK → input_data/quant_data/pk/scheme/; ISR → input_data/quant_data/isr/scheme/;",
        ),
        t(
            lang,
            "  3）plan_analyze：在「methodology_data/data」准备 BatchN；「--out」/methodology/development/ 下生成 BatchN_result 并自动跑 methodology_injection_result_analysis.py；report 同目录。",
            "  3) plan_analyze: BatchN under methodology results; --out/methodology/development/ for R + methodology_injection_result_analysis.py; report in same tree.",
        ),
    ]
    return "\n".join(lines) + "\n"
