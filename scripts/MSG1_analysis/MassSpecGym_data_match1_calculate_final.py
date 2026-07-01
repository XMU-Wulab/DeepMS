import ast
import re
from pathlib import Path

import numpy as np
import pandas as pd
from rdkit import Chem
from rdkit.Chem.MolStandardize import rdMolStandardize
from sklearn.metrics import classification_report, confusion_matrix

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LIBRARY_POS = PROJECT_ROOT / "database" / "library-POS.tsv"


def get_core_inchikey(smiles):
    """
    极速判断分子同一性的方法。
    提取 InChIKey 的第一段（骨架+互变异构统一，忽略手性、电荷和同位素）。
    """
    if pd.isna(smiles) or not isinstance(smiles, str):
        return None
    
    try:
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            return None
        
        # 可选：仍然建议保留去除盐分这一步，这步很快
        mol = rdMolStandardize.FragmentParent(mol) 
        # 直接生成 InChIKey (内部会自动处理互变异构和规范化)
        inchikey = Chem.MolToInchiKey(mol)
        if inchikey:
            # 只返回第一段 (拓扑结构与互变异构层)
            # 例如 "BSYMMAVOUXGVIP-UHFFFAOYSA-N" -> "BSYMMAVOUXGVIP"
            return inchikey.split('-')[0]
        return None
        
    except Exception:
        return None


def extract_names(s):
    if pd.isna(s):
        return []
    
    # 只用分号分隔
    parts = s.split(';')
    names = []
    
    for p in parts:
        p = p.strip()
        if not p:
            continue
            
        # 只移除尾部括号内的纯度/浓度信息
        # 例如: "methylbenzene (99%)" → "methylbenzene"
        # 但保留 "(E)-" 这样的前缀构型标记
        cleaned = re.sub(r'\s*\([^()]*\)$', '', p)
        
        # 基本化学名称验证
        if re.search(r'[a-zA-Z]', cleaned) and len(cleaned) > 1:
            names.append(cleaned)
    
    return names

def extract_similarity_scores(row):
    if pd.isna(row['Other_Library_compair']):
        return {}
    
    scores = {}
    parts = row['Other_Library_compair'].split(';')
    
    for i, part in enumerate(parts, start=2):  # top2对应i=2, top3对应i=3...
        part = part.strip()
        if '(' in part and ')' in part:
            # 提取最后一个括号内的内容作为得分
            last_open = part.rfind('(')
            last_close = part.rfind(')')
            if last_open < last_close:  # 确保括号配对
                score_str = part[last_open+1:last_close]
                try:
                    score = float(score_str)
                    scores[i] = score
                except:
                    scores[i] = None
            else:
                scores[i] = None
        else:
            scores[i] = None
    
    return scores

def name_to_smiles(name):
    candidate_smiles = library[library['Compound'] == name]['Smile'].dropna()
    if len(candidate_smiles) > 0:
        return candidate_smiles.iloc[0]
    return None

def get_canonical_from_name(name):
    if name is None:
        return None
    
    if name in smiles_cache:
        return smiles_cache[name]
    
    smi = name_to_smiles(name)
    if smi is None:
        smiles_cache[name] = None
        return None
    
    can = get_core_inchikey(smi)
    smiles_cache[name] = can
    return can

def calculate_metrics(data):
    results = {}
    
    # 1. Top1 指标
    col = 'same_mol_top1'
    if col in data.columns:
        tp = (data[col] == True).sum()
        fp = (data[col] == False).sum()
        total = len(data)
        
        results['recall_top1'] = tp / total if total > 0 else 0
        results['fdr_top1'] = fp / (tp + fp) if (tp + fp) > 0 else 0
    
    # 2. 累积指标（top1-2, top1-3, top1-4, top1-5）
    for i in range(2, 6):
        cols = [f'same_mol_top{j}' for j in range(1, i+1) if f'same_mol_top{j}' in data.columns]
        if not cols:
            continue
        
        tp_count = 0
        fp_count = 0
        fn_count = 0
        
        for idx, row in data.iterrows():
            has_correct = any(row[col] == True for col in cols if col in data.columns and not pd.isna(row[col]))
            has_prediction = any(not pd.isna(row[col]) for col in cols if col in data.columns)
            
            if has_correct:
                tp_count += 1
            elif has_prediction:
                fp_count += 1
            else:
                fn_count += 1
        
        total_samples = len(data)
        
        results[f'cumulative_recall_top{i}'] = tp_count / total_samples if total_samples > 0 else 0
        results[f'cumulative_fdr_top{i}'] = fp_count / (tp_count + fp_count) if (tp_count + fp_count) > 0 else 0
    
    # 3. 总体统计
    results['total_samples'] = len(data)
    return results


