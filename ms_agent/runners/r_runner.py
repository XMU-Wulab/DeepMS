from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class RRunResult:
    cmd: list[str]
    returncode: int
    stdout: str
    stderr: str


def run_rscript(
    script_path: str | Path,
    *,
    args: Optional[Dict[str, str]] = None,
    rscript_exe: str = "Rscript",
    workdir: str | Path | None = None,
    timeout_sec: Optional[int] = None,
    stream_output: bool = False,
) -> RRunResult:
    """
    Run an R script via Rscript in a non-interactive way.

    Convention:
    - args dict is converted to CLI flags: {"out": "out"} -> ["--out", "out"]
    - boolean flags can be passed as {"flag": "true"} or {"flag": ""} depending on your R parser
    """
    script_path = Path(script_path)
    if not script_path.exists():
        raise FileNotFoundError(f"R 脚本不存在：{script_path}")

    cmd: List[str] = [str(rscript_exe), str(script_path)]
    if args:
        for k, v in args.items():
            key = f"--{k.replace('_', '-')}"
            cmd.append(key)
            if v is not None and str(v) != "":
                cmd.append(str(v))

    proc = subprocess.run(
        cmd,
        cwd=str(workdir) if workdir is not None else None,
        capture_output=not stream_output,
        text=True,
        timeout=timeout_sec,
        check=False,
    )

    stdout = "" if stream_output else (proc.stdout or "")
    stderr = "" if stream_output else (proc.stderr or "")
    res = RRunResult(cmd=cmd, returncode=int(proc.returncode), stdout=stdout, stderr=stderr)
    if res.returncode != 0:
        pretty = " ".join(shlex.quote(c) for c in cmd)
        raise RuntimeError(f"Rscript 执行失败 (code={res.returncode})：{pretty}\n\nSTDERR:\n{stderr}\n\nSTDOUT:\n{stdout}")
    return res


