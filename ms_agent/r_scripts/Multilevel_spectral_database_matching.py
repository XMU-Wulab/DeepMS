from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

# Optional spectral-similarity dependencies are imported lazily so --help and
# module import still work in environments that only run the R/cosine workflow.
gensim = None
Spectrum = None
calculate_scores = None
SpectrumProcessor = None
DEFAULT_FILTERS = None
MS2DeepScore = None
load_model = None
Spec2Vec = None

# 固定：<项目根>/ms_agent/model/（与 ms_agent/r_scripts 同级，均在 ms_agent 下）
SCRIPT_DIR = Path(__file__).resolve().parent


def _load_similarity_deps() -> None:
    global gensim, Spectrum, calculate_scores, SpectrumProcessor, DEFAULT_FILTERS
    global MS2DeepScore, load_model, Spec2Vec
    if all(
        dep is not None
        for dep in (gensim, Spectrum, calculate_scores, SpectrumProcessor, DEFAULT_FILTERS, MS2DeepScore, load_model, Spec2Vec)
    ):
        return
    try:
        import gensim as _gensim
        from matchms import Spectrum as _Spectrum
        from matchms import calculate_scores as _calculate_scores
        from matchms import SpectrumProcessor as _SpectrumProcessor
        from matchms.filtering.default_pipelines import DEFAULT_FILTERS as _DEFAULT_FILTERS
        from ms2deepscore import MS2DeepScore as _MS2DeepScore
        from ms2deepscore.models import load_model as _load_model
        from spec2vec import Spec2Vec as _Spec2Vec
    except ImportError as exc:
        raise ImportError(
            "MS2 spectral database matching requires optional dependencies: "
            "gensim, matchms, ms2deepscore, spec2vec. Install requirements.txt "
            "or the spectral matching extras before running this workflow."
        ) from exc
    gensim = _gensim
    Spectrum = _Spectrum
    calculate_scores = _calculate_scores
    SpectrumProcessor = _SpectrumProcessor
    DEFAULT_FILTERS = _DEFAULT_FILTERS
    MS2DeepScore = _MS2DeepScore
    load_model = _load_model
    Spec2Vec = _Spec2Vec


def default_models_dir() -> Path:
    d = SCRIPT_DIR.parent / "model"
    if not d.is_dir():
        raise FileNotFoundError(
            f"Fixed model directory does not exist: {d}. Put "
            "spec2vec_UniqueInchikeys_ratio05_filtered_iter_50.model and ms2deepscore_model.pt under ms_agent/model/."
        )
    return d


def ppm_judge(target_mass: float, candidates: Iterable[float], ppm: float = 10) -> np.ndarray:
    candidate_array = np.asarray(list(candidates), dtype=float)
    tolerance = np.abs(candidate_array * ppm / 1_000_000)
    return np.abs(target_mass - candidate_array) <= tolerance


def parse_ms2_string(ms2_string: str):
    """解析 MS2 字符串为 m/z 和 intensity 数组（与 R 侧 qual_analysis 格式一致）。"""
    import re

    mz_list = []
    intensity_list = []
    for peak in str(ms2_string).split(";"):
        peak = peak.strip()
        if not peak:
            continue
        match = re.match(r"([\d.]+)\(([\d.]+)%\)", peak)
        if match:
            mz_list.append(float(match.group(1)))
            intensity_list.append(float(match.group(2)))
    return np.array(mz_list), np.array(intensity_list)


def sort_by_mz(mz, intensities):
    if len(mz) <= 1:
        return mz, intensities
    if not np.all(mz[:-1] <= mz[1:]):
        idx_sorted = np.argsort(mz)
        mz = mz[idx_sorted]
        intensities = intensities[idx_sorted]
    return mz, intensities


def _normalize_ionmode(mode: str | None) -> str:
    if isinstance(mode, str) and mode.lower() in {"positive", "negative"}:
        return mode.lower()
    return "positive"


