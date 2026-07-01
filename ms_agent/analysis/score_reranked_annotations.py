from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd


METHOD_ANNOTATION_COLUMNS = [
    "CS_top5_annotations",
    "ACS_top5_annotations",
    "Spec2Vec_top5_annotations",
    "MS2DeepScore_top5_annotations",
]

NEW_TOP_COLUMNS = [f"new_top{i}" for i in range(1, 6)]
DOWNSTREAM_BASE_COLUMNS = ["RT", "MS1mz", "MS1_intensity", "MS2"]


def normalize_compound_name(name: object) -> str:
    """Normalize only for matching; keep original annotations unchanged."""
    if pd.isna(name):
        return ""
    return re.sub(r"\s+", " ", str(name).strip()).casefold()


def parse_method_annotations(cell: object) -> dict[str, list[float]]:
    """
    Parse a cell like:
    Top1: Compound A (0.1234); Top2: Compound (with parens) (0.2345)
    """
    scores_by_name: dict[str, list[float]] = {}
    if pd.isna(cell):
        return scores_by_name

    text = str(cell).strip()
    if not text:
        return scores_by_name

    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue

        part = re.sub(r"^Top\d+\s*:\s*", "", part)
        last_paren = part.rfind("(")
        if last_paren == -1:
            continue

        name = part[:last_paren].strip()
        score_text = part[last_paren + 1 :].strip().rstrip(")").strip()
        key = normalize_compound_name(name)
        if not key:
            continue

        try:
            score = float(score_text)
        except ValueError:
            continue

        scores_by_name.setdefault(key, []).append(score)

    return scores_by_name


def collect_row_scores(row: pd.Series) -> dict[str, list[float]]:
    row_scores: dict[str, list[float]] = {}
    for column in METHOD_ANNOTATION_COLUMNS:
        for name, scores in parse_method_annotations(row.get(column)).items():
            row_scores.setdefault(name, []).extend(scores)
    return row_scores


def collect_row_method_scores(row: pd.Series) -> dict[str, list[float]]:
    row_scores: dict[str, list[float]] = {}
    for column in METHOD_ANNOTATION_COLUMNS:
        method_scores = parse_method_annotations(row.get(column))
        for name, scores in method_scores.items():
            row_scores.setdefault(name, []).append(max(scores) if scores else 0.0)
    return row_scores


def add_reranked_average_scores(combined_df: pd.DataFrame, reranked_df: pd.DataFrame) -> pd.DataFrame:
    if len(combined_df) != len(reranked_df):
        raise ValueError(
            "Combined and reranked tables must have the same number of rows: "
            f"{len(combined_df)} != {len(reranked_df)}"
        )

    missing_method_cols = [col for col in METHOD_ANNOTATION_COLUMNS if col not in combined_df.columns]
    if missing_method_cols:
        raise ValueError(f"Combined table missing method annotation columns: {missing_method_cols}")

    missing_new_top_cols = [col for col in NEW_TOP_COLUMNS if col not in reranked_df.columns]
    if missing_new_top_cols:
        raise ValueError(f"Reranked table missing new_top columns: {missing_new_top_cols}")

    result_df = reranked_df.copy()
    per_row_scores = [collect_row_method_scores(row) for _, row in combined_df.iterrows()]

    for top_col in NEW_TOP_COLUMNS:
        score_col = f"{top_col}_score"
        values: list[object] = []
        for row_idx, annotation in enumerate(result_df[top_col]):
            key = normalize_compound_name(annotation)
            scores = per_row_scores[row_idx].get(key, [])
            if scores:
                values.append(round(sum(scores) / len(METHOD_ANNOTATION_COLUMNS), 4))
            else:
                values.append(pd.NA)
        result_df[score_col] = values

    return result_df


def load_library(library_path: Path | None) -> pd.DataFrame:
    if library_path is None:
        return pd.DataFrame()
    if not library_path.exists():
        raise FileNotFoundError(f"Library file not found: {library_path}")

    return pd.read_csv(
        library_path,
        sep=None,
        engine="python",
        usecols=lambda col: col in {"Compound", "Smile", "calculated_mass"},
    )


