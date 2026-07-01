"""由中文 PK/ISR 批输出模板生成英文版 xlsx。"""

from __future__ import annotations

from pathlib import Path

from ms_agent.quant.quant_batch_template import (
    ISR_BUNDLE_OUTPUT_TEMPLATE_EN,
    ISR_BUNDLE_OUTPUT_TEMPLATE_ZH,
    PK_BUNDLE_OUTPUT_TEMPLATE_EN,
    PK_BUNDLE_OUTPUT_TEMPLATE_ZH,
    build_english_isr_batch_template,
    build_english_pk_batch_template,
)


def main() -> None:
    pkg = Path(__file__).resolve().parent
    pk_zh = pkg / PK_BUNDLE_OUTPUT_TEMPLATE_ZH
    pk_en = pkg / PK_BUNDLE_OUTPUT_TEMPLATE_EN
    isr_zh = pkg / ISR_BUNDLE_OUTPUT_TEMPLATE_ZH
    isr_en = pkg / ISR_BUNDLE_OUTPUT_TEMPLATE_EN
    if not pk_zh.is_file():
        raise SystemExit(f"Chinese PK template not found: {pk_zh}")
    if not isr_zh.is_file():
        raise SystemExit(f"Chinese ISR template not found: {isr_zh}")
    build_english_pk_batch_template(pk_zh, pk_en)
    build_english_isr_batch_template(isr_zh, isr_en)
    print(f"Wrote {pk_en}")
    print(f"Wrote {isr_en}")


if __name__ == "__main__":
    main()
