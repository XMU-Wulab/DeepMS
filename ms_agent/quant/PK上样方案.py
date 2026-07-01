"""
药代 PKBatch 工作表填充（**仅由 python 子进程执行**，勿 import 本文件）。

环境变量（仅药代，**不**读取 ``MS_AGENT_METHODOLOGY_*``）：
- **执行开关**：``MS_AGENT_PK_RUN`` 为 1/true/yes/on 时执行；否则进程以 0 退出。
- **输入**：``MS_AGENT_PK_INPUT_XLSX``（药代参数表，如 PK分析输入模板）。
- **输出**：``MS_AGENT_PK_OUTPUT_XLSX``（**首张表**为 PKBatch；调用方须先将 ``PK分析输出Btach模板.xlsx`` 复制到该路径）。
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
from ms_agent.quant.pk_input_template import PK_SCHEME_COL_SYMBOL_ZH, PK_SCHEME_COL_VALUE_ZH, read_pk_scheme_param_input
from ms_agent.utils.i18n import normalize_lang, sample_type_label, t

_lang = normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE"))

TYPE_UNKNOWN_SAMPLE_ZH = "未知样品"


def _matches_sample_type(cell_value, type_zh: str) -> bool:
    if cell_value == type_zh:
        return True
    en = sample_type_label("en", type_zh)
    return en != type_zh and cell_value == en


def _subject_label(n: int) -> str:
    return t(_lang, f"受试者{n}", f"Subject {n}")

# 结尾质控 LQC 行数（与 PKBatch 模板一致，固定 2 行）
N_TRAILING_LQC = 2


# 函数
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
    """当前首张「未知样品」行号（QC 打散后仍指向受试者1 第一个时间点）。"""
    for row_idx in range(2, worksheet.max_row + 1):
        if _matches_sample_type(worksheet.cell(row=row_idx, column=2).value, TYPE_UNKNOWN_SAMPLE_ZH):
            return row_idx
    raise ValueError(
        t(_lang, "PKBatch 中未找到未知样品行", "PKBatch missing unknown-sample rows")
    )


def find_pk_template_rows(worksheet):
    """定位 PKBatch 模板锚点行（校正标样后空白溶剂 → 前段 LQC/MQC/HQC/未知样品）。

    若「未知样品」占位行之后还有连续 LQC 行，视为 **结尾质控**（固定 ``N_TRAILING_LQC=2`` 行）；生成时会暂删并在表末追加。
    """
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


def main() -> None:
    # 是否执行药代 PK 填充（仅 MS_AGENT_PK_RUN）
    _pk_on = {"1", "true", "yes", "on"}
    _PK_FILL = os.environ.get("MS_AGENT_PK_RUN", "").strip().lower() in _pk_on
    if not _PK_FILL:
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

    input_file = read_pk_scheme_param_input(_input_xlsx)

    if input_file[PK_SCHEME_COL_SYMBOL_ZH].isnull().any():
        raise ValueError(t(_lang, "参数符号列存在缺失值", "Parameter symbol column has missing values"))

    if not pd.api.types.is_numeric_dtype(input_file[PK_SCHEME_COL_VALUE_ZH]):
        raise ValueError(
            t(_lang, "示例值 (μg/mL或h)列存在非数值值", "Example value (μg/mL or h) column has non-numeric values")
        )

    CSS_rows = input_file[input_file[PK_SCHEME_COL_SYMBOL_ZH].str.contains("CSS", na=False)]
    CSS_n = int(CSS_rows.shape[0])
    CSS_values = CSS_rows[PK_SCHEME_COL_VALUE_ZH].tolist()
    CSS_values = sorted(CSS_values)

    LLOQ = min(CSS_values)
    if LLOQ <= 0:
        raise ValueError(t(_lang, f"CSS中LLOQ值必须为正数, 当前值: {LLOQ}", f"LLOQ in CSS must be positive; got {LLOQ}"))

    ULOQ = max(CSS_values)
    if ULOQ <= LLOQ:
        raise ValueError(
            t(_lang, f"CSS中ULOQ值必须大于LLOQ, 当前值: {ULOQ}", f"ULOQ in CSS must exceed LLOQ; got {ULOQ}")
        )

    LQC = float(input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "LQC", PK_SCHEME_COL_VALUE_ZH].iloc[0])
    if LQC <= LLOQ or LQC >= ULOQ or LQC > 3*LLOQ:
        raise ValueError(
            t(
                _lang,
                f"LQC值必须大于LLOQ，小于三倍LLOQ和ULOQ, 当前值: {LQC}",
                f"LQC must be > LLOQ and < min(3×LLOQ, ULOQ); got {LQC}",
            )
        )

    MQC = float(input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "MQC", PK_SCHEME_COL_VALUE_ZH].iloc[0])
    if MQC < 0.3 * ULOQ or MQC > 0.5 * ULOQ:
        raise ValueError(
            t(
                _lang,
                f"MQC值必须为校准曲线范围的30-50%, 当前值: {MQC}",
                f"MQC must be 30–50% of calibration range; got {MQC}",
            )
        )

    HQC = float(input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "HQC", PK_SCHEME_COL_VALUE_ZH].iloc[0])
    if HQC < 0.75 * ULOQ or HQC >= ULOQ:
        raise ValueError(
            t(
                _lang,
                f"HQC值必须大于ULOQ的75%，小于ULOQ, 当前值: {HQC}",
                f"HQC must be ≥75% of ULOQ and < ULOQ; got {HQC}",
            )
        )

    _sub_ns = input_file.loc[input_file[PK_SCHEME_COL_SYMBOL_ZH] == "N_SUB", PK_SCHEME_COL_VALUE_ZH]
    N_PK_SUB = int(float(_sub_ns.iloc[0])) if not _sub_ns.empty else 0
    if N_PK_SUB < 1:
        raise ValueError(
            t(_lang, f"N_PK_SUB 至少为 1, 当前值: {N_PK_SUB}", f"N_PK_SUB must be at least 1; got {N_PK_SUB}")
        )

    time_rows = input_file[input_file[PK_SCHEME_COL_SYMBOL_ZH].str.contains("T", na=False)]
    N_PK_TIME = int(time_rows.shape[0])
    time_values = time_rows[PK_SCHEME_COL_VALUE_ZH].tolist()
    time_values = sorted(time_values)

    template_file = load_workbook(_out)
    PKbatch = template_file.worksheets[0]

    # PKBatch 设置框架（锚点行动态读取，兼容校正标样后新增空白溶剂行 + 末尾结尾 LQC）
    css_insert_row, lqc_row, mqc_row, hqc_row, pk_row, trailing_lqc_rows = find_pk_template_rows(PKbatch)
    template_row_css = [cell.value for cell in PKbatch[4]]
    template_row_lqc = [cell.value for cell in PKbatch[lqc_row]]
    template_row_mqc = [cell.value for cell in PKbatch[mqc_row]]
    template_row_hqc = [cell.value for cell in PKbatch[hqc_row]]
    template_row_pk = [cell.value for cell in PKbatch[pk_row]]
    _trailing_src = trailing_lqc_rows[0] if trailing_lqc_rows else lqc_row
    template_row_trailing_lqc = [cell.value for cell in PKbatch[_trailing_src]]

    # 结尾 LQC 不参与 PK 扩行/QC 打散；暂删模板中的结尾行，全部逻辑完成后再追加 N_TRAILING_LQC 行
    _rows_to_drop = (
        trailing_lqc_rows[:N_TRAILING_LQC]
        if trailing_lqc_rows
        else [pk_row + N_TRAILING_LQC, pk_row + N_TRAILING_LQC - 1]
    )
    for row_idx in reversed(_rows_to_drop):
        PKbatch.delete_rows(row_idx)

    css_extra = max(0, CSS_n - 6)
    # 双空白 + 零浓度 + 空白溶剂 + 校正标样 + 受试者样品 + 结尾 LQC（2 行）
    n_qc = math.ceil((CSS_n + N_PK_SUB * N_PK_TIME + N_TRAILING_LQC - 37) / 57)
    n_qc = 2 if n_qc < 2 else n_qc

    if CSS_n > 6:
        insert_row_index = css_insert_row
        for i in range(CSS_n - 6):
            new_row_data = template_row_css.copy()
            if new_row_data[2] and "CSS1" in str(new_row_data[2]):
                new_row_data[2] = str(new_row_data[2]).replace("CSS1", f"CSS{i + 7}")
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1

    if n_qc:
        insert_row_index = lqc_row + css_extra
        for _i in range(n_qc - 1):
            new_row_data = template_row_lqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1
    
        insert_row_index = mqc_row + css_extra + n_qc - 1
        for _i in range(n_qc - 1):
            new_row_data = template_row_mqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1
    
        insert_row_index = hqc_row + css_extra + 2 * (n_qc - 1)
        for _i in range(n_qc - 1):
            new_row_data = template_row_hqc.copy()
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1

    if N_PK_TIME > 1:
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        insert_row_index = pk_block_start
        for _i in range(N_PK_TIME):
            new_row_data = template_row_pk.copy()
            new_row_data[3] = new_row_data[3].replace("x", str(time_values[_i]))
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1

        # 插入 N_PK_TIME 行后，原模板占位行位于 pk_block_start + N_PK_TIME（勿删首行，否则会丢掉 T=0）
        PKbatch.delete_rows(pk_block_start + N_PK_TIME)

        for j in range(N_PK_SUB - 1):
            insert_row_index = pk_block_start + N_PK_TIME * (j + 1)
            template_row_pk_ = template_row_pk.copy()
            if template_row_pk_[3] and isinstance(template_row_pk_[3], str):
                template_row_pk_[3] = template_row_pk_[3].replace(_subject_label(1), _subject_label(j + 2))
            for _i in range(N_PK_TIME):
                new_row_data = template_row_pk_.copy()
                new_row_data[3] = new_row_data[3].replace("x", str(time_values[_i]))
                PKbatch.insert_rows(insert_row_index)
                for col_idx, value in enumerate(new_row_data, start=1):
                    PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
                copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
                insert_row_index += 1
    elif N_PK_SUB > 1:
        # 单时间点：模板行即受试者1；其余受试者整段插入其后
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        template_cell = PKbatch.cell(row=pk_block_start, column=4)
        if template_cell.value and isinstance(template_cell.value, str):
            template_cell.value = template_cell.value.replace("x", str(time_values[0]))
        for j in range(N_PK_SUB - 1):
            insert_row_index = pk_block_start + (j + 1)
            template_row_pk_ = template_row_pk.copy()
            if template_row_pk_[3] and isinstance(template_row_pk_[3], str):
                template_row_pk_[3] = template_row_pk_[3].replace(_subject_label(1), _subject_label(j + 2))
            new_row_data = template_row_pk_.copy()
            new_row_data[3] = new_row_data[3].replace("x", str(time_values[0]))
            PKbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                PKbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(PKbatch, insert_row_index, template_row_num=2)
    else:
        pk_block_start = pk_row + css_extra + 3 * (n_qc - 1)
        template_cell = PKbatch.cell(row=pk_block_start, column=4)
        if template_cell.value and isinstance(template_cell.value, str):
            template_cell.value = template_cell.value.replace("x", str(time_values[0]))

    if N_PK_SUB > 1:
        qc_block_start = lqc_row + css_extra
        # 相对受试者1 起点的样品内偏移（0=受试者1 首针，N_PK_TIME=受试者2 首针，…）
        offset_choices = [N_PK_TIME * n_sub_i for n_sub_i in range(N_PK_SUB + 1)]
        selected_offsets = sorted(random.sample(offset_choices, 3))

        hqc_src = qc_block_start + 2 * n_qc
        mqc_src = qc_block_start + n_qc
        lqc_src = qc_block_start
        qc_sources = [lqc_src, mqc_src, hqc_src]

        # 偏移量从大到小插入；每档 QC 前重新定位 PK 起点，避免绝对行号漂移后插进受试者块内部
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

    ## 参数字典映射
    param_replacements = {
        "ULOQ": float(ULOQ),
        "LQC": float(LQC),
        "MQC": float(MQC),
        "HQC": float(HQC),
        **{
            k: float(v)
            for k, v in zip(CSS_rows[PK_SCHEME_COL_SYMBOL_ZH], CSS_rows[PK_SCHEME_COL_VALUE_ZH])
            if str(k).strip().upper() != "LLOQ"
        },
    }

    for row in range(1, PKbatch.max_row + 1):
        cell = PKbatch.cell(row=row, column=3)
        if cell.value is None:
            continue
        if cell.value in param_replacements:
            cell.value = param_replacements[cell.value]
            continue
        if isinstance(cell.value, str):
            for param, value in param_replacements.items():
                if param in cell.value:
                    cell.value = cell.value.replace(param, str(value))

    ## 修改 index 列
    nrow = PKbatch.max_row
    for row in range(2, nrow + 1):
        PKbatch.cell(row=row, column=1, value=row - 1)

    # 修改行高
    for row in range(1, PKbatch.max_row + 1):
        PKbatch.row_dimensions[row].height = 16

    template_file.save(_out)


if __name__ == "__main__":
    main()
