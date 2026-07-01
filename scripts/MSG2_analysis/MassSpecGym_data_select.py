# conda activate massspecgym

import pandas as pd
import numpy as np
from rdkit import Chem
from rdkit.Chem import AllChem
import warnings
warnings.filterwarnings('ignore')
import re
import math
import zstandard as zstd
import io
import pandas as pd
from tqdm import tqdm # 用于显示进度条

def ppm_judge(numeric1, numeric2, ppm = 10):
    tolerance = numeric1 * ppm * 1e-6
    lower_bound = numeric1 - tolerance
    upper_bound = numeric1 + tolerance
    return (numeric2 >= lower_bound) & (numeric2 <= upper_bound)

def parse_spectrum_string(value):
    if isinstance(value, str):
        # 去除方括号和所有空白字符（包括换行符）
        value = value.strip('[]')
        # 使用正则表达式匹配所有数字（包括负数、小数、科学计数法）
        numbers = re.findall(r'-?\d+\.?\d*(?:[eE][-+]?\d+)?', value)
        if numbers:
            return [float(x) for x in numbers]
    return []

def convert_to_list(value):
    if isinstance(value, str):
        return parse_spectrum_string(value)
    elif isinstance(value, np.ndarray):
        return value.tolist()
    elif isinstance(value, list):
        return value
    else:
        return []

def isotope_process_ms2(df):
    n = len(df)
    df = df.copy()
    df['rowindex'] = range(len(df))
    df_sorted = df.sort_values('mz').reset_index(drop=True)
    if n == 2:
        if df_sorted.loc[0, 'intensity'] > df_sorted.loc[1, 'intensity']:
            idx_to_remove = df_sorted.loc[1, 'rowindex']
            df.loc[df['rowindex'] == idx_to_remove, 'keep'] = False
    elif n == 3:
        if df_sorted.loc[0, 'intensity'] > df_sorted.loc[1, 'intensity']:
            idx_isotope1 = df_sorted.loc[1, 'rowindex']
            df.loc[df['rowindex'] == idx_isotope1, 'keep'] = False
            if df_sorted.loc[1, 'intensity'] > df_sorted.loc[2, 'intensity']:
                idx_isotope2 = df_sorted.loc[2, 'rowindex']
                df.loc[df['rowindex'] == idx_isotope2, 'keep'] = False
    return df.drop(columns=['rowindex'])

def format_spectrum(row, top_n=10):
    Mass = row['precursor_mz']
    mzs = convert_to_list(row['mzs'])
    intensities = convert_to_list(row['intensities'])
    
    if len(mzs) == 0 or len(intensities) == 0:
        return ""
    
    min_len = min(len(mzs), len(intensities))
    mzs = mzs[:min_len]
    intensities = intensities[:min_len]
    
    try:
        mzs = np.array(mzs, dtype=float)
        intensities = np.array(intensities, dtype=float)
        df = pd.DataFrame({
            'mz': mzs,
            'intensity': intensities
        })
        # Mass范围过滤
        df = df[
            (df['mz'] > 0.2 * Mass) &
            (df['mz'] < math.floor(Mass) - 14)
        ]
        if df.empty:
            return ""
        
        df = df.sort_values('mz').reset_index(drop=True)
        df['keep'] = True
        delta_isotope = 1.0034
        for j in range(len(df)):
            MS2_mz_j = df.iloc[j]['mz']
            MS2_mz_j_Isotope1 = MS2_mz_j + delta_isotope
            MS2_mz_j_Isotope2 = MS2_mz_j + 2 * delta_isotope
            MS2_mz_j_Isotope1_logic = ppm_judge(MS2_mz_j_Isotope1, df['mz'], ppm=15)
            if MS2_mz_j_Isotope1_logic.sum() > 0:
                MS2_mz_j_Isotope2_logic = ppm_judge(MS2_mz_j_Isotope2, df['mz'], ppm=15)
                MS2_mz_j_Isotope_logic = MS2_mz_j_Isotope1_logic | MS2_mz_j_Isotope2_logic
                MS2_mz_j_Isotope_logic.iloc[j] = True
                isotope_group = df[MS2_mz_j_Isotope_logic]
                processed_group = isotope_process_ms2(isotope_group)
                df.update(processed_group)
        
        df = df[df['keep']].drop(columns=['keep'])
        
        mzs = df['mz']
        intensities = df['intensity']
        max_intensity = max(intensities)
        percentages = (intensities / max_intensity) * 100
        
        spec_df = pd.DataFrame({
            'mz': mzs,
            'intensity_percent': percentages
        })
        spec_df = spec_df.sort_values('intensity_percent', ascending=False)
        spec_df = spec_df.head(top_n)
        spec_df = spec_df.sort_values('mz', ascending=False)
        if len(spec_df) < 1:
            return ""
        
        peaks = []
        for _, row_data in spec_df.iterrows():
            mz_formatted = f"{row_data['mz']:.4f}"
            intensity_formatted = f"{row_data['intensity_percent']:.1f}%"
            peaks.append(f"{mz_formatted}({intensity_formatted})")
        
        return "; ".join(peaks)
        
    except Exception as e:
        print(f"处理出错: {row.get('identifier', 'unknown')}, 错误: {e}")
        return ""

