from __future__ import annotations



from datetime import datetime

from pathlib import Path

from typing import List, Optional, Tuple



from ms_agent.lcms_sequence.dab_tools import (

    DEFAULT_INPUT_CSV_NAME,

    build_from_csv,

    master_template_path,

)

from ms_agent.paths import dir_lcms_sequence_data, dir_lcms_sequence_out, project_root, resolve_data_path

from ms_agent.utils.i18n import normalize_lang, t





def _resolve_existing_path(path: Path) -> Optional[Path]:

    p = path.expanduser().resolve()

    return p if p.is_file() else None





def resolve_lcms_sequence_csv(

    *,

    base_dir: Path,

    csv_rel: str = "",

    output_language: Optional[str] = None,

) -> Optional[Path]:

    del output_language  # sequence CSV uses Analyst English headers; path resolution is language-neutral

    rel = str(csv_rel or "").strip().replace("\\", "/")

    if rel:

        found = _resolve_existing_path((base_dir / rel).resolve())

        if found is not None:

            return found

        found = _resolve_existing_path(resolve_data_path(rel))

        if found is not None:

            return found

    data_dir = dir_lcms_sequence_data()

    for cand in (

        data_dir / DEFAULT_INPUT_CSV_NAME,

        data_dir / "sequence_input.CSV",

    ):

        found = _resolve_existing_path(cand)

        if found is not None:

            return found

    try:

        csvs = sorted(data_dir.glob("*.csv"), key=lambda p: p.name.lower())

    except OSError:

        csvs = []

    for p in csvs:

        if p.is_file():

            return p.resolve()

    return None





def default_lcms_sequence_output_dab(out_dir: Path) -> Path:

    return (out_dir / f"sequence_generated_{datetime.now():%Y%m%d_%H%M%S}.dab").resolve()





def run_lcms_sequence_build(

    *,

    out_dir: Path,

    base_dir: Optional[Path] = None,

    csv_rel: str = "",

    output_dab: Optional[Path] = None,

    template_path: Optional[Path] = None,

    output_language: Optional[str] = None,

) -> Tuple[bool, str, List[str]]:

    """

    Build an Analyst injection sequence .dab from ``sequence_settings/sequence_input.csv``

    and the built-in ``sequence_template.dab``.



    Output directory: ``--out/LCMS_Sequence/``.

    """

    lang = normalize_lang(output_language)

    root = (base_dir or project_root()).resolve()

    out_abs = dir_lcms_sequence_out(out_dir).resolve()

    out_abs.mkdir(parents=True, exist_ok=True)

    log: List[str] = []



    csv_path = resolve_lcms_sequence_csv(base_dir=root, csv_rel=csv_rel, output_language=lang)

    if csv_path is None:

        hint = dir_lcms_sequence_data().as_posix()

        return (

            False,

            t(

                lang,

                f"未找到序列输入 CSV。请将 {DEFAULT_INPUT_CSV_NAME} 放入「sequence_settings/」（{hint}），"

                f"或在 plan 中指定 lcms_sequence_csv。",

                f"Sequence input CSV not found. Place {DEFAULT_INPUT_CSV_NAME} under sequence_settings/ ({hint}), "

                f"or set lcms_sequence_csv in the plan.",

            ),

            log,

        )



    tpl = template_path or master_template_path()

    if not tpl.is_file():

        return (

            False,

            t(

                lang,

                f"未找到内置序列模板：{tpl.as_posix()}",

                f"Built-in sequence template not found: {tpl.as_posix()}",

            ),

            log,

        )



    out_dab = output_dab or default_lcms_sequence_output_dab(out_abs)

    log.append(f"template={tpl.as_posix()}")

    log.append(f"csv={csv_path.as_posix()}")



    try:

        build_from_csv(csv_path, out_dab, template_path=tpl)

    except Exception as exc:

        return (

            False,

            t(lang, f"序列 .dab 生成失败：{exc}", f"Sequence .dab generation failed: {exc}"),

            log,

        )



    log.append(f"output={out_dab.as_posix()}")

    return (

        True,

        t(lang, f"已生成进样序列：{out_dab.as_posix()}", f"Generated injection sequence: {out_dab.as_posix()}"),

        log,

    )

