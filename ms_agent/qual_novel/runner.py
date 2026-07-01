from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from ms_agent.llm.client import LLMConfig
from ms_agent.paths import dir_qual_novel_data, dir_qual_novel_out, project_root, resolve_data_path
from ms_agent.qual_novel.annotator import annotate_peaks_in_batches
from ms_agent.qual_novel.prompt_generator import generate_expert_prompt
from ms_agent.qual_novel.xlsx_parser import PEAK_TABLE_SUFFIXES, parse_peak_table
from ms_agent.utils.i18n import normalize_lang, t

PROMPT_LOG_NAME = "prompt.log.txt"
RESULT_SUFFIX = "_系统注释结果.csv"


def _score_input_candidate(path_rel: str, *, user_prompt: str, domain: str) -> int:
    """按需求文本与领域对候选峰表打分，分越高越优先。"""
    p = str(path_rel or "").lower()
    text = str(user_prompt or "").lower()
    score = 0
    if "未知" in path_rel or "unknown" in p:
        score += 2
    if "胆汁酸" in text or "bile" in text:
        if "胆汁酸" in path_rel or "bile" in p:
            score += 8
    if "代谢" in text or "metabolite" in text:
        if "代谢" in path_rel or "metabolite" in p:
            score += 8
    d = str(domain or "auto").strip().lower()
    if d == "bile_acid" and ("胆汁酸" in path_rel or "bile" in p):
        score += 5
    if d == "metabolite" and ("代谢" in path_rel or "metabolite" in p):
        score += 5
    for kw in ("未知图谱", "未知", "图谱"):
        if kw in text and kw in path_rel:
            score += 3
    return score


def resolve_qual_novel_input(
    *,
    base_dir: Path,
    input_rel: str = "",
    user_prompt: str = "",
    domain: str = "auto",
) -> Optional[Path]:
    rel = str(input_rel or "").strip().replace("\\", "/")
    if rel:
        found = (base_dir / rel).resolve()
        if found.is_file():
            return found
    from ms_agent.utils.data_inventory import qual_novel_xlsx_candidates_rel

    cands = qual_novel_xlsx_candidates_rel(base_dir)
    if not cands:
        return None
    if len(cands) == 1:
        p = (base_dir / cands[0]).resolve()
        return p if p.is_file() else None

    scored = sorted(
        ((_score_input_candidate(c, user_prompt=user_prompt, domain=domain), c) for c in cands),
        key=lambda item: (-item[0], item[1].lower()),
    )
    if scored[0][0] > 0:
        p = (base_dir / scored[0][1]).resolve()
        if p.is_file():
            return p
    for c in cands:
        if "未知" in c or "unknown" in c.lower():
            p = (base_dir / c).resolve()
            if p.is_file():
                return p
    return None


def resolve_qual_novel_xlsx(
    *,
    base_dir: Path,
    xlsx_rel: str = "",
    user_prompt: str = "",
    domain: str = "auto",
) -> Optional[Path]:
    """兼容旧名；等价于 :func:`resolve_qual_novel_input`。"""
    return resolve_qual_novel_input(
        base_dir=base_dir,
        input_rel=xlsx_rel,
        user_prompt=user_prompt,
        domain=domain,
    )


def default_result_csv_name(input_table: Path) -> str:
    stem = input_table.stem
    if stem.endswith("图谱"):
        return f"{stem}_系统注释结果.csv"
    return f"{stem}{RESULT_SUFFIX}"


def run_qual_novel_annotation(
    *,
    out_dir: Path,
    base_dir: Optional[Path] = None,
    input_xlsx_rel: str = "",
    domain: str = "auto",
    user_prompt: str = "",
    llm_cfg: Optional[LLMConfig] = None,
    batch_size: int = 8,
    output_language: str = "zh",
) -> Tuple[bool, str, List[str]]:
    """
    ??????????? + ???xlsx/csv?-> ?? prompt -> ?? LLM ?? -> ?? CSV?
    Returns (ok, summary_message, log_lines).
    """
    lang = normalize_lang(output_language)
    root = (base_dir or project_root()).resolve()
    out_abs = dir_qual_novel_out(out_dir).resolve()
    out_abs.mkdir(parents=True, exist_ok=True)
    prelude: List[str] = []

    if llm_cfg is None or not llm_cfg.enabled:
        return False, t(
            lang,
            "qual_novel ???? LLM?config ? llm + API Key??",
            "qual_novel requires LLM to be enabled (config llm + API key).",
        ), []

    input_path = resolve_qual_novel_input(
        base_dir=root,
        input_rel=input_xlsx_rel,
        user_prompt=user_prompt,
        domain=domain,
    )
    if input_path is None:
        hint = dir_qual_novel_data().as_posix()
        fmts = ", ".join(sorted(PEAK_TABLE_SUFFIXES))
        return (
            False,
            t(
                lang,
                f"????????????????{fmts}??? qual_data/novel_compounds/?{hint}???? plan ??? qual_novel_input_xlsx?",
                f"Unknown peak table not found. Put the unknown peak table ({fmts}) under qual_data/novel_compounds/ ({hint}), or specify qual_novel_input_xlsx in the plan.",
            ),
            [],
        )

    try:
        peaks, schema, meta = parse_peak_table(input_path)
    except Exception as exc:
        return False, t(lang, f"???????{exc}", f"Failed to parse peak table: {exc}"), []

    prelude.append(
        t(
            lang,
            f"?????{input_path.as_posix()}?{len(peaks)} ???? {schema}??? {input_path.suffix.lstrip('.').lower()}?",
            f"Input peak table: {input_path.as_posix()} ({len(peaks)} peaks, schema {schema}, type {input_path.suffix.lstrip('.').lower()})",
        )
    )

    try:
        expert_prompt, resolved_domain = generate_expert_prompt(
            user_prompt=user_prompt,
            input_xlsx_name=input_path.name,
            domain=domain,
            schema=schema,
            cfg=llm_cfg,
        )
    except Exception as exc:
        return False, t(lang, f"???? prompt ???{exc}", f"Failed to generate expert prompt: {exc}"), prelude

    prompt_path = out_abs / PROMPT_LOG_NAME
    prompt_path.write_text(expert_prompt, encoding="utf-8")
    prelude.append(
        t(
            lang,
            f"?? prompt?{prompt_path.name}??? {resolved_domain}?",
            f"Expert prompt: {prompt_path.name} (domain {resolved_domain})",
        )
    )

    try:
        result_df, anno_log = annotate_peaks_in_batches(
            peaks=peaks,
            expert_prompt=expert_prompt,
            domain=resolved_domain,
            cfg=llm_cfg,
            batch_size=batch_size,
        )
    except Exception as exc:
        return False, t(lang, f"???????{exc}", f"Batched annotation failed: {exc}"), prelude

    result_name = default_result_csv_name(input_path)
    result_path = out_abs / result_name
    result_df.to_csv(result_path, index=False, encoding="utf-8-sig")

    prelude.extend(anno_log)
    summary = t(
        lang,
        f"????????????{result_path.as_posix()}?{len(peaks)} ???? {resolved_domain}?prompt {prompt_path.name}?",
        f"Novel compound annotation completed: {result_path.as_posix()} ({len(peaks)} peaks, domain {resolved_domain}; prompt {prompt_path.name})",
    )
    return True, summary, prelude
