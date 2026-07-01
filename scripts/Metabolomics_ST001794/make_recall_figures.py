from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


METHODS = ["CS", "ACS", "Spec2vec", "MS2DeepScore", "LLM"]
RECALL_LEVELS = [1, 3, 5]
MODE_LABELS = {"NEG": "Negative ion mode", "POS": "Positive ion mode"}

COLORS = {
    "CS": "#7B8FBF",
    "ACS": "#8CCDDC",
    "Spec2vec": "#69BFAF",
    "MS2DeepScore": "#F5BFAE",
    "LLM": "#E85F4F",
}


def recall_at_k(ranks: pd.Series, k: int) -> float:
    ranks = pd.to_numeric(ranks, errors="coerce").fillna(0)
    return ((ranks > 0) & (ranks <= k)).mean()


def collect_recall(input_dir: Path) -> pd.DataFrame:
    records = []
    for mode in ["NEG", "POS"]:
        files = sorted(input_dir.glob(f"All_result_{mode}_*.xlsx"))
        if len(files) != 3:
            raise ValueError(f"Expected 3 files for {mode}, found {len(files)}.")

        for file_path in files:
            repeat = file_path.stem.split("_")[-1]
            df = pd.read_excel(file_path)
            missing = [method for method in METHODS if method not in df.columns]
            if missing:
                raise ValueError(f"{file_path.name} is missing columns: {missing}")

            for method in METHODS:
                for k in RECALL_LEVELS:
                    records.append(
                        {
                            "mode": mode,
                            "repeat": repeat,
                            "file": file_path.name,
                            "method": method,
                            "recall_level": f"Recall@{k}",
                            "k": k,
                            "recall": recall_at_k(df[method], k),
                            "n": len(df),
                        }
                    )
    return pd.DataFrame.from_records(records)


def summarize(recall_df: pd.DataFrame) -> pd.DataFrame:
    return (
        recall_df.groupby(["mode", "method", "recall_level", "k"], as_index=False)
        .agg(
            mean=("recall", "mean"),
            sd=("recall", "std"),
            sem=("recall", lambda x: x.std(ddof=1) / np.sqrt(len(x))),
            n_repeats=("recall", "size"),
            n_compounds=("n", "first"),
        )
        .sort_values(["mode", "k", "method"])
    )


def apply_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "Arial",
            "font.size": 9,
            "axes.labelsize": 10,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "legend.fontsize": 6.8,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.linewidth": 0.65,
            "xtick.major.width": 0.65,
            "ytick.major.width": 0.65,
            "xtick.major.size": 3.0,
            "ytick.major.size": 3.0,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
        }
    )


def plot_mode(summary_df: pd.DataFrame, mode: str, out_dir: Path) -> None:
    mode_df = summary_df[summary_df["mode"] == mode].copy()
    x = np.arange(len(RECALL_LEVELS))
    width = 0.15
    offsets = (np.arange(len(METHODS)) - (len(METHODS) - 1) / 2) * width

    fig, ax = plt.subplots(figsize=(3.23, 3.0), facecolor="white")
    fig.subplots_adjust(left=0.12, right=0.975, bottom=0.16, top=0.83)
    ax.set_facecolor("white")
    for method, offset in zip(METHODS, offsets):
        method_df = (
            mode_df[mode_df["method"] == method]
            .set_index("k")
            .loc[RECALL_LEVELS]
            .reset_index()
        )
        means = method_df["mean"].to_numpy()
        yerr = method_df["sd"].to_numpy() if method == "LLM" else None
        bars = ax.bar(
            x + offset,
            means,
            width=width * 0.94,
            label=method,
            color=COLORS[method],
            edgecolor="none",
            linewidth=0,
            yerr=yerr,
            error_kw={
                "ecolor": "#2f2f2f",
                "elinewidth": 0.75,
                "capsize": 2.2,
                "capthick": 0.75,
            },
            zorder=3,
        )
        if method == "LLM":
            for bar, value in zip(bars, means):
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    bar.get_height() + 0.026,
                    f"{value:.2f}",
                    ha="center",
                    va="bottom",
                    fontsize=8,
                    color="black",
                )

    ax.set_ylabel("Recall")
    ax.set_xticks(x)
    ax.set_xticklabels([f"Recall@{k}" for k in RECALL_LEVELS])
    ax.set_ylim(0, min(1.05, max(0.82, mode_df["mean"].max() + mode_df["sd"].fillna(0).max() + 0.11)))
    ax.yaxis.grid(True, color="#e2e2e2", linewidth=0.65, zorder=0)
    ax.set_axisbelow(True)
    ax.legend(
        frameon=False,
        ncol=len(METHODS),
        loc="upper center",
        bbox_to_anchor=(0.5, 1.18),
        handlelength=0.75,
        columnspacing=0.42,
        borderaxespad=0.0,
    )
    ax.text(
        0.5,
        1.03,
        MODE_LABELS[mode],
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=10,
        color="black",
    )

    stem = f"recall_{mode.lower()}_ion"
    for ext in ["pdf", "svg", "png"]:
        fig.savefig(out_dir / f"{stem}.{ext}", dpi=600, bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)


def main() -> None:
    input_dir = Path(".")
    out_dir = Path("figures")
    out_dir.mkdir(exist_ok=True)

    apply_style()
    recall_df = collect_recall(input_dir)
    summary_df = summarize(recall_df)

    recall_df.to_csv(out_dir / "recall_by_repeat.csv", index=False)
    summary_df.to_csv(out_dir / "recall_summary_mean_sd.csv", index=False)

    for mode in ["NEG", "POS"]:
        plot_mode(summary_df, mode, out_dir)

    print("Saved figures and statistics to:", out_dir.resolve())


if __name__ == "__main__":
    main()
