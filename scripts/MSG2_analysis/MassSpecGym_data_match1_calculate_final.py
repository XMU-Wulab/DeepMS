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
    recall3 = df[['top1_correct', 'top2_correct', 'top3_correct']].any(axis=1).sum() / total_samples
    recall5 = df[
        ['top1_correct', 'top2_correct', 'top3_correct', 'top4_correct', 'top5_correct']
    ].any(axis=1).sum() / total_samples
    return {'recall1': recall1, 'recall3': recall3, 'recall5': recall5}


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
data = pd.read_csv("../qual_table_CS_result.csv")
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

merged_data.to_csv('../result_CS.csv', index = False)

# ACS
data = pd.read_csv("../qual_table_ACS_result.csv")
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

merged_data.to_csv('../result_ACS.csv', index = False)

# Spec2Vec
data = pd.read_csv("../qual_table_Spec2Vec_result.csv")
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

merged_data.to_csv('../result_Spec2Vec.csv', index = False)

# MS2DeepScore
data = pd.read_csv("../qual_table_MS2DeepScore_result.csv")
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

merged_data.to_csv('../result_MS2DeepScore.csv', index = False)

# CS
merged_data = pd.read_csv("../result_CS.csv")
result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
df_metrics.to_csv('../metrics_summary_CS.csv', index=False)

# ACS
merged_data = pd.read_csv("../result_ACS.csv")
result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
df_metrics.to_csv('../metrics_summary_ACS.csv', index=False)

# Spec2Vec
merged_data = pd.read_csv("../result_Spec2Vec.csv")
result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
df_metrics.to_csv('../metrics_summary_Spec2Vec.csv', index=False)

# MS2DeepScore
merged_data = pd.read_csv("../result_MS2DeepScore.csv")
result = calculate_metrics(merged_data)
scalar_metrics = {k: v for k, v in result.items() if not isinstance(v, (list, dict, np.ndarray))}
df_metrics = pd.DataFrame([scalar_metrics])
df_metrics.to_csv('../metrics_summary_MS2DeepScore.csv', index=False)


# ========== 主程序 ==========
print("正在提取各方法的Top1-5注释...")

# 读取原始结果文件
cs_df = pd.read_csv("../result_CS.csv")
acs_df = pd.read_csv("../result_ACS.csv")
spec2vec_df = pd.read_csv("../result_Spec2Vec.csv")
ms2deepscore_df = pd.read_csv("../result_MS2DeepScore.csv")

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
all_combined.to_csv('../all_methods_top5_combined.csv', index=False, encoding='utf-8-sig')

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
all_combined.to_csv('../result_with_merged_annotations.csv', index=False)



import pandas as pd
import glob

# 获取所有文件（按文件名排序）
files = sorted(glob.glob("4methodall_combinde_result_*_reranked.csv"))

# 读取并拼接（忽略原文件标题）
df_list = []
for file in files:
    df = pd.read_csv(file, header=0)  # 保留标题行用于对齐列名
    df_list.append(df)

# 纵向拼接
combined_df = pd.concat(df_list, ignore_index=True)

# 检查结果
print(f"总行数: {len(combined_df)}")
print(combined_df.head())
combined_df.to_csv("../all_methods_top5_reranked.csv", index=False)

#比较一下四种方法一起给AI的准确率
correct = pd.read_csv("../result_with_merged_annotations.csv")
llm = pd.read_csv("../all_methods_top5_reranked.csv")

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

llm_with_check.to_csv('../LLM_result.csv', index = False)
# 计算recall指标
recall_metrics = calculate_recall(llm_with_check)
recall_metrics = pd.DataFrame([recall_metrics])
recall_metrics.to_csv('../4+LLM_result.csv', index=False)



# 读取各个方法的指标结果
methods = ['CS', 'ACS', 'Spec2Vec', 'MS2DeepScore']
metrics_data = {}

for method in methods:
    df = pd.read_csv(f'../metrics_summary_{method}.csv')
    metrics_data[method] = df.iloc[0]

# 读取LLM的Recall指标
llm_recall = pd.read_csv('../4+LLM_result.csv')
llm_recall_dict = {}
for idx, row in llm_recall.iterrows():
    metric = row['Metric']
    value = row['Value']
    llm_recall_dict[metric] = value

