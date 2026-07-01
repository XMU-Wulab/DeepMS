from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from ms_agent.methodology.scheme_locale import (
    METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH,
    METHODOLOGY_PLAN_GENERATE_SCRIPT,
    resolve_methodology_output_template_path,
)
from ms_agent.paths import (
    dir_methodology_agent_out,
    dir_methodology_plan_dir,
    dir_quant_isr_plan_dir,
    dir_quant_isr_scheme_out,
    dir_quant_pk_plan_dir,
    dir_quant_pk_scheme_out,
)
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.i18n import injection_scheme_output_basename, normalize_lang

PK_SCHEME_SCRIPT = "PK上样方案.py"
PK_MULTI_SCHEME_SCRIPT = "pk_scheme_multicompound.py"
ISR_SCHEME_SCRIPT = "ISR上样方案.py"


def _repo_root_for_subprocess() -> Path:
    """项目根（``ms_agent`` 包上一级），供子进程 ``PYTHONPATH`` 使用。"""
    return Path(__file__).resolve().parent.parent.parent


def _env_with_repo_pythonpath(base: Optional[dict[str, str]] = None) -> dict[str, str]:
    """子进程 cwd 可能在 ``input_data/.../scheme``，须把项目根加入 ``PYTHONPATH`` 以便 ``import ms_agent``。"""
    env = dict(base or os.environ)
    repo = str(_repo_root_for_subprocess())
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = repo if not existing else f"{repo}{os.pathsep}{existing}"
    return env


def _mirror_injection_scheme_output(
    src: Path,
    out_base: Path,
    *,
    kind: str,
    output_language: Optional[str] = None,
) -> str:
    """
    将成品进样/上样方案复制到 ``--out`` 下 scheme 目录（与 input_data 主输出并存）。
    返回附加到成功消息的后缀（空字符串表示未复制或源与目标相同）。
    """
    src = src.expanduser().resolve()
    if not src.is_file():
        return ""
    k = str(kind or "").strip().lower()
    base = Path(out_base).expanduser().resolve()
    if k == "pk":
        dest_dir = dir_quant_pk_scheme_out(base)
    elif k == "isr":
        dest_dir = dir_quant_isr_scheme_out(base)
    else:
        dest_dir = dir_methodology_agent_out(base)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = (dest_dir / src.name).resolve()
    if dest == src:
        return ""
    try:
        shutil.copy2(src, dest)
        return qlog.plan_mirrored_to(output_language, dest.as_posix())
    except OSError as e:
        return qlog.plan_mirror_failed(output_language, str(e))


def resolve_methodology_plan_workdir(
    base_dir: Path,
    methodology_path_rel: str,
    *,
    default_to_pk_plan: bool = False,
    default_to_isr_plan: bool = False,
) -> Path:
    """
    上样方案生成的工作目录。
    - 若 LLM 给出 methodology_path 且解析为目录，则使用该目录；
    - 否则：default_to_isr_plan 为 True 时用「quant_data/isr/scheme」；
      default_to_pk_plan 为 True 时用「quant_data/pk/scheme」；
      否则用「methodology_data/scheme」（不存在则创建）。
    """
    s = str(methodology_path_rel or "").strip().replace("\\", "/")
    if s:
        cand = (base_dir / s).resolve()
        if cand.is_dir():
            return cand
        if cand.is_file():
            return cand.parent
    if default_to_isr_plan:
        d = dir_quant_isr_plan_dir().resolve()
    elif default_to_pk_plan:
        d = dir_quant_pk_plan_dir().resolve()
    else:
        d = dir_methodology_plan_dir().resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bundle_output_template_path(
    methodology_pkg: Path, *, output_language: Optional[str] = None
) -> Tuple[Optional[Path], str]:
    """PK 批输出模板：中文或 ``PK_analysis_output_batch_template.xlsx``（随 ``output_language`` 选择）。"""
    from ms_agent.quant.quant_batch_template import (
        PK_BUNDLE_OUTPUT_TEMPLATE_ZH,
        resolve_pk_bundle_output_template_path,
    )

    quant_dir = (methodology_pkg.parent / "quant").resolve()
    p = resolve_pk_bundle_output_template_path(quant_dir, output_language).resolve()
    if p.is_file():
        return p, ""
    return (
        None,
        qlog.plan_bundle_template_missing(
            output_language, PK_BUNDLE_OUTPUT_TEMPLATE_ZH, quant_dir.as_posix()
        ),
    )


