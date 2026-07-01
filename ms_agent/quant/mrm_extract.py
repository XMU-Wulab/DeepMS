from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from ms_agent.runners.r_runner import run_rscript
from ms_agent.utils import quant_log as qlog
from ms_agent.utils.i18n import t

_BATCH_DIR_RE = re.compile(r"^Batch\d+$", re.IGNORECASE)


def _batch_dir_has_mzml(d: Path) -> bool:
    return bool(list(d.glob("*.mzML")) + list(d.glob("*.mzml")))


def discover_mrm_batch_dir_paths(
    data_root: Path, *, output_language: Optional[str] = None
) -> List[Path]:
    """
    从 data_root 下发现含 mzML 的 BatchN 目录。
    若 data_root 自身就是 BatchN 且含 mzML，则只返回该目录。
    """
    root = data_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(
            t(output_language, f"数据根目录不存在：{root}", f"Data root not found: {root}")
        )
    if _BATCH_DIR_RE.match(root.name) and _batch_dir_has_mzml(root):
        return [root.resolve()]
    batches: List[Path] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir():
            continue
        if not _BATCH_DIR_RE.match(child.name):
            continue
        if not _batch_dir_has_mzml(child):
            continue
        batches.append(child.resolve())
    return batches


def discover_candidate_data_roots(quant_parent: Path) -> List[Path]:
    """
    在 quant_parent 下枚举可作为 MRM 提取 data_root 的目录：
    - 自身直接含 BatchN 子目录且其中有 mzML；
    - 或一层子目录下含 Batch 且其中有 mzML；
    - 或深层任意 BatchN 目录且其中有 mzML（去重返回）。

    供 LLM/CLI 在「quant_data」下自动定位实际数据路径。
    """
    qp = quant_parent.expanduser().resolve()
    if not qp.is_dir():
        return []

    roots: List[Path] = []
    if discover_mrm_batch_pairs(qp):
        roots.append(qp)
    try:
        for child in sorted(qp.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            if discover_mrm_batch_pairs(child):
                roots.append(child.resolve())
    except OSError:
        return roots

    # 深层扫描：任意 BatchN 目录且其中有 mzML，作为候选 data_root（去重）
    try:
        for p in qp.rglob("*"):
            if not p.is_dir():
                continue
            if not _BATCH_DIR_RE.match(p.name):
                continue
            if _batch_dir_has_mzml(p):
                roots.append(p.resolve())
    except OSError:
        pass

    seen: set[str] = set()
    out: List[Path] = []
    for r in roots:
        key = str(r.resolve())
        if key not in seen:
            seen.add(key)
            out.append(r.resolve())
    return out


def discover_mrm_batch_pairs(
    data_root: Path,
    *,
    results_parent: Optional[Path] = None,
    output_language: Optional[str] = None,
) -> List[Tuple[Path, Path]]:
    """
    返回 (batch_dir, result_dir) 列表。

    - results_parent 为 None（quant-mrm-extract）：result_dir = data_root / f"{BatchN}_result"（与 batch 同级）
    - results_parent 指定（MS Agent run 输出目录）：
      若仅一批则 result_dir == results_parent（如 out/quant/药代）；
      否则 result_dir = results_parent / BatchN（如 out/quant/Batch1/）或 *_result 命名。
    """
    batches = discover_mrm_batch_dir_paths(data_root, output_language=output_language)
    if not batches:
        return []

    dr = data_root.resolve()
    if results_parent is not None:
        rp = results_parent.expanduser().resolve()
        if len(batches) == 1:
            return [(batches[0], rp)]
        return [(b, rp / b.name) for b in batches]

    return [(b, dr / f"{b.name}_result") for b in batches]


def _existing_batch_result_csv(result_dir: Path) -> Optional[Path]:
    """若该批已有 R 提取产物则返回路径（优先 result1.csv）。"""
    for name in ("result1.csv", "result.csv"):
        p = result_dir / name
        if p.is_file():
            return p
    return None


def run_quan_extract_all_batches(
    *,
    data_root: Path,
    extract_script: Path,
    rscript_exe: str,
    results_parent: Optional[Path] = None,
    output_language: Optional[str] = None,
) -> Tuple[List[str], List[Tuple[Path, Path]]]:
    """
    对各 Batch 目录调用 quan_extract.R（--batch-dir / --out）。
    返回 (notes, 已执行的 (batch_dir, result_dir) 列表)。
    """
    pairs = discover_mrm_batch_pairs(
        data_root, results_parent=results_parent, output_language=output_language
    )
    notes: List[str] = []
    if not pairs:
        notes.append(qlog.mrm_no_batches_skip(output_language, data_root.as_posix()))
        return notes, []

    ran: List[Tuple[Path, Path]] = []
    script = extract_script.resolve()
    for batch_dir, out_dir in pairs:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_rscript(
            script,
            rscript_exe=rscript_exe,
            workdir=batch_dir.parent,
            args={
                "batch-dir": str(batch_dir),
                "out": str(out_dir),
            },
            stream_output=True,
        )
        ran.append((batch_dir, out_dir))

    return notes, ran


def run_quan_extract_methodology_scheme_batches(
    *,
    data_root: Path,
    scheme_xlsx: Path,
    extract_script: Path,
    rscript_exe: str,
    results_parent: Path,
    output_language: Optional[str] = None,
    multicompound: bool = False,
    quiet: bool = False,
) -> Tuple[List[str], List[Tuple[Path, Path]]]:
    """按上样方案与 mzML 目录一一对应提取各 BatchN。"""
    from ms_agent.methodology.methodology_scheme import discover_methodology_batch_jobs

    notes: List[str] = []
    jobs = discover_methodology_batch_jobs(
        data_root,
        scheme_xlsx,
        results_parent,
        output_language=output_language,
        multicompound=multicompound,
    )
    if not jobs:
        notes.append(
            qlog.mrm_methodology_no_batches_skip(output_language, data_root.as_posix())
        )
        return notes, []

    script = extract_script.resolve()
    ran: List[Tuple[Path, Path]] = []
    for job in jobs:
        job.result_dir.mkdir(parents=True, exist_ok=True)
        existing = _existing_batch_result_csv(job.result_dir)
        if existing is not None:
            ran.append((job.batch_dir, job.result_dir))
            if not quiet:
                notes.append(
                    qlog.meth_scheme_batch_extract_skipped(
                        output_language,
                        job.batch_name,
                        existing.as_posix(),
                        len(job.scheme_df),
                    )
                )
            continue
        run_rscript(
            script,
            rscript_exe=rscript_exe,
            workdir=job.batch_dir.parent,
            args={
                "batch-dir": str(job.batch_dir),
                "out": str(job.result_dir),
            },
            stream_output=True,
        )
        ran.append((job.batch_dir, job.result_dir))
        if not quiet:
            notes.append(
                qlog.meth_scheme_batch_extract_ok(
                    output_language,
                    job.batch_name,
                    job.batch_dir.as_posix(),
                    job.result_dir.as_posix(),
                    len(job.scheme_df),
                )
            )
    return notes, ran


def run_quan_extract_methodology_result_analysis_batches(
    *,
    data_root: Path,
    extract_script: Path,
    rscript_exe: str,
    results_parent: Path,
    scheme_xlsx: Optional[Path] = None,
    output_language: Optional[str] = None,
    multicompound: bool = False,
    quiet: bool = False,
) -> Tuple[List[str], List[Tuple[Path, Path]]]:
    """
    方法学 plan_analyze：从「methodology_data/data」读 BatchN，R 提取写入 results_parent 下
    BatchN_result/，供 methodology_injection_result_analysis.py 与报告使用 result1.csv。

    若提供 scheme_xlsx，则仅提取方案表中有对应 mzML 的 BatchN。
    """
    if scheme_xlsx is not None and scheme_xlsx.expanduser().resolve().is_file():
        return run_quan_extract_methodology_scheme_batches(
            data_root=data_root,
            scheme_xlsx=scheme_xlsx,
            extract_script=extract_script,
            rscript_exe=rscript_exe,
            results_parent=results_parent,
            output_language=output_language,
            multicompound=multicompound,
            quiet=quiet,
        )

    batches = discover_mrm_batch_dir_paths(data_root, output_language=output_language)
    notes: List[str] = []
    if not batches:
        notes.append(
            qlog.mrm_methodology_no_batches_skip(output_language, data_root.as_posix())
        )
        return notes, []

    rp = results_parent.expanduser().resolve()
    rp.mkdir(parents=True, exist_ok=True)
    script = extract_script.resolve()
    ran: List[Tuple[Path, Path]] = []
    for batch_dir in batches:
        out_dir = rp / f"{batch_dir.name}_result"
        out_dir.mkdir(parents=True, exist_ok=True)
        existing = _existing_batch_result_csv(out_dir)
        if existing is not None:
            ran.append((batch_dir, out_dir))
            notes.append(
                qlog.meth_scheme_batch_extract_skipped(
                    output_language,
                    batch_dir.name,
                    existing.as_posix(),
                    0,
                )
            )
            continue
        run_rscript(
            script,
            rscript_exe=rscript_exe,
            workdir=batch_dir.parent,
            args={
                "batch-dir": str(batch_dir),
                "out": str(out_dir),
            },
            stream_output=True,
        )
        ran.append((batch_dir, out_dir))

    return notes, ran
