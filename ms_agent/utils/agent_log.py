"""Agent 终端输出：统一前缀、级别符号与逐行打印。"""

from __future__ import annotations

import os
import re
import sys
from typing import Callable, Iterable, List, Optional

LogFn = Callable[[str], None]

AGENT_LOG_TAG = "DeepMS"

_LEVEL_MARK = {
    "step": "-",
    "info": "-",
    "ok": "-",
    "warn": "!",
    "err": "X",
}


def infer_agent_log_level(message: str) -> str:
    s = str(message or "").strip().lower()
    if not s:
        return "info"
    if any(k in s for k in ("失败", "错误", "error", "failed", "not found", "不存在", "missing", "mismatch", "不一致")):
        return "err"
    if any(
        k in s
        for k in (
            "未通过",
            "跳过",
            "warning",
            "未完全成功",
            "已忽略",
            "ignored",
            "无效",
            "越界",
            "无法解析",
            "cannot parse",
        )
    ):
        return "warn"
    if any(
        k in s
        for k in (
            "已写入",
            "written",
            "已完成",
            "completed",
            "html 报告",
            "html report",
            "通过",
            "summary json",
            "摘要 json",
        )
    ):
        return "ok"
    if any(k in s for k in ("调用", "开始", "start", "管线", "pipeline", "提取", "extraction", "xcms", "批次", "batch")):
        return "step"
    return "info"


def _strip_leading_bullet(msg: str) -> str:
    s = str(msg or "").strip()
    while s.startswith("•"):
        s = s[1:].strip()
    return s


def format_agent_line(message: str, *, tag: str = AGENT_LOG_TAG, level: Optional[str] = None) -> str:
    msg = _strip_leading_bullet(message)
    if not msg:
        return ""
    lvl = level or infer_agent_log_level(msg)
    mark = _LEVEL_MARK.get(lvl, "·")
    tag_part = str(tag or AGENT_LOG_TAG).strip() or AGENT_LOG_TAG
    if lvl in {"step", "info", "ok"}:
        return f"[{tag_part}] - {msg}"
    return f"[{tag_part}] {mark} {msg}"


def emit_agent_line(
    message: str,
    *,
    tag: str = AGENT_LOG_TAG,
    level: Optional[str] = None,
    log_fn: LogFn = print,
) -> None:
    line = format_agent_line(message, tag=tag, level=level)
    if line:
        log_fn(line, flush=True)


def emit_agent_text(
    message: str,
    *,
    tag: str = AGENT_LOG_TAG,
    level: Optional[str] = None,
    log_fn: LogFn = print,
) -> None:
    for line in str(message or "").splitlines():
        part = line.strip()
        if part:
            emit_agent_line(part, tag=tag, level=level, log_fn=log_fn)


def emit_agent_err(message: str, *, tag: str = AGENT_LOG_TAG) -> None:
    emit_agent_line(message, tag=tag, level="err", log_fn=lambda s: print(s, file=sys.stderr, flush=True))


def agent_run_lang() -> str:
    from ms_agent.utils.i18n import normalize_lang, resolve_cli_language

    return normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE") or resolve_cli_language())


def emit_agent_i18n(
    zh: str,
    en: str,
    *,
    tag: str = AGENT_LOG_TAG,
    level: Optional[str] = None,
    log_fn: LogFn = print,
) -> None:
    from ms_agent.utils.i18n import t

    emit_agent_line(t(agent_run_lang(), zh, en), tag=tag, level=level, log_fn=log_fn)


def emit_agent_section(title: str, *, tag: str = AGENT_LOG_TAG, log_fn: LogFn = print) -> None:
    t = str(title or "").strip()
    if not t:
        return
    tag_part = str(tag or AGENT_LOG_TAG).strip() or AGENT_LOG_TAG
    log_fn(f"[{tag_part}] --- {t} ---", flush=True)


