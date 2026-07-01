from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence


def _expand_mzml_inputs_one_pass(patterns: Sequence[str]) -> list[Path]:
    import glob

    def _collect_from_path(p: Path) -> None:
        if p.is_dir():
            files.extend(p.rglob("*.mzML"))
            files.extend(p.rglob("*.mzml"))
        elif p.is_file():
            files.append(p)

    files: list[Path] = []
    for pat in patterns:
        p0 = Path(pat)
        # 无通配符的目录：必须先 rglob。若先 glob.glob，在 Linux 上常得到 [目录] 并 continue，
        # 会跳过 rglob，出现「qual_data下有文件、mzML 候选却为 0」。
        if p0.is_dir():
            _collect_from_path(p0)
            continue

        matches = glob.glob(pat)
        if matches:
            for m in matches:
                _collect_from_path(Path(m))
            continue

        if p0.is_file():
            files.append(p0)

    seen = set()
    out: list[Path] = []
    for f in files:
        if f.suffix.lower() != ".mzml":
            continue
        key = str(f.resolve())
        if key not in seen:
            out.append(f)
            seen.add(key)
    return out


def expand_mzml_inputs(
    patterns: Sequence[str],
    *,
    project_root: Optional[Path] = None,
) -> list[Path]:
    """
    Expand inputs that may contain:
    - glob patterns
    - direct file paths
    - directory paths (recursively include *.mzML)

    若首次未匹配到任何文件且提供了 project_root，则对「相对路径」再按项目根拼接后重试一次
    （便于使用「qual_data/.../*.mzML」而不依赖当前工作目录）。
    """
    out = _expand_mzml_inputs_one_pass(patterns)
    if out or project_root is None:
        return out

    alt: list[str] = []
    root = project_root.resolve()
    for pat in patterns:
        p = Path(pat)
        if p.is_absolute():
            alt.append(pat)
        else:
            alt.append(str((root / pat).as_posix()))
    return _expand_mzml_inputs_one_pass(alt)