def normalize_library_names(library: pd.DataFrame) -> pd.DataFrame:
    if library.empty or "Compound" not in library.columns:
        return library
    out = library.copy()
    out["_compound_key"] = out["Compound"].map(normalize_compound_name)
    valid_names = out["Compound"].notna() & (out["Compound"].astype(str).str.strip() != "")
    out.attrs["smiles_by_name"] = {}
    out.attrs["mass_by_name"] = {}
    out.attrs["smiles_by_key"] = {}
    out.attrs["mass_by_key"] = {}
    if "Smile" in out.columns:
        smiles_df = out.loc[valid_names & out["Smile"].notna(), ["Compound", "_compound_key", "Smile"]].drop_duplicates(
            "Compound",
            keep="first",
        )
        out.attrs["smiles_by_name"] = dict(zip(smiles_df["Compound"], smiles_df["Smile"]))
        smiles_key_df = smiles_df[smiles_df["_compound_key"] != ""].drop_duplicates("_compound_key", keep="first")
        out.attrs["smiles_by_key"] = dict(zip(smiles_key_df["_compound_key"], smiles_key_df["Smile"]))
    if "calculated_mass" in out.columns:
        mass_df = out.loc[
            valid_names & out["calculated_mass"].notna(),
            ["Compound", "_compound_key", "calculated_mass"],
        ].drop_duplicates("Compound", keep="first")
        out.attrs["mass_by_name"] = dict(zip(mass_df["Compound"], mass_df["calculated_mass"]))
        mass_key_df = mass_df[mass_df["_compound_key"] != ""].drop_duplicates("_compound_key", keep="first")
        out.attrs["mass_by_key"] = dict(zip(mass_key_df["_compound_key"], mass_key_df["calculated_mass"]))
    return out


def name_to_smiles(name: object, library: pd.DataFrame) -> object:
    if library.empty or "Compound" not in library.columns or "Smile" not in library.columns:
        return pd.NA

    smiles_by_name = library.attrs.get("smiles_by_name", {})
    if name in smiles_by_name:
        return smiles_by_name[name]

    key = normalize_compound_name(name)
    smiles_by_key = library.attrs.get("smiles_by_key", {})
    if key and key in smiles_by_key:
        return smiles_by_key[key]
    return pd.NA


def name_to_mass(name: object, library: pd.DataFrame) -> object:
    if library.empty or "Compound" not in library.columns or "calculated_mass" not in library.columns:
        return pd.NA

    mass_by_name = library.attrs.get("mass_by_name", {})
    if name in mass_by_name:
        return mass_by_name[name]

    key = normalize_compound_name(name)
    mass_by_key = library.attrs.get("mass_by_key", {})
    if key and key in mass_by_key:
        return mass_by_key[key]
    return pd.NA


def format_other_library_compare(row: pd.Series) -> object:
    others = []
    for i in range(2, 6):
        name = row.get(f"new_top{i}")
        score = row.get(f"new_top{i}_score")
        if pd.isna(name) or str(name).strip() == "" or pd.isna(score):
            continue
        try:
            others.append(f"{str(name).strip()} ({float(score):.4f})")
        except (TypeError, ValueError):
            continue
    return "; ".join(others) if others else pd.NA


def deduplicate_downstream_table(df: pd.DataFrame, preferred_keys: list[str]) -> pd.DataFrame:
    keys = [col for col in preferred_keys if col in df.columns]
    if not keys:
        return df.drop_duplicates().copy()
    return df.drop_duplicates(subset=keys, keep="first").copy()


