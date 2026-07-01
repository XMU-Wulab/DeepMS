"""由中文 ISR 分析输入模板生成英文版（保留表格样式）。"""

from __future__ import annotations

from pathlib import Path

from ms_agent.paths import dir_quant_isr_batch_in, dir_quant_isr_plan_dir
from ms_agent.quant.isr_input_template import (
    ISR_INPUT_TEMPLATE_EN,
    ISR_INPUT_TEMPLATE_ZH,
    build_english_isr_methodology_input_template,
    build_english_isr_scheme_input_template,
)


def main() -> None:
    data_dir = dir_quant_isr_batch_in()
    scheme_dir = dir_quant_isr_plan_dir()

    data_zh = data_dir / ISR_INPUT_TEMPLATE_ZH
    data_en = data_dir / ISR_INPUT_TEMPLATE_EN
    if not data_zh.is_file():
        raise SystemExit(f"Chinese ISR methodology input template not found: {data_zh}")
    build_english_isr_methodology_input_template(data_zh, data_en)
    print(f"Wrote {data_en}")

    scheme_zh = scheme_dir / ISR_INPUT_TEMPLATE_ZH
    scheme_en = scheme_dir / ISR_INPUT_TEMPLATE_EN
    if scheme_zh.is_file():
        build_english_isr_scheme_input_template(scheme_zh, scheme_en)
        print(f"Wrote {scheme_en}")


if __name__ == "__main__":
    main()
