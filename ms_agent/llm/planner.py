from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Iterable, List, Optional


@dataclass(frozen=True)
class PlanDecision:
    analysis: str  # "quant" | "quant_pk" | "quant_isr" | "quant_cal" | "methodology" | ...
    mode: str  # "POS" | "NEG" | "BOTH"
    selected_files: List[str]
    sample_files: List[str]
    background_files: List[str]
    pos_selected_files: List[str]
    neg_selected_files: List[str]
    pos_sample_files: List[str]
    pos_background_files: List[str]
    neg_sample_files: List[str]
    neg_background_files: List[str]
    quant_data_root: str
    methodology_path: str
    methodology_task: str
    methodology_input_xlsx: str
    reason: Optional[str]
    raw_response: str
    # 定性运行范围：single=单文件(sample/background)；folder=固定目录 files/POS|NEG 批量
    qual_run_scope: str = "single"
    # 药代/PK：analysis=quant_pk 或 methodology_task=pk_analyze 时，定量结果目录（须为 pk_data_root_candidates 中一项）
    pk_data_root: str = ""
    # 药代/PK：analysis=quant_pk 或 methodology_task=pk_analyze 时，进样方案 xlsx（pk_analyze_scheme_xlsx_candidates）
    pk_scheme_xlsx: str = ""
    # analysis=pk_plan_generate：「input_data/quant_data/pk/scheme」下参数输入 xlsx（pk_plan_xlsx_candidates）
    pk_plan_input_xlsx: str = ""
    # ISR 进样表：analysis=isr_plan_generate（isr_plan_xlsx_candidates + isr_pk_curve_data_candidates）
    isr_plan_input_xlsx: str = ""
    isr_pk_curve_data: str = ""
    # ISR 结果分析：analysis=quant_isr（与 quant_pk 对仗，数据在「input_data/quant_data/isr/data」）
    isr_data_root: str = ""
    isr_scheme_xlsx: str = ""
    # 液质仪器方法：analysis=lcms_params（内置 .dam 模板 + input_data/instrument_params/ 参数 CSV）
    lcms_params_dam_template: str = ""
    lcms_params_csv: str = ""
    # 若 plan/需求正文包含 LC-MS 方法学描述，填入原文或留空由 CLI 自动抽取
    lcms_method_text: str = ""
    # SCIEX Analyst 进样序列：analysis=lcms_sequence（「input_data/sequence_settings/」下 sequence_input.csv）
    lcms_sequence_csv: str = ""
    # 新化合物鉴别：analysis=qual_novel（「input_data/qual_data/novel_compounds/」下未知图谱 xlsx）
    qual_novel_input_xlsx: str = ""
    qual_novel_domain: str = ""  # bile_acid | metabolite | auto
    # 为 True 时 CLI 在展示计划前 SystemExit，提示用户重新填写 plan（须放在无默认值字段之后）
    plan_requires_user_retry: bool = False
    plan_retry_message: Optional[str] = None
    # 定性 de novo 谱图鉴别：analysis=qual 时可启用；文件列表必须来自 mzml_candidates
    qual_denova: bool = False
    qual_denova_files: Optional[List[str]] = None
    # 后续 Agent 输出语言："zh" | "en"；由 plan 解析阶段确定
    output_language: str = "zh"
    # quant_pk：LLM/需求判定为多成分药代定量时走 pk_analyze_multicompound 管线
    pk_multicompound: bool = False
    pk_study_parameters_xlsx: str = ""
    # methodology plan_analyze：LLM/需求判定为多待测物方法学分析时走 multicompound 管线
    methodology_multicompound: bool = False
    methodology_study_parameters_xlsx: str = ""
    methodology_scheme_xlsx: str = ""
    # quant_cal：标曲 + 未知样品回算（非药代/ISR）
    cal_data_root: str = ""
    cal_scheme_xlsx: str = ""
    cal_parameters_xlsx: str = ""
    # LLM 认为路由/文件选择把握不足时为 True；CLI 可在终端征求用户确认
    decision_uncertain: bool = False
    decision_uncertainty_note: str = ""


def _normalize_output_language(value: object) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in {"zh", "cn", "chinese", "中文", "简体", "简体中文", "汉语"}:
        return "zh"
    if s in {"en", "english", "英文", "英语"}:
        return "en"
    return None


def _detect_explicit_output_language(text: str) -> Optional[str]:
    t = str(text or "")
    if not t.strip():
        return None
    en_patterns = [
        r"(?:use|output(?:\s+in)?|write(?:\s+in)?|report(?:\s+in)?)\s+english",
        r"english\s+(?:output|report|version|only)",
        r"\bin\s+english\b",
        r"使用英文|用英文|请用英文|英文输出|输出英文|报告用英文|全英文|全部英文|英文报告",
    ]
    zh_patterns = [
        r"(?:use|output(?:\s+in)?|write(?:\s+in)?|report(?:\s+in)?)\s+chinese",
        r"chinese\s+(?:output|report|version|only)",
        r"\bin\s+chinese\b",
        r"使用中文|用中文|请用中文|中文输出|输出中文|报告用中文|全文中文|全中文|中文报告",
    ]
    for pat in en_patterns:
        if re.search(pat, t, flags=re.I):
            return "en"
    for pat in zh_patterns:
        if re.search(pat, t, flags=re.I):
            return "zh"
    return None


def _infer_output_language_from_text(text: str) -> str:
    t = str(text or "")
    han = len(re.findall(r"[\u4e00-\u9fff]", t))
    latin = len(re.findall(r"[A-Za-z]", t))
    if han == 0:
        return "en" if latin >= 3 else "zh"
    if han >= 3 and latin < han * 5:
        return "zh"
    if latin >= 8 and latin > han * 3:
        return "en"
    if han >= latin:
        return "zh"
    return "en" if latin > han else "zh"


