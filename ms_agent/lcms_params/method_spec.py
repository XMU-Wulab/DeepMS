"""Intermediate JSON schema for LC-MS method text extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class GradientPoint:
    time_min: float
    a_percent: Optional[float] = None
    b_percent: Optional[float] = None


@dataclass
class MRMTransition:
    q1: float
    q3: float
    name: str = ""
    role: str = ""
    dwell_time_ms: Optional[float] = None


@dataclass
class MethodMetadata:
    column: str = ""
    mobile_phase_a: str = ""
    mobile_phase_b: str = ""
    injection_volume_ul: Optional[float] = None
    instrument: str = ""
    notes: str = ""


@dataclass
class LCSection:
    flow_rate_ml_min: Optional[float] = None
    column_temp_c: Optional[float] = None
    gradient: List[GradientPoint] = field(default_factory=list)


@dataclass
class MSSection:
    polarity: str = ""
    mode: str = ""
    transitions: List[MRMTransition] = field(default_factory=list)


@dataclass
class MethodSpec:
    lc: LCSection = field(default_factory=LCSection)
    ms: MSSection = field(default_factory=MSSection)
    metadata: MethodMetadata = field(default_factory=MethodMetadata)
    overrides: Dict[str, Any] = field(default_factory=dict)
    inferred: Dict[str, str] = field(default_factory=dict)
    inference_notes: Dict[str, str] = field(default_factory=dict)


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"expected numeric value, got {value!r}") from exc


def _parse_gradient_point(raw: Any) -> GradientPoint:
    if not isinstance(raw, dict):
        raise ValueError(f"gradient point must be an object, got {type(raw).__name__}")
    time_min = _as_float(raw.get("time_min"))
    if time_min is None:
        raise ValueError("gradient point requires time_min")
    a_percent = _as_float(raw.get("a_percent"))
    b_percent = _as_float(raw.get("b_percent"))
    if a_percent is None and b_percent is None:
        raise ValueError("gradient point requires a_percent or b_percent")
    return GradientPoint(time_min=time_min, a_percent=a_percent, b_percent=b_percent)


def _parse_transition(raw: Any) -> MRMTransition:
    if not isinstance(raw, dict):
        raise ValueError(f"MRM transition must be an object, got {type(raw).__name__}")
    q1 = _as_float(raw.get("q1"))
    q3 = _as_float(raw.get("q3"))
    if q1 is None or q3 is None:
        raise ValueError("MRM transition requires q1 and q3")
    dwell = _as_float(raw.get("dwell_time_ms"))
    if dwell is None:
        dwell = _as_float(raw.get("dwell_time"))
    return MRMTransition(
        q1=q1,
        q3=q3,
        name=str(raw.get("name") or "").strip(),
        role=str(raw.get("role") or "").strip(),
        dwell_time_ms=dwell,
    )


def parse_method_spec(data: Any) -> MethodSpec:
    if not isinstance(data, dict):
        raise ValueError("method spec must be a JSON object")

    lc_raw = data.get("lc") or {}
    ms_raw = data.get("ms") or {}
    meta_raw = data.get("metadata") or {}
    overrides = data.get("overrides") or {}
    inferred_raw = data.get("inferred") or {}
    notes_raw = data.get("inference_notes") or {}
    if not isinstance(lc_raw, dict):
        raise ValueError("lc must be an object")
    if not isinstance(ms_raw, dict):
        raise ValueError("ms must be an object")
    if not isinstance(meta_raw, dict):
        raise ValueError("metadata must be an object")
    if not isinstance(overrides, dict):
        raise ValueError("overrides must be an object")
    if not isinstance(inferred_raw, dict):
        raise ValueError("inferred must be an object")
    if not isinstance(notes_raw, dict):
        raise ValueError("inference_notes must be an object")

    inferred: Dict[str, str] = {}
    for name, value in inferred_raw.items():
        key = str(name or "").strip()
        if not key:
            continue
        inferred[key] = str(value).strip()

    inference_notes: Dict[str, str] = {}
    for name, note in notes_raw.items():
        key = str(name or "").strip()
        if not key:
            continue
        inference_notes[key] = str(note or "").strip()

    gradient: List[GradientPoint] = []
    for item in lc_raw.get("gradient") or []:
        gradient.append(_parse_gradient_point(item))

    transitions: List[MRMTransition] = []
    for item in ms_raw.get("transitions") or []:
        transitions.append(_parse_transition(item))

    metadata = MethodMetadata(
        column=str(meta_raw.get("column") or "").strip(),
        mobile_phase_a=str(meta_raw.get("mobile_phase_a") or "").strip(),
        mobile_phase_b=str(meta_raw.get("mobile_phase_b") or "").strip(),
        injection_volume_ul=_as_float(meta_raw.get("injection_volume_ul")),
        instrument=str(meta_raw.get("instrument") or "").strip(),
        notes=str(meta_raw.get("notes") or "").strip(),
    )

    return MethodSpec(
        lc=LCSection(
            flow_rate_ml_min=_as_float(lc_raw.get("flow_rate_ml_min")),
            column_temp_c=_as_float(lc_raw.get("column_temp_c")),
            gradient=gradient,
        ),
        ms=MSSection(
            polarity=str(ms_raw.get("polarity") or "").strip(),
            mode=str(ms_raw.get("mode") or "").strip(),
            transitions=transitions,
        ),
        metadata=metadata,
        overrides=dict(overrides),
        inferred=inferred,
        inference_notes=inference_notes,
    )


def validate_method_spec(spec: MethodSpec) -> List[str]:
    warnings: List[str] = []

    if spec.lc.gradient:
        times = [p.time_min for p in spec.lc.gradient]
        if times != sorted(times):
            warnings.append("gradient time_min values were not monotonic; they will be sorted before CSV build")
        for point in spec.lc.gradient:
            if point.a_percent is not None and not 0 <= point.a_percent <= 100:
                raise ValueError(f"gradient a_percent out of range: {point.a_percent}")
            if point.b_percent is not None and not 0 <= point.b_percent <= 100:
                raise ValueError(f"gradient b_percent out of range: {point.b_percent}")

    polarity = spec.ms.polarity.strip().lower()
    if polarity and polarity not in {"positive", "negative", "pos", "neg"}:
        raise ValueError(f"unsupported MS polarity: {spec.ms.polarity!r}")

    mode = spec.ms.mode.strip().lower()
    if mode and mode not in {"mrm", "mrm (mrm)"}:
        warnings.append(f"MS mode {spec.ms.mode!r} is metadata only; output .dam will remain MRM")

    for idx, tr in enumerate(spec.ms.transitions, start=1):
        if tr.q1 <= 0 or tr.q3 <= 0:
            raise ValueError(f"MRM transition {idx} must have positive q1/q3 masses")
        if tr.dwell_time_ms is not None and tr.dwell_time_ms <= 0:
            raise ValueError(f"MRM transition {idx} dwell_time_ms must be positive")

    if spec.metadata.injection_volume_ul is not None:
        warnings.append("injection_volume_ul is stored in metadata only; current .dam CSV has no injection-volume field")

    if spec.metadata.instrument and "sciex" in spec.metadata.instrument.lower():
        warnings.append("instrument metadata mentions SCIEX; generated file remains Shimadzu .dam format")

    return warnings


def method_spec_to_dict(spec: MethodSpec) -> Dict[str, Any]:
    return {
        "lc": {
            "flow_rate_ml_min": spec.lc.flow_rate_ml_min,
            "column_temp_c": spec.lc.column_temp_c,
            "gradient": [
                {
                    "time_min": p.time_min,
                    "a_percent": p.a_percent,
                    "b_percent": p.b_percent,
                }
                for p in spec.lc.gradient
            ],
        },
        "ms": {
            "polarity": spec.ms.polarity,
            "mode": spec.ms.mode,
            "transitions": [
                {
                    "name": tr.name,
                    "role": tr.role,
                    "q1": tr.q1,
                    "q3": tr.q3,
                    "dwell_time_ms": tr.dwell_time_ms,
                }
                for tr in spec.ms.transitions
            ],
        },
        "metadata": {
            "column": spec.metadata.column,
            "mobile_phase_a": spec.metadata.mobile_phase_a,
            "mobile_phase_b": spec.metadata.mobile_phase_b,
            "injection_volume_ul": spec.metadata.injection_volume_ul,
            "instrument": spec.metadata.instrument,
            "notes": spec.metadata.notes,
        },
        "overrides": dict(spec.overrides),
        "inferred": dict(spec.inferred),
        "inference_notes": dict(spec.inference_notes),
    }
