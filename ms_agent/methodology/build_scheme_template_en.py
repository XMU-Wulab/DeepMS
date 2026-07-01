"""由中文方法学批模板生成英文模板 ``methodology_analysis_output_batch_template.xlsx``。"""

from __future__ import annotations

from pathlib import Path

from ms_agent.methodology.scheme_locale import (
    METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_EN,
    METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH,
    build_english_methodology_template,
)


def main() -> None:
    pkg = Path(__file__).resolve().parent
    zh = pkg / METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH
    en = pkg / METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_EN
    if not zh.is_file():
        raise SystemExit(f"Chinese template not found: {zh}")
    out = build_english_methodology_template(zh, en)
    print(f"Wrote English methodology scheme template: {out}")


if __name__ == "__main__":
    main()
