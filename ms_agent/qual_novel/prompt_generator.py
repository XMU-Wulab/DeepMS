"""Call 1: refine domain expert prompt from user demand + template."""

from __future__ import annotations

from typing import Optional

from ms_agent.llm.client import LLMConfig, LLMError, chat_completion
from ms_agent.qual_novel.prompt_templates import load_reference_prompt, resolve_domain


def generate_expert_prompt(
    *,
    user_prompt: str,
    input_xlsx_name: str,
    domain: str = "auto",
    schema: str = "simple",
    cfg: LLMConfig,
) -> tuple[str, str]:
    """
    Returns (expert_prompt_text, resolved_domain).
    """
    if not cfg.enabled:
        raise LLMError("LLM 未启用，无法生成专家注释 prompt")

    resolved = resolve_domain(domain, user_prompt=user_prompt, input_path=input_xlsx_name)
    base_template = load_reference_prompt(resolved)

    system = (
        "你是质谱注释工作流设计专家。任务：在保留参考模板六步推理框架与输出表格列的前提下，"
        "根据用户需求微调注释 prompt。可补充化合物类别、ppm 容差、原型化合物列表、样本类型说明等，"
        "但不要删除表格输出格式要求。直接输出最终 prompt 正文，不要 JSON，不要 markdown 代码块包裹。"
    )
    user = (
        f"用户需求：\n{user_prompt.strip() or '（未提供额外说明，按模板默认推理）'}\n\n"
        f"输入文件：{input_xlsx_name}\n"
        f"数据格式：{schema}\n"
        f"领域：{resolved}\n\n"
        f"参考模板：\n{base_template}\n\n"
        "请输出可直接用于第二批峰注释的完整专家 prompt（中文为主，保留英文列名）。"
    )
    llm_cfg = cfg
    if int(cfg.max_tokens) < 4096:
        from dataclasses import replace

        llm_cfg = replace(cfg, max_tokens=4096)

    text = chat_completion(
        cfg=llm_cfg,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        json_mode=False,
        disable_thinking=True,
    )
    prompt = str(text or "").strip()
    if not prompt:
        prompt = base_template
    if input_xlsx_name and input_xlsx_name not in prompt:
        prompt = f"输入文件：{input_xlsx_name}\n\n" + prompt
    return prompt, resolved
