#!/usr/bin/env python3
"""
Patch an Analyst/Shimadzu .dam method file from a parameter CSV.

This script is the legacy fixed-offset patcher for older investigated
TEST12/TEST13-style methods. For the blank LC-MSMS_quant_template.dam workflow,
use generate_dam_from_csv.py; that route writes OLE streams instead of TEST12
absolute offsets.

Usage:
  py -3 modify_dam_from_csv.py --dam TEST12.dam --csv dam_modification_template_57params_utf8bom.csv --out TEST12_new.dam
  py -3 modify_dam_from_csv.py --dam TEST12.dam --csv params.csv --out TEST12_new.dam --confirmed-only

Table-style parameters:
  Gradient rows can be changed by editing Time_N_Min / Time_N_B pairs. The
  TEST12 layout has verified room for 5 Pump B gradient rows before the Stop
  row. MRM rows can be changed with MRM_N_Q1 / MRM_N_Q3 / MRM_N_Dwell_Time;
  this TEST12 layout has verified room for 2 MRM rows.

  By default the script treats the CSV/XLSX as the requested table structure:
  Time_1..Time_N defines N gradient steps and MRM_1..MRM_N defines N compound
  transitions. The Time Program Stop row is moved to row N+1, and the MRM row
  count is updated to N. To add rows beyond the verified template capacity,
  first create a larger .dam template in the instrument software, then run with
  --max-gradient-rows / --max-mrm-rows set to that template's capacity.
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import struct
import sys
from pathlib import Path
from dataclasses import dataclass, replace
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from ms_agent.lcms_params.input_template import pick_param_columns


DEFAULTS: Dict[str, str] = {
    "Acquisition_Duration": "3.500",
    "Synchronization_Mode": "LC Sync",
    "Pressure lower_bound": "0",
    "Pressure upper_bound": "9000",
    "Total_Flow": "0.3500",
    "Pump_B_Conc": "10.0",
    "Start_time": "0.01",
    "Time_1_Min": "0.01",
    "Time_1_B": "10",
    "Time_2_Min": "0.80",
    "Time_2_B": "90",
    "Time_3_Min": "2.50",
    "Time_3_B": "90",
    "Time_4_Min": "2.60",
    "Time_4_B": "10",
    "Time_5_Min": "3.50",
    "Time_5_B": "10",
    "Stop_Time": "3.50",
    "Use_Autosampler": "Yes",
    "Rinsing_Volume": "200",
    "Needle_Stroke": "54",
    "Rinsing Speed": "35",
    "Sampling_Speed": "5.0",
    "Purge_Time": "25.0",
    "Rinse_Dip_Time": "0",
    "Rinse_Mode": "Before and after aspiration",
    "Cooler_Enabled": "Yes",
    "Cooler_Temperature": "15",
    "Control_Vial_Needle_Stroke": "52",
    "Rack_Changer_Stack_A_Needle_Stroke": "45",
    "Rack_Changer_Stack_B_Needle_Stroke": "45",
    "Rack_Changer_Stack_C_Needle_Stroke": "45",
    "Rack_Changer_Stack_D_Needle_Stroke": "45",
    "Temperature_Control": "Enabled",
    "Oven_Temperature": "40",
    "Max_Oven_Temperature": "85",
    "System_Event_1": "Off",
    "System_Event_2": "Off",
    "Valve_Position_Name_Step0": "B",
    "Valve_Step0_Time": "0.0",
    "Valve_Step0_Position": "B",
    "Valve_Step1_Time": "3.5",
    "Valve_Step1_Position": "B",
    "MS_Scan_Type": "MRM (MRM)",
    "MS_Polarity": "Positive",
    "MS_Scheduled_MRM": "No",
    "MS_Resolution_Q1": "Unit",
    "MS_Resolution_Q3": "Unit",
    "MS_Intensity_Threshold": "0",
    "MS_Settling_Time": "0",
    "MS_Pause_Between_Mass_Ranges": "5.007",
    "MRM_1_Q1": "237.100",
    "MRM_1_Q3": "194.100",
    "MRM_1_Dwell_Time": "50.0",
    "MRM_2_Q1": "240.000",
    "MRM_2_Q3": "184.000",
    "MRM_2_Dwell_Time": "50.0",
}


def norm(value: object) -> str:
    return str(value).strip()


def parse_float(value: str) -> float:
    return float(norm(value))


def parse_int(value: str) -> int:
    return int(round(float(norm(value))))


def parse_bool_int(value: str) -> int:
    v = norm(value).lower()
    if v in {"yes", "y", "true", "1", "on", "enabled", "enable"}:
        return 1
    if v in {"no", "n", "false", "0", "off", "disabled", "disable"}:
        return 0
    raise ValueError(f"cannot parse boolean value: {value!r}")


def write_at(buf: bytearray, offset: int, payload: bytes) -> None:
    end = offset + len(payload)
    if offset < 0 or end > len(buf):
        raise ValueError(f"offset {offset} length {len(payload)} outside file size {len(buf)}")
    buf[offset:end] = payload


def zero_at(buf: bytearray, offset: int, size: int) -> None:
    write_at(buf, offset, b"\x00" * size)


def pack_double(value: str) -> bytes:
    return struct.pack("<d", parse_float(value))


def pack_float(value: str) -> bytes:
    return struct.pack("<f", parse_float(value))


def pack_int32(value: str) -> bytes:
    return struct.pack("<i", parse_int(value))


def pack_bool32(value: str) -> bytes:
    return struct.pack("<i", parse_bool_int(value))


def pack_utf16_fixed(value: str, size: int = 32) -> bytes:
    payload = norm(value).encode("utf-16le")
    if len(payload) > size:
        raise ValueError(f"value {value!r} is too long for {size} byte UTF-16 field")
    return payload + b"\x00" * (size - len(payload))


def pack_utf16_6(value: str) -> bytes:
    return pack_utf16_fixed(value, 6)


def pack_utf16_char(value: str) -> bytes:
    value = norm(value)
    if len(value) != 1:
        raise ValueError(f"expected one character, got {value!r}")
    return value.encode("utf-16le")


def enum_int32(mapping: Dict[str, int]) -> Callable[[str], bytes]:
    folded = {key.lower(): val for key, val in mapping.items()}

    def pack(value: str) -> bytes:
        key = norm(value).lower()
        if key not in folded:
            raise ValueError(f"unsupported value {value!r}; allowed: {', '.join(mapping.keys())}")
        return struct.pack("<i", folded[key])

    return pack


def enum_int16(mapping: Dict[str, int]) -> Callable[[str], bytes]:
    folded = {key.lower(): val for key, val in mapping.items()}

    def pack(value: str) -> bytes:
        key = norm(value).lower()
        if key not in folded:
            raise ValueError(f"unsupported value {value!r}; allowed: {', '.join(mapping.keys())}")
        return struct.pack("<H", folded[key])

    return pack


RINSE_MODE = enum_int32({
    "No rinsing": 0,
    "Before aspiration": 1,
    "After aspiration": 2,
    "Before and after aspiration": 3,
})

SCAN_TYPE = enum_int32({
    "MRM (MRM)": 5,
    "Neutral Loss (NL)": 6,
    "Precursor Ion (Prec)": 7,
    "Product Ion (MS2)": 8,
    "Q1 MS (Q1)": 1,
    "Q1 Multiple Ions (Q1 MI)": 2,
    "Q3 MS (Q3)": 3,
    "Q3 Multiple Ions (Q3 MI)": 4,
})

RESOLUTION = enum_int32({
    "Low": 0,
    "Unit": 1,
    "High": 2,
    "Open": 3,
})

POLARITY = enum_int32({
    "Negative": 0,
    "Positive": 1,
})

VALVE_POSITION16 = enum_int16({"A": 0, "B": 1})


@dataclass(frozen=True)
class PatchSpec:
    offset: int
    packer: Callable[[str], bytes]
    note: str = ""
    status: str = "confirmed"


PATCHES: Dict[str, PatchSpec] = {
    # Global / derived method fields
    "Acquisition_Duration": PatchSpec(0, lambda value: b"", "derived from TimeProgram Stop_Time", "derived"),
    "Synchronization_Mode": PatchSpec(0, lambda value: b"", "accepted as template value; no binary offset confirmed", "template-only"),
    # LC pump / pressure
    "Pressure lower_bound": PatchSpec(36048, pack_double, "LC pump pressure minimum"),
    "Pressure upper_bound": PatchSpec(36056, pack_double, "LC pump pressure maximum"),
    "Total_Flow": PatchSpec(36064, pack_double, "LC total flow"),
    "Pump_B_Conc": PatchSpec(36124, pack_double, "LC pump B initial concentration"),
    # Time program: numeric time points
    "Start_time": PatchSpec(35016, pack_double, "time program start event time"),
    "Time_1_Min": PatchSpec(35160, pack_double, "gradient point 1 time"),
    "Time_2_Min": PatchSpec(35304, pack_double, "gradient point 2 time"),
    "Time_3_Min": PatchSpec(35448, pack_double, "gradient point 3 time"),
    "Time_4_Min": PatchSpec(35592, pack_double, "gradient point 4 time"),
    "Time_5_Min": PatchSpec(35736, pack_double, "gradient point 5 time"),
    "Stop_Time": PatchSpec(35880, pack_double, "time program stop event time"),
    # Time program: Pump B concentration strings in parameter cells
    "Time_1_B": PatchSpec(35240, pack_utf16_fixed, "gradient point 1 B%"),
    "Time_2_B": PatchSpec(35384, pack_utf16_fixed, "gradient point 2 B%"),
    "Time_3_B": PatchSpec(35528, pack_utf16_fixed, "gradient point 3 B%"),
    "Time_4_B": PatchSpec(35672, pack_utf16_fixed, "gradient point 4 B%"),
    "Time_5_B": PatchSpec(35816, pack_utf16_fixed, "gradient point 5 B%"),
    # Autosampler
    "Use_Autosampler": PatchSpec(33600, pack_bool32, "autosampler enabled", "autosampler-struct"),
    "Rinsing_Volume": PatchSpec(33624, pack_int32, "autosampler rinsing volume"),
    "Needle_Stroke": PatchSpec(33628, pack_int32, "autosampler needle stroke"),
    "Rinsing Speed": PatchSpec(33632, pack_int32, "autosampler rinsing speed"),
    "Sampling_Speed": PatchSpec(33636, pack_double, "autosampler sampling speed"),
    "Purge_Time": PatchSpec(33648, pack_double, "autosampler purge time"),
    "Rinse_Dip_Time": PatchSpec(33656, pack_int32, "autosampler rinse dip time", "autosampler-struct"),
    "Rinse_Mode": PatchSpec(33660, RINSE_MODE, "autosampler rinse mode", "autosampler-struct"),
    "Cooler_Enabled": PatchSpec(33664, pack_bool32, "autosampler cooler enabled"),
    "Cooler_Temperature": PatchSpec(33668, pack_int32, "autosampler cooler temperature"),
    "Rack_Changer_Stack_A_Needle_Stroke": PatchSpec(33684, pack_int32, "rack A needle stroke"),
    "Rack_Changer_Stack_B_Needle_Stroke": PatchSpec(33688, pack_int32, "rack B needle stroke"),
    "Rack_Changer_Stack_C_Needle_Stroke": PatchSpec(33692, pack_int32, "rack C needle stroke"),
    "Rack_Changer_Stack_D_Needle_Stroke": PatchSpec(33696, pack_int32, "rack D needle stroke"),
    "Control_Vial_Needle_Stroke": PatchSpec(33724, pack_int32, "control vial needle stroke"),
    # Oven
    "Temperature_Control": PatchSpec(32460, pack_bool32, "oven temperature control enabled", "tentative"),
    "Oven_Temperature": PatchSpec(32464, pack_double, "oven temperature"),
    "Max_Oven_Temperature": PatchSpec(32472, pack_double, "maximum oven temperature"),
    # Controller events. These offsets update the UTF-16 method summary text.
    "System_Event_1": PatchSpec(11966, pack_utf16_6, "controller event 1 summary text", "text-only"),
    "System_Event_2": PatchSpec(11992, pack_utf16_6, "controller event 2 summary text", "text-only"),
    # Valco valve
    "Valve_Position_Name_Step0": PatchSpec(6662, pack_utf16_char, "Valco position name for step 0", "tentative"),
    "Valve_Step0_Time": PatchSpec(6668, pack_float, "Valco step 0 time", "tentative"),
    "Valve_Step0_Position": PatchSpec(6676, VALVE_POSITION16, "Valco step 0 position", "tentative"),
    "Valve_Step1_Time": PatchSpec(6678, pack_float, "confirmed Valco step 1 time"),
    "Valve_Step1_Position": PatchSpec(6682, VALVE_POSITION16, "Valco step 1 position", "tentative"),
    # MS method / advanced settings
    "MS_Scan_Type": PatchSpec(40512, SCAN_TYPE, "MS scan type enum", "ms-experiment"),
    "MS_Polarity": PatchSpec(40544, POLARITY, "MS polarity; Positive=1, Negative=0", "ms-experiment"),
    "MS_Scheduled_MRM": PatchSpec(40540, pack_bool32, "scheduled MRM enabled", "ms-experiment"),
    "MS_Resolution_Q1": PatchSpec(41384, RESOLUTION, "Q1 resolution enum", "ms-experiment"),
    "MS_Resolution_Q3": PatchSpec(41404, RESOLUTION, "Q3 resolution enum", "ms-experiment"),
    "MS_Intensity_Threshold": PatchSpec(41388, pack_int32, "intensity threshold", "ms-experiment"),
    "MS_Settling_Time": PatchSpec(41408, pack_int32, "settling time", "ms-experiment"),
    # MS advanced numeric field
    "MS_Pause_Between_Mass_Ranges": PatchSpec(41414, pack_double, "pause between mass ranges"),
    # MRM table, confirmed by instrument software
    "MRM_1_Q1": PatchSpec(42792, pack_float, "MRM row 1 Q1 mass"),
    "MRM_1_Q3": PatchSpec(42800, pack_float, "MRM row 1 Q3 mass"),
    "MRM_1_Dwell_Time": PatchSpec(42804, pack_float, "MRM row 1 dwell time"),
    "MRM_2_Q1": PatchSpec(42888, pack_float, "MRM row 2 Q1 mass"),
    "MRM_2_Q3": PatchSpec(42896, pack_float, "MRM row 2 Q3 mass"),
    "MRM_2_Dwell_Time": PatchSpec(42900, pack_float, "MRM row 2 dwell time"),
}


TIME_PROGRAM_START_OFFSET = 35016
TIME_PROGRAM_ROW_SIZE = 144
TIME_PROGRAM_MAX_GRADIENT_ROWS = 5
TIME_PROGRAM_B_VALUE_REL_OFFSET = 80
MRM_COUNT_OFFSET = 42784
MRM_ROW1_Q1_OFFSET = 42792
MRM_ROW_SIZE = 96
MRM_TEMPLATE_ROWS = 2


@dataclass(frozen=True)
class DamLayout:
    name: str
    time_program_start_offset: int
    max_gradient_rows: int
    mrm_count_offset: int
    mrm_row1_q1_offset: int
    max_mrm_rows: int
    patch_offset_overrides: Dict[str, int]


TEST12_LAYOUT = DamLayout(
    name="TEST12/default",
    time_program_start_offset=TIME_PROGRAM_START_OFFSET,
    max_gradient_rows=TIME_PROGRAM_MAX_GRADIENT_ROWS,
    mrm_count_offset=MRM_COUNT_OFFSET,
    mrm_row1_q1_offset=MRM_ROW1_Q1_OFFSET,
    max_mrm_rows=MRM_TEMPLATE_ROWS,
    patch_offset_overrides={},
)


TEST13_LAYOUT = DamLayout(
    name="TEST13/3-gradient-3-mrm",
    time_program_start_offset=34632,
    max_gradient_rows=3,
    mrm_count_offset=42144,
    mrm_row1_q1_offset=42152,
    max_mrm_rows=3,
    patch_offset_overrides={
        # Valco section is 128 bytes earlier in TEST13.
        "Valve_Position_Name_Step0": 6534,
        "Valve_Step0_Time": 6540,
        "Valve_Step0_Position": 6548,
        "Valve_Step1_Time": 6550,
        "Valve_Step1_Position": 6554,
        # Oven/autosampler sections are 384 bytes earlier in TEST13.
        "Temperature_Control": 32076,
        "Oven_Temperature": 32080,
        "Max_Oven_Temperature": 32088,
        "Use_Autosampler": 33216,
        "Rinsing_Volume": 33240,
        "Needle_Stroke": 33244,
        "Rinsing Speed": 33248,
        "Sampling_Speed": 33252,
        "Purge_Time": 33264,
        "Rinse_Dip_Time": 33272,
        "Rinse_Mode": 33276,
        "Cooler_Enabled": 33280,
        "Cooler_Temperature": 33284,
        "Rack_Changer_Stack_A_Needle_Stroke": 33300,
        "Rack_Changer_Stack_B_Needle_Stroke": 33304,
        "Rack_Changer_Stack_C_Needle_Stroke": 33308,
        "Rack_Changer_Stack_D_Needle_Stroke": 33312,
        "Control_Vial_Needle_Stroke": 33340,
        # LC pump/time-following and MS MRM sections are 640 bytes earlier in TEST13.
        "Pressure lower_bound": 35408,
        "Pressure upper_bound": 35416,
        "Total_Flow": 35424,
        "Pump_B_Conc": 35484,
        "MS_Pause_Between_Mass_Ranges": 40774,
    },
)


LC_MSMS_QUANT_TEMPLATE_LAYOUT = DamLayout(
    name="LC-MSMS_quant_template/blank",
    time_program_start_offset=0,
    max_gradient_rows=0,
    mrm_count_offset=0,
    mrm_row1_q1_offset=0,
    max_mrm_rows=0,
    patch_offset_overrides={},
)


def detect_layout(buf: bytes) -> DamLayout:
    if len(buf) == 43008:
        return LC_MSMS_QUANT_TEMPLATE_LAYOUT
    if len(buf) == 44032:
        return TEST13_LAYOUT
    return TEST12_LAYOUT


def patches_for_layout(layout: DamLayout) -> Dict[str, PatchSpec]:
    if layout.name == LC_MSMS_QUANT_TEMPLATE_LAYOUT.name:
        return {name: spec for name, spec in PATCHES.items() if spec.status == "derived"}
    patches = dict(PATCHES)
    for name, offset in layout.patch_offset_overrides.items():
        if name in patches:
            patches[name] = replace(patches[name], offset=offset)
    return patches


def is_gradient_param(name: str) -> bool:
    if name == "Start_time" or name == "Stop_Time":
        return True
    if not name.startswith("Time_"):
        return False
    parts = name.split("_")
    return len(parts) == 3 and parts[1].isdigit() and parts[2] in {"Min", "B"}


def is_mrm_param(name: str) -> bool:
    parts = name.split("_")
    return len(parts) >= 3 and parts[0] == "MRM" and parts[1].isdigit()


def gradient_indices(params: Dict[str, str]) -> List[int]:
    found: Set[int] = set()
    for name, value in params.items():
        if value == "":
            continue
        parts = name.split("_")
        if len(parts) == 3 and parts[0] == "Time" and parts[1].isdigit() and parts[2] in {"Min", "B"}:
            found.add(int(parts[1]))
    return sorted(found)


def mrm_indices(params: Dict[str, str]) -> List[int]:
    found: Set[int] = set()
    for name, value in params.items():
        if value == "":
            continue
        parts = name.split("_")
        if len(parts) >= 3 and parts[0] == "MRM" and parts[1].isdigit():
            found.add(int(parts[1]))
    return sorted(found)


def write_time_program_table(
    buf: bytearray,
    params: Dict[str, str],
    layout: DamLayout,
    max_gradient_rows: Optional[int],
    resize_tables: bool,
    clear_unused_table_rows: bool,
) -> List[str]:
    indices = gradient_indices(params)
    if not indices:
        return []
    if max_gradient_rows is None:
        max_gradient_rows = layout.max_gradient_rows
    if indices != list(range(1, len(indices) + 1)):
        raise ValueError(f"gradient rows must be contiguous starting at 1, got {indices}")
    if len(indices) > max_gradient_rows:
        raise ValueError(
            f"CSV requests {len(indices)} gradient rows, but this run is configured for {max_gradient_rows}. "
            "Create a .dam template with more gradient rows in the instrument software, then rerun with "
            "--max-gradient-rows set to that template capacity."
        )
    if max_gradient_rows > layout.max_gradient_rows:
        print(
            f"WARNING: requested/allowed gradient rows={max_gradient_rows} exceeds the verified TEST12 capacity "
            f"({layout.max_gradient_rows}) for layout {layout.name}. Use only with a larger instrument-created template.",
            file=sys.stderr,
        )

    stop_time = params.get("Stop_Time") or params.get("Acquisition_Duration") or DEFAULTS["Stop_Time"]
    if not resize_tables:
        applied: List[str] = []
        start_time = params.get("Start_time", DEFAULTS["Start_time"])
        write_at(buf, layout.time_program_start_offset, pack_double(start_time))
        applied.append(f"TimeProgram Start_time: wrote {start_time} @ {layout.time_program_start_offset} [table-fixed:{layout.name}]")

        for idx in indices:
            min_key = f"Time_{idx}_Min"
            b_key = f"Time_{idx}_B"
            if idx > layout.max_gradient_rows:
                raise ValueError(
                    f"Time_{idx} exceeds the verified fixed capacity ({layout.max_gradient_rows}) for layout {layout.name}. "
                    "Use an instrument-created larger template, or rerun with --resize-tables as an experiment."
                )
            if min_key not in params or b_key not in params or params[min_key] == "" or params[b_key] == "":
                continue
            row_off = layout.time_program_start_offset + idx * TIME_PROGRAM_ROW_SIZE
            write_at(buf, row_off, pack_double(params[min_key]))
            write_at(buf, row_off + TIME_PROGRAM_B_VALUE_REL_OFFSET, pack_utf16_fixed(params[b_key]))
            applied.append(f"TimeProgram row {idx}: wrote time={params[min_key]}, B={params[b_key]} @ {row_off} [table-fixed]")

        stop_off = layout.time_program_start_offset + (layout.max_gradient_rows + 1) * TIME_PROGRAM_ROW_SIZE
        write_at(buf, stop_off, pack_double(stop_time))
        applied.append(f"TimeProgram Stop_Time: wrote {stop_time} @ {stop_off} [table-fixed:{layout.name}]")
        return applied

    start_template = bytes(buf[layout.time_program_start_offset : layout.time_program_start_offset + TIME_PROGRAM_ROW_SIZE])
    pump_template = bytes(
        buf[
            layout.time_program_start_offset + TIME_PROGRAM_ROW_SIZE :
            layout.time_program_start_offset + 2 * TIME_PROGRAM_ROW_SIZE
        ]
    )
    stop_template_offset = layout.time_program_start_offset + (layout.max_gradient_rows + 1) * TIME_PROGRAM_ROW_SIZE
    stop_template = bytes(buf[stop_template_offset : stop_template_offset + TIME_PROGRAM_ROW_SIZE])
    applied: List[str] = []

    start_time = params.get("Start_time", DEFAULTS["Start_time"])
    row0 = bytearray(start_template)
    row0[0:8] = pack_double(start_time)
    write_at(buf, layout.time_program_start_offset, bytes(row0))
    applied.append(f"TimeProgram Start_time: wrote {start_time} @ {layout.time_program_start_offset} [table:{layout.name}]")

    for output_row, idx in enumerate(indices, start=1):
        min_key = f"Time_{idx}_Min"
        b_key = f"Time_{idx}_B"
        if min_key not in params or b_key not in params or params[min_key] == "" or params[b_key] == "":
            raise ValueError(f"gradient row {idx} requires both {min_key} and {b_key}")
        row_off = layout.time_program_start_offset + output_row * TIME_PROGRAM_ROW_SIZE
        row = bytearray(pump_template)
        row[0:8] = pack_double(params[min_key])
        row[TIME_PROGRAM_B_VALUE_REL_OFFSET : TIME_PROGRAM_B_VALUE_REL_OFFSET + 32] = pack_utf16_fixed(params[b_key])
        write_at(buf, row_off, bytes(row))
        applied.append(f"TimeProgram row {output_row}: wrote time={params[min_key]}, B={params[b_key]} @ {row_off} [table]")

    stop_off = layout.time_program_start_offset + (len(indices) + 1) * TIME_PROGRAM_ROW_SIZE
    stop_row = bytearray(stop_template)
    stop_row[0:8] = pack_double(stop_time)
    write_at(buf, stop_off, bytes(stop_row))
    applied.append(f"TimeProgram Stop_Time: wrote {stop_time} @ {stop_off} [table]")

    first_clear = stop_off + TIME_PROGRAM_ROW_SIZE
    final_end = layout.time_program_start_offset + (max_gradient_rows + 2) * TIME_PROGRAM_ROW_SIZE
    if clear_unused_table_rows and first_clear < final_end:
        zero_at(buf, first_clear, final_end - first_clear)
        applied.append(f"TimeProgram unused rows: cleared {first_clear}-{final_end - 1} [table]")
    elif first_clear < final_end:
        applied.append(f"TimeProgram unused rows: preserved {first_clear}-{final_end - 1} [table]")
    return applied


def write_mrm_table(
    buf: bytearray,
    params: Dict[str, str],
    layout: DamLayout,
    max_mrm_rows: Optional[int],
    resize_tables: bool,
    clear_unused_table_rows: bool,
) -> List[str]:
    indices = mrm_indices(params)
    if not indices:
        return []
    requested_rows = len(indices)
    if max_mrm_rows is None:
        max_mrm_rows = layout.max_mrm_rows
    if indices != list(range(1, len(indices) + 1)):
        raise ValueError(f"MRM rows must be contiguous starting at 1, got {indices}")
    if len(indices) > max_mrm_rows:
        raise ValueError(
            f"CSV requests {requested_rows} MRM rows, but this template is configured for {max_mrm_rows}. "
            "Create a .dam template with more MRM rows in the instrument software, then rerun the script "
            "with --max-mrm-rows set to that capacity after validating the template."
        )
    if max_mrm_rows > layout.max_mrm_rows:
        print(
            f"WARNING: requested/allowed MRM rows={max_mrm_rows} exceeds the verified TEST12 capacity "
            f"({layout.max_mrm_rows}) for layout {layout.name}. Use only with a larger instrument-created template.",
            file=sys.stderr,
        )

    applied: List[str] = []
    if not resize_tables:
        for idx in indices:
            if idx > layout.max_mrm_rows:
                raise ValueError(
                    f"MRM_{idx} exceeds the verified fixed capacity ({layout.max_mrm_rows}) for layout {layout.name}. "
                    "Use an instrument-created larger template, or rerun with --resize-tables as an experiment."
                )
            q1_key = f"MRM_{idx}_Q1"
            q3_key = f"MRM_{idx}_Q3"
            dwell_key = f"MRM_{idx}_Dwell_Time"
            if (
                q1_key not in params or q3_key not in params or dwell_key not in params
                or params[q1_key] == "" or params[q3_key] == "" or params[dwell_key] == ""
            ):
                continue
            row_q1 = layout.mrm_row1_q1_offset + (idx - 1) * MRM_ROW_SIZE
            write_at(buf, row_q1, pack_float(params[q1_key]))
            write_at(buf, row_q1 + 8, pack_float(params[q3_key]))
            write_at(buf, row_q1 + 12, pack_float(params[dwell_key]))
            applied.append(
                f"MRM row {idx}: wrote Q1={params[q1_key]}, Q3={params[q3_key]}, "
                f"dwell={params[dwell_key]} @ {row_q1} [table-fixed]"
            )
        return applied

    write_at(buf, layout.mrm_count_offset, pack_int32(str(len(indices))))
    applied.append(f"MRM row count: wrote {len(indices)} @ {layout.mrm_count_offset} [table:{layout.name}]")

    for idx in indices:
        q1_key = f"MRM_{idx}_Q1"
        q3_key = f"MRM_{idx}_Q3"
        dwell_key = f"MRM_{idx}_Dwell_Time"
        if q1_key not in params or q3_key not in params or dwell_key not in params:
            raise ValueError(f"MRM row {idx} requires {q1_key}, {q3_key}, and {dwell_key}")
        row_q1 = layout.mrm_row1_q1_offset + (idx - 1) * MRM_ROW_SIZE
        write_at(buf, row_q1, pack_float(params[q1_key]))
        write_at(buf, row_q1 + 8, pack_float(params[q3_key]))
        write_at(buf, row_q1 + 12, pack_float(params[dwell_key]))
        applied.append(
            f"MRM row {idx}: wrote Q1={params[q1_key]}, Q3={params[q3_key]}, "
            f"dwell={params[dwell_key]} @ {row_q1} [table]"
        )

    for idx in range(len(indices) + 1, max_mrm_rows + 1):
        row_q1 = layout.mrm_row1_q1_offset + (idx - 1) * MRM_ROW_SIZE
        if clear_unused_table_rows:
            zero_at(buf, row_q1, 16)
            applied.append(f"MRM row {idx}: cleared Q1/Q3/dwell @ {row_q1} [table]")
        else:
            applied.append(f"MRM row {idx}: preserved unused row @ {row_q1} [table]")
    return applied


def read_params_xlsx(xlsx_path: str) -> Dict[str, str]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "reading .xlsx requires openpyxl. Save the sheet as CSV, or run this script with a Python "
            "environment that has openpyxl installed."
        ) from exc

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {}
    headers = [norm(cell or "") for cell in rows[0]]
    param_col, value_col, _ = pick_param_columns(headers)
    if param_col is None or value_col is None:
        raise ValueError(
            "XLSX must contain parameter and value columns "
            "(Parameter/Value or 参数名/参数值)"
        ) from None
    param_idx = headers.index(param_col)
    value_idx = headers.index(value_col)

    params: Dict[str, str] = {}
    for row in rows[1:]:
        name = norm(row[param_idx] if param_idx < len(row) else "")
        if not name:
            continue
        value = norm(row[value_idx] if value_idx < len(row) else "")
        params[name] = value
    return params


def read_params(csv_path: str) -> Dict[str, str]:
    suffix = Path(csv_path).suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return read_params_xlsx(csv_path)
    if suffix == ".xls":
        raise ValueError("legacy .xls is not supported directly; please save as .xlsx or .csv")

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    cols = list(rows[0].keys())
    param_col, value_col, _ = pick_param_columns([str(c) for c in cols])
    if param_col is None or value_col is None:
        raise ValueError(
            f"CSV must contain parameter and value columns "
            f"(Parameter/Value or 参数名/参数值): {csv_path}"
        )
    params: Dict[str, str] = {}
    for row in rows:
        name = norm(row.get(param_col, ""))
        if not name:
            continue
        params[name] = norm(row.get(value_col, ""))
    return params


def changed_from_default(name: str, value: str) -> bool:
    if name not in DEFAULTS:
        return True
    value_s = norm(value)
    default_s = norm(DEFAULTS[name])

    # Treat numeric formatting differences such as 3.500 vs 3.5 as unchanged.
    try:
        return abs(float(value_s) - float(default_s)) > 1e-9
    except ValueError:
        pass

    # Treat common boolean spellings as unchanged when they map to the same bit.
    try:
        return parse_bool_int(value_s) != parse_bool_int(default_s)
    except ValueError:
        pass

    return value_s.lower() != default_s.lower()


def make_output_name(dam_path: str) -> str:
    base, ext = os.path.splitext(dam_path)
    return base + "_modified" + ext


def patch_dam(
    dam_path: str,
    csv_path: str,
    out_path: str,
    strict: bool,
    confirmed_only: bool,
    experimental_all: bool,
    include_ms_experiment: bool,
    include_autosampler_struct: bool,
    max_gradient_rows: Optional[int],
    max_mrm_rows: Optional[int],
    match_table_counts: bool,
    clear_unused_table_rows: bool,
) -> Tuple[List[str], List[str]]:
    params = read_params(csv_path)
    if not params:
        raise ValueError(f"no parameters found in CSV: {csv_path}")

    with open(dam_path, "rb") as f:
        buf = bytearray(f.read())
    layout = detect_layout(buf)
    patches = patches_for_layout(layout)

    applied: List[str] = []
    skipped: List[str] = []
    unsupported_changed: List[str] = []

    applied.append(f"Detected layout: {layout.name} (file size {len(buf)})")
    if layout.name == LC_MSMS_QUANT_TEMPLATE_LAYOUT.name:
        applied.append(
            "Fixed-offset TimeProgram/MRM patching disabled for blank template; "
            "use generate_dam_from_csv.py so OLE streams are rebuilt."
        )
    else:
        applied.extend(write_time_program_table(buf, params, layout, max_gradient_rows, match_table_counts, clear_unused_table_rows))
        applied.extend(write_mrm_table(buf, params, layout, max_mrm_rows, match_table_counts, clear_unused_table_rows))

    for name, value in params.items():
        if value == "":
            skipped.append(f"{name}: blank value")
            continue
        if is_gradient_param(name) or is_mrm_param(name):
            continue
        spec = patches.get(name)
        if spec is None:
            if changed_from_default(name, value):
                unsupported_changed.append(name)
                skipped.append(f"{name}: changed in CSV but no write rule exists")
            else:
                skipped.append(f"{name}: no write rule exists; default value unchanged")
            continue
        if confirmed_only and spec.status not in {"confirmed", "derived"}:
            skipped.append(f"{name}: skipped by --confirmed-only ({spec.status})")
            continue
        if spec.status == "ms-experiment" and not include_ms_experiment:
            skipped.append(f"{name}: skipped because MS experiment offsets are not validated; use --include-ms-experiment to force")
            continue
        if spec.status == "autosampler-struct" and not include_autosampler_struct:
            skipped.append(f"{name}: skipped because Autosampler structure offsets are not validated; use --include-autosampler-struct to force")
            continue
        if not experimental_all and spec.status not in {"confirmed", "derived"}:
            skipped.append(f"{name}: skipped by default ({spec.status}); use --experimental-all to write it")
            continue

        try:
            payload = spec.packer(value)
            if not payload:
                applied.append(f"{name}: accepted {value} [{spec.status}]")
                continue
            before = bytes(buf[spec.offset : spec.offset + len(payload)])
            write_at(buf, spec.offset, payload)
            after = bytes(buf[spec.offset : spec.offset + len(payload)])
        except Exception as exc:
            raise ValueError(f"failed to patch {name}={value!r}: {exc}") from exc

        if before == after:
            applied.append(f"{name}: already {value} @ {spec.offset} [{spec.status}]")
        else:
            applied.append(f"{name}: wrote {value} @ {spec.offset} [{spec.status}]")

    if strict and unsupported_changed:
        joined = ", ".join(unsupported_changed)
        raise ValueError(f"strict mode refused unsupported changed parameters: {joined}")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(buf)
    return applied, skipped


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a modified TEST12-style .dam file from a parameter CSV.")
    parser.add_argument("--dam", required=True, help="input .dam file")
    parser.add_argument("--csv", required=True, help="parameter CSV with columns Parameter,Value,Description")
    parser.add_argument("--out", help="output .dam file; default is <input>_modified.dam")
    parser.add_argument("--strict", action="store_true", help="fail if CSV changes an unknown parameter")
    parser.add_argument("--confirmed-only", action="store_true", help="write only confirmed/derived rules; skip tentative/text-only rules")
    parser.add_argument("--experimental-all", action="store_true", help="also write tentative/text-only rules")
    parser.add_argument("--include-ms-experiment", action="store_true", help="dangerous: also write unvalidated MS experiment enum fields")
    parser.add_argument("--include-autosampler-struct", action="store_true", help="dangerous: also write unvalidated Autosampler structure fields")
    parser.add_argument("--resize-tables", action="store_true", help="deprecated compatibility flag; table counts now match CSV/XLSX by default")
    parser.add_argument("--preserve-template-table-counts", action="store_true", help="do not move Stop row or update MRM row count; only fill rows that already exist in the template")
    parser.add_argument("--clear-unused-table-rows", action="store_true", help="dangerous: clear unused table row bytes after compacting")
    parser.add_argument(
        "--max-gradient-rows",
        type=int,
        default=None,
        help="optional template gradient row capacity; default is inferred from CSV rows",
    )
    parser.add_argument(
        "--max-mrm-rows",
        type=int,
        default=None,
        help="optional template MRM row capacity; default is inferred from CSV rows",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    out_path = args.out or make_output_name(args.dam)
    match_table_counts = not args.preserve_template_table_counts
    applied, skipped = patch_dam(
        args.dam,
        args.csv,
        out_path,
        args.strict,
        args.confirmed_only,
        args.experimental_all,
        args.include_ms_experiment,
        args.include_autosampler_struct,
        args.max_gradient_rows,
        args.max_mrm_rows,
        match_table_counts,
        args.clear_unused_table_rows,
    )

    print(f"Wrote: {out_path}")
    print(f"Applied: {len(applied)}")
    for item in applied:
        print(f"  + {item}")
    print(f"Skipped: {len(skipped)}")
    for item in skipped:
        print(f"  - {item}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
