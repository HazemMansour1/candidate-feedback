"""Local defaults, with optional environment and .env overrides."""

from pathlib import Path

from pydantic import AnyHttpUrl, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="FEEDBACK_",
        extra="ignore",
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )

    runtime_dir: Path = Path("runs")
    ollama_host: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:11434")
    ollama_model: str = Field(default="qwen2.5:7b", min_length=1)
    sheet_tab: str = Field(default="Applications", min_length=1)
