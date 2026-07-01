import os
import warnings
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from copy import copy

from ms_agent.methodology.scheme_locale import (
    INPUT_COL_PARAM,
    INPUT_COL_VALUE,
    concentration_unit_from_param_df,
    injection_reproducibility_delete_keyword,
    methodology_scheme_concentration_header,
    read_methodology_param_input,
    replace_source_index_in_text,
    resolve_methodology_param_value_col,
    resolve_output_language,
    TYPE_BLANK_SOLVENT,
    TYPE_CAL_STANDARD,
)
from ms_agent.methodology.methodology_plan_input_template import (
    methodology_plan_input_template_filename,
)
from ms_agent.utils.i18n import injection_scheme_output_basename, sample_type_label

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
        source_data.append({
            'value': cell.value,
            'font': copy(cell.font) if cell.has_style else None,
            'border': copy(cell.border) if cell.has_style else None,
            'fill': copy(cell.fill) if cell.has_style else None,
            'number_format': cell.number_format,
            'alignment': copy(cell.alignment) if cell.has_style else None
        })
    
    if target_row > source_row:
        worksheet.insert_rows(target_row)
        for col, data in enumerate(source_data, start=1):
            cell = worksheet.cell(row=target_row, column=col)
            cell.value = data['value']
            if data['font']:
                cell.font = data['font']
                cell.border = data['border']
                cell.fill = data['fill']
                cell.number_format = data['number_format']
                cell.alignment = data['alignment']
        
        worksheet.delete_rows(source_row, 1)
    else:
        worksheet.insert_rows(target_row)
        
        for col, data in enumerate(source_data, start=1):
            cell = worksheet.cell(row=target_row, column=col)
            cell.value = data['value']
            if data['font']:
                cell.font = data['font']
                cell.border = data['border']
                cell.fill = data['fill']
                cell.number_format = data['number_format']
                cell.alignment = data['alignment']
        
        worksheet.delete_rows(source_row + 1, 1)
    
    return worksheet


def delete_rows_containing(worksheet, keyword):
    """删除工作表中任意单元格包含 keyword 的整行。"""
    rows_to_delete = []
    for row_idx in range(1, worksheet.max_row + 1):
        for cell in worksheet[row_idx]:
            if cell.value is not None and keyword in str(cell.value):
                rows_to_delete.append(row_idx)
                break
    for row_idx in sorted(rows_to_delete, reverse=True):
        worksheet.delete_rows(row_idx, 1)


