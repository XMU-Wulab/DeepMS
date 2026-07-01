from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import List, Optional

from ms_agent.llm.client import LLMConfig, chat_completion


@dataclass(frozen=True)
class QuantMrmRootDecision:
    data_root: str
    reason: Optional[str]
    raw_response: str


def _extract_json_object(text: str) -> Optional[dict]:
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


def plan_quant_mrm_data_root_with_llm(
    *,
    cfg: LLMConfig,
    user_prompt: str,
    candidate_roots: List[str],
) -> QuantMrmRootDecision:
    """
    根据用户自然语言计划，从 candidate_roots 中选一个作为 MRM 定量的 data_root。
    candidate_roots 须为非空；返回值 data_root 必为候选之一（否则回退为首个候选）。
    """
    allowed = list(candidate_roots)
    if not allowed:
        raise ValueError("candidate_roots 不能为空")

    system = (
        "你是质谱quant_data路径助手。用户会说明要分析哪一套「批次 MRM 数据」。"
        "你只能从给定的候选目录字符串中**原样选择一项**作为 data_root（该目录下应直接包含 Batch1、Batch2… 等子文件夹）。"
        "严格只返回一个 JSON 对象，字段："
        '{"data_root": "必须是候选列表中的某一个完整字符串", "reason": "简要理由"}。'
        "不要添加 markdown、代码块或其它文字。"
    )
    user = json.dumps(
        {"demand": user_prompt, "candidate_data_roots": allowed},
        ensure_ascii=False,
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    resp = chat_completion(cfg=cfg, messages=messages)
    data = _extract_json_object(resp) or {}
    chosen = str(data.get("data_root", "")).strip()
    reason = str(data.get("reason", "")).strip() or None

    if chosen in allowed:
        return QuantMrmRootDecision(data_root=chosen, reason=reason, raw_response=resp)

    fb = allowed[0]
    return QuantMrmRootDecision(
        data_root=fb,
        reason=reason or "LLM 未返回合法候选，已回退为首个目录",
        raw_response=resp,
    )
