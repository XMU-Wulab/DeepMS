from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

from ms_agent.llm.planner import PlanDecision, _resolve_output_language


def normalize_lang(lang: Optional[str]) -> str:
    s = str(lang or "zh").strip().lower()
    return "en" if s == "en" else "zh"


INJECTION_SCHEME_OUTPUT_BASENAME_ZH = "上样方案输出.xlsx"
INJECTION_SCHEME_INPUT_BASENAME_EN = "injection_scheme_input.xlsx"
INJECTION_SCHEME_INPUT_MULTICOMPOUND_BASENAME = (
    "injection_scheme_input_multicompound.xlsx"
)
INJECTION_SCHEME_OUTPUT_BASENAME_EN = INJECTION_SCHEME_INPUT_BASENAME_EN
INJECTION_SCHEME_OUTPUT_BASENAMES = frozenset(
    {
        INJECTION_SCHEME_OUTPUT_BASENAME_ZH,
        INJECTION_SCHEME_INPUT_BASENAME_EN,
        INJECTION_SCHEME_INPUT_MULTICOMPOUND_BASENAME,
    }
)


def injection_scheme_output_basename(lang: Optional[str] = None) -> str:
    """进样/上样方案成品 xlsx 文件名（随 ``output_language``，单待测物）。"""
    return (
        INJECTION_SCHEME_INPUT_BASENAME_EN
        if normalize_lang(lang) == "en"
        else INJECTION_SCHEME_OUTPUT_BASENAME_ZH
    )


def injection_scheme_input_basename(
    lang: Optional[str] = None,
    *,
    multicompound: bool = False,
) -> str:
    """进样/上样方案成品 xlsx 文件名；多待测物英文固定为 ``injection_scheme_input_multicompound.xlsx``。"""
    if multicompound:
        return INJECTION_SCHEME_INPUT_MULTICOMPOUND_BASENAME
    return injection_scheme_output_basename(lang)


def t(lang: Optional[str], zh: str, en: str) -> str:
    return en if normalize_lang(lang) == "en" else zh


def resolve_run_language(
    *,
    explicit: Optional[str] = None,
    plan_result: Optional[PlanDecision] = None,
    plan_text: Optional[str] = None,
) -> str:
    """运行输出语言：CLI/环境变量 explicit 最高；否则按 plan 文本 + LLM JSON 经 _resolve_output_language  reconciled。"""
    if explicit:
        return normalize_lang(explicit)
    prompt = str(plan_text or "").strip()
    if plan_result is not None:
        return normalize_lang(
            _resolve_output_language(prompt, getattr(plan_result, "output_language", None))
        )
    if prompt:
        return normalize_lang(_resolve_output_language(prompt, None))
    env = os.environ.get("MS_AGENT_OUTPUT_LANGUAGE", "").strip()
    if env:
        return normalize_lang(env)
    return "zh"


def resolve_cli_language(
    *,
    explicit: Optional[str] = None,
    plan_text: Optional[str] = None,
) -> str:
    """CLI / argparse 文案语言：显式参数 > 计划文本 > 环境变量 > 默认中文。"""
    return resolve_run_language(explicit=explicit, plan_text=plan_text)


def default_report_title(lang: Optional[str] = None) -> str:
    return t(lang, "MS Agent 报告", "MS Agent Report")


def build_cli_argparse_texts(lang: Optional[str]) -> Dict[str, str]:
    """argparse description / help 双语文案。"""
    L = lambda zh, en: t(lang, zh, en)
    return {
        "description": L(
            "MS Agent：定性（mzML / R 鉴定链）、方法学（与「quant_data」脚本衔接说明）、"
            "定量（MRM 批次峰提取等）、液质仪器方法参数（.dam）。"
            "子命令：run、quant-mrm-extract、methodology、lcms-params、qual-novel。",
            "MS Agent: qualitative (mzML / R ID chain), methodology validation, "
            "quantitative MRM batch extraction, LCMS .dam parameter generation, and qual_novel annotation. "
            "Subcommands: run, quant-mrm-extract, methodology, lcms-params, qual-novel.",
        ),
        "run_help": L("运行分析并生成报告", "Run analysis and generate report"),
        "run_out_help": L(
            "输出目录根路径（默认 out）。定性：out/qual/POS|NEG/report.html；legacy quant：out/quant/report.html；"
            "quant_pk/isr/cal：out/quant/{pk,isr,cal}/results/*_analyze_report.html；"
            "方法学 plan_generate：input_data/methodology_data/scheme/；"
            "药代 pk_plan_generate：input_data/quant_data/pk/scheme/；"
            "ISR isr_plan_generate：input_data/quant_data/isr/scheme/；"
            "lcms_params：out/LCMS_Parameters/；qual_novel：out/qual_denova/；"
            "plan_analyze：out/methodology/development/methodology_report.html。",
            "Output root (default: out). qual: out/qual/POS|NEG/report.html; legacy quant: out/quant/report.html; "
            "quant_pk/isr/cal: out/quant/{pk,isr,cal}/results/*_analyze_report.html; "
            "methodology plan_generate: input_data/methodology_data/scheme/; "
            "pk_plan_generate: input_data/quant_data/pk/scheme/; "
            "isr_plan_generate: input_data/quant_data/isr/scheme/; "
            "lcms_params: out/LCMS_Parameters/; qual_novel: out/qual_denova/; "
            "plan_analyze: out/methodology/development/methodology_report.html.",
        ),
        "run_mode_help": L(
            "离子模式：auto（默认）/ POS / NEG。"
            "auto：若输入同时包含 POS/NEG 文件名特征，将依次运行两种模式，并在 out/qual/combined_result 输出合并结果；"
            "否则按文件名推断单一模式。",
            "Ion mode: auto (default) / POS / NEG. "
            "auto: run both modes when POS/NEG filename hints exist and merge under out/qual/combined_result; "
            "otherwise infer a single mode from filenames.",
        ),
        "run_config_help": L("YAML 配置（可选）", "YAML config (optional)"),
        "run_title_help": L("报告标题", "Report title"),
        "run_r_quant_help": L(
            "用 R 完成定量分析的脚本路径（可选，需可被 Rscript 执行）",
            "R script for quant analysis (optional, must be runnable by Rscript)",
        ),
        "run_r_qual_help": L(
            "用 R 完成定性汇总/分析的脚本路径（可选，需可被 Rscript 执行）",
            "R script for qualitative summary/analysis (optional)",
        ),
        "run_r_qual_extract_help": L("定性：峰提取脚本路径（可选）", "Qual: peak extraction R script (optional)"),
        "run_r_qual_bg_help": L("定性：背景扣除脚本路径（可选）", "Qual: background subtraction R script (optional)"),
        "run_r_qual_analysis_help": L(
            "定性：最终分析/注释脚本路径（可选，默认 fallback 为 --r-qual-script）",
            "Qual: final analysis/annotation R script (optional; falls back to --r-qual-script)",
        ),
        "run_rscript_help": L(
            "Rscript 可执行文件路径（可选，默认从 config 或环境变量解析）",
            "Rscript executable (optional; from config or env)",
        ),
        "run_llm_model_help": L("LLM 模型名（OpenAI-compatible）", "LLM model name (OpenAI-compatible)"),
        "run_llm_base_url_help": L(
            "LLM Base URL，例如 https://api.openai.com 或你的代理/内网网关",
            "LLM base URL, e.g. https://api.openai.com or your proxy",
        ),
        "run_llm_api_key_env_help": L(
            "API Key 的环境变量名（默认 MS_AGENT_LLM_API_KEY）",
            "Environment variable for API key (default MS_AGENT_LLM_API_KEY)",
        ),
        "run_llm_plan_help": L(
            "LLM 计划文本（与 --llm-plan-file / --llm-plan-stdin 三选一，必填其一；需 API Key）",
            "LLM plan text (one of --llm-plan / --llm-plan-file / --llm-plan-stdin; API key required)",
        ),
        "run_category_help": L(
            "额外分析：指定 7 大类别之一（用于按 NPClassifier_pathway 提取 RT/MZ 并绘制该类别 EIC 图）。",
            "Extra analysis: one of 7 NPClassifier categories for category EIC plots.",
        ),
        "run_llm_category_help": L(
            "额外分析：给 LLM 一段指令，让它从 7 大类别中选择一个用于绘制 EIC（例如：'我想看生物碱'）。",
            "Extra analysis: natural-language prompt for LLM to pick a category for EIC.",
        ),
        "run_llm_category_file_help": L(
            "额外分析：从文件读取 LLM 类别指令文本（适合长提示/多行）",
            "Extra analysis: read LLM category prompt from file",
        ),
        "run_llm_plan_file_help": L(
            "从文件读取 LLM 计划（与 --llm-plan / --llm-plan-stdin 三选一，必填其一）",
            "Read LLM plan from file (one of plan input sources)",
        ),
        "run_llm_plan_stdin_help": L(
            "从标准输入读取 LLM 计划（与上面二选一，必填其一）",
            "Read LLM plan from stdin",
        ),
        "run_plan_r_quant_dir_help": L(
            "供 LLM 选择的定量 R 脚本目录（可选，默认 ms_agent/r_scripts）",
            "R quant script directory for LLM (default ms_agent/r_scripts)",
        ),
        "run_plan_r_qual_dir_help": L(
            "供 LLM 选择的定性 R 脚本目录（可选，默认 ms_agent/r_scripts）",
            "R qual script directory for LLM (default ms_agent/r_scripts)",
        ),
        "run_qual_db_dir_help": L(
            "定性分析使用的数据库目录（传给 qual_analysis.R 的 --db-dir）",
            "Database directory for qual analysis (qual_analysis.R --db-dir)",
        ),
        "run_output_language_help": L(
            "强制报告与终端备注语言（可选）。未指定时由 LLM 计划结合 plan 正文推断："
            "plan 中明确要求中/英则遵命；否则与 plan 输入语言一致。亦可用 MS_AGENT_OUTPUT_LANGUAGE。",
            "Force report/note language (optional). If omitted, inferred from plan text via LLM plan "
            "(explicit zh/en in plan, else match plan input language). MS_AGENT_OUTPUT_LANGUAGE also applies.",
        ),
        "cal_help": L(
            "?????CalBatch ????????????",
            "Calibration quant: CalBatch peak picking, calibration curve fitting, and unknown back-calculation",
        ),
        "cal_out_help": L("???????? out/quant/cal?", "Output root (default: out/quant/cal)"),
        "cal_data_root_help": L("CalBatch mzML ??", "CalBatch mzML directory"),
        "cal_scheme_help": L("???? xlsx", "Injection scheme xlsx"),
        "cal_params_help": L("Cal_parameters.xlsx", "Cal_parameters.xlsx"),
        "qm_help": L(
            "定量：对 data-root 下各 BatchN 目录运行 MRM 峰提取（调用 ms_agent/r_scripts/quan_extract.R）",
            "Quant: MRM peak extraction per BatchN under data-root (quan_extract.R)",
        ),
        "qm_data_root_help": L(
            "数据根目录（其下须有 Batch1、Batch2… 且各目录内含 .mzML）。与 LLM 计划二选一；若同时指定，优先使用本参数。",
            "Data root with Batch1/Batch2… each containing .mzML. Or use LLM plan; --data-root wins if both set.",
        ),
        "qm_quant_parent_help": L(
            "LLM 模式：在此父目录下扫描 data_root 候选（默认：<项目根>/quant_data，见 MS_AGENT_PROJECT_ROOT）。",
            "LLM mode: scan data_root candidates under this parent (default: quant_data under project root).",
        ),
        "qm_llm_plan_help": L(
            "LLM：自然语言说明要分析哪一套批次数据（与 --data-root 二选一）",
            "LLM: natural language to pick which batch data to analyze",
        ),
        "qm_llm_plan_file_help": L("LLM：从文件读取计划文本（如 plan.txt）", "LLM: read plan from file (e.g. plan.txt)"),
        "qm_llm_plan_stdin_help": L("LLM：从标准输入读取计划文本", "LLM: read plan from stdin"),
        "qm_llm_model_help": L("LLM 模型名（OpenAI-compatible，默认从 config）", "LLM model (default from config)"),
        "qm_llm_base_url_help": L("LLM Base URL（默认从 config）", "LLM base URL (default from config)"),
        "qm_llm_api_key_env_help": L(
            "API Key 环境变量名（默认 MS_AGENT_LLM_API_KEY）",
            "API key env var (default MS_AGENT_LLM_API_KEY)",
        ),
        "qm_r_extract_help": L(
            "quan_extract.R 路径（默认：<项目根>/ms_agent/r_scripts/quan_extract.R）",
            "Path to quan_extract.R (default under ms_agent/r_scripts)",
        ),
        "qm_config_help": L("YAML 配置（可选，用于读取 rscript 路径等）", "YAML config (optional, for rscript path etc.)"),
        "qm_rscript_help": L("Rscript 可执行文件路径（可选，默认从 config 或 Rscript）", "Rscript path (optional)"),
        "qm_output_language_help": L(
            "终端备注语言：zh 或 en（LLM 模式时亦可从计划解析）",
            "Note language: zh or en (LLM mode may also parse from plan)",
        ),
        "meth_help": L(
            "方法学：打印目录约定与关键脚本状态；可用 --out 写入 methodology_brief.txt",
            "Methodology: print directory conventions and script status; optional --out for methodology_brief.txt",
        ),
        "meth_out_help": L("可选：在该目录下写入 methodology_brief.txt（UTF-8）", "Optional: write methodology_brief.txt (UTF-8) under DIR"),
        "meth_output_language_help": L("说明文本语言：zh 或 en", "Brief text language: zh or en"),
        "lcms_help": L(
            "液质参数：内置 .dam 模板（ms_agent/lcms_params/templates/）+ input_data/instrument_params/ 参数 CSV，输出到 --out/LCMS_Parameters/",
            "LCMS parameters: bundled .dam templates + CSV under input_data/instrument_params/, output to --out/LCMS_Parameters/",
        ),
        "lcms_out_help": L("输出根目录（默认 out）", "Output root (default: out)"),
        "lcms_dam_help": L(
            "输入 .dam 模板路径（可选；定量默认 LC-MSMS_quant_template.dam，定性默认 IDA_POS.dam/IDA_NEG.dam）",
            "Input .dam template (optional; quant default LC-MSMS_quant_template.dam, qual default IDA_POS.dam/IDA_NEG.dam)",
        ),
        "lcms_csv_help": L(
            "参数 CSV 路径（可选；定量默认 quan_params_input.csv，定性默认 qual_params_input.csv）",
            "Parameter CSV (optional; quant default quan_params_input.csv, qual default qual_params_input.csv)",
        ),
        "lcms_output_language_help": L(
            "说明文本与默认参数 catalog 语言：zh 或 en",
            "Message language and default parameter catalog: zh or en",
        ),
        "lcms_output_name_help": L(
            "输出 .dam 文件名（可选，默认 <模板名>_generated.dam）",
            "Output .dam filename (optional; default <template>_generated.dam)",
        ),
        "lcms_sequence_help": L(
            "进样序列：由「sequence_settings/sequence_input.csv」与内置模板生成 Analyst .dab，输出到 --out/LCMS_Sequence/",
            "LCMS sequence: build Analyst .dab from sequence_settings/sequence_input.csv + built-in template -> --out/LCMS_Sequence/",
        ),
        "lcms_sequence_csv_help": L(
            "序列 CSV 路径（可选，默认 sequence_settings/sequence_input.csv；表头支持 Analyst 英文或中文别名）",
            "Sequence CSV path (optional; default sequence_settings/sequence_input.csv; headers accept Analyst English or Chinese aliases)",
        ),
        "lcms_sequence_output_name_help": L(
            "输出 .dab 文件名（可选，默认 sequence_generated_<时间戳>.dab）",
            "Output .dab filename (optional; default sequence_generated_<timestamp>.dab)",
        ),
        "qual_novel_help": L(
            "新化合物鉴别：由「input_data/qual_data/novel_compounds/」下未知图谱表（xlsx/csv）生成专家 prompt 并分批 LLM 注释",
            "Novel compound ID: expert prompt + batched LLM annotation from xlsx/csv under qual_data/novel_compounds/",
        ),
        "qual_novel_out_help": L("输出根目录（默认 out）", "Output root (default: out)"),
        "qual_novel_input_help": L(
            "输入未知图谱峰表 xlsx/csv/tsv（可选，默认自动选择「input_data/qual_data/novel_compounds/」下候选）",
            "Input unknown-peak table xlsx/csv/tsv (optional; auto-pick under qual_data/novel_compounds/)",
        ),
        "qual_novel_domain_help": L(
            "注释领域：auto / bile_acid / metabolite（默认 auto）",
            "Annotation domain: auto / bile_acid / metabolite (default auto)",
        ),
        "qual_novel_batch_help": L("每批送 LLM 的峰数（默认 8）", "Peaks per LLM batch (default 8)"),
        "qual_novel_prompt_help": L(
            "用户需求/说明文本（可选；亦可用 --prompt-file）",
            "User demand / notes (optional; or use --prompt-file)",
        ),
        "qual_novel_prompt_file_help": L("从文件读取用户需求文本", "Read user demand text from file"),
    }


