from __future__ import annotations

import os
import re
import warnings
from functools import lru_cache
from typing import Iterable, Optional

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

CJK_SANS_STACK = [
    "Source Han Sans SC",
    "Source Han Sans CN",
    "Source Han Sans TC",
    "IBM Plex Sans SC",
    "HarmonyOS Sans SC",
    "Noto Sans CJK SC",
    "Noto Sans CJK TC",
    "Noto Sans CJK HK",
    "Noto Serif CJK SC",
    "Noto Serif CJK TC",
    "PingFang SC",
    "Microsoft YaHei",
    "SimHei",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "AR PL UMing CN",
    "AR PL UMing TW",
    "AR PL UKai CN",
]

LATIN_SANS_STACK = ["DejaVu Sans", "Arial", "Liberation Sans"]

# 仅匹配真正带 CJK/中文能力的字体名；避免误选裸 "Noto Sans"
_CJK_FONT_HINT = re.compile(
    r"(?:"
    r"cjk|"
    r"source han|"
    r"ibm plex sans sc|"
    r"harmonyos|"
    r"yahei|"
    r"simhei|"
    r"pingfang|"
    r"wenquanyi|"
    r"uming|"
    r"ukai|"
    r"heiti|"
    r"songti|"
    r"kaiti|"
    r"noto serif cjk|"
    r"noto sans cjk"
    r")",
    re.I,
)

_LATIN_ONLY_FONT = re.compile(
    r"^(?:dejavu sans|arial|liberation sans|noto sans(?: display| mono)?)$",
    re.I,
)


def has_cjk(text: object) -> bool:
    return bool(_CJK_RE.search(str(text or "")))


def texts_need_cjk_font(*texts: object) -> bool:
    return any(has_cjk(t) for t in texts)


def is_cjk_capable_font_name(name: str) -> bool:
    n = str(name or "").strip()
    if not n or _LATIN_ONLY_FONT.match(n):
        return False
    return bool(_CJK_FONT_HINT.search(n))


@lru_cache(maxsize=1)
def _installed_font_names() -> frozenset[str]:
    from matplotlib import font_manager

    names: set[str] = set()
    for entry in font_manager.fontManager.ttflist:
        name = str(getattr(entry, "name", "") or "").strip()
        if name:
            names.add(name)
    return frozenset(names)


@lru_cache(maxsize=1)
def _discover_installed_cjk_fonts() -> tuple[str, ...]:
    """从本机已注册字体中扫描 CJK 能力字体（用户 fc-list 里的 Noto Serif CJK SC 等）。"""
    hits: list[str] = []
    for name in sorted(_installed_font_names()):
        if is_cjk_capable_font_name(name):
            hits.append(name)
    # 优先 Sans/Serif CJK，其次 UMing/UKai
    def _rank(n: str) -> tuple[int, str]:
        low = n.casefold()
        if "sans cjk" in low:
            return (0, n)
        if "serif cjk" in low:
            return (1, n)
        if "uming" in low or "ukai" in low or "wenquanyi" in low:
            return (2, n)
        return (3, n)

    hits.sort(key=_rank)
    return tuple(hits)


def _match_installed_font(requested: str, installed: frozenset[str]) -> Optional[str]:
    """精确匹配优先；模糊匹配要求候选名也具备 CJK 能力且包含 requested 的关键 token。"""
    name = str(requested or "").strip()
    if not name:
        return None
    if name in installed:
        return name
    req_low = name.casefold()
    req_tokens = [t for t in re.split(r"[\s/]+", req_low) if len(t) >= 2]
    best: Optional[str] = None
    best_score = -1
    for cand in installed:
        cl = cand.casefold()
        if not is_cjk_capable_font_name(cand):
            continue
        if req_low == cl:
            return cand
        if req_low in cl or cl in req_low:
            score = len(cl)
        else:
            matched = sum(1 for t in req_tokens if t in cl)
            if matched < max(2, len(req_tokens) - 1):
                continue
            score = matched * 10 + len(cl)
        if score > best_score:
            best_score = score
            best = cand
    return best


def _resolve_available_fonts(requested: Iterable[str], *, need_cjk: bool) -> list[str]:
    installed = _installed_font_names()
    out: list[str] = []
    seen: set[str] = set()
    for raw in requested:
        if need_cjk:
            hit = _match_installed_font(str(raw or ""), installed)
            if hit and hit not in seen:
                out.append(hit)
                seen.add(hit)
            continue
        name = str(raw or "").strip()
        if name and name in installed and name not in seen:
            out.append(name)
            seen.add(name)
    if need_cjk:
        cjk_only = [f for f in out if is_cjk_capable_font_name(f)]
        latin = [f for f in out if f not in cjk_only]
        return cjk_only + latin
    return out


def build_sans_serif_stack(
    *,
    output_language: Optional[str] = None,
    texts: Optional[Iterable[object]] = None,
) -> list[str]:
    """
    英文报告 + 中文待测物名等混合文本时仍须 CJK 字体；仅纯英文且无 CJK 字符时用 Latin 栈。
    """
    from ms_agent.utils.i18n import normalize_lang

    lang = normalize_lang(output_language)
    need_cjk = lang != "en" or texts_need_cjk_font(*(texts or ()))
    env_font = os.environ.get("MS_AGENT_MPL_CJK_FONT", "").strip()
    if need_cjk:
        stack: list[str] = []
        if env_font:
            stack.append(env_font)
        stack.extend(CJK_SANS_STACK)
        for f in _discover_installed_cjk_fonts():
            if f not in stack:
                stack.append(f)
        stack.extend(LATIN_SANS_STACK)
    else:
        stack = list(LATIN_SANS_STACK)
    resolved = _resolve_available_fonts(stack, need_cjk=need_cjk)
    if need_cjk:
        cjk_resolved = [f for f in resolved if is_cjk_capable_font_name(f)]
        if not cjk_resolved:
            warnings.warn(
                "No CJK matplotlib font found; Chinese labels may render as boxes. "
                "Install fonts-noto-cjk (Linux) or set MS_AGENT_MPL_CJK_FONT='Noto Serif CJK SC'.",
                UserWarning,
                stacklevel=3,
            )
            return resolved or list(LATIN_SANS_STACK)
        return cjk_resolved + [f for f in resolved if f not in cjk_resolved]
    return resolved or list(LATIN_SANS_STACK)


def mpl_font_rc(
    *,
    output_language: Optional[str] = None,
    texts: Optional[Iterable[object]] = None,
    extra: Optional[dict] = None,
) -> dict:
    rc = {
        "font.family": "sans-serif",
        "font.sans-serif": build_sans_serif_stack(
            output_language=output_language,
            texts=texts,
        ),
        "axes.unicode_minus": False,
    }
    if extra:
        rc.update(extra)
    return rc
