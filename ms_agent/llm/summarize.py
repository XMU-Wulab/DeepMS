from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import json
import pandas as pd

from ms_agent.llm.client import LLMConfig, chat_completion
from ms_agent.utils.i18n import normalize_lang


def _df_head(df: Optional[pd.DataFrame], n: int = 12) -> list[dict]:
    if df is None or df.empty:
        return []
    return df.head(n).to_dict(orient="records")


def _mrm_matrix_for_prompt(df: Optional[pd.DataFrame], *, max_rows: int = 12, max_cols: int = 18) -> list[dict]:
    """宽表可能列很多，截断列数避免 JSON 过大。"""
    if df is None or df.empty:
        return []
    cols = list(df.columns)[:max_cols]
    return df[cols].head(max_rows).to_dict(orient="records")


def _safe_cols(df: Optional[pd.DataFrame], cols: list[str]) -> Optional[pd.DataFrame]:
    if df is None or df.empty:
        return None
    existing = [c for c in cols if c in df.columns]
    if not existing:
        return df
    return df[existing].copy()


def _summary_system_prompt(*, methodology_summary: bool, output_language: Optional[str]) -> str:
    lang = normalize_lang(output_language)
    if methodology_summary:
        if lang == "en":
            return (
                "You are a mass-spectrometry methodology documentation assistant. This run is "
                "**methodology validation** (e.g. plan_generate or plan_analyze), not the main MRM "
                "quant workflow or mzML-centric qualitative ID workflow.\n"
                "You will receive JSON (title, notes, has_quant, has_qual, etc.). Often has_quant=false "
                "and has_qual=false — **that is normal**.\n"
                "Write an English report conclusion in 3–4 short sections with brief headings:\n"
                "1) From **notes**, state what was actually completed (e.g. injection scheme xlsx, paths, failures).\n"
                "2) **Do not** focus on missing quant matrix, MRM, QC, diff tables, or qual matches as problems.\n"
                "3) **Do not** tell the user to run loading-result scripts or quant pipelines as required next steps.\n"
                "4) Keep it concise; plain text only (no Markdown code fences)."
            )
        return (
            "你是质谱实验/方法学文档助手。本次 run 为**方法学验证相关**（例如上样方案生成 plan_generate、或方法学说明 plan_analyze），"
            "不是 MRM 批量定量主流程，也不是以 mzML 为主的定性鉴定主流程。\n"
            "你将收到 JSON（含 title、notes、has_quant、has_qual 等）。多数情况下 has_quant=false、has_qual=false，**完全正常**。\n"
            "请输出一段中文报告结论，3-4 个小节、每节短标题，要求：\n"
            "1) 根据 **notes** 写清本次实际完成了什么（例如是否生成上样方案 xlsx、路径、失败原因若有）。\n"
            "2) **禁止**把全文重点放在「未出现定量矩阵、MRM、QC、差异表、定性匹配」上；不要把这些写成数据缺失、流程异常或必须补救的问题。\n"
            "3) **禁止**用单独章节或长段落引导用户去运行「methodology_injection_result_analysis.py」、配置定量批次、补跑定量管线；"
            "若必须提及后续工作，用一两句带过即可，且不要定性为「本次任务的必要步骤」。\n"
            "4) 不要反复解释「未执行某模块是预期行为」；简洁即可。\n"
            "输出纯文本（不要 Markdown 代码块）。"
        )

    if lang == "en":
        return (
            "You are a mass-spectrometry data analysis report assistant. You receive a structured summary "
            "(quant / qual / warnings). Write an English **report conclusion** with 3–5 short sections:\n"
            "1) Use sections as needed: Overview, Quant results, Data quality, Risks & recommendations. "
            "Use a Qualitative results section only when has_qual=true.\n"
            "2) Only discuss data that exists: has_quant=true means quant tables (MRM matrix, QC, diff); "
            "if has_quant=false, skip quant sections; if has_qual=false, skip qual sections.\n"
            "2a) has_qual=false is normal for MRM-only quant runs. Do **not** treat missing qual data as a defect.\n"
            "2b) mrm_matrix_head rows are MRM transitions; sample column is batch dir; peak column matches figure names.\n"
            "2c) Empty quant_qc_head / quant_diff_top with non-empty mrm_matrix_head is **normal** for this pipeline.\n"
            "3) When has_qual=true, use qual_counts; do not invent tables.\n"
            "4) When has_qual=true and qual_counts include MS2 peak stats, report them in the qual section.\n"
            "5) When has_qual=true and NPClassifier_pathway_Top5 exists, summarize pathway distribution for Level I.\n"
            "6) Focus issues on data actually produced and notes warnings; plain text only."
        )
    return (
        "你是质谱数据分析报告助手。你将收到一次分析的结构化摘要（定量/定性/告警）。"
        "请输出一段中文“报告结论”，要求：\n"
        "1) 分 3-5 个小节，每节用短标题；小节**按需**选用，例如：总体情况、定量结果、数据质量、风险与建议。"
        "仅当 has_qual=true 时才使用「定性结果」小节；has_qual=false 时不要设「定性结果」小节。\n"
        "2) 仅针对存在的数据展开：has_quant=true 表示存在定量相关表（含 MRM 矩阵 mrm_matrix_head、或 QC/差异表）；"
        "若 has_quant=false，就不要写定量小节；若 has_qual=false，就不要写定性小节。\n"
        "2a) **重要**：has_qual=false 表示本次任务未产出定性模块结果（常见于纯 MRM 定量）。"
        "此时**禁止**在「数据质量」「风险与建议」等任意小节中，把「无定性数据」「无法结构确认」「缺少库比对」等写成本次分析的缺陷、异常或必须补救的问题；"
        "不要建议用户「为完成本次报告而去补跑定性」，除非 JSON 的 notes 明确写了需要定性。\n"
        "2b) 若提供了 mrm_matrix_head：每一行是一条 MRM 离子对（precursor/product），数值列为各样品 PeakArea；"
        "列 sample 为批次目录名（如 Batch1，多批合并时区分来源）；列 peak（peak1、peak2…）与 figures 下「样品名-peak{n}.png」序号一致。\n"
        "2c) 当 has_quant 主要来自 MRM（mrm_matrix_head 非空）而 quant_qc_head、quant_diff_top 为空时，属于**正常**："
        "当前管线只生成 MRM 面积矩阵，不生成外部 QC/差异汇总表；**不得**将「QC 表空、差异表空」描述为仪器故障或流程失败。\n"
        "3) 仅当 has_qual=true 时：可结合 qual_counts 描述定性概况；不要杜撰不存在的表。\n"
        "4) 若 has_qual=true 且 qual_counts 中包含'背景扣除后含MS2峰数/背景扣除后无MS2峰数/背景扣除后含MS2的峰占比'，"
        "必须在定性小节明确写出三项：含MS2峰数、无MS2峰数、含MS2的峰占比（因为后续库比对仅针对含MS2特征）。\n"
        "5) 若 has_qual=true 且 qual_counts 中包含'NPClassifier_pathway_Top5'，必须在定性小节补充："
        "基于 Level I 结果的结构类别（pathway）分布概览（可引用 Top 几类），并说明 Level I 行数及去重后的化合物种数。\n"
        "6) 异常与建议应聚焦于**本次实际跑通并产出的数据**（如 MRM 中 NaN/缺失、notes 中的告警、进样或浓度问题）；"
        "不要将「未执行的模块」当作数据质量问题。\n"
        "输出用纯文本（不需要 Markdown 代码块）。"
    )


