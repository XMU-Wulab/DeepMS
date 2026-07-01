"""方法学验证：目录约定、脚本探测与报告备注（与「methodology_data」「quant_data」衔接）。"""

from ms_agent.methodology.context import methodology_brief_text
from ms_agent.methodology.methodology_plan_analyze_runner import run_methodology_plan_analyze_pipeline
from ms_agent.methodology.methodology_scheme import (
    discover_batch_sheet_names,
    discover_methodology_batch_jobs,
)
from ms_agent.methodology.methodology_report import (
    build_methodology_report_batches,
    generate_methodology_llm_evaluation,
    render_methodology_report_html,
)
from ms_agent.methodology.methodology_report_llm import (
    evaluate_methodology_report_llm,
    methodology_llm_config_for_report,
    methodology_llm_config_from_run,
)
from ms_agent.methodology.plan_batch_runner import (
    resolve_methodology_plan_workdir,
    run_methodology_plan_generate,
)

__all__ = [
    "methodology_brief_text",
    "resolve_methodology_plan_workdir",
    "run_methodology_plan_generate",
    "run_methodology_plan_analyze_pipeline",
    "discover_batch_sheet_names",
    "discover_methodology_batch_jobs",
    "build_methodology_report_batches",
    "generate_methodology_llm_evaluation",
    "evaluate_methodology_report_llm",
    "methodology_llm_config_for_report",
    "methodology_llm_config_from_run",
    "render_methodology_report_html",
]