def build_downstream_tables(
    combined_df: pd.DataFrame,
    scored_df: pd.DataFrame,
    library: pd.DataFrame,
    *,
    threshold: float = 0.9,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if len(combined_df) != len(scored_df):
        raise ValueError(
            "Combined and scored reranked tables must have the same number of rows: "
            f"{len(combined_df)} != {len(scored_df)}"
        )

    result_df = pd.DataFrame(index=scored_df.index)
    for column in DOWNSTREAM_BASE_COLUMNS:
        if column in combined_df.columns:
            result_df[column] = combined_df[column]
        elif column in scored_df.columns:
            result_df[column] = scored_df[column]

    result_df["Identity"] = scored_df["new_top1"]
    result_df["Identity_Mass"] = scored_df["new_top1"].map(lambda x: name_to_mass(x, library))
    result_df["Smiles"] = scored_df["new_top1"].map(lambda x: name_to_smiles(x, library))
    result_df["MS2_similarity_score"] = pd.to_numeric(scored_df["new_top1_score"], errors="coerce")
    has_identity = result_df["Identity"].notna() & (result_df["Identity"].astype(str).str.strip() != "")
    result_df["Confidence"] = "Level III"
    result_df.loc[has_identity, "Confidence"] = "Level II"
    result_df.loc[
        has_identity & (result_df["MS2_similarity_score"] > float(threshold)),
        "Confidence",
    ] = "Level I"
    result_df["Other_Library_compair"] = scored_df.apply(format_other_library_compare, axis=1)

    matched_mask = has_identity
    all_df = result_df[matched_mask].copy()
    nomatch_df = result_df[~matched_mask].copy()
    all_df = deduplicate_downstream_table(all_df, ["RT", "Identity"])
    nomatch_df = deduplicate_downstream_table(nomatch_df, ["RT"])

    return all_df, nomatch_df


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Add average four-method scores for reranked qualitative annotations."
    )
    parser.add_argument("--combined", required=True, help="Path to 4methodall_combinde_result.csv")
    parser.add_argument(
        "--reranked",
        required=True,
        help="Path to 4methodall_combinde_result_reranked.csv",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Output path. Defaults to overwriting --reranked.",
    )
    parser.add_argument(
        "--library",
        default="",
        help="Local library file used to map new_top names to Smile/calculated_mass.",
    )
    parser.add_argument(
        "--all-output",
        default="",
        help="Optional downstream-compatible all.csv output path.",
    )
    parser.add_argument(
        "--nomatch-output",
        default="",
        help="Optional downstream-compatible nomatch.csv output path.",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.9,
        help="Top1 score threshold for Level I; scores must be greater than this value. Lower scored annotations become Level II; no top1 becomes Level III.",
    )
    args = parser.parse_args()

    combined_path = Path(args.combined)
    reranked_path = Path(args.reranked)
    output_path = Path(args.output) if args.output else reranked_path
    library_path = Path(args.library) if args.library else None

    combined_df = pd.read_csv(combined_path)
    reranked_df = pd.read_csv(reranked_path)
    scored_df = add_reranked_average_scores(combined_df, reranked_df)
    scored_df.to_csv(output_path, index=False, encoding="utf-8-sig")
    from ms_agent.utils.agent_log import emit_agent_i18n

    emit_agent_i18n(
        f"重排注释打分已写入：{output_path.as_posix()}",
        f"Reranked annotation scores written: {output_path.as_posix()}",
        level="ok",
    )

    if args.all_output or args.nomatch_output:
        library = normalize_library_names(load_library(library_path))
        all_df, nomatch_df = build_downstream_tables(
            combined_df,
            scored_df,
            library,
            threshold=args.threshold,
        )
        if args.all_output:
            all_output_path = Path(args.all_output)
            all_output_path.parent.mkdir(parents=True, exist_ok=True)
            all_df.to_csv(all_output_path, index=False, encoding="utf-8-sig")
            emit_agent_i18n(
                f"下游 all.csv 已写入：{all_output_path.as_posix()}",
                f"Downstream all.csv written: {all_output_path.as_posix()}",
                level="ok",
            )
        if args.nomatch_output:
            nomatch_output_path = Path(args.nomatch_output)
            nomatch_output_path.parent.mkdir(parents=True, exist_ok=True)
            nomatch_df.to_csv(nomatch_output_path, index=False, encoding="utf-8-sig")
            emit_agent_i18n(
                f"下游 nomatch.csv 已写入：{nomatch_output_path.as_posix()}",
                f"Downstream nomatch.csv written: {nomatch_output_path.as_posix()}",
                level="ok",
            )


if __name__ == "__main__":
    main()
