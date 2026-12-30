from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from gateway.types import Target

LATEST_STEP = 3  # how many of the ten steps are built


class TimeLimits(BaseModel):
    first_sign: float = 20.0  # seconds until the first event of any kind
    gap: float = 15.0  # seconds between two events
    total: float = 60.0  # seconds for everything


class Settings(BaseSettings):
    """The only place that reads the environment, once, at startup."""

    model_config = SettingsConfigDict(env_prefix="GATEWAY_", env_nested_delimiter="__")

    claude_key: SecretStr
    claude_url: str = "https://api.anthropic.com"
    tenant_keys: dict[str, SecretStr] = Field(default_factory=dict)
    logs_content: bool = False
    time_limits: TimeLimits = TimeLimits()
    lab_step: int = Field(default=LATEST_STEP, ge=1, le=LATEST_STEP)


STRONG = Target("claude", "claude-opus-5-6")

# Dollars per million tokens: input, output, input read from the provider's cache.
# A dollar per million tokens is one micro-dollar per token.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 0.20),
}


def price(model: str, tokens_in: int, tokens_out: int, tokens_cached: int = 0) -> int:
    """Cost in micro-dollars, rounded up."""
    per_in, per_out, per_cached = PRICES[model]
    return -int(-(tokens_in * per_in + tokens_out * per_out + tokens_cached * per_cached) // 1)
