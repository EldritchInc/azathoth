"""Configuration models for the OpenRouter provider."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS


class OpenRouterConfiguration(BaseModel):
    """Configuration required to access the OpenRouter API."""

    model_config = ConfigDict(frozen=True)

    api_key: SecretStr
    base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        min_length=1,
    )
    timeout_seconds: float = Field(
        default=HOSTED_MODEL_TIMEOUT_SECONDS,
        gt=0.0,
    )
    """How long one model call may take; listing models takes 30 seconds at most."""
