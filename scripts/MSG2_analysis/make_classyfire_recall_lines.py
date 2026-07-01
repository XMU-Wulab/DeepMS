from pathlib import Path
from textwrap import fill
import shutil

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import FormatStrFormatter


PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_DIR = PROJECT_ROOT / "out" / "qual" / "MassSpecGym"
OUTPUT_DIR = INPUT_DIR / "classyfire_recall_lines_top12_remaining"

FILES = {
    "CS": "result_CS.csv",
    "ACS": "result_ACS.csv",
    "Spec2vec": "result_Spec2Vec.csv",
    "MS2DeepScore": "result_MS2DeepScore.csv",
    "LLM": "LLM_result.csv",
}

METHODS = ["CS", "ACS", "Spec2vec", "MS2DeepScore", "LLM"]
COLORS = {
    "CS": "#7B8FBF",
    "ACS": "#8CCDDC",
    "Spec2vec": "#69BFAF",
    "MS2DeepScore": "#F5BFAE",
    "LLM": "#E85F4F",
}
MARKERS = {
    "CS": "o",
    "ACS": "s",
    "Spec2vec": "^",
    "MS2DeepScore": "D",
    "LLM": "o",
}


plt.rcParams.update(
    {
        "font.family": "Arial",
        "font.size": 8,
        "axes.titlesize": 8.5,
        "axes.labelsize": 8.5,
        "xtick.labelsize": 7.5,
        "ytick.labelsize": 7.5,
        "legend.fontsize": 8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.linewidth": 0.8,
        "xtick.major.width": 0.8,
        "ytick.major.width": 0.8,
        "xtick.major.size": 3,
        "ytick.major.size": 3,
        "figure.dpi": 300,
        "savefig.dpi": 600,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.04,
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    }
)


