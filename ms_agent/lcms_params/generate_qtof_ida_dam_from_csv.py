#!/usr/bin/env python3
"""Generate an AB SCIEX QTOF IDA .dam file from a parameter CSV."""

from __future__ import annotations

import argparse
import csv
import struct
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from ms_agent.lcms_params import modify_dam_from_csv as base
from ms_agent.lcms_params.rebuild_dam_tables_from_csv import OleFile, rebuild_ole
from ms_agent.lcms_params.bundled_templates import (
    DEFAULT_QTOF_NEG_TEMPLATE,
    DEFAULT_QTOF_POS_TEMPLATE,
    bundled_lcms_dam_templates_dir,
)

TIME_PROGRAM_HEADER_SIZE = 8
TIME_PROGRAM_ROW_SIZE = 144
TIME_PROGRAM_VALUE_OFFSET = 80

PUMP_KEYS = (
    "Pressure lower_bound",
    "Pressure upper_bound",
    "Total_Flow",
    "Pump_B_Conc",
)

AUTOSAMPLER_KEYS = (
    "Use_Autosampler",
    "Rinsing_Volume",
    "Needle_Stroke",
    "Rinsing Speed",
    "Sampling_Speed",
    "Purge_Time",
    "Rinse_Dip_Time",
    "Rinse_Mode",
    "Cooler_Enabled",
    "Cooler_Temperature",
    "Control_Vial_Needle_Stroke",
    "Rack_Changer_Stack_A_Needle_Stroke",
    "Rack_Changer_Stack_B_Needle_Stroke",
    "Rack_Changer_Stack_C_Needle_Stroke",
    "Rack_Changer_Stack_D_Needle_Stroke",
)

OVEN_KEYS = (
    "Temperature_Control",
    "Oven_Temperature",
    "Max_Oven_Temperature",
)

CONFIRMED_KEYS = set(PUMP_KEYS) | set(AUTOSAMPLER_KEYS) | set(OVEN_KEYS) | {
    "QTOF_Polarity",
    "MS_Polarity",
    "Acquisition_Duration",
    "Stop_Time",
}

POTENTIAL_KEYS = {
    "Pump_A_Model",
    "Pump_B_Model",
    "Pump_B_Curve",
    "Autosampler_Model",
    "Rinse_Method",
    "Rinse_Time",
    "Measuring_Line_Purge_Volume",
    "Discharge_Speed",
    "Air_Gap",
    "Rinse_Port_Liquid_Selection",
    "Rinsing_Type",
    "Purge_Time_Rinse_Port_R0",
    "Purge_Time_Measuring_Line_R0",
    "Rinsing_Start_Time_Mode",
    "Rinsing_Sequence_1",
    "Rinsing_Sequence_2",
    "Rinsing_Sequence_3",
    "Rinsing_Sequence_4",
    "Rinsing_Volume_R0_R1_R2",
    "Injection_Port_Rinsing_With_R0",
    "Injection_Port_Rinsing_With_R1",
    "Injection_Port_Rinsing_With_R2",
    "Sample_Loop_Equilibration",
    "Oven_Model",
    "System_Controller_Model",
    "System_Event_1",
    "System_Event_2",
    "Pretreatment_Mode",
    "IDA_Experiment_Count",
    "IDA_Candidate_Ions",
    "IDA_Dynamic_Background_Subtract",
    "IDA_Exclude_Isotopes",
    "IDA_CE_For_MS2",
    "QTOF_Source_ISVF",
    "QTOF_Source_TEM",
    "QTOF_Source_CUR",
    "QTOF_Source_GS1",
    "QTOF_Source_GS2",
    "QTOF_TOF_MS_Start_Mass",
    "QTOF_TOF_MS_End_Mass",
    "QTOF_Product_Ion_Start_Mass",
    "QTOF_Product_Ion_End_Mass",
    "QTOF_Declustering_Potential",
    "QTOF_Collision_Energy",
    "QTOF_Collision_Energy_Spread",
    "QTOF_Accumulation_Time",
    "QTOF_Information_Dependent_Acquisition",
}

POTENTIAL_PREFIXES = (
    "QTOF_Exp_",
    "IDA_Exp_",
)


def read_params(csv_path: str) -> Dict[str, str]:
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    params: Dict[str, str] = {}
    for row in rows:
        name = base.norm(row.get("Parameter", ""))
        if name:
            params[name] = base.norm(row.get("Value", ""))
    return params


def has_any(params: Dict[str, str], keys: Iterable[str]) -> bool:
    return any(params.get(key, "") != "" for key in keys)


