from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import quote

import pandas as pd


@dataclass(frozen=True)
class NPClassifierResult:
    table: pd.DataFrame  # columns: Identity/Smiles/pathway (+ score)
    pathway_counts: pd.Series  # index=pathway, value=count


def count_npclassifier_pathways(pathways: pd.Series, *, sep: str = ";") -> pd.Series:
    """
    统计 NPClassifier pathway，并支持单元格内多类别（用分号分隔）的拆分计数。

    例如 "Alkaloids; Amino acids and Peptides" 会计为：
    - Alkaloids: +1
    - Amino acids and Peptides: +1
    """
    if pathways is None:
        return pd.Series(dtype=int)
    try:
        s = pathways.dropna().astype(str).str.strip()
    except Exception:
        return pd.Series(dtype=int)
    s = s.loc[s != ""]
    if s.empty:
        return pd.Series(dtype=int)

    parts = (
        s.str.split(sep)
        .explode()
        .astype(str)
        .str.strip()
        .loc[lambda x: x != ""]
        # normalize whitespace inside label
        .map(lambda x: " ".join(str(x).split()))
    )
    if parts.empty:
        return pd.Series(dtype=int)
    return parts.value_counts()


def _normalize_smiles(smiles: str) -> str:
    # SMILES 不应该包含空格；但有些上游会带空格或换行，这里做尽量稳健的规整
    return "".join(str(smiles).strip().split())


def _load_cache(path: Path) -> Dict[str, Optional[str]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            # values can be str or None
            return {str(k): (v if isinstance(v, str) or v is None else str(v)) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _save_cache(path: Path, cache: Dict[str, Optional[str]]) -> None:
    try:
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        # 缓存失败不应影响主流程
        pass


def _normalize_list_field(x) -> Optional[str]:
    if x is None:
        return None
    if isinstance(x, list):
        s = "; ".join([str(v).strip() for v in x if str(v).strip()])
        return s.strip() or None
    s = str(x).strip()
    return s or None


def _fetch_npclassifier_json(smiles: str, *, timeout_sec: int = 20) -> Optional[dict]:
    """
    Call NPClassifier GNPS2 API:
      GET https://npclassifier.gnps2.org/classify?smiles=<encoded>
    Return full r.json() dict if available.
    """
    try:
        import requests  # local import to allow graceful degradation if missing
    except Exception as e:  # pragma: no cover
        raise RuntimeError(f"未安装 requests，无法调用 NPClassifier：{e}") from e

    smiles_norm = _normalize_smiles(smiles)
    if not smiles_norm:
        return None

    encoded = quote(smiles_norm, safe="")
    url = f"https://npclassifier.gnps2.org/classify?smiles={encoded}"
    r = requests.get(url, timeout=timeout_sec)
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _extract_np_fields(data: Optional[dict]) -> dict:
    """
    Normalize fields from NPClassifier response to flat columns.
    Example:
      {'class_results':[...], 'superclass_results':[...], 'pathway_results':[...], 'isglycoside':True}
    """
    if not data or not isinstance(data, dict):
        return {
            "NPClassifier_pathway": None,
            "NPClassifier_superclass": None,
            "NPClassifier_class": None,
            "NPClassifier_isglycoside": None,
        }
    return {
        "NPClassifier_pathway": _normalize_list_field(data.get("pathway_results") or data.get("pathway")),
        "NPClassifier_superclass": _normalize_list_field(data.get("superclass_results") or data.get("superclass")),
        "NPClassifier_class": _normalize_list_field(data.get("class_results") or data.get("class")),
        "NPClassifier_isglycoside": (
            bool(data.get("isglycoside"))
            if data.get("isglycoside") is not None
            else None
        ),
    }


def classify_highconf_level1_npclassifier(
    df_all: pd.DataFrame,
    *,
    enriched_out_csv: Optional[Path] = None,
    cache_json: Path,
    score_threshold: float = 0.9,
    sleep_sec: float = 0.05,
) -> NPClassifierResult:
    """
    - 仅选 Level I 且 MS2_similarity_score > score_threshold 的注释结果
    - 用 Smiles 列调用 NPClassifier，取 pathway 作为类别
    - 写出逐行分类表 out_csv
    - 使用 cache_json 缓存 smiles->pathway，避免重复请求
    """
    if df_all is None or df_all.empty:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    if "Confidence" not in df_all.columns:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))
    if "MS2_similarity_score" not in df_all.columns:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    smiles_col = "Smiles" if "Smiles" in df_all.columns else ("Smile" if "Smile" in df_all.columns else None)
    if smiles_col is None:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    d = df_all.copy()
    conf = d["Confidence"].astype(str).str.strip().str.lower()
    d = d[conf == "level i"].copy()
    if d.empty:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    d["_score"] = pd.to_numeric(d["MS2_similarity_score"], errors="coerce")
    d = d[d["_score"] > float(score_threshold)].copy()
    if d.empty:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    if "Identity" in d.columns:
        compound_key = d["Identity"].fillna("").astype(str).str.strip().str.casefold()
        if "MS1_intensity" in d.columns:
            intensity = pd.to_numeric(d["MS1_intensity"], errors="coerce")
        else:
            intensity = pd.Series([pd.NA] * len(d), index=d.index, dtype="Float64")
        d = (
            d.assign(_compound_key=compound_key, _dedup_intensity=intensity)
            .query("_compound_key != ''")
            .sort_values(["_dedup_intensity", "_score"], ascending=[False, False], na_position="last")
            .drop_duplicates(subset=["_compound_key"], keep="first")
            .drop(columns=["_compound_key", "_dedup_intensity"])
            .copy()
        )
        if d.empty:
            return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    d["_smiles"] = d[smiles_col].astype(str).map(_normalize_smiles)
    d = d[d["_smiles"].astype(str).str.strip() != ""].copy()
    if d.empty:
        return NPClassifierResult(table=pd.DataFrame(), pathway_counts=pd.Series(dtype=int))

    # Cache can be either:
    # - legacy: smiles -> pathway string/None
    # - new: smiles -> dict (full response) / None
    cache_raw: dict = _load_cache(cache_json)
    cache: dict = cache_raw  # keep name

    unique_smiles = list(dict.fromkeys(d["_smiles"].tolist()))
    for smi in unique_smiles:
        if smi in cache:
            continue
        try:
            cache[smi] = _fetch_npclassifier_json(smi)
        except Exception:
            cache[smi] = None
        if sleep_sec > 0:
            time.sleep(float(sleep_sec))

    _save_cache(cache_json, cache)

    # normalize fields
    fields = d["_smiles"].map(lambda x: cache.get(x))
    # legacy compatibility: if cache stores string, treat as pathway
    def _to_fields(v):
        if isinstance(v, str) or v is None:
            return _extract_np_fields({"pathway_results": [v] if isinstance(v, str) else None})
        return _extract_np_fields(v if isinstance(v, dict) else None)

    fields_df = fields.map(_to_fields).apply(pd.Series)
    for c in fields_df.columns:
        d[c] = fields_df[c]

    # compact output removed by user request; keep only enriched table
    out_table = pd.DataFrame()

    # enriched output
    if enriched_out_csv is not None:
        try:
            ecols = []
            # keep original all.csv context columns if present
            for c in ["RT", "MS1mz", "MS1_intensity", "MS2"]:
                if c in d.columns:
                    ecols.append(c)
            if "Identity" in d.columns:
                ecols.append("Identity")
            ecols.extend(
                [
                    smiles_col,
                    "MS2_similarity_score",
                    "NPClassifier_pathway",
                    "NPClassifier_superclass",
                    "NPClassifier_class",
                    "NPClassifier_isglycoside",
                ]
            )
            enriched = d[ecols].copy()
            enriched_out_csv.parent.mkdir(parents=True, exist_ok=True)
            enriched.to_csv(enriched_out_csv, index=False, encoding="utf-8-sig")
        except Exception:
            pass

    counts = count_npclassifier_pathways(d["NPClassifier_pathway"], sep=";")
    return NPClassifierResult(table=out_table, pathway_counts=counts)


