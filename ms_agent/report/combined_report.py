from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape
from datetime import datetime

from ms_agent.utils.i18n import build_combined_report_labels, localize_summary_dict, normalize_lang


@dataclass
class CombinedReportArtifacts:
    report_html: Path


def _env(template_dir: Path) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.filters["strftime"] = lambda fmt: datetime.now().strftime(fmt)
    return env


def render_combined_report(
    *,
    out_dir: str | Path,
    project_title: str,
    combined_csv: str | Path,
    summary: Optional[Dict[str, Any]] = None,
    notes: Optional[list[str]] = None,
    preview_rows: int = 200,
    output_language: Optional[str] = "zh",
) -> CombinedReportArtifacts:
    """
    生成 combined_result 专用报告（独立模板 combined_report.html.j2）。
    - out_dir: 输出目录（通常为 out/qual/combined_result）
    - combined_csv: 合并结果表路径
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    combined_csv = Path(combined_csv)
    if not combined_csv.exists():
        raise FileNotFoundError(f"combined csv not found: {combined_csv}")

    lang = normalize_lang(output_language)
    labels = build_combined_report_labels(lang)

    df = pd.read_csv(combined_csv)
    columns = list(df.columns)
    table = df.head(int(preview_rows)).to_dict(orient="records")

    # build some helpful links (best-effort)
    pos_report = (out_dir.parent / "POS" / "report.html")
    neg_report = (out_dir.parent / "NEG" / "report.html")
    links = {
        "combined_csv": str(combined_csv.relative_to(out_dir).as_posix())
        if combined_csv.is_absolute() and str(out_dir) in str(combined_csv)
        else combined_csv.name,
        "pos_report": "../POS/report.html" if pos_report.exists() else None,
        "neg_report": "../NEG/report.html" if neg_report.exists() else None,
    }

    template_dir = Path(__file__).parent / "templates"
    env = _env(template_dir)
    tpl = env.get_template("combined_report.html.j2")

    # figures in combined_result/ (e.g., NPClassifier summary)
    try:
        figures = sorted([p.name for p in out_dir.glob("*.png")])
    except Exception:
        figures = []

    html = tpl.render(
        title=project_title,
        html_lang=labels["html_lang"],
        labels=labels,
        summary=localize_summary_dict(summary, lang),
        notes=notes or [],
        table_columns=columns,
        table_rows=table,
        total_rows=int(len(df)),
        preview_rows=int(min(len(df), int(preview_rows))),
        links=links,
        figures=figures,
    )

    report_html = out_dir / "report.html"
    report_html.write_text(html, encoding="utf-8")
    return CombinedReportArtifacts(report_html=report_html)