def _multicompound_bundle_output_template_path(
    methodology_pkg: Path,
) -> Tuple[Optional[Path], str]:
    """多物质 PK 批输出模板（无浓度列）。"""
    from ms_agent.quant.quant_batch_template import (
        PK_MULTI_BUNDLE_OUTPUT_TEMPLATE_EN,
        resolve_pk_multicompound_bundle_output_template_path,
    )

    quant_dir = (methodology_pkg.parent / "quant").resolve()
    p = resolve_pk_multicompound_bundle_output_template_path(quant_dir).resolve()
    if p.is_file():
        return p, ""
    return (
        None,
        qlog.plan_bundle_template_missing(
            "en",
            PK_MULTI_BUNDLE_OUTPUT_TEMPLATE_EN,
            quant_dir.as_posix(),
        ),
    )


def _methodology_bundle_output_template_path(
    methodology_pkg: Path, *, output_language: Optional[str] = None
) -> Tuple[Optional[Path], str]:
    """方法学批输出模板：中文或 ``methodology_analysis_output_batch_template.xlsx``（随 ``output_language`` 选择）。"""
    p = resolve_methodology_output_template_path(methodology_pkg, output_language).resolve()
    if p.is_file():
        return p, ""
    return (
        None,
        qlog.plan_bundle_template_missing(
            output_language, METHODOLOGY_BUNDLE_OUTPUT_TEMPLATE_ZH, methodology_pkg.as_posix()
        ),
    )


def _isr_bundle_output_template_path(
    methodology_pkg: Path, *, output_language: Optional[str] = None
) -> Tuple[Optional[Path], str]:
    """ISR 批输出模板：中文或 ``ISR_analysis_output_batch_template.xlsx``（随 ``output_language`` 选择）。"""
    from ms_agent.quant.quant_batch_template import (
        ISR_BUNDLE_OUTPUT_TEMPLATE_ZH,
        resolve_isr_bundle_output_template_path,
    )

    quant_dir = (methodology_pkg.parent / "quant").resolve()
    p = resolve_isr_bundle_output_template_path(quant_dir, output_language).resolve()
    if p.is_file():
        return p, ""
    return (
        None,
        qlog.plan_bundle_template_missing(
            output_language, ISR_BUNDLE_OUTPUT_TEMPLATE_ZH, quant_dir.as_posix()
        ),
    )


