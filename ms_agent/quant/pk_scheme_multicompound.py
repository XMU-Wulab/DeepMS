"""
多物质 PKBatch 工作表填充（无浓度列；**仅由 python 子进程执行**，脚本名 ``pk_scheme_multicompound.py``）。

环境变量（与单物质 ``PK上样方案.py`` 相同）：
- ``MS_AGENT_PK_RUN`` 为 1/true/yes/on 时执行。
- ``MS_AGENT_PK_INPUT_XLSX``：多物质参数表（如 ``PK_analysis_input_template_multiple_compounds.xlsx``）。
- ``MS_AGENT_PK_OUTPUT_XLSX``：输出路径（调用方须先将多物质批模板复制到该路径）。
"""

from __future__ import annotations

import math
import os
import random
import sys
from copy import copy

import pandas as pd
from openpyxl import load_workbook

from ms_agent.methodology.scheme_locale import TYPE_BLANK_SOLVENT
from ms_agent.quant.pk_input_template import (
    PK_SCHEME_COL_SYMBOL_ZH,
    PK_MULTI_SCHEME_COL_VALUE_ZH,
    read_pk_multicompound_scheme_param_input,
)
from ms_agent.utils.i18n import normalize_lang, sample_type_label, t

_lang = normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE"))

TYPE_UNKNOWN_SAMPLE_ZH = "未知样品"
NOTES_COL = 3
N_TRAILING_LQC = 2
_TEMPLATE_CSS_ROWS = 6


def _matches_sample_type(cell_value, type_zh: str) -> bool:
    if cell_value == type_zh:
        return True
    en = sample_type_label("en", type_zh)
    return en != type_zh and cell_value == en


def _subject_label(n: int) -> str:
    return t(_lang, f"受试者{n}", f"Subject {n}")


def copy_format_from_template(worksheet, new_row_num, template_row_num=2):
    max_column = worksheet.max_column
    for col in range(1, max_column + 1):
        template_cell = worksheet.cell(row=template_row_num, column=col)
        new_cell = worksheet.cell(row=new_row_num, column=col)
        if template_cell.has_style:
            new_cell.font = copy(template_cell.font)
            new_cell.border = copy(template_cell.border)
            new_cell.fill = copy(template_cell.fill)
            new_cell.number_format = template_cell.number_format
            new_cell.protection = copy(template_cell.protection)
            new_cell.alignment = copy(template_cell.alignment)


def insert_move_row(worksheet, source_row, target_row):
    if source_row == target_row:
        return worksheet

    max_column = worksheet.max_column
    source_data = []
    for col in range(1, max_column + 1):
        cell = worksheet.cell(row=source_row, column=col)
        source_data.append(
            {
                "value": cell.value,
                "font": copy(cell.font) if cell.has_style else None,
                "border": copy(cell.border) if cell.has_style else None,
                "fill": copy(cell.fill) if cell.has_style else None,
                "number_format": cell.number_format,
                "alignment": copy(cell.alignment) if cell.has_style else None,
            }
        )

    if target_row > source_row:
        worksheet.insert_rows(target_row)
        for col, data in enumerate(source_data, start=1):
            cell = worksheet.cell(row=target_row, column=col)
            cell.value = data["value"]
            if data["font"]:
                cell.font = data["font"]
                cell.border = data["border"]
                cell.fill = data["fill"]
                cell.number_format = data["number_format"]
                cell.alignment = data["alignment"]
        worksheet.delete_rows(source_row, 1)
    else:
        worksheet.insert_rows(target_row)
        for col, data in enumerate(source_data, start=1):
            cell = worksheet.cell(row=target_row, column=col)
            cell.value = data["value"]
            if data["font"]:
                cell.font = data["font"]
                cell.border = data["border"]
                cell.fill = data["fill"]
                cell.number_format = data["number_format"]
                cell.alignment = data["alignment"]
        worksheet.delete_rows(source_row + 1, 1)
    return worksheet


def find_pk_block_start(worksheet):
    for row_idx in range(2, worksheet.max_row + 1):
        if _matches_sample_type(worksheet.cell(row=row_idx, column=2).value, TYPE_UNKNOWN_SAMPLE_ZH):
            return row_idx
    raise ValueError(
        t(_lang, "PKBatch 中未找到未知样品行", "PKBatch missing unknown-sample rows")
    )


