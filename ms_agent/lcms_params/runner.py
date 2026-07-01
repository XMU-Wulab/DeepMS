from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from ms_agent.llm.client import LLMConfig
from ms_agent.lcms_params.generate_dam_from_csv import generate as generate_quant_dam
from ms_agent.lcms_params.generate_qtof_ida_dam_from_csv import (
    choose_template as choose_qtof_template,
    generate as generate_qual_dam,
    read_params as read_qtof_params,
)
from ms_agent.lcms_params.input_template import (
    QUAL_PARAMS_CSV,
    QUAN_PARAMS_CSV,
    default_params_catalog_path,
    params_catalog_filename,
    resolve_params_catalog_csv,
)
from ms_agent.lcms_params.method_text import resolve_lcms_method_text
from ms_agent.lcms_params.text_to_params import text_to_params_csv
from ms_agent.paths import (
    dir_lcms_params_data,
    dir_lcms_params_out,
    project_root,
    resolve_data_path,
)
from ms_agent.utils.i18n import normalize_lang, t

from ms_agent.lcms_params.bundled_templates import (
    DEFAULT_DAM_TEMPLATE,
    DEFAULT_QTOF_NEG_TEMPLATE,
    DEFAULT_QTOF_POS_TEMPLATE,
    resolve_lcms_dam_template_file,
    resolve_qtof_dam_template_files,
)

TEXT_GENERATED_CSV_NAME = "lcms_method_from_text.csv"


def resolve_lcms_params_csv(
    *,
    base_dir: Path,
    csv_rel: str = "",
    output_language: Optional[str] = None,
    params_kind: str = "quant",
) -> Optional[Path]:
    return resolve_params_catalog_csv(
        base_dir=base_dir,
        csv_rel=csv_rel,
        output_language=output_language,
        params_kind=params_kind,
    )


def default_lcms_output_dam(out_dir: Path, *, template_path: Path) -> Path:
    stem = template_path.stem
    return (out_dir / f"{stem}_generated.dam").resolve()


def _request_wants_qual_params(text: str) -> bool:
    t = str(text or "").lower()
    return any(
        key in t
        for key in (
            "定性参数",
            "定性方法",
            "qual_params",
            "qualitative",
            "qtof",
            "ida",
            "qual_params_input",
        )
    )


def _request_wants_quant_params(text: str) -> bool:
    t = str(text or "").lower()
    return any(key in t for key in ("定量参数", "定量方法", "quan_params", "quant", "mrm", "quan_params_input"))


def _csv_params_kind(csv_path: Path) -> Optional[str]:
    if csv_path.name.lower() == QUAL_PARAMS_CSV.lower():
        return "qual"
    if csv_path.name.lower() == QUAN_PARAMS_CSV.lower():
        return "quant"
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                name = str(row.get("Parameter", "") or "").strip()
                if name == "QTOF_Polarity" or name.startswith(("QTOF_", "IDA_")):
                    return "qual"
                if name.startswith("MRM_"):
                    return "quant"
    except OSError:
        return None
    return None


def infer_lcms_params_kind(
    *,
    csv_path: Optional[Path] = None,
    user_prompt: str = "",
    dam_template_rel: str = "",
    method_text: str = "",
) -> str:
    """Return ``qual`` for QTOF IDA methods; otherwise ``quant``."""
    if method_text:
        return "quant"
    if csv_path is not None:
        csv_kind = _csv_params_kind(csv_path)
        if csv_kind is not None:
            return csv_kind
    if _request_wants_qual_params(user_prompt):
        return "qual"
    rel = str(dam_template_rel or "").lower()
    if "ida" in rel or "qtof" in rel:
        return "qual"
    return "quant"