def row_indices(params: Dict[str, str], prefix: str, suffixes: Tuple[str, ...]) -> List[int]:
    found = set()
    for name, value in params.items():
        if value == "":
            continue
        parts = name.split("_")
        if len(parts) == 3 and parts[0] == prefix and parts[1].isdigit() and parts[2] in suffixes:
            found.add(int(parts[1]))
    indices = sorted(found)
    if indices and indices != list(range(1, len(indices) + 1)):
        raise ValueError(f"{prefix} rows must be contiguous starting at 1, got {indices}")
    return indices


def gradient_indices(params: Dict[str, str]) -> List[int]:
    return row_indices(params, "Time", ("Min", "B"))


def is_time_param(name: str) -> bool:
    if name in {"Start_time", "Stop_Time"}:
        return True
    parts = name.split("_")
    return len(parts) == 3 and parts[0] == "Time" and parts[1].isdigit() and parts[2] in {"Min", "B"}


def is_potential_key(name: str) -> bool:
    return name in POTENTIAL_KEYS or any(name.startswith(prefix) for prefix in POTENTIAL_PREFIXES)


def choose_template(params: Dict[str, str], pos_template: Path, neg_template: Path) -> Path:
    polarity = params.get("QTOF_Polarity") or params.get("MS_Polarity") or ""
    key = base.norm(polarity).lower()
    if key in {"positive", "pos", "+"}:
        return pos_template
    if key in {"negative", "neg", "-"}:
        return neg_template
    raise ValueError("CSV must set QTOF_Polarity or MS_Polarity to Positive or Negative")


