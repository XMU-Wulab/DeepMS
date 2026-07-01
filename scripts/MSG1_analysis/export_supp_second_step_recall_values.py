# -*- coding: utf-8 -*-
from pathlib import Path
import csv
import statistics


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "out" / "qual" / "MassSpecGym" / "LLM_second_step"
OUT_DIR = Path(__file__).resolve().parent / "figures"


SIM_METHODS = [
    ("CS", "metrics_summary_CS.csv", "Mathematical Similarity"),
    ("ACS", "metrics_summary_ACS.csv", "Mathematical Similarity"),
    ("Spec2Vec", "metrics_summary_Spec2Vec.csv", "Deep Learning Similarity"),
    ("MS2DeepScore", "metrics_summary_MS2DeepScore.csv", "Deep Learning Similarity"),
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


def read_one_row(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return next(csv.DictReader(f))


def read_similarity_rows():
    rows = []
    for method, filename, group in SIM_METHODS:
        row = read_one_row(DATA_DIR / filename)
        rows.append(
            {
                "method": method,
                "group": group,
                "n_repeats": 1,
                "recall1_mean": float(row["recall_top1"]) * 100,
                "recall1_std": 0.0,
                "recall3_mean": float(row["cumulative_recall_top3"]) * 100,
                "recall3_std": 0.0,
                "recall5_mean": float(row["cumulative_recall_top5"]) * 100,
                "recall5_std": 0.0,
            }
        )
    return rows


def mean_std(values):
    if len(values) <= 1:
        return values[0], 0.0
    return statistics.mean(values), statistics.stdev(values)


def read_llm_rows():
    rows = []
    for label, token in LLM_ORDER:
        values = []
        for path in sorted(DATA_DIR.glob(f"4+LLM_result_{token}_*.csv")):
            row = read_one_row(path)
            values.append(
                {
                    "recall1": float(row["recall1"]) * 100,
                    "recall3": float(row["recall3"]) * 100,
                    "recall5": float(row["recall5"]) * 100,
                }
            )
        recall1_mean, recall1_std = mean_std([row["recall1"] for row in values])
        recall3_mean, recall3_std = mean_std([row["recall3"] for row in values])
        recall5_mean, recall5_std = mean_std([row["recall5"] for row in values])
        rows.append(
            {
                "method": label,
                "group": "4 + LLM",
                "n_repeats": len(values),
                "recall1_mean": recall1_mean,
                "recall1_std": recall1_std,
                "recall3_mean": recall3_mean,
                "recall3_std": recall3_std,
                "recall5_mean": recall5_mean,
                "recall5_std": recall5_std,
            }
        )
    return rows


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = read_similarity_rows() + read_llm_rows()
    out = OUT_DIR / "supp_second_step_recall_summary_values.csv"
    fields = [
        "method",
        "group",
        "n_repeats",
        "recall1_mean",
        "recall1_std",
        "recall3_mean",
        "recall3_std",
        "recall5_mean",
        "recall5_std",
    ]
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(out)


if __name__ == "__main__":
    main()
