from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd


def parse_candidates(row: pd.Series, top_n: int = 5):
    """
    Parse candidate compounds into a {compound_name: score} dict.
    Other_Library_compair entries use the last '(' as the score delimiter,
    so names containing parentheses are handled correctly.
    """
    result = {}

    name1 = row.get("Identity")
    score1 = row.get("MS2_similarity_score")
    if pd.notna(name1) and pd.notna(score1):
        try:
            result[str(name1).strip()] = float(score1)
        except (TypeError, ValueError):
            pass

    other = row.get("Other_Library_compair")
    if pd.notna(other):
        pairs = str(other).split(";")
        for p in pairs:
            p = p.strip()
            if not p:
                continue
            last_paren = p.rfind("(")
            if last_paren == -1:
                continue
            name_part = p[:last_paren].strip()
            score_part = p[last_paren + 1 :].strip(")").strip()
            try:
                score = float(score_part)
                if name_part and name_part not in result:
                    result[name_part] = score
                if len(result) >= top_n:
                    break
            except (TypeError, ValueError):
                continue

    return result


def extract_all_annotations_combined(df_method: pd.DataFrame, method_name: str) -> pd.DataFrame:
    """Extract all top annotations into one method-specific string column."""
    result_df = df_method.copy()
    annotations_list = []
    for _, row in df_method.iterrows():
        candidates = parse_candidates(row, top_n=5)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:5]
        formatted = []
        for i, (name, score) in enumerate(sorted_candidates, start=1):
            formatted.append(f"Top{i}: {name} ({score:.4f})")
        if formatted:
            annotations_list.append("; ".join(formatted))
        else:
            annotations_list.append("")
    result_df[f"{method_name}_top5_annotations"] = annotations_list
    return result_df


def merge_four_method_annotations(out_dir: Path, base: str, output_name: str) -> Path:
    cs_df = pd.read_csv(out_dir / f"{base}_CS_result.csv")
    acs_df = pd.read_csv(out_dir / f"{base}_ACS_result.csv")
    spec2vec_df = pd.read_csv(out_dir / f"{base}_Spec2Vec_result.csv")
    ms2deepscore_df = pd.read_csv(out_dir / f"{base}_MS2DeepScore_result.csv")

    cs_combined = extract_all_annotations_combined(cs_df, "CS")
    acs_combined = extract_all_annotations_combined(acs_df, "ACS")
    spec2vec_combined = extract_all_annotations_combined(spec2vec_df, "Spec2Vec")
    ms2deepscore_combined = extract_all_annotations_combined(ms2deepscore_df, "MS2DeepScore")

    cols_to_drop = [
        "Identity",
        "Identity_Mass",
        "Smiles",
        "MS2_similarity_score",
        "Confidence",
        "Other_Library_compair",
    ]

    for df in [cs_combined, acs_combined, spec2vec_combined, ms2deepscore_combined]:
        df.drop(columns=[col for col in cols_to_drop if col in df.columns], inplace=True)

    acs_specific = acs_combined[["ACS_top5_annotations"]]
    spec2vec_specific = spec2vec_combined[["Spec2Vec_top5_annotations"]]
    ms2deepscore_specific = ms2deepscore_combined[["MS2DeepScore_top5_annotations"]]

    all_combined = cs_combined.join(acs_specific)
    all_combined = all_combined.join(spec2vec_specific)
    all_combined = all_combined.join(ms2deepscore_specific)

    output_path = out_dir / output_name
    all_combined.to_csv(output_path, index=False, encoding="utf-8-sig")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge four qualitative method result tables.")
    parser.add_argument("--out_dir", default=".")
    parser.add_argument("--base", default="qual_table")
    parser.add_argument("--output", default="4methodall_combinde_result.csv")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    required = [
        out_dir / f"{args.base}_CS_result.csv",
        out_dir / f"{args.base}_ACS_result.csv",
        out_dir / f"{args.base}_Spec2Vec_result.csv",
        out_dir / f"{args.base}_MS2DeepScore_result.csv",
    ]
    missing = [p.name for p in required if not p.exists()]
    if missing:
        raise FileNotFoundError(f"Missing qualitative result files: {', '.join(missing)}")

    from ms_agent.utils.agent_log import emit_agent_i18n

    output_path = merge_four_method_annotations(out_dir, args.base, args.output)
    emit_agent_i18n(
        f"四法合并结果已写入：{output_path.as_posix()}",
        f"Four-method combined result written: {output_path.as_posix()}",
        level="ok",
    )


if __name__ == "__main__":
    main()
