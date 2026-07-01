from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape
from datetime import datetime

from ms_agent.utils.i18n import (
    build_agent_report_labels,
    build_qual_count_sections,
    normalize_lang,
)


@dataclass
class ReportArtifacts:
    report_html: Path


def _env(template_dir: Path) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.filters["strftime"] = lambda fmt: datetime.now().strftime(fmt)
    return env


def render_report(
    out_dir: str | Path,
    project_title: str,
    mrm_matrix: Optional[pd.DataFrame] = None,
    untargeted_matrix: Optional[pd.DataFrame] = None,
    quant_qc: Optional[pd.DataFrame] = None,
    quant_diff: Optional[pd.DataFrame] = None,
    qual_summary: Optional[pd.DataFrame] = None,
    qual_top_hits: Optional[pd.DataFrame] = None,
    qual_counts: Optional[Dict[str, Any]] = None,
    qual_all: Optional[pd.DataFrame] = None,
    qual_nomatch: Optional[pd.DataFrame] = None,
    extra_figures: Optional[Dict[str, str]] = None,
    ai_summary: Optional[str] = None,
    notes: Optional[list[str]] = None,
    output_language: Optional[str] = "zh",
) -> ReportArtifacts:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    lang = normalize_lang(output_language)
    labels = build_agent_report_labels(lang)
    qual_count_sections = build_qual_count_sections(qual_counts, lang)

    template_dir = Path(__file__).parent / "templates"
    env = _env(template_dir)
    tpl = env.get_template("report.html.j2")

    html = tpl.render(
        title=project_title,
        html_lang=labels["html_lang"],
        labels=labels,
        ai_summary=ai_summary,
        has_mrm=bool(mrm_matrix is not None and not mrm_matrix.empty),
        mrm_columns=(list(mrm_matrix.columns) if mrm_matrix is not None else []),
        mrm_table=(mrm_matrix.head(200).to_dict(orient="records") if mrm_matrix is not None else []),
        has_untargeted=bool(untargeted_matrix is not None and not untargeted_matrix.empty),
        untargeted_columns=(list(untargeted_matrix.columns) if untargeted_matrix is not None else []),
        untargeted_table=(
            untargeted_matrix.head(200).to_dict(orient="records") if untargeted_matrix is not None else []
        ),
        has_quant=bool(quant_qc is not None and not quant_qc.empty),
        quant_qc_columns=(list(quant_qc.columns) if quant_qc is not None else []),
        quant_qc_table=(quant_qc.to_dict(orient="records") if quant_qc is not None else []),
        has_quant_diff=bool(quant_diff is not None and not quant_diff.empty),
        quant_diff_columns=(list(quant_diff.columns) if quant_diff is not None else []),
        quant_diff_table=(quant_diff.head(200).to_dict(orient="records") if quant_diff is not None else []),
        has_qual=bool(qual_summary is not None and not qual_summary.empty),
        qual_summary_columns=(list(qual_summary.columns) if qual_summary is not None else []),
        qual_summary_table=(qual_summary.to_dict(orient="records") if qual_summary is not None else []),
        qual_top_columns=(list(qual_top_hits.columns) if qual_top_hits is not None else []),
        qual_top_table=(qual_top_hits.head(200).to_dict(orient="records") if qual_top_hits is not None else []),
        qual_count_sections=qual_count_sections,
        has_qual_counts=bool(qual_count_sections),
        has_qual_all=bool(qual_all is not None and not qual_all.empty),
        qual_all_columns=(list(qual_all.columns) if qual_all is not None else []),
        qual_all_table=(qual_all.to_dict(orient="records") if qual_all is not None else []),
        has_qual_nomatch=bool(qual_nomatch is not None and not qual_nomatch.empty),
        qual_nomatch_columns=(list(qual_nomatch.columns) if qual_nomatch is not None else []),
        qual_nomatch_table=(qual_nomatch.to_dict(orient="records") if qual_nomatch is not None else []),
        extra_figures=extra_figures or {},
        notes=notes or [],
    )

    report_html = out_dir / "report.html"
    report_html.write_text(html, encoding="utf-8")
    return ReportArtifacts(report_html=report_html)