def main() -> None:
    # 读取 input：默认当前工作目录下文件名；Agent 通过 MS_AGENT_METHODOLOGY_INPUT_XLSX 传入绝对路径
    _lang = resolve_output_language()
    _input_xlsx = (
        os.environ.get("MS_AGENT_METHODOLOGY_INPUT_XLSX", "").strip()
        or methodology_plan_input_template_filename(_lang)
    )
    input_file = read_methodology_param_input(_input_xlsx)
    VAL_COL = resolve_methodology_param_value_col(input_file)
    PARAM_COL = INPUT_COL_PARAM
    CONC_UNIT = concentration_unit_from_param_df(input_file, value_col=VAL_COL)
    conc_header = methodology_scheme_concentration_header(CONC_UNIT, _lang)
    os.environ["MS_AGENT_METHODOLOGY_CONCENTRATION_UNIT"] = CONC_UNIT

    # 参数判断，确保参数合理正确
    if input_file[PARAM_COL].isnull().any():
        raise ValueError(f"参数符号列存在缺失值")

    _conc_symbols = {"LLOQ", "ULOQ", "LQC", "MQC", "HQC", "DQC", "DIL", "ISC"}
    _conc_rows = input_file[
        input_file[PARAM_COL].isin(_conc_symbols)
        | input_file[PARAM_COL].astype(str).str.startswith("CSS", na=False)
    ]
    if not pd.api.types.is_numeric_dtype(_conc_rows[VAL_COL]):
        raise ValueError(f"{VAL_COL}列在浓度/QC 参数行存在非数值值")

    LLOQ = input_file.loc[input_file[PARAM_COL] == 'LLOQ', VAL_COL].values[0]
    if LLOQ <= 0:
        raise ValueError(f"LLOQ值必须为正数, 当前值: {LLOQ}")

    ULOQ = input_file.loc[input_file[PARAM_COL] == 'ULOQ', VAL_COL].values[0]
    if ULOQ <= LLOQ:
        raise ValueError(f"ULOQ值必须大于LLOQ, 当前值: {ULOQ}")

    LQC = input_file.loc[input_file[PARAM_COL] == 'LQC', VAL_COL].values[0]
    if LQC <= LLOQ or LQC >= ULOQ or LQC > 3*LLOQ:
        raise ValueError(f"LQC值必须大于LLOQ，小于三倍LLOQ和ULOQ, 当前值: {LQC}")

    MQC = input_file.loc[input_file[PARAM_COL] == 'MQC', VAL_COL].values[0]
    if MQC < 0.3 * ULOQ or MQC > 0.5 * ULOQ:
        raise ValueError(f"MQC值必须为校准曲线范围的30-50%, 当前值: {MQC}")

    HQC = input_file.loc[input_file[PARAM_COL] == 'HQC', VAL_COL].values[0]
    if HQC < 0.75 * ULOQ or HQC >= ULOQ:
        raise ValueError(f"HQC值必须大于ULOQ的75%，小于ULOQ, 当前值: {HQC}")

    CSS_rows = input_file[input_file[PARAM_COL].str.contains('CSS')]
    CSS_n = CSS_rows.shape[0]
    CSS_values = CSS_rows[VAL_COL].tolist()
    CSS_values = sorted(CSS_values)

    if CSS_n < 6:
        raise ValueError(f"矫正标样至少6个浓度, 当前值: {CSS_n}")

    if min(CSS_values) != LLOQ or max(CSS_values) != ULOQ:
        raise ValueError(f"矫正标样应该包含LLQO和ULOQ")

    DQC = input_file.loc[input_file[PARAM_COL] == 'DQC', VAL_COL].values[0]
    if DQC <= ULOQ:
        raise ValueError(f"DQC值必须大于ULOQ, 当前值: {DQC}")

    DIL = input_file.loc[input_file[PARAM_COL] == 'DIL', VAL_COL].values[0]
    if DIL < 1:
        raise ValueError(f"稀释因子必须大于1, 当前值: {DIL}")

    DC = DQC/DIL

    N_D = input_file.loc[input_file[PARAM_COL] == 'N_D', VAL_COL].values[0]
    N_D = int(N_D)
    if N_D < 5:
        raise ValueError(f"稀释样品个数至少为5, 当前值: {N_D}")

    N_SEL = input_file.loc[input_file[PARAM_COL] == 'N_SEL', VAL_COL].values[0]
    N_SEL = int(N_SEL)
    if N_SEL < 1:
        raise ValueError(f"选择性基质来源数至少为1, 当前值: {N_SEL}")

    if N_SEL < 6:
        warnings.warn(f"warning: 选择性基质来源数{N_SEL}小于推荐值6。在不同来源的基质难以获得的情况下，可以使用更少来源的基质。", 
                      category=UserWarning)

    N_ME = input_file.loc[input_file[PARAM_COL] == 'N_ME', VAL_COL].values[0]
    N_ME = int(N_ME)
    if N_ME < 1:
        raise ValueError(f"基质效应来源数至少为1, 当前值: {N_ME}")

    if N_ME < 6:
        warnings.warn(f"warning: 基质效应来源数{N_ME}小于推荐值6。如果基质难以获得，可以允许使用更少来源/批次的基质。", 
                      category=UserWarning)

    N_MESR = input_file.loc[input_file[PARAM_COL] == 'N_MESR', VAL_COL].values[0]
    N_MESR = int(N_MESR)
    if N_MESR < 3:
        raise ValueError(f"基质效应样品重复数至少为3, 当前值: {N_MESR}")

    N_IntraAP = input_file.loc[input_file[PARAM_COL] == 'N_IntraAP', VAL_COL].values[0]
    N_IntraAP = int(N_IntraAP)
    if N_IntraAP < 5:
        raise ValueError(f"批内准确度和精密度样品数至少为5, 当前值: {N_IntraAP}")

    N_InterAP = input_file.loc[input_file[PARAM_COL] == 'N_InterAP', VAL_COL].values[0]
    N_InterAP = int(N_InterAP)
    if N_InterAP < 3:
        raise ValueError(f"批间准确度和精密度样品数至少为3, 当前值: {N_InterAP}")

    ISC = input_file.loc[input_file[PARAM_COL] == 'ISC', VAL_COL].values[0]
    if ISC <= 0:
        raise ValueError(f"内标浓度必须为正数, 当前值: {ISC}")

    # 批输出模板：Agent 经 MS_AGENT_METHODOLOGY_OUTPUT_TEMPLATE_XLSX 传入；手工跑默认当前方法学新版模板
    _pkg_methodology_tpl = Path(__file__).resolve().parent / "方法学分析输出Btach模板.xlsx"
    _output_tpl = os.environ.get("MS_AGENT_METHODOLOGY_OUTPUT_TEMPLATE_XLSX", "").strip()
    if not _output_tpl:
        _output_tpl = (
            str(_pkg_methodology_tpl)
            if _pkg_methodology_tpl.is_file()
            else "方法学分析输出Btach模板.xlsx"
        )
    template_file = load_workbook(_output_tpl)
    Batch1 = template_file.worksheets[1]
    Batch2 = template_file.worksheets[2]
    Batch3 = template_file.worksheets[3]

    # Batch1设置框架
    ## 获取模板文本
    def find_batch1_carryover_row(sheet):
        cal_label = sample_type_label(_lang, TYPE_CAL_STANDARD)
        blank_label = sample_type_label(_lang, TYPE_BLANK_SOLVENT)
        last_css_row = None
        for row_idx in range(2, sheet.max_row + 1):
            sample_type = sheet.cell(row=row_idx, column=2).value
            if sample_type == cal_label:
                last_css_row = row_idx
        
        if last_css_row is None:
            raise ValueError(f"Batch1模板中未找到{cal_label}行")
        
        for row_idx in range(last_css_row + 1, sheet.max_row + 1):
            sample_type = sheet.cell(row=row_idx, column=2).value
            if sample_type == blank_label:
                return row_idx
        
        raise ValueError(f"Batch1模板中未找到{cal_label}后面的{blank_label}行")


    batch1_carryover_row = find_batch1_carryover_row(Batch1)
    template_row_SEL_blank = [cell.value for cell in Batch1[17]]
    template_row_SEL_zero = [cell.value for cell in Batch1[18]]
    template_row_CSS = [cell.value for cell in Batch1[4]]
    template_row_InterAP_LLOQ = [cell.value for cell in Batch1[19]]
    template_row_InterAP_LQC = [cell.value for cell in Batch1[22]]
    template_row_InterAP_MQC = [cell.value for cell in Batch1[25]]
    template_row_InterAP_HQC = [cell.value for cell in Batch1[28]]
    template_row_DQC = [cell.value for cell in Batch1[11]]

    ## N_SEL
    if N_SEL > 1:
        insert_row_index = 18
        
        for i in range(N_SEL - 1):
            new_row_data = template_row_SEL_blank.copy()
            new_row_data[1] = replace_source_index_in_text(new_row_data[1], i + 2, _lang)
            
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=17)
            insert_row_index += 1

        insert_row_index = 18 + (N_SEL - 1) + 1
        for i in range(N_SEL - 1):
            new_row_data = template_row_SEL_zero.copy()
            new_row_data[1] = replace_source_index_in_text(new_row_data[1], i + 2, _lang)

            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)

            copy_format_from_template(Batch1, insert_row_index, template_row_num=18)
            insert_row_index += 1

    ## CSS_n
    if CSS_n > 6:
        insert_row_index = batch1_carryover_row
        
        for i in range(CSS_n - 6):
            new_row_data = template_row_CSS.copy()
            if new_row_data[2] and 'CSS1' in str(new_row_data[2]):
                new_row_data[2] = str(new_row_data[2]).replace('CSS1', f'CSS{i + 7}')
            
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=4)
            insert_row_index += 1

    ## N_D
    if N_D > 5:
        insert_row_index = 16 + (CSS_n - 6)
        dqc_template_row_num = 11 + (CSS_n - 6)
        
        for i in range(N_D - 5):
            new_row_data = template_row_DQC.copy()
            
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=dqc_template_row_num)
            insert_row_index += 1

    ## N_InterAP
    if N_InterAP > 3:
        insert_row_index = 22 + (CSS_n - 6) + (N_D - 5) + (N_SEL - 1) * 2
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_LLOQ.copy()
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 25 + (CSS_n - 6) + (N_D - 5) + (N_SEL - 1) * 2 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_LQC.copy()
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 28 + (CSS_n - 6) + (N_D - 5) + (N_SEL - 1) * 2 + N_InterAP - 3 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_MQC.copy()
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 31 + (CSS_n - 6) + (N_D - 5) + (N_SEL - 1) * 2 + N_InterAP - 3 + N_InterAP - 3 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_HQC.copy()
            Batch1.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch1.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch1, insert_row_index, template_row_num=2)
            insert_row_index += 1   

    ## 参数字典映射
    param_replacements = {
        "LLOQ": float(LLOQ),
        "ULOQ": float(ULOQ),
        "LQC": float(LQC),
        "MQC": float(MQC),
        "HQC": float(HQC),
        "DQC": DQC if DQC != int(DQC) else int(DQC),
        "DIL": DIL if DIL != int(DIL) else int(DIL),
        "DC": DC if DC != int(DC) else int(DC),
        **{k: float(v) for k, v in zip(CSS_rows[PARAM_COL], CSS_rows[VAL_COL])}
    }

    ## 进行映射
    for row in range(1, Batch1.max_row + 1):
        cell = Batch1.cell(row=row, column=3)
        
        if cell.value is None:
            continue
        
        if cell.value in param_replacements:
            cell.value = param_replacements[cell.value]
            continue
        
        if isinstance(cell.value, str):
            for param, value in param_replacements.items():
                if param in cell.value:
                    cell.value = cell.value.replace(param, str(value))

    param_replacements = {
        "DIL": DIL if DIL != int(DIL) else int(DIL)
    }

    for row in range(1, Batch1.max_row + 1):
        cell = Batch1.cell(row=row, column=4)
        
        if cell.value is None:
            continue
        
        if cell.value in param_replacements:
            cell.value = param_replacements[cell.value]
            continue
        
        if isinstance(cell.value, str):
            for param, value in param_replacements.items():
                if param in cell.value:
                    cell.value = cell.value.replace(param, str(value))

    ## 修改index列
    nrow = Batch1.max_row
    for row in range(2, nrow + 1):
        Batch1.cell(row=row, column=1, value=row - 1)

    # Batch2设置框架
    ## 获取模板文本（保留模板中的 基质来源1（LQC/HQC） / Matrix source 1 (LQC/HQC)，不再改写为基质后添加）
    template_row_CSS = [cell.value for cell in Batch2[4]]
    template_ME_LQC = [cell.value for cell in Batch2[11]]
    template_ME_HQC = [cell.value for cell in Batch2[14]]
    template_row_IntraAP_LLOQ = [cell.value for cell in Batch2[18]]
    template_row_IntraAP_LQC = [cell.value for cell in Batch2[23]]
    template_row_IntraAP_MQC = [cell.value for cell in Batch2[28]]
    template_row_IntraAP_HQC = [cell.value for cell in Batch2[33]]

    ## CSS_n
    if CSS_n > 6:
        insert_row_index = 10
        
        for i in range(CSS_n - 6):
            new_row_data = template_row_CSS.copy()
            if new_row_data[2] and 'CSS1' in str(new_row_data[2]):
                new_row_data[2] = str(new_row_data[2]).replace('CSS1', f'CSS{i + 7}')
            
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1

    ## N_MESR
    if N_MESR > 3:
        insert_row_index = 14 + (CSS_n - 6)
        
        for i in range(N_MESR - 3):
            new_row_data = template_ME_LQC.copy()
            
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 17 + (CSS_n - 6) + (N_MESR - 3)
        
        for i in range(N_MESR - 3):
            new_row_data = template_ME_HQC.copy()
            
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1    

    ## N_ME
    if N_ME > 1:
        start_row = 11 + (CSS_n - 6)
        insert_row_index = start_row + N_MESR * 2
        
        for j in range(N_ME - 1):
            for i in range(N_MESR * 2):
                source_row = start_row + i
                new_row_data = [cell.value for cell in Batch2[source_row]]
                for col_idx, value in enumerate(new_row_data):
                    new_row_data[col_idx] = replace_source_index_in_text(value, j + 2, _lang)
                
                Batch2.insert_rows(insert_row_index)
                for col_idx, value in enumerate(new_row_data, start=1):
                    Batch2.cell(row=insert_row_index, column=col_idx, value=value)
                
                copy_format_from_template(Batch2, insert_row_index, template_row_num=source_row)
                insert_row_index += 1

    # N_IntraAP
    if N_IntraAP > 5:
        matrix_effect_extra_rows = (N_MESR * 2) * (N_ME - 1) + (N_MESR - 3) * 2
        insert_row_index = 23 + (CSS_n - 6) + matrix_effect_extra_rows
        
        for i in range(N_IntraAP - 5):
            new_row_data = template_row_IntraAP_LLOQ.copy()
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 28 + (CSS_n - 6) + matrix_effect_extra_rows + N_IntraAP - 5
        
        for i in range(N_IntraAP - 5):
            new_row_data = template_row_IntraAP_LQC.copy()
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1   

        insert_row_index = 33 + (CSS_n - 6) + matrix_effect_extra_rows + N_IntraAP - 5 + N_IntraAP - 5
        
        for i in range(N_IntraAP - 5):
            new_row_data = template_row_IntraAP_MQC.copy()
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 38 + (CSS_n - 6) + matrix_effect_extra_rows + N_IntraAP - 5 + N_IntraAP - 5 + N_IntraAP - 5
        
        for i in range(N_IntraAP - 5):
            new_row_data = template_row_IntraAP_HQC.copy()
            Batch2.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch2.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch2, insert_row_index, template_row_num=2)
            insert_row_index += 1   

    ## 参数字典映射
    param_replacements = {
        "LLOQ": float(LLOQ),
        "ULOQ": float(ULOQ),
        "LQC": float(LQC),
        "MQC": float(MQC),
        "HQC": float(HQC),
        **{k: float(v) for k, v in zip(CSS_rows[PARAM_COL], CSS_rows[VAL_COL])}
    }

    ## 进行映射
    for row in range(1, Batch2.max_row + 1):
        cell = Batch2.cell(row=row, column=3)
        
        if cell.value is None:
            continue
        
        if cell.value in param_replacements:
            cell.value = param_replacements[cell.value]
            continue
        
        if isinstance(cell.value, str):
            for param, value in param_replacements.items():
                if param in cell.value:
                    cell.value = cell.value.replace(param, str(value))

    ## 修改index列
    nrow = Batch2.max_row
    for row in range(2, nrow + 1):
        Batch2.cell(row=row, column=1, value=row - 1)

    # Batch3设置框架
    ## 获取模板文本
    template_row_CSS = [cell.value for cell in Batch3[4]]
    template_row_InterAP_LLOQ = [cell.value for cell in Batch3[11]]
    template_row_InterAP_LQC = [cell.value for cell in Batch3[14]]
    template_row_InterAP_MQC = [cell.value for cell in Batch3[17]]
    template_row_InterAP_HQC = [cell.value for cell in Batch3[20]]

    ## CSS_n
    if CSS_n > 6:
        insert_row_index = 10
        
        for i in range(CSS_n - 6):
            new_row_data = template_row_CSS.copy()
            if new_row_data[2] and 'CSS1' in str(new_row_data[2]):
                new_row_data[2] = str(new_row_data[2]).replace('CSS1', f'CSS{i + 7}')
            
            Batch3.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch3.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch3, insert_row_index, template_row_num=2)
            insert_row_index += 1

    ## N_InterAP
    if N_InterAP > 3:
        insert_row_index = 13 + CSS_n - 6
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_LLOQ.copy()
            Batch3.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch3.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch3, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 16 + CSS_n - 6 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_LQC.copy()
            Batch3.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch3.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch3, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 19 + CSS_n - 6 + N_InterAP - 3 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_MQC.copy()
            Batch3.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch3.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch3, insert_row_index, template_row_num=2)
            insert_row_index += 1
        
        insert_row_index = 22 + CSS_n - 6 + N_InterAP - 3 + N_InterAP - 3 + N_InterAP - 3
        
        for i in range(N_InterAP - 3):
            new_row_data = template_row_InterAP_HQC.copy()
            Batch3.insert_rows(insert_row_index)
            for col_idx, value in enumerate(new_row_data, start=1):
                Batch3.cell(row=insert_row_index, column=col_idx, value=value)
            
            copy_format_from_template(Batch3, insert_row_index, template_row_num=2)
            insert_row_index += 1   

    ## 参数字典映射
    param_replacements = {
        "LLOQ": float(LLOQ),
        "ULOQ": float(ULOQ),
        "LQC": float(LQC),
        "MQC": float(MQC),
        "HQC": float(HQC),
        **{k: float(v) for k, v in zip(CSS_rows[PARAM_COL], CSS_rows[VAL_COL])}
    }

    ## 进行映射
    for row in range(1, Batch3.max_row + 1):
        cell = Batch3.cell(row=row, column=3)
        
        if cell.value is None:
            continue
        
        if cell.value in param_replacements:
            cell.value = param_replacements[cell.value]
            continue
        
        if isinstance(cell.value, str):
            for param, value in param_replacements.items():
                if param in cell.value:
                    cell.value = cell.value.replace(param, str(value))

    delete_rows_containing(Batch3, injection_reproducibility_delete_keyword(_lang))

    ## 修改index列
    nrow = Batch3.max_row
    for row in range(2, nrow + 1):
        Batch3.cell(row=row, column=1, value=row - 1)

    # 修改行高
    for ws in [Batch1, Batch2, Batch3]:
        ws.cell(row=1, column=3, value=conc_header)
        for row in range(1, ws.max_row + 1):
            ws.row_dimensions[row].height = 16

    _default_out = injection_scheme_output_basename(resolve_output_language())
    _out = os.environ.get("MS_AGENT_METHODOLOGY_OUTPUT_XLSX", _default_out).strip() or _default_out
    template_file.save(_out)


if __name__ == "__main__":
    main()