def ion_mode_label(lang: Optional[str], plan_mode: str) -> str:
    pm = str(plan_mode or "NEG").strip().upper()
    if normalize_lang(lang) == "en":
        mapping = {
            "POS": "positive (POS)",
            "NEG": "negative (NEG)",
            "BOTH": "positive & negative (BOTH)",
        }
    else:
        mapping = {
            "POS": "正离子",
            "NEG": "负离子",
            "BOTH": "正负离子（BOTH）",
        }
    return mapping.get(pm, pm)


def output_language_label(lang: Optional[str]) -> str:
    return "English (en)" if normalize_lang(lang) == "en" else "中文 (zh)"


# 定量 / 方法学验证术语（ICH M10 等指标名）
QUANT_TERMS: dict[str, tuple[str, str]] = {
    "selectivity": ("选择性", "Selectivity"),
    "specificity": ("特异性", "Specificity"),
    "selectivity_and_specificity": ("选择性和特异性", "Selectivity and Specificity"),
    "matrix_effect": ("基质效应", "Matrix Effect"),
    "calibration_curve": ("校准曲线", "Calibration Curve"),
    "range": ("范围", "Range"),
    "linear_range": ("线性范围", "Linear range"),
    "accuracy": ("准确度", "Accuracy"),
    "precision": ("精密度", "Precision"),
    "accuracy_and_precision": ("准确度和精密度", "Accuracy and Precision"),
    "accuracy_pct": ("准确度(%)", "Accuracy (%)"),
    "precision_pct": ("精密度(%)", "Precision (%)"),
    "mean_accuracy": ("平均准确度", "Mean Accuracy"),
    "mean_accuracy_pct": ("平均准确度(%)", "Mean accuracy (%)"),
    "accuracy_range_pct": ("准确度范围(%)", "Accuracy range (%)"),
    "carryover": ("残留", "Carryover"),
    "dilution_integrity": ("稀释可靠性", "Dilution Integrity"),
    "stability": ("稳定性", "Stability"),
    "freeze_thaw_stability": ("冻融稳定性", "Freeze-Thaw Stability in Matrix"),
    "bench_top_stability": ("前处理稳定性", "Bench Top Stability in Matrix"),
    "short_term_stability": ("短期稳定性", "Short-Term Stability in Matrix"),
    "long_term_stability": ("长期稳定性", "Long-Term Stability in Matrix"),
    "short_term_room_stability": ("短期室温稳定性", "Short-Term Stability in Matrix"),
    "long_term_storage_stability": ("长期储存稳定性", "Long-Term Stability in Matrix"),
    "intra_day_accuracy_precision": ("日内准确度和精密度", "Intra-day Accuracy and Precision"),
    "inter_day_accuracy_precision": ("日间准确度和精密度", "Inter-day Accuracy and Precision"),
    "within_batch_accuracy_precision": ("批次内准确度与精密度", "Within-run Accuracy and Precision"),
    "inter_batch_accuracy_precision": ("批间准确度与精密度", "Between-run Accuracy and Precision"),
    "precision_requirement": ("精密度要求", "Precision Requirement"),
    "per_injection_accuracy_pct": ("逐针准确度(%)", "Per-injection Accuracy (%)"),
    "within_batch_precision": ("批内精密度", "Within-run Precision"),
    "inter_batch_precision": ("批间精密度", "Between-run Precision"),
    "grouped_precision": ("分组精密度", "Grouped Precision"),
    "analytical_run": ("分析批", "Analytical Run"),
}


def quant_term(lang: Optional[str], key: str) -> str:
    pair = QUANT_TERMS.get(str(key).strip())
    if not pair:
        return str(key)
    return pair[1] if normalize_lang(lang) == "en" else pair[0]


def build_quant_ui_labels(lang: Optional[str]) -> dict[str, str]:
    labels = {k: quant_term(lang, k) for k in QUANT_TERMS}
    labels["m10_acceptance_criteria"] = m10_acceptance_criteria_heading(lang)
    return labels


def methodology_report_title(lang: Optional[str]) -> str:
    return t(lang, "LC-MS定量方法学开发报告", "LC-MS Quantitative Method Development Report")


def methodology_compact_report_title(lang: Optional[str], analyte_name: Optional[str] = None) -> str:
    base = t(lang, "生物分析方法学验证报告", "Bioanalytical Method Validation Report")
    return report_title_with_analyte(base, analyte_name, lang)


def report_title_with_analyte(
    base_title: str,
    analyte_name: Optional[str],
    lang: Optional[str],
) -> str:
    base = str(base_title or "").strip()
    an = str(analyte_name or "").strip()
    if not base:
        return an or t(lang, "生物分析方法学验证报告", "Bioanalytical Method Validation Report")
    if not an or an in base:
        return base
    return t(lang, f"{an}的{base}", f"{an} {base}")


def methodology_compact_lab_statement_paragraphs(
    lang: Optional[str],
    experimental_unit: str,
) -> list[str]:
    """精简版报告第二页「实验室声明」正文（单段）。"""
    unit = str(experimental_unit or "").strip() or t(lang, "实验单位", "the testing laboratory")
    text = t(
        lang,
        (
            f"本项目生物分析方法学验证工作依据{unit}批准的实验方案完成数据分析与报告编制，"
            f"全过程严格遵循《药物非临床研究质量管理规范》（GLP）及相关适用法规，并执行"
            f"{unit}质量规范与标准操作规程；试验期间未发生影响数据质量或数据完整性"
            f"的偏离事件。方法学验证的设计与评价符合 ICH《M10：生物分析方法验证及样品"
            f"分析》、美国 FDA《Bioanalytical Method Validation Guidance for Industry》、OECD"
            f"《Guidance Document on the Validation of Quantitative Analytical Method for Good "
            f"Laboratory Practice》（ENV/JM/MONO(2004)24）、EMA《Guideline on bioanalytical "
            f"method validation》、国家药品监督管理局（NMPA）《药物非临床研究质量管理规范》"
            f"（2017年9月版）及《中国药典》（2025年版）第四部通则 9012《生物样品定量分析"
            f"方法验证指导原则》等要求。本报告所依据的全部原始数据及电子记录均可溯源，"
            f"数据真实、有效、准确、可靠，并已保留完整稽查轨迹。"
        ),
        (
            f"Bioanalytical method validation for this project was performed and reported in "
            f"accordance with the study protocol approved by {unit}, in strict compliance with "
            f"Good Laboratory Practice (GLP) and other applicable regulations, and in accordance "
            f"with the quality standards and standard operating procedures of {unit}. "
            f"No events affecting data quality or data integrity occurred during the study. The "
            f"design and evaluation of method validation were conducted in line with ICH M10 "
            f"Bioanalytical Method Validation and Study Sample Analysis; FDA Bioanalytical Method "
            f"Validation Guidance for Industry; OECD Guidance Document on the Validation of "
            f"Quantitative Analytical Method for Good Laboratory Practice (ENV/JM/MONO(2004)24); "
            f"EMA Guideline on bioanalytical method validation; NMPA Good Laboratory Practice "
            f"for Non-clinical Laboratory Studies (September 2017); and General Chapter 9012 of "
            f"the Chinese Pharmacopoeia (2025 Edition), Guidelines for Validation of Quantitative "
            f"Bioanalytical Methods for Biological Samples. All source data and electronic "
            f"records supporting this report are traceable, authentic, valid, accurate, and "
            f"reliable, with a complete audit trail retained."
        ),
    )
    return [text]


def methodology_compact_abbreviation_rows(lang: Optional[str]) -> list[dict[str, str]]:
    """精简版报告第三页缩略词表。"""
    specs: list[tuple[str, str, str, str, str]] = [
        (
            "GLP",
            "Good Laboratory Practice",
            "Good Laboratory Practice",
            "药物非临床研究质量管理规范",
            "Quality standard for non-clinical laboratory studies",
        ),
        (
            "ICH",
            "International Council for Harmonisation",
            "International Council for Harmonisation",
            "国际人用药品注册技术协调会",
            "International harmonisation body for pharmaceutical regulations",
        ),
        (
            "FDA",
            "Food and Drug Administration",
            "Food and Drug Administration",
            "美国食品药品监督管理局",
            "United States drug regulatory agency",
        ),
        (
            "EMA",
            "European Medicines Agency",
            "European Medicines Agency",
            "欧洲药品管理局",
            "European Union medicines regulatory agency",
        ),
        (
            "NMPA",
            "National Medical Products Administration",
            "National Medical Products Administration",
            "国家药品监督管理局",
            "China national drug regulatory authority",
        ),
        (
            "OECD",
            "Organisation for Economic Co-operation and Development",
            "Organisation for Economic Co-operation and Development",
            "经济合作与发展组织",
            "Intergovernmental organisation issuing GLP and validation guidance",
        ),
        (
            "LC-MS/MS",
            "Liquid Chromatography-Tandem Mass Spectrometry",
            "Liquid Chromatography-Tandem Mass Spectrometry",
            "液相色谱-串联质谱",
            "Analytical technique combining LC separation with MS/MS detection",
        ),
        (
            "MRM",
            "Multiple Reaction Monitoring",
            "Multiple Reaction Monitoring",
            "多反应监测",
            "Targeted MS acquisition monitoring specific precursor-product transitions",
        ),
        (
            "WLS",
            "Weighted Least Squares",
            "Weighted Least Squares",
            "加权最小二乘法",
            "Regression fitting method that applies weights to calibration data points",
        ),
        (
            "LLOQ",
            "Lower Limit of Quantification",
            "Lower Limit of Quantification",
            "最低定量限",
            "Lowest concentration quantified with acceptable accuracy and precision",
        ),
        (
            "ULOQ",
            "Upper Limit of Quantification",
            "Upper Limit of Quantification",
            "最高定量限",
            "Highest concentration quantified with acceptable accuracy and precision",
        ),
        (
            "LQC",
            "Low Quality Control",
            "Low Quality Control",
            "低浓度质控",
            "QC sample at a low concentration level",
        ),
        (
            "MQC",
            "Medium Quality Control",
            "Medium Quality Control",
            "中浓度质控",
            "QC sample at a mid concentration level",
        ),
        (
            "HQC",
            "High Quality Control",
            "High Quality Control",
            "高浓度质控",
            "QC sample at a high concentration level",
        ),
    ]
    is_en = normalize_lang(lang) == "en"
    rows: list[dict[str, str]] = []
    for abbr, _full, full_en, mean_zh, mean_en in specs:
        rows.append(
            {
                "abbr": abbr,
                "full": full_en,
                "meaning": mean_en if is_en else mean_zh,
            }
        )
    return rows


def linear_range_description_text(
    lang: Optional[str],
    lloq: float,
    uloq: float,
    *,
    concentration_unit: str = "μg/mL",
) -> str:
    lo_s = f"{lloq:.2f}" if lloq == lloq else str(lloq)
    hi_s = f"{uloq:.2f}" if uloq == uloq else str(uloq)
    unit = str(concentration_unit or "μg/mL").strip() or "μg/mL"
    return t(
        lang,
        f"定量范围自 LLOQ（{lo_s} {unit}）至最高浓度 ULOQ（{hi_s} {unit}）",
        f"Quantification range from LLOQ ({lo_s} {unit}) to ULOQ ({hi_s} {unit})",
    )