def _summary_user_prompt(payload: dict, *, output_language: Optional[str]) -> str:
    lang = normalize_lang(output_language)
    if lang == "en":
        return f"Run summary (JSON):\n{json.dumps(payload, ensure_ascii=False)}"
    return f"这是本次分析摘要（JSON）：\n{json.dumps(payload, ensure_ascii=False)}"


def build_summary_messages(
    *,
    project_title: str,
    notes: list[str],
    quant_qc: Optional[pd.DataFrame] = None,
    quant_diff: Optional[pd.DataFrame] = None,
    mrm_matrix: Optional[pd.DataFrame] = None,
    qual_summary: Optional[pd.DataFrame] = None,
    qual_top_hits: Optional[pd.DataFrame] = None,
    qual_counts: Optional[dict] = None,
    methodology_summary: bool = False,
    output_language: Optional[str] = "zh",
) -> List[Dict[str, str]]:
    """
    Construct a compact prompt that is robust and cheap to call.
    """
    q_qc_small = _safe_cols(quant_qc, ["sample", "total_signal", "n_detected", "missing_rate"])
    q_diff_small = _safe_cols(quant_diff, ["feature_id", "log2FC(A/B)", "p_value", "q_value", "mean_A", "mean_B"])

    has_mrm = mrm_matrix is not None and not mrm_matrix.empty
    has_qual_flag = bool(
        (qual_summary is not None and not qual_summary.empty)
        or (qual_top_hits is not None and not qual_top_hits.empty)
        or (qual_counts and len(qual_counts) > 0)
    )
    payload = {
        "title": project_title,
        "notes": notes[:40],
        "quant_qc_head": _df_head(q_qc_small, 50),
        "quant_diff_top": _df_head(q_diff_small, 30),
        # MRM：quan_extract.R 的 result2.csv（transition × 样品峰面积），与 quant_qc 是两套表
        "mrm_matrix_shape": (
            [int(mrm_matrix.shape[0]), int(mrm_matrix.shape[1])] if has_mrm else None
        ),
        "mrm_matrix_head": _mrm_matrix_for_prompt(mrm_matrix),
        "qual_summary": _df_head(qual_summary, 50),
        "qual_top_hits": _df_head(qual_top_hits, 30),
        "qual_counts": qual_counts or {},
        "has_quant": bool(
            (quant_qc is not None and not quant_qc.empty)
            or (quant_diff is not None and not quant_diff.empty)
            or has_mrm
        ),
        "has_qual": has_qual_flag,
        # 纯 MRM 定量：未启用定性模块，非异常
        "mrm_matrix_only_quant": bool(has_mrm and not has_qual_flag),
        "methodology_run": bool(methodology_summary),
    }

    system = _summary_system_prompt(
        methodology_summary=methodology_summary, output_language=output_language
    )
    user = _summary_user_prompt(payload, output_language=output_language)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def generate_ai_summary(
    *,
    cfg: LLMConfig,
    project_title: str,
    notes: list[str],
    quant_qc: Optional[pd.DataFrame] = None,
    quant_diff: Optional[pd.DataFrame] = None,
    mrm_matrix: Optional[pd.DataFrame] = None,
    qual_summary: Optional[pd.DataFrame] = None,
    qual_top_hits: Optional[pd.DataFrame] = None,
    qual_counts: Optional[dict] = None,
    methodology_summary: bool = False,
    output_language: Optional[str] = "zh",
) -> str:
    messages = build_summary_messages(
        project_title=project_title,
        notes=notes,
        quant_qc=quant_qc,
        quant_diff=quant_diff,
        mrm_matrix=mrm_matrix,
        qual_summary=qual_summary,
        qual_top_hits=qual_top_hits,
        qual_counts=qual_counts,
        methodology_summary=methodology_summary,
        output_language=output_language,
    )
    return chat_completion(cfg=cfg, messages=messages).strip()
