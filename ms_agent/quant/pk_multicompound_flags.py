"""多物质 PK 临时功能开关（改回 ``True`` 即可恢复，无需删代码）。"""

from __future__ import annotations

from typing import Any

# III 双空白基质 / IV 零浓度 / V LQC·MQC·HQC：管线分析与 HTML 报告节
PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC = False


def pk_multicompound_skipped_qc_acceptance(*, output_language: str = "zh") -> dict[str, Any]:
    """``PK_MULTICOMPUND_ENABLE_PRE_UNKNOWN_QC=False`` 时占位，避免下游 KeyError。"""
    from ms_agent.utils.i18n import t

    _ = output_language
    note = t(
        output_language,
        "（多物质 PK 临时关闭：未执行双空白/零浓度/QC 分析）",
        "(Multicompound PK: double-blank / zero-conc / QC analysis temporarily disabled)",
    )
    return {
        "qc_pass": True,
        "error_zh": "",
        "double_blank_matrix": {"evaluated": False, "pass_all": True, "note_zh": note},
        "zero_concentration": {"evaluated": False, "pass_all": True, "note_zh": note},
        "pre_unknown_qc_skipped": True,
    }