def parse_candidates(row: pd.Series, top_n: int = 5):
    """
    解析候选化合物，返回 {compound_name: score} 字典。
    Other_Library_compair 中每项用 rfind('(') 定位最后一对括号，括号内为分数（支持名称中含多个括号）。
    """
    result = {}
    
    name1 = row.get("Identity")
    score1 = row.get("MS2_similarity_score")
    if pd.notna(name1) and pd.notna(score1):
        try:
            result[str(name1).strip()] = float(score1)
        except (TypeError, ValueError):
            pass
    
    other = row.get("Other_Library_compair")
    if pd.notna(other):
        pairs = str(other).split(";")
        for p in pairs:
            p = p.strip()
            if not p:
                continue
            last_paren = p.rfind('(')
            if last_paren == -1:
                continue
            name_part = p[:last_paren].strip()
            score_part = p[last_paren + 1:].strip(')').strip()
            try:
                score = float(score_part)
                if name_part and name_part not in result:
                    result[name_part] = score
                if len(result) >= top_n:
                    break
            except (TypeError, ValueError):
                continue
    
    return result


def extract_top5_annotations(df_method, method_name):
    """为每个方法的结果文件提取 Top1-5 注释（分列）。"""
    result_df = df_method[['identifier']].copy()
    top1_names, top2_names, top3_names, top4_names, top5_names = [], [], [], [], []
    top1_scores, top2_scores, top3_scores, top4_scores, top5_scores = [], [], [], [], []
    
    for idx, row in df_method.iterrows():
        candidates = parse_candidates(row, top_n=5)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:5]
        names = [name for name, score in sorted_candidates]
        scores = [score for name, score in sorted_candidates]
        while len(names) < 5:
            names.append('')
            scores.append(np.nan)
        top1_names.append(names[0])
        top2_names.append(names[1])
        top3_names.append(names[2])
        top4_names.append(names[3])
        top5_names.append(names[4])
        top1_scores.append(scores[0])
        top2_scores.append(scores[1])
        top3_scores.append(scores[2])
        top4_scores.append(scores[3])
        top5_scores.append(scores[4])
    
    result_df[f'{method_name}_Top1_name'] = top1_names
    result_df[f'{method_name}_Top2_name'] = top2_names
    result_df[f'{method_name}_Top3_name'] = top3_names
    result_df[f'{method_name}_Top4_name'] = top4_names
    result_df[f'{method_name}_Top5_name'] = top5_names
    result_df[f'{method_name}_Top1_score'] = top1_scores
    result_df[f'{method_name}_Top2_score'] = top2_scores
    result_df[f'{method_name}_Top3_score'] = top3_scores
    result_df[f'{method_name}_Top4_score'] = top4_scores
    result_df[f'{method_name}_Top5_score'] = top5_scores
    return result_df


def extract_all_annotations_combined(df_method, method_name):
    """提取所有注释并合并成一列（用分隔符连接）。"""
    result_df = df_method[['identifier']].copy()
    annotations_list = []
    for idx, row in df_method.iterrows():
        candidates = parse_candidates(row, top_n=5)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:5]
        formatted = []
        for i, (name, score) in enumerate(sorted_candidates, start=1):
            formatted.append(f"Top{i}: {name} ({score:.4f})")
        if formatted:
            annotations_list.append('; '.join(formatted))
        else:
            annotations_list.append('')
    result_df[f'{method_name}_top5_annotations'] = annotations_list
    return result_df


