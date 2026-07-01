from pathlib import Path
import csv
import re

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap


OUTDIR = Path(__file__).resolve().parent
DATA_PATH = OUTDIR / "manual_vs_llm_accuracy_data.csv"

PNG_PATH = OUTDIR / "manual_vs_llm_accuracy.png"
PDF_PATH = OUTDIR / "manual_vs_llm_accuracy.pdf"
SVG_PATH = OUTDIR / "manual_vs_llm_accuracy.svg"


TEXT_BLACK = "#202124"
AXIS_BLACK = "#2b2b2b"
BLUE = "#46679b"
LIGHT_BLUE = "#a9cfe4"
LIGHT_BLUE_LEFT = "#d9edf6"
POINT_EDGE = "#1e3b5d"


plt.rcParams.update({
    "font.family": "Arial",
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "svg.fonttype": "none",
})


def read_rows():
    with DATA_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def method_name(source):
    return re.sub(r"\d+$", "", source.replace(" Average", "")).strip()


def collect_metric(rows, metric_col):
    data = {}
    for method in ["Manual", "DeepMS"]:
        replicate_values = []
        average_value = None
        for row in rows:
            if method_name(row["Source"]) != method:
                continue
            value = float(row[metric_col]) * 100.0
            if "Average" in row["Source"]:
                average_value = value
            else:
                replicate_values.append(value)
        if average_value is None:
            average_value = float(np.mean(replicate_values))
        data[method] = {
            "average": average_value,
            "replicates": np.array(replicate_values, dtype=float),
        }
    return data


def draw_gradient_bar(ax, y, width, height):
    cmap = LinearSegmentedColormap.from_list("expert_bar", [LIGHT_BLUE_LEFT, LIGHT_BLUE])
    gradient = np.linspace(0, 1, 256).reshape(1, -1)
    ax.imshow(
        gradient,
        extent=[0, width, y - height / 2, y + height / 2],
        cmap=cmap,
        aspect="auto",
        interpolation="bicubic",
        zorder=1,
    )


def draw_panel(ax, title, metric_data, show_xlabel=False):
    y_positions = {"Manual": 1.0, "DeepMS": 0.0}
    bar_height = 0.58

    for method in ["Manual", "DeepMS"]:
        y = y_positions[method]
        avg = metric_data[method]["average"]
        reps = metric_data[method]["replicates"]

        if method == "Manual":
            draw_gradient_bar(ax, y, avg, bar_height)
        else:
            ax.barh(y, avg, height=bar_height, color=BLUE, edgecolor="none", zorder=1)

        min_val = float(np.min(reps))
        max_val = float(np.max(reps))
        left_err = max(avg - min_val, 0.0)
        right_err = max(max_val - avg, 0.0)
        ax.errorbar(
            avg,
            y,
            xerr=np.array([[left_err], [right_err]]),
            fmt="none",
            ecolor=AXIS_BLACK,
            elinewidth=1.55,
            capsize=7,
            capthick=1.55,
            zorder=3,
        )

        offsets = np.linspace(-0.12, 0.12, len(reps))
        for i, (value, offset) in enumerate(zip(reps, offsets)):
            face = "white"
            edge = POINT_EDGE
            if method == "DeepMS" and i == 1:
                edge = "white"
            ax.scatter(
                value,
                y + offset,
                s=54,
                facecolor=face,
                edgecolor=edge,
                linewidth=1.55,
                zorder=4,
            )

        ax.text(
            max(avg, max_val) + 3.5,
            y,
            f"{avg:.1f}",
            ha="left",
            va="center",
            fontsize=20,
            fontweight="bold",
            color=TEXT_BLACK,
        )

    ax.set_xlim(0, 100)
    ax.set_ylim(-0.55, 1.55)
    ax.set_yticks([1, 0])
    ax.set_yticklabels(["Experts", "DeepMS"])
    ytick_labels = ax.get_yticklabels()
    ytick_labels[0].set_color(TEXT_BLACK)
    ytick_labels[1].set_color(BLUE)
    for label in ytick_labels:
        label.set_fontsize(20)
        label.set_fontweight("bold")

    ax.set_title(title, fontsize=24, fontweight="bold", color=BLUE, pad=17)

    for spine in ["top", "right"]:
        ax.spines[spine].set_visible(False)
    for spine in ["left", "bottom"]:
        ax.spines[spine].set_linewidth(1.6)
        ax.spines[spine].set_color(AXIS_BLACK)

    ax.tick_params(axis="y", length=0, pad=15)
    ax.tick_params(axis="x", width=1.6, length=9, color=AXIS_BLACK, labelsize=20)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    if show_xlabel:
        ax.set_xticklabels(["0", "", "", "", "", "100"])
        ax.set_xlabel("Accuracy (%)", fontsize=20, fontweight="bold", color=TEXT_BLACK, labelpad=-2)
    else:
        ax.set_xticklabels([])


def main():
    rows = read_rows()
    positive = collect_metric(rows, "Positive data accuracy")
    negative = collect_metric(rows, "Negative data accuracy")

    fig, axes = plt.subplots(2, 1, figsize=(7.133333333, 4.46), dpi=150)
    draw_panel(axes[0], "Positive Mode Accuracy", positive, show_xlabel=False)
    draw_panel(axes[1], "Negative Mode Accuracy", negative, show_xlabel=True)

    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.185, right=0.85, top=0.835, bottom=0.17, hspace=0.70)

    for path in [PNG_PATH, PDF_PATH, SVG_PATH]:
        fig.savefig(path)
        print(f"Saved {path}")
    plt.close(fig)


if __name__ == "__main__":
    main()
