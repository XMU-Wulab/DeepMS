#!/usr/bin/env python3
"""
Rebuild Analyst/Shimadzu .dam table streams from CSV/XLSX row counts.

This script is for template-independent TimeProgram/MRM table growth. It parses
the .dam as an OLE Compound File, regenerates these streams, and repacks the
container:

  - TimeProgram: 8 byte header + rows of 144 bytes
  - MassRangeEx: 40 byte header + MRM rows of 96 bytes
  - MassRangeExEx: 32 byte header + MRM rows of 30 bytes

Other streams are copied unchanged. Non-table scalar parameters should still be
patched with modify_dam_from_csv.py after this script, or with the same input
template before table rebuilding.
"""

from __future__ import annotations

import argparse
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from ms_agent.lcms_params import modify_dam_from_csv as base


FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
DIFSECT = 0xFFFFFFFC
MAXREGSECT = 0xFFFFFFFA
MINI_STREAM_CUTOFF = 4096
SECTOR_SIZE = 512
MINI_SECTOR_SIZE = 64

TIME_PROGRAM_HEADER_SIZE = 8
TIME_PROGRAM_ROW_SIZE = 144
TIME_PROGRAM_B_VALUE_REL_OFFSET = 80


def make_time_program_template_row(event: str, module_code: int, event_code: int, value: str = "") -> bytes:
    row = bytearray(TIME_PROGRAM_ROW_SIZE)
    struct.pack_into("<I", row, 8, module_code)
    struct.pack_into("<I", row, 12, event_code)
    row[16:80] = base.pack_utf16_fixed(event, 64)
    if value:
        row[TIME_PROGRAM_B_VALUE_REL_OFFSET : TIME_PROGRAM_B_VALUE_REL_OFFSET + 32] = base.pack_utf16_fixed(value)
    return bytes(row)


TIME_PROGRAM_START_ROW_TEMPLATE = make_time_program_template_row("Start", 8, 2)
TIME_PROGRAM_PUMP_ROW_TEMPLATE = make_time_program_template_row("Pump B Conc.", 0, 7, "10")
TIME_PROGRAM_STOP_ROW_TEMPLATE = make_time_program_template_row("Stop", 8, 3)

MASS_RANGE_EX_HEADER_SIZE = 40
MASS_RANGE_EX_ROW_SIZE = 96
MASS_RANGE_EX_COUNT_OFFSET = 32

MASS_RANGE_EXEX_HEADER_SIZE = 32
MASS_RANGE_EXEX_ROW_SIZE = 30
MASS_RANGE_EX_ROW_TEMPLATE = bytes.fromhex(
    "000000000000000000000000000048420000000000000400440050000000c8420000"
    "c84200000000040045005000000020410000204100000000040043004500000000"
    "f0410000f041000000000600430058005000000070410000704100000000"
)[:MASS_RANGE_EX_ROW_SIZE]
MASS_RANGE_EXEX_ROW_TEMPLATE = bytes.fromhex(
    "0000000000000000000001000000000000000000f03f000000000000f0bf"
)

MS_PERIOD_SCHEDULED_MRM_OFFSET = 28
MS_PERIOD_POLARITY_OFFSET = 32
MS_PERIOD_CYCLE_MSEC_OFFSET = 36
MS_PERIOD_TOTAL_MSEC_OFFSET = 44
MS_PERIOD_CYCLES_OFFSET = 52
MS_PERIOD_EX_POLARITY_OFFSET = 32

MS_EXPERIMENT_RESOLUTION_Q1_OFFSET = 58
MS_EXPERIMENT_RESOLUTION_Q3_OFFSET = 60
MS_EXPERIMENT_INTENSITY_THRESHOLD_OFFSET = 62
MS_EXPERIMENT_PAUSE_BETWEEN_RANGES_OFFSET = 70
MS_EXPERIMENT_SETTLING_TIME_OFFSET = 78
MS_EXPERIMENT_POLARITY_OFFSET = 86
MS_EXPERIMENT_EX_RESOLUTION_Q1_OFFSET = 56

# In MassRangeEx rows the compound-dependent voltages are stored as repeated
# little-endian float values after UTF-16 labels (DP, EP, CE, CXP). Some starts
# are intentionally unaligned; these offsets are from instrument-saved
# Positive->Negative TEST13 methods.
MASS_RANGE_POLARITY_FLOAT_OFFSETS = (28, 32, 36, 46, 50, 54, 64, 68, 72, 84, 88, 92)

PUMP_PARAM_KEYS = (
    "Pressure lower_bound",
    "Pressure upper_bound",
    "Total_Flow",
    "Pump_B_Conc",
)