def sample_type_label(lang: Optional[str], type_zh: str) -> str:
    s = str(type_zh).strip()
    if s in ("稀释QC (DQC)", "稀释QC(DQC)", "Dilution QC (DQC)"):
        s = "稀释QC" if normalize_lang(lang) != "en" else "Dilution QC"
    mapping = {
        "校正标样": "Calibration standard",
        "双空白基质样品": "Double-Blank Matrix",
        "双空白基质": "Double-Blank Matrix",
        "零浓度样品": "Zero-concentration sample",
        "空白样品": "Blank",
        "空白溶剂": "Blank solvent",
        "双空白": "Double blank",
        "LLOQ样品": "LLOQ sample",
        "LQC样品": "LQC sample",
        "MQC样品": "MQC sample",
        "HQC样品": "HQC sample",
        "ULOQ样品": "ULOQ sample",
        "稀释QC": "Dilution QC",
        "残留考察样品": "Carryover assessment sample",
        "未知样品": "Unknown sample",
        "ISR样品": "ISR sample",
        "基质后添加": "Post-extraction spike",
        "基质效应": "Matrix effect",
    }
    if normalize_lang(lang) != "en":
        return s
    return mapping.get(s, s)


_SCHEME_SAMPLE_TYPE_PREFIX_EN: dict[str, str] = {
    "短期室温稳定性": "Short-term bench-top stability",
    "冻融稳定性": "Freeze-thaw stability",
    "长期储存稳定性": "Long-term storage stability",
    "新鲜基准": "Freshly spiked",
}

_BATCH3_SCHEME_LABEL_EN: dict[str, str] = {
    "新鲜基准QC (LQC)": "Freshly spiked QC (LQC)",
    "新鲜基准QC (HQC)": "Freshly spiked QC (HQC)",
    "短期室温稳定性 (LQC)": "Short-term bench-top stability (LQC)",
    "短期室温稳定性 (HQC)": "Short-term bench-top stability (HQC)",
    "冻融稳定性 (LQC)": "Freeze-thaw stability (LQC)",
    "冻融稳定性 (HQC)": "Freeze-thaw stability (HQC)",
    "长期储存稳定性 (LQC)": "Long-term storage stability (LQC)",
    "长期储存稳定性 (HQC)": "Long-term storage stability (HQC)",
}


def batch3_scheme_display_label(lang: Optional[str], raw: str) -> str:
    """Batch3 方案进样名（如「新鲜基准QC (LQC)」）-> 英文展示标签。"""
    s = str(raw or "").strip()
    if not s or normalize_lang(lang) != "en":
        return s
    if s in _BATCH3_SCHEME_LABEL_EN:
        return _BATCH3_SCHEME_LABEL_EN[s]
    for zh_prefix, en_prefix in _SCHEME_SAMPLE_TYPE_PREFIX_EN.items():
        if s.startswith(zh_prefix):
            rest = s[len(zh_prefix) :]
            if rest.startswith("QC"):
                rest = " " + rest
            return en_prefix + rest
    return s


def _is_blank_table_cell(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float):
        try:
            if value != value:
                return True
        except (TypeError, ValueError):
            pass
    s = str(value).strip()
    return not s or s == "—" or s.lower() == "nan"


def matrix_id_display_label(lang: Optional[str], mid_raw: Any) -> str:
    """选择性/双空白表「基质编号」列：来源2 -> Source 2（英文）。"""
    import re

    if _is_blank_table_cell(mid_raw):
        return t(lang, "未知来源", "Unknown source")
    s = str(mid_raw).strip()
    if normalize_lang(lang) != "en":
        return s
    if s == "未知来源":
        return "Unknown source"
    m = re.fullmatch(r"来源(\d+)", s)
    if m:
        return f"Source {m.group(1)}"
    m2 = re.fullmatch(r"基质来源(\d+)", s)
    if m2:
        return f"Matrix source {m2.group(1)}"
    return s


def scheme_sample_type_label(lang: Optional[str], raw: str) -> str:
    """方案表 items / 表格 sample_type 列：已知类型与 Batch3 方案名前缀双语。"""
    s = str(raw or "").strip()
    if not s:
        return s
    via = sample_type_label(lang, s)
    if normalize_lang(lang) != "en":
        return s
    if via != s:
        return via
    b3 = batch3_scheme_display_label(lang, s)
    if b3 != s:
        return b3
    return s


def linear_weight_symbol_display(lang: Optional[str], sample_weight: Any) -> str:
    """概述/精简报告中的线性权重简短符号。"""
    if sample_weight is None:
        return t(lang, "无权重", "None")
    sw = str(sample_weight).strip()
    if not sw:
        return t(lang, "无权重", "None")
    if sw == "1/x2":
        return "1/x²"
    if sw == "1/y2":
        return "1/y²"
    return sw


_OVERVIEW_STABILITY_SUFFIX_EN: tuple[tuple[str, str], ...] = (
    ("储备液在室温放置12 h后", "stock solution after 12 h at room temperature"),
    ("储备液在室温放置12h后", "stock solution after 12 h at room temperature"),
    ("生物样品在-70℃冰箱反复冻融3次后", "biological samples after 3 freeze-thaw cycles at -70°C"),
    ("生物样品在-70°C冰箱反复冻融3次后", "biological samples after 3 freeze-thaw cycles at -70°C"),
    ("储备液在4℃冰箱放置1个月后", "stock solution after 1 month at 4°C"),
    ("储备液在4°C冰箱放置1个月后", "stock solution after 1 month at 4°C"),
)


def overview_stability_row_label(lang: Optional[str], kind: str) -> str:
    """概述 §2.3 表稳定性行名：sentence case（仅首字母大写），与章节 Title Case 区分。"""
    labels = {
        "short_term_room": t(lang, "短期室温稳定性", "Short-term stability in matrix"),
        "freeze_thaw": t(lang, "冻融稳定性", "Freeze-thaw stability in matrix"),
        "long_term_storage": t(lang, "长期储存稳定性", "Long-term storage stability in matrix"),
    }
    return labels.get(str(kind).strip(), kind)


def overview_stability_value_display(
    lang: Optional[str],
    raw: Any,
    analyte_name: str,
    *,
    fallback_zh: str,
    fallback_en: str,
) -> str:
    """概述表稳定性条件单元格：模板中文 -> 英文，缺省用双语 fallback。"""
    s = str(raw or "").strip()
    if not s or s == "—":
        return fallback_en if normalize_lang(lang) == "en" else fallback_zh
    if normalize_lang(lang) != "en":
        return s
    if s == fallback_zh:
        return fallback_en
    name = str(analyte_name or "").strip()
    body = s[len(name) :].lstrip() if name and s.startswith(name) else s
    for zh_suf, en_suf in _OVERVIEW_STABILITY_SUFFIX_EN:
        if body == zh_suf or s == zh_suf or s.endswith(zh_suf):
            return f"{name} {en_suf}".strip() if name else en_suf
    return s


def specificity_fig_overview_note(lang: Optional[str]) -> str:
    return t(
        lang,
        "下面展示双空白基质样品、LLOQ样品和一组更高浓度样品（LQC样品）的定量谱图，以便进一步判断特异性。",
        "Chromatogram strips below show double-blank matrix, LLOQ, and LQC samples "
        "for visual assessment of specificity.",
    )


def specificity_strip_item_label(lang: Optional[str], injection_order: int, *, analyte: bool) -> str:
    inj = int(injection_order)
    if normalize_lang(lang) == "en":
        role = "Analyte" if analyte else "IS"
        return f"Inj. {inj} {role}"
    role_zh = "待测物" if analyte else "内标"
    return f"本批第{inj}针{role_zh}"


def llm_ctx_pass_label(lang: Optional[str], flag: Any) -> str:
    if flag is True:
        return t(lang, "通过", "Pass")
    if flag is False:
        return t(lang, "未通过", "Fail")
    return t(lang, "未评估/不适用", "Not evaluated / N/A")


def methodology_llm_user_prefix(lang: Optional[str]) -> str:
    return t(
        lang,
        "以下为报告结构化摘要，请据此撰写详细评价：\n\n",
        "Below is a structured summary extracted from the report. Write a detailed assessment based on it:\n\n",
    )


def methodology_llm_system_prompt(lang: Optional[str]) -> str:
    if normalize_lang(lang) == "en":
        return (
            "You are a senior expert in bioanalytical quantitative LC-MS/MS method validation, "
            "familiar with ICH M10 and routine validation practice.\n"
            "The user will provide a **programmatically extracted summary** of a method validation report "
            "(pass/fail flags and narrative snippets per module; may be incomplete).\n"
            "Base your discussion **strictly on the summary**; do not invent values, injection numbers, "
            "or conclusions not present. Where information is missing, state clearly that "
            "\"the summary does not provide this\".\n"
            "Write the **Overall Methodology Assessment** in **English**, with:\n"
            "1) An opening overall conclusion and main risk level (high/medium/low) with rationale;\n"
            "2) Module-by-module review: calibration, selectivity, specificity, carryover, dilution integrity, "
            "matrix effect, within-run and between-run accuracy/precision, freshly spiked QC, and stability-related displays;\n"
            "3) Actionable remediation or re-check suggestions for failed or not-evaluated items;\n"
            "4) A closing checklist of items to re-verify before regulatory submission or project archival;\n"
            "5) Clear, professional prose; avoid filler.\n"
            "6) Use Markdown (# / ## / ### headings, **bold**, - or * lists, --- rules). Do not output HTML. "
            "Do not indent paragraphs with four leading spaces (that renders as a code block).\n"
            "7) Use inline LaTeX in $...$ for math, e.g. $R^2 \\geq 0.99$.\n"
            "8) Complete **all sections in one reply** (including remediation and the closing checklist); "
            "finish every sentence and list item; do not stop mid-sentence.\n"
            "9) Use consistent numbering: major sections as `## 2. …`, `## 3. …`; subsections as `### 2.1`, `### 2.2`, etc.\n"
            "10) For the archival/regulatory checklist, prefer `## 4. …` with `### 4.1`… subsections; "
            "do not use Markdown task-list checkboxes `[ ]` / `[x]`."
        )
    return (
        "你是生物医药定量分析领域资深专家，熟悉 ICH M10 与 LC-MS/MS 方法学验证常规要求。"
        "用户将提供一份方法学验证报告的**程序自动抽取摘要**（含各模块通过/未通过与中文摘要句，可能不完整）。\n"
        "请**严格依据摘要中已有信息**进行论述，不要编造摘要中未出现的数值、针次或结论；信息不足处请明确说明“摘要未提供”。\n"
        "请用**简体中文**撰写「方法学综合评价」，要求：\n"
        "1）开篇给出整体结论与主要风险等级（高/中/低）及依据；\n"
        "2）按模块系统点评：校准、选择性、特异性、残留、稀释可靠性、基质效应、批次内与批间准确度/精密度、新鲜基准与稳定性相关展示等；\n"
        "3）对未通过或未评估项给出可操作的改进或复核建议；\n"
        "4）末段列出提交监管或项目归档前建议再次核查的要点清单；\n"
        "5）条理清晰，避免空话，保持专业、正式。\n"
        "6）正文请使用 Markdown 排版（# / ## / ### 标题、**加粗**、- 或 * 列表、--- 分隔线），勿输出 HTML 标签；"
        "勿用行首四个空格缩进正文（会被显示为代码块）。\n"
        "7）数学关系式请用行内 LaTeX，美元符号包裹，例如：$R^2 \\geq 0.99$、$R^2=0.9983$；需要希腊字母时写 $\\mu$、$\\sigma$ 等。\n"
        "8）必须在**同一次回复内写完全部章节**（含「改进/复核建议」与末段核查清单），每一段、每一条建议写完整句再结束，**禁止**在句子或列表项中途停止。\n"
        "9）**章节编号全文统一**：凡使用「2.」「3.」「4.」这类**大节**（建议用二级标题 `## 2. …`、`## 3. …`、`## 4. …`），其下子主题**一律**用三级标题 **`### 2.1`、`### 2.2`、`### 3.1`、`### 3.2`、`### 4.1`、`### 4.2`…** 依次编号，与模块点评中的 2.1、2.2 形式保持一致；"
        "勿仅用加粗小标题或行首空格缩进来堆叠「改进建议」「核查要点」等子块。子标题下若需列条，再用 `-` 无序列表。\n"
        "10）末段「归档/监管前核查要点」若单独成节，建议为 `## 4. …`，条目用 `### 4.1`… 展开；**勿**使用 Markdown 任务列表符号 `[ ]` / `[x]`，改用上述编号或普通列表，以免版式怪异。"
    )


def methodology_llm_setup_hint(lang: Optional[str]) -> str:
    return t(
        lang,
        "综合评价应在生成 HTML 前通过 evaluate_methodology_report_llm 调用（与主程序一致：RunConfig.llm -> LLMConfig -> chat_completion），"
        "再将 llm_evaluation_zh 传入 render_methodology_report_html。密钥见 RunConfig 的 api_key_env（常见为 MS_AGENT_LLM_API_KEY）"
        "或 OPENAI_API_KEY；接口可用 MS_AGENT_LLM_BASE_URL / OPENAI_BASE_URL 覆盖。"
        "可选 MS_AGENT_METHODOLOGY_LLM_MODEL、MS_AGENT_METHODOLOGY_LLM_MAX_TOKENS（长文综合评价默认约 4096，句中截断时可再调高）等。"
        "不需要本节时，可直接渲染且不传入 LLM 结果。",
        "Call evaluate_methodology_report_llm before rendering HTML (same stack as the main CLI: "
        "RunConfig.llm -> LLMConfig -> chat_completion), then pass llm_evaluation_zh to render_methodology_report_html. "
        "API key: RunConfig api_key_env (often MS_AGENT_LLM_API_KEY) or OPENAI_API_KEY; "
        "base URL: MS_AGENT_LLM_BASE_URL / OPENAI_BASE_URL. "
        "Optional: MS_AGENT_METHODOLOGY_LLM_MODEL, MS_AGENT_METHODOLOGY_LLM_MAX_TOKENS (default ~4096 for long assessments). "
        "Omit LLM output entirely if this section is not needed.",
    )


