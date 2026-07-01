"""由中文 PK 进样参数表生成英文 ``PK_analysis_input_template.xlsx``（保留表格样式）。"""

from __future__ import annotations

from pathlib import Path

from ms_agent.paths import dir_quant_pk_plan_dir
from ms_agent.quant.pk_input_template import (
    PK_INPUT_TEMPLATE_EN,
    PK_INPUT_TEMPLATE_ZH,
    build_english_pk_scheme_input_template,
)


def main() -> None:
    scheme_dir = dir_quant_pk_plan_dir()
    zh = scheme_dir / PK_INPUT_TEMPLATE_ZH
    en = scheme_dir / PK_INPUT_TEMPLATE_EN
    if not zh.is_file():
        raise SystemExit(f"Chinese PK scheme input template not found: {zh}")
    out = build_english_pk_scheme_input_template(zh, en)
    print(f"Wrote English PK scheme input template: {out}")


if __name__ == "__main__":
    main()
