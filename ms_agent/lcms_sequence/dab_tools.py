from __future__ import annotations

import argparse
import csv
import os
import shutil
import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ms_agent.lcms_sequence.input_template import DISPLAY_FIELDS, normalize_sequence_row


FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
DIFSECT = 0xFFFFFFFC

MASTER_TEMPLATE_NAME = "sequence_template.dab"
DEFAULT_INPUT_CSV_NAME = "sequence_input.csv"


def master_template_path() -> Path:
    """内置 Analyst .dab 序列模板（ms_agent/lcms_sequence/sequence_template.dab）。"""
    return Path(__file__).resolve().parent / MASTER_TEMPLATE_NAME

ALLOWED_RACK_CODES = [
    "1.5mL Standard",
    "1mL Standard",
    "4mL Standard",
    "MTP 96 Standard",
    "MTP 384 Standard",
    "Deep Well MTP 96 Standard",
    "Deep Well MTP 384 Standard",
    "RackChanger",
    "1.5mL Cooled",
    "1mL Cooled",
    "4mL Cooled",
    "MTP 96 Cooled",
    "MTP 384 Cooled",
    "Deep Well MTP 96 Cooled",
    "Deep Well MTP 384 Cooled",
]

ALLOWED_PLATE_CODES = [
    "1.5 mL Vial",
    "MTP 96 Cooled",
    "MTP 384 Cooled",
    "Deep Well MTP 96 Cooled",
    "Deep Well MTP 384 Cooled",
]


@dataclass
class DirEntry:
    name: str
    object_type: int
    start_sector: int
    stream_size: int
    file_offset: int
    index: int


