"""新化合物鉴别：xlsx/csv 未知峰表 → LLM 专家 prompt → 分批系统注释。"""

from ms_agent.qual_novel.runner import run_qual_novel_annotation

__all__ = ["run_qual_novel_annotation"]