_COMPACT_DROP_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"methodology\(plan_analyze\):\s*将按上样方案提取",
        r"methodology\(plan_analyze\):\s*will extract",
        r"methodology\(plan_analyze\):\s*已读取方法学",
        r"methodology\(plan_analyze\):\s*read methodology",
        r"methodology\(plan_analyze\):\s*\w+\s*提取完成",
        r"methodology\(plan_analyze\):\s*\w+\s*extraction done",
        r"methodology\(plan_analyze\):\s*.*already exists",
        r"methodology\(plan_analyze\):\s*已完成.*R 提取",
        r"methodology\(plan_analyze\):\s*completed R extraction",
        r"methodology\(plan_analyze\):\s*已生成方法学报告",
        r"methodology\(plan_analyze\):\s*methodology report generated",
        r"methodology\(plan_analyze\):\s*已生成方法学精简报告",
        r"methodology\(plan_analyze\):\s*compact methodology report generated",
        r"methodology\(plan_analyze\):\s*已生成存证",
        r"methodology\(plan_analyze\):\s*evidence image PDF generated",
        r"峰表\s",
        r"peak table\s",
        r"进样方案\s.+\|\s",
        r":\s*scheme\s.+\|",
        r"^[^:]+:\s*进样方案\s",
        r"已写入[：:]",
        r"Written:",
        r"结果表已写入",
        r"Result table written",
        r"逐针浓度表",
        r"Per-injection concentration",
        r"药时曲线",
        r"Concentration.?time curve",
        r"XCMS 提峰，输出",
        r"XCMS peak picking:",
        r"XCMS 提峰结果已就绪",
        r"XCMS peak-picking outputs already complete",
        r"Multicompound PK:\s*study=",
        r"多物质 PK：study=",
        r"Multicompound methodology:\s*study=",
        r"多待测物方法学：study=",
        r"methodology\(plan_analyze\):\s*\w+\s*已存在",
    )
)

_COMPACT_KEEP_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"HTML 报告",
        r"HTML report",
        r"标曲 HTML",
        r"Calibration HTML report",
        r"已生成.*报告",
        r"generated.*report",
        r"已生成.*文件",
        r"generated.*file",
        r"已生成.*进样",
        r"generated.*sequence",
        r"已生成.*方法",
        r"generated.*method",
        r"输出文件",
        r"output file",
        r"输出路径",
        r"output path",
        r"合并",
        r"combined",
        r"summary json",
        r"摘要 json",
        r"输出目录",
        r"output dir",
        r"预质控",
        r"pre.?qc",
        r"pre_qc",
        r"未完全成功",
        r"did not fully succeed",
    )
)


def _compact_should_keep(message: str) -> bool:
    s = str(message or "").strip()
    if not s:
        return False
    lvl = infer_agent_log_level(s)
    if lvl in {"err", "warn"}:
        return True
    sl = s.lower()
    if any(p.search(sl) for p in _COMPACT_KEEP_RES):
        return True
    if any(p.search(sl) for p in _COMPACT_DROP_RES):
        return False
    if lvl in {"step", "info", "ok"}:
        return False
    return True


def compact_pipeline_notes(notes: Iterable[str]) -> List[str]:
    """过滤管线中间步骤日志，保留摘要、交付物路径与告警/错误。"""
    out: List[str] = []
    for raw in notes or []:
        text = str(raw or "").strip()
        if not text:
            continue
        for line in text.splitlines():
            part = line.strip()
            if not part:
                continue
            segments = [s.strip() for s in part.split(" | ") if s.strip()]
            for seg in segments or [part]:
                if _compact_should_keep(seg):
                    out.append(seg)
    return out


def emit_agent_notes(
    notes: Iterable[str],
    *,
    tag: str = AGENT_LOG_TAG,
    log_fn: LogFn = print,
    compact: bool = False,
) -> None:
    items = compact_pipeline_notes(notes) if compact else notes
    for raw in items or []:
        text = str(raw or "").strip()
        if not text:
            continue
        for line in text.splitlines():
            part = line.strip()
            if not part:
                continue
            segments = [s.strip() for s in part.split(" | ") if s.strip()]
            for seg in segments or [part]:
                emit_agent_line(seg, tag=tag, log_fn=log_fn)