# 整理数据
plot_data = []
for method in methods:
    plot_data.append({
        'Method': method,
        'Top1_Recall': metrics_data[method]['recall_top1'],
        'Top1_FDR': metrics_data[method]['fdr_top1'],
        'Cumulative_Top3_Recall': metrics_data[method]['cumulative_recall_top3'],
        'Cumulative_Top3_FDR': metrics_data[method]['cumulative_fdr_top3'],
        'Cumulative_Top5_Recall': metrics_data[method]['cumulative_recall_top5'],
        'Cumulative_Top5_FDR': metrics_data[method]['cumulative_fdr_top5']
    })

# 添加LLM的数据
plot_data.append({
    'Method': 'LLM',
    'Top1_Recall': llm_recall_dict.get('Recall@1', 0),
    'Top1_FDR': 1 - llm_recall_dict.get('Recall@1', 0),  # FDR = 1 - Recall (简化)
    'Cumulative_Top3_Recall': llm_recall_dict.get('Recall@3', 0),
    'Cumulative_Top3_FDR': 1 - llm_recall_dict.get('Recall@3', 0),
    'Cumulative_Top5_Recall': llm_recall_dict.get('Recall@5', 0),
    'Cumulative_Top5_FDR': 1 - llm_recall_dict.get('Recall@5', 0)
})

df_plot = pd.DataFrame(plot_data)


# 创建对比表格并保存
comparison_table = df_plot[['Method', 'Top1_Recall', 'Cumulative_Top3_Recall', 'Cumulative_Top5_Recall']].copy()
comparison_table.columns = ['Method', 'Recall@1', 'Recall@3', 'Recall@5']
comparison_table.to_csv('methods_recall_comparison.csv', index=False, encoding='utf-8-sig')
print("对比表格已保存到 'methods_recall_comparison.csv'")

# 计算LLM相对于最佳传统方法的提升
best_cs_recall1 = max(df_plot[df_plot['Method'] != 'LLM']['Top1_Recall'])
best_cs_recall3 = max(df_plot[df_plot['Method'] != 'LLM']['Cumulative_Top3_Recall'])
best_cs_recall5 = max(df_plot[df_plot['Method'] != 'LLM']['Cumulative_Top5_Recall'])

llm_recall1 = df_plot[df_plot['Method'] == 'LLM']['Top1_Recall'].values[0]
llm_recall3 = df_plot[df_plot['Method'] == 'LLM']['Cumulative_Top3_Recall'].values[0]
llm_recall5 = df_plot[df_plot['Method'] == 'LLM']['Cumulative_Top5_Recall'].values[0]





## 按类别进行划分的统计
import ast
import re
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns

# ==========================================
# 1. 载入所有数据
# ==========================================
df_acs = pd.read_csv('result_ACS.csv')
df_cs = pd.read_csv('result_CS.csv')
df_ms2 = pd.read_csv('result_MS2DeepScore.csv')
df_spec = pd.read_csv('result_Spec2Vec.csv')
llm = pd.read_csv('all_methods_top5_combined_reranked.csv')
llm = pd.read_csv('all_methods_top5_reranked.csv')

# ==========================================
# 2. 从传统算法构建 Ground Truth (正确分子字典)
# ==========================================
def parse_candidates(row: pd.Series, top_n: int = 5):
    result = {}
    name1 = row.get("Identity")
    score1 = row.get("MS2_similarity_score")
    if pd.notna(name1) and pd.notna(score1):
        try: result[str(name1).strip()] = float(score1)
        except: pass
    
    other = row.get("Other_Library_compair")
    if pd.notna(other):
        pairs = str(other).split(";")
        for p in pairs:
            p = p.strip()
            if not p: continue
            last_paren = p.rfind('(')
            if last_paren == -1: continue
            name_part = p[:last_paren].strip()
            try:
                score = float(p[last_paren + 1:].strip(')').strip())
                if name_part and name_part not in result:
                    result[name_part] = score
                if len(result) >= top_n: break
            except: continue
    return result

