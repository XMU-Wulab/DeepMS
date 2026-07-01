"""分阶段 LLM 计划：先路由任务，再按任务类型选择文件（小 prompt）。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from ms_agent.llm.client import LLMConfig, chat_completion
from ms_agent.llm.planner import (
    PlanDecision,
    _cap_inventory,
    _demand_wants_lcms_params,
    _demand_wants_lcms_sequence,
    _demand_wants_qual_novel,
    _demand_wants_methodology_multicompound,
    _demand_wants_methodology_multicompound_analyze,
    _demand_wants_methodology_scheme_generate,
    _demand_wants_pk_multicompound,
    _demand_wants_pk_multicompound_quant,
    _demand_wants_cal_quant,
    _reconcile_methodology_task,
    _parse_decision_uncertainty,
    _parse_response,
    _plan_msg,
    _plan_rule_scopes,
    _prioritize_methodology_inventory,
    _reason_language_rule,
    _resolve_output_language,
    try_parse_json_from_text,
)
from ms_agent.utils.data_inventory import (
    filter_injection_scheme_candidates_by_language,
    filter_methodology_plan_input_candidates_by_language,
    filter_pk_plan_input_candidates_by_compound_mode,
)


def _keywords_from_demand(demand: str) -> List[str]:
    tokens = re.findall(r"[\w.\-]+|[\u4e00-\u9fff]{2,}", str(demand or ""))
    out: List[str] = []
    seen: set[str] = set()
    for tok in tokens:
        t = tok.strip().lower()
        if len(t) < 2 or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def _filter_paths_by_demand(demand: str, paths: List[str], limit: int) -> Tuple[List[str], int]:
    if len(paths) <= limit:
        return list(paths), 0
    keys = _keywords_from_demand(demand)
    if not keys:
        return list(paths[:limit]), len(paths) - limit
    scored: List[Tuple[int, str]] = []
    for path in paths:
        pl = path.lower()
        score = sum(1 for key in keys if key in pl)
        scored.append((score, path))
    scored.sort(key=lambda item: (-item[0], item[1]))
    matched = [path for score, path in scored if score > 0]
    if matched:
        chosen = matched[:limit]
    else:
        chosen = [path for _, path in scored[:limit]]
    return chosen, max(0, len(paths) - len(chosen))


def _collect_route_rules(scopes: set[str], lang: str = "zh") -> List[str]:
    rules = [
        "以 demand 为最高优先级，只决定跑哪条 pipeline（analysis 及子任务），此步不选具体文件路径。",
        "analysis 只能是 quant、quant_pk、quant_isr、quant_cal、methodology、qual、qc_only、pk_plan_generate、isr_plan_generate、lcms_params、lcms_sequence、qual_novel。",
        "新化合物鉴别 / 未知图谱 xlsx 系统注释 → **必须** qual_novel（不是 qual、lcms_params）。",
        "「做液质参数设置」「液质参数配置」「生成 dam/dem 方法文件」→ **必须** lcms_params（不是 methodology、lcms_sequence）。",
        "设置/生成液质仪器方法参数、.dam 方法文件 → lcms_params；输出 --out/LCMS_Parameters/。",
        "lcms_params 中，定量参数设置/MRM 使用 quan_params_input.csv；定性参数设置/QTOF/IDA 使用 qual_params_input.csv。",
        "「sequence_settings」「进样序列」「生成 .dab / Analyst 序列」→ **必须** lcms_sequence（不是 lcms_params）；输出 --out/LCMS_Sequence/。",
        "药代结果/报告/回算/药时曲线/PK analysis/profile → **quant_pk**（此步不填路径）。",
        "**仅当** demand 明确 generate/create/injection scheme/进样表/上样方案 → pk_plan_generate（非 methodology plan_generate）。",
        "多物质/多个待测物 PK **定量分析**（run/analyse multicompound PK analysis、PKBatch 药时曲线等）→ **quant_pk**；**不是** pk_plan_generate。",
        "多物质 PK **进样方案生成**（仅 generate plan/scheme、未提分析/报告）→ pk_plan_generate。",
        "ISR 结果分析 → quant_isr；只要 ISR 进样表 → isr_plan_generate。",
        "标曲/标准曲线/CalBatch/calibration 定量分析（run quant analysis on CalBatch 等）→ **quant_cal**（不是 quant、quant_pk）。",
        "方法学验证/评估 → plan_analyze；generate plans / 生成上样进样方案（含 for evaluation）→ plan_generate。",
        "若无法决策，用 qc_only。",
        "reason 只解释当前 analysis 如何贴合 demand。",
        "decision_uncertain：demand 含糊、多种 pipeline 皆合理或你对 analysis/子任务判定把握不高时为 true，"
        "并在 decision_uncertainty_note 说明不确定原因及备选；把握充分时 false 且 note 为空。",
        _reason_language_rule(lang),
    ]
    if "qual" in scopes:
        rules.extend([
            "定性/de novo/SIRIUS → analysis=qual；qual_denova 仅 de novo 类为 true。",
            "mode 为 POS、NEG 或 BOTH；qual_run_scope 默认 single，明确批量/文件夹时用 folder。",
        ])
    if "methodology" in scopes:
        rules.extend([
            "methodology 时必须返回 methodology_task：plan_analyze 或 plan_generate（旧版可 pk_analyze）。",
            "多待测物/多化合物方法学结果分析 → plan_analyze（非 plan_generate）；"
            "与 PK 多物质定量不同，勿选 quant_pk。",
        ])
    if "pk" in scopes:
        rules.extend([
            "多物质 PK 定量分析（multicompound PK analysis / PKBatch / pk profile）→ quant_pk，勿选 pk_plan_generate。",
            "仅生成多物质进样表（generate injection scheme for multiple compounds）→ pk_plan_generate。",
        ])
    if "cal" in scopes:
        rules.extend([
            "CalBatch/标曲/calibration → **quant_cal**；run quant analysis on CalBatch 即标曲分析，勿选 quant。",
        ])
    if "quant" in scopes:
        rules.append("纯 MRM 定量目录分析（非 CalBatch/标曲）→ analysis=quant。")
        rules.append("demand 同时含 quant 与 CalBatch/标曲时 → **quant_cal**。")
    return rules


def _route_system_prompt(lang: str) -> str:
    return _plan_msg(
        lang,
        "你是质谱任务路由器。根据 demand 判断应执行的 analysis 及子任务，严格返回单个 JSON，无 markdown、无额外文字。"
        "此步不选择文件路径。",
        "You are a mass-spec task router. From demand, choose analysis and sub-task only; "
        "return one JSON object, no markdown or extra text. Do not pick file paths in this step.",
    )


def _files_system_prompt(lang: str) -> str:
    return _plan_msg(
        lang,
        "你是质谱文件调度助手。analysis 已由上一步确定；请仅从 user 提供的候选列表中选取路径，"
        "严格返回单个 JSON，无 markdown、无额外文字。",
        "You are a mass-spec file picker. analysis is fixed; pick paths only from user candidates; "
        "return one JSON object, no markdown or extra text.",
    )


def _build_route_messages(*, user_prompt: str, lang: str) -> List[dict[str, str]]:
    scopes = _plan_rule_scopes(user_prompt)
    user_payload = {
        "demand": user_prompt,
        "output_language": lang,
        "rules": _collect_route_rules(scopes, lang),
        "return_schema": {
            "analysis": "quant|quant_pk|quant_isr|quant_cal|methodology|qual|qc_only|pk_plan_generate|isr_plan_generate|lcms_params|lcms_sequence|qual_novel",
            "qual_novel_domain": "auto|bile_acid|metabolite (qual_novel only)",
            "methodology_task": "plan_analyze|plan_generate|pk_analyze|\"\"",
            "mode": "POS|NEG|BOTH (qual only, else NEG)",
            "qual_run_scope": "single|folder (qual only)",
            "qual_denova": "boolean (qual only)",
            "reason": _plan_msg(lang, "string（中文）", "string (English)"),
            "decision_uncertain": "boolean",
            "decision_uncertainty_note": _plan_msg(lang, "string（中文，可空）", "string (English, optional)"),
        },
    }
    return [
        {"role": "system", "content": _route_system_prompt(lang)},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _empty_files_payload() -> Dict[str, Any]:
    return {
        "selected_files": [],
        "sample_files": [],
        "background_files": [],
        "pos_selected_files": [],
        "neg_selected_files": [],
        "pos_sample_files": [],
        "pos_background_files": [],
        "neg_sample_files": [],
        "neg_background_files": [],
        "qual_denova_files": [],
        "quant_data_root": "",
        "methodology_path": "",
        "methodology_input_xlsx": "",
        "pk_data_root": "",
        "pk_scheme_xlsx": "",
        "pk_plan_input_xlsx": "",
        "isr_plan_input_xlsx": "",
        "isr_pk_curve_data": "",
        "isr_data_root": "",
        "isr_scheme_xlsx": "",
        "cal_data_root": "",
        "cal_scheme_xlsx": "",
        "cal_parameters_xlsx": "",
        "lcms_params_dam_template": "",
        "lcms_params_csv": "",
        "lcms_method_text": "",
        "lcms_sequence_csv": "",
        "qual_novel_input_xlsx": "",
        "qual_novel_domain": "",
        "methodology_multicompound": False,
        "methodology_study_parameters_xlsx": "",
        "methodology_scheme_xlsx": "",
    }


def _files_rules_for_analysis(analysis: str, methodology_task: str) -> List[str]:
    if analysis == "qual":
        return [
            "路径必须来自 mzml_candidates，原样复制，不得编造。",
            "single：填 selected_files 或 (sample_files + background_files)；BOTH 时分 POS/NEG 列表。",
            "folder 模式文件列表可留空。",
            "qual_denova=true 时填 qual_denova_files。",
        ]
    if analysis == "methodology":
        if methodology_task == "plan_generate":
            return [
                "methodology_input_xlsx 须为 methodology_plan_xlsx_candidates 中一项，且与 output_language 一致（zh→方法学分析输入模板.xlsx，en→methodology_analysis_input_template.xlsx）；仅 1 个候选时可留空。",
            ]
        return [
            "methodology_path 须为 methodology_inventory 中一项（通常指向结果分析 Batch 目录）。",
            "多待测物/多化合物方法学结果分析 → methodology_multicompound=true；"
            "填写 methodology_study_parameters_xlsx（methodology_result_study_xlsx_candidates 中 multicompound 模板）"
            "与 methodology_scheme_xlsx（methodology_analyze_scheme_xlsx_candidates 中 multicompound 进样方案）。",
            "单待测物 plan_analyze 时 methodology_multicompound=false。",
            "不得仅因存在 multicompound 文件就设 methodology_multicompound=true。",
        ]
    if analysis == "quant":
        return ["quant_data_root 须为 quant_data_root_candidates 中一项。"]
    if analysis == "quant_pk" or (analysis == "methodology" and methodology_task == "pk_analyze"):
        return [
            "pk_data_root 须为 pk_data_root_candidates 中一项（demand 含 PKBatch 时优先匹配同名目录）。",
            "pk_scheme_xlsx 须为 pk_analyze_scheme_xlsx_candidates 中一项，且与 output_language 一致（zh→上样方案输出.xlsx，en→injection_scheme_input.xlsx 或 injection_scheme_input_multicompound.xlsx）。",
            "多物质 PK 定量（multicompound / multiple compounds 分析）时系统会在 reconcile 阶段自动选用 PK_analysis_input_template_multicompound.xlsx（pk_study_parameters_xlsx）；此步无需填写。",
        ]
    if analysis == "pk_plan_generate":
        return [
            "pk_plan_input_xlsx 须为 pk_plan_xlsx_candidates 中一项；仅 1 个候选时可留空。",
            "多物质 PK（multiple compounds / 多个物质）→ 选 PK_analysis_input_template_multiple_compounds.xlsx。",
        ]
    if analysis == "quant_isr":
        return [
            "isr_data_root 须为 isr_data_root_candidates 中一项。",
            "isr_scheme_xlsx 须为 isr_analyze_scheme_xlsx_candidates 中一项，且与 output_language 一致（zh→上样方案输出.xlsx，en→injection_scheme_input.xlsx）。",
        ]
    if analysis == "quant_cal":
        return [
            "cal_data_root 须为 cal_data_root_candidates 中一项（如 CalBatch）。",
            "cal_scheme_xlsx 须为 cal_analyze_scheme_xlsx_candidates 中一项。",
            "cal_parameters_xlsx 须为 cal_parameters_xlsx_candidates 中一项。",
        ]
    if analysis == "isr_plan_generate":
        return [
            "isr_plan_input_xlsx 须为 isr_plan_xlsx_candidates 中一项。",
            "isr_pk_curve_data 须为 isr_pk_curve_data_candidates 中一项。",
        ]
    if analysis == "lcms_params":
        return [
            "定量参数设置/MRM → 使用 quan_params_input.csv；定性参数设置/QTOF/IDA → 使用 qual_params_input.csv。",
            "定量模板通常为 LC-MSMS_quant_template.dam；定性模板通常为 IDA_POS.dam / IDA_NEG.dam；仅 1 个候选时 lcms_params_dam_template 可留空。",
            "若 demand 含 LC/MS 方法学正文，可填 lcms_method_text 或留空由系统抽取；有方法学文本时优先于 CSV。",
            "无方法学文本时，lcms_params_csv 须为 lcms_params_csv_candidates 中一项；仅 1 个候选时可留空。",
        ]
    if analysis == "lcms_sequence":
        return [
            "lcms_sequence_csv 须为 lcms_sequence_csv_candidates 中一项；仅 1 个候选时可留空。",
        ]
    if analysis == "qual_novel":
        return [
            "qual_novel_input_xlsx 须为 qual_novel_xlsx_candidates 中一项（xlsx/csv/tsv）；仅 1 个候选时可留空。",
            "qual_novel_domain 可选 auto、bile_acid、metabolite。",
        ]
    return ["qc_only：所有路径字段留空。"]


ROUTING_KEYS = frozenset(
    {
        "analysis",
        "methodology_task",
        "mode",
        "qual_run_scope",
        "qual_denova",
        "output_language",
        "reason",
        "decision_uncertain",
        "decision_uncertainty_note",
    }
)


def _resolve_methodology_task(route: Dict[str, Any], user_prompt: str) -> str:
    mt = str(route.get("methodology_task") or "").strip().lower()
    if mt not in {"plan_generate", "plan_analyze", "pk_analyze"}:
        mt = "plan_generate" if _demand_wants_methodology_scheme_generate(user_prompt) else "plan_analyze"
    return _reconcile_methodology_task(user_prompt, mt)


def _build_files_messages(
    *,
    user_prompt: str,
    lang: str,
    route: Dict[str, Any],
    mzml_relative_paths: List[str],
    qual_inventory: List[str],
    quant_inventory: List[str],
    quant_data_root_candidates: List[str],
    methodology_inventory: List[str],
    methodology_plan_xlsx_candidates: List[str],
    methodology_analyze_scheme_xlsx_candidates: List[str],
    methodology_result_study_xlsx_candidates: List[str],
    pk_plan_xlsx_candidates: List[str],
    pk_data_root_candidates: List[str],
    pk_analyze_scheme_xlsx_candidates: List[str],
    isr_plan_xlsx_candidates: List[str],
    isr_pk_curve_data_candidates: List[str],
    isr_data_root_candidates: List[str],
    isr_analyze_scheme_xlsx_candidates: List[str],
    cal_data_root_candidates: List[str],
    cal_analyze_scheme_xlsx_candidates: List[str],
    cal_parameters_xlsx_candidates: List[str],
    lcms_params_dam_template_candidates: List[str],
    lcms_params_csv_candidates: List[str],
    lcms_sequence_csv_candidates: List[str],
    qual_novel_xlsx_candidates: List[str],
) -> List[dict[str, str]]:
    analysis = str(route.get("analysis") or "qc_only").strip().lower()
    methodology_task = (
        _resolve_methodology_task(route, user_prompt) if analysis == "methodology" else ""
    )

    user_payload: Dict[str, Any] = {
        "demand": user_prompt,
        "analysis": analysis,
        "methodology_task": methodology_task,
        "rules": _files_rules_for_analysis(analysis, methodology_task),
    }
    if analysis == "qual":
        user_payload["mode"] = str(route.get("mode") or "NEG").strip().upper()
        user_payload["qual_run_scope"] = str(route.get("qual_run_scope") or "single").strip().lower()
        user_payload["qual_denova"] = bool(route.get("qual_denova", False))
        mzml_filtered, mzml_omitted = _filter_paths_by_demand(user_prompt, mzml_relative_paths, 100)
        user_payload["mzml_candidates"] = mzml_filtered
        if mzml_omitted:
            user_payload["mzml_candidates_note"] = _plan_msg(
                lang,
                f"已按 demand 关键词截断，另有 {mzml_omitted} 条 mzML 未列出。",
                f"mzML list truncated by demand keywords; {mzml_omitted} more omitted.",
            )
        user_payload["return_fields"] = [
            "selected_files",
            "sample_files",
            "background_files",
            "pos_selected_files",
            "neg_selected_files",
            "pos_sample_files",
            "pos_background_files",
            "neg_sample_files",
            "neg_background_files",
            "qual_denova_files",
        ]
    elif analysis == "methodology":
        meth_list, meth_omitted = _prioritize_methodology_inventory(methodology_inventory, 40)
        user_payload["methodology_inventory"] = meth_list
        if meth_omitted:
            user_payload["methodology_inventory_note"] = _plan_msg(
                lang,
                f"方法学目录已截断，另有 {meth_omitted} 条未列出。",
                f"Methodology inventory truncated; {meth_omitted} more omitted.",
            )
        if methodology_task == "plan_generate":
            user_payload["methodology_plan_xlsx_candidates"] = methodology_plan_xlsx_candidates
            user_payload["return_fields"] = ["methodology_input_xlsx"]
        else:
            user_payload["methodology_analyze_scheme_xlsx_candidates"] = (
                methodology_analyze_scheme_xlsx_candidates
            )
            user_payload["methodology_result_study_xlsx_candidates"] = (
                methodology_result_study_xlsx_candidates
            )
            user_payload["return_fields"] = [
                "methodology_path",
                "methodology_multicompound",
                "methodology_study_parameters_xlsx",
                "methodology_scheme_xlsx",
            ]
    elif analysis == "quant":
        user_payload["quant_data_root_candidates"] = quant_data_root_candidates
        q_inv, q_omitted = _cap_inventory(quant_inventory, 20)
        if q_inv:
            user_payload["quant_directory_inventory"] = q_inv
        if q_omitted:
            user_payload["quant_directory_inventory_note"] = _plan_msg(
                lang,
                f"定量目录清单已截断，另有 {q_omitted} 条未列出。",
                f"Quant inventory truncated; {q_omitted} more omitted.",
            )
        user_payload["return_fields"] = ["quant_data_root"]
    elif analysis == "quant_pk" or (analysis == "methodology" and methodology_task == "pk_analyze"):
        user_payload["pk_data_root_candidates"] = pk_data_root_candidates
        user_payload["pk_analyze_scheme_xlsx_candidates"] = pk_analyze_scheme_xlsx_candidates
        user_payload["return_fields"] = ["pk_data_root", "pk_scheme_xlsx"]
    elif analysis == "pk_plan_generate":
        user_payload["pk_plan_xlsx_candidates"] = pk_plan_xlsx_candidates
        user_payload["return_fields"] = ["pk_plan_input_xlsx"]
    elif analysis == "quant_isr":
        user_payload["isr_data_root_candidates"] = isr_data_root_candidates
        user_payload["isr_analyze_scheme_xlsx_candidates"] = isr_analyze_scheme_xlsx_candidates
        user_payload["return_fields"] = ["isr_data_root", "isr_scheme_xlsx"]
    elif analysis == "quant_cal":
        user_payload["cal_data_root_candidates"] = cal_data_root_candidates
        user_payload["cal_analyze_scheme_xlsx_candidates"] = cal_analyze_scheme_xlsx_candidates
        user_payload["cal_parameters_xlsx_candidates"] = cal_parameters_xlsx_candidates
        user_payload["return_fields"] = ["cal_data_root", "cal_scheme_xlsx", "cal_parameters_xlsx"]
    elif analysis == "isr_plan_generate":
        user_payload["isr_plan_xlsx_candidates"] = isr_plan_xlsx_candidates
        user_payload["isr_pk_curve_data_candidates"] = isr_pk_curve_data_candidates
        user_payload["return_fields"] = ["isr_plan_input_xlsx", "isr_pk_curve_data"]
    elif analysis == "lcms_params":
        user_payload["lcms_params_dam_template_candidates"] = lcms_params_dam_template_candidates
        user_payload["lcms_params_csv_candidates"] = lcms_params_csv_candidates
        user_payload["return_fields"] = ["lcms_params_dam_template", "lcms_params_csv", "lcms_method_text"]
    elif analysis == "lcms_sequence":
        user_payload["lcms_sequence_csv_candidates"] = lcms_sequence_csv_candidates
        user_payload["return_fields"] = ["lcms_sequence_csv"]
    elif analysis == "qual_novel":
        user_payload["qual_novel_xlsx_candidates"] = qual_novel_xlsx_candidates
        user_payload["return_fields"] = ["qual_novel_input_xlsx", "qual_novel_domain"]
    else:
        user_payload["return_fields"] = []

    return [
        {"role": "system", "content": _files_system_prompt(lang)},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _chat_plan_json(cfg: LLMConfig, messages: List[dict[str, str]]) -> str:
    plan_cfg = replace(cfg, max_tokens=min(4096, max(int(cfg.max_tokens), 2048)))
    return chat_completion(cfg=plan_cfg, messages=messages, json_mode=True, disable_thinking=True)


def _merge_staged_payload(
    *,
    route_data: Dict[str, Any],
    files_data: Dict[str, Any],
    user_prompt: str,
    lang: str,
) -> Dict[str, Any]:
    """合并两阶段 JSON，并补齐 _parse_response 必需的默认字段。"""
    merged: Dict[str, Any] = dict(route_data)
    for key, value in files_data.items():
        if key not in ROUTING_KEYS:
            merged[key] = value
    merged["output_language"] = lang
    analysis = str(merged.get("analysis") or "qc_only").strip().lower()
    if _demand_wants_lcms_sequence(user_prompt):
        analysis = "lcms_sequence"
    elif _demand_wants_qual_novel(user_prompt) and analysis not in {"qual_novel", "lcms_params", "lcms_sequence"}:
        analysis = "qual_novel"
    elif _demand_wants_lcms_params(user_prompt) and analysis not in {"lcms_params", "lcms_sequence"}:
        analysis = "lcms_params"
    elif _demand_wants_methodology_multicompound_analyze(user_prompt):
        analysis = "methodology"
        merged["methodology_task"] = "plan_analyze"
    elif _demand_wants_pk_multicompound_quant(user_prompt):
        analysis = "quant_pk"
    merged["analysis"] = analysis

    if analysis == "qual":
        merged.setdefault("qual_run_scope", "single")
        if "qual_denova" not in merged:
            merged["qual_denova"] = False
    if analysis == "methodology":
        merged["methodology_task"] = _resolve_methodology_task(merged, user_prompt)
    if analysis == "lcms_params":
        from ms_agent.lcms_params.method_text import extract_lcms_method_text_from_prompt

        explicit = str(merged.get("lcms_method_text") or "").strip()
        if not explicit:
            extracted = extract_lcms_method_text_from_prompt(user_prompt)
            if extracted:
                merged["lcms_method_text"] = extracted
    route_reason = str(route_data.get("reason") or "").strip()
    files_reason = str(files_data.get("reason") or "").strip()
    if route_reason and files_reason:
        merged["reason"] = f"{route_reason} | {files_reason}"
    elif route_reason:
        merged["reason"] = route_reason
    elif files_reason:
        merged["reason"] = files_reason
    route_uncertain, route_note = _parse_decision_uncertainty(route_data)
    files_uncertain, files_note = _parse_decision_uncertainty(files_data)
    if route_uncertain or files_uncertain:
        merged["decision_uncertain"] = True
    notes = [n for n in (route_note, files_note) if n]
    if notes:
        merged["decision_uncertainty_note"] = " | ".join(notes)
    return merged


def plan_with_llm_staged(
    *,
    cfg: LLMConfig,
    user_prompt: str,
    mzml_relative_paths: list[str],
    qual_inventory: list[str],
    quant_inventory: list[str],
    quant_data_root_candidates: list[str],
    methodology_inventory: list[str],
    methodology_plan_xlsx_candidates: list[str],
    methodology_analyze_scheme_xlsx_candidates: Optional[list[str]] = None,
    methodology_result_study_xlsx_candidates: Optional[list[str]] = None,
    pk_plan_xlsx_candidates: list[str],
    pk_data_root_candidates: list[str],
    pk_analyze_scheme_xlsx_candidates: list[str],
    isr_plan_xlsx_candidates: Optional[list[str]] = None,
    isr_pk_curve_data_candidates: Optional[list[str]] = None,
    isr_data_root_candidates: Optional[list[str]] = None,
    isr_analyze_scheme_xlsx_candidates: Optional[list[str]] = None,
    cal_data_root_candidates: Optional[list[str]] = None,
    cal_analyze_scheme_xlsx_candidates: Optional[list[str]] = None,
    cal_parameters_xlsx_candidates: Optional[list[str]] = None,
    lcms_params_dam_template_candidates: Optional[list[str]] = None,
    lcms_params_csv_candidates: Optional[list[str]] = None,
    lcms_sequence_csv_candidates: Optional[list[str]] = None,
    qual_novel_xlsx_candidates: Optional[list[str]] = None,
) -> PlanDecision:
    _isr_plan = list(isr_plan_xlsx_candidates or [])
    _isr_curve = list(isr_pk_curve_data_candidates or [])
    _isr_root = list(isr_data_root_candidates or [])
    _isr_sch = list(isr_analyze_scheme_xlsx_candidates or [])
    _lcms_dam = list(lcms_params_dam_template_candidates or [])
    _lcms_csv = list(lcms_params_csv_candidates or [])
    _lcms_seq = list(lcms_sequence_csv_candidates or [])
    _qual_novel_xlsx = list(qual_novel_xlsx_candidates or [])
    _cal_root = list(cal_data_root_candidates or [])
    _cal_sch = list(cal_analyze_scheme_xlsx_candidates or [])
    _cal_params = list(cal_parameters_xlsx_candidates or [])
    _meth_analyze_scheme = list(methodology_analyze_scheme_xlsx_candidates or [])
    _meth_study = list(methodology_result_study_xlsx_candidates or [])

    lang = _resolve_output_language(user_prompt, None)
    _pk_multi_want = _demand_wants_pk_multicompound(user_prompt)
    _meth_plan = filter_methodology_plan_input_candidates_by_language(
        list(methodology_plan_xlsx_candidates), lang
    )
    _pk_plan = filter_pk_plan_input_candidates_by_compound_mode(
        list(pk_plan_xlsx_candidates),
        multicompound=_pk_multi_want,
    )
    _pk_sch = filter_injection_scheme_candidates_by_language(
        list(pk_analyze_scheme_xlsx_candidates),
        lang,
        multicompound=_pk_multi_want,
    )
    _isr_sch = filter_injection_scheme_candidates_by_language(_isr_sch, lang)

    route_messages = _build_route_messages(user_prompt=user_prompt, lang=lang)
    route_resp = _chat_plan_json(cfg, route_messages)
    route_data = try_parse_json_from_text(route_resp)
    if route_data is None and str(route_resp or "").strip():
        route_resp = chat_completion(
            cfg=replace(cfg, max_tokens=min(4096, max(int(cfg.max_tokens), 2048))),
            messages=route_messages,
            json_mode=False,
            disable_thinking=True,
        )
        route_data = try_parse_json_from_text(route_resp)
    if route_data is None:
        return _parse_response(
            route_resp,
            user_prompt=user_prompt,
            mzml_relative_paths=mzml_relative_paths,
            quant_data_root_candidates=quant_data_root_candidates,
            methodology_inventory=methodology_inventory,
            methodology_plan_xlsx_candidates=_meth_plan,
            methodology_analyze_scheme_xlsx_candidates=_meth_analyze_scheme,
            methodology_result_study_xlsx_candidates=_meth_study,
            pk_plan_xlsx_candidates=_pk_plan,
            pk_data_root_candidates=pk_data_root_candidates,
            pk_analyze_scheme_xlsx_candidates=_pk_sch,
            isr_plan_xlsx_candidates=_isr_plan,
            isr_pk_curve_data_candidates=_isr_curve,
            isr_data_root_candidates=_isr_root,
            isr_analyze_scheme_xlsx_candidates=_isr_sch,
            cal_data_root_candidates=_cal_root,
            cal_analyze_scheme_xlsx_candidates=_cal_sch,
            cal_parameters_xlsx_candidates=_cal_params,
            lcms_params_dam_template_candidates=_lcms_dam,
            lcms_params_csv_candidates=_lcms_csv,
            lcms_sequence_csv_candidates=_lcms_seq,
            qual_novel_xlsx_candidates=_qual_novel_xlsx,
        )

    if _demand_wants_methodology_multicompound_analyze(user_prompt):
        route_data = dict(route_data)
        route_data["analysis"] = "methodology"
        route_data["methodology_task"] = "plan_analyze"
    elif _demand_wants_pk_multicompound_quant(user_prompt):
        route_data = dict(route_data)
        route_data["analysis"] = "quant_pk"

    analysis = str(route_data.get("analysis") or "qc_only").strip().lower()
    if analysis == "qc_only":
        files_data: Dict[str, Any] = _empty_files_payload()
    else:
        files_messages = _build_files_messages(
            user_prompt=user_prompt,
            lang=lang,
            route=route_data,
            mzml_relative_paths=mzml_relative_paths,
            qual_inventory=qual_inventory,
            quant_inventory=quant_inventory,
            quant_data_root_candidates=quant_data_root_candidates,
            methodology_inventory=methodology_inventory,
            methodology_plan_xlsx_candidates=_meth_plan,
            methodology_analyze_scheme_xlsx_candidates=_meth_analyze_scheme,
            methodology_result_study_xlsx_candidates=_meth_study,
            pk_plan_xlsx_candidates=_pk_plan,
            pk_data_root_candidates=pk_data_root_candidates,
            pk_analyze_scheme_xlsx_candidates=_pk_sch,
            isr_plan_xlsx_candidates=_isr_plan,
            isr_pk_curve_data_candidates=_isr_curve,
            isr_data_root_candidates=_isr_root,
            isr_analyze_scheme_xlsx_candidates=_isr_sch,
            cal_data_root_candidates=_cal_root,
            cal_analyze_scheme_xlsx_candidates=_cal_sch,
            cal_parameters_xlsx_candidates=_cal_params,
            lcms_params_dam_template_candidates=_lcms_dam,
            lcms_params_csv_candidates=_lcms_csv,
            lcms_sequence_csv_candidates=_lcms_seq,
            qual_novel_xlsx_candidates=_qual_novel_xlsx,
        )
        files_resp = _chat_plan_json(cfg, files_messages)
        files_data = try_parse_json_from_text(files_resp) or {}
        if not files_data and analysis != "qc_only":
            files_resp_retry = chat_completion(
                cfg=replace(cfg, max_tokens=min(4096, max(int(cfg.max_tokens), 2048))),
                messages=files_messages,
                json_mode=False,
                disable_thinking=True,
            )
            files_data = try_parse_json_from_text(files_resp_retry) or {}

    merged = _merge_staged_payload(
        route_data=route_data,
        files_data=files_data,
        user_prompt=user_prompt,
        lang=lang,
    )
    raw_combined = json.dumps(
        {"staged": True, "route": route_data, "files": files_data},
        ensure_ascii=False,
    )
    merged_json = json.dumps(merged, ensure_ascii=False)
    decision = _parse_response(
        merged_json,
        user_prompt=user_prompt,
        mzml_relative_paths=mzml_relative_paths,
        quant_data_root_candidates=quant_data_root_candidates,
        methodology_inventory=methodology_inventory,
        methodology_plan_xlsx_candidates=_meth_plan,
        methodology_analyze_scheme_xlsx_candidates=_meth_analyze_scheme,
        methodology_result_study_xlsx_candidates=_meth_study,
        pk_plan_xlsx_candidates=_pk_plan,
        pk_data_root_candidates=pk_data_root_candidates,
        pk_analyze_scheme_xlsx_candidates=_pk_sch,
        isr_plan_xlsx_candidates=_isr_plan,
        isr_pk_curve_data_candidates=_isr_curve,
        isr_data_root_candidates=_isr_root,
        isr_analyze_scheme_xlsx_candidates=_isr_sch,
        cal_data_root_candidates=_cal_root,
        cal_analyze_scheme_xlsx_candidates=_cal_sch,
        cal_parameters_xlsx_candidates=_cal_params,
        lcms_params_dam_template_candidates=_lcms_dam,
        lcms_params_csv_candidates=_lcms_csv,
        lcms_sequence_csv_candidates=_lcms_seq,
        qual_novel_xlsx_candidates=_qual_novel_xlsx,
    )
    return replace(decision, raw_response=raw_combined)