def extract_correct_annotation_names_simple(df_failed, df_method, top_n=5):
    """为每条失败的样本提取指定方法中正确的注释名称（仅化合物名称）。"""
    
    def get_correct_names_for_sample(identifier):
        method_row = df_method[df_method['identifier'] == identifier]
        if len(method_row) == 0:
            return []
        method_row = method_row.iloc[0]
        correct_cols = [f'same_mol_top{i}' for i in range(1, top_n + 1)]
        existing_correct_cols = [col for col in correct_cols if col in method_row.index]
        if not existing_correct_cols:
            return []
        correct_positions = []
        for col in existing_correct_cols:
            if pd.notna(method_row[col]) and method_row[col] == True:
                pos = int(re.search(r'top(\d+)', col).group(1))
                correct_positions.append(pos)
        if not correct_positions:
            return []
        candidates = parse_candidates(method_row, top_n=top_n)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:top_n]
        correct_names = []
        for pos in correct_positions:
            if pos <= len(sorted_candidates):
                name, score = sorted_candidates[pos - 1]
                correct_names.append(name)
        return correct_names
    
    return df_failed['identifier'].apply(get_correct_names_for_sample)


_MERGE_FOUR_COLS = [
    'CS_correct_names', 'ACS_correct_names',
    'Spec2Vec_correct_names', 'MS2DeepScore_correct_names',
]
_MERGE_TWO_COLS = ['Spec2Vec_correct_names', 'MS2DeepScore_correct_names']


def merge_correct_names_four_methods(row):
    """合并四列正确名称（CS / ACS / Spec2Vec / MS2DeepScore）。"""
    all_names = []
    for method in _MERGE_FOUR_COLS:
        if method in row.index:
            names = row[method]
            if isinstance(names, list) and len(names) > 0:
                all_names.extend(names)
            elif isinstance(names, str) and names:
                all_names.append(names)
    unique_names = []
    for name in all_names:
        if name not in unique_names:
            unique_names.append(name)
    return ' | '.join(unique_names) if unique_names else ''


def merge_correct_names_two_methods(row):
    """合并两列正确名称（Spec2Vec / MS2DeepScore）。"""
    all_names = []
    for method in _MERGE_TWO_COLS:
        if method in row.index:
            names = row[method]
            if isinstance(names, list) and len(names) > 0:
                all_names.extend(names)
            elif isinstance(names, str) and names:
                all_names.append(names)
    unique_names = []
    for name in all_names:
        if name not in unique_names:
            unique_names.append(name)
    return ' | '.join(unique_names) if unique_names else ''


def check_llm_annotations(row_llm, correct_df, top_prefix='new_top'):
    """
    检查 LLM 的 Top1-5 是否在 correct 的 all_correct_names_only 中。
    top_prefix: 'final_top' -> 列 final_top1..5；'new_top' -> new_top1..5。
    """
    identifier = row_llm['identifier']
    correct_row = correct_df[correct_df['identifier'] == identifier]
    if len(correct_row) == 0:
        return {
            'identifier': identifier,
            'correct_names': '',
            'correct_names_list': [],
            'top1_correct': False,
            'top2_correct': False,
            'top3_correct': False,
            'top4_correct': False,
            'top5_correct': False,
            'any_correct': False,
            'correct_ranks': '',
            'correct_annotations_found': '',
        }
    correct_names_str = correct_row['all_correct_names_only'].iloc[0]
    if pd.isna(correct_names_str) or correct_names_str == '':
        correct_names_list = []
    else:
        if ' | ' in correct_names_str:
            correct_names_list = [name.strip() for name in correct_names_str.split(' | ')]
        elif '|' in correct_names_str:
            correct_names_list = [name.strip() for name in correct_names_str.split('|')]
        else:
            correct_names_list = [str(correct_names_str).strip()]
    #if isinstance(correct_names_str, str) and correct_names_str.startswith('['):
        #try:
        #    correct_names_list = ast.literal_eval(correct_names_str)
        #except Exception:
        #    correct_names_list = []
    
    results = {
        'identifier': identifier,
        'correct_names': correct_names_str,
        'correct_names_list': correct_names_list,
        'top1_correct': False,
        'top2_correct': False,
        'top3_correct': False,
        'top4_correct': False,
        'top5_correct': False,
        'any_correct': False,
        'correct_ranks': [],
        'correct_annotations_found': [],
    }
    for i in range(1, 6):
        top_col = f'{top_prefix}{i}'
        if top_col not in row_llm.index:
            continue
        annotation = row_llm[top_col]
        if not pd.notna(annotation):
            continue
        if isinstance(annotation, str) and not annotation.strip():
            continue
        if annotation in correct_names_list:
            results[f'top{i}_correct'] = True
            results['correct_ranks'].append(i)
            results['correct_annotations_found'].append(f"Top{i}: {annotation}")
        elif str(annotation).strip() in [name.strip() for name in correct_names_list]:
            results[f'top{i}_correct'] = True
            results['correct_ranks'].append(i)
            results['correct_annotations_found'].append(f"Top{i}: {annotation}")
    results['any_correct'] = len(results['correct_ranks']) > 0
    results['correct_ranks'] = ', '.join(map(str, results['correct_ranks']))
    results['correct_annotations_found'] = '; '.join(results['correct_annotations_found'])
    return results


