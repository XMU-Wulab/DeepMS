from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt


plt.rcParams["pdf.fonttype"] = 42
plt.rcParams["ps.fonttype"] = 42
plt.rcParams["svg.fonttype"] = "none"
plt.rcParams["font.family"] = "Arial"


OUTDIR = Path(__file__).resolve().parent
SOURCE_XLSX = OUTDIR.parents[2] / "补充材料" / "附表6-平台复现性.xlsx"

PNG_PATH = OUTDIR / "Figure5_QE_QTOF_rank_recall_comparison_from_sheet2.png"
PDF_PATH = OUTDIR / "Figure5_QE_QTOF_rank_recall_comparison_from_sheet2.pdf"
SVG_PATH = OUTDIR / "Figure5_QE_QTOF_rank_recall_comparison_from_sheet2.svg"
RECALL_TABLE_CSV = OUTDIR / "QE_QTOF_rank_recall1_5_summary_from_sheet2.csv"
HIT_TABLE_CSV = OUTDIR / "QE_QTOF_rank_hit_table_from_sheet2.csv"


BLACK = "#231F20"
TICK_GRAY = "#68748B"
QE_POS = "#27998E"
QE_NEG = "#49AEA6"
QTOF_POS = "#3579BB"
QTOF_NEG = "#4F86C5"

SERIES = [
    ("QE", "Positive", "QE Positive", QE_POS, "o", "-"),
    ("QTOF", "Positive", "QTOF Positive", QTOF_POS, "o", "-"),
    ("QE", "Negative", "QE Negative", QE_NEG, "s", "--"),
    ("QTOF", "Negative", "QTOF Negative", QTOF_NEG, "s", "--"),
]

LABEL_OFFSETS = {
    "QE Positive": (0.10, 1.0),
    "QE Negative": (0.10, 2.4),
    "QTOF Positive": (0.10, -1.6),
    "QTOF Negative": (0.10, -2.8),
}


def load_sheet2():
    df = pd.read_excel(SOURCE_XLSX, sheet_name="Sheet2", header=1)
    df = df.dropna(subset=["Platform", "Mode", "True_name"], how="any").copy()
    df["Annotation_rank"] = pd.to_numeric(df["Annotation_rank"], errors="coerce").fillna(0).astype(int)
    df["Recall5_hit"] = df["Recall5_hit"].astype(bool)
    return df


def build_summary(df):
    rows = []
    hit_rows = []
    for platform, mode, label, _, _, _ in SERIES:
        sub = df[(df["Platform"] == platform) & (df["Mode"] == mode)].copy()
        total = len(sub)
        row = {"platform": platform, "mode": mode, "label": label, "total": total}
        for k in range(1, 6):
            hits = int(((sub["Recall5_hit"]) & (sub["Annotation_rank"].between(1, k))).sum())
            row[f"recall{k}_hit"] = hits
            row[f"recall{k}_rate"] = 100 * hits / total
        rows.append(row)

        for _, rec in sub.iterrows():
            rank = int(rec["Annotation_rank"])
            hit_rows.append({
                "platform": platform,
                "mode": mode,
                "compound_name": rec["True_name"],
                "rank": rank,
                "recall5_hit": bool(rec["Recall5_hit"]) and 1 <= rank <= 5,
            })
    return pd.DataFrame(rows), pd.DataFrame(hit_rows)


def build_curve(summary):
    rows = []
    for _, row in summary.iterrows():
        for k in range(1, 6):
            rows.append({
                "label": row["label"],
                "platform": row["platform"],
                "mode": row["mode"],
                "k": k,
                "rate": row[f"recall{k}_rate"],
                "hit": row[f"recall{k}_hit"],
                "total": row["total"],
            })
    return pd.DataFrame(rows)


def draw_figure(summary):
    curve = build_curve(summary)
    fig, ax = plt.subplots(figsize=(6.3, 4.2), facecolor="white")

    for platform, mode, label, color, marker, linestyle in SERIES:
        sub = curve[curve["label"] == label]
        ax.plot(
            sub["k"],
            sub["rate"],
            marker=marker,
            linestyle=linestyle,
            color=color,
            linewidth=4.2,
            markersize=8.8,
            markeredgewidth=0,
            label=label,
        )
        last = sub[sub["k"] == 5].iloc[0]
        dx, dy = LABEL_OFFSETS[label]
        ax.text(
            last["k"] + dx,
            last["rate"] + dy,
            f"{int(last['hit'])}/{int(last['total'])}",
            color=color,
            fontsize=12,
            fontweight="bold",
            ha="left",
            va="center",
        )

    ax.set_xlim(0.8, 5.55)
    ax.set_ylim(45, 102)
    ax.set_xticks([1, 2, 3, 4, 5])
    ax.set_yticks([50, 60, 70, 80, 90, 100])
    ax.set_xlabel("k", fontsize=18, fontweight="bold", color=BLACK)
    ax.set_ylabel("Recall@k (%)", fontsize=18, fontweight="bold", color=BLACK)

    ax.tick_params(axis="both", labelsize=15, width=2.2, length=6, color=TICK_GRAY)
    for tick in ax.get_xticklabels() + ax.get_yticklabels():
        tick.set_fontweight("bold")
        tick.set_color(BLACK)

    for spine in ax.spines.values():
        spine.set_linewidth(1.6)
        spine.set_color(BLACK)

    ax.legend(
        loc="lower center",
        bbox_to_anchor=(0.54, 0.02),
        ncol=2,
        frameon=False,
        fontsize=13,
        handlelength=2.2,
        columnspacing=1.8,
    )
    for text in ax.get_legend().get_texts():
        text.set_fontweight("bold")

    fig.subplots_adjust(left=0.14, right=0.92, bottom=0.18, top=0.96)
    fig.savefig(PNG_PATH, dpi=600)
    fig.savefig(PDF_PATH)
    fig.savefig(SVG_PATH)


def main():
    df = load_sheet2()
    summary, hit_table = build_summary(df)
    summary.to_csv(RECALL_TABLE_CSV, index=False, encoding="utf-8-sig")
    hit_table.to_csv(HIT_TABLE_CSV, index=False, encoding="utf-8-sig")
    draw_figure(summary)

    print("Recall@1-5 by platform/mode from Sheet2")
    print(summary.to_string(index=False))
    print(RECALL_TABLE_CSV)
    print(HIT_TABLE_CSV)
    print(PNG_PATH)
    print(PDF_PATH)
    print(SVG_PATH)


if __name__ == "__main__":
    main()
