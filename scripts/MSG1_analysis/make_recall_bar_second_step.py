from pathlib import Path
import shutil

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import FormatStrFormatter


METHODS = ["CS", "ACS", "Spec2vec", "MS2DeepScore", "LLM"]
RECALL_LEVELS = [1, 3, 5]
SUMMARY_FILES = {
    "CS": "metrics_summary_CS.csv",
    "ACS": "metrics_summary_ACS.csv",
    "Spec2vec": "metrics_summary_Spec2Vec.csv",
    "MS2DeepScore": "metrics_summary_MS2DeepScore.csv",
}
LLM_FILES = [
    "4+LLM_result_GPT5.5_1.csv",
    "4+LLM_result_GPT5.5_2.csv",
    "4+LLM_result_GPT5.5_3.csv",
]
COLORS = {
    "CS": "#7B8FBF",
    "ACS": "#8CCDDC",
    "Spec2vec": "#69BFAF",
    "MS2DeepScore": "#F5BFAE",
    "LLM": "#E85F4F",
}


def load_summary(input_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    replicate_records = []

    for method, filename in SUMMARY_FILES.items():
        df = pd.read_csv(input_dir / filename)
        row = df.iloc[0]
        values = {
            1: row["recall_top1"],
            3: row["cumulative_recall_top3"],
            5: row["cumulative_recall_top5"],
        }
        for k, value in values.items():
            replicate_records.append(
                {
                    "method": method,
                    "repeat": "summary",
                    "k": k,
                    "recall_level": f"Recall@{k}",
                    "recall": float(value),
                    "total_samples": int(row["total_samples"]),
                }
            )

    for i, filename in enumerate(LLM_FILES, start=1):
        df = pd.read_csv(input_dir / filename)
        row = df.iloc[0]
        for k in RECALL_LEVELS:
            replicate_records.append(
                {
                    "method": "LLM",
                    "repeat": str(i),
                    "k": k,
                    "recall_level": f"Recall@{k}",
                    "recall": float(row[f"recall{k}"]),
                    "total_samples": np.nan,
                }
            )

    by_repeat = pd.DataFrame.from_records(replicate_records)
    summary = (
        by_repeat.groupby(["method", "k", "recall_level"], as_index=False)
        .agg(
            mean=("recall", "mean"),
            sd=("recall", lambda x: x.std(ddof=1) if len(x) > 1 else 0.0),
            n_repeats=("recall", "size"),
            total_samples=("total_samples", "first"),
        )
        .sort_values(["k", "method"])
    )
    return by_repeat, summary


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


def plot_bar(summary: pd.DataFrame, out_dir: Path) -> None:
    x = np.arange(len(RECALL_LEVELS))
    width = 0.15
    offsets = (np.arange(len(METHODS)) - (len(METHODS) - 1) / 2) * width

    fig, ax = plt.subplots(figsize=(3.23, 3.0), facecolor="white")
    fig.subplots_adjust(left=0.12, right=0.975, bottom=0.16, top=0.83)
    ax.set_facecolor("white")

    for method, offset in zip(METHODS, offsets):
        method_df = summary[summary["method"] == method].set_index("k").loc[RECALL_LEVELS].reset_index()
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
                    bar.get_height() + 0.007,
                    f"{value:.2f}",
                    ha="center",
                    va="bottom",
                    fontsize=8,
                    color="black",
                )

    ax.set_ylabel("Recall")
    ax.set_xticks(x)
    ax.set_xticklabels([f"Recall@{k}" for k in RECALL_LEVELS])
    ax.set_ylim(0.8, 1.02)
    ax.set_yticks([0.8, 0.9, 1.0])
    ax.yaxis.set_major_formatter(FormatStrFormatter("%.1f"))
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
        "MassSpecGym",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=10,
        color="black",
    )

    for ext in ["pdf", "svg", "png"]:
        fig.savefig(out_dir / f"recall_bar_second_step.{ext}", dpi=600, bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)


def main() -> None:
    input_dir = Path(".")
    out_dir = input_dir / "recall_bar_second_step"
    out_dir.mkdir(exist_ok=True)

    apply_style()
    by_repeat, summary = load_summary(input_dir)
    by_repeat.to_csv(out_dir / "recall_by_repeat.csv", index=False, encoding="utf-8-sig")
    summary.to_csv(out_dir / "recall_summary_mean_sd.csv", index=False, encoding="utf-8-sig")
    plot_bar(summary, out_dir)
    shutil.copy2(Path(__file__), out_dir / "make_recall_bar_second_step.py")
    print("Saved recall bar figure and summary data to:", out_dir.resolve())


if __name__ == "__main__":
    main()