def calculate_recall(df):
    """计算 Recall@1 / @3 / @5（空表安全）。"""
    total_samples = len(df)
    if total_samples == 0:
        return {'recall1': 0.0, 'recall3': 0.0, 'recall5': 0.0}
    recall1 = df['top1_correct'].sum() / total_samples
    recall2 = df[['top1_correct', 'top2_correct']].any(axis=1).sum() / total_samples
    recall3 = df[['top1_correct', 'top2_correct', 'top3_correct']].any(axis=1).sum() / total_samples
    recall4 = df[['top1_correct', 'top2_correct', 'top3_correct', 'top4_correct']].any(axis=1).sum() / total_samples
    recall5 = df[
        ['top1_correct', 'top2_correct', 'top3_correct', 'top4_correct', 'top5_correct']
    ].any(axis=1).sum() / total_samples
    return {'recall1': recall1, 'recall2': recall2, 'recall3': recall3, 'recall4': recall4, 'recall5': recall5}


def get_correct_names_list(row):
    """从行的 all_correct_names_only 解析正确名称列表。"""
    correct_names_str = row['all_correct_names_only']
    if pd.isna(correct_names_str) or correct_names_str == '':
        return []
    if ' | ' in correct_names_str:
        return [name.strip() for name in correct_names_str.split(' | ')]
    if '|' in correct_names_str:
        return [name.strip() for name in correct_names_str.split('|')]
    return [str(correct_names_str).strip()]


def parse_top1_from_combined(combined_str):
    """从 'Top1: XXX (score)' 格式中提取名称（分数为最后一个括号对）。"""
    if pd.isna(combined_str) or combined_str == '':
        return None
    try:
        top1_part = str(combined_str).split(';')[0]
        if ': ' in top1_part:
            after_colon = top1_part.split(': ')[1]
            last_paren_pos = after_colon.rfind('(')
            if last_paren_pos > 0:
                return after_colon[:last_paren_pos].strip()
            return after_colon.split(' (')[0].strip()
    except Exception:
        pass
    return None


def is_correct(name, identifier):
    if pd.isna(name) or name == '':
        return False
    correct_names = correct_dict.get(identifier, [])
    return name in correct_names


def ms2deep_has_correct_in_top5(row):
    identifier = row['identifier']
    correct_names = correct_dict.get(identifier, [])
    if not correct_names:
        return False
    combined_str = row['MS2DeepScore_top5']
    if pd.isna(combined_str):
        return False
    try:
        parts = str(combined_str).split(';')
        for part in parts[:5]:
            if ': ' in part:
                name = part.split(': ')[1].split(' (')[0].strip()
                if name in correct_names:
                    return True
    except Exception:
        pass
    return False


def parse_top5_annotations(combined_str):
    """解析合并的注释字符串，返回 Top1-5 的名称列表（分数为最后一个括号）。"""
    if pd.isna(combined_str):
        return []
    try:
        names = []
        for part in str(combined_str).split(';'):
            if 'Top' in part and ': ' in part:
                after_colon = part.split(': ')[1]
                last_paren_pos = after_colon.rfind('(')
                if last_paren_pos > 0:
                    names.append(after_colon[:last_paren_pos].strip())
                else:
                    names.append(after_colon.split(' (')[0].strip())
        return names
    except Exception:
        return []


