# conda activate massspecgym

import pandas as pd
import numpy as np
from rdkit import Chem
from rdkit.Chem import AllChem
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
import warnings
warnings.filterwarnings('ignore')
import re
import math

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

def calculate_morgan_fingerprints(smiles_list, radius=2, nBits=2048):
    """计算Morgan指纹"""
    fingerprints = []
    valid_indices = []
    valid_smiles = []
    
    for idx, smiles in enumerate(smiles_list):
        try:
            mol = Chem.MolFromSmiles(smiles)
            if mol is None:
                continue
            
            fp = AllChem.GetMorganFingerprintAsBitVect(mol, radius, nBits)
            fp_array = np.zeros((nBits,), dtype=np.float32)
            for bit in fp.GetOnBits():
                fp_array[bit] = 1.0
            fingerprints.append(fp_array)
            valid_indices.append(idx)
            valid_smiles.append(smiles)
            
        except Exception as e:
            continue
    
    if fingerprints:
        return np.array(fingerprints), valid_indices, valid_smiles
    return np.array([]), [], []

def sample_by_cluster_centers(df, n=1000, radius=2, nBits=2048, n_clusters=None, 
                               random_state=42):
    if len(df) <= n:
        print(f"数据总共只有 {len(df)} 条，全部取用")
        return df.copy()
    
    # 计算所有分子的指纹
    print(f"计算 {len(df)} 个分子的指纹...")
    smiles_list = df['smiles'].tolist()
    fingerprints, valid_indices, valid_smiles = calculate_morgan_fingerprints(
        smiles_list, radius=radius, nBits=nBits
    )
    
    if len(fingerprints) == 0:
        print("无有效分子，随机取样")
        return df.sample(n=n, random_state=random_state)
    
    print(f"成功计算 {len(fingerprints)} 个分子的指纹")
    
    # 确定聚类数（等于目标取样数）
    if n_clusters is None:
        n_clusters = min(n, len(fingerprints))
    else:
        n_clusters = min(n_clusters, len(fingerprints))
    print(f"聚类数 = {n_clusters}")
    
    # 使用PCA降维（可选，当维度高且样本多时）
    if nBits > 500 and len(fingerprints) > 100:
        pca = PCA(n_components=min(100, len(fingerprints)-1), random_state=random_state)
        cluster_data = pca.fit_transform(fingerprints)
        print(f"PCA降维: {fingerprints.shape[1]} -> {cluster_data.shape[1]} 维")
    else:
        cluster_data = fingerprints
    
    # KMeans聚类
    print(f"进行KMeans聚类...")
    kmeans = KMeans(n_clusters=n_clusters, random_state=random_state, n_init=10)
    cluster_labels = kmeans.fit_predict(cluster_data)
    
    # 找到每个聚类的中心点（最接近聚类中心的分子）
    center_indices = []
    for cluster_id in range(n_clusters):
        # 获取该聚类的所有点
        cluster_points = np.where(cluster_labels == cluster_id)[0]
        if len(cluster_points) == 0:
            continue
        
        # 计算每个点到聚类中心的距离
        cluster_center = kmeans.cluster_centers_[cluster_id]
        distances = np.linalg.norm(cluster_data[cluster_points] - cluster_center, axis=1)
        
        # 取距离最小的点（最接近中心）
        closest_point_idx = cluster_points[np.argmin(distances)]
        center_indices.append(closest_point_idx)
    
    # 如果取到的中心点不足n个，随机补充
    if len(center_indices) < n:
        remaining = n - len(center_indices)
        all_points = set(range(len(fingerprints)))
        used = set(center_indices)
        available = list(all_points - used)
        if len(available) >= remaining:
            import random
            center_indices.extend(random.sample(available, remaining))
        else:
            center_indices.extend(available)
            print(f"  警告：可用点不足，实际取到 {len(center_indices)} 个点")
    
    # 获取选中的分子
    sampled_original_indices = [valid_indices[i] for i in center_indices[:n]]
    sampled_df = df.iloc[sampled_original_indices].copy()
    
    print(f"从 {len(fingerprints)} 个有效分子中，选取 {len(sampled_df)} 个聚类中心分子")
    
    return sampled_df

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
dat_unique = dat.drop_duplicates(subset='smiles', keep='first')

selected_molecules = sample_by_cluster_centers(
    dat_unique, 
    n=1000,           # 取1000个代表性分子
    radius=2,
    nBits=2048,
    random_state=42
)

all_selected = pd.concat(selected_molecules.values(), ignore_index=True) # 971行
print("\n" + "=" * 60)
print("取样完成！结果统计")
print("=" * 60)

print(f"总取样数: {len(all_selected)} 条")
print(f"唯一SMILES: {all_selected['smiles'].nunique()} 条")
print(f"重复SMILES: {len(all_selected) - all_selected['smiles'].nunique()} 条")