def find_pk_template_rows(worksheet):
    css_insert_row = lqc_row = mqc_row = hqc_row = pk_row = None
    trailing_lqc_rows: list[int] = []
    for row_idx in range(2, worksheet.max_row + 1):
        sample_type = worksheet.cell(row=row_idx, column=2).value
        if _matches_sample_type(sample_type, TYPE_BLANK_SOLVENT):
            css_insert_row = row_idx
        elif sample_type == "LQC" and lqc_row is None:
            lqc_row = row_idx
        elif sample_type == "MQC" and mqc_row is None:
            mqc_row = row_idx
        elif sample_type == "HQC" and hqc_row is None:
            hqc_row = row_idx
        elif _matches_sample_type(sample_type, TYPE_UNKNOWN_SAMPLE_ZH) and pk_row is None:
            pk_row = row_idx

    if pk_row is not None:
        r = pk_row + 1
        while r <= worksheet.max_row and worksheet.cell(row=r, column=2).value == "LQC":
            trailing_lqc_rows.append(r)
            r += 1

    if css_insert_row is None:
        raise ValueError(
            t(_lang, "PKBatch模板中未找到空白溶剂行", "PKBatch template missing blank-solvent row")
        )
    if lqc_row is None or mqc_row is None or hqc_row is None or pk_row is None:
        raise ValueError(
            t(
                _lang,
                "PKBatch模板中未找到 LQC/MQC/HQC/未知样品 行",
                "PKBatch template missing LQC/MQC/HQC/unknown-sample rows",
            )
        )
    return css_insert_row, lqc_row, mqc_row, hqc_row, pk_row, trailing_lqc_rows


def _set_notes_time(notes_value, time_h) -> str:
    if notes_value is None:
        return str(time_h)
    if isinstance(notes_value, str):
        return notes_value.replace("x", str(time_h))
    return str(time_h)