def build_methodology_report_labels(
    lang: Optional[str],
    *,
    concentration_unit: Optional[str] = None,
) -> dict[str, str]:
    """完整方法学 HTML 报告模板用 UI 标签（在 quant 术语基础上扩展）。"""
    labels = build_quant_ui_labels(lang)
    labels.update(
        {
            "yes": t(lang, "是", "Yes"),
            "no": t(lang, "否", "No"),
            "badge_not_evaluated": t(lang, "未评估", "Not evaluated"),
            "analysis_result": t(lang, "本次分析结果：", "Analysis Result:"),
            "section_content": t(lang, "本节内容：", "Section Scope:"),
            "per_injection_results": t(lang, "逐针结果", "Per-Injection Results"),
            "overall_assessment": t(lang, "综合评价", "Overall Assessment"),
            "generated_at": t(lang, "生成时间", "Generated at"),
            "report_footer_note": t(
                lang,
                "。报告顺序：",
                ". Report order: ",
            ),
            "linear_skip_footer": t(
                lang,
                "。线性未通过时该批后续方法学指标不应采纳。",
                ". If linearity fails, subsequent validation metrics for that run should not be accepted.",
            ),
            "overview_guidance": t(lang, "指导原则和方法学验证指标", "Guideline and Validation Parameters"),
            "overview_samples": t(lang, "检测样品", "Samples"),
            "overview_assay_content": t(lang, "检测内容", "Assay Content"),
            "overview_method": t(lang, "检测方法", "Analytical Method"),
            "table_item": t(lang, "项目", "Item"),
            "table_value": t(lang, "内容", "Details"),
            "type": t(lang, "类型", "Type"),
            "injection_order": t(lang, "进样顺序", "Injection order"),
            "nominal_conc": t(lang, "真实浓度 (μg/mL)", "Nominal concentration (μg/mL)"),
            "measured_conc": t(lang, "测定浓度 (μg/mL)", "Measured concentration (μg/mL)"),
            "bias_pct": t(lang, "偏差(%)", "Bias (%)"),
            "m10_pass_col": t(lang, "M10通过", "M10 pass"),
            "data_excluded": t(lang, "数据被剔除", "Excluded from fit"),
            "regression_equation": t(lang, "回归方程", "Regression Equation"),
            "weighting_r2_block": t(lang, "各权重全点拟合", "Full-Point Fits by Weighting"),
            "qc_type": t(lang, "QC类型", "QC level"),
            "matrix_id": t(lang, "基质编号", "Matrix ID"),
            "concentration": t(lang, "浓度", "Concentration"),
            "overall_pass": t(lang, "综合通过", "Overall pass"),
            "analyte_limit": t(lang, "限度", "Limit"),
            "analyte_pass": t(lang, "通过", "Pass"),
            "chromatogram": t(lang, "谱图", "Chromatogram"),
            "mean_measured_conc": t(lang, "测定浓度均值(μg/mL)", "Mean measured concentration (μg/mL)"),
            "std_ug_ml": t(lang, "标准差(μg/mL)", "SD (μg/mL)"),
            "response_std": t(lang, "响应标准差", "Response SD"),
            "replicates_n": t(lang, "平行数 (n)", "Replicates (n)"),
            "mean_back_arithmetic": t(lang, "测定浓度算术均值(μg/mL)", "Arithmetic mean measured concentration (μg/mL)"),
            "chromatogram_overview": t(lang, "谱图总览", "Chromatogram Overview"),
            "double_blank_all": t(lang, "双空白基质样品", "Double-Blank Matrix"),
            "double_blank_matrix_samples": t(lang, "双空白基质样品", "Double-Blank Matrix Samples"),
            "zero_conc_samples": t(lang, "零浓度样品", "Zero-Concentration Samples"),
            "stability_baseline_title": t(
                lang,
                "稳定性比较的基准（新鲜基准 LQC / HQC）",
                "Stability Reference (Freshly Spiked QC LQC / HQC)",
            ),
            "selectivity_parenthetical": "",
            "selectivity_double_blank_block": t(
                lang,
                "双空白基质样品",
                "Double-Blank Matrix Samples",
            ),
            "selectivity_zero_conc_block": t(
                lang,
                "零浓度样品",
                "Zero-Concentration Samples",
            ),
            "linear_ok_badge": t(lang, "线性良好", "Linearity acceptable"),
            "linear_fail_badge": t(lang, "线性未通过", "Linearity not acceptable"),
            "selectivity_ok_badge": t(lang, "选择性良好", "Selectivity acceptable"),
            "selectivity_fail_badge": t(lang, "选择性未通过", "Selectivity not acceptable"),
            "specificity_ok_badge": t(lang, "特异性通过", "Specificity acceptable"),
            "specificity_fail_badge": t(lang, "特异性未通过", "Specificity not acceptable"),
            "carryover_ok_badge": t(lang, "残留良好", "Carryover acceptable"),
            "carryover_fail_badge": t(lang, "残留未通过", "Carryover not acceptable"),
            "dqc_ok_badge": t(lang, "稀释可靠性良好", "Dilution integrity acceptable"),
            "dqc_fail_badge": t(lang, "稀释可靠性未通过", "Dilution integrity not acceptable"),
            "inbatch_ok_badge": t(lang, "批内准确度精密度良好", "Within-run accuracy/precision acceptable"),
            "inbatch_fail_badge": t(lang, "批内准确度精密度未通过", "Within-run accuracy/precision not acceptable"),
            "interbatch_ok_badge": t(lang, "批间准确度精密度良好", "Between-run accuracy/precision acceptable"),
            "interbatch_fail_badge": t(lang, "批间准确度精密度未通过", "Between-run accuracy/precision not acceptable"),
            "dblblank_ok_badge": t(lang, "双空白检查通过", "Double-blank check passed"),
            "dblblank_fail_badge": t(lang, "双空白检查未通过", "Double-blank check failed"),
            "zeroconc_ok_badge": t(lang, "零浓度检查通过", "Zero-concentration check passed"),
            "zeroconc_fail_badge": t(lang, "零浓度检查未通过", "Zero-concentration check failed"),
            "matrix_ok_badge": t(lang, "基质效应良好", "Matrix effect acceptable"),
            "matrix_fail_badge": t(lang, "基质效应未通过", "Matrix effect not acceptable"),
            "baseline_ok_badge": t(lang, "新鲜基准良好", "Freshly spiked QC acceptable"),
            "baseline_fail_badge": t(lang, "新鲜基准未通过", "Freshly spiked QC not acceptable"),
            "linear_fail_batch_warn": t(
                lang,
                "因为线性未通过，该批方法学指标不应被采纳。",
                "Because linearity was not acceptable, validation metrics for this analytical run should not be accepted.",
            ),
            "linear_plot_scope_note": t(
                lang,
                "本报告仅展示 Batch1–3 的校准曲线图、回归方程与校准点明细表。",
                "This report shows calibration curve plots, regression equations, and calibration-point tables for Batch1–3 only.",
            ),
            "linear_plot_batch_note": t(
                lang,
                "：此处不列出上述图表；线性是否满足 M10 仍以本节顶部状态与说明为准。",
                ": plots and tables are omitted here; linearity acceptability is indicated in the status line above.",
            ),
            "for_batch": t(lang, "对于", "For "),
            "excluded_cal_points": t(
                lang,
                "因为不满足标准，剔除校准点真实浓度：",
                "Calibration standards excluded for failing criteria (nominal concentration): ",
            ),
            "excluded_bias_before": t(lang, "（剔除前计算的偏差为", " (bias before exclusion: "),
            "excluded_bias_after": t(lang, "%）", "%)"),
            "regression_y_x_note": t(
                lang,
                "（Y 为{analyte}/{is}峰面积比，X 为真实浓度 μg/mL）",
                "(Y = {analyte}/{is} peak area ratio; X = nominal concentration in μg/mL)",
            ),
            "llm_section_note": t(
                lang,
                "本节由大语言模型根据上文报告自动抽取的结构化摘要生成，仅供辅助阅读；正式结论须与原始数据、方案及法规要求核对。",
                "This section is generated by an LLM from structured summaries above; verify against raw data, protocols, and regulatory requirements.",
            ),
            "llm_section_fail": t(lang, "未能生成 LLM 综合评价：", "LLM overall assessment was not generated: "),
            "llm_setup_hint": methodology_llm_setup_hint(lang),
            "interbatch_prefix": t(lang, "批间", "Between-run "),
            "no_selectivity_figs": t(lang, "暂无双空白基质样品谱图文件。", "No double-blank chromatogram files available."),
            "no_lloq_figs": t(lang, "暂无 LLOQ 谱图文件。", "No LLOQ chromatogram files available."),
            "no_lqc_figs": t(lang, "暂无 LQC 谱图或无图文件。", "No LQC chromatogram files available."),
            "lloq_strip_all": t(lang, "LLOQ样品", "LLOQ samples"),
            "lqc_strip_all": t(lang, "LQC样品", "LQC samples"),
            "and_connector": t(lang, "与", " and "),
            "specificity_fig_overview_note": specificity_fig_overview_note(lang),
            "closing_paren": t(lang, "）", ")"),
            "peak_area": t(lang, "峰面积", " peak area"),
            "peak_area_ratio_mean_header": t(
                lang,
                "{analyte}/{is}峰面积比均值",
                "{analyte}/{is} peak area ratio mean",
            ),
            "peak_area_upper": t(lang, "峰面积上限", " peak area limit"),
            "analyte_chrom": t(lang, "谱图", " chromatogram"),
            "calibration_standard": t(lang, "校正标样", "Calibration standard"),
            "weighting_col": t(lang, "权重", "Weighting"),
            "acceptable_point_count": t(lang, "合格点数", "Acceptable points"),
            "default_carryover_sample": t(lang, "残留考察样品", "Carryover assessment sample"),
            "dqc_pooled_label": t(lang, "稀释QC", "Dilution QC"),
            "precision_requirement_lloq": "≤20%",
            "precision_requirement_qc": "≤15%",
        }
    )
    if concentration_unit:
        unit = _normalize_concentration_unit_for_label(concentration_unit)
        labels["nominal_conc"] = t(lang, f"真实浓度 ({unit})", f"Nominal concentration ({unit})")
        labels["measured_conc"] = t(lang, f"测定浓度 ({unit})", f"Measured concentration ({unit})")
        labels["mean_measured_conc"] = t(
            lang, f"测定浓度均值({unit})", f"Mean measured concentration ({unit})"
        )
        labels["std_ug_ml"] = t(lang, f"标准差({unit})", f"SD ({unit})")
        labels["mean_back_arithmetic"] = t(
            lang,
            f"测定浓度算术均值({unit})",
            f"Arithmetic mean measured concentration ({unit})",
        )
        labels["regression_y_x_note"] = t(
            lang,
            f"（Y 为{{analyte}}/{{is}}峰面积比，X 为真实浓度 {unit}）",
            f"(Y = {{analyte}}/{{is}} peak area ratio; X = nominal concentration in {unit})",
        )
    return labels


def build_methodology_compact_report_labels(
    lang: Optional[str],
    *,
    concentration_unit: Optional[str] = None,
) -> dict[str, str]:
    """精简方法学 HTML 报告模板用 UI 标签（在完整版 labels 基础上扩展章节标题等）。"""
    labels = build_methodology_report_labels(lang, concentration_unit=concentration_unit)
    labels.update(
        {
            "compact_section1_title": t(
                lang,
                "一、方法学验证的基本信息概述",
                "I. Method Validation Overview",
            ),
            "compact_section1_1": t(
                lang,
                "1. 指导原则和方法学验证指标",
                "1. Guideline and Validation Parameters",
            ),
            "compact_section1_2": t(
                lang,
                "2. 检测样品和检测方法概述",
                "2. Samples and Method Overview",
            ),
            "compact_section1_2_1": t(lang, "2.1 检测样品", "2.1 Samples"),
            "compact_section1_2_2": t(lang, "2.2 检测内容", "2.2 Assay Content"),
            "compact_section1_2_3": t(lang, "2.3 检测方法", "2.3 Analytical Method"),
            "compact_section2_title": t(lang, "二、方法学验证结果", "II. Method Validation Results"),
            "lab_statement_title": t(lang, "实验室声明", "Laboratory Statement"),
            "personnel_section_title": t(lang, "有关人员", "Personnel"),
            "personnel_signature_name": t(lang, "姓名", "Name"),
            "personnel_signature_role": t(lang, "职责", "Role"),
            "personnel_signature_signature": t(lang, "签名", "Signature"),
            "personnel_signature_date": t(lang, "签名日期", "Signature Date"),
            "cover_analyzing_unit": t(lang, "分析单位", "Analyzing Unit"),
            "cover_unit_address": t(lang, "单位地址", "Unit Address"),
            "cover_contact_information": t(lang, "联系方式", "Contact Information"),
            "report_approval_title": t(lang, "报告批准", "Report Approval"),
            "report_approver_name": t(lang, "报告批准人姓名", "Approver Name"),
            "report_approval_signature": t(lang, "签字", "Signature"),
            "report_approval_date": t(lang, "日期", "Date"),
            "abbreviation_table_title": t(lang, "缩略词表", "List of Abbreviations"),
            "abbreviation_abbr": t(lang, "英文缩写", "Abbreviation"),
            "abbreviation_full": t(lang, "全称", "Full Name"),
            "abbreviation_meaning": t(lang, "含义", "Meaning"),
            "toc_title": t(lang, "目录", "Table of Contents"),
            "linear_and_lloq": t(lang, "线性和最低定量限", "Linearity and LLOQ"),
            "calibration_equation": t(lang, "标准曲线方程", "Calibration Equation"),
            "lloq_ug_ml": t(lang, "最低定量限 (μg/mL)", "LLOQ (μg/mL)"),
            "compact_table1_title": t(
                lang,
                "{analyte}的标准曲线方程，线性范围和最低定量限",
                "{analyte} Calibration Equation, Linear Range, and LLOQ",
            ),
            "compact_table2_title": t(
                lang,
                "{analyte}的稀释可靠性",
                "{analyte} Dilution Integrity",
            ),
            "compact_table3_title": t(
                lang,
                "生物基质1-6对{analyte}的基质效应",
                "Matrix Effect for {analyte}",
            ),
            "compact_table4_title": t(
                lang,
                "{analyte}的日内准确度和精密度",
                "{analyte} Intra-day Accuracy and Precision",
            ),
            "compact_table5_title": t(
                lang,
                "{analyte}的日间准确度和精密度",
                "{analyte} Inter-day Accuracy and Precision",
            ),
            "compact_stability_table_title": t(
                lang,
                "{analyte}的{metric}",
                "{analyte} {metric}",
            ),
            "analyte_role_paren": t(lang, "（待测物）", " (analyte)"),
            "is_role_paren": t(lang, "（内标）", " (IS)"),
            "table_prefix_zh": t(lang, "表", "Table "),
            "figure_prefix_zh": t(lang, "图", "Figure "),
        }
    )
    if concentration_unit:
        unit = _normalize_concentration_unit_for_label(concentration_unit)
        labels["lloq_ug_ml"] = t(lang, f"最低定量限 ({unit})", f"LLOQ ({unit})")
        labels["linear_range_col"] = t(lang, f"线性范围 ({unit})", f"Linear range ({unit})")
    return labels