def build_qtof_time_program(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    indices = gradient_indices(params)
    if not indices:
        return old, []
    if len(old) < TIME_PROGRAM_HEADER_SIZE + TIME_PROGRAM_ROW_SIZE:
        raise ValueError("TimeProgram stream is too small")

    old_rows = struct.unpack_from("<I", old, 4)[0]
    pump_template = old[TIME_PROGRAM_HEADER_SIZE : TIME_PROGRAM_HEADER_SIZE + TIME_PROGRAM_ROW_SIZE]
    stop_template = old[
        TIME_PROGRAM_HEADER_SIZE + (old_rows - 1) * TIME_PROGRAM_ROW_SIZE :
        TIME_PROGRAM_HEADER_SIZE + old_rows * TIME_PROGRAM_ROW_SIZE
    ]
    if b"P\x00u\x00m\x00p\x00" not in pump_template:
        raise ValueError("first QTOF TimeProgram row is not a Pump row; inspect template before modifying")
    if len(stop_template) != TIME_PROGRAM_ROW_SIZE or b"S\x00t\x00o\x00p\x00" not in stop_template:
        raise ValueError("last QTOF TimeProgram row is not a Stop row; inspect template before modifying")

    out = bytearray(old[:TIME_PROGRAM_HEADER_SIZE])
    struct.pack_into("<I", out, 4, len(indices) + 1)
    applied: List[str] = []
    for idx in indices:
        min_key = f"Time_{idx}_Min"
        b_key = f"Time_{idx}_B"
        if not params.get(min_key) or not params.get(b_key):
            raise ValueError(f"gradient row {idx} requires {min_key} and {b_key}")
        row = bytearray(pump_template)
        row[0:8] = base.pack_double(params[min_key])
        row[TIME_PROGRAM_VALUE_OFFSET : TIME_PROGRAM_VALUE_OFFSET + 32] = base.pack_utf16_fixed(params[b_key])
        out.extend(row)
        applied.append(f"TimeProgram row {idx}: time={params[min_key]}, B={params[b_key]}")

    stop_row = bytearray(stop_template)
    stop_time = params.get("Stop_Time") or params.get("Acquisition_Duration")
    if stop_time:
        stop_row[0:8] = base.pack_double(stop_time)
    out.extend(stop_row)
    applied.append(f"TimeProgram Stop_Time={stop_time or '(template)'}")
    return bytes(out), applied


def build_pumps(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    out[12:16] = base.pack_int32("1")
    applied.append("Pumps Pumping_Mode=Binary Flow @ stream+12")
    fields = {
        "Pressure lower_bound": 16,
        "Pressure upper_bound": 24,
        "Total_Flow": 32,
        "Pump_B_Conc": 92,
    }
    for key, off in fields.items():
        if params.get(key, "") != "":
            out[off : off + 8] = base.pack_double(params[key])
            applied.append(f"Pumps {key}={params[key]} @ stream+{off}")
    return bytes(out), applied


def build_autosampler(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    bool_fields = {
        "Use_Autosampler": 4,
        "Cooler_Enabled": 64,
    }
    int_fields = {
        "Rinsing_Volume": 24,
        "Needle_Stroke": 28,
        "Rinsing Speed": 32,
        "Rinse_Dip_Time": 56,
        "Cooler_Temperature": 68,
        "Rack_Changer_Stack_A_Needle_Stroke": 84,
        "Rack_Changer_Stack_B_Needle_Stroke": 88,
        "Rack_Changer_Stack_C_Needle_Stroke": 92,
        "Rack_Changer_Stack_D_Needle_Stroke": 96,
        "Control_Vial_Needle_Stroke": 124,
    }
    double_fields = {
        "Sampling_Speed": 36,
        "Purge_Time": 48,
    }
    for key, off in bool_fields.items():
        if params.get(key, "") != "":
            out[off : off + 4] = base.pack_bool32(params[key])
            applied.append(f"Autosampler {key}={params[key]} @ stream+{off}")
    for key, off in int_fields.items():
        if params.get(key, "") != "":
            out[off : off + 4] = base.pack_int32(params[key])
            applied.append(f"Autosampler {key}={params[key]} @ stream+{off}")
    for key, off in double_fields.items():
        if params.get(key, "") != "":
            out[off : off + 8] = base.pack_double(params[key])
            applied.append(f"Autosampler {key}={params[key]} @ stream+{off}")
    if params.get("Rinse_Mode", "") != "":
        out[60:64] = base.RINSE_MODE(params["Rinse_Mode"])
        applied.append(f"Autosampler Rinse_Mode={params['Rinse_Mode']} @ stream+60")
    return bytes(out), applied


def build_oven(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if params.get("Temperature_Control", "") != "":
        out[12:16] = base.pack_bool32(params["Temperature_Control"])
        applied.append(f"OVEN Temperature_Control={params['Temperature_Control']} @ stream+12")
    if params.get("Oven_Temperature", "") != "":
        out[16:24] = base.pack_double(params["Oven_Temperature"])
        applied.append(f"OVEN Oven_Temperature={params['Oven_Temperature']} @ stream+16")
    if params.get("Max_Oven_Temperature", "") != "":
        out[24:32] = base.pack_double(params["Max_Oven_Temperature"])
        applied.append(f"OVEN Max_Oven_Temperature={params['Max_Oven_Temperature']} @ stream+24")
    return bytes(out), applied


def generate(csv_path: str, out_path: str, pos_template: str, neg_template: str) -> List[str]:
    params = read_params(csv_path)
    template = choose_template(params, Path(pos_template), Path(neg_template))
    if not template.is_file():
        raise FileNotFoundError(f"QTOF template not found: {template}")
    ole = OleFile(template.read_bytes())
    overrides: Dict[int, bytes] = {}
    applied: List[str] = [f"Template: {template}"]

    time_entry = ole.one_stream("TimeProgram")
    new_time, time_log = build_qtof_time_program(time_entry.stream, params)
    overrides[time_entry.index] = new_time
    applied.append(f"TimeProgram: {len(time_entry.stream)} -> {len(new_time)} bytes")
    applied.extend(time_log)

    if has_any(params, PUMP_KEYS):
        pumps_entry = ole.one_stream("Pumps")
        new_pumps, log = build_pumps(pumps_entry.stream, params)
        overrides[pumps_entry.index] = new_pumps
        applied.extend(log)

    if has_any(params, AUTOSAMPLER_KEYS):
        autosampler_entry = ole.one_stream("Autosampler")
        new_autosampler, log = build_autosampler(autosampler_entry.stream, params)
        overrides[autosampler_entry.index] = new_autosampler
        applied.extend(log)

    if has_any(params, OVEN_KEYS):
        oven_entry = ole.one_stream("OVEN")
        new_oven, log = build_oven(oven_entry.stream, params)
        overrides[oven_entry.index] = new_oven
        applied.extend(log)

    for name, value in params.items():
        if value == "" or is_time_param(name) or name in CONFIRMED_KEYS:
            continue
        if is_potential_key(name):
            applied.append(f"Candidate only, not written yet: {name}={value}")
        else:
            applied.append(f"Unknown parameter ignored: {name}={value}")

    Path(out_path).write_bytes(rebuild_ole(ole, overrides))
    applied.append(f"Wrote: {out_path}")
    return applied


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate an AB SCIEX QTOF IDA .dam from CSV.")
    default_dir = bundled_lcms_dam_templates_dir()
    parser.add_argument("--csv", required=True, help="CSV with Parameter,Value,Description columns")
    parser.add_argument("--out", required=True, help="output .dam")
    parser.add_argument("--pos-template", default=str(default_dir / DEFAULT_QTOF_POS_TEMPLATE))
    parser.add_argument("--neg-template", default=str(default_dir / DEFAULT_QTOF_NEG_TEMPLATE))
    args = parser.parse_args(list(argv) if argv is not None else None)
    for line in generate(args.csv, args.out, args.pos_template, args.neg_template):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