class OleFile:
    def __init__(self, path: Path):
        self.path = path
        self.data = bytearray(path.read_bytes())
        if self.data[:8] != bytes.fromhex("d0cf11e0a1b11ae1"):
            raise ValueError(f"{path} is not an OLE/CFB file")
        self.sector_size = 1 << struct.unpack_from("<H", self.data, 30)[0]
        self.mini_sector_size = 1 << struct.unpack_from("<H", self.data, 32)[0]
        self.first_dir_sector = struct.unpack_from("<I", self.data, 48)[0]
        self.mini_cutoff = struct.unpack_from("<I", self.data, 56)[0]
        self.first_minifat_sector = struct.unpack_from("<I", self.data, 60)[0]
        self.minifat_sector_count = struct.unpack_from("<I", self.data, 64)[0]
        difat = list(struct.unpack_from("<109I", self.data, 76))
        self.fat_sector_ids = [x for x in difat if x not in (FREESECT, ENDOFCHAIN, FATSECT, DIFSECT)]
        self.fat = self._read_fat()
        self.dir_chain = self._chain(self.first_dir_sector)
        self.directory = self._read_directory()
        self.root = self.directory[0]
        self.root_chain = self._chain(self.root.start_sector)
        self.mini_stream = self._read_standard_stream(self.root.start_sector, self.root.stream_size)
        self.minifat = self._read_minifat()

    def sector_offset(self, sector_id: int) -> int:
        return (sector_id + 1) * self.sector_size

    def sector_bytes(self, sector_id: int) -> bytes:
        offset = self.sector_offset(sector_id)
        return bytes(self.data[offset : offset + self.sector_size])

    def _read_fat(self) -> list[int]:
        values: list[int] = []
        for sector_id in self.fat_sector_ids:
            sector = self.sector_bytes(sector_id)
            values.extend(struct.unpack("<" + "I" * (self.sector_size // 4), sector))
        return values

    def _chain(self, start_sector: int, fat: list[int] | None = None) -> list[int]:
        if start_sector in (FREESECT, ENDOFCHAIN):
            return []
        table = self.fat if fat is None else fat
        chain: list[int] = []
        seen: set[int] = set()
        sector = start_sector
        while sector not in (FREESECT, ENDOFCHAIN):
            if sector in seen or sector >= len(table):
                raise ValueError("Invalid OLE sector chain")
            chain.append(sector)
            seen.add(sector)
            sector = table[sector]
        return chain

    def _read_standard_stream(self, start_sector: int, size: int) -> bytes:
        chunks = [self.sector_bytes(sector) for sector in self._chain(start_sector)]
        return b"".join(chunks)[:size]

    def _read_minifat(self) -> list[int]:
        if self.first_minifat_sector in (FREESECT, ENDOFCHAIN) or self.minifat_sector_count == 0:
            return []
        raw = b"".join(self.sector_bytes(sector) for sector in self._chain(self.first_minifat_sector))
        return list(struct.unpack("<" + "I" * (len(raw) // 4), raw))

    def _read_mini_stream(self, start_sector: int, size: int) -> bytes:
        chunks: list[bytes] = []
        for sector in self._chain(start_sector, self.minifat):
            offset = sector * self.mini_sector_size
            chunks.append(self.mini_stream[offset : offset + self.mini_sector_size])
        return b"".join(chunks)[:size]

    def _dir_file_offset(self, entry_index: int) -> int:
        stream_offset = entry_index * 128
        sector_index = stream_offset // self.sector_size
        sector_inner = stream_offset % self.sector_size
        return self.sector_offset(self.dir_chain[sector_index]) + sector_inner

    def _read_directory(self) -> list[DirEntry]:
        raw = b"".join(self.sector_bytes(sector) for sector in self.dir_chain)
        entries: list[DirEntry] = []
        for index, offset in enumerate(range(0, len(raw), 128)):
            entry = raw[offset : offset + 128]
            if len(entry) < 128:
                continue
            name_len = struct.unpack_from("<H", entry, 64)[0]
            name = entry[: name_len - 2].decode("utf-16le", errors="ignore") if name_len >= 2 else ""
            object_type = entry[66]
            start_sector = struct.unpack_from("<I", entry, 116)[0]
            stream_size = struct.unpack_from("<Q", entry, 120)[0]
            entries.append(
                DirEntry(
                    name=name,
                    object_type=object_type,
                    start_sector=start_sector,
                    stream_size=stream_size,
                    file_offset=self._dir_file_offset(index),
                    index=index,
                )
            )
        return entries

    def read_stream(self, entry: DirEntry) -> bytes:
        if entry.object_type != 2:
            return b""
        if entry.stream_size < self.mini_cutoff:
            return self._read_mini_stream(entry.start_sector, entry.stream_size)
        return self._read_standard_stream(entry.start_sector, entry.stream_size)

    def stream_capacity(self, entry: DirEntry) -> int:
        if entry.stream_size < self.mini_cutoff:
            return len(self._chain(entry.start_sector, self.minifat)) * self.mini_sector_size
        return len(self._chain(entry.start_sector)) * self.sector_size

    def _mini_sector_file_offset(self, mini_sector_id: int) -> int:
        stream_offset = mini_sector_id * self.mini_sector_size
        sector_index = stream_offset // self.sector_size
        sector_inner = stream_offset % self.sector_size
        return self.sector_offset(self.root_chain[sector_index]) + sector_inner

    def write_stream(self, entry: DirEntry, new_raw: bytes) -> None:
        capacity = self.stream_capacity(entry)
        if len(new_raw) > capacity:
            raise ValueError(
                f"Stream {entry.name!r} in directory entry {entry.index} is {len(new_raw)} bytes, "
                f"but this template only allocated {capacity} bytes. Use a .dab template with longer fields."
            )
        padded = new_raw + b"\x00" * (capacity - len(new_raw))
        if entry.stream_size < self.mini_cutoff:
            chain = self._chain(entry.start_sector, self.minifat)
            for i, mini_sector in enumerate(chain):
                file_offset = self._mini_sector_file_offset(mini_sector)
                chunk = padded[i * self.mini_sector_size : (i + 1) * self.mini_sector_size]
                self.data[file_offset : file_offset + self.mini_sector_size] = chunk
        else:
            chain = self._chain(entry.start_sector)
            for i, sector in enumerate(chain):
                file_offset = self.sector_offset(sector)
                chunk = padded[i * self.sector_size : (i + 1) * self.sector_size]
                self.data[file_offset : file_offset + self.sector_size] = chunk
        struct.pack_into("<Q", self.data, entry.file_offset + 120, len(new_raw))
        entry.stream_size = len(new_raw)


@dataclass
class StringField:
    value: str
    length_offset: int
    text_offset: int
    byte_len: int


@dataclass
class SequenceRow:
    row_index: int
    sample_number: int
    data_entry: DirEntry
    raw: bytes
    sample_name: StringField
    data_file: StringField
    acquisition_method: StringField
    autosampler_mode: StringField
    rack_code: StringField
    rack_position: int
    plate_code: StringField
    plate_position: int
    vial_position: StringField
    injection_offset: int
    injection_volume: float


def locate_dab(path_text: str | None) -> Path:
    path_value = path_text or os.environ.get("MS_AGENT_DAB_TEMPLATE", "").strip()
    if not path_value:
        raise ValueError(
            "DAB template path is required. Pass a path explicitly or set "
            "MS_AGENT_DAB_TEMPLATE."
        )
    path = Path(path_value).expanduser()
    if not path.exists():
        raise FileNotFoundError(path)
    return path


def read_prefixed_string(raw: bytes, length_offset: int) -> StringField:
    byte_len = int.from_bytes(raw[length_offset : length_offset + 2], "little")
    text_offset = length_offset + 2
    value = raw[text_offset : text_offset + byte_len].decode("utf-16le", errors="strict")
    return StringField(value=value, length_offset=length_offset, text_offset=text_offset, byte_len=byte_len)


def encode_prefixed_string(value: str) -> bytes:
    encoded = value.encode("utf-16le")
    if len(encoded) > 0xFFFF:
        raise ValueError(f"Text is too long for this .dab field: {value!r}")
    return len(encoded).to_bytes(2, "little") + encoded


def validate_choice(row_index: int, field_name: str, value: str, allowed_values: list[str]) -> None:
    if value not in allowed_values:
        allowed_text = "; ".join(allowed_values)
        raise ValueError(
            f"Row {row_index} field {field_name!r} has invalid value {value!r}. "
            f"Allowed values: {allowed_text}"
        )


def clean_text(value: str) -> str:
    if any(ord(ch) < 32 for ch in value):
        return ""
    return value


def parse_data_stream(raw: bytes, data_entry: DirEntry, sample_number: int) -> SequenceRow:
    if len(raw) < 64:
        raise ValueError("DATA stream is too short")
    offset = 36
    sample_name = read_prefixed_string(raw, offset)
    offset = sample_name.text_offset + sample_name.byte_len + 4
    data_file = read_prefixed_string(raw, offset)
    offset = data_file.text_offset + data_file.byte_len
    acquisition_method = read_prefixed_string(raw, offset)
    offset = acquisition_method.text_offset + acquisition_method.byte_len
    autosampler_mode = read_prefixed_string(raw, offset)
    offset = autosampler_mode.text_offset + autosampler_mode.byte_len
    rack_code = read_prefixed_string(raw, offset)
    offset = rack_code.text_offset + rack_code.byte_len
    plate_code = read_prefixed_string(raw, offset)
    offset = plate_code.text_offset + plate_code.byte_len
    vial_position = read_prefixed_string(raw, offset)
    injection_offset = vial_position.text_offset + vial_position.byte_len
    injection_volume = struct.unpack("<f", raw[injection_offset : injection_offset + 4])[0]
    return SequenceRow(
        row_index=sample_number + 1,
        sample_number=sample_number,
        data_entry=data_entry,
        raw=raw,
        sample_name=sample_name,
        data_file=data_file,
        acquisition_method=acquisition_method,
        autosampler_mode=autosampler_mode,
        rack_code=rack_code,
        rack_position=1,
        plate_code=plate_code,
        plate_position=1,
        vial_position=vial_position,
        injection_offset=injection_offset,
        injection_volume=injection_volume,
    )


def parse_rows_from_ole(ole: OleFile) -> list[SequenceRow]:
    rows: list[SequenceRow] = []
    current_sample: int | None = None
    for entry in ole.directory:
        if entry.object_type == 1 and entry.name.startswith("SAMPLE") and entry.name[6:].isdigit():
            current_sample = int(entry.name[6:])
            continue
        if current_sample is None:
            continue
        if entry.object_type == 2 and entry.name == "DATA":
            raw = ole.read_stream(entry)
            rows.append(parse_data_stream(raw, entry, current_sample))
            current_sample = None
    rows.sort(key=lambda row: row.sample_number)
    for index, row in enumerate(rows, start=1):
        row.row_index = index
    return rows


def header_entry(ole: OleFile) -> DirEntry | None:
    for entry in ole.directory:
        if entry.object_type == 2 and entry.name == "HEADER":
            return entry
    return None


def visible_row_count(ole: OleFile, capacity: int) -> int:
    entry = header_entry(ole)
    if entry is None:
        return capacity
    raw = ole.read_stream(entry)
    if len(raw) < 24:
        return capacity
    count = struct.unpack_from("<I", raw, len(raw) - 20)[0]
    if 0 < count <= capacity:
        return count
    return capacity


def set_visible_row_count(ole: OleFile, count: int) -> None:
    entry = header_entry(ole)
    if entry is None:
        return
    raw = bytearray(ole.read_stream(entry))
    if len(raw) < 24:
        return
    struct.pack_into("<I", raw, len(raw) - 20, count)
    ole.write_stream(entry, bytes(raw))


def row_to_display_dict(row: SequenceRow) -> dict[str, str | int]:
    return {
        "No.": row.row_index,
        "Sample Name": clean_text(row.sample_name.value),
        "Rack Code": clean_text(row.rack_code.value),
        "Rack Position": row.rack_position,
        "Plate Code": clean_text(row.plate_code.value),
        "Plate Position": row.plate_position,
        "Vial Position": clean_text(row.vial_position.value),
        "Acquisition Method": clean_text(row.acquisition_method.value),
        "Data File": clean_text(row.data_file.value),
        "Inj.Volume (ul)": f"{row.injection_volume:.3f}",
    }


def export_csv(dab_path: Path, csv_path: Path) -> None:
    ole = OleFile(dab_path)
    all_rows = parse_rows_from_ole(ole)
    rows = all_rows[: visible_row_count(ole, len(all_rows))]
    write_rows_csv(rows, csv_path)
    print(f"template_capacity={len(all_rows)}")
    print(f"sequence_rows={len(rows)}")
    print(f"csv={csv_path}")


def write_rows_csv(rows: list[SequenceRow], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=DISPLAY_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row_to_display_dict(row))


def data_checksum(raw: bytes) -> int:
    work = bytearray(raw)
    work[16:18] = b"\x00\x00"
    return (sum(work) + 1851 - len(work)) & 0xFFFF


def rebuild_data_stream(row: SequenceRow, edited: dict[str, str]) -> bytes:
    def value(display_name: str, old: str) -> str:
        new_value = edited.get(display_name, "")
        return old if new_value == "" else new_value

    sample_name = value("Sample Name", row.sample_name.value)
    rack_code = value("Rack Code", row.rack_code.value)
    plate_code = value("Plate Code", row.plate_code.value)
    vial_position = value("Vial Position", row.vial_position.value)
    acquisition_method = value("Acquisition Method", row.acquisition_method.value)
    data_file = value("Data File", row.data_file.value)
    validate_choice(row.row_index, "Rack Code", rack_code, ALLOWED_RACK_CODES)
    validate_choice(row.row_index, "Plate Code", plate_code, ALLOWED_PLATE_CODES)

    raw = row.raw
    gap_after_sample = raw[row.sample_name.text_offset + row.sample_name.byte_len : row.data_file.length_offset]
    tail = bytearray(raw[row.injection_offset :])
    injection_text = edited.get("Inj.Volume (ul)", "") or edited.get("injection_volume", "")
    if injection_text != "":
        tail[:4] = struct.pack("<f", float(injection_text))

    rebuilt = bytearray()
    rebuilt += raw[:36]
    rebuilt += encode_prefixed_string(sample_name)
    rebuilt += gap_after_sample
    rebuilt += encode_prefixed_string(data_file)
    rebuilt += encode_prefixed_string(acquisition_method)
    rebuilt += encode_prefixed_string(row.autosampler_mode.value)
    rebuilt += encode_prefixed_string(rack_code)
    rebuilt += encode_prefixed_string(plate_code)
    rebuilt += encode_prefixed_string(vial_position)
    rebuilt += tail
    struct.pack_into("<H", rebuilt, 16, data_checksum(rebuilt))
    return bytes(rebuilt)


def read_csv_rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    clean_rows = []
    for row in rows:
        normalized = normalize_sequence_row({key: (value or "").strip() for key, value in row.items()})
        if any(normalized.values()):
            clean_rows.append(normalized)
    return clean_rows


def apply_csv(
    dab_path: Path,
    csv_path: Path,
    output_path: Path,
    allow_template_extra_rows: bool = False,
    create_backup: bool = False,
) -> None:
    ole = OleFile(dab_path)
    rows = parse_rows_from_ole(ole)
    edited_rows = read_csv_rows(csv_path)
    sequence_rows = len(edited_rows)
    row_count_ok = len(edited_rows) <= len(rows) if allow_template_extra_rows else len(edited_rows) == len(rows)
    if not row_count_ok:
        raise ValueError(
            f"CSV has {len(edited_rows)} rows, but the .dab template has {len(rows)} rows. "
            "Use a .dab template with at least that many rows."
        )

    changed_streams = 0
    for index, (row, edited) in enumerate(zip(rows[: len(edited_rows)], edited_rows), start=1):
        edited_no = edited.get("No.")
        if edited_no and int(float(edited_no)) != index:
            raise ValueError(f"CSV row order mismatch: expected No. {index}, got {edited_no}")
        new_raw = rebuild_data_stream(row, edited)
        if new_raw != row.raw:
            ole.write_stream(row.data_entry, new_raw)
            changed_streams += 1
    set_visible_row_count(ole, sequence_rows)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = output_path.with_suffix(output_path.suffix + ".backup_original")
    if create_backup:
        shutil.copy2(dab_path, backup_path)
    output_path.write_bytes(ole.data)
    print(f"template_capacity={len(rows)}")
    print(f"sequence_rows={sequence_rows}")
    print(f"changed_streams={changed_streams}")
    print(f"output={output_path}")
    if create_backup:
        print(f"backup={backup_path}")


def template_capacity(path: Path) -> int:
    return len(parse_rows_from_ole(OleFile(path)))


def infer_template_from_csv(csv_path: Path, template_path: Path | None = None) -> Path:
    row_count = len(read_csv_rows(csv_path))
    template = template_path or master_template_path()
    if not template.exists():
        raise FileNotFoundError(
            f"Master template does not exist: {template}. "
            f"Put one .dab template there named {MASTER_TEMPLATE_NAME}, or pass --template."
        )
    capacity = template_capacity(template)
    if capacity >= row_count:
        return template
    raise ValueError(
        f"CSV has {row_count} rows, but the master template has only {capacity} rows: {template}. "
        f"Create one larger template in Analyst and save it as {MASTER_TEMPLATE_NAME}."
    )


def build_from_csv(csv_path: Path, output_path: Path | None, template_path: Path | None = None) -> None:
    dab_path = infer_template_from_csv(csv_path, template_path=template_path)
    if output_path is None:
        output_path = csv_path.with_suffix(".dab")
    print(f"template={dab_path}")
    apply_csv(dab_path, csv_path, output_path, allow_template_extra_rows=True)


def make_input_csv(row_count: int, csv_path: Path, template_path: Path | None = None) -> None:
    template = template_path or master_template_path()
    if not template.exists():
        raise FileNotFoundError(f"Master template does not exist: {template}")
    ole = OleFile(template)
    rows = parse_rows_from_ole(ole)
    capacity = len(rows)
    if row_count > capacity:
        raise ValueError(
            f"Requested {row_count} rows, but the master template has only {capacity} rows: {template}. "
            f"Replace {MASTER_TEMPLATE_NAME} with a larger .dab template first."
        )
    rows = rows[:row_count]
    for index, row in enumerate(rows, start=1):
        row.row_index = index
    write_rows_csv(rows, csv_path)
    print(f"template={template}")
    print(f"template_capacity={capacity}")
    print(f"rows={row_count}")
    print(f"csv={csv_path}")


def print_allowed_values() -> None:
    print("Rack Code:")
    for value in ALLOWED_RACK_CODES:
        print(f"  - {value}")
    print("Plate Code:")
    for value in ALLOWED_PLATE_CODES:
        print(f"  - {value}")


def default_build() -> None:
    from ms_agent.paths import dir_lcms_sequence_data, dir_lcms_sequence_out

    csv_path = dir_lcms_sequence_data() / DEFAULT_INPUT_CSV_NAME
    out_dir = dir_lcms_sequence_out(Path("out"))
    output_path = out_dir / f"sequence_generated_{datetime.now():%Y%m%d_%H%M%S}.dab"
    build_from_csv(csv_path, output_path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Export or rebuild SCIEX Analyst .dab sequence DATA streams. "
            "Run without arguments to build from sequence_input.csv using sequence_template.dab."
        )
    )
    subparsers = parser.add_subparsers(dest="command")

    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("--dab", default=None)
    export_parser.add_argument("--csv", required=True)

    apply_parser = subparsers.add_parser("apply")
    apply_parser.add_argument("--dab", default=None, help="Template .dab file. It must have the same row count as the CSV.")
    apply_parser.add_argument("--csv", required=True)
    apply_parser.add_argument("--out", required=True)

    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("--csv", required=True, help="The only file you edit. Row count selects the .dab template.")
    build_parser.add_argument("--out", default=None, help="Output .dab path. Defaults to the CSV path with .dab suffix.")
    build_parser.add_argument("--template", default=None, help=f"Optional one-off master template. Defaults to {MASTER_TEMPLATE_NAME}.")

    make_csv_parser = subparsers.add_parser("make-csv")
    make_csv_parser.add_argument("--rows", required=True, type=int, help="Number of sequence rows to write to the CSV.")
    make_csv_parser.add_argument("--csv", required=True)
    make_csv_parser.add_argument("--template", default=None, help=f"Optional one-off master template. Defaults to {MASTER_TEMPLATE_NAME}.")

    subparsers.add_parser("allowed-values")

    args = parser.parse_args()

    if args.command is None:
        default_build()
    elif args.command == "export":
        dab_path = locate_dab(args.dab)
        export_csv(dab_path, Path(args.csv))
    elif args.command == "apply":
        dab_path = locate_dab(args.dab)
        apply_csv(dab_path, Path(args.csv), Path(args.out))
    elif args.command == "build":
        build_from_csv(Path(args.csv), Path(args.out) if args.out else None, Path(args.template) if args.template else None)
    elif args.command == "make-csv":
        make_input_csv(args.rows, Path(args.csv), Path(args.template) if args.template else None)
    elif args.command == "allowed-values":
        print_allowed_values()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"ERROR: {exc}") from None