def parse_top5_from_consensus(combined_str):
    """从 consensus_top5_annotations 解析 Top1-5 名称。"""
    if pd.isna(combined_str) or combined_str == '':
        return []
    try:
        names = []
        for part in str(combined_str).split(';'):
            part = part.strip()
            if part.startswith('Top') and ': ' in part:
                names.append(part.split(': ')[1].strip())
        return names
    except Exception:
        return []

# ！！！ 原原本本的结果分析
# CS
data = pd.read_csv("qual_table_CS_result.csv")
library = pd.read_csv(LIBRARY_POS, sep="\t")
merged_data = data
# top1是否正确
smiles_cache = {}
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

merged_data.to_csv('result_CS.csv', index = False)

# ACS
data = pd.read_csv("qual_table_ACS_result.csv")
merged_data = data
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

merged_data.to_csv('result_ACS.csv', index = False)

# Spec2Vec
data = pd.read_csv("qual_table_Spec2Vec_result.csv")
merged_data = data
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

merged_data.to_csv('result_Spec2Vec.csv', index = False)

# MS2DeepScore
data = pd.read_csv("qual_table_MS2DeepScore_result.csv")
merged_data = data
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

merged_data.to_csv('result_MS2DeepScore.csv', index = False)

# ！！！ 计算一下四个都没注释成功的分子，然后剔除之后再做统计学分析
df_acs = pd.read_csv("qual_table_ACS_result.csv")
failed_cases = df_acs[['identifier']].copy()

methods_to_check = ['CS', 'ACS', 'Spec2Vec', 'MS2DeepScore']
top5_cols = [f'same_mol_top{i}' for i in range(1, 6)]

for method in methods_to_check:
    # 确定读取的文件名
    file_path = f'result_{method}.csv'
    
    try:
        df_res = pd.read_csv(file_path)
        
        # 提取当前结果表中存在的 top5 列
        existing_cols = [col for col in top5_cols if col in df_res.columns]
        
        if existing_cols and 'identifier' in df_res.columns:
            # 只要 top1-top5 中有一个是 True，就判定为该方法预测正确
            df_res[f'{method}_top5_correct'] = df_res[existing_cols].any(axis=1)
            
            # 合并到总表
            failed_cases = pd.merge(
                failed_cases, 
                df_res[['identifier', f'{method}_top5_correct']], 
                on='identifier', 
                how='left'
            )
    except Exception as e:
        print(f"提取失败案例时无法读取 {file_path}: {e}")

# 定义需要检查的4个方法列名
method_cols = ['CS_top5_correct', 'ACS_top5_correct', 'Spec2Vec_top5_correct', 'MS2DeepScore_top5_correct']

# 提取这4列全部为 False 的行
hard_cases = failed_cases[~failed_cases[method_cols].any(axis=1)]

# 打印看看提取出了多少个
print(f"共有 {len(hard_cases)} 个信号的四个结果都是 False") #2499 
print(hard_cases.head())

# CS
data = pd.read_csv("qual_table_CS_result.csv")
library = pd.read_csv(LIBRARY_POS, sep="\t")
merged_data = data[~data['identifier'].isin(hard_cases['identifier'])]
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
merged_data.to_csv('result_CS.csv', index = False)
df_metrics.to_csv('metrics_summary_CS.csv', index=False)

# ACS
data = pd.read_csv("qual_table_ACS_result.csv")
merged_data = data[~data['identifier'].isin(hard_cases['identifier'])]
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
merged_data.to_csv('result_ACS.csv', index = False)
df_metrics.to_csv('metrics_summary_ACS.csv', index=False)

# Spec2Vec
data = pd.read_csv("qual_table_Spec2Vec_result.csv")
merged_data = data[~data['identifier'].isin(hard_cases['identifier'])]
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
merged_data.to_csv('result_Spec2Vec.csv', index = False)
df_metrics.to_csv('metrics_summary_Spec2Vec.csv', index=False)

