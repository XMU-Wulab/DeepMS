from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ms_agent.methodology.methodology_report import (
    build_interbatch_accuracy_precision_section,
    build_methodology_report_batches,
    load_methodology_analysis_module,
    methodology_batch3_present,
    prepare_methodology_report_language,
)
from ms_agent.methodology.scheme_locale import (
    DEFAULT_METHODOLOGY_CONC_UNIT,
    concentration_unit_from_symbol_map,
    display_concentration_unit,
    strip_trailing_concentration_unit,
)
from ms_agent.utils.i18n import (
    build_methodology_compact_report_labels,
    html_lang_attr,
    linear_weight_symbol_display,
    matrix_id_display_label,
    methodology_compact_report_title,
    methodology_compact_lab_statement_paragraphs,
    methodology_compact_abbreviation_rows,
    report_title_with_analyte,
    methodology_validation_indicators_text,
    normalize_lang,
    overview_stability_row_label,
    overview_stability_value_display,
    quant_term,
    sample_type_label,
    t,
)


def _to_float(v: Any) -> float:
    if v is None:
        return float("nan")
    if isinstance(v, (int, float)):
        try:
            return float(v)
        except Exception:
            return float("nan")
    s = str(v).strip()
    if not s or s == "—":
        return float("nan")
    s = strip_trailing_concentration_unit(s.replace("%", "").strip())
    try:
        return float(s)
    except Exception:
        return float("nan")


def _fmt(v: Any, nd: int = 2, dash: str = "—") -> str:
    f = _to_float(v)
    if f != f:
        return dash
    return f"{f:.{nd}f}"


def _uniq(items: List[str]) -> List[str]:
    out: List[str] = []
    for it in items:
        s = str(it).strip()
        if s and s not in out:
            out.append(s)
    return out


def _as_table_ref(output_language: str, table_no: int) -> str:
    return t(output_language, f"如表{table_no}所示", f"as shown in Table {table_no}")


def _as_figure_ref(output_language: str, fig_no: int) -> str:
    return t(output_language, f"如图{fig_no}所示", f"as shown in Figure {fig_no}")


def _matrix_id_label(matrix_id: Any, output_language: str) -> str:
    raw = str(matrix_id or "").strip()
    if not raw:
        return t(output_language, "未知基质", "Unknown matrix")
    return matrix_id_display_label(output_language, raw)


def _matrix_display_src_base(src_base: str, output_language: str) -> str:
    s = str(src_base or "").strip()
    if normalize_lang(output_language) != "en":
        return s.replace("基质来源", "基质")
    m = re.match(r"^(?:matrix|Matrix source|Source)\s*(\d+)$", s, re.I)
    if m:
        return f"matrix {m.group(1)}"
    return s.replace("基质来源", "matrix ").replace("基质", "matrix ").strip()