dat = pd.read_csv("MassSpecGym_data.csv") #231104
# 去除只有1-2个二级信号的图谱
dat['mzs_list'] = dat['mzs'].apply(convert_to_list)
dat['intensities_list'] = dat['intensities'].apply(convert_to_list)
dat['peak_count'] = dat['mzs_list'].apply(len)
dat = dat[dat['peak_count'] >= 3].copy() # 221010
dat = dat.drop(columns=['mzs_list', 'intensities_list', 'peak_count'])
dat = dat[(dat['collision_energy'] > 10) & (dat['collision_energy'] < 100)] # 100127

file_path = "combined-gnps-mass-spec-gym-npc-faithful.harmonized-subset.top128.mgf.zst"
print("开始纯手工极速解析 MGF 文件...")
data_list = []

with open(file_path, 'rb') as compressed_file:
    dctx = zstd.ZstdDecompressor()
    with dctx.stream_reader(compressed_file) as reader:
        text_stream = io.TextIOWrapper(reader, encoding='utf-8')
        
        in_spectrum = False
        current_params = {}
        spectrum_count = 0
        
        for line in text_stream:
            line = line.strip()
            
            # 遇到 BEGIN IONS，代表一张新图的开始，重置字典
            if line == "BEGIN IONS":
                in_spectrum = True
                current_params = {}
                
            # 遇到 END IONS，代表图结束了，把字典存入列表
            elif line == "END IONS":
                in_spectrum = False
                
                # 组装我们要提取的行数据
                row_data = {
                    'spectrum_id': current_params.get('SPECTRUMID'),
                    'smiles': current_params.get('SMILES'),
                    'inchikey': current_params.get('INCHIKEY'),
                    'precursor_mz': current_params.get('PEPMASS'),
                    'classyfire_superclass': current_params.get('CHEMONT_SUPERCLASS'),
                    'classyfire_class': current_params.get('CHEMONT_CLASS'),
                    'classyfire_subclass': current_params.get('CHEMONT_SUBCLASS')
                }
                data_list.append(row_data)
                
                spectrum_count += 1
                    
            # 如果在图的内部
            elif in_spectrum:
                # 包含等号的行就是我们需要的 Metadata (例如 SMILES=CCC)
                if '=' in line:
                    key, value = line.split('=', 1)
                    current_params[key] = value
                # 如果没有等号，说明是 m/z 和 intensity 的数字对，这里我们直接跳过不存

# 转换为 DataFrame
df_mgf = pd.DataFrame(data_list)
df_mgf_unique = df_mgf.drop(columns=['spectrum_id', 'precursor_mz']).drop_duplicates(subset=['inchikey'])

tqdm.pandas(desc="计算完整 InChIKey 中")

