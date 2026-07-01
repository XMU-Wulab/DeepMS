"""Map validated method JSON to Shimadzu .dam parameter CSV rows."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ms_agent.lcms_params import modify_dam_from_csv as dam_base
from ms_agent.lcms_params.input_template import default_params_catalog_path, row_param_fields
from ms_agent.lcms_params.method_spec import GradientPoint, MethodSpec, method_spec_to_dict


def load_param_catalog(
    catalog_csv: Optional[str | Path] = None,
    *,
    output_language: Optional[str] = None,
) -> Tuple[Dict[str, str], Dict[str, str], List[str]]:
    """
    Load default values, descriptions, and preferred CSV row order.

    Falls back to ``modify_dam_from_csv.DEFAULTS`` when no catalog file exists.
    """
    descriptions: Dict[str, str] = {}
    order: List[str] = []
    values = dict(dam_base.DEFAULTS)

    csv_path = (
        Path(catalog_csv)
        if catalog_csv is not None
        else default_params_catalog_path(output_language=output_language)
    )

    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cols = [str(c) for c in (reader.fieldnames or [])]
            for row in reader:
                name, value, desc = row_param_fields(row, cols)
                if not name:
                    continue
                order.append(name)
                descriptions[name] = desc
                if value:
                    values[name] = value

    if not order:
        order = list(values.keys())
    return values, descriptions, order


def _is_gradient_key(name: str) -> bool:
    return bool(re.fullmatch(r"Time_\d+_(Min|B)", name))


def _is_mrm_key(name: str) -> bool:
    return bool(re.fullmatch(r"MRM_\d+_(Q1|Q3|Dwell_Time)", name))


def _gradient_indices_from_params(params: Dict[str, str]) -> List[int]:
    found = set()
    for name in params:
        match = re.fullmatch(r"Time_(\d+)_Min", name)
        if match:
            found.add(int(match.group(1)))
    return sorted(found)


def _mrm_indices_from_params(params: Dict[str, str]) -> List[int]:
    found = set()
    for name in params:
        match = re.fullmatch(r"MRM_(\d+)_Q1", name)
        if match:
            found.add(int(match.group(1)))
    return sorted(found)


def _build_csv_row_order(params: Dict[str, str], template_order: List[str]) -> List[str]:
    out: List[str] = []
    i = 0
    while i < len(template_order):
        name = template_order[i]
        if name == "Start_time" or _is_gradient_key(name):
            while i < len(template_order) and (
                template_order[i] == "Start_time" or _is_gradient_key(template_order[i])
            ):
                i += 1
            if "Start_time" in params:
                out.append("Start_time")
            for idx in _gradient_indices_from_params(params):
                out.append(f"Time_{idx}_Min")
                out.append(f"Time_{idx}_B")
            if "Stop_Time" in params:
                out.append("Stop_Time")
            continue
        if _is_mrm_key(name):
            while i < len(template_order) and _is_mrm_key(template_order[i]):
                i += 1
            for idx in _mrm_indices_from_params(params):
                out.extend([f"MRM_{idx}_Q1", f"MRM_{idx}_Q3", f"MRM_{idx}_Dwell_Time"])
            continue
        if name in params and name not in out:
            out.append(name)
        i += 1
    for name in sorted(params):
        if name not in out:
            out.append(name)
    return out


def _b_percent(point: GradientPoint) -> float:
    if point.b_percent is not None:
        return float(point.b_percent)
    if point.a_percent is None:
        raise ValueError("gradient point requires a_percent or b_percent")
    return 100.0 - float(point.a_percent)


def _normalize_gradient(points: List[GradientPoint]) -> List[GradientPoint]:
    if not points:
        return []
    sorted_points = sorted(points, key=lambda p: p.time_min)
    dedup: Dict[float, GradientPoint] = {}
    for point in sorted_points:
        dedup[float(point.time_min)] = point
    return [dedup[t] for t in sorted(dedup)]


def _format_num(value: float) -> str:
    text = f"{value:.6g}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _format_mass(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _is_catalog_param_name(name: str) -> bool:
    if name in dam_base.DEFAULTS:
        return True
    if re.fullmatch(r"MRM_\d+_Dwell_Time", name):
        return True
    return False


def build_param_glossary_for_llm(
    catalog_csv: Optional[str | Path] = None,
    *,
    output_language: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Compact dam parameter catalog for LLM inference prompts."""
    values, descriptions, order = load_param_catalog(
        catalog_csv,
        output_language=output_language,
    )
    glossary: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for name in order:
        if name in seen:
            continue
        if _is_gradient_key(name) or name in {"Start_time", "Stop_Time"}:
            continue
        if re.fullmatch(r"MRM_\d+_(Q1|Q3)", name):
            continue
        seen.add(name)
        glossary.append(
            {
                "name": name,
                "default": values.get(name, ""),
                "description": descriptions.get(name, ""),
            }
        )
    return glossary