# MS2DeepScore
data = pd.read_csv("qual_table_MS2DeepScore_result.csv")
merged_data = data[~data['identifier'].isin(hard_cases['identifier'])]
# top1是否正确
merged_data['smiles_can'] = merged_data['smiles'].apply(get_core_inchikey)
merged_data['Smiles_can_top1'] = merged_data['Smiles'].apply(get_core_inchikey)
merged_data['same_mol_top1'] = merged_data['smiles_can'] == merged_data['Smiles_can_top1']
merged_data['similarity_score_top1'] = merged_data['MS2_similarity_score']
# top2-5是否正确
for i in range(2, 6):
    merged_data[f'top{i}_name'] = None

for idx, row in merged_data.iterrows():
    names = extract_names(row['Other_Library_compair'])
    for i in range(2, 6):
        if len(names) >= i-1:
            merged_data.at[idx, f'top{i}_name'] = names[i-2]

for i in range(2, 6):
    merged_data[f'Smiles_can_top{i}'] = merged_data[f'top{i}_name'].apply(get_canonical_from_name)

for i in range(2, 6):
    merged_data[f'same_mol_top{i}'] = merged_data['smiles_can'] == merged_data[f'Smiles_can_top{i}']

for idx, row in merged_data.iterrows():
    scores = extract_similarity_scores(row)
    for i in range(2, 6):
        if i in scores:
            merged_data.at[idx, f'similarity_score_top{i}'] = scores[i]
        else:
            merged_data.at[idx, f'similarity_score_top{i}'] = None

for i in range(1, 6):
    merged_data[f'correct_score_top{i}'] = np.where(
        merged_data[f'same_mol_top{i}'] == True,
        merged_data[f'similarity_score_top{i}'],
        None
    )

result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
merged_data.to_csv('result_MS2DeepScore.csv', index = False)
df_metrics.to_csv('metrics_summary_MS2DeepScore.csv', index=False)

# 加一段各种AI直接谱图预测的结果分析，先获取标准的文件，然后测试
AI_test_data = merged_data[['identifier', 'MS1mz', 'MS2']]
AI_test_data.to_csv('AI_test_data.csv', index=False)
smile_right = pd.read_csv("result_CS.csv")
smile_right = smile_right[["identifier", "smiles"]]
## 开始得到metrics的信息
data = pd.read_csv("./LLM挑选/AI_test_data_Sonnet4.6_3.tsv", sep="\t", on_bad_lines='skip')
data = data.drop_duplicates(subset='id', keep='first')
data = data.rename(columns={'id': 'identifier'})
merged_data = data[~data['identifier'].isin(hard_cases['identifier'])]
merged_data = smile_right.merge(merged_data, on='identifier', how='left')
merged_data['true_core_inchikey'] = merged_data['smiles'].apply(get_core_inchikey)
for i in range(1, 6):
    col_name = f'smile_top{i}'
    if col_name in merged_data.columns:
        merged_data[f'pred_core_inchikey_top{i}'] = merged_data[col_name].apply(get_core_inchikey)
        merged_data[f'same_mol_top{i}'] = merged_data['true_core_inchikey'] == merged_data[f'pred_core_inchikey_top{i}']

## 计算 metrics
result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
merged_data.to_csv('./LLM挑选/result_Sonnet4.6_3.csv', index=False)
df_metrics.to_csv('./LLM挑选/metrics_summary_Sonnet4.6_3.csv', index=False)

# ========== 主程序 ==========
print("正在提取各方法的Top1-5注释...")

# 读取原始结果文件
cs_df = pd.read_csv("result_CS.csv")
acs_df = pd.read_csv("result_ACS.csv")
spec2vec_df = pd.read_csv("result_Spec2Vec.csv")
ms2deepscore_df = pd.read_csv("result_MS2DeepScore.csv")

# 提取为合并的字符串（每个方法一列，包含所有排名）
print("\n方法2: 提取为合并的字符串...")
cs_combined = extract_all_annotations_combined(cs_df, 'CS')
acs_combined = extract_all_annotations_combined(acs_df, 'ACS')
spec2vec_combined = extract_all_annotations_combined(spec2vec_df, 'Spec2Vec')
ms2deepscore_combined = extract_all_annotations_combined(ms2deepscore_df, 'MS2DeepScore')

