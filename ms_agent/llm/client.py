from __future__ import annotations

import os
import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class LLMConfig:
    """
    LLM config for LangChain `ChatOpenAI` (OpenAI-compatible).

    Notes:
      - `base_url` can point to OpenAI, or your proxy / internal gateway.
      - This project uses LangChain as the only backend.
    """

    enabled: bool = False
    base_url: str = "https://api.openai.com"
    model: str = "gpt-4o-mini"
    api_key_env: str = "MS_AGENT_LLM_API_KEY"
    timeout_sec: int = 60
    max_tokens: int = 600
    temperature: float = 0.2


class LLMError(RuntimeError):
    pass


def _content_to_text(content) -> str:
    """
    将 LangChain 返回的 content 统一转为纯文本：
    - str: 原样
    - list/dict: 优先提取 text 字段；否则 JSON 序列化
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                if item.strip():
                    parts.append(item)
            elif isinstance(item, dict):
                t = item.get("text")
                if t is not None and str(t).strip():
                    parts.append(str(t))
        if parts:
            return "\n".join(parts)
        try:
            return json.dumps(content, ensure_ascii=False)
        except Exception:
            return str(content)
    if isinstance(content, dict):
        t = content.get("text")
        if t is not None:
            return str(t)
        try:
            return json.dumps(content, ensure_ascii=False)
        except Exception:
            return str(content)
    return str(content)


def normalize_llm_base_url(url: str) -> str:
    """
    规范化 OpenAI 兼容 API 的 base URL。
    官方域名若只写到主机名（无 /v1），补全为与 openai-python 默认一致的 ``.../v1``，
    避免部分环境下路径错误或非预期重定向。
    """
    u = (url or "").strip()
    if not u:
        return "https://api.openai.com/v1"
    u = u.rstrip("/")
    low = u.lower()
    if low in ("https://api.openai.com", "http://api.openai.com"):
        return f"{u}/v1"
    return u


def _resolve_api_key(primary_env: str) -> str:
    k = os.getenv(primary_env, "").strip()
    if k:
        return k
    return os.getenv("OPENAI_API_KEY", "").strip()


def _model_prefers_disable_thinking(model: str) -> bool:
    """Qwen3 / Qwen3.5 等 hybrid thinking 模型：plan 调度只需短 JSON，关闭 thinking 省 token。"""
    m = str(model or "").strip().lower()
    if not m:
        return False
    return bool(
        re.search(r"qwen3(?:\.|-|\d|$)", m)
        or "qwen-3" in m
        or "thinking" in m
    )



def _chat_completion_langchain(
    *,
    cfg: LLMConfig,
    messages: List[Dict[str, str]],
    json_mode: bool = False,
    disable_thinking: bool = False,
) -> str:
    if not cfg.enabled:
        raise LLMError("LLM 未启用（cfg.enabled=False）")

    api_key = _resolve_api_key(cfg.api_key_env)
    if not api_key:
        raise LLMError(
            f"未找到 API Key：请设置环境变量 {cfg.api_key_env} 或 OPENAI_API_KEY"
        )

    base_url = normalize_llm_base_url(cfg.base_url)

    try:
        from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
    except Exception as e:
        raise LLMError(
            "未安装 LangChain 依赖。请先安装 requirements.txt（或 pip install langchain-openai langchain-core）。"
        ) from e

    lc_msgs = []
    for m in messages:
        role = m.get("role")
        content = str(m.get("content", ""))
        if role == "system":
            lc_msgs.append(SystemMessage(content=content))
        elif role == "user":
            lc_msgs.append(HumanMessage(content=content))
        elif role == "assistant":
            lc_msgs.append(AIMessage(content=content))
        else:
            lc_msgs.append(HumanMessage(content=content))

    init_kwargs = dict(
        model=cfg.model,
        temperature=float(cfg.temperature),
        max_tokens=int(cfg.max_tokens),
        timeout=int(cfg.timeout_sec),
    )

    use_disable_thinking = disable_thinking or _model_prefers_disable_thinking(cfg.model)
    thinking_extra = {"enable_thinking": False} if use_disable_thinking else None

    llm = _make_chat_openai(
        init_kwargs=init_kwargs,
        api_key=api_key,
        base_url=base_url,
        extra_body=thinking_extra,
    )

    invoke_llm = llm
    if json_mode:
        for bind_kw in (
            {"response_format": {"type": "json_object"}},
            {"model_kwargs": {"response_format": {"type": "json_object"}}},
        ):
            try:
                invoke_llm = llm.bind(**bind_kw)
                break
            except Exception:
                invoke_llm = llm

    try:
        resp = _invoke_langchain_llm(invoke_llm, lc_msgs, thinking_extra)
        return _content_to_text(getattr(resp, "content", "")).strip()
    except Exception as e:
        ename = type(e).__name__
        emsg = str(e)
        low = emsg.lower()
        conn = (
            "Connection" in ename
            or "Connect" in ename
            or "connect" in low
            or "network" in low
            or "timed out" in low
            or "timeout" in low
            or "ssl" in low
            or "certificate" in low
        )
        length_hit = (
            "LengthFinishReasonError" in ename
            or "length limit" in low
            or ("reasoning_tokens" in low and "completion_tokens" in low)
        )
        hint = ""
        if length_hit:
            hint = (
                " 排查建议：推理模型（如 qwen3.x）会把 max_tokens 分给 thinking+正文；"
                "已尝试 enable_thinking=false；若仍失败请换 qwen-plus 或在 config 提高 llm.max_tokens（≤4096）。"
            )
        elif conn:
            hint = (
                " 排查建议：1) MS_AGENT_LLM_BASE_URL 或 OPENAI_BASE_URL 是否指向可访问的 OpenAI 兼容端点"
                "（官方一般为 https://api.openai.com/v1）；2) 本机能否访问该域名（代理/VPN/公司防火墙）；"
                "3) 可设置 HTTPS_PROXY；4) SSL 错误时检查系统证书或中间人代理。"
            )
        raise LLMError(f"{ename}: {emsg}.{hint}") from e


def _make_chat_openai(
    *,
    init_kwargs: dict,
    api_key: str,
    base_url: str,
    extra_body: Optional[dict] = None,
):
    from langchain_openai import ChatOpenAI

    type_errors: List[str] = []
    variants: List[dict] = []
    for key_name, base_name in (
        ("api_key", "base_url"),
        ("openai_api_key", "openai_api_base"),
    ):
        base = dict(init_kwargs)
        base[key_name] = api_key
        base[base_name] = base_url
        variants.append(base)
        if extra_body:
            variants.append({**base, "extra_body": extra_body})
            variants.append({**base, "model_kwargs": {"extra_body": extra_body}})

    for kw in variants:
        try:
            return ChatOpenAI(**kw)
        except TypeError as e:
            type_errors.append(str(e))
            continue
    raise LLMError(
        "LangChain ChatOpenAI 初始化失败（参数不兼容）。请升级 langchain-openai。\n"
        + "\n".join(type_errors[:4])
    )


def _invoke_langchain_llm(llm, lc_msgs, extra_body: Optional[dict]):
    if extra_body:
        for attempt in (
            lambda: llm.invoke(lc_msgs, extra_body=extra_body),
            lambda: llm.bind(extra_body=extra_body).invoke(lc_msgs),
            lambda: llm.invoke(lc_msgs),
        ):
            try:
                return attempt()
            except TypeError:
                continue
    return llm.invoke(lc_msgs)


def chat_completion(
    *,
    cfg: LLMConfig,
    messages: List[Dict[str, str]],
    json_mode: bool = False,
    disable_thinking: bool = False,
) -> str:
    """
    Call LLM via LangChain (the only backend).
    """
    return _chat_completion_langchain(
        cfg=cfg,
        messages=messages,
        json_mode=json_mode,
        disable_thinking=disable_thinking,
    )
