"""
ISRBatch 工作表填充（**仅由 python 子进程执行**，勿 import 本文件）。

环境变量（ISR 进样表，**不**读取 ``MS_AGENT_METHODOLOGY_*`` / ``MS_AGENT_PK_*``）：
- **执行开关**：``MS_AGENT_ISR_RUN`` 为 1/true/yes/on 时执行；否则进程以 0 退出。
- **参数输入表**：``MS_AGENT_ISR_INPUT_XLSX``（如 ISR分析输入模板.xlsx）。
- **药时曲线表**：``MS_AGENT_ISR_DATA``（pk_curve_data.csv，须含 time_h、conc_ug_ml、injection_order、subject 等列）。
- **输出**：``MS_AGENT_ISR_OUTPUT_XLSX``（**首张表**为 ISRBatch；调用方须先将 ``ISR分析输出Btach模板.xlsx`` 复制到该路径）。
"""

from __future__ import annotations

import math
import os
import random
import sys
from copy import copy

import pandas as pd
from openpyxl import load_workbook

from ms_agent.quant.isr_input_template import (
    ISR_SCHEME_COL_SYMBOL_ZH,
    ISR_SCHEME_COL_VALUE_ZH,
    read_isr_scheme_param_input,
)
from ms_agent.utils.i18n import normalize_lang, t

_lang = normalize_lang(os.environ.get("MS_AGENT_OUTPUT_LANGUAGE"))


# 函数
def _sample_without_replacement(pool: pd.DataFrame, n: int, used_index: set) -> pd.DataFrame:
    if n <= 0 or pool is None or pool.empty:
        return pool.iloc[0:0].copy() if pool is not None else pd.DataFrame()
    available = pool.drop(index=list(used_index), errors="ignore")
    if available.empty:
        return available.copy()
    take = min(int(n), len(available))
    sampled = available.sample(n=take, random_state=None)
    used_index.update(sampled.index.tolist())
    return sampled


def _finalize_isr_selection(parts: list[pd.DataFrame], target_n: int, pk_data: pd.DataFrame, used_index: set) -> pd.DataFrame:
    selected = [p for p in parts if p is not None and not p.empty]
    current_n = sum(len(p) for p in selected)
    shortfall = max(int(target_n) - current_n, 0)
    if shortfall > 0:
        selected.append(_sample_without_replacement(pk_data, shortfall, used_index))
    if not selected:
        return pk_data.iloc[0:0].copy()
    return pd.concat(selected).sample(frac=1, random_state=None).reset_index(drop=True)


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


