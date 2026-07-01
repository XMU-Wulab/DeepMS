from pathlib import Path
import csv

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


ROOT = Path(__file__).resolve().parent
LLM_CSV = ROOT / "LLM_result.csv"
FOUR_LLM_CSV = ROOT / "4+LLM.csv"


LLM_LABELS = {
    "deepseek-flash": "DeepSeek-Flash",
    "deepseek-pro": "DeepSeek-Pro",
    "Gemini3.1-Pro": "Gemini-3.1-Pro",
    "GPT5.4": "GPT-5.4",
    "GPT5.5": "GPT-5.5",
    "Opus4.7": "Opus-4.7",
    "Sonnet4.6": "Sonnet-4.6",
}

METHOD_LABELS = {
    "ACS": "ACS",
    "CS": "CS",
    "MS2DeepScore": "MS2DeepScore",
    "Spec2Vec": "Spec2Vec",
    "GPT5.4": "GPT-5.4",
    "GPT5.5": "GPT-5.5",
    "Opus4.7": "Opus-4.7",
}

# Muted, Nature-like categorical palette with very light matching panels.
GROUPS = [
    ("Single LLM", "#F1F6FA", "#3C78A8", "#234E70"),
    ("Mathematical Similarity", "#F8F4E8", "#C49A3A", "#7A5A16"),
    ("Deep Learning Similarity", "#EEF7F0", "#4F9A68", "#28633C"),
    ("4 + LLM", "#FCEEF1", "#D95B72", "#99394B"),
]


def read_single_llm(path):
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(
                {
                    "name": row["Model"],
                    "label": LLM_LABELS.get(row["Model"], row["Model"]),
                    "group": "Single LLM",
                    "recall1": float(row["Recall@1_Mean"]) * 100,
                    "recall3": float(row["Recall@3_Mean"]) * 100,
                    "recall5": float(row["Recall@5_Mean"]) * 100,
                }
            )
    rows.sort(key=lambda item: item["recall1"])
    return rows


def classify_method(method):
    if method in {"CS", "ACS"}:
        return "Mathematical Similarity"
    if method in {"MS2DeepScore", "Spec2Vec"}:
        return "Deep Learning Similarity"
    return "4 + LLM"


def read_other_methods(path):
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            method = row["Method"]
            rows.append(
                {
                    "name": method,
                    "label": METHOD_LABELS.get(method, method),
                    "group": classify_method(method),
                    "recall1": float(row["Recall1_mean"]) * 100,
                    "recall3": float(row["Recall3_mean"]) * 100,
                    "recall5": float(row["Recall5_mean"]) * 100,
                }
            )

    order = {
        "Mathematical Similarity": ["CS", "ACS"],
        "Deep Learning Similarity": ["MS2DeepScore", "Spec2Vec"],
        "4 + LLM": ["GPT5.5"],
    }
    ordered = []
    for group, names in order.items():
        by_name = {row["name"]: row for row in rows if row["group"] == group}
        ordered.extend([by_name[name] for name in names if name in by_name])
    return ordered


def assign_positions(rows, groups):
    x_positions = []
    bands = []
    xticks = []
    current_x = 0.0
    spacing = 0.82

    for group, _, _, _ in groups:
        group_rows = [row for row in rows if row["group"] == group]
        if not group_rows:
            continue
        start = current_x - spacing / 2
        for row in group_rows:
            row["x"] = current_x
            x_positions.append(current_x)
            current_x += spacing
        end = current_x - spacing / 2
        bands.append((start, end, group))
        xticks.append(((start + end) / 2, group))
    return x_positions, bands, xticks


def metric_ylim(rows, metric):
    max_value = max(row[metric] for row in rows)
    if max_value <= 15:
        return -0.8, max(10, max_value + 4)
    return 80, 102


def value_label(value):
    return f"{value:.2f}%"


def label_offsets(row, metric, ymax):
    if metric == "recall5" and row["group"] != "Single LLM":
        if row["name"] in {"CS", "MS2DeepScore", "GPT5.4", "GPT5.5"}:
            return 0, -18, 0, -34
        return 0, 11, 0, -18
    if ymax <= 20:
        return 0, 12, 0, -17
    if row[metric] > ymax - 3:
        return 0, -18, 0, -33
    return 0, 11, 0, -18