all_selected_unique = all_selected.drop_duplicates(subset='smiles', keep='first')
all_selected_all = dat[dat['smiles'].isin(all_selected_unique['smiles'])].copy() 
all_selected_all_unique = all_selected_all.drop_duplicates(
    subset=['smiles', 'collision_energy', 'instrument_type'],
    keep='first'
).copy() #3958行

print(f"总取样数: {len(all_selected_all_unique)} 条")
print(f"唯一SMILES: {all_selected_all_unique['smiles'].nunique()} 条")
print(f"重复SMILES: {len(all_selected_all_unique) - all_selected_all_unique['smiles'].nunique()} 条")

# 应用到所有行
all_selected_all_unique['spectrum_formatted'] = all_selected_all_unique.apply(format_spectrum, axis=1)
df_filtered = all_selected_all_unique[
    all_selected_all_unique['spectrum_formatted'].notna() &
    (all_selected_all_unique['spectrum_formatted'].str.strip() != "")
] #3940行

df_filtered_unique = df_filtered.drop_duplicates(subset='smiles', keep='first') # 954
df_filtered['instrument_type'].value_counts()

# 饼图
import matplotlib.pyplot as plt

# 合并所有类别的数据
all_categories = {}
all_counts = []

# 遍历每个大类
for category_type, categories in sample_categories.items():
    for cat_name in categories.keys():
        count = (df_filtered_unique[category_type] == cat_name).sum()
        if count > 0:  # 只显示有数据的类别
            all_categories[cat_name] = count
            all_counts.append(count)

# 按数量排序（可选）
sorted_items = sorted(all_categories.items(), key=lambda x: x[1], reverse=True)
category_names = [item[0] for item in sorted_items]
counts = [item[1] for item in sorted_items]

# 创建饼图
plt.figure(figsize=(12, 8))

# 定义自动百分比函数，显示百分比和个数
def autopct_format(pct):
    total = sum(counts)
    val = int(round(pct * total / 100.0))
    return f'{pct:.1f}%\n({val})'

# 创建饼图
wedges, texts, autotexts = plt.pie(counts, 
                                    labels=[f'{name}' for name in category_names],
                                    autopct=autopct_format,
                                    startangle=90,
                                    colors=plt.cm.Set3(range(len(category_names))),
                                    wedgeprops={'edgecolor': 'lightgray', 'linewidth': 0.8})  # 扇形之间浅色边框

# 设置最外周为黑色边界
for wedge in wedges:
    wedge.set_edgecolor('black')
    wedge.set_linewidth(1.5)

# 设置标题
plt.title(f'Distribution of All Categories\nTotal: {sum(counts)} samples', 
          fontsize=14, pad=20, fontweight='bold')

# 美化百分比文字（设置为黑色）
for autotext in autotexts:
    autotext.set_color('black')
    autotext.set_fontsize(9)
    autotext.set_weight('bold')

# 美化类别标签文字
for text in texts:
    text.set_fontsize(10)
    text.set_color('black')

plt.tight_layout()
#plt.savefig('chemical_type_distribution.pdf', format='pdf', dpi=600, bbox_inches='tight')
plt.show()

# Amino acids and Peptides: 105
# Alkaloids: 101
# Coumarins: 101
# Fatty acids: 99
# Phenolic acids (C6-C1): 99
# Flavonoids: 97
# Triterpenoids: 97
# Steroids: 97
# Iridoids monoterpenoids: 76
# Anthraquinones and anthrones: 62
# Phenylethanoids (C6-C2): 29

#最后的统计
import matplotlib.pyplot as plt

fig, axes = plt.subplots(1, 2, figsize=(14, 5))

# 直方图（对数坐标，因为值域范围大）
axes[0].hist(df_filtered['collision_energy'], bins=50, edgecolor='black')
axes[0].set_xlabel('Collision Energy (eV)')
axes[0].set_ylabel('Frequency')
axes[0].set_title('Collision Energy Distribution')

# 箱线图（按 instrument_type）
df_filtered.boxplot(column='collision_energy', by='instrument_type', ax=axes[1])
axes[1].set_title('Collision Energy by Instrument Type')
axes[1].set_xlabel('Instrument Type')
axes[1].set_ylabel('Collision Energy (eV)')
axes[1].tick_params(axis='x', rotation=45)

plt.tight_layout()
#plt.show()
#plt.savefig('collision_energy_distribution.pdf', format='pdf', dpi=600, bbox_inches='tight')
plt.show()

# 保存结果
output_cols = ['identifier', 'smiles','formula', 'precursor_formula', 'parent_mass', 'precursor_mz', 'adduct', 'instrument_type', 'collision_energy',  'class', 'superclass', 'pathway', 'isglycoside', 'spectrum_formatted']
df_out = df_filtered[output_cols].rename(columns={
    'precursor_mz': 'MS1mz',
    'spectrum_formatted': 'MS2'
})

df_out.to_csv("MassSpecGym_data_classified_selected_withtop1_2.csv", index=False)

