#!/usr/bin/env python3
"""
Generate a .dam file from one flexible CSV/XLSX input.

Workflow:
  1. Patch confirmed scalar parameters with modify_dam_from_csv.py.
  2. Rebuild variable-length TimeProgram and MRM streams with
     rebuild_dam_tables_from_csv.py.

Dangerous structure fields that are safe enough after stream-level validation
are written by rebuild_dam_tables_from_csv.py, not by the older absolute-offset
scalar patcher.
"""

from __future__ import annotations

import argparse
import csv
import tempfile
from pathlib import Path
from typing import Iterable, Optional

from ms_agent.lcms_params import modify_dam_from_csv as scalar
from ms_agent.lcms_params import rebuild_dam_tables_from_csv as tables


def is_table_param(name: str) -> bool:
    return scalar.is_gradient_param(name) or scalar.is_mrm_param(name)


def is_stream_param(name: str) -> bool:
    return name in {
        "Pressure lower_bound",
        "Pressure upper_bound",
        "Total_Flow",
        "Pump_B_Conc",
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
        "Temperature_Control",
        "Oven_Temperature",
        "Max_Oven_Temperature",
        "Valve_Step1_Time",
        "MS_Scan_Type",
        "MS_Polarity",
        "MS_Scheduled_MRM",
        "MS_Resolution_Q1",
        "MS_Resolution_Q3",
        "MS_Intensity_Threshold",
        "MS_Settling_Time",
        "MS_Pause_Between_Mass_Ranges",
    }


def write_scalar_only_csv(source_csv: str, target_csv: str) -> None:
    params = scalar.read_params(source_csv)
    with open(target_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Parameter", "Value", "Description"])
        writer.writeheader()
        for name, value in params.items():
            if is_table_param(name) or is_stream_param(name):
                continue
            writer.writerow({"Parameter": name, "Value": value, "Description": ""})


def generate(dam_path: str, csv_path: str, out_path: str) -> list[str]:
    out = []
    with tempfile.TemporaryDirectory(prefix="dam_generate_") as tmp:
        tmp_dir = Path(tmp)
        scalar_csv = tmp_dir / "scalar_only.csv"
        scalar_dam = tmp_dir / "scalar_patched.dam"
        write_scalar_only_csv(csv_path, str(scalar_csv))

        applied, skipped = scalar.patch_dam(
            dam_path=dam_path,
            csv_path=str(scalar_csv),
            out_path=str(scalar_dam),
            strict=False,
            confirmed_only=False,
            experimental_all=False,
            include_ms_experiment=False,
            include_autosampler_struct=False,
            max_gradient_rows=None,
            max_mrm_rows=None,
            match_table_counts=False,
            clear_unused_table_rows=False,
        )
        out.append(f"Scalar patch input: {dam_path}")
        out.append(f"Scalar applied: {len(applied)}")
        for item in applied:
            out.append(f"  + {item}")
        out.append(f"Scalar skipped: {len(skipped)}")
        for item in skipped:
            out.append(f"  - {item}")

        out.extend(tables.rebuild_tables(str(scalar_dam), csv_path, out_path))
    return out


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a .dam from one flexible CSV/XLSX.")
    parser.add_argument("--dam", required=True, help="input .dam template")
    parser.add_argument("--csv", required=True, help="CSV/XLSX parameter file")
    parser.add_argument("--out", required=True, help="output .dam")
    args = parser.parse_args(list(argv) if argv is not None else None)
    for line in generate(args.dam, args.csv, args.out):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