def extract_correct_annotation_names(df_method, top_n=5):
    def get_correct_names(identifier):
        method_row = df_method[df_method['identifier'] == identifier]
        if len(method_row) == 0: return []
        method_row = method_row.iloc[0]
        
        correct_cols = [f'same_mol_top{i}' for i in range(1, top_n + 1)]
        existing_cols = [col for col in correct_cols if col in method_row.index]
        correct_positions = [
            int(re.search(r'top(\d+)', col).group(1)) 
            for col in existing_cols if str(method_row[col]).lower() == 'true'
        ]
        
        if not correct_positions: return []
        
        candidates = parse_candidates(method_row, top_n=top_n)
        sorted_candidates = sorted(candidates.items(), key=lambda x: x[1], reverse=True)[:top_n]
        return [sorted_candidates[pos - 1][0] for pos in correct_positions if pos <= len(sorted_candidates)]
    return df_acs['identifier'].apply(get_correct_names)

# 生成 Correct 字典
correct = pd.DataFrame({'identifier': df_acs['identifier'].unique()})
for name, df in zip(['CS', 'ACS', 'Spec2Vec', 'MS2DeepScore'], [df_cs, df_acs, df_spec, df_ms2]):
    correct[f'{name}_correct_names'] = extract_correct_annotation_names(df)

def merge_correct_names(row):
    all_names = []
    for col in [c for c in row.index if c.endswith('_correct_names')]:
        if isinstance(row[col], list): all_names.extend(row[col])
    return ' | '.join(list(dict.fromkeys(all_names)))

correct['all_correct_names_only'] = correct.apply(merge_correct_names, axis=1)

# ==========================================
# 3. 评估 LLM 并计算 Recall@1, 3, 5
# ==========================================
def check_llm_annotations(row_llm, correct_df, top_prefix='new_top'):
    identifier = row_llm['identifier']
    correct_row = correct_df[correct_df['identifier'] == identifier]
    if len(correct_row) == 0:
        return {'identifier': identifier}
    
    correct_names_str = correct_row['all_correct_names_only'].iloc[0]
    correct_names_list = [n.strip() for n in correct_names_str.split('|')] if '|' in correct_names_str else [str(correct_names_str).strip()]
            
    results = {'identifier': identifier}
    for i in range(1, 6):
        results[f'top{i}_correct'] = False
        top_col = f'{top_prefix}{i}'
        if top_col in row_llm.index and pd.notna(row_llm[top_col]):
            if str(row_llm[top_col]).strip() in correct_names_list:
                results[f'top{i}_correct'] = True
    return results

check_results = [check_llm_annotations(row, correct) for idx, row in llm.iterrows()]
llm_eval = pd.merge(llm, pd.DataFrame(check_results), on='identifier')
class_map = df_acs.set_index('identifier')['classyfire_superclass'].fillna('Unknown').to_dict()
llm_eval['classyfire_superclass'] = llm_eval['identifier'].map(class_map)

# 判断 Top1, Top3, Top5 是否命中
llm_eval['top1_match'] = llm_eval['top1_correct']
llm_eval['top2_match'] = llm_eval[[f'top{i}_correct' for i in range(1,3)]].any(axis=1)
llm_eval['top3_match'] = llm_eval[[f'top{i}_correct' for i in range(1,4)]].any(axis=1)
llm_eval['top4_match'] = llm_eval[[f'top{i}_correct' for i in range(1,5)]].any(axis=1)
llm_eval['top5_match'] = llm_eval[[f'top{i}_correct' for i in range(1,6)]].any(axis=1)

# ==========================================
# 4. 统计合并：将其转化为长列表用于绘制子图
# ==========================================
all_recall_data = []

# (a) 处理 LLM 数据
llm_agg = llm_eval.groupby('classyfire_superclass')[['top1_match', 'top3_match', 'top5_match']].mean().reset_index()
llm_melted = llm_agg.melt(id_vars='classyfire_superclass', value_vars=['top1_match', 'top3_match', 'top5_match'], 
                          var_name='Recall_Type', value_name='Recall_Value')
llm_melted['Method'] = 'LLM'
all_recall_data.append(llm_melted)

# (b) 处理其它 4 个方法数据
files = {'ACS': df_acs, 'CS': df_cs, 'MS2DeepScore': df_ms2, 'Spec2Vec': df_spec}
for method, df in files.items():
    df['classyfire_superclass'] = df['classyfire_superclass'].fillna('Unknown')
    for col in [f'same_mol_top{i}' for i in range(1, 6) if f'same_mol_top{i}' in df.columns]:
        df[col] = df[col].astype(str).str.lower() == 'true'
        
    df['top1_match'] = df.get('same_mol_top1', False)
    df['top3_match'] = df[[f'same_mol_top{i}' for i in range(1, 4) if f'same_mol_top{i}' in df.columns]].any(axis=1)
    df['top5_match'] = df[[f'same_mol_top{i}' for i in range(1, 6) if f'same_mol_top{i}' in df.columns]].any(axis=1)
    
    agg = df.groupby('classyfire_superclass')[['top1_match', 'top3_match', 'top5_match']].mean().reset_index()
    melted = agg.melt(id_vars='classyfire_superclass', value_vars=['top1_match', 'top3_match', 'top5_match'], 
                      var_name='Recall_Type', value_name='Recall_Value')
    melted['Method'] = method
    all_recall_data.append(melted)

