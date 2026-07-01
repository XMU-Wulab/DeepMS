from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from ms_agent.utils.agent_log import emit_agent_i18n, emit_agent_line

import pandas as pd


def _load_deepseek_system_prompt() -> str:
    """Load prompt sibling file without requiring ms_agent on PYTHONPATH."""
    prompt_file = Path(__file__).resolve().with_name("four_method_rerank_prompt.py")
    spec = importlib.util.spec_from_file_location("_four_method_rerank_prompt", prompt_file)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load DeepSeek prompt file: {prompt_file}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.DEEPSEEK_FOUR_METHOD_RERANK_SYSTEM_PROMPT)


DEEPSEEK_FOUR_METHOD_RERANK_SYSTEM_PROMPT = _load_deepseek_system_prompt()

METHOD_COLUMNS = [
    "CS_top5_annotations",
    "ACS_top5_annotations",
    "Spec2Vec_top5_annotations",
    "MS2DeepScore_top5_annotations",
]

OUTPUT_COLUMNS = [
    "identifier",
    "MS1mz",
    "MS2",
    "new_top1",
    "new_top2",
    "new_top3",
    "new_top4",
    "new_top5",
]

TOP5_PATTERN = re.compile(r"Top\d+:\s*(.*?)\s*\([\d.eE+\-]+\)")
TOP5_ENTRY_PATTERN = re.compile(r"Top(\d+):\s*(.*?)\s*\(([\d.eE+\-]+)\)")

NL_TABLE = [
    ("H2O_loss", 18.0106, 0.020),
    ("CO_loss", 27.9949, 0.020),
    ("CO2_loss", 43.9898, 0.020),
    ("NH3_loss", 17.0265, 0.020),
    ("CH3_loss", 15.0235, 0.020),
    ("C2H4_loss", 28.0313, 0.020),
    ("hexose_loss", 162.0528, 0.050),
    ("deoxyhexose_loss", 146.0579, 0.050),
    ("pentose_loss", 132.0423, 0.050),
    ("sulfate_loss", 79.9568, 0.050),
    ("phosphate_loss", 79.9663, 0.050),
    ("phosphate_H2O", 97.9769, 0.050),
]

AROMATIC_MZ = [77, 91, 93, 105, 107, 121, 123, 137]
TRAD = {"CS", "ACS"}
DL = {"Spec2Vec", "MS2DeepScore"}

DEEPSEEK_MODELS = {
    "deepseek-flash": "deepseek-v4-flash",
    "deepseek-pro": "deepseek-v4-pro",
}

OPENAI_BACKENDS = {"openai", "gpt", "gpt-api"}
OPENAI_HYBRID_BACKENDS = {"openai-hybrid", "gpt-hybrid", "hybrid-openai", "hybrid-gpt"}
DEFAULT_OPENAI_RERANK_MODEL = "gpt-4.1-mini"
OPENAI_KEY_FALLBACKS = ("MS_AGENT_LLM_API_KEY", "OPENAI_API_KEY", "MS_AGENT_OPENAI_API_KEY")
DEEPSEEK_KEY_FALLBACKS = ("MS_AGENT_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY", "MS_AGENT_LLM_API_KEY")