def _demand_wants_methodology_scheme_generate(text: str) -> bool:
    """用户是否要「只生成上样/进样方案」（plan_generate）。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"plan_generate",
        r"生成.{0,12}(上样方案|进样方案|进样表|batch\s*plan|injection\s*scheme)",
        r"给出.{0,12}(上样方案|进样方案|进样表)",
        r"写.{0,8}(上样方案|进样表)",
        r"只要.{0,8}(上样方案|进样方案|进样表)",
        r"generate.{0,24}(injection\s*scheme|loading\s*plan|batch\s*plan|scheme\s*only)",
        r"generate.{0,32}\bplans?\b",
        r"\bplans?\s+for.{0,32}(methodolog\w*|validation|evaluat\w*)",
        r"creat(e|ing).{0,24}\bplans?\b",
        r"为.{0,16}(方法学|验证).{0,16}(生成|给出).{0,8}(方案|计划|进样)",
        r"生成.{0,12}(方法学|验证).{0,12}(方案|计划|上样|进样)",
        r"(injection|loading)\s*scheme\s*only",
        r"create.{0,16}(injection|loading)\s*scheme",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_pk_plan_generate(text: str) -> bool:
    """用户是否要生成 PK/药代进样方案（``pk_plan_generate``，非 methodology ``plan_generate``）。"""
    t = str(text or "")
    if not t.strip():
        return False
    if not any(
        re.search(p, t, flags=re.I)
        for p in (r"\bpk\b", r"pharmacokinetic", r"药代", r"药时曲线")
    ):
        return False
    plan_patterns = [
        r"generate.{0,40}\bplans?\b",
        r"\bplans?\s+for.{0,32}\bpk\b",
        r"plan_generate",
        r"creat(e|ing).{0,24}\bplans?\b",
        r"(injection|loading)\s*scheme",
        r"进样表|进样方案|上样方案",
        r"batch\s*plan",
    ]
    return any(re.search(p, t, flags=re.I) for p in plan_patterns)


def _demand_wants_pk_multicompound(text: str) -> bool:
    """用户是否要「多物质/多待测物 PK 进样方案」。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"multiple\s+compounds?",
        r"multi[-\s]?compound",
        r"several\s+analytes?",
        r"multiple\s+analytes?",
        r"multiple\s+substances?",
        r"more\s+than\s+one\s+(analyte|compound|substance)",
        r"多(?:个|种|物质|待测物)",
        r"多种待测物",
        r"多个物质",
        r"多物质",
        r"multiple_compounds",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_methodology_multicompound(text: str) -> bool:
    """用户是否要「多待测物/多化合物方法学」相关任务。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"multiple\s+compounds?",
        r"multi[-\s]?compound",
        r"several\s+analytes?",
        r"multiple\s+analytes?",
        r"multiple\s+substances?",
        r"more\s+than\s+one\s+(analyte|compound|substance)",
        r"多(?:个|种|物质|待测物|化合物)",
        r"多种待测物",
        r"多个物质",
        r"多物质",
        r"多化合物",
        r"multicompound",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_methodology_multicompound_analyze(text: str) -> bool:
    """用户是否要「多待测物方法学结果分析」（plan_analyze，非进样方案生成）。"""
    if not _demand_wants_methodology_multicompound(text):
        return False
    if _demand_wants_methodology_scheme_generate(text):
        return False
    if _demand_wants_pk_plan_generate(text) or _demand_wants_pk_multicompound_quant(text):
        return False
    return _demand_wants_methodology_analysis(text) or _demand_wants_methodology_result_analysis(text)


def _demand_mentions_pk_quant_domain(text: str) -> bool:
    """需求是否明确指向药代/PK 定量（非方法学验证）。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"\bpk\b",
        r"pharmacokinetic",
        r"药代",
        r"药时曲线",
        r"concentration.?time",
        r"\bpkbatch\b",
        r"plasma\s+concentration",
        r"nca\b",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_mentions_methodology_domain(text: str) -> bool:
    """需求是否指向方法学验证/结果分析（含 multicompound methodology）。"""
    t = str(text or "")
    if not t.strip():
        return False
    if _demand_wants_methodology_analysis(text) or _demand_wants_methodology_result_analysis(text):
        return True
    patterns = [
        r"methodolog\w*",
        r"method\s*valid",
        r"\bvalidation\b",
        r"M10",
        r"方法学",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_pk_multicompound_quant(text: str) -> bool:
    """用户是否要「多物质/多待测物 PK 定量分析」（非进样方案生成）。"""
    if not _demand_wants_pk_multicompound(text):
        return False
    if _demand_wants_pk_plan_generate(text):
        return False
    t = str(text or "")
    if not t.strip():
        return False
    if _demand_mentions_methodology_domain(text) and not _demand_mentions_pk_quant_domain(text):
        return False
    patterns = [
        r"quant_pk",
        r"quantitative\s+pk",
        r"pk\s+quant",
        r"concentration.?time",
        r"药时曲线",
        r"药代.*(分析|定量|回算|报告|评估)",
        r"(分析|定量|回算|评估|运行|跑|做).{0,6}药代",
        r"pk\s+analysis",
        r"analys[ei]z?e?\s+pk\s+profile",
        r"\bpk\s+profile",
        r"multiple\s+compounds?\s+pk",
        r"multi[-\s]?compound\s+pk",
        r"run\s+multicompound\s+pk",
        r"run\s+pk\s+multicompound",
        r"run\s+pk",
        r"perform\s+pk",
        r"\bpkbatch\b",
        r"on\s+pkbatch",
        r"多成分药代",
        r"多物质药代",
        r"多待测物.*药代",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_cal_quant(text: str) -> bool:
    """用户是否要标曲/CalBatch 定量分析（``quant_cal``，非药代/ISR）。"""
    t = str(text or "")
    if not t.strip():
        return False
    cal_hint = re.search(
        r"\bcalbatch\b|标曲|标准曲线|calibration|quant_cal|cal_parameters",
        t,
        flags=re.I,
    )
    if re.search(r"(?<![a-z])pk(?![a-z])|pharmacokinetic|药代|药时曲线|\bpkbatch\b", t, flags=re.I):
        if not cal_hint:
            return False
    if re.search(r"\bisr\b|上样再分析", t, flags=re.I):
        if not cal_hint:
            return False
    patterns = [
        r"quant_cal",
        r"\bcalbatch\b",
        r"on\s+calbatch",
        r"run\s+cal\b",
        r"cal\s+quant",
        r"cal\s+analysis",
        r"calibration\s+(curve|analysis|quant)",
        r"standard\s+curve",
        r"标曲",
        r"标准曲线",
        r"未知样品.*回算|回算.*未知",
        r"cal_parameters",
        r"quant\s+analysis.{0,40}calbatch",
        r"run\s+quant\s+analysis.{0,40}calbatch",
        r"analys[ei]z?e?\s+cal\b",
        r"perform\s+calibration",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _pick_inventory_path_from_demand(text: str, candidates: list[str]) -> str:
    """从候选路径中按 demand 关键词匹配目录/文件名（basename）。"""
    t = str(text or "").lower()
    if not t.strip() or not candidates:
        return ""
    norm_t = re.sub(r"[\s_\-]+", "", t)
    best_score = 0
    best = ""
    for c in candidates:
        c_norm = str(c or "").replace("\\", "/")
        base = c_norm.rstrip("/").split("/")[-1]
        base_lower = base.lower()
        base_compact = re.sub(r"[\s_\-]+", "", base_lower)
        score = 0
        if base_lower and base_lower in t:
            score += 20
        elif base_compact and len(base_compact) >= 4 and base_compact in norm_t:
            score += 15
        for token in re.findall(r"[a-z0-9]{4,}", base_lower):
            if token in t:
                score += 3
        if score > best_score:
            best_score = score
            best = c_norm
    if best_score > 0:
        return best
    if len(candidates) == 1:
        return str(candidates[0]).replace("\\", "/")
    return ""


def _reconcile_pk_plan_input_xlsx(
    user_prompt: str,
    pk_plan_in: str,
    allowed_pk_plan: set[str],
) -> str:
    """多物质 PK 需求时优先选用 ``*multiple_compounds*`` 输入表。"""
    from pathlib import Path as _Path

    from ms_agent.quant.pk_input_template import is_pk_multicompound_input_name

    multi = sorted(
        (p for p in allowed_pk_plan if is_pk_multicompound_input_name(_Path(p).name)),
        key=str.lower,
    )
    single = sorted(
        (p for p in allowed_pk_plan if not is_pk_multicompound_input_name(_Path(p).name)),
        key=str.lower,
    )
    wants_multi = _demand_wants_pk_multicompound(user_prompt)
    if wants_multi and multi:
        if pk_plan_in in multi:
            return pk_plan_in
        if len(multi) == 1:
            return multi[0]
        return pk_plan_in or multi[0]
    if not wants_multi and single and pk_plan_in in multi:
        return single[0] if len(single) == 1 else pk_plan_in
    return pk_plan_in


def _demand_wants_lcms_sequence(text: str) -> bool:
    """用户是否要「SCIEX Analyst 进样序列：由 CSV 生成 .dab 序列」。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"lcms[_\s-]?sequence",
        r"sequence_settings",
        r"进样序列",
        r"analyst.{0,12}sequence",
        r"sequence_input",
        r"\.dab\b",
        r"dab文件",
        r"sciex",
        r"(生成|设置|配置|导出).{0,8}进样序列",
        r"(生成|设置|配置|导出).{0,8}序列.{0,6}(dab|文件)",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_qual_novel(text: str) -> bool:
    """用户是否要「新化合物 / 未知峰 xlsx 系统注释」（非 mzML 定性链）。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"qual[_\s-]?novel",
        r"新化合物",
        r"未知图谱",
        r"未知峰",
        r"系统注释",
        r"化合物鉴别",
        r"化合物注释",
        r"谱图注释",
        r"胆汁酸.{0,8}(注释|鉴别|鉴定)",
        r"代谢物.{0,8}(注释|鉴别|鉴定)",
        r"novel\s+compound",
        r"unknown.{0,12}(peak|spectrum|annotation)",
        r"LC-?MS.{0,12}(注释|annotation)",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_lcms_params(text: str) -> bool:
    """用户是否要「液质仪器方法参数 / 生成 .dam 方法文件」。"""
    if _demand_wants_lcms_sequence(text):
        return False
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"lcms[_\s-]?params?",
        r"液质.{0,6}参数.{0,6}设置",
        r"(做|进行|跑|执行|完成|设置|配置).{0,8}液质.{0,6}参数",
        r"液质.{0,6}参数.{0,6}(设置|配置|生成|导出|输出)",
        r"仪器.{0,6}参数.{0,6}设置",
        r"(做|进行|设置|配置).{0,8}仪器.{0,6}参数",
        r"仪器方法参数",
        r"液质仪器方法",
        r"生成.{0,12}(dam|dem)\b",
        r"(dam|dem).{0,12}(生成|导出|输出|文件)",
        r"lc[\s/-]?ms.{0,12}(method|param|参数|设置)",
        r"shimadzu.{0,16}(method|param|参数)",
        r"岛津.{0,12}(方法|参数)",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_methodology_result_analysis(text: str) -> bool:
    """用户是否要「对已有 Batch 结果跑方法学分析」（plan_analyze），而非生成进样/上样方案。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"plan_analyze",
        r"上样结果分析|methodology_injection_result_analysis",
        r"方法学.{0,8}(结果|开发结果)",
        r"(分析|评估|验证).{0,12}(batch|结果|results?|数据)",
        r"(analyze|analyse|run).{0,24}(batch|result|results?|data).{0,24}(methodolog|validat)",
        r"(analyze|analyse).{0,24}(methodolog\w*|validation).{0,24}(result|data|batch)",
        r"run.{0,24}(methodolog\w*|validation).{0,16}(analy|assess)",
        r"run.{0,16}multicompound.{0,32}methodolog",
        r"multicompound.{0,32}methodolog.{0,16}analy",
        r"methodolog.{0,32}multicompound.{0,16}analy",
        r"result.{0,16}analy",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _demand_wants_methodology_analysis(text: str) -> bool:
    """用户是否要「方法学结果评估/分析」（plan_analyze）；宽泛表述如「方法学评估/验证」也算。"""
    t = str(text or "")
    if not t.strip():
        return False
    patterns = [
        r"plan_analyze",
        r"方法学.{0,8}(评估|验证|分析|开发|评价)",
        r"(运行|做|进行|跑).{0,8}方法学.{0,8}(评估|验证|分析|开发)",
        r"(评估|验证|分析).{0,8}方法学",
        r"上样结果分析|methodology_injection_result_analysis",
        r"方法学开发结果",
        r"M10",
        r"method\s*valid",
        r"methodolog.*valid",
        r"methodolog.*eval",
        r"method\s*eval",
        r"quantitative\s+method\s+valid",
        r"validat.*methodolog",
        r"evaluat.*methodolog",
        r"run.{0,24}valid",
    ]
    return any(re.search(p, t, flags=re.I) for p in patterns)


def _reconcile_methodology_task(user_prompt: str, methodology_task: str) -> str:
    """
    「生成进样/上样方案/plans」→ plan_generate（即使句中含 evaluation/validation）；
    仅当明确要分析已有 Batch 结果，或只提评估/验证且未提生成方案 → plan_analyze。
    """
    mt = str(methodology_task or "").strip().lower()
    wants_scheme = _demand_wants_methodology_scheme_generate(user_prompt)
    wants_result = _demand_wants_methodology_result_analysis(user_prompt)
    wants_analyze_broad = _demand_wants_methodology_analysis(user_prompt)

    if wants_scheme and not wants_result:
        return "plan_generate"
    if wants_result or (wants_analyze_broad and not wants_scheme):
        return "plan_analyze"
    if mt in {"plan_generate", "plan_analyze", "pk_analyze"}:
        return mt
    return "plan_analyze"


def reconcile_plan_decision(decision: PlanDecision, user_prompt: str) -> PlanDecision:
    """
    在 CLI 侧二次校正：输出语言按 plan 正文 reconciled；宽泛「方法学评估/validation」→ plan_analyze；
    「做液质参数设置」等明确表述 → lcms_params。
    避免 LLM JSON 与旧版 planner 误判。
    """
    prompt = str(user_prompt or "").strip()
    if not prompt:
        return decision
    lang = _resolve_output_language(prompt, decision.output_language)
    analysis = str(decision.analysis or "").strip().lower()
    mtd = str(decision.methodology_task or "")
    if _demand_wants_lcms_sequence(prompt):
        analysis = "lcms_sequence"
    elif _demand_wants_qual_novel(prompt) and analysis not in {"qual_novel", "lcms_params", "lcms_sequence"}:
        analysis = "qual_novel"
    elif _demand_wants_lcms_params(prompt) and analysis not in {"lcms_params", "lcms_sequence"}:
        analysis = "lcms_params"
    elif _demand_wants_methodology_multicompound_analyze(prompt):
        analysis = "methodology"
        mtd = "plan_analyze"
    elif _demand_wants_pk_multicompound_quant(prompt):
        analysis = "quant_pk"
        mtd = ""
    elif _demand_wants_pk_plan_generate(prompt):
        analysis = "pk_plan_generate"
        mtd = ""
    elif _demand_wants_cal_quant(prompt):
        analysis = "quant_cal"
        mtd = ""
    lcms_method_text = str(decision.lcms_method_text or "").strip()
    if analysis == "lcms_params" and not lcms_method_text:
        from ms_agent.lcms_params.method_text import extract_lcms_method_text_from_prompt

        lcms_method_text = extract_lcms_method_text_from_prompt(prompt) or ""
    if analysis == "methodology":
        mtd = _reconcile_methodology_task(prompt, mtd)
    auto_qn_xlsx = ""
    if analysis == "qual_novel" and not str(decision.qual_novel_input_xlsx or "").strip():
        from ms_agent.paths import project_root
        from ms_agent.qual_novel.runner import resolve_qual_novel_xlsx
        from ms_agent.utils.data_inventory import rel_posix

        picked = resolve_qual_novel_xlsx(
            base_dir=project_root(),
            user_prompt=prompt,
            domain=str(decision.qual_novel_domain or "auto"),
        )
        if picked is not None:
            try:
                auto_qn_xlsx = rel_posix(picked, project_root())
            except Exception:
                auto_qn_xlsx = picked.as_posix()
    auto_seq_csv = ""
    pk_plan_in = str(decision.pk_plan_input_xlsx or "").strip()
    if analysis == "pk_plan_generate":
        from ms_agent.paths import project_root
        from ms_agent.utils.data_inventory import pk_plan_input_xlsx_candidates_rel

        allowed_pk = set(pk_plan_input_xlsx_candidates_rel(project_root()))
        pk_plan_in = _reconcile_pk_plan_input_xlsx(prompt, pk_plan_in, allowed_pk)
    pk_multicompound = bool(getattr(decision, "pk_multicompound", False))
    pk_study_in = str(getattr(decision, "pk_study_parameters_xlsx", "") or "").strip()
    pk_root_in = str(decision.pk_data_root or "").strip()
    pk_scheme_in = str(decision.pk_scheme_xlsx or "").strip()
    if analysis == "quant_pk":
        if _demand_wants_pk_multicompound_quant(prompt):
            pk_multicompound = True
        elif _demand_wants_pk_plan_generate(prompt):
            pk_multicompound = False
        from ms_agent.paths import project_root
        from ms_agent.utils.data_inventory import (
            filter_injection_scheme_candidates_by_language,
            pk_analyze_scheme_xlsx_candidates_rel,
            pk_data_root_candidates_rel,
            rel_posix,
        )

        root = project_root()
        pk_root_cands = pk_data_root_candidates_rel(root)
        pk_scheme_cands = filter_injection_scheme_candidates_by_language(
            pk_analyze_scheme_xlsx_candidates_rel(root),
            lang,
            multicompound=pk_multicompound,
        )
        if not pk_root_in:
            picked_root = _pick_inventory_path_from_demand(prompt, pk_root_cands)
            if picked_root:
                pk_root_in = picked_root
        if not pk_scheme_in and pk_scheme_cands:
            picked_scheme = _pick_inventory_path_from_demand(prompt, pk_scheme_cands)
            if picked_scheme:
                pk_scheme_in = picked_scheme
            elif len(pk_scheme_cands) == 1:
                pk_scheme_in = pk_scheme_cands[0]
        if pk_multicompound and not pk_study_in:
            from ms_agent.quant.pk_input_template import (
                pick_pk_multicompound_analysis_input_template,
                pk_multicompound_analysis_input_template_candidates,
            )

            sch_rel = pk_scheme_in.replace("\\", "/") if pk_scheme_in else str(decision.pk_scheme_xlsx or "").strip().replace("\\", "/")
            sch_path = (root / sch_rel).resolve() if sch_rel else None
            cands = pk_multicompound_analysis_input_template_candidates(scheme_xlsx=sch_path)
            picked = pick_pk_multicompound_analysis_input_template(cands)
            if picked is not None:
                try:
                    pk_study_in = rel_posix(picked, root)
                except Exception:
                    pk_study_in = picked.as_posix()
    cal_root_in = str(getattr(decision, "cal_data_root", "") or "").strip()
    cal_scheme_in = str(getattr(decision, "cal_scheme_xlsx", "") or "").strip()
    cal_params_in = str(getattr(decision, "cal_parameters_xlsx", "") or "").strip()
    if analysis == "quant_cal":
        from ms_agent.paths import project_root
        from ms_agent.utils.data_inventory import (
            cal_analyze_scheme_xlsx_candidates_rel,
            cal_data_root_candidates_rel,
            cal_parameters_xlsx_candidates_rel,
        )

        root = project_root()
        cal_root_cands = cal_data_root_candidates_rel(root)
        cal_scheme_cands = cal_analyze_scheme_xlsx_candidates_rel(root)
        cal_params_cands = cal_parameters_xlsx_candidates_rel(root)
        if not cal_root_in:
            picked_root = _pick_inventory_path_from_demand(prompt, cal_root_cands)
            if picked_root:
                cal_root_in = picked_root
            elif len(cal_root_cands) == 1:
                cal_root_in = cal_root_cands[0]
        if not cal_scheme_in and cal_scheme_cands:
            picked_scheme = _pick_inventory_path_from_demand(prompt, cal_scheme_cands)
            if picked_scheme:
                cal_scheme_in = picked_scheme
            elif len(cal_scheme_cands) == 1:
                cal_scheme_in = cal_scheme_cands[0]
        if not cal_params_in and cal_params_cands:
            picked_params = _pick_inventory_path_from_demand(prompt, cal_params_cands)
            if picked_params:
                cal_params_in = picked_params
            elif len(cal_params_cands) == 1:
                cal_params_in = cal_params_cands[0]
    methodology_multicompound = bool(getattr(decision, "methodology_multicompound", False))
    meth_study_in = str(getattr(decision, "methodology_study_parameters_xlsx", "") or "").strip()
    meth_scheme_in = str(getattr(decision, "methodology_scheme_xlsx", "") or "").strip()
    if analysis == "methodology" and mtd == "plan_analyze":
        if _demand_wants_methodology_multicompound_analyze(prompt):
            methodology_multicompound = True
        elif _demand_wants_methodology_scheme_generate(prompt):
            methodology_multicompound = False
        if methodology_multicompound:
            from ms_agent.paths import project_root
            from ms_agent.methodology.methodology_input_template import (
                pick_methodology_multicompound_study_parameters,
            )
            from ms_agent.utils.data_inventory import (
                filter_methodology_analyze_scheme_candidates_by_compound_mode,
                filter_methodology_study_candidates_by_compound_mode,
                methodology_analyze_scheme_xlsx_candidates_rel,
                methodology_result_study_xlsx_candidates_rel,
                rel_posix,
            )

            root = project_root()
            study_cands = filter_methodology_study_candidates_by_compound_mode(
                methodology_result_study_xlsx_candidates_rel(root),
                multicompound=True,
            )
            scheme_cands = filter_methodology_analyze_scheme_candidates_by_compound_mode(
                methodology_analyze_scheme_xlsx_candidates_rel(root),
                multicompound=True,
            )
            if not meth_study_in and study_cands:
                study_paths = [
                    (root / c.replace("\\", "/")).resolve()
                    for c in study_cands
                    if (root / c.replace("\\", "/")).is_file()
                ]
                picked_study = pick_methodology_multicompound_study_parameters(study_paths)
                if picked_study is not None:
                    try:
                        meth_study_in = rel_posix(picked_study, root)
                    except Exception:
                        meth_study_in = picked_study.as_posix()
                elif len(study_cands) == 1:
                    meth_study_in = study_cands[0]
            if not meth_scheme_in and scheme_cands:
                picked_scheme = _pick_inventory_path_from_demand(prompt, scheme_cands)
                if picked_scheme:
                    meth_scheme_in = picked_scheme
                elif len(scheme_cands) == 1:
                    meth_scheme_in = scheme_cands[0]
    if analysis == "lcms_sequence" and not str(decision.lcms_sequence_csv or "").strip():
        from ms_agent.lcms_sequence.runner import resolve_lcms_sequence_csv
        from ms_agent.utils.data_inventory import rel_posix

        picked_seq = resolve_lcms_sequence_csv(base_dir=project_root())
        if picked_seq is not None:
            try:
                auto_seq_csv = rel_posix(picked_seq, project_root())
            except Exception:
                auto_seq_csv = picked_seq.as_posix()
    changed = (
        lang != str(decision.output_language or "").strip().lower()
        or mtd != decision.methodology_task
        or analysis != str(decision.analysis or "").strip().lower()
        or lcms_method_text != str(decision.lcms_method_text or "").strip()
        or (auto_qn_xlsx and auto_qn_xlsx != str(decision.qual_novel_input_xlsx or "").strip())
        or (auto_seq_csv and auto_seq_csv != str(decision.lcms_sequence_csv or "").strip())
        or (
            analysis == "pk_plan_generate"
            and pk_plan_in != str(decision.pk_plan_input_xlsx or "").strip()
        )
        or pk_multicompound != bool(getattr(decision, "pk_multicompound", False))
        or (
            pk_study_in
            and pk_study_in != str(getattr(decision, "pk_study_parameters_xlsx", "") or "").strip()
        )
        or (pk_root_in and pk_root_in != str(decision.pk_data_root or "").strip())
        or (pk_scheme_in and pk_scheme_in != str(decision.pk_scheme_xlsx or "").strip())
        or (cal_root_in and cal_root_in != str(getattr(decision, "cal_data_root", "") or "").strip())
        or (cal_scheme_in and cal_scheme_in != str(getattr(decision, "cal_scheme_xlsx", "") or "").strip())
        or (cal_params_in and cal_params_in != str(getattr(decision, "cal_parameters_xlsx", "") or "").strip())
        or methodology_multicompound != bool(getattr(decision, "methodology_multicompound", False))
        or (
            meth_study_in
            and meth_study_in
            != str(getattr(decision, "methodology_study_parameters_xlsx", "") or "").strip()
        )
        or (
            meth_scheme_in
            and meth_scheme_in != str(getattr(decision, "methodology_scheme_xlsx", "") or "").strip()
        )
    )
    if not changed:
        return decision
    orig_analysis = str(decision.analysis or "").strip().lower()
    updates: dict = {"output_language": lang, "methodology_task": mtd}
    if analysis != orig_analysis:
        updates["analysis"] = analysis
        updates["mode"] = "NEG"
        corr_note = _plan_msg(
            lang,
            f"系统已将 analysis 从「{orig_analysis}」校正为「{analysis}」。",
            f"System reconciled analysis from '{orig_analysis}' to '{analysis}'.",
        )
        prev_note = str(getattr(decision, "decision_uncertainty_note", "") or "").strip()
        updates["decision_uncertain"] = True
        updates["decision_uncertainty_note"] = " | ".join(
            x for x in (prev_note, corr_note) if x
        )
    if lcms_method_text != str(decision.lcms_method_text or "").strip():
        updates["lcms_method_text"] = lcms_method_text
    if auto_qn_xlsx:
        updates["qual_novel_input_xlsx"] = auto_qn_xlsx
    if auto_seq_csv:
        updates["lcms_sequence_csv"] = auto_seq_csv
    if analysis == "pk_plan_generate" and pk_plan_in:
        updates["pk_plan_input_xlsx"] = pk_plan_in
    if analysis == "quant_pk":
        updates["pk_multicompound"] = pk_multicompound
        if pk_root_in:
            updates["pk_data_root"] = pk_root_in
        if pk_scheme_in:
            updates["pk_scheme_xlsx"] = pk_scheme_in
        if pk_study_in:
            updates["pk_study_parameters_xlsx"] = pk_study_in
        updates["pk_plan_input_xlsx"] = ""
    if analysis == "methodology" and mtd == "plan_analyze":
        updates["methodology_multicompound"] = methodology_multicompound
        if meth_study_in:
            updates["methodology_study_parameters_xlsx"] = meth_study_in
        if meth_scheme_in:
            updates["methodology_scheme_xlsx"] = meth_scheme_in
    if analysis == "quant_cal":
        if cal_root_in:
            updates["cal_data_root"] = cal_root_in
        if cal_scheme_in:
            updates["cal_scheme_xlsx"] = cal_scheme_in
        if cal_params_in:
            updates["cal_parameters_xlsx"] = cal_params_in
        updates["quant_data_root"] = ""
        updates["pk_data_root"] = ""
        updates["pk_scheme_xlsx"] = ""
    return replace(decision, **updates)


def _user_mentions_output_language(text: str) -> bool:
    """demand 是否涉及输出/报告语言（含明确指令与需 LLM 理解的模糊表述）。"""
    if _detect_explicit_output_language(text):
        return True
    t = str(text or "")
    if not t.strip():
        return False
    mention_patterns = [
        r"output[_\s-]?language",
        r"输出语言",
        r"报告语言",
        r"(报告|输出|report|notes?).{0,16}(中文|英文|英语|Chinese|English)",
        r"(中文|英文|英语|Chinese|English).{0,16}(报告|输出|report|notes?)",
        r"bilingual|双语",
    ]
    for pat in mention_patterns:
        if re.search(pat, t, flags=re.I):
            return True
    return False


def _resolve_output_language(user_prompt: str, llm_value: object = None) -> str:
    """
    输出语言优先级（与 Agent 文档一致）：
    1) demand 中明确指定中/英（正则）；
    2) demand 提及语言偏好但未写死 → 采用 LLM plan JSON 的 output_language；
    3) 否则 → 按 demand 正文主要语言推断（英文输入默认 en，中文输入默认 zh）。
    """
    explicit = _detect_explicit_output_language(user_prompt)
    if explicit:
        return explicit
    from_llm = _normalize_output_language(llm_value)
    if _user_mentions_output_language(user_prompt) and from_llm:
        return from_llm
    return _infer_output_language_from_text(user_prompt)


def _safe_keep(items: Iterable[str], allowed: set[str]) -> list[str]:
    out = []
    for v in items:
        if v in allowed:
            out.append(v)
    return out


def _safe_one(value: str, allowed: set[str]) -> str:
    v = str(value or "").strip()
    if v in allowed:
        return v
    if not v or not allowed:
        return ""

    def _norm_path_like(s: str) -> str:
        t = unicodedata.normalize("NFKC", str(s or "")).strip()
        t = t.replace("\\", "/")
        t = re.sub(r"/+", "/", t)
        if t.startswith("./"):
            t = t[2:]
        if len(t) > 1 and t.endswith("/"):
            t = t[:-1]
        return t.casefold()

    def _norm_path_like_no_ws(s: str) -> str:
        # LLM 常把中文目录名误写成「ISR 数据/ISR 进样方案」这类带空格形式；
        # 这里做“忽略空白字符”归一化，仅用于兜底匹配，不改变最终返回的候选原文。
        return re.sub(r"\s+", "", _norm_path_like(s))

    nv = _norm_path_like(v)
    if not nv:
        return ""

    # 先尝试规范化后的一一对应（优先保持“候选内原样字符串”回传）
    norm_map: dict[str, list[str]] = {}
    for a in allowed:
        na = _norm_path_like(a)
        if not na:
            continue
        norm_map.setdefault(na, []).append(a)
    exact_hits = norm_map.get(nv) or []
    if len(exact_hits) == 1:
        return exact_hits[0]

    # 兼容 LLM 返回绝对路径：允许“以候选相对路径结尾”的唯一匹配
    suffix_hits: list[str] = []
    for a in allowed:
        na = _norm_path_like(a)
        if not na:
            continue
        if nv.endswith("/" + na) or nv == na:
            suffix_hits.append(a)
    if len(suffix_hits) == 1:
        return suffix_hits[0]

    # 再兜底：忽略空白差异（如 ISR 数据 vs ISR数据）
    nvw = _norm_path_like_no_ws(v)
    if nvw:
        nw_exact: list[str] = []
        for a in allowed:
            naw = _norm_path_like_no_ws(a)
            if not naw:
                continue
            if nvw == naw:
                nw_exact.append(a)
        if len(nw_exact) == 1:
            return nw_exact[0]

        nw_suffix: list[str] = []
        for a in allowed:
            naw = _norm_path_like_no_ws(a)
            if not naw:
                continue
            if nvw.endswith("/" + naw) or nvw == naw:
                nw_suffix.append(a)
        if len(nw_suffix) == 1:
            return nw_suffix[0]
    return ""


def _qual_plan_parsed_ok(
    qual_run_scope: str,
    mode: str,
    selected: list[str],
    sample_files: list[str],
    background_files: list[str],
    pos_selected_files: list[str],
    neg_selected_files: list[str],
    pos_sample_files: list[str],
    pos_background_files: list[str],
    neg_sample_files: list[str],
    neg_background_files: list[str],
) -> bool:
    """定性：至少有一种可执行的文件选择在候选内被解析到。"""
    if str(qual_run_scope).strip().lower() == "folder":
        # folder 模式走固定目录 files/POS|NEG，无需 selected/sample/background
        return True
    if selected:
        return True
    if sample_files and background_files:
        return True
    if mode == "BOTH":
        pos_ok = bool(pos_selected_files) or (bool(pos_sample_files) and bool(pos_background_files))
        neg_ok = bool(neg_selected_files) or (bool(neg_sample_files) and bool(neg_background_files))
        return pos_ok and neg_ok
    return False


def _plan_msg(lang: str, zh: str, en: str) -> str:
    return en if str(lang or "").strip().lower() == "en" else zh


def _reason_language_rule(lang: str) -> str:
    return _plan_msg(
        lang,
        "reason 须用中文撰写（可引用 demand 中的英文原文）。",
        "Write reason in English only (you may quote demand text verbatim).",
    )


def _plan_needs_mzml_candidates(user_prompt: str) -> bool:
    """非定性/ de novo 任务不必把全部 mzML 路径塞进 plan 提示。"""
    t = str(user_prompt or "")
    if _demand_wants_qual_novel(t):
        return False
    if not t.strip():
        return True
    patterns = [
        r"mzml",
        r"\.mzml",
        r"qualitative",
        r"定性",
        r"denovo",
        r"de[\s-]?novo",
        r"de[\s-]?nova",
        r"sirius",
        r"msnovelist",
        r"identif",
        r"鉴定",
        r"化合物",
        r"compound",
        r"\bpos\b",
        r"\bneg\b",
        r"正离子",
        r"负离子",
        r"background",
        r"\bblank\b",
        r"背景扣除",
        r"库比对",
        r"spectr",
    ]
    for pat in patterns:
        if re.search(pat, t, flags=re.I):
            return True
    return False


def _cap_inventory(items: list[str], limit: int) -> tuple[list[str], int]:
    if len(items) <= limit:
        return list(items), 0
    return list(items[:limit]), len(items) - limit


def _prioritize_methodology_inventory(items: list[str], limit: int) -> tuple[list[str], int]:
    if len(items) <= limit:
        return list(items), 0
    keys = ("结果分析", "上样方案", "Batch", "batch", "方法学")
    pri: list[str] = []
    seen: set[str] = set()
    for x in items:
        xl = x.lower()
        if any(k.lower() in xl for k in keys):
            if x not in seen:
                pri.append(x)
                seen.add(x)
    rest = [x for x in items if x not in seen]
    return _cap_inventory(pri + rest, limit)


def _plan_rule_scopes(user_prompt: str) -> set[str]:
    t = str(user_prompt or "")
    scopes: set[str] = {"core"}
    if _plan_needs_mzml_candidates(t):
        scopes.add("qual")
    if re.search(r"methodolog|方法学|validation|verify|验证|评估|evaluat|m10", t, flags=re.I):
        scopes.add("methodology")
    if re.search(r"(?<![a-z])pk(?![a-z])|药代|pharmacokinetic", t, flags=re.I):
        scopes.add("pk")
    if re.search(r"\bisr\b|上样再分析", t, flags=re.I):
        scopes.add("isr")
    if re.search(r"\bquant\b|MRM|quant_data", t, flags=re.I):
        scopes.add("quant")
    if _demand_wants_cal_quant(t) or re.search(
        r"\bcalbatch\b|标曲|标准曲线|calibration|quant_cal|cal_parameters",
        t,
        flags=re.I,
    ):
        scopes.add("cal")
    if _demand_wants_qual_novel(t) or re.search(
        r"新化合物|未知图谱|胆汁酸|代谢物注释|qual[_\s-]?novel",
        t,
        flags=re.I,
    ):
        scopes.add("qual_novel")
    if _demand_wants_lcms_params(t) or _demand_wants_lcms_sequence(t) or re.search(
        r"lcms|instrument_params|sequence_settings|\.dam\b|\.dab\b|dam文件|dab文件|shimadzu|岛津|lc-ms|lc/ms|sciex|analyst",
        t,
        flags=re.I,
    ):
        scopes.add("lcms")
    if re.search(r"validation|验证|评估|method\s+valid", t, flags=re.I):
        scopes.add("methodology")
    if scopes == {"core"}:
        scopes |= {"methodology", "pk"}
    return scopes


def try_parse_json_from_text(text: str) -> Optional[dict]:
    """从 LLM 回复中提取第一个 JSON 对象。"""
    try:
        return json.loads(text)
    except Exception:
        pass
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, flags=re.I)
    if fence:
        try:
            return json.loads(fence.group(1))
        except Exception:
            pass
    start = text.find("{")
    if start >= 0:
        depth = 0
        in_str = False
        esc = False
        for i, ch in enumerate(text[start:], start=start):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : i + 1]
                    try:
                        return json.loads(candidate)
                    except Exception:
                        break
    return None


def _parse_bool_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "yes", "on"}


def _parse_decision_uncertainty(data: dict) -> tuple[bool, str]:
    uncertain = _parse_bool_flag(
        data.get("decision_uncertain", data.get("needs_user_confirmation", False))
    )
    note = str(
        data.get("decision_uncertainty_note")
        or data.get("uncertainty_note")
        or data.get("confirmation_note")
        or ""
    ).strip()
    return uncertain, note


def plan_mode_from_env() -> str:
    """staged（默认）| legacy。"""
    mode = os.environ.get("MS_AGENT_PLAN_MODE", "staged").strip().lower()
    if mode in {"legacy", "single", "one", "1", "old"}:
        return "legacy"
    return "staged"


def _collect_plan_rules(scopes: set[str], lang: str = "zh") -> list[str]:
    rules: list[str] = [
        "**analysis 的选择以 demand（用户本次 plan 原文）为第一依据**，不得仅因预扫描列表里「已同时具备 PK数据目录候选与 PK进样方案 xlsx 候选」就自动选 quant_pk。"
        "reason：只解释**当前返回的 analysis** 如何贴合 demand。"
        "当 analysis 为 methodology、quant、quant_pk、pk_plan_generate、lcms_params、qual_novel 或 qc_only 时，reason **不得**提及 mzML、定性、POS/NEG/BOTH。",
        "analysis 只能是 quant、quant_pk、quant_isr、quant_cal、methodology、qual、qc_only、pk_plan_generate、isr_plan_generate、lcms_params、qual_novel。",
        "当 analysis=quant 或 quant_pk 或 quant_isr 或 quant_cal 或 pk_plan_generate 或 isr_plan_generate 或 lcms_params 或 qual_novel 时：mode 固定 NEG。",
        "若无法决策，用 qc_only，其余路径字段填空字符串。",
        "output_language 只能是 zh 或 en；若 demand 未指定语言，与 demand 正文主语言一致（纯英文→en）。",
        "decision_uncertain：当 demand 含糊、多种 analysis 皆合理、仅在多个候选中猜测路径、"
        "或你对 analysis/子任务/单多组分判定把握不高时设为 true，并在 decision_uncertainty_note "
        "简要说明不确定原因及可能的其他选项；把握充分时 decision_uncertain=false 且 decision_uncertainty_note=\"\"。",
        _reason_language_rule(lang),
    ]
    if "qual" in scopes:
        rules.extend([
            "仅当 analysis=qual 时，reason 才可涉及 mzML 与离子模式。",
            "de novo / SIRIUS / MSNovelist → analysis=qual, qual_denova=true；否则 qual_denova=false。",
            "mzml_candidates 为qual_data下 .mzML；selected/sample/background 只能从中精确匹配选取。",
            "mode 为 POS、NEG 或 BOTH；qual_run_scope 默认 single，仅用户明确批量/文件夹时用 folder。",
            "qual_run_scope=single 时 selected_files 须覆盖 sample_files 与 background_files。",
        ])
    if "methodology" in scopes:
        rules.extend([
            "方法学验证/评估/validation（未提生成方案）→ methodology + plan_analyze。",
            "generate plans / 生成上样或进样方案（含 for methodology evaluation）→ plan_generate。",
            "analyze methodology results / Batch 结果分析 → plan_analyze。",
            "不得仅因存在 methodology_plan_xlsx_candidates 就把评估判成 plan_generate。",
            "plan_analyze：Batch 通常在「input_data/methodology_data/data」；plan_generate：输入在「input_data/methodology_data/scheme」。",
            "methodology_input_xlsx 须与 output_language 一致：zh→方法学分析输入模板.xlsx，en→methodology_analysis_input_template.xlsx。",
            "plan_analyze 离子对由方法学结果分析输入模板 xlsx 提供。",
            "多待测物/多化合物方法学 **结果分析**（validation/evaluation/analyze Batch results，非仅生成进样方案）"
            "→ methodology + plan_analyze 且 **methodology_multicompound=true**；"
            "填写 methodology_study_parameters_xlsx（data 下 ``methodology_results_analysis_input_template_multicompound.xlsx`` 等）"
            "与 methodology_scheme_xlsx（scheme 下 ``injection_scheme_input_multicompound.xlsx`` 等）。"
            "单待测物方法学分析仍用 plan_analyze 且 methodology_multicompound=false。",
            "**不得**仅因存在 multicompound 模板/方案文件就设 methodology_multicompound=true，须由 demand 语义判定。",
        ])
    if "pk" in scopes:
        rules.extend([
            "药代结果/报告/回算/药时曲线/PK analysis/profile → **quant_pk**（填 pk_data_root、pk_scheme_xlsx）。",
            "pk_scheme_xlsx 须与 output_language 一致：zh 选「上样方案输出.xlsx」，en 单待测物选 injection_scheme_input.xlsx、多待测物选 injection_scheme_input_multicompound.xlsx。",
            "**仅当** demand 明确 generate/create/injection scheme/进样表/上样方案 → pk_plan_generate（填 pk_plan_input_xlsx）。",
            "多物质/多个待测物 PK **定量分析**（run/analyse multicompound PK analysis、PKBatch 药时曲线等）→ **quant_pk** 且 pk_multicompound=true；"
            "**不是** pk_plan_generate。",
            "多物质 PK **进样方案生成**（仅 generate plan/scheme、未提分析/报告）→ pk_plan_generate + pk_plan_input_xlsx 选 *multiple_compounds* 输入表。",
            "同句既要方案又要报告时，以用户强调的主目标为准。",
        ])
    if "isr" in scopes:
        rules.extend([
            "ISR 结果分析 → quant_isr；只要 ISR 进样表 → isr_plan_generate。",
            "isr_scheme_xlsx 须与 output_language 一致：zh 选「上样方案输出.xlsx」，en 选 injection_scheme_input.xlsx。",
        ])
    if "cal" in scopes:
        rules.extend([
            "标曲/标准曲线/未知样品回算（CalBatch + Cal_parameters，非药代/ISR）→ **quant_cal**（填 cal_data_root、cal_scheme_xlsx、cal_parameters_xlsx）。",
            "run quant analysis on CalBatch / calibration analysis → **quant_cal**（不是 quant、quant_pk）。",
            "cal_data_root 须为 cal_data_root_candidates 中一项（如 CalBatch）。",
        ])
    if "quant" in scopes:
        rules.extend([
            "analysis=quant 时 quant_data_root 须为 quant_data_root_candidates 中一项。",
            "demand 含 CalBatch/标曲/calibration 时 → **quant_cal**，勿选 quant。",
        ])
    if "lcms" in scopes:
        rules.extend([
            "「做液质参数设置」「液质参数配置」「生成 dam/dem 方法文件」等 → **必须** analysis=lcms_params（不是 methodology、qual、quant、lcms_sequence）。",
            "设置/生成液质仪器方法参数、Shimadzu .dam 方法文件 → analysis=lcms_params。",
            "「sequence_settings」「进样序列」「生成 .dab / Analyst 序列」→ **必须** analysis=lcms_sequence（不是 lcms_params、methodology）。",
            "lcms_params 时填写 lcms_params_dam_template（.dam 模板）与 lcms_params_csv（参数表）；"
            "定量参数设置/MRM → 使用 quan_params_input.csv；定性参数设置/QTOF/IDA → 使用 qual_params_input.csv；"
            "若 demand 已包含完整 LC/MS 条件正文，可填 lcms_method_text（原文或留空由系统自动抽取），此时优先用文本生成参数 CSV；"
            "无方法学文本时才需要 lcms_params_csv。"
            "各仅 1 个候选时可留空；默认定量模板 LC-MSMS_quant_template.dam，默认定性模板 IDA_POS.dam/IDA_NEG.dam。",
            "lcms_params 输出目录固定为 --out/LCMS_Parameters/。",
            "lcms_sequence 时填写 lcms_sequence_csv（「input_data/sequence_settings/」下 sequence_input.csv 等）；仅 1 个候选时可留空。",
            "lcms_sequence 输出目录固定为 --out/LCMS_Sequence/。",
        ])
    if "qual_novel" in scopes:
        rules.extend([
            "新化合物鉴别 / 未知图谱 xlsx 系统注释 / 胆汁酸或代谢物峰表注释 → **必须** analysis=qual_novel（不是 qual、qual_denova、lcms_params）。",
            "qual_novel 时填写 qual_novel_input_xlsx（xlsx/csv/tsv 路径，须为 qual_novel_xlsx_candidates 中一项）；仅 1 个候选时可留空。",
            "qual_novel_domain 可选 bile_acid、metabolite 或 auto（默认 auto，由路径/需求推断）。",
            "qual_novel 输出目录固定为 --out/qual_denova/。",
        ])
    return rules


def _plan_system_prompt(*, compact: bool) -> str:
    if compact:
        return (
            "你是质谱数据调度助手。根据 demand 与 user 中的目录候选，"
            "严格返回单个 JSON 对象（无 markdown、无额外文字）。"
            "字段含义见 user.rules；未使用字段：字符串置 \"\"，列表置 []，mode 非 qual 时固定 NEG。"
            "必填顶层键：analysis, mode, qual_run_scope, qual_denova, qual_denova_files, "
            "selected_files, sample_files, background_files, pos_selected_files, neg_selected_files, "
            "pos_sample_files, pos_background_files, neg_sample_files, neg_background_files, "
            "quant_data_root, methodology_path, methodology_task, methodology_input_xlsx, "
            "pk_data_root, pk_scheme_xlsx, pk_plan_input_xlsx, isr_plan_input_xlsx, isr_pk_curve_data, "
            "isr_data_root, isr_scheme_xlsx, lcms_params_dam_template, lcms_params_csv, lcms_method_text, "
            "lcms_sequence_csv, qual_novel_input_xlsx, qual_novel_domain, output_language, reason, "
            "decision_uncertain, decision_uncertainty_note。"
        )
    return (
        "你是质谱数据调度助手。对 PK/药代类需求：**先判断 demand 里用户当前这一步要的交付物是什么**"
        "（只要「药代/PK 上样方案」且输入在「input_data/quant_data/pk/scheme」→ pk_plan_generate；"
        "只要「方法学」上样方案（methodology_data/scheme）→ methodology+plan_generate；"
        "要「回算浓度/药时曲线/药代 HTML 报告/跑 result/运行药代分析/出药代报告」"
        "或中文自然表述如「对 PKBatch / quant_data/pk/data 下的数据做药代分析」→ **quant_pk**）。"
        "若 demand 明确为**多种待测物/多物质**的 PK **定量/分析/回算**（非仅生成进样方案），"
        "则 quant_pk 时设 **pk_multicompound=true**，并填写 pk_study_parameters_xlsx"
        "（须为 pk/data 下 ``PK_analysis_input_template_multicompound.xlsx`` 或同名候选）。"
        "单待测物药代定量仍用 quant_pk 且 pk_multicompound=false。"
        "若 demand 明确为**多种待测物/多化合物**的方法学 **结果分析/验证/评估**（非仅生成进样方案），"
        "则 methodology+plan_analyze 时设 **methodology_multicompound=true**，并填写 methodology_study_parameters_xlsx"
        "（须为 methodology_result_study_xlsx_candidates 中的 multicompound 模板）与 methodology_scheme_xlsx"
        "（须为 methodology_analyze_scheme_xlsx_candidates 中的 multicompound 进样方案）。"
        "单待测物方法学分析仍用 plan_analyze 且 methodology_multicompound=false。"
        "对 **ISR（上样再分析）**："
        "只要「ISR 进样表/上样方案」且输入在「input_data/quant_data/isr/scheme」→ **isr_plan_generate**；"
        "要「ISR 定量结果/回算/药时曲线/HTML 报告」→ **quant_isr**。"
        "要「做液质参数设置」「液质参数配置」「设置/生成液质仪器方法参数、Shimadzu .dam/.dem 方法文件」"
        "→ **lcms_params**（输入在「input_data/instrument_params/」，输出 --out/LCMS_Parameters/；**不是**方法学 methodology）。"
        "要「sequence_settings」「进样序列」「由 CSV 生成 SCIEX Analyst .dab 序列」"
        "→ **lcms_sequence**（输入在「input_data/sequence_settings/」，输出 --out/LCMS_Sequence/；**不是** lcms_params）。"
        "不要仅凭出现「PK分析」「药代分析」「ISR」等宽泛词就选 quant_pk 或 quant_isr。"
        "项目根下约定存在 ``input_data/``，其内含 ``qual_data/``、``quant_data/``、``methodology_data/``；"
        "系统已预扫描这些目录下的文件与文件夹（相对项目根的路径字符串）。"
        "你必须严格返回 JSON，字段："
        '{"analysis": "quant|quant_pk|quant_isr|quant_cal|methodology|qual|qc_only|pk_plan_generate|isr_plan_generate|lcms_params|lcms_sequence|qual_novel",'
        ' "cal_data_root": "", "cal_scheme_xlsx": "", "cal_parameters_xlsx": "",'
        ' "mode": "POS|NEG|BOTH",'
        ' "qual_run_scope": "single|folder", "qual_denova": true|false, "qual_denova_files": [],'
        ' "selected_files": [], "sample_files": [], "background_files": [],'
        ' "pos_selected_files": [], "neg_selected_files": [],'
        ' "pos_sample_files": [], "pos_background_files": [], "neg_sample_files": [], "neg_background_files": [],'
        ' "quant_data_root": "", "methodology_path": "", "methodology_task": "", "methodology_input_xlsx": "",'
        ' "pk_data_root": "", "pk_scheme_xlsx": "", "pk_plan_input_xlsx": "",'
        ' "pk_multicompound": true|false, "pk_study_parameters_xlsx": "",'
        ' "methodology_multicompound": true|false, "methodology_study_parameters_xlsx": "", "methodology_scheme_xlsx": "",'
        ' "isr_plan_input_xlsx": "", "isr_pk_curve_data": "", "isr_data_root": "", "isr_scheme_xlsx": "",'
        ' "lcms_params_dam_template": "", "lcms_params_csv": "", "lcms_method_text": "",'
        ' "lcms_sequence_csv": "",'
        ' "qual_novel_input_xlsx": "", "qual_novel_domain": "auto|bile_acid|metabolite",'
        ' "output_language": "zh|en", "reason": "",'
        ' "decision_uncertain": true|false, "decision_uncertainty_note": ""}。'
        "不允许添加任何额外文字或解释。"
    )


def _build_prompt(
    *,
    user_prompt: str,
    mzml_relative_paths: list[str],
    qual_inventory: list[str],
    quant_inventory: list[str],
    quant_data_root_candidates: list[str],
    methodology_inventory: list[str],
    methodology_plan_xlsx_candidates: list[str],
    methodology_analyze_scheme_xlsx_candidates: list[str],
    methodology_result_study_xlsx_candidates: list[str],
    pk_plan_xlsx_candidates: list[str],
    pk_data_root_candidates: list[str],
    pk_analyze_scheme_xlsx_candidates: list[str],
    isr_plan_xlsx_candidates: list[str],
    isr_pk_curve_data_candidates: list[str],
    isr_data_root_candidates: list[str],
    isr_analyze_scheme_xlsx_candidates: list[str],
    cal_data_root_candidates: list[str],
    cal_analyze_scheme_xlsx_candidates: list[str],
    cal_parameters_xlsx_candidates: list[str],
    lcms_params_dam_template_candidates: list[str],
    lcms_params_csv_candidates: list[str],
    lcms_sequence_csv_candidates: list[str],
    qual_novel_xlsx_candidates: list[str],
) -> list[dict[str, str]]:
    lang = _resolve_output_language(user_prompt, None)
    needs_mzml = _plan_needs_mzml_candidates(user_prompt)
    rule_scopes = _plan_rule_scopes(user_prompt)
    system = _plan_system_prompt(compact=not needs_mzml)
    mzml_for_prompt = list(mzml_relative_paths) if needs_mzml else []
    qual_for_prompt, qual_omitted = (
        (list(qual_inventory), 0)
        if needs_mzml
        else _cap_inventory(qual_inventory, 40)
    )
    quant_for_prompt, quant_omitted = (
        (list(quant_inventory), 0)
        if needs_mzml
        else _cap_inventory(quant_inventory, 40)
    )
    meth_for_prompt, meth_omitted = (
        (list(methodology_inventory), 0)
        if needs_mzml
        else _prioritize_methodology_inventory(methodology_inventory, 60)
    )
    user: dict = {
        "demand": user_prompt,
        "output_language": lang,
        "intent_priority": "以 demand 的表述为最高优先级决定 analysis 与 methodology_task；"
        "若宽泛目标与**明确交付物**同句出现，**以明确交付物为准**。"
        "方法学：仅 validation/evaluation（无 generate plans）→ plan_analyze；"
        "generate plans / injection scheme（含 for methodology evaluation）→ plan_generate；"
        "analyze Batch results → plan_analyze。",
        "mzml_candidates": mzml_for_prompt,
        "qual_directory_inventory": qual_for_prompt,
        "quant_directory_inventory": quant_for_prompt,
        "quant_data_root_candidates": quant_data_root_candidates,
        "methodology_inventory": meth_for_prompt,
        "methodology_plan_xlsx_candidates": methodology_plan_xlsx_candidates,
        "methodology_analyze_scheme_xlsx_candidates": methodology_analyze_scheme_xlsx_candidates,
        "methodology_result_study_xlsx_candidates": methodology_result_study_xlsx_candidates,
        "pk_plan_xlsx_candidates": pk_plan_xlsx_candidates,
        "pk_data_root_candidates": pk_data_root_candidates,
        "pk_analyze_scheme_xlsx_candidates": pk_analyze_scheme_xlsx_candidates,
        "isr_plan_xlsx_candidates": isr_plan_xlsx_candidates,
        "isr_pk_curve_data_candidates": isr_pk_curve_data_candidates,
        "isr_data_root_candidates": isr_data_root_candidates,
        "isr_analyze_scheme_xlsx_candidates": isr_analyze_scheme_xlsx_candidates,
        "cal_data_root_candidates": cal_data_root_candidates,
        "cal_analyze_scheme_xlsx_candidates": cal_analyze_scheme_xlsx_candidates,
        "cal_parameters_xlsx_candidates": cal_parameters_xlsx_candidates,
        "lcms_params_dam_template_candidates": lcms_params_dam_template_candidates,
        "lcms_params_csv_candidates": lcms_params_csv_candidates,
        "lcms_sequence_csv_candidates": lcms_sequence_csv_candidates,
        "qual_novel_xlsx_candidates": qual_novel_xlsx_candidates,
        "rules": _collect_plan_rules(rule_scopes, lang),
    }
    if not needs_mzml and mzml_relative_paths:
        user["mzml_candidates_note"] = _plan_msg(
            lang,
            f"已省略 {len(mzml_relative_paths)} 条 mzML 路径（仅 analysis=qual 时需要；"
            "若用户要做定性，请返回 analysis=qual 并在 selected_files 等字段填写相对路径）。",
            f"Omitted {len(mzml_relative_paths)} mzML paths (only needed for analysis=qual; "
            "if the user wants qualitative analysis, return analysis=qual and pick paths in selected_files).",
        )
    if qual_omitted:
        user["qual_directory_inventory_note"] = _plan_msg(
            lang,
            f"定性目录清单已截断，另有 {qual_omitted} 条未列出。",
            f"Qual directory inventory truncated; {qual_omitted} more entries omitted.",
        )
    if quant_omitted:
        user["quant_directory_inventory_note"] = _plan_msg(
            lang,
            f"定量目录清单已截断，另有 {quant_omitted} 条未列出。",
            f"Quant directory inventory truncated; {quant_omitted} more entries omitted.",
        )
    if meth_omitted:
        user["methodology_inventory_note"] = _plan_msg(
            lang,
            f"方法学目录清单已截断，另有 {meth_omitted} 条未列出。",
            f"Methodology directory inventory truncated; {meth_omitted} more entries omitted.",
        )
    return [{"role": "system", "content": system}, {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


def _parse_response(
    resp: str,
    *,
    user_prompt: str,
    mzml_relative_paths: list[str],
    quant_data_root_candidates: list[str],
    methodology_inventory: list[str],
    methodology_plan_xlsx_candidates: list[str],
    methodology_analyze_scheme_xlsx_candidates: list[str],
    methodology_result_study_xlsx_candidates: list[str],
    pk_plan_xlsx_candidates: list[str],
    pk_data_root_candidates: list[str],
    pk_analyze_scheme_xlsx_candidates: list[str],
    isr_plan_xlsx_candidates: list[str],
    isr_pk_curve_data_candidates: list[str],
    isr_data_root_candidates: list[str],
    isr_analyze_scheme_xlsx_candidates: list[str],
    cal_data_root_candidates: list[str],
    cal_analyze_scheme_xlsx_candidates: list[str],
    cal_parameters_xlsx_candidates: list[str],
    lcms_params_dam_template_candidates: list[str],
    lcms_params_csv_candidates: list[str],
    lcms_sequence_csv_candidates: list[str],
    qual_novel_xlsx_candidates: list[str],
) -> PlanDecision:
    allowed_mzml = set(mzml_relative_paths)
    allowed_quant = set(quant_data_root_candidates)
    allowed_meth = set(methodology_inventory)
    allowed_pk_plan = set(pk_plan_xlsx_candidates)
    allowed_pk = set(pk_data_root_candidates)
    allowed_isr_plan = set(isr_plan_xlsx_candidates)
    allowed_isr_curve = set(isr_pk_curve_data_candidates)
    allowed_isr_root = set(isr_data_root_candidates)
    allowed_cal_root = set(cal_data_root_candidates)
    allowed_cal_scheme = set(cal_analyze_scheme_xlsx_candidates)
    allowed_cal_params = set(cal_parameters_xlsx_candidates)
    allowed_lcms_dam = set(lcms_params_dam_template_candidates)
    allowed_lcms_csv = set(lcms_params_csv_candidates)
    allowed_lcms_seq = set(lcms_sequence_csv_candidates)
    allowed_qual_novel_xlsx = set(qual_novel_xlsx_candidates)

    output_language = _resolve_output_language(user_prompt, None)

    data = try_parse_json_from_text(resp)
    if data is None:
        resp_stripped = str(resp or "").strip()
        if not resp_stripped:
            retry_msg = _plan_msg(
                output_language,
                "LLM 返回为空。请检查模型名称是否支持 chat/completions、API Key/配额，"
                "或尝试换用 qwen-plus / qwen-max 等文本模型（gui-plus 类模型可能不适合纯 JSON 计划）。",
                "LLM returned an empty response. Check model name (chat/completions), API key/quota, "
                "or try a text model such as qwen-plus / qwen-max (gui-plus models may not suit JSON-only planning).",
            )
            reason = "LLM empty response"
        else:
            retry_msg = _plan_msg(
                output_language,
                "LLM 未返回可解析的 JSON 计划。请重新编写需求说明或 plan（确保模型只输出 JSON、无额外文字）后重试。",
                "LLM did not return parseable JSON. Revise the plan/requirements "
                "(model must output JSON only, no extra prose) and retry.",
            )
            reason = "LLM non-JSON"
        return PlanDecision(
            analysis="qc_only",
            mode="NEG",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason=reason,
            plan_requires_user_retry=True,
            plan_retry_message=retry_msg,
            raw_response=resp,
            output_language=output_language,
        )

    output_language = _resolve_output_language(user_prompt, data.get("output_language"))

    from ms_agent.utils.data_inventory import (
        filter_injection_scheme_candidates_by_language,
        filter_methodology_plan_input_candidates_by_language,
    )
    from ms_agent.utils.i18n import injection_scheme_output_basename

    allowed_plan_xlsx = set(
        filter_methodology_plan_input_candidates_by_language(
            methodology_plan_xlsx_candidates, output_language
        )
    )
    _pk_mc_hint = _demand_wants_pk_multicompound_quant(user_prompt) or str(
        data.get("pk_multicompound", "")
    ).strip().lower() in {"true", "1", "yes", "on"}
    allowed_pk_scheme = set(
        filter_injection_scheme_candidates_by_language(
            pk_analyze_scheme_xlsx_candidates,
            output_language,
            multicompound=_pk_mc_hint,
        )
    )
    allowed_isr_scheme = set(
        filter_injection_scheme_candidates_by_language(
            isr_analyze_scheme_xlsx_candidates, output_language
        )
    )

    if "analysis" not in data:
        return PlanDecision(
            analysis="qc_only",
            mode="NEG",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason="JSON 缺少 analysis 字段",
            plan_requires_user_retry=True,
            plan_retry_message="LLM 返回的 JSON 中缺少必需的 analysis 字段。请重新填写 plan。",
            raw_response=resp,
            output_language=output_language,
        )
    _av = data.get("analysis")
    analysis = str(_av).strip().lower() if _av is not None else ""
    if not analysis:
        return PlanDecision(
            analysis="qc_only",
            mode="NEG",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason="analysis 为空",
            plan_requires_user_retry=True,
            plan_retry_message='analysis 不能为空；若无法归类请显式填写 "qc_only"。请重新填写 plan。',
            raw_response=resp,
            output_language=output_language,
        )
    if analysis not in {
        "quant",
        "quant_pk",
        "quant_isr",
        "quant_cal",
        "methodology",
        "qual",
        "qc_only",
        "pk_plan_generate",
        "isr_plan_generate",
        "lcms_params",
        "lcms_sequence",
        "qual_novel",
    }:
        return PlanDecision(
            analysis="qc_only",
            mode="NEG",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason=f"非法 analysis：{_av!r}",
            plan_requires_user_retry=True,
            plan_retry_message=(
                f'analysis 须为 quant、quant_pk、quant_isr、quant_cal、methodology、qual、qc_only、pk_plan_generate、isr_plan_generate、lcms_params、lcms_sequence、qual_novel 之一；'
                f"当前无法解析：{_av!r}。请重新填写 plan。"
            ),
            raw_response=resp,
            output_language=output_language,
        )

    if _demand_wants_methodology_multicompound_analyze(user_prompt):
        analysis = "methodology"
    elif _demand_wants_pk_multicompound_quant(user_prompt):
        analysis = "quant_pk"
    elif _demand_wants_cal_quant(user_prompt):
        analysis = "quant_cal"

    mode_raw = data.get("mode", "NEG")
    mode_stripped = str(mode_raw).strip()
    mode_s = mode_stripped.upper()
    if analysis == "qual" and mode_stripped and mode_s not in {"POS", "NEG", "BOTH"}:
        return PlanDecision(
            analysis="qual",
            mode="NEG",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason=f"非法 mode：{mode_raw!r}",
            plan_requires_user_retry=True,
            plan_retry_message='定性分析时 mode 须为 POS、NEG 或 BOTH（或省略由系统默认）。当前无法解析。请重新填写 plan。',
            raw_response=resp,
            output_language=output_language,
        )
    mode = mode_s if mode_s in {"POS", "NEG", "BOTH"} else "NEG"
    if analysis in {"quant", "quant_pk", "quant_isr", "quant_cal", "pk_plan_generate", "isr_plan_generate", "lcms_params", "lcms_sequence", "qual_novel"}:
        mode = "NEG"

    if analysis == "qual" and ("qual_run_scope" not in data):
        return PlanDecision(
            analysis="qual",
            mode=mode,
            qual_run_scope="single",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason="缺少 qual_run_scope 字段",
            plan_requires_user_retry=True,
            plan_retry_message='定性分析时必须返回 qual_run_scope（"single" 或 "folder"）。请重新填写 plan。',
            raw_response=resp,
            output_language=output_language,
        )

    qual_run_scope_raw = str(data.get("qual_run_scope", "single")).strip().lower()
    qual_run_scope = qual_run_scope_raw if qual_run_scope_raw in {"single", "folder"} else "single"
    if analysis == "qual" and qual_run_scope_raw and qual_run_scope_raw not in {"single", "folder"}:
        return PlanDecision(
            analysis="qual",
            mode=mode,
            qual_run_scope="single",
            selected_files=[],
            sample_files=[],
            background_files=[],
            pos_selected_files=[],
            neg_selected_files=[],
            pos_sample_files=[],
            pos_background_files=[],
            neg_sample_files=[],
            neg_background_files=[],
            quant_data_root="",
            methodology_path="",
            methodology_task="",
            methodology_input_xlsx="",
            reason=f"非法 qual_run_scope：{qual_run_scope_raw!r}",
            plan_requires_user_retry=True,
            plan_retry_message='定性分析时 qual_run_scope 须为 "single" 或 "folder"。请重新填写 plan。',
            raw_response=resp,
            output_language=output_language,
        )
    if analysis != "qual":
        qual_run_scope = "single"

    selected_raw = data.get("selected_files") or []
    selected = _safe_keep([str(x) for x in selected_raw], allowed_mzml)
    sample_raw = data.get("sample_files") or []
    sample_files = _safe_keep([str(x) for x in sample_raw], allowed_mzml)
    bg_raw = data.get("background_files") or []
    background_files = _safe_keep([str(x) for x in bg_raw], allowed_mzml)

    pos_selected_files = _safe_keep([str(x) for x in (data.get("pos_selected_files") or [])], allowed_mzml)
    neg_selected_files = _safe_keep([str(x) for x in (data.get("neg_selected_files") or [])], allowed_mzml)
    pos_sample_files = _safe_keep([str(x) for x in (data.get("pos_sample_files") or [])], allowed_mzml)
    pos_background_files = _safe_keep([str(x) for x in (data.get("pos_background_files") or [])], allowed_mzml)
    neg_sample_files = _safe_keep([str(x) for x in (data.get("neg_sample_files") or [])], allowed_mzml)
    neg_background_files = _safe_keep([str(x) for x in (data.get("neg_background_files") or [])], allowed_mzml)
    qual_denova = bool(data.get("qual_denova", False)) if analysis == "qual" else False
    qual_denova_files = _safe_keep([str(x) for x in (data.get("qual_denova_files") or [])], allowed_mzml)
    if not qual_denova:
        qual_denova_files = []

    qroot = _safe_one(str(data.get("quant_data_root", "")), allowed_quant)
    if analysis != "quant":
        qroot = ""
    mpath = _safe_one(str(data.get("methodology_path", "")), allowed_meth)
    if analysis != "methodology":
        mpath = ""

    mt_raw = str(data.get("methodology_task", "")).strip().lower()
    if analysis == "methodology":
        if mt_raw not in {"plan_generate", "plan_analyze", "pk_analyze"}:
            return PlanDecision(
                analysis="methodology",
                mode="NEG",
                selected_files=selected,
                sample_files=sample_files,
                background_files=background_files,
                pos_selected_files=pos_selected_files,
                neg_selected_files=neg_selected_files,
                pos_sample_files=pos_sample_files,
                pos_background_files=pos_background_files,
                neg_sample_files=neg_sample_files,
                neg_background_files=neg_background_files,
                quant_data_root="",
                methodology_path=mpath,
                methodology_task="",
                methodology_input_xlsx="",
                reason=f"methodology_task 无效或缺失（LLM 返回：{mt_raw!r}）",
                plan_requires_user_retry=True,
                plan_retry_message=(
                    "方法学分析须明确子任务：请在 plan 的 JSON 中将 methodology_task 设为 "
                    "plan_generate（生成上样方案）或 plan_analyze（方法学结果/上样分析）。"
                    "药代专用「PK上样方案」目录下的进样表生成请用 analysis=pk_plan_generate；"
                    "药代/PKBatch 定量分析请使用 analysis=quant_pk（勿再放入 methodology）。"
                    "若沿用旧版计划，仍可填 pk_analyze。当前返回值无法识别，请重新填写 plan 后重试。"
                ),
                raw_response=resp,
                output_language=output_language,
            )
        methodology_task = _reconcile_methodology_task(user_prompt, mt_raw)
    else:
        methodology_task = ""

    minput = _safe_one(str(data.get("methodology_input_xlsx", "")), allowed_plan_xlsx)
    if analysis == "methodology" and methodology_task == "plan_generate":
        if not minput and len(allowed_plan_xlsx) == 1:
            minput = sorted(allowed_plan_xlsx)[0]
    else:
        minput = ""

    pk_plan_in = _safe_one(str(data.get("pk_plan_input_xlsx", "")), allowed_pk_plan)
    if analysis == "pk_plan_generate":
        if not pk_plan_in and len(allowed_pk_plan) == 1:
            pk_plan_in = sorted(allowed_pk_plan)[0]
        pk_plan_in = _reconcile_pk_plan_input_xlsx(user_prompt, pk_plan_in, allowed_pk_plan)
    else:
        pk_plan_in = ""

    isr_plan_in = _safe_one(str(data.get("isr_plan_input_xlsx", "")), allowed_isr_plan)
    isr_curve = _safe_one(str(data.get("isr_pk_curve_data", "")), allowed_isr_curve)
    if analysis == "isr_plan_generate":
        if not isr_plan_in and len(allowed_isr_plan) == 1:
            isr_plan_in = sorted(allowed_isr_plan)[0]
        if not isr_curve and len(allowed_isr_curve) == 1:
            isr_curve = sorted(allowed_isr_curve)[0]
    else:
        isr_plan_in = ""
        isr_curve = ""

    lcms_dam = _safe_one(str(data.get("lcms_params_dam_template", "")), allowed_lcms_dam)
    lcms_csv = _safe_one(str(data.get("lcms_params_csv", "")), allowed_lcms_csv)
    lcms_method_text = str(data.get("lcms_method_text", "") or "").strip()
    lcms_seq = _safe_one(str(data.get("lcms_sequence_csv", "")), allowed_lcms_seq)
    if analysis == "lcms_sequence":
        if not lcms_seq and len(allowed_lcms_seq) == 1:
            lcms_seq = sorted(allowed_lcms_seq)[0]
        lcms_dam = ""
        lcms_csv = ""
        lcms_method_text = ""
    elif analysis == "lcms_params":
        if not lcms_method_text:
            from ms_agent.lcms_params.method_text import extract_lcms_method_text_from_prompt

            lcms_method_text = extract_lcms_method_text_from_prompt(user_prompt) or ""
        if not lcms_dam and len(allowed_lcms_dam) == 1:
            lcms_dam = sorted(allowed_lcms_dam)[0]
        if not lcms_csv and len(allowed_lcms_csv) == 1 and not lcms_method_text:
            lcms_csv = sorted(allowed_lcms_csv)[0]
        lcms_seq = ""
    else:
        lcms_dam = ""
        lcms_csv = ""
        lcms_method_text = ""
        lcms_seq = ""

    qual_novel_xlsx = _safe_one(str(data.get("qual_novel_input_xlsx", "")), allowed_qual_novel_xlsx)
    qual_novel_domain = str(data.get("qual_novel_domain", "") or "").strip().lower()
    if qual_novel_domain not in {"", "auto", "bile_acid", "metabolite"}:
        qual_novel_domain = "auto"
    if analysis == "qual_novel":
        if not qual_novel_xlsx and len(allowed_qual_novel_xlsx) == 1:
            qual_novel_xlsx = sorted(allowed_qual_novel_xlsx)[0]
        if not qual_novel_domain:
            qual_novel_domain = "auto"
    else:
        qual_novel_xlsx = ""
        qual_novel_domain = ""

    pk_want = (analysis == "methodology" and methodology_task == "pk_analyze") or analysis == "quant_pk"
    isr_want = analysis == "quant_isr"
    pk_root = _safe_one(str(data.get("pk_data_root", "")), allowed_pk) if pk_want else ""

    pk_scheme = ""
    if pk_want:
        pk_scheme = _safe_one(str(data.get("pk_scheme_xlsx", "")), allowed_pk_scheme)
        if not pk_scheme and len(allowed_pk_scheme) == 1:
            pk_scheme = sorted(allowed_pk_scheme)[0]

    pk_multicompound = False
    pk_study_xlsx = ""
    if analysis == "quant_pk":
        raw_mc = data.get("pk_multicompound", False)
        if isinstance(raw_mc, bool):
            pk_multicompound = raw_mc
        elif str(raw_mc).strip().lower() in {"true", "1", "yes", "on"}:
            pk_multicompound = True
        if _demand_wants_pk_multicompound_quant(user_prompt):
            pk_multicompound = True
        if pk_multicompound:
            from ms_agent.paths import project_root
            from ms_agent.quant.pk_input_template import (
                pick_pk_multicompound_analysis_input_template,
                pk_multicompound_analysis_input_template_candidates,
            )
            from ms_agent.utils.data_inventory import rel_posix

            root = project_root()
            sch_path = (root / pk_scheme.replace("\\", "/")).resolve() if pk_scheme else None
            cands_list = pk_multicompound_analysis_input_template_candidates(scheme_xlsx=sch_path)
            allowed_study: set[str] = set()
            for p in cands_list:
                try:
                    allowed_study.add(rel_posix(p, root))
                except Exception:
                    allowed_study.add(p.as_posix())
            pk_study_xlsx = _safe_one(str(data.get("pk_study_parameters_xlsx", "")), allowed_study)
            if not pk_study_xlsx:
                picked = pick_pk_multicompound_analysis_input_template(cands_list)
                if picked is not None:
                    try:
                        pk_study_xlsx = rel_posix(picked, root)
                    except Exception:
                        pk_study_xlsx = picked.as_posix()
                elif len(allowed_study) == 1:
                    pk_study_xlsx = sorted(allowed_study)[0]

    methodology_multicompound = False
    methodology_study_xlsx = ""
    methodology_scheme_xlsx = ""
    if analysis == "methodology" and methodology_task == "plan_analyze":
        raw_meth_mc = data.get("methodology_multicompound", False)
        if isinstance(raw_meth_mc, bool):
            methodology_multicompound = raw_meth_mc
        elif str(raw_meth_mc).strip().lower() in {"true", "1", "yes", "on"}:
            methodology_multicompound = True
        if _demand_wants_methodology_multicompound_analyze(user_prompt):
            methodology_multicompound = True
        if methodology_multicompound:
            from ms_agent.paths import project_root
            from ms_agent.methodology.methodology_input_template import (
                pick_methodology_multicompound_study_parameters,
            )
            from ms_agent.utils.data_inventory import (
                filter_methodology_analyze_scheme_candidates_by_compound_mode,
                filter_methodology_study_candidates_by_compound_mode,
                rel_posix,
            )

            root = project_root()
            study_cands_raw = filter_methodology_study_candidates_by_compound_mode(
                list(methodology_result_study_xlsx_candidates),
                multicompound=True,
            )
            allowed_meth_study: set[str] = set(study_cands_raw)
            scheme_cands_raw = filter_methodology_analyze_scheme_candidates_by_compound_mode(
                list(methodology_analyze_scheme_xlsx_candidates),
                multicompound=True,
            )
            allowed_meth_scheme = set(scheme_cands_raw)
            methodology_study_xlsx = _safe_one(
                str(data.get("methodology_study_parameters_xlsx", "")),
                allowed_meth_study,
            )
            if not methodology_study_xlsx:
                study_paths = [
                    (root / c.replace("\\", "/")).resolve()
                    for c in study_cands_raw
                    if (root / c.replace("\\", "/")).is_file()
                ]
                picked_study = pick_methodology_multicompound_study_parameters(study_paths)
                if picked_study is not None:
                    try:
                        methodology_study_xlsx = rel_posix(picked_study, root)
                    except Exception:
                        methodology_study_xlsx = picked_study.as_posix()
                elif len(allowed_meth_study) == 1:
                    methodology_study_xlsx = sorted(allowed_meth_study)[0]
            methodology_scheme_xlsx = _safe_one(
                str(data.get("methodology_scheme_xlsx", "")),
                allowed_meth_scheme,
            )
            if not methodology_scheme_xlsx and len(allowed_meth_scheme) == 1:
                methodology_scheme_xlsx = sorted(allowed_meth_scheme)[0]

    isr_root = _safe_one(str(data.get("isr_data_root", "")), allowed_isr_root) if isr_want else ""
    isr_scheme = ""
    raw_isr_scheme = str(data.get("isr_scheme_xlsx", "") or "").strip()
    if isr_want:
        isr_scheme = _safe_one(raw_isr_scheme, allowed_isr_scheme)
        if not isr_scheme and len(allowed_isr_scheme) == 1:
            isr_scheme = sorted(allowed_isr_scheme)[0]

    cal_want = analysis == "quant_cal"
    cal_root = _safe_one(str(data.get("cal_data_root", "")), allowed_cal_root) if cal_want else ""
    cal_scheme = ""
    cal_params = ""
    if cal_want:
        cal_scheme = _safe_one(str(data.get("cal_scheme_xlsx", "")), allowed_cal_scheme)
        if not cal_scheme and len(allowed_cal_scheme) == 1:
            cal_scheme = sorted(allowed_cal_scheme)[0]
        cal_params = _safe_one(str(data.get("cal_parameters_xlsx", "")), allowed_cal_params)
        if not cal_params and len(allowed_cal_params) == 1:
            cal_params = sorted(allowed_cal_params)[0]
        if not cal_root:
            picked_cal = _pick_inventory_path_from_demand(user_prompt, list(allowed_cal_root))
            if picked_cal:
                cal_root = picked_cal
            elif len(allowed_cal_root) == 1:
                cal_root = sorted(allowed_cal_root)[0]

    reason = str(data.get("reason", "")).strip() or None
    decision_uncertain, decision_uncertainty_note = _parse_decision_uncertainty(data)

    def _reject(msg: str) -> PlanDecision:
        return PlanDecision(
            analysis=analysis,
            mode=mode,
            qual_run_scope=qual_run_scope,
            selected_files=selected,
            sample_files=sample_files,
            background_files=background_files,
            pos_selected_files=pos_selected_files,
            neg_selected_files=neg_selected_files,
            pos_sample_files=pos_sample_files,
            pos_background_files=pos_background_files,
            neg_sample_files=neg_sample_files,
            neg_background_files=neg_background_files,
            quant_data_root=qroot,
            methodology_path=mpath,
            methodology_task=methodology_task,
            methodology_input_xlsx=minput,
            reason=reason,
            raw_response=resp,
            pk_data_root=pk_root,
            pk_scheme_xlsx=pk_scheme,
            pk_plan_input_xlsx=pk_plan_in,
            isr_plan_input_xlsx=isr_plan_in,
            isr_pk_curve_data=isr_curve,
            isr_data_root=isr_root,
            isr_scheme_xlsx=isr_scheme,
            lcms_params_dam_template=lcms_dam,
            lcms_params_csv=lcms_csv,
            lcms_method_text=lcms_method_text,
            qual_novel_input_xlsx=qual_novel_xlsx,
            qual_novel_domain=qual_novel_domain,
            plan_requires_user_retry=True,
            plan_retry_message=msg,
            output_language=output_language,
        )

    if analysis == "quant":
        if not allowed_quant:
            return _reject(
                "当前 quant_data_root_candidates 为空，不能选择 analysis=quant；请检查「quant_data」目录或改用其它 analysis。请重新填写 plan。"
            )
        if not qroot:
            return _reject(
                "定量分析须从 quant_data_root_candidates 中**原样**选择一项填入 quant_data_root；"
                "当前未解析到合法候选。请重新填写 plan。"
            )

    if analysis == "qual":
        if not allowed_mzml:
            return _reject(
                "当前无 mzML 候选，不能选择 analysis=qual；请检查「qual_data」或改用其它 analysis。请重新填写 plan。"
            )
        if qual_denova and (qual_denova_files or selected or sample_files):
            pass
        elif not _qual_plan_parsed_ok(
            qual_run_scope,
            mode,
            selected,
            sample_files,
            background_files,
            pos_selected_files,
            neg_selected_files,
            pos_sample_files,
            pos_background_files,
            neg_sample_files,
            neg_background_files,
        ):
            return _reject(
                "定性分析须在 mzml_candidates 内解析到有效选择："
                "single 模式需填写 selected_files，或同时填写 sample_files 与 background_files；"
                "single 且 mode=BOTH 时需 POS 与 NEG 两侧各有 selected 或 (sample+background)。"
                "folder 模式无需这些文件列表（固定目录 files/POS|NEG）。"
                "当前未解析到。请重新填写 plan。"
            )

    if analysis == "methodology" and methodology_task == "plan_generate":
        if not allowed_plan_xlsx:
            return _reject(
                "plan_generate 需要「input_data/methodology_data/scheme」下存在参数输入 .xlsx（候选非空）。"
                "当前无候选，请添加文件或改用其它 analysis。请重新填写 plan。"
            )
        if not minput:
            return _reject(
                "plan_generate 须在 methodology_input_xlsx 中指定输入表（须为 methodology_plan_xlsx_candidates 中的路径）；"
                "仅当该目录下**恰好 1 个**候选输入表时可留空。当前无法确定输入文件。请重新填写 plan。"
            )

    if analysis == "methodology" and methodology_task == "plan_analyze" and methodology_multicompound:
        from ms_agent.utils.data_inventory import (
            filter_methodology_analyze_scheme_candidates_by_compound_mode,
            filter_methodology_study_candidates_by_compound_mode,
        )

        meth_study_cands = filter_methodology_study_candidates_by_compound_mode(
            list(methodology_result_study_xlsx_candidates),
            multicompound=True,
        )
        if not meth_study_cands:
            return _reject(
                "多待测物方法学分析（methodology_multicompound=true）需要在 "
                "「input_data/methodology_data/data」下存在 "
                "methodology_results_analysis_input_template_multicompound.xlsx 或同名候选。"
            )
        meth_scheme_cands = filter_methodology_analyze_scheme_candidates_by_compound_mode(
            list(methodology_analyze_scheme_xlsx_candidates),
            multicompound=True,
        )
        if not meth_scheme_cands:
            return _reject(
                "多待测物方法学分析需要在「input_data/methodology_data/scheme」下存在 "
                "injection_scheme_input_multicompound.xlsx 或同名 multicompound 进样方案。"
            )
        if not methodology_study_xlsx:
            return _reject(
                "多待测物方法学分析须在 methodology_study_parameters_xlsx 中指定结果分析输入模板"
                "（须为 methodology_result_study_xlsx_candidates 中的 multicompound 路径）。"
            )
        if not methodology_scheme_xlsx:
            return _reject(
                "多待测物方法学分析须从 methodology_analyze_scheme_xlsx_candidates 中**原样**选择一项"
                "填入 methodology_scheme_xlsx（multicompound 进样方案）。"
            )

    if analysis == "pk_plan_generate":
        if not allowed_pk_plan:
            return _reject(
                "pk_plan_generate 需要「input_data/quant_data/pk/scheme」下存在参数输入 .xlsx（pk_plan_xlsx_candidates 非空）。"
                "当前无候选，请添加文件或改用其它 analysis。请重新填写 plan。"
            )
        if not pk_plan_in:
            return _reject(
                "pk_plan_generate 须在 pk_plan_input_xlsx 中指定输入表（须为 pk_plan_xlsx_candidates 中的路径）；"
                "仅当该目录下**恰好 1 个**候选输入表时可留空。当前无法确定输入文件。请重新填写 plan。"
            )

    if analysis == "isr_plan_generate":
        if not allowed_isr_plan:
            return _reject(
                "isr_plan_generate 需要「input_data/quant_data/isr/scheme」下存在参数输入 .xlsx（isr_plan_xlsx_candidates 非空）。"
                "当前无候选，请添加文件或改用其它 analysis。请重新填写 plan。"
            )
        if not allowed_isr_curve:
            return _reject(
                "isr_plan_generate 需要同目录下存在 pk_curve_data*.csv（isr_pk_curve_data_candidates 非空）。"
                "当前无候选，请添加药时曲线表后重试。请重新填写 plan。"
            )
        if not isr_plan_in:
            return _reject(
                "isr_plan_generate 须在 isr_plan_input_xlsx 中指定输入表（须为 isr_plan_xlsx_candidates 中的路径）；"
                "仅当该目录下**恰好 1 个**候选输入表时可留空。当前无法确定输入文件。请重新填写 plan。"
            )
        if not isr_curve:
            return _reject(
                "isr_plan_generate 须在 isr_pk_curve_data 中指定药时曲线 csv（须为 isr_pk_curve_data_candidates 中的路径）；"
                "仅当该目录下**恰好 1 个**候选时可留空。请重新填写 plan。"
            )

    if analysis == "quant_pk" or (analysis == "methodology" and methodology_task == "pk_analyze"):
        if not allowed_pk_scheme:
            fname = injection_scheme_output_basename(output_language)
            return _reject(
                f"药代/PK 分析需要在「input_data/quant_data/pk/scheme」下存在与 output_language 匹配的进样方案 "
                f"（当前语言应为 {fname!r}）。请先生成或放入该文件后重试。"
            )
        if not allowed_pk:
            return _reject(
                "药代/PK 分析需要在「input_data/quant_data/pk/data」下可扫描到至少一个候选目录（pk_data_root_candidates 非空；该目录根下须能放 .mzML 供 R 提取）。"
                "请整理数据目录后重试，或改用其它 analysis。"
            )
        if not pk_scheme:
            return _reject(
                "药代分析须从 pk_analyze_scheme_xlsx_candidates 中**原样**选择一项填入 pk_scheme_xlsx"
                f"（{injection_scheme_output_basename(output_language)!r}，位于 quant_data/pk/scheme/）。"
                "当前未解析到合法路径。请重新填写 plan。"
            )
        if not pk_root:
            return _reject(
                "药代分析须从 pk_data_root_candidates 中**原样**选择一项填入 pk_data_root（quant_data/pk/data 下的 mzML 批次根目录；R 输出固定到 --out/quant/pk/results/）。"
                "当前未解析到合法目录。请重新填写 plan。"
            )
        if pk_multicompound and not pk_study_xlsx:
            return _reject(
                "多成分药代定量（pk_multicompound=true）须在 pk/data 下存在 "
                "PK_analysis_input_template_multicompound.xlsx（或旧名 PK_multicompound_study_parameters.xlsx），"
                "并填入 pk_study_parameters_xlsx；当前未找到。请放入参数表后重试。"
            )

    if analysis == "lcms_params":
        if not lcms_method_text and not allowed_lcms_csv and not lcms_csv:
            return _reject(
                "lcms_params 需要在 demand 中提供 LC/MS 方法学文本，或在「input_data/instrument_params/」下存在参数 CSV（lcms_params_csv_candidates 非空），"
                "例如 quan_params_input.csv 或 qual_params_input.csv。请写入方法条件描述或放入参数表后重试。请重新填写 plan。"
            )

    if analysis == "lcms_sequence":
        from ms_agent.lcms_sequence.runner import resolve_lcms_sequence_csv
        from ms_agent.paths import project_root

        if resolve_lcms_sequence_csv(base_dir=project_root()) is None:
            return _reject(
                "lcms_sequence 需要「input_data/sequence_settings/」下存在 sequence_input.csv（或同目录其它 .csv）。"
                "请放入进样序列表后重试。请重新填写 plan。"
            )

    if analysis == "qual_novel":
        if not allowed_qual_novel_xlsx:
            return _reject(
                "qual_novel 需要「input_data/qual_data/novel_compounds/」下存在未知图谱输入表 xlsx/csv（qual_novel_xlsx_candidates 非空）。"
                "请放入 xlsx 后重试。请重新填写 plan。"
            )
        if not qual_novel_xlsx:
            return _reject(
                "qual_novel 须在 qual_novel_input_xlsx 中指定输入峰表 xlsx/csv（须为 qual_novel_xlsx_candidates 中的路径）；"
                "仅当该目录下**恰好 1 个**候选输入表时可留空。请重新填写 plan。"
            )

    if analysis == "quant_isr":
        if not allowed_isr_scheme:
            fname = injection_scheme_output_basename(output_language)
            return _reject(
                f"ISR 结果分析需要在 scheme 目录下存在与 output_language 匹配的进样方案 "
                f"（当前语言应为 {fname!r}）。请先生成或放入该文件后重试。"
            )
        if not allowed_isr_root:
            return _reject(
                "ISR 结果分析需要在「input_data/quant_data/isr/data」下可扫描到至少一个候选目录（isr_data_root_candidates 非空；该目录根下须能放 .mzML 供 R 提取）。"
                "请整理数据目录后重试，或改用其它 analysis。"
            )
        if not isr_scheme:
            _cand_preview = "；".join(sorted(list(allowed_isr_scheme))[:3]) if allowed_isr_scheme else "（空）"
            return _reject(
                "ISR 分析须从 isr_analyze_scheme_xlsx_candidates 中**原样**选择一项填入 isr_scheme_xlsx。"
                f"当前未解析到合法路径。LLM 返回值：{raw_isr_scheme!r}；候选示例：{_cand_preview}。"
                "请重新填写 plan。"
            )
        if not isr_root:
            return _reject(
                "ISR 分析须从 isr_data_root_candidates 中**原样**选择一项填入 isr_data_root（quant_data/isr/data 下的 mzML 批次根目录；R 输出固定到 --out/quant/isr/results/）。"
                "当前未解析到合法目录。请重新填写 plan。"
            )

    if analysis == "quant_cal":
        if not allowed_cal_root:
            return _reject(
                "标曲分析需要在「input_data/quant_data/cal/data」下可扫描到至少一个含 .mzML 的批次目录。"
            )
        if not allowed_cal_scheme:
            return _reject(
                "标曲分析需要在「input_data/quant_data/cal/scheme」下存在进样方案 xlsx。"
            )
        if not allowed_cal_params:
            return _reject(
                "标曲分析需要在「input_data/quant_data/cal/data」下存在 Cal_parameters.xlsx。"
            )
        if not cal_root:
            return _reject(
                "标曲分析须从 cal_data_root_candidates 中选择 cal_data_root（如 CalBatch）。"
            )
        if not cal_scheme:
            return _reject(
                "标曲分析须从 cal_analyze_scheme_xlsx_candidates 中选择 cal_scheme_xlsx。"
            )
        if not cal_params:
            return _reject(
                "标曲分析须从 cal_parameters_xlsx_candidates 中选择 cal_parameters_xlsx。"
            )

    return PlanDecision(
        analysis=analysis,
        mode=mode,
        qual_run_scope=qual_run_scope,
        selected_files=selected,
        sample_files=sample_files,
        background_files=background_files,
        pos_selected_files=pos_selected_files,
        neg_selected_files=neg_selected_files,
        pos_sample_files=pos_sample_files,
        pos_background_files=pos_background_files,
        neg_sample_files=neg_sample_files,
        neg_background_files=neg_background_files,
        quant_data_root=qroot,
        methodology_path=mpath,
        methodology_task=methodology_task,
        methodology_input_xlsx=minput,
        reason=reason,
        raw_response=resp,
        pk_data_root=pk_root,
        pk_scheme_xlsx=pk_scheme,
        pk_plan_input_xlsx=pk_plan_in,
        isr_plan_input_xlsx=isr_plan_in,
        isr_pk_curve_data=isr_curve,
        isr_data_root=isr_root,
        isr_scheme_xlsx=isr_scheme,
        lcms_params_dam_template=lcms_dam,
        lcms_params_csv=lcms_csv,
        lcms_method_text=lcms_method_text,
        lcms_sequence_csv=lcms_seq,
        qual_novel_input_xlsx=qual_novel_xlsx,
        qual_novel_domain=qual_novel_domain,
        qual_denova=qual_denova,
        qual_denova_files=qual_denova_files,
        output_language=output_language,
        pk_multicompound=pk_multicompound if analysis == "quant_pk" else False,
        pk_study_parameters_xlsx=pk_study_xlsx if analysis == "quant_pk" else "",
        methodology_multicompound=(
            methodology_multicompound
            if analysis == "methodology" and methodology_task == "plan_analyze"
            else False
        ),
        methodology_study_parameters_xlsx=(
            methodology_study_xlsx
            if analysis == "methodology" and methodology_task == "plan_analyze"
            else ""
        ),
        methodology_scheme_xlsx=(
            methodology_scheme_xlsx
            if analysis == "methodology" and methodology_task == "plan_analyze"
            else ""
        ),
        cal_data_root=cal_root if analysis == "quant_cal" else "",
        cal_scheme_xlsx=cal_scheme if analysis == "quant_cal" else "",
        cal_parameters_xlsx=cal_params if analysis == "quant_cal" else "",
        decision_uncertain=decision_uncertain,
        decision_uncertainty_note=decision_uncertainty_note,
    )


def plan_with_llm(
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
    r_quant_dir: Optional[str] = None,
    r_qual_dir: Optional[str] = None,
) -> PlanDecision:
    _ = r_quant_dir, r_qual_dir  # 保留签名兼容，R 目录由 CLI 固定
    _lcms_dam = list(lcms_params_dam_template_candidates or [])
    _lcms_csv = list(lcms_params_csv_candidates or [])
    _lcms_seq = list(lcms_sequence_csv_candidates or [])
    _qual_novel_xlsx = list(qual_novel_xlsx_candidates or [])
    _cal_root = list(cal_data_root_candidates or [])
    _cal_sch = list(cal_analyze_scheme_xlsx_candidates or [])
    _cal_params = list(cal_parameters_xlsx_candidates or [])
    _meth_analyze_scheme = list(methodology_analyze_scheme_xlsx_candidates or [])
    _meth_study = list(methodology_result_study_xlsx_candidates or [])
    if plan_mode_from_env() == "staged":
        from ms_agent.llm.planner_staged import plan_with_llm_staged

        return plan_with_llm_staged(
            cfg=cfg,
            user_prompt=user_prompt,
            mzml_relative_paths=mzml_relative_paths,
            qual_inventory=qual_inventory,
            quant_inventory=quant_inventory,
            quant_data_root_candidates=quant_data_root_candidates,
            methodology_inventory=methodology_inventory,
            methodology_plan_xlsx_candidates=methodology_plan_xlsx_candidates,
            methodology_analyze_scheme_xlsx_candidates=_meth_analyze_scheme,
            methodology_result_study_xlsx_candidates=_meth_study,
            pk_plan_xlsx_candidates=pk_plan_xlsx_candidates,
            pk_data_root_candidates=pk_data_root_candidates,
            pk_analyze_scheme_xlsx_candidates=pk_analyze_scheme_xlsx_candidates,
            isr_plan_xlsx_candidates=isr_plan_xlsx_candidates,
            isr_pk_curve_data_candidates=isr_pk_curve_data_candidates,
            isr_data_root_candidates=isr_data_root_candidates,
            isr_analyze_scheme_xlsx_candidates=isr_analyze_scheme_xlsx_candidates,
            cal_data_root_candidates=_cal_root,
            cal_analyze_scheme_xlsx_candidates=_cal_sch,
            cal_parameters_xlsx_candidates=_cal_params,
            lcms_params_dam_template_candidates=_lcms_dam,
            lcms_params_csv_candidates=_lcms_csv,
            lcms_sequence_csv_candidates=_lcms_seq,
            qual_novel_xlsx_candidates=_qual_novel_xlsx,
        )
    _isr_plan = list(isr_plan_xlsx_candidates or [])
    _isr_curve = list(isr_pk_curve_data_candidates or [])
    _isr_root = list(isr_data_root_candidates or [])
    _isr_sch = list(isr_analyze_scheme_xlsx_candidates or [])
    from ms_agent.utils.data_inventory import (
        filter_injection_scheme_candidates_by_language,
        filter_methodology_plan_input_candidates_by_language,
        filter_pk_plan_input_candidates_by_compound_mode,
    )

    _plan_lang = _resolve_output_language(user_prompt, None)
    _pk_multi_want = _demand_wants_pk_multicompound(user_prompt)
    _meth_plan = filter_methodology_plan_input_candidates_by_language(
        list(methodology_plan_xlsx_candidates), _plan_lang
    )
    _pk_plan = filter_pk_plan_input_candidates_by_compound_mode(
        list(pk_plan_xlsx_candidates),
        multicompound=_pk_multi_want,
    )
    _pk_sch = filter_injection_scheme_candidates_by_language(
        list(pk_analyze_scheme_xlsx_candidates),
        _plan_lang,
        multicompound=_pk_multi_want,
    )
    _isr_sch = filter_injection_scheme_candidates_by_language(_isr_sch, _plan_lang)
    prompt = _build_prompt(
        user_prompt=user_prompt,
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
    plan_cfg = replace(cfg, max_tokens=min(4096, max(int(cfg.max_tokens), 4096)))
    resp = chat_completion(cfg=plan_cfg, messages=prompt, json_mode=True, disable_thinking=True)
    decision = _parse_response(
        resp,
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
    if getattr(decision, "plan_requires_user_retry", False):
        raw_first = str(resp or "").strip()
        if not raw_first or str(getattr(decision, "reason", "") or "") in {"LLM non-JSON", "LLM 返回非 JSON"}:
            resp_retry = chat_completion(
                cfg=plan_cfg, messages=prompt, json_mode=False, disable_thinking=True
            )
            if str(resp_retry or "").strip():
                decision = _parse_response(
                    resp_retry,
                    user_prompt=user_prompt,
                    mzml_relative_paths=mzml_relative_paths,
                    quant_data_root_candidates=quant_data_root_candidates,
                    methodology_inventory=methodology_inventory,
                    methodology_plan_xlsx_candidates=_meth_plan,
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
    return decision
