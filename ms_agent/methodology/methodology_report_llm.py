"""方法学 HTML 第八节：在报告渲染之外调用 LLM（与主程序 `generate_ai_summary` 同源 RunConfig.llm → LLMConfig → chat_completion）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ms_agent.config import LLMParams, RunConfig
from ms_agent.llm.client import LLMConfig, normalize_llm_base_url
from ms_agent.methodology.methodology_report import generate_methodology_llm_evaluation


def _load_run_config_for_standalone_llm() -> RunConfig:
    """独立调用（未传入 run 的 cfg）时：读 MS_AGENT_RUN_CONFIG，否则默认 RunConfig。"""
    path = os.getenv("MS_AGENT_RUN_CONFIG", "").strip()
    try:
        return RunConfig.load(Path(path) if path else None)
    except Exception:
        return RunConfig()


def _apply_methodology_llm_env_overrides(base_cfg: LLMConfig, lp: LLMParams) -> LLMConfig:
    """在已与主流程一致的 base_cfg 上，叠方法学专用环境变量。"""
    model = os.getenv("MS_AGENT_METHODOLOGY_LLM_MODEL", "").strip() or base_cfg.model
    # 方法学综合评价篇幅长（多模块 + 改进建议 + 核查清单），默认至少 4096，避免句中截断
    try:
        default_mt = max(int(lp.max_tokens), 4096)
        max_tok = int(os.getenv("MS_AGENT_METHODOLOGY_LLM_MAX_TOKENS", str(default_mt)))
    except ValueError:
        max_tok = max(int(lp.max_tokens), 4096)
    max_tok = max(1200, min(max_tok, 16384))

    try:
        temp = float(os.getenv("MS_AGENT_METHODOLOGY_LLM_TEMPERATURE", str(base_cfg.temperature)))
    except ValueError:
        temp = float(base_cfg.temperature)

    try:
        timeout = int(os.getenv("MS_AGENT_METHODOLOGY_LLM_TIMEOUT_SEC", str(base_cfg.timeout_sec)))
    except ValueError:
        timeout = int(base_cfg.timeout_sec)
    timeout = max(30, min(timeout, 600))

    api_env = os.getenv("MS_AGENT_METHODOLOGY_LLM_API_KEY_ENV", "").strip() or base_cfg.api_key_env

    return LLMConfig(
        enabled=True,
        base_url=normalize_llm_base_url(base_cfg.base_url),
        model=model,
        api_key_env=api_env,
        timeout_sec=timeout,
        max_tokens=max_tok,
        temperature=temp,
    )


def methodology_llm_config_from_run(
    cfg: RunConfig,
    *,
    llm_base_url: Optional[str] = None,
    llm_model: Optional[str] = None,
    llm_api_key_env: Optional[str] = None,
) -> LLMConfig:
    """
    与 `cli.run` 里 `generate_ai_summary` 一致：`str(llm_base_url or cfg.llm.base_url)` 等，
    不读取 `OPENAI_BASE_URL`（主流程也不读）。再叠 `MS_AGENT_METHODOLOGY_LLM_*`。
    """
    lp = cfg.llm
    base_raw = str(llm_base_url or lp.base_url)
    base_cfg = LLMConfig(
        enabled=True,
        base_url=base_raw,
        model=str(llm_model or lp.model),
        api_key_env=str(llm_api_key_env or lp.api_key_env),
        timeout_sec=int(lp.timeout_sec),
        max_tokens=int(lp.max_tokens),
        temperature=float(lp.temperature),
    )
    return _apply_methodology_llm_env_overrides(base_cfg, lp)


def methodology_llm_config_for_report() -> LLMConfig:
    """
    独立脚本/未传入 `run_cfg` 时使用：读 `MS_AGENT_RUN_CONFIG`（或默认 RunConfig）。

    Base URL 优先级：`MS_AGENT_LLM_BASE_URL` → YAML/默认 `llm.base_url` → `OPENAI_BASE_URL`。
    后者置于 YAML 之后，避免环境中残留的 `OPENAI_BASE_URL` 覆盖你在 YAML 里配置的网关
    （主流程 `run` 仅用 `--config` 与 `--llm-base-url`，不读 `OPENAI_BASE_URL`）。
    """
    rc = _load_run_config_for_standalone_llm()
    lp = rc.llm
    base_raw = (
        os.getenv("MS_AGENT_LLM_BASE_URL", "").strip()
        or (lp.base_url or "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
    )
    base_cfg = LLMConfig(
        enabled=True,
        base_url=base_raw,
        model=lp.model,
        api_key_env=lp.api_key_env,
        timeout_sec=int(lp.timeout_sec),
        max_tokens=int(lp.max_tokens),
        temperature=float(lp.temperature),
    )
    return _apply_methodology_llm_env_overrides(base_cfg, lp)


def evaluate_methodology_report_llm(
    *,
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    llm: Optional[LLMConfig] = None,
    output_language: str = "zh",
) -> Tuple[Optional[str], Optional[str]]:
    """
    在 `render_methodology_report_html` 之前调用。无 API Key 或 `llm.enabled=False` 时返回 (None, None)，不抛错。
    成功返回 (正文, None)；失败返回 (None, 错误说明)。
    """
    cfg = llm if llm is not None else methodology_llm_config_for_report()
    if not cfg.enabled:
        return None, None
    key = os.getenv(cfg.api_key_env, "").strip() or os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        return None, None
    return generate_methodology_llm_evaluation(
        batches=batches,
        interbatch_qc=interbatch_qc,
        llm=cfg,
        output_language=output_language,
    )