def _has_nonempty_peaks(spectrum: Spectrum) -> bool:
    intensities = np.asarray(spectrum.peaks.intensities, dtype=float)
    return intensities.size > 0 and np.any(np.isfinite(intensities))


def _read_table_auto(path: Path) -> pd.DataFrame:
    """自动识别逗号/制表符分隔（与 data.table::fread 行为接近）。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    try:
        return pd.read_csv(path, sep=None, engine="python", encoding="utf-8")
    except Exception:
        return pd.read_csv(path, encoding="utf-8")


def _library_precursor_mz(row: pd.Series) -> float:
    if "MS1mz(exact)" in row.index and pd.notna(row["MS1mz(exact)"]):
        return float(row["MS1mz(exact)"])
    return float(row["MS1mz"])


def create_spectrum_from_row(row, mode: str | None = None):
    ms2_string = row["MS2"]
    mz_array, intensity_array = parse_ms2_string(ms2_string)
    mz_array, intensity_array = sort_by_mz(mz_array, intensity_array)
    metadata = {
        "compound_name": row["Compound"],
        "precursor_mz": _library_precursor_mz(row),
        "smiles": row.get("Smile", None),
        "formula": row.get("Formula", None),
        "adduct": row.get("MS1type", None),
        "ionmode": _normalize_ionmode(mode if mode is not None else row.get("Mode", None)),
        "inchikey": row.get("InChIKey", None),
    }
    _load_similarity_deps()
    return Spectrum(
        mz=mz_array,
        intensities=intensity_array,
        metadata=metadata,
        metadata_harmonization=True,
    )


def _build_similarity_backend(method: int, models_dir: Path):
    _load_similarity_deps()
    models_dir = Path(models_dir)
    if method == 1:
        pt = models_dir / "ms2deepscore_model.pt"
        if not pt.is_file():
            raise FileNotFoundError(f"MS2DeepScore model not found: {pt}")
        model = load_model(str(pt))
        scorer = MS2DeepScore(model)
    else:
        mpath = models_dir / "spec2vec_UniqueInchikeys_ratio05_filtered_iter_50.model"
        if not mpath.is_file():
            raise FileNotFoundError(f"Spec2Vec model not found: {mpath}")
        w2v = gensim.models.Word2Vec.load(str(mpath))
        scorer = Spec2Vec(
            model=w2v,
            intensity_weighting_power=0.5,
            allowed_missing_percentage=100.0,
        )
    processor = SpectrumProcessor(DEFAULT_FILTERS)
    return scorer, processor


def spec2vec_similarity_calc(
    query_ms1mz: float,
    query_ms2: str,
    library_subset,
    mode: str,
    spec2vec_similarity,
    processor: SpectrumProcessor,
) -> tuple[list[int], np.ndarray]:
    _load_similarity_deps()
    query_metadata = {
        "precursor_mz": query_ms1mz,
        "compound_name": "query_spectrum",
        "ionmode": _normalize_ionmode(mode),
    }
    query_mz_array, query_intensity_array = parse_ms2_string(query_ms2)
    query_mz_array, query_intensity_array = sort_by_mz(query_mz_array, query_intensity_array)
    query_spectrum = Spectrum(
        mz=query_mz_array,
        intensities=query_intensity_array,
        metadata=query_metadata,
        metadata_harmonization=True,
    )
    if not _has_nonempty_peaks(query_spectrum):
        return [], np.array([], dtype=float)
    query_spectra_cleaned, _ = processor.process_spectra([query_spectrum])

    ref_idx = []
    reference_spectra = []
    for idx, lib_row in library_subset.iterrows():
        try:
            sp = create_spectrum_from_row(lib_row, mode=mode)
            if not _has_nonempty_peaks(sp):
                continue
            reference_spectra.append(sp)
            ref_idx.append(idx)
        except Exception:
            # 单条坏数据跳过，不中断全流程
            continue

    if len(reference_spectra) == 0:
        return [], np.array([], dtype=float)
    reference_spectra_cleaned, _ = processor.process_spectra(reference_spectra)
    if len(query_spectra_cleaned) == 0 or len(reference_spectra_cleaned) == 0:
        print("WARNING: processed spectra are empty")
        return [], np.array([], dtype=float)
    scores = calculate_scores(
        reference_spectra_cleaned,
        query_spectra_cleaned,
        spec2vec_similarity,
    )
    return ref_idx, scores.to_array().flatten()


def ms2deepscore_similarity_calc(
    query_ms1mz: float,
    query_ms2: str,
    library_subset,
    mode: str,
    ms2deepscore,
    processor: SpectrumProcessor,
) -> tuple[list[int], np.ndarray]:
    query_metadata = {
        "precursor_mz": query_ms1mz,
        "compound_name": "query_spectrum",
        "ionmode": _normalize_ionmode(mode),
    }
    query_mz_array, query_intensity_array = parse_ms2_string(query_ms2)
    query_mz_array, query_intensity_array = sort_by_mz(query_mz_array, query_intensity_array)
    query_spectrum = Spectrum(
        mz=query_mz_array,
        intensities=query_intensity_array,
        metadata=query_metadata,
        metadata_harmonization=True,
    )
    if not _has_nonempty_peaks(query_spectrum):
        return [], np.array([], dtype=float)
    
    query_spectra_cleaned, _ = processor.process_spectra([query_spectrum])
    ref_idx = []
    reference_spectra = []
    for idx, lib_row in library_subset.iterrows():
        try:
            sp = create_spectrum_from_row(lib_row, mode=mode)
            if not _has_nonempty_peaks(sp):
                continue
            reference_spectra.append(sp)
            ref_idx.append(idx)
        except Exception:
            # 单条坏数据跳过，不中断全流程
            continue

    if len(reference_spectra) == 0:
        return [], np.array([], dtype=float)
    reference_spectra_cleaned, _ = processor.process_spectra(reference_spectra)
    if len(query_spectra_cleaned) == 0 or len(reference_spectra_cleaned) == 0:
        print("WARNING: processed spectra are empty")
        return [], np.array([], dtype=float)
    similarity = ms2deepscore.matrix(query_spectra_cleaned, reference_spectra_cleaned, is_symmetric=False)
    return ref_idx, similarity.flatten()


def _select_library_file(file2_path_options: list[str], mode: str) -> tuple[str, np.ndarray, np.ndarray]:
    if mode == "Positive":
        file2_path = file2_path_options[1]
        adduct_m_mass = np.array([0, -1.00783, -18.03437, -22.98977, -38.96371, -42.03437], dtype=float)
        adduct_2m_mass = np.array([-1.00783, -18.03437, -22.98977, -38.96371], dtype=float)
    else:
        file2_path = file2_path_options[0]
        adduct_m_mass = np.array([2.01566, 1.00783, -44.99765, -59.01330, -34.96885], dtype=float)
        adduct_2m_mass = np.array([1.00783, -44.99765], dtype=float)
    return file2_path, adduct_m_mass, adduct_2m_mass


def _calc_similarity(
    method: int,
    query_ms1mz: float,
    query_ms2: str,
    library_subset,
    mode: str,
    scorer,
    processor: SpectrumProcessor,
) -> tuple[list[int], np.ndarray]:
    if method == 1:
        return ms2deepscore_similarity_calc(
            query_ms1mz, query_ms2, library_subset, mode, scorer, processor
        )
    return spec2vec_similarity_calc(
        query_ms1mz, query_ms2, library_subset, mode, scorer, processor
    )


def _format_score(value: float) -> str:
    return f"{value:.4f}"


def _annotate_one(
    row: pd.Series,
    library_df: pd.DataFrame,
    adduct_m_mass: np.ndarray,
    adduct_2m_mass: np.ndarray,
    method: int,
    mode: str,
    scorer,
    processor: SpectrumProcessor,
    topn: int,
    similarity_cutoff: float,
    ppm: float,
) -> dict[str, str | None]:
    ms1_i = float(row["MS1mz"])
    ms1_i_adduct_m = ms1_i + adduct_m_mass
    ms1_i_adduct_2m = (ms1_i + adduct_2m_mass) / 2
    ms1_i_adduct_all = np.concatenate([ms1_i_adduct_m, ms1_i_adduct_2m])

    library_mass = library_df["calculated_mass"].to_numpy(dtype=float, copy=False)
    tolerance = np.abs(library_mass) * ppm / 1_000_000
    delta = np.abs(library_mass[:, None] - ms1_i_adduct_all[None, :])
    mask = np.any(delta <= tolerance[:, None], axis=1)
    library_subset = library_df.loc[mask].copy()

    if library_subset.empty:
        return {
            "Identity": None,
            "Identity_Mass": None,
            "Smiles": None,
            "MS2_similarity_score": None,
            "Other": None,
        }

    ref_idx, similarities = _calc_similarity(
        method=method,
        query_ms1mz=ms1_i,
        query_ms2=row["MS2"],
        library_subset=library_subset,
        mode=mode,
        scorer=scorer,
        processor=processor,
    )
    similarities = np.asarray(similarities, dtype=float).reshape(-1)
    if len(ref_idx) == 0 or similarities.size == 0:
        return {
            "Identity": None,
            "Identity_Mass": None,
            "Smiles": None,
            "MS2_similarity_score": None,
            "Other": None,
        }
    n = min(len(ref_idx), similarities.size)
    library_subset = library_subset.loc[ref_idx[:n]].copy()
    library_subset["similarity"] = similarities[:n]
    library_subset = library_subset.loc[library_subset["similarity"] > similarity_cutoff].copy()

    if library_subset.empty:
        return {
            "Identity": None,
            "Identity_Mass": None,
            "Smiles": None,
            "MS2_similarity_score": None,
            "Other": None,
        }

    library_subset["Compound_lowercase"] = library_subset["Compound"].astype(str).str.lower()
    library_subset = library_subset.sort_values("similarity", ascending=False)
    library_subset = library_subset.drop_duplicates(subset="Compound_lowercase", keep="first")

    top_hit = library_subset.iloc[0]

    if len(library_subset) > 1:
        others = library_subset.iloc[1 : min(topn, len(library_subset))].copy()
        others["similarity"] = others["similarity"].map(_format_score)
        other_text = "; ".join(
            f"{compound} ({score})"
            for compound, score in zip(others["Compound"], others["similarity"])
        )
    else:
        other_text = None

    return {
        "Identity": top_hit["Compound"],
        "Identity_Mass": _format_score(float(top_hit["calculated_mass"])),
        "Smiles": top_hit["Smile"],
        "MS2_similarity_score": _format_score(float(top_hit["similarity"])),
        "Other": other_text,
    }


def ms2_annotation_pipeline(
    file1_path: str,
    file2_path_options: list[str] | tuple[str, str] = ("library-NEG.tsv", "library-POS.tsv"),
    output_files: list[str] | tuple[str, ...] = ("match1.csv",),
    method: int = 1,
    mode: str = "Negative",
    topn: int = 5,
    similarity_cutoff: float = 0.6,
    ppm: float = 10,
    models_dir: str | Path | None = None,
    write_matched_only: bool = False,
) -> pd.DataFrame:
    """
    Level I 库比对（Spec2Vec method=0 或 MS2DeepScore method=1）。
    默认写出与 qual_analysis.R 一致的全表（含未匹配行）；write_matched_only=True 时仅保留有 Identity 的行。
    """
    file1 = Path(file1_path)
    if not file1.exists():
        raise FileNotFoundError(f"Query file not found: {file1_path}")

    if mode not in {"Negative", "Positive"}:
        raise ValueError("mode must be 'Negative' or 'Positive'")

    mdir = Path(models_dir).resolve() if models_dir is not None else default_models_dir()

    file2_path, adduct_m_mass, adduct_2m_mass = _select_library_file(list(file2_path_options), mode)
    file2 = Path(file2_path)
    if not file2.exists():
        raise FileNotFoundError(f"Library file not found: {file2_path}")

    print("Reading and preprocessing data...")
    query_df = _read_table_auto(file1)
    query_df["MS1mz"] = pd.to_numeric(query_df["MS1mz"], errors="coerce")
    query_df = query_df.loc[
        query_df["MS2"].notna()
        & query_df["MS1mz"].notna()
        & (query_df["MS2"].astype(str) != "")
        & (query_df["MS1mz"].astype(str) != "")
    ].copy()

    for col in ["Identity", "Identity_Mass", "Smiles", "MS2_similarity_score", "Confidence", "Other_Library_compair"]:
        if col not in query_df.columns:
            query_df[col] = None

    library_df = _read_table_auto(file2)
    library_df["calculated_mass"] = pd.to_numeric(library_df["calculated_mass"], errors="coerce")
    library_df = library_df.loc[
        library_df["MS2"].notna()
        & library_df["calculated_mass"].notna()
        & (library_df["MS2"].astype(str) != "")
        & (library_df["calculated_mass"].astype(str) != "")
    ].copy()

    label = "MS2DeepScore" if method == 1 else "Spec2Vec"
    scorer, processor = _build_similarity_backend(method, mdir)

    result_list = []
    for _, row in query_df.iterrows():
        result = _annotate_one(
            row=row,
            library_df=library_df,
            adduct_m_mass=adduct_m_mass,
            adduct_2m_mass=adduct_2m_mass,
            method=method,
            mode=mode,
            scorer=scorer,
            processor=processor,
            topn=topn,
            similarity_cutoff=similarity_cutoff,
            ppm=ppm,
        )
        result_list.append(result)

    query_df["Identity"] = [result["Identity"] for result in result_list]
    query_df["Identity_Mass"] = [result["Identity_Mass"] for result in result_list]
    query_df["Smiles"] = [result["Smiles"] for result in result_list]
    query_df["MS2_similarity_score"] = [result["MS2_similarity_score"] for result in result_list]
    query_df["Other_Library_compair"] = [result["Other"] for result in result_list]

    out = query_df.loc[query_df["Identity"].notna()].copy() if write_matched_only else query_df.copy()
    if not write_matched_only:
        out["Confidence"] = out["Identity"].apply(lambda x: "Level 1" if pd.notna(x) and x is not None else None)
    else:
        out["Confidence"] = "Level 1"

    output_path = Path(output_files[0])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"Output completed: {output_path}")

    return out


def _safe_nzchar(x: str | None) -> bool:
    return bool(x) and len(x) > 0 and bool(str(x).strip())


def _resolve_qual_paths(
    directory: str,
    qual: str,
    out: str,
    database: str,
) -> tuple[Path, Path, Path, tuple[Path, Path]]:
    if _safe_nzchar(directory):
        os.chdir(directory)
    base_dir = Path(directory).resolve() if _safe_nzchar(directory) else Path.cwd()
    db_dir = Path(database).resolve() if _safe_nzchar(database) else (base_dir / ".." / "database").resolve()
    out_dir = Path(out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    qual_path = Path(qual)
    if not qual_path.is_file():
        qual_path = (Path.cwd() / qual).resolve()
    if not qual_path.is_file():
        raise FileNotFoundError(f"qual file not found: {qual}")
    lib_neg = db_dir / "library-NEG.tsv"
    lib_pos = db_dir / "library-POS.tsv"
    return qual_path, out_dir, db_dir, (lib_neg, lib_pos)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MS2 library matching: Spec2Vec / MS2DeepScore only (matchms). Use qual_analysis.R for cosine and recalibrated cosine."
    )
    parser.add_argument(
        "--full-qual",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--directory", default="", help="Optional working directory; relative paths are resolved after switching to it")
    parser.add_argument("--qual", default=None, help="Input qualitative table path, same usage as qual_analysis.R --qual")
    parser.add_argument("--out", default="out", help="Output directory")
    parser.add_argument("--database", default="", help="Library directory; default is <working directory>/../database")
    parser.add_argument("--mode", default="Negative", choices=["Negative", "Positive"])
    parser.add_argument("--topn", type=int, default=5)
    parser.add_argument("--similarity-cutoff", type=float, default=0.5)
    parser.add_argument("--ppm", type=float, default=15.0)

    parser.add_argument("--file1_path", default=None, help="Legacy interface: query table path")
    parser.add_argument(
        "--file2_path_options",
        nargs=2,
        default=None,
        metavar=("NEG_LIBRARY", "POS_LIBRARY"),
        help="Legacy interface: negative/positive ion library paths",
    )
    parser.add_argument("--output_files", nargs="+", default=None, help="Legacy interface: output files; default match1.csv")
    parser.add_argument("--method", type=int, default=None, choices=[0, 1], help="Legacy interface: 0=Spec2Vec, 1=MS2DeepScore")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    if args.full_qual:
        raise SystemExit(
            "--full-qual has been removed. Run qual_analysis.R first for cosine/recalibrated cosine, "
            "then run this script with --qual for Spec2Vec and MS2DeepScore only (models fixed under ms_agent/model/)."
        )

    if args.qual:
        qual_path, out_dir, _db_dir, libs = _resolve_qual_paths(
            args.directory, args.qual, args.out, args.database
        )
        qual_base = Path(qual_path).stem
        if args.method is None:
            for method, name in (
                (0, f"{qual_base}_Spec2Vec_result.csv"),
                (1, f"{qual_base}_MS2DeepScore_result.csv"),
            ):
                ms2_annotation_pipeline(
                    file1_path=str(qual_path),
                    file2_path_options=(str(libs[0]), str(libs[1])),
                    output_files=[str(out_dir / name)],
                    method=method,
                    mode=args.mode,
                    topn=args.topn,
                    similarity_cutoff=args.similarity_cutoff,
                    ppm=args.ppm,
                    models_dir=None,
                    write_matched_only=False,
                )
        else:
            out_name = (
                f"{qual_base}_MS2DeepScore_result.csv"
                if args.method == 1
                else f"{qual_base}_Spec2Vec_result.csv"
            )
            if args.output_files:
                out_name = args.output_files[0]
            rel_out = Path(out_name)
            out_path = str(rel_out) if rel_out.is_absolute() else str(out_dir / rel_out)
            ms2_annotation_pipeline(
                file1_path=str(qual_path),
                file2_path_options=tuple(
                    str(x) for x in (args.file2_path_options or (str(libs[0]), str(libs[1])))
                ),
                output_files=[out_path],
                method=args.method,
                mode=args.mode,
                topn=args.topn,
                similarity_cutoff=args.similarity_cutoff,
                ppm=args.ppm,
                models_dir=None,
                write_matched_only=False,
            )
        print("OK: matchms qual run finished.")
        return

    if not args.file1_path:
        raise SystemExit("Use --qual (recommended) or provide --file1_path for the legacy interface")

    f2 = args.file2_path_options or ["library-NEG.tsv", "library-POS.tsv"]
    outs = args.output_files or ["match1.csv"]
    method = args.method if args.method is not None else 1
    ms2_annotation_pipeline(
        file1_path=args.file1_path,
        file2_path_options=f2,
        output_files=outs,
        method=method,
        mode=args.mode,
        topn=args.topn,
        similarity_cutoff=args.similarity_cutoff,
        ppm=args.ppm,
        models_dir=None,
        write_matched_only=True,
    )


if __name__ == "__main__":
    main()
