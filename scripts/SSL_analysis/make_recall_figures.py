from pathlib import Path
import shutil

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


SCRIPT_DIR = Path(__file__).resolve().parent
INPUT_DIR = SCRIPT_DIR / "data"
OUTPUT_DIR = SCRIPT_DIR / "recall_figures_4cd_new"

METHODS = ["CS", "ACS", "Spec2vec", "MS2DeepScore", "LLM"]
RECALL_LEVELS = [1, 3, 5]
MODE_LABELS = {
    "POS": "Positive ion mode",
    "NEG": "Negative ion mode",
}
COLORS = {
    "CS": "#7B8FBF",
    "ACS": "#8CCDDC",
    "Spec2vec": "#69BFAF",
    "MS2DeepScore": "#F5BFAE",
    "LLM": "#E85F4F",
}

REPEAT_KEYWORDS = {
    "第一次": "1",
    "第二次": "2",
    "第三次": "3",
}


def repeat_label(path: Path) -> str:
    for keyword, label in REPEAT_KEYWORDS.items():
        if keyword in path.name:
            return label
    return path.stem


def recall_at_k(ranks: pd.Series, k: int) -> float:
    ranks = pd.to_numeric(ranks, errors="coerce").fillna(0)
    return ((ranks > 0) & (ranks <= k)).mean()


def collect_recall() -> pd.DataFrame:
    files = sorted(INPUT_DIR.glob("*agent注释结果*MS2标准化*分析.xlsx"), key=repeat_label)
    if len(files) != 3:
        raise ValueError(f"Expected 3 replicate files, found {len(files)}: {[p.name for p in files]}")

    records = []
    for file_path in files:
        repeat = repeat_label(file_path)
        excel = pd.ExcelFile(file_path)
        if len(excel.sheet_names) < 2:
            raise ValueError(f"{file_path.name} has fewer than 2 sheets.")

        sheet_by_mode = {
            "POS": excel.sheet_names[0],
            "NEG": excel.sheet_names[1],
        }
        for mode, sheet_name in sheet_by_mode.items():
            df = pd.read_excel(file_path, sheet_name=sheet_name)
            missing = [method for method in METHODS if method not in df.columns]
            if missing:
                raise ValueError(f"{file_path.name} / {sheet_name} missing columns: {missing}")

            for method in METHODS:
                for k in RECALL_LEVELS:
                    records.append(
                        {
                            "mode": mode,
                            "sheet": sheet_name,
                            "repeat": repeat,
                            "file": file_path.name,
                            "method": method,
                            "recall_level": f"Recall@{k}",
                            "k": k,
                            "recall": recall_at_k(df[method], k),
                            "n": int(len(df)),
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


def plot_mode(summary_df: pd.DataFrame, mode: str) -> None:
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
    upper = mode_df["mean"].max() + mode_df["sd"].fillna(0).max() + 0.11
    ax.set_ylim(0, min(1.05, max(0.82, upper)))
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
        fig.savefig(OUTPUT_DIR / f"{stem}.{ext}", dpi=600, bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    apply_style()
    recall_df = collect_recall()
    summary_df = summarize(recall_df)

    recall_df.to_csv(OUTPUT_DIR / "recall_by_repeat.csv", index=False, encoding="utf-8-sig")
    summary_df.to_csv(OUTPUT_DIR / "recall_summary_mean_sd.csv", index=False, encoding="utf-8-sig")

    for mode in ["POS", "NEG"]:
        plot_mode(summary_df, mode)

    shutil.copy2(Path(__file__), OUTPUT_DIR / Path(__file__).name)
    print(f"Saved figures and statistics to: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