# 1. 定义一个从 SMILES 生成完整 27 位 InChIKey 的安全函数
def get_full_inchikey(smiles):
    if pd.isna(smiles) or not isinstance(smiles, str):
        return None
    try:
        mol = Chem.MolFromSmiles(smiles)
        if mol:
            return Chem.MolToInchiKey(mol)
        else:
            return None
    except:
        return None

# 2. 为 dat 新增一列标准的 InChIKey
# 注意：由于有 10 万行，这步大概需要 1~3 分钟，带有进度条可以看着它跑完
print("开始转换 SMILES 为 27 位 InChIKey...")
dat['full_inchikey'] = dat['smiles'].progress_apply(get_full_inchikey)

# 3. 进行合并 (Merge)
print("\n开始通过全码 InChIKey 进行匹配合并...")
# 因为两个表里都有 'smiles', 'precursor_mz', 'inchikey' 等同名列
merged_dat = pd.merge(
    dat, 
    df_mgf_unique, 
    left_on='full_inchikey', 
    right_on='inchikey', 
    how='left',
    indicator=True,
    suffixes=('', '_mgf') 
)
clean_dat = merged_dat[
    merged_dat['classyfire_superclass'].notna() & 
    (merged_dat['classyfire_superclass'].str.strip() != "")
]
clean_dat = clean_dat.reset_index(drop=True)

# 1. 找出所有“被错位”的行（也就是 Superclass 竟然是 界级 名称的行）
shift_mask = clean_dat['classyfire_superclass'].isin(['Organic compounds', 'Inorganic compounds'])
print(f"发现 {shift_mask.sum()} 行数据发生层级错位，正在修复...")

# 2. 将错位的分类“向上提拔”：
# 把真正的超类 (原本在 class 列) 赋值给 superclass 列
clean_dat.loc[shift_mask, 'classyfire_superclass'] = clean_dat.loc[shift_mask, 'classyfire_class']

# 3. 修复后，可能有些提拔上来的分类是空的，我们再次清理一下空值
clean_dat = clean_dat[
    clean_dat['classyfire_superclass'].notna() & 
    (clean_dat['classyfire_superclass'].str.strip() != "")
]

# 4. 重新查看正确的 Superclass 分布
print("\n=== 修复后的真实 Superclass 分布 ===")
correct_counts = clean_dat['classyfire_superclass'].value_counts()
print(correct_counts)

top_12_classes = correct_counts.head(12).index
filtered_dat = clean_dat[clean_dat['classyfire_superclass'].isin(top_12_classes)]
balanced_dat = filtered_dat.groupby('classyfire_superclass').sample(n=120, random_state=2026)

# 应用到所有行
balanced_dat['spectrum_formatted'] = balanced_dat.apply(format_spectrum, axis=1)
df_filtered = balanced_dat[
    balanced_dat['spectrum_formatted'].notna() &
    (balanced_dat['spectrum_formatted'].str.strip() != "")
] 

# 保存结果
output_cols = ['identifier', 'smiles','formula', 'classyfire_superclass', 'precursor_formula', 'parent_mass', 'precursor_mz', 'adduct', 'instrument_type', 'collision_energy', 'spectrum_formatted']
df_out = df_filtered[output_cols].rename(columns={
    'precursor_mz': 'MS1mz',
    'spectrum_formatted': 'MS2'
})

df_out = df_out.groupby('classyfire_superclass').sample(n=100, random_state=2026)
df_out.to_csv("MassSpecGym_data_classified_selected.csv", index=False)

clean_dat

clean_dat['spectrum_formatted'] = clean_dat.apply(format_spectrum, axis=1)
clean_dat = clean_dat[
    clean_dat['spectrum_formatted'].notna() &
    (clean_dat['spectrum_formatted'].str.strip() != "")
] 
output_cols = ['identifier', 'smiles','formula', 'classyfire_superclass', 'precursor_formula', 'parent_mass', 'precursor_mz', 'adduct', 'instrument_type', 'collision_energy', 'spectrum_formatted']
df_out = clean_dat[output_cols].rename(columns={
    'precursor_mz': 'MS1mz',
    'spectrum_formatted': 'MS2'
})
df_out.to_csv("MassSpecGym_data_classified_classified.csv", index=False)