def _get_batch(batches: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    for b in batches:
        if str(b.get("batch_sheet")) == name:
            return b
    return None


def _format_lin_conc_token_two_dp(tok: Optional[str]) -> str:
    """线性范围 / LLOQ 等从 range_zh 解析出的浓度片段：固定两位小数（不可解析则保留原文）。"""
    if tok is None:
        return "—"
    t = str(tok).strip()
    if not t:
        return "—"
    f = _to_float(t)
    if f != f:
        return t
    return f"{f:.2f}"


def _parse_linear_range(range_zh: str) -> Tuple[str, str]:
    s = str(range_zh or "")
    # 兼容中英文括号、LLOQ/ULOQ 与括号间可选空白（英文为 "LLOQ (0.50 μg/mL)"）
    m1 = re.search(r"LLOQ\s*[（(]\s*([0-9eE\.\-]+)", s, flags=re.I)
    m2 = re.search(r"ULOQ\s*[（(]\s*([0-9eE\.\-]+)", s, flags=re.I)
    lloq_raw = m1.group(1) if m1 else None
    uloq_raw = m2.group(1) if m2 else None
    lloq_s = _format_lin_conc_token_two_dp(lloq_raw) if lloq_raw is not None else "—"
    if lloq_raw is not None and uloq_raw is not None:
        range_s = f"{_format_lin_conc_token_two_dp(lloq_raw)}-{_format_lin_conc_token_two_dp(uloq_raw)}"
    else:
        range_s = "—"
    return (lloq_s, range_s)


def _linear_lloq_range_from_batch(batch: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """优先读 batch 结构化 LLOQ/ULOQ，回退解析 range_zh 文本。"""
    if batch:
        try:
            lo_f = float(batch.get("lloq_ug_ml"))
            hi_f = float(batch.get("uloq_ug_ml"))
            if lo_f == lo_f and hi_f == hi_f:
                lloq_s = _format_lin_conc_token_two_dp(str(lo_f))
                range_s = (
                    f"{_format_lin_conc_token_two_dp(str(lo_f))}"
                    f"-{_format_lin_conc_token_two_dp(str(hi_f))}"
                )
                return lloq_s, range_s
        except (TypeError, ValueError):
            pass
    return _parse_linear_range(str((batch or {}).get("range_zh") or ""))


def _extract_name(raw: str, default: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return default
    for sep in ("（", "("):
        if sep in s:
            x = s.split(sep, 1)[0].strip()
            if x:
                return x
    return s


def _load_input_template_json(work_dir: Path, output_language: str = "zh") -> Dict[str, Any]:
    # 优先读取 plan_analyze 已结构化的模板 JSON，失败再回退读取 xlsx。
    try:
        wd = Path(work_dir).expanduser().resolve()
        json_candidates = [
            wd / "methodology_result_analysis_input_template.json",
        ]
        for jp in json_candidates:
            if not jp.is_file():
                continue
            try:
                obj = json.loads(jp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(obj, dict) and isinstance(obj.get("by_symbol"), dict):
                return obj
    except Exception:
        pass

    try:
        from ms_agent.methodology.methodology_input_template import (
            find_methodology_input_template_xlsx,
            read_methodology_input_template,
        )
        from ms_agent.paths import dir_methodology_result_analysis_in

        wd = Path(work_dir).expanduser().resolve()
        candidate_roots = [
            # 优先项目标准输入目录：methodology_data/data
            dir_methodology_result_analysis_in().resolve(),
            wd,
        ]
        dedup_roots: List[Path] = []
        seen: set[str] = set()
        for root in candidate_roots:
            key = root.as_posix()
            if key in seen:
                continue
            seen.add(key)
            dedup_roots.append(root)
        for root in dedup_roots:
            tpl_xlsx = find_methodology_input_template_xlsx(
                root, output_language=output_language
            )
            if tpl_xlsx is None:
                continue
            tpl = read_methodology_input_template(tpl_xlsx)
            obj = tpl.to_dict()
            if isinstance(obj.get("by_symbol"), dict) and obj.get("by_symbol"):
                return obj
    except Exception:
        pass
    return {}


def _tpl_symbol_map(template_json: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    x = template_json.get("by_symbol")
    return x if isinstance(x, dict) else {}


def _tpl_value(symbol_map: Dict[str, Dict[str, str]], symbol: str, default: str = "—") -> str:
    rec = symbol_map.get(symbol) or {}
    raw = rec.get("example_value")
    if raw is None:
        return default
    if isinstance(raw, float) and raw != raw:
        return default
    val = str(raw).strip()
    if not val or val.lower() == "nan":
        return default
    return val


def _tpl_value_first(
    symbol_map: Dict[str, Dict[str, str]],
    keys: Tuple[str, ...],
    default: str = "—",
) -> str:
    """按顺序尝试多个参数符号（兼容英文列与「定义」列中文名）。"""
    for k in keys:
        v = _tpl_value(symbol_map, k, "—")
        if v and v != "—":
            return v
    return default


def _symbol_map_has_content(
    symbol_map: Dict[str, Dict[str, str]],
    keys: Tuple[str, ...],
) -> bool:
    """模板参数是否有非空 example_value（无内容则不展示 overview 行）。"""
    raw = _tpl_value_first(symbol_map, keys, default="")
    return bool(str(raw or "").strip() and str(raw).strip() != "—")


def _format_template_date_value(raw: str) -> str:
    """将模板中的日期值格式化为 YYYY-MM-DD（兼容 Excel 序列号）。"""
    s = str(raw or "").strip()
    if not s or s in ("—", "nan", "NaN"):
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    if re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", s):
        parts = s.split("/")
        return date(int(parts[0]), int(parts[1]), int(parts[2])).strftime("%Y-%m-%d")
    try:
        n = float(s)
        if 30000 <= n <= 60000:
            return (date(1899, 12, 30) + timedelta(days=int(round(n)))).strftime(
                "%Y-%m-%d"
            )
    except ValueError:
        pass
    return s


def _tpl_date_value_first(
    symbol_map: Dict[str, Dict[str, str]],
    keys: Tuple[str, ...],
    default: str = "—",
) -> str:
    raw = _tpl_value_first(symbol_map, keys, "")
    formatted = _format_template_date_value(raw)
    return formatted if formatted else default


def _supplement_symbol_map_from_xlsx(
    work_dir: Path,
    symbol_map: Dict[str, Dict[str, str]],
    output_language: str,
    template_json: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, str]]:
    """缓存 JSON 可能缺少或过旧；用 xlsx 中的最新行覆盖同名键。"""
    try:
        from ms_agent.methodology.methodology_input_template import (
            find_methodology_input_template_xlsx,
            read_methodology_input_template,
        )
        from ms_agent.paths import dir_methodology_result_analysis_in

        json_path = str((template_json or {}).get("path") or "").strip()
        if json_path:
            src = Path(json_path).expanduser()
            if src.is_file():
                tpl = read_methodology_input_template(src)
                merged = dict(symbol_map)
                merged.update(tpl.by_symbol)
                return merged

        wd = Path(work_dir).expanduser().resolve()
        candidate_roots = [
            dir_methodology_result_analysis_in().resolve(),
            wd,
            wd / "methodology_data" / "结果分析",
        ]
        seen: set[str] = set()
        for root in candidate_roots:
            key = root.as_posix()
            if key in seen:
                continue
            seen.add(key)
            tpl_xlsx = find_methodology_input_template_xlsx(
                root, output_language=output_language
            )
            if tpl_xlsx is None:
                continue
            tpl = read_methodology_input_template(tpl_xlsx)
            merged = dict(symbol_map)
            merged.update(tpl.by_symbol)
            return merged
    except Exception:
        pass
    return symbol_map


def _derive_report_number(
    symbol_map: Dict[str, Dict[str, str]],
    analyte_name: str,
    *,
    generated_at: Optional[datetime] = None,
) -> str:
    """报告编号：优先读输入模板，否则按日期+待测物自动生成。"""
    custom = _tpl_value_first(
        symbol_map,
        ("Report_number", "报告编号", "Report_ID", "Study_ID", "Protocol_number"),
        "",
    )
    if custom and custom not in ("—", ""):
        return custom
    dt = generated_at or datetime.now()
    slug = re.sub(r"\s+", "", (analyte_name or "NA").strip())[:24] or "NA"
    return f"MV-{dt.strftime('%Y%m%d')}-{slug}"


def _build_report_meta_rows(
    *,
    symbol_map: Dict[str, Dict[str, str]],
    analyte_name: str,
    generated_at: datetime,
    output_language: str,
) -> List[Dict[str, str]]:
    """封面下方报告元信息表（两列：标签 / 值）。"""
    report_number = _derive_report_number(
        symbol_map, analyte_name, generated_at=generated_at
    )
    report_version = _tpl_value_first(
        symbol_map,
        ("Report_version", "报告版本号", "Report_Version"),
        "",
    )
    if not report_version or report_version == "—":
        report_version = "V1.0"

    report_date = _tpl_date_value_first(
        symbol_map,
        ("Report_date", "报告日期"),
        "",
    )
    if not report_date or report_date == "—":
        report_date = generated_at.strftime("%Y-%m-%d")

    validation_start = _tpl_date_value_first(
        symbol_map,
        (
            "Start_time",
            "Validation_start_date",
            "方法学验证开始日期",
            "Method_validation_start_date",
        ),
        "—",
    )
    validation_end = _tpl_date_value_first(
        symbol_map,
        (
            "End_time",
            "Validation_end_date",
            "方法学验证结束日期",
            "Method_validation_end_date",
        ),
        "—",
    )
    return [
        {"k": t(output_language, "报告编号", "Report No."), "v": report_number},
        {
            "k": t(output_language, "报告版本号", "Report Version"),
            "v": report_version,
        },
        {"k": t(output_language, "报告日期", "Report Date"), "v": report_date},
        {
            "k": t(
                output_language,
                "方法学验证开始日期",
                "Method Validation Start Date",
            ),
            "v": validation_start,
        },
        {
            "k": t(
                output_language,
                "方法学验证结束日期",
                "Method Validation End Date",
            ),
            "v": validation_end,
        },
    ]


def _build_lab_statement_paragraphs(
    symbol_map: Dict[str, Dict[str, str]],
    output_language: str,
) -> List[str]:
    experimental_unit = _tpl_value_first(
        symbol_map,
        ("Experimental_unit", "实验单位"),
        t(output_language, "实验单位", "the testing laboratory"),
    )
    return methodology_compact_lab_statement_paragraphs(
        output_language, experimental_unit
    )


def _parse_template_int(
    symbol_map: Dict[str, Dict[str, str]],
    keys: Tuple[str, ...],
    *,
    default: int = 0,
) -> int:
    raw = _tpl_value_first(symbol_map, keys, "")
    if not raw or raw == "—":
        return default
    try:
        return max(0, int(float(str(raw).strip())))
    except ValueError:
        return default


def _build_personnel_signature_row_count(
    symbol_map: Dict[str, Dict[str, str]],
) -> int:
    return _parse_template_int(
        symbol_map,
        ("N_experimental_people", "人员数目", "N_personnel"),
        default=0,
    )


def _toc_marker(marker_id: str) -> str:
    return f"[[toc:{marker_id}]]"


def build_methodology_compact_toc_entries(
    compact: Dict[str, Any],
    labels: Dict[str, str],
    output_language: str,
) -> List[Dict[str, Any]]:
    """构建精简版正文目录项（与模板中 marker 一一对应）。"""
    entries: List[Dict[str, Any]] = []

    def add(level: int, marker_id: str, title: str) -> None:
        entries.append(
            {
                "level": level,
                "marker": _toc_marker(marker_id),
                "title": title,
                "page": None,
            }
        )

    add(2, "sec1-overview", labels["compact_section1_title"])
    add(3, "sec1-1", labels["compact_section1_1"])
    add(3, "sec1-2", labels["compact_section1_2"])
    add(4, "sec1-2-1", labels["compact_section1_2_1"])
    add(4, "sec1-2-2", labels["compact_section1_2_2"])
    add(4, "sec1-2-3", labels["compact_section1_2_3"])
    add(2, "sec2-results", labels["compact_section2_title"])
    add(3, "sec2-1", f"1. {labels['selectivity_and_specificity']}")
    add(3, "sec2-2", f"2. {labels['linear_and_lloq']}")
    add(3, "sec2-3", f"3. {labels['carryover']}")
    if not compact.get("hide_after_sec3"):
        add(3, "sec2-4", f"4. {labels['dilution_integrity']}")
    if not compact.get("hide_sec5_6"):
        add(3, "sec2-5", f"5. {labels['matrix_effect']}")
        add(3, "sec2-6", f"6. {labels['accuracy_and_precision']}")
        add(4, "sec2-6-1", f"6.1 {labels['intra_day_accuracy_precision']}")
        if not compact.get("hide_interbatch"):
            add(4, "sec2-6-2", f"6.2 {labels['inter_day_accuracy_precision']}")
    if not compact.get("hide_sec7"):
        add(3, "sec2-7", f"7. {labels['stability']}")
        add(4, "sec2-7-1", f"7.1 {labels['short_term_room_stability']}")
        add(4, "sec2-7-2", f"7.2 {labels['freeze_thaw_stability']}")
        add(4, "sec2-7-3", f"7.3 {labels['long_term_storage_stability']}")
    return entries


def _mz_str_decimal_places(s: str) -> int:
    """按模板原文小数点后的位数计数（如 240.0 → 1，184 → 0）。"""
    t = str(s).strip()
    if "." not in t:
        return 0
    return len(t.split(".", 1)[1])


def _pair_line_mz_formatted(prec_s: str, prod_s: str, nd: int, output_language: str = "zh") -> str:
    is_en = normalize_lang(output_language) == "en"
    if is_en:
        prec_lbl, prod_lbl, sep, colon = "Precursor m/z", "product m/z", "; ", ":"
    else:
        prec_lbl, prod_lbl, sep, colon = "母离子m/z", "子离子m/z", "；", "："
    try:
        p = float(prec_s)
        q = float(prod_s)
        return f"{prec_lbl}{colon}{p:.{nd}f}{sep}{prod_lbl}{colon}{q:.{nd}f}"
    except ValueError:
        return f"{prec_lbl}{colon}{prec_s}{sep}{prod_lbl}{colon}{prod_s}"


def _overview_ion_pair_rows(
    symbol_map: Dict[str, Dict[str, str]],
    output_language: str = "zh",
) -> Tuple[str, str]:
    """
    返回 (待测物母子离子对格, 内标物母子离子对格)。
    分列填写四项 m/z 时，四个数采用相同小数位数（取四者模板字符串中小数位数的最大值）。
    若存在「整行」覆盖键（待测物母子离子对 / 内标物母子离子对等），则该行仍用模板原文。
    """
    analyte_full_syms = (
        "待测物母子离子对",
        "Analyte_ion_pair",
        "Analyte ion pair",
        "Analyte_MRM",
    )
    is_full_syms = (
        "内标物母子离子对",
        "IS_ion_pair",
        "IS ion pair",
        "IS_MRM",
    )
    ap = _tpl_value_first(
        symbol_map,
        ("待测物母离子m/z", "Analyte_precursor_mz", "Precursor_AC"),
        "—",
    )
    ad = _tpl_value_first(
        symbol_map,
        ("待测物子离子m/z", "Analyte_product_mz", "Product_AC"),
        "—",
    )
    isp = _tpl_value_first(
        symbol_map,
        ("内标物母离子m/z", "IS_precursor_mz", "Precursor_IS"),
        "—",
    )
    isd = _tpl_value_first(
        symbol_map,
        ("内标物子离子m/z", "IS_product_mz", "Product_IS"),
        "—",
    )

    analyte_full = ""
    for sym in analyte_full_syms:
        raw = _tpl_value(symbol_map, sym, "—")
        if raw and raw != "—":
            analyte_full = raw
            break

    is_full = ""
    for sym in is_full_syms:
        raw = _tpl_value(symbol_map, sym, "—")
        if raw and raw != "—":
            is_full = raw
            break

    four_split = (
        (not analyte_full)
        and (not is_full)
        and ap != "—"
        and ad != "—"
        and isp != "—"
        and isd != "—"
    )
    if four_split:
        nd = max(
            _mz_str_decimal_places(ap),
            _mz_str_decimal_places(ad),
            _mz_str_decimal_places(isp),
            _mz_str_decimal_places(isd),
        )
        return (
            _pair_line_mz_formatted(ap, ad, nd, output_language),
            _pair_line_mz_formatted(isp, isd, nd, output_language),
        )

    if analyte_full:
        analyte_line = analyte_full
    elif ap != "—" and ad != "—":
        nd = max(_mz_str_decimal_places(ap), _mz_str_decimal_places(ad))
        analyte_line = _pair_line_mz_formatted(ap, ad, nd, output_language)
    else:
        analyte_line = "—"

    if is_full:
        is_line = is_full
    elif isp != "—" and isd != "—":
        nd = max(_mz_str_decimal_places(isp), _mz_str_decimal_places(isd))
        is_line = _pair_line_mz_formatted(isp, isd, nd, output_language)
    else:
        is_line = "—"

    return analyte_line, is_line


def _stability_subject_text(
    symbol_map: Dict[str, Dict[str, str]],
    symbol_keys: Tuple[str, ...],
    analyte_name: str,
    fallback: str,
) -> str:
    """稳定性段落的主语短语（如「卡马西平储备液在室温放置12 h后」）。"""
    raw = _tpl_value_first(symbol_map, symbol_keys, "—").strip()
    if not raw or raw == "—":
        return fallback
    if analyte_name and analyte_name in raw:
        return raw
    return f"{analyte_name}{raw}" if analyte_name else raw


def _fig1_blank_matrix_display_label(
    matrix_id: Any,
    *,
    fallback_index: int,
    output_language: str = "zh",
) -> str:
    """精简报告图1：双空白列标题用「空白生物基质n」（数据表仍为「基质来源n」）。"""
    raw = str(matrix_id or "").strip()
    m = re.match(r"^(?:基质来源|Matrix source|Source)\s*(\d+)$", raw, re.I)
    if m:
        n = m.group(1)
        return t(output_language, f"空白生物基质{n}", f"Blank matrix {n}")
    if raw in ("基质未知来源", "未知来源", "Unknown source"):
        return t(
            output_language,
            "空白生物基质（未知来源）",
            "Blank matrix (unknown)",
        )
    if raw:
        disp = matrix_id_display_label(output_language, raw)
        if normalize_lang(output_language) == "en" and re.match(r"^(?:Source|Matrix source)\s*\d+$", disp, re.I):
            n = re.search(r"(\d+)", disp)
            if n:
                return f"Blank matrix {n.group(1)}"
        return disp
    return t(
        output_language,
        f"空白生物基质{fallback_index}",
        f"Blank matrix {fallback_index}",
    )


def _figure_items_from_blank_rows(
    blank_rows: List[Dict[str, Any]],
    show_all: bool,
    output_language: str = "zh",
) -> List[Dict[str, str]]:
    use_rows = blank_rows if show_all else blank_rows[:1]
    figs: List[Dict[str, str]] = []
    chrom = t(output_language, "谱图", " chromatogram")
    for i, r in enumerate(use_rows, start=1):
        mid = _fig1_blank_matrix_display_label(
            r.get("matrix_id"),
            fallback_index=i,
            output_language=output_language,
        )
        ac = r.get("figure_AC_rel")
        isf = r.get("figure_IS_rel")
        if isf:
            figs.append({"src": str(isf), "label": f"{mid} IS{chrom}"})
        if ac:
            figs.append({"src": str(ac), "label": f"{mid} AC{chrom}"})
    return figs


def _figure_columns_for_sec11(
    *,
    blank_rows: List[Dict[str, Any]],
    show_all_blank: bool,
    specificity: Dict[str, Any],
    output_language: str = "zh",
) -> List[Dict[str, str]]:
    cols: List[Dict[str, str]] = []
    use_rows = blank_rows if show_all_blank else blank_rows[:1]
    for i, r in enumerate(use_rows, start=1):
        mid = _fig1_blank_matrix_display_label(
            r.get("matrix_id"),
            fallback_index=i,
            output_language=output_language,
        )
        cols.append(
            {
                "sample": mid,
                "is_src": str(r.get("figure_IS_rel") or ""),
                "ac_src": str(r.get("figure_AC_rel") or ""),
            }
        )

    for key, sample_name in (("strip_lloq", "LLOQ"), ("strip_lqc", "LQC")):
        strip = specificity.get(key) or []
        is_src = ""
        ac_src = ""
        for it in strip:
            src = str(it.get("src") or "")
            label = str(it.get("label") or "")
            if (not ac_src) and (("AC" in label) or ("待测物" in label)):
                ac_src = src
            elif (not is_src) and (("IS" in label) or ("内标" in label)):
                is_src = src
            if is_src and ac_src:
                break
        if (not ac_src) and strip:
            ac_src = str(strip[0].get("src") or "")
        if (not is_src) and len(strip) > 1:
            is_src = str(strip[1].get("src") or "")
        if is_src or ac_src:
            cols.append({"sample": sample_name, "is_src": is_src, "ac_src": ac_src})
    return cols


def _compact_linear_weight_symbol(
    sample_weight: Any,
    output_language: str = "zh",
) -> str:
    """精简报告线性段：权重仅显示简短符号（如 1/x），不用 weighting_zh 长句。"""
    return linear_weight_symbol_display(output_language, sample_weight)


def _overview_stability_cell_value(
    symbol_map: Dict[str, Dict[str, str]],
    symbol_keys: Tuple[str, ...],
    analyte_name: str,
    output_language: str,
    *,
    fallback_zh: str,
    fallback_en: str,
) -> str:
    raw = _tpl_value_first(symbol_map, symbol_keys, "—")
    return overview_stability_value_display(
        output_language,
        raw,
        analyte_name,
        fallback_zh=fallback_zh,
        fallback_en=fallback_en,
    )


def _fmt_factor(v: float) -> str:
    if v != v or v <= 0:
        return ""
    iv = int(round(v))
    if abs(v - iv) < 1e-8:
        return str(iv)
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s


def _extract_dilution_factor_from_text(text: Any) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    s2 = s.replace("（", "(").replace("）", ")")

    # 例如：15 (150/10) -> 解析到 10
    m_frac = re.search(r"\(\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*([0-9]+(?:\.[0-9]+)?)\s*\)", s2)
    if m_frac:
        den = _to_float(m_frac.group(2))
        f = _fmt_factor(den)
        if f:
            return f

    # 例如：10倍稀释 / 稀释10倍
    m_cn = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*倍", s2)
    if m_cn:
        f = _fmt_factor(_to_float(m_cn.group(1)))
        if f:
            return f

    # 例如：1:10 或 1：10
    m_ratio = re.search(r"1\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", s2)
    if m_ratio:
        f = _fmt_factor(_to_float(m_ratio.group(1)))
        if f:
            return f
    return ""


def _extract_dilution_factor_from_dqc(dqc: Dict[str, Any]) -> str:
    texts: List[str] = []
    for k in ("requirement_zh", "intro_zh", "summary_zh"):
        v = str(dqc.get(k) or "").strip()
        if v:
            texts.append(v)
    for r in (dqc.get("table") or []):
        for k in ("nominal_raw_str", "sample_type", "nominal_ug_ml_str"):
            v = str(r.get(k) or "").strip()
            if v:
                texts.append(v)
    for t in texts:
        f = _extract_dilution_factor_from_text(t)
        if f:
            return f
    return ""


def _sec11_selectivity_and_specificity(
    batch1: Optional[Dict[str, Any]],
    analyte_name: str,
    is_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    out = {
        "result_text": t(
            output_language,
            "未找到 Batch1 选择性数据，无法自动生成本节结论。",
            "Batch1 selectivity data not found; section conclusion could not be generated automatically.",
        ),
        "figures": [],
        "figure_columns": [],
        "fig_caption": t(
            output_language,
            "图1 选择性和特异性的MRM色谱图",
            "Figure 1 Selectivity and Specificity MRM Chromatograms",
        ),
    }
    if not batch1:
        return out
    sel = batch1.get("selectivity") or {}
    spec = batch1.get("specificity") or {}
    rows = sel.get("table") or []
    all_pass = sel.get("all_pass")
    blank_rows = [r for r in rows if r.get("is_is_evaluated", True)]
    zc_rows = [r for r in rows if not r.get("is_is_evaluated", True)]
    fig_ref = _as_figure_ref(output_language, 1)
    ar = t(output_language, "（待测物）", " (analyte)")
    ir = t(output_language, "（内标）", " (IS)")
    if all_pass is True:
        out["result_text"] = t(
            output_language,
            f"各种空白生物基质中潜在相关干扰物质对{analyte_name}{ar}和"
            f"{is_name}{ir}测定均无干扰，{fig_ref}。表明所建立的方法适用于{analyte_name}的测定。",
            f"No interference from potentially co-eluting components in blank biological matrices "
            f"was observed for {analyte_name}{ar} or {is_name}{ir}, {fig_ref}. "
            f"The method is suitable for determination of {analyte_name}.",
        )
        figs = _figure_items_from_blank_rows(blank_rows, show_all=False, output_language=output_language)
    else:
        fail_rows = [
            r for r in blank_rows
            if (not bool(r.get("AC_pass"))) or (not bool(r.get("IS_pass")))
        ]
        zc_fail_rows = [r for r in zc_rows if not bool(r.get("AC_pass"))]
        both = _uniq(
            [
                _matrix_id_label(r.get("matrix_id"), output_language)
                for r in fail_rows
                if (not bool(r.get("AC_pass")) and not bool(r.get("IS_pass")))
            ]
        )
        ac_only = _uniq(
            [
                _matrix_id_label(r.get("matrix_id"), output_language)
                for r in fail_rows
                if (not bool(r.get("AC_pass")) and bool(r.get("IS_pass")))
            ]
        )
        is_only = _uniq(
            [
                _matrix_id_label(r.get("matrix_id"), output_language)
                for r in fail_rows
                if (bool(r.get("AC_pass")) and not bool(r.get("IS_pass")))
            ]
        )
        parts: List[str] = []
        if both:
            xx = "、".join(both) if normalize_lang(output_language) != "en" else ", ".join(both)
            parts.append(
                t(
                    output_language,
                    f"空白生物基质[{xx}]中潜在相关干扰物质对{analyte_name}{ar}和"
                    f"{is_name}{ir}测定均存在干扰",
                    f"Interference was observed for both {analyte_name}{ar} and {is_name}{ir} "
                    f"in blank biological matrix [{xx}]",
                )
            )
        if ac_only:
            xx = "、".join(ac_only) if normalize_lang(output_language) != "en" else ", ".join(ac_only)
            parts.append(
                t(
                    output_language,
                    f"空白生物基质[{xx}]中潜在相关干扰物质对{analyte_name}测定存在干扰",
                    f"Interference was observed for {analyte_name} in blank biological matrix [{xx}]",
                )
            )
        if is_only:
            xx = "、".join(is_only) if normalize_lang(output_language) != "en" else ", ".join(is_only)
            parts.append(
                t(
                    output_language,
                    f"空白生物基质[{xx}]中潜在相关干扰物质对{is_name}测定存在干扰",
                    f"Interference was observed for {is_name} in blank biological matrix [{xx}]",
                )
            )
        if zc_fail_rows:
            zc_src = _uniq(
                [_matrix_id_label(r.get("matrix_id"), output_language) for r in zc_fail_rows]
            )
            xx = "、".join(zc_src) if normalize_lang(output_language) != "en" else ", ".join(zc_src)
            parts.append(
                t(
                    output_language,
                    f"零浓度样品[{xx}]中待测物峰面积超过 LLOQ 响应 20% 上限",
                    f"Zero-concentration sample [{xx}] analyte peak area exceeded the 20% of LLOQ limit",
                )
            )
        sep = "，" if normalize_lang(output_language) != "en" else "; "
        if parts:
            out["result_text"] = (
                sep.join(parts)
                + t(
                    output_language,
                    f"，{fig_ref}。表明所建立的方法不适用于{analyte_name}的测定。",
                    f"; {fig_ref}. The method is not suitable for determination of {analyte_name}.",
                )
            )
        else:
            out["result_text"] = t(
                output_language,
                f"选择性判定未通过，{fig_ref}。表明所建立的方法不适用于{analyte_name}的测定。",
                f"Selectivity was not acceptable, {fig_ref}. "
                f"The method is not suitable for determination of {analyte_name}.",
            )
        figs = _figure_items_from_blank_rows(rows, show_all=True, output_language=output_language)
    chrom = t(output_language, "谱图", " chromatogram")
    for key, cap in (("strip_lloq", "LLOQ"), ("strip_lqc", "LQC")):
        strip = spec.get(key) or []
        for it in strip[:2]:
            src = it.get("src")
            if src:
                figs.append(
                    {
                        "src": str(src),
                        "label": f"{cap} {analyte_name} {is_name}{chrom}",
                    }
                )
    out["figures"] = figs
    out["figure_columns"] = _figure_columns_for_sec11(
        blank_rows=rows,
        show_all_blank=(all_pass is not True),
        specificity=spec,
        output_language=output_language,
    )
    return out


def _sec12_linear(
    batch_for_linear: Optional[Dict[str, Any]],
    analyte_name: str,
    is_name: str,
    output_language: str = "zh",
    concentration_unit: str = DEFAULT_METHODOLOGY_CONC_UNIT,
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到可用线性结果。", "No usable linearity results found."),
        "table_rows": [],
        "figure": None,
    }
    if not batch_for_linear:
        return out
    r2 = _to_float(batch_for_linear.get("r_squared"))
    linear_ok = bool(batch_for_linear.get("linear_ok"))
    eq = str(batch_for_linear.get("equation") or "—")
    lloq, linear_range = _linear_lloq_range_from_batch(batch_for_linear)
    unit = display_concentration_unit(concentration_unit)
    excluded = batch_for_linear.get("excluded_display") or []
    sw_sel = batch_for_linear.get("selected_sample_weight")
    wsym = _compact_linear_weight_symbol(sw_sel, output_language)
    has_weight = not (sw_sel is None or str(sw_sel).strip() == "")
    detail_parts: List[str] = []
    if has_weight:
        detail_parts.append(
            t(output_language, f"权重系数为{wsym}", f"with weighting factor {wsym}")
        )
    if excluded:
        detail_parts.append(
            t(
                output_language,
                "部分浓度点不满足要求进行剔除",
                "calibration points failing criteria were excluded",
            )
        )
    inner_sep = "，" if normalize_lang(output_language) != "en" else ", "
    inner = (
        t(output_language, "（", " (") + inner_sep.join(detail_parts) + t(output_language, "）", ")")
        if detail_parts
        else ""
    )
    reg_word = t(
        output_language,
        "加权最小二乘法" if has_weight else "最小二乘法",
        "weighted least squares" if has_weight else "ordinary least squares",
    )
    intro = t(
        output_language,
        f"以{analyte_name}和{is_name}峰面积的比值作为纵坐标，以{analyte_name}的浓度作为横坐标，"
        f"采用{reg_word}进行线性回归{inner}。",
        f"Using the ratio of {analyte_name} and {is_name} peak areas as Y and {analyte_name} "
        f"concentration as X, linear regression was performed using {reg_word}{inner}.",
    )
    ref_both = t(output_language, "如表1和图2所示", "as shown in Table 1 and Figure 2")
    if linear_ok:
        if r2 > 0.99:
            out["result_text"] = (
                intro
                + t(
                    output_language,
                    f"得到的标准曲线方程决定系数R2值高于0.99，{ref_both}。"
                    f"表明{analyte_name}在标样范围内，其峰面积与{is_name}峰面积的比值与浓度线性关系良好，"
                    f"最低定量限为{lloq} {unit}。",
                    f"The calibration equation had R² > 0.99, {ref_both}. "
                    f"Within the calibration range, the {analyte_name}/{is_name} peak area ratio "
                    f"was linearly related to concentration; LLOQ was {lloq} {unit}.",
                )
            )
        else:
            out["result_text"] = (
                intro
                + t(
                    output_language,
                    f"得到的标准曲线方程决定系数R2值为{_fmt(r2, 2)}，{ref_both}。"
                    f"表明{analyte_name}在标样范围内，其峰面积与{is_name}峰面积的比值与浓度线性关系良好，"
                    f"最低定量限为{lloq} {unit}。",
                    f"The calibration equation had R² = {_fmt(r2, 2)}, {ref_both}. "
                    f"Within the calibration range, the {analyte_name}/{is_name} peak area ratio "
                    f"was linearly related to concentration; LLOQ was {lloq} {unit}.",
                )
            )
    else:
        out["result_text"] = (
            intro
            + t(
                output_language,
                f"得到的标准曲线方程决定系数R2值为{_fmt(r2, 3)}，{ref_both}。"
                f"表明{analyte_name}在标样范围内，其峰面积与{is_name}峰面积的比值与浓度线性关系较差，"
                f"所建立的方法不适用于{analyte_name}的测定。",
                f"The calibration equation had R² = {_fmt(r2, 3)}, {ref_both}. "
                f"Linearity was poor within the calibration range; the method is not suitable "
                f"for determination of {analyte_name}.",
            )
        )
    out["table_rows"] = [{
        "equation": eq,
        "r2": _fmt(r2, 4),
        "linear_range": linear_range,
        "lloq": lloq,
    }]
    fig = batch_for_linear.get("figure_rel")
    if fig:
        out["figure"] = {
            "src": str(fig),
            "caption": t(
                output_language,
                f"图2 {analyte_name}的标准曲线",
                f"Figure 2 Calibration Curve for {analyte_name}",
            ),
        }
    return out


def _sec13_carryover(
    batch1: Optional[Dict[str, Any]],
    analyte_name: str,
    is_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到残留数据。", "Carryover data not found."),
        "figure": None,
    }
    if not batch1:
        return out
    co = batch1.get("carryover") or {}
    all_pass = co.get("all_pass")
    rows = co.get("table") or []
    fail_rows = [r for r in rows if (not bool(r.get("AC_pass"))) or (not bool(r.get("IS_pass")))]
    both_fail = any((not bool(r.get("AC_pass"))) and (not bool(r.get("IS_pass"))) for r in fail_rows)
    ac_fail = any((not bool(r.get("AC_pass"))) and bool(r.get("IS_pass")) for r in fail_rows)
    is_fail = any(bool(r.get("AC_pass")) and (not bool(r.get("IS_pass"))) for r in fail_rows)
    fig_ref = _as_figure_ref(output_language, 3)
    if all_pass is True:
        out["result_text"] = t(
            output_language,
            f"定量上限进样后的空白生物基质样品测定时无明显{analyte_name}和{is_name}残留，{fig_ref}。"
            f"表明所建立的方法残留效应可接受，完全适用于{analyte_name}的测定。",
            f"No significant carryover of {analyte_name} or {is_name} was observed in blank "
            f"biological matrix after ULOQ injection, {fig_ref}. Carryover is acceptable; "
            f"the method is fully suitable for {analyte_name}.",
        )
    elif both_fail:
        out["result_text"] = t(
            output_language,
            f"定量上限进样后的空白生物基质样品测定时存在明显{analyte_name}和{is_name}残留，{fig_ref}。"
            f"表明采用该方法分析{analyte_name}时需要充分考虑高浓度样品的影响。",
            f"Significant carryover of both {analyte_name} and {is_name} was observed in blank "
            f"biological matrix after ULOQ injection, {fig_ref}. High-concentration samples "
            f"should be considered when analyzing {analyte_name} with this method.",
        )
    elif ac_fail:
        out["result_text"] = t(
            output_language,
            f"定量上限进样后的空白生物基质样品测定时存在明显{analyte_name}残留，{fig_ref}。"
            f"表明采用该方法分析{analyte_name}时需要充分考虑高浓度样品的影响。",
            f"Significant carryover of {analyte_name} was observed in blank biological matrix "
            f"after ULOQ injection, {fig_ref}. High-concentration samples should be considered "
            f"when analyzing {analyte_name} with this method.",
        )
    elif is_fail:
        out["result_text"] = t(
            output_language,
            f"定量上限进样后的空白生物基质样品测定时存在明显{is_name}残留，{fig_ref}。"
            f"表明采用该方法分析{analyte_name}时需要充分考虑高浓度样品的影响。",
            f"Significant carryover of {is_name} was observed in blank biological matrix "
            f"after ULOQ injection, {fig_ref}. High-concentration samples should be considered "
            f"when analyzing {analyte_name} with this method.",
        )
    if rows:
        r0 = rows[0]
        ac = r0.get("figure_AC_rel")
        isf = r0.get("figure_IS_rel")
        figs = []
        chrom = t(output_language, "谱图", " chromatogram")
        if ac:
            figs.append({"src": str(ac), "label": f"{analyte_name}{chrom}"})
        if isf:
            figs.append({"src": str(isf), "label": f"{is_name}{chrom}"})
        if figs:
            out["figure"] = {
                "items": figs,
                "caption": t(
                    output_language,
                    f"图3 定量上限进样后{analyte_name}与{is_name}的MRM色谱图",
                    f"Figure 3 MRM chromatograms of {analyte_name} and {is_name} after ULOQ injection",
                ),
            }
    return out


def _sec14_dilution(
    batch1: Optional[Dict[str, Any]],
    analyte_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到稀释QC数据。", "Dilution QC data not found."),
        "table_rows": [],
    }
    if not batch1:
        return out
    dqc = batch1.get("dqc") or {}
    ap = bool(dqc.get("accuracy_pass")) if dqc.get("accuracy_pass") is not None else False
    pp = bool(dqc.get("precision_pass")) if dqc.get("precision_pass") is not None else False
    tbl_ref = _as_table_ref(output_language, 2)
    if ap and pp:
        out["result_text"] = t(
            output_language,
            f"经稀释的{analyte_name}样品测定后平均准确度在85-115%范围，精密度小于15%，{tbl_ref}。"
            f"表明所建立的方法适用于稀释后的{analyte_name}样品。",
            f"Diluted {analyte_name} samples showed mean accuracy within 85–115% and precision <15%, "
            f"{tbl_ref}. The method is suitable for diluted {analyte_name} samples.",
        )
    elif (not ap) and (not pp):
        out["result_text"] = t(
            output_language,
            f"经稀释的{analyte_name}样品测定后平均准确度超过85-115%范围，精密度超过15%范围，{tbl_ref}。"
            f"表明所建立的方法不适用于稀释后的{analyte_name}样品。",
            f"Diluted {analyte_name} samples exceeded 85–115% accuracy and 15% precision limits, "
            f"{tbl_ref}. The method is not suitable for diluted {analyte_name} samples.",
        )
    elif not ap:
        out["result_text"] = t(
            output_language,
            f"经稀释的{analyte_name}样品测定后平均准确度超过85-115%范围，{tbl_ref}。"
            f"表明所建立的方法不适用于稀释后的{analyte_name}样品。",
            f"Diluted {analyte_name} samples exceeded the 85–115% accuracy range, {tbl_ref}. "
            f"The method is not suitable for diluted {analyte_name} samples.",
        )
    else:
        out["result_text"] = t(
            output_language,
            f"经稀释的{analyte_name}样品测定后精密度超过15%范围，{tbl_ref}。"
            f"表明所建立的方法不适用于稀释后的{analyte_name}样品。",
            f"Diluted {analyte_name} samples exceeded the 15% precision limit, {tbl_ref}. "
            f"The method is not suitable for diluted {analyte_name} samples.",
        )
    rows = dqc.get("table") or []
    bvals = [_to_float(r.get("back_str")) for r in rows]
    bvals = [v for v in bvals if v == v]
    back_range = "—" if not bvals else f"{min(bvals):.2f}-{max(bvals):.2f}"
    nom = rows[0].get("nominal_ug_ml_str") if rows else "—"
    out["table_rows"] = [{
        "type": t(output_language, "稀释QC", "Dilution\u00a0QC"),
        "nominal": nom if nom else "—",
        "back_range": back_range,
        "accuracy_mean": str(dqc.get("accuracy_mean_str") or "—"),
        "precision_cv": str(dqc.get("precision_cv_str") or "—"),
    }]
    return out


def _build_matrix_rows(
    matrix_spike: Dict[str, Any],
    output_language: str = "zh",
) -> Tuple[List[Dict[str, str]], List[str], List[str]]:
    sample_rows = matrix_spike.get("sample_table") or []
    precision_rows = matrix_spike.get("precision_table") or []
    prec_map: Dict[Tuple[str, str], float] = {}
    for r in precision_rows:
        k = (str(r.get("source_zh") or ""), str(r.get("nominal_str") or ""))
        prec_map[k] = _to_float(r.get("cv_str"))
    grp: Dict[Tuple[str, str], Dict[str, List[float]]] = {}
    for r in sample_rows:
        k = (str(r.get("source_zh") or ""), str(r.get("nominal_str") or ""))
        grp.setdefault(k, {"back": [], "acc": []})
        b = _to_float(r.get("back_str"))
        a = _to_float(r.get("accuracy_str"))
        if b == b:
            grp[k]["back"].append(b)
        if a == a:
            grp[k]["acc"].append(a)
    # 表3「QC类型」优先展示等级标签（LQC/HQC/MQC），不直接展示浓度值。
    # 规则：当可解析的标示浓度有 2 或 3 档时，按升序映射为 LQC/HQC 或 LQC/MQC/HQC；
    # 其余情况保持原值，避免误映射。
    nominal_label_by_float: Dict[float, str] = {}
    nominal_floats: List[float] = []
    for _, nominal in grp.keys():
        n = _to_float(nominal)
        if n == n:
            nominal_floats.append(n)
    uniq_nom = sorted(set(nominal_floats))
    if len(uniq_nom) == 2:
        nominal_label_by_float = {uniq_nom[0]: "LQC", uniq_nom[1]: "HQC"}
    elif len(uniq_nom) == 3:
        nominal_label_by_float = {uniq_nom[0]: "LQC", uniq_nom[1]: "MQC", uniq_nom[2]: "HQC"}
    table_rows: List[Dict[str, str]] = []
    acc_fail_sources: List[str] = []
    prec_fail_sources: List[str] = []
    qc_order = {"LQC": 0, "HQC": 1, "MQC": 2, "LLOQ": 3}
    for (src, nominal), vals in sorted(grp.items(), key=lambda x: (x[0][0], x[0][1])):
        src_text = str(src or "")
        m_src_qc = re.match(r"^(.*?)-\s*(LLOQ|LQC|MQC|HQC|QC\d+)\s*$", src_text, flags=re.IGNORECASE)
        if m_src_qc:
            src_base = (m_src_qc.group(1) or "").strip()
            src_qc = (m_src_qc.group(2) or "").upper()
        else:
            src_base = src_text
            src_qc = ""
        bks = vals["back"]
        acs = vals["acc"]
        back_s = "—" if not bks else f"{min(bks):.2f}-{max(bks):.2f}"
        acc_s = "—" if not acs else f"{min(acs):.2f}-{max(acs):.2f}"
        acc_ok = bool(acs) and all(85.0 <= x <= 115.0 for x in acs)
        cv = prec_map.get((src, nominal), float("nan"))
        prec_ok = (cv == cv) and (cv <= 15.0)
        if not acc_ok:
            acc_fail_sources.append(src_base)
        if not prec_ok:
            prec_fail_sources.append(src_base)
        nominal_f = _to_float(nominal)
        nominal_display = (
            nominal_label_by_float.get(nominal_f, nominal) if nominal_f == nominal_f else nominal
        )
        if src_qc:
            nominal_display = src_qc
        matrix_display = _matrix_display_src_base(src_base, output_language)
        qc_type = f"{matrix_display}\u00a0{nominal_display}"
        table_rows.append({
            "matrix": matrix_display,
            "nominal": str(nominal_display),
            "qc_type": qc_type,
            "real_nominal": ("—" if nominal_f != nominal_f else f"{nominal_f:.2f}"),
            "back_range": back_s,
            "accuracy_range": acc_s,
            "precision_cv": ("—" if cv != cv else f"{cv:.2f}"),
        })
    def _matrix_nominal_sort_key(row: Dict[str, str]) -> Tuple[Any, int, str]:
        matrix = str(row.get("matrix") or "")
        nominal = str(row.get("nominal") or "").upper()
        m = re.search(r"(\d+)", matrix)
        matrix_idx = int(m.group(1)) if m else 10**9
        qrank = qc_order.get(nominal, 99)
        return (matrix_idx, matrix, qrank, nominal)

    table_rows.sort(key=_matrix_nominal_sort_key)
    return table_rows, _uniq(acc_fail_sources), _uniq(prec_fail_sources)


def _sec15_matrix_effect(
    batch2: Optional[Dict[str, Any]],
    analyte_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到基质效应数据。", "Matrix effect data not found."),
        "table_rows": [],
    }
    if not batch2:
        return out
    mx = batch2.get("matrix_spike") or {}
    rows, acc_fail, prec_fail = _build_matrix_rows(mx, output_language)
    out["table_rows"] = rows
    tbl_ref = _as_table_ref(output_language, 3)
    join_sep = "、" if normalize_lang(output_language) != "en" else ", "
    if rows and not acc_fail and not prec_fail:
        out["result_text"] = t(
            output_language,
            f"生物基质1-6中{analyte_name}测定后的准确度均在85-115%范围，精密度均小于15%，{tbl_ref}。"
            f"表明各种生物基质对{analyte_name}的测定均无明显基质效应干扰，所建立的方法适用于{analyte_name}的测定。",
            f"Across biological matrices 1–6, {analyte_name} showed accuracy within 85–115% "
            f"and precision <15%, {tbl_ref}. No significant matrix effect was observed; "
            f"the method is suitable for {analyte_name}.",
        )
        return out
    if acc_fail and prec_fail:
        x = join_sep.join(_uniq(acc_fail + prec_fail))
        out["result_text"] = t(
            output_language,
            f"生物基质[{x}]中{analyte_name}测定后的准确度超过85-115%范围，生物基质[{x}]中{analyte_name}的精密度超过15%范围，{tbl_ref}。"
            f"表明生物基质[{x}]对{analyte_name}的测定存在基质效应干扰，所建立的方法不适用于某些特定基质中{analyte_name}的测定。",
            f"For biological matrix [{x}], {analyte_name} exceeded 85–115% accuracy and 15% precision, "
            f"{tbl_ref}. Matrix effect was observed; the method may not be suitable for "
            f"{analyte_name} in certain matrices.",
        )
    elif acc_fail:
        x = join_sep.join(acc_fail)
        out["result_text"] = t(
            output_language,
            f"生物基质[{x}]中{analyte_name}测定后的准确度超过85-115%范围，{tbl_ref}。"
            f"表明生物基质[{x}]对{analyte_name}的测定存在基质效应干扰，所建立的方法不适用于某些特定基质中{analyte_name}的测定。",
            f"For biological matrix [{x}], {analyte_name} exceeded the 85–115% accuracy range, "
            f"{tbl_ref}. Matrix effect was observed; the method may not be suitable for "
            f"{analyte_name} in certain matrices.",
        )
    elif prec_fail:
        x = join_sep.join(prec_fail)
        out["result_text"] = t(
            output_language,
            f"生物基质[{x}]中{analyte_name}测定后的精密度超过15%范围，{tbl_ref}。"
            f"表明生物基质[{x}]对{analyte_name}的测定存在基质效应干扰，所建立的方法不适用于某些特定基质中{analyte_name}的测定。",
            f"For biological matrix [{x}], {analyte_name} exceeded the 15% precision limit, "
            f"{tbl_ref}. Matrix effect was observed; the method may not be suitable for "
            f"{analyte_name} in certain matrices.",
        )
    return out


def _collect_qc_stats(sample_rows: List[Dict[str, Any]], level_key: str) -> Dict[str, Dict[str, Any]]:
    grp: Dict[str, Dict[str, Any]] = {}
    for r in sample_rows:
        lvl = str(r.get(level_key) or "").strip()
        if not lvl:
            continue
        g = grp.setdefault(lvl, {"nom": [], "back": [], "acc": []})
        n = _to_float(r.get("nominal_str"))
        b = _to_float(r.get("back_str"))
        a = _to_float(r.get("accuracy_str"))
        if n == n:
            g["nom"].append(n)
        if b == b:
            g["back"].append(b)
        if a == a:
            g["acc"].append(a)
    return grp


def _cv(vals: List[float]) -> float:
    if len(vals) < 2:
        return float("nan")
    m = sum(vals) / len(vals)
    if m == 0:
        return float("nan")
    var = sum((x - m) ** 2 for x in vals) / (len(vals) - 1)
    return (var ** 0.5) / m * 100.0


def _qc_level_name(level: str, output_language: str = "zh") -> str:
    mapping = {
        "LLOQ": ("定量下限", "LLOQ"),
        "LQC": ("低浓度", "low-concentration"),
        "MQC": ("中浓度", "mid-concentration"),
        "HQC": ("高浓度", "high-concentration"),
    }
    pair = mapping.get(level)
    if pair:
        return t(output_language, pair[0], pair[1])
    return level


def _sec16_from_rows(
    *,
    sample_rows: List[Dict[str, Any]],
    level_key: str,
    period_label: str,
    table_no: int,
    analyte_name: str,
    output_language: str = "zh",
    precision_limit: float = 15.0,
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到可计算数据。", "No calculable data found."),
        "table_rows": [],
    }
    grp = _collect_qc_stats(sample_rows, level_key)
    ordered = ["LLOQ", "LQC", "MQC", "HQC"]
    acc_fail_lloq = False
    acc_fail_levels_other: List[str] = []
    prec_fail_levels: List[str] = []
    for lv in ordered:
        g = grp.get(lv)
        if not g:
            continue
        b = g["back"]
        a = g["acc"]
        n = g["nom"]
        cv = _cv(b)
        if lv == "LLOQ":
            acc_ok = bool(a) and all(80.0 <= x <= 120.0 for x in a)
        else:
            acc_ok = bool(a) and all(85.0 <= x <= 115.0 for x in a)
        prec_ok = (cv == cv) and (cv <= precision_limit)
        if not acc_ok:
            if lv == "LLOQ":
                acc_fail_lloq = True
            else:
                acc_fail_levels_other.append(_qc_level_name(lv, output_language))
        if not prec_ok:
            prec_fail_levels.append(_qc_level_name(lv, output_language))
        out["table_rows"].append({
            "qc": lv,
            "nominal": ("—" if not n else f"{sum(n)/len(n):.2f}"),
            "back_range": ("—" if not b else f"{min(b):.2f}-{max(b):.2f}"),
            "accuracy_range": ("—" if not a else f"{min(a):.2f}-{max(a):.2f}"),
            "precision_cv": ("—" if cv != cv else f"{cv:.2f}"),
        })
    tbl_ref = _as_table_ref(output_language, table_no)
    join_sep = "、" if normalize_lang(output_language) != "en" else ", "
    if out["table_rows"] and (not acc_fail_lloq) and (not acc_fail_levels_other) and (not prec_fail_levels):
        out["result_text"] = t(
            output_language,
            f"{analyte_name}定量下限样品的{period_label}准确度在80-120%范围，{period_label}精密度小于15%，"
            f"低、中、高浓度样品的{period_label}准确度均在85-115%范围，{period_label}精密度均小于15%，{tbl_ref}。"
            f"表明所建立的方法满足{analyte_name}测定{period_label}准确度和精密度的要求。",
            f"{analyte_name} LLOQ samples showed {period_label} accuracy within 80–120% and "
            f"{period_label} precision <15%; low-, mid-, and high-QC samples showed {period_label} "
            f"accuracy within 85–115% and {period_label} precision <15%, {tbl_ref}. "
            f"The method meets {period_label} accuracy and precision requirements for {analyte_name}.",
        )
    elif (acc_fail_lloq or acc_fail_levels_other) and prec_fail_levels:
        acc_parts: List[str] = []
        if acc_fail_lloq:
            acc_parts.append(
                t(
                    output_language,
                    f"{analyte_name}定量下限样品的{period_label}准确度超过了80-120%范围",
                    f"{analyte_name} LLOQ samples exceeded the 80–120% {period_label} accuracy range",
                )
            )
        if acc_fail_levels_other:
            lv_txt = join_sep.join(_uniq(acc_fail_levels_other))
            acc_parts.append(
                t(
                    output_language,
                    f"{lv_txt}样品{period_label}准确度超过了85-115%范围",
                    f"{lv_txt} samples exceeded the 85–115% {period_label} accuracy range",
                )
            )
        prec_parts = join_sep.join(_uniq(prec_fail_levels))
        acc_join = "，".join(acc_parts) if normalize_lang(output_language) != "en" else "; ".join(acc_parts)
        out["result_text"] = (
            acc_join
            + t(
                output_language,
                f"，{prec_parts}样品{period_label}精密度超过了15%的范围，{tbl_ref}。"
                f"表明所建立的方法不满足{analyte_name}测定{period_label}准确度和精密度的要求。",
                f"; {prec_parts} samples exceeded the 15% {period_label} precision limit, {tbl_ref}. "
                f"The method does not meet {period_label} accuracy and precision requirements for {analyte_name}.",
            )
        )
    elif acc_fail_lloq or acc_fail_levels_other:
        acc_parts2: List[str] = []
        if acc_fail_lloq:
            acc_parts2.append(
                t(
                    output_language,
                    f"{analyte_name}定量下限样品的{period_label}准确度超过了80-120%范围",
                    f"{analyte_name} LLOQ samples exceeded the 80–120% {period_label} accuracy range",
                )
            )
        if acc_fail_levels_other:
            lv_txt = join_sep.join(_uniq(acc_fail_levels_other))
            acc_parts2.append(
                t(
                    output_language,
                    f"{lv_txt}样品{period_label}准确度超过了85-115%范围",
                    f"{lv_txt} samples exceeded the 85–115% {period_label} accuracy range",
                )
            )
        acc_join2 = "，".join(acc_parts2) if normalize_lang(output_language) != "en" else "; ".join(acc_parts2)
        out["result_text"] = (
            acc_join2
            + t(
                output_language,
                f"，{tbl_ref}。表明所建立的方法不满足{analyte_name}测定{period_label}准确度和精密度的要求。",
                f"; {tbl_ref}. The method does not meet {period_label} accuracy and precision "
                f"requirements for {analyte_name}.",
            )
        )
    elif prec_fail_levels:
        lv = join_sep.join(_uniq(prec_fail_levels))
        out["result_text"] = t(
            output_language,
            f"{analyte_name}{lv}样品{period_label}精密度超过了15%的范围，{tbl_ref}。"
            f"表明所建立的方法不满足{analyte_name}测定{period_label}准确度和精密度的要求。",
            f"{analyte_name} {lv} samples exceeded the 15% {period_label} precision limit, {tbl_ref}. "
            f"The method does not meet {period_label} accuracy and precision requirements for {analyte_name}.",
        )
    return out


def _sec17_display(
    sec: Dict[str, Any],
    title: str,
    table_no: int,
    analyte_name: str,
    *,
    subject_label: Optional[str] = None,
    output_language: str = "zh",
) -> Dict[str, Any]:
    out = {
        "result_text": t(output_language, "未找到可用数据。", "No usable data found."),
        "table_rows": [],
    }
    smp = sec.get("merged_sample_table") or []
    prs = sec.get("merged_precision_rows") or []
    prec_map = {str(r.get("qc_level")): _to_float(r.get("precision_cv_str")) for r in prs}
    grp = _collect_qc_stats(smp, "qc_level")
    acc_fail = False
    prec_fail = False
    for lv in ("LQC", "HQC"):
        g = grp.get(lv)
        if not g:
            continue
        n = g["nom"]
        b = g["back"]
        a = g["acc"]
        cv = prec_map.get(lv, float("nan"))
        acc_ok = bool(a) and all(85.0 <= x <= 115.0 for x in a)
        prec_ok = (cv == cv) and (cv <= 15.0)
        acc_fail = acc_fail or (not acc_ok)
        prec_fail = prec_fail or (not prec_ok)
        out["table_rows"].append({
            "qc": lv,
            "nominal": ("—" if not n else f"{sum(n)/len(n):.2f}"),
            "back_range": ("—" if not b else f"{min(b):.2f}-{max(b):.2f}"),
            "accuracy_range": ("—" if not a else f"{min(a):.2f}-{max(a):.2f}"),
            "precision_cv": ("—" if cv != cv else f"{cv:.2f}"),
        })
    subject = (
        subject_label
        or t(output_language, f"{analyte_name}的{title}样品", f"{analyte_name} {title} samples")
    ).strip()
    tbl_ref = _as_table_ref(output_language, table_no)
    if out["table_rows"] and (not acc_fail) and (not prec_fail):
        out["result_text"] = t(
            output_language,
            f"{subject}测定准确度均在85-115%范围，精密度均小于15%，{tbl_ref}。"
            f"表明{subject}仍具有稳定性。",
            f"{subject.capitalize()} showed accuracy within 85–115% and precision <15%, {tbl_ref}. "
            f"{subject.capitalize()} remained stable under the tested conditions.",
        )
    elif acc_fail and prec_fail:
        out["result_text"] = t(
            output_language,
            f"{subject}测定准确度超过了85-115%范围，精密度超过了15%的范围，{tbl_ref}。"
            f"表明{subject}不具有稳定性。",
            f"{subject.capitalize()} exceeded 85–115% accuracy and 15% precision, {tbl_ref}. "
            f"{subject.capitalize()} was not stable under the tested conditions.",
        )
    elif acc_fail:
        out["result_text"] = t(
            output_language,
            f"{subject}测定准确度超过了85-115%范围，{tbl_ref}。"
            f"表明{subject}不具有稳定性。",
            f"{subject.capitalize()} exceeded the 85–115% accuracy range, {tbl_ref}. "
            f"{subject.capitalize()} was not stable under the tested conditions.",
        )
    elif prec_fail:
        out["result_text"] = t(
            output_language,
            f"{subject}测定精密度超过了15%的范围，{tbl_ref}。"
            f"表明{subject}不具有稳定性。",
            f"{subject.capitalize()} exceeded the 15% precision limit, {tbl_ref}. "
            f"{subject.capitalize()} was not stable under the tested conditions.",
        )
    return out


def _qc_nominal_from_inbatch_batches(
    batches: List[Optional[Dict[str, Any]]],
    *,
    unit: str,
) -> Dict[str, str]:
    """从任一批次的批次内 QC 汇总表读取 LLOQ/LQC/MQC/HQC 标示浓度（优先 Batch2，其次 Batch1/Batch3）。"""
    out = {"LLOQ": "—", "LQC": "—", "MQC": "—", "HQC": "—"}
    u = display_concentration_unit(unit)
    for batch in batches:
        if not batch:
            continue
        ib = batch.get("inbatch_qc") or {}
        smp = ib.get("merged_sample_table") or []
        if not smp:
            continue
        grp = _collect_qc_stats(smp, "qc_level")
        for lv in out.keys():
            if out[lv] != "—":
                continue
            g = grp.get(lv)
            if not g:
                continue
            n = g.get("nom") or []
            if n:
                out[lv] = f"{sum(n) / len(n):.2f} {u}"
        if all(v != "—" for v in out.values()):
            break
    return out


def _qc_nominal_from_symbol_map(
    symbol_map: Dict[str, Dict[str, str]],
    *,
    unit: str,
) -> Dict[str, str]:
    """从方法学输入模板 symbol_map 读取 QC 浓度（多待测物 patch 或单待测物模板）。"""
    out = {"LLOQ": "—", "LQC": "—", "MQC": "—", "HQC": "—"}
    u = display_concentration_unit(unit)
    key_groups = {
        "LLOQ": ("LLOQ", "LLQC", "最低定量限", "LLOQ concentration"),
        "LQC": ("LQC", "低质控浓度", "LQC concentration", "LQC_AC"),
        "MQC": ("MQC", "中质控浓度", "MQC concentration", "MQC_AC"),
        "HQC": ("HQC", "高质控浓度", "HQC concentration", "HQC_AC"),
    }
    for lv, keys in key_groups.items():
        raw = _tpl_value_first(symbol_map, keys, "").strip()
        if not raw or raw == "—":
            continue
        val = _to_float(raw)
        if val == val:
            out[lv] = f"{val:.2f} {u}"
        else:
            out[lv] = f"{raw} {u}".strip()
    return out


def _merge_qc_nominal_maps(*maps: Dict[str, str]) -> Dict[str, str]:
    out = {"LLOQ": "—", "LQC": "—", "MQC": "—", "HQC": "—"}
    for m in maps:
        for lv in out.keys():
            if out[lv] == "—" and m.get(lv) not in (None, "", "—"):
                out[lv] = str(m[lv])
    return out


def _qc_nominal_from_batch2(batch2: Optional[Dict[str, Any]], *, unit: str) -> Dict[str, str]:
    """兼容旧调用：仅 Batch2。"""
    return _qc_nominal_from_inbatch_batches([batch2], unit=unit)


def _derive_biomatrix_text(
    batch1: Optional[Dict[str, Any]],
    output_language: str = "zh",
) -> str:
    if not batch1:
        return t(output_language, "人血浆1-6", "Human plasma 1–6")
    sel = batch1.get("selectivity") or {}
    rows = sel.get("table") or []
    n = len(rows)
    if n <= 1:
        return t(output_language, "人血浆1-1", "Human plasma 1-1")
    return t(output_language, f"人血浆1-{n}", f"Human plasma 1-{n}")


def _format_overview_dilution_text(
    *,
    dqc_nom: str,
    dilution_factor: str,
    dqc_post_ug: float,
    output_language: str = "zh",
    concentration_unit: str = DEFAULT_METHODOLOGY_CONC_UNIT,
) -> str:
    unit = display_concentration_unit(concentration_unit)
    fac_f = _to_float(dilution_factor)
    if (
        dilution_factor
        and fac_f == fac_f
        and fac_f > 0
        and dqc_post_ug == dqc_post_ug
        and dqc_post_ug >= 0
    ):
        pre_ug = dqc_post_ug * fac_f
        pre_str = _fmt(pre_ug, 2)
        if pre_str != "—":
            return t(
                output_language,
                f"{pre_str} {unit}稀释{dilution_factor}倍",
                f"{pre_str} {unit} at {dilution_factor}-fold dilution",
            )
        if dqc_nom != "—":
            return t(
                output_language,
                f"{dqc_nom}稀释{dilution_factor}倍",
                f"{dqc_nom} at {dilution_factor}-fold dilution",
            )
        return t(
            output_language,
            f"稀释{dilution_factor}倍",
            f"{dilution_factor}-fold dilution",
        )
    if dqc_nom != "—" and dilution_factor:
        return t(
            output_language,
            f"{dqc_nom}稀释{dilution_factor}倍",
            f"{dqc_nom} at {dilution_factor}-fold dilution",
        )
    if dqc_nom != "—":
        return dqc_nom
    if dilution_factor:
        return t(
            output_language,
            f"稀释{dilution_factor}倍",
            f"{dilution_factor}-fold dilution",
        )
    return "—"


def _build_overview(
    *,
    symbol_map: Dict[str, Dict[str, str]],
    batch1: Optional[Dict[str, Any]],
    batch2: Optional[Dict[str, Any]],
    linear_ref: Optional[Dict[str, Any]],
    analyte_raw: str,
    is_raw: str,
    output_language: str = "zh",
    batch3: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    analyte_name = _extract_name(analyte_raw, "待测物")
    is_name = _extract_name(is_raw, "内标物")
    unit = concentration_unit_from_symbol_map(symbol_map)
    lloq, linear_range = _linear_lloq_range_from_batch(linear_ref)
    linear_equation = str((linear_ref or {}).get("equation") or "").strip() or "Y = a × X + b"
    qc_nom = _merge_qc_nominal_maps(
        _qc_nominal_from_inbatch_batches([batch2, batch1, batch3], unit=unit),
        _qc_nominal_from_symbol_map(symbol_map, unit=unit),
    )
    dqc_nom = "—"
    dilution_factor = ""
    dqc_post_ug = float("nan")
    if batch1:
        dqc = batch1.get("dqc") or {}
        dqc_table = dqc.get("table") or []
        if dqc_table:
            nom_raw = str(dqc_table[0].get("nominal_ug_ml_str") or "").strip()
            if nom_raw and nom_raw != "—":
                dqc_nom = f"{nom_raw} {unit}"
                dqc_post_ug = _to_float(nom_raw)
        dilution_factor = _extract_dilution_factor_from_dqc(dqc)
    dilution_text = _format_overview_dilution_text(
        dqc_nom=dqc_nom,
        dilution_factor=dilution_factor,
        dqc_post_ug=dqc_post_ug,
        output_language=output_language,
        concentration_unit=unit,
    )
    weight = _compact_linear_weight_symbol(
        (linear_ref or {}).get("selected_sample_weight"),
        output_language,
    )
    stab_analyte = (analyte_raw or analyte_name).strip()
    short_stab_zh = f"{stab_analyte}储备液在室温放置12 h后"
    short_stab_en = f"{stab_analyte} stock solution after 12 h at room temperature"
    freeze_stab_zh = f"{stab_analyte}生物样品在-70℃冰箱反复冻融3次后"
    freeze_stab_en = (
        f"{stab_analyte} biological samples after 3 freeze-thaw cycles at -70°C"
    )
    long_stab_zh = f"{stab_analyte}储备液在4℃冰箱放置1个月后"
    long_stab_en = f"{stab_analyte} stock solution after 1 month at 4°C"
    matrix_text = _tpl_value_first(symbol_map, ("Matrix", "生物基质"), "—")
    if matrix_text == "—":
        matrix_text = _derive_biomatrix_text(batch1, output_language)
    rows_21 = [
        {"k": t(output_language, "生物基质", "Matrix"), "v": matrix_text},
        {
            "k": t(output_language, "抗凝剂", "Anticoagulant"),
            "v": _tpl_value_first(symbol_map, ("Anticoagulant", "生物基质抗凝剂"), "—"),
        },
        {
            "k": t(output_language, "生物基质来源", "Matrix source"),
            "v": _tpl_value_first(symbol_map, ("Matrix_source", "生物基质来源"), "—"),
        },
    ]
    analyte_pair_v, is_pair_v = _overview_ion_pair_rows(symbol_map, output_language)
    rows_22 = [
        {"k": t(output_language, "待测物", "Analyte"), "v": analyte_raw or analyte_name},
        {"k": t(output_language, "待测物母子离子对", "Analyte MRM transition"), "v": analyte_pair_v},
        {"k": t(output_language, "内标物", "Internal standard"), "v": is_raw or is_name},
        {"k": t(output_language, "内标物母子离子对", "IS MRM transition"), "v": is_pair_v},
    ]
    rows_23 = [
        {
            "k": t(output_language, "样品前处理方法", "Sample preparation"),
            "v": _tpl_value_first(symbol_map, ("Preparation_method", "样品前处理方法"), "—"),
        },
        {"k": t(output_language, "分析仪器", "Instrument"), "v": _tpl_value_first(symbol_map, ("Instrument", "分析仪器"), "—")},
        {"k": t(output_language, "分析方法", "Method"), "v": _tpl_value_first(symbol_map, ("Method", "分析方法"), "LC-MS/MS")},
        {
            "k": t(output_language, "分析软件", "Software"),
            "v": _tpl_value_first(
                symbol_map,
                ("Software", "分析软件"),
                t(output_language, "DeepMS@Agent（V1.0）", "DeepMS@Agent (V1.0)"),
            ),
        },
        {"k": t(output_language, "离子化方式", "Ionization mode"), "v": _tpl_value_first(symbol_map, ("Mode", "离子化方式"), "—")},
        {"k": t(output_language, "扫描方式", "Scan mode"), "v": _tpl_value_first(symbol_map, ("Scan_mode", "扫描方式"), "—")},
        {"k": t(output_language, "色谱柱型号", "Column"), "v": _tpl_value_first(symbol_map, ("Column", "色谱柱型号"), "—")},
        *(
            [
                {
                    "k": t(output_language, "预柱型号及所用批号", "Guard column"),
                    "v": _tpl_value_first(symbol_map, ("Guard_column", "预柱型号及所用批号"), "—"),
                }
            ]
            if _symbol_map_has_content(symbol_map, ("Guard_column", "预柱型号及所用批号", "Guard column"))
            else []
        ),
        {"k": t(output_language, "流动相", "Mobile phase"), "v": _tpl_value_first(symbol_map, ("Mobile_phase", "流动相"), "—")},
        {
            "k": t(output_language, "洗脱程序", "Elution program"),
            "v": _tpl_value_first(
                symbol_map,
                ("Elution_program", "洗脱程序", "Elution program"),
                "—",
            ),
        },
        {"k": t(output_language, "流速", "Flow rate"), "v": _tpl_value_first(symbol_map, ("Flow_rate", "流速"), "—")},
        {"k": t(output_language, "柱温", "Column temperature"), "v": _tpl_value_first(symbol_map, ("Temperature", "柱温"), "—")},
        {"k": t(output_language, "进样量", "Injection volume"), "v": _tpl_value_first(symbol_map, ("Injection_volume", "进样量"), "—")},
    ]
    if _symbol_map_has_content(symbol_map, ("Quantification_index", "定量指标", "Quantification index")):
        rows_23.append(
            {
                "k": t(output_language, "定量指标", "Quantification index"),
                "v": _tpl_value_first(symbol_map, ("Quantification_index", "定量指标", "Quantification index"), "—"),
            }
        )
    rows_23.extend(
        [
        {"k": t(output_language, "回归方程", "Regression equation"), "v": linear_equation},
        {"k": t(output_language, "权重系数", "Weighting"), "v": weight},
        {"k": quant_term(output_language, "linear_range"), "v": f"{linear_range} {unit}" if linear_range != "—" else "—"},
        {"k": t(output_language, "最低定量限（LLOQ）", "LLOQ"), "v": f"{lloq} {unit}" if lloq != "—" else "—"},
        {"k": t(output_language, "低质控浓度（LQC）", "LQC concentration"), "v": qc_nom["LQC"]},
        {"k": t(output_language, "中质控浓度（MQC）", "MQC concentration"), "v": qc_nom["MQC"]},
        {"k": t(output_language, "高质控浓度（HQC）", "HQC concentration"), "v": qc_nom["HQC"]},
        {"k": t(output_language, "稀释倍数", "Dilution factor"), "v": dilution_text},
        ]
    )
    if methodology_batch3_present(batch3):
        for kind, sym_keys, fb_zh, fb_en in (
            ("short_term_room", ("Short_term_stability", "短期室温稳定性", "Short-term room-temperature stability"), short_stab_zh, short_stab_en),
            ("freeze_thaw", ("Freeze_thaw_stability", "冻融稳定性", "Freeze–thaw stability"), freeze_stab_zh, freeze_stab_en),
            ("long_term_storage", ("Long_term_stability", "长期储存稳定性", "Long-term storage stability"), long_stab_zh, long_stab_en),
        ):
            if not _symbol_map_has_content(symbol_map, sym_keys):
                continue
            rows_23.append(
                {
                    "k": overview_stability_row_label(output_language, kind),
                    "v": _overview_stability_cell_value(
                        symbol_map,
                        sym_keys[:2],
                        stab_analyte,
                        output_language,
                        fallback_zh=fb_zh,
                        fallback_en=fb_en,
                    ),
                }
            )
    return {
        "rows_11": [
            {
                "k": t(output_language, "指导原则", "Guideline"),
                "v": t(
                    output_language,
                    "ICH指导原则：《M10：生物分析方法验证及样品分析》",
                    "ICH Guideline: M10 Bioanalytical Method Validation and Study Sample Analysis",
                ),
            },
            {
                "k": t(output_language, "方法学验证指标", "Validation parameters"),
                "v": methodology_validation_indicators_text(output_language),
            },
        ],
        "rows_21": rows_21,
        "rows_22": rows_22,
        "rows_23": rows_23,
        "analyte_name": analyte_name,
        "is_name": is_name,
    }


def _merge_symbol_map(
    base: Dict[str, Dict[str, str]],
    override: Optional[Dict[str, Dict[str, str]]],
) -> Dict[str, Dict[str, str]]:
    if not override:
        return base
    merged = dict(base)
    for key, rec in override.items():
        if not isinstance(rec, dict):
            continue
        merged[key] = {**(merged.get(key) or {}), **rec}
    return merged


def build_methodology_report_overview(
    *,
    batches: List[Dict[str, Any]],
    work_dir: Path,
    output_language: str = "zh",
    analyte_raw: Optional[str] = None,
    is_raw: Optional[str] = None,
    symbol_map_override: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """组装完整/多待测物报告共用的「方法学验证基本信息」概述表。"""
    b1 = _get_batch(batches, "Batch1")
    b2 = _get_batch(batches, "Batch2")
    b3 = _get_batch(batches, "Batch3")
    linear_ref = b1 or (batches[0] if batches else None)
    template_json = _load_input_template_json(work_dir, output_language=output_language)
    symbol_map = _merge_symbol_map(
        _supplement_symbol_map_from_xlsx(
            work_dir, _tpl_symbol_map(template_json), output_language, template_json=template_json
        ),
        symbol_map_override,
    )
    if analyte_raw is None:
        analyte_raw = _tpl_value_first(
            symbol_map,
            ("Analyte", "待测物"),
            t(output_language, "待测物", "Analyte"),
        )
    if is_raw is None:
        is_raw = _tpl_value_first(
            symbol_map,
            ("IS", "内标物"),
            t(output_language, "内标物", "Internal standard"),
        )
    return _build_overview(
        symbol_map=symbol_map,
        batch1=b1,
        batch2=b2,
        batch3=b3,
        linear_ref=linear_ref,
        analyte_raw=analyte_raw,
        is_raw=is_raw,
        output_language=output_language,
    )


def _methodology_overview_analyte_specific_labels(output_language: str) -> frozenset[str]:
    labels = [
        t(output_language, "回归方程", "Regression equation"),
        t(output_language, "权重系数", "Weighting"),
        quant_term(output_language, "linear_range"),
        t(output_language, "最低定量限（LLOQ）", "LLOQ"),
        t(output_language, "低质控浓度（LQC）", "LQC concentration"),
        t(output_language, "中质控浓度（MQC）", "MQC concentration"),
        t(output_language, "高质控浓度（HQC）", "HQC concentration"),
        t(output_language, "稀释倍数", "Dilution factor"),
    ]
    for kind in ("short_term_room", "freeze_thaw", "long_term_storage"):
        labels.append(overview_stability_row_label(output_language, kind))
    return frozenset(labels)


def _is_empty_overview_value(value: Any) -> bool:
    text = str(value or "").strip()
    return text in {"", "—", "-", "None", "none", "N/A", "n/a"}


def _overview_kv_rows_to_label_value(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        k = str(r.get("k") or r.get("label") or "").strip()
        v = str(r.get("v") or r.get("value") or "").strip()
        if not k or _is_empty_overview_value(v):
            continue
        out.append({"label": k, "value": v if v else "—"})
    return out


def build_methodology_multicompound_study_overview_context(
    *,
    overview: Dict[str, Any],
    study: Any,
    validation_parameters: Optional[str] = None,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """多待测物方法学：study 级共享概述（指导原则、基质、仪器等）。"""
    analyte_specific = _methodology_overview_analyte_specific_labels(output_language)
    validation_label = t(output_language, "方法学验证指标", "Validation parameters")
    rows_11 = []
    for r in overview.get("rows_11") or []:
        rr = dict(r)
        if str(rr.get("k") or "") == validation_label and str(validation_parameters or "").strip():
            rr["v"] = str(validation_parameters).strip()
        rows_11.append(rr)
    shared_rows_23 = [
        r for r in (overview.get("rows_23") or []) if str(r.get("k") or "") not in analyte_specific
    ]
    shared_rows = (
        _overview_kv_rows_to_label_value(rows_11)
        + _overview_kv_rows_to_label_value(overview.get("rows_21") or [])
        + _overview_kv_rows_to_label_value(shared_rows_23)
    )
    analytes = list(getattr(study, "analytes", ()) or ())
    names = "、".join(a.name for a in analytes)
    if normalize_lang(output_language) == "en":
        names = ", ".join(a.name for a in analytes)
    unit = getattr(study, "concentration_unit", None) or DEFAULT_METHODOLOGY_CONC_UNIT
    shared_rows.extend(
        [
            {
                "label": t(output_language, "待测物数量", "Number of analytes"),
                "value": str(len(analytes)),
            },
            {
                "label": t(output_language, "待测物列表", "Analytes"),
                "value": names or "—",
            },
            {
                "label": t(output_language, "浓度单位", "Concentration unit"),
                "value": str(unit).strip() or "—",
            },
            {
                "label": t(output_language, "内标物", "Internal standard"),
                "value": t(
                    output_language,
                    "各待测物独立配置（见分节）",
                    "Configured per analyte (see sections below)",
                ),
            },
        ]
    )
    return {
        "h2_title": t(output_language, "研究概述", "Study overview"),
        "shared_rows": shared_rows,
    }


def build_methodology_multicompound_analyte_overview_context(
    *,
    overview: Dict[str, Any],
    analyte_name: str,
    output_language: str = "zh",
) -> Dict[str, Any]:
    """单待测物方法学概述：MRM、线性、QC 等（不含 study 级共享项）。"""
    analyte_specific = _methodology_overview_analyte_specific_labels(output_language)
    analyte_rows = _overview_kv_rows_to_label_value(overview.get("rows_22") or [])
    method_rows = _overview_kv_rows_to_label_value(
        [
            r
            for r in (overview.get("rows_23") or [])
            if str(r.get("k") or "") in analyte_specific and not _is_empty_overview_value(r.get("v"))
        ]
    )
    a = str(analyte_name or "").strip() or t(output_language, "待测物", "Analyte")
    return {
        "h2_title": t(
            output_language,
            f"一、{a}方法学验证概述",
            f"{a} method validation overview",
        ),
        "analyte_rows": analyte_rows,
        "method_rows": method_rows,
    }


def build_methodology_compact_context(
    *,
    batches: List[Dict[str, Any]],
    interbatch_qc: Optional[Dict[str, Any]],
    work_dir: Path,
    output_language: str = "zh",
) -> Dict[str, Any]:
    b1 = _get_batch(batches, "Batch1")
    b2 = _get_batch(batches, "Batch2")
    b3 = _get_batch(batches, "Batch3")
    linear_ref = b1 or (batches[0] if batches else None)
    template_json = _load_input_template_json(work_dir, output_language=output_language)
    symbol_map = _supplement_symbol_map_from_xlsx(
        work_dir, _tpl_symbol_map(template_json), output_language, template_json=template_json
    )
    analyte_raw = _tpl_value_first(
        symbol_map,
        ("Analyte", "待测物"),
        t(output_language, "待测物", "Analyte"),
    )
    is_raw = _tpl_value_first(
        symbol_map,
        ("IS", "内标物"),
        t(output_language, "内标物", "Internal standard"),
    )
    analyte_name = _extract_name(analyte_raw, t(output_language, "待测物", "Analyte"))
    is_name = _extract_name(is_raw, t(output_language, "内标物", "Internal standard"))

    inbatch_rows: List[Dict[str, Any]] = []
    if b2:
        ib2 = b2.get("inbatch_qc") or {}
        inbatch_rows = list(ib2.get("merged_sample_table") or [])
    inter_rows = (interbatch_qc or {}).get("merged_interbatch_sample_table") or []
    stab_analyte = (analyte_raw or analyte_name).strip()
    short_stab_zh = f"{stab_analyte}储备液在室温放置12 h后"
    short_stab_en = f"{stab_analyte} stock solution after 12 h at room temperature"
    freeze_stab_zh = f"{stab_analyte}生物样品在-70℃冰箱反复冻融3次后"
    freeze_stab_en = (
        f"{stab_analyte} biological samples after 3 freeze-thaw cycles at -70°C"
    )
    long_stab_zh = f"{stab_analyte}储备液在4℃冰箱放置1个月后"
    long_stab_en = f"{stab_analyte} stock solution after 1 month at 4°C"
    short_subject = _overview_stability_cell_value(
        symbol_map,
        ("Short_term_stability", "短期室温稳定性"),
        analyte_name,
        output_language,
        fallback_zh=short_stab_zh,
        fallback_en=short_stab_en,
    )
    freeze_subject = _overview_stability_cell_value(
        symbol_map,
        ("Freeze_thaw_stability", "冻融稳定性"),
        analyte_name,
        output_language,
        fallback_zh=freeze_stab_zh,
        fallback_en=freeze_stab_en,
    )
    long_subject = _overview_stability_cell_value(
        symbol_map,
        ("Long_term_stability", "长期储存稳定性"),
        analyte_name,
        output_language,
        fallback_zh=long_stab_zh,
        fallback_en=long_stab_en,
    )
    hide_after_sec3 = bool(b1 and (b1.get("linear_ok") is False))
    hide_sec5_6 = hide_after_sec3 or bool(b2 and (b2.get("linear_ok") is False))
    hide_sec7 = hide_after_sec3 or bool(b3 and (b3.get("linear_ok") is False))
    hide_interbatch = interbatch_qc is None
    intra_period = t(output_language, "日内", "intra-day")
    inter_period = t(output_language, "日间", "inter-day")
    conc_unit = concentration_unit_from_symbol_map(symbol_map)

    sec = {
        "overview": build_methodology_report_overview(
            batches=batches,
            work_dir=work_dir,
            output_language=output_language,
            analyte_raw=analyte_raw,
            is_raw=is_raw,
        ),
        "s11": _sec11_selectivity_and_specificity(b1, analyte_name, is_name, output_language),
        "s12": _sec12_linear(
            linear_ref, analyte_name, is_name, output_language, concentration_unit=conc_unit
        ),
        "s13": _sec13_carryover(b1, analyte_name, is_name, output_language),
        "hide_after_sec3": hide_after_sec3,
        "hide_sec5_6": hide_sec5_6,
        "hide_sec7": hide_sec7,
        "hide_interbatch": hide_interbatch,
        "s14": _sec14_dilution(b1, analyte_name, output_language),
        "s15": _sec15_matrix_effect(b2, analyte_name, output_language),
        "s161": _sec16_from_rows(
            sample_rows=inbatch_rows,
            level_key="qc_level",
            period_label=intra_period,
            table_no=4,
            analyte_name=analyte_name,
            output_language=output_language,
        ),
        "s162": _sec16_from_rows(
            sample_rows=inter_rows,
            level_key="qc_label",
            period_label=inter_period,
            table_no=5,
            analyte_name=analyte_name,
            output_language=output_language,
        ),
        "s171": _sec17_display(
            b3.get("short_term_room_stability") or {} if b3 else {},
            quant_term(output_language, "short_term_room_stability"),
            6,
            analyte_name,
            subject_label=short_subject,
            output_language=output_language,
        ),
        "s172": _sec17_display(
            b3.get("freeze_thaw_stability") or {} if b3 else {},
            quant_term(output_language, "freeze_thaw_stability"),
            7,
            analyte_name,
            subject_label=freeze_subject,
            output_language=output_language,
        ),
        "s173": _sec17_display(
            b3.get("long_term_storage_stability") or {} if b3 else {},
            quant_term(output_language, "long_term_storage_stability"),
            8,
            analyte_name,
            subject_label=long_subject,
            output_language=output_language,
        ),
        "analyte_name": analyte_name,
        "is_name": is_name,
        "concentration_unit": conc_unit,
    }
    return sec


def render_methodology_compact_report_html(
    *,
    out_html: Path,
    work_dir: Path,
    scheme_xlsx: Path,
    title: str = "生物分析方法学验证报告",
    mod: Optional[Any] = None,
    batches: Optional[List[Dict[str, Any]]] = None,
    interbatch_qc: Optional[Dict[str, Any]] = None,
    output_language: str = "zh",
) -> Path:
    if mod is None:
        mod = load_methodology_analysis_module()
    if batches is None:
        batches = build_methodology_report_batches(
            work_dir=work_dir, scheme_xlsx=scheme_xlsx, mod=mod, output_language=output_language
        )
    if interbatch_qc is None:
        interbatch_qc = build_interbatch_accuracy_precision_section(
            work_dir=work_dir,
            scheme_xlsx=scheme_xlsx,
            mod=mod,
            batches=batches,
            output_language=output_language,
        )
    prepare_methodology_report_language(batches, interbatch_qc, output_language)
    generated_at = datetime.now()
    compact = build_methodology_compact_context(
        batches=batches,
        interbatch_qc=interbatch_qc,
        work_dir=work_dir,
        output_language=output_language,
    )
    analyte_name = str(compact.get("analyte_name") or "待测物")
    default_title = methodology_compact_report_title(output_language)
    if title == default_title or title == "生物分析方法学验证报告" or not str(title or "").strip():
        effective_title = methodology_compact_report_title(output_language, analyte_name)
    else:
        effective_title = report_title_with_analyte(title, analyte_name, output_language)
    conc_unit = display_concentration_unit(compact.get("concentration_unit"))
    template_json = _load_input_template_json(work_dir, output_language=output_language)
    symbol_map = _supplement_symbol_map_from_xlsx(
        work_dir, _tpl_symbol_map(template_json), output_language, template_json=template_json
    )
    labels = build_methodology_compact_report_labels(
        output_language, concentration_unit=conc_unit
    )
    report_meta_rows = _build_report_meta_rows(
        symbol_map=symbol_map,
        analyte_name=analyte_name,
        generated_at=generated_at,
        output_language=output_language,
    )
    report_number = report_meta_rows[0]["v"]
    lab_statement_paragraphs = _build_lab_statement_paragraphs(
        symbol_map, output_language
    )
    personnel_signature_row_count = _build_personnel_signature_row_count(symbol_map)
    experimental_unit = _tpl_value_first(
        symbol_map,
        ("Experimental_unit", "实验单位"),
        "—",
    )
    unit_address = _tpl_value_first(
        symbol_map,
        ("Unit_address", "单位地址"),
        "—",
    )
    contact_information = _tpl_value_first(
        symbol_map,
        ("Contact_information", "联系方式"),
        "—",
    )
    report_approver_name = _tpl_value_first(
        symbol_map,
        ("Report_approver", "报告批准人"),
        "—",
    )
    abbreviation_rows = methodology_compact_abbreviation_rows(output_language)
    toc_entries = build_methodology_compact_toc_entries(
        compact, labels, output_language
    )
    pdf_header_confidential = t(output_language, "机密", "Confidential")
    pdf_header_lang = "en" if normalize_lang(output_language) == "en" else "zh"
    from ms_agent.report.pdf_evidence import (
        PDF_PRINT_MARGIN_BOTTOM,
        PDF_PRINT_MARGIN_LEFT,
        PDF_PRINT_MARGIN_RIGHT,
        PDF_PRINT_MARGIN_TOP,
        PDF_PRINT_MARGIN_TOP_FIRST,
    )
    template_dir = Path(__file__).resolve().parent.parent / "report" / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("methodology_report_compact.html.j2")

    def _render_compact_html(*, include_toc_page: bool) -> str:
        return tpl.render(
            title=effective_title,
            generated_at=generated_at.strftime("%Y-%m-%d %H:%M:%S"),
            compact=compact,
            labels=labels,
            concentration_unit=conc_unit,
            html_lang=html_lang_attr(output_language),
            report_number=report_number,
            report_meta_rows=report_meta_rows,
            lab_statement_paragraphs=lab_statement_paragraphs,
            personnel_signature_row_count=personnel_signature_row_count,
            experimental_unit=experimental_unit,
            unit_address=unit_address,
            contact_information=contact_information,
            report_approver_name=report_approver_name,
            abbreviation_rows=abbreviation_rows,
            toc_entries=toc_entries,
            include_toc_page=include_toc_page,
            toc_marker=_toc_marker,
            pdf_header_analyte_name=analyte_name,
            pdf_header_confidential=pdf_header_confidential,
            pdf_header_lang=pdf_header_lang,
            pdf_print_margin_top=PDF_PRINT_MARGIN_TOP,
            pdf_print_margin_top_first=PDF_PRINT_MARGIN_TOP_FIRST,
            pdf_print_margin_right=PDF_PRINT_MARGIN_RIGHT,
            pdf_print_margin_bottom=PDF_PRINT_MARGIN_BOTTOM,
            pdf_print_margin_left=PDF_PRINT_MARGIN_LEFT,
        )

    html_no_toc = _render_compact_html(include_toc_page=False)
    try:
        from ms_agent.report.pdf_evidence import resolve_toc_page_numbers_from_html

        toc_entries = resolve_toc_page_numbers_from_html(
            html_no_toc=html_no_toc,
            toc_entries=toc_entries,
            toc_page_count=1,
            front_matter_pages=3,
        )
    except Exception:
        for entry in toc_entries:
            if entry.get("page") is None:
                entry["page"] = "—"

    html = _render_compact_html(include_toc_page=True)
    out_html = out_html.expanduser().resolve()
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    return out_html