def run_methodology_plan_generate(
    *,
    plan_dir: Path,
    input_xlsx_abs: Path,
    python_exe: Optional[str] = None,
    output_name: Optional[str] = None,
    output_xlsx_abs: Optional[Path] = None,
    timeout_sec: int = 900,
    mirror_output_to_methodology_plan_dir: bool = False,
    output_language: Optional[str] = None,
    out_base: Optional[Path] = None,
) -> Tuple[bool, str]:
    """
    调用 ``methodology_analysis_output_batch.py``：
    - 参数输入表：input_xlsx_abs（绝对路径，通常为用户在 上样方案 下的自定义 xlsx）
    - 批输出模板：固定为 ms_agent/methodology/方法学分析输出Btach模板.xlsx
    - 结果写入：若给定 output_xlsx_abs 则保存为该绝对路径（父目录会 mkdir）；否则 plan_dir / output_name
    - mirror_output_to_methodology_plan_dir：为 True 且主输出不在「methodology_data/scheme/」时，成功后再复制一份到该目录（默认 False）
    - out_base：若给定，成功后将成品方案再复制到 ``--out/methodology/scheme/``（与 input_data 主输出并存）
    药代进样/PKBatch 表请使用 analysis=pk_plan_generate（仅 PK上样方案.py），本函数不再串联药代脚本。
    """
    pkg = Path(__file__).resolve().parent
    script = pkg / METHODOLOGY_PLAN_GENERATE_SCRIPT
    plan_dir = plan_dir.resolve()
    plan_dir.mkdir(parents=True, exist_ok=True)
    if not script.is_file():
        return False, qlog.plan_script_not_found(output_language, script.as_posix())
    inp = input_xlsx_abs.expanduser().resolve()
    if not inp.is_file():
        return False, qlog.plan_input_not_found(output_language, inp.as_posix())

    tpl, err = _methodology_bundle_output_template_path(pkg, output_language=output_language)
    if tpl is None:
        return False, err

    out_basename = output_name or injection_scheme_output_basename(output_language)
    env = _env_with_repo_pythonpath()
    env["MS_AGENT_METHODOLOGY_INPUT_XLSX"] = str(inp)
    env["MS_AGENT_METHODOLOGY_OUTPUT_TEMPLATE_XLSX"] = str(tpl.resolve())
    if output_language:
        env["MS_AGENT_OUTPUT_LANGUAGE"] = normalize_lang(output_language)
    if output_xlsx_abs is not None:
        out_abs = output_xlsx_abs.expanduser().resolve()
        out_abs.parent.mkdir(parents=True, exist_ok=True)
        env["MS_AGENT_METHODOLOGY_OUTPUT_XLSX"] = str(out_abs)
    else:
        env["MS_AGENT_METHODOLOGY_OUTPUT_XLSX"] = out_basename
    proc = subprocess.run(
        [python_exe or sys.executable, str(script)],
        cwd=str(plan_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(timeout_sec),
    )
    out_path = (
        output_xlsx_abs.expanduser().resolve()
        if output_xlsx_abs is not None
        else (plan_dir / out_basename)
    )
    if proc.returncode != 0:
        err_txt = (proc.stderr or "").strip() or (proc.stdout or "").strip() or f"exit {proc.returncode}"
        return False, err_txt[:4000]
    if not out_path.is_file():
        return False, qlog.plan_no_output_file(output_language, out_path.as_posix())
    msg = out_path.as_posix()

    if mirror_output_to_methodology_plan_dir:
        try:
            mirror_dir = dir_methodology_plan_dir().resolve()
            mirror_dir.mkdir(parents=True, exist_ok=True)
            mirror_file = (mirror_dir / out_path.name).resolve()
            if mirror_file != out_path.resolve():
                shutil.copy2(out_path, mirror_file)
                msg = f"{msg}{qlog.plan_mirrored_to(output_language, mirror_file.as_posix())}"
        except OSError as e:
            msg = f"{msg}{qlog.plan_mirror_failed(output_language, str(e))}"
    if out_base is not None:
        msg = f"{msg}{_mirror_injection_scheme_output(out_path, out_base, kind='methodology', output_language=output_language)}"
    return True, msg


def run_quant_pk_plan_generate(
    *,
    plan_dir: Path,
    input_xlsx_abs: Path,
    output_xlsx_abs: Path,
    python_exe: Optional[str] = None,
    timeout_sec: int = 900,
    output_language: Optional[str] = None,
    out_base: Optional[Path] = None,
    multicompound: Optional[bool] = None,
) -> Tuple[bool, str]:
    """
    药代专用：不调用 ``methodology_analysis_output_batch.py``。
    将 PK 批输出模板复制为输出路径后，子进程执行 ``PK上样方案.py`` 或 ``pk_scheme_multicompound.py``。
    多物质模式：输入含 ``multiple_compounds`` 或 ``multicompound=True`` 时使用无浓度列模板。
    """
    from ms_agent.quant.pk_input_template import is_pk_multicompound_input_path

    pkg = Path(__file__).resolve().parent
    inp = input_xlsx_abs.expanduser().resolve()
    if not inp.is_file():
        return False, qlog.plan_input_not_found(output_language, inp.as_posix())

    use_multi = (
        is_pk_multicompound_input_path(inp)
        if multicompound is None
        else bool(multicompound)
    )
    if use_multi:
        tpl, err = _multicompound_bundle_output_template_path(pkg)
        pk_script_name = PK_MULTI_SCHEME_SCRIPT
    else:
        tpl, err = _bundle_output_template_path(pkg, output_language=output_language)
        pk_script_name = PK_SCHEME_SCRIPT
    if tpl is None:
        return False, err

    out_abs = output_xlsx_abs.expanduser().resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tpl, out_abs)

    pk_script = (pkg.parent / "quant" / pk_script_name).resolve()
    if not pk_script.is_file():
        return False, qlog.pk_scheme_script_not_found(output_language, pk_script.as_posix())

    plan_dir = plan_dir.resolve()
    plan_dir.mkdir(parents=True, exist_ok=True)
    env_pk = _env_with_repo_pythonpath()
    env_pk["MS_AGENT_PK_RUN"] = "1"
    env_pk["MS_AGENT_PK_INPUT_XLSX"] = str(inp)
    env_pk["MS_AGENT_PK_OUTPUT_XLSX"] = str(out_abs)
    if output_language:
        env_pk["MS_AGENT_OUTPUT_LANGUAGE"] = normalize_lang(output_language)
    proc_pk = subprocess.run(
        [python_exe or sys.executable, str(pk_script)],
        cwd=str(plan_dir),
        env=env_pk,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(timeout_sec),
    )
    if proc_pk.returncode != 0:
        err_pk = (proc_pk.stderr or "").strip() or (proc_pk.stdout or "").strip() or f"exit {proc_pk.returncode}"
        return False, qlog.pk_scheme_script_failed(output_language, err_pk[:3500])
    if not out_abs.is_file():
        return False, qlog.pk_plan_no_output(output_language, out_abs.as_posix())
    mode_note = " (multi-compound)" if use_multi else ""
    msg = qlog.pk_plan_success(output_language, out_abs.as_posix()) + mode_note
    if out_base is not None:
        msg = f"{msg}{_mirror_injection_scheme_output(out_abs, out_base, kind='pk', output_language=output_language)}"
    return True, msg