def _env_first(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def _normalize_openai_base_url(url: str) -> str:
    value = str(url or "").strip().rstrip("/")
    if not value:
        return "https://api.openai.com/v1"
    if value.lower() in {"https://api.openai.com", "http://api.openai.com"}:
        return f"{value}/v1"
    return value


def _deepseek_base_url(default: str = "https://api.deepseek.com") -> str:
    explicit = _env_first("MS_AGENT_RERANK_BASE_URL", "MS_AGENT_DEEPSEEK_BASE_URL")
    if explicit:
        return explicit
    agent_base = os.environ.get("MS_AGENT_LLM_BASE_URL", "").strip()
    if "deepseek" in agent_base.lower():
        return agent_base
    return default


def _uses_max_completion_tokens(model: str, provider_label: str) -> bool:
    """Newer OpenAI reasoning models reject max_tokens in chat completions."""
    if provider_label.lower() != "gpt":
        return False
    model_key = str(model or "").strip().lower()
    return model_key.startswith(("gpt-5", "o1", "o3", "o4"))


def _uses_responses_api(model: str, provider_label: str) -> bool:
    """GPT-5 models use OpenAI's Responses API in the official SDK examples."""
    if provider_label.lower() != "gpt":
        return False
    model_key = str(model or "").strip().lower()
    return model_key.startswith("gpt-5")


def _retry_after_seconds(exc: Exception) -> Optional[float]:
    match = re.search(r"try again in ([\d.]+)s", str(exc), flags=re.IGNORECASE)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _has_env_key(*names: str) -> bool:
    return any(os.environ.get(name, "").strip() for name in names)


def _resolve_auto_backend() -> str:
    """Pick an LLM provider from configured keys."""
    explicit_key_env = os.environ.get("MS_AGENT_RERANK_API_KEY_ENV", "").strip()
    if explicit_key_env:
        key_name = explicit_key_env.upper()
        if "DEEPSEEK" in key_name:
            return "deepseek-pro"
        return "openai"
    base_url = _env_first("MS_AGENT_RERANK_BASE_URL", "MS_AGENT_LLM_BASE_URL", "OPENAI_BASE_URL").lower()
    if "deepseek" in base_url:
        return "deepseek-pro"
    if _has_env_key(*OPENAI_KEY_FALLBACKS):
        return "openai"
    if _has_env_key(*DEEPSEEK_KEY_FALLBACKS):
        return "deepseek-pro"
    # Fall back to OpenAI so the missing-key error points to the default provider.
    return "openai"


def _cell(row: pd.Series, *names: str) -> str:
    for name in names:
        if name in row.index and pd.notna(row.get(name)):
            text = str(row.get(name)).strip()
            if text:
                return text
    return ""


def parse_top5(cell: object) -> List[str]:
    if cell is None or (isinstance(cell, float) and pd.isna(cell)):
        return []
    text = str(cell).strip()
    if not text:
        return []
    return TOP5_PATTERN.findall(text)


def parse_top5_entries(cell: object) -> List[Dict[str, object]]:
    if cell is None or (isinstance(cell, float) and pd.isna(cell)):
        return []
    text = str(cell).strip()
    if not text:
        return []
    out: List[Dict[str, object]] = []
    for rank_s, name, score_s in TOP5_ENTRY_PATTERN.findall(text):
        try:
            rank = int(rank_s)
            score = float(score_s)
        except (TypeError, ValueError):
            continue
        name_s = str(name).strip()
        if name_s:
            out.append({"rank": rank, "name": name_s, "score": score})
    return out


def parse_ms2(cell: object) -> List[tuple[float, float]]:
    frags: List[tuple[float, float]] = []
    if cell is None or (isinstance(cell, float) and pd.isna(cell)):
        return frags
    for part in str(cell).split(";"):
        part = part.strip()
        m = re.match(r"([\d.]+)\(([\d.]+)%\)", part)
        if m:
            frags.append((float(m.group(1)), float(m.group(2))))
    return frags


def spectrum_notes(ms1mz: float, frags: List[tuple[float, float]]) -> str:
    notes: List[str] = []
    losses = [(ms1mz - mz, inten) for mz, inten in frags if ms1mz - mz > 0]
    for label, target, tol in NL_TABLE:
        if any(abs(loss - target) < tol for loss, _ in losses):
            notes.append(label)
    if frags:
        bp = max(frags, key=lambda x: x[1])
        notes.append(f"base_peak_{bp[0]:.4f}")
        for mz, _ in frags:
            if any(abs(mz - ar) < 0.5 for ar in AROMATIC_MZ):
                notes.append("aromatic_fragments")
                break
    if not notes:
        notes.append("no_clear_diagnostic_fragment")
    seen: set[str] = set()
    out: List[str] = []
    for note in notes:
        if note not in seen:
            seen.add(note)
            out.append(note)
    return ";".join(out)


def _score_candidate(info: Dict[str, Any]) -> float:
    count = info["count"]
    avg_rank = sum(info["ranks"]) / len(info["ranks"])
    methods = set(info["methods"])
    cross = int(bool(methods & TRAD) and bool(methods & DL))
    trad_m = methods & TRAD
    trad_pen = -0.5 if len(trad_m) == 2 else 0
    return count * 10 - avg_rank + cross * 5 + trad_pen


def _build_candidate_info(method_lists: List[List[str]]) -> Dict[str, Dict[str, Any]]:
    info: Dict[str, Dict[str, Any]] = {}
    names = ["CS", "ACS", "Spec2Vec", "MS2DeepScore"]
    for mname, mlist in zip(names, method_lists):
        for rank, name in enumerate(mlist, 1):
            if name not in info:
                info[name] = {"count": 0, "ranks": [], "methods": []}
            info[name]["count"] += 1
            info[name]["ranks"].append(rank)
            info[name]["methods"].append(mname)
    return info


def _support_str(name: str, method_lists: List[List[str]]) -> str:
    names = ["CS", "ACS", "Spec2Vec", "MS2DeepScore"]
    parts: List[str] = []
    for mname, mlist in zip(names, method_lists):
        if name in mlist:
            parts.append(f"{mname}_top{mlist.index(name) + 1}")
    return ";".join(parts)


def _method_lists_for_row(row: pd.Series) -> List[List[str]]:
    return [
        parse_top5(_cell(row, "CS_top5_annotations")),
        parse_top5(_cell(row, "ACS_top5_annotations")),
        parse_top5(_cell(row, "Spec2Vec_top5_annotations")),
        parse_top5(_cell(row, "MS2DeepScore_top5_annotations")),
    ]


def _build_output_row(
    row: pd.Series,
    *,
    new_top1: str,
    decision_rule: str,
    method_lists: List[List[str]],
) -> Dict[str, object]:
    ms1_raw = _cell(row, "MS1mz")
    try:
        ms1mz = float(ms1_raw) if ms1_raw else float("nan")
    except ValueError:
        ms1mz = float("nan")
    ms2_str = _cell(row, "MS2")

    cand_info = _build_candidate_info(method_lists)
    ranked_all = sorted(cand_info.keys(), key=lambda n: -_score_candidate(cand_info[n]))
    remaining = [x for x in ranked_all if x != new_top1]
    tops = [new_top1] + remaining
    return {
        "identifier": _cell(row, "identifier", "ID", "id"),
        "MS1mz": ms1_raw or row.get("MS1mz", ""),
        "MS2": ms2_str,
        "new_top1": tops[0] if len(tops) > 0 else "",
        "new_top2": tops[1] if len(tops) > 1 else "",
        "new_top3": tops[2] if len(tops) > 2 else "",
        "new_top4": tops[3] if len(tops) > 3 else "",
        "new_top5": tops[4] if len(tops) > 4 else "",
    }


def direct_rule_rerank_row(row: pd.Series) -> Optional[Dict[str, object]]:
    """
    Direct local decision for only the two high-confidence rules:
    1) >=3 methods share the same top1;
    2) exactly 2 methods share top1 and that candidate appears in another method top2-top5.
    Other rows return None and should be sent to LLM in hybrid mode.
    """
    method_lists = _method_lists_for_row(row)
    top1s = [lst[0] if lst else None for lst in method_lists]
    top1_count = Counter(t for t in top1s if t)

    most_common = top1_count.most_common(1)
    if most_common and most_common[0][1] >= 3:
        return _build_output_row(
            row,
            new_top1=most_common[0][0],
            decision_rule="rule_3plus_top1_consensus",
            method_lists=method_lists,
        )

    for cand, cnt in top1_count.items():
        if cnt != 2:
            continue
        cross = any(lst and lst[0] != cand and cand in lst[1:] for lst in method_lists)
        if cross:
            return _build_output_row(
                row,
                new_top1=cand,
                decision_rule="rule_2plus_top1_with_cross_support",
                method_lists=method_lists,
            )
    return None


def rule_rerank_row(row: pd.Series) -> Dict[str, object]:
    identifier = _cell(row, "identifier", "ID", "id")
    ms1_raw = _cell(row, "MS1mz")
    ms1mz = float(ms1_raw) if ms1_raw else float("nan")
    ms2_str = _cell(row, "MS2")
    frags = parse_ms2(ms2_str)

    method_lists = _method_lists_for_row(row)

    top1s = [lst[0] if lst else None for lst in method_lists]
    top1_count = Counter(t for t in top1s if t)

    new_top1: Optional[str] = None
    decision_rule: Optional[str] = None
    top1_support = ""

    most_common = top1_count.most_common(1)
    if most_common and most_common[0][1] >= 3:
        new_top1 = most_common[0][0]
        decision_rule = "rule_3plus_top1_consensus"
        top1_support = _support_str(new_top1, method_lists)

    if new_top1 is None:
        for cand, cnt in top1_count.items():
            if cnt == 2:
                cross = any(lst and lst[0] != cand and cand in lst[1:] for lst in method_lists)
                if cross:
                    new_top1 = cand
                    decision_rule = "rule_2plus_top1_with_cross_support"
                    top1_support = _support_str(new_top1, method_lists)
                    break

    if new_top1 is None:
        cand_info = _build_candidate_info(method_lists)
        ranked = sorted(cand_info.keys(), key=lambda n: -_score_candidate(cand_info[n]))
        new_top1 = ranked[0] if ranked else ""
        decision_rule = "reranked_by_consensus_and_fragmentation"
        top1_support = _support_str(new_top1, method_lists)

    cand_info = _build_candidate_info(method_lists)
    ranked_all = sorted(cand_info.keys(), key=lambda n: -_score_candidate(cand_info[n]))
    remaining = [x for x in ranked_all if x != new_top1]
    if len(cand_info) < 5:
        decision_rule = "insufficient_unique_candidates"

    tops = [new_top1] + remaining
    notes = spectrum_notes(ms1mz, frags) if ms1_raw else "no_clear_diagnostic_fragment"
    return {
        "identifier": identifier,
        "MS1mz": ms1_raw or row.get("MS1mz", ""),
        "MS2": ms2_str,
        "new_top1": tops[0] if len(tops) > 0 else "",
        "new_top2": tops[1] if len(tops) > 1 else "",
        "new_top3": tops[2] if len(tops) > 2 else "",
        "new_top4": tops[3] if len(tops) > 3 else "",
        "new_top5": tops[4] if len(tops) > 4 else "",
    }


def rule_rerank_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    rows = [rule_rerank_row(row) for _, row in df.iterrows()]
    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


def _row_to_deepseek_tsv(row: pd.Series) -> str:
    fields = [
        _cell(row, "identifier", "ID", "id"),
        _cell(row, "MS1mz"),
        _cell(row, "MS2"),
        _cell(row, "CS_top5_annotations"),
        _cell(row, "ACS_top5_annotations"),
        _cell(row, "Spec2Vec_top5_annotations"),
        _cell(row, "MS2DeepScore_top5_annotations"),
    ]
    return "\t".join(fields)


def extract_csv_from_code_block(text: str) -> str:
    if not text:
        return ""
    match = re.search(r"```(?:csv)?\s*\n?(.*?)\n?```", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text.strip()


def _parse_deepseek_csv_block(csv_table: str) -> List[Dict[str, str]]:
    reader = csv.DictReader(io.StringIO(csv_table))
    if not reader.fieldnames:
        raise ValueError("DeepSeek 返回的 CSV 缺少表头")
    rows: List[Dict[str, str]] = []
    for row in reader:
        if not any(str(v or "").strip() for v in row.values()):
            continue
        rows.append({k: str(v or "") for k, v in row.items()})
    if not rows:
        raise ValueError("DeepSeek 返回的 CSV 无有效数据行")
    return rows


def _extract_json_object(text: str) -> Dict[str, Any]:
    raw = extract_csv_from_code_block(text)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError("LLM 返回内容中没有 JSON 对象")
    obj = json.loads(match.group(0))
    if not isinstance(obj, dict):
        raise ValueError("LLM 返回 JSON 不是对象")
    return obj


def _candidate_pool_for_row(row: pd.Series) -> List[Dict[str, object]]:
    method_names = ["CS", "ACS", "Spec2Vec", "MS2DeepScore"]
    by_name: Dict[str, Dict[str, object]] = {}
    ordered_names: List[str] = []
    for method_name, column in zip(method_names, METHOD_COLUMNS):
        for item in parse_top5_entries(_cell(row, column)):
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            key = name.casefold()
            if key not in by_name:
                by_name[key] = {
                    "idx": len(ordered_names) + 1,
                    "name": name,
                    "evidence": [],
                }
                ordered_names.append(key)
            evidence = by_name[key]["evidence"]
            if isinstance(evidence, list):
                evidence.append(
                    {
                        "method": method_name,
                        "rank": item.get("rank"),
                        "score": item.get("score"),
                    }
                )
    return [by_name[key] for key in ordered_names]


def _row_to_index_payload(row: pd.Series) -> Dict[str, object]:
    identifier = _cell(row, "identifier", "ID", "id")
    return {
        "identifier": identifier,
        "MS1mz": _cell(row, "MS1mz"),
        "MS2": _cell(row, "MS2"),
        "candidates": _candidate_pool_for_row(row),
    }


def _compact_llm_messages(items: List[Dict[str, object]]) -> List[Dict[str, str]]:
    system = (
        "你是质谱四法候选重排助手。输入包含多条未知谱图，每条包含 MS1mz、MS2、"
        "以及候选化合物编号、名称和四种方法(CS/ACS/Spec2Vec/MS2DeepScore)的 rank/score 证据。"
        "你的任务是为每条谱图重新排序 candidates，输出新的 top1 到 top5 候选编号。"
        "必须处理输入 items 中的每一个 identifier：results 必须与 items 一一对应，不能漏掉、合并、跳过或新增 identifier。"
        "排序原则：优先综合四法出现频率、rank 位置、score 强弱、传统方法(CS/ACS)与深度方法(Spec2Vec/MS2DeepScore)是否互相支持；"
        "CS 与 ACS 相关性较高，二者一致是强参考，但不要当作完全独立的两个证据；"
        "当候选冲突时，再结合 MS1/MS2、base peak、中性丢失和常见裂解规律辅助判断。"
        "如果 MS2 缺少明显诊断信息，不要过度推理，应主要依据四法共识、rank 和 score 排序。"
        "top2-top5 也同样重要，不能只认真判断 top1 后随意补齐。"
        "重要约束：只能使用输入 candidates 中已有编号；ranked_candidate_indices 必须是唯一整数，且必须来自 candidates.index；"
        "不得新增、改写、翻译候选名称；不要输出候选名称、MS1mz、MS2 或完整 CSV。"
        "每条记录最多返回 5 个编号；如果候选少于 5 个，只返回已有候选编号。"
        "只返回严格 JSON object，不要 markdown、不要代码块、不要解释文字。"
        '格式为：{"results":[{"identifier":"与输入一致","ranked_candidate_indices":[1,3,2,4,5]}]}。'
    )
    user_payload = {
        "task": "rerank_candidate_indices_only",
        "output_schema": {
            "results": [
                {
                    "identifier": "string",
                    "ranked_candidate_indices": [1, 2, 3, 4, 5],
                }
            ]
        },
        "items": items,
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _messages_to_responses_input(messages: List[Dict[str, str]]) -> str:
    parts = []
    for message in messages:
        role = str(message.get("role", "")).strip().upper() or "MESSAGE"
        content = str(message.get("content", ""))
        parts.append(f"{role}:\n{content}")
    return "\n\n".join(parts)


def _response_output_text(response: object) -> str:
    output_text = getattr(response, "output_text", None)
    if output_text:
        return str(output_text)

    output = getattr(response, "output", None)
    if isinstance(output, list):
        chunks: List[str] = []
        for item in output:
            content = getattr(item, "content", None)
            if not isinstance(content, list):
                continue
            for part in content:
                text = getattr(part, "text", None)
                if text:
                    chunks.append(str(text))
        if chunks:
            return "".join(chunks)
    return ""


def _parse_index_results(text: str) -> Dict[str, List[int]]:
    obj = _extract_json_object(text)
    raw_results = obj.get("results", [])
    if not isinstance(raw_results, list):
        raise ValueError("LLM JSON 缺少 results 列表")
    out: Dict[str, List[int]] = {}
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("identifier", "")).strip()
        raw_indices = item.get("ranked_candidate_indices", [])
        if not ident or not isinstance(raw_indices, list):
            continue
        indices: List[int] = []
        for value in raw_indices:
            try:
                idx = int(value)
            except (TypeError, ValueError):
                continue
            if idx > 0 and idx not in indices:
                indices.append(idx)
        # Empty lists are valid for rows with no available candidates.
        out[ident] = indices[:5]
    if not out:
        raise ValueError("LLM JSON 没有有效 identifier/index 排序结果")
    return out


def _complete_indices(indices: List[int], candidate_count: int) -> List[int]:
    valid = [idx for idx in indices if 1 <= idx <= candidate_count]
    valid = list(dict.fromkeys(valid))
    for idx in range(1, candidate_count + 1):
        if idx not in valid:
            valid.append(idx)
        if len(valid) >= 5:
            break
    return valid[:5]


def _row_from_indices(row: pd.Series, indices: List[int]) -> Dict[str, object]:
    identifier = _cell(row, "identifier", "ID", "id")
    ms1_raw = _cell(row, "MS1mz")
    ms2_str = _cell(row, "MS2")
    try:
        ms1mz = float(ms1_raw) if ms1_raw else float("nan")
    except ValueError:
        ms1mz = float("nan")
    pool = _candidate_pool_for_row(row)
    completed = _complete_indices(indices, len(pool))
    names = [str(pool[idx - 1].get("name", "")) for idx in completed if 1 <= idx <= len(pool)]
    top1 = names[0] if names else ""
    return {
        "identifier": identifier,
        "MS1mz": ms1_raw or row.get("MS1mz", ""),
        "MS2": ms2_str,
        "new_top1": names[0] if len(names) > 0 else "",
        "new_top2": names[1] if len(names) > 1 else "",
        "new_top3": names[2] if len(names) > 2 else "",
        "new_top4": names[3] if len(names) > 3 else "",
        "new_top5": names[4] if len(names) > 4 else "",
    }


def _resolve_deepseek_api_key(api_key_env: str) -> str:
    for env_name in (api_key_env, "DEEPSEEK_API_KEY", "MS_AGENT_DEEPSEEK_API_KEY"):
        if env_name:
            key = os.environ.get(env_name, "").strip()
            if key:
                return key
    return ""


def _resolve_api_key(api_key_env: str, fallback_envs: Iterable[str]) -> str:
    for env_name in (api_key_env, *fallback_envs):
        if env_name:
            key = os.environ.get(env_name, "").strip()
            if key:
                return key
    return ""


def deepseek_rerank_dataframe(
    df: pd.DataFrame,
    *,
    model: str,
    batch_size: int = 100,
    max_tokens: int = 65536,
    base_url: str = "https://api.deepseek.com",
    api_key_env: str = "DEEPSEEK_API_KEY",
    max_retries: int = 3,
    sleep_between_batches_sec: float = 5.0,
) -> pd.DataFrame:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise ImportError("DeepSeek 重排需要 openai 包：pip install openai") from exc

    api_key = _resolve_deepseek_api_key(api_key_env)
    if not api_key:
        raise RuntimeError(
            f"未找到 DeepSeek API Key，请设置环境变量 {api_key_env} 或 DEEPSEEK_API_KEY"
        )

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=600.0)
    total = len(df)
    total_batches = ((total - 1) // batch_size) + 1 if total else 0
    results_by_id: Dict[str, Dict[str, str]] = {}

    for batch_idx in range(0, total, batch_size):
        batch_df = df.iloc[batch_idx : batch_idx + batch_size]
        batch_lines = [_row_to_deepseek_tsv(row) for _, row in batch_df.iterrows()]
        batch_text = "\n".join(batch_lines)
        batch_num = batch_idx // batch_size + 1
        emit_agent_i18n(
            f"四法重排：DeepSeek 批次 {batch_num}/{total_batches}（{len(batch_lines)} 行，model={model}）",
            f"Four-method rerank: DeepSeek batch {batch_num}/{total_batches} ({len(batch_lines)} rows, model={model})",
            level="step",
        )

        user_message = (
            "以下是待分析的数据（包含 identifier、MS1mz、MS2、CS_top5_annotations、"
            f"ACS_top5_annotations、Spec2Vec_top5、MS2DeepScore_top5），共 {len(batch_lines)} 行，每行一条：\n"
            f"{batch_text}\n\n"
            "请严格按照指令，为每行输出对应的 CSV 结果表格（含 header）。只输出这一个表格，不要其他内容。"
        )

        success = False
        for retry in range(max_retries):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": DEEPSEEK_FOUR_METHOD_RERANK_SYSTEM_PROMPT},
                        {"role": "user", "content": user_message},
                    ],
                    reasoning_effort="high",
                    max_tokens=max_tokens,
                )
                raw_answer = response.choices[0].message.content
                if not raw_answer:
                    raise ValueError("API 返回空的 content")
                csv_table = extract_csv_from_code_block(raw_answer)
                batch_rows = _parse_deepseek_csv_block(csv_table)
                for item in batch_rows:
                    ident = str(item.get("identifier", "")).strip()
                    if ident:
                        results_by_id[ident] = item
                if len(batch_rows) != len(batch_lines):
                    emit_agent_i18n(
                        f"四法重排：批次 {batch_num} 返回 {len(batch_rows)} 行，预期 {len(batch_lines)} 行",
                        f"Four-method rerank: batch {batch_num} returned {len(batch_rows)} rows, expected {len(batch_lines)}",
                        level="warn",
                    )
                success = True
                break
            except Exception as exc:
                emit_agent_i18n(
                    f"四法重排：批次 {batch_num} 失败（第 {retry + 1}/{max_retries} 次）：{exc}",
                    f"Four-method rerank: batch {batch_num} failed (attempt {retry + 1}/{max_retries}): {exc}",
                    level="warn",
                )
                if retry < max_retries - 1:
                    time.sleep((retry + 1) * 30)

        if not success:
            raise RuntimeError(f"DeepSeek 重排第 {batch_num} 批失败，已重试 {max_retries} 次")

        if batch_idx + batch_size < total:
            time.sleep(sleep_between_batches_sec)

    out_rows: List[Dict[str, object]] = []
    for _, row in df.iterrows():
        ident = _cell(row, "identifier", "ID", "id")
        llm_row = results_by_id.get(ident, {})
        if llm_row:
            out_rows.append({col: llm_row.get(col, "") for col in OUTPUT_COLUMNS})
        else:
            fallback = rule_rerank_row(row)
            out_rows.append(fallback)
            emit_agent_i18n(
                f"四法重排：{ident} 缺少 DeepSeek 结果，已用规则兜底",
                f"Four-method rerank: missing DeepSeek result for {ident}; used rule fallback",
                level="warn",
            )

    return pd.DataFrame(out_rows, columns=OUTPUT_COLUMNS)