def validate_inferred_param(name: str, value: str) -> Optional[str]:
    key = dam_base.norm(name)
    val = dam_base.norm(value)
    if not key or not val:
        return "empty parameter name or value"
    if not _is_catalog_param_name(key):
        return "unknown parameter name"
    if _is_gradient_key(key) or re.fullmatch(r"MRM_\d+_(Q1|Q3)", key):
        return "table masses/times must come from lc/ms sections"

    spec = dam_base.PATCHES.get(key)
    if spec is None and re.fullmatch(r"MRM_\d+_Dwell_Time", key):
        try:
            dam_base.pack_float(val)
        except Exception as exc:
            return str(exc)
        return None

    if spec is None:
        return None

    try:
        payload = spec.packer(val)
        if not payload and spec.status != "derived":
            return "parameter cannot be empty"
    except Exception as exc:
        return str(exc)
    return None


def _normalize_polarity(value: str) -> str:
    folded = value.strip().lower()
    if folded in {"positive", "pos", "+"}:
        return "Positive"
    if folded in {"negative", "neg", "-"}:
        return "Negative"
    raise ValueError(f"unsupported polarity: {value!r}")


def build_params_from_spec(
    spec: MethodSpec,
    *,
    defaults: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], Dict[str, object]]:
    """
    Apply a validated :class:`MethodSpec` onto dam defaults.

    Returns ``(params, report)`` where report captures changed keys and warnings.
    """
    base = dict(defaults or dam_base.DEFAULTS)
    changed: Dict[str, Tuple[str, str]] = {}
    warnings: List[str] = []
    explicit_keys: Set[str] = set()
    sources: Dict[str, str] = {}

    def set_param(name: str, value: str, *, source: str) -> None:
        old = base.get(name, "")
        base[name] = value
        explicit_keys.add(name)
        sources[name] = source
        if dam_base.changed_from_default(name, value) or (name not in dam_base.DEFAULTS and value != old):
            changed[name] = (old, value)
        elif old != value:
            changed[name] = (old, value)

    # Remove stale dynamic rows from the template defaults.
    for key in list(base):
        if _is_gradient_key(key) or _is_mrm_key(key):
            del base[key]

    if spec.lc.flow_rate_ml_min is not None:
        set_param("Total_Flow", _format_num(spec.lc.flow_rate_ml_min), source="lc.flow_rate_ml_min")

    if spec.lc.column_temp_c is not None:
        set_param("Oven_Temperature", _format_num(spec.lc.column_temp_c), source="lc.column_temp_c")

    gradient = _normalize_gradient(spec.lc.gradient)
    if gradient:
        start_time = gradient[0].time_min
        if start_time <= 0:
            start_time = 0.01
        set_param("Start_time", _format_num(start_time), source="gradient.start")
        set_param("Pump_B_Conc", _format_num(_b_percent(gradient[0])), source="gradient.start")

        for idx, point in enumerate(gradient, start=1):
            time_min = point.time_min
            if idx == 1 and time_min <= 0:
                time_min = 0.01
            set_param(f"Time_{idx}_Min", _format_num(time_min), source=f"gradient[{idx}]")
            set_param(f"Time_{idx}_B", _format_num(_b_percent(point)), source=f"gradient[{idx}]")

        stop_time = gradient[-1].time_min
        set_param("Stop_Time", _format_num(stop_time), source="gradient.stop")
        set_param("Acquisition_Duration", _format_num(stop_time), source="gradient.stop")
        set_param("Valve_Step1_Time", _format_num(stop_time), source="gradient.stop")

    if spec.ms.polarity:
        set_param("MS_Polarity", _normalize_polarity(spec.ms.polarity), source="ms.polarity")

    transitions = list(spec.ms.transitions)
    if transitions:
        for idx, tr in enumerate(transitions, start=1):
            set_param(f"MRM_{idx}_Q1", _format_mass(tr.q1), source=f"ms.transitions[{idx}]")
            set_param(f"MRM_{idx}_Q3", _format_mass(tr.q3), source=f"ms.transitions[{idx}]")
            dwell_key = f"MRM_{idx}_Dwell_Time"
            dwell = tr.dwell_time_ms
            dwell_source = f"ms.transitions[{idx}]"
            if dwell is None:
                inferred_dwell = spec.inferred.get(dwell_key, "")
                if inferred_dwell:
                    dwell = float(inferred_dwell)
                    dwell_source = "inferred"
                else:
                    dwell = float(dam_base.DEFAULTS["MRM_1_Dwell_Time"])
                    dwell_source = "default"
                    warnings.append(f"{dwell_key} not provided; using default {dwell}")
            set_param(dwell_key, _format_num(dwell), source=dwell_source)

    for name, raw_value in spec.overrides.items():
        key = dam_base.norm(name)
        if not key:
            continue
        if _is_gradient_key(key) or _is_mrm_key(key):
            warnings.append(f"override {key} ignored; use lc.gradient or ms.transitions instead")
            continue
        set_param(key, dam_base.norm(raw_value), source="overrides")

    inferred_applied: Dict[str, Dict[str, str]] = {}
    for name, raw_value in spec.inferred.items():
        key = dam_base.norm(name)
        value = dam_base.norm(raw_value)
        if not key or not value:
            continue
        if key in explicit_keys:
            continue
        err = validate_inferred_param(key, value)
        if err:
            warnings.append(f"inferred {key} skipped: {err}")
            continue
        note = spec.inference_notes.get(key, "")
        set_param(key, value, source="inferred")
        inferred_applied[key] = {"value": value, "note": note}

    report = {
        "changed": {k: {"from": old, "to": new} for k, (old, new) in changed.items()},
        "sources": sources,
        "inferred": inferred_applied,
        "warnings": warnings,
        "gradient_rows": len(gradient),
        "mrm_rows": len(transitions),
        "metadata": method_spec_to_dict(spec)["metadata"],
        "unsupported_metadata": _unsupported_metadata(spec),
    }
    return base, report


