from __future__ import annotations

import os
import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd

from ms_agent.config import RunConfig
from ms_agent.methodology.scheme_locale import METHODOLOGY_RESULT_ANALYSIS_SCRIPT
from ms_agent.methodology.mrm_ion_pairs import (
    mrm_quartet_from_methodology_input_by_symbol,
)
from ms_agent.utils.i18n import injection_scheme_output_basename, normalize_lang
from ms_agent.paths import (
    dir_methodology_agent_out,
    dir_methodology_development_results_out,
    dir_methodology_plan_dir,
    dir_methodology_result_analysis_in,
    dir_quant_pk_plan_dir,
    dir_quant_pk_scheme_out,
)
from ms_agent.quant.mrm_extract import run_quan_extract_methodology_result_analysis_batches
from ms_agent.methodology.methodology_report import (
    build_interbatch_accuracy_precision_section,
    build_methodology_report_batches,
    load_methodology_analysis_module,
    render_methodology_report_html,
)
from ms_agent.methodology.methodology_report_compact import (
    render_methodology_compact_report_html,
)
from ms_agent.methodology.methodology_report_llm import (
    evaluate_methodology_report_llm,
    methodology_llm_config_from_run,
)
from ms_agent.methodology.methodology_input_template import (
    find_methodology_input_template_xlsx,
    read_methodology_input_template,
)
from ms_agent.methodology.methodology_analyze_multicompound import (
    run_methodology_multicompound_analysis,
)
from ms_agent.methodology.methodology_scheme import (
    validate_scheme_result_alignment,
)
from ms_agent.report.pdf_evidence import (
    EvidencePdfError,
    build_evidence_image_pdf_from_html,
)
from ms_agent.utils import quant_log as qlog


def resolve_methodology_scheme_xlsx(
    out_base: Path,
    *,
    output_language: Optional[str] = "zh",
) -> Optional[Path]:
    """优先使用 input_data 下各 scheme 目录中与 ``output_language`` 匹配的成品进样表。"""
    preferred = injection_scheme_output_basename(output_language)
    search_dirs = [
        dir_methodology_plan_dir(),
        dir_quant_pk_plan_dir(),
        dir_methodology_agent_out(out_base),
        dir_quant_pk_scheme_out(out_base),
    ]
    for plan_dir in search_dirs:
        p = (plan_dir / preferred).resolve()
        if p.is_file() and _xlsx_has_batch1_sheet(p):
            return p
    return None


def resolve_methodology_plan_analyze_paths(
    *,
    out_base: Path,
    output_language: str = "zh",
    scheme_xlsx: Optional[Path] = None,
    methodology_study_parameters_xlsx: Optional[Path] = None,
    multicompound: bool = False,
) -> Tuple[Optional[Path], Optional[Path]]:
    """
    解析 plan_analyze 将使用的进样方案与结果分析输入模板。

    单待测物：LLM plan 通常留空，在此按与管线相同的规则自动检索；
    多待测物：须由 plan 指定，仅校验给定路径是否存在。
    """
    scheme: Optional[Path] = None
    if scheme_xlsx is not None:
        sp = scheme_xlsx.expanduser().resolve()
        if sp.is_file():
            scheme = sp
    if scheme is None and not multicompound:
        scheme = resolve_methodology_scheme_xlsx(out_base, output_language=output_language)

    study: Optional[Path] = None
    if multicompound:
        if methodology_study_parameters_xlsx is not None:
            tp = methodology_study_parameters_xlsx.expanduser().resolve()
            if tp.is_file():
                study = tp
    else:
        data_root = dir_methodology_result_analysis_in().resolve()
        study = find_methodology_input_template_xlsx(
            data_root, output_language=output_language
        )

    return scheme, study


def _xlsx_has_batch1_sheet(xlsx_path: Path) -> bool:
    """判断是否为方法学上样方案（至少含 Batch1 工作表）。"""
    try:
        xl = pd.ExcelFile(xlsx_path)
        sheets = set(xl.sheet_names)
    except Exception:
        return False
    return "Batch1" in sheets


