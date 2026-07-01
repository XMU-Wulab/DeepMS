from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

from ms_agent.llm.client import LLMConfig, chat_completion


ALLOWED_CATEGORIES = [
    "Carbohydrates",
    "Fatty acids",
    "Amino acids and Peptides",
    "Shikimates and Phenylpropanoids",
    "Polyketides",
    "Alkaloids",
    "Terpenoids",
]


@dataclass(frozen=True)
class CategoryDecision:
    category: Optional[str]  # one of ALLOWED_CATEGORIES
    mode: Optional[str]  # "POS" | "NEG" | "BOTH"（由大模型决策，用于决定分析正离子/负离子/两者都分析）
    topn: Optional[int]  # 展示该类别 Top N 的结果（用于后续 MS2 图展示），默认 5
    reason: Optional[str]
    raw_response: str


def _build_prompt(*, user_prompt: str) -> list[dict[str, str]]:
    system = (
        "你是质谱定性分析助手。你需要从用户描述中判断："
        "1) 想要分析的化合物类别（7类之一）"
        "2) 离子模式（正离子/负离子/两者都要）"
        "3) 该类别需要展示 Top N 的 化合物"
        "严格返回 JSON："
        '{"category": "'
        + "|".join(ALLOWED_CATEGORIES)
        + '" or null, "mode": "POS|NEG|BOTH" or null, "topn": 5, "reason": "简短理由"}。'
        "不允许添加任何额外文字。"
    )
    user = {
        "demand": user_prompt,
        "allowed_categories": ALLOWED_CATEGORIES,
        "rules": [
            "category 必须严格等于 allowed_categories 中的某一项，或为 null。",
            "mode 必须是 POS（正离子）、NEG（负离子）或 BOTH（两者都分析），或为 null（若用户未明确指定则返回 null）。",
            "topn 必须是整数（1-20），若用户未指定则返回 5。",
            "若用户同时提到多个类别，优先返回最核心/最明确的那个；若无法判定则返回 null。",
            "用户可能用中文描述类别（如“生物碱/萜类/多糖/脂肪酸/氨基酸和肽/莽草酸与苯丙烷/多酮”），请映射到对应英文类别。",
            "用户可能用中文描述模式（如“正离子/负离子/两种模式都做/全面分析”），请映射到 POS/NEG/BOTH。",
            "若用户明确要求“两种模式都做/全面分析/正负离子都要”，则 mode 必须返回 BOTH。",
        ],
    }
    return [{"role": "system", "content": system}, {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


def pick_category_with_llm(*, cfg: LLMConfig, user_prompt: str) -> CategoryDecision:
    prompt = _build_prompt(user_prompt=user_prompt)
    resp = chat_completion(cfg=cfg, messages=prompt)

    try:
        data = json.loads(resp)
    except Exception:
        return CategoryDecision(category=None, mode=None, topn=None, reason="LLM 返回非 JSON，已忽略", raw_response=resp)

    cat_raw = data.get("category", None)
    cat = None
    if cat_raw is not None:
        cat_s = str(cat_raw).strip()
        if cat_s in ALLOWED_CATEGORIES:
            cat = cat_s

    mode_raw = data.get("mode", None)
    mode = None
    if mode_raw is not None:
        mode_s = str(mode_raw).strip().upper()
        if mode_s in {"POS", "NEG", "BOTH"}:
            mode = mode_s

    # 统一字段为 topn；兼容旧字段 topn_ms2
    topn_raw = data.get("topn", None)
    if topn_raw is None:
        topn_raw = data.get("topn_ms2", None)
    topn = None
    if topn_raw is not None:
        try:
            v = int(topn_raw)
            if 1 <= v <= 20:
                topn = v
        except Exception:
            topn = None

    reason = str(data.get("reason", "")).strip() or None
    return CategoryDecision(category=cat, mode=mode, topn=topn, reason=reason, raw_response=resp)