def openai_index_rerank_dataframe(
    df: pd.DataFrame,
    *,
    model: str,
    batch_size: int = 50,
    max_tokens: int = 8192,
    base_url: str = "https://api.openai.com/v1",
    api_key_env: str = "OPENAI_API_KEY",
    api_key_fallbacks: Iterable[str] = ("OPENAI_API_KEY", "MS_AGENT_OPENAI_API_KEY"),
    provider_label: str = "GPT",
    use_json_response_format: bool = True,
    reasoning_effort: Optional[str] = None,
    extra_body: Optional[Dict[str, object]] = None,
    workers: int = 1,
    max_retries: int = 3,
    sleep_between_batches_sec: float = 1.0,
) -> pd.DataFrame:
    """Use an OpenAI-compatible API to return only candidate indices, then build CSV locally."""
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise ImportError("LLM API 重排需要 openai 包：pip install openai") from exc

    api_key = _resolve_api_key(api_key_env, api_key_fallbacks)
    if not api_key:
        fallback_hint = " 或 ".join([api_key_env, *api_key_fallbacks])
        raise RuntimeError(f"未找到 {provider_label} API Key，请设置环境变量 {fallback_hint}")

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=600.0)
    total = len(df)
    total_batches = ((total - 1) // batch_size) + 1 if total else 0
    results_by_id: Dict[str, List[int]] = {}

    batch_jobs: List[tuple[int, pd.DataFrame, List[Dict[str, object]]]] = []
    for batch_idx in range(0, total, batch_size):
        batch_df = df.iloc[batch_idx : batch_idx + batch_size]
        items = [_row_to_index_payload(row) for _, row in batch_df.iterrows()]
        batch_num = batch_idx // batch_size + 1
        batch_jobs.append((batch_num, batch_df, items))

    def run_batch(batch_num: int, items: List[Dict[str, object]]) -> Dict[str, List[int]]:
        emit_agent_i18n(
            f"四法重排：{provider_label} index 批次 {batch_num}/{total_batches}（{len(items)} 行，model={model}）",
            f"Four-method rerank: {provider_label} index batch {batch_num}/{total_batches} ({len(items)} rows, model={model})",
            level="step",
        )

        success = False
        for retry in range(max_retries):
            try:
                messages = _compact_llm_messages(items)
                if _uses_responses_api(model, provider_label):
                    request_kwargs: Dict[str, object] = {
                        "model": model,
                        "input": _messages_to_responses_input(messages),
                        "max_output_tokens": max_tokens,
                    }
                    response = client.responses.create(**request_kwargs)
                    raw_answer = _response_output_text(response)
                else:
                    request_kwargs = {
                        "model": model,
                        "messages": messages,
                        "temperature": 0,
                    }
                    token_limit_key = (
                        "max_completion_tokens"
                        if _uses_max_completion_tokens(model, provider_label)
                        else "max_tokens"
                    )
                    request_kwargs[token_limit_key] = max_tokens
                    if use_json_response_format:
                        request_kwargs["response_format"] = {"type": "json_object"}
                    if reasoning_effort:
                        request_kwargs["reasoning_effort"] = reasoning_effort
                    if extra_body:
                        request_kwargs["extra_body"] = extra_body
                    response = client.chat.completions.create(**request_kwargs)
                    raw_answer = response.choices[0].message.content
                if not raw_answer:
                    raise ValueError("API 返回空的 content")
                batch_results = _parse_index_results(raw_answer)
                expected_ids = {
                    str(item.get("identifier", "")).strip()
                    for item in items
                    if str(item.get("identifier", "")).strip()
                }
                returned_ids = set(batch_results.keys())
                missing_ids = sorted(expected_ids - returned_ids)
                extra_ids = sorted(returned_ids - expected_ids)
                if len(batch_results) != len(expected_ids) or missing_ids or extra_ids:
                    detail = (
                        f"returned {len(batch_results)} rows, expected {len(expected_ids)}"
                    )
                    if missing_ids:
                        detail += f"; missing={missing_ids[:8]}"
                        if len(missing_ids) > 8:
                            detail += f"...(+{len(missing_ids) - 8})"
                    if extra_ids:
                        detail += f"; extra={extra_ids[:8]}"
                        if len(extra_ids) > 8:
                            detail += f"...(+{len(extra_ids) - 8})"
                    raise ValueError(
                        f"{provider_label} index batch {batch_num} incomplete: {detail}"
                    )
                results_by_id.update(batch_results)
                success = True
                break
            except Exception as exc:
                emit_agent_i18n(
                    f"四法重排：{provider_label} index 批次 {batch_num} 失败（第 {retry + 1}/{max_retries} 次）：{exc}",
                    f"Four-method rerank: {provider_label} index batch {batch_num} failed (attempt {retry + 1}/{max_retries}): {exc}",
                    level="warn",
                )
                if retry < max_retries - 1:
                    retry_after = _retry_after_seconds(exc)
                    sleep_sec = max((retry + 1) * 15, (retry_after or 0) + 1)
                    time.sleep(sleep_sec)

        if not success:
            raise RuntimeError(f"{provider_label} index 重排第 {batch_num} 批失败，已重试 {max_retries} 次")
        return batch_results

    worker_count = max(1, min(int(workers or 1), len(batch_jobs) or 1))
    if worker_count > 1 and len(batch_jobs) > 1:
        emit_agent_i18n(
            f"四法重排：{provider_label} index 并行 workers={worker_count}",
            f"Four-method rerank: {provider_label} index parallel workers={worker_count}",
            level="info",
        )
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = {
                executor.submit(run_batch, batch_num, items): batch_num
                for batch_num, _batch_df, items in batch_jobs
            }
            for fut in as_completed(futures):
                batch_results = fut.result()
                results_by_id.update(batch_results)
    else:
        for batch_idx, (batch_num, _batch_df, items) in enumerate(batch_jobs):
            batch_results = run_batch(batch_num, items)
            results_by_id.update(batch_results)

            if batch_idx + 1 < len(batch_jobs):
                time.sleep(sleep_between_batches_sec)

    out_rows: List[Dict[str, object]] = []
    missing: List[str] = []
    for _, row in df.iterrows():
        ident = _cell(row, "identifier", "ID", "id")
        indices = results_by_id.get(ident)
        if indices is None:
            missing.append(ident)
            continue
        out_rows.append(_row_from_indices(row, indices))

    if missing:
        raise RuntimeError(
            "GPT index 重排缺少部分 identifier 结果，未使用规则兜底："
            + ", ".join(missing[:20])
            + (" ..." if len(missing) > 20 else "")
        )

    return pd.DataFrame(out_rows, columns=OUTPUT_COLUMNS)


def hybrid_openai_rerank_dataframe(
    df: pd.DataFrame,
    *,
    model: str,
    batch_size: int = 50,
    max_tokens: int = 8192,
    base_url: str = "https://api.openai.com/v1",
    api_key_env: str = "OPENAI_API_KEY",
    api_key_fallbacks: Iterable[str] = ("OPENAI_API_KEY", "MS_AGENT_OPENAI_API_KEY"),
    provider_label: str = "GPT",
    use_json_response_format: bool = True,
    reasoning_effort: Optional[str] = None,
    workers: int = 1,
) -> pd.DataFrame:
    out_rows: List[Optional[Dict[str, object]]] = [None] * len(df)
    unresolved_positions: List[int] = []

    for pos, (_, row) in enumerate(df.iterrows()):
        direct = direct_rule_rerank_row(row)
        if direct is None:
            unresolved_positions.append(pos)
        else:
            out_rows[pos] = direct

    direct_count = len(df) - len(unresolved_positions)
    emit_agent_i18n(
        f"四法重排：混合规则直接判定 {direct_count} 行；需 LLM {len(unresolved_positions)} 行",
        f"Four-method rerank: hybrid direct rules {direct_count} rows; LLM required {len(unresolved_positions)} rows",
        level="info",
    )

    if unresolved_positions:
        unresolved_df = df.iloc[unresolved_positions].copy()
        llm_df = openai_index_rerank_dataframe(
            unresolved_df,
            model=model,
            batch_size=batch_size,
            max_tokens=max_tokens,
            base_url=base_url,
            api_key_env=api_key_env,
            api_key_fallbacks=api_key_fallbacks,
            provider_label=provider_label,
            use_json_response_format=use_json_response_format,
            reasoning_effort=reasoning_effort,
            workers=workers,
        )
        llm_rows = llm_df.to_dict(orient="records")
        if len(llm_rows) != len(unresolved_positions):
            raise RuntimeError(
                "hybrid GPT 返回行数与待判断行数不一致："
                f"{len(llm_rows)} != {len(unresolved_positions)}"
            )
        for pos, item in zip(unresolved_positions, llm_rows):
            out_rows[pos] = item

    missing = [i for i, item in enumerate(out_rows) if item is None]
    if missing:
        raise RuntimeError(f"hybrid rerank 内部错误：仍有 {len(missing)} 行未生成结果")
    return pd.DataFrame([item for item in out_rows if item is not None], columns=OUTPUT_COLUMNS)


def load_combined_input(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "identifier" not in df.columns:
        id_alias = next((col for col in ("ID", "id") if col in df.columns), "")
        if id_alias:
            df = df.rename(columns={id_alias: "identifier"})
        else:
            df.insert(0, "identifier", [str(i) for i in range(1, len(df) + 1)])
            emit_agent_i18n(
                "四法重排：输入无 identifier 列，已用 1 起始行号作为 identifier",
                "Four-method rerank: input has no identifier column; using 1-based row numbers as identifier",
                level="warn",
            )
    missing = [col for col in ("identifier", "MS1mz", "MS2") if col not in df.columns]
    if missing:
        raise ValueError(f"输入文件缺少必要列：{', '.join(missing)}")
    missing_methods = [col for col in METHOD_COLUMNS if col not in df.columns]
    if missing_methods:
        raise ValueError(f"输入文件缺少四法 top5 列：{', '.join(missing_methods)}")
    return df


def resolve_backend(name: str) -> str:
    key = str(name or "auto").strip().lower()
    if key in {"", "auto", "hybrid", "llm"}:
        return _resolve_auto_backend()
    if key in {"rule", "rules", "offline"}:
        return "rule"
    if key in {"skip", "off", "none"}:
        return "skip"
    if key in DEEPSEEK_MODELS:
        return key
    if key in OPENAI_BACKENDS:
        return "openai"
    if key in OPENAI_HYBRID_BACKENDS:
        return "openai"
    raise ValueError(
        f"未知 backend={name!r}；可选：rule、openai/gpt、openai-hybrid/gpt-hybrid、deepseek-flash、deepseek-pro、skip"
    )


def rerank_combined_file(
    input_path: Path,
    output_path: Path,
    *,
    backend: str = "auto",
    batch_size: int = 100,
    max_tokens: int = 65536,
    base_url: str = "",
    api_key_env: str = "",
    model: str = "",
    workers: int = 1,
) -> Path:
    backend_key = resolve_backend(backend)
    if backend_key == "skip":
        emit_agent_i18n(
            f"四法重排：backend=skip，跳过 → {output_path.as_posix()}",
            f"Four-method rerank: backend=skip → {output_path.as_posix()}",
            level="warn",
        )
        return output_path

    df = load_combined_input(input_path)
    if backend_key == "rule":
        out_df = rule_rerank_dataframe(df)
        engine = "rule"
    else:
        is_deepseek = backend_key in DEEPSEEK_MODELS
        if is_deepseek:
            llm_base_url = _deepseek_base_url(default=base_url or "https://api.deepseek.com")
            llm_api_key_env = (
                api_key_env
                or _env_first(
                    "MS_AGENT_RERANK_API_KEY_ENV",
                    "MS_AGENT_DEEPSEEK_API_KEY_ENV",
                    default="MS_AGENT_LLM_API_KEY"
                    if os.environ.get("MS_AGENT_LLM_API_KEY", "").strip()
                    and "deepseek" in llm_base_url.lower()
                    else "DEEPSEEK_API_KEY",
                )
            )
            model_name = (
                model
                or _env_first("MS_AGENT_RERANK_MODEL", "MS_AGENT_LLM_MODEL")
                or DEEPSEEK_MODELS[backend_key]
            )
            engine = f"{backend_key}-index"
            provider_label = "DeepSeek"
            api_key_fallbacks = DEEPSEEK_KEY_FALLBACKS
            use_json_response_format = False
            reasoning_effort = os.environ.get("MS_AGENT_RERANK_REASONING_EFFORT", "high").strip() or None
            extra_body = {"thinking": {"type": "enabled"}}
        else:
            llm_base_url = _normalize_openai_base_url(
                _env_first(
                    "MS_AGENT_RERANK_BASE_URL",
                    "MS_AGENT_LLM_BASE_URL",
                    "OPENAI_BASE_URL",
                    default=base_url or "https://api.openai.com/v1",
                )
            )
            llm_api_key_env = (
                api_key_env
                or _env_first("MS_AGENT_RERANK_API_KEY_ENV", default="MS_AGENT_LLM_API_KEY")
            )
            model_name = (
                model
                or _env_first("MS_AGENT_RERANK_MODEL", "MS_AGENT_LLM_MODEL")
                or DEFAULT_OPENAI_RERANK_MODEL
            )
            engine = "openai-index"
            provider_label = "GPT"
            api_key_fallbacks = OPENAI_KEY_FALLBACKS
            use_json_response_format = True
            reasoning_effort = None
            extra_body = None

        llm_max_tokens = max_tokens
        if (
            not is_deepseek
            and max_tokens == 65536
            and not os.environ.get("MS_AGENT_RERANK_MAX_TOKENS", "").strip()
        ):
            llm_max_tokens = int(os.environ.get("MS_AGENT_OPENAI_RERANK_MAX_TOKENS", "8192"))
        out_df = openai_index_rerank_dataframe(
            df,
            model=model_name,
            batch_size=batch_size,
            max_tokens=llm_max_tokens,
            base_url=llm_base_url,
            api_key_env=llm_api_key_env,
            api_key_fallbacks=api_key_fallbacks,
            provider_label=provider_label,
            use_json_response_format=use_json_response_format,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
            workers=workers,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_csv(output_path, index=False, encoding="utf-8-sig")
    emit_agent_i18n(
        f"四法重排（{engine}）已写入：{output_path.as_posix()}（{len(out_df)} 行）",
        f"Four-method rerank ({engine}) written: {output_path.as_posix()} ({len(out_df)} rows)",
        level="ok",
    )
    return output_path


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rerank four-method qualitative annotations (LLM ranks all rows; local rule backend is optional)."
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to 4methodall_combinde_result.csv",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Path to 4methodall_combinde_result_reranked.csv",
    )
    parser.add_argument(
        "--backend",
        default=os.environ.get("MS_AGENT_FOUR_METHOD_RERANK", "auto"),
        help=(
            "默认 auto（按已设置的 OPENAI/DEEPSEEK key 自动选 provider；LLM 重排全表 top1-top5）。"
            "可选：rule | openai/gpt | deepseek-flash/deepseek-pro | skip "
            "(env: MS_AGENT_FOUR_METHOD_RERANK)"
        ),
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=int(
            os.environ.get(
                "MS_AGENT_RERANK_BATCH_SIZE",
                os.environ.get("MS_AGENT_DEEPSEEK_RERANK_BATCH_SIZE", "100"),
            )
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=int(
            os.environ.get(
                "MS_AGENT_RERANK_WORKERS",
                os.environ.get("MS_AGENT_DEEPSEEK_RERANK_WORKERS", "4"),
            )
        ),
        help="Parallel LLM batch workers for all-row rerank (env: MS_AGENT_RERANK_WORKERS; default 4)",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=int(os.environ.get("MS_AGENT_RERANK_MAX_TOKENS", "65536")),
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("MS_AGENT_RERANK_BASE_URL", ""),
        help=(
            "LLM base URL override. 默认 GPT 复用 MS_AGENT_LLM_BASE_URL/OPENAI_BASE_URL，"
            "DeepSeek 复用 MS_AGENT_DEEPSEEK_BASE_URL。"
        ),
    )
    parser.add_argument(
        "--api-key-env",
        default=os.environ.get("MS_AGENT_RERANK_API_KEY_ENV", ""),
        help=(
            "API key 环境变量名 override. 默认 GPT 使用 MS_AGENT_LLM_API_KEY "
            "并 fallback OPENAI_API_KEY；DeepSeek 使用 DEEPSEEK_API_KEY。"
        ),
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("MS_AGENT_RERANK_MODEL", ""),
        help=(
            "LLM model override (env: MS_AGENT_RERANK_MODEL; "
            f"OpenAI default {DEFAULT_OPENAI_RERANK_MODEL}; DeepSeek default deepseek-v4-pro/flash)"
        ),
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        rerank_combined_file(
            Path(args.input),
            Path(args.output),
            backend=args.backend,
            batch_size=args.batch_size,
            max_tokens=args.max_tokens,
            base_url=args.base_url,
            api_key_env=args.api_key_env,
            model=args.model,
            workers=args.workers,
        )
    except Exception as exc:
        emit_agent_line(f"four-method rerank failed: {exc}", level="err")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
