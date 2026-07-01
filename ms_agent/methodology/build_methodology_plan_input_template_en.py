"""由中文 ``方法学分析输入模板.xlsx`` 生成英文 ``methodology_analysis_input_template.xlsx``。"""

from __future__ import annotations

from pathlib import Path

from ms_agent.methodology.methodology_plan_input_template import (
    METHODOLOGY_PLAN_INPUT_TEMPLATE_EN,
    METHODOLOGY_PLAN_INPUT_TEMPLATE_ZH,
    build_english_methodology_plan_input_from_zh,
)
from ms_agent.paths import dir_methodology_plan_dir


def main() -> None:
    scheme_dir = dir_methodology_plan_dir()
    zh = scheme_dir / METHODOLOGY_PLAN_INPUT_TEMPLATE_ZH
    en = scheme_dir / METHODOLOGY_PLAN_INPUT_TEMPLATE_EN
    if not zh.is_file():
        raise SystemExit(f"Chinese methodology plan input template not found: {zh}")
    out = build_english_methodology_plan_input_from_zh(zh, en)
    print(f"Wrote English methodology plan input template: {out}")


if __name__ == "__main__":
    main()
