"""Stage 1: extract structured LC-MS method JSON from free text via LLM."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ms_agent.llm.client import LLMConfig, LLMError, chat_completion
from ms_agent.llm.planner import try_parse_json_from_text
from ms_agent.lcms_params.method_spec import (
    MethodSpec,
    method_spec_to_dict,
    parse_method_spec,
    validate_method_spec,
)
from ms_agent.lcms_params.params_builder import (
    build_param_glossary_for_llm,
    build_params_from_spec,
    load_param_catalog,
    write_params_csv,
)
from ms_agent.utils.i18n import normalize_lang


_METHOD_SPEC_EXAMPLE = {
    "lc": {
        "flow_rate_ml_min": 0.3,
        "column_temp_c": 35,
        "gradient": [
            {"time_min": 0.0, "a_percent": 95},
            {"time_min": 1.0, "a_percent": 5},
            {"time_min": 3.0, "a_percent": 5},
            {"time_min": 3.5, "a_percent": 95},
        ],
    },
    "ms": {
        "polarity": "Positive",
        "mode": "MRM",
        "transitions": [
            {
                "name": "卡马西平",
                "role": "analyte",
                "q1": 237.1,
                "q3": 194.1,
                "dwell_time_ms": None,
            },
            {
                "name": "安非他酮",
                "role": "IS",
                "q1": 240.0,
                "q3": 184.0,
                "dwell_time_ms": None,
            },
        ],
    },
    "metadata": {
        "column": "CAPCELL CORE C18 2.1×35 mm, 2.7 μm",
        "mobile_phase_a": "0.1% 甲酸-水溶液",
        "mobile_phase_b": "乙腈",
        "injection_volume_ul": 5,
        "instrument": "AB Sciex QTRAP 6500+",
        "notes": "",
    },
    "overrides": {},
    "inferred": {
        "MRM_1_Dwell_Time": "50.0",
        "MRM_2_Dwell_Time": "50.0",
        "MS_Pause_Between_Mass_Ranges": "5.0",
        "MS_Resolution_Q1": "Unit",
        "MS_Resolution_Q3": "Unit",
        "Rinsing_Volume": "200",
        "Sampling_Speed": "5.0",
    },
}


_METHOD_SPEC_EXAMPLE_EN = {
    **_METHOD_SPEC_EXAMPLE,
    "ms": {
        **_METHOD_SPEC_EXAMPLE["ms"],
        "transitions": [
            {
                "name": "Carbamazepine",
                "role": "analyte",
                "q1": 237.1,
                "q3": 194.1,
                "dwell_time_ms": None,
            },
            {
                "name": "Bupropion",
                "role": "IS",
                "q1": 240.0,
                "q3": 184.0,
                "dwell_time_ms": None,
            },
        ],
    },
    "metadata": {
        "column": "CAPCELL CORE C18 2.1×35 mm, 2.7 μm",
        "mobile_phase_a": "0.1% formic acid in water",
        "mobile_phase_b": "Acetonitrile",
        "injection_volume_ul": 5,
        "instrument": "AB Sciex QTRAP 6500+",
        "notes": "",
    },
}


def method_spec_system_prompt(
    *,
    infer_missing: bool = True,
    output_language: Optional[str] = None,
) -> str:
    lang = normalize_lang(output_language)
    if lang == "en":
        prompt = (
            "You are an LC-MS/MS method text parser. "
            "Convert the user's natural-language method description into JSON suitable for a Shimadzu .dam method file. "
            "Return exactly one JSON object with no extra commentary.\n\n"
            "JSON schema:\n"
            "{\n"
            '  "lc": {\n'
            '    "flow_rate_ml_min": number | null,\n'
            '    "column_temp_c": number | null,\n'
            '    "gradient": [{"time_min": number, "a_percent": number | null, "b_percent": number | null}]\n'
            "  },\n"
            '  "ms": {\n'
            '    "polarity": "Positive" | "Negative" | "",\n'
            '    "mode": "MRM" | "",\n'
            '    "transitions": [{"name": str, "role": str, "q1": number, "q3": number, "dwell_time_ms": number | null}]\n'
            "  },\n"
            '  "metadata": {\n'
            '    "column": str, "mobile_phase_a": str, "mobile_phase_b": str,\n'
            '    "injection_volume_ul": number | null, "instrument": str, "notes": str\n'
            "  },\n"
            '  "overrides": {},\n'
            '  "inferred": {"ParameterName": "value"}\n'
            "}\n\n"
            "Rules:\n"
            "1) Fill lc/ms fields only when explicitly stated in the source text; otherwise use null or empty string.\n"
            "2) Express gradients with A-phase percentage (a_percent). If B% is given directly, use b_percent. "
            "List time points explicitly, e.g. 0–1 min 95%→5% A becomes (0,95) and (1,5).\n"
            "3) Write precursor/product ions to transitions; role may be analyte / IS / internal_standard.\n"
            "4) Put column, mobile phases, injection volume, and instrument model in metadata, not overrides/inferred.\n"
            "5) Use overrides only when the source text clearly maps to an advanced instrument parameter; default to {}.\n"
        )
        if infer_missing:
            prompt += (
                "6) dam_param_catalog in the user message lists writable parameters and defaults; "
                "for catalog parameters not stated in method_text, infer reasonable bioanalytical LC-MS/MS values in inferred.\n"
                "7) Typical inferred items: MRM_N_Dwell_Time, MS_Pause_Between_Mass_Ranges, MS_Resolution_Q1/Q3, "
                "autosampler rinse/draw settings, oven limits, pressure range. Do not invent values already given in text.\n"
            )
        else:
            prompt += "6) Do not infer unstated parameters; keep inferred as {}.\n"
        prompt += "8) Output field names must match the schema exactly.\n\n"
        prompt += f"Example:\n{json.dumps(_METHOD_SPEC_EXAMPLE_EN, ensure_ascii=False, indent=2)}"
        return prompt

    prompt = (
        "你是液相色谱-质谱（LC-MS/MS）方法学文本解析助手。"
        "任务：把用户给出的方法学自然语言转换为 Shimadzu .dam 方法文件可用的 JSON 规格。"
        "必须严格返回一个 JSON 对象，不要输出解释文字。\n\n"
        "JSON 结构：\n"
        "{\n"
        '  "lc": {\n'
        '    "flow_rate_ml_min": number | null,\n'
        '    "column_temp_c": number | null,\n'
        '    "gradient": [{"time_min": number, "a_percent": number | null, "b_percent": number | null}]\n'
        "  },\n"
        '  "ms": {\n'
        '    "polarity": "Positive" | "Negative" | "",\n'
        '    "mode": "MRM" | "",\n'
        '    "transitions": [{"name": str, "role": str, "q1": number, "q3": number, "dwell_time_ms": number | null}]\n'
        "  },\n"
        '  "metadata": {\n'
        '    "column": str, "mobile_phase_a": str, "mobile_phase_b": str,\n'
        '    "injection_volume_ul": number | null, "instrument": str, "notes": str\n'
        "  },\n"
        '  "overrides": {},\n'
        '  "inferred": {"ParameterName": "value"}\n'
        "}\n\n"
        "规则：\n"
        "1) lc/ms 中只填写原文**明确提到**的字段；未提及的用 null 或空字符串。\n"
        "2) 洗脱梯度用 A 相百分比 a_percent 表示；若原文直接给 B%，可写 b_percent。"
        "梯度按时间点列出，例如「0–1 min，95%→5% A」应输出 (0,95) 与 (1,5) 两个点。\n"
        "3) MRM 前体/产物离子写入 transitions；role 可用 analyte / IS / internal_standard。\n"
        "4) 色谱柱、流动相名称、进样量、仪器型号写入 metadata，不要写进 overrides/inferred。\n"
        "5) overrides 仅在原文明确对应某个仪器高级参数且你有把握时使用；默认留空对象。\n"
    )
    if infer_missing:
        prompt += (
            "6) user 消息中的 dam_param_catalog 已列出可写参数及默认值；"
            "对 catalog 中存在但 method_text 未给出的参数，在 inferred 中按生物分析 LC-MS/MS 常规做法推测合理值，"
            "可参考 default，也可结合柱规格、流速、梯度时长、离子对数量调整。\n"
            "7) 可推测的典型项：MRM_N_Dwell_Time、MS_Pause_Between_Mass_Ranges、MS_Resolution_Q1/Q3、"
            "进样器清洗/吸样参数、柱温上限、压力范围等；不要编造文本已给出的数值。\n"
        )
    else:
        prompt += (
            "6) 不要推测未提及参数；inferred 留空对象。\n"
        )
    prompt += "8) 输出字段名必须与 schema 完全一致。\n\n"
    prompt += f"示例：\n{json.dumps(_METHOD_SPEC_EXAMPLE, ensure_ascii=False, indent=2)}"
    return prompt


def build_method_text_user_payload(
    text: str,
    *,
    catalog_csv: Optional[str | Path] = None,
    infer_missing: bool = True,
    output_language: Optional[str] = None,
) -> str:
    payload = {
        "method_text": str(text or "").strip(),
        "infer_missing": infer_missing,
        "dam_param_catalog": build_param_glossary_for_llm(
            catalog_csv,
            output_language=output_language,
        ),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def extract_method_spec_from_text(
    text: str,
    *,
    cfg: LLMConfig,
    catalog_csv: Optional[str | Path] = None,
    infer_missing: bool = True,
    output_language: Optional[str] = None,
) -> Tuple[MethodSpec, str, List[str]]:
    """
    Stage 1: call LLM and validate the returned JSON.

    Returns ``(spec, raw_response, warnings)``.
    """
    if not cfg.enabled:
        raise LLMError("LLM is disabled; enable RunConfig.llm or pass an enabled LLMConfig")

    messages = [
        {
            "role": "system",
            "content": method_spec_system_prompt(
                infer_missing=infer_missing,
                output_language=output_language,
            ),
        },
        {
            "role": "user",
            "content": build_method_text_user_payload(
                text,
                catalog_csv=catalog_csv,
                infer_missing=infer_missing,
                output_language=output_language,
            ),
        },
    ]
    plan_cfg = cfg
    if cfg.max_tokens < 2048:
        plan_cfg = LLMConfig(
            enabled=cfg.enabled,
            base_url=cfg.base_url,
            model=cfg.model,
            api_key_env=cfg.api_key_env,
            timeout_sec=max(cfg.timeout_sec, 90),
            max_tokens=2048,
            temperature=cfg.temperature,
        )

    raw = chat_completion(cfg=plan_cfg, messages=messages, json_mode=True, disable_thinking=True)
    data = try_parse_json_from_text(raw)
    if data is None:
        raise ValueError("LLM response did not contain a valid JSON object")

    spec = parse_method_spec(data)
    warnings = validate_method_spec(spec)
    return spec, raw, warnings


def build_csv_from_method_spec(
    spec: MethodSpec,
    *,
    output_csv: str | Path,
    catalog_csv: Optional[str | Path] = None,
    extra_warnings: Optional[List[str]] = None,
    output_language: Optional[str] = None,
) -> Tuple[Dict[str, str], Dict[str, object]]:
    """Stage 2: map validated spec to parameter CSV."""
    defaults, descriptions, order = load_param_catalog(
        catalog_csv,
        output_language=output_language,
    )
    params, report = build_params_from_spec(spec, defaults=defaults)
    report_warnings = list(report.get("warnings") or [])
    if extra_warnings:
        report_warnings = extra_warnings + report_warnings
    report["warnings"] = report_warnings
    write_params_csv(output_csv, params, descriptions=descriptions, order=order)
    report["output_csv"] = str(Path(output_csv).resolve())
    return params, report


def text_to_params_csv(
    text: str,
    *,
    output_csv: str | Path,
    cfg: LLMConfig,
    catalog_csv: Optional[str | Path] = None,
    report_json: Optional[str | Path] = None,
    infer_missing: bool = True,
    output_language: Optional[str] = None,
) -> Tuple[MethodSpec, Dict[str, str], Dict[str, object]]:
    """
    Run stage 1 + stage 2.

    Returns ``(spec, params, report)``.
    """
    spec, raw, llm_warnings = extract_method_spec_from_text(
        text,
        cfg=cfg,
        catalog_csv=catalog_csv,
        infer_missing=infer_missing,
        output_language=output_language,
    )
    params, report = build_csv_from_method_spec(
        spec,
        output_csv=output_csv,
        catalog_csv=catalog_csv,
        extra_warnings=llm_warnings,
        output_language=output_language,
    )
    report["method_spec"] = method_spec_to_dict(spec)
    report["llm_raw_response"] = raw
    if report_json is not None:
        Path(report_json).parent.mkdir(parents=True, exist_ok=True)
        Path(report_json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return spec, params, report


def example_method_text() -> str:
    return (
        "液相色谱条件：色谱柱为 CAPCELL CORE C18 柱（2.1 × 35 mm, 2.7 μm）。"
        "流动相 A 为 0.1% 甲酸-水溶液，流动相 B 为乙腈。流速 0.3 mL/min，柱温 35 °C，进样量 5 μL。"
        "洗脱程序：0–1 min，95%–5% A；1–3 min，5% A；3–3.5 min，95% A。\n"
        "质谱条件（AB Sciex QTRAP 6500+）：离子源为电喷雾离子源（ESI），正离子模式扫描。"
        "采用多反应监测（MRM）模式。待测物卡马西平：母离子 m/z 237.1 → 子离子 m/z 194.1（定量离子对）。"
        "内标物安非他酮：母离子 m/z 240.0 → 子离子 m/z 184.0（定量离子对）。"
    )
