from typing import Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from gateway.types import Target

LATEST_STEP = 10  # how many of the ten steps are built


class TimeLimits(BaseModel):
    first_sign: float = 20.0  # seconds until the first event of any kind
    gap: float = 15.0  # seconds between two events
    total: float = 60.0  # seconds for everything, retries included


class RetryRules(BaseModel):
    tries: int = 3
    first_wait: float = 0.5
    longest_wait: float = 8.0
    spare_retries: float = 10.0
    earned_per_success: float = 0.1


class BreakerRules(BaseModel):
    failures: int = 5
    rest_seconds: float = 30.0


class Settings(BaseSettings):
    """The only place that reads the environment, once, at startup."""

    model_config = SettingsConfigDict(env_prefix="GATEWAY_", env_nested_delimiter="__")

    claude_key: SecretStr
    claude_url: str = "https://api.anthropic.com"
    mistral_key: SecretStr
    mistral_url: str = "https://api.mistral.ai"
    tenant_keys: dict[str, SecretStr] = Field(default_factory=dict)
    daily_budget_usd: dict[str, float] = Field(default_factory=dict)
    asks_at_once_per_tenant: int = 4
    ledger_path: str = "ledger.sqlite3"  # used when there is no postgres_url
    postgres_url: SecretStr | None = None  # several copies share their budgets and places in line here
    valkey_url: SecretStr | None = None  # and their cached answers here
    hold_seconds: float = 600.0  # after a crash, money and places come back once this has passed
    logs_content: bool = False
    cache_seconds: float = 3600.0
    time_limits: TimeLimits = TimeLimits()
    retry: RetryRules = RetryRules()
    breaker: BreakerRules = BreakerRules()
    lab_step: int = Field(default=LATEST_STEP, ge=1, le=LATEST_STEP)

    @model_validator(mode="after")
    def _a_hold_outlives_its_ask(self) -> Self:
        if self.postgres_url and self.hold_seconds < self.time_limits.total + 5:
            raise ValueError("hold_seconds must be at least 5 more than time_limits.total")
        return self


STRONG = Target("claude", "claude-opus-5-6")
CHEAP = Target("claude", "claude-haiku-5-5")
BACKUP_FOR = {
    STRONG: Target("mistral", "mistral-large-4-0"),
    CHEAP: Target("mistral", "mistral-small-2603"),
}

# Dollars per million tokens: input, output, input read from the provider's cache.
# Haiku 5.5 costs more for prompts over 100,000 tokens, which this lab never sends.
# A dollar per million tokens is one micro-dollar per token.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "mistral-large-4-0": (0.70, 2.10, 0.70),
    "mistral-small-2603": (0.15, 0.60, 0.15),
}

# Providers that charge for the whole answer even when we hang up half way.
BILLS_AFTER_HANG_UP = {"mistral"}


def price(model: str, tokens_in: int, tokens_out: int, tokens_cached: int = 0) -> int:
    """Cost in micro-dollars, rounded up."""
    per_in, per_out, per_cached = PRICES[model]
    return -int(-(tokens_in * per_in + tokens_out * per_out + tokens_cached * per_cached) // 1)