def _validate_extracted_batches_against_scheme(
    ran: List[Tuple[Path, Path]],
    *,
    scheme: Path,
    notes: List[str],
    output_language: str,
    multicompound: bool = False,
) -> None:
    """提取后核对各批 result1.csv 行数与上样方案进样顺序是否一致。"""
    from ms_agent.methodology.methodology_scheme import (
        read_batch_scheme,
        read_batch_scheme_loose,
    )

    read_scheme = read_batch_scheme_loose if multicompound else read_batch_scheme
    for batch_dir, result_dir in ran:
        batch_name = batch_dir.name
        result_csv = result_dir / "result1.csv"
        if not result_csv.is_file():
            notes.append(
                qlog.meth_scheme_validate_fail(
                    output_language,
                    batch_name,
                    f"未找到 {result_csv.as_posix()}",
                )
            )
            continue
        try:
            scheme_df = read_scheme(scheme, batch_name)
            n_rows = len(pd.read_csv(result_csv))
            warnings = validate_scheme_result_alignment(
                scheme_df, n_rows, batch_name=batch_name
            )
            for w in warnings:
                notes.append(
                    qlog.meth_scheme_validate_warn(output_language, batch_name, w)
                )
        except Exception as e:
            notes.append(
                qlog.meth_scheme_validate_fail(
                    output_language,
                    batch_name,
                    str(e),
                )
            )