def _unsupported_metadata(spec: MethodSpec) -> List[str]:
    items: List[str] = []
    meta = spec.metadata
    if meta.column:
        items.append(f"column={meta.column}")
    if meta.mobile_phase_a:
        items.append(f"mobile_phase_a={meta.mobile_phase_a}")
    if meta.mobile_phase_b:
        items.append(f"mobile_phase_b={meta.mobile_phase_b}")
    if meta.injection_volume_ul is not None:
        items.append(f"injection_volume_ul={meta.injection_volume_ul}")
    if meta.instrument:
        items.append(f"instrument={meta.instrument}")
    if meta.notes:
        items.append(f"notes={meta.notes}")
    return items


def write_params_csv(
    csv_path: str | Path,
    params: Dict[str, str],
    *,
    descriptions: Optional[Dict[str, str]] = None,
    order: Optional[List[str]] = None,
) -> None:
    _, default_descriptions, default_order = load_param_catalog()
    descriptions = descriptions or default_descriptions
    order = order or default_order
    final_rows = _build_csv_row_order(params, order)

    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Parameter", "Value", "Description"])
        writer.writeheader()
        for name in final_rows:
            writer.writerow(
                {
                    "Parameter": name,
                    "Value": params[name],
                    "Description": descriptions.get(name, ""),
                }
            )