def plot_rows(rows, groups, metric, ylabel, output_stem, figsize):
    group_style = {name: (fill, point, edge) for name, fill, point, edge in groups}
    x_positions, bands, xticks = assign_positions(rows, groups)

    fig, ax = plt.subplots(figsize=figsize)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    for left, right, group in bands:
        fill, _, _ = group_style[group]
        ax.axvspan(left, right, color=fill, zorder=0)

    ymin, ymax = metric_ylim(rows, metric)
    for row in rows:
        _, point, edge = group_style[row["group"]]
        ax.scatter(
            row["x"],
            row[metric],
            s=136,
            color=point,
            edgecolor=edge,
            linewidth=1.15,
            alpha=0.94,
            zorder=3,
        )
        name_dx, name_dy, value_dx, value_dy = label_offsets(row, metric, ymax)
        ax.annotate(
            row["label"],
            xy=(row["x"], row[metric]),
            xytext=(name_dx, name_dy),
            textcoords="offset points",
            ha="center",
            va="bottom" if name_dy > 0 else "top",
            fontsize=7.2,
            color="#222222",
            zorder=4,
        )
        ax.annotate(
            value_label(row[metric]),
            xy=(row["x"], row[metric]),
            xytext=(value_dx, value_dy),
            textcoords="offset points",
            ha="center",
            va="top" if value_dy < 0 else "bottom",
            fontsize=6.6,
            color=edge,
            zorder=4,
        )

    ax.set_ylabel(ylabel)
    ax.set_ylim(ymin, ymax)
    ax.set_yticks([0, 5, 10, 15] if ymax <= 20 else [80, 85, 90, 95, 100])
    ax.set_xlim(min(x_positions) - 0.42, max(x_positions) + 0.42)
    ax.set_xticks([tick for tick, _ in xticks])
    ax.set_xticklabels([label for _, label in xticks])
    ax.tick_params(axis="x", length=0, pad=8, colors="#222222")
    ax.tick_params(axis="y", width=0.8, length=3.5, color="#666666", labelcolor="#222222")
    ax.yaxis.grid(True, color="#FFFFFF", linewidth=1.0)
    ax.xaxis.grid(False)

    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="",
            markersize=6.3,
            markerfacecolor=point,
            markeredgecolor=edge,
            markeredgewidth=1.0,
            label=group,
        )
        for group, _, point, edge in groups
        if any(row["group"] == group for row in rows)
    ]
    legend = ax.legend(
        handles=handles,
        loc="upper left",
        frameon=True,
        fancybox=False,
        borderpad=0.55,
        labelspacing=0.42,
        handletextpad=0.55,
    )
    legend.get_frame().set_facecolor("white")
    legend.get_frame().set_edgecolor("#D8D8D8")
    legend.get_frame().set_linewidth(0.7)

    ax.spines["left"].set_color("#777777")
    ax.spines["bottom"].set_color("#777777")
    ax.spines["left"].set_linewidth(0.9)
    ax.spines["bottom"].set_linewidth(0.9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    fig.tight_layout(pad=0.45)
    fig.savefig(ROOT / f"{output_stem}.pdf", bbox_inches="tight")
    fig.savefig(ROOT / f"{output_stem}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def main():
    plt.rcParams.update(
        {
            "font.family": "Arial",
            "font.sans-serif": ["Arial", "DejaVu Sans"],
            "font.size": 8.6,
            "axes.labelsize": 9.5,
            "xtick.labelsize": 8.0,
            "ytick.labelsize": 8.0,
            "legend.fontsize": 7.8,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
        }
    )

    single_rows = read_single_llm(LLM_CSV)
    other_rows = read_other_methods(FOUR_LLM_CSV)
    single_groups = [GROUPS[0]]
    other_groups = GROUPS[1:]

    plot_rows(
        single_rows,
        single_groups,
        "recall1",
        "Recall@1 (%)",
        "fig4_recall1_single_llm_nature",
        (6.4, 3.4),
    )
    plot_rows(
        single_rows,
        single_groups,
        "recall1",
        "Recall@1 (%)",
        "fig4_recall1_single_llm_nature_narrow",
        (6.24, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall1",
        "Recall@1 (%)",
        "fig4_recall1_other_methods_nature",
        (7.2, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall1",
        "Recall@1 (%)",
        "fig4_recall1_other_methods_nature_narrow",
        (5.8, 3.4),
    )
    plot_rows(
        single_rows,
        single_groups,
        "recall3",
        "Recall@3 (%)",
        "fig4_recall3_single_llm_nature",
        (6.4, 3.4),
    )
    plot_rows(
        single_rows,
        single_groups,
        "recall3",
        "Recall@3 (%)",
        "fig4_recall3_single_llm_nature_narrow",
        (6.24, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall3",
        "Recall@3 (%)",
        "fig4_recall3_other_methods_nature",
        (7.2, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall3",
        "Recall@3 (%)",
        "fig4_recall3_other_methods_nature_narrow",
        (5.8, 3.4),
    )
    plot_rows(
        single_rows,
        single_groups,
        "recall5",
        "Recall@5 (%)",
        "fig4_recall5_single_llm_nature",
        (6.4, 3.4),
    )
    plot_rows(
        single_rows,
        single_groups,
        "recall5",
        "Recall@5 (%)",
        "fig4_recall5_single_llm_nature_narrow",
        (6.24, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall5",
        "Recall@5 (%)",
        "fig4_recall5_other_methods_nature",
        (7.2, 3.4),
    )
    plot_rows(
        other_rows,
        other_groups,
        "recall5",
        "Recall@5 (%)",
        "fig4_recall5_other_methods_nature_narrow",
        (5.8, 3.4),
    )


if __name__ == "__main__":
    main()