AUTOSAMPLER_PARAM_KEYS = (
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

OVEN_PARAM_KEYS = (
    "Temperature_Control",
    "Oven_Temperature",
    "Max_Oven_Temperature",
)

VALCO_PARAM_KEYS = (
    "Valve_Step1_Time",
)


@dataclass
class DirEntry:
    index: int
    name: str
    obj_type: int
    raw: bytearray
    start: int
    size: int
    stream: bytes = b""


class OleFile:
    def __init__(self, data: bytes):
        self.data = data
        self.header = bytearray(data[:SECTOR_SIZE])
        self.sector_shift = struct.unpack_from("<H", data, 30)[0]
        self.mini_sector_shift = struct.unpack_from("<H", data, 32)[0]
        if (1 << self.sector_shift) != SECTOR_SIZE:
            raise ValueError("only 512-byte OLE sectors are supported")
        if (1 << self.mini_sector_shift) != MINI_SECTOR_SIZE:
            raise ValueError("only 64-byte mini sectors are supported")

        self.num_fat_sectors = struct.unpack_from("<I", data, 44)[0]
        self.first_dir_sector = struct.unpack_from("<I", data, 48)[0]
        self.first_mini_fat_sector = struct.unpack_from("<I", data, 60)[0]
        self.num_mini_fat_sectors = struct.unpack_from("<I", data, 64)[0]
        self.difat = list(struct.unpack_from("<109I", data, 76))
        self.fat = self._read_fat()
        self.minifat = self._read_minifat()
        self.entries = self._read_directory()
        self.root_entry = next(e for e in self.entries if e.name == "Root Entry")
        self.root_stream = self._read_regular_stream(self.root_entry.start, self.root_entry.size)
        self._load_streams()

    def _sector_offset(self, sector: int) -> int:
        return (sector + 1) * SECTOR_SIZE

    def _read_fat(self) -> List[int]:
        fat_sectors = [s for s in self.difat[: self.num_fat_sectors] if s < MAXREGSECT]
        fat: List[int] = []
        for sector in fat_sectors:
            off = self._sector_offset(sector)
            fat.extend(struct.unpack_from("<" + "I" * (SECTOR_SIZE // 4), self.data, off))
        return fat

    def _chain(self, start: int, table: Optional[List[int]] = None) -> List[int]:
        if start >= MAXREGSECT:
            return []
        table = self.fat if table is None else table
        out: List[int] = []
        seen = set()
        sector = start
        while sector < MAXREGSECT and sector not in seen:
            seen.add(sector)
            out.append(sector)
            if sector >= len(table):
                break
            sector = table[sector]
        return out

    def _read_regular_stream(self, start: int, size: int) -> bytes:
        chunks = []
        for sector in self._chain(start):
            off = self._sector_offset(sector)
            chunks.append(self.data[off : off + SECTOR_SIZE])
        return b"".join(chunks)[:size]

    def _read_minifat(self) -> List[int]:
        if self.first_mini_fat_sector >= MAXREGSECT or self.num_mini_fat_sectors == 0:
            return []
        raw = self._read_regular_stream(self.first_mini_fat_sector, self.num_mini_fat_sectors * SECTOR_SIZE)
        return list(struct.unpack("<" + "I" * (len(raw) // 4), raw))

    def _read_mini_stream(self, start: int, size: int) -> bytes:
        chunks = []
        for mini_sector in self._chain(start, self.minifat):
            off = mini_sector * MINI_SECTOR_SIZE
            chunks.append(self.root_stream[off : off + MINI_SECTOR_SIZE])
        return b"".join(chunks)[:size]

    def _read_directory(self) -> List[DirEntry]:
        raw = self._read_regular_stream(self.first_dir_sector, 1 << 20)
        entries: List[DirEntry] = []
        for index in range(0, len(raw) // 128):
            entry_raw = bytearray(raw[index * 128 : (index + 1) * 128])
            name_len = struct.unpack_from("<H", entry_raw, 64)[0]
            if name_len < 2:
                continue
            name = bytes(entry_raw[: name_len - 2]).decode("utf-16le", "ignore")
            obj_type = entry_raw[66]
            start = struct.unpack_from("<I", entry_raw, 116)[0]
            size = struct.unpack_from("<Q", entry_raw, 120)[0]
            entries.append(DirEntry(index, name, obj_type, entry_raw, start, size))
        return entries

    def _load_streams(self) -> None:
        for entry in self.entries:
            if entry.obj_type != 2:
                continue
            if entry.size < MINI_STREAM_CUTOFF:
                entry.stream = self._read_mini_stream(entry.start, entry.size)
            else:
                entry.stream = self._read_regular_stream(entry.start, entry.size)

    def stream_entries(self, name: str) -> List[DirEntry]:
        return [e for e in self.entries if e.obj_type == 2 and e.name == name]

    def one_stream(self, name: str) -> DirEntry:
        matches = self.stream_entries(name)
        if not matches:
            raise ValueError(f"stream {name!r} not found")
        return matches[-1]


def pad(data: bytes, block: int) -> bytes:
    return data + b"\x00" * ((block - len(data) % block) % block)


def row_indices(params: Dict[str, str], prefix: str, required_suffixes: Tuple[str, ...]) -> List[int]:
    found = set()
    for name, value in params.items():
        if value == "":
            continue
        parts = name.split("_")
        if len(parts) >= 3 and parts[0] == prefix and parts[1].isdigit():
            if "_".join(parts[2:]) in required_suffixes:
                found.add(int(parts[1]))
    indices = sorted(found)
    if indices != list(range(1, len(indices) + 1)):
        raise ValueError(f"{prefix} rows must be contiguous starting at 1, got {indices}")
    return indices


def gradient_indices(params: Dict[str, str]) -> List[int]:
    return row_indices(params, "Time", ("Min", "B"))


def mrm_indices(params: Dict[str, str]) -> List[int]:
    return row_indices(params, "MRM", ("Q1", "Q3", "Dwell_Time"))


def polarity_sign(params: Dict[str, str]) -> Optional[int]:
    value = params.get("MS_Polarity", "")
    if value == "":
        return None
    packed = base.POLARITY(value)
    enum_value = struct.unpack("<i", packed)[0]
    return -1 if enum_value == 0 else 1


def has_any(params: Dict[str, str], keys: Iterable[str]) -> bool:
    return any(params.get(key, "") != "" for key in keys)


def build_time_program(old: bytes, params: Dict[str, str]) -> bytes:
    indices = gradient_indices(params)
    if not indices:
        return old

    old_total_rows = struct.unpack_from("<I", old, 4)[0]
    old_gradient_rows = max(1, old_total_rows - 2)
    start_template = old[8 : 8 + TIME_PROGRAM_ROW_SIZE]
    if len(start_template) != TIME_PROGRAM_ROW_SIZE or b"S\x00t\x00a\x00r\x00t\x00" not in start_template:
        start_template = TIME_PROGRAM_START_ROW_TEMPLATE
    pump_template = old[8 + TIME_PROGRAM_ROW_SIZE : 8 + 2 * TIME_PROGRAM_ROW_SIZE]
    if len(pump_template) != TIME_PROGRAM_ROW_SIZE or b"P\x00u\x00m\x00p\x00" not in pump_template:
        pump_template = TIME_PROGRAM_PUMP_ROW_TEMPLATE
    stop_off = 8 + (old_gradient_rows + 1) * TIME_PROGRAM_ROW_SIZE
    stop_template = old[stop_off : stop_off + TIME_PROGRAM_ROW_SIZE]
    if len(stop_template) != TIME_PROGRAM_ROW_SIZE or b"S\x00t\x00o\x00p\x00" not in stop_template:
        stop_template = old[-TIME_PROGRAM_ROW_SIZE:]
    if len(stop_template) != TIME_PROGRAM_ROW_SIZE or b"S\x00t\x00o\x00p\x00" not in stop_template:
        stop_template = TIME_PROGRAM_STOP_ROW_TEMPLATE

    out = bytearray(old[:8])
    struct.pack_into("<I", out, 4, len(indices) + 2)

    start_row = bytearray(start_template)
    start_time = params.get("Start_time", base.DEFAULTS["Start_time"])
    start_row[0:8] = base.pack_double(start_time)
    out.extend(start_row)

    for idx in indices:
        min_key = f"Time_{idx}_Min"
        b_key = f"Time_{idx}_B"
        if not params.get(min_key) or not params.get(b_key):
            raise ValueError(f"gradient row {idx} requires {min_key} and {b_key}")
        row = bytearray(pump_template)
        row[0:8] = base.pack_double(params[min_key])
        row[TIME_PROGRAM_B_VALUE_REL_OFFSET : TIME_PROGRAM_B_VALUE_REL_OFFSET + 32] = base.pack_utf16_fixed(params[b_key])
        out.extend(row)

    stop_row = bytearray(stop_template)
    stop_time = params.get("Stop_Time") or params.get("Acquisition_Duration") or base.DEFAULTS["Stop_Time"]
    stop_row[0:8] = base.pack_double(stop_time)
    out.extend(stop_row)
    return bytes(out)


def build_mass_range_ex(old: bytes, params: Dict[str, str]) -> bytes:
    indices = mrm_indices(params)
    if not indices:
        return old
    header = bytearray(old[:MASS_RANGE_EX_HEADER_SIZE])
    if len(header) < MASS_RANGE_EX_HEADER_SIZE:
        header = bytearray(MASS_RANGE_EX_HEADER_SIZE)
        header[4:8] = base.pack_int32("5")
        header[36:40] = base.pack_int32("4")
    struct.pack_into("<I", header, MASS_RANGE_EX_COUNT_OFFSET, len(indices))
    row_template = old[MASS_RANGE_EX_HEADER_SIZE : MASS_RANGE_EX_HEADER_SIZE + MASS_RANGE_EX_ROW_SIZE]
    if len(row_template) != MASS_RANGE_EX_ROW_SIZE:
        row_template = MASS_RANGE_EX_ROW_TEMPLATE
    out = bytearray(header)
    sign = polarity_sign(params)
    for idx in indices:
        q1 = params.get(f"MRM_{idx}_Q1")
        q3 = params.get(f"MRM_{idx}_Q3")
        dwell = params.get(f"MRM_{idx}_Dwell_Time")
        if not q1 or not q3 or not dwell:
            raise ValueError(f"MRM row {idx} requires Q1, Q3, and Dwell_Time")
        row = bytearray(row_template)
        row[0:4] = base.pack_float(q1)
        row[8:12] = base.pack_float(q3)
        row[12:16] = base.pack_float(dwell)
        if sign is not None:
            for off in MASS_RANGE_POLARITY_FLOAT_OFFSETS:
                value = struct.unpack_from("<f", row, off)[0]
                struct.pack_into("<f", row, off, math.copysign(abs(value), sign))
        out.extend(row)
    return bytes(out)


def build_mass_range_exex(old: bytes, params: Dict[str, str]) -> bytes:
    indices = mrm_indices(params)
    if not indices:
        return old
    header = old[:MASS_RANGE_EXEX_HEADER_SIZE]
    if len(header) < MASS_RANGE_EXEX_HEADER_SIZE:
        header = b"\x00" * MASS_RANGE_EXEX_HEADER_SIZE
    row_template = old[MASS_RANGE_EXEX_HEADER_SIZE : MASS_RANGE_EXEX_HEADER_SIZE + MASS_RANGE_EXEX_ROW_SIZE]
    if len(row_template) != MASS_RANGE_EXEX_ROW_SIZE:
        row_template = MASS_RANGE_EXEX_ROW_TEMPLATE
    return header + row_template * len(indices)


def build_experiment_header(old: bytes, params: Dict[str, str]) -> bytes:
    indices = mrm_indices(params)
    if not indices:
        return old
    if len(old) < 180:
        raise ValueError("ExperimentHeader stream is too small to patch MRM row count")
    out = bytearray(old)
    # Instrument-created 2/3/6-MRM methods show the displayed MRM row count at
    # offset 176 in ExperimentHeader.
    struct.pack_into("<I", out, 176, len(indices))
    return bytes(out)


def build_autosampler(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "Use_Autosampler" in params and params["Use_Autosampler"] != "":
        # Offset 0 is the Shimadzu autosampler method version (5 in TEST12).
        # The enable flag is the following int32 at offset 4.
        out[4:8] = base.pack_bool32(params["Use_Autosampler"])
        applied.append(f"Autosampler Use_Autosampler={params['Use_Autosampler']} @ stream+4")
    if "Rinse_Dip_Time" in params and params["Rinse_Dip_Time"] != "":
        out[56:60] = base.pack_int32(params["Rinse_Dip_Time"])
        applied.append(f"Autosampler Rinse_Dip_Time={params['Rinse_Dip_Time']} @ stream+56")
    if "Rinse_Mode" in params and params["Rinse_Mode"] != "":
        out[60:64] = base.RINSE_MODE(params["Rinse_Mode"])
        applied.append(f"Autosampler Rinse_Mode={params['Rinse_Mode']} @ stream+60")
    int_fields = {
        "Rinsing_Volume": 24,
        "Needle_Stroke": 28,
        "Rinsing Speed": 32,
        "Cooler_Temperature": 68,
        "Rack_Changer_Stack_A_Needle_Stroke": 84,
        "Rack_Changer_Stack_B_Needle_Stroke": 88,
        "Rack_Changer_Stack_C_Needle_Stroke": 92,
        "Rack_Changer_Stack_D_Needle_Stroke": 96,
        "Control_Vial_Needle_Stroke": 124,
    }
    for key, off in int_fields.items():
        if key in params and params[key] != "":
            out[off : off + 4] = base.pack_int32(params[key])
            applied.append(f"Autosampler {key}={params[key]} @ stream+{off}")
    double_fields = {
        "Sampling_Speed": 36,
        "Purge_Time": 48,
    }
    for key, off in double_fields.items():
        if key in params and params[key] != "":
            out[off : off + 8] = base.pack_double(params[key])
            applied.append(f"Autosampler {key}={params[key]} @ stream+{off}")
    if "Cooler_Enabled" in params and params["Cooler_Enabled"] != "":
        out[64:68] = base.pack_bool32(params["Cooler_Enabled"])
        applied.append(f"Autosampler Cooler_Enabled={params['Cooler_Enabled']} @ stream+64")
    return bytes(out), applied


def build_pumps(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    out[12:16] = base.pack_int32("1")
    applied.append("Pumps Pumping_Mode=Binary Flow @ stream+12")
    double_fields = {
        "Pressure lower_bound": 16,
        "Pressure upper_bound": 24,
        "Total_Flow": 32,
        "Pump_B_Conc": 92,
    }
    for key, off in double_fields.items():
        if key in params and params[key] != "":
            out[off : off + 8] = base.pack_double(params[key])
            applied.append(f"Pumps {key}={params[key]} @ stream+{off}")
    return bytes(out), applied


def period_summary(params: Dict[str, str]) -> Optional[Tuple[float, int, float]]:
    indices = mrm_indices(params)
    if not indices:
        return None
    dwell_total = 0.0
    for idx in indices:
        dwell = params.get(f"MRM_{idx}_Dwell_Time")
        if not dwell:
            return None
        dwell_total += base.parse_float(dwell)
    pause = base.parse_float(params.get("MS_Pause_Between_Mass_Ranges") or base.DEFAULTS["MS_Pause_Between_Mass_Ranges"])
    cycle_msec = dwell_total + len(indices) * pause
    if cycle_msec <= 0:
        raise ValueError("computed MS cycle time must be positive")
    duration_min = base.parse_float(params.get("Acquisition_Duration") or params.get("Stop_Time") or base.DEFAULTS["Acquisition_Duration"])
    cycles = max(1, int(round(duration_min * 60000.0 / cycle_msec)))
    total_msec = cycles * cycle_msec
    return cycle_msec, cycles, total_msec


def build_oven(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "Temperature_Control" in params and params["Temperature_Control"] != "":
        out[12:16] = base.pack_bool32(params["Temperature_Control"])
        applied.append(f"OVEN Temperature_Control={params['Temperature_Control']} @ stream+12")
    if "Oven_Temperature" in params and params["Oven_Temperature"] != "":
        out[16:24] = base.pack_double(params["Oven_Temperature"])
        applied.append(f"OVEN Oven_Temperature={params['Oven_Temperature']} @ stream+16")
    if "Max_Oven_Temperature" in params and params["Max_Oven_Temperature"] != "":
        out[24:32] = base.pack_double(params["Max_Oven_Temperature"])
        applied.append(f"OVEN Max_Oven_Temperature={params['Max_Oven_Temperature']} @ stream+24")
    return bytes(out), applied


def build_valco(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "Valve_Step1_Time" in params and params["Valve_Step1_Time"] != "":
        if len(out) < 92:
            out.extend(b"\x00" * (92 - len(out)))
            out[72:76] = base.pack_int32("3")
            out[78:80] = base.VALVE_POSITION16("B")
            out[84:86] = base.VALVE_POSITION16("B")
            out[88:90] = base.VALVE_POSITION16("B")
        out[86:90] = base.pack_float(params["Valve_Step1_Time"])
        applied.append(f"VAValcoMethod Valve_Step1_Time={params['Valve_Step1_Time']} @ stream+86")
    return bytes(out), applied


def build_period_stream(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    scan_type = params.get("MS_Scan_Type", "")
    if scan_type and base.norm(scan_type).lower() != "mrm (mrm)":
        raise ValueError(
            "MS_Scan_Type changes are structural and are not supported yet; "
            "use an instrument-created non-MRM .dam template for that scan type"
        )
    if "MS_Scheduled_MRM" in params and params["MS_Scheduled_MRM"] != "":
        scheduled = base.parse_bool_int(params["MS_Scheduled_MRM"])
        if scheduled:
            raise ValueError(
                "MS_Scheduled_MRM=Yes changes the MRM table semantics and is not supported yet; "
                "keep it as No unless you provide an instrument-created Scheduled MRM template"
            )
        out[MS_PERIOD_SCHEDULED_MRM_OFFSET : MS_PERIOD_SCHEDULED_MRM_OFFSET + 4] = base.pack_bool32(params["MS_Scheduled_MRM"])
        applied.append(f"MS MS_Scheduled_MRM={params['MS_Scheduled_MRM']} @ PeriodStream+{MS_PERIOD_SCHEDULED_MRM_OFFSET}")
    if "MS_Polarity" in params and params["MS_Polarity"] != "":
        out[MS_PERIOD_POLARITY_OFFSET : MS_PERIOD_POLARITY_OFFSET + 4] = base.POLARITY(params["MS_Polarity"])
        applied.append(f"MS MS_Polarity={params['MS_Polarity']} @ PeriodStream+{MS_PERIOD_POLARITY_OFFSET}")
    summary = period_summary(params)
    if summary is not None:
        cycle_msec, cycles, total_msec = summary
        out[MS_PERIOD_CYCLE_MSEC_OFFSET : MS_PERIOD_CYCLE_MSEC_OFFSET + 8] = struct.pack("<d", cycle_msec)
        out[MS_PERIOD_TOTAL_MSEC_OFFSET : MS_PERIOD_TOTAL_MSEC_OFFSET + 8] = struct.pack("<d", total_msec)
        out[MS_PERIOD_CYCLES_OFFSET : MS_PERIOD_CYCLES_OFFSET + 4] = struct.pack("<I", cycles)
        applied.append(
            f"MS Period summary: cycle={cycle_msec:.6g} ms, cycles={cycles}, "
            f"total={total_msec:.6g} ms @ PeriodStream+36/44/52"
        )
    return bytes(out), applied


def build_period_ex_stream(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "MS_Polarity" in params and params["MS_Polarity"] != "":
        out[MS_PERIOD_EX_POLARITY_OFFSET : MS_PERIOD_EX_POLARITY_OFFSET + 4] = base.POLARITY(params["MS_Polarity"])
        applied.append(f"MS MS_Polarity={params['MS_Polarity']} @ PeriodStreamEx+{MS_PERIOD_EX_POLARITY_OFFSET}")
    return bytes(out), applied


def build_ms_experiment_header(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "MS_Resolution_Q1" in params and params["MS_Resolution_Q1"] != "":
        resolution = struct.unpack("<i", base.RESOLUTION(params["MS_Resolution_Q1"]))[0]
        struct.pack_into("<H", out, MS_EXPERIMENT_RESOLUTION_Q1_OFFSET, resolution)
        applied.append(f"MS MS_Resolution_Q1={params['MS_Resolution_Q1']} @ ExperimentHeader+{MS_EXPERIMENT_RESOLUTION_Q1_OFFSET} uint16")
    if "MS_Intensity_Threshold" in params and params["MS_Intensity_Threshold"] != "":
        out[MS_EXPERIMENT_INTENSITY_THRESHOLD_OFFSET : MS_EXPERIMENT_INTENSITY_THRESHOLD_OFFSET + 8] = base.pack_double(params["MS_Intensity_Threshold"])
        applied.append(f"MS MS_Intensity_Threshold={params['MS_Intensity_Threshold']} @ ExperimentHeader+{MS_EXPERIMENT_INTENSITY_THRESHOLD_OFFSET} double")
    if "MS_Resolution_Q3" in params and params["MS_Resolution_Q3"] != "":
        resolution = struct.unpack("<i", base.RESOLUTION(params["MS_Resolution_Q3"]))[0]
        struct.pack_into("<H", out, MS_EXPERIMENT_RESOLUTION_Q3_OFFSET, resolution)
        applied.append(f"MS MS_Resolution_Q3={params['MS_Resolution_Q3']} @ ExperimentHeader+{MS_EXPERIMENT_RESOLUTION_Q3_OFFSET} uint16")
    if "MS_Settling_Time" in params and params["MS_Settling_Time"] != "":
        out[MS_EXPERIMENT_SETTLING_TIME_OFFSET : MS_EXPERIMENT_SETTLING_TIME_OFFSET + 8] = base.pack_double(params["MS_Settling_Time"])
        applied.append(
            f"MS MS_Settling_Time={params['MS_Settling_Time']} "
            f"@ ExperimentHeader+{MS_EXPERIMENT_SETTLING_TIME_OFFSET}"
        )
    if "MS_Pause_Between_Mass_Ranges" in params and params["MS_Pause_Between_Mass_Ranges"] != "":
        out[MS_EXPERIMENT_PAUSE_BETWEEN_RANGES_OFFSET : MS_EXPERIMENT_PAUSE_BETWEEN_RANGES_OFFSET + 8] = base.pack_double(params["MS_Pause_Between_Mass_Ranges"])
        applied.append(
            f"MS MS_Pause_Between_Mass_Ranges={params['MS_Pause_Between_Mass_Ranges']} "
            f"@ ExperimentHeader+{MS_EXPERIMENT_PAUSE_BETWEEN_RANGES_OFFSET}"
        )
    if "MS_Polarity" in params and params["MS_Polarity"] != "":
        negative_marker = 1 if polarity_sign(params) == -1 else 0
        struct.pack_into("<H", out, MS_EXPERIMENT_POLARITY_OFFSET, negative_marker)
        applied.append(f"MS MS_Polarity marker={negative_marker} @ ExperimentHeader+{MS_EXPERIMENT_POLARITY_OFFSET}")
    return bytes(out), applied


def build_ms_experiment_header_ex(old: bytes, params: Dict[str, str]) -> Tuple[bytes, List[str]]:
    out = bytearray(old)
    applied: List[str] = []
    if "MS_Resolution_Q1" in params and params["MS_Resolution_Q1"] != "":
        out[MS_EXPERIMENT_EX_RESOLUTION_Q1_OFFSET : MS_EXPERIMENT_EX_RESOLUTION_Q1_OFFSET + 4] = base.RESOLUTION(params["MS_Resolution_Q1"])
        applied.append(
            f"MS MS_Resolution_Q1={params['MS_Resolution_Q1']} "
            f"@ ExperimentHeaderEx+{MS_EXPERIMENT_EX_RESOLUTION_Q1_OFFSET}"
        )
    return bytes(out), applied


def rebuild_ole(ole: OleFile, overrides: Dict[int, bytes]) -> bytes:
    # Apply stream overrides by directory index.
    for entry in ole.entries:
        if entry.index in overrides:
            entry.stream = overrides[entry.index]
            entry.size = len(entry.stream)

    mini_entries = [e for e in ole.entries if e.obj_type == 2 and 0 < e.size < MINI_STREAM_CUTOFF]
    regular_entries = [e for e in ole.entries if e.obj_type == 2 and e.size >= MINI_STREAM_CUTOFF]

    mini_fat: List[int] = []
    mini_stream = bytearray()
    for entry in mini_entries:
        start = len(mini_fat)
        chunks = math.ceil(entry.size / MINI_SECTOR_SIZE)
        entry.start = start
        for i in range(chunks):
            mini_fat.append(start + i + 1 if i + 1 < chunks else ENDOFCHAIN)
        mini_stream.extend(pad(entry.stream, MINI_SECTOR_SIZE))

    if mini_fat:
        mini_fat.extend([FREESECT] * ((128 - len(mini_fat) % 128) % 128))
    mini_fat_bytes = struct.pack("<" + "I" * len(mini_fat), *mini_fat) if mini_fat else b""

    # Allocate regular sectors.
    sectors: List[bytearray] = []
    fat: List[int] = []

    def alloc_chain(payload: bytes, mark: Optional[int] = None) -> int:
        if not payload:
            return ENDOFCHAIN
        padded = pad(payload, SECTOR_SIZE)
        count = len(padded) // SECTOR_SIZE
        start = len(sectors)
        for i in range(count):
            sectors.append(bytearray(padded[i * SECTOR_SIZE : (i + 1) * SECTOR_SIZE]))
            if mark is None:
                fat.append(start + i + 1 if i + 1 < count else ENDOFCHAIN)
            else:
                fat.append(mark)
        return start

    for entry in regular_entries:
        entry.start = alloc_chain(entry.stream)

    root = next(e for e in ole.entries if e.name == "Root Entry")
    root.stream = bytes(mini_stream)
    root.size = len(root.stream)
    root.start = alloc_chain(root.stream)

    first_mini_fat = alloc_chain(mini_fat_bytes) if mini_fat_bytes else ENDOFCHAIN
    mini_fat_sector_count = math.ceil(len(mini_fat_bytes) / SECTOR_SIZE) if mini_fat_bytes else 0

    # Directory comes after streams because entries now have final starts/sizes.
    dir_entries = sorted(ole.entries, key=lambda e: e.index)
    max_index = max(e.index for e in dir_entries)
    dir_raw = bytearray((max_index + 1) * 128)
    for entry in dir_entries:
        raw = bytearray(entry.raw)
        if entry.obj_type in {2, 5}:
            struct.pack_into("<I", raw, 116, entry.start if entry.start < MAXREGSECT else ENDOFCHAIN)
            struct.pack_into("<Q", raw, 120, entry.size)
        dir_raw[entry.index * 128 : (entry.index + 1) * 128] = raw
    first_dir = alloc_chain(bytes(dir_raw))

    # Add FAT sectors. Each FAT sector stores 128 FAT entries and also needs
    # one FAT entry for itself, so solve f = ceil((non_fat + f) / 128).
    non_fat_sector_count = len(sectors)
    fat_sector_count = 0
    while True:
        next_count = math.ceil((non_fat_sector_count + fat_sector_count) / 128)
        if next_count == fat_sector_count:
            break
        fat_sector_count = next_count
    if fat_sector_count > 109:
        raise ValueError("DIFAT extension sectors are not implemented; output would need more than 109 FAT sectors")
    fat_sector_indices = list(range(len(sectors), len(sectors) + fat_sector_count))
    for _ in fat_sector_indices:
        sectors.append(bytearray(SECTOR_SIZE))
        fat.append(FATSECT)

    fat_entries = fat + [FREESECT] * (fat_sector_count * 128 - len(fat))
    fat_bytes = struct.pack("<" + "I" * len(fat_entries), *fat_entries)
    for i, sector_index in enumerate(fat_sector_indices):
        sectors[sector_index][:] = fat_bytes[i * SECTOR_SIZE : (i + 1) * SECTOR_SIZE]

    header = bytearray(ole.header)
    struct.pack_into("<I", header, 44, fat_sector_count)
    struct.pack_into("<I", header, 48, first_dir)
    struct.pack_into("<I", header, 56, MINI_STREAM_CUTOFF)
    struct.pack_into("<I", header, 60, first_mini_fat)
    struct.pack_into("<I", header, 64, mini_fat_sector_count)
    struct.pack_into("<I", header, 68, ENDOFCHAIN)
    struct.pack_into("<I", header, 72, 0)
    for i in range(109):
        val = fat_sector_indices[i] if i < len(fat_sector_indices) else FREESECT
        struct.pack_into("<I", header, 76 + i * 4, val)

    return bytes(header) + b"".join(bytes(s) for s in sectors)


def rebuild_tables(dam_path: str, csv_path: str, out_path: str) -> List[str]:
    params = base.read_params(csv_path)
    ole = OleFile(Path(dam_path).read_bytes())
    overrides: Dict[int, bytes] = {}
    applied: List[str] = []

    time_entry = ole.one_stream("TimeProgram")
    new_time = build_time_program(time_entry.stream, params)
    overrides[time_entry.index] = new_time
    applied.append(f"TimeProgram: {len(time_entry.stream)} -> {len(new_time)} bytes, gradient rows={len(gradient_indices(params))}")

    mrm = mrm_indices(params)
    if mrm:
        ex_entry = ole.one_stream("MassRangeEx")
        exex_entry = ole.one_stream("MassRangeExEx")
        exp_header_entry = ole.one_stream("ExperimentHeader")
        new_ex = build_mass_range_ex(ex_entry.stream, params)
        new_exex = build_mass_range_exex(exex_entry.stream, params)
        new_exp_header = build_experiment_header(exp_header_entry.stream, params)
        overrides[ex_entry.index] = new_ex
        overrides[exex_entry.index] = new_exex
        overrides[exp_header_entry.index] = new_exp_header
        applied.append(f"MassRangeEx: {len(ex_entry.stream)} -> {len(new_ex)} bytes, MRM rows={len(mrm)}")
        applied.append(f"MassRangeExEx: {len(exex_entry.stream)} -> {len(new_exex)} bytes, MRM rows={len(mrm)}")
        applied.append(f"ExperimentHeader: set MRM display row count to {len(mrm)}")
        if polarity_sign(params) is not None:
            applied.append(f"MassRangeEx: set DP/EP/CE/CXP signs for MS_Polarity={params['MS_Polarity']}")

    if has_any(params, PUMP_PARAM_KEYS):
        pumps_entry = ole.one_stream("Pumps")
        new_pumps, pumps_log = build_pumps(pumps_entry.stream, params)
        overrides[pumps_entry.index] = new_pumps
        applied.extend(pumps_log)

    if has_any(params, AUTOSAMPLER_PARAM_KEYS):
        autosampler_entry = ole.one_stream("Autosampler")
        new_autosampler, autosampler_log = build_autosampler(autosampler_entry.stream, params)
        overrides[autosampler_entry.index] = new_autosampler
        applied.extend(autosampler_log)

    if has_any(params, OVEN_PARAM_KEYS):
        oven_entry = ole.one_stream("OVEN")
        new_oven, oven_log = build_oven(oven_entry.stream, params)
        overrides[oven_entry.index] = new_oven
        applied.extend(oven_log)

    if has_any(params, VALCO_PARAM_KEYS):
        valco_entry = ole.one_stream("VAValcoMethod")
        new_valco, valco_log = build_valco(valco_entry.stream, params)
        overrides[valco_entry.index] = new_valco
        applied.extend(valco_log)

    if (
        any(params.get(key, "") != "" for key in ("MS_Scan_Type", "MS_Scheduled_MRM", "MS_Polarity", "Acquisition_Duration", "Stop_Time", "MS_Pause_Between_Mass_Ranges"))
        or bool(mrm_indices(params))
    ):
        period_entry = ole.one_stream("PeriodStream")
        new_period, period_log = build_period_stream(period_entry.stream, params)
        overrides[period_entry.index] = new_period
        applied.extend(period_log)
        period_ex_entry = ole.one_stream("PeriodStreamEx")
        new_period_ex, period_ex_log = build_period_ex_stream(period_ex_entry.stream, params)
        overrides[period_ex_entry.index] = new_period_ex
        applied.extend(period_ex_log)

    if any(params.get(key, "") != "" for key in (
        "MS_Resolution_Q1",
        "MS_Resolution_Q3",
        "MS_Intensity_Threshold",
        "MS_Settling_Time",
        "MS_Pause_Between_Mass_Ranges",
        "MS_Polarity",
    )):
        exp_header_entry = ole.one_stream("ExperimentHeader")
        exp_header_source = overrides.get(exp_header_entry.index, exp_header_entry.stream)
        new_exp_header, exp_header_log = build_ms_experiment_header(exp_header_source, params)
        overrides[exp_header_entry.index] = new_exp_header
        applied.extend(exp_header_log)
        exp_header_ex_entry = ole.one_stream("ExperimentHeaderEx")
        exp_header_ex_source = overrides.get(exp_header_ex_entry.index, exp_header_ex_entry.stream)
        new_exp_header_ex, exp_header_ex_log = build_ms_experiment_header_ex(exp_header_ex_source, params)
        overrides[exp_header_ex_entry.index] = new_exp_header_ex
        applied.extend(exp_header_ex_log)

    Path(out_path).write_bytes(rebuild_ole(ole, overrides))
    applied.append(f"Wrote: {out_path}")
    return applied


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild .dam TimeProgram and MRM OLE streams from CSV/XLSX row counts.")
    parser.add_argument("--dam", required=True)
    parser.add_argument("--csv", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(list(argv) if argv is not None else None)
    for line in rebuild_tables(args.dam, args.csv, args.out):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
