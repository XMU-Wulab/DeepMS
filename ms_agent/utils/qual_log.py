"""定性 / 合并报告 / 通用 run notes 双语文案。"""

from __future__ import annotations

from typing import Optional

from ms_agent.utils.i18n import t


def ql(lang: Optional[str], zh: str, en: str) -> str:
    return t(lang, zh, en)


def llm_category_read_fail(lang: Optional[str], err: str) -> str:
    return ql(lang, f"llm-category: 无法读取类别指令文件：{err}", f"llm-category: failed to read category file: {err}")


def subprocess_both_split(lang: Optional[str], mode: str, n: int) -> str:
    return ql(
        lang,
        f"子流程（BOTH 拆分）：analysis=qual，mode={mode}，mzML 数={n}",
        f"Sub-process (BOTH split): analysis=qual, mode={mode}, mzML count={n}",
    )


def llm_plan_file_fail(lang: Optional[str], err: str) -> str:
    return ql(lang, f"llm-plan: 无法读取计划文本文件：{err}", f"llm-plan: failed to read plan file: {err}")


def llm_plan_stdin_fail(lang: Optional[str], err: str) -> str:
    return ql(lang, f"llm-plan: 无法从标准输入读取计划文本：{err}", f"llm-plan: failed to read plan from stdin: {err}")


def llm_plan_selected_no_match(lang: Optional[str]) -> str:
    return ql(
        lang,
        "llm-plan: LLM 指定了 selected_files，但当前无匹配 mzML；将按 analysis 类型继续（如定量目录模式）。",
        "llm-plan: LLM selected_files had no matching mzML; continuing per analysis type (e.g. quant directory mode).",
    )


def llm_plan_quant_sample_filter(lang: Optional[str], names: str) -> str:
    return ql(
        lang,
        f"llm-plan(quant): 已按 sample_files 文件名筛选输入：{names}",
        f"llm-plan(quant): filtered inputs by sample_files: {names}",
    )


def qual_denova_out(lang: Optional[str], path: str) -> str:
    return ql(lang, f"qual-denova: SIRIUS 输出目录：{path}", f"qual-denova: SIRIUS output directory: {path}")


def category_llm_mode(lang: Optional[str], mode: str) -> str:
    return ql(
        lang,
        f"category-llm: 模式选择={mode}（来自 LLM category 决策）",
        f"category-llm: mode={mode} (from LLM category decision)",
    )


def category_llm_parse_fail(lang: Optional[str], err: str) -> str:
    return ql(lang, f"category-llm: 模式解析失败（已忽略）：{err}", f"category-llm: mode parse failed (ignored): {err}")


def mode_from_category_llm(lang: Optional[str], mode: str) -> str:
    return ql(
        lang,
        f"mode: 使用 category LLM 返回的模式：{mode}",
        f"mode: using mode from category LLM: {mode}",
    )


def qual_run_scope(lang: Optional[str], scope: str) -> str:
    return ql(
        lang,
        f"qual: LLM 运行范围决策={scope}。",
        f"qual: LLM run scope decision={scope}.",
    )


def combined_exists(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"combined: 合并结果已存在：{path}",
        f"combined: merged result already exists: {path}",
    )


def combined_npclassifier_counts(lang: Optional[str], path: str, *, regenerated: bool = False) -> str:
    verb = "已补生成" if regenerated else "已生成"
    verb_en = "regenerated" if regenerated else "generated"
    return ql(
        lang,
        f"combined: {verb} NPClassifier pathway 统计表（基于 combined_result.csv）：{path}",
        f"combined: {verb_en} NPClassifier pathway counts table (from combined_result.csv): {path}",
    )


def combined_npclassifier_fig(lang: Optional[str], path: str, *, regenerated: bool = False) -> str:
    verb = "已补生成" if regenerated else "已生成"
    verb_en = "regenerated" if regenerated else "generated"
    return ql(
        lang,
        f"combined: {verb} NPClassifier pathway 分布图（基于 combined_result.csv）：{path}",
        f"combined: {verb_en} NPClassifier pathway bar chart (from combined_result.csv): {path}",
    )


def combined_npclassifier_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"combined: 生成 NPClassifier pathway 分布图失败（已忽略）：{err}",
        f"combined: NPClassifier pathway chart failed (ignored): {err}",
    )


def combined_script_missing(lang: Optional[str]) -> str:
    return ql(
        lang,
        "combined: 未找到 ms_agent/r_scripts/qual_combind_different_mode.R，已跳过合并。",
        "combined: qual_combind_different_mode.R not found; merge skipped.",
    )