def run_methodology_plan_analyze_pipeline(
    *,
    out_base: Path,
    extract_script: Path,
    rscript_exe: str,
    scheme_xlsx: Optional[Path] = None,
    multicompound: bool = False,
    methodology_study_parameters_xlsx: Optional[Path] = None,
    python_exe: Optional[str] = None,
    timeout_sec: int = 7200,
    run_cfg: Optional[RunConfig] = None,
    llm_base_url: Optional[str] = None,
    llm_model: Optional[str] = None,
    llm_api_key_env: Optional[str] = None,
    output_language: str = "zh",
) -> Tuple[bool, List[str]]:
    """
    plan_analyze：自「methodology_data/data」下 BatchN（.mzML）跑 R 提取，产物至
    「--out/methodology/development/BatchN_result/」，执行 methodology_injection_result_analysis.py 后生成 HTML/PDF 报告。

    多待测物模式须由 LLM plan 显式传入 ``multicompound=True`` 及对应模板/进样方案路径；
    不因磁盘上存在 multicompound 文件而自动切换。
    """
    notes: List[str] = []
    data_root = dir_methodology_result_analysis_in().resolve()
    if not data_root.is_dir():
        notes.append(qlog.meth_input_dir_missing(output_language, data_root.as_posix()))
        return False, notes

    dev_out = dir_methodology_development_results_out(out_base).resolve()
    dev_out.mkdir(parents=True, exist_ok=True)

    is_multicompound = bool(multicompound)

    scheme: Optional[Path] = None
    if scheme_xlsx is not None:
        sp = scheme_xlsx.expanduser().resolve()
        if sp.is_file():
            scheme = sp
    if scheme is None and not is_multicompound:
        scheme = resolve_methodology_scheme_xlsx(out_base, output_language=output_language)
    if is_multicompound and scheme is None:
        notes.append(
            qlog.ql(
                output_language,
                "多待测物方法学分析缺少 methodology_scheme_xlsx（进样方案）。",
                "Multicompound methodology analysis requires methodology_scheme_xlsx (injection scheme).",
            )
        )
        return False, notes
    if scheme is None or not scheme.is_file():
        notes.append(
            qlog.meth_scheme_missing(
                output_language,
                dir_quant_pk_scheme_out(out_base).as_posix(),
                dir_methodology_agent_out(out_base).as_posix(),
            )
        )
        return False, notes
    if not _xlsx_has_batch1_sheet(scheme):
        notes.append(qlog.meth_scheme_no_batch1(output_language, scheme.as_posix()))
        return False, notes

    study_for_summary = None

    if is_multicompound:
        tpl_xlsx = (
            methodology_study_parameters_xlsx.expanduser().resolve()
            if methodology_study_parameters_xlsx is not None
            else None
        )
        if tpl_xlsx is None or not tpl_xlsx.is_file():
            notes.append(
                qlog.ql(
                    output_language,
                    "多待测物方法学分析缺少 methodology_study_parameters_xlsx（结果分析输入模板）。",
                    "Multicompound methodology analysis requires methodology_study_parameters_xlsx.",
                )
            )
            return False, notes
    else:
        tpl_xlsx = find_methodology_input_template_xlsx(
            data_root, output_language=output_language
        )
    if tpl_xlsx is None:
        notes.append(qlog.meth_template_missing(output_language))
        return False, notes
    try:
        if is_multicompound:
            from ms_agent.methodology.methodology_multicompound_study import (
                load_methodology_multicompound_study_spec,
            )

            mc_study = load_methodology_multicompound_study_spec(tpl_xlsx)
            os.environ["MS_AGENT_METHODOLOGY_CONCENTRATION_UNIT"] = mc_study.concentration_unit
        else:
            tpl = read_methodology_input_template(tpl_xlsx)
            tpl_json = dev_out / "methodology_result_analysis_input_template.json"
            tpl_json.write_text(
                json.dumps(tpl.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            mrm_quartet_from_methodology_input_by_symbol(tpl.by_symbol)
    except ValueError as e:
        notes.append(qlog.meth_mrm_parse_fail(output_language, str(e)))
        return False, notes
    except Exception as e:
        notes.append(qlog.meth_template_read_error(output_language, f"{type(e).__name__}: {e}"))
        return False, notes

    ext = extract_script.expanduser().resolve()
    if not ext.is_file():
        notes.append(qlog.meth_r_script_missing(output_language, ext.as_posix()))
        return False, notes

    q_notes, q_ran = run_quan_extract_methodology_result_analysis_batches(
        data_root=data_root,
        extract_script=ext,
        rscript_exe=rscript_exe,
        results_parent=dev_out,
        scheme_xlsx=scheme,
        output_language=output_language,
        multicompound=is_multicompound,
        quiet=True,
    )
    notes.extend(q_notes)
    if not q_ran:
        notes.append(qlog.meth_no_batch_extract(output_language))
        return False, notes

    _validate_extracted_batches_against_scheme(
        q_ran,
        scheme=scheme,
        notes=notes,
        output_language=output_language,
        multicompound=is_multicompound,
    )

    if is_multicompound:
        ok_mc, mc_notes, _report = run_methodology_multicompound_analysis(
            work_dir=dev_out,
            scheme_xlsx=scheme,
            study_parameters_xlsx=tpl_xlsx,
            output_language=output_language,
        )
        notes.extend(mc_notes)
        if ok_mc and _report is not None and _report.is_file():
            notes.append(qlog.meth_html_report(output_language, _report.as_posix()))
        return ok_mc, notes

    shangyang = Path(__file__).resolve().parent / METHODOLOGY_RESULT_ANALYSIS_SCRIPT
    if not shangyang.is_file():
        notes.append(qlog.meth_shangyang_missing(output_language, shangyang.as_posix()))
        return False, notes

    env = os.environ.copy()
    _repo_root = str(Path(__file__).resolve().parent.parent.parent)
    _existing_pp = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = (
        _repo_root if not _existing_pp else f"{_repo_root}{os.pathsep}{_existing_pp}"
    )
    env["MS_AGENT_SHANGYANG_WORKDIR"] = str(dev_out)
    env["MS_AGENT_SHANGYANG_SCHEME_XLSX"] = str(scheme)
    env["MS_AGENT_OUTPUT_LANGUAGE"] = normalize_lang(output_language)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [python_exe or sys.executable, str(shangyang)],
        cwd=str(dev_out),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(timeout_sec),
    )
    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or (proc.stdout or "").strip() or f"exit {proc.returncode}"
        notes.append(qlog.meth_shangyang_fail(output_language, err[:4000]))
        return False, notes

    report_html, compact_html, evidence_pdf = _generate_methodology_reports(
        dev_out=dev_out,
        scheme=scheme,
        notes=notes,
        run_cfg=run_cfg,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
        llm_api_key_env=llm_api_key_env,
        output_language=output_language,
    )

    if report_html is not None and report_html.is_file():
        notes.append(qlog.meth_html_report(output_language, report_html.as_posix()))
        return True, notes

    return False, notes


def _generate_methodology_reports(
    *,
    dev_out: Path,
    scheme: Path,
    notes: List[str],
    run_cfg: Optional[RunConfig],
    llm_base_url: Optional[str],
    llm_model: Optional[str],
    llm_api_key_env: Optional[str],
    output_language: str,
) -> Tuple[Optional[Path], Optional[Path], Optional[Path]]:
    """在 methodology_injection_result_analysis.py 完成后生成完整/精简 HTML 与存证 PDF。"""
    methodology_html = dev_out / "methodology_report.html"
    methodology_compact_html = dev_out / "methodology_report_compact.html"
    evidence_pdf: Optional[Path] = None
    try:
        mod = load_methodology_analysis_module()
        batches = build_methodology_report_batches(
            work_dir=dev_out, scheme_xlsx=scheme, mod=mod, output_language=output_language
        )
        interbatch = build_interbatch_accuracy_precision_section(
            work_dir=dev_out,
            scheme_xlsx=scheme,
            mod=mod,
            batches=batches,
            output_language=output_language,
        )
        llm_zh, llm_err = None, None
        try:
            meth_llm = None
            if run_cfg is not None:
                meth_llm = methodology_llm_config_from_run(
                    run_cfg,
                    llm_base_url=llm_base_url,
                    llm_model=llm_model,
                    llm_api_key_env=llm_api_key_env,
                )
            llm_zh, llm_err = evaluate_methodology_report_llm(
                batches=batches,
                interbatch_qc=interbatch,
                llm=meth_llm,
                output_language=output_language,
            )
        except Exception as e:
            llm_err = f"{type(e).__name__}: {e}"
        render_methodology_report_html(
            out_html=methodology_html,
            work_dir=dev_out,
            scheme_xlsx=scheme,
            mod=mod,
            batches=batches,
            interbatch_qc=interbatch,
            llm_evaluation_zh=llm_zh,
            llm_evaluation_error_zh=llm_err,
            output_language=output_language,
        )
        try:
            render_methodology_compact_report_html(
                out_html=methodology_compact_html,
                work_dir=dev_out,
                scheme_xlsx=scheme,
                mod=mod,
                batches=batches,
                interbatch_qc=interbatch,
                output_language=output_language,
            )
        except Exception as e:
            notes.append(qlog.meth_compact_fail(output_language, f"{type(e).__name__}: {e}"))
        evidence_pdf = dev_out / qlog.evidence_pdf_filename(output_language)
        try:
            evidence_source_html = (
                methodology_compact_html
                if methodology_compact_html.is_file()
                else methodology_html
            )
            build_evidence_image_pdf_from_html(
                html_path=evidence_source_html,
                output_pdf=evidence_pdf,
                dpi=300,
                keep_intermediate_pdf=False,
            )
        except EvidencePdfError as e:
            notes.append(qlog.meth_evidence_fail(output_language, str(e)))
            evidence_pdf = None
        except Exception as e:
            notes.append(qlog.meth_evidence_error(output_language, f"{type(e).__name__}: {e}"))
            evidence_pdf = None
        return methodology_html, methodology_compact_html, evidence_pdf
    except Exception as e:
        notes.append(qlog.meth_report_fail(output_language, str(e)))
        return None, None, None