def criteria_pk_run_qc(lang: Optional[str]) -> str:
    """药代/ISR 分析批 QC（LQC/MQC/HQC）运行接受标准。"""
    return t(
        lang,
        "至少2/3且每一浓度水平至少50%质控样品的准确度值应该在标示值的±15%范围内。",
        "At least two-thirds of QC samples at each concentration level, and at least 50% at every "
        "level, should be within ±15% of the nominal value.",
    )


def criteria_isr_chromatographic_reanalysis(lang: Optional[str]) -> str:
    return t(
        lang,
        "对于色谱方法，至少2/3的重新分析的百分偏差应在±20%范围内。",
        "For chromatographic methods, at least two-thirds of reanalyzed injections should have "
        "percent bias within ±20%.",
    )


def pk_conc_time_report_title(lang: Optional[str], analyte: str) -> str:
    a = str(analyte or "").strip() or t(lang, "待测物", "Analyte")
    return t(
        lang,
        f"{a}药时曲线测定报告",
        f"Plasma Concentration–Time Profile Report — {a}",
    )


def isr_report_title(lang: Optional[str]) -> str:
    return t(lang, "ISR分析报告", "ISR Analysis Report")


def post_linear_analysis_label(lang: Optional[str], kind: str = "pk") -> str:
    k = str(kind or "pk").strip().lower()
    if k == "isr":
        return t(lang, "ISR分析", "ISR analysis")
    return t(lang, "药代分析", "PK analysis")


def pk_overview_h2_title(lang: Optional[str], analyte: str, *, kind: str = "pk") -> str:
    """PK/ISR 报告「基本信息概述」节标题（含待测物名）。"""
    a = str(analyte or "").strip() or t(lang, "待测物", "Analyte")
    if str(kind or "pk").strip().lower() == "isr":
        return t(
            lang,
            f"一、{a}ISR分析的基本信息概述",
            "Overview",
        )
    return t(
        lang,
        f"一、{a}药时曲线测定的基本信息概述",
        "Overview",
    )


def qc_summary_scope_label(lang: Optional[str], kind: str = "pk") -> str:
    k = str(kind or "pk").strip().lower()
    if k == "isr":
        return t(lang, "ISR分析批中", "in the ISR analytical run")
    return t(lang, "药代", "PK run")


def _normalize_concentration_unit_for_label(unit: Optional[str]) -> str:
    u = str(unit or "μg/mL").strip() or "μg/mL"
    return u


def nominal_concentration_col_label(lang: Optional[str], unit: Optional[str] = None) -> str:
    """逐针表列名：有 study 单位时省略括号（单元格数值已带单位）。"""
    if unit:
        return t(lang, "真实浓度", "Nominal concentration")
    u = _normalize_concentration_unit_for_label(unit)
    return t(lang, f"真实浓度 ({u})", f"Nominal concentration ({u})")


def measured_concentration_col_label(lang: Optional[str], unit: Optional[str] = None) -> str:
    if unit:
        return t(lang, "测定浓度", "Measured concentration")
    u = _normalize_concentration_unit_for_label(unit)
    return t(lang, f"测定浓度 ({u})", f"Measured concentration ({u})")


def build_pk_analyze_report_labels(
    lang: Optional[str],
    *,
    concentration_unit: Optional[str] = None,
) -> dict[str, str]:
    """PK / ISR 共用 HTML 报告模板标签（在完整方法学 labels 基础上扩展）。"""
    labels = build_methodology_report_labels(lang)
    labels.update(
        {
            "pk_scheme_path": t(lang, "进样方案", "Injection scheme"),
            "pk_result_csv": t(lang, "定量结果 CSV", "Quant result CSV"),
            "pk_template_missing_hint": t(
                lang,
                "（已在进样方案相邻目录检索）；下表方法学描述项可能为「—」，回归与质控浓度仍取自本次分析结果。",
                " (searched near injection scheme); method description rows may be \"—\"; "
                "regression and QC concentrations still come from this run.",
            ),
            "pk_template_isr": t(lang, "ISR分析输入模板.xlsx", "ISR_analysis_input_template.xlsx"),
            "pk_template_pk": t(lang, "PK分析输入模板.xlsx", "PK_analysis_input_template.xlsx"),
            "section_calibration": t(lang, "二、标准曲线", "II. Calibration curve"),
            "section_double_blank": t(lang, "三、双空白基质样品", "III. Double-Blank Matrix Samples"),
            "section_zero_conc": t(lang, "四、零浓度样品", "IV. Zero-concentration samples"),
            "section_qc": t(lang, "五、QC（LQC / MQC / HQC）", "V. QC (LQC / MQC / HQC)"),
            "section_isr": t(lang, "六、ISR分析", "VI. ISR reanalysis"),
            "section_conc_time": t(lang, "六、药时曲线", "VI. Concentration–time profile"),
            "conc_time_subtitle": t(
                lang,
                "药时曲线（合并受试者，均值 + SD）",
                "Concentration–time curve (pooled subjects, mean + SD)",
            ),
            "conc_time_per_injection": t(lang, "逐针测定浓度", "Per-injection measured concentrations"),
            "conc_time_no_fig": t(lang, "未生成药时曲线图。", "Concentration–time figure was not generated."),
            "conc_time_csv_note": t(
                lang,
                "同目录已写入 pk_curve_data.csv（有有效点时）。",
                "pk_curve_data.csv written in the same directory (when valid points exist).",
            ),
            "no_unknown_samples": t(lang, "无有效未知样品数据点。", "No valid unknown-sample data points."),
            "no_qc_per_injection": t(
                lang,
                "无 LQC / MQC / HQC 质控逐针明细（或未从定量结果中匹配到有效针次）。",
                "No LQC/MQC/HQC per-injection detail (or no valid injections matched in quant results).",
            ),
            "no_isr_per_injection": t(lang, "无 ISR 样品逐针明细。", "No ISR per-injection detail."),
            "peak_area_ratio_col": t(lang, "峰面积", " peak area"),
            "peak_area_ratio_slash": t(lang, "峰面积/", " peak area / "),
            "response_is_ratio": t(
                lang,
                "（响应值为{analyte}/{is}峰面积比，X为标示浓度 μg/mL）",
                "(Y = {analyte}/{is} peak area ratio; X = nominal concentration in μg/mL)",
            ),
            "linear_plot_scope_note": t(
                lang,
                "本报告在此列出校准曲线相关图与表；若未生成曲线图文件，请确认 Figures 目录。线性是否满足 M10 以本节顶部状态与说明为准。",
                "This section lists calibration plots and tables. If the figure file is missing, check the Figures folder. "
                "Linearity acceptability is indicated in the status line above.",
            ),
            "linear_no_display": t(
                lang,
                "当前无可展示的校准曲线图、回归方程与校准点明细（例如线性未通过且无有效参考拟合）。线性是否满足 M10 以本节顶部「本次分析结果」为准。",
                "No calibration plot, equation, or point table to display (e.g. linearity failed with no reference fit). "
                "See the analysis result line above for M10 linearity.",
            ),
            "analyte_pass_col": t(lang, "待测物通过", "Analyte pass"),
            "is_pass_col": t(lang, "内标通过", "IS pass"),
            "orig_inj_order": t(lang, "原进样顺序", "Original inj. order"),
            "orig_subject": t(lang, "原个体id", "Original subject ID"),
            "orig_time_h": t(lang, "原采血时间 (h)", "Original sampling time (h)"),
            "orig_conc": t(lang, "原浓度 (μg/mL)", "Original concentration (μg/mL)"),
            "retest_ratio": t(lang, "再测{analyte}/{is}峰面积", "Retest {analyte}/{is} peak area ratio"),
            "retest_conc": t(lang, "再测测定浓度 (μg/mL)", "Retest measured concentration (μg/mL)"),
            "percent_bias": t(lang, "百分偏差 (%)", "Percent bias (%)"),
            "subject_col": t(lang, "受试者", "Subject"),
            "time_h_col": t(lang, "时间 (h)", "Time (h)"),
            "badge_qc_ok": t(lang, "质控样品满足 M10", "QC samples meet M10"),
            "badge_qc_fail": t(lang, "质控样品未满足 M10", "QC samples do not meet M10"),
            "badge_isr_ok": t(lang, "ISR 再分析满足 M10", "ISR reanalysis meets M10"),
            "badge_isr_fail": t(lang, "ISR 再分析未满足 M10", "ISR reanalysis does not meet M10"),
            "sample_type_pk": t(lang, "药代样品", "PK sample"),
            "sample_type_isr": t(lang, "ISR样品", "ISR sample"),
            "sample_source": t(lang, "样品来源", "Sample source"),
            "sample_type_row": t(lang, "样品类型", "Sample type"),
            "alt_inj_analyte": t(
                lang,
                "{type} {analyte} 第{inj} 针",
                "{type} {analyte} injection #{inj}",
            ),
            "alt_inj_is": t(
                lang,
                "{type} {is} 第{inj} 针",
                "{type} {is} injection #{inj}",
            ),
            "alt_qc_analyte": t(
                lang,
                "药代 QC {level} 第{inj} 针 {analyte}",
                "PK QC {level} injection #{inj} {analyte}",
            ),
            "alt_qc_is": t(
                lang,
                "药代 QC {level} 第{inj} 针 {is}",
                "PK QC {level} injection #{inj} {is}",
            ),
            "alt_conc_time_fig": t(
                lang,
                "药时曲线（均值 + SD）",
                "Concentration–time curve (mean + SD)",
            ),
        }
    )
    if concentration_unit:
        unit = _normalize_concentration_unit_for_label(concentration_unit)
        labels["nominal_conc"] = nominal_concentration_col_label(lang, unit)
        labels["measured_conc"] = measured_concentration_col_label(lang, unit)
        labels["orig_conc"] = t(lang, "原浓度", "Original concentration")
        labels["retest_conc"] = t(lang, "再测测定浓度", "Retest measured concentration")
        labels["response_is_ratio"] = t(
            lang,
            "（响应值为{analyte}/{is}峰面积比，X 为标示浓度）",
            "(Y = {analyte}/{is} peak area ratio; X = nominal concentration)",
        )
    return labels