def combined_merge_ok(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"combined: 已合并 POS/NEG 结果：{path}",
        f"combined: merged POS/NEG results: {path}",
    )


def combined_merge_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"combined: 合并 POS/NEG 结果失败（已忽略）：{err}",
        f"combined: merge POS/NEG failed (ignored): {err}",
    )


def combined_table_file(lang: Optional[str], path: str) -> str:
    return ql(lang, f"combined: 表文件：{path}", f"combined: table file: {path}")


def combined_match_rule(lang: Optional[str]) -> str:
    return ql(
        lang,
        "combined: matched 判定：同时存在 POS_Identity 与 NEG_Identity（非空）",
        "combined: matched = both POS_Identity and NEG_Identity non-empty",
    )


def output_dir_note(lang: Optional[str], path: str) -> str:
    return ql(lang, f"输出目录：{path}", f"Output directory: {path}")


def quant_no_result_csv(lang: Optional[str], batch: str) -> str:
    return ql(
        lang,
        f"quant: {batch} 下未找到 result1.csv/result2.csv，报告将无法展示该批次表格。",
        f"quant: result1.csv/result2.csv not found under {batch}; batch table omitted from report.",
    )


def quant_read_fail(lang: Optional[str], path: str, err: str) -> str:
    return ql(lang, f"quant: 读取 {path} 结果表失败：{err}", f"quant: failed to read results under {path}: {err}")


def quant_no_batch(lang: Optional[str]) -> str:
    return ql(
        lang,
        "未在定量 data_root 下发现可处理的 Batch（含 .mzML），报告无 MRM 表。",
        "No processable Batch (with .mzML) under quant data_root; no MRM table in report.",
    )


def qual_no_scripts(lang: Optional[str]) -> str:
    return ql(lang, "qual: 未提供任何定性 R 脚本，已跳过。", "qual: no qualitative R scripts configured; skipped.")


def qual_no_sample(lang: Optional[str]) -> str:
    return ql(lang, "qual: 未找到 sample mzML，已跳过 R 定性流程。", "qual: sample mzML not found; qual R pipeline skipped.")


def qual_reuse_four_methods(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 已复用既有四法库比对结果（ACS/CS/MS2DeepScore/Spec2Vec），后续继续生成 all.csv/nomatch.csv。",
        "qual: reused existing four-method library matching (ACS/CS/MS2DeepScore/Spec2Vec); continuing to all.csv/nomatch.csv.",
    )


def qual_folder_extract_fail(lang: Optional[str], name: str, err: str) -> str:
    return ql(
        lang,
        f"qual: 文件夹模式提峰失败（{name}），已忽略：{err}",
        f"qual: folder-mode extraction failed ({name}), ignored: {err}",
    )


def qual_folder_merge_ok(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 文件夹模式已完成批量提峰并合并为单表，后续直接库比对。",
        "qual: folder mode finished batch extraction and merge; proceeding to library matching.",
    )


def qual_folder_no_result(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 文件夹模式未产生可用提峰结果，已跳过后续定性。",
        "qual: folder mode produced no usable peaks; qualitative steps skipped.",
    )


def qual_sample_extract_ok(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 已对样本运行 qual_extract_script，并使用其输出作为后续输入。",
        "qual: ran qual_extract_script on sample; using output as downstream input.",
    )


def qual_sample_extract_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"qual: qual_extract_script（样本）运行失败，已忽略：{err}",
        f"qual: qual_extract_script (sample) failed, ignored: {err}",
    )


def qual_bg_extract_ok(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 已对背景运行 qual_extract_script，输出背景表。",
        "qual: ran qual_extract_script on background; background table written.",
    )


def qual_bg_extract_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"qual: qual_extract_script（背景）运行失败，已忽略：{err}",
        f"qual: qual_extract_script (background) failed, ignored: {err}",
    )


def qual_bg_cached(lang: Optional[str]) -> str:
    return ql(
        lang,
        "处理状态：背景扣除结果已存在，直接加载以加速分析。",
        "Status: background-subtracted table exists; loaded to speed up analysis.",
    )


def qual_bg_remove_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"qual: qual_background_remove 运行失败，已忽略：{err}",
        f"qual: qual_background_remove failed, ignored: {err}",
    )


def qual_folder_skip_bg(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 文件夹模式已启用，按需求跳过背景扣除，直接库比对。",
        "qual: folder mode enabled; skipping background subtraction per design.",
    )


def qual_no_background(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 未找到 background（文件名含 blank/background），跳过背景扣除。",
        "qual: no background file (blank/background in name); background subtraction skipped.",
    )


