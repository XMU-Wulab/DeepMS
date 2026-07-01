"""
方法学 MRM 离子对：
- 仅从方法学结果分析输入模板 xlsx（或近似命名）读取四项 m/z。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Tuple, Optional

MrmQuartet = Tuple[float, float, float, float]

# 方法学结果分析输入模板与「PK分析输入模板」共用的参数行键（读示例值 / example_value）。
# PK 模板列为「参数符号」时行键为 Precursor_AC 等，优先放前。
MRM_PARAM_KEYS_ANALYTE_PRECURSOR = (
    "Precursor_AC",
    "Analyte_precursor_mz",
    "待测物母离子m/z",
    "待测物母离子",
)
MRM_PARAM_KEYS_ANALYTE_PRODUCT = (
    "Product_AC",
    "Analyte_product_mz",
    "待测物子离子m/z",
    "待测物子离子",
)
MRM_PARAM_KEYS_IS_PRECURSOR = (
    "Precursor_IS",
    "IS_precursor_mz",
    "内标物母离子m/z",
    "内标母离子m/z",
    "内标母离子",
)
MRM_PARAM_KEYS_IS_PRODUCT = (
    "Product_IS",
    "IS_product_mz",
    "内标物子离子m/z",
    "内标子离子m/z",
    "内标子离子",
)


def _positive_mz_from_symbol_map(by_symbol: Dict[str, Any], keys: Tuple[str, ...]) -> float:
    for k in keys:
        rec = by_symbol.get(k)
        if not isinstance(rec, dict):
            continue
        s = str(rec.get("example_value") or "").strip()
        if not s or s == "—":
            continue
        try:
            v = float(s)
        except ValueError:
            continue
        if math.isfinite(v) and v > 0:
            return v
    raise ValueError(f"模板中缺少或无法解析有效 m/z（已尝试键：{keys}）")


def mrm_quartet_from_methodology_input_by_symbol(by_symbol: Dict[str, Any]) -> MrmQuartet:
    """由输入模板的 ``by_symbol`` 解析四项正数 MRM。"""
    ap = _positive_mz_from_symbol_map(by_symbol, MRM_PARAM_KEYS_ANALYTE_PRECURSOR)
    arp = _positive_mz_from_symbol_map(by_symbol, MRM_PARAM_KEYS_ANALYTE_PRODUCT)
    isp = _positive_mz_from_symbol_map(by_symbol, MRM_PARAM_KEYS_IS_PRECURSOR)
    ispr = _positive_mz_from_symbol_map(by_symbol, MRM_PARAM_KEYS_IS_PRODUCT)
    return (ap, arp, isp, ispr)


def mrm_quartet_from_analyte_spec(analyte: Any) -> MrmQuartet:
    """由 ``AnalyteSpec`` 解析 MRM 四元组（多待测物方法学/PK 共用）。"""
    return (
        float(analyte.precursor_mz),
        float(analyte.product_mz),
        float(analyte.is_precursor_mz),
        float(analyte.is_product_mz),
    )


def _mrm_quartet_from_template_json(json_path: Path) -> MrmQuartet:
    """从 methodology_result_analysis_input_template.json 解析 MRM 四项。"""
    p = json_path.expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"结构化模板 JSON 不存在：{p.as_posix()}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise ValueError(f"结构化模板 JSON 读取失败：{type(e).__name__}: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("结构化模板 JSON 顶层不是对象。")
    by_symbol = data.get("by_symbol")
    if not isinstance(by_symbol, dict):
        raise ValueError("结构化模板 JSON 缺少 by_symbol 对象。")
    return mrm_quartet_from_methodology_input_by_symbol(by_symbol)


def resolve_mrm_quartet(*, work_dir: Path, output_language: Optional[str] = None) -> MrmQuartet:
    """
    仅解析方法学结果分析输入模板 xlsx（或近似命名）。
    """
    try:
        from ms_agent.methodology.methodology_input_template import (
            find_methodology_input_template_xlsx,
            read_methodology_input_template,
        )
        from ms_agent.paths import dir_methodology_result_analysis_in

        wd = Path(work_dir).expanduser().resolve()
        # 优先使用已结构化的模板 JSON（plan_analyze 阶段已产出），避免 xlsx 表头样式差异导致解析失败
        json_candidates_raw = [
            wd / "methodology_result_analysis_input_template.json",
            dir_methodology_result_analysis_in().resolve() / "methodology_result_analysis_input_template.json",
        ]
        seen_json: set[str] = set()
        for jp in json_candidates_raw:
            jk = jp.as_posix()
            if jk in seen_json:
                continue
            seen_json.add(jk)
            if not jp.is_file():
                continue
            try:
                return _mrm_quartet_from_template_json(jp)
            except ValueError:
                # JSON 存在但内容无效时，继续尝试 xlsx
                pass

        candidate_roots_raw = [
            # 优先项目标准输入目录：methodology_data/data/
            dir_methodology_result_analysis_in().resolve(),
            wd,
        ]
        candidate_roots: list[Path] = []
        seen: set[str] = set()
        for r in candidate_roots_raw:
            k = r.as_posix()
            if k in seen:
                continue
            seen.add(k)
            candidate_roots.append(r)
        for root in candidate_roots:
            tpl_xlsx = find_methodology_input_template_xlsx(
                root, output_language=output_language
            )
            if tpl_xlsx is None:
                continue
            tpl = read_methodology_input_template(tpl_xlsx)
            return mrm_quartet_from_methodology_input_by_symbol(tpl.by_symbol)
        raise ValueError(
            "未找到方法学结果分析输入模板 xlsx。"
            f"已尝试目录：{candidate_roots[0].as_posix()}，{candidate_roots[1].as_posix()}"
        )
    except (OSError, TypeError, ValueError) as e:
        raise ValueError(
            "方法学结果分析输入模板 xlsx 不可读或内容无效。"
            "当前仅允许该来源提供 MRM 四项，请检查模板文件。"
            f"详情：{type(e).__name__}: {e}"
        ) from e