def as_bool_frame(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Return boolean columns robustly from bool/int/string CSV content."""
    out = pd.DataFrame(index=df.index)
    for col in columns:
        s = df[col]
        if s.dtype == bool:
            out[col] = s.fillna(False)
        elif pd.api.types.is_numeric_dtype(s):
            out[col] = s.fillna(0).astype(float) != 0
        else:
            out[col] = (
                s.fillna("")
                .astype(str)
                .str.strip()
                .str.lower()
                .isin(["true", "1", "yes", "y", "t"])
            )
    return out


def cumulative_recall(df: pd.DataFrame, top_columns: list[str]) -> pd.DataFrame:
    bools = as_bool_frame(df, top_columns)
    rows = []
    for classyfire_superclass, idx in df.groupby("classyfire_superclass", sort=False).groups.items():
        sub = bools.loc[idx, top_columns]
        n = len(sub)
        cumulative = np.zeros(n, dtype=bool)
        for k, col in enumerate(top_columns, start=1):
            cumulative |= sub[col].to_numpy(dtype=bool)
            rows.append(
                {
                    "classyfire_superclass": classyfire_superclass,
                    "k": k,
                    "recall": float(cumulative.mean()),
                    "n": int(n),
                }
            )
    return pd.DataFrame(rows)


def load_method(method: str, class_map: pd.DataFrame | None = None) -> pd.DataFrame:
    path = INPUT_DIR / FILES[method]
    df = pd.read_csv(path, low_memory=False)

    if method == "LLM":
        top_columns = [f"top{k}_correct" for k in range(1, 6)]
        if "classyfire_superclass" not in df.columns:
            if class_map is None:
                raise ValueError("LLM file has no classyfire_superclass and no class map was provided.")
            df = df.merge(class_map, on="identifier", how="left", validate="many_to_one")
    else:
        top_columns = [f"same_mol_top{k}" for k in range(1, 6)]

    required = ["identifier", "classyfire_superclass", *top_columns]
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"{path.name} is missing columns: {missing}")

    work = df[required].copy()
    work = work.dropna(subset=["classyfire_superclass"])
    recall = cumulative_recall(work, top_columns)
    recall.insert(0, "method", method)
    return recall


def local_ylim(values: np.ndarray) -> tuple[float, float]:
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return 0.0, 1.0
    ymin = max(0.0, values.min())
    ymax = min(1.0, values.max())
    if np.isclose(ymin, ymax):
        pad = 0.05 if ymax > 0.95 else 0.08
        return max(0.0, ymin - pad), min(1.0, ymax + pad)
    pad = max(0.03, (ymax - ymin) * 0.22)
    return max(0.0, ymin - pad), min(1.0, ymax + pad)


def plot_panel_grid(
    summary: pd.DataFrame,
    classes: list[str],
    counts: pd.Series,
    filename_stem: str,
    nrows: int,
    ncols: int,
    figsize: tuple[float, float],
) -> None:
    fig, axes = plt.subplots(nrows, ncols, figsize=figsize)
    axes = np.asarray(axes).reshape(-1)
    x = np.arange(1, 6)

    for ax, superclass in zip(axes, classes):
        sub = summary[summary["classyfire_superclass"] == superclass]
        for method in METHODS:
            msub = sub[sub["method"] == method].sort_values("k")
            if msub.empty:
                continue
            ax.plot(
                x,
                msub["recall"].to_numpy(),
                color=COLORS[method],
                marker=MARKERS[method],
                markersize=3.6 if method != "LLM" else 4.2,
                linewidth=1.35 if method != "LLM" else 1.65,
                markeredgewidth=0.0,
                label=method,
                zorder=3 if method == "LLM" else 2,
            )

        vals = sub["recall"].to_numpy()
        y0, y1 = local_ylim(vals)
        ax.set_ylim(y0, y1)
        ax.set_yticks(np.linspace(y0, y1, 4))
        ax.yaxis.set_major_formatter(FormatStrFormatter("%.2f"))
        ax.set_xlim(0.85, 5.15)
        ax.set_xticks(x)
        ax.grid(axis="y", color="#E6E6E6", linewidth=0.65)
        ax.set_title(f"{fill(superclass, width=30)}\n(n = {counts[superclass]:,})", pad=5)
        ax.set_xlabel("k")
        ax.set_ylabel("Recall@k")

    for ax in axes[len(classes) :]:
        ax.axis("off")

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="lower center",
        ncol=len(METHODS),
        frameon=False,
        bbox_to_anchor=(0.5, 0.01),
        handlelength=1.7,
        columnspacing=1.2,
    )
    fig.tight_layout(rect=(0.02, 0.08, 0.98, 0.98), w_pad=1.2, h_pad=1.4)

    for ext in ["png", "pdf", "svg"]:
        fig.savefig(OUTPUT_DIR / f"{filename_stem}.{ext}")
    plt.close(fig)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    reference = pd.read_csv(INPUT_DIR / FILES["CS"], usecols=["identifier", "classyfire_superclass"])
    class_map = reference.drop_duplicates("identifier")
    counts = reference["classyfire_superclass"].value_counts(dropna=True)
    counts.to_frame("n").rename_axis("classyfire_superclass").to_csv(
        OUTPUT_DIR / "classyfire_class_counts.csv", encoding="utf-8-sig"
    )

    top12_classes = counts.head(12).index.tolist()
    remaining_classes = counts.iloc[12:].index.tolist()

    summary = pd.concat([load_method(method, class_map=class_map) for method in METHODS], ignore_index=True)
    summary["class_count_order"] = summary["classyfire_superclass"].map(
        {name: i + 1 for i, name in enumerate(counts.index)}
    )
    summary.to_csv(OUTPUT_DIR / "classyfire_recall_summary.csv", index=False, encoding="utf-8-sig")

    plot_panel_grid(
        summary,
        top12_classes,
        counts,
        filename_stem="classyfire_recall_top12",
        nrows=3,
        ncols=4,
        figsize=(11.2, 7.6),
    )
    plot_panel_grid(
        summary,
        remaining_classes,
        counts,
        filename_stem="classyfire_recall_remaining",
        nrows=2,
        ncols=3,
        figsize=(8.7, 5.6),
    )

    shutil.copy2(Path(__file__), OUTPUT_DIR / Path(__file__).name)
    print(f"Saved figures and data to: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
