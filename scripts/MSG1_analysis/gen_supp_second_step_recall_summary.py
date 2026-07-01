# -*- coding: utf-8 -*-
from pathlib import Path
import re

import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "out" / "qual" / "MassSpecGym" / "LLM_second_step"
OUT_DIR = Path(__file__).resolve().parent / "figures"


SIM_METHODS = [
    ("CS", DATA_DIR / "metrics_summary_CS.csv", "#C49A3A", "#7A5A16", "Mathematical Similarity"),
    ("ACS", DATA_DIR / "metrics_summary_ACS.csv", "#C49A3A", "#7A5A16", "Mathematical Similarity"),
    ("Spec2Vec", DATA_DIR / "metrics_summary_Spec2Vec.csv", "#4F9A68", "#28633C", "Deep Learning Similarity"),
    ("MS2DeepScore", DATA_DIR / "metrics_summary_MS2DeepScore.csv", "#4F9A68", "#28633C", "Deep Learning Similarity"),
]

LLM_ORDER = [
    ("Gemini-3.1-Pro", "Gemini3.1Pro"),
    ("DeepSeekFlash", "Deepseekflash"),
    ("DeepSeek Pro", "Deepseekpro"),
    ("Sonnet-4.6", "Sonnect4.6"),
    ("Opus-4.7", "Opus4.7"),
    ("GPT-5.4", "GPT5.4"),
    ("GPT-5.5", "GPT5.5"),
]

GROUP_STYLE = {
    "Mathematical Similarity": ("#F8F4E8", "#C49A3A", "#7A5A16"),
    "Deep Learning Similarity": ("#EEF7F0", "#4F9A68", "#28633C"),
    "4 + LLM": ("#FCEEF1", "#D95B72", "#99394B"),
}

METRICS = [
    ("recall1", "Recall@1 (%)"),
    ("recall3", "Recall@3 (%)"),
    ("recall5", "Recall@5 (%)"),
]


def read_similarity_rows():
    rows = []
    for name, path, _, _, group in SIM_METHODS:
        df = pd.read_csv(path)
        rows.append(
            {
                "method": name,
                "group": group,
                "recall1_mean": float(df.loc[0, "recall_top1"]) * 100,
                "recall1_std": 0.0,
                "recall3_mean": float(df.loc[0, "cumulative_recall_top3"]) * 100,
                "recall3_std": 0.0,
                "recall5_mean": float(df.loc[0, "cumulative_recall_top5"]) * 100,
                "recall5_std": 0.0,
            }
        )
    return rows


def read_llm_rows():
    rows = []
    for label, token in LLM_ORDER:
        paths = sorted(DATA_DIR.glob(f"4+LLM_result_{token}_*.csv"))
        values = []
        for path in paths:
            df = pd.read_csv(path)
            values.append(
                {
                    "recall1": float(df.loc[0, "recall1"]) * 100,
                    "recall3": float(df.loc[0, "recall3"]) * 100,
                    "recall5": float(df.loc[0, "recall5"]) * 100,
                }
            )
        value_df = pd.DataFrame(values)
        rows.append(
            {
                "method": label,
                "group": "4 + LLM",
                "recall1_mean": value_df["recall1"].mean(),
                "recall1_std": value_df["recall1"].std(ddof=1),
                "recall3_mean": value_df["recall3"].mean(),
                "recall3_std": value_df["recall3"].std(ddof=1),
                "recall5_mean": value_df["recall5"].mean(),
                "recall5_std": value_df["recall5"].std(ddof=1),
            }
        )
    return rows


def assign_positions(rows):
    spacing = 0.78
    current_x = 0.0
    bands = []
    xticks = []
    xs = []
    for group in ["Mathematical Similarity", "Deep Learning Similarity", "4 + LLM"]:
        group_rows = [row for row in rows if row["group"] == group]
        start = current_x - spacing / 2
        for row in group_rows:
            row["x"] = current_x
            xs.append(current_x)
            current_x += spacing
        end = current_x - spacing / 2
        bands.append((start, end, group))
        xticks.append(((start + end) / 2, group))
    return xs, bands, xticks


def wrap_method(label):
    label = label.replace("DeepSeekFlash", "DeepSeek\nFlash")
    label = label.replace("DeepSeek Pro", "DeepSeek\nPro")
    label = label.replace("DeepSeek-", "DeepSeek\n")
    label = label.replace("Gemini-3.1-Pro", "Gemini\n3.1-Pro")
    return label