def main() -> None:
    # 是否执行 ISR 填充（仅 MS_AGENT_ISR_RUN）
    _isr_on = {"1", "true", "yes", "on"}
    _ISR_FILL = os.environ.get("MS_AGENT_ISR_RUN", "").strip().lower() in _isr_on
    if not _ISR_FILL:
        raise SystemExit(0)

    _input_xlsx = os.environ.get("MS_AGENT_ISR_INPUT_XLSX", "").strip()
    _pk_data = os.environ.get("MS_AGENT_ISR_DATA", "").strip()
    _out = os.environ.get("MS_AGENT_ISR_OUTPUT_XLSX", "").strip()

    if not _input_xlsx:
        from ms_agent.utils.agent_log import emit_agent_err

        emit_agent_err(t(_lang, "需设置 MS_AGENT_ISR_INPUT_XLSX", "MS_AGENT_ISR_INPUT_XLSX must be set"))
        raise SystemExit(2)
    if not _pk_data:
        from ms_agent.utils.agent_log import emit_agent_err

        emit_agent_err(
            t(
                _lang,
                "需设置 MS_AGENT_ISR_DATA（pk_curve_data 等药时曲线 csv）",
                "MS_AGENT_ISR_DATA must be set (pk_curve_data CSV)",
            )
        )
        raise SystemExit(2)
    if not _out:
        from ms_agent.utils.agent_log import emit_agent_err

        emit_agent_err(t(_lang, "需设置 MS_AGENT_ISR_OUTPUT_XLSX", "MS_AGENT_ISR_OUTPUT_XLSX must be set"))
        raise SystemExit(2)

    input_file = read_isr_scheme_param_input(_input_xlsx)

    if input_file[ISR_SCHEME_COL_SYMBOL_ZH].isnull().any():
        raise ValueError(t(_lang, "参数符号列存在缺失值", "Parameter symbol column has missing values"))

    if not pd.api.types.is_numeric_dtype(input_file[ISR_SCHEME_COL_VALUE_ZH]):
        raise ValueError(
            t(_lang, "示例值 (μg/mL)列存在非数值值", "Example value (μg/mL) column has non-numeric values")
        )

    CSS_rows = input_file[input_file[ISR_SCHEME_COL_SYMBOL_ZH].str.contains("CSS", na=False)]
    CSS_n = int(CSS_rows.shape[0])
    CSS_values = CSS_rows[ISR_SCHEME_COL_VALUE_ZH].tolist()
    CSS_values = sorted(CSS_values)

    LLOQ = min(CSS_values)
    if LLOQ <= 0:
        raise ValueError(t(_lang, f"CSS中LLOQ值必须为正数, 当前值: {LLOQ}", f"LLOQ in CSS must be positive; got {LLOQ}"))

    ULOQ = max(CSS_values)
    if ULOQ <= LLOQ:
        raise ValueError(
            t(_lang, f"CSS中ULOQ值必须大于LLOQ, 当前值: {ULOQ}", f"ULOQ in CSS must exceed LLOQ; got {ULOQ}")
        )

    LQC = float(input_file.loc[input_file[ISR_SCHEME_COL_SYMBOL_ZH] == "LQC", ISR_SCHEME_COL_VALUE_ZH].iloc[0])
    if LQC <= LLOQ or LQC >= ULOQ or LQC > 3*LLOQ:
        raise ValueError(
            t(
                _lang,
                f"LQC值必须大于LLOQ，小于三倍LLOQ和ULOQ, 当前值: {LQC}",
                f"LQC must be > LLOQ and < min(3×LLOQ, ULOQ); got {LQC}",
            )
        )

    MQC = float(input_file.loc[input_file[ISR_SCHEME_COL_SYMBOL_ZH] == "MQC", ISR_SCHEME_COL_VALUE_ZH].iloc[0])
    if MQC < 0.3 * ULOQ or MQC > 0.5 * ULOQ:
        raise ValueError(
            t(
                _lang,
                f"MQC值必须为校准曲线范围的30-50%, 当前值: {MQC}",
                f"MQC must be 30–50% of calibration range; got {MQC}",
            )
        )

    HQC = float(input_file.loc[input_file[ISR_SCHEME_COL_SYMBOL_ZH] == "HQC", ISR_SCHEME_COL_VALUE_ZH].iloc[0])
    if HQC < 0.75 * ULOQ or HQC >= ULOQ:
        raise ValueError(
            t(
                _lang,
                f"HQC值必须大于ULOQ的75%，小于ULOQ, 当前值: {HQC}",
                f"HQC must be ≥75% of ULOQ and < ULOQ; got {HQC}",
            )
        )

    Cmax_ratio = float(
        input_file.loc[input_file[ISR_SCHEME_COL_SYMBOL_ZH] == "Cmax_ratio", ISR_SCHEME_COL_VALUE_ZH].iloc[0]
    )
    if Cmax_ratio < 0.5:
        raise ValueError(
            t(_lang, f"Cmax_ratio值必须大于0.5, 当前值: {Cmax_ratio}", f"Cmax_ratio must be > 0.5; got {Cmax_ratio}")
        )

    pk_data = pd.read_csv(_pk_data)
    required_pk_cols = {"time_h", "conc_ug_ml", "injection_order", "subject"}
    missing_pk_cols = sorted(required_pk_cols.difference(pk_data.columns))
    if missing_pk_cols:
        raise ValueError(
            t(
                _lang,
                f"MS_AGENT_ISR_DATA missing required columns: {', '.join(missing_pk_cols)}",
                f"MS_AGENT_ISR_DATA missing required columns: {', '.join(missing_pk_cols)}",
            )
        )
    if pk_data.empty:
        raise ValueError(t(_lang, "MS_AGENT_ISR_DATA is empty", "MS_AGENT_ISR_DATA is empty"))

    pk_data = pk_data.copy()
    pk_data["time_h"] = pd.to_numeric(pk_data["time_h"], errors="coerce")
    pk_data["conc_ug_ml"] = pd.to_numeric(pk_data["conc_ug_ml"], errors="coerce")
    pk_data = pk_data.dropna(subset=["time_h", "conc_ug_ml"])
    if pk_data.empty:
        raise ValueError(t(_lang, "MS_AGENT_ISR_DATA has no valid time_h/conc_ug_ml values", "MS_AGENT_ISR_DATA has no valid time_h/conc_ug_ml values"))

    mean_concentration = pk_data.groupby("time_h", as_index=False)["conc_ug_ml"].mean().sort_values("time_h").reset_index(drop=True)
    tmax_pos = int(mean_concentration["conc_ug_ml"].idxmax())
    tmax = float(mean_concentration.loc[tmax_pos, "time_h"])
    if tmax_pos > 0:
        tmax_min = float(mean_concentration.loc[tmax_pos - 1, "time_h"])
    else:
        tmax_min = 0.0
    if tmax_pos + 1 < len(mean_concentration):
        tmax_max = float(mean_concentration.loc[tmax_pos + 1, "time_h"])
    else:
        tmax_max = tmax * 1.2 if tmax > 0 else tmax
    tmax_max = tmax_max if tmax_max > tmax else (tmax * 1.2 if tmax > 0 else tmax)
    tmax_max = min(tmax_max, 2 * tmax) if tmax > 0 else tmax_max

    pk_data_tmax = pk_data[(pk_data["time_h"] >= tmax_min) & (pk_data["time_h"] <= tmax_max)]
    pk_data_CL = pk_data[(pk_data["time_h"] >= 2 * tmax)] if tmax > 0 else pk_data.iloc[0:0]

    n_pk_sample = len(pk_data)
    used_index: set = set()
    if n_pk_sample <= 1000:
        ISR_sample_num = math.ceil(n_pk_sample * 0.1)
        ISR_Cmax_num = math.ceil(ISR_sample_num * Cmax_ratio)
        ISR_CL_num = ISR_sample_num - ISR_Cmax_num
        ISR_selected = _finalize_isr_selection(
            [
                _sample_without_replacement(pk_data_tmax, ISR_Cmax_num, used_index),
                _sample_without_replacement(pk_data_CL, ISR_CL_num, used_index),
            ],
            ISR_sample_num,
            pk_data,
            used_index,
        )
    else:
        ISR_sample_num = 100 + math.ceil(n_pk_sample * 0.05)
        ISR_Cmax_num = math.ceil(ISR_sample_num * Cmax_ratio)
        ISR_CL_num = ISR_sample_num - ISR_Cmax_num
        ISR_Cmax_num1 = math.ceil(100 * Cmax_ratio)
        ISR_CL_num1 = 100 - ISR_Cmax_num1
        ISR_Cmax_num2 = ISR_Cmax_num - ISR_Cmax_num1
        ISR_CL_num2 = ISR_CL_num - ISR_CL_num1
        first_1000_idx = set(pk_data.iloc[:1000].index.tolist())
        pk_data_tmax1 = pk_data_tmax.loc[pk_data_tmax.index.isin(first_1000_idx)]
        pk_data_tmax2 = pk_data_tmax.loc[~pk_data_tmax.index.isin(first_1000_idx)]
        pk_data_CL1 = pk_data_CL.loc[pk_data_CL.index.isin(first_1000_idx)]
        pk_data_CL2 = pk_data_CL.loc[~pk_data_CL.index.isin(first_1000_idx)]
        ISR_selected = _finalize_isr_selection(
            [
                _sample_without_replacement(pk_data_tmax1, ISR_Cmax_num1, used_index),
                _sample_without_replacement(pk_data_CL1, ISR_CL_num1, used_index),
                _sample_without_replacement(pk_data_tmax2, ISR_Cmax_num2, used_index),
                _sample_without_replacement(pk_data_CL2, ISR_CL_num2, used_index),
            ],
            ISR_sample_num,
            pk_data,
            used_index,
        )
    ISR_sample_num = int(len(ISR_selected))

    template_file = load_workbook(_out)
    ISRbatch = template_file.worksheets[0]

    # ISRbatch 设置框架
    template_row_css = [cell.value for cell in ISRbatch[4]]
    template_row_lqc = [cell.value for cell in ISRbatch[10]]
    template_row_mqc = [cell.value for cell in ISRbatch[11]]
    template_row_hqc = [cell.value for cell in ISRbatch[12]]
    template_row_ISR = [cell.value for cell in ISRbatch[13]]

    n_qc = math.ceil((2 + CSS_n + ISR_sample_num) / 57) 
    n_qc = 2 if n_qc < 2 else n_qc

    if CSS_n > 6:
        insert_row_index = 10
        for i in range(CSS_n - 6):
            new_row_data = template_row_css.copy()
            if new_row_data[2] and "CSS1" in str(new_row_data[2]):
                new_row_data[2] = str(new_row_data[2]).replace("CSS1", f"CSS{i + 7}")
            ISRbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                ISRbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(ISRbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1

    if n_qc:
        insert_row_index = 11 + CSS_n - 6
        for _i in range(n_qc - 1):
            new_row_data = template_row_lqc.copy()
            ISRbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                ISRbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(ISRbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1
    
        insert_row_index = 12 + CSS_n - 6 + n_qc - 1
        for _i in range(n_qc - 1):
            new_row_data = template_row_mqc.copy()
            ISRbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                ISRbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(ISRbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1
    
        insert_row_index = 13 + CSS_n - 6 + n_qc - 1 + n_qc - 1
        for _i in range(n_qc - 1):
            new_row_data = template_row_hqc.copy()
            ISRbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                ISRbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(ISRbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1

    if ISR_sample_num:
        insert_row_index = 14 + CSS_n - 6 + n_qc - 1 + n_qc - 1 + n_qc - 1
        for _i in range(ISR_sample_num):
            new_row_data = template_row_ISR.copy()
            new_row_data[3] = new_row_data[3].replace('X', str(ISR_selected.iloc[_i]['injection_order']))
            new_row_data[3] = new_row_data[3].replace('Y', str(ISR_selected.iloc[_i]['subject']))
            new_row_data[3] = new_row_data[3].replace('Z', str(ISR_selected.iloc[_i]['time_h']))
            new_row_data[3] = new_row_data[3].replace('Conc', f"{ISR_selected.iloc[_i]['conc_ug_ml']:.2f}")        
            ISRbatch.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                ISRbatch.cell(row=insert_row_index, column=col_idx, value=value)
            copy_format_from_template(ISRbatch, insert_row_index, template_row_num=2)
            insert_row_index += 1
    
        ISRbatch.delete_rows(13 + CSS_n - 6 + n_qc - 1 + n_qc - 1 + n_qc - 1)

    if ISR_sample_num:
        insert_place_begin = 4 + CSS_n
        insert_place_end = 3 + CSS_n + 3 * n_qc + ISR_sample_num
        rows_data = []
        for row in range(insert_place_begin, insert_place_end + 1):
            row_values = [ISRbatch.cell(row, col).value for col in range(1, ISRbatch.max_column + 1)]
            rows_data.append(row_values)
    
        random.shuffle(rows_data)
        for i, row_values in enumerate(rows_data):
            row_num = insert_place_begin + i
            for col, value in enumerate(row_values, start=1):
                ISRbatch.cell(row_num, col, value)
    

    ## 参数字典映射
    param_replacements = {
        "LQC": float(LQC),
        "MQC": float(MQC),
        "HQC": float(HQC),
        **{
            k: float(v)
            for k, v in zip(CSS_rows[ISR_SCHEME_COL_SYMBOL_ZH], CSS_rows[ISR_SCHEME_COL_VALUE_ZH])
            if str(k).strip().upper() != "LLOQ"
        },
    }

    for row in range(1, ISRbatch.max_row + 1):
        cell = ISRbatch.cell(row=row, column=3)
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
    nrow = ISRbatch.max_row
    for row in range(2, nrow + 1):
        ISRbatch.cell(row=row, column=1, value=row - 1)

    # 修改行高
    for row in range(1, ISRbatch.max_row + 1):
        ISRbatch.row_dimensions[row].height = 16

    template_file.save(_out)


if __name__ == "__main__":
    main()