def localize_methodology_report_text(text: str, lang: Optional[str]) -> str:
    """将报告叙述性中文字段转为英文（精确/模式匹配）；中文模式原样返回。"""
    if normalize_lang(lang) != "en":
        return text
    s = str(text or "").strip()
    if not s:
        return s
    import re

    exact = {
        "Batch1的全部双空白基质样品进样均满足M10要求。": (
            "All Batch1 double-blank matrix injections met M10 criteria."
        ),
        "Batch2的全部基质效应考察进样均满足M10要求。": (
            "All Batch2 matrix-effect injections met M10 criteria."
        ),
        "Batch1的全部残留考察进样均满足M10要求。": (
            "All Batch1 carryover assessment injections met M10 criteria."
        ),
        "Batch3的新鲜基准评价均满足要求。": (
            "All Batch3 freshly spiked QC evaluations met acceptance criteria."
        ),
        "批间各QC水平的准确度与精密度均满足要求。": (
            "Between-run accuracy and precision were acceptable at all QC levels."
        ),
        "无法读取 LLOQ 数据，未计算残留限值。": (
            "LLOQ data unavailable; carryover limits were not calculated."
        ),
        "方案表中无 LLOQ 进样，无法计算残留接受限，未评价残留。": (
            "No LLOQ injection in scheme; carryover was not evaluated."
        ),
        "无法提取残留考察样品数据。": "Carryover assessment sample data could not be extracted.",
        "方案表中未找到残留考察样品进样，未评价残留。": (
            "No carryover assessment injections in scheme; carryover was not evaluated."
        ),
        "线性参数无效，无法计算 DQC 测定浓度。": (
            "Invalid linear parameters; dilution QC measured concentrations could not be calculated."
        ),
        "无法提取稀释QC (DQC) 数据。": "Dilution QC data could not be extracted.",
        "方案表中未找到稀释QC (DQC) 进样，未评价 DQC。": (
            "No dilution QC injections in scheme; dilution integrity was not evaluated."
        ),
        "Batch2：无法提取基质效应相关进样数据。": (
            "Batch2: matrix-effect injection data could not be extracted."
        ),
        "Batch2：方案表中未找到基质效应（基质来源 / Matrix source）进样。": (
            "Batch2: no matrix-effect (matrix source) injections in scheme."
        ),
        "校准曲线满足预设接受标准，可进行该批定量与其它方法学评价。": (
            "The calibration curve met predefined acceptance criteria; "
            "quantification and other validation assessments may proceed for this run."
        ),
        "该校准曲线未通过，该批内基于回归的定量及派生指标均不可靠。": (
            "The calibration curve did not pass; regression-based quantification "
            "and derived metrics for this run are not reliable."
        ),
        "无法读取上样方案表": "Could not read injection scheme worksheet",
        "数据不足": "Insufficient data",
        "方案表或该批 result 表为空。": "Scheme or batch result table is empty.",
        "采用 Batch1 线性评估的权重。": "Weighting from Batch1 linear evaluation was applied.",
        "读取 LLOQ 数据失败，未生成特异性段落。": "Failed to read LLOQ data; specificity section was not generated.",
        "方案表中无 LLOQ 进样，无法建立 LLOQ 峰面积参照，未评价特异性。": (
            "No LLOQ injection in scheme; LLOQ peak-area reference unavailable; specificity not evaluated."
        ),
        "无法提取 LQC 数据，未展示 LQC 谱图条。": "LQC data could not be extracted; LQC chromatogram strip omitted.",
        "方案表中无 LQC 进样，未展示 LQC 谱图条。": "No LQC injections in scheme; LQC chromatogram strip omitted.",
        "无法提取 LQC 数据。": "LQC data could not be extracted.",
        "方案表中无 LQC 进样。": "No LQC injections in scheme.",
    }
    if s in exact:
        return exact[s]
    patterns: list[tuple[str, str]] = [
        (
            r"^(.+)的全部双空白基质样品进样均满足M10要求。$",
            r"\1: all double-blank matrix injections met M10 criteria.",
        ),
        (
            r"^全部(.+)进样均满足批次内准确度与精密度要求。$",
            r"All \1 injections met within-run accuracy and precision criteria.",
        ),
        (
            r"^(.+)：批次内准确度或精密度未满足要求。$",
            r"\1: within-run accuracy and/or precision criteria were not met.",
        ),
        (
            r"^(.+)各种QC的批次内准确度与精密度评价均满足要求。$",
            r"\1: within-run accuracy and precision were acceptable for all QC levels.",
        ),
        (
            r"^全部(.+)进样批间汇总均满足准确度与精密度要求。$",
            r"All \1 injections met between-run accuracy and precision criteria in the pooled summary.",
        ),
        (
            r"^(.+)：批间准确度或精密度未满足要求。$",
            r"\1: between-run accuracy and/or precision criteria were not met.",
        ),
        (
            r"^无法提取 (.+) 数据。$",
            r"Could not extract \1 data.",
        ),
        (
            r"^本批方案表中无 (.+) 进样。$",
            r"No \1 injections in this run's scheme.",
        ),
        (
            r"^(.+)的全部进样均满足M10要求。$",
            r"All \1 injections met M10 criteria.",
        ),
        (
            r"^(.+)：无法读取 LLOQ 数据，未评价零浓度样品。$",
            r"\1: LLOQ data unavailable; zero-concentration samples were not evaluated.",
        ),
        (
            r"^(.+)：方案表中无 LLOQ 进样，无法定义 20% 限值，未评价零浓度样品。$",
            r"\1: no LLOQ injection; 20% limit undefined; zero-concentration samples not evaluated.",
        ),
        (
            r"^(.+)：无法提取零浓度样品数据。$",
            r"\1: zero-concentration sample data could not be extracted.",
        ),
        (
            r"^(.+)：方案表中未找到零浓度样品进样。$",
            r"\1: no zero-concentration injections in scheme.",
        ),
        (
            r"^在剔除 (.+) μg/mL 浓度的点后，(.+)$",
            r"After excluding the point at \1 μg/mL, \2",
        ),
        (
            r"^采用 Batch1 线性评估的权重：(.+)。$",
            r"Weighting from Batch1 linear evaluation: \1.",
        ),
        (
            r"^上一节双空白基质样品选择性未判定为通过，因而干扰组分存在对待测物或内标的干扰，特异性检查不通过。(.+)$",
            r"Double-blank selectivity in the prior section was not acceptable; interfering components "
            r"may affect the analyte or IS; specificity check failed.\1",
        ),
        (
            r"^上一节双空白基质样品选择性判定为通过，因而干扰组分不存在对待测物或内标的干扰，特异性检查通过。(.+)$",
            r"Double-blank selectivity in the prior section was acceptable; no interfering components "
            r"affecting the analyte or IS were indicated; specificity check passed.\1",
        ),
        (
            r"^上一节选择性尚无明确通过结论，本批特异性不作最终通过认定。(.+)$",
            r"Selectivity in the prior section had no definitive pass/fail conclusion; "
            r"specificity for this run is not finalized.\1",
        ),
    ]
    for pat, repl in patterns:
        m = re.fullmatch(pat, s)
        if m:
            return re.sub(pat, repl, s)
    return s


def html_lang_attr(lang: Optional[str]) -> str:
    return "en" if normalize_lang(lang) == "en" else "zh-CN"


def methodology_validation_indicators_text(lang: Optional[str]) -> str:
    if normalize_lang(lang) == "en":
        return (
            "Selectivity and Specificity, linearity and LLOQ, Carryover, Dilution Integrity, "
            "Matrix Effect, Accuracy and Precision, and Stability"
        )
    return "选择性和特异性、线性和最低定量限、残留、稀释可靠性、基质效应、准确度和精密度及稳定性"


def criteria_selectivity_20_5(lang: Optional[str]) -> str:
    """ICH M10 选择性（双空白基质）接受标准。"""
    return t(
        lang,
        "每个双空白基质中，干扰组分的响应不应高于待测物定量下限响应的 20%，"
        "并且不高于定量下限样品中内标响应的 5%。",
        "Responses attributable to interfering components should not be more than 20% of the analyte "
        "response at the LLOQ and not more than 5% of the IS response in the LLOQ sample "
        "for each double-blank matrix.",
    )


def criteria_selectivity_section_m10(lang: Optional[str]) -> str:
    """Batch1 选择性小节：双空白基质 (来源N) + 零浓度样品 (来源N) 合并 M10 接受标准。"""
    return t(
        lang,
        "每个双空白基质中，干扰组分的响应不应高于待测物定量下限响应的 20%，"
        "并且不高于定量下限样品中内标响应的 5%。"
        "每个零浓度样品中，干扰组分的响应不应高于待测物定量下限响应的 20%。",
        "For each double-blank matrix, responses attributable to interfering components should not "
        "be more than 20% of the analyte response at the LLOQ and not more than 5% of the IS "
        "response in the LLOQ sample. For each zero-concentration sample, responses attributable "
        "to interfering components should not be more than 20% of the analyte response at the LLOQ.",
    )


def criteria_specificity_lqc(lang: Optional[str]) -> str:
    """ICH M10 特异性（LQC 谱图）接受标准。"""
    return t(
        lang,
        "干扰组分的响应不应超过待测物定量下限响应的 20%，并不高于定量下限样品中内标响应的 5%。",
        "Responses detected and attributable to interfering components should not be more than 20% of the "
        "analyte response at the LLOQ and not more than 5% of the IS response in the LLOQ sample.",
    )


def criteria_linearity_m10(lang: Optional[str]) -> str:
    """ICH M10 校准曲线（线性）接受标准。"""
    return t(
        lang,
        "除 LLOQ 外，校正标样的回算浓度应在标示值的 ±15% 以内，LLOQ 应在 ±20% 范围内。"
        "至少 75% 且不少于 6 个浓度水平的校正标样应满足该标准。"
        "如果采用的校正标样浓度超过 6 个且其中一个不满足标准，则应该拒绝该校正标样，"
        "重新计算不含该点的校准曲线并进行新的回归分析。",
        "The back-calculated concentrations of the calibration standards should be within ±15% of the "
        "nominal value, except for the LLOQ for which it should be within ±20%. At least 75% of the "
        "calibration standard concentrations, which should include a minimum of six concentration levels, "
        "should fulfill these criteria. If more than six calibration standard levels are used and one of "
        "the calibration standards does not meet the criteria, this calibration standard should be "
        "rejected and the calibration curve without this calibration standard should be reevaluated, and "
        "a new regression analysis performed.",
    )


def criteria_qc_accuracy_precision(lang: Optional[str]) -> str:
    """ICH M10 准确度与精密度（分析批内/批间 QC）接受标准。"""
    return t(
        lang,
        "除 LLOQ 外，每个浓度水平质控样品的准确度应在标示值的 ±15% 以内，LLOQ 的准确度应在标示值的 ±20% 以内。"
        "除 LLOQ 外，每个浓度水平质控样品的精密度（％CV）不应超过 15%，LLOQ 的精密度不应超过 20%。",
        "The accuracy at each concentration level should be within ±15% of the nominal concentration, "
        "except at the LLOQ, where it should be within ±20%. The precision (%CV) of the concentrations "
        "determined at each level should not exceed 15%, except at the LLOQ, where it should not exceed 20%.",
    )


def criteria_carryover(lang: Optional[str]) -> str:
    """ICH M10 残留（Carryover）接受标准。"""
    return t(
        lang,
        "在 ULOQ 之后的空白样品中的残留应不超过 LLOQ 样品中待测物响应的 20% 和内标响应的 5%。",
        "Carryover in the blank samples following the highest calibration standard should not be greater "
        "than 20% of the analyte response at the LLOQ and 5% of the response for the IS.",
    )


def criteria_dilution_integrity(lang: Optional[str]) -> str:
    """ICH M10 稀释可靠性（DQC）接受标准。"""
    return t(
        lang,
        "稀释质控的平均准确度应在标示值的 ±15% 之内，精密度（%CV）不应超过 15%。",
        "The mean accuracy of the dilution QCs should be within ±15% of the nominal concentration "
        "and the precision (%CV) should not exceed 15%.",
    )


def criteria_matrix_effect(lang: Optional[str]) -> str:
    """ICH M10 基质效应接受标准。"""
    return t(
        lang,
        "对于每一个来源/批次的基质，准确度应在真实浓度的 ±15% 以内，"
        "并且精密度（变异系数百分比，％CV）不应大于 15%。",
        "For each individual matrix sources/lots evaluated, the accuracy should be within ±15% of the "
        "nominal concentration and the precision (percent coefficient of variation (%CV)) should not be "
        "greater than 15%.",
    )


def criteria_zero_concentration(lang: Optional[str]) -> str:
    """ICH M10 零浓度样品接受标准。"""
    return t(
        lang,
        "待测物组分的响应不应高于待测物定量下限响应的 20%。",
        "Responses attributable to the analyte should not be more than 20% of the analyte "
        "response at the LLOQ.",
    )


def criteria_stability_baseline(lang: Optional[str]) -> str:
    """ICH M10 稳定性比较基准（新鲜基准 LQC/HQC）接受标准。"""
    return t(
        lang,
        "每一浓度的均值应在真实浓度的 ±15% 范围内。",
        "The mean concentration at each QC level should be within ±15% of the nominal concentration.",
    )


def criteria_batch3_stability_display_m10(lang: Optional[str]) -> str:
    """Batch3 短期/冻融/长期稳定性展示小节说明（M10 无具体数值标准）。"""
    return t(
        lang,
        "M10未设定具体标准，请自行判断是否具备相应的稳定性。",
        "M10 does not establish specific acceptance criteria; please determine whether the "
        "corresponding stability has been demonstrated.",
    )


def m10_acceptance_criteria_heading(lang: Optional[str]) -> str:
    return t(lang, "M10接受标准：", "M10 acceptance criteria:")