def save_npclassifier_pathway_plot(
    pathway_counts: pd.Series,
    *,
    out_png: Path,
    top_n: int = 12,
) -> bool:
    """
    Save a simple barh plot for NPClassifier pathways.
    Returns True if saved.
    """
    if pathway_counts is None or len(pathway_counts) == 0:
        return False

    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False

    vc = pathway_counts.head(int(top_n))
    if len(vc) == 0:
        return False

    out_png.parent.mkdir(parents=True, exist_ok=True)
    
    # Clean and format pathway names
    labels = []
    for idx in vc.index:
        label = str(idx).strip()
        # Remove any extra whitespace
        label = ' '.join(label.split())
        labels.append(label)
    
    fig, ax = plt.subplots(figsize=(9.2, 4.6))
    # Reverse for display (top to bottom)
    labels_reversed = labels[::-1]
    values_reversed = vc.to_numpy()[::-1]

    # User-preferred palette for bar charts (cycle if needed).
    # Note: user wrote "#O2AFAC" with letter 'O'; hex should use digit '0', so we use "#02AFAC".
    bar_colors = [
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
    colors = [bar_colors[i % len(bar_colors)] for i in range(len(values_reversed))]

    ax.barh(
        labels_reversed,
        values_reversed,
        color=colors,
        edgecolor="black",
        linewidth=1.0,
    )
    ax.set_title("NPClassifier pathway (Level I high-confidence)")
    ax.set_xlabel("Count")
    ax.set_ylabel("Pathway")
    # Adjust layout to accommodate long pathway names
    fig.tight_layout()
    fig.savefig(out_png, dpi=170, bbox_inches="tight")
    plt.close(fig)
    return True


