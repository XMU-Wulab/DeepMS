from __future__ import annotations

import html as html_module
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional


@dataclass
class EvidencePdfResult:
    output_pdf: Path
    intermediate_pdf: Optional[Path]


class EvidencePdfError(RuntimeError):
    pass


PDF_PRINT_MARGIN_TOP = "28mm"
PDF_PRINT_MARGIN_TOP_FIRST = "38mm"
PDF_PRINT_MARGIN_RIGHT = "16mm"
PDF_PRINT_MARGIN_BOTTOM = "18mm"
PDF_PRINT_MARGIN_LEFT = "16mm"


@dataclass(frozen=True)
class PdfHeaderMeta:
    report_number: str
    analyte_name: str
    confidential: str
    lang: str = "zh"


def _meta_content(html_text: str, name: str) -> Optional[str]:
    patterns = (
        rf'<meta\s+[^>]*name=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']*)["\']',
        rf'<meta\s+[^>]*content=["\']([^"\']*)["\'][^>]*name=["\']{re.escape(name)}["\']',
    )
    for pat in patterns:
        m = re.search(pat, html_text, re.I)
        if m:
            return html_module.unescape(m.group(1).strip())
    return None


def read_pdf_header_from_html(html_path: Path) -> Optional[PdfHeaderMeta]:
    """从 HTML `<meta name="ms-agent-pdf-header-*">` 读取 Playwright 页眉文案。"""
    text = html_path.read_text(encoding="utf-8")
    report_number = _meta_content(text, "ms-agent-pdf-header-report-number")
    analyte_name = _meta_content(text, "ms-agent-pdf-header-analyte-name")
    confidential = _meta_content(text, "ms-agent-pdf-header-confidential")
    lang = (_meta_content(text, "ms-agent-pdf-header-lang") or "zh").strip().lower()
    if report_number or analyte_name or confidential:
        return PdfHeaderMeta(
            report_number=report_number or "—",
            analyte_name=analyte_name or "—",
            confidential=confidential or "机密",
            lang="en" if lang.startswith("en") else "zh",
        )
    left = _meta_content(text, "ms-agent-pdf-header-left")
    right = _meta_content(text, "ms-agent-pdf-header-right")
    if not left and not right:
        return None
    return PdfHeaderMeta(
        report_number=left or "—",
        analyte_name="—",
        confidential=right or "机密",
        lang="zh",
    )


def build_playwright_header_template(meta: PdfHeaderMeta) -> str:
    rn = html_module.escape(meta.report_number)
    an = html_module.escape(meta.analyte_name)
    conf = html_module.escape(meta.confidential)
    if meta.lang == "en":
        left_block = (
            f'<div>Report No.: {rn}</div><div>Compound: {an}</div>'
        )
        page_block = (
            'Page <span class="pageNumber"></span> of <span class="totalPages"></span>'
        )
    else:
        left_block = (
            f"<div>报告编号：{rn}</div><div>化合物名称：{an}</div>"
        )
        page_block = (
            '第<span class="pageNumber"></span>页，共<span class="totalPages"></span>页'
        )
    return (
        '<div style="width:100%;min-height:54px;font-size:13px;line-height:1.55;'
        "padding:2px 16mm 14px;box-sizing:border-box;"
        "font-family:'Microsoft YaHei','PingFang SC','Source Han Sans SC',sans-serif;"
        'color:#333;background:#fff;border-bottom:0.5px solid #bbb;">'
        '<table style="width:100%;border-collapse:collapse;"><tr>'
        f'<td style="text-align:left;vertical-align:middle;width:58%;padding:0;">{left_block}</td>'
        f'<td style="text-align:center;vertical-align:middle;width:14%;padding:0 8px;'
        f'font-weight:600;white-space:nowrap;">{conf}</td>'
        f'<td style="text-align:right;vertical-align:middle;width:28%;padding:0;'
        f'white-space:nowrap;">{page_block}</td>'
        "</tr></table></div>"
    )