def run_quant_isr_plan_generate(
    *,
    plan_dir: Path,
    input_xlsx_abs: Path,
    pk_curve_csv_abs: Path,
    output_xlsx_abs: Path,
    python_exe: Optional[str] = None,
    timeout_sec: int = 900,
    output_language: Optional[str] = None,
    out_base: Optional[Path] = None,
) -> Tuple[bool, str]:
    """
    ISR 进样表：复制 ``ISR分析输出Btach模板.xlsx`` 到输出路径后，子进程执行 ``ISR上样方案.py``。
    环境变量：``MS_AGENT_ISR_RUN``、``MS_AGENT_ISR_INPUT_XLSX``、``MS_AGENT_ISR_OUTPUT_XLSX``、``MS_AGENT_ISR_DATA``（pk_curve_data csv）。
    """
    pkg = Path(__file__).resolve().parent
    tpl, err = _isr_bundle_output_template_path(pkg, output_language=output_language)
    if tpl is None:
        return False, err
    inp = input_xlsx_abs.expanduser().resolve()
    if not inp.is_file():
        return False, qlog.plan_input_not_found(output_language, inp.as_posix())
    curve = pk_curve_csv_abs.expanduser().resolve()
    if not curve.is_file():
        return False, qlog.isr_curve_not_found(output_language, curve.as_posix())
    out_abs = output_xlsx_abs.expanduser().resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tpl, out_abs)

    isr_script = (pkg.parent / "quant" / ISR_SCHEME_SCRIPT).resolve()
    if not isr_script.is_file():
        return False, qlog.isr_scheme_script_not_found(output_language, isr_script.as_posix())

    plan_dir = plan_dir.resolve()
    plan_dir.mkdir(parents=True, exist_ok=True)
    env_isr = _env_with_repo_pythonpath()
    env_isr["MS_AGENT_ISR_RUN"] = "1"
    env_isr["MS_AGENT_ISR_INPUT_XLSX"] = str(inp)
    env_isr["MS_AGENT_ISR_OUTPUT_XLSX"] = str(out_abs)
    env_isr["MS_AGENT_ISR_DATA"] = str(curve)
    if output_language:
        env_isr["MS_AGENT_OUTPUT_LANGUAGE"] = normalize_lang(output_language)
    proc = subprocess.run(
        [python_exe or sys.executable, str(isr_script)],
        cwd=str(plan_dir),
        env=env_isr,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(timeout_sec),
    )
    if proc.returncode != 0:
        err_txt = (proc.stderr or "").strip() or (proc.stdout or "").strip() or f"exit {proc.returncode}"
        return False, qlog.isr_scheme_script_failed(output_language, err_txt[:3500])
    if not out_abs.is_file():
        return False, qlog.isr_plan_no_output(output_language, out_abs.as_posix())
    msg = qlog.isr_plan_success(output_language, out_abs.as_posix())
    if out_base is not None:
        msg = f"{msg}{_mirror_injection_scheme_output(out_abs, out_base, kind='isr', output_language=output_language)}"
    return True, msg