# (c) 合并并改名
combined_recall = pd.concat(all_recall_data, ignore_index=True)
combined_recall['Recall_Type'] = combined_recall['Recall_Type'].map({
    'top1_match': 'Recall@1', 'top3_match': 'Recall@3', 'top5_match': 'Recall@5'
})

# ==========================================
# 5. 绘图：4*3 排列的多子图
# ==========================================
# 获取除 Unknown 外的子类并按字母排序（最多提取前 12 个）
categories = sorted([c for c in combined_recall['classyfire_superclass'].unique() if c != 'Unknown'])
if len(categories) > 12: 
    categories = categories[:12]

sns.set_theme(style="whitegrid")
fig, axes = plt.subplots(4, 3, figsize=(18, 20))
axes = axes.flatten()

# 遍历每个类别绘制单独的柱状图
for i, cat in enumerate(categories):
    ax = axes[i]
    data_cat = combined_recall[combined_recall['classyfire_superclass'] == cat]
    
    sns.barplot(
        data=data_cat, 
        x='Recall_Type', 
        y='Recall_Value', 
        hue='Method', 
        ax=ax, 
        palette='tab10'
    )
    
    ax.set_title(cat, fontsize=14, fontweight='bold', pad=10)
    ax.set_ylim(0, 1.05)
    ax.set_xlabel('')
    ax.set_ylabel('Recall', fontsize=12)
    
    # 仅在第一个子图中保留图例以保持整体图表简洁
    if i == 0:
        ax.legend(title='Method', loc='upper left', bbox_to_anchor=(0.02, 0.98))
    else:
        if ax.get_legend() is not None:
            ax.get_legend().remove()

# 隐藏可能多余的空画板
for j in range(len(categories), len(axes)):
    fig.delaxes(axes[j])

plt.tight_layout()
plt.savefig('recall_subplots_4x3.png', dpi=300)
print("可视化完成！结果已保存为 recall_subplots_4x3.png")


# ==========================================
# 5. 绘图：4*3 排列的多子图 (带数据标签)
# ==========================================
categories = sorted([c for c in combined_recall['classyfire_superclass'].unique() if c != 'Unknown'])
if len(categories) > 12: 
    categories = categories[:12]

sns.set_theme(style="whitegrid")
fig, axes = plt.subplots(4, 3, figsize=(18, 20))
axes = axes.flatten()

# 遍历每个类别绘制单独的柱状图
for i, cat in enumerate(categories):
    ax = axes[i]
    data_cat = combined_recall[combined_recall['classyfire_superclass'] == cat]
    
    sns.barplot(
        data=data_cat, 
        x='Recall_Type', 
        y='Recall_Value', 
        hue='Method', 
        ax=ax, 
        palette='tab10'
    )
    
    ax.set_title(cat, fontsize=14, fontweight='bold', pad=10)
    # 增加顶部空间，以免遮挡文字
    ax.set_ylim(0, 1.15) 
    ax.set_xlabel('')
    ax.set_ylabel('Recall', fontsize=12)
    
    # 核心新增代码：为每个柱子添加数值标签
    for container in ax.containers:
        ax.bar_label(container, fmt='%.2f', padding=3, fontsize=9)
    
    # 仅在第一个子图中保留图例以保持整体图表简洁
    if i == 0:
        ax.legend(title='Method', loc='upper left', bbox_to_anchor=(0.02, 0.98))
    else:
        if ax.get_legend() is not None:
            ax.get_legend().remove()

# 隐藏可能多余的空画板
for j in range(len(categories), len(axes)):
    fig.delaxes(axes[j])

plt.tight_layout()
plt.savefig('recall_subplots_4x3_with_labels.png', dpi=300)
print("可视化完成！带数据标签的结果已保存。")