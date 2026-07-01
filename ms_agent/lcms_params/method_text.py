"""Detect and extract LC-MS method description text from user prompts."""

from __future__ import annotations

import re
from typing import Optional

_METHOD_MARKERS = (
    r"液相色谱条件",
    r"质谱条件",
    r"洗脱程序",
    r"梯度",
    r"流动相",
    r"柱温",
    r"流速",
    r"进样量",
    r"m/z",
    r"母离子",
    r"子离子",
    r"MRM",
    r"多反应监测",
    r"离子源",
    r"电喷雾",
    r"\bESI\b",
    r"正离子",
    r"负离子",
    r"内标",
    r"待测物",
    r"gradient",
    r"mobile\s+phase",
    r"column\s+temp",
    r"flow\s+rate",
)

_TASK_ONLY_PATTERNS = (
    r"^(做|请|根据|按|设置|配置|生成|运行|执行).{0,24}(液质|仪器|dam|dem|lcms|方法参数)",
    r"^lcms[_\s-]?params?\b",
)


def looks_like_method_description(text: str) -> bool:
    body = str(text or "").strip()
    if len(body) < 20:
        return False
    hits = sum(1 for pattern in _METHOD_MARKERS if re.search(pattern, body, flags=re.I))
    return hits >= 2


def extract_lcms_method_text_from_prompt(prompt: str) -> Optional[str]:
    """
    Return embedded LC-MS method prose from a user plan/demand.

    Returns None when the prompt only requests the task without concrete conditions.
    """
    text = str(prompt or "").strip()
    if not text:
        return None

    lines = text.splitlines()
    body_lines: list[str] = []
    started = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if started:
                body_lines.append("")
            continue
        if not started and any(re.search(pattern, stripped, flags=re.I) for pattern in _TASK_ONLY_PATTERNS):
            if not looks_like_method_description(stripped):
                continue
        started = True
        body_lines.append(line)

    body = "\n".join(body_lines).strip() or text
    if not looks_like_method_description(body):
        return None
    return body


def resolve_lcms_method_text(
    *,
    plan_method_text: str = "",
    user_prompt: str = "",
) -> Optional[str]:
    explicit = str(plan_method_text or "").strip()
    if explicit:
        return explicit
    return extract_lcms_method_text_from_prompt(user_prompt)