def _linear_axis_short_name(raw: Optional[str], default: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return default
    for sep in ("（", "("):
        if sep in s:
            x = s.split(sep, 1)[0].strip()
            return x if x else default
    return s


def _linear_en_ylabel(analyte: str, is_name: str) -> str:
    """英文纵轴：固定两行 — Peak area ratio + (A/B)；过长时靠字号/边距适配。"""
    a = _linear_axis_short_name(analyte, "Analyte")
    b = _linear_axis_short_name(is_name, "IS")
    return f"Peak area ratio\n({a}/{b})"


def linear_calibration_figure_labels(
    lang: Optional[str],
    *,
    analyte_display: Optional[str] = None,
    is_display: Optional[str] = None,
) -> dict[str, str]:
    if normalize_lang(lang) == "en":
        ylabel = _linear_en_ylabel(analyte_display or "", is_display or "")
    else:
        a = _linear_axis_short_name(analyte_display, "待测物")
        b = _linear_axis_short_name(is_display, "内标")
        ylabel = f"{a}峰面积/{b}峰面积"
    return {
        "fit_line": t(lang, "拟合直线", "Fitted line"),
        "calibration_point": t(lang, "校准点", "Calibration standard"),
        "excluded_point": t(lang, "已剔除校准点", "Excluded calibration standard"),
        "xlabel": t(lang, "真实浓度 (μg/mL)", "Nominal concentration (μg/mL)"),
        "ylabel": ylabel,
        "ols_unweighted": t(lang, "无权重（普通最小二乘）", "OLS (unweighted)"),
    }


def qual_count_label(lang: Optional[str], key: str) -> str:
    if normalize_lang(lang) != "en":
        return key
    mapping = {
        "库匹配命中数": "Library matches",
        "未匹配数": "Unmatched features",
        "库匹配命中比例": "Match ratio",
        "Level I 总行数": "Level I rows",
        "Level I 总化合物种数": "Level I unique compounds",
        "Level I 总峰数": "Level I peaks",
        "样本提取峰数": "Sample peaks extracted",
        "背景提取峰数": "Background peaks extracted",
        "背景扣除后峰数": "Peaks after background subtraction",
        "背景扣除后含MS2峰数": "Peaks with MS2 after background subtraction",
        "背景扣除后无MS2峰数": "Peaks without MS2 after background subtraction",
        "背景扣除后含MS2的峰占比": "MS2 peak fraction after background subtraction",
        "文件夹模式输入文件数": "Folder-mode input files",
        "文件夹模式提取峰数": "Folder-mode extracted peaks",
        "合并表总行数": "Combined table rows",
        "合并表化合物种数": "Combined unique compounds",
        "POS/NEG 同时命中行数": "POS/NEG both matched rows",
        "仅 POS 命中行数": "POS-only matched rows",
        "仅 NEG 命中行数": "NEG-only matched rows",
    }
    if key.startswith("level ") and key.endswith(" 命中数"):
        return key.replace(" 命中数", " hits")
    return mapping.get(key, key)


def combined_summary_label(lang: Optional[str], key: str) -> str:
    return qual_count_label(lang, key)


def build_agent_report_labels(lang: Optional[str]) -> dict[str, str]:
    return {
        "html_lang": "en" if normalize_lang(lang) == "en" else "zh-CN",
        "auto_generated": t(lang, "由 MS Agent 自动生成。", "Auto-generated by MS Agent."),
        "notes_heading": t(lang, "备注/告警", "Notes / warnings"),
        "ai_summary_heading": t(lang, "AI 总结分析", "AI summary"),
        "ai_summary_hint": t(
            lang,
            "说明：该段落由大语言模型根据本次分析的结构化摘要生成，仅供参考。",
            "This section was generated by an LLM from structured run metadata; for reference only.",
        ),
        "mrm_matrix_heading": t(
            lang,
            "MRM 定量矩阵（transition × sample，best peak area）",
            "MRM quant matrix (transition × sample, best peak area)",
        ),
        "quant_qc_heading": t(lang, "外部定量表（Quant）QC", "External quant table — QC"),
        "quant_diff_heading": t(
            lang,
            "外部定量表（Quant）两组差异（展示前 200 行）",
            "External quant table — two-group diff (first 200 rows)",
        ),
        "untargeted_heading": t(
            lang,
            "无靶向特征矩阵（feature × sample，area）",
            "Untargeted feature matrix (feature × sample, area)",
        ),
        "qual_summary_heading": t(lang, "外部定性鉴定（Qual）汇总", "External qualitative ID (Qual) summary"),
        "key_stats": t(lang, "关键统计", "Key statistics"),
        "top_hits": t(lang, "Top 命中（展示前 200 行）", "Top hits (first 200 rows)"),
        "qual_flow_stats": t(lang, "定性流程统计", "Qualitative workflow statistics"),
        "qual_sample_stats": t(lang, "样本情况", "Sample overview"),
        "qual_match_stats": t(lang, "鉴定情况", "Identification overview"),
        "qual_level1_stats": t(lang, "Level I 置信度情况", "Level I confidence overview"),
        "qual_npclassifier_stats": t(lang, "高置信度化合物情况", "High-confidence compound overview"),
        "qual_all_heading": t(lang, "库比对结果（分页显示，每页 10 行）", "Library matches (paginated, 10 rows/page)"),
        "qual_nomatch_heading": t(lang, "未匹配结果（分页显示，每页 10 行）", "Unmatched results (paginated, 10 rows/page)"),
        "extra_figures_heading": t(lang, "额外图表（Quant/Qual）", "Additional figures (Quant/Qual)"),
        "generated_at": t(lang, "生成时间：", "Generated at: "),
        "pager_prev": t(lang, "上一页", "Previous"),
        "pager_next": t(lang, "下一页", "Next"),
        "pager_info": t(lang, "第 {page}/{total_pages} 页，共 {rows} 行", "Page {page}/{total_pages}, {rows} rows"),
        "zoom_alt": t(lang, "放大图", "Zoomed image"),
    }


def build_combined_report_labels(lang: Optional[str]) -> dict[str, str]:
    return {
        "html_lang": "en" if normalize_lang(lang) == "en" else "zh-CN",
        "subtitle": t(
            lang,
            "combined_result 专用报告（独立模板）。生成时间：",
            "Combined-result report (dedicated template). Generated at: ",
        ),
        "files_links": t(lang, "文件与链接", "Files & links"),
        "combined_table": t(lang, "合并表：", "Combined table: "),
        "pos_report": t(lang, "POS 报告：", "POS report: "),
        "neg_report": t(lang, "NEG 报告：", "NEG report: "),
        "open_link": t(lang, "打开", "Open"),
        "summary_heading": t(lang, "统计摘要", "Summary"),
        "total_rows": t(lang, "总行数", "Total rows"),
        "matched_hint": t(
            lang,
            "说明：matched/pos_only/neg_only 的判定由程序按列是否同时存在 POS_Identity 与 NEG_Identity（非空）计算。",
            "matched / pos_only / neg_only are computed from non-empty POS_Identity and NEG_Identity columns.",
        ),
        "notes_heading": t(lang, "备注/告警", "Notes / warnings"),
        "none": t(lang, "无", "None"),
        "figures_heading": t(lang, "图表", "Figures"),
        "table_preview": t(
            lang,
            "表格预览（前 {preview} 行 / 共 {total} 行）",
            "Table preview (first {preview} of {total} rows)",
        ),
        "pager_prev": t(lang, "上一页", "Previous"),
        "pager_next": t(lang, "下一页", "Next"),
        "pager_info": t(lang, "第 {page}/{total_pages} 页，共 {rows} 行", "Page {page}/{total_pages}, {rows} rows"),
    }


def build_qual_count_sections(counts: Optional[dict], lang: Optional[str]) -> list[dict[str, Any]]:
    """将 qual_counts 中文键分组为模板可渲染的节。"""
    if not counts:
        return []
    labels = build_agent_report_labels(lang)
    sample_keys = [
        "样本提取峰数",
        "背景提取峰数",
        "背景扣除后峰数",
        "背景扣除后含MS2峰数",
        "背景扣除后无MS2峰数",
        "背景扣除后含MS2的峰占比",
        "文件夹模式输入文件数",
        "文件夹模式提取峰数",
    ]
    match_keys = [
        "库匹配命中数",
        "未匹配数",
        "库匹配命中比例",
        "level I 命中数",
        "level II 命中数",
        "level III 命中数",
    ]
    level1_keys = ["Level I 总行数", "Level I 总化合物种数", "Level I 总峰数"]

    def _items(keys: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k in keys:
            if k in counts:
                out.append({"label": qual_count_label(lang, k), "value": counts[k]})
        for k, v in counts.items():
            if k.startswith("level ") and k.endswith(" 命中数") and k not in keys:
                out.append({"label": qual_count_label(lang, k), "value": v})
        return out

    sections: list[dict[str, Any]] = []
    sample_items = _items(sample_keys)
    if sample_items:
        sections.append({"title": labels["qual_sample_stats"], "entries": sample_items})
    match_items = _items(match_keys)
    if match_items:
        sections.append({"title": labels["qual_match_stats"], "entries": match_items})
    level1_items = _items(level1_keys)
    if level1_items:
        sections.append({"title": labels["qual_level1_stats"], "entries": level1_items})
    if "NPClassifier_pathway_Top5" in counts:
        sections.append(
            {
                "title": labels["qual_npclassifier_stats"],
                "entries": [],
                "npclassifier_top5": counts["NPClassifier_pathway_Top5"],
            }
        )
    return sections


def localize_summary_dict(summary: Optional[dict], lang: Optional[str]) -> dict[str, Any]:
    if not summary:
        return {}
    return {combined_summary_label(lang, str(k)): v for k, v in summary.items()}


def build_plan_message(
    decision: PlanDecision,
    lang: Optional[str],
    *,
    out_base: Optional[Path] = None,
    base_dir: Optional[Path] = None,
) -> str:
    lang_n = normalize_lang(lang)
    analysis_desc = str(getattr(decision, "analysis", "") or "qc_only").strip().lower()
    plan_mode = str(getattr(decision, "mode", "NEG")).strip().upper()
    mode_desc = ion_mode_label(lang_n, plan_mode)
    sample_files = decision.sample_files if decision.sample_files else ["(auto)" if lang_n == "en" else "(自动推断)"]
    bg_files = decision.background_files if decision.background_files else ["(auto)" if lang_n == "en" else "(自动推断)"]
    sample_desc = ", ".join(Path(str(f)).name for f in sample_files)
    bg_desc = ", ".join(Path(str(f)).name for f in bg_files)
    reason_l = t(lang_n, "选择理由", "Rationale")

    if analysis_desc == "qual":
        denova_enabled = bool(getattr(decision, "qual_denova", False))
        denova_files = list(getattr(decision, "qual_denova_files", None) or [])
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: {analysis_desc}\n"
                f"  • Ion mode: {mode_desc}\n"
                f"  • Sample file(s): {sample_desc}\n"
                f"  • Background file(s): {bg_desc}\n"
                f"  • De novo ID: {'enabled (SIRIUS)' if denova_enabled else 'disabled'}\n"
                f"  • Library matching: Level I (direct matching)\n"
                f"  • Pipeline: {'SIRIUS formulas -> fingerprints -> write-summaries' if denova_enabled else 'feature extraction -> background subtraction -> database matching'}\n"
                f"  • {reason_l}: {decision.reason}"
            )
            if denova_enabled and denova_files:
                plan_msg += "\n  • De novo input file(s): " + ", ".join(Path(str(f)).name for f in denova_files)
        else:
            plan_msg = (
                f"  • 分析类型：{analysis_desc}\n"
                f"  • 模式选择：{mode_desc}模式\n"
                f"  • 样本文件：{sample_desc}\n"
                f"  • 背景文件：{bg_desc}\n"
                f"  • de novo 谱图鉴别：{'启用（SIRIUS）' if denova_enabled else '关闭'}\n"
                f"  • 库比对：Level I（direct matching）\n"
                f"  • 执行流程：{'SIRIUS formulas -> fingerprints -> write-summaries' if denova_enabled else '特征提取 -> 背景扣除 -> 数据库比对'}\n"
                f"  • {reason_l}：{decision.reason}"
            )
            if denova_enabled and denova_files:
                plan_msg += "\n  • de novo 输入文件：" + ", ".join(Path(str(f)).name for f in denova_files)
    elif analysis_desc == "quant":
        qroot_disp = (decision.quant_data_root or "").strip() or t(lang_n, "（未返回或未匹配候选）", "(not returned or no candidate match)")
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: {analysis_desc}\n"
                f"  • Quant data_root (relative to project root): {qroot_disp}\n"
                f"  • {reason_l}: {decision.reason}"
            )
            if decision.sample_files or decision.background_files:
                plan_msg += (
                    f"\n  • Note: LLM also returned mzML list fields (usually from qual candidates; "
                    f"this workflow uses Batch folders under data_root); sample={sample_desc}, background={bg_desc}"
                )
        else:
            plan_msg = (
                f"  • 分析类型：{analysis_desc}\n"
                f"  • 定量 data_root（相对项目根；可为「多 Batch 父目录」或「单个 BatchN 文件夹」）：{qroot_disp}\n"
                f"  • {reason_l}：{decision.reason}"
            )
            if decision.sample_files or decision.background_files:
                plan_msg += (
                    f"\n  • 备注：LLM 同时返回了 mzML 列表字段（通常来自「input_data/qual_data」候选，"
                    f"本流程以 data_root 下 Batch 为准）；样本={sample_desc}，背景={bg_desc}"
                )
    elif analysis_desc == "quant_pk":
        pk_sch = str(getattr(decision, "pk_scheme_xlsx", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        pk_root_d = str(getattr(decision, "pk_data_root", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: quant_pk (quantitative PK / PKBatch, not methodology validation)\n"
                f"  • pk_scheme_xlsx (PK scheme dir): {pk_sch}\n"
                f"  • pk_data_root (PK data dir): {pk_root_d}\n"
                f"  • MRM & linear weight: read at runtime from PK analysis input template.xlsx \n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：quant_pk（定量域 / PKBatch 药代，非方法学验证）\n"
                f"  • pk_scheme_xlsx（PK上样方案/）：{pk_sch}\n"
                f"  • pk_data_root（PK数据/）：{pk_root_d}\n"
                f"  • MRM 与线性拟合权重：运行时将自「PK分析输入模板.xlsx」读取，无需在 plan JSON 中填写\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "pk_plan_generate":
        pk_in = str(getattr(decision, "pk_plan_input_xlsx", "") or "").strip() or t(lang_n, "（自动或未指定）", "(auto or unspecified)")
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: pk_plan_generate (PK injection scheme only)\n"
                f"  • pk_plan_input_xlsx: {pk_in}\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：pk_plan_generate（定量域 / 仅 PK上样方案.py + 批模板，不经方法学 batch）\n"
                f"  • pk_plan_input_xlsx：{pk_in}\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "qual_novel":
        xlsx_in = str(getattr(decision, "qual_novel_input_xlsx", "") or "").strip() or t(
            lang_n, "（自动或未指定）", "(auto or unspecified)"
        )
        domain = str(getattr(decision, "qual_novel_domain", "") or "").strip() or "auto"
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: qual_novel (novel compound xlsx annotation)\n"
                f"  • qual_novel_input_xlsx: {xlsx_in}\n"
                f"  • qual_novel_domain: {domain}\n"
                f"  • Output: --out/qual_denova/\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：qual_novel（新化合物 / 未知图谱系统注释）\n"
                f"  • qual_novel_input_xlsx：{xlsx_in}\n"
                f"  • qual_novel_domain：{domain}\n"
                f"  • 输出目录：--out/qual_denova/\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "lcms_params":
        dam_t = str(getattr(decision, "lcms_params_dam_template", "") or "").strip() or t(
            lang_n,
            "（默认定量 LC-MSMS_quant_template.dam；定性 IDA_POS.dam/IDA_NEG.dam）",
            "(default quant LC-MSMS_quant_template.dam; qual IDA_POS.dam/IDA_NEG.dam)",
        )
        method_text = str(getattr(decision, "lcms_method_text", "") or "").strip()
        if method_text:
            params_src = t(lang_n, "方法学文本（优先）", "method text (preferred)")
        else:
            params_src = str(getattr(decision, "lcms_params_csv", "") or "").strip() or t(
                lang_n,
                "（默认定量 quan_params_input.csv；定性 qual_params_input.csv）",
                "(default quant quan_params_input.csv; qual qual_params_input.csv)",
            )
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: lcms_params (Shimadzu .dam method generation)\n"
                f"  • lcms_params_dam_template: {dam_t}\n"
                f"  • params source: {params_src}\n"
                f"  • Output: --out/LCMS_Parameters/\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：lcms_params（液质仪器方法参数 / 生成 .dam）\n"
                f"  • lcms_params_dam_template：{dam_t}\n"
                f"  • 参数来源：{params_src}\n"
                f"  • 输出目录：--out/LCMS_Parameters/\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "lcms_sequence":
        seq_csv = str(getattr(decision, "lcms_sequence_csv", "") or "").strip() or t(
            lang_n,
            "（默认 sequence_settings/sequence_input.csv）",
            "(default sequence_settings/sequence_input.csv)",
        )
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: lcms_sequence (SCIEX Analyst .dab sequence generation)\n"
                f"  • lcms_sequence_csv: {seq_csv}\n"
                f"  • Output: --out/LCMS_Sequence/\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：lcms_sequence（SCIEX Analyst 进样序列 / 生成 .dab）\n"
                f"  • lcms_sequence_csv：{seq_csv}\n"
                f"  • 输出目录：--out/LCMS_Sequence/\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "isr_plan_generate":
        isr_in = str(getattr(decision, "isr_plan_input_xlsx", "") or "").strip() or t(lang_n, "（自动或未指定）", "(auto or unspecified)")
        isr_csv = str(getattr(decision, "isr_pk_curve_data", "") or "").strip() or t(lang_n, "（自动或未指定）", "(auto or unspecified)")
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: isr_plan_generate (ISR injection scheme only)\n"
                f"  • isr_plan_input_xlsx: {isr_in}\n"
                f"  • isr_pk_curve_data: {isr_csv}\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：isr_plan_generate（定量域 / 仅 ISR上样方案.py + ISR 批模板）\n"
                f"  • isr_plan_input_xlsx：{isr_in}\n"
                f"  • isr_pk_curve_data：{isr_csv}\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "quant_isr":
        isr_sch = str(getattr(decision, "isr_scheme_xlsx", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        isr_root_d = str(getattr(decision, "isr_data_root", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: quant_isr (ISR re-analysis)\n"
                f"  • isr_scheme_xlsx: {isr_sch}\n"
                f"  • isr_data_root: {isr_root_d}\n"
                f"  • MRM & linear weight: read at runtime from PK analysis input template.xlsx\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：quant_isr（定量域 / ISR 上样再分析）\n"
                f"  • isr_scheme_xlsx：{isr_sch}\n"
                f"  • isr_data_root：{isr_root_d}\n"
                f"  • MRM 与线性拟合权重：运行时将自「PK分析输入模板.xlsx」（与 ISR 进样方案相邻目录检索，文件名同 PK）读取\n"
                f"  • {reason_l}：{decision.reason}"
            )
    elif analysis_desc == "methodology":
        mpath_disp = (decision.methodology_path or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        mtd = str(getattr(decision, "methodology_task", "") or "").strip() or "plan_generate"
        min_xlsx = str(getattr(decision, "methodology_input_xlsx", "") or "").strip() or t(lang_n, "（自动或未指定）", "(auto or unspecified)")
        pk_root_d = str(getattr(decision, "pk_data_root", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
        meth_mc = bool(getattr(decision, "methodology_multicompound", False))
        meth_study_raw = str(getattr(decision, "methodology_study_parameters_xlsx", "") or "").strip()
        meth_scheme_raw = str(getattr(decision, "methodology_scheme_xlsx", "") or "").strip()
        unspec = t(lang_n, "（未指定）", "(unspecified)")
        not_found = t(lang_n, "（未找到）", "(not found)")
        meth_study_disp = meth_study_raw or unspec
        meth_scheme_disp = meth_scheme_raw or unspec
        if mtd == "plan_analyze" and out_base is not None:
            from ms_agent.methodology.methodology_plan_analyze_runner import (
                resolve_methodology_plan_analyze_paths,
            )

            scheme_hint = (
                (base_dir / meth_scheme_raw.replace("\\", "/")).resolve()
                if base_dir is not None and meth_scheme_raw
                else None
            )
            study_hint = (
                (base_dir / meth_study_raw.replace("\\", "/")).resolve()
                if base_dir is not None and meth_study_raw
                else None
            )
            resolved_scheme, resolved_study = resolve_methodology_plan_analyze_paths(
                out_base=out_base,
                output_language=lang_n,
                scheme_xlsx=scheme_hint,
                methodology_study_parameters_xlsx=study_hint,
                multicompound=meth_mc,
            )
            meth_scheme_disp = (
                resolved_scheme.as_posix()
                if resolved_scheme is not None and resolved_scheme.is_file()
                else not_found
            )
            meth_study_disp = (
                resolved_study.as_posix()
                if resolved_study is not None and resolved_study.is_file()
                else not_found
            )
        elif mtd != "plan_analyze":
            meth_study_disp = meth_scheme_disp = ""
        if lang_n == "en":
            mrm_line = (
                "  • MRM & linear weight: read from PK analysis input template.xlsx for pk_analyze\n"
                if mtd == "pk_analyze"
                else ""
            )
            plan_msg = (
                f"  • Analysis type: methodology validation\n"
                f"  • methodology_task: {mtd}\n"
            )
            if mtd == "plan_generate":
                plan_msg += (
                    f"  • methodology_input_xlsx: {min_xlsx}\n"
                    f"  • For PK injection tables use analysis=pk_plan_generate\n"
                )
            elif mtd == "pk_analyze":
                pk_sch = str(getattr(decision, "pk_scheme_xlsx", "") or "").strip() or t(lang_n, "（未指定）", "(unspecified)")
                plan_msg += (
                    f"  • pk_scheme_xlsx: {pk_sch}\n"
                    f"  • pk_data_root: {pk_root_d}\n"
                )
            else:
                plan_msg += (
                    f"  • methodology_study_parameters_xlsx: {meth_study_disp}\n"
                    f"  • methodology_scheme_xlsx: {meth_scheme_disp}\n"
                )
            plan_msg += (
                f"  • Methodology path: {mpath_disp}\n"
                f"{mrm_line}"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            mrm_line = (
                "  • MRM 与线性权重：pk_analyze 时自「PK分析输入模板.xlsx」读取（与 pk_scheme_xlsx 相邻目录）\n"
                if mtd == "pk_analyze"
                else ""
            )
            plan_msg = (
                f"  • 分析类型：方法学验证\n"
                f"  • methodology_task：{mtd}\n"
            )
            if mtd == "plan_generate":
                plan_msg += (
                    f"  • methodology_input_xlsx：{min_xlsx}\n"
                    f"  • 药代进样表请使用 analysis=pk_plan_generate（不经方法学 plan_generate）\n"
                )
            elif mtd == "pk_analyze":
                pk_sch = str(getattr(decision, "pk_scheme_xlsx", "") or "").strip() or "（未指定）"
                plan_msg += (
                    f"  • pk_scheme_xlsx（进样方案，PK上样方案/）：{pk_sch}\n"
                    f"  • pk_data_root（定量结果，PK数据/）：{pk_root_d}\n"
                )
            else:
                plan_msg += (
                    f"  • methodology_study_parameters_xlsx（结果分析输入模板）：{meth_study_disp}\n"
                    f"  • methodology_scheme_xlsx（进样方案）：{meth_scheme_disp}\n"
                )
            plan_msg += (
                f"  • 方法学路径：{mpath_disp}\n"
                f"{mrm_line}"
                f"  • {reason_l}：{decision.reason}"
            )
    else:
        if lang_n == "en":
            plan_msg = (
                f"  • Analysis type: {analysis_desc}\n"
                f"  • {reason_l}: {decision.reason}"
            )
        else:
            plan_msg = (
                f"  • 分析类型：{analysis_desc}\n"
                f"  • {reason_l}：{decision.reason}"
            )

    return plan_msg


def build_plan_note(decision: PlanDecision, lang: Optional[str]) -> str:
    """单行计划摘要，写入 run notes（与 build_plan_message 对应）。"""
    lang_n = normalize_lang(lang)
    analysis_desc = str(getattr(decision, "analysis", "") or "qc_only").strip().lower()
    plan_mode = str(getattr(decision, "mode", "NEG")).strip().upper()
    mode_desc = ion_mode_label(lang_n, plan_mode)
    sample_files = decision.sample_files if decision.sample_files else [t(lang_n, "(自动推断)", "(auto)")]
    bg_files = decision.background_files if decision.background_files else [t(lang_n, "(自动推断)", "(auto)")]
    sample_desc = ", ".join(Path(str(f)).name for f in sample_files)
    bg_desc = ", ".join(Path(str(f)).name for f in bg_files)
    prefix = t(lang_n, "分析计划：", "Analysis plan: ")
    unspec = t(lang_n, "（未指定）", "(unspecified)")
    auto_unspec = t(lang_n, "（自动或未指定）", "(auto or unspecified)")

    if analysis_desc == "qual":
        denova_enabled = bool(getattr(decision, "qual_denova", False))
        denova_on = t(lang_n, "启用", "enabled") if denova_enabled else t(lang_n, "关闭", "disabled")
        return (
            f"{prefix}analysis={analysis_desc}, "
            f"{t(lang_n, '模式', 'mode')}={mode_desc}, "
            f"{t(lang_n, '样本', 'sample')}={sample_desc}, "
            f"{t(lang_n, '背景', 'background')}={bg_desc}, "
            f"de novo={denova_on}, "
            f"{t(lang_n, '库比对=Level I（direct matching）', 'library matching=Level I (direct matching)')}"
        )
    if analysis_desc == "quant":
        qroot_disp = (decision.quant_data_root or "").strip() or t(
            lang_n, "（未返回或未匹配候选）", "(not returned or no candidate match)"
        )
        return (
            f"{prefix}analysis={analysis_desc}, "
            f"{t(lang_n, '定量 data_root（相对项目根）', 'quant data_root (rel. project root)')}={qroot_disp}"
        )
    if analysis_desc == "quant_pk":
        pk_sch = str(getattr(decision, "pk_scheme_xlsx", "") or "").strip() or unspec
        pk_root_d = str(getattr(decision, "pk_data_root", "") or "").strip() or unspec
        return (
            f"{prefix}analysis=quant_pk "
            f"({t(lang_n, '定量·药代', 'quant PK')}), "
            f"pk_scheme_xlsx={pk_sch}, pk_data_root={pk_root_d}"
        )
    if analysis_desc == "pk_plan_generate":
        pk_in = str(getattr(decision, "pk_plan_input_xlsx", "") or "").strip() or auto_unspec
        return (
            f"{prefix}analysis=pk_plan_generate "
            f"({t(lang_n, '药代进样/上样方案', 'PK injection scheme')}), "
            f"pk_plan_input_xlsx={pk_in}"
        )
    if analysis_desc == "qual_novel":
        xlsx_in = str(getattr(decision, "qual_novel_input_xlsx", "") or "").strip() or auto_unspec
        domain = str(getattr(decision, "qual_novel_domain", "") or "").strip() or "auto"
        return (
            f"{prefix}analysis=qual_novel "
            f"({t(lang_n, '新化合物鉴别', 'novel compound ID')}), "
            f"qual_novel_input_xlsx={xlsx_in}, qual_novel_domain={domain}"
        )
    if analysis_desc == "lcms_params":
        dam_t = str(getattr(decision, "lcms_params_dam_template", "") or "").strip() or auto_unspec
        method_text = str(getattr(decision, "lcms_method_text", "") or "").strip()
        if method_text:
            params_src = t(lang_n, "method_text", "method_text")
        else:
            params_src = str(getattr(decision, "lcms_params_csv", "") or "").strip() or auto_unspec
        return (
            f"{prefix}analysis=lcms_params "
            f"({t(lang_n, '液质仪器方法参数', 'LCMS method parameters')}), "
            f"lcms_params_dam_template={dam_t}, params_source={params_src}"
        )
    if analysis_desc == "lcms_sequence":
        seq_csv = str(getattr(decision, "lcms_sequence_csv", "") or "").strip() or t(
            lang_n,
            "（默认 sequence_input.csv）",
            "(default sequence_input.csv)",
        )
        if lang_n == "en":
            return (
                f"{prefix}analysis=lcms_sequence "
                f"(SCIEX Analyst injection sequence), "
                f"lcms_sequence_csv={seq_csv}, output=--out/LCMS_Sequence/"
            )
        return (
            f"{prefix}analysis=lcms_sequence "
            f"({t(lang_n, 'SCIEX 进样序列', 'SCIEX injection sequence')}), "
            f"lcms_sequence_csv={seq_csv}，输出目录=--out/LCMS_Sequence/"
        )
    if analysis_desc == "isr_plan_generate":
        isr_in = str(getattr(decision, "isr_plan_input_xlsx", "") or "").strip() or auto_unspec
        isr_csv = str(getattr(decision, "isr_pk_curve_data", "") or "").strip() or auto_unspec
        return (
            f"{prefix}analysis=isr_plan_generate "
            f"({t(lang_n, 'ISR 进样/上样方案', 'ISR injection scheme')}), "
            f"isr_plan_input_xlsx={isr_in}, isr_pk_curve_data={isr_csv}"
        )
    if analysis_desc == "quant_isr":
        isr_sch = str(getattr(decision, "isr_scheme_xlsx", "") or "").strip() or unspec
        isr_root_d = str(getattr(decision, "isr_data_root", "") or "").strip() or unspec
        return (
            f"{prefix}analysis=quant_isr "
            f"({t(lang_n, 'ISR 再分析', 'ISR reanalysis')}), "
            f"isr_scheme_xlsx={isr_sch}, isr_data_root={isr_root_d}"
        )
    if analysis_desc == "methodology":
        mtd = str(getattr(decision, "methodology_task", "") or "").strip() or "plan_generate"
        mpath_disp = (decision.methodology_path or "").strip() or unspec
        return (
            f"{prefix}analysis={t(lang_n, '方法学验证', 'methodology validation')}, "
            f"methodology_task={mtd}, "
            f"{t(lang_n, '方法学路径', 'methodology path')}={mpath_disp}"
        )
    reason_l = t(lang_n, "理由", "reason")
    return f"{prefix}analysis={analysis_desc}, {reason_l}={decision.reason}"
