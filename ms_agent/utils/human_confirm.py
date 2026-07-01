"""LLM 计划不确定时，在终端征求用户是否继续执行。"""

from __future__ import annotations

import os
import sys
from typing import Optional

from ms_agent.llm.planner import PlanDecision
from ms_agent.utils.i18n import normalize_lang, t


def human_confirm_enabled() -> bool:
    """是否启用人工确认（默认开启；``MS_AGENT_SKIP_HUMAN_CONFIRM=1`` 跳过）。"""
    flag = os.environ.get("MS_AGENT_SKIP_HUMAN_CONFIRM", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return False
    return True


def _stdin_is_interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except Exception:
        return False


def _normalize_yes_no(text: str, *, lang: str) -> Optional[bool]:
    s = str(text or "").strip().lower()
    if not s:
        return False
    yes = {"y", "yes", "是", "好", "继续", "ok", "确定", "確認", "确认"}
    no = {"n", "no", "否", "不", "停止", "取消", "quit", "exit", "q"}
    if s in yes:
        return True
    if s in no:
        return False
    if normalize_lang(lang) == "zh" and s in {"继续执行", "往下", "执行"}:
        return True
    return None


def format_plan_uncertainty_banner(decision: PlanDecision, lang: Optional[str] = None) -> str:
    """终端展示：不确定原因 + 当前决策摘要。"""
    L = normalize_lang(lang)
    analysis = str(getattr(decision, "analysis", "") or "qc_only").strip()
    mtd = str(getattr(decision, "methodology_task", "") or "").strip()
    note = str(getattr(decision, "decision_uncertainty_note", "") or "").strip()
    reason = str(getattr(decision, "reason", "") or "").strip()
    detail = note or reason or t(L, "（未说明）", "(not specified)")

    lines = [
        t(L, "⚠ LLM 对本次分析路由把握不足，建议人工确认后再继续。", "⚠ LLM is uncertain about this routing; please confirm before continuing."),
        t(L, f"  • 拟定 analysis：{analysis}", f"  • Proposed analysis: {analysis}"),
    ]
    if mtd:
        lines.append(t(L, f"  • methodology_task：{mtd}", f"  • methodology_task: {mtd}"))
    lines.append(t(L, f"  • 不确定说明：{detail}", f"  • Uncertainty: {detail}"))
    return "\n".join(lines)


def confirm_plan_decision_if_needed(
    decision: PlanDecision,
    *,
    lang: Optional[str] = None,
) -> None:
    """
    若 ``decision.decision_uncertain`` 为 True，在终端询问是否继续。
    用户拒绝则 ``SystemExit(0)``；跳过确认或未交互终端则直接继续。
    """
    if not bool(getattr(decision, "decision_uncertain", False)):
        return
    if not human_confirm_enabled():
        return
    if not _stdin_is_interactive():
        return

    L = normalize_lang(lang)
    print(format_plan_uncertainty_banner(decision, L), flush=True)
    prompt = t(
        L,
        "是否按上述计划继续执行？[y/N]：",
        "Continue with this plan? [y/N]: ",
    )
    while True:
        try:
            answer = input(prompt)
        except EOFError:
            raise SystemExit(
                t(L, "未收到确认输入，已中止。", "No confirmation input; aborted.")
            ) from None
        choice = _normalize_yes_no(answer, lang=L)
        if choice is True:
            print(t(L, "已确认，继续执行。", "Confirmed; continuing."), flush=True)
            return
        if choice is False:
            raise SystemExit(
                t(L, "用户取消，已中止执行。", "Cancelled by user; aborted.")
            )
        print(
            t(L, "请输入 y（继续）或 n（取消）。", "Enter y (continue) or n (cancel)."),
            flush=True,
        )
