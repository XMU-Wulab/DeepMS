from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class LLMParams(BaseModel):
    enabled: bool = Field(default=False, description="是否启用 LLM API 总结")
    base_url: str = Field(default="https://api.openai.com", description="OpenAI-compatible base url")
    model: str = Field(default="gpt-4o-mini")
    api_key_env: str = Field(default="MS_AGENT_LLM_API_KEY", description="环境变量名，用于读取 API Key")
    timeout_sec: int = Field(default=60, ge=5, le=600)
    max_tokens: int = Field(default=600, ge=64, le=4096)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)


class RunConfig(BaseModel):
    mode: Literal["auto", "mrm", "untargeted", "qc_only"] = "auto"
    llm: LLMParams = LLMParams()

    # R integration (optional)
    rscript: str = Field(default="Rscript", description="Rscript 可执行文件路径（Windows 可用完整路径）")

    @staticmethod
    def load(path: str | Path | None) -> "RunConfig":
        if path is None:
            return RunConfig()
        p = Path(path)
        import yaml

        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if hasattr(RunConfig, "model_validate"):
            return RunConfig.model_validate(data)
        return RunConfig.parse_obj(data)