# 合并所有方法的注释
all_combined = cs_combined.merge(acs_combined, on='identifier', how='outer')
all_combined = all_combined.merge(spec2vec_combined, on='identifier', how='outer')
all_combined = all_combined.merge(ms2deepscore_combined, on='identifier', how='outer')

ms1mz_dict = {}
ms2_dict = {}

for df in [cs_df, acs_df, spec2vec_df, ms2deepscore_df]:
    if 'MS1mz' in df.columns and 'identifier' in df.columns:
        for idx, row in df.iterrows():
            if row['identifier'] not in ms1mz_dict and pd.notna(row['MS1mz']):
                ms1mz_dict[row['identifier']] = row['MS1mz']
    
    if 'MS2' in df.columns and 'identifier' in df.columns:
        for idx, row in df.iterrows():
            if row['identifier'] not in ms2_dict and pd.notna(row['MS2']):
                ms2_dict[row['identifier']] = row['MS2']

# 添加 MS1mz 和 MS2 列
all_combined['MS1mz'] = all_combined['identifier'].map(ms1mz_dict)
all_combined['MS2'] = all_combined['identifier'].map(ms2_dict)

cols = ['identifier', 'MS1mz', 'MS2'] + [col for col in all_combined.columns if col not in ['identifier', 'MS1mz', 'MS2']]
all_combined = all_combined[cols]

# 保存结果
all_combined.to_csv('all_methods_top5_combined.csv', index=False, encoding='utf-8-sig')

###  为每条失败的样本提取指定方法中正确的注释名称（仅化合物名称）,然后看LLM的注释效果
# ========== 提取每个方法的正确注释名称 =========
all_combined['CS_correct_names'] = extract_correct_annotation_names_simple(
    all_combined, cs_df
)
all_combined['ACS_correct_names'] = extract_correct_annotation_names_simple(
    all_combined, acs_df
)
all_combined['Spec2Vec_correct_names'] = extract_correct_annotation_names_simple(
    all_combined, spec2vec_df
)
all_combined['MS2DeepScore_correct_names'] = extract_correct_annotation_names_simple(
    all_combined, ms2deepscore_df
)

# ========== 检查数据类型并修复 ==========
# 确保所有列都是列表类型
for col in ['CS_correct_names', 'ACS_correct_names', 'Spec2Vec_correct_names', 'MS2DeepScore_correct_names']:
    if col in all_combined.columns:
        # 如果不是列表，转换为列表
        all_combined[col] = all_combined[col].apply(
            lambda x: x if isinstance(x, list) else ([] if pd.isna(x) else [x])
        )

# ========== 合并四列内容 ==========
# 添加合并列
print("合并正确注释...")
all_combined['all_correct_names_only'] = all_combined.apply(merge_correct_names_four_methods, axis=1)

# 保存结果
all_combined.to_csv('result_with_merged_annotations.csv', index=False)


#比较一下四种方法一起给AI的准确率
correct = pd.read_csv("result_with_merged_annotations.csv")
#llm = pd.read_csv("./LLM挑选第二步/all_methods_top5_reranked_Opus4.7_1.tsv", sep = "\t")
llm = pd.read_csv("./LLM挑选第二步/all_methods_top5_reranked_Deepseekpro_3.csv")

# 应用检查函数到所有LLM样本
print("正在检查LLM注释...")
check_results = []
for idx, row in llm.iterrows():
    result = check_llm_annotations(row, correct)
    check_results.append(result)

# 转换为DataFrame
results_df = pd.DataFrame(check_results)

# 合并到原始LLM数据
llm_with_check = llm.copy()
for col in ['top1_correct', 'top2_correct', 'top3_correct', 'top4_correct', 'top5_correct', 
            'any_correct', 'correct_ranks', 'correct_annotations_found', 'correct_names', 'correct_names_list']:
    llm_with_check[col] = results_df[col].values