def _html_to_pdf_with_playwright(
    *,
    html_path: Path,
    out_pdf: Path,
    timeout_ms: int = 120_000,
    header_template: Optional[str] = None,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # pragma: no cover - runtime dependency
        raise EvidencePdfError(
            "缺少 playwright 依赖，无法将 HTML 渲染为 PDF。"
            "请先安装：pip install playwright，并执行：python -m playwright install chromium"
        ) from e

    url = html_path.resolve().as_uri()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            pdf_kwargs: dict = {
                "path": str(out_pdf),
                "print_background": True,
                "format": "A4",
                "margin": {
                    "top": PDF_PRINT_MARGIN_TOP if header_template else "18mm",
                    "right": PDF_PRINT_MARGIN_RIGHT,
                    "bottom": PDF_PRINT_MARGIN_BOTTOM,
                    "left": PDF_PRINT_MARGIN_LEFT,
                },
                "prefer_css_page_size": False,
            }
            if header_template:
                pdf_kwargs["display_header_footer"] = True
                pdf_kwargs["header_template"] = header_template
                pdf_kwargs["footer_template"] = "<div></div>"
            page.pdf(**pdf_kwargs)
        finally:
            browser.close()


def resolve_toc_page_numbers_from_html(
    *,
    html_no_toc: str,
    toc_entries: list[dict],
    toc_page_count: int = 1,
    front_matter_pages: int = 3,
    timeout_ms: int = 120_000,
) -> list[dict]:
    """
    无目录页 HTML 试渲染 PDF，按隐藏 marker 定位各级标题页码；
    最终页码 = 试渲染页码 + toc_page_count。
    """
    if not toc_entries:
        return toc_entries
    try:
        import fitz  # PyMuPDF
    except Exception:
        return toc_entries

    header_template = None
    try:
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(prefix="ms_agent_toc_") as td:
            html_path = Path(td) / "pass1.html"
            pdf_path = Path(td) / "pass1.pdf"
            html_path.write_text(html_no_toc, encoding="utf-8")
            header_meta = read_pdf_header_from_html(html_path)
            if header_meta is not None:
                header_template = build_playwright_header_template(header_meta)
            _html_to_pdf_with_playwright(
                html_path=html_path,
                out_pdf=pdf_path,
                timeout_ms=timeout_ms,
                header_template=header_template,
            )
            doc = fitz.open(str(pdf_path))
            try:
                start_idx = max(0, front_matter_pages)
                for entry in toc_entries:
                    needle = str(entry.get("title") or entry.get("search_text") or "").strip()
                    page_no: Optional[int] = None
                    if needle:
                        for i in range(start_idx, doc.page_count):
                            if doc[i].search_for(needle):
                                page_no = i + 1 + max(0, toc_page_count)
                                break
                    entry["page"] = page_no if page_no is not None else "—"
            finally:
                doc.close()
    except Exception:
        for entry in toc_entries:
            if entry.get("page") is None:
                entry["page"] = "—"
    return toc_entries


def _rasterize_pdf_each_page(
    *,
    input_pdf: Path,
    output_pdf: Path,
    dpi: int = 300,
) -> None:
    try:
        import fitz  # PyMuPDF
    except Exception as e:  # pragma: no cover - runtime dependency
        raise EvidencePdfError(
            "缺少 PyMuPDF 依赖，无法执行 PDF 栅格化。请先安装：pip install pymupdf"
        ) from e

    if dpi <= 0:
        raise ValueError("dpi 必须为正整数。")

    scale = float(dpi) / 72.0
    matrix = fitz.Matrix(scale, scale)
    src = fitz.open(str(input_pdf))
    dst = fitz.open()
    try:
        for page in src:
            rect = page.rect
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            png_bytes = pix.tobytes("png")
            out_page = dst.new_page(width=rect.width, height=rect.height)
            out_page.insert_image(rect, stream=png_bytes)

        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        dst.save(str(output_pdf), deflate=True, garbage=3)
    finally:
        dst.close()
        src.close()


def build_evidence_image_pdf_from_html(
    *,
    html_path: str | Path,
    output_pdf: str | Path,
    dpi: int = 300,
    keep_intermediate_pdf: bool = False,
    intermediate_pdf_path: str | Path | None = None,
    timeout_ms: int = 120_000,
) -> EvidencePdfResult:
    """
    生成“存证版_图片化.pdf”：
    1) HTML -> 标准文本 PDF（Playwright）
    2) 标准 PDF 每页栅格化 -> 图片化 PDF（PyMuPDF）
    """
    html = Path(html_path).expanduser().resolve()
    if not html.is_file():
        raise EvidencePdfError(f"HTML 文件不存在：{html.as_posix()}")

    out_pdf = Path(output_pdf).expanduser().resolve()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    header_meta = read_pdf_header_from_html(html)
    header_template = None
    if header_meta is not None:
        header_template = build_playwright_header_template(header_meta)

    if intermediate_pdf_path is not None:
        inter = Path(intermediate_pdf_path).expanduser().resolve()
        _html_to_pdf_with_playwright(
            html_path=html,
            out_pdf=inter,
            timeout_ms=timeout_ms,
            header_template=header_template,
        )
        _rasterize_pdf_each_page(input_pdf=inter, output_pdf=out_pdf, dpi=dpi)
        return EvidencePdfResult(output_pdf=out_pdf, intermediate_pdf=inter)

    if keep_intermediate_pdf:
        inter = out_pdf.with_name(f"{out_pdf.stem}_中间文本版.pdf")
        _html_to_pdf_with_playwright(
            html_path=html,
            out_pdf=inter,
            timeout_ms=timeout_ms,
            header_template=header_template,
        )
        _rasterize_pdf_each_page(input_pdf=inter, output_pdf=out_pdf, dpi=dpi)
        return EvidencePdfResult(output_pdf=out_pdf, intermediate_pdf=inter)

    with TemporaryDirectory(prefix="ms_agent_pdf_") as td:
        inter = Path(td) / "intermediate_text_pdf.pdf"
        _html_to_pdf_with_playwright(
            html_path=html,
            out_pdf=inter,
            timeout_ms=timeout_ms,
            header_template=header_template,
        )
        _rasterize_pdf_each_page(input_pdf=inter, output_pdf=out_pdf, dpi=dpi)
    return EvidencePdfResult(output_pdf=out_pdf, intermediate_pdf=None)