def plot_summary(rows, output_stem, show_error):
    rows = [dict(row) for row in rows]
    xs, bands, xticks = assign_positions(rows)
    fig, axes = plt.subplots(1, 3, figsize=(12.2, 3.8), sharex=True)
    fig.patch.set_facecolor("white")

    for ax, (metric, ylabel) in zip(axes, METRICS):
        ax.set_facecolor("white")
        for left, right, group in bands:
            fill, _, _ = GROUP_STYLE[group]
            ax.axvspan(left, right, color=fill, zorder=0)

        for row in rows:
            _, point, edge = GROUP_STYLE[row["group"]]
            mean = row[f"{metric}_mean"]
            std = row[f"{metric}_std"]
            if show_error:
                ax.errorbar(
                    row["x"],
                    mean,
                    yerr=std,
                    fmt="o",
                    markersize=7.6,
                    markerfacecolor=point,
                    markeredgecolor=edge,
                    markeredgewidth=1.15,
                    ecolor=edge,
                    elinewidth=0.95,
                    capsize=2.4,
                    alpha=0.92,
                    zorder=3,
                )
            else:
                ax.scatter(
                    row["x"],
                    mean,
                    s=120,
                    color=point,
                    edgecolor=edge,
                    linewidth=1.15,
                    alpha=0.92,
                    zorder=3,
                )

        ax.set_ylabel(ylabel)
        ax.set_ylim(80, 101.5)
        ax.set_yticks([80, 85, 90, 95, 100])
        ax.set_xlim(min(xs) - 0.45, max(xs) + 0.45)
        ax.set_xticks([row["x"] for row in rows])
        ax.set_xticklabels([wrap_method(row["method"]) for row in rows], rotation=35, ha="right")
        ax.grid(True, axis="y", color="#FFFFFF", linewidth=1.0)
        ax.grid(False, axis="x")
        ax.tick_params(axis="x", length=0, pad=3)
        ax.tick_params(axis="y", width=0.8, length=3.5, color="#666666")
        ax.spines["left"].set_color("#777777")
        ax.spines["bottom"].set_color("#777777")
        ax.spines["left"].set_linewidth(0.9)
        ax.spines["bottom"].set_linewidth(0.9)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="",
            markersize=7.0,
            markerfacecolor=GROUP_STYLE[group][1],
            markeredgecolor=GROUP_STYLE[group][2],
            markeredgewidth=1.0,
            label=group,
        )
        for group in ["Mathematical Similarity", "Deep Learning Similarity", "4 + LLM"]
    ]
    fig.legend(
        handles=handles,
        loc="lower center",
        ncol=3,
        frameon=False,
        bbox_to_anchor=(0.5, -0.01),
        columnspacing=1.8,
        handletextpad=0.55,
    )
    fig.subplots_adjust(left=0.065, right=0.99, top=0.96, bottom=0.31, wspace=0.20)
    fig.savefig(OUT_DIR / f"{output_stem}.pdf", bbox_inches="tight")
    fig.savefig(OUT_DIR / f"{output_stem}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def plot_single_metric(rows, metric, ylabel, output_stem, show_error):
    rows = [dict(row) for row in rows]
    xs, bands, xticks = assign_positions(rows)
    fig, ax = plt.subplots(figsize=(10.03, 4.1))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    for left, right, group in bands:
        fill, _, _ = GROUP_STYLE[group]
        ax.axvspan(left, right, color=fill, zorder=0)

    for row in rows:
        _, point, edge = GROUP_STYLE[row["group"]]
        mean = row[f"{metric}_mean"]
        std = row[f"{metric}_std"]
        if show_error:
            ax.errorbar(
                row["x"],
                mean,
                yerr=std,
                fmt="none",
                ecolor=edge,
                elinewidth=0.95,
                capsize=2.5,
                alpha=0.92,
                zorder=2,
            )
            ax.scatter(
                row["x"],
                mean,
                s=210,
                color=point,
                edgecolor=edge,
                linewidth=1.15,
                alpha=0.92,
                zorder=3,
            )
        else:
            ax.scatter(
                row["x"],
                mean,
                s=210,
                color=point,
                edgecolor=edge,
                linewidth=1.15,
                alpha=0.92,
                zorder=3,
            )

    ax.set_ylabel(ylabel)
    ax.set_ylim(80, 101.5)
    ax.set_yticks([80, 85, 90, 95, 100])
    ax.set_xlim(min(xs) - 0.45, max(xs) + 0.45)
    ax.set_xticks([row["x"] for row in rows])
    ax.set_xticklabels([wrap_method(row["method"]) for row in rows], rotation=28, ha="right")
    ax.grid(True, axis="y", color="#FFFFFF", linewidth=1.0)
    ax.grid(False, axis="x")
    ax.tick_params(axis="x", length=0, pad=3)
    ax.tick_params(axis="y", width=0.8, length=3.5, color="#666666")
    ax.spines["left"].set_color("#777777")
    ax.spines["bottom"].set_color("#777777")
    ax.spines["left"].set_linewidth(0.9)
    ax.spines["bottom"].set_linewidth(0.9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="",
            markersize=7.0,
            markerfacecolor=GROUP_STYLE[group][1],
            markeredgecolor=GROUP_STYLE[group][2],
            markeredgewidth=1.0,
            label=group,
        )
        for group in ["Mathematical Similarity", "Deep Learning Similarity", "4 + LLM"]
    ]
    fig.legend(
        handles=handles,
        loc="lower center",
        ncol=3,
        frameon=False,
        bbox_to_anchor=(0.5, -0.02),
        columnspacing=1.8,
        handletextpad=0.55,
    )
    fig.subplots_adjust(left=0.055, right=0.99, top=0.97, bottom=0.34)
    fig.savefig(OUT_DIR / f"{output_stem}.pdf", bbox_inches="tight")
    fig.savefig(OUT_DIR / f"{output_stem}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "Arial",
            "font.sans-serif": ["Arial", "DejaVu Sans"],
            "font.size": 8.4,
            "axes.labelsize": 9.2,
            "xtick.labelsize": 7.0,
            "ytick.labelsize": 8.0,
            "legend.fontsize": 8.2,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
        }
    )
    rows = read_similarity_rows() + read_llm_rows()
    plot_summary(rows, "supp_second_step_recall_summary_with_errorbar", show_error=True)
    plot_summary(rows, "supp_second_step_recall_summary_mean_only", show_error=False)
    for metric, ylabel in METRICS:
        plot_single_metric(
            rows,
            metric,
            ylabel,
            f"supp_second_step_{metric}_with_errorbar",
            show_error=True,
        )
        plot_single_metric(
            rows,
            metric,
            ylabel,
            f"supp_second_step_{metric}_mean_only",
            show_error=False,
        )


if __name__ == "__main__":
    main()