# 计算recall指标
recall_metrics = calculate_recall(llm_with_check)
recall_metrics = pd.DataFrame([recall_metrics])
recall_metrics.to_csv('./LLM挑选第二步/4+LLM_result_Deepseekpro_3.csv', index=False)


## 任意结果的分析
import pandas as pd

def parse_candidates(row: pd.Series, top_n: int = 5):
    """
    解析候选化合物，返回 {compound_name: score} 字典。
    Other_Library_compair 中每项用 rfind('(') 定位最后一对括号，括号内为分数（支持名称中含多个括号）。
    """
    result = {}
    
    name1 = row.get("Identity")
    score1 = row.get("MS2_similarity_score")
    if pd.notna(name1) and pd.notna(score1):
        try:
            result[str(name1).strip()] = float(score1)
        except (TypeError, ValueError):
            pass
    
    other = row.get("Other_Library_compair")
    if pd.notna(other):
        pairs = str(other).split(";")
        for p in pairs:
            p = p.strip()
            if not p:
                continue
            last_paren = p.rfind('(')
            if last_paren == -1:
                continue
            name_part = p[:last_paren].strip()
            score_part = p[last_paren + 1:].strip(')').strip()
            try:
                score = float(score_part)
                if name_part and name_part not in result:
                    result[name_part] = score
                if len(result) >= top_n:
                    break
            except (TypeError, ValueError):
                continue
    
    return result

def extract_all_annotations_combined(df_method, method_name):
    """提取所有注释并合并成一列（用分隔符连接）。"""
    result_df = df_method.copy()
    annotations_list = []
    for idx, row in df_method.iterrows():
        candidates = parse_candidates(row, top_n=5)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:5]
        formatted = []
        for i, (name, score) in enumerate(sorted_candidates, start=1):
            formatted.append(f"Top{i}: {name} ({score:.4f})")
        if formatted:
            annotations_list.append('; '.join(formatted))
        else:
            annotations_list.append('')
    result_df[f'{method_name}_top5_annotations'] = annotations_list
    return result_df

cs_df = pd.read_csv("qual_table_CS_result.csv")
acs_df = pd.read_csv("qual_table_ACS_result.csv")
spec2vec_df = pd.read_csv("qual_table_Spec2Vec_result.csv")
ms2deepscore_df = pd.read_csv("qual_table_MS2DeepScore_result.csv")

# 提取为合并的字符串（每个方法一列，包含所有排名）
cs_combined = extract_all_annotations_combined(cs_df, 'CS')
acs_combined = extract_all_annotations_combined(acs_df, 'ACS')
spec2vec_combined = extract_all_annotations_combined(spec2vec_df, 'Spec2Vec')
ms2deepscore_combined = extract_all_annotations_combined(ms2deepscore_df, 'MS2DeepScore')

cols_to_drop = ['Identity', 'Identity_Mass', 'Smiles', 
                'MS2_similarity_score', 'Confidence', 'Other_Library_compair']

for df in [cs_combined, acs_combined, spec2vec_combined, ms2deepscore_combined]:
    df.drop(columns=[col for col in cols_to_drop if col in df.columns], 
            inplace=True)

acs_specific = acs_combined[['ACS_top5_annotations']]  # 假设列名类似
spec2vec_specific = spec2vec_combined[['Spec2Vec_top5_annotations']]
ms2deepscore_specific = ms2deepscore_combined[['MS2DeepScore_top5_annotations']]
all_combined = cs_combined.join(acs_specific)
all_combined = all_combined.join(spec2vec_specific)
all_combined = all_combined.join(ms2deepscore_specific)

all_combined.to_csv("4methodall_combinde_result.csv", index=False, encoding='utf-8-sig')

import numpy as np
# 定义要检查的列
cols_to_check = ['CS_top5_annotations', 'ACS_top5_annotations', 
                 'Spec2Vec_top5_annotations', 'MS2DeepScore_top5_annotations']
# 将空字符串替换为 NaN
all_combined[cols_to_check] = all_combined[cols_to_check].replace('', np.nan)
# 删除这些列全部为 NaN 的行
all_combined_cleaned = all_combined.dropna(subset=cols_to_check, how='all')