def qual_no_input_table(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 当前无可用输入表（qual_table.csv），跳过定性分析。",
        "qual: no usable input table (qual_table.csv); qualitative analysis skipped.",
    )


def qual_analysis_ran(lang: Optional[str]) -> str:
    return ql(lang, "qual: 已运行定性分析脚本。", "qual: qualitative analysis script completed.")


def qual_npclassifier_no_column(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: NPClassifier enriched 已存在，但缺少 NPClassifier_pathway 列，已跳过统计/绘图。",
        "qual: NPClassifier enriched exists but lacks NPClassifier_pathway column; stats/plot skipped.",
    )


def qual_npclassifier_read_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"qual: NPClassifier enriched 已存在但读取失败，已跳过统计/绘图：{err}",
        f"qual: failed to read existing NPClassifier enriched; stats/plot skipped: {err}",
    )


def qual_npclassifier_counts_csv(lang: Optional[str], path: str) -> str:
    return ql(
        lang,
        f"qual: 已生成 NPClassifier pathway 统计表：{path}",
        f"qual: wrote NPClassifier pathway counts table: {path}",
    )


def qual_npclassifier_fig(lang: Optional[str]) -> str:
    return ql(
        lang,
        "qual: 已生成 NPClassifier pathway 分布图（Level I 高置信度）。",
        "qual: generated NPClassifier pathway bar chart (Level I high confidence).",
    )


def qual_npclassifier_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"qual: NPClassifier 分类失败（已忽略，不影响报告生成）：{err}",
        f"qual: NPClassifier classification failed (ignored): {err}",
    )


def qual_analysis_fail(lang: Optional[str], err: str) -> str:
    return ql(lang, f"qual: 定性分析脚本运行失败：{err}", f"qual: qualitative analysis script failed: {err}")


def category_invalid(lang: Optional[str], cat: str) -> str:
    return ql(
        lang,
        f"category: 无效类别 {cat}（仅支持 7 类），已跳过。",
        f"category: invalid category {cat} (7 categories only); skipped.",
    )


def category_llm_no_category(lang: Optional[str]) -> str:
    return ql(
        lang,
        "category: LLM 未能确定类别，已跳过额外分析。",
        "category: LLM could not determine category; extra analysis skipped.",
    )


def category_mode_mismatch(lang: Optional[str], expected: str, actual: str) -> str:
    return ql(
        lang,
        f"category: LLM 指定模式为 {expected}，但当前运行模式为 {actual}，跳过 category 分析。",
        f"category: LLM mode {expected} but current run mode is {actual}; category analysis skipped.",
    )


def category_no_npclassifier(lang: Optional[str]) -> str:
    return ql(
        lang,
        "category: 未找到 NPClassifier enriched 结果（或为空），无法按类别统计/绘图。",
        "category: NPClassifier enriched result missing or empty; category stats/plot skipped.",
    )


def category_no_hits(lang: Optional[str], cat: str) -> str:
    return ql(
        lang,
        f"category: 类别 {cat} 未命中任何条目，已跳过 MS2 图展示。",
        f"category: category {cat} had no hits; MS2 figure display skipped.",
    )


def category_topn_fig(lang: Optional[str], topn: int) -> str:
    return ql(
        lang,
        f"category: 已请求生成 Top{topn} 的类别结果图（请在 qual_result/ 查看）。",
        f"category: requested Top{topn} category figures (see qual_result/).",
    )


def category_script_missing(lang: Optional[str]) -> str:
    return ql(
        lang,
        "category: 未找到 ms_agent/r_scripts/qual_additional_analysis.R，已跳过 MS2 图展示。",
        "category: qual_additional_analysis.R not found; MS2 figures skipped.",
    )


def category_eic_fail(lang: Optional[str], err: str) -> str:
    return ql(
        lang,
        f"category: 额外 EIC 分析失败（已忽略）：{err}",
        f"category: extra EIC analysis failed (ignored): {err}",
    )


def combined_skip_no_all(lang: Optional[str], pos_ok: bool, neg_ok: bool) -> str:
    return ql(
        lang,
        f"combined: 未找到 POS|NEG 的 qual_result/all.csv，已跳过合并。 POS={pos_ok} NEG={neg_ok}",
        f"combined: qual_result/all.csv missing for POS|NEG; merge skipped. POS={pos_ok} NEG={neg_ok}",
    )


def analysis_data_dir_note(lang: Optional[str], path: str) -> str:
    return ql(lang, f"分析数据目录：{path}", f"Analysis data directory: {path}")


def combined_title_suffix(lang: Optional[str]) -> str:
    return ql(lang, "（POS/NEG 合并）", " (POS/NEG combined)")

