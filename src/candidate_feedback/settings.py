"""Local defaults, with optional environment and .env overrides."""

from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["qwen", "gemini"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="FEEDBACK_",
        extra="ignore",
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )

    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias="GEMINI_API_KEY", repr=False, exclude=True
    )
    runtime_dir: Path = Path("runs")
    ollama_host: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:11434")
    ollama_model: str = Field(default="qwen3:4b", min_length=1)
    gemini_model: str = Field(default="gemini-3.1-flash-lite", pattern=r"^gemini-[a-zA-Z0-9.-]+$")
    sanitize_provider: ProviderName = "qwen"
    generate_provider: ProviderName = "qwen"
    evaluate_provider: ProviderName = "qwen"
    revise_provider: ProviderName = "qwen"
    agent_provider: ProviderName = "qwen"
    sanitize_temperature: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    generate_temperature: float = Field(default=0.3, ge=0, allow_inf_nan=False)
    evaluate_thinking: bool = False
    evaluate_temperature: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    revise_temperature: float = Field(default=0.4, ge=0, allow_inf_nan=False)
    sheet_tab: str = Field(default="Applications", min_length=1)
    spreadsheet_id: str = ""
    live_langfuse: bool = False
    live_trace_content: bool = False

    def local_only(self) -> "Settings":
        """Explicit local commands must never send data to Gemini."""
        return self.model_copy(
            update={
                "sanitize_provider": "qwen",
                "generate_provider": "qwen",
                "evaluate_provider": "qwen",
                "revise_provider": "qwen",
                "agent_provider": "qwen",
            }
        )
