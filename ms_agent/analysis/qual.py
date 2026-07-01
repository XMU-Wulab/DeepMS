from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns


@dataclass(frozen=True)
class QualArtifacts:
    summary: pd.DataFrame
    top_hits: pd.DataFrame
    figures: Optional[Dict[str, str]] = None
    notes: tuple[str, ...] = ()


def summarize_qual(df: pd.DataFrame, *, name_col: Optional[str], score_col: Optional[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Return:
    - summary: key metrics
    - top_hits: top 50 by score (if score exists) else by frequency
    """
    n_rows = int(len(df))
    n_cols = int(len(df.columns))

    summary_rows = [{"metric": "rows", "value": n_rows}, {"metric": "cols", "value": n_cols}]
    if name_col and name_col in df.columns:
        names = df[name_col].astype(str)
        summary_rows.append({"metric": "unique_names", "value": int(names.nunique(dropna=True))})
        top_freq = names.value_counts(dropna=True).head(30).reset_index()
        top_freq.columns = ["name", "count"]
    else:
        top_freq = pd.DataFrame(columns=["name", "count"])

    summary = pd.DataFrame(summary_rows)

    if score_col and score_col in df.columns:
        d = df.copy()
        d["_score"] = pd.to_numeric(d[score_col], errors="coerce")
        d = d.sort_values("_score", ascending=False)
        cols = []
        if name_col and name_col in d.columns:
            cols.append(name_col)
        cols.append(score_col)
        top = d[cols].head(50).copy()
        top = top.rename(columns={name_col: "name"} if name_col else {})
    else:
        top = top_freq.head(50).copy()

    return summary, top


def save_qual_plots(
    df: pd.DataFrame,
    *,
    out_dir: str | Path,
    prefix: str = "qual",
    name_col: Optional[str] = None,
    score_col: Optional[str] = None,
) -> Dict[str, str]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    figs: Dict[str, str] = {}

    # User-preferred palette for bar charts (cycle if needed).
    # Note: user wrote "#O2AFAC" with letter 'O'; hex should use digit '0', so we use "#02AFAC".
    _BAR_COLORS = [
        "#02AFAC",
        "#B379B4",
        "#4D97CD",
        "#8B96AD",
        "#DB6968",
        "#EFCA72",
        "#93CC82",
        "#88C4E8",
        "#F6948D",
    ]

    def _cycle_colors(n: int) -> list[str]:
        if n <= 0:
            return []
        return [_BAR_COLORS[i % len(_BAR_COLORS)] for i in range(n)]

    if name_col and name_col in df.columns:
        vc = df[name_col].astype(str).value_counts(dropna=True).head(20)
        if len(vc) > 0:
            fig = plt.figure(figsize=(9.0, 4.2))
            ax = fig.add_subplot(111)
            labels = vc.index.astype(str)[::-1]
            values = vc.to_numpy()[::-1]
            ax.barh(
                labels,
                values,
                color=_cycle_colors(len(values)),
                edgecolor="black",
                linewidth=1.0,
            )
            ax.set_title("Top identifications (by frequency)")
            ax.set_xlabel("Count")
            fig.tight_layout()
            p = out_dir / f"{prefix}_top_names.png"
            fig.savefig(p, dpi=170)
            plt.close(fig)
            figs["qual_top_names_png"] = str(p.as_posix())

    if score_col and score_col in df.columns:
        s = pd.to_numeric(df[score_col], errors="coerce").dropna()
        if len(s) > 10:
            fig = plt.figure(figsize=(6.8, 4.2))
            ax = fig.add_subplot(111)
            ax.hist(s.to_numpy(), bins=40, color="tab:cyan", alpha=0.85)
            ax.set_title(f"Score distribution ({score_col})")
            ax.set_xlabel("Score")
            ax.set_ylabel("Count")
            fig.tight_layout()
            p = out_dir / f"{prefix}_score_hist.png"
            fig.savefig(p, dpi=170)
            plt.close(fig)
            figs["qual_score_hist_png"] = str(p.as_posix())

    return figs


def generate_qual_figures(
    all_df: Optional[pd.DataFrame],
    nomatch_df: Optional[pd.DataFrame],
    out_dir: Path,
) -> Dict[str, str]:
    """
    Generate specialized qualitative analysis figures:
    1. Level Distribution Pie Chart
    2. Match vs No-Match Pie Chart
    3. RT vs m/z Scatter Plot (colored by Level/Status)
    """
    figs = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    sns.set_theme(style="whitegrid")

    # User-preferred palette (hex colors). If more colors are needed, we extend with a soft pastel palette.
    _PREFERRED_COLORS = ["#98CFE6", "#ADE7A8", "#F39F4E", "#EEB7D3", "#DBDAD3"]

    def _pick_colors(n: int) -> list[str]:
        if n <= 0:
            return []
        if n <= len(_PREFERRED_COLORS):
            return _PREFERRED_COLORS[:n]
        extra = list(sns.color_palette("pastel", n_colors=n - len(_PREFERRED_COLORS)).as_hex())
        return _PREFERRED_COLORS + extra

    def _find_level_col(df: pd.DataFrame) -> Optional[str]:
        # MDRB 常见：Confidence="Level I/II/III"
        # 也可能有：level="level I/II/III"
        if "Confidence" in df.columns:
            return "Confidence"
        if "level" in df.columns:
            return "level"
        return None

    def _is_level_i(series: pd.Series) -> pd.Series:
        s = series.astype(str).str.strip().str.lower()
        # cover: "Level I", "level I", "I", etc. (prefer explicit)
        return s.isin({"level i", "i", "level 1", "1"})

    def _has_biopath_levels(series: pd.Series) -> bool:
        """
        Whether annotation includes Level II/III.
        If not, we collapse plots into Matched vs No match.
        """
        s = series.astype(str).str.strip().str.lower()
        return bool(s.isin({"level ii", "level iii", "ii", "iii", "level 2", "level 3", "2", "3"}).any())

    def _to_score(series: pd.Series) -> pd.Series:
        return pd.to_numeric(series, errors="coerce")

    level_col = None
    if all_df is not None and not all_df.empty:
        level_col = _find_level_col(all_df)

    # -------------------------
    # (1) 注释比例：Level I/II/III + No match
    # 若不涉及生源途径（无 Level II/III），则折叠为 Matched + No match
    # -------------------------
    if all_df is not None and not all_df.empty:
        try:
            n_nomatch = 0
            if nomatch_df is not None and not nomatch_df.empty:
                # nomatch.csv 通常就是"有 MS2 但未匹配"的集合；若存在 MS2 列则进一步确保非空
                if "MS2" in nomatch_df.columns:
                    mask = nomatch_df["MS2"].notna() & (nomatch_df["MS2"].astype(str).str.strip() != "")
                    n_nomatch = int(mask.sum())
                else:
                    n_nomatch = int(len(nomatch_df))

            if level_col is not None:
                has_biopath = _has_biopath_levels(all_df[level_col])
                if has_biopath:
                    level_counts = all_df[level_col].value_counts()
                    # Normalize labels to English format and sort by level
                    label_map = {}
                    for label in level_counts.index:
                        label_str = str(label).strip()
                        label_lower = label_str.lower()
                        if label_lower in {"level i", "i", "level 1", "1"}:
                            label_map["Level I"] = level_counts[label]
                        elif label_lower in {"level ii", "ii", "level 2", "2"}:
                            label_map["Level II"] = level_counts[label]
                        elif label_lower in {"level iii", "iii", "level 3", "3"}:
                            label_map["Level III"] = level_counts[label]
                        else:
                            label_map[label_str] = level_counts[label]
                    
                    # Sort by level order
                    sorted_labels = []
                    sorted_values = []
                    for level in ["Level I", "Level II", "Level III"]:
                        if level in label_map:
                            sorted_labels.append(level)
                            sorted_values.append(int(label_map[level]))
                    # Add any other labels
                    for label, value in label_map.items():
                        if label not in ["Level I", "Level II", "Level III"]:
                            sorted_labels.append(label)
                            sorted_values.append(int(value))
                    
                    labels = sorted_labels + ["No match"]
                    values = sorted_values + [n_nomatch]
                else:
                    labels = ["Matched", "No match"]
                    values = [int(len(all_df)), n_nomatch]
            else:
                labels = ["Matched", "No match"]
                values = [int(len(all_df)), n_nomatch]

            if sum(values) > 0:
                fig, ax = plt.subplots(figsize=(5, 5))
                ax.pie(
                    values,
                    labels=labels,
                    autopct="%1.1f%%",
                    startangle=140,
                    colors=_pick_colors(len(values)),
                    wedgeprops={"edgecolor": "black", "linewidth": 1.2},
                )
                ax.set_title("Annotation proportion")
                p = out_dir / "qual_annotation_pie.png"
                fig.savefig(p, bbox_inches="tight", dpi=150)
                plt.close(fig)
                figs["qual_annotation_pie"] = str(p.relative_to(out_dir.parent).as_posix())
        except Exception:
            pass

    # -------------------------
    # (2) RT vs m/z Scatter：Level I/II/III + No match
    # 若不涉及生源途径（无 Level II/III），则折叠为 Matched + No match
    # -------------------------
    # Combine data
    data_list = []
    if all_df is not None and not all_df.empty:
        temp = all_df.copy()
        if level_col is not None and _has_biopath_levels(temp[level_col]):
            temp["Status"] = temp[level_col].astype(str)
        else:
            temp["Status"] = "Matched"
        data_list.append(temp)
    
    if nomatch_df is not None and not nomatch_df.empty:
        temp = nomatch_df.copy()
        temp["Status"] = "No match"
        data_list.append(temp)

    if data_list:
        try:
            combined = pd.concat(data_list, ignore_index=True)
            # Ensure required columns exist
            if "RT" in combined.columns and ("MS1mz" in combined.columns or "mz" in combined.columns):
                mz_col = "MS1mz" if "MS1mz" in combined.columns else "mz"
                
                fig, ax = plt.subplots(figsize=(10, 5))
                sns.scatterplot(
                    data=combined,
                    x="RT",
                    y=mz_col,
                    hue="Status",
                    alpha=0.7,
                    s=20,
                    ax=ax,
                    palette="deep"
                )
                ax.set_title("Feature Distribution (RT vs m/z)")
                ax.set_xlabel("Retention Time (min)")
                ax.set_ylabel("m/z")
                ax.legend(bbox_to_anchor=(1.05, 1), loc='upper left')
                
                p = out_dir / "qual_scatter.png"
                fig.savefig(p, bbox_inches="tight", dpi=150)
                plt.close(fig)
                figs["qual_scatter"] = str(p.relative_to(out_dir.parent).as_posix())
        except Exception:
            pass

    return figs
