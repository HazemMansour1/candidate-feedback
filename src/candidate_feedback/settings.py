"""Local defaults, with optional environment and .env overrides."""

from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, EmailStr, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["qwen", "gemini"]
STEPS = ("sanitize", "generate", "evaluate", "revise", "agent")
LOCAL_AGENT_MODEL = "qwen3:8b"


def _default_provider(data: dict) -> ProviderName:
    return data["provider"]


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
    provider: ProviderName = "qwen"
    sanitize_provider: ProviderName = Field(default_factory=_default_provider)
    generate_provider: ProviderName = Field(default_factory=_default_provider)
    evaluate_provider: ProviderName = Field(default_factory=_default_provider)
    revise_provider: ProviderName = Field(default_factory=_default_provider)
    agent_provider: ProviderName = Field(default_factory=_default_provider)
    sanitize_temperature: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    generate_temperature: float = Field(default=0.3, ge=0, allow_inf_nan=False)
    evaluate_thinking: bool = False
    evaluate_temperature: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    revise_temperature: float = Field(default=0.4, ge=0, allow_inf_nan=False)
    spreadsheet_id: str = ""
    composio_account: EmailStr | None = None
    live_langfuse: bool = False
    live_trace_content: bool = False

    @field_validator("ollama_host")
    @classmethod
    def local_ollama(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            url.host not in {"127.0.0.1", "localhost", "[::1]"}
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path != "/"
        ):
            raise ValueError("Use a loopback URL with only a host and port for Ollama.")
        return url

    @property
    def cloud_steps(self) -> set[str]:
        return {step for step in STEPS if getattr(self, f"{step}_provider") == "gemini"}

    def local_only(self) -> "Settings":
        """Explicit local commands must never send data to Gemini."""
        overrides = {f"{step}_provider": "qwen" for step in STEPS}
        return self.model_copy(update={"provider": "qwen", **overrides})