def run_lcms_params_generate(
    *,
    out_dir: Path,
    base_dir: Optional[Path] = None,
    dam_template_rel: str = "",
    params_csv_rel: str = "",
    output_dam: Optional[Path] = None,
    method_text: str = "",
    user_prompt: str = "",
    llm_cfg: Optional[LLMConfig] = None,
    output_language: Optional[str] = None,
) -> Tuple[bool, str, List[str]]:
    """
    Generate a Shimadzu .dam method file from template + parameter CSV.

    When ``method_text`` or embedded method prose in ``user_prompt`` is present,
    parameters are parsed from text via LLM and written to
    ``LCMS_Parameters/lcms_method_from_text.csv`` before .dam generation.

    Returns (ok, summary_message, log_lines).
    """
    lang = normalize_lang(output_language)
    root = (base_dir or project_root()).resolve()
    out_abs = dir_lcms_params_out(out_dir).resolve()
    out_abs.mkdir(parents=True, exist_ok=True)
    prelude: List[str] = []

    resolved_method_text = resolve_lcms_method_text(
        plan_method_text=method_text,
        user_prompt=user_prompt,
    )
    params_kind_hint = "qual" if _request_wants_qual_params(user_prompt) else "quant"
    if _request_wants_quant_params(user_prompt):
        params_kind_hint = "quant"
    catalog_path = default_params_catalog_path(output_language=lang, params_kind=params_kind_hint)
    params_source = "csv"
    if resolved_method_text:
        if llm_cfg is None or not llm_cfg.enabled:
            return (
                False,
                t(
                    lang,
                    "检测到方法学文本描述，但 LLM 未启用，无法将文本转换为参数 CSV。"
                    "请启用 config 中的 llm，或改为提供参数 CSV。",
                    "Method text was detected but LLM is disabled; cannot convert text to parameter CSV. "
                    "Enable llm in config or provide a parameter CSV instead.",
                ),
                [],
            )
        text_csv = out_abs / TEXT_GENERATED_CSV_NAME
        try:
            _, _, report = text_to_params_csv(
                resolved_method_text,
                output_csv=text_csv,
                cfg=llm_cfg,
                catalog_csv=catalog_path,
                output_language=lang,
            )
        except Exception as exc:
            return (
                False,
                t(lang, f"方法学文本解析失败：{exc}", f"Method text parsing failed: {exc}"),
                [],
            )

        csv_path = text_csv.resolve()
        params_source = "text"
        prelude.append(
            t(
                lang,
                f"参数来源：方法学文本（{len(resolved_method_text)} 字符）",
                f"Parameter source: method text ({len(resolved_method_text)} chars)",
            )
        )
        prelude.append(
            t(lang, f"文本解析 CSV：{csv_path.as_posix()}", f"Parsed CSV: {csv_path.as_posix()}")
        )
        inferred = report.get("inferred") or {}
        if inferred:
            prelude.append(
                t(lang, f"LLM 推测参数：{len(inferred)} 项", f"LLM inferred parameters: {len(inferred)}")
            )
            for key, item in inferred.items():
                value = item.get("value", item) if isinstance(item, dict) else item
                prelude.append(f"  + {key}={value}")
        for warning in report.get("warnings") or []:
            prelude.append(t(lang, f"文本解析警告：{warning}", f"Parse warning: {warning}"))
    else:
        csv_path = resolve_lcms_params_csv(
            base_dir=root,
            csv_rel=params_csv_rel,
            output_language=lang,
            params_kind=params_kind_hint,
        )
        if csv_path is None:
            hint = dir_lcms_params_data().as_posix()
            default_name = params_catalog_filename(lang, params_kind=params_kind_hint)
            return (
                False,
                t(
                    lang,
                    f"未找到参数 CSV，且 plan 中未提供可识别的方法学文本。"
                    f"请将 {default_name} 放入 input_data/instrument_params/（{hint}），"
                    f"或在 plan 中写入 LC/MS 条件描述，或指定 lcms_params_csv。",
                    f"Parameter CSV not found and no usable method text in the plan. "
                    f"Place {default_name} under input_data/instrument_params/ ({hint}), "
                    f"or provide LC/MS conditions in the plan, or set lcms_params_csv.",
                ),
                [],
            )
        prelude.append(
            t(lang, f"参数来源：CSV（{csv_path.name}）", f"Parameter source: CSV ({csv_path.name})")
        )

    params_kind = infer_lcms_params_kind(
        csv_path=csv_path,
        user_prompt=user_prompt,
        dam_template_rel=dam_template_rel,
        method_text=resolved_method_text,
    )

    if params_kind == "qual":
        pos_template, neg_template = resolve_qtof_dam_template_files(
            base_dir=root, template_rel=dam_template_rel
        )
        if pos_template is None or neg_template is None:
            return (
                False,
                t(
                    lang,
                    f"未找到 QTOF IDA 定性 .dam 模板（内置：ms_agent/lcms_params/templates/"
                    f"{DEFAULT_QTOF_POS_TEMPLATE}、{DEFAULT_QTOF_NEG_TEMPLATE}）。"
                    f"可在 plan/命令中指定其它模板，或放入 input_data/instrument_params/。",
                    f"QTOF IDA .dam templates not found (bundled: ms_agent/lcms_params/templates/"
                    f"{DEFAULT_QTOF_POS_TEMPLATE}, {DEFAULT_QTOF_NEG_TEMPLATE}). "
                    f"Set template in plan/command or place custom .dam under input_data/instrument_params/.",
                ),
                prelude,
            )
        selected_template = choose_qtof_template(
            read_qtof_params(str(csv_path)),
            pos_template,
            neg_template,
        )
        out_dam = (output_dam or default_lcms_output_dam(out_abs, template_path=selected_template)).resolve()
        template_label = f"{pos_template.name}/{neg_template.name}"
    else:
        dam_path = resolve_lcms_dam_template_file(base_dir=root, template_rel=dam_template_rel)
        if dam_path is None:
            return (
                False,
                t(
                    lang,
                    f"未找到定量 .dam 模板（内置：ms_agent/lcms_params/templates/{DEFAULT_DAM_TEMPLATE}）。"
                    f"可在 plan 中指定 lcms_params_dam_template，或在 input_data/instrument_params/ 放置自定义模板。",
                    f"Quant .dam template not found (bundled: ms_agent/lcms_params/templates/{DEFAULT_DAM_TEMPLATE}). "
                    f"Set lcms_params_dam_template in plan or place a custom .dam under input_data/instrument_params/.",
                ),
                prelude,
            )
        out_dam = (output_dam or default_lcms_output_dam(out_abs, template_path=dam_path)).resolve()
        template_label = dam_path.name
    out_dam.parent.mkdir(parents=True, exist_ok=True)

    try:
        if params_kind == "qual":
            log_lines = generate_qual_dam(str(csv_path), str(out_dam), str(pos_template), str(neg_template))
        else:
            log_lines = generate_quant_dam(str(dam_path), str(csv_path), str(out_dam))
    except Exception as exc:
        return (
            False,
            t(lang, f"生成 .dam 失败：{exc}", f".dam generation failed: {exc}"),
            prelude,
        )

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    manifest = out_abs / "lcms_params_manifest.txt"
    manifest.write_text(
        "\n".join(
            [
                f"generated_at: {stamp}",
                f"output_language: {lang}",
                f"params_kind: {params_kind}",
                f"params_source: {params_source}",
                f"template: {template_label}",
                f"params_csv: {csv_path.as_posix()}",
                f"output_dam: {out_dam.as_posix()}",
                "",
                "prelude:",
                *prelude,
                "",
                "log:",
                *log_lines,
            ]
        ),
        encoding="utf-8",
    )

    source_label = (
        t(lang, "方法学文本", "method text")
        if params_source == "text"
        else csv_path.name
    )
    summary = t(
        lang,
        f"已生成液质方法文件：{out_dam.as_posix()} "
        f"({('定性 QTOF IDA' if params_kind == 'qual' else '定量 MRM')}，模板 {template_label}，"
        f"参数来源 {source_label}；日志 {manifest.name})",
        f"Generated LCMS method file: {out_dam.as_posix()} "
        f"({('qual QTOF IDA' if params_kind == 'qual' else 'quant MRM')}, "
        f"template {template_label}, source {source_label}; log {manifest.name})",
    )
    return True, summary, prelude + log_lines


def resolve_lcms_params_data_path(path: str | Path) -> Path:
    return resolve_data_path(path)