def main() -> None:
    _pk_on = {"1", "true", "yes", "on"}
    if os.environ.get("MS_AGENT_PK_RUN", "").strip().lower() not in _pk_on:
        raise SystemExit(0)

    _input_xlsx = os.environ.get("MS_AGENT_PK_INPUT_XLSX", "").strip()
    _out = os.environ.get("MS_AGENT_PK_OUTPUT_XLSX", "").strip()
    if not _input_xlsx:
        from ms_agent.utils.agent_log import emit_agent_err

        emit_agent_err(t(_lang, "需设置 MS_AGENT_PK_INPUT_XLSX", "MS_AGENT_PK_INPUT_XLSX must be set"))
        raise SystemExit(2)
    if not _out:
        from ms_agent.utils.agent_log import emit_agent_err

        emit_agent_err(t(_lang, "需设置 MS_AGENT_PK_OUTPUT_XLSX", "MS_AGENT_PK_OUTPUT_XLSX must be set"))
        raise SystemExit(2)

    input_file = read_pk_multicompound_scheme_param_input(_input_xlsx)
    value_col = PK_MULTI_SCHEME_COL_VALUE_ZH

    if input_file[PK_SCHEME_COL_SYMBOL_ZH].isnull().any():
        raise ValueError(t(_lang, "参数符号列存在缺失值", "Parameter symbol column has missing values"))

    if not pd.api.types.is_numeric_dtype(input_file[value_col]):
        raise ValueError(
            t(_lang, "示例值 (h)列存在非数值值", "Example value (h) column has non-numeric values")
        )

    _css_n_row = input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "CSS_n", value_col]
    if _css_n_row.empty:
        raise ValueError(t(_lang, "缺少 CSS_n 参数", "Missing CSS_n parameter"))
    CSS_n = int(float(_css_n_row.iloc[0]))
    if CSS_n < 6:
        raise ValueError(
            t(
                _lang,
                f"CSS_n 至少为 6, 当前值: {CSS_n}",
                f"CSS_n must be at least 6; got {CSS_n}",
            )
        )

    _sub_ns = input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "N_SUB", value_col]
    N_PK_SUB = int(float(_sub_ns.iloc[0])) if not _sub_ns.empty else 0
    if N_PK_SUB < 1:
        raise ValueError(
            t(_lang, f"N_SUB 至少为 1, 当前值: {N_PK_SUB}", f"N_SUB must be at least 1; got {N_PK_SUB}")
        )

    time_rows = input_file[input_file[PK_SCHEME_COL_SYMBOL_ZH].str.contains("T", na=False)]
    N_PK_TIME = int(time_rows.shape[0])
    if N_PK_TIME < 1:
        raise ValueError(t(_lang, "至少需要一个采血时间点 (T0…)", "At least one blood sampling time point (T0…) is required"))
    time_values = sorted(time_rows[value_col].tolist())

    template_file = load_workbook(_out)
    PKbatch = template_file.worksheets[0]

    css_insert_row, lqc_row, mqc_row, hqc_row, pk_row, trailing_lqc_rows = find_pk_template_rows(PKbatch)
    template_row_css = [cell.value for cell in PKbatch[4]]
    template_row_lqc = [cell.value for cell in PKbatch[lqc_row]]
    template_row_mqc = [cell.value for cell in PKbatch[mqc_row]]
    template_row_hqc = [cell.value for cell in PKbatch[hqc_row]]
    template_row_pk = [cell.value for cell in PKbatch[pk_row]]
    _trailing_src = trailing_lqc_rows[0] if trailing_lqc_rows else lqc_row
    template_row_trailing_lqc = [cell.value for cell in PKbatch[_trailing_src]]

    _rows_to_drop = (
        trailing_lqc_rows[:N_TRAILING_LQC]
        if trailing_lqc_rows
        else [pk_row + N_TRAILING_LQC, pk_row + N_TRAILING_LQC - 1]
    )
    for row_idx in reversed(_rows_to_drop):
        PKbatch.delete_rows(row_idx)

    css_extra = max(0, CSS_n - _TEMPLATE_CSS_ROWS)
    n_qc = math.ceil((CSS_n + N_PK_SUB * N_PK_TIME + N_TRAILING_LQC - 37) / 57)
    n_qc = 2 if n_qc < 2 else n_qc

    if CSS_n > _TEMPLATE_CSS_ROWS:
        insert_row_index = css_insert_row
        for _i in range(CSS_n - _TEMPLATE_CSS_ROWS):
            new_row_data = template_row_css.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=4)
            insert_row_index += 1

    if n_qc:
        insert_row_index = lqc_row + css_extra
        for _i in range(n_qc - 1):
            new_row_data = template_row_lqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=lqc_row)
            insert_row_index += 1

        insert_row_index = mqc_row + css_extra + n_qc - 1
        for _i in range(n_qc - 1):
            new_row_data = template_row_mqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=mqc_row)
            insert_row_index += 1

        insert_row_index = hqc_row + css_extra + 2 * (n_qc - 1)
        for _i in range(n_qc - 1):
            new_row_data = template_row_hqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=hqc_row)
            insert_row_index += 1

    if N_PK_TIME > 1:
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        insert_row_index = pk_block_start
        for _i in range(N_PK_TIME):
            new_row_data = template_row_pk.copy()
            new_row_data[NOTES_COL - 1] = _set_notes_time(new_row_data[NOTES_COL - 1], time_values[_i])
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=pk_row)
            insert_row_index += 1

        PKbatch.delete_rows(pk_block_start + N_PK_TIME)

        for j in range(N_PK_SUB - 1):
            insert_row_index = pk_block_start + N_PK_TIME * (j + 1)
            template_row_pk_ = template_row_pk.copy()
            notes = template_row_pk_[NOTES_COL - 1]
            if notes and isinstance(notes, str):
                template_row_pk_[NOTES_COL - 1] = notes.replace(_subject_label(1), _subject_label(j + 2))
            for _i in range(N_PK_TIME):
                new_row_data = template_row_pk_.copy()
                new_row_data[NOTES_COL - 1] = _set_notes_time(new_row_data[NOTES_COL - 1], time_values[_i])
                PKbatch.insert_rows(insert_row_index)
                for col_idx, value in enumerate(new_row_data, start=1):
                    PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
                copy_format_from_template(PKbatch, insert_row_index, template_row_num=pk_row)
                insert_row_index += 1
    elif N_PK_SUB > 1:
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        template_cell = PKbatch.cell(row=pk_block_start, column=NOTES_COL)
        if template_cell.value:
            template_cell.value = _set_notes_time(template_cell.value, time_values[0])
        for j in range(N_PK_SUB - 1):
            insert_row_index = pk_block_start + (j + 1)
            template_row_pk_ = template_row_pk.copy()
            notes = template_row_pk_[NOTES_COL - 1]
            if notes and isinstance(notes, str):
                template_row_pk_[NOTES_COL - 1] = notes.replace(_subject_label(1), _subject_label(j + 2))
            new_row_data = template_row_pk_.copy()
            new_row_data[NOTES_COL - 1] = _set_notes_time(new_row_data[NOTES_COL - 1], time_values[0])
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=pk_row)
    else:
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        template_cell = PKbatch.cell(row=pk_block_start, column=NOTES_COL)
        if template_cell.value:
            template_cell.value = _set_notes_time(template_cell.value, time_values[0])

    if N_PK_SUB > 1:
        qc_block_start = lqc_row + css_extra
        offset_choices = [N_PK_TIME * n_sub_i for n_sub_i in range(N_PK_SUB + 1)]
        selected_offsets = sorted(random.sample(offset_choices, 3))
        hqc_src = qc_block_start + 2 * n_qc
        mqc_src = qc_block_start + n_qc
        lqc_src = qc_block_start
        qc_sources = [lqc_src, mqc_src, hqc_src]
        for off, src in zip(reversed(selected_offsets), reversed(qc_sources)):
            target = find_pk_block_start(PKbatch) + off
            for _i in range(n_qc):
                PKbatch = insert_move_row(PKbatch, src, target)

    for _ in range(N_TRAILING_LQC):
        insert_row_index = PKbatch.max_row + 1
        PKbatch.insert_rows(insert_row_index)
        for col_idx, value in enumerate(template_row_trailing_lqc, start=1):
            PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
        copy_format_from_template(PKbatch, insert_row_index, template_row_num=lqc_row)

    for row in range(2, PKbatch.max_row + 1):
        PKbatch.cell(row=row, column=1, value=row - 1)

    for row in range(1, PKbatch.max_row + 1):
        PKbatch.row_dimensions[row].height = 16

    template_file.save(_out)


if __name__ == "__main__":
    main()
